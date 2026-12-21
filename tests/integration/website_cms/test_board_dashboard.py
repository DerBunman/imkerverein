"""PostgreSQL integration tests for the permission-filtered board dashboard (#123)."""
import re
from datetime import timedelta
from http import HTTPStatus
from types import SimpleNamespace

import pytest
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import Client, RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.models import DirectPermissionGrant, MFADevice, User
from accounts.permissions import PermissionCode
from equipment import dashboard as equipment_dashboard
from equipment import services as equipment_services
from events import dashboard as event_dashboard
from events import selectors as event_selectors
from events.models import Event
from fees import dashboard as fee_dashboard
from fees.models import (
    AnnualAssessment,
    AnnualChangeRequest,
    FeePaymentPolicy,
    FeeRate,
    FeeSchedule,
)
from members import dashboard as members_dashboard
from members.models import (
    ColonyCount,
    ColonyCountRevision,
    ColonyReportingYear,
    Member,
    Membership,
    MembershipStatusPeriod,
    MembershipType,
    MembershipTypeVersion,
)
from orders import dashboard as order_dashboard
from orders import selectors as order_selectors
from orders.models import Campaign, Order
from payments import balances, ledger
from payments import dashboard as payment_dashboard
from payments.models import CaptureReview

from .helpers import account
from .performance_fixtures import seed_members
from .test_equipment import (
    INVENTORY,
    RESERVATION,
    make_asset,
    make_loans,
    make_member,
    make_reservation,
    make_type,
    request_for,
)
from .test_equipment import MEMBERS_READ as EQUIPMENT_MEMBERS_READ
from .test_equipment_loans import ISSUE, RETURN, issue, make_overdue
from .test_finance_dashboard import fee_liability_setup, seed_finance_data

# Authorization/MFA paths retain real Argon2 password hashing (no fast fixture).
pytestmark = [pytest.mark.django_db]

HOME = reverse("accounts:home")
EXPECTED_COLONIES = 4
EXPECTED_GLOBAL_CAMPAIGNS = 3
EXPECTED_ORDERABLE_CAMPAIGNS = 1
EXPECTED_UPCOMING_EVENTS = 3
EXPECTED_SCOPED_EVENTS = 2
EXPECTED_CROSSED_UNCLEAR = 2
EXPECTED_INITIAL_VISIBLE_MEMBERS = 6
BOARD_QUERY_CEILING = 158
SCOPED_MEMBER_QUERY_BUDGET = 93
WARNING_EQUIPMENT_LABEL = "Belegung teilweise nicht sichtbar – Scope unvollständig"


def board_account(name, *grants, verified=True, bind=True, active=True, device=True):
    user = User.objects.create_user(
        f"{name}@example.invalid", password="Synthetic board dashboard passphrase 39!",
    )
    member = None
    today = timezone.localdate()
    if bind:
        member = Member.objects.create(
            member_number=f"BD-{name}", given_names="Demo", family_name=name,
            user=user, contact_email=user.email,
        )
        kind = MembershipType.objects.get(key="ORDINARY")
        Membership.objects.create(
            member=member, membership_type=kind, valid_from=today, recorded_by=user,
        )
        MembershipStatusPeriod.objects.create(
            member=member, status="active" if active else "ended",
            valid_from=today, recorded_by=user,
        )
    for grant in grants:
        code, scope = grant if isinstance(grant, tuple) else (grant, None)
        DirectPermissionGrant.objects.create(
            user=user, permission=code,
            **({"scope_resource": scope[0], "scope_id": scope[1]} if scope else {}),
        )
    if device:
        MFADevice.objects.create(
            user=user, encrypted_seed=mfa.encrypt_seed(user, "JBSWY3DPEHPK3PXP"),
        )
    client = Client()
    client.force_login(user)
    if verified and device:
        session = client.session
        session[mfa.MARKER] = {
            "user": user.pk, "epoch": user.mfa_epoch, "at": int(timezone.now().timestamp()),
        }
        session.save()
    return user, member, client


def sections(page):
    assert page.status_code == HTTPStatus.OK
    assert "dashboard_sections" in page.context
    values = page.context["dashboard_sections"]
    return {section.key: section for section in values if section.key}


def metric_values(section):
    return {metric.label: metric.value for metric in section.metrics}


def row_values(section):
    return {row.label: [cell.value for cell in row.cells] for row in section.rows}


def ids(content):
    return re.findall(r'\bid="([^"]+)"', content)


def direct_request(user, client, path=HOME):
    request = RequestFactory().get(path)
    request.user = user
    request.session = client.session
    return request


def grant_member_scope(user, members):
    DirectPermissionGrant.objects.bulk_create([
        DirectPermissionGrant(
            user=user, permission=PermissionCode.MEMBERS_READ,
            scope_resource="members", scope_id=str(member.pk),
        )
        for member in members
    ])


def add_visible_members(actor, prefix, start, stop):
    day = timezone.localdate()
    kind = MembershipType.objects.get(key="ORDINARY")
    members = Member.objects.bulk_create([
        Member(
            member_number=f"{prefix}-{index:04d}", given_names="Sichtbar",
            family_name=f"Mitglied {index}", person_kind="adult",
            contact_email=f"{prefix.lower()}-{index}@example.invalid",
        )
        for index in range(start, stop)
    ])
    Membership.objects.bulk_create([
        Membership(
            member=member, membership_type=kind, valid_from=day, recorded_by=actor,
        )
        for member in members
    ])
    MembershipStatusPeriod.objects.bulk_create([
        MembershipStatusPeriod(
            member=member, status="active", valid_from=day, recorded_by=actor,
        )
        for member in members
    ])
    grant_member_scope(actor, members)
    return members


def test_sections_helper_fails_closed_and_provider_error_is_not_green(local_cms, monkeypatch):
    with pytest.raises(AssertionError):
        sections(SimpleNamespace(status_code=HTTPStatus.INTERNAL_SERVER_ERROR, context={}))
    with pytest.raises(AssertionError):
        sections(SimpleNamespace(status_code=HTTPStatus.OK, context={}))
    _, _, client = board_account("bd-provider-error", PermissionCode.PAYMENTS_READ)

    def fail(*args, **kwargs):
        raise RuntimeError("Synthetic board provider failure")

    monkeypatch.setattr(payment_dashboard, "board_section", fail)
    with pytest.raises(RuntimeError, match="Synthetic board provider failure"):
        client.get(HOME)


