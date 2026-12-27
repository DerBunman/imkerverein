"""Complete, bounded finance export for cash audit and §14 review (#67).

CSV and XLSX share one deterministic row/column projection. Structured member
names, addresses, emails, donor names, bank coordinates, ``CashEntry.counterparty``
and raw payloads are never included. Operator-entered free text (purpose,
reference, reason/note, account and recipient names) is exported as business
data and therefore must not contain unnecessary personal data. Unknown provider
fee/net amounts are written as "unbekannt", never 0.
"""
import csv
import hashlib
import io
import re
import uuid
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date

from django import forms
from django.core.exceptions import ValidationError
from django.db import connection, models, transaction
from django.db.models import F, Q, Sum
from django.utils import timezone

from cashbook import selectors as cashbook_selectors
from cashbook.models import (
    MAX_CENTS,
    CashAccount,
    CashEntry,
    CashPeriodEvent,
    CashReconciliation,
    CashTransfer,
    FinanceExportRun,
)
from members import import_csv
from members.models import ColonyReportingYear

from . import balances
from .models import (
    Allocation,
    AllocationRelease,
    CaptureReview,
    ManualBookingDecision,
    Payment,
    PaymentMemberCorrection,
    Receivable,
    ReceivableAdjustment,
    Refund,
)

MAX_ROWS = 2000
MAX_COLUMNS = 20
MAX_CSV_BYTES = 2 * 1024 * 1024
MAX_XLSX_BYTES = 4 * 1024 * 1024
MAX_FEE_YEARS = 20
MAX_ACCOUNTS = 100
MAX_FEE_RECIPIENTS = 100
MAX_PK_DIGITS = 18
UUID_PATTERN = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
    r"|(?<![0-9a-fA-F])[0-9a-fA-F]{32}(?![0-9a-fA-F])",
)

COLUMNS = (
    "Bereich", "Datum", "Referenz", "Belegnummer", "Konto_Empfaenger", "Art",
    "Richtung_Status", "Brutto_Cent", "Gebuehr_Cent", "Netto_Cent", "Waehrung",
    "Betrag_Cent", "Spende_Cent", "Gegenkonto", "Zweck_Beschreibung", "Bezug",
    "Grund", "Akteur_ID", "Erfasst_Am", "Saldo_Cent",
)
if len(COLUMNS) > MAX_COLUMNS:
    raise RuntimeError("Finance export column allowlist exceeds the configured maximum.")


