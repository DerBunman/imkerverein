from datetime import date
from http import HTTPStatus

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from fees.models import AssociationFeeGroup, FeeAudit, FeeItem, FeeRecipient, FeeSchedule
from members.models import MembershipType, MembershipTypeVersion
from payments.models import Receivable
from website import portal

from .helpers import account
from .test_fee_approval import complete_schedule

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

MANAGE = PermissionCode.FEES_MANAGE
APPROVE = PermissionCode.FEES_APPROVE
GENERATE = PermissionCode.FEES_ASSESSMENTS_GENERATE
IVR_ANNUAL_CENTS = 2750
SEED_REBATE_CENTS = 210
UPDATED_REBATE_CENTS = 250
NEW_IVR_ANNUAL_CENTS = 1000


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
    assert approver.post(url("detail", schedule), {}).status_code == 403
    assert client.get(reverse("fees:catalog", args=["group"])).status_code == 404
    assert client.get(reverse("fees:catalog_create", args=["group"])).status_code == 404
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
    assert copied.rates.count() == original.rates.filter(scope="type").count()
    assert not copied.rates.filter(scope="group").exists()
    assert copied.approved_at is copied.reporting_date is copied.due_date is copied.late_report_deadline is None
    assert not copied.decision


def test_schedule_actions_distinguish_edit_copy_and_new_version(local_cms):
    actor, client = account("fee-ui-actions", MANAGE)
    _, approver = account("fee-ui-actions-approver", APPROVE)
    schedule = seeded()
    detail_link = url("detail", schedule)
    edit_action = f'href="{detail_link}">Ansehen / Bearbeiten</a>'
    read_action = f'href="{detail_link}">Ansehen</a>'
    version_link = url("new_version", schedule)
    copy_link = url("copy", schedule)
    html = client.get(url("index")).content.decode()
    assert edit_action in html and read_action not in html and copy_link in html
    assert version_link not in html
    assert read_action in approver.get(url("index")).content.decode()
    assert 'id="fee-matrix"' in client.get(url("detail", schedule)).content.decode()
    assert client.get(version_link).status_code == 403
    assert client.post(version_link, {"reason": "Verboten"}).status_code == 403
    assert client.post(copy_link, {"year": schedule.year, "reason": "Falsches Jahr"}).status_code == 400
    assert FeeSchedule.objects.filter(year=schedule.year).count() == 1
    schedule.approved_at = timezone.now()
    schedule.approved_by = actor
    schedule.save(update_fields=["approved_at", "approved_by"])
    html = client.get(url("index")).content.decode()
    assert read_action in html and edit_action not in html and version_link in html and copy_link in html
    html = approver.get(url("index")).content.decode()
    assert read_action in html and edit_action not in html and version_link not in html and copy_link not in html
    assert approver.get(version_link).status_code == 403
    assert approver.post(version_link, {"reason": "Verboten"}).status_code == 403
    assert client.get(version_link).status_code == 200
    assert client.post(version_link, {"reason": ""}).status_code == 400
    response = client.post(version_link, {"reason": "Korrektur", "year": 2031})
    draft = FeeSchedule.objects.get(year=schedule.year, version=schedule.version + 1)
    assert response.status_code == 302 and response.url == url("detail", draft)
    assert draft.approved_at is None and draft.reporting_date is None
    assert draft.rates.count() == schedule.rates.filter(scope="type").count()
    assert not FeeSchedule.objects.filter(year=2031).exists()
    schedule.refresh_from_db()
    assert schedule.approved_at is not None
    event = FeeAudit.objects.get(target_kind="schedule", target_id=draft.pk, action="create")
    assert event.actor == actor and event.after["copy_from"] == schedule.pk
    assert event.reason == "Korrektur"
    legacy = FeeSchedule.objects.create(
        year=2025, version=1, matrix_mode=False, approved_at=timezone.now(), approved_by=actor,
    )
    legacy_link = url("new_version", legacy)
    assert legacy_link not in client.get(url("index")).content.decode()
    legacy_html = client.get(url("detail", legacy)).content.decode()
    assert f'class="button secondary icon-label" href="{url("copy", legacy)}"' in legacy_html
    assert client.post(legacy_link, {"reason": "Alttarif"}).status_code == 403


