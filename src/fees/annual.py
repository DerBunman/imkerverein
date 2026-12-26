"""Shared annual declaration and assessment; approved tariffs only."""

import hashlib
import json
from dataclasses import dataclass

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from accounts import mfa, role_admin
from accounts.permissions import PermissionCode
from members import colonies, entry_rules, member_admin, profile, reporting_clock, selectors
from members.models import ColonyCountRevision, ColonyReportingYear, Member, MembershipTypeVersion
from payments import credit, ledger

from . import calculation, catalog, presentation, statement_pdf
from .models import (
    AnnualAssessment,
    AnnualChangeRequest,
    AnnualSelection,
    FeeSchedule,
)

ISSUE_SALT = "fees.annual.single.v1"


def schedule_for(campaign):
    schedule = FeeSchedule.objects.filter(
        year=campaign.pk, approved_at__isnull=False, matrix_mode=True,
    ).order_by("-version").first()
    return schedule if schedule and schedule.reporting_date == campaign.reference_date else None


def latest_selection(member, campaign):
    return AnnualSelection.objects.filter(member=member, campaign=campaign).order_by("-number").first()


def terms(member, campaign, *, snapshot=None):
    schedule = schedule_for(campaign)
    if snapshot is None:
        snapshot = selectors.membership_snapshot(member, campaign.reference_date)
    kind = snapshot["membership"].membership_type if snapshot["membership"] else None
    version = selectors.approved_type_version(kind, campaign.reference_date) if kind else None
    rates = presentation.preview_rates(schedule, kind, None) if schedule and kind else []
    return terms_from_snapshot(schedule, snapshot, version, rates)


def terms_from_snapshot(schedule, snapshot, version, rates):
    membership, status = snapshot["membership"], snapshot["status"]
    if schedule is None:
        raise ValidationError("Kein freigegebener Jahrestarif mit passendem Meldestichtag vorhanden.")
    if not membership or not status or status.status not in {"active", "suspended"}:
        raise ValidationError("Mitgliedschaft am Stichtag nicht abrechenbar.")
    kind = membership.membership_type
    if version is None or version.local_fee_exempt is None:
        raise ValidationError("Ortsvereinsbefreiung am Stichtag ungeklärt.")
    rule = version.colony_reporting_required
    if rule is None:
        rule = kind.colony_reporting_default
    if rule is None:
        raise ValidationError("Völkermeldepflicht am Stichtag ungeklärt.")
    return schedule, kind, version, rates, rule


def option_rates(rates):
    return [rate for rate in rates if rate.enabled and not rate.required]


def calculate(terms_data, count, items):
    schedule, kind, version, rates, required = terms_data
    if required and count is None:
        raise ValidationError("Pflichtmeldung fehlt.")
    return calculation.preview(
        rates, membership_type_id=kind.pk, colony_count=count,
        local_fee_exempt=version.local_fee_exempt, selected_items=items, matrix_mode=True,
    )


def current_data(member, campaign):
    report = colonies.report_for(member, campaign)
    return report.current_revision if report else None, latest_selection(member, campaign)


def matching_selection(selection, terms_data, revision):
    schedule, _, version, _, _ = terms_data
    return bool(selection and selection.schedule_id == schedule.pk
                and selection.type_version_id == version.pk
                and selection.colony_revision_id == (revision.pk if revision else None))


def projection(member, campaign, *, proposed=None, issue_actor=None):
    revision, selection = current_data(member, campaign)
    result = {"selection": selection, "options": [], "total": None, "rows": [], "error": "",
              "assessment": AnnualAssessment.objects.filter(member=member, campaign=campaign).first()}
    snapshot = selectors.membership_snapshot(member, campaign.reference_date)
    try:
        data = terms(member, campaign, snapshot=snapshot)
        schedule, _, version, rates, required = data
        current = matching_selection(selection, data, revision)
        selected = selection.items if current else []
        count = revision.count if revision else None
        if proposed is not None:
            count, selected = proposed
        result.update(
            schedule=schedule, type_version=version, selection_current=current,
            options=[{"id": rate.item_id, "label": rate.label, "price": presentation.tariff_price(rate),
                      "purpose": rate.purpose, "selected": rate.item_id in selected,
                      "option_group": rate.option_group}
                     for rate in option_rates(rates)],
            required=required,
        )
        lines = calculate(data, count, selected)
        result["rows"] = [presentation.preview_line(rate, value, count) for rate, value in lines]
        result["total"] = presentation.money(sum(value for _, value in lines))
    except ValidationError as error:
        result["error"] = " ".join(error.messages)
    if issue_actor is not None and not result["assessment"]:
        if result["error"]:
            result["issue_error"] = result["error"]
            return result
        try:
            prepared = prepare_issue(campaign, data, revision, selection)
            basis = single_basis(campaign, snapshot, data, selection, prepared)
            result["issue"] = {
                **presentation.assessment_review(prepared, data[1].name),
                "prepared": prepared,
                "statutory_class": data[1].get_statutory_class_display(),
                "token": signing.dumps(
                    [str(issue_actor), str(member.pk), campaign.pk, basis], salt=ISSUE_SALT,
                ),
            }
        except ValidationError as error:
            result["issue_error"] = " ".join(error.messages)
    return result


