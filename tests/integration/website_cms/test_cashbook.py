"""PostgreSQL integration tests for the manual cash book (#66-cash)."""
import csv
import io
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from html import unescape
from http import HTTPStatus
from threading import Barrier
from uuid import uuid4

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, close_old_connections, connection, connections, transaction
from django.test import Client, RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant, Role, RoleAssignment, RolePermission
from accounts.permissions import PermissionCode
from cashbook import forms as cashbook_forms
from cashbook import selectors, services
from cashbook.models import (
    MAX_CENTS,
    CashAccount,
    CashAudit,
    CashEntry,
    CashLedgerLink,
    CashPeriodEvent,
    CashReconciliation,
    CashTransfer,
)
from members.models import Member
from payments import balances, ledger
from payments.models import Payment
from website import portal

from .helpers import account

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

MANAGE = PermissionCode.PAYMENTS_MANAGE
READ = PermissionCode.PAYMENTS_READ
OPENING_250_CENTS = 25_000
CENTS_6 = 600
CENTS_14 = 1_400
CENTS_15 = 1_500
CENTS_20 = 2_000
CENTS_40 = 4_000
CENTS_50 = 5_000
CENTS_60 = 6_000
CENTS_70 = 7_000
CENTS_80 = 8_000
CENTS_100 = 10_000
CENTS_145 = 14_500
CENTS_150 = 15_000
DIFFERENCE_CENTS = -500
PAIR_COUNT = 2
THREE_ENTRIES = 3
QUERY_BUDGET = 100
OVERFLOW_ACCOUNTS = 101
MAX_OPENING_TEXT = "10000000000.00"
LEDGER_REFUND_LINK_CENTS = 500
OPENING_INITIAL_CENTS = 500
EXPECTED_LINKED_ENTRIES = 2
EXPECTED_SEQUENCE_ENTRIES = 4
LARGE_AMOUNT_TEXT = "9" * 5000 + ".00"
PRIOR_RECONCILIATION_CENTS = 9_000
CURRENT_RECONCILIATION_CENTS = 11_000
LEDGER_PAYMENT_CENTS = 2_000
LEDGER_REFUND_CENTS = 500
LEDGER_CLOSING_CENTS = 11_500


def hidden_inputs(response):
    values = {}
    for tag in re.findall(r"<input\b[^>]*>", response.content.decode()):
        if 'type="hidden"' not in tag:
            continue
        name = re.search(r'name="([^"]+)"', tag)
        value = re.search(r'value="([^"]*)"', tag)
        if name:
            values[name.group(1)] = unescape(value.group(1)) if value else ""
    return values


def close_period_via_form(client, account_obj, year, reason="Abschluss"):
    path = reverse("cashbook:period_close", args=[account_obj.pk])
    hidden = hidden_inputs(client.get(path + f"?jahr={year}"))
    return client.post(path, {
        "year": year, "reason": reason, "submission_id": str(uuid4()),
        "preview_token": hidden["preview_token"],
        "expected_balance_cents": hidden["expected_balance_cents"],
    })


def reopen_period_via_form(client, account_obj, year, reason="Wiedereröffnung"):
    path = reverse("cashbook:period_reopen", args=[account_obj.pk])
    hidden = hidden_inputs(client.get(path + f"?jahr={year}"))
    return client.post(path, {
        "year": year, "reason": reason, "submission_id": str(uuid4()),
        "expected_close_event": hidden["expected_close_event"],
    })


def parse_export_rows(content):
    reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig")), delimiter=";")
    return list(reader)


def submit_rendered_form(client, url, payload, hidden_name="submission_id"):
    page = client.get(url)
    assert page.status_code == HTTPStatus.OK
    hidden = hidden_inputs(page)
    assert hidden.get(hidden_name)
    merged = {key: value for key, value in hidden.items()
              if key in {"submission_id", "expected", "preview_token",
                         "expected_balance_cents", "expected_close_event"}}
    merged.update(payload)
    return client.post(url, merged)


def request_for(user, client, method="POST"):
    request = getattr(RequestFactory(), method.lower())("/")
    request.user, request.session = user, client.session
    return request


def account_data(name="Vereinsbank", kind="bank", opening="100.00", day=None, **changes):
    return {
        "name": name, "kind": kind, "description": "Synthetisches Konto",
        "opening_on": (day or timezone.localdate() - timedelta(days=30)).isoformat(),
        "opening": opening, "opening_reference": "Synthetischer Belegnachweis",
        "submission_id": str(uuid4()),
    } | changes


def create_account(client, **changes):
    data = account_data(**changes)
    response = client.post(reverse("cashbook:account_create"), data)
    assert response.status_code == HTTPStatus.FOUND, response.context["form"].errors if response.context else ""
    return CashAccount.objects.get(name=data["name"])


def entry_data(account_id, **changes):
    return {
        "booking_date": timezone.localdate().isoformat(),
        "direction": "in", "category": "income", "amount": "50.00",
        "reference": "Beleg 1", "purpose": "Synthetische Einnahme",
        "counterparty": "Synthetischer Zahler", "payment": "", "refund": "",
        "reason": "", "submission_id": str(uuid4()),
    } | changes


def post_entry(client, account, **changes):
    return client.post(reverse("cashbook:entry_create", args=[account.pk]),
                       entry_data(account.pk, **changes))


def test_cashbook_permissions_scopes_mfa_csrf_and_revocation(local_cms):
    actor, manager = account("cashbook-manager", MANAGE)
    _, reader = account("cashbook-reader", READ)
    _, scoped = account("cashbook-scoped", MANAGE, scope=("payments", "1"))
    _, no_mfa = account("cashbook-no-mfa", MANAGE, verified=False)
    _, outsider = account("cashbook-outsider", PermissionCode.MEMBERS_READ)
    account_obj = create_account(manager)
    index = reverse("cashbook:index")
    detail = reverse("cashbook:account_detail", args=[account_obj.pk])
    annual = reverse("cashbook:annual_report")
    for denied in (Client(), scoped, no_mfa, outsider):
        assert denied.get(index).status_code == HTTPStatus.FORBIDDEN
        assert denied.get(detail).status_code == HTTPStatus.FORBIDDEN
        assert denied.get(annual).status_code == HTTPStatus.FORBIDDEN
        assert denied.post(reverse("cashbook:account_create"), account_data("Verboten")).status_code == HTTPStatus.FORBIDDEN
    assert reader.get(index).status_code == HTTPStatus.OK
    assert reader.get(detail).status_code == HTTPStatus.OK
    assert reader.get(annual).status_code == HTTPStatus.OK
    assert reader.post(reverse("cashbook:account_create"), account_data("Leser verboten")).status_code == HTTPStatus.FORBIDDEN
    assert reader.post(reverse("cashbook:entry_create", args=[account_obj.pk]), entry_data(account_obj.pk)).status_code == HTTPStatus.FORBIDDEN
    response = reader.get(detail)
    assert portal.navigation_permissions(response.wsgi_request)["finances"]
    assert portal.NAVIGATION["finances"].matches(response.wsgi_request.resolver_match)
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = manager.cookies
    assert strict.post(reverse("cashbook:account_create"), account_data("Kein CSRF")).status_code == HTTPStatus.FORBIDDEN
    assert not CashAccount.objects.filter(name="Kein CSRF").exists()
    assert manager.get(index).status_code == HTTPStatus.OK
    DirectPermissionGrant.objects.filter(user=actor, permission=MANAGE).update(revoked_at=timezone.now())
    assert manager.get(index).status_code == HTTPStatus.FORBIDDEN
    assert manager.post(reverse("cashbook:entry_create", args=[account_obj.pk]), entry_data(account_obj.pk)).status_code == HTTPStatus.FORBIDDEN
    assert not CashEntry.objects.exists()


def test_account_opening_is_immutable_and_changes_are_revisioned_and_audited(local_cms):
    actor, client = account("cashbook-account-admin", MANAGE)
    opening = timezone.localdate() - timedelta(days=20)
    data = account_data("Bankkonto", opening="250.00", day=opening)
    response = client.post(reverse("cashbook:account_create"), data)
    assert response.status_code == HTTPStatus.FOUND
    account_obj = CashAccount.objects.get(name="Bankkonto")
    assert account_obj.opening_cents == OPENING_250_CENTS and account_obj.opening_on == opening
    # Same submission replays idempotently; changed payload is rejected.
    assert client.post(reverse("cashbook:account_create"), data).status_code == HTTPStatus.FOUND
    assert CashAccount.objects.count() == 1
    assert client.post(
        reverse("cashbook:account_create"), data | {"opening": "251.00"},
    ).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(
        reverse("cashbook:account_create"), account_data("BANKKONTO"),
    ).status_code == HTTPStatus.BAD_REQUEST
    for bad in ({"opening": "-1.00"}, {"opening": "10.001"},
                {"opening_on": (timezone.localdate() + timedelta(days=1)).isoformat()}):
        assert client.post(reverse("cashbook:account_create"), account_data("Ungültig", **bad)).status_code == HTTPStatus.BAD_REQUEST
    assert not CashAccount.objects.filter(name="Ungültig").exists()
    edit = reverse("cashbook:account_edit", args=[account_obj.pk])
    edit_data = {
        "expected": account_obj.revision, "name": "Bankkonto neu",
        "description": "Geändert", "is_active": "on",
    }
    assert client.post(edit, edit_data | {"expected": 99}).status_code == HTTPStatus.BAD_REQUEST
    assert client.get(edit).status_code == HTTPStatus.OK
    assert client.post(edit, edit_data).status_code == HTTPStatus.FOUND
    account_obj.refresh_from_db()
    assert account_obj.name == "Bankkonto neu" and account_obj.revision == 1
    assert account_obj.opening_cents == OPENING_250_CENTS
    audit = CashAudit.objects.get(account=account_obj, action="account_update")
    assert audit.actor == actor
    assert audit.details["before"]["name"] == "Bankkonto"
    assert audit.details["after"]["name"] == "Bankkonto neu"
    detail = client.get(reverse("cashbook:account_detail", args=[account_obj.pk]))
    detail_html = detail.content.decode()
    assert "Konto geändert" in detail_html and "account_update" not in detail_html
    assert "Bezeichnung: Bankkonto → Bankkonto neu" in detail_html
    assert "Beschreibung: Synthetisches Konto → Geändert" in detail_html
    with pytest.raises(ValueError):
        account_obj.opening_cents = 1
        account_obj.save()
    with pytest.raises(ValueError):
        CashAccount.objects.filter(pk=account_obj.pk).update(opening_cents=1)
    with pytest.raises(ValueError):
        CashAccount.objects.bulk_update([account_obj], ["opening_cents"])
    with pytest.raises(ValueError):
        CashAccount.objects.bulk_update([account_obj], ["opening_on"])
    with pytest.raises(ValueError):
        CashAccount.objects.bulk_create(
            [account_obj], update_conflicts=True, unique_fields=["id"],
            update_fields=["opening_cents"],
        )
    with pytest.raises(ValueError):
        account_obj.delete()


