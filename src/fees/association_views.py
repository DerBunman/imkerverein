"""Annual contribution projection and explicit manual external evidence."""

import csv
import hashlib
import json
from collections import defaultdict
from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import OuterRef, Q, Subquery, Sum
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_safe

from accounts import role_admin
from members import member_admin
from members.models import ColonyReportingYear
from payments import access

from . import presentation
from .models import (
    AnnualAssessment,
    AnnualCorrection,
    AssociationEvidence,
    FeeItem,
    FeeRecipient,
)

MAX_ASSESSMENTS = 250
MAX_LINES = 100000
MAX_ASSOCIATION_RECIPIENTS = 100
MAX_RECIPIENT_VARIANTS = 400


def position_key(recipient, item, label):
    """Stable identity of a snapshot group, including historical labels."""
    raw = json.dumps([recipient, item, label], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def snapshot_rows(year, *, details=False, as_of=None):
    latest = AnnualCorrection.objects.filter(assessment_id=OuterRef("pk")).order_by("-pk")
    query = AnnualAssessment.objects.filter(campaign=year)
    if as_of is not None:
        latest = latest.filter(created_at__date__lte=as_of)
        query = query.filter(created_at__date__lte=as_of)
    query = query.annotate(
        current_lines=Subquery(latest.values("lines")[:1]),
        current_count=Subquery(latest.values("colony_revision__count")[:1]),
    )
    fields = ["lines", "current_lines", "colony_revision__count", "current_count"]
    if details:
        query = query.annotate(
            correction_id=Subquery(latest.values("pk")[:1]),
            correction_at=Subquery(latest.values("created_at")[:1]),
        ).order_by("member__family_name", "member__given_names", "member__organization_name", "pk")
        fields += ["pk", "member__member_number", "member__person_kind", "member__given_names",
                   "member__family_name", "member__organization_name", "created_at",
                   "correction_id", "correction_at"]
    else:
        query = query.order_by("pk")
    rows = list(query.values(*fields)[:MAX_ASSESSMENTS + 1])
    if len(rows) > MAX_ASSESSMENTS:
        raise ValidationError("Auswertungsgrenze überschritten; keine unvollständige Summe.")
    size = 0
    for row in rows:
        corrected = row["current_lines"] is not None
        row["effective_lines"] = row["current_lines"] if corrected else row["lines"]
        row["effective_count"] = row["current_count"] if corrected else row["colony_revision__count"]
        size += len(row["effective_lines"])
        if size > MAX_LINES:
            raise ValidationError("Auswertungsgrenze für Tarifpositionen überschritten.")
    return rows


def normalize_recipient(value):
    return " ".join(str(value or "").replace("\u00a0", " ").split()).casefold()


def _recipient_lookup():
    return {
        normalize_recipient(name): name
        for name in FeeRecipient.objects.values_list("name", flat=True)
    }


def _resolve_recipient(value, lookup):
    raw = " ".join(str(value or "").replace("\u00a0", " ").split())
    normalized = normalize_recipient(raw)
    return f"name:{normalized}", lookup.get(normalized, raw)


def _local_fee_items():
    return set(FeeItem.objects.filter(key="LOCAL_CLUB").values_list("pk", flat=True))


def _register_recipient(seen, names, identity, display, max_recipients):
    if identity in seen:
        return
    if len(seen) >= max_recipients:
        raise ValidationError(
            f"Mehr als {max_recipients} Verbandsempfänger; keine unvollständige Summe.",
        )
    seen.add(identity)
    names.setdefault(identity, display)


def _billed_recipient_groups(rows, lookup, local_items, max_recipients):
    billed = defaultdict(int)
    names = {}
    seen = set()
    for row in rows:
        for line in row["effective_lines"]:
            if line.get("item") in local_items:
                continue
            identity, display = _resolve_recipient(line.get("recipient", ""), lookup)
            _register_recipient(seen, names, identity, display, max_recipients)
            billed[identity] += line["amount_cents"]
    return billed, names, seen


def _remitted_recipient_groups(year, evidence_as_of, lookup, state, max_recipients):
    names, seen = state
    evidence = AssociationEvidence.objects.filter(campaign=year, kind="remittance")
    if evidence_as_of is not None:
        evidence = evidence.filter(
            Q(occurred_on__lte=evidence_as_of)
            | Q(occurred_on__isnull=True, created_at__date__lte=evidence_as_of),
        )
    evidence_rows = list(
        evidence.values("recipient").annotate(total=Sum("amount_cents"))
        .order_by("recipient")[:MAX_RECIPIENT_VARIANTS + 1]
    )
    if len(evidence_rows) > MAX_RECIPIENT_VARIANTS:
        raise ValidationError(
            f"Mehr als {MAX_RECIPIENT_VARIANTS} Empfängerschreibweisen; keine unvollständige Summe.",
        )
    remitted = defaultdict(int)
    for row in evidence_rows:
        identity, display = _resolve_recipient(row["recipient"], lookup)
        _register_recipient(seen, names, identity, display, max_recipients)
        remitted[identity] += row["total"] or 0
    return remitted


def association_liability_rows(
    year, *, snapshot_as_of=None, evidence_as_of=None,
    max_recipients=MAX_ASSOCIATION_RECIPIENTS,
):
    """Group Soll/Ist by stable recipient identity, normalized fallback name."""
    rows = snapshot_rows(year) if snapshot_as_of is None else snapshot_rows(year, as_of=snapshot_as_of)
    lookup = _recipient_lookup()
    billed, names, seen = _billed_recipient_groups(
        rows, lookup, _local_fee_items(), max_recipients,
    )
    remitted = _remitted_recipient_groups(
        year, evidence_as_of, lookup, (names, seen), max_recipients,
    )
    identities = sorted(seen, key=lambda key: (names.get(key, "").casefold(), key))
    result = []
    for identity in identities:
        due = billed.get(identity, 0)
        paid = remitted.get(identity, 0)
        result.append({
            "identity": identity,
            "recipient": names.get(identity, identity),
            "billed_cents": due,
            "remitted_cents": paid,
            "open_cents": max(due - paid, 0),
            "overpaid_cents": max(paid - due, 0),
        })
    return result


def summarize(year):
    rows = snapshot_rows(year)
    groups = defaultdict(lambda: defaultdict(lambda: {"amount": 0, "members": 0, "colonies": 0}))
    colonies = missing = 0
    for row in rows:
        count = row["effective_count"]
        if count is None:
            missing += 1
        else:
            colonies += count
        for line in row["effective_lines"]:
            item = groups[line["recipient"]][(line["item"], line["label"])]
            item["amount"] += line["amount_cents"]
            item["members"] += 1
            if line["basis"] in {"per_colony", "both"}:
                item["colonies"] += line["colony_count"] or 0
    return {
        "members": len(rows), "colonies": colonies, "missing_counts": missing,
        "groups": [{"recipient": recipient, "cents": sum(v["amount"] for v in items.values()),
                    "total": presentation.money(sum(v["amount"] for v in items.values())),
                    "items": [{"label": label, "key": position_key(recipient, item_id, label),
                               **values, "total": presentation.money(values["amount"])}
                              for (item_id, label), values in sorted(items.items())]}
                   for recipient, items in sorted(groups.items())],
    }


def position_details(year, key):
    """Use exactly the same latest booked snapshot as the totals, not live reports."""
    entries = []
    position = None
    for row in snapshot_rows(year, details=True):
        for line in row["effective_lines"]:
            if position_key(line["recipient"], line["item"], line["label"]) != key:
                continue
            position = (line["recipient"], line["label"])
            name = row["member__organization_name"] if row["member__person_kind"] == "legal" else (
                f'{row["member__given_names"]} {row["member__family_name"]}'.strip()
            )
            entries.append({
                "name": name, "number": row["member__member_number"], "assessment_id": row["pk"],
                "count": row["effective_count"], "line": presentation.assessment_line(line),
                "corrected": row["correction_id"] is not None,
                "booked_at": row["correction_at"] or row["created_at"],
            })
    if position is None:
        raise Http404
    return {
        "recipient": position[0], "label": position[1], "entries": entries,
        "total": presentation.money(sum(entry["line"]["amount_cents"] for entry in entries)),
        "colonies": sum((entry["line"]["colony_count"] or 0) for entry in entries
                        if entry["line"]["basis"] in {"per_colony", "both"}),
    }


@never_cache
@require_safe
def position(request, year, key):
    access.require(request)
    if len(key) != 64 or any(char not in "0123456789abcdef" for char in key):
        raise Http404
    campaign = get_object_or_404(ColonyReportingYear, pk=year)
    try:
        detail = position_details(campaign, key)
    except ValidationError as error:
        return HttpResponse(" ".join(error.messages), status=400, content_type="text/plain")
    page = Paginator(detail["entries"], 25).get_page(request.GET.get("page"))
    context = {"year": campaign, "detail": detail, "page": page, "position_key": key}
    if request.headers.get("X-Association-Drilldown") == "1":
        response = render(request, "fees/association_position_content.html", context)
        response["X-Association-Drilldown"] = "1"
        return response
    return render(request, "fees/association_position.html", context)


@never_cache
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
def index(request):
    granted = access.require(request, manage=request.method == "POST")
    years = list(ColonyReportingYear.objects.order_by("-year")[:100])
    chosen = request.GET.get("jahr")
    year = next((item for item in years if str(item.pk) == chosen), None) if chosen else (years[0] if years else None)
    if chosen and year is None:
        return render(request, "fees/association.html", {"years": years, "error": "Ungültiges Meldejahr."}, status=400)
    try:
        summary = summarize(year) if year else None
    except ValidationError as error:
        return render(request, "fees/association.html", {"years": years, "year": year,
                      "error": " ".join(error.messages)}, status=400)
    form = EvidenceForm(request.POST if request.method == "POST" else None)
    if request.method == "POST":
        if year is None:
            return HttpResponse("Meldejahr fehlt.", status=400)
        if form.is_valid():
            try:
                record_evidence(request, year, form.cleaned_data)
            except ValidationError as error:
                form.add_error(None, error)
            else:
                return redirect(request.path + f"?jahr={year.pk}")
    evidence = AssociationEvidence.objects.filter(campaign=year).select_related("actor").order_by("-pk") if year else AssociationEvidence.objects.none()
    page = Paginator(evidence, 25).get_page(request.GET.get("page"))
    for entry in page:
        entry.amount_label = presentation.money(entry.amount_cents) if entry.amount_cents is not None else "—"
    return render(request, "fees/association.html", {
        "years": years, "year": year, "summary": summary, "evidence": page,
        "form": form, "can_manage": access.MANAGE in granted,
        "year_query": f"jahr={year.pk}" if year else "",
    }, status=400 if request.method == "POST" else 200)


class EvidenceForm(forms.Form):
    kind = forms.ChoiceField(label="Vorgang", choices=[("report", "Meldung"), ("remittance", "Abführung")])
    recipient = forms.CharField(label="Tatsächlicher Empfänger", max_length=180)
    reference = forms.CharField(label="Externe Belegreferenz / Nachweis", max_length=160)
    occurred_on = forms.DateField(label="Tatsächliches Datum", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    amount = forms.DecimalField(label="Abgeführter Betrag in EUR", required=False, min_value=Decimal("0.01"),
                                max_digits=12, decimal_places=2)
    confirm = forms.BooleanField(label="Externen Vorgang tatsächlich durchgeführt und geprüft")

    def clean(self):
        data = super().clean()
        if data.get("occurred_on") and data["occurred_on"] > timezone.localdate():
            self.add_error("occurred_on", "Das Datum darf nicht in der Zukunft liegen.")
        if data.get("kind") == "report" and data.get("amount") is not None:
            self.add_error("amount", "Eine Meldung ist keine Zahlung.")
        if data.get("kind") == "remittance" and data.get("amount") is None:
            self.add_error("amount", "Bitte tatsächlichen Zahlbetrag angeben.")
        return data


@transaction.atomic
def record_evidence(request, year, data):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    access.require(request, manage=True)
    if actor is None:
        from django.core.exceptions import PermissionDenied

        raise PermissionDenied
    year = ColonyReportingYear.objects.select_for_update().get(pk=year.pk)
    key = {name: data[name] for name in ("kind", "recipient", "reference")}
    amount = int(data["amount"] * 100) if data["amount"] is not None else None
    existing = AssociationEvidence.objects.filter(campaign=year, **key).first()
    if existing:
        if existing.amount_cents != amount or existing.occurred_on != data["occurred_on"]:
            raise ValidationError("Belegreferenz bereits mit abweichenden Angaben erfasst.")
        return existing
    return AssociationEvidence.objects.create(
        campaign=year, **key, occurred_on=data["occurred_on"], amount_cents=amount,
        snapshot=summarize(year), actor=actor,
    )


def safe_cell(value):
    value = str(value)
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")) else value


@never_cache
@require_safe
def export(request, year):
    access.require(request)
    campaign = get_object_or_404(ColonyReportingYear, pk=year)
    try:
        summary = summarize(campaign)
    except ValidationError as error:
        return HttpResponse(" ".join(error.messages), status=400, content_type="text/plain")
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="Beitragsauswertung-{year}.csv"'
    response.write("\ufeff")
    writer = csv.writer(response, delimiter=";")
    writer.writerow(["Jahr", "Wirtschaftlicher Empfänger", "Position", "Mitgliedspositionen", "Völker je Position", "Betrag EUR"])
    for group in summary["groups"]:
        for item in group["items"]:
            writer.writerow([year, safe_cell(group["recipient"]), safe_cell(item["label"]),
                             item["members"], item["colonies"], item["total"].removesuffix(" €")])
    return response
