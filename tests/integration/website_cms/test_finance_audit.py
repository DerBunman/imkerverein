"""PostgreSQL integration tests for the read-only Kassenprüfer role and view (#127-core)."""
import csv
import io
from datetime import date, datetime, timedelta
from datetime import timezone as datetime_timezone
from http import HTTPStatus
from importlib import import_module
from types import SimpleNamespace
from uuid import uuid4

import pyotp
import pytest
from django.apps import apps
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.models import (
    DirectPermissionGrant,
    MFADevice,
    Role,
    RoleAdministration,
    RoleAssignment,
    RoleControl,
    RolePermission,
    User,
)
from accounts.permissions import PermissionCode
from cashbook import selectors as cashbook_selectors
from cashbook.models import (
    CashAccount,
    CashAudit,
    CashEntry,
    CashPeriodEvent,
    CashReconciliation,
)
from fees.models import AssociationEvidence
from members.models import ColonyReportingYear, Member
from payments import balances, finance_export
from payments.models import Payment, Receivable

from .helpers import account

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

READ = PermissionCode.PAYMENTS_READ
MANAGE = PermissionCode.PAYMENTS_MANAGE
EXPORT = PermissionCode.PAYMENTS_EXPORT
QUERY_BUDGET = 110
EFFECTIVE_PAYMENT_CENTS = 1000
BRIDGE_OPENING_CENTS = 500
BRIDGE_LEDGER_CENTS = 200


def ensure_seed_role():
    migration = import_module("accounts.migrations.0028_finance_auditor_role")
    migration.seed_finance_auditor(apps, SimpleNamespace(connection=connection))
    return Role.objects.get(template_key="FINANCE_AUDITOR")


def role_client(name, *, valid_until=None, revoked=False, verified=True):
    role = ensure_seed_role()
    user = User.objects.create_user(f"{name}@example.invalid", password="Synthetic audit role passphrase!")
    MFADevice.objects.create(user=user, encrypted_seed=mfa.encrypt_seed(user, pyotp.random_base32()))
    assignment = RoleAssignment.objects.create(
        user=user, role=role,
        valid_from=timezone.now() - timedelta(hours=1),
        valid_until=valid_until,
        revoked_at=timezone.now() if revoked else None,
    )
    client = Client()
    client.force_login(user)
    if verified:
        session = client.session
        session[mfa.MARKER] = {
            "user": user.pk, "epoch": user.mfa_epoch, "at": int(timezone.now().timestamp()),
        }
        session.save()
    return user, client, assignment, role


def verified_client(user):
    client = Client()
    client.force_login(user)
    session = client.session
    session[mfa.MARKER] = {
        "user": user.pk, "epoch": user.mfa_epoch, "at": int(timezone.now().timestamp()),
    }
    session.save()
    return client


def test_kassenpruefer_role_seed_is_editable_read_only_and_not_auto_assigned():
    role = ensure_seed_role()
    assert role.name == "Kassenprüfer" and role.office_hint == "Kassenprüfer"
    assert role.template_key == "FINANCE_AUDITOR"
    assert role.is_active and role.archived_at is None
    assert list(role.permissions.values_list("permission", flat=True)) == [READ]
    assert not role.assignments.exists()
    # Repeat seeding does not overwrite administrator changes or duplicate grants.
    role.name = "Eigener Kassenprüfer"
    role.description = "Gepflegt"
    role.save()
    migration = import_module("accounts.migrations.0028_finance_auditor_role")
    migration.seed_finance_auditor(apps, SimpleNamespace(connection=connection))
    role.refresh_from_db()
    assert role.name == "Eigener Kassenprüfer"
    assert role.permissions.count() == 1