def test_manual_entries_nonnegative_chronology_and_voucher_numbers(local_cms):
    actor, client = account("cashbook-booker", MANAGE)
    today = timezone.localdate()
    account_obj = create_account(client, opening="100.00", day=today - timedelta(days=10))
    # Invalid input and overdraft fail closed without rows.
    assert post_entry(client, account_obj, amount="0.00").status_code == HTTPStatus.BAD_REQUEST
    assert post_entry(client, account_obj, amount="-5.00").status_code == HTTPStatus.BAD_REQUEST
    assert post_entry(client, account_obj, direction="out", category="expense",
                      amount="100.01").status_code == HTTPStatus.BAD_REQUEST
    assert post_entry(client, account_obj, direction="in", category="expense").status_code == HTTPStatus.BAD_REQUEST
    assert post_entry(client, account_obj, booking_date=(today + timedelta(days=1)).isoformat()).status_code == HTTPStatus.BAD_REQUEST
    assert post_entry(client, account_obj, booking_date=(today - timedelta(days=11)).isoformat()).status_code == HTTPStatus.BAD_REQUEST
    assert not CashEntry.objects.exists()
    # Income, then a backdated expense that would make the earlier day negative is rejected.
    assert post_entry(client, account_obj, amount="50.00",
                      booking_date=(today - timedelta(days=1)).isoformat()).status_code == HTTPStatus.FOUND
    assert post_entry(client, account_obj, direction="out", category="expense", amount="120.00",
                      booking_date=(today - timedelta(days=5)).isoformat()).status_code == HTTPStatus.BAD_REQUEST
    assert post_entry(client, account_obj, direction="out", category="expense", amount="70.00",
                      booking_date=(today - timedelta(days=5)).isoformat()).status_code == HTTPStatus.FOUND
    entries = list(CashEntry.objects.order_by("voucher_number"))
    assert len(entries) == PAIR_COUNT
    assert [item.voucher_number for item in entries] == [
        f"KB-{today.year}-000001", f"KB-{today.year}-000002",
    ]
    assert selectors.account_balance(account_obj) == CENTS_80
    summary = selectors.period_summary(today.year, [account_obj.pk])[0].summary
    assert summary["income_cents"] == CENTS_50
    assert summary["expense_cents"] == CENTS_70
    assert summary["closing_cents"] == CENTS_80
    assert CashAudit.objects.filter(account=account_obj, action="entry_create").count() == PAIR_COUNT
    account_obj.is_active = False
    account_obj.save(update_fields=["is_active"])
    assert post_entry(client, account_obj, amount="1.00").status_code == HTTPStatus.BAD_REQUEST
    assert CashEntry.objects.count() == PAIR_COUNT


def test_ledger_links_are_unique_and_never_auto_book_or_double_count(local_cms):
    actor, client = account("cashbook-ledger", MANAGE)
    member = Member.objects.create(member_number="CB-LEDGER", given_names="Demo", family_name="Biene")
    today = timezone.localdate()
    payment = ledger.record_manual_payment(
        member=member, source="cashbook-test", reference="receipt-1", amount_cents=2000,
        method="bank", reason="Synthetischer Zahlungseingang", actor=actor,
        donation_cents=500, details=ledger.ReceiptDetails(received_on=today),
    )
    assert not CashEntry.objects.exists()
    account_obj = create_account(client, opening="0.00", day=today - timedelta(days=5))
    # Mismatched amount or missing payment is rejected.
    assert post_entry(client, account_obj, category="ledger_payment", direction="in",
                      amount="19.99", payment=str(payment.pk)).status_code == HTTPStatus.BAD_REQUEST
    assert post_entry(client, account_obj, category="ledger_payment", direction="in",
                      amount="20.00", payment="").status_code == HTTPStatus.BAD_REQUEST
    data = entry_data(
        account_obj.pk, category="ledger_payment", direction="in", amount="20.00",
        purpose="Dokumentation Bankeingang", payment=str(payment.pk),
    )
    assert client.post(reverse("cashbook:entry_create", args=[account_obj.pk]), data).status_code == HTTPStatus.FOUND
    assert client.post(reverse("cashbook:entry_create", args=[account_obj.pk]), data).status_code == HTTPStatus.FOUND
    assert CashEntry.objects.filter(payment=payment).count() == 1
    duplicate = entry_data(account_obj.pk, category="ledger_payment", direction="in", amount="20.00",
                           purpose="Zweite Zuordnung", payment=str(payment.pk))
    assert client.post(reverse("cashbook:entry_create", args=[account_obj.pk]), duplicate).status_code == HTTPStatus.BAD_REQUEST
    # The linked ledger entry does not become "sonstige Einnahmen".
    summary = selectors.period_summary(today.year, [account_obj.pk])[0].summary
    assert summary["income_cents"] == 0
    assert summary["ledger_payment_cents"] == CENTS_20
    assert summary["closing_cents"] == CENTS_20
    assert balances.credit(payment) == CENTS_15
    # A refund can be linked once as an outflow; cash balance still covers it.
    refund = ledger.record_refund(
        payment=payment, source="cashbook-test", reference="refund-1", amount_cents=600,
        kind="refund", reason="Synthetische Erstattung", actor=actor,
        donation_cents=100, occurred_on=today,
    )
    refund_data = entry_data(
        account_obj.pk, category="ledger_refund", direction="out", amount="6.00",
        booking_date=today.isoformat(), purpose="Dokumentation Erstattung", refund=str(refund.pk),
    )
    assert client.post(reverse("cashbook:entry_create", args=[account_obj.pk]), refund_data).status_code == HTTPStatus.FOUND
    summary = selectors.period_summary(today.year, [account_obj.pk])[0].summary
    assert summary["ledger_refund_cents"] == CENTS_6
    assert summary["closing_cents"] == CENTS_14
    report = client.get(reverse("cashbook:annual_report") + f"?jahr={today.year}")
    report_html = report.content.decode()
    assert "Ledger-Zahlungen" in report_html and "Ledger-Rückbuchungen" in report_html
    assert "20,00 €" in report_html and "6,00 €" in report_html
    assert "{{" not in report_html
    detail = client.get(reverse("cashbook:account_detail", args=[account_obj.pk]) + f"?jahr={today.year}")
    assert "{{" not in detail.content.decode()
    assert not Payment.objects.filter(reference="cashbook-test").exclude(pk=payment.pk).exists()


def test_storno_and_correction_are_immutable_and_audited(local_cms):
    actor, client = account("cashbook-corrections", MANAGE)
    today = timezone.localdate()
    source = create_account(client, name="Barkasse", kind="cash", opening="100.00",
                            day=today - timedelta(days=10))
    assert post_entry(client, source, amount="50.00", purpose="Sonstige Einnahme").status_code == HTTPStatus.FOUND
    income = CashEntry.objects.get(account=source, category="income")
    reverse_path = reverse("cashbook:entry_reverse", args=[source.pk, income.pk])
    reverse_data = {"booking_date": today.isoformat(), "reason": "Falsch erfasst",
                    "submission_id": str(uuid4())}
    assert client.get(reverse_path).status_code == HTTPStatus.OK
    assert client.post(reverse_path, reverse_data | {"reason": ""}).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(reverse_path, reverse_data).status_code == HTTPStatus.FOUND
    assert client.post(reverse_path, reverse_data).status_code == HTTPStatus.FOUND
    assert CashEntry.objects.filter(reversal_of=income).count() == 1
    assert client.post(reverse_path, reverse_data | {"reason": "Anders"}).status_code == HTTPStatus.BAD_REQUEST
    reversed_entry = CashEntry.objects.get(reversal_of=income)
    assert reversed_entry.category == "reversal" and reversed_entry.direction == "out"
    assert selectors.account_balance(source) == CENTS_100
    summary = selectors.period_summary(today.year, [source.pk])[0].summary
    assert summary["gross_income_cents"] == CENTS_50
    assert summary["income_reversal_cents"] == CENTS_50
    assert summary["income_cents"] == 0
    assert client.post(
        reverse("cashbook:entry_reverse", args=[source.pk, reversed_entry.pk]),
        {"booking_date": today.isoformat(), "reason": "Doppelt", "submission_id": str(uuid4())},
    ).status_code == HTTPStatus.BAD_REQUEST
    assert post_entry(client, source, direction="out", category="expense", amount="30.00",
                      purpose="Material").status_code == HTTPStatus.FOUND
    expense = CashEntry.objects.get(account=source, category="expense")
    correct_path = reverse("cashbook:entry_correct", args=[source.pk, expense.pk])
    correct_data = {
        "booking_date": today.isoformat(), "direction": "out", "category": "expense",
        "amount": "20.00", "reference": "Korr-1", "purpose": "Material korrigiert",
        "counterparty": "", "reason": "Rechenfehler", "submission_id": str(uuid4()),
    }
    assert client.get(correct_path).status_code == HTTPStatus.OK
    assert client.post(correct_path, correct_data | {"amount": "10.001"}).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(correct_path, correct_data).status_code == HTTPStatus.FOUND
    assert client.post(correct_path, correct_data).status_code == HTTPStatus.FOUND
    replacement = CashEntry.objects.get(corrects=expense)
    assert replacement.amount_cents == CENTS_20
    assert CashEntry.objects.filter(reversal_of=expense).count() == 1
    assert client.post(correct_path, correct_data | {"reason": "Anders"}).status_code == HTTPStatus.BAD_REQUEST
    assert selectors.account_balance(source) == CENTS_80
    summary = selectors.period_summary(today.year, [source.pk])[0].summary
    assert summary["expense_cents"] == CENTS_20
    with pytest.raises(ValueError):
        replacement.delete()
    with pytest.raises(ValueError):
        CashEntry.objects.filter(pk=replacement.pk).update(amount_cents=1)
    detail = client.get(reverse("cashbook:account_detail", args=[source.pk]) + f"?jahr={today.year}")
    assert detail.status_code == HTTPStatus.OK
    assert "storniert" in detail.content.decode()
    assert CashAudit.objects.filter(action="entry_reverse").exists()
    assert CashAudit.objects.filter(action="entry_correct").exists()


