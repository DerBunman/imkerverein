"""Atomic cash-book domain services (#66-cash).

Every write runs under the shared RoleControl lock plus locked account rows,
rechecks the acting account/permission, validates exact cents and chronological
non-negative balances, keeps closed periods locked and writes append-only audit
in the same transaction. Existing rows are never edited or deleted.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from uuid import UUID, uuid4

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Case, F, Sum, When
from django.utils import timezone

from accounts import role_admin
from payments.models import Payment, Refund

from . import access, selectors
from .models import (
    MAX_CENTS,
    MAX_YEAR,
    MIN_YEAR,
    CashAccount,
    CashAudit,
    CashEntry,
    CashLedgerLink,
    CashPeriodEvent,
    CashReconciliation,
    CashTransfer,
)

MAX_VOUCHER_SEQUENCE = 999999
MAX_BALANCE_MESSAGE = "Kassenbestand überschreitet den zulässigen Höchstbetrag."


@dataclass(frozen=True)
class AccountData:
    name: str
    kind: str
    description: str
    opening_on: date
    opening_cents: int
    submission_id: object
    opening_reference: str = ""


@dataclass(frozen=True)
class AccountUpdate:
    expected: int
    name: str
    description: str
    is_active: bool


@dataclass(frozen=True)
class EntryData:
    booking_date: date
    amount_cents: int
    direction: str
    category: str
    reference: str = ""
    purpose: str = ""
    counterparty: str = ""
    reason: str = ""
    submission_id: object = None
    payment: object = None
    refund: object = None


@dataclass(frozen=True)
class ReverseData:
    booking_date: date
    reason: str
    submission_id: object


@dataclass(frozen=True)
class CorrectionData:
    booking_date: date
    amount_cents: int
    direction: str
    category: str
    reference: str
    purpose: str
    counterparty: str
    reason: str
    submission_id: object


@dataclass(frozen=True)
class TransferData:
    from_account: object
    to_account: object
    booking_date: date
    amount_cents: int
    reference: str
    purpose: str
    submission_id: object


@dataclass(frozen=True)
class ReconciliationData:
    as_of_date: date
    actual_cents: int
    note: str
    submission_id: object


@dataclass(frozen=True)
class PeriodData:
    year: int
    reason: str
    submission_id: object
    preview_token: str = ""
    expected_balance_cents: object = None
    expected_close_event: object = None


def _uuid(value, label="Vorgangsreferenz"):
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        raise ValidationError(f"Ungültige {label}.") from None


def _text(value, size, label, *, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValidationError(f"Ungültige Angabe: {label}.")
    value = value.strip()
    if required and not value:
        raise ValidationError(f"Pflichtangabe fehlt: {label}.")
    if len(value) > size:
        raise ValidationError(f"Zu lange Angabe: {label}.")
    return value


def _amount(value, *, zero=False):
    minimum = 0 if zero else 1
    if type(value) is not int or not minimum <= value <= MAX_CENTS:
        raise ValidationError("Ungültiger Betrag in Cent.")
    return value


def _day(value, *, account=None):
    if type(value) is not date or value > timezone.localdate():
        raise ValidationError("Ungültiges Buchungsdatum.")
    if account is not None and value < account.opening_on:
        raise ValidationError("Buchungsdatum liegt vor dem Eröffnungsdatum des Kontos.")
    return value


def _year(value):
    if type(value) is not int or not MIN_YEAR <= value <= MAX_YEAR:
        raise ValidationError("Ungültiges Abschlussjahr.")
    return value


def _delta(direction, amount_cents):
    return amount_cents if direction == "in" else -amount_cents


def _audit(actor, action, **values):
    CashAudit.objects.create(actor=actor, action=action, reason=values.pop("reason", ""),
                             details=dict(values.pop("details", {})), **values)


def _period_state(account, year):
    event = selectors.period_states(account).get(year)
    return event.kind if event else "open"


def _require_open(account, day):
    states = selectors.period_states(account)
    closed = sorted(year for year, event in states.items()
                    if event.kind == "close" and year >= day.year)
    if day.year in closed:
        raise ValidationError(
            f"Der Zeitraum {day.year} ist für das Konto „{account.name}“ abgeschlossen und gesperrt.",
        )
    if closed:
        later = closed[0]
        raise ValidationError(
            f"Das Jahr {later} ist für das Konto „{account.name}“ abgeschlossen; "
            f"Buchungen in {day.year} sind gesperrt. Bitte spätere Abschlüsse zuerst wiedereröffnen.",
        )


def _event_id(value):
    if type(value) is int and value > 0:
        return value
    if isinstance(value, str) and value.strip().isdecimal():
        number = int(value.strip())
        if number > 0:
            return number
    raise ValidationError("Ungültige Abschlussreferenz. Bitte frische Vorschau verwenden.")


def _balance_as_of(account, as_of=None):
    entries = CashEntry.objects.filter(account=account)
    if as_of is not None:
        entries = entries.filter(booking_date__lte=as_of)
    delta = entries.aggregate(delta=Sum(Case(
        When(direction="in", then=F("amount_cents")),
        default=-F("amount_cents"),
        output_field=models.BigIntegerField(),
    )))["delta"] or 0
    balance = account.opening_cents + delta
    if balance < 0:
        raise ValidationError("Der Kassenbestand ist negativ; Datenintegrität prüfen.")
    if balance > MAX_CENTS:
        raise ValidationError(MAX_BALANCE_MESSAGE)
    return balance


def _ensure_chronology(account, extras):
    """Reject negative/max balances in the shared canonical daily order."""
    rows = CashEntry.objects.filter(account=account).values(
        "booking_date", "direction",
    ).annotate(total=Sum("amount_cents"))
    daily = defaultdict(lambda: [0, 0])
    for row in rows:
        index = 0 if row["direction"] == "in" else 1
        daily[row["booking_date"]][index] += row["total"] or 0
    for day, delta in extras:
        if delta >= 0:
            daily[day][0] += delta
        else:
            daily[day][1] += -delta
    running = account.opening_cents
    for day in sorted(daily):
        if day < account.opening_on:
            raise ValidationError("Buchung liegt vor dem Eröffnungsdatum des Kontos.")
        incoming, outgoing = daily[day]
        running += incoming
        if running > MAX_CENTS:
            raise ValidationError(
                f"Die Buchung würde den Bestand des Kontos „{account.name}“ am {day:%d.%m.%Y} "
                f"über den zulässigen Höchstbetrag hinaus erhöhen.",
            )
        running -= outgoing
        if running < 0:
            raise ValidationError(
                f"Die Buchung würde den Bestand des Kontos „{account.name}“ am {day:%d.%m.%Y} negativ machen.",
            )
    return running


def _next_voucher_number(year):
    prefix = f"KB-{year}-"
    last = CashEntry.objects.filter(voucher_number__startswith=prefix).order_by(
        "-voucher_number",
    ).values_list("voucher_number", flat=True).first()
    sequence = 1
    if last:
        suffix = last.removeprefix(prefix)
        if not suffix.isdecimal():
            raise ValidationError("Ungültige vorhandene Belegnummernfolge.")
        sequence = int(suffix) + 1
    if sequence > MAX_VOUCHER_SEQUENCE:
        raise ValidationError("Belegnummernbereich für dieses Jahr ausgeschöpft.")
    return f"{prefix}{sequence:06d}"


def _locked_accounts(*ids):
    return list(CashAccount.objects.select_for_update().filter(pk__in=ids).order_by("pk"))


def _entry_values(entry):
    return {
        "account_id": entry.account_id, "booking_date": entry.booking_date,
        "amount_cents": entry.amount_cents, "direction": entry.direction,
        "category": entry.category, "reference": entry.reference, "purpose": entry.purpose,
        "counterparty": entry.counterparty, "payment_id": entry.payment_id,
        "refund_id": entry.refund_id, "reason": entry.reason,
        "transfer_id": entry.transfer_id, "reversal_of_id": entry.reversal_of_id,
        "corrects_id": entry.corrects_id,
    }


def _same_entry(entry, values):
    if any(getattr(entry, key) != value for key, value in values.items()):
        raise ValidationError("Vorgangsreferenz wurde bereits mit anderen Angaben verwendet.")
    return entry


def _replay_entry(submission_id, values):
    existing = CashEntry.objects.filter(submission_id=submission_id).first()
    return _same_entry(existing, values) if existing else None


def _link_payment(payment, amount_cents, direction, category):
    if category == "ledger_payment":
        if payment is None or not isinstance(payment, Payment) or payment.method not in {"bank", "cash"}:
            raise ValidationError("Für eine Ledger-Zuordnung bitte eine manuelle Zahlung auswählen.")
        if direction != "in" or payment.amount_cents != amount_cents:
            raise ValidationError("Die Ledger-Zuordnung muss Betrag und Richtung des Zahlungseingangs entsprechen.")
    elif payment is not None:
        raise ValidationError("Eine Zahlungszuordnung ist nur bei Ledger-Zahlungseingängen zulässig.")
    if category == "ledger_refund" and payment is not None:
        raise ValidationError("Für eine Rückbuchungszuordnung bitte eine Rückbuchung auswählen.")
    return payment


def _validate_ledger_refund(refund, amount_cents, direction, category):
    if category == "ledger_refund":
        if not isinstance(refund, Refund) or refund.payment.method not in {"bank", "cash"}:
            raise ValidationError("Für eine Ledger-Zuordnung bitte eine manuelle Rückbuchung auswählen.")
        if direction != "out" or refund.amount_cents != amount_cents:
            raise ValidationError("Die Ledger-Zuordnung muss Betrag und Richtung der Rückbuchung entsprechen.")
    elif refund is not None:
        raise ValidationError("Eine Rückbuchungszuordnung ist nur bei Ledger-Rückbuchungen zulässig.")
    return refund


def _check_ledger_link_available(payment, refund, booking_date):
    if payment is not None:
        if CashLedgerLink.objects.filter(payment=payment, released_by__isnull=True).exists():
            raise ValidationError("Diese Ledger-Zahlung ist bereits einem Kassenbeleg zugeordnet.")
        if CashLedgerLink.objects.filter(
            payment=payment, released_by__isnull=False,
            released_by__booking_date__gt=booking_date,
        ).exists():
            raise ValidationError("Eine Neuzuordnung darf nicht vor dem Storno-Buchungsdatum liegen.")
    if refund is not None:
        if CashLedgerLink.objects.filter(refund=refund, released_by__isnull=True).exists():
            raise ValidationError("Diese Ledger-Rückbuchung ist bereits einem Kassenbeleg zugeordnet.")
        if CashLedgerLink.objects.filter(
            refund=refund, released_by__isnull=False,
            released_by__booking_date__gt=booking_date,
        ).exists():
            raise ValidationError("Eine Neuzuordnung darf nicht vor dem Storno-Buchungsdatum liegen.")


def _create_entry(actor, account, **values):
    return CashEntry.objects.create(
        account=account, actor=actor, voucher_number=_next_voucher_number(values["booking_date"].year),
        **values,
    )


@transaction.atomic
def create_account(request, data: AccountData):
    role_admin.lock_control()
    actor, _ = access.require_manage(request)
    submission = _uuid(data.submission_id)
    name = _text(data.name, 120, "Kontobezeichnung", required=True)
    description = _text(data.description, 500, "Beschreibung")
    if data.kind not in {"bank", "cash"}:
        raise ValidationError("Unbekannte Kontoart.")
    kind = data.kind
    opening_on = _day(data.opening_on)
    opening_cents = _amount(data.opening_cents, zero=True)
    opening_reference = _text(data.opening_reference, 160, "Belegnachweis", required=True)
    values = {
        "name": name, "kind": kind, "description": description,
        "opening_on": opening_on, "opening_cents": opening_cents,
        "opening_reference": opening_reference,
    }
    existing = CashAccount.objects.filter(submission_id=submission).first()
    if existing:
        immutable = {
            "kind": kind, "opening_on": opening_on, "opening_cents": opening_cents,
            "opening_reference": opening_reference,
        }
        if any(getattr(existing, key) != value for key, value in immutable.items()):
            raise ValidationError("Vorgangsreferenz wurde bereits mit anderen Angaben verwendet.")
        return existing
    if CashAccount.objects.filter(name__iexact=name).exists():
        raise ValidationError("Ein Kassenkonto mit dieser Bezeichnung besteht bereits.")
    account = CashAccount.objects.create(
        **values, submission_id=submission, created_by=actor, revision=0,
    )
    _audit(actor, "account_create", account=account, details={
        "name": name, "kind": kind, "opening_on": opening_on.isoformat(),
        "opening_cents": opening_cents, "opening_reference": opening_reference,
    })
    return account


@transaction.atomic
def update_account(request, account, data: AccountUpdate):
    role_admin.lock_control()
    actor, _ = access.require_manage(request)
    account = CashAccount.objects.select_for_update().get(pk=account.pk)
    if type(data.expected) is not int or data.expected != account.revision:
        raise ValidationError("Das Konto wurde inzwischen geändert. Bitte neu laden.")
    name = _text(data.name, 120, "Kontobezeichnung", required=True)
    description = _text(data.description, 500, "Beschreibung")
    is_active = data.is_active
    if type(is_active) is not bool:
        raise ValidationError("Ungültiger Aktivstatus.")
    if CashAccount.objects.filter(name__iexact=name).exclude(pk=account.pk).exists():
        raise ValidationError("Ein Kassenkonto mit dieser Bezeichnung besteht bereits.")
    before = {"name": account.name, "description": account.description, "is_active": account.is_active}
    after = {"name": name, "description": description, "is_active": is_active}
    if before != after:
        account.name, account.description, account.is_active = name, description, is_active
        account.revision += 1
        account.save(update_fields=["name", "description", "is_active", "revision", "updated_at"])
        _audit(actor, "account_update", account=account, details={"before": before, "after": after})
    return account


@transaction.atomic
def book_entry(request, account, data: EntryData):
    role_admin.lock_control()
    actor, _ = access.require_manage(request)
    submission = _uuid(data.submission_id)
    booking_date = _day(data.booking_date)
    amount_cents = _amount(data.amount_cents)
    category, direction = data.category, data.direction
    if category not in {"income", "expense", "ledger_payment", "ledger_refund"}:
        raise ValidationError("Unzulässige Kategorie für eine manuelle Buchung.")
    if category in {"income", "ledger_payment"}:
        if direction != "in":
            raise ValidationError("Einnahmen und Ledger-Zahlungen müssen als Eingang gebucht werden.")
    elif direction != "out":
        raise ValidationError("Ausgaben und Ledger-Rückbuchungen müssen als Ausgang gebucht werden.")
    reference = _text(data.reference, 160, "Belegreferenz")
    purpose = _text(data.purpose, 300, "Verwendungszweck", required=True)
    counterparty = _text(data.counterparty, 180, "Zahler/Empfänger")
    reason = _text(data.reason, 300, "Grund")
    payment = _link_payment(data.payment, amount_cents, direction, category)
    refund = _validate_ledger_refund(data.refund, amount_cents, direction, category)
    values = {
        "account_id": account.pk, "booking_date": booking_date, "amount_cents": amount_cents,
        "direction": direction, "category": category, "reference": reference,
        "purpose": purpose, "counterparty": counterparty, "payment_id": payment.pk if payment else None,
        "refund_id": refund.pk if refund else None, "reason": reason,
        "transfer_id": None, "reversal_of_id": None, "corrects_id": None,
    }
    replay = _replay_entry(submission, values)
    if replay:
        return replay
    (account,) = _locked_accounts(account.pk,)
    _day(booking_date, account=account)
    if not account.is_active:
        raise ValidationError("Das Konto ist deaktiviert; neue Buchungen sind gesperrt.")
    _require_open(account, booking_date)
    _check_ledger_link_available(payment, refund, booking_date)
    _ensure_chronology(account, [(booking_date, _delta(direction, amount_cents))])
    entry = _create_entry(
        actor, account, booking_date=booking_date, amount_cents=amount_cents, direction=direction,
        category=category, reference=reference, purpose=purpose, counterparty=counterparty,
        reason=reason, submission_id=submission, payment=payment, refund=refund,
        transfer=None, reversal_of=None, corrects=None,
    )
    _audit(actor, "entry_create", account=account, entry=entry, details={
        "voucher_number": entry.voucher_number, "booking_date": booking_date.isoformat(),
        "amount_cents": amount_cents, "direction": direction, "category": category,
        "payment_id": payment.pk if payment else None, "refund_id": refund.pk if refund else None,
    })
    return entry


@transaction.atomic
def reverse_entry(request, entry, data: ReverseData):
    role_admin.lock_control()
    actor, _ = access.require_manage(request)
    submission = _uuid(data.submission_id)
    booking_date = _day(data.booking_date)
    reason = _text(data.reason, 300, "Storno-Grund", required=True)
    original = CashEntry.objects.select_related("account").get(pk=entry.pk)
    if original.category in {"transfer", "reversal"}:
        raise ValidationError("Umbuchungen werden als Ganzes storniert; Stornos können nicht storniert werden.")
    values = {
        "account_id": original.account_id, "booking_date": booking_date,
        "amount_cents": original.amount_cents,
        "direction": "out" if original.direction == "in" else "in",
        "category": "reversal", "reference": original.reference,
        "purpose": f"Storno: {original.purpose}"[:300], "counterparty": original.counterparty,
        "payment_id": None, "refund_id": None, "reason": reason,
        "transfer_id": None, "reversal_of_id": original.pk, "corrects_id": None,
    }
    replay = _replay_entry(submission, values)
    if replay:
        return replay
    if booking_date < original.booking_date:
        raise ValidationError("Storno-Datum darf nicht vor dem Originalbuchungsdatum liegen.")
    if CashEntry.objects.filter(reversal_of=original).exists():
        raise ValidationError("Dieser Beleg wurde bereits storniert.")
    (account,) = _locked_accounts(original.account_id)
    _day(booking_date, account=account)
    if not account.is_active:
        raise ValidationError("Das Konto ist deaktiviert; neue Buchungen sind gesperrt.")
    _require_open(account, booking_date)
    _ensure_chronology(account, [(booking_date, _delta(values["direction"], original.amount_cents))])
    reversal = _create_entry(
        actor, account, booking_date=booking_date, amount_cents=original.amount_cents,
        direction=values["direction"], category="reversal", reference=values["reference"],
        purpose=values["purpose"], counterparty=values["counterparty"], reason=reason,
        submission_id=submission, reversal_of=original, transfer=None, corrects=None,
        payment=None, refund=None,
    )
    link = CashLedgerLink.objects.filter(entry=original, released_by__isnull=True).first()
    if link is not None:
        released = CashLedgerLink.objects.release_for_reversal(link.pk, reversal.pk)
        if released != 1:
            raise ValidationError("Ledger-Verknüpfung konnte nicht freigegeben werden.")
    _audit(actor, "entry_reverse", account=account, entry=reversal, reason=reason, details={
        "original_voucher": original.voucher_number, "voucher_number": reversal.voucher_number,
        "amount_cents": original.amount_cents, "booking_date": booking_date.isoformat(),
    })
    return reversal


@transaction.atomic
def correct_entry(request, entry, data: CorrectionData):
    role_admin.lock_control()
    actor, _ = access.require_manage(request)
    submission = _uuid(data.submission_id)
    booking_date = _day(data.booking_date)
    amount_cents = _amount(data.amount_cents)
    category, direction = data.category, data.direction
    if category not in {"income", "expense"}:
        raise ValidationError("Korrekturen ersetzen nur sonstige Einnahmen oder Ausgaben.")
    if category == "income" and direction != "in" or category == "expense" and direction != "out":
        raise ValidationError("Richtung passt nicht zur Kategorie.")
    reference = _text(data.reference, 160, "Belegreferenz")
    purpose = _text(data.purpose, 300, "Verwendungszweck", required=True)
    counterparty = _text(data.counterparty, 180, "Zahler/Empfänger")
    reason = _text(data.reason, 300, "Korrekturgrund", required=True)
    original = CashEntry.objects.select_related("account").get(pk=entry.pk)
    if original.category not in {"income", "expense"}:
        raise ValidationError("Nur sonstige Einnahmen oder Ausgaben können korrigiert werden.")
    existing_replacement = CashEntry.objects.filter(submission_id=submission).first()
    expected = {
        "account_id": original.account_id, "booking_date": booking_date, "amount_cents": amount_cents,
        "direction": direction, "category": category, "reference": reference,
        "purpose": purpose, "counterparty": counterparty, "payment_id": None, "refund_id": None,
        "reason": reason, "transfer_id": None, "reversal_of_id": None, "corrects_id": original.pk,
    }
    if existing_replacement:
        replacement = _same_entry(existing_replacement, expected)
        return replacement, original.reversed_by
    if CashEntry.objects.filter(reversal_of=original).exists():
        raise ValidationError("Dieser Beleg wurde bereits storniert oder korrigiert.")
    if booking_date < original.booking_date:
        raise ValidationError("Korrektur-Datum darf nicht vor dem Originalbuchungsdatum liegen.")
    (account,) = _locked_accounts(original.account_id)
    _day(booking_date, account=account)
    if not account.is_active:
        raise ValidationError("Das Konto ist deaktiviert; neue Buchungen sind gesperrt.")
    _require_open(account, booking_date)
    reversal_delta = -_delta(original.direction, original.amount_cents)
    replacement_delta = _delta(direction, amount_cents)
    _ensure_chronology(account, [(booking_date, reversal_delta), (booking_date, replacement_delta)])
    reversal = _create_entry(
        actor, account, booking_date=booking_date, amount_cents=original.amount_cents,
        direction="out" if original.direction == "in" else "in", category="reversal",
        reference=original.reference, purpose=f"Storno: {original.purpose}"[:300],
        counterparty=original.counterparty, reason=reason, submission_id=uuid4(),
        reversal_of=original, transfer=None, corrects=None, payment=None, refund=None,
    )
    replacement = _create_entry(
        actor, account, booking_date=booking_date, amount_cents=amount_cents,
        direction=direction, category=category, reference=reference, purpose=purpose,
        counterparty=counterparty, reason=reason, submission_id=submission, corrects=original,
        reversal_of=None, transfer=None, payment=None, refund=None,
    )
    _audit(actor, "entry_correct", account=account, entry=replacement, reason=reason, details={
        "original_voucher": original.voucher_number,
        "reversal_voucher": reversal.voucher_number, "replacement_voucher": replacement.voucher_number,
        "amount_cents": amount_cents, "booking_date": booking_date.isoformat(),
    })
    return replacement, reversal


@transaction.atomic
def create_transfer(request, data: TransferData):
    role_admin.lock_control()
    actor, _ = access.require_manage(request)
    submission = _uuid(data.submission_id)
    booking_date = _day(data.booking_date)
    amount_cents = _amount(data.amount_cents)
    reference = _text(data.reference, 160, "Belegreferenz")
    purpose = _text(data.purpose, 300, "Verwendungszweck", required=True)
    from_account, to_account = data.from_account, data.to_account
    if from_account.pk == to_account.pk:
        raise ValidationError("Umbuchungen benötigen zwei unterschiedliche Konten.")
    existing = CashTransfer.objects.filter(submission_id=submission).first()
    values = {
        "from_account_id": from_account.pk, "to_account_id": to_account.pk,
        "booking_date": booking_date, "amount_cents": amount_cents, "reference": reference,
        "purpose": purpose, "reason": "", "reversal_of_id": None,
    }
    if existing:
        if any(getattr(existing, key) != value for key, value in values.items()):
            raise ValidationError("Vorgangsreferenz wurde bereits mit anderen Angaben verwendet.")
        return existing
    locked = {account.pk: account for account in _locked_accounts(from_account.pk, to_account.pk)}
    source, target = locked[from_account.pk], locked[to_account.pk]
    for account in (source, target):
        _day(booking_date, account=account)
        if not account.is_active:
            raise ValidationError("Beide Konten müssen für eine Umbuchung aktiv sein.")
        _require_open(account, booking_date)
    _ensure_chronology(source, [(booking_date, -amount_cents)])
    _ensure_chronology(target, [(booking_date, amount_cents)])
    transfer = CashTransfer.objects.create(
        **values, submission_id=submission, actor=actor,
    )
    out_entry = _create_entry(
        actor, source, booking_date=booking_date, amount_cents=amount_cents, direction="out",
        category="transfer", reference=reference, purpose=purpose, counterparty=target.name,
        reason="", submission_id=uuid4(), transfer=transfer, payment=None, refund=None,
        reversal_of=None, corrects=None,
    )
    in_entry = _create_entry(
        actor, target, booking_date=booking_date, amount_cents=amount_cents, direction="in",
        category="transfer", reference=reference, purpose=purpose, counterparty=source.name,
        reason="", submission_id=uuid4(), transfer=transfer, payment=None, refund=None,
        reversal_of=None, corrects=None,
    )
    for account, entry in ((source, out_entry), (target, in_entry)):
        _audit(actor, "transfer_create", account=account, entry=entry, transfer=transfer, details={
            "from_account": source.name, "to_account": target.name, "amount_cents": amount_cents,
            "booking_date": booking_date.isoformat(), "voucher_number": entry.voucher_number,
        })
    return transfer


@transaction.atomic
def reverse_transfer(request, transfer, data: ReverseData):
    role_admin.lock_control()
    actor, _ = access.require_manage(request)
    submission = _uuid(data.submission_id)
    booking_date = _day(data.booking_date)
    reason = _text(data.reason, 300, "Storno-Grund", required=True)
    original = CashTransfer.objects.select_related("from_account", "to_account").get(pk=transfer.pk)
    if original.reversal_of_id is not None:
        raise ValidationError("Ein Umbuchungsstorno kann nicht erneut storniert werden.")
    values = {
        "from_account_id": original.to_account_id, "to_account_id": original.from_account_id,
        "booking_date": booking_date, "amount_cents": original.amount_cents,
        "reference": original.reference, "purpose": f"Storno: {original.purpose}"[:300],
        "reason": reason, "reversal_of_id": original.pk,
    }
    existing = CashTransfer.objects.filter(submission_id=submission).first()
    if existing:
        if any(getattr(existing, key) != value for key, value in values.items()):
            raise ValidationError("Vorgangsreferenz wurde bereits mit anderen Angaben verwendet.")
        return existing
    if CashTransfer.objects.filter(reversal_of=original).exists():
        raise ValidationError("Diese Umbuchung wurde bereits storniert.")
    if booking_date < original.booking_date:
        raise ValidationError("Storno-Datum darf nicht vor dem Originalbuchungsdatum liegen.")
    locked = {account.pk: account for account in _locked_accounts(original.from_account_id, original.to_account_id)}
    source, target = locked[original.to_account_id], locked[original.from_account_id]
    for account in (source, target):
        _day(booking_date, account=account)
        if not account.is_active:
            raise ValidationError("Beide Konten müssen für ein Storno aktiv sein.")
        _require_open(account, booking_date)
    _ensure_chronology(source, [(booking_date, -original.amount_cents)])
    _ensure_chronology(target, [(booking_date, original.amount_cents)])
    reversal = CashTransfer.objects.create(**values, submission_id=submission, actor=actor)
    out_entry = _create_entry(
        actor, source, booking_date=booking_date, amount_cents=original.amount_cents, direction="out",
        category="transfer", reference=values["reference"], purpose=values["purpose"],
        counterparty=target.name, reason=reason, submission_id=uuid4(), transfer=reversal,
        payment=None, refund=None, reversal_of=None, corrects=None,
    )
    in_entry = _create_entry(
        actor, target, booking_date=booking_date, amount_cents=original.amount_cents, direction="in",
        category="transfer", reference=values["reference"], purpose=values["purpose"],
        counterparty=source.name, reason=reason, submission_id=uuid4(), transfer=reversal,
        payment=None, refund=None, reversal_of=None, corrects=None,
    )
    for account, entry in ((source, out_entry), (target, in_entry)):
        _audit(actor, "transfer_reverse", account=account, entry=entry, transfer=reversal,
               reason=reason, details={
                   "original_transfer": str(original.pk), "amount_cents": original.amount_cents,
                   "booking_date": booking_date.isoformat(), "voucher_number": entry.voucher_number,
               })
    return reversal


@transaction.atomic
def record_reconciliation(request, account, data: ReconciliationData):
    role_admin.lock_control()
    actor, _ = access.require_manage(request)
    submission = _uuid(data.submission_id)
    as_of_date = _day(data.as_of_date)
    actual_cents = _amount(data.actual_cents, zero=True)
    note = _text(data.note, 300, "Abgleichhinweis", required=True)
    existing = CashReconciliation.objects.filter(submission_id=submission).first()
    if existing:
        values = {
            "account_id": account.pk, "as_of_date": as_of_date, "actual_balance_cents": actual_cents,
            "note": note,
        }
        if any(getattr(existing, key) != value for key, value in values.items()):
            raise ValidationError("Vorgangsreferenz wurde bereits mit anderen Angaben verwendet.")
        return existing
    (account,) = _locked_accounts(account.pk)
    _day(as_of_date, account=account)
    book = _balance_as_of(account, as_of_date)
    difference = actual_cents - book
    reconciliation = CashReconciliation.objects.create(
        account=account, as_of_date=as_of_date, book_balance_cents=book,
        actual_balance_cents=actual_cents, difference_cents=difference, note=note,
        submission_id=submission, actor=actor,
    )
    _audit(actor, "reconcile", account=account, details={
        "as_of_date": as_of_date.isoformat(), "book_balance_cents": book,
        "actual_balance_cents": actual_cents, "difference_cents": difference,
    })
    return reconciliation


@transaction.atomic
def close_period(request, account, data: PeriodData):
    role_admin.lock_control()
    actor, _ = access.require_manage(request)
    submission = _uuid(data.submission_id)
    year = _year(data.year)
    reason = _text(data.reason, 300, "Abschlusshinweis")
    existing = CashPeriodEvent.objects.filter(submission_id=submission).first()
    if existing:
        values = {
            "account_id": account.pk, "year": year, "kind": "close", "reason": reason,
            "reopens_id": None,
        }
        if any(getattr(existing, key) != value for key, value in values.items()):
            raise ValidationError("Vorgangsreferenz wurde bereits mit anderen Angaben verwendet.")
        return existing
    (account,) = _locked_accounts(account.pk)
    if year < account.opening_on.year:
        raise ValidationError("Abschlussjahr liegt vor dem Eröffnungsjahr des Kontos.")
    if year > timezone.localdate().year:
        raise ValidationError("Ein zukünftiges Abschlussjahr kann nicht abgeschlossen werden.")
    if _period_state(account, year) == "close":
        raise ValidationError("Dieser Zeitraum ist bereits abgeschlossen.")
    try:
        preview = selectors.close_preview(account, year)
    except ValueError as error:
        raise ValidationError(str(error)) from None
    if not selectors.close_preview_matches(
        preview, data.preview_token, data.expected_balance_cents,
    ):
        raise ValidationError(
            "Die Abschlussvorschau ist nicht mehr aktuell. Bitte den frischen Stand prüfen "
            "und erneut bestätigen.",
        )
    balance = preview["closing_cents"]
    event = CashPeriodEvent.objects.create(
        account=account, year=year, kind="close", balance_cents=balance, reason=reason,
        submission_id=submission, actor=actor, reopens=None,
    )
    _audit(actor, "period_close", account=account, reason=reason, details={
        "year": year, "balance_cents": balance,
    })
    return event


@transaction.atomic
def reopen_period(request, account, data: PeriodData):
    role_admin.lock_control()
    actor, _ = access.require_manage(request)
    submission = _uuid(data.submission_id)
    year = _year(data.year)
    reason = _text(data.reason, 300, "Wiedereröffnungsgrund", required=True)
    expected_event = _event_id(data.expected_close_event)
    existing = CashPeriodEvent.objects.filter(submission_id=submission).first()
    if existing:
        values = {
            "account_id": account.pk, "year": year, "kind": "reopen", "reason": reason,
            "reopens_id": expected_event,
        }
        if any(getattr(existing, key) != value for key, value in values.items()):
            raise ValidationError("Vorgangsreferenz wurde bereits mit anderen Angaben verwendet.")
        return existing
    (account,) = _locked_accounts(account.pk)
    states = selectors.period_states(account)
    current = states.get(year)
    if current is None or current.kind != "close":
        raise ValidationError("Dieser Zeitraum ist nicht abgeschlossen.")
    if any(event.kind == "close" and closed_year > year for closed_year, event in states.items()):
        raise ValidationError("Spätere abgeschlossene Jahre müssen zuerst wiedereröffnet werden.")
    if current.pk != expected_event:
        raise ValidationError(
            "Der Abschlussstand wurde inzwischen geändert. Bitte den aktuellen Abschluss neu laden.",
        )
    event = CashPeriodEvent.objects.create(
        account=account, year=year, kind="reopen", balance_cents=None, reason=reason,
        submission_id=submission, actor=actor, reopens=current,
    )
    _audit(actor, "period_reopen", account=account, reason=reason, details={
        "year": year, "reopens_event_id": current.pk,
    })
    return event
