"""Transactional annual-plan services; no approval or external sending."""
from datetime import date
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from accounts import role_admin
from accounts.models import Role
from accounts.permissions import CATALOG

from . import access
from .models import (
    PROCESS_CHOICES,
    AnnualCycleAudit,
    AnnualCycleReminder,
    AnnualCycleStep,
    AnnualCycleVersion,
)

MAX_DATE_SHIFT_YEARS = 100
MIN_YEAR = 1900
MAX_YEAR = 9999
MAX_PLAN_YEAR = 9998
DEFAULT_RESPONSIBLE_CODES = {
    "colony_report": "members.manage",
    "fee_tariff_assessment": "fees.schedule.approve",
    "association_report_remittance": "payments.manage",
    "cash_close_audit": "payments.manage",
    "annual_report_meeting": "members.manage",
}


def _text(value, limit, label, *, required=False):
    value = (value or "").strip()
    if required and not value:
        raise ValidationError(f"Pflichtangabe fehlt: {label}.")
    if len(value) > limit:
        raise ValidationError(f"Zu lange Angabe: {label}.")
    return value


def _validate_step_dates(opens_on, due_on, reminder_on):
    if type(due_on) is not date:
        raise ValidationError("Bitte für jeden Prozess eine Frist angeben.")
    if opens_on is not None and type(opens_on) is date and opens_on > due_on:
        raise ValidationError("Der Beginn darf nicht nach der Frist liegen.")
    if reminder_on is not None and type(reminder_on) is date and reminder_on > due_on:
        raise ValidationError("Die Erinnerung darf nicht nach der Frist liegen.")


def _validate_step_responsible(role_id, code):
    if role_id is not None:
        role = Role.objects.filter(pk=role_id, archived_at__isnull=True, is_active=True).first()
        if role is None:
            raise ValidationError("Die verantwortliche Rolle ist nicht aktiv oder nicht vorhanden.")
    if code:
        rule = CATALOG.get(code)
        if rule is None or not rule.privileged:
            raise ValidationError("Das verantwortliche Recht ist nicht zulässig.")
    if role_id is None and not code:
        raise ValidationError("Bitte je Prozess eine verantwortliche Rolle oder ein bestehendes Recht wählen.")


def _validate_step(item):
    title = _text(item["title"], 160, "Bezeichnung", required=True)
    notes = _text(item["notes"], 1000, "Hinweise")
    opens_on, due_on, reminder_on = item["opens_on"], item["due_on"], item["reminder_on"]
    _validate_step_dates(opens_on, due_on, reminder_on)
    role_id = item.get("responsible_role_id")
    code = item.get("responsible_code") or ""
    _validate_step_responsible(role_id, code)
    return {
        "process": item["process"], "title": title, "notes": notes,
        "opens_on": opens_on, "due_on": due_on, "reminder_on": reminder_on,
        "responsible_role_id": role_id, "responsible_code": code,
    }


def _validate_payload_steps(payloads):
    expected = {choice[0] for choice in PROCESS_CHOICES}
    if len(payloads) != len(PROCESS_CHOICES) or {item["process"] for item in payloads} != expected:
        raise ValidationError("Bitte alle fünf Jahresprozesse konfigurieren.")
    return [_validate_step(item) for item in payloads]


def _shift_date(value, delta_years):
    if value is None:
        return None
    year = value.year + delta_years
    if not MIN_YEAR <= year <= MAX_YEAR:
        return None
    try:
        return value.replace(year=year)
    except ValueError:
        # 29 February -> 28 February in a non-leap year.
        return value.replace(year=year, day=28)