@transaction.atomic
def record(request, member, campaign, *, administrator, submission):
    """Authorize and serialize both parts; a failed insurance choice rolls back the report."""
    submission = submission.copy()
    count = submission["count"]
    expected = submission["expected"]
    expected_selection = submission.get("expected_selection", 0)
    schedule_id = submission["schedule_id"]
    reason = submission["reason"]
    items = submission.get("options", [])
    role_admin.lock_control()
    if administrator:
        actor = member_admin.actor_for(request, lock=True)
        member = Member.objects.select_for_update().get(pk=member.pk)
        if actor is None or not member_admin.allowed(request, member, member_admin.MANAGE):
            raise PermissionDenied
    else:
        actor = mfa.current_account(request, lock=True)
        own = profile.editable_member(request, actor, lock=True)
        if own.pk != member.pk:
            raise PermissionDenied
        member = own
    campaign = ColonyReportingYear.objects.select_for_update().get(pk=campaign.pk)
    if not colonies.may_report(member, campaign, administrator=administrator):
        raise PermissionDenied
    data = terms(member, campaign)
    schedule, _, version, rates, required = data
    if schedule.pk != schedule_id:
        raise ValidationError("Der Jahrestarif wurde geändert. Bitte neu laden.")
    revision, previous = current_data(member, campaign)
    previous_count = revision.count if revision else None
    if (previous.pk if previous else 0) != expected_selection:
        raise ValidationError("Die Jahresmeldung wurde inzwischen geändert. Bitte neu laden.")
    if (revision.pk if revision else 0) != expected:
        raise ValidationError("Die Völkermeldung wurde inzwischen geändert. Bitte neu laden.")
    items = sorted(set(items))
    if set(items) - {rate.item_id for rate in option_rates(rates)}:
        raise ValidationError("Nicht verfügbare Versicherungsoption.")
    assessment = AnnualAssessment.objects.filter(member=member, campaign=campaign).first()
    if assessment is not None:
        if submission.get("submission_id") is None:
            raise ValidationError("Bitte das Formular neu laden.")
        proposal = {
            "count": count, "items": items, "reason": reason, "submission_id": submission["submission_id"],
        }
        return submit_change(actor, assessment, data, revision, previous, proposal)
    if (
        not administrator
        and entry_rules.colony_report_increase(previous_count, count)
        and entry_rules.report_after_cutoff(campaign.pk, reporting_clock.today())
    ):
        raise ValidationError(entry_rules.COLONY_LATE_INCREASE_ADMIN_REQUIRED)
    if colonies.own_editing_closed(campaign, reporting_clock.today()) and not administrator:
        raise ValidationError(
            "Die Meldefrist ist abgelaufen. Eigene Bearbeitung ist nur in der offenen Frist möglich; "
            "bitte eine begründete Nachmeldung über die Mitgliederverwaltung beantragen."
        )
    if reporting_clock.today() > campaign.closes_on and not administrator and items != (
        previous.items if previous else []
    ):
        raise ValidationError("Versicherungswahl nach Fristablauf bitte mit dem Vorstand klären.")
    if required and count is None:
        raise ValidationError("Bitte die Völkerzahl angeben.")
    effective_count = count if count is not None else (revision.count if revision else None)
    calculate(data, effective_count, items)
    if count is not None:
        revision = colonies.record(
            request, year=campaign.pk, expected=expected, count=count, reason=reason,
            member_id=member.pk if administrator else None,
            late_report_exception=submission.get("late_report_exception"),
        )
    if matching_selection(previous, data, revision) and previous.items == items:
        return previous
    entry_rules.validate_late_report_exception(
        campaign.pk, campaign.closes_on, reporting_clock.today(),
        submission.get("late_report_exception"), reason,
        is_increase=entry_rules.colony_report_increase(previous_count, count),
    )
    if (administrator or previous) and not reason.strip():
        raise ValidationError("Bitte Grund der Erfassung oder Änderung angeben.")
    return AnnualSelection.objects.create(
        member=member, campaign=campaign, schedule=schedule, type_version=version,
        colony_revision=revision, number=previous.number + 1 if previous else 1,
        items=items, actor=actor, reason=reason,
    )


