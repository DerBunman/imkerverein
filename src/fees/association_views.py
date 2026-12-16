"""Annual contribution projection and explicit manual external evidence."""

import csv
from collections import defaultdict
from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import OuterRef, Subquery
from django.http import HttpResponse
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
from .models import AnnualAssessment, AnnualCorrection, AssociationEvidence

MAX_ASSESSMENTS = 250
MAX_LINES = 100000


def summarize(year):
    latest = AnnualCorrection.objects.filter(assessment_id=OuterRef("pk")).order_by("-pk")
    rows = list(AnnualAssessment.objects.filter(campaign=year).annotate(
        current_lines=Subquery(latest.values("lines")[:1]),
        current_count=Subquery(latest.values("colony_revision__count")[:1]),
    ).values("lines", "current_lines", "colony_revision__count", "current_count")[:MAX_ASSESSMENTS + 1])
    if len(rows) > MAX_ASSESSMENTS:
        raise ValidationError("Auswertungsgrenze überschritten; keine unvollständige Summe.")
    groups = defaultdict(lambda: defaultdict(lambda: {"amount": 0, "members": 0, "colonies": 0}))
    colonies = missing = size = 0
    for row in rows:
        count = row["current_count"] if row["current_lines"] is not None else row["colony_revision__count"]
        if count is None:
            missing += 1
        else:
            colonies += count
        lines = row["current_lines"] if row["current_lines"] is not None else row["lines"]
        size += len(lines)
        if size > MAX_LINES:
            raise ValidationError("Auswertungsgrenze für Tarifpositionen überschritten.")
        for line in lines:
            item = groups[line["recipient"]][(line["item"], line["label"])]
            item["amount"] += line["amount_cents"]
            item["members"] += 1
            if line["basis"] in {"per_colony", "both"}:
                item["colonies"] += line["colony_count"] or 0
    return {
        "members": len(rows), "colonies": colonies, "missing_counts": missing,
        "groups": [{"recipient": recipient, "cents": sum(v["amount"] for v in items.values()),
                    "total": presentation.money(sum(v["amount"] for v in items.values())),
                    "items": [{"label": label, **values, "total": presentation.money(values["amount"])}
                              for (_, label), values in sorted(items.items())]}
                   for recipient, items in sorted(groups.items())],
    }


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
