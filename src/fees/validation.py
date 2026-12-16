"""Check draft readiness for the separate #93 approval workflow."""

from dataclasses import dataclass

from django.db.models import Q

from members.models import Membership, MembershipType, MembershipTypeVersion
from members.selectors import effective_periods

from .calculation import known_amounts
from .models import AssociationFeeGroup, FeeItem, MemberFeeGroup


@dataclass(frozen=True)
class ReadinessIssue:
    message: str
    type_key: str | None = None


def required_scopes(schedule):
    types = MembershipType.objects.filter(is_active=True)
    groups = AssociationFeeGroup.objects.none() if schedule.matrix_mode else AssociationFeeGroup.objects.filter(is_active=True)
    if schedule.reporting_date:
        current = effective_periods(Membership.objects.all(), schedule.reporting_date)
        types = MembershipType.objects.filter(Q(is_active=True) | Q(pk__in=current.values("membership_type_id")))
        if not schedule.matrix_mode:
            assigned = effective_periods(MemberFeeGroup.objects.all(), schedule.reporting_date)
            groups = AssociationFeeGroup.objects.filter(Q(is_active=True) | Q(pk__in=assigned.values("group_id")))
    return {"type": dict(types.values_list("pk", "name")), "group": dict(groups.values_list("pk", "name"))}


def rate_scope_id(rate):
    return rate.membership_type_id if rate.scope == "type" else rate.association_group_id


def validate_rates(items, rates, scopes, *, matrix_mode=False):
    errors = []
    by_key = {(rate.item_id, rate.scope, rate_scope_id(rate)): rate for rate in rates}
    for item in items:
        if not item.recipient.is_active:
            errors.append(f"{item.name}: Empfänger deaktiviert.")
        if not item.required:
            continue
        scope = "type" if matrix_mode else item.scope
        for key, label in scopes[scope].items():
            rate = by_key.get((item.pk, scope, key))
            if rate is None or not rate.enabled:
                errors.append(f"{item.name} / {label}: Pflichtposition fehlt.")
    for rate in rates:
        if not rate.enabled:
            continue
        item = rate.item
        if not item.is_active or not item.recipient.is_active or rate_scope_id(rate) not in scopes[rate.scope]:
            errors.append(f"{rate.label}: ungültiger oder deaktivierter Geltungsbereich.")
        scope = "type" if matrix_mode else item.scope
        label = f"{rate.label} / {scopes[rate.scope].get(rate_scope_id(rate), 'Unbekannt')}"
        terms = (item.name, item.recipient_id, item.recipient.name, item.purpose,
                 item.basis, scope, item.required, item.option_group)
        snapshot = (rate.label, rate.recipient_id, rate.recipient_name, rate.purpose,
                    rate.basis, rate.scope, rate.required, rate.option_group)
        if terms != snapshot:
            errors.append(f"{label}: Katalogdaten wurden geändert; Tarifposition erneut prüfen.")
        if not known_amounts(rate):
            errors.append(f"{label}: Betrag ungeklärt.")
        if not rate.source_note.strip():
            errors.append(f"{label}: Quelle fehlt.")
    return errors


def exemption_issues(schedule, rates, type_ids):
    if not schedule.reporting_date:
        return []
    versions = effective_periods(MembershipTypeVersion.objects.filter(
        approved_at__isnull=False, membership_type_id__in=type_ids,
    ), schedule.reporting_date).values_list("membership_type_id", "local_fee_exempt")
    flags = dict(versions)
    errors = []
    for rate in rates:
        if not rate.enabled or rate.item.key != "LOCAL_CLUB":
            continue
        flag = flags.get(rate.membership_type_id)
        kind = rate.membership_type
        label = f"{rate.label} / {kind.name}" if kind else rate.label
        day = schedule.reporting_date.strftime("%d.%m.%Y")
        if flag is None:
            if rate.membership_type_id not in flags:
                reason = "Keine gespeicherte, am Stichtag gültige Typregel vorhanden."
            else:
                reason = "Die gültige Typregel legt die Ortsvereinsbefreiung nicht fest."
            message = f"{label}: Befreiungsregel ungeklärt (Stichtag {day}). {reason}"
        elif flag and rate.annual_cents != 0:
            message = (
                f"{label}: Tarif widerspricht Ortsvereinsbefreiung (Stichtag {day}). "
                "Die gültige Typregel verlangt eine Befreiung; in der Beitragsmatrix 0,00 € eintragen."
            )
        else:
            continue
        errors.append(ReadinessIssue(message, kind.key if kind else None))
    return errors


def readiness_issues(schedule):
    errors = []
    if not all((schedule.reporting_date, schedule.due_date, schedule.late_report_deadline)):
        errors.append("Stichtag, Fälligkeit und Nachmeldefrist fehlen.")
    elif schedule.due_date < schedule.reporting_date or schedule.late_report_deadline < schedule.reporting_date:
        errors.append("Fälligkeit und Nachmeldefrist dürfen nicht vor dem Stichtag liegen.")
    if not schedule.source_note.strip() or not schedule.decision.strip():
        errors.append("Quelle und Beschluss fehlen.")
    scopes = required_scopes(schedule)
    items = list(FeeItem.objects.filter(is_active=True).select_related("recipient")[:1001])
    if len(items) > 1000 or (schedule.matrix_mode and len(items) * len(scopes["type"]) > 1000):
        return [ReadinessIssue(message) for message in [*errors, "Zu viele Tarifpositionen."]]
    queryset = schedule.rates.all()
    if schedule.matrix_mode:
        queryset = queryset.filter(scope="type", membership_type__isnull=False)
    rates = list(queryset.select_related("item__recipient", "membership_type").order_by("pk")[:1001])
    if len(rates) > 1000:
        return [ReadinessIssue(message) for message in [*errors, "Zu viele Tarifpositionen."]]
    if schedule.matrix_mode and not scopes["type"]:
        errors.append("Keine Mitgliedschaftstypen verfügbar.")
    if not any(item.key == "LOCAL_CLUB" for item in items):
        errors.append("Ortsvereinsbeitrag fehlt.")
    errors.extend(validate_rates(items, rates, scopes, matrix_mode=schedule.matrix_mode))
    return [
        *(ReadinessIssue(message) for message in errors),
        *exemption_issues(schedule, rates, scopes["type"]),
    ]


def readiness_errors(schedule):
    return [issue.message for issue in readiness_issues(schedule)]