def submit_change(actor, assessment, data, revision, previous, proposal):
    """Caller holds control/member/campaign locks; no effective report is changed."""
    schedule, _, version, _, required = data
    count, items, reason, submission_id = (
        proposal["count"], proposal["items"], proposal["reason"], proposal["submission_id"],
    )
    if schedule.pk != assessment.schedule_id or version.pk != assessment.type_version_id:
        raise ValidationError("Tarif oder Mitgliedschaftsregel geändert. Bitte mit dem Vorstand klären.")
    latest = assessment.corrections.order_by("-pk").first()
    if (revision.pk if revision else None) != (
        latest.colony_revision_id if latest else assessment.colony_revision_id
    ) or (previous.pk if previous else None) != (
        latest.selection_id if latest else assessment.selection_id
    ):
        raise ValidationError("Eine frühere Nachmeldung muss zuerst abgerechnet werden.")
    reason = catalog.required_reason(reason)
    if required and count is None:
        raise ValidationError("Bitte die Völkerzahl angeben.")
    count = count if count is not None else (revision.count if revision else None)
    if count == (revision.count if revision else None) and items == (previous.items if previous else []):
        raise ValidationError("Keine Änderung gegenüber der bestehenden Meldung.")
    total = sum(value for _, value in calculate(data, count, items))
    ledger.amount(total, zero=True)
    pending = assessment.change_requests.filter(status="pending").first()
    values = {"base_revision": revision, "base_selection": previous, "proposed_count": count,
              "proposed_items": items, "proposed_cents": total, "reason": reason}
    replay = assessment.change_requests.filter(submission_id=submission_id).first()
    if replay:
        if replay.actor_id == actor.pk and all(getattr(replay, key) == value for key, value in values.items()):
            return replay
        raise ValidationError("Dieses Formular wurde bereits mit anderen Angaben verwendet. Bitte neu laden.")
    if pending:
        if pending.actor_id == actor.pk and all(getattr(pending, key) == value for key, value in values.items()):
            return pending
        raise ValidationError("Es liegt bereits ein offener Änderungsantrag vor.")
    return AnnualChangeRequest.objects.create(
        assessment=assessment, actor=actor, submission_id=submission_id, **values,
    )


def line_snapshot(rate, value, count):
    rebate = (rate.includes_district_rebate_cents
              if rate.item.key == "IVR" else 0)
    membership_type = rate.membership_type
    return {
        "rate": rate.pk, "item": rate.item_id, "label": rate.label, "recipient": rate.recipient_name,
        "membership_type_id": rate.membership_type_id,
        "membership_type_name": membership_type.name if membership_type else None,
        "basis": rate.basis, "annual_cents": rate.annual_cents, "per_colony_cents": rate.per_colony_cents,
        "colony_count": count, "amount_cents": value, "required": rate.required,
        "district_rebate_cents": rebate,
    }


@dataclass(frozen=True)
class PreparedAssessment:
    schedule: FeeSchedule
    version: MembershipTypeVersion
    revision: ColonyCountRevision | None
    selection: AnnualSelection | None
    lines: list
    total: int


def prepare_issue(campaign, data, revision, selection):
    if reporting_clock.today() < campaign.reference_date:
        raise ValidationError("Abrechnung erst ab dem Völkerstichtag möglich.")
    schedule, kind, version, rates, required = data
    if required and revision is None:
        raise ValidationError("Pflichtmeldung fehlt.")
    current = matching_selection(selection, data, revision)
    if option_rates(rates) and not current:
        raise ValidationError("Versicherungswahl für den aktuellen Tarif und Meldestand fehlt.")
    if schedule.due_date is None:
        raise ValidationError("Fälligkeit fehlt.")
    count = revision.count if revision else None
    if count and not required and (kind.statutory_class == "passive" or version.local_fee_exempt):
        raise ValidationError("Positive Völkerzahl widerspricht dem nichtimkernden Mitgliedschaftstyp.")
    items = selection.items if current else []
    lines = [line_snapshot(rate, value, count) for rate, value in calculate(data, count, items)]
    total = sum(line["amount_cents"] for line in lines)
    if total > ledger.MAX_CENTS:
        raise ValidationError("Beitragsbetrag außerhalb des zulässigen Bereichs.")
    # No external waiver evidence exists yet. Do not silently issue a zero honorary tariff.
    if kind.statutory_class == "honorary" and not required and version.local_fee_exempt and total == 0:
        raise ValidationError("Völkerfreiheit und externe Beitragsbefreiung müssen gesondert nachgewiesen werden.")
    return PreparedAssessment(schedule, version, revision, selection if current else None, lines, total)