def test_board_sections_require_bound_active_membership_permission_and_mfa(local_cms):
    _, _, plain = board_account("bd-plain", device=False)
    page = plain.get(HOME)
    assert page.status_code == HTTPStatus.OK
    assert not sections(page)
    assert b'id="club-memberships"' in page.content
    assert reverse("member_admin:index").encode() not in page.content

    _, unbound = account(
        "bd-unbound",
        PermissionCode.PAYMENTS_READ, PermissionCode.FEES_MANAGE,
        PermissionCode.EQUIPMENT_INVENTORY_MANAGE, PermissionCode.ORDERS_MANAGE,
        PermissionCode.EVENTS_READ_BOARD,
    )
    page = unbound.get(HOME)
    assert page.status_code == HTTPStatus.OK
    assert not sections(page)
    for key in ("board-finances", "board-fees", "board-equipment", "board-orders", "board-events"):
        assert key.encode() not in page.content

    _, inactive_member, inactive = board_account(
        "bd-inactive", PermissionCode.PAYMENTS_READ, active=False,
    )
    inactive_member.status_periods.update(status="suspended")
    page = inactive.get(HOME)
    assert page.status_code == HTTPStatus.OK
    assert "Keine aktive Mitgliedschaft" in page.content.decode()
    assert "dashboard_sections" not in page.context
    for key in ("board-finances", "board-fees", "board-equipment", "board-orders", "board-events"):
        assert f'id="{key}"' not in page.content.decode()

    _, _, no_mfa = board_account(
        "bd-no-mfa", PermissionCode.PAYMENTS_READ, verified=False,
    )
    response = no_mfa.get(HOME)
    assert response.status_code == HTTPStatus.FOUND
    assert "mfa" in response.url
    _, _, all_no_mfa = board_account(
        "bd-all-no-mfa",
        PermissionCode.PAYMENTS_READ, PermissionCode.FEES_MANAGE,
        PermissionCode.EQUIPMENT_INVENTORY_MANAGE, PermissionCode.ORDERS_MANAGE,
        PermissionCode.EVENTS_READ_BOARD, verified=False,
    )
    assert all_no_mfa.get(HOME).status_code == HTTPStatus.FOUND

    actor, _, client = board_account("bd-revoked", PermissionCode.PAYMENTS_READ)
    page = client.get(HOME)
    assert "board-finances" in sections(page)
    DirectPermissionGrant.objects.filter(user=actor, permission=PermissionCode.PAYMENTS_READ).update(
        revoked_at=timezone.now(),
    )
    page = client.get(HOME)
    assert "board-finances" not in sections(page)
    assert "board-finances" not in page.content.decode()

    _, _, scoped_payments = board_account(
        "bd-payments-scoped", (PermissionCode.PAYMENTS_READ, ("payments", "1")),
    )
    assert "board-finances" not in sections(scoped_payments.get(HOME))

    _, _, scoped_fees = board_account(
        "bd-fees-scoped", (PermissionCode.FEES_MANAGE, ("fees", "1")),
    )
    assert "board-fees" not in sections(scoped_fees.get(HOME))

    _, _, generate_only = board_account(
        "bd-fees-generate", PermissionCode.FEES_ASSESSMENTS_GENERATE,
    )
    assert "board-fees" not in sections(generate_only.get(HOME))


def test_board_module_adapters_reject_unbound_and_inactive_direct_calls(local_cms):
    unbound, unbound_client = account(
        "bd-direct-unbound",
        PermissionCode.MEMBERS_READ, PermissionCode.PAYMENTS_READ,
        PermissionCode.FEES_MANAGE, PermissionCode.EQUIPMENT_INVENTORY_MANAGE,
        PermissionCode.ORDERS_MANAGE, PermissionCode.EVENTS_READ_BOARD,
    )
    request = RequestFactory().get(HOME)
    request.user = unbound
    request.session = unbound_client.session
    assert payment_dashboard.board_section(request) is None
    assert payment_dashboard.board_section(
        request, access_flags={"read": True, "manage": True},
    ) is None
    assert fee_dashboard.board_section(request) is None
    assert fee_dashboard.board_section(
        request, flags={"fees_read": True, "adjust": True, "payments_manage": True},
    ) is None
    assert equipment_dashboard.board_section(request) is None
    assert order_dashboard.board_section(request) is None
    assert event_dashboard.board_section(request) is None
    assert members_dashboard.board_section(request, None) is None
    assert members_dashboard.membership_links(request) == ()
    assert members_dashboard.colony_links(request) == ()

    inactive, inactive_member, inactive_client = board_account(
        "bd-direct-inactive",
        PermissionCode.PAYMENTS_READ, PermissionCode.FEES_MANAGE,
        PermissionCode.EQUIPMENT_INVENTORY_MANAGE, PermissionCode.ORDERS_MANAGE,
        PermissionCode.EVENTS_READ_BOARD, active=False,
    )
    inactive_member.status_periods.update(status="suspended")
    request = RequestFactory().get(HOME)
    request.user = inactive
    request.session = inactive_client.session
    assert payment_dashboard.board_section(request) is None
    assert fee_dashboard.board_section(request) is None
    assert equipment_dashboard.board_section(request) is None
    assert order_dashboard.board_section(request) is None
    assert event_dashboard.board_section(request) is None
    assert members_dashboard.board_section(request, inactive_member) is None
    assert members_dashboard.membership_links(request) == ()


def test_board_adapters_ignore_injected_projections_without_grants(local_cms):
    viewer, viewer_member, client = board_account("bd-injected", device=True)
    request = direct_request(viewer, client)
    member_scopes_global = {
        members_dashboard.READ: None, members_dashboard.MANAGE: None,
    }
    equipment_scopes_global = {
        PermissionCode.EQUIPMENT_INVENTORY_MANAGE: None,
        PermissionCode.EQUIPMENT_RESERVATION_MANAGE: None,
        PermissionCode.EQUIPMENT_LOAN_ISSUE: None,
        PermissionCode.EQUIPMENT_LOAN_RETURN: None,
    }
    assert payment_dashboard.board_section(
        request, access_flags={"read": True, "manage": True},
        bound_member=viewer_member,
    ) is None
    assert fee_dashboard.board_section(
        request,
        flags={"fees_read": True, "adjust": True, "payments_manage": True},
        member_scopes=member_scopes_global, bound_member=viewer_member,
    ) is None
    assert equipment_dashboard.board_section(
        request, scopes=equipment_scopes_global, bound_member=viewer_member,
    ) is None
    assert order_dashboard.board_section(
        request, scopes=None, bound_member=viewer_member,
    ) is None
    assert order_dashboard.board_section(
        request, scopes=frozenset({str(viewer_member.pk)}), bound_member=viewer_member,
    ) is None
    assert event_dashboard.board_section(request, bound_member=viewer_member) is None
    assert members_dashboard.board_section(
        request, viewer_member, scopes=member_scopes_global,
        bound_member=viewer_member,
    ) is None
    assert members_dashboard.scope_state({}) == ("none", None)
    assert members_dashboard.membership_links(
        request, scopes=member_scopes_global, bound_member=viewer_member,
    ) == ()
    assert members_dashboard.colony_links(
        request, scopes=member_scopes_global, bound_member=viewer_member,
    ) == ()


