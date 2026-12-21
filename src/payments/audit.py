"""Read-only Kassenprüfung overview (#127-core).

The projection combines existing bounded cash-book, ledger and association
read selectors. It never writes, never changes bookings and never exposes
member-level personal data.
"""
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Count, Sum
from django.db.utils import DataError
from django.utils import timezone

from cashbook import selectors as cashbook_selectors
from fees import association_views
from members.models import ColonyReportingYear

from . import balances, finance_export
from .models import Payment, Receivable


def money(cents):
    if cents is None:
        return "unbekannt"
    return f"{Decimal(cents) / 100:.2f}".replace(".", ",") + " €"


YEAR_LENGTH = 4
MIN_YEAR = 1900
MAX_YEAR = 9999


def parse_year(raw):
    fallback = timezone.localdate().year
    if raw in ("", None):
        return fallback, ""
    text = str(raw).strip()
    if len(text) != YEAR_LENGTH or not text.isascii() or not text.isdecimal():
        return fallback, "Bitte ein gültiges Jahr angeben."
    year = int(text)
    if not MIN_YEAR <= year <= MAX_YEAR:
        return fallback, "Bitte ein gültiges Jahr angeben."
    return year, ""


def _cashbook_report(year, cutoff):
    try:
        report = cashbook_selectors.annual_report(year, cutoff=cutoff)
    except (ValueError, OverflowError, DataError) as error:
        return {
            "report": None, "error": str(error), "totals": None,
            "accounts": [], "events": [], "reconciliations": [],
            "events_truncated": False, "reconciliations_truncated": False,
        }
    return {
        "report": report, "error": "", "totals": report["totals"],
        "accounts": report["accounts"], "events": report["events"],
        "reconciliations": report["reconciliations"],
        "events_truncated": report.get("events_truncated", False),
        "reconciliations_truncated": report.get("reconciliations_truncated", False),
    }


def _ledger_summary(year):
    today = timezone.localdate()
    start = date(year, 1, 1)
    cutoff = min(date(year, 12, 31), today)
    bounds = (start, cutoff)
    try:
        receivable_query = finance_export._date_filter(
            balances.receivable_rows(Receivable.objects.all(), as_of=cutoff)
            .filter(created_at__date__lte=cutoff),
            "due_on", bounds,
        )
        open_agg = receivable_query.filter(open_cents__gt=0).aggregate(
            count=Count("pk"), total_cents=Sum("open_cents"),
        )
        payment_query = finance_export._date_filter(
            Payment.objects.all(), "received_on", bounds, fallback_created=True,
        )
        payment_rows = balances.payment_rows(payment_query, as_of=cutoff)
        credit_agg = payment_rows.filter(credit_cents__gt=0).aggregate(
            count=Count("pk"), total_cents=Sum("credit_cents"),
        )
    except (ValidationError, ValueError, OverflowError, DataError) as error:
        return {
            "unknown": True, "error": " ".join(getattr(error, "messages", [str(error)])),
            "open": None, "credit": None, "open_label": "unbekannt",
            "credit_label": "unbekannt", "as_of": cutoff,
            "as_of_label": cutoff.strftime("%d.%m.%Y"),
            "period_label": f"{start:%d.%m.%Y}–{cutoff:%d.%m.%Y}",
        }
    open_count = open_agg["count"] or 0
    open_cents = open_agg["total_cents"] or 0
    credit_count = credit_agg["count"] or 0
    credit_cents = credit_agg["total_cents"] or 0
    return {
        "unknown": False, "error": "",
        "open": {"count": open_count, "total_cents": open_cents},
        "credit": {"count": credit_count, "total_cents": credit_cents},
        "open_label": money(open_cents),
        "credit_label": money(credit_cents),
        "as_of": cutoff,
        "as_of_label": cutoff.strftime("%d.%m.%Y"),
        "period_label": f"{start:%d.%m.%Y}–{cutoff:%d.%m.%Y}",
    }


def _association_summary(year, cutoff):
    campaign = ColonyReportingYear.objects.filter(pk=year).first()
    if campaign is None:
        return {"campaign": None, "rows": [], "error": "", "unknown": False}
    try:
        rows = association_views.association_liability_rows(
            year, snapshot_as_of=cutoff, evidence_as_of=cutoff,
        )
    except (ValidationError, ValueError, OverflowError, DataError) as error:
        return {"campaign": campaign, "rows": [],
                "error": " ".join(getattr(error, "messages", [str(error)])), "unknown": True}
    return {"campaign": campaign, "rows": rows, "error": "", "unknown": False}


def _audit_summary(year, cash):
    if cash["report"] is None:
        return None, cash["error"] or "Kassenkonten nicht vollständig bestimmbar."
    account_ids = [account.pk for account in cash["accounts"]]
    try:
        audits = cashbook_selectors.audit_entries(
            account_ids=account_ids, year=year, limit=25,
        )
    except (ValidationError, ValueError, OverflowError, DataError) as error:
        return None, " ".join(getattr(error, "messages", [str(error)]))
    return audits, ""


def build(year):
    today = timezone.localdate()
    cutoff = min(date(year, 12, 31), today)
    cash = _cashbook_report(year, cutoff)
    ledger = _ledger_summary(year)
    association = _association_summary(year, cutoff)
    for row in association["rows"]:
        row["billed_label"] = money(row["billed_cents"])
        row["remitted_label"] = money(row["remitted_cents"])
        row["open_label"] = money(row["open_cents"])
        row["overpaid_label"] = money(row["overpaid_cents"])
        row["payment_paths_label"] = row.get("payment_paths_label", "—")
    liability_open = (
        None if association["unknown"]
        else sum(row["open_cents"] for row in association["rows"])
    )
    liability_overpaid = (
        None if association["unknown"]
        else sum(row["overpaid_cents"] for row in association["rows"])
    )
    audits, audits_error = _audit_summary(year, cash)
    return {
        "year": year, "today": today, "as_of": date(year, 12, 31),
        "cutoff": cutoff,
        "cash": cash, "ledger": ledger, "association": association,
        "liability_open_label": money(liability_open),
        "liability_overpaid_label": money(liability_overpaid),
        "audits": audits, "audits_error": audits_error,
    }
