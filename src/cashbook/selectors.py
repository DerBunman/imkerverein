"""Bounded read projections for the cash book, dashboard and exports."""
import hashlib
import json
from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.core import signing
from django.db import models
from django.db.models import (
    BigIntegerField,
    Case,
    Count,
    F,
    Max,
    OuterRef,
    Q,
    Subquery,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Coalesce, ExtractYear
from django.utils import timezone

from payments.models import Payment, Refund

from .models import (
    MAX_CENTS,
    CashAccount,
    CashAudit,
    CashEntry,
    CashLedgerLink,
    CashPeriodEvent,
    CashReconciliation,
)

MAX_ACCOUNTS = 100
MAX_RECONCILIATIONS = 100
PREVIEW_SALT = "cashbook.period.preview.v1"
AUDIT_ACTION_LABELS = {
    "account_create": "Konto angelegt",
    "account_update": "Konto geändert",
    "entry_create": "Beleg gebucht",
    "entry_reverse": "Beleg storniert",
    "entry_correct": "Beleg korrigiert",
    "transfer_create": "Umbuchung gebucht",
    "transfer_reverse": "Umbuchung storniert",
    "reconcile": "Kassenabgleich dokumentiert",
    "period_close": "Zeitraum abgeschlossen",
    "period_reopen": "Zeitraum wiedereröffnet",
}
DIRECTION_LABELS = {"in": "Eingang", "out": "Ausgang"}
CATEGORY_LABELS = dict(CashEntry.Category.choices)
ACCOUNT_KIND_LABELS = dict(CashAccount.Kind.choices)
AUDIT_FIELD_SPECS = {
    "account_create": (
        ("Bezeichnung", "name", "text", False),
        ("Art", "kind", "account_kind", False),
        ("Eröffnung", "opening_on", "date", False),
        ("Anfangsbestand", "opening_cents", "money", False),
        ("Belegnachweis", "opening_reference", "text", False),
    ),
    "entry_create": (
        ("Beleg", "voucher_number", "text", False),
        ("Datum", "booking_date", "date", False),
        ("Betrag", "amount_cents", "money", False),
        ("Richtung", "direction", "direction", False),
        ("Kategorie", "category", "category", False),
        ("Ledger-Zahlung", "payment_id", "id", True),
        ("Ledger-Rückbuchung", "refund_id", "id", True),
    ),
    "entry_reverse": (
        ("Storno-Beleg", "voucher_number", "text", False),
        ("Original", "original_voucher", "text", False),
        ("Betrag", "amount_cents", "money", False),
        ("Datum", "booking_date", "date", False),
    ),
    "entry_correct": (
        ("Original", "original_voucher", "text", False),
        ("Storno-Beleg", "reversal_voucher", "text", False),
        ("Neuer Beleg", "replacement_voucher", "text", False),
        ("Betrag", "amount_cents", "money", False),
        ("Datum", "booking_date", "date", False),
    ),
    "transfer_create": (
        ("Von", "from_account", "text", False),
        ("An", "to_account", "text", False),
        ("Betrag", "amount_cents", "money", False),
        ("Datum", "booking_date", "date", False),
        ("Beleg", "voucher_number", "text", False),
    ),
    "transfer_reverse": (
        ("Betrag", "amount_cents", "money", False),
        ("Datum", "booking_date", "date", False),
        ("Beleg", "voucher_number", "text", False),
    ),
    "reconcile": (
        ("Stichtag", "as_of_date", "date", False),
        ("Buchbestand (Soll)", "book_balance_cents", "money", False),
        ("Tatsächlich (Ist)", "actual_balance_cents", "money", False),
        ("Differenz", "difference_cents", "money", False),
    ),
    "period_close": (
        ("Jahr", "year", "text", False),
        ("Endbestand", "balance_cents", "money", False),
    ),
    "period_reopen": (
        ("Jahr", "year", "text", False),
    ),
}
ACCOUNT_CHANGE_FIELDS = (
    ("name", "Bezeichnung"),
    ("description", "Beschreibung"),
    ("is_active", "Aktiv"),
)


def money(cents):
    if cents is None:
        return "—"
    return f"{Decimal(cents) / 100:.2f}".replace(".", ",") + " €"


def entry_direction_rank():
    return Case(
        When(direction="in", then=Value(0)),
        default=Value(1),
        output_field=models.IntegerField(),
    )


def order_entries(queryset):
    """Canonical order shared by display and export (in before out per day)."""
    return queryset.order_by("booking_date", entry_direction_rank(), "voucher_number", "id")


def period_states(account):
    rows = CashPeriodEvent.objects.filter(account=account).order_by("year", "-pk")
    states = {}
    for row in rows:
        states.setdefault(row.year, row)
    return states


def _signed_rows(queryset):
    return queryset.annotate(delta=Sum(Case(
        When(direction="in", then=F("amount_cents")),
        default=-F("amount_cents"),
        output_field=models.BigIntegerField(),
    )))


def annotate_reconciliation_current_book(queryset):
    delta = CashEntry.objects.filter(
        account_id=OuterRef("account_id"),
        booking_date__lte=OuterRef("as_of_date"),
    ).values("account_id").annotate(total=Sum(Case(
        When(direction="in", then=F("amount_cents")),
        default=-F("amount_cents"),
        output_field=BigIntegerField(),
    ))).values("total")
    return queryset.select_related("account").annotate(
        current_book_cents=F("account__opening_cents") + Coalesce(
            Subquery(delta, output_field=BigIntegerField()), Value(0),
        ),
    )


def annotate_reconciliation_status(rows):
    rows = list(rows)
    if not rows:
        return rows
    missing = [row for row in rows if not hasattr(row, "current_book_cents")]
    if missing:
        annotated = {
            item.pk: item.current_book_cents
            for item in annotate_reconciliation_current_book(
                CashReconciliation.objects.filter(pk__in=[row.pk for row in missing])
            )
        }
        for row in missing:
            row.current_book_cents = annotated.get(row.pk, 0)
    for row in rows:
        current = row.current_book_cents
        row.book_label = money(row.book_balance_cents)
        row.actual_label = money(row.actual_balance_cents)
        row.current_book_label = money(current)
        row.outdated = current != row.book_balance_cents
        row.stored_difference_label = money(row.difference_cents)
        row.difference_label = "überholt" if row.outdated else money(row.difference_cents)
        row.status_label = "Überholt" if row.outdated else "Aktuell"
    return rows


def _closing_balances_for_years(pairs):
    pairs = list(pairs)
    if not pairs:
        return {}
    account_ids = {account_id for account_id, _ in pairs}
    openings = dict(CashAccount.objects.filter(pk__in=account_ids).values_list("pk", "opening_cents"))
    max_year = max(year for _, year in pairs)
    rows = _signed_rows(
        CashEntry.objects.filter(
            account_id__in=account_ids, booking_date__lte=date(max_year, 12, 31),
        ).annotate(entry_year=ExtractYear("booking_date")).values("account_id", "entry_year"),
    )
    yearly = defaultdict(lambda: defaultdict(int))
    for row in rows:
        yearly[row["account_id"]][row["entry_year"]] += row["delta"] or 0
    wanted = defaultdict(set)
    for account_id, year in pairs:
        wanted[account_id].add(year)
    for account_id in account_ids:
        wanted[account_id].update(yearly.get(account_id, {}).keys())
    result = {}
    for account_id in account_ids:
        running = openings.get(account_id, 0)
        for year in sorted(wanted[account_id]):
            running += yearly.get(account_id, {}).get(year, 0)
            result[(account_id, year)] = running
    return result


def annotate_period_events(events):
    events = list(events)
    close_events = [event for event in events if event.kind == "close" and event.balance_cents is not None]
    balances = _closing_balances_for_years((event.account_id, event.year) for event in close_events)
    for event in events:
        event.balance_label = money(event.balance_cents)
        if event.kind == "close":
            current = balances.get((event.account_id, event.year), 0)
            event.recalculated_cents = current
            event.recalculated_label = money(current)
            event.consistent = current == event.balance_cents
            event.status_label = "Abgeschlossen" if event.consistent else "Abweichung"
        else:
            event.recalculated_cents = None
            event.recalculated_label = "—"
            event.consistent = True
            event.status_label = event.get_kind_display()
    return events


def _signed_sum(queryset):
    return queryset.aggregate(delta=Sum(Case(
        When(direction="in", then=F("amount_cents")),
        default=-F("amount_cents"),
        output_field=models.BigIntegerField(),
    )))["delta"] or 0


def account_balance(account, as_of=None):
    entries = CashEntry.objects.filter(account=account)
    if as_of is not None:
        entries = entries.filter(booking_date__lte=as_of)
    return account.opening_cents + _signed_sum(entries)


def balances_by_account(account_ids, as_of=None):
    entries = CashEntry.objects.filter(account_id__in=account_ids)
    if as_of is not None:
        entries = entries.filter(booking_date__lte=as_of)
    return {
        row["account_id"]: row["delta"] or 0
        for row in entries.values("account_id").annotate(delta=Sum(Case(
            When(direction="in", then=F("amount_cents")),
            default=-F("amount_cents"),
            output_field=models.BigIntegerField(),
        )))
    }


def latest_reconciliations(account_ids, as_of=None):
    rows = annotate_reconciliation_current_book(
        CashReconciliation.objects.filter(account_id__in=account_ids)
    )
    if as_of is not None:
        rows = rows.filter(as_of_date__lte=as_of)
    rows = rows.order_by("account_id", "-as_of_date", "-created_at", "-pk").distinct("account_id")
    result = {}
    for row in annotate_reconciliation_status(rows):
        result[row.account_id] = row
    return result


def latest_period_events(account_ids, year=None, *, cutoff=None):
    rows = CashPeriodEvent.objects.filter(account_id__in=account_ids)
    if year is not None:
        rows = rows.filter(year=year)
    if cutoff is not None:
        rows = rows.filter(created_at__date__lte=cutoff)
    rows = rows.order_by("account_id", "-pk").distinct("account_id")
    return {row.account_id: row for row in rows}


def accounts_overview(limit=MAX_ACCOUNTS):
    accounts = list(CashAccount.objects.order_by("name", "pk")[:limit + 1])
    overflow = len(accounts) > limit
    accounts = accounts[:limit]
    ids = [account.pk for account in accounts]
    balances = balances_by_account(ids)
    reconciliations = latest_reconciliations(ids)
    year = timezone.localdate().year
    periods = latest_period_events(ids, year)
    for account in accounts:
        delta = balances.get(account.pk, 0)
        account.book_cents = account.opening_cents + delta
        account.book_label = money(account.book_cents)
        account.opening_label = money(account.opening_cents)
        account.delta_label = money(delta)
        account.reconciliation = reconciliations.get(account.pk)
        account.period_event = periods.get(account.pk)
        event = account.period_event
        account.period_mismatch = bool(
            event and event.kind == "close" and event.balance_cents != account.book_cents
        )
        if account.reconciliation is not None:
            account.reconciliation_outdated = account.reconciliation.outdated
            if account.reconciliation.outdated:
                account.difference_cents = None
                account.difference_label = "überholt"
            else:
                account.difference_cents = account.reconciliation.difference_cents
                account.difference_label = money(account.difference_cents)
            account.actual_label = money(account.reconciliation.actual_balance_cents)
        else:
            account.reconciliation_outdated = False
            account.difference_cents = None
            account.difference_label = "nicht abgeglichen"
            account.actual_label = "unbekannt"
    return accounts, overflow


def _period_summary_accounts(year, account_ids):
    start = date(year, 1, 1)
    end = date(year, 12, 31)
    account_query = CashAccount.objects.filter(opening_on__lte=end).order_by("name", "pk")
    if account_ids is not None:
        account_query = account_query.filter(pk__in=list(account_ids))
    accounts = list(account_query[:MAX_ACCOUNTS + 1])
    if len(accounts) > MAX_ACCOUNTS:
        raise ValueError(f"Mehr als {MAX_ACCOUNTS} Kassenkonten. Bitte Auswahl eingrenzen.")
    return start, end, accounts


def _period_opening_before(ids, start):
    return {
        row["account_id"]: (row["delta"] or 0)
        for row in CashEntry.objects.filter(account_id__in=ids, booking_date__lt=start)
        .values("account_id").annotate(delta=Sum(Case(
            When(direction="in", then=F("amount_cents")),
            default=-F("amount_cents"),
            output_field=models.BigIntegerField(),
        )))
    }


def _period_grouped_entries(ids, start, end):
    groups = defaultdict(lambda: defaultdict(int))
    grouped = CashEntry.objects.filter(
        account_id__in=ids, booking_date__gte=start, booking_date__lte=end,
    ).values("account_id", "category", "direction", "reversal_of__category").annotate(
        amount=Sum("amount_cents"), count=Count("id"),
    )
    for row in grouped:
        key = (row["category"], row["direction"], row["reversal_of__category"])
        groups[row["account_id"]][key] += row["amount"]
    return groups


def _period_category_sum(values, category, direction, original=None):
    total = 0
    for (entry_category, entry_direction, entry_original), amount in values.items():
        if entry_category != category or entry_direction != direction:
            continue
        if original is not None and entry_original != original:
            continue
        total += amount
    return total


def _period_account_totals(values):
    gross_income = _period_category_sum(values, "income", "in")
    income_reversal = _period_category_sum(values, "reversal", "out", "income")
    gross_expense = _period_category_sum(values, "expense", "out")
    expense_reversal = _period_category_sum(values, "reversal", "in", "expense")
    transfer_in = _period_category_sum(values, "transfer", "in")
    transfer_out = _period_category_sum(values, "transfer", "out")
    ledger_payment = _period_category_sum(values, "ledger_payment", "in")
    ledger_payment_reversal = _period_category_sum(values, "reversal", "out", "ledger_payment")
    ledger_refund = _period_category_sum(values, "ledger_refund", "out")
    ledger_refund_reversal = _period_category_sum(values, "reversal", "in", "ledger_refund")
    delta = sum(
        amount if direction == "in" else -amount
        for (_, direction, _), amount in values.items()
    )
    return {
        "gross_income": gross_income,
        "income_reversal": income_reversal,
        "gross_expense": gross_expense,
        "expense_reversal": expense_reversal,
        "transfer_in": transfer_in,
        "transfer_out": transfer_out,
        "ledger_payment": ledger_payment,
        "ledger_payment_reversal": ledger_payment_reversal,
        "ledger_refund": ledger_refund,
        "ledger_refund_reversal": ledger_refund_reversal,
        "delta": delta,
    }


def _period_bounds(account, before_cents, delta, start, end):
    opening_before = account.opening_cents if account.opening_on <= start else 0
    opening_initial = (
        account.opening_cents if start < account.opening_on <= end else 0
    )
    opening = opening_before + before_cents
    closing = opening + opening_initial + delta
    if opening < 0 or closing < 0:
        raise ValueError("Kassenbestand ist negativ; Datenintegrität prüfen.")
    if opening > MAX_CENTS or closing > MAX_CENTS:
        raise ValueError("Kassenbestand überschreitet den zulässigen Höchstbetrag.")
    return opening, opening_initial, closing


def _period_account_summary(account, totals, *, event, reconciliation, bounds):
    opening, opening_initial, closing = bounds
    if event is not None:
        event.balance_label = (
            money(event.balance_cents) if event.balance_cents is not None else "—"
        )
    period_closed = bool(event and event.kind == "close")
    period_mismatch = bool(period_closed and event.balance_cents != closing)
    gross_income = totals["gross_income"]
    income_reversal = totals["income_reversal"]
    gross_expense = totals["gross_expense"]
    expense_reversal = totals["expense_reversal"]
    transfer_in = totals["transfer_in"]
    transfer_out = totals["transfer_out"]
    ledger_payment = totals["ledger_payment"]
    ledger_payment_reversal = totals["ledger_payment_reversal"]
    ledger_refund = totals["ledger_refund"]
    ledger_refund_reversal = totals["ledger_refund_reversal"]
    delta = totals["delta"]
    return {
        "account": account,
        "opening_cents": opening,
        "opening_label": money(opening),
        "opening_initial_cents": opening_initial,
        "opening_initial_label": money(opening_initial),
        "gross_income_cents": gross_income,
        "income_reversal_cents": income_reversal,
        "income_cents": gross_income - income_reversal,
        "income_label": money(gross_income - income_reversal),
        "gross_expense_cents": gross_expense,
        "expense_reversal_cents": expense_reversal,
        "expense_cents": gross_expense - expense_reversal,
        "expense_label": money(gross_expense - expense_reversal),
        "transfer_in_cents": transfer_in,
        "transfer_out_cents": transfer_out,
        "transfer_in_label": money(transfer_in),
        "transfer_out_label": money(transfer_out),
        "transfer_hint": f"Abgang {money(transfer_out)}",
        "ledger_payment_cents": ledger_payment - ledger_payment_reversal,
        "ledger_refund_cents": ledger_refund - ledger_refund_reversal,
        "ledger_payment_label": money(ledger_payment - ledger_payment_reversal),
        "ledger_refund_label": money(ledger_refund - ledger_refund_reversal),
        "ledger_hint": f"Rückbuchungen {money(ledger_refund - ledger_refund_reversal)}",
        "closing_cents": closing,
        "closing_label": money(closing),
        "delta_cents": delta,
        "delta_label": money(delta),
        "reconciliation": reconciliation,
        "period_event": event,
        "period_closed": period_closed,
        "period_mismatch": period_mismatch,
    }


def period_summary(year, account_ids=None, *, cutoff=None):
    """Bounded per-account annual projection from the same immutable rows."""
    start, end, accounts = _period_summary_accounts(year, account_ids)
    ids = [account.pk for account in accounts]
    before = _period_opening_before(ids, start)
    groups = _period_grouped_entries(ids, start, end)
    reconciliations = latest_reconciliations(ids, as_of=end)
    periods = latest_period_events(ids, year, cutoff=cutoff)
    result = []
    for account in accounts:
        totals = _period_account_totals(groups.get(account.pk, {}))
        bounds = _period_bounds(
            account, before.get(account.pk, 0), totals["delta"], start, end,
        )
        account.summary = _period_account_summary(
            account, totals,
            event=periods.get(account.pk),
            reconciliation=reconciliations.get(account.pk),
            bounds=bounds,
        )
        result.append(account)
    return result


def annual_report(year, *, cutoff=None):
    if cutoff is None:
        cutoff = min(date(year, 12, 31), timezone.localdate())
    accounts = period_summary(year, cutoff=cutoff)
    totals = {
        "income_cents": sum(account.summary["income_cents"] for account in accounts),
        "expense_cents": sum(account.summary["expense_cents"] for account in accounts),
        "transfer_in_cents": sum(account.summary["transfer_in_cents"] for account in accounts),
        "transfer_out_cents": sum(account.summary["transfer_out_cents"] for account in accounts),
        "ledger_payment_cents": sum(account.summary["ledger_payment_cents"] for account in accounts),
        "ledger_refund_cents": sum(account.summary["ledger_refund_cents"] for account in accounts),
        "opening_cents": sum(account.summary["opening_cents"] for account in accounts),
        "opening_initial_cents": sum(account.summary["opening_initial_cents"] for account in accounts),
        "closing_cents": sum(account.summary["closing_cents"] for account in accounts),
    }
    for key in [name for name in totals if name.endswith("_cents")]:
        totals[key.replace("_cents", "_label")] = money(totals[key])
    totals["transfer_balanced"] = totals["transfer_in_cents"] == totals["transfer_out_cents"]
    totals["transfer_hint"] = f"Abgänge {totals['transfer_out_label']}"
    totals["ledger_hint"] = f"Rückbuchungen {totals['ledger_refund_label']}"
    events = annotate_period_events(CashPeriodEvent.objects.filter(
        year=year, created_at__date__lte=cutoff,
    ).select_related("account", "actor").order_by(
        "-created_at", "-pk",
    )[:MAX_RECONCILIATIONS + 1])
    reconciliations = annotate_reconciliation_status(
        annotate_reconciliation_current_book(CashReconciliation.objects.filter(
            as_of_date__gte=date(year, 1, 1), as_of_date__lte=date(year, 12, 31),
        )).select_related("actor").order_by(
            "-as_of_date", "account__name", "-created_at", "pk",
        )[:MAX_RECONCILIATIONS + 1]
    )
    return {
        "year": year, "accounts": accounts, "totals": totals,
        "events": events[:MAX_RECONCILIATIONS], "reconciliations": reconciliations[:MAX_RECONCILIATIONS],
        "events_truncated": len(events) > MAX_RECONCILIATIONS,
        "reconciliations_truncated": len(reconciliations) > MAX_RECONCILIATIONS,
    }


def running_page(account, page):
    """Attach running balances to one ordered page without per-row queries."""
    rows = list(page)
    if not rows:
        return rows, account_balance(account)
    first = rows[0]
    if first.direction == "in":
        same_day = Q(booking_date=first.booking_date, direction="in",
                     voucher_number__lt=first.voucher_number)
    else:
        same_day = (
            Q(booking_date=first.booking_date, direction="in")
            | Q(booking_date=first.booking_date, direction="out",
                voucher_number__lt=first.voucher_number)
        )
    before = CashEntry.objects.filter(account=account).filter(
        Q(booking_date__lt=first.booking_date) | same_day,
    )
    balance = account.opening_cents + _signed_sum(before)
    for row in rows:
        delta = row.amount_cents if row.direction == "in" else -row.amount_cents
        balance += delta
        row.running_cents = balance
        row.running_label = money(balance)
        row.amount_label = money(row.amount_cents)
    return rows, account_balance(account)


def available_payments_queryset(extra_ids=()):
    active_ids = CashLedgerLink.objects.filter(
        payment__isnull=False, released_by__isnull=True,
    ).values("payment_id")
    ids = set(Payment.objects.filter(method__in=["bank", "cash"]).exclude(
        pk__in=active_ids,
    ).order_by("-created_at", "-pk").values_list("pk", flat=True)[:100])
    ids.update(int(value) for value in extra_ids if value)
    return Payment.objects.filter(pk__in=ids).order_by("-created_at", "-pk")


def available_refunds_queryset(extra_ids=()):
    active_ids = CashLedgerLink.objects.filter(
        refund__isnull=False, released_by__isnull=True,
    ).values("refund_id")
    ids = set(Refund.objects.filter(payment__method__in=["bank", "cash"]).exclude(
        pk__in=active_ids,
    ).order_by("-created_at", "-pk").values_list("pk", flat=True)[:100])
    ids.update(int(value) for value in extra_ids if value)
    return Refund.objects.filter(pk__in=ids).order_by("-created_at", "-pk")


def _audit_text(value):
    return "—" if value in (None, "") else str(value)


def _audit_money(value):
    return money(value) if isinstance(value, int) else "—"


def _audit_date(value):
    try:
        return date.fromisoformat(str(value)).strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return "—"


def _audit_direction(value):
    return DIRECTION_LABELS.get(value, _audit_text(value))


def _audit_category(value):
    return CATEGORY_LABELS.get(value, _audit_text(value))


def _audit_account_kind(value):
    return ACCOUNT_KIND_LABELS.get(value, _audit_text(value))


def _audit_id(value):
    return f"#{value}" if value not in (None, "") else "—"


_AUDIT_VALUE_FORMATTERS = {
    "text": _audit_text,
    "money": _audit_money,
    "date": _audit_date,
    "direction": _audit_direction,
    "category": _audit_category,
    "account_kind": _audit_account_kind,
    "id": _audit_id,
}


def _audit_value(kind, value):
    return _AUDIT_VALUE_FORMATTERS.get(kind, _audit_text)(value)


def _audit_account_changes(details):
    before = details.get("before") or {}
    after = details.get("after") or {}
    lines = []
    for key, label in ACCOUNT_CHANGE_FIELDS:
        old, new = before.get(key), after.get(key)
        if old == new:
            continue
        if key == "is_active":
            old, new = ("Ja" if old else "Nein"), ("Ja" if new else "Nein")
        else:
            old, new = _audit_text(old), _audit_text(new)
        lines.append(f"{label}: {old} → {new}")
    return lines


def _audit_lines(item):
    details = item.details if isinstance(item.details, dict) else {}
    if item.action == "account_update":
        return _audit_account_changes(details)
    lines = []
    for label, key, kind, optional in AUDIT_FIELD_SPECS.get(item.action, ()):
        value = details.get(key)
        if optional and value in (None, ""):
            continue
        lines.append(f"{label}: {_audit_value(kind, value)}")
    return lines


def audit_entries(account=None, limit=25, *, account_ids=None, year=None):
    rows = CashAudit.objects.select_related("actor", "entry", "transfer")
    if account is not None:
        rows = rows.filter(account=account)
    if account_ids is not None:
        rows = rows.filter(
            Q(account_id__in=account_ids)
            | Q(entry__account_id__in=account_ids)
            | Q(transfer__from_account_id__in=account_ids)
            | Q(transfer__to_account_id__in=account_ids),
        )
    if year is not None:
        rows = rows.filter(created_at__year=year)
    result = list(rows.distinct().order_by("-created_at", "-pk")[:limit])
    for row in result:
        row.action_label = AUDIT_ACTION_LABELS.get(row.action, "Änderung")
        row.detail_lines = _audit_lines(row)
    return result


def periodic_balances(account, year):
    start = date(year, 1, 1)
    end = date(year, 12, 31)
    before = _signed_sum(CashEntry.objects.filter(account=account, booking_date__lt=start))
    inside = _signed_sum(CashEntry.objects.filter(
        account=account, booking_date__gte=start, booking_date__lte=end,
    ))
    opening = account.opening_cents + before
    closing = opening + inside
    if opening < 0 or closing < 0:
        raise ValueError("Kassenbestand ist negativ; Datenintegrität prüfen.")
    if opening > MAX_CENTS or closing > MAX_CENTS:
        raise ValueError("Kassenbestand überschreitet den zulässigen Höchstbetrag.")
    return {"opening_cents": opening, "opening_label": money(opening),
            "closing_cents": closing, "closing_label": money(closing)}


def close_preview(account, year):
    balances = periodic_balances(account, year)
    end = date(year, 12, 31)
    aggregate = CashEntry.objects.filter(account=account, booking_date__lte=end).aggregate(
        count=Count("id"),
        delta=Sum(Case(
            When(direction="in", then=F("amount_cents")),
            default=-F("amount_cents"),
            output_field=models.BigIntegerField(),
        )),
        latest=Max("created_at"),
    )
    events = sorted(
        (event.year, event.kind, event.pk) for event in period_states(account).values()
    )
    payload = {
        "account": str(account.pk), "year": year,
        "opening_cents": balances["opening_cents"],
        "closing_cents": balances["closing_cents"],
        "entry_count": aggregate["count"] or 0,
        "entry_delta": aggregate["delta"] or 0,
        "latest_entry": aggregate["latest"].isoformat() if aggregate["latest"] else "",
        "opening_on": account.opening_on.isoformat(),
        "account_opening_cents": account.opening_cents,
        "opening_reference": account.opening_reference,
        "events": events,
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    token = signing.dumps(
        {"account": str(account.pk), "year": year, "digest": digest},
        salt=PREVIEW_SALT, compress=True,
    )
    return {
        **balances, "token": token, "digest": digest,
        "account_id": str(account.pk), "year": year,
    }


def close_preview_matches(preview, token, expected_balance_cents):
    if not isinstance(token, str) or not token:
        return False
    if type(expected_balance_cents) is not int:
        return False
    if expected_balance_cents != preview["closing_cents"]:
        return False
    try:
        payload = signing.loads(token, salt=PREVIEW_SALT)
    except (signing.BadSignature, signing.SignatureExpired):
        return False
    return (
        isinstance(payload, dict)
        and payload.get("account") == preview["account_id"]
        and payload.get("year") == preview["year"]
        and payload.get("digest") == preview["digest"]
    )