def test_transfer_is_neutral_immutable_and_audited(local_cms):
    actor, client = account("cashbook-transfers", MANAGE)
    today = timezone.localdate()
    source = create_account(client, name="Umbuchung Barkasse", kind="cash", opening="100.00",
                            day=today - timedelta(days=10))
    target = create_account(client, name="Umbuchung Bank", kind="bank", opening="20.00",
                            day=today - timedelta(days=10))
    transfer_path = reverse("cashbook:transfer_create")
    transfer_data = {
        "from_account": str(source.pk), "to_account": str(target.pk),
        "booking_date": today.isoformat(), "amount": "40.00", "reference": "Umb-1",
        "purpose": "Bargeld eingezahlt", "submission_id": str(uuid4()),
    }
    assert client.post(transfer_path, transfer_data | {"to_account": str(source.pk)}).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(transfer_path, transfer_data | {"amount": "500.00"}).status_code == HTTPStatus.BAD_REQUEST
    response = client.post(transfer_path, transfer_data)
    assert response.status_code == HTTPStatus.FOUND, response.context["form"].errors if response.context else response.content
    assert client.post(transfer_path, transfer_data).status_code == HTTPStatus.FOUND
    transfer = CashTransfer.objects.get()
    assert transfer.entries.count() == PAIR_COUNT
    assert selectors.account_balance(source) == CENTS_60
    assert selectors.account_balance(target) == CENTS_60
    assert selectors.annual_report(today.year)["totals"]["transfer_in_cents"] == CENTS_40
    assert selectors.annual_report(today.year)["totals"]["transfer_out_cents"] == CENTS_40
    assert selectors.annual_report(today.year)["totals"]["transfer_balanced"]
    summary = selectors.period_summary(today.year, [source.pk])[0].summary
    assert summary["income_cents"] == 0 and summary["expense_cents"] == 0
    assert summary["transfer_out_cents"] == CENTS_40 and summary["transfer_in_cents"] == 0
    reverse_transfer_path = reverse("cashbook:transfer_reverse", args=[transfer.pk])
    reverse_transfer_data = {"booking_date": today.isoformat(), "reason": "Falsches Konto",
                             "submission_id": str(uuid4())}
    assert client.post(reverse_transfer_path, reverse_transfer_data).status_code == HTTPStatus.FOUND
    assert client.post(reverse_transfer_path, reverse_transfer_data).status_code == HTTPStatus.FOUND
    assert CashTransfer.objects.filter(reversal_of=transfer).count() == 1
    assert selectors.account_balance(source) == CENTS_100
    assert selectors.account_balance(target) == CENTS_20
    assert client.post(
        reverse("cashbook:entry_reverse", args=[source.pk, transfer.entries.get(account=source).pk]),
        {"booking_date": today.isoformat(), "reason": "Einzeln", "submission_id": str(uuid4())},
    ).status_code == HTTPStatus.BAD_REQUEST
    with pytest.raises(ValueError):
        transfer.delete()
    assert CashAudit.objects.filter(action="transfer_reverse").count() == PAIR_COUNT
    detail = client.get(reverse("cashbook:account_detail", args=[source.pk]) + f"?jahr={today.year}")
    assert detail.status_code == HTTPStatus.OK
    assert "storniert" in detail.content.decode() and "Umbuchung" in detail.content.decode()


def test_period_close_locks_and_reopen_requires_reason(local_cms):
    actor, client = account("cashbook-period", MANAGE)
    today = timezone.localdate()
    account_obj = create_account(client, opening="100.00", day=today - timedelta(days=20))
    other = create_account(client, name="Zweitkonto", opening="50.00", day=today - timedelta(days=20))
    assert post_entry(client, account_obj, amount="50.00").status_code == HTTPStatus.FOUND
    entry = CashEntry.objects.get(account=account_obj)
    close_path = reverse("cashbook:period_close", args=[account_obj.pk])
    close_page = client.get(close_path + f"?jahr={today.year}")
    assert close_page.status_code == HTTPStatus.OK
    close_hidden = hidden_inputs(close_page)
    close_data = {
        "year": today.year, "reason": "Jahresabschluss", "submission_id": str(uuid4()),
        "preview_token": close_hidden["preview_token"],
        "expected_balance_cents": close_hidden["expected_balance_cents"],
    }
    assert client.post(close_path, close_data).status_code == HTTPStatus.FOUND
    assert client.post(close_path, close_data).status_code == HTTPStatus.FOUND
    assert client.post(close_path, close_data | {"reason": "Anders"}).status_code == HTTPStatus.BAD_REQUEST
    event = CashPeriodEvent.objects.get(account=account_obj, kind="close")
    assert event.balance_cents == CENTS_150 and event.actor == actor
    assert client.post(close_path, close_data | {"submission_id": str(uuid4())}).status_code == HTTPStatus.BAD_REQUEST
    assert post_entry(client, account_obj, amount="1.00").status_code == HTTPStatus.BAD_REQUEST
    assert client.post(
        reverse("cashbook:entry_reverse", args=[account_obj.pk, entry.pk]),
        {"booking_date": today.isoformat(), "reason": "Gesperrt", "submission_id": str(uuid4())},
    ).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(
        reverse("cashbook:entry_correct", args=[account_obj.pk, entry.pk]),
        {"booking_date": today.isoformat(), "direction": "in", "category": "income",
         "amount": "40.00", "reference": "", "purpose": "Gesperrt", "counterparty": "",
         "reason": "Gesperrt", "submission_id": str(uuid4())},
    ).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(reverse("cashbook:transfer_create"), {
        "from_account": str(other.pk), "to_account": str(account_obj.pk),
        "booking_date": today.isoformat(), "amount": "10.00", "reference": "",
        "purpose": "Gesperrt", "submission_id": str(uuid4()),
    }).status_code == HTTPStatus.BAD_REQUEST
    assert not CashEntry.objects.filter(booking_date=today, purpose="Gesperrt").exists()
    assert client.post(reverse("cashbook:entry_create", args=[other.pk]), entry_data(other.pk)).status_code == HTTPStatus.FOUND
    reopen_path = reverse("cashbook:period_reopen", args=[account_obj.pk])
    reopen_page = client.get(reopen_path + f"?jahr={today.year}")
    assert reopen_page.status_code == HTTPStatus.OK
    reopen_hidden = hidden_inputs(reopen_page)
    reopen_data = {
        "year": today.year, "reason": "", "submission_id": str(uuid4()),
        "expected_close_event": reopen_hidden["expected_close_event"],
    }
    assert client.post(reopen_path, reopen_data).status_code == HTTPStatus.BAD_REQUEST
    reopen_missing_reason = reopen_data | {"reason": "Fehlerkorrektur"}
    # First invalid post may refresh hidden state; use the latest rendered hidden value.
    current_reopen_page = client.get(reopen_path + f"?jahr={today.year}")
    current_reopen_hidden = hidden_inputs(current_reopen_page)
    reopen_missing_reason["expected_close_event"] = current_reopen_hidden["expected_close_event"]
    assert client.post(reopen_path, reopen_missing_reason).status_code == HTTPStatus.FOUND
    assert client.post(reopen_path, reopen_missing_reason).status_code == HTTPStatus.FOUND
    assert client.post(
        reopen_path, reopen_missing_reason | {"reason": "Anders"},
    ).status_code == HTTPStatus.BAD_REQUEST
    reopened_response = post_entry(client, account_obj, amount="1.00")
    assert reopened_response.status_code == HTTPStatus.FOUND, (
        reopened_response.context["form"].errors if reopened_response.context else reopened_response.content
    )
    assert CashPeriodEvent.objects.filter(account=account_obj).count() == PAIR_COUNT


def test_reconciliation_documents_book_actual_difference_without_auto_correction(local_cms):
    actor, client = account("cashbook-reconcile", MANAGE)
    today = timezone.localdate()
    account_obj = create_account(client, opening="100.00", day=today - timedelta(days=20))
    assert post_entry(client, account_obj, amount="50.00").status_code == HTTPStatus.FOUND
    path = reverse("cashbook:reconcile", args=[account_obj.pk])
    page = client.get(path)
    assert page.status_code == HTTPStatus.OK
    assert b"150,00" in page.content
    data = {"as_of_date": today.isoformat(), "actual": "145.00",
            "note": "Kassensturz Differenz 5 EUR", "submission_id": str(uuid4())}
    assert client.post(path, data | {"actual": "-1.00"}).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(path, data | {"as_of_date": (today - timedelta(days=25)).isoformat()}).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(path, data).status_code == HTTPStatus.OK
    reconciliation = CashReconciliation.objects.get()
    assert reconciliation.book_balance_cents == CENTS_150
    assert reconciliation.actual_balance_cents == CENTS_145
    assert reconciliation.difference_cents == DIFFERENCE_CENTS
    assert CashAudit.objects.filter(account=account_obj, action="reconcile").exists()
    # Replay with same submission is idempotent; changed payload is rejected.
    assert client.post(path, data).status_code == HTTPStatus.OK
    assert CashReconciliation.objects.count() == 1
    assert client.post(path, data | {"actual": "140.00"}).status_code == HTTPStatus.BAD_REQUEST
    # Reconciliation does not create a correction booking.
    assert selectors.account_balance(account_obj) == CENTS_150
    assert CashEntry.objects.count() == 1


@pytest.mark.django_db(transaction=True)
def test_parallel_cashbook_writes_serialize_without_overdraft_or_duplicate_reversal(local_cms):
    actor, client = account("cashbook-race", MANAGE)
    today = timezone.localdate()
    account_obj = create_account(client, opening="100.00", day=today - timedelta(days=10))
    assert post_entry(client, account_obj, amount="50.00").status_code == HTTPStatus.FOUND
    entry = CashEntry.objects.get(account=account_obj)
    barrier = Barrier(2, timeout=10)

    def attempt(_index):
        close_old_connections()
        try:
            local_actor = type(actor).objects.get(pk=actor.pk)
            local_account = CashAccount.objects.get(pk=account_obj.pk)
            request = request_for(local_actor, client)
            barrier.wait()
            try:
                services.book_entry(request, local_account, services.EntryData(
                    booking_date=today, amount_cents=8000, direction="out", category="expense",
                    reference="", purpose="Race", counterparty="", reason="", submission_id=uuid4(),
                ))
                return "won"
            except ValidationError:
                return "lost"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(attempt, (0, 1)))
    assert results == ["lost", "won"]
    assert selectors.account_balance(CashAccount.objects.get(pk=account_obj.pk)) == CENTS_70
    assert CashEntry.objects.filter(account=account_obj, purpose="Race").count() == 1
    # Two parallel stornos of the same entry have one winner.
    barrier2 = Barrier(2, timeout=10)

    def reverse(_index):
        close_old_connections()
        try:
            local_actor = type(actor).objects.get(pk=actor.pk)
            local_entry = CashEntry.objects.get(pk=entry.pk)
            request = request_for(local_actor, client)
            barrier2.wait()
            try:
                services.reverse_entry(request, local_entry, services.ReverseData(
                    booking_date=today, reason="Race-Storno", submission_id=uuid4(),
                ))
                return "won"
            except ValidationError:
                return "lost"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(reverse, (0, 1)))
    assert results == ["lost", "won"]
    assert CashEntry.objects.filter(reversal_of=entry).count() == 1
    assert CashEntry.objects.filter(account=account_obj).count() == THREE_ENTRIES


