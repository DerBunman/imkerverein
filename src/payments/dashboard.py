"""Bounded cashier dashboard projection (#66).

No member names, contact data, donor names or individual receivable details are
returned. Ledger and cash-book balances are shown separately and never added
together; fee/net amounts are explicitly unknown because the ledger stores no
provider fee or net split.
"""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Count, Q, Sum
from django.utils import timezone

from cashbook import selectors as cashbook_selectors
from cashbook.models import CashLedgerLink
from fees.models import FeeSchedule
from members.models import ColonyReportingYear
from website.dashboard import BOARD_MEMBER_UNSET, cached_projection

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
        manual_count=Count("pk", filter=Q(method__in=["bank", "cash"])),
        manual_gross_cents=Sum("amount_cents", filter=Q(method__in=["bank", "cash"])),
    )
    manual = {
        "count": payments["manual_count"], "gross_cents": payments["manual_gross_cents"],
    }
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


def board_permissions(request):
    """Fresh global finance read/manage projection; shared only per HTTP render."""
    flags = cached_projection(request, "board-navigation-flags", lambda: None)
    if flags is not None:
        return bool(flags.get("finances")), bool(flags.get("finances-manage"))

    def load():
        from . import access as payment_access

        granted = payment_access.global_permissions(request)
        return bool(granted), payment_access.MANAGE in granted

    return cached_projection(request, "payments-board-permissions", load)


