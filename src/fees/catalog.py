"""Guarded local draft administration; new schedules use membership types."""
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Max
from django.forms.models import model_to_dict

from accounts import mfa, policy, role_admin
from accounts.permissions import PermissionCode

from .models import AssociationFeeGroup, FeeAudit, FeeItem, FeeRate, FeeRecipient, FeeSchedule

CATALOG_MODELS = {
    "recipient": (FeeRecipient, ("name", "is_active")),
    "group": (AssociationFeeGroup, ("name", "description", "is_active")),
    "item": (FeeItem, ("name", "recipient", "purpose", "basis", "scope", "required", "option_group", "is_active")),
}
RATE_FIELDS = ("item", "membership_type", "association_group", "annual_cents", "per_colony_cents",
               "includes_district_rebate_cents", "enabled", "source_note")
SCHEDULE_FIELDS = ("reporting_date", "due_date", "late_report_deadline", "source_note", "decision")


def locked_actor(request, *, permission=PermissionCode.FEES_MANAGE):
    if not role_admin.operations_enabled():
        raise PermissionDenied
    role_admin.lock_control()
    actor = mfa.current_account(request, lock=True)
    if actor is None or not role_admin.eligible_account(actor) or not mfa.verified_for(request, actor):
        raise PermissionDenied
    context = policy.AccessContext(user_id=actor.pk, active_membership=True,
                                   resource="fees", object_allowed=True)
    if policy.object_scopes_request(request, permission, context=context) is not None:
        raise PermissionDenied
    return actor


def snapshot(obj, fields):
    values = model_to_dict(obj, fields=fields)
    return {key: value.isoformat() if hasattr(value, "isoformat") else value for key, value in values.items()}


def audit(actor, kind, obj, before, after, reason):
    FeeAudit.objects.create(target_kind=kind, target_id=obj.pk, action="update" if before else "create",
                            before=before, after=after, reason=reason, actor=actor)


def required_reason(reason):
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 300:
        raise ValidationError("Bitte eine Begründung angeben (maximal 300 Zeichen).")
    return reason.strip()


def check_generation(obj, expected):
    if obj.generation != expected:
        raise ValidationError("Der Stand wurde inzwischen geändert. Bitte neu laden.")


def apply_fields(obj, data, fields):
    if set(data) - set(fields):
        raise ValidationError("Unzulässige Felder.")
    for field, value in data.items():
        setattr(obj, field, value)


def checked_save(obj):
    obj.full_clean()
    obj.save()


@transaction.atomic
def save_catalog(request, kind, data, *, key=None, expected=0, reason):
    actor = locked_actor(request)
    reason = required_reason(reason)
    if kind not in CATALOG_MODELS:
        raise ValidationError("Unbekannter Katalogbereich.")
    model, fields = CATALOG_MODELS[kind]
    obj = model.objects.select_for_update().filter(pk=key).first() if key is not None else model(key=uuid4().hex)
    if obj is None:
        raise ValidationError("Katalogeintrag nicht gefunden.")
    check_generation(obj, expected)
    before = snapshot(obj, fields) if obj.pk else {}
    apply_fields(obj, data, fields)
    if kind == "item" and obj.key == "LOCAL_CLUB":
        if not obj.is_active or not obj.required or obj.scope != "type" or obj.basis != "annual":
            raise ValidationError("Der Ortsvereinsbeitrag bleibt ein jährlicher Pflichtposten je Mitgliedschaftstyp.")
    obj.generation += 1
    checked_save(obj)
    audit(actor, kind, obj, before, snapshot(obj, fields), reason)
    return obj


def locked_draft(schedule_id, expected):
    schedule = FeeSchedule.objects.select_for_update().filter(pk=schedule_id).first()
    if schedule is None or schedule.approved_at is not None:
        raise ValidationError("Nur Entwürfe können geändert werden.")
    check_generation(schedule, expected)
    return schedule