def test_http_cashbook_workflow_and_annual_report_are_read_safe(local_cms):
    actor, client = account("cashbook-workflow", MANAGE)
    today = timezone.localdate()
    account_obj = create_account(client, opening="100.00", name="Kasse Arbeitsablauf",
                                 kind="cash", day=today - timedelta(days=15))
    assert post_entry(client, account_obj, amount="50.00", purpose="Mitgliedsbeitrag bar?",
                      reference="Bar-1", category="income").status_code == HTTPStatus.FOUND
    assert post_entry(client, account_obj, direction="out", category="expense", amount="15.00",
                      purpose="Material", reference="Beleg-2").status_code == HTTPStatus.FOUND
    detail = client.get(reverse("cashbook:account_detail", args=[account_obj.pk]) + f"?jahr={today.year}")
    assert detail.status_code == HTTPStatus.OK
    html = detail.content.decode()
    assert "KB-" in html and "Anfangsbestand" in html and "135,00 €" in html
    assert "storniert" not in html
    assert len(re.findall(r'\bid="([^"]+)"', html)) == len(set(re.findall(r'\bid="([^"]+)"', html)))
    # Reconcile and close through the UI, then render report and detail with history.
    assert client.post(reverse("cashbook:reconcile", args=[account_obj.pk]), {
        "as_of_date": today.isoformat(), "actual": "140.00", "note": "Kassensturz",
        "submission_id": str(uuid4()),
    }).status_code == HTTPStatus.OK
    close_path = reverse("cashbook:period_close", args=[account_obj.pk])
    close_hidden = hidden_inputs(client.get(close_path + f"?jahr={today.year}"))
    assert client.post(close_path, {
        "year": today.year, "reason": "Abschluss", "submission_id": str(uuid4()),
        "preview_token": close_hidden["preview_token"],
        "expected_balance_cents": close_hidden["expected_balance_cents"],
    }).status_code == HTTPStatus.FOUND
    report_path = reverse("cashbook:annual_report") + f"?jahr={today.year}"
    before = CashAudit.objects.count()
    report = client.get(report_path)
    assert report.status_code == HTTPStatus.OK
    report_html = report.content.decode()
    assert "Jahresbericht Kasse" in report_html
    assert "Kasse Arbeitsablauf" in report_html
    assert "Sonstige Einnahmen" in report_html and "Sonstige Ausgaben" in report_html
    assert "Abgeschlossen" in report_html and "Kassensturz" in report_html
    assert len(re.findall(r'\bid="([^"]+)"', report_html)) == len(set(re.findall(r'\bid="([^"]+)"', report_html)))
    assert CashAudit.objects.count() == before
    assert client.get(reverse("cashbook:annual_report") + "?jahr=abc").status_code == HTTPStatus.BAD_REQUEST
    # GET on write routes remains read-only.
    write_get_paths = [
        reverse("cashbook:account_create"),
        reverse("cashbook:entry_create", args=[account_obj.pk]),
        reverse("cashbook:reconcile", args=[account_obj.pk]),
        reverse("cashbook:period_close", args=[account_obj.pk]),
        reverse("cashbook:period_reopen", args=[account_obj.pk]),
        reverse("cashbook:transfer_create"),
    ]
    for path in write_get_paths:
        response = client.get(path)
        assert response.status_code == HTTPStatus.OK
    assert CashEntry.objects.count() == PAIR_COUNT
    assert CashAudit.objects.count() == before


def test_cashbook_database_constraints_reject_invalid_rows(local_cms):
    actor, client = account("cashbook-constraints", MANAGE)
    today = timezone.localdate()
    first = create_account(client, name="DB-Bank", opening="100.00", day=today - timedelta(days=5))
    invalid_entries = [
        {"category": "income", "direction": "out"},
        {"category": "expense", "direction": "in"},
        {"category": "ledger_payment", "direction": "in"},
        {"category": "ledger_refund", "direction": "out"},
        {"category": "reversal", "direction": "in"},
        {"category": "transfer", "direction": "in"},
        {"category": "income", "direction": "in", "amount_cents": 0},
    ]
    for index, changes in enumerate(invalid_entries):
        values = {
            "account": first, "booking_date": today, "amount_cents": 100, "direction": "in",
            "category": "income", "voucher_number": f"DB-{index}", "purpose": "Ungültig",
            "submission_id": uuid4(), "actor": actor,
        } | changes
        with pytest.raises(IntegrityError), transaction.atomic():
            CashEntry.objects.create(**values)
    assert not CashEntry.objects.exists()
    with pytest.raises(IntegrityError), transaction.atomic():
        CashTransfer.objects.create(
            from_account=first, to_account=first, booking_date=today, amount_cents=100,
            purpose="Selbst", submission_id=uuid4(), actor=actor,
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        CashReconciliation.objects.create(
            account=first, as_of_date=today, book_balance_cents=100,
            actual_balance_cents=50, difference_cents=0, note="Falsche Differenz",
            submission_id=uuid4(), actor=actor,
        )
    with pytest.raises(IntegrityError), transaction.atomic():
        CashPeriodEvent.objects.create(
            account=first, year=today.year, kind="reopen", balance_cents=None, reason="",
            submission_id=uuid4(), actor=actor,
        )
    with pytest.raises(ValidationError):
        services.book_entry(request_for(actor, client), first, services.EntryData(
            booking_date=today, amount_cents=20000, direction="out", category="expense",
            reference="", purpose="Überbestand", counterparty="", reason="", submission_id=uuid4(),
        ))
    assert not CashEntry.objects.exists()


def test_cashbook_lists_and_report_queries_do_not_grow_per_entry(local_cms):
    actor, client = account("cashbook-query", MANAGE)
    today = timezone.localdate()
    account_obj = create_account(client, opening="1000.00", day=today - timedelta(days=30))
    assert post_entry(client, account_obj, amount="10.00").status_code == HTTPStatus.FOUND

    def count(path):
        with CaptureQueriesContext(connection) as captured:
            response = client.get(path)
        assert response.status_code == HTTPStatus.OK
        return len(captured)

    index = reverse("cashbook:index")
    detail = reverse("cashbook:account_detail", args=[account_obj.pk]) + f"?jahr={today.year}"
    report = reverse("cashbook:annual_report") + f"?jahr={today.year}"
    baseline = {path: count(path) for path in (index, detail, report)}
    for _ in range(20):
        assert post_entry(client, account_obj, amount="1.00").status_code == HTTPStatus.FOUND
    for path in (index, detail, report):
        assert count(path) <= baseline[path] + 2, (path, baseline[path], count(path))
    assert baseline[index] <= QUERY_BUDGET
    assert baseline[detail] <= QUERY_BUDGET
    assert baseline[report] <= QUERY_BUDGET


def test_hidden_fields_render_and_browser_like_account_posts_succeed(local_cms):
    actor, client = account("cashbook-hidden-account", MANAGE)
    today = timezone.localdate()
    create_url = reverse("cashbook:account_create")
    response = submit_rendered_form(client, create_url, account_data(
        "Formularbank", opening="100.00", day=today - timedelta(days=5),
    ))
    assert response.status_code == HTTPStatus.FOUND
    account_obj = CashAccount.objects.get(name="Formularbank")
    edit_url = reverse("cashbook:account_edit", args=[account_obj.pk])
    response = submit_rendered_form(client, edit_url, {
        "name": "Formularbank neu", "description": "Geändert", "is_active": "on",
    }, hidden_name="expected")
    assert response.status_code == HTTPStatus.FOUND
    account_obj.refresh_from_db()
    assert account_obj.name == "Formularbank neu" and account_obj.revision == 1
    missing = account_data("Ohne Hidden", day=today) | {"submission_id": ""}
    assert client.post(create_url, missing).status_code == HTTPStatus.BAD_REQUEST


def test_write_forms_accept_hidden_submission_from_rendered_html(local_cms):
    actor, client = account("cashbook-hidden-forms", MANAGE)
    today = timezone.localdate()
    account_obj = create_account(client, opening="100.00", day=today - timedelta(days=20))
    entry_url = reverse("cashbook:entry_create", args=[account_obj.pk])
    assert submit_rendered_form(client, entry_url, entry_data(
        account_obj.pk, amount="50.00", purpose="Formularbuchung",
    )).status_code == HTTPStatus.FOUND
    entry = CashEntry.objects.get(account=account_obj, category="income")
    reverse_url = reverse("cashbook:entry_reverse", args=[account_obj.pk, entry.pk])
    assert submit_rendered_form(client, reverse_url, {
        "booking_date": today.isoformat(), "reason": "Formstorno",
    }).status_code == HTTPStatus.FOUND
    target = create_account(client, name="Formularziel", opening="20.00",
                            day=today - timedelta(days=20))
    transfer_url = reverse("cashbook:transfer_create")
    assert submit_rendered_form(client, transfer_url, {
        "from_account": str(account_obj.pk), "to_account": str(target.pk),
        "booking_date": today.isoformat(), "amount": "10.00", "reference": "F",
        "purpose": "Formtransfer",
    }).status_code == HTTPStatus.FOUND
    assert submit_rendered_form(client, entry_url, entry_data(
        account_obj.pk, direction="out", category="expense", amount="10.00", purpose="Formausgabe",
    )).status_code == HTTPStatus.FOUND
    expense = CashEntry.objects.get(account=account_obj, category="expense")
    correct_url = reverse("cashbook:entry_correct", args=[account_obj.pk, expense.pk])
    assert submit_rendered_form(client, correct_url, {
        "booking_date": today.isoformat(), "direction": "out", "category": "expense",
        "amount": "8.00", "reference": "K", "purpose": "Korrigiert", "counterparty": "",
        "reason": "Formkorrektur",
    }).status_code == HTTPStatus.FOUND
    reconcile_url = reverse("cashbook:reconcile", args=[account_obj.pk])
    assert submit_rendered_form(client, reconcile_url, {
        "as_of_date": today.isoformat(), "actual": "100.00", "note": "Formabgleich",
    }).status_code == HTTPStatus.OK
    close_url = reverse("cashbook:period_close", args=[account_obj.pk])
    assert submit_rendered_form(client, close_url, {
        "year": today.year, "reason": "Formabschluss",
    }).status_code == HTTPStatus.FOUND
    reopen_url = reverse("cashbook:period_reopen", args=[account_obj.pk])
    assert submit_rendered_form(client, reopen_url, {
        "year": today.year, "reason": "Formwiedereröffnung",
    }).status_code == HTTPStatus.FOUND


def test_invalid_submission_uuid_and_oversized_amounts_return_400(local_cms):
    actor, client = account("cashbook-validation", MANAGE)
    today = timezone.localdate()
    account_obj = create_account(client, opening="100.00", day=today - timedelta(days=5))
    entry_url = reverse("cashbook:entry_create", args=[account_obj.pk])
    invalid_entry = client.post(entry_url, entry_data(account_obj.pk, submission_id="not-a-uuid"))
    assert invalid_entry.status_code == HTTPStatus.BAD_REQUEST
    invalid_account = client.post(reverse("cashbook:account_create"), account_data(
        "Ungültige Referenz", submission_id="not-a-uuid",
    ))
    assert invalid_account.status_code == HTTPStatus.BAD_REQUEST
    huge_entry = client.post(entry_url, entry_data(account_obj.pk, amount=LARGE_AMOUNT_TEXT))
    assert huge_entry.status_code == HTTPStatus.BAD_REQUEST
    huge_account = client.post(reverse("cashbook:account_create"), account_data(
        "Riesig", opening=LARGE_AMOUNT_TEXT,
    ))
    assert huge_account.status_code == HTTPStatus.BAD_REQUEST
    with pytest.raises(ValidationError):
        cashbook_forms.parse_cents(LARGE_AMOUNT_TEXT)
    assert not CashEntry.objects.exists()
    assert not CashAccount.objects.filter(name__in=["Ungültige Referenz", "Riesig"]).exists()


def test_annual_report_bounds_reconciliation_and_shows_ledger_sections(local_cms):
    actor, client = account("cashbook-report-year", MANAGE)
    today = timezone.localdate()
    year, previous_year = today.year, today.year - 1
    account_obj = create_account(client, opening="100.00", day=date(previous_year, 1, 1))
    member = Member.objects.create(member_number="CB-REPORT", given_names="Demo", family_name="Jahr")
    payment = ledger.record_manual_payment(
        member=member, source="cashbook-report", reference="payment", amount_cents=LEDGER_PAYMENT_CENTS,
        method="bank", reason="Report", actor=actor, details=ledger.ReceiptDetails(received_on=today),
    )
    refund = ledger.record_refund(
        payment=payment, source="cashbook-report", reference="refund", amount_cents=LEDGER_REFUND_CENTS,
        kind="refund", reason="Report", actor=actor, occurred_on=today,
    )
    prior = CashReconciliation.objects.create(
        account=account_obj, as_of_date=date(previous_year, 12, 31),
        book_balance_cents=CENTS_100, actual_balance_cents=PRIOR_RECONCILIATION_CENTS,
        difference_cents=PRIOR_RECONCILIATION_CENTS - CENTS_100, note="Vorjahr",
        submission_id=uuid4(), actor=actor,
    )
    assert post_entry(client, account_obj, category="ledger_payment", direction="in",
                      amount="20.00", purpose="Reportzahlung", payment=str(payment.pk)).status_code == HTTPStatus.FOUND
    assert post_entry(client, account_obj, category="ledger_refund", direction="out",
                      amount="5.00", purpose="Reportrückbuchung", refund=str(refund.pk)).status_code == HTTPStatus.FOUND
    current_recon = CashReconciliation.objects.create(
        account=account_obj, as_of_date=today, book_balance_cents=LEDGER_CLOSING_CENTS,
        actual_balance_cents=CURRENT_RECONCILIATION_CENTS,
        difference_cents=CURRENT_RECONCILIATION_CENTS - LEDGER_CLOSING_CENTS, note="Aktuell",
        submission_id=uuid4(), actor=actor,
    )
    previous = selectors.annual_report(previous_year)
    old_account = next(item for item in previous["accounts"] if item.pk == account_obj.pk)
    assert old_account.summary["reconciliation"].pk == prior.pk
    assert old_account.summary["ledger_payment_cents"] == 0
    current = selectors.annual_report(year)
    current_account = next(item for item in current["accounts"] if item.pk == account_obj.pk)
    assert current_account.summary["reconciliation"].pk == current_recon.pk
    assert current_account.summary["ledger_payment_cents"] == LEDGER_PAYMENT_CENTS
    assert current_account.summary["ledger_refund_cents"] == LEDGER_REFUND_CENTS
    report = client.get(reverse("cashbook:annual_report") + f"?jahr={year}")
    html = report.content.decode()
    assert "Ledger-Zahlungen" in html and "Ledger-Rückbuchungen" in html
    assert "20,00 €" in html and "5,00 €" in html
    assert "{{" not in html


def test_cashbook_index_overflow_marks_totals_unknown(local_cms):
    actor, client = account("cashbook-overflow", MANAGE)
    today = timezone.localdate()
    CashAccount.objects.bulk_create([
        CashAccount(
            name=f"Überlauf {index:03d}", kind="cash",
            opening_on=today - timedelta(days=5), opening_cents=100,
            submission_id=uuid4(), created_by=actor,
        )
        for index in range(OVERFLOW_ACCOUNTS)
    ])
    response = client.get(reverse("cashbook:index"))
    assert response.status_code == HTTPStatus.OK
    assert response.context["accounts_overflow"] is True
    assert response.context["total_book"] == "unbekannt"
    assert response.context["active_count"] == "unbekannt"
    assert response.context["discrepancy_count"] == "unbekannt"
    assert "unbekannt" in response.content.decode()


def test_role_based_cashbook_manage_post_is_allowed_and_revoked(local_cms):
    user, client = account("cashbook-role-user")
    role = Role.objects.create(name="Kassenwart Formularrolle")
    RolePermission.objects.create(role=role, permission=MANAGE)
    assignment = RoleAssignment.objects.create(user=user, role=role)
    today = timezone.localdate()
    create_url = reverse("cashbook:account_create")
    response = submit_rendered_form(client, create_url, account_data(
        "Rollenkasse", day=today - timedelta(days=5),
    ))
    assert response.status_code == HTTPStatus.FOUND
    assert CashAccount.objects.filter(name="Rollenkasse").exists()
    RoleAssignment.objects.filter(pk=assignment.pk).update(revoked_at=timezone.now())
    denied = client.post(create_url, account_data("Nach Widerruf", day=today - timedelta(days=5)))
    assert denied.status_code == HTTPStatus.FORBIDDEN


@pytest.mark.django_db(transaction=True)
def test_parallel_ledger_link_and_transfer_races_serialize(local_cms):
    actor, client = account("cashbook-race-links", MANAGE)
    today = timezone.localdate()
    member = Member.objects.create(member_number="CB-RACE", given_names="Race", family_name="Link")
    payment = ledger.record_manual_payment(
        member=member, source="cashbook-race", reference="payment", amount_cents=CENTS_20,
        method="bank", reason="Race", actor=actor, details=ledger.ReceiptDetails(received_on=today),
    )
    account_obj = create_account(client, opening="100.00", day=today - timedelta(days=10))
    barrier = Barrier(2, timeout=10)

    def link(_index):
        close_old_connections()
        try:
            local_actor = type(actor).objects.get(pk=actor.pk)
            local_account = CashAccount.objects.get(pk=account_obj.pk)
            local_payment = Payment.objects.get(pk=payment.pk)
            request = request_for(local_actor, client)
            barrier.wait()
            try:
                services.book_entry(request, local_account, services.EntryData(
                    booking_date=today, amount_cents=CENTS_20, direction="in",
                    category="ledger_payment", purpose="Race-Link", submission_id=uuid4(),
                    payment=local_payment,
                ))
                return "won"
            except ValidationError:
                return "lost"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(link, (0, 1))) == ["lost", "won"]
    assert CashEntry.objects.filter(payment=payment).count() == 1

    target = create_account(client, name="Race-Ziel", opening="0.00", day=today - timedelta(days=10))
    barrier2 = Barrier(2, timeout=10)

    def transfer(_index):
        close_old_connections()
        try:
            local_actor = type(actor).objects.get(pk=actor.pk)
            source = CashAccount.objects.get(pk=account_obj.pk)
            destination = CashAccount.objects.get(pk=target.pk)
            request = request_for(local_actor, client)
            barrier2.wait()
            try:
                services.create_transfer(request, services.TransferData(
                    from_account=source, to_account=destination, booking_date=today,
                    amount_cents=8000, reference="Race", purpose="Race-Transfer",
                    submission_id=uuid4(),
                ))
                return "won"
            except ValidationError:
                return "lost"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(transfer, (0, 1))) == ["lost", "won"]
    assert CashTransfer.objects.filter(purpose="Race-Transfer").count() == 1
    assert selectors.account_balance(CashAccount.objects.get(pk=account_obj.pk)) == CENTS_40
    assert selectors.account_balance(CashAccount.objects.get(pk=target.pk)) == CENTS_80


