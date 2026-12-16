from datetime import date

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from fees.models import AssociationFeeGroup, FeeAudit, FeeRecipient, FeeSchedule
from members.models import MembershipType
from payments.models import Receivable
from website import portal

from .helpers import account
from .test_fee_approval import complete_schedule

pytestmark = pytest.mark.django_db

MANAGE = PermissionCode.FEES_MANAGE
APPROVE = PermissionCode.FEES_APPROVE
GENERATE = PermissionCode.FEES_ASSESSMENTS_GENERATE


def seeded():
    return FeeSchedule.objects.get(year=2027, version=1)


def url(action, schedule=None, *args):
    return reverse("fees:" + action, args=([schedule.pk] if schedule is not None else []) + list(args))


def test_portal_fees_permissions_match_menu_and_fail_closed(local_cms):
    manager, client = account("fee-ui-manager", MANAGE)
    _, approver = account("fee-ui-approver", APPROVE)
    _, generator = account("fee-ui-generator", GENERATE)
    _, scoped = account("fee-ui-scoped", MANAGE, scope=("fees", "1"))
    _, no_mfa = account("fee-ui-no-mfa", MANAGE, verified=False)
    _, outsider = account("fee-ui-outsider")
    schedule = seeded()
    for denied in (Client(), generator, scoped, no_mfa, outsider):
        assert denied.get(url("index")).status_code == 403
        assert denied.get(url("detail", schedule)).status_code == 403
        assert denied.post(url("approve", schedule), {}).status_code == 403
    for allowed in (client, approver):
        response = allowed.get(url("detail", schedule))
        assert response.status_code == 200
        assert portal.navigation_permissions(response.wsgi_request)["fees"]
        assert portal.NAVIGATION["fees"].allowed(response.wsgi_request)
        assert response.context["error_count"] > 0
    assert approver.get(url("edit", schedule)).status_code == 403
    assert approver.post(url("create"), {"year": 2028, "reason": "Verboten"}).status_code == 403
    assert client.post(url("approve", schedule), {}).status_code == 403
    response = scoped.get(reverse("accounts:home"))
    assert response.status_code == 200
    assert not portal.navigation_permissions(response.wsgi_request)["fees"]
    DirectPermissionGrant.objects.filter(user=manager, permission=MANAGE).update(revoked_at=timezone.now())
    assert client.get(url("index")).status_code == 403
    assert not portal.navigation_permissions(client.get(reverse("accounts:home")).wsgi_request)["fees"]


def test_catalog_edit_and_copy_preserve_audit_and_draft(local_cms):
    actor, client = account("fee-ui-catalog", MANAGE)
    create = reverse("fees:catalog_create", args=["recipient"])
    data = {"name": "Demo-Empfänger", "is_active": "on", "expected": 0, "reason": "Neu"}
    assert client.post(create, data).status_code == 302
    recipient = FeeRecipient.objects.get(name=data["name"])
    edit = reverse("fees:catalog_edit", args=["recipient", recipient.pk])
    data.update(name="Demo-Empfänger korrigiert", expected=recipient.generation, reason="Korrektur")
    assert client.post(edit, data).status_code == 302
    event = FeeAudit.objects.get(target_kind="recipient", target_id=recipient.pk, action="update")
    assert event.actor == actor
    assert event.before["name"] == "Demo-Empfänger"
    assert event.after["name"] == data["name"]
    assert client.post(edit, data).status_code == 400
    assert client.get(edit).status_code == 200
    original = seeded()
    assert client.post(url("copy", original), {"year": 2028, "reason": "Vorjahr"}).status_code == 302
    copied = FeeSchedule.objects.get(year=2028, version=1)
    assert copied.rates.count() == original.rates.count()
    assert copied.approved_at is copied.reporting_date is copied.due_date is copied.late_report_deadline is None
    assert not copied.decision