def _default_steps(year):
    if year >= MAX_YEAR:
        raise ValidationError("Bitte ein gültiges Jahr angeben.")
    return [
        {
            "process": "colony_report", "title": "Völkermeldung",
            "opens_on": date(year - 1, 12, 1), "due_on": date(year, 1, 15),
            "reminder_on": date(year, 1, 8), "responsible_role_id": None,
            "responsible_code": DEFAULT_RESPONSIBLE_CODES["colony_report"],
            "notes": "Interne Frist vor Aktivierung prüfen; bestehende Meldeprozesse bleiben maßgeblich.",
        },
        {
            "process": "fee_tariff_assessment", "title": "Beitragstarif und Abrechnung",
            "opens_on": date(year - 1, 11, 1), "due_on": date(year, 1, 31),
            "reminder_on": date(year, 1, 15), "responsible_role_id": None,
            "responsible_code": DEFAULT_RESPONSIBLE_CODES["fee_tariff_assessment"],
            "notes": "Keine automatische Freigabe; Tarif- und Typregeln bleiben separat zu prüfen.",
        },
        {
            "process": "association_report_remittance", "title": "Verbandsmeldung und Abführung",
            "opens_on": date(year - 1, 12, 1), "due_on": date(year, 3, 31),
            "reminder_on": date(year, 3, 1), "responsible_role_id": None,
            "responsible_code": DEFAULT_RESPONSIBLE_CODES["association_report_remittance"],
            "notes": "Externe Fristen und tatsächliche Abführungswege vor Aktivierung prüfen; keine automatische Übermittlung.",
        },
        {
            "process": "cash_close_audit", "title": "Kassenabschluss und Prüfung",
            "opens_on": date(year, 12, 1), "due_on": date(year + 1, 1, 31),
            "reminder_on": date(year + 1, 1, 15), "responsible_role_id": None,
            "responsible_code": DEFAULT_RESPONSIBLE_CODES["cash_close_audit"],
            "notes": "Abschluss und Prüfung durch zwei Rechnungsprüfer bleiben eigene fachliche Vorgänge.",
        },
        {
            "process": "annual_report_meeting", "title": "Jahresbericht und Mitgliederversammlung",
            "opens_on": date(year + 1, 1, 1), "due_on": date(year + 1, 3, 31),
            "reminder_on": date(year + 1, 3, 1), "responsible_role_id": None,
            "responsible_code": DEFAULT_RESPONSIBLE_CODES["annual_report_meeting"],
            "notes": "Einladungs- und Versammlungsfristen nach Satzung separat prüfen; keine automatische Freigabe.",
        },
    ]


def _step_snapshot(step):
    return {
        "process": step.process, "title": step.title, "notes": step.notes,
        "opens_on": step.opens_on.isoformat() if step.opens_on else None,
        "due_on": step.due_on.isoformat(), "reminder_on": step.reminder_on.isoformat() if step.reminder_on else None,
        "responsible_role_id": step.responsible_role_id, "responsible_code": step.responsible_code,
    }


def _version_steps(version):
    return {step.process: _step_snapshot(step) for step in version.steps.all().order_by("process")}


def _step_payload_snapshot(step):
    return {
        "process": step["process"], "title": step["title"], "notes": step["notes"],
        "opens_on": step["opens_on"].isoformat() if step["opens_on"] else None,
        "due_on": step["due_on"].isoformat(),
        "reminder_on": step["reminder_on"].isoformat() if step["reminder_on"] else None,
        "responsible_role_id": step["responsible_role_id"],
        "responsible_code": step["responsible_code"],
    }


def _submission_for(version_model, *, submission_id, year, reason):
    if submission_id is None:
        return None
    try:
        submission = UUID(str(submission_id))
    except (ValueError, TypeError):
        raise ValidationError("Ungültige Vorgangsreferenz.") from None
    existing = version_model.objects.filter(submission_id=submission).first()
    if existing and (existing.year != year or existing.reason != reason):
        raise ValidationError("Vorgangsreferenz wurde bereits mit anderen Angaben verwendet.")
    return submission


def _copied_payloads(source, year):
    delta = year - source.year
    payload = []
    for step in source.steps.select_related("responsible_role").order_by("process"):
        role = step.responsible_role
        role_valid = bool(role is not None and role.is_active and role.archived_at is None)
        code = step.responsible_code
        if code and ((rule := CATALOG.get(code)) is None or not rule.privileged):
            code = ""
        if not role_valid and not code:
            code = DEFAULT_RESPONSIBLE_CODES[step.process]
        payload.append({
            "process": step.process, "title": step.title, "notes": step.notes,
            "opens_on": _shift_date(step.opens_on, delta),
            "due_on": _shift_date(step.due_on, delta),
            "reminder_on": _shift_date(step.reminder_on, delta),
            "responsible_role_id": step.responsible_role_id if role_valid else None,
            "responsible_code": code,
        })
    return payload


@transaction.atomic
def create_version(request, *, year, reason="", submission_id=None):
    role_admin.lock_control()
    actor, _ = access.require_manage(request, lock=True)
    if type(year) is not int or not MIN_YEAR <= year <= MAX_PLAN_YEAR:
        raise ValidationError("Bitte ein gültiges Jahr angeben.")
    reason = _text(reason, 300, "Grund")
    submission = _submission_for(
        AnnualCycleVersion, submission_id=submission_id, year=year, reason=reason,
    )
    if submission_id is not None and submission is not None:
        existing = AnnualCycleVersion.objects.filter(submission_id=submission).first()
        if existing:
            return existing
    source = (
        AnnualCycleVersion.objects.filter(year=year).order_by("-version").first()
        or AnnualCycleVersion.objects.filter(year=year - 1).order_by("-version").first()
    )
    next_version = (AnnualCycleVersion.objects.filter(year=year).aggregate(
        highest=Max("version"),
    )["highest"] or 0) + 1
    model_kwargs = {
        "year": year, "version": next_version, "state": AnnualCycleVersion.State.DRAFT,
        "based_on": source, "reason": reason, "created_by": actor,
    }
    if submission is not None:
        model_kwargs["submission_id"] = submission
    version = AnnualCycleVersion.objects.create(**model_kwargs)
    payload = _copied_payloads(source, year) if source is not None else _default_steps(year)
    steps = _validate_payload_steps(payload)
    AnnualCycleStep.objects.bulk_create([
        AnnualCycleStep(version=version, **step) for step in steps
    ])
    AnnualCycleAudit.objects.create(
        version=version, actor=actor, action="create", reason=reason,
        details={
            "before": {}, "after": {
                "year": year, "version": next_version, "state": "draft",
                "based_on": source.pk if source else None,
                "steps": {step["process"]: _step_payload_snapshot(step) for step in steps},
            },
        },
    )
    return version