REVOKED_CONTEXT_GRANTS = (
    PermissionCode.MEMBERS_READ, PermissionCode.PAYMENTS_READ,
    PermissionCode.FEES_MANAGE, PermissionCode.EQUIPMENT_INVENTORY_MANAGE,
    PermissionCode.ORDERS_MANAGE, PermissionCode.EVENTS_READ_BOARD,
)


def assert_board_adapters_allowed(user, client):
    request = direct_request(user, client)
    assert payment_dashboard.board_section(request) is not None
    assert fee_dashboard.board_section(request) is not None
    assert equipment_dashboard.board_section(request) is not None
    assert order_dashboard.board_section(request) is not None
    assert event_dashboard.board_section(request) is not None
    assert members_dashboard.membership_links(request) != ()


def assert_board_adapters_denied(user, member, client):
    request = direct_request(user, client)
    assert payment_dashboard.board_section(request) is None
    assert fee_dashboard.board_section(request) is None
    assert equipment_dashboard.board_section(request) is None
    assert order_dashboard.board_section(request) is None
    assert event_dashboard.board_section(request) is None
    if member is not None:
        assert members_dashboard.board_section(request, member) is None
    assert members_dashboard.membership_links(request) == ()
    assert members_dashboard.colony_links(request) == ()


def test_board_adapters_reject_inactive_user_despite_active_member(local_cms):
    viewer, viewer_member, client = board_account(
        "bd-inactive-user", *REVOKED_CONTEXT_GRANTS,
    )
    assert_board_adapters_allowed(viewer, client)
    User.objects.filter(pk=viewer.pk).update(is_active=False)
    assert_board_adapters_denied(User.objects.get(pk=viewer.pk), viewer_member, client)


def test_board_adapters_reject_revoked_mfa_marker_and_epoch(local_cms):
    viewer, viewer_member, client = board_account(
        "bd-revoked-mfa", *REVOKED_CONTEXT_GRANTS,
    )
    assert_board_adapters_allowed(viewer, client)
    session = client.session
    session.pop(mfa.MARKER)
    session.save()
    assert_board_adapters_denied(viewer, viewer_member, client)
    viewer.mfa_epoch += 1
    viewer.save(update_fields=["mfa_epoch"])
    assert_board_adapters_denied(viewer, viewer_member, client)


def test_board_adapters_reject_revoked_session(local_cms):
    user, _, client = board_account("bd-revoked-session", *REVOKED_CONTEXT_GRANTS)
    assert_board_adapters_allowed(user, client)
    client.logout()
    assert_board_adapters_denied(user, None, client)


def test_board_adapters_reject_revoked_member_binding(local_cms):
    user, member, client = board_account("bd-revoked-binding", *REVOKED_CONTEXT_GRANTS)
    assert_board_adapters_allowed(user, client)
    member.status_periods.update(status="suspended")
    assert_board_adapters_denied(user, member, client)


def test_finance_board_section_aggregates_and_hides_individual_data(local_cms, monkeypatch):
    actor, _, client = board_account("bd-finance", PermissionCode.PAYMENTS_READ)
    campaign = fee_liability_setup(actor)
    seed_finance_data(actor)
    page = client.get(HOME)
    assert page.status_code == HTTPStatus.OK
    section = sections(page)["board-finances"]
    values = metric_values(section)
    assert values["Offene Forderungen"] == "46,50 €"
    assert values["Überfällige Forderungen"] == "41,50 €"
    assert values["Fällig in 30 Tagen"] == "5,00 €"
    assert values["Unzugeordnetes Guthaben"] == "26,00 €"
    assert values["Offene Verbandsverbindlichkeiten"] == "17,50 €"
    assert values["Kassenbestand gesamt"] == "120,00 €"
    assert section.as_of == timezone.localdate()
    assert row_values(section)["Enthaltene Kreisrückvergütung"][0] == "unbekannt"
    assert section.status_tone == "warning"
    assert section.status_label == "Teilweise unbekannt – keine unvollständige Summe"
    links = {link.label: link.url for link in section.links}
    for url in (
        reverse("payments:cashier_dashboard"), reverse("cashbook:index"),
        reverse("payments:index"),
    ):
        assert url in links.values()
        assert client.get(url).status_code == HTTPStatus.OK
    html = page.content.decode()
    assert "Geheimname" not in html and "Geheimspender" not in html
    assert "geheim@example.invalid" not in html and "Geheimstraße" not in html
    assert "Imkerverband Rheinland" not in html
    assert "Dashboard-Bank" not in html
    assert "board-finances-heading" in html
    assert "portal-table-card" in html
    assert 'class="portal-metrics"' in html
    assert len(ids(html)) == len(set(ids(html)))

    CaptureReview.objects.create(
        provider="mock", capture_reference="usd-board", order_reference="order-usd",
        evidence_digest="e" * 64, amount_cents=1000, currency="USD", code="unknown_order",
        actor=actor,
    )
    page = client.get(HOME)
    section = sections(page)["board-finances"]
    assert metric_values(section)["Quarantäne / Prüffälle"] == "unbekannt (Währungen nicht addiert)"
    assert "status-inline" in page.content.decode()

    def fail(*args, **kwargs):
        raise ValidationError("Aggregationsgrenze überschritten; keine unvollständige Summe.")

    monkeypatch.setattr(balances, "receivable_metrics", fail)
    page = client.get(HOME)
    section = sections(page)["board-finances"]
    values = metric_values(section)
    assert values["Offene Forderungen"] == "unbekannt"
    assert values["Überfällige Forderungen"] == "unbekannt"
    assert section.status_tone == "warning"
    assert "unbekannt" in page.content.decode()
    assert campaign.year == timezone.localdate().year

    manager, _, manager_client = board_account(
        "bd-finance-manage", PermissionCode.PAYMENTS_MANAGE,
    )
    page = manager_client.get(HOME)
    assert "board-finances" in sections(page)
    assert reverse("payments:fee_reminders") in {
        link.url for link in sections(page)["board-finances"].links
    }
    del manager