def test_period_chain_blocks_earlier_booking_and_marks_report_export_mismatch(local_cms):
    actor, client = account("cashbook-chain", MANAGE, PermissionCode.PAYMENTS_EXPORT)
    today = timezone.localdate()
    closed_year = today.year
    earlier_year = closed_year - 1
    account_obj = create_account(
        client, opening="100.00", day=date(earlier_year, 1, 1),
    )
    original_day = date(earlier_year, 6, 1)
    assert post_entry(client, account_obj, amount="10.00",
                      booking_date=original_day.isoformat()).status_code == HTTPStatus.FOUND
    assert close_period_via_form(client, account_obj, closed_year).status_code == HTTPStatus.FOUND
    blocked = post_entry(client, account_obj, amount="5.00",
                         booking_date=date(earlier_year, 7, 1).isoformat())
    assert blocked.status_code == HTTPStatus.BAD_REQUEST
    assert "abgeschlossen" in blocked.content.decode().lower()
    CashEntry.objects.create(
        account=account_obj, booking_date=date(earlier_year, 8, 1), amount_cents=10_00,
        direction="in", category="income", voucher_number=f"KB-{earlier_year}-000099",
        purpose="Legacy-Abweichung", submission_id=uuid4(), actor=actor,
    )
    report = client.get(reverse("cashbook:annual_report") + f"?jahr={closed_year}")
    assert report.status_code == HTTPStatus.OK
    html = report.content.decode()
    assert "Abweichung" in html and "Abweichung Abschluss" in html
    summary = next(item for item in report.context["report"]["accounts"]
                   if item.pk == account_obj.pk).summary
    assert summary["period_mismatch"] is True
    export = client.post(reverse("payments:finance_export"), {
        "file_format": "csv", "year": str(closed_year),
        "from_date": "", "to_date": "", "account": "",
    })
    assert export.status_code == HTTPStatus.OK
    close_rows = [row for row in parse_export_rows(export.content)
                  if row["Bereich"] == "Kassenabschluss"]
    assert any("Abweichung" in row["Richtung_Status"] for row in close_rows)
    assert close_period_via_form(client, account_obj, earlier_year).status_code == HTTPStatus.FOUND
    reopen_blocked = reopen_period_via_form(client, account_obj, earlier_year)
    assert reopen_blocked.status_code == HTTPStatus.BAD_REQUEST
    assert "Spätere" in reopen_blocked.content.decode()


def test_close_preview_token_rejects_stale_confirmation_and_refreshes(local_cms):
    actor, client = account("cashbook-preview", MANAGE)
    today = timezone.localdate()
    account_obj = create_account(client, opening="100.00", day=today - timedelta(days=20))
    close_path = reverse("cashbook:period_close", args=[account_obj.pk])
    initial = hidden_inputs(client.get(close_path + f"?jahr={today.year}"))
    old_token = initial["preview_token"]
    old_balance = initial["expected_balance_cents"]
    assert old_balance == str(CENTS_100)
    assert post_entry(client, account_obj, amount="50.00").status_code == HTTPStatus.FOUND
    submission = str(uuid4())
    stale = client.post(close_path, {
        "year": today.year, "reason": "Stale", "submission_id": submission,
        "preview_token": old_token, "expected_balance_cents": old_balance,
    })
    assert stale.status_code == HTTPStatus.BAD_REQUEST
    assert "nicht mehr aktuell" in stale.content.decode()
    assert not CashPeriodEvent.objects.filter(account=account_obj, kind="close").exists()
    fresh = hidden_inputs(stale)
    assert fresh["preview_token"] != old_token
    assert fresh["expected_balance_cents"] == str(CENTS_150)
    missing = client.post(close_path, {
        "year": today.year, "reason": "Ohne Token", "submission_id": str(uuid4()),
    })
    assert missing.status_code == HTTPStatus.BAD_REQUEST
    refreshed = hidden_inputs(missing)
    confirmed = client.post(close_path, {
        "year": today.year, "reason": "Stale", "submission_id": submission,
        "preview_token": refreshed["preview_token"],
        "expected_balance_cents": refreshed["expected_balance_cents"],
    })
    assert confirmed.status_code == HTTPStatus.FOUND
    event = CashPeriodEvent.objects.get(account=account_obj, kind="close")
    assert event.balance_cents == CENTS_150


