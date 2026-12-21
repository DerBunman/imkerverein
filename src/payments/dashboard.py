"""Bounded cashier dashboard projection (#66).

No member names, contact data, donor names or individual receivable details are
returned. Ledger and cash-book balances are shown separately and never added
together; fee/net amounts are explicitly unknown because the ledger stores no
provider fee or net split.
"""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Count, Sum
from django.utils import timezone

from cashbook import selectors as cashbook_selectors
from cashbook.models import CashLedgerLink
from fees.models import FeeSchedule
from members.models import ColonyReportingYear

from . import balances
from .models import CaptureReview, ManualBookingDecision, Payment, Refund

MAX_YEARS = 100
MAX_ASSOCIATION_RECIPIENTS = 100


def money(cents):
    if cents is None:
        return "unbekannt"
    return f"{Decimal(cents) / 100:.2f}".replace(".", ",") + " €"


def _none_zero(value):
    return 0 if value is None else value


def money_zero(cents):
    return money(_none_zero(cents))


def currency_label(cents, currency):
    number = f"{Decimal(_none_zero(cents)) / 100:.2f}".replace(".", ",")
    return f"{number} €" if currency == "EUR" else f"{number} {currency}"


def association_liabilities(year):
    from fees import association_views

    if year is None:
        return None, "", []
    try:
        grouped = association_views.association_liability_rows(
            year, max_recipients=MAX_ASSOCIATION_RECIPIENTS,
        )
        rows_out = [{
            "identity": row["identity"],
            "recipient": row["recipient"],
            "billed_cents": row["billed_cents"], "billed_label": money(row["billed_cents"]),
            "remitted_cents": row["remitted_cents"], "remitted_label": money(row["remitted_cents"]),
            "open_cents": row["open_cents"], "open_label": money(row["open_cents"]),
            "overpaid_cents": row["overpaid_cents"],
            "overpaid_label": money(row["overpaid_cents"]),
            "rebate_cents": row.get("rebate_cents"),
            "rebate_known": row.get("rebate_known", False),
            "rebate_label": (money(row["rebate_cents"]) if row.get("rebate_known") else "unbekannt"),
            "invoice_documented": row.get("invoice_documented", False),
            "invoice_cents": row.get("invoice_cents"),
            "invoice_label": (money(row["invoice_cents"])
                              if row.get("invoice_documented") else "nicht dokumentiert"),
            "invoice_difference_cents": row.get("invoice_difference_cents"),
            "payment_paths_label": row.get("payment_paths_label", "—"),
            "status": row.get("status", ""),
            "status_label": row.get("status_label", ""),
        } for row in grouped]
    except ValidationError as error:
        return None, " ".join(error.messages), []
    liability_rows = [
        {"identity": row["identity"], "recipient": row["recipient"],
         "billed_cents": row["billed_cents"], "billed_label": row["billed_label"],
         "remitted_cents": row["remitted_cents"], "remitted_label": row["remitted_label"],
         "open_cents": row["open_cents"], "open_label": row["open_label"],
         "overpaid_cents": row["overpaid_cents"], "overpaid_label": row["overpaid_label"],
         "rebate_label": row["rebate_label"],
         "invoice_label": row["invoice_label"],
         "payment_paths_label": row["payment_paths_label"]}
        for row in rows_out
    ]
    return rows_out, "", liability_rows


def _load_metric(loader):
    try:
        return loader(), ""
    except ValidationError as exc:
        return None, " ".join(exc.messages)


def _receivable_context(today):
    receivables, error = _load_metric(
        lambda: balances.receivable_metrics(today, today + timedelta(days=30)),
    )
    if receivables is None:
        return {
            "receivables": None,
            "open_receivables_count": "unbekannt", "open_receivables_total": "unbekannt",
            "open_receivables_hint": error,
            "overdue_count": "unbekannt", "overdue_total": "unbekannt", "overdue_hint": error,
            "due_soon_count": "unbekannt", "due_soon_total": "unbekannt", "due_soon_hint": error,
        }, error
    return {
        "receivables": receivables,
        "open_receivables_count": _none_zero(receivables["open_count"]),
        "open_receivables_total": money_zero(receivables["open_cents"]),
        "open_receivables_hint": f"Anzahl: {_none_zero(receivables['open_count'])}",
        "overdue_count": _none_zero(receivables["overdue_count"]),
        "overdue_total": money_zero(receivables["overdue_cents"]),
        "overdue_hint": f"Anzahl: {_none_zero(receivables['overdue_count'])}",
        "due_soon_count": _none_zero(receivables["due_soon_count"]),
        "due_soon_total": money_zero(receivables["due_soon_cents"]),
        "due_soon_hint": f"Anzahl: {_none_zero(receivables['due_soon_count'])}",
    }, ""


def _credit_context():
    credits, error = _load_metric(balances.credit_metrics)
    if credits is None:
        return {"credit_count": "unbekannt", "credit_total": "unbekannt",
                "credit_hint": error}, error
    return {
        "credit_count": _none_zero(credits["count"]),
        "credit_total": money_zero(credits["total_cents"]),
        "credit_hint": f"Zahlungen mit freiem Guthaben: {_none_zero(credits['count'])}",
    }, ""