def test_finance_board_section_empty_state_and_known_rebate_status(local_cms, monkeypatch):
    _, _, client = board_account("bd-finance-empty", PermissionCode.PAYMENTS_READ)
    page = client.get(HOME)
    assert page.status_code == HTTPStatus.OK
    section = sections(page)["board-finances"]
    assert section.empty_message == ""
    assert section.rows
    assert metric_values(section)["Offene Forderungen"] == "0,00 €"
    html = page.content.decode()
    assert "Keine Finanzdaten vorhanden" not in html
    section_html = html.split('id="board-finances"', 1)[1].split("</section>", 1)[0]
    assert "portal-empty-state" not in section_html

    original = payment_dashboard._liability_context

    def known(selected):
        data = original(selected)
        data.update({
            "liabilities": [],
            "liabilities_error": "",
            "liability_open_total": "0,00 €",
            "liability_rebate_total": "0,00 €",
        })
        return data

    monkeypatch.setattr(payment_dashboard, "_liability_context", known)
    page = client.get(HOME)
    section = sections(page)["board-finances"]
    assert section.status_tone == "neutral"
    assert section.status_label == ""


def test_fees_board_section_permissions_tariffs_reminders_and_change_requests(local_cms):
    actor, _, client = board_account("bd-fees", PermissionCode.FEES_MANAGE)
    today = timezone.localdate()
    FeeSchedule.objects.create(
        year=2090, version=1, approved_at=timezone.now(), approved_by=actor,
    )
    FeeSchedule.objects.create(year=2091, version=1)
    expected_total = FeeSchedule.objects.count()
    expected_approved = FeeSchedule.objects.filter(approved_at__isnull=False).count()
    page = client.get(HOME)
    section = sections(page)["board-fees"]
    values = metric_values(section)
    assert values["Jahrestarife gesamt"] == expected_total
    assert values["Freigegebene Tarife"] == expected_approved
    assert values["Tarifentwürfe"] == expected_total - expected_approved
    assert "Offene Zahlungserinnerungen" not in values
    assert "Offene Änderungsanträge" not in values
    assert reverse("fees:index") in {link.url for link in section.links}
    assert client.get(reverse("fees:index")).status_code == HTTPStatus.OK

    _, _, combined = board_account(
        "bd-fees-reminders", PermissionCode.FEES_MANAGE, PermissionCode.PAYMENTS_MANAGE,
    )
    FeePaymentPolicy.objects.create(
        valid_from=today, before_days=7, after_days=7, reason="Synthetische Regel",
        actor=actor,
    )
    member = Member.objects.create(member_number="BD-REM", given_names="Demo", family_name="Bemerkt")
    ledger.issue_receivable(
        member=member, source="annual-fee", reference="board-reminder", amount_cents=1000,
        description="Jahresbeitrag", due_on=today + timedelta(days=2), actor=actor,
    )
    page = combined.get(HOME)
    section = sections(page)["board-fees"]
    assert metric_values(section)["Offene Zahlungserinnerungen"] == 1
    assert reverse("payments:fee_reminders") in {link.url for link in section.links}
    assert combined.get(reverse("payments:fee_reminders")).status_code == HTTPStatus.OK

    adjuster, adjuster_member, adjust_client = board_account(
        "bd-fees-adjust", PermissionCode.FEES_ASSESSMENTS_ADJUST,
        PermissionCode.MEMBERS_READ,
    )
    campaign = ColonyReportingYear.objects.create(
        year=today.year, reference_date=today, opens_on=today, closes_on=today,
        recorded_by=adjuster,
    )
    schedule = FeeSchedule.objects.create(year=2092, version=1)
    version = MembershipTypeVersion.objects.create(
        membership_type=MembershipType.objects.get(key="ORDINARY"), valid_from=today,
    )
    assessment = AnnualAssessment.objects.create(
        member=adjuster_member, campaign=campaign, schedule=schedule,
        type_version=version, amount_cents=0, due_on=today, actor=adjuster,
    )
    AnnualChangeRequest.objects.create(
        assessment=assessment, proposed_count=1, proposed_items=[], proposed_cents=100,
        reason="Synthetischer Änderungsantrag", actor=adjuster,
    )
    page = adjust_client.get(HOME)
    section = sections(page)["board-fees"]
    assert metric_values(section)["Offene Änderungsanträge"] == 1
    # Global members.read with an empty members.manage grant is still global visibility.
    assert section.status_label == ""
    change_url = reverse("member_admin:colony_batch") + "?aenderungsantraege=1"
    assert change_url in {link.url for link in section.links}
    assert adjust_client.get(change_url).status_code == HTTPStatus.OK

    _, _, manage_adjuster = board_account(
        "bd-fees-adjust-manage", PermissionCode.FEES_ASSESSMENTS_ADJUST,
        PermissionCode.MEMBERS_MANAGE,
    )
    page = manage_adjuster.get(HOME)
    assert sections(page)["board-fees"].status_label == ""

    scoped_adjuster, scoped_member, scoped_client = board_account(
        "bd-fees-adjust-scoped", PermissionCode.FEES_ASSESSMENTS_ADJUST, device=True,
    )
    DirectPermissionGrant.objects.create(
        user=scoped_adjuster, permission=PermissionCode.MEMBERS_READ,
        scope_resource="members", scope_id=str(scoped_member.pk),
    )
    page = scoped_client.get(HOME)
    section = sections(page)["board-fees"]
    assert metric_values(section)["Offene Änderungsanträge"] == 0
    assert section.status_label == "Eingeschränkter Mitglieds-Scope für Änderungsanträge"

    DirectPermissionGrant.objects.filter(user=actor, permission=PermissionCode.FEES_MANAGE).update(
        revoked_at=timezone.now(),
    )
    assert "board-fees" not in sections(client.get(HOME))


def test_fees_board_section_tariff_empty_state_only_without_other_metrics(local_cms):
    FeeRate.objects.all().delete()
    FeeSchedule.objects.all().delete()
    _, _, fees_client = board_account("bd-fees-empty", PermissionCode.FEES_MANAGE)
    page = fees_client.get(HOME)
    section = sections(page)["board-fees"]
    assert metric_values(section)["Jahrestarife gesamt"] == 0
    assert section.empty_message == "Keine Jahrestarife vorhanden."
    assert "Keine Jahrestarife vorhanden." in page.content.decode()

    combined, _, combined_client = board_account(
        "bd-fees-empty-other", PermissionCode.FEES_MANAGE, PermissionCode.PAYMENTS_MANAGE,
    )
    today = timezone.localdate()
    FeePaymentPolicy.objects.create(
        valid_from=today, before_days=7, after_days=7, reason="Synthetische Regel",
        actor=combined,
    )
    member = Member.objects.create(member_number="BD-REM-EMPTY", given_names="Demo", family_name="Bemerkt")
    ledger.issue_receivable(
        member=member, source="annual-fee", reference="board-reminder-empty", amount_cents=1000,
        description="Jahresbeitrag", due_on=today + timedelta(days=2), actor=combined,
    )
    page = combined_client.get(HOME)
    section = sections(page)["board-fees"]
    values = metric_values(section)
    assert values["Jahrestarife gesamt"] == 0
    assert values["Offene Zahlungserinnerungen"] == 1
    assert section.empty_message == ""
    assert "Keine Jahrestarife vorhanden." not in page.content.decode()


