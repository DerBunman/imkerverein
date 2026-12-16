"""Bounded annual assessment preview and transactional, replay-safe batch creation."""

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from uuid import UUID

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accounts.permissions import PermissionCode
from members import colonies, member_admin, selectors
from members.models import ColonyCount, ColonyReportingYear, Member, MembershipTypeVersion

from . import access, annual, catalog, corrections
from .models import AnnualAssessment, AnnualCorrection, AnnualSelection, FeeRate

MAX_MEMBERS = 250
MAX_RATES = 10000
SALT = "fees.annual.batch.v1"
GENERATE = PermissionCode.FEES_ASSESSMENTS_GENERATE
ADJUST = PermissionCode.FEES_ASSESSMENTS_ADJUST
CODES = (GENERATE, ADJUST)


@dataclass(frozen=True)
class Row:
    member: Member
    status: str
    reason: str = ""
    prepared: annual.PreparedAssessment | None = None
    assessment: AnnualAssessment | None = None
    latest_correction: AnnualCorrection | None = None
    correction_pending: bool = False

    @property
    def amount(self):
        if self.prepared is not None:
            return self.prepared.total
        if self.latest_correction:
            return self.latest_correction.amount_cents
        return self.assessment.amount_cents if self.assessment else None


def require_access(request):
    if not access.global_permissions(request, codes=CODES):
        raise PermissionDenied
    scopes = member_admin.scopes_many(request, member_admin.READ, member_admin.MANAGE)
    if all(value is not None and not value for value in scopes.values()):
        raise PermissionDenied
    return member_admin.visible_from_scopes(scopes[member_admin.READ], scopes[member_admin.MANAGE])


def member_keys(values):
    if len(values) > MAX_MEMBERS:
        raise ValidationError("Zu viele Mitglieder in einer Sammelabrechnung.")
    try:
        return {UUID(value) for value in values}
    except (ValueError, TypeError, AttributeError) as error:
        raise ValidationError("Ungültige Mitgliederauswahl.") from error


def rate_map(schedule, kinds):
    result = defaultdict(list)
    if schedule is None:
        return result
    rows = list(FeeRate.objects.filter(schedule=schedule, membership_type_id__in=kinds)
                .select_related("item__recipient").order_by("pk")[:MAX_RATES + 1])
    if len(rows) > MAX_RATES:
        raise ValidationError("Zu viele Tarifpositionen für eine Sammelabrechnung.")
    for rate in rows:
        result[rate.membership_type_id].append(rate)
    return result


def plan(members, campaign, *, keys=None):
    """Fixed query count for up to MAX_MEMBERS; no per-member tariff/history queries."""
    eligible = colonies.overview(members, campaign)
    if keys is not None:
        eligible = eligible.filter(pk__in=keys)
    people = list(eligible[:MAX_MEMBERS + 1])
    if len(people) > MAX_MEMBERS:
        raise ValidationError("Mehr als 250 Mitglieder im Abrechnungsumfang. Bitte einen kleineren Berechtigungsumfang verwenden.")
    ids = [person.pk for person in people]
    if not ids:
        return []
    snapshots = selectors.membership_snapshots(people, campaign.reference_date)
    kinds = {snapshot["membership"].membership_type_id for snapshot in snapshots.values() if snapshot["membership"]}
    versions = {version.membership_type_id: version for version in selectors.effective_periods(
        MembershipTypeVersion.objects.filter(
            membership_type_id__in=kinds, approved_at__isnull=False,
        ).select_related("membership_type"),
        campaign.reference_date,
    )}
    schedule = annual.schedule_for(campaign)
    rates = rate_map(schedule, kinds)
    reports = {report.member_id: report.current_revision for report in ColonyCount.objects.filter(
        member_id__in=ids, reporting_year=campaign,
    ).select_related("current_revision")}
    selections = {selection.member_id: selection for selection in AnnualSelection.objects.filter(
        member_id__in=ids, campaign=campaign,
    ).order_by("member_id", "-number").distinct("member_id")}
    assessed = {assessment.member_id: assessment for assessment in AnnualAssessment.objects.filter(
        member_id__in=ids, campaign=campaign,
    )}
    latest = {item.assessment_id: item for item in AnnualCorrection.objects.filter(
        assessment_id__in=[assessment.pk for assessment in assessed.values()],
    ).order_by("assessment_id", "-pk").distinct("assessment_id")}
    rows = []
    for person in people:
        existing = assessed.get(person.pk)
        if existing:
            correction = latest.get(existing.pk)
            rows.append(Row(person, "issued", assessment=existing, latest_correction=correction,
                            correction_pending=corrections.pending(existing, reports.get(person.pk), correction)))
            continue
        snapshot = snapshots[person.pk]
        membership = snapshot["membership"]
        key = membership.membership_type_id if membership else None
        try:
            if len(rates[key]) > 1000:
                raise ValidationError("Zu viele Tarifpositionen.")
            data = annual.terms_from_snapshot(schedule, snapshot, versions.get(key), rates[key])
            prepared = annual.prepare_issue(campaign, data, reports.get(person.pk), selections.get(person.pk))
        except ValidationError as error:
            status = "missing" if person.report_required is True and person.reported_count is None else "blocked"
            rows.append(Row(person, status, " ".join(error.messages)))
        else:
            rows.append(Row(person, "ready", prepared=prepared))
    return rows