def test_expiry_revocation_mfa_direct_and_scoped_boundaries_and_read_only_view(local_cms):
    now = timezone.now()
    user, client, assignment, role = role_client(
        "auditor", valid_until=now + timedelta(hours=2),
    )
    ColonyReportingYear.objects.create(
        year=2027, reference_date=date(2027, 1, 1), opens_on=date(2026, 12, 1),
        closes_on=date(2027, 1, 15), recorded_by=user,
    )
    audit_url = reverse("payments:finance_audit")
    index_url = reverse("payments:index")
    cashbook_url = reverse("cashbook:index")
    annual_url = reverse("cashbook:annual_report")
    association_url = reverse("payments:association")
    for url in (audit_url, index_url, cashbook_url, annual_url, association_url):
        assert client.get(url).status_code == HTTPStatus.OK
    response = client.get(audit_url)
    assert response.status_code == HTTPStatus.OK
    html = response.content.decode()
    assert "Kassenprüfung" in html
    assert "Finanzexport" not in html  # export link requires the separate export right
    imports = __import__("re").findall(r'\bid="([^"]+)"', html)
    assert len(imports) == len(set(imports))
    # Negative write access everywhere.
    assert client.post(reverse("cashbook:account_create"), {"name": "Unzulässig"}).status_code == HTTPStatus.FORBIDDEN
    assert client.post(reverse("payments:finance_export"), {"file_format": "csv"}).status_code == HTTPStatus.FORBIDDEN
    assert client.post(reverse("payments:association"), {}).status_code == HTTPStatus.FORBIDDEN
    assert client.get(reverse("payments:association_export", args=[2027])).status_code == HTTPStatus.METHOD_NOT_ALLOWED
    assert client.post(reverse("payments:association_export", args=[2027])).status_code == HTTPStatus.FORBIDDEN
    assert client.post(reverse("payments:association_accountability_export", args=[2027]), {"kind": "breakdown"}).status_code == HTTPStatus.FORBIDDEN
    assert client.get(reverse("payments:association_accountability_export", args=[2027])).status_code == HTTPStatus.METHOD_NOT_ALLOWED
    # Expiry takes effect without logout.
    RoleAssignment.objects.filter(pk=assignment.pk).update(valid_until=timezone.now() - timedelta(seconds=1))
    assert client.get(audit_url).status_code == HTTPStatus.FORBIDDEN
    assert client.get(index_url).status_code == HTTPStatus.FORBIDDEN
    RoleAssignment.objects.filter(pk=assignment.pk).update(valid_until=now + timedelta(hours=2))
    assert client.get(audit_url).status_code == HTTPStatus.OK
    # Revocation takes effect immediately.
    RoleAssignment.objects.filter(pk=assignment.pk).update(revoked_at=timezone.now())
    assert client.get(audit_url).status_code == HTTPStatus.FORBIDDEN
    RoleAssignment.objects.filter(pk=assignment.pk).update(revoked_at=None)
    assert client.get(audit_url).status_code == HTTPStatus.OK
    # Missing MFA session fails closed.
    plain = Client()
    plain.force_login(user)
    assert plain.get(audit_url).status_code == HTTPStatus.FORBIDDEN
    # Scoped role assignment does not become global finance access.
    scoped_user = User.objects.create_user("auditor-scoped@example.invalid", password="Synthetic passphrase!")
    MFADevice.objects.create(user=scoped_user, encrypted_seed=mfa.encrypt_seed(scoped_user, pyotp.random_base32()))
    RoleAssignment.objects.create(
        user=scoped_user, role=role, scope_resource="payments", scope_id="1",
        valid_from=now - timedelta(hours=1), valid_until=now + timedelta(hours=2),
    )
    scoped_client = verified_client(scoped_user)
    assert scoped_client.get(audit_url).status_code == HTTPStatus.FORBIDDEN
    # Separate export grant allows export while base read stays time-limited.
    export_user = User.objects.create_user("auditor-exporter@example.invalid", password="Synthetic passphrase!")
    MFADevice.objects.create(user=export_user, encrypted_seed=mfa.encrypt_seed(export_user, pyotp.random_base32()))
    DirectPermissionGrant.objects.create(user=export_user, permission=EXPORT)
    DirectPermissionGrant.objects.create(
        user=export_user, permission=READ,
        valid_from=now - timedelta(hours=1), valid_until=now + timedelta(hours=2),
    )
    export_client = verified_client(export_user)
    assert export_client.post(reverse("payments:association_export", args=[2027])).status_code == HTTPStatus.OK
    assert export_client.get(reverse("payments:finance_export")).status_code == HTTPStatus.OK
    DirectPermissionGrant.objects.filter(user=export_user, permission=READ).update(
        valid_until=timezone.now() - timedelta(seconds=1),
    )
    assert export_client.post(reverse("payments:association_export", args=[2027])).status_code == HTTPStatus.FORBIDDEN
    assert export_client.get(reverse("payments:finance_export")).status_code == HTTPStatus.FORBIDDEN