def test_rate_and_schedule_forms_use_exact_cents_and_generation(local_cms):
    _, client = account("fee-ui-rate", MANAGE)
    schedule = seeded()
    rate = schedule.rates.get(item__key="LOCAL_CLUB", membership_type__key="ORDINARY")
    path = url("rate_edit", schedule, rate.pk)
    data = {
        "item": rate.item_id, "membership_type": rate.membership_type_id, "association_group": "",
        "annual_euro": "12.34", "per_colony_euro": "", "enabled": "on", "source_note": "Test",
        "expected": schedule.generation, "reason": "Tarifänderung",
    }
    assert client.get(path).status_code == 200
    assert client.post(path, data).status_code == 302
    rate.refresh_from_db()
    assert rate.annual_cents == 1234 and rate.per_colony_cents is None
    assert client.post(path, data | {"annual_euro": "0.00"}).status_code == 400
    rate.refresh_from_db()
    assert rate.annual_cents == 1234
    schedule.refresh_from_db()
    assert client.post(path, data | {"annual_euro": "", "expected": schedule.generation}).status_code == 302
    rate.refresh_from_db()
    assert rate.annual_cents is None
    schedule.refresh_from_db()
    assert client.post(path, data | {"annual_euro": "0.00", "expected": schedule.generation}).status_code == 302
    rate.refresh_from_db()
    assert rate.annual_cents == 0
    schedule.refresh_from_db()
    metadata = {
        "expected": schedule.generation, "reason": "Rahmendaten", "reporting_date": "2027-01-01",
        "due_date": "2027-02-01", "late_report_deadline": "2027-03-01",
        "source_note": "Synthetische Quelle", "decision": "Synthetischer Beschluss",
    }
    assert client.post(url("edit", schedule), metadata).status_code == 302
    schedule.refresh_from_db()
    assert schedule.reporting_date == date(2027, 1, 1)
    assert schedule.decision == metadata["decision"]
    assert client.post(url("edit", schedule), metadata).status_code == 400
    other = FeeSchedule.objects.create(year=2028, version=1)
    assert client.get(url("rate_edit", other, rate.pk)).status_code == 404


def test_preview_is_pure_and_unknowns_are_not_zero(local_cms):
    _, client = account("fee-ui-preview", APPROVE)
    schedule = seeded()
    path = url("preview", schedule)
    data = {
        "membership_type": MembershipType.objects.get(key="ORDINARY").pk,
        "association_group": AssociationFeeGroup.objects.get(key="FULL").pk,
        "colony_count": 10, "assumption": "no",
    }
    assert client.get(path).status_code == 200
    response = client.post(path, data)
    assert response.status_code == 200
    assert response.context["result"]["total"] == "62,88 €"
    assert "Simulationsannahme" in response.context["result"]["evidence"]
    honorary = client.post(path, data | {
        "membership_type": MembershipType.objects.get(key="HONORARY").pk, "assumption": "yes",
    })
    assert honorary.context["result"]["total"] == "50,88 €"
    for change in (
        {"colony_count": ""}, {"assumption": ""},
        {"association_group": AssociationFeeGroup.objects.get(key="SUPPORTER").pk},
    ):
        rejected = client.post(path, data | change)
        assert rejected.status_code == 400
        assert rejected.context["result"] is None
    assert not Receivable.objects.exists()
    assert not FeeAudit.objects.exists()
    schedule.refresh_from_db()
    assert schedule.approved_at is None


def test_http_approval_requires_confirmation_and_csrf(local_cms):
    actor, client = account("fee-ui-approve", MANAGE, APPROVE)
    schedule = complete_schedule(actor)
    path = url("approve", schedule)
    data = {"expected": schedule.generation, "reason": "Synthetischer Beschluss", "confirm": "on"}
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = client.cookies
    assert strict.post(path, data).status_code == 403
    assert client.get(path).status_code == 405
    assert client.post(path, data | {"confirm": ""}).status_code == 400
    assert client.post(path, data).status_code == 302
    schedule.refresh_from_db()
    assert schedule.approved_by == actor
    audit = FeeAudit.objects.get(action="approve", target_id=schedule.pk)
    assert audit.before["decision"] == audit.after["decision"]
    assert audit.before["approved_at"] is None
    assert not Receivable.objects.exists()
    assert client.get(url("edit", schedule)).status_code == 403
    assert client.get(url("rate_create", schedule)).status_code == 403
    assert client.get(url("detail", schedule)).status_code == 200


def measured_get(client, path):
    with CaptureQueriesContext(connection) as captured:
        response = client.get(path)
    assert response.status_code == 200
    return response, len(captured)


def test_fee_lists_and_audit_have_bounded_query_growth(local_cms):
    actor, client = account("fee-ui-budget", MANAGE, APPROVE)
    schedule = seeded()
    _, before = measured_get(client, url("index"))
    FeeSchedule.objects.bulk_create([FeeSchedule(year=year, version=1) for year in range(2030, 2080)])
    response, after = measured_get(client, url("index"))
    assert len(response.context["page"]) == 25
    assert after <= before + 1 and after <= 90, (before, after)

    def event():
        return FeeAudit(target_kind="schedule", target_id=schedule.pk, action="update",
                        before={"decision": "Alt"}, after={"decision": "Neu"}, reason="Test", actor=actor)

    FeeAudit.objects.bulk_create([event()])
    _, before = measured_get(client, url("detail", schedule))
    FeeAudit.objects.bulk_create([event() for _ in range(50)])
    response, after = measured_get(client, url("detail", schedule))
    assert len(response.context["audit"]) == 25
    assert len(response.context["rows"]) == 25
    assert after <= before + 1 and after <= 120, (before, after)