def matrix_payload(response):
    form = response.context["matrix_form"]
    data = {"reason": "Tarifänderung"}
    for name in form.fields:
        if name == "reason":
            continue
        value = form[name].value()
        if name.endswith("_enabled"):
            if value:
                data[name] = "on"
        else:
            data[name] = "" if value is None else str(value)
    return data


def test_matrix_uses_exact_cents_generation_and_dynamic_types(local_cms):
    actor, client = account("fee-ui-rate", MANAGE)
    schedule = seeded()
    kind = MembershipType.objects.create(key="CUSTOM", name="Weiterer Typ")
    path = url("detail", schedule)
    response = client.get(path)
    assert response.status_code == 200
    assert kind.pk in {column.pk for column in response.context["matrix"]["types"]}
    rate = schedule.rates.get(item__key="LOCAL_CLUB", membership_type__key="ORDINARY")
    field = f"cell_{rate.item_id}_{rate.membership_type_id}_annual"
    data = matrix_payload(response) | {field: "12,34"}
    assert client.post(path, data).status_code == 302
    rate.refresh_from_db()
    assert rate.annual_cents == 1234
    event = FeeAudit.objects.get(target_kind="rate", target_id=rate.pk)
    assert event.actor == actor
    assert event.before["annual_cents"] == 1200 and event.after["annual_cents"] == 1234
    assert client.post(path, data).status_code == 400
    assert client.post(path, matrix_payload(client.get(path)) | {field: ""}).status_code == 302
    rate.refresh_from_db()
    assert rate.annual_cents is None
    assert client.post(path, matrix_payload(client.get(path)) | {field: "0.00"}).status_code == 302
    rate.refresh_from_db()
    assert rate.annual_cents == 0
    missing = matrix_payload(client.get(path))
    missing.pop(field)
    assert client.post(path, missing).status_code == 400
    stale = matrix_payload(client.get(path))
    MembershipType.objects.filter(pk=kind.pk).update(name="Umbenannt")
    assert client.post(path, stale).status_code == 400
    assert client.get(url("rate_edit", schedule, rate.pk)).status_code == 302
    assert client.post(url("rate_edit", schedule, rate.pk), {}).status_code == 403
    other = FeeSchedule.objects.create(year=2028, version=1)
    assert client.get(url("rate_edit", other, rate.pk)).status_code == 404


def test_matrix_saves_optional_and_both_amounts_atomically(local_cms):
    _, client = account("fee-ui-optional", MANAGE)
    schedule = seeded()
    kind = MembershipType.objects.get(key="ORDINARY")
    recipient = FeeRecipient.objects.first()
    item = FeeItem.objects.create(key="MIXED", name="Demo-Zusatz", recipient=recipient,
                                  basis="both", scope="type", required=False)
    path = url("detail", schedule)
    data = matrix_payload(client.get(path))
    prefix = f"cell_{item.pk}_{kind.pk}"
    fields = {prefix + "_enabled": "on", prefix + "_annual": "2,50", prefix + "_per_colony": "0,25"}
    assert client.post(path, data | fields | {prefix + "_per_colony": "-1"}).status_code == 400
    assert not schedule.rates.filter(item=item).exists()
    assert client.post(path, data | fields).status_code == 302
    rate = schedule.rates.get(item=item, membership_type=kind)
    assert rate.enabled and rate.annual_cents == 250 and rate.per_colony_cents == 25
    assert FeeAudit.objects.filter(target_kind="rate", target_id=rate.pk, action="create").exists()
    data = matrix_payload(client.get(path))
    data.pop(prefix + "_enabled")
    assert client.post(path, data).status_code == 302
    rate.refresh_from_db()
    assert not rate.enabled and rate.annual_cents == 250