def test_members_board_section_scoped_statistics_links_and_revocation(local_cms):
    viewer, viewer_member, client = board_account("bd-members-scoped", device=True)
    grant = DirectPermissionGrant.objects.create(
        user=viewer, permission=PermissionCode.MEMBERS_READ,
        scope_resource="members", scope_id=str(viewer_member.pk),
    )
    foreign_member = Member.objects.create(
        member_number="BD-FOREIGN", given_names="Fremd", family_name="Mitglied",
    )
    today = timezone.localdate()
    Membership.objects.create(
        member=foreign_member, membership_type=MembershipType.objects.get(key="ORDINARY"),
        valid_from=today, recorded_by=viewer,
    )
    MembershipStatusPeriod.objects.create(
        member=foreign_member, status="active", valid_from=today, recorded_by=viewer,
    )
    campaign = ColonyReportingYear.objects.create(
        year=today.year, reference_date=today, opens_on=today, closes_on=today,
        recorded_by=viewer,
    )
    for member, count in ((viewer_member, 4), (foreign_member, 9)):
        report = ColonyCount.objects.create(member=member, reporting_year=campaign)
        revision = ColonyCountRevision.objects.create(
            report=report, number=1, count=count, reference_date=today, author=viewer,
        )
        report.current_revision = revision
        report.save(update_fields=["current_revision"])
    page = client.get(HOME)
    section = sections(page)["board-members"]
    values = metric_values(section)
    assert values["Aktive Mitglieder im Umfang"] == 1
    assert values["Gemeldete Völker"] == EXPECTED_COLONIES
    assert values["Eingegangene Meldungen"] == 1
    assert values["Veränderung zum Vorjahr"] == "unbekannt"
    assert section.status_tone == "neutral"
    injected = members_dashboard.board_section(
        direct_request(viewer, client), viewer_member,
        scopes={members_dashboard.READ: None, members_dashboard.MANAGE: None},
    )
    assert metric_values(injected)["Aktive Mitglieder im Umfang"] == 1
    html = page.content.decode()
    assert "Fremd" not in html and "BD-FOREIGN" not in html
    links = {link.url for link in section.links}
    assert reverse("member_admin:index") in links
    assert reverse("member_admin:colony_index") in links
    member_list = client.get(reverse("member_admin:index"))
    assert member_list.status_code == HTTPStatus.OK
    assert b"BD-FOREIGN" not in member_list.content
    assert client.get(reverse("member_admin:colony_index")).status_code == HTTPStatus.OK

    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    page = client.get(HOME)
    assert "board-members" not in sections(page)
    assert reverse("member_admin:index").encode() not in page.content
    assert b'id="club-memberships"' in page.content

    _, _, global_client = board_account("bd-members-global", PermissionCode.MEMBERS_READ)
    page = global_client.get(HOME)
    by_title = {section.title: section for section in page.context["dashboard_sections"]}
    membership = by_title["Mitglieder des Vereins"]
    colonies = by_title["Völkerbestand des Vereins"]
    assert reverse("member_admin:index") in {link.url for link in membership.links}
    assert reverse("member_admin:colony_index") in {link.url for link in colonies.links}
    assert "board-members" not in sections(page)
    assert global_client.get(reverse("member_admin:index")).status_code == HTTPStatus.OK


def test_equipment_board_section_scope_unclear_and_no_borrower_data(local_cms):
    manager, manager_client = account(
        "bd-equip-manager", INVENTORY, RESERVATION, ISSUE, RETURN,
        EQUIPMENT_MEMBERS_READ,
    )
    request = request_for(manager, manager_client)
    make_loans(True, actor=manager)
    kind = make_type(manager, manager_client, "Board-Typ")
    available = make_asset(manager, manager_client, kind, "BD-AVAIL")
    maintenance = make_asset(manager, manager_client, kind, "BD-MAINT")
    equipment_services.set_asset_status(
        request, maintenance.pk, status="maintenance", reason="Defekt",
        condition="kaputt", expected=maintenance.revision,
    )
    _, borrower, _ = make_member("bd-equip-borrower")
    foreign_type = make_type(manager, manager_client, "Fremd-Typ")
    make_asset(manager, manager_client, foreign_type, "BD-FOREIGN")

    viewer, viewer_member, viewer_client = board_account(
        "bd-equip-viewer", PermissionCode.EQUIPMENT_INVENTORY_MANAGE,
        PermissionCode.MEMBERS_READ,
    )
    DirectPermissionGrant.objects.filter(
        user=viewer, permission=PermissionCode.EQUIPMENT_INVENTORY_MANAGE,
    ).delete()
    DirectPermissionGrant.objects.create(
        user=viewer, permission=PermissionCode.EQUIPMENT_INVENTORY_MANAGE,
        scope_resource="equipment", scope_id=str(kind.pk),
    )
    page = viewer_client.get(HOME)
    section = sections(page)["board-equipment"]
    values = metric_values(section)
    assert values["Wartung/defekt"] == 1
    assert values["Belegung nicht sichtbar"] == 1
    assert values["Verfügbar"] == 0
    html = page.content.decode()
    assert borrower.display_name not in html
    assert borrower.contact_email not in html
    assert "BD-FOREIGN" not in html
    links = {link.url for link in section.links}
    assert reverse("equipment_admin:index") in links
    assert reverse("equipment_admin:index") + "?status=unclear" in links
    for url in links:
        assert viewer_client.get(url).status_code == HTTPStatus.OK
    assert section.status_tone == "warning"
    assert section.status_label == WARNING_EQUIPMENT_LABEL

    DirectPermissionGrant.objects.create(
        user=viewer, permission=PermissionCode.EQUIPMENT_RESERVATION_MANAGE,
        scope_resource="equipment", scope_id=str(kind.pk),
    )
    DirectPermissionGrant.objects.create(
        user=viewer, permission=PermissionCode.EQUIPMENT_LOAN_ISSUE,
        scope_resource="equipment", scope_id=str(kind.pk),
    )
    DirectPermissionGrant.objects.create(
        user=viewer, permission=PermissionCode.EQUIPMENT_LOAN_RETURN,
        scope_resource="equipment", scope_id=str(kind.pk),
    )
    page = viewer_client.get(HOME)
    section = sections(page)["board-equipment"]
    values = metric_values(section)
    assert values["Verfügbar"] == 1 and values["Wartung/defekt"] == 1
    assert "Belegung nicht sichtbar" not in values
    assert section.status_tone == "neutral"
    assert section.status_label == "Eingeschränkter Berechtigungsumfang"
    assert viewer_member.display_name not in page.content.decode()

    DirectPermissionGrant.objects.filter(
        user=viewer, permission__in=(
            PermissionCode.EQUIPMENT_INVENTORY_MANAGE,
            PermissionCode.EQUIPMENT_RESERVATION_MANAGE,
            PermissionCode.EQUIPMENT_LOAN_ISSUE,
            PermissionCode.EQUIPMENT_LOAN_RETURN,
        ),
    ).update(revoked_at=timezone.now())
    assert "board-equipment" not in sections(viewer_client.get(HOME))
    del available, viewer_member