def test_reopen_binds_current_close_event_and_rejects_stale_event(local_cms):
    actor, client = account("cashbook-reopen-bind", MANAGE)
    today = timezone.localdate()
    account_obj = create_account(client, opening="100.00", day=today - timedelta(days=20))
    assert close_period_via_form(client, account_obj, today.year).status_code == HTTPStatus.FOUND
    first_close = CashPeriodEvent.objects.get(account=account_obj, kind="close")
    reopen_path = reverse("cashbook:period_reopen", args=[account_obj.pk])
    old_hidden = hidden_inputs(client.get(reopen_path + f"?jahr={today.year}"))
    assert old_hidden["expected_close_event"] == str(first_close.pk)
    assert reopen_period_via_form(client, account_obj, today.year).status_code == HTTPStatus.FOUND
    assert close_period_via_form(client, account_obj, today.year).status_code == HTTPStatus.FOUND
    newest_close = CashPeriodEvent.objects.filter(account=account_obj, kind="close").order_by("-pk").first()
    stale = client.post(reopen_path, {
        "year": today.year, "reason": "Stale", "submission_id": str(uuid4()),
        "expected_close_event": old_hidden["expected_close_event"],
    })
    assert stale.status_code == HTTPStatus.BAD_REQUEST
    assert "inzwischen geändert" in stale.content.decode()
    refreshed = hidden_inputs(stale)
    assert refreshed["expected_close_event"] == str(newest_close.pk)
    confirmed = client.post(reopen_path, {
        "year": today.year, "reason": "Aktuell", "submission_id": str(uuid4()),
        "expected_close_event": refreshed["expected_close_event"],
    })
    assert confirmed.status_code == HTTPStatus.FOUND
    reopened = CashPeriodEvent.objects.filter(account=account_obj, kind="reopen").order_by("-pk").first()
    assert reopened.reopens_id == newest_close.pk


def test_reversed_ledger_links_allow_reassignment_and_dashboard_counts_active(local_cms):
    actor, client = account("cashbook-relink", MANAGE)
    member = Member.objects.create(member_number="CB-RELINK", given_names="Demo", family_name="Link")
    today = timezone.localdate()
    payment = ledger.record_manual_payment(
        member=member, source="cashbook-relink", reference="payment", amount_cents=CENTS_20,
        method="bank", reason="Relink", actor=actor,
        details=ledger.ReceiptDetails(received_on=today),
    )
    account_obj = create_account(client, opening="0.00", day=today - timedelta(days=5))
    entry_url = reverse("cashbook:entry_create", args=[account_obj.pk])
    assert client.post(entry_url, entry_data(
        account_obj.pk, category="ledger_payment", direction="in", amount="20.00",
        purpose="Erste Zuordnung", payment=str(payment.pk),
    )).status_code == HTTPStatus.FOUND
    original = CashEntry.objects.get(payment=payment)
    reverse_url = reverse("cashbook:entry_reverse", args=[account_obj.pk, original.pk])
    assert client.post(reverse_url, {
        "booking_date": today.isoformat(), "reason": "Falsche Zuordnung",
        "submission_id": str(uuid4()),
    }).status_code == HTTPStatus.FOUND
    assert CashLedgerLink.objects.filter(payment=payment, released_by__isnull=True).count() == 0
    dashboard = client.get(reverse("payments:cashier_dashboard"))
    assert dashboard.context["linked_payment_count"] == 0
    assert client.post(entry_url, entry_data(
        account_obj.pk, category="ledger_payment", direction="in", amount="20.00",
        purpose="Richtige Zuordnung", payment=str(payment.pk),
    )).status_code == HTTPStatus.FOUND
    assert CashLedgerLink.objects.filter(payment=payment, released_by__isnull=True).count() == 1
    dashboard = client.get(reverse("payments:cashier_dashboard"))
    assert dashboard.context["linked_payment_count"] == 1
    assert dashboard.context["linked_payment_gross"] == "20,00 €"
    assert client.post(entry_url, entry_data(
        account_obj.pk, category="ledger_payment", direction="in", amount="20.00",
        purpose="Doppelte Zuordnung", payment=str(payment.pk),
    )).status_code == HTTPStatus.BAD_REQUEST
    refund = ledger.record_refund(
        payment=payment, source="cashbook-relink", reference="refund",
        amount_cents=LEDGER_REFUND_LINK_CENTS, kind="refund", reason="Relink",
        actor=actor, occurred_on=today,
    )
    refund_data = entry_data(
        account_obj.pk, category="ledger_refund", direction="out", amount="5.00",
        purpose="Erste Rückzuordnung", refund=str(refund.pk),
    )
    assert client.post(entry_url, refund_data).status_code == HTTPStatus.FOUND
    original_refund = CashEntry.objects.get(refund=refund)
    assert client.post(
        reverse("cashbook:entry_reverse", args=[account_obj.pk, original_refund.pk]),
        {"booking_date": today.isoformat(), "reason": "Rückzuordnung storniert",
         "submission_id": str(uuid4())},
    ).status_code == HTTPStatus.FOUND
    assert client.post(entry_url, entry_data(
        account_obj.pk, category="ledger_refund", direction="out", amount="5.00",
        purpose="Richtige Rückzuordnung", refund=str(refund.pk),
    )).status_code == HTTPStatus.FOUND
    assert CashLedgerLink.objects.filter(refund=refund, released_by__isnull=True).count() == 1
    active_link = CashLedgerLink.objects.get(refund=refund, released_by__isnull=True)
    with pytest.raises(ValueError):
        CashLedgerLink.objects.bulk_update([active_link], ["released_by"])
    with pytest.raises(ValueError):
        CashLedgerLink.objects.filter(pk=active_link.pk).update(released_by=None)
    with pytest.raises(ValueError):
        active_link.delete()
    assert CashEntry.objects.filter(payment=payment).count() == EXPECTED_LINKED_ENTRIES
    assert CashEntry.objects.filter(refund=refund).count() == EXPECTED_LINKED_ENTRIES
    with pytest.raises(IntegrityError), transaction.atomic():
        CashEntry.objects.create(
            account=account_obj, booking_date=today, amount_cents=CENTS_20, direction="in",
            category="ledger_payment", voucher_number=f"KB-{today.year}-009998",
            purpose="Direkte Dublette", submission_id=uuid4(), actor=actor, payment=payment,
        )


def test_canonical_entry_order_prevents_negative_running_in_display_and_export(local_cms):
    actor, client = account("cashbook-order", MANAGE, PermissionCode.PAYMENTS_EXPORT)
    today = timezone.localdate()
    day1 = today - timedelta(days=2)
    day2 = today - timedelta(days=1)
    account_obj = create_account(client, opening="0.00", day=day1)
    assert post_entry(client, account_obj, amount="100.00",
                      booking_date=day1.isoformat()).status_code == HTTPStatus.FOUND
    assert post_entry(client, account_obj, direction="out", category="expense",
                      amount="100.00", booking_date=day2.isoformat()).status_code == HTTPStatus.FOUND
    assert post_entry(client, account_obj, amount="100.00",
                      booking_date=day2.isoformat()).status_code == HTTPStatus.FOUND
    assert post_entry(client, account_obj, direction="out", category="expense",
                      amount="100.00", booking_date=day1.isoformat()).status_code == HTTPStatus.FOUND
    detail = client.get(reverse("cashbook:account_detail", args=[account_obj.pk])
                        + f"?jahr={today.year}")
    assert detail.status_code == HTTPStatus.OK
    running = [row.running_cents for row in detail.context["rows"]]
    assert all(value >= 0 for value in running)
    export = client.post(reverse("payments:finance_export"), {
        "file_format": "csv", "year": str(today.year),
        "from_date": "", "to_date": "", "account": "",
    })
    assert export.status_code == HTTPStatus.OK, (
        export.context["form"].errors if export.context else export.content.decode()[:2000]
    )
    rows = parse_export_rows(export.content)
    belege = [row for row in rows if row["Bereich"] == "Kassenbeleg"]
    assert len(belege) == EXPECTED_SEQUENCE_ENTRIES
    assert all(int(row["Saldo_Cent"]) >= 0 for row in belege)
    summary = next(row for row in rows if row["Bereich"] == "Summenabgleich"
                   and row["Art"] == f"Kasse Endbestand: {account_obj.name}")
    assert summary["Betrag_Cent"] == "0"


def test_opening_reference_required_and_opening_initial_bridge_in_report(local_cms):
    actor, client = account("cashbook-opening-bridge", MANAGE)
    today = timezone.localdate()
    missing = client.post(reverse("cashbook:account_create"), account_data(
        "Ohne Nachweis", day=today - timedelta(days=5),
    ) | {"opening_reference": ""})
    assert missing.status_code == HTTPStatus.BAD_REQUEST
    assert not CashAccount.objects.filter(name="Ohne Nachweis").exists()
    report_year = today.year - 1
    opened_on = date(report_year, 6, 1)
    account_obj = create_account(client, name="Unterjaehrig", opening="5.00", day=opened_on)
    assert account_obj.opening_reference
    report = client.get(reverse("cashbook:annual_report") + f"?jahr={report_year}")
    assert report.status_code == HTTPStatus.OK
    totals = report.context["report"]["totals"]
    assert totals["opening_cents"] == 0
    assert totals["opening_initial_cents"] == OPENING_INITIAL_CENTS
    assert totals["closing_cents"] == OPENING_INITIAL_CENTS
    html = report.content.decode()
    assert "Eröffnungsbestände im Jahr" in html and "5,00 €" in html


def test_historical_reconciliation_is_marked_outdated_after_backdated_entry(local_cms):
    actor, client = account("cashbook-recon-outdated", MANAGE, PermissionCode.PAYMENTS_EXPORT)
    today = timezone.localdate()
    account_obj = create_account(client, opening="100.00", day=today - timedelta(days=20))
    assert post_entry(client, account_obj, amount="50.00").status_code == HTTPStatus.FOUND
    reconcile_path = reverse("cashbook:reconcile", args=[account_obj.pk])
    assert client.post(reconcile_path, {
        "as_of_date": today.isoformat(), "actual": "150.00", "note": "Abgleich 0",
        "submission_id": str(uuid4()),
    }).status_code == HTTPStatus.OK
    assert post_entry(client, account_obj, direction="out", category="expense",
                      amount="20.00", booking_date=(today - timedelta(days=1)).isoformat()).status_code == HTTPStatus.FOUND
    detail = client.get(reverse("cashbook:account_detail", args=[account_obj.pk])
                        + f"?jahr={today.year}")
    assert detail.status_code == HTTPStatus.OK
    assert detail.context["summary"]["reconciliation"].outdated is True
    assert "überholt" in detail.content.decode()
    report = client.get(reverse("cashbook:annual_report") + f"?jahr={today.year}")
    assert report.status_code == HTTPStatus.OK
    assert "überholt" in report.content.decode()
    dashboard = client.get(reverse("payments:cashier_dashboard"))
    assert dashboard.status_code == HTTPStatus.OK
    outdated_accounts = [item for item in dashboard.context["discrepancies"]
                         if item.pk == account_obj.pk]
    assert outdated_accounts and outdated_accounts[0].difference_label == "überholt"
    export = client.post(reverse("payments:finance_export"), {
        "file_format": "csv", "year": str(today.year),
        "from_date": "", "to_date": "", "account": "",
    })
    assert export.status_code == HTTPStatus.OK
    rows = [row for row in parse_export_rows(export.content)
            if row["Bereich"] == "Kassenabgleich"]
    assert len(rows) == 1
    assert rows[0]["Richtung_Status"] == "überholt"
    assert rows[0]["Saldo_Cent"] == "15000"
    assert rows[0]["Brutto_Cent"] == "15000"
    assert rows[0]["Betrag_Cent"] == "0"
    assert "aktueller Buchbestand 130,00 €" in rows[0]["Bezug"]