def test_matrix_edits_ivr_rebate_with_validation_unknown_and_audit(local_cms):
    _, client = account("fee-ui-rebate", MANAGE)
    schedule = seeded()
    ordinary = MembershipType.objects.get(key="ORDINARY")
    ivr_rate = schedule.rates.get(item__key="IVR", membership_type=ordinary, scope="type")
    assert ivr_rate.annual_cents == IVR_ANNUAL_CENTS
    assert ivr_rate.includes_district_rebate_cents is None
    path = url("detail", schedule)
    response = client.get(path)
    assert response.status_code == HTTPStatus.OK
    assert "Rückvergütung enthalten" in response.content.decode()
    prefix = f"cell_{ivr_rate.item_id}_{ordinary.pk}"
    data = matrix_payload(response)
    assert data[prefix + "_rebate"] == ""
    assert client.post(path, data | {prefix + "_rebate": "99,00"}).status_code == HTTPStatus.BAD_REQUEST
    ivr_rate.refresh_from_db()
    assert ivr_rate.includes_district_rebate_cents is None
    assert client.post(path, data | {prefix + "_rebate": "2,10"}).status_code == HTTPStatus.FOUND
    ivr_rate.refresh_from_db()
    assert ivr_rate.includes_district_rebate_cents == SEED_REBATE_CENTS
    data = matrix_payload(client.get(path))
    assert data[prefix + "_rebate"] == "2,10"
    assert client.post(path, data | {prefix + "_rebate": "2,50"}).status_code == HTTPStatus.FOUND
    ivr_rate.refresh_from_db()
    assert ivr_rate.includes_district_rebate_cents == UPDATED_REBATE_CENTS
    audit = FeeAudit.objects.filter(
        target_kind="rate", target_id=ivr_rate.pk, action="update",
    ).order_by("-pk").first()
    assert audit.before["includes_district_rebate_cents"] == SEED_REBATE_CENTS
    assert audit.after["includes_district_rebate_cents"] == UPDATED_REBATE_CENTS
    data = matrix_payload(client.get(path)) | {prefix + "_rebate": ""}
    assert client.post(path, data).status_code == HTTPStatus.FOUND
    ivr_rate.refresh_from_db()
    assert ivr_rate.includes_district_rebate_cents is None
    # A new IVR cell left blank stays unknown (None) and rejects a rebate above the amount.
    custom = MembershipType.objects.create(key="REBATE_CUSTOM", name="Rückvergütungstest")
    response = client.get(path)
    new_prefix = f"cell_{ivr_rate.item_id}_{custom.pk}"
    new_data = matrix_payload(response) | {
        new_prefix + "_annual": "10,00", new_prefix + "_rebate": "",
    }
    assert client.post(
        path, new_data | {new_prefix + "_rebate": "20,00"},
    ).status_code == HTTPStatus.BAD_REQUEST
    assert client.post(path, new_data).status_code == HTTPStatus.FOUND
    created = schedule.rates.get(item__key="IVR", membership_type=custom)
    assert created.annual_cents == NEW_IVR_ANNUAL_CENTS
    assert created.includes_district_rebate_cents is None


def test_schedule_metadata_generation_guard(local_cms):
    _, client = account("fee-ui-metadata", MANAGE)
    schedule = seeded()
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