def test_equipment_board_section_crossed_scopes_warn_unclear(local_cms):
    manager, manager_client = account(
        "bd-equip-crossed-manager", INVENTORY, RESERVATION, ISSUE, RETURN,
        EQUIPMENT_MEMBERS_READ,
    )
    make_loans(True, actor=manager)
    kind = make_type(manager, manager_client, "Board-Crossed-Typ")
    asset_a = make_asset(manager, manager_client, kind, "BD-CROSS-A")
    asset_b = make_asset(manager, manager_client, kind, "BD-CROSS-B")
    _, _, crossed_client = board_account(
        "bd-equip-crossed-viewer",
        (PermissionCode.EQUIPMENT_LOAN_ISSUE, ("equipment", str(asset_a.pk))),
        (PermissionCode.EQUIPMENT_LOAN_RETURN, ("equipment", str(asset_a.pk))),
        (PermissionCode.EQUIPMENT_RESERVATION_MANAGE, ("equipment", str(asset_b.pk))),
        (PermissionCode.EQUIPMENT_INVENTORY_MANAGE, ("equipment", str(kind.pk))),
    )
    page = crossed_client.get(HOME)
    section = sections(page)["board-equipment"]
    values = metric_values(section)
    assert values["Verfügbar"] == 0
    assert values["Belegung nicht sichtbar"] == EXPECTED_CROSSED_UNCLEAR
    assert section.status_tone == "warning"
    assert section.status_label == WARNING_EQUIPMENT_LABEL
    html = page.content.decode()
    assert asset_a.inventory_number not in html and asset_b.inventory_number not in html


def test_equipment_board_section_real_loans_reservations_and_no_borrower_data(local_cms):
    manager, manager_client = account(
        "bd-equip-real-manager", INVENTORY, RESERVATION, ISSUE, RETURN,
        EQUIPMENT_MEMBERS_READ,
    )
    request = request_for(manager, manager_client)
    make_loans(True, actor=manager)
    kind = make_type(manager, manager_client, "Board-Real-Typ")
    available = make_asset(manager, manager_client, kind, "BD-REAL-AVAIL")
    reserved_asset = make_asset(manager, manager_client, kind, "BD-REAL-RES")
    loaned_asset = make_asset(manager, manager_client, kind, "BD-REAL-LOAN")
    overdue_asset = make_asset(manager, manager_client, kind, "BD-REAL-OVERDUE")
    maintenance_asset = make_asset(manager, manager_client, kind, "BD-REAL-MAINT")
    equipment_services.set_asset_status(
        request, maintenance_asset.pk, status="maintenance", reason="Defekt",
        condition="kaputt", expected=maintenance_asset.revision,
    )
    borrower_user, borrower, borrower_client = make_member("bd-equip-sentinel")
    borrower.given_names = "Geheimausleiher"
    borrower.family_name = "Sentinell"
    borrower.contact_email = "geheim-ausleiher@example.invalid"
    borrower.phone = "02251 987654"
    borrower.mobile = "0170 7654321"
    borrower.save(update_fields=["given_names", "family_name", "contact_email", "phone", "mobile"])

    reservation = make_reservation(
        borrower_user, borrower_client, reserved_asset, start_in_days=5, days=2,
    )
    equipment_services.confirm_reservation(request, reservation.pk, expected=0)
    issue(request, loaned_asset, borrower, due=timezone.now() + timedelta(days=2))
    overdue_loan = issue(request, overdue_asset, borrower, due=timezone.now() + timedelta(days=1))
    make_overdue(overdue_loan)

    viewer, viewer_member, viewer_client = board_account(
        "bd-equip-real-viewer",
        (PermissionCode.EQUIPMENT_INVENTORY_MANAGE, ("equipment", str(kind.pk))),
        (PermissionCode.EQUIPMENT_RESERVATION_MANAGE, ("equipment", str(kind.pk))),
        (PermissionCode.EQUIPMENT_LOAN_ISSUE, ("equipment", str(kind.pk))),
        (PermissionCode.EQUIPMENT_LOAN_RETURN, ("equipment", str(kind.pk))),
    )
    page = viewer_client.get(HOME)
    section = sections(page)["board-equipment"]
    values = metric_values(section)
    assert values["Verfügbar"] == 1
    assert values["Reserviert"] == 1
    assert values["Verliehen"] == 1
    assert values["Überfällig"] == 1
    assert values["Wartung/defekt"] == 1
    assert "Belegung nicht sichtbar" not in values
    assert section.status_label == "Eingeschränkter Berechtigungsumfang"
    html = page.content.decode()
    for sentinel in (
        "Geheimausleiher", "Sentinell", "geheim-ausleiher@example.invalid",
        "987654", "0170 7654321", "BD-REAL-",
        available.inventory_number, reserved_asset.inventory_number,
        loaned_asset.inventory_number, overdue_asset.inventory_number,
        maintenance_asset.inventory_number,
    ):
        assert sentinel not in html
    assert viewer_member.display_name not in html
    for url in {link.url for link in section.links}:
        assert viewer_client.get(url).status_code == HTTPStatus.OK