def _quarantine_context():
    quarantine_rows = list(
        CaptureReview.objects.values("currency").annotate(
            count=Count("pk"), amount_cents=Sum("amount_cents"),
        ).order_by("currency")
    )
    for row in quarantine_rows:
        row["amount_label"] = currency_label(row["amount_cents"], row["currency"])
    if len(quarantine_rows) == 1:
        total = quarantine_rows[0]["amount_label"]
    elif quarantine_rows:
        total = "unbekannt (Währungen nicht addiert)"
    else:
        total = "0,00 €"
    return {
        "quarantine_count": sum(row["count"] or 0 for row in quarantine_rows),
        "quarantine_total": total,
        "quarantine_rows": quarantine_rows,
        "duplicate_count": ManualBookingDecision.objects.exclude(duplicate_reason="").count(),
    }


def _ledger_context():
    payments = Payment.objects.aggregate(
        count=Count("pk"), gross_cents=Sum("amount_cents"),
        donation_original_cents=Sum("donation_cents"),
    )
    manual = Payment.objects.filter(method__in=["bank", "cash"]).aggregate(
        count=Count("pk"), gross_cents=Sum("amount_cents"),
    )
    refunds = Refund.objects.aggregate(
        count=Count("pk"), amount_cents=Sum("amount_cents"), donation_cents=Sum("donation_cents"),
    )
    linked = CashLedgerLink.objects.filter(
        payment__isnull=False, released_by__isnull=True,
    ).aggregate(count=Count("pk"), total_cents=Sum("entry__amount_cents"))
    donation_remaining = (
        _none_zero(payments["donation_original_cents"]) - _none_zero(refunds["donation_cents"])
    )
    unlinked = max(
        _none_zero(manual["gross_cents"]) - _none_zero(linked["total_cents"]), 0,
    )
    return {
        "payment_count": _none_zero(payments["count"]),
        "payment_gross": money_zero(payments["gross_cents"]),
        "payment_fee": "unbekannt",
        "payment_net": "unbekannt",
        "donation_original": money_zero(payments["donation_original_cents"]),
        "donation_remaining": money(donation_remaining),
        "donation_hint": (
            f"Ursprünglich: {money_zero(payments['donation_original_cents'])} · nicht verrechenbar"
        ),
        "refund_count": _none_zero(refunds["count"]),
        "refund_total": money_zero(refunds["amount_cents"]),
        "refund_hint": (
            f"Anzahl: {_none_zero(refunds['count'])} · davon Spende: "
            f"{money_zero(refunds['donation_cents'])}"
        ),
        "refund_donation": money_zero(refunds["donation_cents"]),
        "manual_payment_count": _none_zero(manual["count"]),
        "manual_payment_gross": money_zero(manual["gross_cents"]),
        "linked_payment_count": _none_zero(linked["count"]),
        "linked_payment_gross": money_zero(linked["total_cents"]),
        "unlinked_payment_gross": money_zero(unlinked),
    }


def _liability_context(selected):
    liabilities, liabilities_error, liability_rows = association_liabilities(selected)
    schedule = None
    if selected is not None:
        schedule = FeeSchedule.objects.filter(
            year=selected.year, approved_at__isnull=False,
        ).order_by("-version").first()
    unknown = liabilities is None or selected is None
    open_total = (
        "unbekannt" if unknown else money_zero(sum(row["open_cents"] for row in liability_rows))
    )
    if unknown:
        rebate_total = "unbekannt"
    elif not liabilities:
        rebate_total = money_zero(0)
    elif all(row["rebate_known"] for row in liabilities):
        rebate_total = money_zero(sum(row["rebate_cents"] or 0 for row in liabilities))
    else:
        rebate_total = "unbekannt"
    return {
        "liabilities": liabilities,
        "liabilities_error": liabilities_error,
        "liability_rows": liability_rows,
        "liability_open_total": open_total,
        "liability_rebate_total": rebate_total,
        "schedule": schedule,
    }


def _cashbook_context():
    accounts, accounts_overflow = cashbook_selectors.accounts_overview()
    if accounts_overflow:
        discrepancies = unreconciled = None
        total = "unbekannt"
        hint = "Mehr als 100 Konten: unvollständig/unbekannt"
    else:
        discrepancies = [
            account for account in accounts
            if account.reconciliation_outdated or account.difference_cents not in (None, 0)
        ]
        unreconciled = [account for account in accounts if account.reconciliation is None]
        total = money_zero(sum(account.book_cents for account in accounts))
        hint = "Summe der Kassenkonten"
    return {
        "accounts": accounts,
        "accounts_overflow": accounts_overflow,
        "cashbook_incomplete": accounts_overflow,
        "cashbook_total": total,
        "cashbook_total_hint": hint,
        "cashbook_error": any(account.book_cents < 0 for account in accounts),
        "discrepancies": discrepancies,
        "unreconciled": unreconciled,
    }


def build(year_value=""):
    today = timezone.localdate()
    years = list(ColonyReportingYear.objects.order_by("-year")[:MAX_YEARS])
    selected = years[0] if years else None
    error = ""
    if year_value:
        selected = next((item for item in years if str(item.year) == year_value), None)
        if selected is None:
            error = "Ungültiges Meldejahr."
    receivable_data, receivable_error = _receivable_context(today)
    credit_data, credit_error = _credit_context()
    return {
        "today": today,
        "years": years,
        "selected_year": selected,
        "error": error,
        "metrics_error": " ".join(part for part in (receivable_error, credit_error) if part),
        **receivable_data,
        **credit_data,
        **_quarantine_context(),
        **_ledger_context(),
        **_liability_context(selected),
        **_cashbook_context(),
    }
