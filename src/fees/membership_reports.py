"""Confirmed association membership reports; no transmission or financial effects."""

import hashlib
import json

from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import OuterRef, Q, Subquery
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from accounts import role_admin
from accounts.permissions import PermissionCode
from members import member_admin
from members.models import (
    ColonyCountRevision,
    ColonyReportingYear,
    Member,
    Membership,
    MembershipStatusPeriod,
)
from payments import access

from .models import AnnualSelection, AssociationReport, AssociationReportRow, FeeAudit, FeeItem

MAX_MEMBERS = 250


class ReportForm(forms.Form):
    reporting_date = forms.DateField(label="Meldestichtag", widget=forms.DateInput(attrs={"type": "date"}))
    occurred_on = forms.DateField(label="Datum der tatsächlichen Meldung", widget=forms.DateInput(attrs={"type": "date"}))
    recipient = forms.CharField(label="Tatsächlicher Empfänger", max_length=180)
    reference = forms.CharField(label="Externe Belegreferenz", max_length=160)
    digest = forms.CharField(widget=forms.HiddenInput)
    confirm = forms.BooleanField(label="Ich bestätige, dass genau die angezeigten Daten tatsächlich gemeldet wurden.")

    def clean(self):
        data = super().clean()
        if data.get("occurred_on") and data["occurred_on"] > timezone.localdate():
            self.add_error("occurred_on", "Das Datum darf nicht in der Zukunft liegen.")
        return data


def report_rows(campaign, day):
    """Bounded projection of current evidence for members effective at the selected date."""
    effective = Q(valid_from__lte=day, superseded=False) & (Q(valid_until__isnull=True) | Q(valid_until__gt=day))
    status = MembershipStatusPeriod.objects.filter(effective, member_id=OuterRef("pk"),
                                                    status__in=["active", "suspended"])
    membership = Membership.objects.filter(effective, member_id=OuterRef("pk"))
    revision = ColonyCountRevision.objects.filter(report__member_id=OuterRef("pk"), report__reporting_year=campaign,
                                                   reference_date__lte=day).order_by("-reported_at", "-pk")
    selection = AnnualSelection.objects.filter(
        member_id=OuterRef("pk"), campaign=campaign, created_at__date__lte=day,
    ).order_by("-number")
    members = Member.objects.annotate(
        effective_status=Subquery(status.values("status")[:1]),
        type_name=Subquery(membership.values("membership_type__name")[:1]),
        count=Subquery(revision.values("count")[:1]),
        revision_id=Subquery(revision.values("pk")[:1]),
        selection_id=Subquery(selection.values("pk")[:1]),
        selection_items=Subquery(selection.values("items")[:1]),
    ).filter(effective_status__isnull=False).order_by("family_name", "given_names", "pk")
    records = list(members.values("id", "member_number", "given_names", "family_name", "organization_name",
                                  "person_kind", "effective_status", "type_name", "count", "revision_id",
                                  "selection_id", "selection_items")[:MAX_MEMBERS + 1])
    if len(records) > MAX_MEMBERS:
        raise ValidationError("Meldegrenze überschritten; es wird kein unvollständiger Stand gespeichert.")
    item_ids = {item for row in records for item in (row["selection_items"] or [])}
    names = dict(FeeItem.objects.filter(pk__in=item_ids).values_list("pk", "name"))
    for row in records:
        row["id"] = str(row["id"])
        items = row.pop("selection_items")
        # A missing catalog entry is not an implicit empty selection.
        row["insurance"] = ([{"id": item, "name": names.get(item, "Unbekannte Option")} for item in items]
                            if items is not None else None)
    return records


def digest_rows(rows, day):
    payload = json.dumps([day.isoformat(), rows], sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


@transaction.atomic
def record_report(request, campaign, data):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    access.require(request, manage=True)
    member_scopes = member_admin.scopes_many(request, PermissionCode.MEMBERS_READ, PermissionCode.MEMBERS_MANAGE)
    if not any(scope is None for scope in member_scopes.values()):
        raise PermissionDenied
    if actor is None:
        raise PermissionDenied
    campaign = ColonyReportingYear.objects.select_for_update().get(pk=campaign.pk)
    day = data["reporting_date"]
    if day.year != campaign.pk or day > data["occurred_on"]:
        raise ValidationError("Der Stichtag muss im Meldejahr und spätestens am Meldedatum liegen.")
    rows = report_rows(campaign, day)
    if digest_rows(rows, day) != data["digest"]:
        raise ValidationError("Die Daten haben sich geändert. Bitte die Vorschau erneut prüfen.")
    existing = AssociationReport.objects.filter(campaign=campaign, recipient=data["recipient"],
                                                reference=data["reference"]).first()
    if existing:
        raise ValidationError("Diese Belegreferenz wurde bereits erfasst.")
    report = AssociationReport.objects.create(
        campaign=campaign, reporting_date=day, occurred_on=data["occurred_on"],
        recipient=data["recipient"], reference=data["reference"], actor=actor,
    )
    AssociationReportRow.objects.bulk_create([
        AssociationReportRow(report=report, member_id=row["id"], snapshot=row) for row in rows
    ])
    FeeAudit.objects.create(target_kind="association_report", target_id=report.pk, action="create", before={},
                            after={"reporting_date": day.isoformat(), "occurred_on": data["occurred_on"].isoformat(),
                                   "recipient": report.recipient, "reference": report.reference,
                                   "members": len(rows), "sha256": data["digest"]},
                            reason="Tatsächlich erfolgte Verbandsmeldung bestätigt", actor=actor)
    return report


@never_cache
@csrf_protect
@require_http_methods(["GET", "HEAD", "POST"])
def index(request, year):
    granted = access.require(request, manage=request.method == "POST")
    member_scopes = member_admin.scopes_many(request, PermissionCode.MEMBERS_READ, PermissionCode.MEMBERS_MANAGE)
    if not any(scope is None for scope in member_scopes.values()):
        raise PermissionDenied
    campaign = get_object_or_404(ColonyReportingYear, pk=year)
    form = ReportForm(request.POST or None)
    rows = None
    error = None
    if request.method == "POST" and form.is_valid():
        try:
            report = record_report(request, campaign, form.cleaned_data)
        except ValidationError as exc:
            form.add_error(None, exc)
        else:
            return redirect(f"{request.path}?bericht={report.pk}")
    if request.method != "POST" and request.GET.get("stichtag"):
        try:
            day = forms.DateField().clean(request.GET["stichtag"])
            if day.year != year or day > timezone.localdate():
                raise ValidationError("Der Stichtag muss im Meldejahr liegen und darf nicht zukünftig sein.")
            rows = report_rows(campaign, day)
            form = ReportForm(initial={"reporting_date": day, "occurred_on": timezone.localdate(),
                                       "digest": digest_rows(rows, day)})
        except ValidationError as exc:
            error = " ".join(exc.messages)
    reports = AssociationReport.objects.filter(campaign=campaign).select_related("actor").order_by("-pk")[:50]
    saved = None
    saved_rows = None
    if request.GET.get("bericht"):
        if not request.GET["bericht"].isdigit():
            raise Http404
        saved = get_object_or_404(AssociationReport, campaign=campaign, pk=request.GET["bericht"])
        saved_rows = Paginator(saved.rows.order_by("pk"), 25).get_page(request.GET.get("seite"))
    return render(request, "fees/membership_reports.html", {
        "year": campaign, "form": form, "rows": rows, "error": error, "reports": reports,
        "saved": saved, "saved_rows": saved_rows, "can_manage": access.MANAGE in granted,
    }, status=400 if request.method == "POST" or error else 200)