def test_orders_board_section_scoped_counts_no_order_data(local_cms):
    actor, _, _ = board_account("bd-orders-owner", device=False)
    now = timezone.now()
    today = timezone.localdate()
    expired = Campaign.objects.create(
        title="Geheime Expired Kampagne", visibility="members", status="open",
        price_mode="fixed", order_opens_at=now - timedelta(days=2),
        order_closes_at=now - timedelta(hours=1), payment_due_mode="fixed_date",
        payment_due_on=today + timedelta(days=10), created_by=actor,
    )
    Campaign.objects.create(
        title="Geheime Entwurf Kampagne", visibility="members", status="draft",
        price_mode="fixed", order_opens_at=now, order_closes_at=now + timedelta(days=5),
        payment_due_mode="fixed_date", payment_due_on=today + timedelta(days=10),
        created_by=actor,
    )
    foreign = Campaign.objects.create(
        title="Geheime Fremde Kampagne", visibility="members", status="open",
        price_mode="fixed", order_opens_at=now - timedelta(days=1),
        order_closes_at=now + timedelta(days=5), payment_due_mode="fixed_date",
        payment_due_on=today + timedelta(days=10), created_by=actor,
    )
    buyer = Member.objects.create(
        member_number="BD-ORDER-PII", given_names="Geheimkundin",
        family_name="Besteller", contact_email="geheim-besteller@example.invalid",
        street="Geheimweg 7",
    )
    Membership.objects.create(
        member=buyer, membership_type=MembershipType.objects.get(key="ORDINARY"),
        valid_from=today, recorded_by=actor,
    )
    MembershipStatusPeriod.objects.create(
        member=buyer, status="active", valid_from=today, recorded_by=actor,
    )
    order = Order.objects.create(
        order_number="ORD-GEHEIM-123", member=buyer, campaign=expired,
        status="reserved", source="member", created_by=actor,
    )

    manager, _, client = board_account("bd-orders-global", PermissionCode.ORDERS_MANAGE)
    page = client.get(HOME)
    section = sections(page)["board-orders"]
    values = metric_values(section)
    assert values["Kampagnen im Scope"] == EXPECTED_GLOBAL_CAMPAIGNS
    assert values["Entwürfe"] == 1
    assert values["Bestellbar"] == EXPECTED_ORDERABLE_CAMPAIGNS
    assert not order_selectors.campaign_is_orderable(expired, now)
    assert order_selectors.campaign_is_orderable(foreign, now)
    assert values["Bestellbar"] == Campaign.objects.filter(
        order_selectors.orderable_campaign_filter(now),
    ).count()
    assert values["Kampagnen mit Handlungsbedarf"] == 1
    assert values["Kampagnen mit Handlungsbedarf"] == order_selectors.pending_admin_count(
        page.wsgi_request,
    )
    html = page.content.decode()
    for sentinel in (
        "Geheime Expired Kampagne", "Geheime Entwurf Kampagne",
        "Geheime Fremde Kampagne", "Geheimkundin", "Besteller",
        "geheim-besteller@example.invalid", "Geheimweg", "ORD-GEHEIM-123",
        str(buyer.pk), str(order.pk), str(expired.pk), str(foreign.pk),
    ):
        assert sentinel not in html
    links = {link.url for link in section.links}
    assert reverse("orders_admin:index") in links
    assert reverse("orders_admin:campaign_list") + "?action=1" in links
    for url in links:
        assert client.get(url).status_code == HTTPStatus.OK

    scoped, _, scoped_client = board_account(
        "bd-orders-scoped", (PermissionCode.ORDERS_MANAGE, ("orders", str(expired.pk))),
    )
    page = scoped_client.get(HOME)
    section = sections(page)["board-orders"]
    values = metric_values(section)
    assert values["Kampagnen im Scope"] == 1
    assert values["Bestellbar"] == 0
    assert values["Kampagnen mit Handlungsbedarf"] == 1
    assert values["Kampagnen mit Handlungsbedarf"] == order_selectors.pending_admin_count(
        page.wsgi_request,
    )
    assert section.status_label == "Eingeschränkter Berechtigungsumfang"
    injected = order_dashboard.board_section(
        direct_request(scoped, scoped_client), scopes=None,
    )
    assert metric_values(injected)["Kampagnen im Scope"] == 1
    for sentinel in ("Geheimkundin", "ORD-GEHEIM-123", "Geheime Fremde Kampagne"):
        assert sentinel not in page.content.decode()
    filtered = scoped_client.get(reverse("orders_admin:campaign_list") + "?action=1")
    assert filtered.status_code == HTTPStatus.OK
    assert [row.pk for row in filtered.context["page"]] == [expired.pk]
    DirectPermissionGrant.objects.filter(
        user=scoped, permission=PermissionCode.ORDERS_MANAGE,
    ).update(revoked_at=timezone.now())
    assert "board-orders" not in sections(scoped_client.get(HOME))
    del manager


def test_events_board_section_audience_scope_upcoming_published_counts(local_cms):
    now = timezone.now()
    public = Event.objects.create(
        title="Geheimer oeffentlicher Termin", starts_at=now + timedelta(days=2),
        ends_at=now + timedelta(days=2, hours=1), audience="public",
        published=True, capacity=5,
    )
    member = Event.objects.create(
        title="Geheimer Mitgleidstermin", starts_at=now + timedelta(days=3),
        ends_at=now + timedelta(days=3, hours=1), audience="member",
        published=True, capacity=5,
    )
    board = Event.objects.create(
        title="Geheimer Vorstandstermin", starts_at=now + timedelta(days=4),
        ends_at=now + timedelta(days=4, hours=1), audience="board",
        published=True, capacity=5,
    )
    Event.objects.create(
        title="Geheimer Draft", starts_at=now + timedelta(days=5),
        ends_at=now + timedelta(days=5, hours=1), audience="public",
        published=False, capacity=5,
    )
    Event.objects.create(
        title="Geheimer Vergangen", starts_at=now - timedelta(days=2),
        ends_at=now - timedelta(days=2) + timedelta(hours=1), audience="public",
        published=True, capacity=5,
    )
    Event.objects.create(
        title="Geheimer Abgesagt", starts_at=now + timedelta(days=6),
        ends_at=now + timedelta(days=6, hours=1), audience="public",
        published=True, cancelled=True, capacity=5,
    )

    _, _, board_client = board_account("bd-events-board", PermissionCode.EVENTS_READ_BOARD)
    page = board_client.get(HOME)
    section = sections(page)["board-events"]
    values = metric_values(section)
    assert values["Kommende veröffentlichte Termine"] == EXPECTED_UPCOMING_EVENTS
    assert event_selectors.upcoming_published_events(page.wsgi_request).count() == (
        EXPECTED_UPCOMING_EVENTS
    )
    assert values["Frühester Termin"] == timezone.localtime(public.starts_at).strftime("%d.%m.%Y %H:%M")
    html = page.content.decode()
    for event in (public, member, board):
        assert event.title not in html
        assert str(event.pk) not in html
    links = {link.url for link in section.links}
    assert reverse("events:calendar") in links
    assert board_client.get(reverse("events:calendar")).status_code == HTTPStatus.OK

    scoped, _, scoped_client = board_account(
        "bd-events-scoped", (PermissionCode.EVENTS_READ_BOARD, ("events", str(board.pk))),
    )
    page = scoped_client.get(HOME)
    section = sections(page)["board-events"]
    assert metric_values(section)["Kommende veröffentlichte Termine"] == EXPECTED_SCOPED_EVENTS
    assert event_selectors.upcoming_published_events(page.wsgi_request).count() == (
        EXPECTED_SCOPED_EVENTS
    )
    html = page.content.decode()
    assert str(member.pk) not in html and str(board.pk) not in html
    DirectPermissionGrant.objects.filter(
        user=scoped, permission=PermissionCode.EVENTS_READ_BOARD,
    ).update(revoked_at=timezone.now())
    assert "board-events" not in sections(scoped_client.get(HOME))
    del member