@transaction.atomic
def update_version(request, version, *, payloads, reason=""):
    role_admin.lock_control()
    actor, _ = access.require_manage(request, lock=True)
    version = AnnualCycleVersion.objects.select_for_update().filter(pk=version.pk).first()
    if version is None:
        raise PermissionDenied
    if version.state != AnnualCycleVersion.State.DRAFT:
        raise ValidationError("Nur Entwürfe können bearbeitet werden. Bitte eine neue Version anlegen.")
    reason = _text(reason, 300, "Änderungsgrund")
    steps = _validate_payload_steps(payloads)
    before = _version_steps(version)
    existing = {step.process: step for step in version.steps.all()}
    for item in steps:
        step = existing.get(item["process"])
        if step is None:
            AnnualCycleStep.objects.create(version=version, **item)
            continue
        step.title = item["title"]
        step.notes = item["notes"]
        step.opens_on = item["opens_on"]
        step.due_on = item["due_on"]
        step.reminder_on = item["reminder_on"]
        step.responsible_role_id = item["responsible_role_id"]
        step.responsible_code = item["responsible_code"]
        step.full_clean()
        step.save()
    for process, step in existing.items():
        if process not in {item["process"] for item in steps}:
            step.delete()
    version.reason = reason or version.reason
    version.save(update_fields=["reason"])
    after = _version_steps(version)
    if before != after or reason:
        AnnualCycleAudit.objects.create(
            version=version, actor=actor, action="update", reason=reason,
            details={"before": before, "after": after},
        )
    return version


def _validate_activation(version):
    before = _version_steps(version)
    if len(before) != len(PROCESS_CHOICES):
        raise ValidationError("Bitte alle fünf Jahresprozesse konfigurieren.")
    for step in version.steps.select_related("responsible_role").all():
        if step.due_on < date(MIN_YEAR, 1, 1):
            raise ValidationError("Ungültige Frist.")
        if step.responsible_role and (
            not step.responsible_role.is_active or step.responsible_role.archived_at is not None
        ):
            raise ValidationError("Die verantwortliche Rolle ist nicht aktiv.")
    return before


def _supersede_active(actor, version, reason):
    for previous in AnnualCycleVersion.objects.select_for_update().filter(
        year=version.year, state=AnnualCycleVersion.State.ACTIVE,
    ).exclude(pk=version.pk).order_by("pk"):
        previous_before = {"state": previous.state}
        previous.state = AnnualCycleVersion.State.SUPERSEDED
        previous.save(update_fields=["state"])
        AnnualCycleAudit.objects.create(
            version=previous, actor=actor, action="supersede", reason=reason,
            details={
                "before": previous_before,
                "after": {"state": previous.state,
                          "superseded_by_version": version.pk,
                          "superseded_by_number": version.version},
            },
        )


@transaction.atomic
def activate_version(request, version, *, reason):
    role_admin.lock_control()
    actor, _ = access.require_manage(request, lock=True)
    reason = _text(reason, 300, "Grund der Aktivierung", required=True)
    version = AnnualCycleVersion.objects.select_for_update().filter(pk=version.pk).first()
    if version is None:
        raise PermissionDenied
    if version.state == AnnualCycleVersion.State.ACTIVE:
        return version
    if version.state != AnnualCycleVersion.State.DRAFT:
        raise ValidationError("Diese Version ist bereits abgelöst und kann nicht aktiviert werden.")
    before = _validate_activation(version)
    # Reminder rows are only creatable while the version is still a draft.
    for step in version.steps.all():
        if step.reminder_on is not None:
            AnnualCycleReminder.objects.get_or_create(
                step=step, defaults={"version": version, "remind_on": step.reminder_on},
            )
    _supersede_active(actor, version, reason)
    version.state = AnnualCycleVersion.State.ACTIVE
    version.activated_by = actor
    version.activated_at = timezone.now()
    version.save(update_fields=["state", "activated_by", "activated_at"])
    AnnualCycleAudit.objects.create(
        version=version, actor=actor, action="activate", reason=reason,
        details={"before": {"state": "draft", "steps": before},
                 "after": {"state": "active", "steps": _version_steps(version)}},
    )
    return version