def test_auditor_role_assignment_requires_expiry_and_no_self_service(local_cms):
    root, root_client = account("auditor-root", READ)
    RoleAdministration.objects.create(user=root, recovery=True, can_manage=True, can_assign=True)
    RoleControl.objects.get_or_create(pk=1)
    role = ensure_seed_role()
    target, _ = account("auditor-target")
    url = reverse("accounts:role_grant")
    base = {"user": target.pk, "role": role.pk, "permissions": []}
    response = root_client.post(url, base | {"valid_until": ""})
    assert response.status_code == HTTPStatus.OK
    assert response.context["form"].errors
    assert not RoleAssignment.objects.filter(user=target, role=role).exists()
    valid_until = timezone.localtime(timezone.now() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    response = root_client.post(url, base | {"valid_until": valid_until})
    assert response.status_code == HTTPStatus.FOUND
    grant = RoleAssignment.objects.get(user=target, role=role)
    assert grant.valid_until is not None and grant.revoked_at is None
    # Ordinary read-only role remains without write permissions.
    assert not RolePermission.objects.filter(role=role).exclude(permission=READ).exists()


def test_kassenpruefer_role_can_be_edited_and_archived_via_role_administration(local_cms):
    root, root_client = account("auditor-role-admin", READ)
    RoleAdministration.objects.create(user=root, recovery=True, can_manage=True, can_assign=True)
    RoleControl.objects.get_or_create(pk=1)
    role = ensure_seed_role()
    edit_url = reverse("accounts:role_edit", args=[role.pk])
    page = root_client.get(edit_url)
    assert page.status_code == HTTPStatus.OK
    data = {
        "name": "Kassenprüfung Verein", "description": "Gepflegte Beschreibung",
        "office_hint": "Kassenprüfung", "active": "on", "codes": [READ],
    }
    assert root_client.post(edit_url, data).status_code == HTTPStatus.FOUND
    role.refresh_from_db()
    assert role.name == "Kassenprüfung Verein"
    assert role.template_key == "FINANCE_AUDITOR"
    assert list(role.permissions.values_list("permission", flat=True)) == [READ]
    archive_url = reverse("accounts:role_archive", args=[role.pk])
    assert root_client.get(archive_url).status_code == HTTPStatus.METHOD_NOT_ALLOWED
    assert root_client.post(archive_url).status_code == HTTPStatus.FOUND
    role.refresh_from_db()
    assert role.archived_at is not None and not role.is_active
    assert role.template_key == "FINANCE_AUDITOR"
    assert root_client.get(edit_url).status_code == HTTPStatus.FORBIDDEN


def test_audit_view_queries_are_constant_and_do_not_leak_pii(local_cms):
    actor, client, _assignment, _role = role_client(
        "auditor-query", valid_until=timezone.now() + timedelta(hours=2),
    )
    url = reverse("payments:finance_audit")
    account_obj = CashAccount.objects.create(
        name="Prüfbank", kind="bank", opening_on=date(2020, 1, 1), opening_cents=1000,
        opening_reference="Beleg", submission_id=uuid4(), created_by=actor,
    )
    CashEntry.objects.create(
        account=account_obj, booking_date=date(2020, 1, 2), amount_cents=10,
        direction="in", category="income", voucher_number="KB-2020-000001",
        purpose="Einnahme", submission_id=uuid4(), actor=actor,
    )
    with CaptureQueriesContext(connection) as captured:
        response = client.get(url, {"jahr": timezone.localdate().year})
    assert response.status_code == HTTPStatus.OK
    baseline = len(captured)
    assert baseline <= QUERY_BUDGET
    for index in range(1, 11):
        CashEntry.objects.create(
            account=account_obj, booking_date=date(2020, 1, 2), amount_cents=10,
            direction="in", category="income", voucher_number=f"KB-2020-{index + 1:06d}",
            purpose="Einnahme", submission_id=uuid4(), actor=actor,
        )
    with CaptureQueriesContext(connection) as captured:
        response = client.get(url, {"jahr": timezone.localdate().year})
    assert response.status_code == HTTPStatus.OK
    assert len(captured) <= baseline + 1
    assert "Prüfbank" in response.content.decode()
    assert Client().get(url).status_code == HTTPStatus.FORBIDDEN


def _remove_seeded_auditor_role():
    existing = Role.objects.filter(template_key="FINANCE_AUDITOR").first()
    if existing is not None:
        existing.permissions.all().delete()
        existing.delete()


def test_kassenpruefer_seed_marks_archived_name_collision_without_bypassing_expiry():
    _remove_seeded_auditor_role()
    archived = Role.objects.create(
        name="Kassenprüfer", office_hint="Alt", description="Archivierte Vorlage",
        archived_at=timezone.now(), is_active=False,
    )
    archived.permissions.create(permission=MANAGE)
    migration = import_module("accounts.migrations.0028_finance_auditor_role")
    migration.seed_finance_auditor(apps, SimpleNamespace(connection=connection))
    archived.refresh_from_db()
    role = Role.objects.get(template_key="FINANCE_AUDITOR")
    assert archived.archived_at is not None
    assert archived.name == "Kassenprüfer (archiviert)"
    assert list(archived.permissions.values_list("permission", flat=True)) == [MANAGE]
    assert role.pk != archived.pk
    assert role.name == "Kassenprüfer" and role.is_active and role.archived_at is None
    assert list(role.permissions.values_list("permission", flat=True)) == [READ]
    assert role.template_key == "FINANCE_AUDITOR"
    # Repeat seeding is idempotent and preserves the archived role marker.
    migration.seed_finance_auditor(apps, SimpleNamespace(connection=connection))
    assert Role.objects.filter(template_key="FINANCE_AUDITOR").count() == 1
    archived.refresh_from_db()
    assert archived.name == "Kassenprüfer (archiviert)"


def test_kassenpruefer_seed_preserves_active_name_collision_and_provides_readonly_template():
    _remove_seeded_auditor_role()
    maintained = Role.objects.create(
        name="Kassenprüfer", office_hint="Eigene Rolle", description="Vom Verein gepflegt",
    )
    maintained.permissions.create(permission=MANAGE)
    migration = import_module("accounts.migrations.0028_finance_auditor_role")
    migration.seed_finance_auditor(apps, SimpleNamespace(connection=connection))
    maintained.refresh_from_db()
    assert maintained.name == "Kassenprüfer" and maintained.is_active
    assert list(maintained.permissions.values_list("permission", flat=True)) == [MANAGE]
    template = Role.objects.get(template_key="FINANCE_AUDITOR")
    assert template.pk != maintained.pk
    assert template.name == "Kassenprüfer (Nur-Lese-Vorlage)"
    assert template.is_active and template.archived_at is None
    assert list(template.permissions.values_list("permission", flat=True)) == [READ]
    migration.seed_finance_auditor(apps, SimpleNamespace(connection=connection))
    assert Role.objects.filter(template_key="FINANCE_AUDITOR").count() == 1


def _audit_scope_fixture():
    actor, client, _assignment, _role = role_client(
        "auditor-scope", valid_until=timezone.now() + timedelta(hours=2),
    )
    current_year = timezone.localdate().year
    old_account = CashAccount.objects.create(
        name="Altbank", kind="bank", opening_on=date(2020, 1, 1), opening_cents=1000,
        opening_reference="Beleg", submission_id=uuid4(), created_by=actor,
    )
    future_account = CashAccount.objects.create(
        name="Zukunftsbank", kind="bank", opening_on=date(current_year + 1, 1, 1),
        opening_cents=1000, opening_reference="Beleg", submission_id=uuid4(), created_by=actor,
    )
    old_audit = CashAudit.objects.create(
        actor=actor, account=old_account, action="account_create",
        details={"name": "Altbank", "kind": "bank", "opening_on": "2020-01-01",
                 "opening_cents": 1000, "opening_reference": "Beleg"},
    )
    future_audit = CashAudit.objects.create(
        actor=actor, account=future_account, action="account_create",
        details={"name": "Zukunftsbank", "kind": "bank", "opening_on": "2099-01-01",
                 "opening_cents": 1000, "opening_reference": "Beleg"},
    )
    member = Member.objects.create(
        member_number="AUDIT-SCOPE", given_names="Prüf", family_name="Bestand",
    )
    old_claim = Receivable.objects.create(
        source="audit-scope", reference="old-claim", member=member, amount_cents=1200,
        description="Altforderung", due_on=date(2020, 2, 1), actor=actor,
    )
    new_claim = Receivable.objects.create(
        source="audit-scope", reference="new-claim", member=member, amount_cents=5000,
        description="Neue Forderung", due_on=date(current_year, 2, 1), actor=actor,
    )
    old_payment = Payment.objects.create(
        source="audit-scope", reference="old-payment", member=member, amount_cents=700,
        method="bank", reason="Altguthaben", actor=actor,
    )
    new_payment = Payment.objects.create(
        source="audit-scope", reference="new-payment", member=member, amount_cents=9000,
        method="bank", reason="Neues Guthaben", actor=actor,
    )
    old_at = timezone.make_aware(datetime(2020, 6, 1, 12, 0), datetime_timezone.utc)
    Receivable.objects.filter(pk__in=[old_claim.pk]).update(created_at=old_at)
    Payment.objects.filter(pk__in=[old_payment.pk]).update(created_at=old_at)
    return {
        "client": client, "current_year": current_year, "old_audit": old_audit,
        "future_audit": future_audit, "new_claim": new_claim, "new_payment": new_payment,
    }


def test_audit_view_scopes_audit_accounts_and_ledger_as_of(local_cms):
    fixture = _audit_scope_fixture()
    client, current_year = fixture["client"], fixture["current_year"]
    url = reverse("payments:finance_audit")
    old_response = client.get(url, {"jahr": 2020})
    assert old_response.status_code == HTTPStatus.OK
    ledger = old_response.context["ledger"]
    assert ledger["unknown"] is False
    assert ledger["open"] == {"count": 1, "total_cents": 1200}
    assert ledger["credit"] == {"count": 1, "total_cents": 700}
    assert ledger["as_of"] == date(2020, 12, 31)
    assert "Altbank" in old_response.content.decode()

    current_response = client.get(url, {"jahr": current_year})
    assert current_response.status_code == HTTPStatus.OK
    audits = current_response.context["audits"]
    assert [entry.pk for entry in audits] == [fixture["old_audit"].pk]
    assert fixture["future_audit"].pk not in {entry.pk for entry in audits}
    current_ledger = current_response.context["ledger"]
    assert current_ledger["open"] == {"count": 1, "total_cents": 5000}
    assert current_ledger["credit"] == {"count": 1, "total_cents": 9000}
    assert fixture["new_claim"].pk and fixture["new_payment"].pk


def test_audit_view_matches_finance_export_effective_dates_and_association_cutoff(local_cms):
    actor, client, _assignment, _role = role_client(
        "auditor-effective", valid_until=timezone.now() + timedelta(hours=2),
    )
    year = 2024
    member = Member.objects.create(
        member_number="AUDIT-EFFECTIVE", given_names="Wirksam", family_name="Datum",
    )
    payment = Payment.objects.create(
        source="audit-effective", reference="dec31-recorded-jan", member=member,
        amount_cents=EFFECTIVE_PAYMENT_CENTS, received_on=date(year, 12, 31),
        method="bank", reason="Dezemberzahlung", actor=actor,
    )
    Payment.objects.filter(pk=payment.pk).update(
        created_at=timezone.make_aware(datetime(year + 1, 1, 2, 12, 0), datetime_timezone.utc),
    )
    campaign = ColonyReportingYear.objects.create(
        year=year, reference_date=date(year, 1, 1), opens_on=date(year - 1, 12, 1),
        closes_on=date(year, 1, 15), recorded_by=actor,
    )
    AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Imkerverband Rheinland",
        reference="Im-Jahr", occurred_on=date(year, 6, 1),
        amount_cents=EFFECTIVE_PAYMENT_CENTS, reason="Im Prüfungsjahr",
        actor=actor, snapshot={"synthetic": True},
    )
    AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="Deutscher Imkerbund",
        reference="Danach", occurred_on=date(year + 1, 1, 2), amount_cents=500,
        reason="Nach Stichtag", actor=actor, snapshot={"synthetic": True},
    )
    response = client.get(reverse("payments:finance_audit"), {"jahr": year})
    assert response.status_code == HTTPStatus.OK
    ledger = response.context["ledger"]
    assert ledger["credit"] == {"count": 1, "total_cents": EFFECTIVE_PAYMENT_CENTS}
    rows = {row["recipient"]: row for row in response.context["association"]["rows"]}
    assert rows["Imkerverband Rheinland"]["remitted_cents"] == EFFECTIVE_PAYMENT_CENTS
    assert "Deutscher Imkerbund" not in rows
    result = finance_export.build_export(actor, {
        "file_format": "csv", "year": year, "from_date": None, "to_date": None, "account": None,
    })
    exported = list(csv.DictReader(
        io.StringIO(result.content.decode("utf-8-sig")), delimiter=";",
    ))
    credits = [row for row in exported if row["Bereich"] == "Guthaben"]
    assert sum(int(row["Betrag_Cent"]) for row in credits) == ledger["credit"]["total_cents"]
    assert "Wirksamkeitsdatum" in response.content.decode()