def test_events_board_section_read_member_without_mfa_and_privileged_mfa(local_cms):
    now = timezone.now()
    member_event = Event.objects.create(
        title="Mitgliedstermin ohne MFA", starts_at=now + timedelta(days=2),
        ends_at=now + timedelta(days=2, hours=1), audience="member",
        published=True, capacity=5,
    )
    board_event = Event.objects.create(
        title="Vorstandstermin ohne MFA", starts_at=now + timedelta(days=3),
        ends_at=now + timedelta(days=3, hours=1), audience="board",
        published=True, capacity=5,
    )
    user, _, client = board_account(
        "bd-events-member-no-mfa", PermissionCode.EVENTS_READ_MEMBER, device=False,
    )
    page = client.get(HOME)
    assert page.status_code == HTTPStatus.OK
    section = sections(page)["board-events"]
    assert metric_values(section)["Kommende veröffentlichte Termine"] == 1
    calendar = client.get(reverse("events:calendar"))
    assert calendar.status_code == HTTPStatus.OK
    assert member_event.title.encode() in calendar.content
    assert board_event.title.encode() not in calendar.content
    request = direct_request(user, client)
    assert event_dashboard.board_section(request) is not None

    privileged_user, _, privileged_client = board_account(
        "bd-events-board-no-mfa", PermissionCode.EVENTS_READ_BOARD, device=False,
    )
    assert event_dashboard.board_section(
        direct_request(privileged_user, privileged_client),
    ) is None
    response = privileged_client.get(HOME)
    assert response.status_code == HTTPStatus.FOUND and "mfa" in response.url

    verified_user, _, verified_client = board_account(
        "bd-events-board-revoked-mfa", PermissionCode.EVENTS_READ_BOARD,
        verified=False,
    )
    assert event_dashboard.board_section(
        direct_request(verified_user, verified_client),
    ) is None
    assert verified_client.get(HOME).status_code == HTTPStatus.FOUND


def test_board_section_template_structure_and_accessible_markup(local_cms):
    actor, _, client = board_account(
        "bd-template",
        PermissionCode.MEMBERS_READ, PermissionCode.PAYMENTS_READ,
        PermissionCode.FEES_MANAGE, PermissionCode.EQUIPMENT_INVENTORY_MANAGE,
        PermissionCode.ORDERS_MANAGE, PermissionCode.EVENTS_READ_BOARD,
    )
    seed_members(actor, 5)
    page = client.get(HOME)
    assert page.status_code == HTTPStatus.OK
    html = page.content.decode()
    assert len(ids(html)) == len(set(ids(html)))
    for key in ("board-finances", "board-fees", "board-equipment", "board-orders", "board-events"):
        assert f'id="{key}"' in html
        assert f'id="{key}-heading"' in html
        assert html.count(f'id="{key}-heading"') == 1
    assert 'class="card portal-table-card' in html
    assert 'class="portal-metrics"' in html
    assert 'class="portal-table-wrap" tabindex="0" role="region" aria-label="' in html
    assert '<th scope="col"' in html and '<th scope="row"' in html
    assert 'href="/verwaltung/' in html
    assert "onclick=" not in html
    for section in sections(page).values():
        assert section.as_of == timezone.localdate()


def test_scoped_member_board_query_growth_and_budget(local_cms):
    viewer, viewer_member, client = board_account("bd-scoped-growth", device=True)
    grant_member_scope(viewer, [viewer_member])
    add_visible_members(viewer, "SCOPE-VIS-A", 0, 5)
    page = client.get(HOME)
    assert "board-members" in sections(page)
    small_visible = metric_values(
        sections(page)["board-members"],
    )["Aktive Mitglieder im Umfang"]
    assert small_visible == EXPECTED_INITIAL_VISIBLE_MEMBERS
    with CaptureQueriesContext(connection) as small:
        client.get(HOME)
    add_visible_members(viewer, "SCOPE-VIS-B", 0, 100)
    with CaptureQueriesContext(connection) as large:
        large_page = client.get(HOME)
    assert large_page.status_code == HTTPStatus.OK
    large_visible = metric_values(
        sections(large_page)["board-members"],
    )["Aktive Mitglieder im Umfang"]
    assert large_visible == small_visible + 100
    assert len(large) == len(small), (len(small), len(large))
    assert len(large) <= SCOPED_MEMBER_QUERY_BUDGET, len(large)


def test_board_dashboard_query_growth_is_constant(local_cms):
    actor, actor_member, client = board_account(
        "bd-query",
        PermissionCode.PAYMENTS_READ, PermissionCode.FEES_MANAGE,
        PermissionCode.EQUIPMENT_INVENTORY_MANAGE, PermissionCode.ORDERS_MANAGE,
        PermissionCode.EVENTS_READ_BOARD,
    )
    grant_member_scope(actor, [actor_member])
    add_visible_members(actor, "BOARD-VIS-A", 0, 5)
    seed_finance_data(actor)
    page = client.get(HOME)
    assert "board-members" in sections(page)
    small_visible = metric_values(
        sections(page)["board-members"],
    )["Aktive Mitglieder im Umfang"]
    assert small_visible == EXPECTED_INITIAL_VISIBLE_MEMBERS
    with CaptureQueriesContext(connection) as small:
        client.get(HOME)
    add_visible_members(actor, "BOARD-VIS-B", 0, 100)
    with CaptureQueriesContext(connection) as large:
        large_page = client.get(HOME)
    assert large_page.status_code == HTTPStatus.OK
    large_visible = metric_values(
        sections(large_page)["board-members"],
    )["Aktive Mitglieder im Umfang"]
    assert large_visible == small_visible + 100
    assert len(large) == len(small), (len(small), len(large))
    assert len(large) <= BOARD_QUERY_CEILING, len(large)