class FinanceExportForm(forms.Form):
    file_format = forms.ChoiceField(label="Dateiformat", choices=[
        ("csv", "CSV (UTF-8, Semikolon, formelgeschützt)"),
        ("xlsx", "Excel (XLSX, statisches OOXML ohne Formeln)"),
    ], initial="csv")
    year = forms.IntegerField(label="Jahr (optional)", required=False, min_value=1900, max_value=9999)
    from_date = forms.DateField(
        label="Zeitraum von (optional)", required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    to_date = forms.DateField(
        label="Zeitraum bis (optional)", required=False,
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    account = forms.ModelChoiceField(
        label="Kassenkonto (optional, nur Kassenbuch-Abschnitte)", required=False,
        queryset=CashAccount.objects.none(),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        ids = list(
            CashAccount.objects.order_by("name", "pk").values_list("pk", flat=True)[:MAX_ACCOUNTS + 1]
        )
        self.account_overflow = len(ids) > MAX_ACCOUNTS
        self.fields["account"].queryset = (
            CashAccount.objects.none() if self.account_overflow
            else CashAccount.objects.filter(pk__in=ids).order_by("name", "pk")
        )

    def clean(self):
        data = super().clean()
        if self.account_overflow:
            raise ValidationError(
                f"Mehr als {MAX_ACCOUNTS} Kassenkonten. Die Auswahl ist nicht vollständig; "
                "bitte Konten eingrenzen.",
            )
        year, start, end = data.get("year"), data.get("from_date"), data.get("to_date")
        if year and (start or end):
            raise ValidationError("Bitte entweder ein Jahr oder einen Zeitraum angeben.")
        if start and end and start > end:
            raise ValidationError("Der Zeitraumbeginn darf nicht nach dem Ende liegen.")
        today = timezone.localdate()
        if start and start > today or end and end > today:
            raise ValidationError("Der Zeitraum darf nicht in der Zukunft liegen.")
        if year and year > today.year:
            self.add_error("year", "Das Jahr darf nicht in der Zukunft liegen.")
        return data


@dataclass(frozen=True)
class ExportResult:
    content: bytes
    file_format: str
    filename: str
    row_count: int


def _export_value(value):
    if isinstance(value, uuid.UUID):
        return pseudonym_id(value)
    if isinstance(value, str) and UUID_PATTERN.search(value):
        return UUID_PATTERN.sub(lambda match: pseudonym_id(match.group(0)), value)
    return value


def _row(section, **values):
    row = {column: "" for column in COLUMNS}
    row["Bereich"] = section
    row.update({key: _export_value(value) for key, value in values.items()})
    return row


def _date(value):
    return value.isoformat() if value else ""


def _local_date(value):
    return timezone.localtime(value).date().isoformat() if value else ""


def _timestamp(value):
    return timezone.localtime(value).strftime("%Y-%m-%d %H:%M:%S") if value else ""


def pseudonym_id(value):
    """Stable, data-sparing join key for an original UUID/reference id."""
    try:
        canonical = str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        canonical = str(value)
    digest = hashlib.sha256(
        f"finance-export-id-v1:{canonical}".encode("utf-8"),
    ).hexdigest()[:16]
    return f"ID-{digest}"


def _ref(item):
    return _export_value(f"{item.source}:{item.reference}")


def _bounds(data):
    if data.get("year"):
        year = data["year"]
        return date(year, 1, 1), date(year, 12, 31)
    return data.get("from_date"), data.get("to_date")


def _cutoff(bounds):
    _start, end = bounds
    today = timezone.localdate()
    if end is None:
        return today
    return min(end, today)


def _query_bounds(bounds, cutoff):
    start, _end = bounds
    return start, cutoff


def _date_filter(queryset, field, bounds, *, fallback_created=False):
    start, end = bounds
    if not start and not end:
        return queryset
    if field == "created_at":
        if start:
            queryset = queryset.filter(created_at__date__gte=start)
        if end:
            queryset = queryset.filter(created_at__date__lte=end)
        return queryset
    primary = Q()
    if start:
        primary &= Q(**{f"{field}__gte": start})
    if end:
        primary &= Q(**{f"{field}__lte": end})
    if not fallback_created:
        return queryset.filter(primary)
    fallback = Q(**{f"{field}__isnull": True})
    if start:
        fallback &= Q(created_at__date__gte=start)
    if end:
        fallback &= Q(created_at__date__lte=end)
    return queryset.filter(primary | fallback)


def _release_date_filter(queryset, bounds):
    start, end = bounds
    if not start and not end:
        return queryset
    non_refund = Q(refund__isnull=True)
    refund_occurred = Q(refund__isnull=False, refund__occurred_on__isnull=False)
    refund_created = Q(refund__isnull=False, refund__occurred_on__isnull=True)
    if start:
        non_refund &= Q(created_at__date__gte=start)
        refund_occurred &= Q(refund__occurred_on__gte=start)
        refund_created &= Q(refund__created_at__date__gte=start)
    allocation_end = Q()
    if end:
        non_refund &= Q(created_at__date__lte=end)
        refund_occurred &= Q(refund__occurred_on__lte=end)
        refund_created &= Q(refund__created_at__date__lte=end)
        allocation_end = Q(allocation__created_at__date__lte=end)
    return queryset.filter((non_refund | refund_occurred | refund_created) & allocation_end)


def _bounded(queryset, label):
    rows = list(queryset[:MAX_ROWS + 1])
    if len(rows) > MAX_ROWS:
        raise ValidationError(
            f"{label}: maximal {MAX_ROWS} Zeilen pro Export. Bitte Jahr oder Zeitraum eingrenzen.",
        )
    return rows


def _year_bounds(bounds):
    start, end = bounds
    return (start.year if start else 1900), (end.year if end else 9999)


def _add_receivable_rows(add, bounds, cutoff):
    receivables = _bounded(
        _date_filter(
            balances.receivable_rows(Receivable.objects.all(), as_of=cutoff)
            .filter(created_at__date__lte=cutoff),
            "due_on", bounds,
        ).order_by("due_on", "pk"), "Forderungen",
    )
    for item in receivables:
        add(_row(
            "Forderung", Datum=_date(item.due_on), Referenz=_ref(item), Art="Forderung",
            Richtung_Status="offen" if item.open_cents > 0 else "ausgeglichen",
            Brutto_Cent=item.amount_cents, Waehrung=item.currency, Betrag_Cent=item.amount_cents,
            Zweck_Beschreibung=item.description, Akteur_ID=item.actor_id,
            Erfasst_Am=_timestamp(item.created_at), Saldo_Cent=item.open_cents,
        ))
    adjustments = _bounded(
        _date_filter(ReceivableAdjustment.objects.select_related("receivable"), "created_at", bounds)
        .order_by("created_at", "pk"), "Forderungskorrekturen",
    )
    for item in adjustments:
        add(_row(
            "Forderungskorrektur", Datum=_local_date(item.created_at), Referenz=_ref(item),
            Art="Forderungskorrektur", Richtung_Status="Korrektur",
            Waehrung=item.receivable.currency, Betrag_Cent=item.delta_cents,
            Bezug=_ref(item.receivable), Grund=item.reason, Akteur_ID=item.actor_id,
            Erfasst_Am=_timestamp(item.created_at),
        ))
    payments = _bounded(
        _date_filter(Payment.objects.all(), "received_on", bounds, fallback_created=True)
        .order_by(F("received_on").asc(nulls_last=True), "pk"), "Zahlungen",
    )
    for item in payments:
        add(_row(
            "Zahlung", Datum=_date(item.received_on), Referenz=_ref(item),
            Belegnummer=item.external_reference, Art=item.get_method_display(),
            Richtung_Status="Datum unbekannt" if item.received_on is None else "Zahlungseingang",
            Brutto_Cent=item.amount_cents, Gebuehr_Cent="unbekannt", Netto_Cent="unbekannt",
            Waehrung=item.currency, Betrag_Cent=item.amount_cents, Spende_Cent=item.donation_cents,
            Zweck_Beschreibung=item.reason, Akteur_ID=item.actor_id,
            Erfasst_Am=_timestamp(item.created_at),
        ))


def _release_effective_date(item):
    if item.refund_id:
        if item.refund.occurred_on:
            return _date(item.refund.occurred_on)
        return _local_date(item.refund.created_at)
    return _local_date(item.created_at)


def _add_allocation_rows(add, bounds):
    allocations = _bounded(
        _date_filter(Allocation.objects.select_related("payment", "receivable"), "created_at", bounds)
        .order_by("created_at", "pk"), "Zahlungszuordnungen",
    )
    for item in allocations:
        add(_row(
            "Zahlungszuordnung", Datum=_local_date(item.created_at), Referenz=_ref(item),
            Art="Zuordnung", Richtung_Status="Forderung", Waehrung=item.payment.currency,
            Betrag_Cent=-item.amount_cents,
            Bezug=f"{_ref(item.payment)} -> {_ref(item.receivable)}",
            Grund=item.reason, Akteur_ID=item.actor_id, Erfasst_Am=_timestamp(item.created_at),
        ))
    releases = _bounded(
        _release_date_filter(
            AllocationRelease.objects.select_related(
                "allocation__payment", "allocation__receivable", "refund",
            ), bounds,
        ).order_by("created_at", "pk"), "Zuordnungsrücknahmen",
    )
    for item in releases:
        add(_row(
            "Zuordnungsrücknahme", Datum=_release_effective_date(item), Referenz=_ref(item),
            Art="Zuordnungsrücknahme", Richtung_Status="Forderung",
            Waehrung=item.allocation.payment.currency, Betrag_Cent=item.amount_cents,
            Bezug=f"{_ref(item.allocation)} ({_ref(item.allocation.payment)} / "
                  f"{_ref(item.allocation.receivable)})",
            Grund=item.reason, Akteur_ID=item.actor_id, Erfasst_Am=_timestamp(item.created_at),
        ))
    refunds = _bounded(
        _date_filter(Refund.objects.select_related("payment"), "occurred_on", bounds, fallback_created=True)
        .order_by(F("occurred_on").asc(nulls_last=True), "pk"), "Rückbuchungen",
    )
    for item in refunds:
        add(_row(
            "Rückbuchung", Datum=_date(item.occurred_on), Referenz=_ref(item),
            Belegnummer=item.external_reference, Art=item.get_kind_display(),
            Richtung_Status="Datum unbekannt" if item.occurred_on is None else "Geldabfluss",
            Brutto_Cent=item.amount_cents, Gebuehr_Cent="unbekannt", Netto_Cent="unbekannt",
            Waehrung=item.payment.currency, Betrag_Cent=-item.amount_cents,
            Spende_Cent=-item.donation_cents, Bezug=_ref(item.payment), Grund=item.reason,
            Akteur_ID=item.actor_id, Erfasst_Am=_timestamp(item.created_at),
        ))


def _add_credit_rows(add, bounds, cutoff):
    payment_rows = balances.payment_rows(
        _date_filter(Payment.objects.all(), "received_on", bounds, fallback_created=True),
        as_of=cutoff,
    )
    credits = _bounded(
        payment_rows.filter(credit_cents__gt=0)
        .order_by(F("received_on").asc(nulls_last=True), "pk"), "Guthaben",
    )
    for item in credits:
        add(_row(
            "Guthaben", Datum=_date(item.received_on), Referenz=_ref(item),
            Art="Freies Guthaben", Richtung_Status="nicht zugeordnet", Waehrung=item.currency,
            Betrag_Cent=item.credit_cents, Bezug=_ref(item), Akteur_ID=item.actor_id,
            Erfasst_Am=_timestamp(item.created_at),
        ))
    donation_rows = _bounded(
        payment_rows.filter(donation_cents__gt=F("donation_refund_total"))
        .order_by(F("received_on").asc(nulls_last=True), "pk"), "Spendenbestand",
    )
    for item in donation_rows:
        remaining = item.donation_cents - item.donation_refund_total
        add(_row(
            "Spendenbestand", Datum=_date(item.received_on), Referenz=_ref(item),
            Art="Verbleibender Spendenanteil", Richtung_Status="nicht verrechenbar",
            Waehrung=item.currency, Betrag_Cent=remaining, Spende_Cent=remaining,
            Bezug=_ref(item), Akteur_ID=item.actor_id, Erfasst_Am=_timestamp(item.created_at),
        ))


def _candidate_pk(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdecimal() and len(value) <= MAX_PK_DIGITS:
        return int(value)
    return None


def _candidate_ref(value, payments):
    payment = payments.get(_candidate_pk(value))
    if payment is not None:
        return _ref(payment)
    return pseudonym_id(f"payment:{value}")


def _add_ledger_audit_rows(add, bounds):
    corrections = _bounded(
        _date_filter(
            PaymentMemberCorrection.objects.select_related("payment"), "created_at", bounds,
        ).order_by("created_at", "pk"), "Kontokorrekturen",
    )
    for item in corrections:
        add(_row(
            "Korrektur", Datum=_local_date(item.created_at), Referenz=item.reference,
            Art="Kontokorrektur", Richtung_Status="Zuordnung geändert",
            Bezug=_ref(item.payment), Grund=item.reason, Akteur_ID=item.actor_id,
            Erfasst_Am=_timestamp(item.created_at),
        ))
    duplicates = _bounded(
        _date_filter(
            ManualBookingDecision.objects.exclude(duplicate_reason="").select_related("payment"),
            "created_at", bounds,
        ).order_by("created_at", "pk"), "Dublettenprüfungen",
    )
    candidate_pks = {
        pk for item in duplicates for value in (item.candidate_ids or [])[:25]
        if (pk := _candidate_pk(value)) is not None
    }
    candidate_payments = Payment.objects.in_bulk(candidate_pks) if candidate_pks else {}
    for item in duplicates:
        ids = ",".join(
            _candidate_ref(value, candidate_payments)
            for value in (item.candidate_ids or [])[:25]
        )
        add(_row(
            "Dublettenpruefung", Datum=_local_date(item.created_at),
            Referenz=_ref(item.payment), Art="Geprüfter Zweitbeleg",
            Grund=item.duplicate_reason, Bezug=f"Geprüfte Belege: {ids}",
            Erfasst_Am=_timestamp(item.created_at),
        ))
    reviews = _bounded(
        _date_filter(CaptureReview.objects.all(), "created_at", bounds)
        .order_by("created_at", "pk"), "Prüffälle",
    )
    for item in reviews:
        add(_row(
            "Prueffall", Datum=_local_date(item.created_at),
            Referenz=f"{item.provider}:{item.capture_reference}", Art=item.code,
            Richtung_Status="Quarantäne", Brutto_Cent=item.amount_cents,
            Gebuehr_Cent="unbekannt", Netto_Cent="unbekannt", Waehrung=item.currency,
            Betrag_Cent=item.amount_cents, Bezug=f"Bestellung {item.order_reference}",
            Akteur_ID=item.actor_id, Erfasst_Am=_timestamp(item.created_at),
        ))


def _add_ledger_sections(add, bounds, cutoff):
    _add_receivable_rows(add, bounds, cutoff)
    _add_allocation_rows(add, bounds)
    _add_credit_rows(add, bounds, cutoff)
    _add_ledger_audit_rows(add, bounds)


def _cash_accounts(data, bounds):
    start, end = bounds
    queryset = CashAccount.objects.all()
    if end is not None:
        queryset = queryset.filter(opening_on__lte=end)
    if data.get("account") is not None:
        queryset = queryset.filter(pk=data["account"].pk)
    accounts = list(queryset.order_by("name", "pk")[:MAX_ACCOUNTS + 1])
    if len(accounts) > MAX_ACCOUNTS:
        raise ValidationError(
            f"Mehr als {MAX_ACCOUNTS} Kassenkonten. Bitte ein Konto auswählen.",
        )
    return accounts


def _cash_entries_and_before(accounts, bounds):
    start, _end = bounds
    account_ids = [account.pk for account in accounts]
    entries_query = CashEntry.objects.filter(account_id__in=account_ids).select_related(
        "account", "payment", "refund", "transfer__from_account", "transfer__to_account",
        "reversal_of", "corrects",
    )
    entries_query = _date_filter(entries_query, "booking_date", bounds).order_by(
        "account__name", "account_id", "booking_date",
        cashbook_selectors.entry_direction_rank(), "voucher_number", "id",
    )
    entries = _bounded(entries_query, "Kassenbelege")
    before = {}
    if start is not None and account_ids:
        before = {
            row["account_id"]: row["delta"] or 0
            for row in CashEntry.objects.filter(
                account_id__in=account_ids, booking_date__lt=start,
            ).values("account_id").annotate(delta=Sum(_signed_case()))
        }
    return entries, before


def _opening_states(accounts, bounds, before):
    start, end = bounds
    states = {}
    for account in accounts:
        opening_base = account.opening_cents if (start is None or account.opening_on <= start) else 0
        opening_before = opening_base + before.get(account.pk, 0)
        opened_in_range = (start is not None and start < account.opening_on
                           and (end is None or account.opening_on <= end))
        opening_initial = account.opening_cents if opened_in_range else 0
        states[account.pk] = {
            "opening_before": opening_before,
            "opening_initial": opening_initial,
            "running": opening_before + opening_initial,
            "income": 0, "expense": 0, "transfer_in": 0, "transfer_out": 0,
            "ledger_payment": 0, "ledger_refund": 0, "delta": 0,
        }
    return states


def _apply_cash_entry(item, state):
    signed = item.amount_cents if item.direction == "in" else -item.amount_cents
    state["running"] += signed
    state["delta"] += signed
    if state["running"] < 0:
        raise ValidationError("Kassenbestand ist negativ; Datenintegrität prüfen.")
    if state["running"] > MAX_CENTS:
        raise ValidationError("Kassenbestand überschreitet den zulässigen Höchstbetrag.")
    original_category = item.reversal_of.category if item.reversal_of else None
    effective = original_category if item.category == "reversal" else item.category
    if effective == "income":
        state["income"] += signed
    elif effective == "expense":
        state["expense"] -= signed
    elif effective == "transfer":
        state["transfer_in" if item.direction == "in" else "transfer_out"] += item.amount_cents
    elif effective == "ledger_payment":
        state["ledger_payment"] += signed
    elif effective == "ledger_refund":
        state["ledger_refund"] -= signed


def _entry_relation(item):
    if item.transfer_id:
        return (f"Umbuchung {pseudonym_id(item.transfer_id)}: "
                f"{item.transfer.from_account.name} -> {item.transfer.to_account.name}")
    if item.reversal_of_id:
        return f"Storno von {item.reversal_of.voucher_number}"
    if item.corrects_id:
        return f"Korrektur von {item.corrects.voucher_number}"
    if item.payment_id:
        return f"Zahlung {_ref(item.payment)}"
    if item.refund_id:
        return f"Rückbuchung {_ref(item.refund)}"
    return ""


def _entry_counterpart(item):
    if not item.transfer_id:
        return ""
    return (item.transfer.to_account.name if item.direction == "out"
            else item.transfer.from_account.name)


def _add_cash_account_rows(accounts, add):
    for account in accounts:
        add(_row(
            "Kassenkonto", Datum=_date(account.opening_on), Referenz=account.name,
            Konto_Empfaenger=account.name, Art=account.get_kind_display(),
            Richtung_Status="aktiv" if account.is_active else "deaktiviert",
            Belegnummer=account.opening_reference, Bezug=account.opening_reference,
            Waehrung="EUR", Betrag_Cent=account.opening_cents,
            Akteur_ID=account.created_by_id,
            Erfasst_Am=_timestamp(account.created_at), Saldo_Cent=account.opening_cents,
        ))


def _add_cash_entries(accounts, states, entries, add):
    running = {
        account.pk: states[account.pk]["opening_before"] + states[account.pk]["opening_initial"]
        for account in accounts
    }
    for item in entries:
        signed = item.amount_cents if item.direction == "in" else -item.amount_cents
        running[item.account_id] += signed
        add(_row(
            "Kassenbeleg", Datum=_date(item.booking_date), Referenz=item.reference,
            Belegnummer=item.voucher_number, Konto_Empfaenger=item.account.name,
            Art=item.get_category_display(),
            Richtung_Status="Eingang" if item.direction == "in" else "Ausgang",
            Brutto_Cent=item.amount_cents, Waehrung="EUR", Betrag_Cent=signed,
            Gegenkonto=_entry_counterpart(item), Zweck_Beschreibung=item.purpose,
            Bezug=_entry_relation(item), Grund=item.reason, Akteur_ID=item.actor_id,
            Erfasst_Am=_timestamp(item.created_at), Saldo_Cent=running[item.account_id],
        ))


def _add_cash_balances(accounts, states, bounds, add):
    start, end = bounds
    opening_date = _date(start) if start is not None else None
    balance_date = _date(end) if end is not None else ""
    open_period_note = "Offenes Ende" if end is None else ""
    for account in accounts:
        state = states[account.pk]
        closing = state["opening_before"] + state["opening_initial"] + state["delta"]
        if closing < 0:
            raise ValidationError("Kassenbestand ist negativ; Datenintegrität prüfen.")
        if closing > MAX_CENTS:
            raise ValidationError("Kassenbestand überschreitet den zulässigen Höchstbetrag.")
        state["closing"] = closing
        base = {"Konto_Empfaenger": account.name, "Waehrung": "EUR"}
        add(_row("Kassenbestand", Art="Anfangsbestand", **base,
                 Datum=opening_date or _date(account.opening_on),
                 Betrag_Cent=state["opening_before"],
                 Saldo_Cent=state["opening_before"], Bezug=open_period_note))
        if state["opening_initial"]:
            add(_row("Kassenbestand", Art="Eröffnungsbestand", **base,
                     Datum=_date(account.opening_on), Betrag_Cent=state["opening_initial"],
                     Saldo_Cent=state["opening_initial"]))
        for label, value in (
            ("Sonstige Einnahmen", state["income"]),
            ("Sonstige Ausgaben", -state["expense"]),
            ("Transfers Zugang", state["transfer_in"]),
            ("Transfers Abgang", -state["transfer_out"]),
            ("Ledger-Zahlungen", state["ledger_payment"]),
            ("Ledger-Rückbuchungen", -state["ledger_refund"]),
            ("Endbestand", closing),
        ):
            add(_row("Kassenbestand", Art=label, **base, Datum=balance_date,
                     Betrag_Cent=value, Saldo_Cent=closing if label == "Endbestand" else "",
                     Bezug=open_period_note))


def _account_scoped_query(queryset, field, account_ids):
    if not account_ids:
        return queryset.none()
    return queryset.filter(**{f"{field}__in": account_ids})


def _add_transfer_rows(add, account_ids, bounds):
    query = _date_filter(
        CashTransfer.objects.select_related("from_account", "to_account"), "booking_date", bounds,
    )
    if account_ids:
        query = query.filter(Q(from_account_id__in=account_ids) | Q(to_account_id__in=account_ids))
    else:
        query = query.none()
    transfers = _bounded(query.order_by("booking_date", "pk"), "Umbuchungen")
    for item in transfers:
        add(_row(
            "Umbuchung", Datum=_date(item.booking_date), Referenz=item.reference,
            Konto_Empfaenger=item.from_account.name, Art="Umbuchung", Richtung_Status="neutral",
            Brutto_Cent=item.amount_cents, Waehrung="EUR", Betrag_Cent=item.amount_cents,
            Gegenkonto=f"{item.from_account.name} -> {item.to_account.name}",
            Zweck_Beschreibung=item.purpose,
            Bezug=(
                f"Umbuchung {pseudonym_id(item.pk)}; "
                f"Storno von {pseudonym_id(item.reversal_of_id)}"
                if item.reversal_of_id else f"Umbuchung {pseudonym_id(item.pk)}"
            ),
            Grund=item.reason, Akteur_ID=item.actor_id, Erfasst_Am=_timestamp(item.created_at),
        ))


def _add_period_events(add, account_ids, bounds, cutoff):
    start_year, end_year = _year_bounds(bounds)
    query = CashPeriodEvent.objects.filter(
        year__gte=start_year, year__lte=end_year, created_at__date__lte=cutoff,
    )
    query = _account_scoped_query(query, "account_id", account_ids)
    events = cashbook_selectors.annotate_period_events(_bounded(
        query.select_related("account").order_by("year", "account__name", "pk"),
        "Kassenabschlüsse",
    ))
    for item in events:
        status = f"Jahr {item.year}" if item.consistent else f"Jahr {item.year}; Abweichung"
        bezug = f"Jahr {item.year}"
        if not item.consistent:
            bezug += f"; berechnet {item.recalculated_label}, Nachweis {item.balance_label}"
        add(_row(
            "Kassenabschluss", Datum=_local_date(item.created_at),
            Konto_Empfaenger=item.account.name, Art=item.get_kind_display(),
            Richtung_Status=status, Waehrung="EUR",
            Betrag_Cent=item.balance_cents if item.balance_cents is not None else "",
            Grund=item.reason, Akteur_ID=item.actor_id, Erfasst_Am=_timestamp(item.created_at),
            Saldo_Cent=item.balance_cents if item.balance_cents is not None else "",
            Bezug=bezug,
        ))


def _add_reconciliation_rows(add, account_ids, bounds):
    query = _date_filter(
        CashReconciliation.objects.select_related("account"), "as_of_date", bounds,
    )
    query = _account_scoped_query(query, "account_id", account_ids)
    query = cashbook_selectors.annotate_reconciliation_current_book(query)
    reconciliations = cashbook_selectors.annotate_reconciliation_status(_bounded(
        query.order_by("as_of_date", "account__name", "pk"), "Kassenabgleiche",
    ))
    for item in reconciliations:
        status = "überholt" if item.outdated else "dokumentiert"
        bezug = "Soll in Saldo_Cent (Nachweis), Ist in Brutto_Cent, Differenz in Betrag_Cent"
        if item.outdated:
            bezug += f"; überholt; aktueller Buchbestand {item.current_book_label}"
        add(_row(
            "Kassenabgleich", Datum=_date(item.as_of_date),
            Konto_Empfaenger=item.account.name, Art="Soll/Ist-Abgleich",
            Richtung_Status=status, Brutto_Cent=item.actual_balance_cents,
            Waehrung="EUR", Betrag_Cent=item.difference_cents,
            Bezug=bezug,
            Grund=item.note, Akteur_ID=item.actor_id, Erfasst_Am=_timestamp(item.created_at),
            Saldo_Cent=item.book_balance_cents,
        ))


def _add_cash_sections(rows, add, data, bounds, cutoff):
    accounts = _cash_accounts(data, bounds)
    account_ids = [account.pk for account in accounts]
    entries, before = _cash_entries_and_before(accounts, bounds)
    states = _opening_states(accounts, bounds, before)
    for item in entries:
        _apply_cash_entry(item, states[item.account_id])
    _add_cash_account_rows(accounts, add)
    _add_cash_entries(accounts, states, entries, add)
    _add_cash_balances(accounts, states, bounds, add)
    _add_transfer_rows(add, account_ids, bounds)
    _add_period_events(add, account_ids, bounds, cutoff)
    _add_reconciliation_rows(add, account_ids, bounds)
    return accounts, states


def _signed_case():
    return models.Case(
        models.When(direction="in", then=F("amount_cents")),
        default=-F("amount_cents"),
        output_field=models.BigIntegerField(),
    )


def _add_fee_sections(add, bounds, cutoff):
    fee_totals = {"rebate_known": True, "rebate_cents": 0}
    start_year, end_year = _year_bounds(bounds)
    campaigns = list(
        ColonyReportingYear.objects.filter(year__gte=start_year, year__lte=end_year)
        .order_by("year")[:MAX_FEE_YEARS + 1],
    )
    if len(campaigns) > MAX_FEE_YEARS:
        raise ValidationError(
            f"Mehr als {MAX_FEE_YEARS} Beitragsjahre. Bitte Jahr oder Zeitraum eingrenzen.",
        )
    from fees import association_views

    for campaign in campaigns:
        grouped = association_views.association_liability_rows(
            campaign, snapshot_as_of=cutoff, evidence_as_of=cutoff,
            max_recipients=MAX_FEE_RECIPIENTS,
        )
        for row in grouped:
            due = row["billed_cents"]
            paid = row["remitted_cents"]
            if row["overpaid_cents"]:
                status = "Überzahlung"
            elif row["open_cents"]:
                status = "offen"
            else:
                status = "ausgeglichen"
            rebate = (
                f"{row['rebate_cents']} Cent" if row.get("rebate_known")
                else "unbekannt"
            )
            invoice = (
                f"{row['invoice_cents']} Cent (Abweichung {row['invoice_difference_cents']} Cent)"
                if row.get("invoice_documented") else "nicht dokumentiert"
            )
            if row.get("rebate_known"):
                fee_totals["rebate_cents"] += row.get("rebate_cents") or 0
            else:
                fee_totals["rebate_known"] = False
            add(_row(
                "Verband", Referenz=f"Verband:{campaign.year}:{row['identity']}",
                Konto_Empfaenger=row["recipient"], Art="Verbandsposition",
                Richtung_Status=status, Brutto_Cent=due, Waehrung="EUR",
                Betrag_Cent=paid, Saldo_Cent=due - paid,
                Zweck_Beschreibung=(
                    f"Beitragsjahr {campaign.year}; enthaltene Rückvergütung: {rebate}; "
                    f"Verbandsrechnung: {invoice}; "
                    f"tatsächliche Zahlungswege: {row.get('payment_paths_label', '—')}"
                ),
                Bezug=f"Jahr {campaign.year}",
            ))
    return fee_totals


def _sum_section(rows, section, column):
    total = 0
    for row in rows:
        if row["Bereich"] == section:
            value = row.get(column, "")
            if isinstance(value, int):
                total += value
    return total


def _sum_positive_section(rows, section, column):
    total = 0
    for row in rows:
        if row["Bereich"] == section:
            value = row.get(column, "")
            if isinstance(value, int) and value > 0:
                total += value
    return total


def _sum_negative_abs_section(rows, section, column):
    total = 0
    for row in rows:
        if row["Bereich"] == section:
            value = row.get(column, "")
            if isinstance(value, int) and value < 0:
                total += -value
    return total


def _add_summary_sections(rows, add, accounts, cash_state, fee_totals=None):
    def metric(art, value, **extra):
        add(_row("Summenabgleich", Art=art, Betrag_Cent=value, **extra))

    metric("Forderungen gesamt", _sum_section(rows, "Forderung", "Betrag_Cent"))
    metric("Forderungskorrekturen", _sum_section(rows, "Forderungskorrektur", "Betrag_Cent"))
    metric("Zahlungen brutto", _sum_section(rows, "Zahlung", "Brutto_Cent"))
    add(_row("Summenabgleich", Art="Gebühren", Richtung_Status="unbekannt",
             Grund="Gebühren sind im manuellen Ledger nicht erfasst."))
    add(_row("Summenabgleich", Art="Netto", Richtung_Status="unbekannt",
             Grund="Netto ist ohne erfasste Gebühren unbekannt."))
    metric("Spenden ursprünglich", _sum_section(rows, "Zahlung", "Spende_Cent"))
    metric("Rückbuchungen", _sum_section(rows, "Rückbuchung", "Betrag_Cent"))
    metric("Rückbuchungs-Spenden", _sum_section(rows, "Rückbuchung", "Spende_Cent"))
    metric("Zuordnungen", _sum_section(rows, "Zahlungszuordnung", "Betrag_Cent"))
    metric("Zuordnungsrücknahmen", _sum_section(rows, "Zuordnungsrücknahme", "Betrag_Cent"))
    metric("Freies Guthaben (Export)", _sum_section(rows, "Guthaben", "Betrag_Cent"))
    metric("Verbleibender Spendenanteil (Export)", _sum_section(rows, "Spendenbestand", "Betrag_Cent"))
    metric("Offene Forderungen (exportierte Forderungen)", _sum_section(rows, "Forderung", "Saldo_Cent"))
    metric("Kasse Anfangsbestände gesamt",
           sum(cash_state[account.pk]["opening_before"] for account in accounts))
    metric("Kasse Eröffnungsbestände gesamt",
           sum(cash_state[account.pk]["opening_initial"] for account in accounts))
    metric("Kasse Endbestände gesamt",
           sum(cash_state[account.pk]["closing"] for account in accounts))
    for account in accounts:
        state = cash_state[account.pk]
        metric(f"Kasse Anfangsbestand: {account.name}", state["opening_before"],
               Konto_Empfaenger=account.name)
        if state["opening_initial"]:
            metric(f"Kasse Eröffnungsbestand: {account.name}", state["opening_initial"],
                   Konto_Empfaenger=account.name)
        metric(f"Kasse Endbestand: {account.name}", state["closing"], Konto_Empfaenger=account.name)
    metric("Verband Soll gesamt", _sum_section(rows, "Verband", "Brutto_Cent"))
    metric("Verband Ist gesamt", _sum_section(rows, "Verband", "Betrag_Cent"))
    metric("Verband Offen gesamt", _sum_positive_section(rows, "Verband", "Saldo_Cent"))
    metric("Verband Überzahlung gesamt",
           _sum_negative_abs_section(rows, "Verband", "Saldo_Cent"))
    if fee_totals is not None:
        if fee_totals["rebate_known"]:
            metric("Verband Rückvergütung enthalten", fee_totals["rebate_cents"])
        else:
            add(_row(
                "Summenabgleich", Art="Verband Rückvergütung enthalten",
                Richtung_Status="unbekannt",
                Grund="Mindestens ein historischer Abrechnungssnapshot enthält keine Rückvergütungsangabe.",
            ))


def _csv_cell(value):
    if isinstance(value, int):
        return str(value)
    return import_csv.spreadsheet_safe_cell("" if value is None else str(value))


def _csv_content(rows):
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";", quoting=csv.QUOTE_ALL)
    writer.writerow(list(COLUMNS))
    for row in rows:
        writer.writerow([_csv_cell(row.get(column, "")) for column in COLUMNS])
    content = buffer.getvalue().encode("utf-8-sig")
    if len(content) > MAX_CSV_BYTES:
        raise ValidationError("Der CSV-Export ist größer als 2 MiB. Bitte Jahr oder Zeitraum eingrenzen.")
    return content


def _xlsx_rows(rows):
    return [
        [str(row.get(column, "")) if isinstance(row.get(column, ""), int)
         else ("" if row.get(column, "") is None else str(row.get(column, "")))
         for column in COLUMNS]
        for row in rows
    ]


def _filename(data, bounds, file_format):
    if data.get("year"):
        stem = f"finanzexport-{data['year']}"
    else:
        start, end = bounds
        if start or end:
            stem = f"finanzexport-{_date(start) or 'anfang'}-{_date(end) or 'ende'}"
        else:
            stem = "finanzexport-gesamt"
    return f"{stem}.{file_format}"


@contextmanager
def export_snapshot():
    """One consistent PostgreSQL snapshot for all sections and the audit row.

    The outer transaction uses REPEATABLE READ before the first query so later
    sections cannot observe writes that the earlier sections did not see. In
    nested/test transaction blocks the surrounding transaction owns isolation.
    Authorization (actor, MFA and base plus export grants) happened before this
    snapshot in its own RoleControl-serialized transaction; per the agreed
    "authorization before snapshot" contract (Option A), a revocation after
    that authorization commits affects follow-up requests, not this export.
    """
    outer = not connection.in_atomic_block
    with transaction.atomic():
        if outer and connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        yield


def build_export(actor, data):
    from members import export_xlsx

    with export_snapshot():
        bounds = _bounds(data)
        cutoff = _cutoff(bounds)
        query_bounds = _query_bounds(bounds, cutoff)
        rows = []

        def add(row):
            if len(rows) >= MAX_ROWS:
                raise ValidationError(
                    f"Der Finanzexport überschreitet {MAX_ROWS} Zeilen. Bitte Jahr oder Zeitraum eingrenzen.",
                )
            rows.append(row)

        _add_ledger_sections(add, query_bounds, cutoff)
        accounts, cash_state = _add_cash_sections(rows, add, data, bounds, cutoff)
        fee_totals = _add_fee_sections(add, query_bounds, cutoff)
        _add_summary_sections(rows, add, accounts, cash_state, fee_totals)
        if len(rows) > MAX_ROWS:
            raise ValidationError(
                f"Der Finanzexport überschreitet {MAX_ROWS} Zeilen. Bitte Jahr oder Zeitraum eingrenzen.",
            )
        file_format = data["file_format"]
        if file_format == "csv":
            content = _csv_content(rows)
        elif file_format == "xlsx":
            content = export_xlsx.workbook(list(COLUMNS), _xlsx_rows(rows), sheet_name="Finanzexport")
            if len(content) > MAX_XLSX_BYTES:
                raise ValidationError("Der XLSX-Export ist größer als 4 MiB. Bitte Jahr oder Zeitraum eingrenzen.")
        else:
            raise ValidationError("Unbekanntes Exportformat.")
        counts = defaultdict(int)
        for row in rows:
            counts[row["Bereich"]] += 1
        section_counts = [
            {"name": section, "rows": counts[section]}
            for section in dict.fromkeys(row["Bereich"] for row in rows)
        ]
        FinanceExportRun.objects.create(
            actor=actor, file_format=file_format, year=data.get("year"),
            date_from=bounds[0], date_to=bounds[1], account=data.get("account"),
            row_count=len(rows), sections=section_counts,
            filtered=bool(data.get("year") or bounds[0] or bounds[1] or data.get("account")),
        )
        return ExportResult(content, file_format, _filename(data, bounds, file_format), len(rows))