@transaction.atomic
def create_schedule(request, year, *, reason, copy_from=None):
    actor = locked_actor(request)
    reason = required_reason(reason)
    if type(year) is not int or not 1900 <= year <= 9999:
        raise ValidationError("Ungültiges Beitragsjahr.")
    version = (FeeSchedule.objects.filter(year=year).aggregate(last=Max("version"))["last"] or 0) + 1
    schedule = FeeSchedule.objects.create(year=year, version=version, created_by=actor)
    if copy_from is not None:
        original = FeeSchedule.objects.filter(pk=copy_from).first()
        if original is None:
            raise ValidationError("Tarifvorlage nicht gefunden.")
        rows = list(original.rates.filter(scope="type", membership_type__isnull=False).order_by("pk")[:1001])
        if len(rows) > 1000:
            raise ValidationError("Zu viele Tarifpositionen.")
        for row in rows:
            row.pk = None
            row.schedule = schedule
        FeeRate.objects.bulk_create(rows)
        schedule.source_note = f"Tarifkopie aus {original.year}, Version {original.version}. Neu prüfen."
        schedule.save(update_fields=["source_note"])
    audit(actor, "schedule", schedule, {}, {"year": year, "version": version, "copy_from": copy_from}, reason)
    return schedule


@transaction.atomic
def save_schedule(request, schedule_id, expected, data, *, reason):
    actor = locked_actor(request)
    reason = required_reason(reason)
    schedule = locked_draft(schedule_id, expected)
    before = snapshot(schedule, SCHEDULE_FIELDS)
    apply_fields(schedule, data, SCHEDULE_FIELDS)
    if len(schedule.source_note) > 8000:
        raise ValidationError("Quellenhinweis zu lang.")
    schedule.generation += 1
    checked_save(schedule)
    audit(actor, "schedule", schedule, before, snapshot(schedule, SCHEDULE_FIELDS), reason)
    return schedule


def copy_item_terms(rate):
    item = rate.item
    rate.label = item.name
    rate.recipient = item.recipient
    rate.recipient_name = item.recipient.name
    rate.purpose = item.purpose
    rate.basis = item.basis
    rate.scope = "type" if rate.schedule.matrix_mode else item.scope
    rate.required, rate.option_group = item.required, item.option_group
    if rate.enabled and (not item.is_active or not item.recipient.is_active):
        raise ValidationError("Beitragsart oder Empfänger ist deaktiviert.")


@transaction.atomic
def save_rate(request, schedule_id, expected, data, *, reason, key=None):
    actor = locked_actor(request)
    reason = required_reason(reason)
    schedule = locked_draft(schedule_id, expected)
    rate = schedule.rates.filter(pk=key).first() if key is not None else FeeRate(schedule=schedule)
    if rate is None:
        raise ValidationError("Tarifposition nicht gefunden.")
    if not rate.pk and schedule.rates.count() >= 1000:
        raise ValidationError("Zu viele Tarifpositionen.")
    fields = (*RATE_FIELDS, "label", "recipient", "recipient_name", "purpose",
              "basis", "scope", "required", "option_group")
    before = snapshot(rate, fields) if rate.pk else {}
    apply_fields(rate, data, RATE_FIELDS)
    if not rate.item_id:
        raise ValidationError("Beitragsart fehlt.")
    if schedule.matrix_mode and (rate.membership_type_id is None or rate.association_group_id is not None):
        raise ValidationError("Der Tarif verwendet ausschließlich vorhandene Mitgliedschaftstypen.")
    if rate.membership_type_id and rate.membership_type.archived_at is not None:
        raise ValidationError("Archivierte Mitgliedschaftstypen können nicht tarifiert werden.")
    copy_item_terms(rate)
    checked_save(rate)
    schedule.generation += 1
    schedule.save(update_fields=["generation"])
    audit(actor, "rate", rate, before, snapshot(rate, fields) | {"schedule_id": schedule.pk}, reason)
    return rate