def test_future_close_backdated_reversal_and_balance_limit_fail_closed(local_cms):
    actor, client = account("cashbook-limits", MANAGE)
    today = timezone.localdate()
    account_obj = create_account(client, opening="100.00", day=today - timedelta(days=20))
    assert post_entry(client, account_obj, amount="10.00").status_code == HTTPStatus.FOUND
    entry = CashEntry.objects.get(account=account_obj, category="income")
    reverse_path = reverse("cashbook:entry_reverse", args=[account_obj.pk, entry.pk])
    bad_reverse = client.post(reverse_path, {
        "booking_date": (today - timedelta(days=1)).isoformat(),
        "reason": "Vor Original", "submission_id": str(uuid4()),
    })
    assert bad_reverse.status_code == HTTPStatus.BAD_REQUEST
    assert "vor dem Originalbuchungsdatum" in bad_reverse.content.decode()
    next_year = today.year + 1
    close_path = reverse("cashbook:period_close", args=[account_obj.pk])
    close_hidden = hidden_inputs(client.get(close_path + f"?jahr={next_year}"))
    future_close = client.post(close_path, {
        "year": next_year, "reason": "Zukunft", "submission_id": str(uuid4()),
        "preview_token": close_hidden["preview_token"],
        "expected_balance_cents": close_hidden["expected_balance_cents"],
    })
    assert future_close.status_code == HTTPStatus.BAD_REQUEST
    assert not CashPeriodEvent.objects.filter(account=account_obj, year=next_year).exists()
    max_account = create_account(client, name="Maxkonto", opening=MAX_OPENING_TEXT,
                                 day=today - timedelta(days=10))
    assert max_account.opening_cents == MAX_CENTS
    assert post_entry(client, max_account, amount="0.01").status_code == HTTPStatus.BAD_REQUEST
    CashEntry.objects.create(
        account=max_account, booking_date=today, amount_cents=1,
        direction="in", category="income", voucher_number=f"KB-{today.year}-009998",
        purpose="Legacy-Grenzfall", submission_id=uuid4(), actor=actor,
    )
    reconcile = client.post(reverse("cashbook:reconcile", args=[max_account.pk]), {
        "as_of_date": today.isoformat(), "actual": MAX_OPENING_TEXT, "note": "Grenzfall",
        "submission_id": str(uuid4()),
    })
    assert reconcile.status_code == HTTPStatus.BAD_REQUEST
    max_close = client.post(close_path.replace(str(account_obj.pk), str(max_account.pk)), {
        "year": today.year, "reason": "Grenzfall", "submission_id": str(uuid4()),
    })
    assert max_close.status_code == HTTPStatus.BAD_REQUEST
    report = client.get(reverse("cashbook:annual_report") + f"?jahr={today.year}")
    assert report.status_code == HTTPStatus.BAD_REQUEST


def test_account_detail_query_growth_and_transfer_overflow(local_cms):
    actor, client = account("cashbook-growth", MANAGE)
    today = timezone.localdate()
    source = create_account(client, opening="1000.00", day=today - timedelta(days=30))
    target = create_account(client, name="Zielbestand", opening="0.00",
                            day=today - timedelta(days=30))
    detail_url = reverse("cashbook:account_detail", args=[source.pk]) + f"?jahr={today.year}"

    def query_count():
        with CaptureQueriesContext(connection) as captured:
            response = client.get(detail_url)
        assert response.status_code == HTTPStatus.OK
        return len(captured)

    baseline = query_count()
    transfer_path = reverse("cashbook:transfer_create")
    for index in range(10):
        response = client.post(transfer_path, {
            "from_account": str(source.pk), "to_account": str(target.pk),
            "booking_date": today.isoformat(), "amount": "1.00",
            "reference": "", "purpose": f"Transfer {index}",
            "submission_id": str(uuid4()),
        })
        assert response.status_code == HTTPStatus.FOUND
    grown = query_count()
    assert grown <= baseline + 2
    assert grown <= QUERY_BUDGET
    CashAccount.objects.bulk_create([
        CashAccount(
            name=f"Wachstumskonto {index:03d}", kind="cash",
            opening_on=today - timedelta(days=5), opening_cents=100,
            opening_reference="Synthetisch", submission_id=uuid4(), created_by=actor,
        )
        for index in range(OVERFLOW_ACCOUNTS)
    ])
    form_page = client.get(transfer_path)
    assert form_page.status_code == HTTPStatus.OK
    assert form_page.context["account_overflow"] is True
    assert "Mehr als 100 aktive Kassenkonten" in form_page.content.decode()
    blocked = client.post(transfer_path, {
        "from_account": str(source.pk), "to_account": str(target.pk),
        "booking_date": today.isoformat(), "amount": "1.00", "reference": "",
        "purpose": "Blockiert", "submission_id": str(uuid4()),
    })
    assert blocked.status_code == HTTPStatus.BAD_REQUEST
    assert not CashTransfer.objects.filter(purpose="Blockiert").exists()


def test_account_and_transfer_replays_survive_rename_and_deactivation(local_cms):
    actor, client = account("cashbook-replay", MANAGE)
    today = timezone.localdate()
    create_url = reverse("cashbook:account_create")
    create_payload = account_data("Replaybank", day=today - timedelta(days=10))
    create_payload["submission_id"] = str(uuid4())
    assert client.post(create_url, create_payload).status_code == HTTPStatus.FOUND
    account_obj = CashAccount.objects.get(submission_id=create_payload["submission_id"])
    account_obj.name = "Replaybank umbenannt"
    account_obj.is_active = False
    account_obj.revision = 1
    account_obj.save(update_fields=["name", "is_active", "revision"])
    assert client.post(create_url, create_payload).status_code == HTTPStatus.FOUND
    assert CashAccount.objects.filter(submission_id=create_payload["submission_id"]).count() == 1
    assert CashAccount.objects.get(pk=account_obj.pk).name == "Replaybank umbenannt"
    source = create_account(client, name="Replayquelle", opening="100.00",
                            day=today - timedelta(days=10))
    destination = create_account(client, name="Replayziel", opening="0.00",
                                 day=today - timedelta(days=10))
    transfer_payload = {
        "from_account": str(source.pk), "to_account": str(destination.pk),
        "booking_date": today.isoformat(), "amount": "10.00", "reference": "R",
        "purpose": "Replay", "submission_id": str(uuid4()),
    }
    transfer_path = reverse("cashbook:transfer_create")
    assert client.post(transfer_path, transfer_payload).status_code == HTTPStatus.FOUND
    source.name = "Replayquelle neu"
    source.is_active = False
    source.save(update_fields=["name", "is_active"])
    destination.is_active = False
    destination.save(update_fields=["is_active"])
    assert client.post(transfer_path, transfer_payload).status_code == HTTPStatus.FOUND
    assert CashTransfer.objects.filter(submission_id=transfer_payload["submission_id"]).count() == 1


@pytest.mark.django_db(transaction=True)
def test_transfer_database_trigger_rejects_single_leg(local_cms):
    actor, client = account("cashbook-trigger", MANAGE)
    today = timezone.localdate()
    source = create_account(client, name="Triggerquelle", opening="100.00",
                            day=today - timedelta(days=5))
    target = create_account(client, name="Triggerziel", opening="0.00",
                            day=today - timedelta(days=5))
    with pytest.raises(IntegrityError), transaction.atomic():
        transfer = CashTransfer.objects.create(
            from_account=source, to_account=target, booking_date=today,
            amount_cents=100, purpose="Triggerfehler", submission_id=uuid4(), actor=actor,
        )
        CashEntry.objects.create(
            account=source, booking_date=today, amount_cents=100, direction="out",
            category="transfer", voucher_number=f"KB-{today.year}-009001",
            purpose="Einzelnes Bein", transfer=transfer, submission_id=uuid4(), actor=actor,
        )
    assert not CashTransfer.objects.filter(purpose="Triggerfehler").exists()
    assert not CashEntry.objects.filter(purpose="Einzelnes Bein").exists()
    with transaction.atomic():
        good = CashTransfer.objects.create(
            from_account=source, to_account=target, booking_date=today,
            amount_cents=200, purpose="Gutes Paar", submission_id=uuid4(), actor=actor,
        )
        good_out = CashEntry.objects.create(
            account=source, booking_date=today, amount_cents=200, direction="out",
            category="transfer", voucher_number=f"KB-{today.year}-009010",
            purpose="Gutes Paar", transfer=good, submission_id=uuid4(), actor=actor,
        )
        good_in = CashEntry.objects.create(
            account=target, booking_date=today, amount_cents=200, direction="in",
            category="transfer", voucher_number=f"KB-{today.year}-009011",
            purpose="Gutes Paar", transfer=good, submission_id=uuid4(), actor=actor,
        )
        other = CashTransfer.objects.create(
            from_account=source, to_account=target, booking_date=today,
            amount_cents=200, purpose="Anderes Paar", submission_id=uuid4(), actor=actor,
        )
        CashEntry.objects.create(
            account=source, booking_date=today, amount_cents=200, direction="out",
            category="transfer", voucher_number=f"KB-{today.year}-009012",
            purpose="Anderes Paar", transfer=other, submission_id=uuid4(), actor=actor,
        )
        CashEntry.objects.create(
            account=target, booking_date=today, amount_cents=200, direction="in",
            category="transfer", voucher_number=f"KB-{today.year}-009013",
            purpose="Anderes Paar", transfer=other, submission_id=uuid4(), actor=actor,
        )
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            "UPDATE cashbook_cashentry SET transfer_id = %s WHERE id = %s",
            [other.pk, good_out.pk],
        )
    assert CashEntry.objects.get(pk=good_out.pk).transfer_id == good.pk
    assert CashEntry.objects.filter(transfer=good).count() == PAIR_COUNT
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("DELETE FROM cashbook_cashentry WHERE id = %s", [good_in.pk])
    assert CashEntry.objects.filter(transfer=good).count() == PAIR_COUNT