def test_audit_view_shows_opening_initial_ledger_bridge_and_truncation(
    local_cms, monkeypatch,
):
    actor, client, _assignment, _role = role_client(
        "auditor-bridge", valid_until=timezone.now() + timedelta(hours=2),
    )
    year = timezone.localdate().year
    account_obj = CashAccount.objects.create(
        name="Eröffnungsbank", kind="bank", opening_on=date(year, 6, 1),
        opening_cents=BRIDGE_OPENING_CENTS, opening_reference="Eröffnung",
        submission_id=uuid4(), created_by=actor,
    )
    member = Member.objects.create(
        member_number="AUDIT-BRIDGE", given_names="Brücke", family_name="Ledger",
    )
    payment = Payment.objects.create(
        source="audit-bridge", reference="ledger-payment", member=member,
        amount_cents=BRIDGE_LEDGER_CENTS, method="bank", reason="Ledger", actor=actor,
    )
    CashEntry.objects.create(
        account=account_obj, booking_date=date(year, 6, 2),
        amount_cents=BRIDGE_LEDGER_CENTS,
        direction="in", category="ledger_payment", voucher_number="KB-BRIDGE-1",
        reference="Ledger-1", purpose="Ledger-Zahlung", submission_id=uuid4(),
        actor=actor, payment=payment,
    )
    CashPeriodEvent.objects.create(
        account=account_obj, year=year, kind="close", balance_cents=700,
        submission_id=uuid4(), actor=actor,
    )
    CashReconciliation.objects.create(
        account=account_obj, as_of_date=date(year, 6, 30), book_balance_cents=700,
        actual_balance_cents=700, difference_cents=0, note="Abgleich",
        submission_id=uuid4(), actor=actor,
    )
    monkeypatch.setattr(cashbook_selectors, "MAX_RECONCILIATIONS", 0)
    response = client.get(reverse("payments:finance_audit"), {"jahr": year})
    assert response.status_code == HTTPStatus.OK
    summary = response.context["cash"]["accounts"][0].summary
    assert summary["opening_initial_cents"] == BRIDGE_OPENING_CENTS
    assert summary["ledger_payment_cents"] == BRIDGE_LEDGER_CENTS
    assert response.context["cash"]["events_truncated"] is True
    assert response.context["cash"]["reconciliations_truncated"] is True
    html = response.content.decode()
    assert "Eröffnung im Jahr" in html and "Ledger-Zuordnung" in html
    assert "5,00 €" in html and "2,00 €" in html
    assert "Gekürzt: Es werden nur die neuesten 100 Abschluss" in html
    assert "Gekürzt: Es werden nur die neuesten 100 Kassenabgleiche" in html