def assessment_fingerprint(prepared):
    data = [prepared.schedule.pk, prepared.schedule.due_date.isoformat(), prepared.version.pk,
            prepared.revision.pk if prepared.revision else None,
            prepared.selection.pk if prepared.selection else None, prepared.lines, prepared.total]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def single_basis(campaign, snapshot, terms_data, selection, prepared):
    """Include reviewed facts even when a change leaves all amount lines unchanged."""
    _, kind, version, _, required = terms_data
    status = snapshot["status"]
    data = [assessment_fingerprint(prepared), campaign.reference_date.isoformat(),
            snapshot["membership"].pk, status.pk, status.status, kind.pk, kind.name, kind.statutory_class,
            version.local_fee_exempt, required, prepared.revision.count if prepared.revision else None,
            [selection.pk, selection.items] if selection else None]
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def persist_prepared(actor, member, campaign, prepared):
    """Trusted internal writer: caller holds control, member and campaign locks."""
    total = prepared.total
    due_on = prepared.schedule.due_date
    receipt = ledger.issue_receivable(
        member=member, source="annual-fee", reference=f"{campaign.pk}:{member.pk}", amount_cents=total,
        description=f"Jahresbeitrag {campaign.pk}", due_on=due_on, actor=actor,
    ) if total else None
    assessment = AnnualAssessment.objects.create(
        member=member, campaign=campaign, schedule=prepared.schedule, type_version=prepared.version,
        colony_revision=prepared.revision, selection=prepared.selection, receivable=receipt,
        lines=prepared.lines, amount_cents=total, due_on=due_on, actor=actor,
    )
    if receipt is not None:
        credit.settle(actor, member)
    statement_pdf.archive(assessment)
    return assessment


@transaction.atomic
def issue(request, member, campaign, *, token, confirm_options=False):
    actor = catalog.locked_actor(request, permission=PermissionCode.FEES_ASSESSMENTS_GENERATE)
    member = Member.objects.select_for_update().get(pk=member.pk)
    if not (member_admin.allowed(request, member, member_admin.READ)
            or member_admin.allowed(request, member, member_admin.MANAGE)):
        raise PermissionDenied
    campaign = ColonyReportingYear.objects.select_for_update().get(pk=campaign.pk)
    try:
        if len(token) > 1024:
            raise signing.BadSignature("Oversized confirmation")
        account_id, member_id, year, basis = signing.loads(token, salt=ISSUE_SALT, max_age=1800)
    except signing.BadSignature as error:
        raise ValidationError("Die Vorschau fehlt, ist ungültig oder abgelaufen. Bitte erneut prüfen.") from error
    if [account_id, member_id, year] != [str(actor.pk), str(member.pk), campaign.pk]:
        raise PermissionDenied
    existing = AnnualAssessment.objects.filter(member=member, campaign=campaign).first()
    if existing:
        return False
    if not colonies.membership_at_reference(member, campaign, administrator=True):
        raise ValidationError("Mitgliedschaft am Stichtag nicht abrechenbar.")
    snapshot = selectors.membership_snapshot(member, campaign.reference_date)
    data = terms(member, campaign, snapshot=snapshot)
    revision, selection = current_data(member, campaign)
    prepared = prepare_issue(campaign, data, revision, selection)
    if single_basis(campaign, snapshot, data, selection, prepared) != basis:
        raise ValidationError("Die Abrechnungsgrundlage hat sich geändert. Bitte die aktuelle Vorschau erneut prüfen und bestätigen.")
    if prepared.selection and prepared.selection.items and not confirm_options:
        raise ValidationError("Gewählte Versicherungen vor Abrechnung fachlich bestätigen.")
    persist_prepared(actor, member, campaign, prepared)
    return True