def fingerprint(prepared):
    data = [prepared.schedule.pk, prepared.schedule.due_date.isoformat(), prepared.version.pk,
            prepared.revision.pk if prepared.revision else None,
            prepared.selection.pk if prepared.selection else None, prepared.lines, prepared.total]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def confirmation(request, campaign, rows):
    return signing.dumps({
        "actor": str(request.user.pk), "year": campaign.pk,
        "rows": {str(row.member.pk): fingerprint(row.prepared) for row in rows if row.status == "ready"},
    }, salt=SALT, compress=True)


def decode(request, campaign, token):
    try:
        data = signing.loads(token, salt=SALT, max_age=1800)
    except signing.BadSignature as error:
        raise ValidationError("Vorschau ist abgelaufen oder ungültig. Bitte neu berechnen.") from error
    if data["actor"] != str(request.user.pk) or data["year"] != campaign.pk:
        raise PermissionDenied
    return data["rows"]


@transaction.atomic
def execute(request, campaign, token, *, confirm_options):
    actor = catalog.locked_actor(request, permission=GENERATE)
    members = require_access(request)
    expected = decode(request, campaign, token)
    keys = member_keys(list(expected))
    locked = list(members.filter(pk__in=keys).order_by("pk").select_for_update().values_list("pk", flat=True))
    if set(locked) != keys:
        raise PermissionDenied
    campaign = ColonyReportingYear.objects.select_for_update().get(pk=campaign.pk)
    rows = plan(members, campaign, keys=keys)
    result = {"created": 0, "existing": 0, "skipped": []}
    found = {row.member.pk for row in rows}
    for key in sorted(keys - found):
        result["skipped"].append(f"Mitglied {key}: Mitgliedschaft am Stichtag hat sich geändert.")
    for row in rows:
        if row.status == "issued":
            result["existing"] += 1
        elif row.status != "ready":
            result["skipped"].append(f"{row.member.display_name}: {row.reason}")
        elif fingerprint(row.prepared) != expected[str(row.member.pk)]:
            result["skipped"].append(f"{row.member.display_name}: Meldung oder Tarif geändert; erneut prüfen.")
        elif row.prepared.selection and row.prepared.selection.items and not confirm_options:
            result["skipped"].append(f"{row.member.display_name}: Versicherungswahl nicht bestätigt.")
        else:
            try:
                with transaction.atomic():
                    annual.persist_prepared(actor, row.member, campaign, row.prepared)
            except ValidationError as error:
                result["skipped"].append(f"{row.member.display_name}: {' '.join(error.messages)}")
            else:
                result["created"] += 1
    return result