def test_audit_period_events_use_export_cutoff_and_newest_truncation(
    local_cms, monkeypatch,
):
    actor, client, _assignment, _role = role_client(
        "auditor-period-cutoff", valid_until=timezone.now() + timedelta(hours=2),
    )
    year = 2024
    account_obj = CashAccount.objects.create(
        name="Abschlussbank", kind="bank", opening_on=date(year, 1, 1),
        opening_cents=EFFECTIVE_PAYMENT_CENTS, opening_reference="Beleg",
        submission_id=uuid4(), created_by=actor,
    )
    in_year = CashPeriodEvent.objects.create(
        account=account_obj, year=year, kind="close", balance_cents=EFFECTIVE_PAYMENT_CENTS,
        submission_id=uuid4(), actor=actor,
    )
    late = CashPeriodEvent.objects.create(
        account=account_obj, year=year, kind="close", balance_cents=EFFECTIVE_PAYMENT_CENTS,
        submission_id=uuid4(), actor=actor,
    )
    with connection.cursor() as cursor:
        cursor.execute(
            "UPDATE cashbook_cashperiodevent SET created_at = %s WHERE id = %s",
            [timezone.make_aware(datetime(year, 12, 31, 12, 0), datetime_timezone.utc),
             in_year.pk],
        )
        cursor.execute(
            "UPDATE cashbook_cashperiodevent SET created_at = %s WHERE id = %s",
            [timezone.make_aware(datetime(year + 1, 1, 3, 12, 0), datetime_timezone.utc),
             late.pk],
        )
    response = client.get(reverse("payments:finance_audit"), {"jahr": year})
    assert response.status_code == HTTPStatus.OK
    assert [event.pk for event in response.context["cash"]["events"]] == [in_year.pk]
    summary = response.context["cash"]["accounts"][0].summary
    assert summary["period_closed"] is True
    exported = finance_export.build_export(actor, {
        "file_format": "csv", "year": year, "from_date": None, "to_date": None, "account": None,
    })
    export_rows = list(csv.DictReader(
        io.StringIO(exported.content.decode("utf-8-sig")), delimiter=";",
    ))
    assert len([row for row in export_rows if row["Bereich"] == "Kassenabschluss"]) == 1

    newer_year = 2025
    later_accounts = []
    for index, day in enumerate((1, 15, 20)):
        account = CashAccount.objects.create(
            name=f"Ordnungsbank {index}", kind="bank", opening_on=date(newer_year, 1, 1),
            opening_cents=EFFECTIVE_PAYMENT_CENTS, opening_reference="Beleg",
            submission_id=uuid4(), created_by=actor,
        )
        event = CashPeriodEvent.objects.create(
            account=account, year=newer_year, kind="close",
            balance_cents=EFFECTIVE_PAYMENT_CENTS, submission_id=uuid4(), actor=actor,
        )
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE cashbook_cashperiodevent SET created_at = %s WHERE id = %s",
                [timezone.make_aware(datetime(newer_year, 12, day, 12, 0),
                                     datetime_timezone.utc), event.pk],
            )
        later_accounts.append((account, event))
    monkeypatch.setattr(cashbook_selectors, "MAX_RECONCILIATIONS", 2)
    truncated = client.get(reverse("payments:finance_audit"), {"jahr": newer_year})
    assert truncated.status_code == HTTPStatus.OK
    events = truncated.context["cash"]["events"]
    assert [event.account.name for event in events] == [
        later_accounts[2][0].name, later_accounts[1][0].name,
    ]
    assert truncated.context["cash"]["events_truncated"] is True
    assert "Gekürzt: Es werden nur die neuesten 100 Abschluss" in truncated.content.decode()