def test_backdated_ledger_reassignment_before_storno_is_rejected(local_cms):
    actor, client = account("cashbook-relink-date", MANAGE, PermissionCode.PAYMENTS_EXPORT)
    today = timezone.localdate()
    day1 = today - timedelta(days=3)
    day2 = today - timedelta(days=2)
    day3 = today - timedelta(days=1)
    member = Member.objects.create(member_number="CB-RELDATE", given_names="Demo", family_name="Datum")
    payment = ledger.record_manual_payment(
        member=member, source="cashbook-relink-date", reference="payment", amount_cents=CENTS_20,
        method="bank", reason="Relink-Datum", actor=actor,
        details=ledger.ReceiptDetails(received_on=day1),
    )
    account_obj = create_account(client, opening="0.00", day=day1)
    entry_url = reverse("cashbook:entry_create", args=[account_obj.pk])
    original_data = entry_data(
        account_obj.pk, category="ledger_payment", direction="in", amount="20.00",
        purpose="Original", payment=str(payment.pk), booking_date=day1.isoformat(),
    )
    assert client.post(entry_url, original_data).status_code == HTTPStatus.FOUND
    original = CashEntry.objects.get(payment=payment)
    assert client.post(reverse("cashbook:entry_reverse", args=[account_obj.pk, original.pk]), {
        "booking_date": day3.isoformat(), "reason": "Storno Tag 3", "submission_id": str(uuid4()),
    }).status_code == HTTPStatus.FOUND
    backdated = client.post(entry_url, entry_data(
        account_obj.pk, category="ledger_payment", direction="in", amount="20.00",
        purpose="Rückdatiert", payment=str(payment.pk), booking_date=day2.isoformat(),
    ))
    assert backdated.status_code == HTTPStatus.BAD_REQUEST
    assert "Storno-Buchungsdatum" in backdated.content.decode()
    allowed = client.post(entry_url, entry_data(
        account_obj.pk, category="ledger_payment", direction="in", amount="20.00",
        purpose="Neu Tag 3", payment=str(payment.pk), booking_date=day3.isoformat(),
    ))
    assert allowed.status_code == HTTPStatus.FOUND
    export = client.post(reverse("payments:finance_export"), {
        "file_format": "csv", "year": "", "from_date": "",
        "to_date": day2.isoformat(), "account": "",
    })
    assert export.status_code == HTTPStatus.OK, (
        export.context["form"].errors if export.context else export.content.decode()[:2000]
    )
    rows = parse_export_rows(export.content)
    belege = [row for row in rows if row["Bereich"] == "Kassenbeleg"]
    assert len(belege) == 1 and belege[0]["Betrag_Cent"] == "2000"
    closing = next(row for row in rows if row["Bereich"] == "Summenabgleich"
                   and row["Art"] == f"Kasse Endbestand: {account_obj.name}")
    assert closing["Betrag_Cent"] == "2000"


def test_reconciliation_projection_remains_constant_with_many_entries(local_cms):
    actor, client = account("cashbook-recon-scale", MANAGE)
    today = timezone.localdate()
    account_obj = create_account(client, opening="1000.00", day=today - timedelta(days=30))
    assert post_entry(client, account_obj, amount="50.00").status_code == HTTPStatus.FOUND
    reconcile_path = reverse("cashbook:reconcile", args=[account_obj.pk])
    assert client.post(reconcile_path, {
        "as_of_date": today.isoformat(), "actual": "1050.00", "note": "Skala",
        "submission_id": str(uuid4()),
    }).status_code == HTTPStatus.OK
    CashEntry.objects.bulk_create([
        CashEntry(
            account=account_obj, booking_date=today, amount_cents=10, direction="in",
            category="income", voucher_number=f"KB-{today.year}-{index + 10:06d}",
            purpose="Masse", submission_id=uuid4(), actor=actor,
        )
        for index in range(50)
    ])

    def count_queries():
        with CaptureQueriesContext(connection) as captured:
            response = client.get(reverse("cashbook:account_detail", args=[account_obj.pk])
                                  + f"?jahr={today.year}")
            assert response.status_code == HTTPStatus.OK
            assert response.context["reconciliations"][0].outdated is True
        return len(captured)

    baseline = count_queries()
    assert baseline <= QUERY_BUDGET
    assert baseline == count_queries()


def test_bulk_create_cannot_bypass_active_ledger_link_uniqueness(local_cms):
    actor, client = account("cashbook-bulk-link", MANAGE)
    today = timezone.localdate()
    member = Member.objects.create(member_number="CB-BULK", given_names="Bulk", family_name="Test")
    payment = ledger.record_manual_payment(
        member=member, source="cashbook-bulk", reference="payment", amount_cents=CENTS_20,
        method="bank", reason="Bulk", actor=actor,
        details=ledger.ReceiptDetails(received_on=today),
    )
    payment2 = ledger.record_manual_payment(
        member=member, source="cashbook-bulk", reference="payment-2", amount_cents=CENTS_20,
        method="bank", reason="Bulk", actor=actor,
        details=ledger.ReceiptDetails(received_on=today),
    )
    account_obj = create_account(client, opening="0.00", day=today - timedelta(days=5))
    CashEntry.objects.create(
        account=account_obj, booking_date=today, amount_cents=CENTS_20, direction="in",
        category="ledger_payment", voucher_number=f"KB-{today.year}-000101",
        purpose="Direkt", submission_id=uuid4(), actor=actor, payment=payment,
    )
    duplicate = CashEntry(
        account=account_obj, booking_date=today, amount_cents=CENTS_20, direction="in",
        category="ledger_payment", voucher_number=f"KB-{today.year}-000102",
        purpose="Bulk-Dublette", submission_id=uuid4(), actor=actor, payment=payment,
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        CashEntry.objects.bulk_create([duplicate])
    assert CashEntry.objects.filter(payment=payment).count() == 1
    assert CashLedgerLink.objects.filter(payment=payment, released_by__isnull=True).count() == 1
    valid = CashEntry(
        account=account_obj, booking_date=today, amount_cents=CENTS_20, direction="in",
        category="ledger_payment", voucher_number=f"KB-{today.year}-000103",
        purpose="Bulk-Gueltig", submission_id=uuid4(), actor=actor, payment=payment2,
    )
    CashEntry.objects.bulk_create([valid])
    assert CashLedgerLink.objects.filter(payment=payment2, released_by__isnull=True).count() == 1


@pytest.mark.django_db(transaction=True)
def test_ledger_database_trigger_rejects_unlinked_direct_entry(local_cms):
    actor, client = account("cashbook-ledger-trigger", MANAGE)
    today = timezone.localdate()
    member = Member.objects.create(member_number="CB-RAW", given_names="Raw", family_name="Test")
    payment = ledger.record_manual_payment(
        member=member, source="cashbook-raw", reference="payment", amount_cents=CENTS_20,
        method="bank", reason="Raw", actor=actor,
        details=ledger.ReceiptDetails(received_on=today),
    )
    account_obj = create_account(client, opening="0.00", day=today - timedelta(days=5))
    entry_id = uuid4()
    submission_id = uuid4()
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            """INSERT INTO cashbook_cashentry
               (id, account_id, booking_date, amount_cents, direction, category,
                voucher_number, reference, purpose, counterparty, reason,
                submission_id, actor_id, created_at, payment_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            [entry_id, account_obj.pk, today, CENTS_20, "in", "ledger_payment",
             f"KB-{today.year}-009100", "", "Raw ohne Link", "", "", submission_id,
             actor.pk, timezone.now(), payment.pk],
        )
    assert not CashEntry.objects.filter(purpose="Raw ohne Link").exists()


@pytest.mark.django_db(transaction=True)
def test_ledger_database_trigger_rejects_mismatched_link(local_cms):
    actor, client = account("cashbook-ledger-mismatch", MANAGE)
    today = timezone.localdate()
    member = Member.objects.create(member_number="CB-MISMATCH", given_names="Mis", family_name="Match")
    payment = ledger.record_manual_payment(
        member=member, source="cashbook-mismatch", reference="payment", amount_cents=CENTS_20,
        method="bank", reason="Mismatch", actor=actor,
        details=ledger.ReceiptDetails(received_on=today),
    )
    payment2 = ledger.record_manual_payment(
        member=member, source="cashbook-mismatch", reference="payment-2", amount_cents=CENTS_20,
        method="bank", reason="Mismatch", actor=actor,
        details=ledger.ReceiptDetails(received_on=today),
    )
    account_obj = create_account(client, opening="0.00", day=today - timedelta(days=5))
    income = CashEntry.objects.create(
        account=account_obj, booking_date=today, amount_cents=100, direction="in",
        category="income", voucher_number=f"KB-{today.year}-009200",
        purpose="Ohne Ledger", submission_id=uuid4(), actor=actor,
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        CashLedgerLink.objects.create(entry=income, payment=payment)
    assert not CashLedgerLink.objects.filter(entry=income).exists()
    linked = CashEntry.objects.create(
        account=account_obj, booking_date=today, amount_cents=CENTS_20, direction="in",
        category="ledger_payment", voucher_number=f"KB-{today.year}-009201",
        purpose="Mit Ledger", submission_id=uuid4(), actor=actor, payment=payment,
    )
    link = CashLedgerLink.objects.get(entry=linked)
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            "UPDATE cashbook_cashledgerlink SET payment_id = %s WHERE id = %s",
            [payment2.pk, link.pk],
        )
    assert CashLedgerLink.objects.get(pk=link.pk).payment_id == payment.pk


@pytest.mark.django_db(transaction=True)
def test_ledger_link_is_immutable_and_blocks_rebooking_after_bypass_attempt(local_cms):
    actor, client = account("cashbook-link-immutable", MANAGE)
    today = timezone.localdate()
    member = Member.objects.create(member_number="CB-IMMUT", given_names="Imm", family_name="Link")
    payment = ledger.record_manual_payment(
        member=member, source="cashbook-immutable", reference="payment", amount_cents=CENTS_20,
        method="bank", reason="Immutabel", actor=actor,
        details=ledger.ReceiptDetails(received_on=today),
    )
    account_obj = create_account(client, opening="0.00", day=today - timedelta(days=5))
    linked = CashEntry.objects.create(
        account=account_obj, booking_date=today, amount_cents=CENTS_20, direction="in",
        category="ledger_payment", voucher_number=f"KB-{today.year}-009300",
        purpose="Verknüpft", submission_id=uuid4(), actor=actor, payment=payment,
    )
    link = CashLedgerLink.objects.get(entry=linked)
    income = CashEntry.objects.create(
        account=account_obj, booking_date=today, amount_cents=100, direction="in",
        category="income", voucher_number=f"KB-{today.year}-009301",
        purpose="Unbeteiligt", submission_id=uuid4(), actor=actor,
    )
    link.released_by = income
    with pytest.raises(ValueError):
        link.save(update_fields=["released_by"])
    with pytest.raises(ValueError):
        CashLedgerLink.objects.bulk_create(
            [link], update_conflicts=True, unique_fields=["id"], update_fields=["released_by"],
        )
    with pytest.raises(ValueError):
        CashLedgerLink.objects.filter(pk=link.pk).update(released_by=income)
    with pytest.raises(ValueError):
        CashLedgerLink.objects.create(entry=income, payment=payment, released_by=income)
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute(
            "UPDATE cashbook_cashledgerlink SET released_by_id = %s WHERE id = %s",
            [income.pk, link.pk],
        )
    with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("DELETE FROM cashbook_cashledgerlink WHERE id = %s", [link.pk])
    fresh = CashLedgerLink.objects.get(pk=link.pk)
    assert fresh.released_by_id is None and fresh.payment_id == payment.pk
    response = client.post(reverse("cashbook:entry_create", args=[account_obj.pk]), entry_data(
        account_obj.pk, category="ledger_payment", direction="in", amount="20.00",
        purpose="Erneute Zuordnung", payment=str(payment.pk),
    ))
    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert CashEntry.objects.filter(payment=payment).count() == 1
    assert CashLedgerLink.objects.filter(payment=payment, released_by__isnull=True).count() == 1