def test_preview_is_pure_and_unknowns_are_not_zero(local_cms):
    _, client = account("fee-ui-preview", APPROVE)
    schedule = seeded()
    path = url("preview", schedule)
    data = {
        "membership_type": MembershipType.objects.get(key="ORDINARY").pk,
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
    assert honorary.status_code == 200 and honorary.context["result"]["total"] == "50,88 €"
    without = client.post(path, data | {
        "membership_type": MembershipType.objects.get(key="HONORARY_NO_BEES").pk,
        "assumption": "yes", "colony_count": "",
    })
    assert without.status_code == 200 and without.context["result"]["total"] == "0,00 €"
    passive = client.post(path, data | {
        "membership_type": MembershipType.objects.get(key="PASSIVE").pk, "colony_count": 0,
    })
    assert passive.status_code == 200 and passive.context["result"]["total"] == "37,50 €"
    assert client.post(path, data | {"membership_type": MembershipType.objects.get(key="PASSIVE").pk,
                                     "colony_count": ""}).context["result"]["total"] == "37,50 €"
    assert "association_group" not in response.context["form"].fields
    injected = client.post(path, data | {"association_group": AssociationFeeGroup.objects.get(key="SUPPORTER").pk})
    assert injected.context["result"]["total"] == "62,88 €"
    for change in (
        {"colony_count": ""}, {"assumption": ""},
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
    assert client.post(url("detail", schedule), {}).status_code == 403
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
    assert len(response.context["matrix"]["rows"]) == FeeItem.objects.filter(is_active=True).count()
    assert after <= before + 1 and after <= 120, (before, after)


def test_catalog_separates_six_mandatory_and_seven_optional_items(local_cms):
    _, client = account("fee-six-items", MANAGE)
    path = reverse("fees:catalog", args=["item"])
    response = client.get(path)
    assert response.status_code == 200
    assert len(response.context["page"]) == 13
    archived = client.get(path, {"inactive": "1"})
    assert len(archived.context["page"]) > 13
    detail = client.get(url("detail", seeded()))
    assert len(detail.context["matrix"]["rows"]) == 13
    assert sum(row["required"] for row in detail.context["matrix"]["rows"]) == 6


def test_preview_offers_optional_insurance_without_automatic_charges(local_cms):
    _, client = account("fee-insurance-preview", APPROVE)
    schedule = seeded()
    path = url("preview", schedule)
    first, second = [FeeItem.objects.get(key=key) for key in ("IGV_EXTRA_200", "IGV_EXTRA_450")]
    supplement = FeeItem.objects.get(key="VOLUNTARY_SUPPLEMENT_2000")
    data = {"membership_type": MembershipType.objects.get(key="ORDINARY").pk,
            "colony_count": 10, "assumption": "no"}
    assert client.post(path, data).context["result"]["total"] == "62,88 €"
    assert client.post(path, data | {"options": [second.pk, supplement.pk]}).context["result"]["total"] == "87,38 €"
    assert client.post(path, data | {"options": [first.pk, second.pk]}).status_code == 400
    assert client.post(path, data | {"membership_type": MembershipType.objects.get(key="PASSIVE").pk,
                                     "colony_count": 0, "options": [first.pk]}).status_code == 400
    assert not Receivable.objects.exists()


def test_approval_exemption_errors_identify_type_date_and_authorized_links(local_cms):
    actor, client = account("fee-ui-rule-links", MANAGE, APPROVE, PermissionCode.MEMBERSHIP_TYPES_MANAGE)
    schedule = complete_schedule(actor)
    missing = MembershipType.objects.get(key="HONORARY_NO_BEES")
    unset = MembershipType.objects.get(key="ORDINARY")
    MembershipTypeVersion.objects.filter(membership_type=missing).update(approved_at=None, approved_by=None)
    MembershipTypeVersion.objects.filter(membership_type=unset, approved_at__isnull=False).update(local_fee_exempt=None)
    path = url("detail", schedule)
    missing_url = reverse("members:type_detail", args=[missing.key])
    unset_url = reverse("members:type_detail", args=[unset.key])
    response = client.get(path)
    assert response.status_code == 200
    assert response.context["error_count"] == 2
    details = {entry["url"]: entry["message"] for entry in response.context["error_details"]}
    assert missing.name in details[missing_url] and "Keine gespeicherte" in details[missing_url]
    assert unset.name in details[unset_url] and "legt die Ortsvereinsbefreiung nicht fest" in details[unset_url]
    assert all("01.01.2027" in message for message in details.values())
    assert f'href="{missing_url}"' in response.content.decode()
    assert f'href="{unset_url}"' in response.content.decode()
    data = {"expected": schedule.generation, "reason": "Test", "confirm": "on"}
    assert client.post(url("approve", schedule), data).status_code == 400
    schedule.refresh_from_db()
    assert schedule.approved_at is None

    limited, limited_client = account("fee-ui-rule-limited", MANAGE)
    response = limited_client.get(path)
    assert response.context["error_count"] == 2
    assert all(not entry["url"] and entry["needs_type_permission"] for entry in response.context["error_details"])
    DirectPermissionGrant.objects.create(
        user=limited, permission=PermissionCode.MEMBERSHIP_TYPES_APPROVE,
        scope_resource="membership_types", scope_id=missing.key,
    )
    response = limited_client.get(path)
    assert all(not entry["url"] and entry["needs_type_permission"] for entry in response.context["error_details"])
    assert limited_client.get(missing_url).status_code == 403
    DirectPermissionGrant.objects.create(
        user=limited, permission=PermissionCode.MEMBERSHIP_TYPES_MANAGE,
        scope_resource="membership_types", scope_id=missing.key,
    )
    response = limited_client.get(path)
    assert {entry["url"] for entry in response.context["error_details"]} == {"", missing_url}
    assert limited_client.get(unset_url).status_code == 403


def test_live_preview_matches_normal_post_and_explains_colony_rates(local_cms):
    _, client = account("fee-ui-live-preview", APPROVE)
    schedule = seeded()
    path = url("preview", schedule)
    data = {"membership_type": MembershipType.objects.get(key="ORDINARY").pk,
            "colony_count": 14, "assumption": "no"}
    normal = client.post(path, data)
    live = client.post(path, data, headers={"X-Fee-Preview": "1"})
    assert normal.status_code == live.status_code == 200
    assert live.headers["X-Fee-Preview"] == "1"
    assert "no-store" in live.headers["Cache-Control"]
    assert live.context["result"] == normal.context["result"]
    assert live.context["result"]["total"] == "69,92 €"
    html = live.content.decode()
    assert "14 × 1,50 € = " in html and "21,00 €" in html
    assert "14 × 0,26 € = " in html and "3,64 €" in html
    assert "<html" not in html and "data-fee-preview-form" not in html
    invalid = client.post(path, data | {"colony_count": ""}, headers={"X-Fee-Preview": "1"})
    assert invalid.status_code == 400
    assert invalid.headers["X-Fee-Preview"] == "1"
    assert invalid.context["result"] is None
    assert "Völkermeldung fehlt" in invalid.content.decode()
    assert "69,92 €" not in invalid.content.decode()
    zero = client.post(path, data | {"colony_count": 0}, headers={"X-Fee-Preview": "1"})
    assert zero.status_code == 200
    assert "0 × 1,50 € = " in zero.content.decode()
    assert not FeeAudit.objects.exists() and not Receivable.objects.exists()
    schedule.refresh_from_db()
    assert schedule.approved_at is None


def test_live_preview_requires_permissions_mfa_and_csrf(local_cms):
    _, authorized = account("fee-ui-live-authorized", APPROVE)
    _, outsider = account("fee-ui-live-outsider")
    _, no_mfa = account("fee-ui-live-no-mfa", APPROVE, verified=False)
    path = url("preview", seeded())
    data = {"membership_type": MembershipType.objects.get(key="ORDINARY").pk,
            "colony_count": 14, "assumption": "no"}
    for client in (Client(), outsider, no_mfa):
        assert client.post(path, data, headers={"X-Fee-Preview": "1"}).status_code == 403
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = authorized.cookies
    assert strict.post(path, data, headers={"X-Fee-Preview": "1"}).status_code == 403
    page = strict.get(path)
    assert page.status_code == 200
    assert "data-fee-preview-form" in page.content.decode()
    token = strict.cookies["csrftoken"].value
    assert strict.post(path, data | {"csrfmiddlewaretoken": token},
                       headers={"X-Fee-Preview": "1"}).status_code == 200


def test_preview_integrates_fixed_fees_and_only_eligible_priced_options(local_cms):
    actor, client = account("fee-ui-integrated-preview", APPROVE)
    schedule = complete_schedule(actor)
    path = url("preview", schedule)
    header = {"X-Fee-Preview": "1"}
    ordinary = MembershipType.objects.get(key="ORDINARY")
    honorary = MembershipType.objects.get(key="HONORARY")
    passive = MembershipType.objects.get(key="PASSIVE")
    initial = client.get(path)
    assert 'name="assumption"' not in initial.content.decode()
    data = {"membership_type": ordinary.pk, "colony_count": 14}
    response = client.post(path, data, headers=header)
    assert response.status_code == 200
    assert response.context["result"]["total"] == "69,92 €"
    assert not response.context["show_assumption"]
    assert len(response.context["required_rows"]) == 6
    assert len(response.context["optional_rows"]) == 7
    html = response.content.decode()
    assert html.index("Jahresbeitrag gesamt") < html.index("Pflichtbeiträge")
    assert html.index("Pflichtbeiträge") < html.index("Freiwillige Versicherungen")
    assert 'name="assumption"' not in html
    assert html.count('name="options"') == 7
    assert "Ergänzungsversicherung Stufe I" in html and "20,00 €" in html
    assert "IGV-Zusatz Option 2" in html and "4,50 €" in html
    assert "14 × 1,50 € = " in html
    assert not any(row["selected"] for row in response.context["optional_rows"])
    assert "Ortsvereinsbeitrag regulär" in html
    option = FeeItem.objects.get(key="IGV_EXTRA_450")
    selected = client.post(path, data | {"options": [option.pk]}, headers=header)
    assert selected.context["result"]["total"] == "74,42 €"
    assert [row["item_id"] for row in selected.context["optional_rows"] if row["selected"]] == [option.pk]
    assert " checked" in selected.content.decode()
    exempt = client.post(path, data | {"membership_type": honorary.pk, "colony_count": 12}, headers=header)
    assert exempt.status_code == 200
    assert exempt.context["result"]["total"] == "54,40 €"
    assert "Vom Ortsvereinsbeitrag befreit" in exempt.content.decode()
    assert 'name="assumption"' not in exempt.content.decode()
    no_options = client.post(path, data | {"membership_type": passive.pk, "colony_count": 0}, headers=header)
    assert no_options.status_code == 200
    assert no_options.context["optional_rows"] == []
    assert 'name="options"' not in no_options.content.decode()
    assert no_options.context["result"]["total"] == "37,50 €"
    forged = client.post(path, data | {"assumption": "yes"}, headers=header)
    assert forged.status_code == 400
    assert forged.context["result"] is None
    assert 'name="assumption"' not in forged.content.decode()
    assert not FeeAudit.objects.exists() and not Receivable.objects.exists()


def test_preview_only_offers_assumption_when_type_rule_is_unknown(local_cms):
    _, client = account("fee-ui-unknown-exemption", APPROVE)
    path = url("preview", seeded())
    data = {"membership_type": MembershipType.objects.get(key="ORDINARY").pk, "colony_count": 14}
    response = client.post(path, data, headers={"X-Fee-Preview": "1"})
    assert response.status_code == 400
    assert response.context["show_assumption"]
    assert 'name="assumption"' in response.content.decode()
    assert len(response.context["optional_rows"]) == 7
    assert response.context["result"] is None
    assumed = client.post(path, data | {"assumption": "no"})
    assert assumed.status_code == 200
    assert assumed.context["result"]["total"] == "69,92 €"
    assert "Manuelle Simulationsannahme" in assumed.content.decode()