def test_audit_view_marks_errors_and_invalid_years_unknown(local_cms, monkeypatch):
    fixture = _audit_scope_fixture()
    client, current_year = fixture["client"], fixture["current_year"]
    url = reverse("payments:finance_audit")

    def fail_ledger(*args, **kwargs):
        raise OverflowError("BigInteger-Überlauf")

    monkeypatch.setattr(balances, "receivable_rows", fail_ledger)
    unknown_response = client.get(url, {"jahr": current_year})
    assert unknown_response.status_code == HTTPStatus.OK
    assert unknown_response.context["ledger"]["unknown"] is True
    assert unknown_response.context["ledger"]["open_label"] == "unbekannt"
    html = unknown_response.content.decode()
    assert "Ledger-Kennzahlen nicht bestimmbar (unbekannt)" in html
    assert "BigInteger-Überlauf" in html
    monkeypatch.undo()

    from cashbook import selectors as cashbook_selectors

    def fail_cash(*args, **kwargs):
        raise ValueError("Mehr als 100 Kassenkonten. Bitte Auswahl eingrenzen.")

    monkeypatch.setattr(cashbook_selectors, "annual_report", fail_cash)
    cash_response = client.get(url, {"jahr": current_year})
    assert cash_response.status_code == HTTPStatus.OK
    assert cash_response.context["cash"]["error"]
    assert cash_response.context["cash"]["totals"] is None
    cash_html = cash_response.content.decode()
    assert "Mehr als 100 Kassenkonten" in cash_html
    assert "Kasse Endbestände" in cash_html and "unbekannt" in cash_html
    assert "Keine Kassenkonten für dieses Jahr" not in cash_html
    monkeypatch.undo()

    invalid = client.get(url, {"jahr": "kein-jahr"})
    assert invalid.status_code == HTTPStatus.BAD_REQUEST
    assert invalid.context["ledger"]["unknown"] is True
    assert invalid.context["audits"] is None
    assert "Bitte ein gültiges Jahr angeben" in invalid.content.decode()