def board_section(request, *, access_flags=None, bound_member=BOARD_MEMBER_UNSET):
    """Aggregated finance board section; only global read/manage permissions."""
    del access_flags, bound_member
    from django.urls import reverse

    from website.dashboard import (
        DashboardCell,
        DashboardColumn,
        DashboardLink,
        DashboardMetric,
        DashboardRow,
        DashboardSection,
        board_member_allowed,
    )

    if not board_member_allowed(request):
        return None
    read, manage = board_permissions(request)
    if not read:
        return None

    today = timezone.localdate()
    selected = ColonyReportingYear.objects.order_by("-year").first()
    receivable, receivable_error = _receivable_context(today)
    credit, credit_error = _credit_context()
    quarantine = _quarantine_context()
    ledger = _ledger_context()
    liability = _liability_context(selected)
    cashbook = _cashbook_context()
    date_label = today.strftime("%d.%m.%Y")
    unknown = bool(
        receivable_error or credit_error or liability["liabilities_error"]
        or liability["liabilities"] is None or cashbook["accounts_overflow"]
        or cashbook["cashbook_error"] or "unbekannt" in quarantine["quarantine_total"]
        or "unbekannt" in liability["liability_open_total"]
        or "unbekannt" in liability["liability_rebate_total"]
        or "unbekannt" in receivable["open_receivables_total"]
        or "unbekannt" in receivable["overdue_total"]
        or "unbekannt" in receivable["due_soon_total"]
        or "unbekannt" in credit["credit_total"]
        or "unbekannt" in cashbook["cashbook_total"]
    )
    metrics = (
        DashboardMetric(
            "Offene Forderungen", receivable["open_receivables_total"],
            f"{receivable['open_receivables_hint']} · Stichtag {date_label}",
            "file", "primary",
        ),
        DashboardMetric(
            "Überfällige Forderungen", receivable["overdue_total"],
            f"{receivable['overdue_hint']} · Stichtag {date_label}",
            "alert-circle",
        ),
        DashboardMetric(
            "Fällig in 30 Tagen", receivable["due_soon_total"],
            f"{receivable['due_soon_hint']} · Stichtag {date_label}",
            "clock",
        ),
        DashboardMetric(
            "Unzugeordnetes Guthaben", credit["credit_total"], credit["credit_hint"],
            "tag",
        ),
        DashboardMetric(
            "Quarantäne / Prüffälle", quarantine["quarantine_total"],
            f"{quarantine['quarantine_count']} Fälle · Dublettenprüfungen: "
            f"{quarantine['duplicate_count']}",
            "shield",
        ),
        DashboardMetric(
            "Offene Verbandsverbindlichkeiten",
            liability["liability_open_total"],
            (f"Beitragsjahr {selected.year}" if selected is not None
             else "Kein Beitragsjahr eingerichtet – unbekannt"),
            "link",
        ),
        DashboardMetric(
            "Kassenbestand gesamt", cashbook["cashbook_total"],
            cashbook["cashbook_total_hint"], "tag",
        ),
    )
    ledger_hint = (
        f"{ledger['payment_count']} Belege; manuell Überweisung/Bar: "
        f"{ledger['manual_payment_count']} ({ledger['manual_payment_gross']}); "
        "Gebühren und Netto unbekannt."
    )
    liability_hint = (
        liability["liabilities_error"] if liability["liabilities_error"]
        else ("Soll/Ist aus abgerechneten Positionen und dokumentierten Abführungen"
              if selected is not None else "Kein Beitragsjahr eingerichtet – unbekannt")
    )
    rows = (
        DashboardRow("Zahlungseingänge brutto (Ledger)", (
            DashboardCell(ledger["payment_gross"], True),
            DashboardCell(ledger_hint),
        )),
        DashboardRow("Spenden verbleibend", (
            DashboardCell(ledger["donation_remaining"], True),
            DashboardCell(ledger["donation_hint"]),
        )),
        DashboardRow("Rückbuchungen / Erstattungen", (
            DashboardCell(ledger["refund_total"], True),
            DashboardCell(ledger["refund_hint"]),
        )),
        DashboardRow("Freies Guthaben", (
            DashboardCell(credit["credit_total"], True),
            DashboardCell(credit["credit_hint"]),
        )),
        DashboardRow("Quarantäne / Prüffälle", (
            DashboardCell(quarantine["quarantine_total"], True),
            DashboardCell(f"{quarantine['quarantine_count']} Fälle · dokumentierte "
                          f"Dublettenprüfungen: {quarantine['duplicate_count']}"),
        )),
        DashboardRow("Offene Verbandsverbindlichkeiten", (
            DashboardCell(liability["liability_open_total"], True),
            DashboardCell(liability_hint),
        )),
        DashboardRow("Enthaltene Kreisrückvergütung", (
            DashboardCell(liability["liability_rebate_total"], True),
            DashboardCell("Im Brutto enthalten, nicht zusätzlich erhoben"),
        )),
        DashboardRow("Kassenbestand gesamt", (
            DashboardCell(cashbook["cashbook_total"], True),
            DashboardCell(cashbook["cashbook_total_hint"]),
        )),
    )
    links = [
        DashboardLink("Kassierer-Dashboard öffnen", reverse("payments:cashier_dashboard"), "dashboard"),
        DashboardLink("Kasse / Kassenbuch öffnen", reverse("cashbook:index"), "tag"),
        DashboardLink("Zahlungen prüfen", reverse("payments:index"), "file"),
        DashboardLink("Zahlungen mit Guthaben", reverse("payments:index") + "?status=credit", "link"),
    ]
    if manage:
        links.append(DashboardLink("Zahlungserinnerungen öffnen", reverse("payments:fee_reminders"), "mail"))
    return DashboardSection(
        "Finanzen im Überblick",
        (), "",
        priority=21, metrics=metrics,
        columns=(DashboardColumn("Wert", True), DashboardColumn("Hinweis")),
        rows=rows, links=tuple(links), as_of=today,
        note=("Aggregierte Kennzahlen ohne Einzelmitglieds-, Spender- oder Kontodaten. "
              "Mitglieds-Ledger und Kassenbestände werden getrennt ausgewiesen und nicht addiert. "
              "Unbekannt ist nicht 0."),
        key="board-finances", icon="tag",
        status_label=("Teilweise unbekannt – keine unvollständige Summe" if unknown else ""),
        status_tone=("warning" if unknown else "neutral"),
        status_icon=("alert-circle" if unknown else "info"),
    )
