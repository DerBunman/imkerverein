from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Barrier

import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError, close_old_connections, connection, connections, transaction
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts import invitations, mfa
from accounts.models import DirectPermissionGrant, User
from accounts.permissions import PermissionCode
from fees import (
    association_views,
    batch,
    change_requests,
    mail_retry,
    manual_delivery,
    notices,
    statement_pdf,
)
from fees.models import (
    AnnualAssessment,
    AnnualChangeRequest,
    AnnualCorrection,
    AnnualSelection,
    AssessmentDocument,
    AssociationEvidence,
    FeeAudit,
    FeeItem,
    FeeRate,
    FeeRecipient,
    FeeSchedule,
)
from members import reporting_clock
from members.models import (
    ColonyCount,
    ColonyReportingYear,
    Member,
    Membership,
    MembershipStatusPeriod,
    MembershipType,
    MembershipTypeVersion,
)
from notifications import outbox
from notifications.models import OutboxMessage
from payments import balances, ledger
from payments.models import Payment, Receivable, ReceivableAdjustment

from .helpers import account
from .test_fee_approval import complete_schedule
from .test_fee_catalog import request_for
from .test_own_profile import create_profile

pytestmark = pytest.mark.django_db

READ = PermissionCode.MEMBERS_READ
GENERATE = PermissionCode.FEES_ASSESSMENTS_GENERATE
ADJUST = PermissionCode.FEES_ASSESSMENTS_ADJUST
OWN = (PermissionCode.PROFILE_READ_OWN, PermissionCode.PROFILE_EDIT_OWN)


@pytest.fixture
def annual_setup(local_cms, monkeypatch):
    monkeypatch.setattr(timezone, "localdate", lambda *args, **kwargs: date(2027, 1, 2))
    actor, client = account("batch-finance", READ, GENERATE, ADJUST)
    schedule = complete_schedule(actor)
    schedule.approved_at = timezone.now()
    schedule.approved_by = actor
    schedule.save(update_fields=["approved_at", "approved_by"])
    campaign = ColonyReportingYear.objects.create(
        year=2027, reference_date=date(2027, 1, 1), opens_on=date(2026, 12, 1),
        closes_on=date(2027, 1, 15), recorded_by=actor,
    )
    return actor, client, schedule, campaign


def member_for(name, campaign, *, passive=False):
    _, member, client = create_profile(name, *OWN)
    member.memberships.update(valid_from=campaign.reference_date)
    member.status_periods.update(valid_from=campaign.reference_date)
    if passive:
        member.memberships.update(membership_type=MembershipType.objects.get(key="PASSIVE"))
    return member, client


def report(member, client, schedule, campaign, count, *, options=(), reviewer=None):
    current = ColonyCount.objects.filter(member=member, reporting_year=campaign).first()
    selection = AnnualSelection.objects.filter(member=member, campaign=campaign).order_by("-number").first()
    data = {
        "action": "request" if reviewer else "save", "count": count, "expected": current.current_revision_id if current else 0,
        "expected_selection": selection.pk if selection else 0, "schedule_id": schedule.pk,
        "reason": "Synthetische Völkermeldung", "options": list(options),
    }
    if reviewer:
        page = client.get(reverse("accounts:colonies") + f"?jahr={campaign.pk}&aenderung=1")
        data["submission_id"] = page.context["report_form"]["submission_id"].value()
    response = client.post(reverse("accounts:colonies") + f"?jahr={campaign.pk}", data)
    assert response.status_code == 302, response.context
    if reviewer:
        item = AnnualChangeRequest.objects.get(assessment__member=member, status="pending")
        detail = reverse("member_admin:colony_member", args=[member.pk]) + f"?jahr={campaign.pk}"
        assert reviewer.post(detail, {"action": "decide_change", "key": item.pk, "outcome": "approved",
                                      "reason": "Meldung geprüft", "confirm": "on"}).status_code == 302
        item.refresh_from_db()
        assert item.status == "approved"
    return ColonyCount.objects.get(member=member, reporting_year=campaign).current_revision


def path(campaign):
    return reverse("member_admin:colony_batch_year", args=[campaign.pk])


def confirm(client, campaign, token, *, options=True):
    return client.post(path(campaign), {"action": "issue", "token": token,
                                      "confirm": "on", "confirm_options": "on" if options else ""})


def token_for(client, campaign, **changes):
    response = client.post(path(campaign), {"action": "all"} | changes)
    assert response.status_code == 200
    return response.context["confirmation"]["token"]


def test_batch_all_replay_and_single_issue_share_one_assessment(annual_setup):
    actor, client, schedule, campaign = annual_setup
    member, own = member_for("batch-ordinary", campaign)
    passive, _ = member_for("batch-passive", campaign, passive=True)
    missing, _ = member_for("batch-missing", campaign)
    report(member, own, schedule, campaign, 10)
    page = client.get(path(campaign))
    assert page.status_code == 200
    assert page.context["counts"]["ready"] == 2
    assert page.context["counts"]["missing"] == 1
    token = token_for(client, campaign)
    assert not AnnualAssessment.objects.exists()
    detail = reverse("member_admin:colony_member", args=[member.pk]) + "?jahr=2027"
    preview = client.get(detail).context["annual"]["issue"]
    assert client.post(detail, {"action": "issue", "confirm": "on", "issue_preview": preview["token"]}).status_code == 302
    response = confirm(client, campaign, token)
    assert response.context["outcome"] == {"created": 1, "existing": 1, "skipped": []}
    assert AnnualAssessment.objects.filter(member=member).get().amount_cents == 6288
    assert AnnualAssessment.objects.filter(member=passive).get().amount_cents == 3750
    assert not AnnualAssessment.objects.filter(member=missing).exists()
    assert confirm(client, campaign, token).context["outcome"]["existing"] == 2
    assert AnnualAssessment.objects.count() == Receivable.objects.filter(source="annual-fee").count() == 2
    original = AnnualAssessment.objects.get(member=member)
    with pytest.raises(IntegrityError), transaction.atomic():
        AnnualAssessment.objects.create(
            member=member, campaign=campaign, schedule=schedule, type_version=original.type_version,
            amount_cents=0, due_on=original.due_on, actor=actor,
        )


def test_stale_preview_and_scoped_access(annual_setup):
    actor, client, schedule, campaign = annual_setup
    member, own = member_for("batch-stale", campaign)
    other, other_client = member_for("batch-other", campaign)
    report(member, own, schedule, campaign, 10)
    report(other, other_client, schedule, campaign, 12)
    token = token_for(client, campaign)
    report(member, own, schedule, campaign, 15)
    result = confirm(client, campaign, token).context["outcome"]
    assert result["created"] == 1 and len(result["skipped"]) == 1
    assert not AnnualAssessment.objects.filter(member=member).exists()
    assert AnnualAssessment.objects.filter(member=other).exists()
    scoped, scoped_client = account("batch-scope", GENERATE)
    DirectPermissionGrant.objects.create(user=scoped, permission=READ,
                                         scope_resource="members", scope_id=str(member.pk))
    response = scoped_client.get(path(campaign))
    assert [item["row"].member.pk for item in response.context["rows"]] == [member.pk]
    assert confirm(scoped_client, campaign, token).status_code == 403
    assert scoped_client.post(path(campaign), {"action": "selected", "members": [str(other.pk)]}).status_code == 400
    selected = token_for(scoped_client, campaign, action="selected", members=[str(member.pk)])
    assert confirm(scoped_client, campaign, selected).context["outcome"]["created"] == 1
    assert AnnualAssessment.objects.get(member=member).amount_cents == 7168
    DirectPermissionGrant.objects.filter(user=actor, permission=GENERATE).update(revoked_at=timezone.now())
    assert confirm(client, campaign, token).status_code == 403


def test_annual_correction_requires_fresh_mfa_and_preserves_data_on_rejection(annual_setup):
    actor, client, schedule, campaign = annual_setup
    member, own = member_for("batch-correction-fresh-mfa", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).context["outcome"]["created"] == 1
    assessment = AnnualAssessment.objects.get(member=member)
    revised = report(member, own, schedule, campaign, 15, reviewer=client)
    detail = reverse("member_admin:colony_member", args=[member.pk]) + "?jahr=2027"
    payload = {"action": "adjust", "confirm": "on", "expected_revision": revised.pk,
               "expected_previous": 0, "reason": "Nachmeldung geprüft"}
    session = client.session
    marker = dict(session[mfa.MARKER])
    marker["at"] = int(timezone.now().timestamp()) - mfa.RECENT_SECONDS
    session[mfa.MARKER] = marker
    session.save()
    response = client.post(detail, payload)
    assert response.status_code == 403
    assert not AnnualCorrection.objects.filter(assessment=assessment).exists()
    assert not ReceivableAdjustment.objects.filter(receivable=assessment.receivable).exists()


def test_repeated_corrections_only_book_delta_and_preserve_paid_amount(annual_setup):
    actor, client, schedule, campaign = annual_setup
    member, own = member_for("batch-corrections", campaign)
    initial = report(member, own, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).context["outcome"]["created"] == 1
    assessment = AnnualAssessment.objects.get(member=member)
    receipt = ledger.record_manual_payment(member=member, source="synthetic", reference="annual-correction-test",
                                          amount_cents=6288, method="cash", reason="Test", actor=actor)
    ledger.allocate(payment=receipt, receivable=assessment.receivable, source="synthetic", reference="paid",
                    amount_cents=6288, reason="Test", actor=actor)
    detail = reverse("member_admin:colony_member", args=[member.pk]) + "?jahr=2027"
    revised = report(member, own, schedule, campaign, 15, reviewer=client)
    page = client.get(detail)
    assert page.context["correction"]["change"].delta == 880
    assert client.get(path(campaign)).context["counts"]["corrections"] == 1
    home = client.get(reverse("accounts:home"))
    tasks = {item.title: item for section in home.context["dashboard_sections"] for item in section.items}
    assert tasks["Jahresabrechnungen und Nachmeldungen"].task_count == 1
    payload = {"action": "adjust", "confirm": "on", "expected_revision": revised.pk,
               "expected_previous": 0, "reason": "Nachmeldung geprüft"}
    _, reader = account("batch-no-adjust", READ, GENERATE)
    assert reader.post(detail, payload).status_code == 403
    assert client.post(detail, payload).status_code == 302
    correction = AnnualCorrection.objects.get(assessment=assessment)
    assert correction.delta_cents == 880 and correction.amount_cents == 7168
    assert balances.outstanding(assessment.receivable) == 880
    assert client.get(detail).context["correction"]["outstanding"] == "8,80 €"
    assert client.post(detail, payload).status_code == 302
    assert AnnualCorrection.objects.count() == ReceivableAdjustment.objects.count() == 1
    next_revision = report(member, own, schedule, campaign, 17, reviewer=client)
    assert client.post(detail, payload | {"expected_revision": next_revision.pk,
                                         "expected_previous": correction.pk}).status_code == 302
    latest = assessment.corrections.order_by("-pk").first()
    assert latest.delta_cents == 352 and latest.amount_cents == 7520
    assert balances.outstanding(assessment.receivable) == 1232
    assessment.refresh_from_db()
    assert assessment.amount_cents == 6288 and assessment.colony_revision_id == initial.pk
    lower = report(member, own, schedule, campaign, 5, reviewer=client)
    assert client.get(detail).context["correction"]["error"]
    assert client.post(detail, payload | {"expected_revision": lower.pk,
                                         "expected_previous": latest.pk}).status_code == 403
    assert AnnualCorrection.objects.count() == 2
    assert balances.outstanding(assessment.receivable) == 1232
    assert balances.credit(receipt) == 0
    DirectPermissionGrant.objects.create(user=actor, permission=PermissionCode.PAYMENTS_MANAGE)
    page = client.get(detail)
    token = page.context["correction"]["release_token"]
    assert page.context["correction"]["released_label"] == "8,80 €"
    lower_payload = payload | {"expected_revision": lower.pk, "expected_previous": latest.pk,
                               "release_token_value": token}
    assert client.post(detail, lower_payload | {"release_token_value": "invalid"}).status_code == 302
    assert AnnualCorrection.objects.count() == 2
    allocation = receipt.allocations.get()
    ledger.release(allocation=allocation, source="synthetic", reference="before-correction",
                   amount_cents=100, reason="Zwischenzeitliche Zuordnung", actor=actor)
    assert client.post(detail, lower_payload).status_code == 302
    assert AnnualCorrection.objects.count() == 2
    page = client.get(detail)
    assert page.context["correction"]["released_label"] == "7,80 €"
    lower_payload["release_token_value"] = page.context["correction"]["release_token"]
    assert client.post(detail, lower_payload).status_code == 302
    assert client.post(detail, lower_payload).status_code == 302
    assert AnnualCorrection.objects.count() == 3
    assert assessment.corrections.order_by("-pk").first().amount_cents == 5408
    assert balances.outstanding(assessment.receivable) == 0
    assert balances.credit(receipt) == 880
    assert not receipt.refunds.exists()


def test_batch_preview_requires_grants_mfa_csrf_and_is_query_bounded(annual_setup):
    _, client, _, campaign = annual_setup
    _, no_mfa = account("batch-no-mfa", READ, GENERATE, verified=False)
    _, no_generate = account("batch-no-generate", READ)
    for denied in (Client(), no_mfa, no_generate):
        assert denied.get(path(campaign)).status_code == 403
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = client.cookies
    assert strict.post(path(campaign), {"action": "all"}).status_code == 403
    member_for("batch-query-one", campaign, passive=True)
    with CaptureQueriesContext(connection) as captured:
        assert len(batch.plan(Member.objects.all(), campaign)) == 1
    baseline = len(captured)
    for index in range(12):
        member_for(f"batch-query-{index}", campaign, passive=True)
    with CaptureQueriesContext(connection) as captured:
        assert len(batch.plan(Member.objects.all(), campaign)) == 13
    assert len(captured) <= baseline
    assert baseline <= 12


@pytest.fixture
def concurrent_annual_setup(local_cms, monkeypatch):
    """Own committed fixtures: earlier transaction tests may have flushed migration seeds."""
    day = date(2027, 1, 1)
    monkeypatch.setattr(timezone, "localdate", lambda *args, **kwargs: date(2027, 1, 2))
    actor, client = account("batch-concurrent-finance", READ, GENERATE, ADJUST)
    user, own = account("batch-concurrent-member", *OWN)
    kind = MembershipType.objects.create(
        key="CONCURRENT_TEST", name="Synthetischer Paralleltesttyp",
        statutory_class="ordinary", colony_reporting_default=True,
    )
    MembershipTypeVersion.objects.create(
        membership_type=kind, valid_from=day, local_fee_exempt=False,
        colony_reporting_required=True, approved_at=timezone.now(), approved_by=actor,
    )
    member = Member.objects.create(
        member_number="IV-batch-concurrent", given_names="Demo", family_name="Paralleltest",
        user=user, contact_email=user.email,
    )
    Membership.objects.create(member=member, membership_type=kind, valid_from=day, recorded_by=actor)
    MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=day, recorded_by=actor)
    recipient, _ = FeeRecipient.objects.get_or_create(key="LOCAL", defaults={"name": "Imkerverein Brohltal"})
    item, _ = FeeItem.objects.get_or_create(key="LOCAL_CLUB", defaults={
        "name": "Ortsvereinsbeitrag", "recipient": recipient, "basis": "annual", "scope": "type", "required": True,
    })
    schedule = FeeSchedule.objects.create(
        year=2027, version=99, reporting_date=day, due_date=date(2027, 2, 1),
        late_report_deadline=date(2027, 3, 1), approved_at=timezone.now(), approved_by=actor,
        decision="Synthetischer Paralleltest",
    )
    FeeRate.objects.create(
        schedule=schedule, item=item, membership_type=kind, label=item.name,
        recipient=item.recipient, recipient_name=item.recipient.name, basis="annual", scope="type",
        required=True, annual_cents=1200, source_note="Synthetischer Paralleltest",
    )
    campaign = ColonyReportingYear.objects.create(
        year=2027, reference_date=day, opens_on=date(2026, 12, 1),
        closes_on=date(2027, 1, 15), recorded_by=actor,
    )
    return actor, client, schedule, campaign, member, own


@pytest.mark.django_db(transaction=True)
def test_concurrent_confirmations_create_only_one_assessment(concurrent_annual_setup):
    actor, client, schedule, campaign, member, own = concurrent_annual_setup
    report(member, own, schedule, campaign, 10)
    token = token_for(client, campaign)
    barrier = Barrier(2, timeout=10)

    def attempt():
        close_old_connections()
        try:
            parallel = Client()
            parallel.cookies = client.cookies.copy()
            request = request_for(User.objects.get(pk=actor.pk), parallel)
            barrier.wait()
            # Test the real authorized service concurrently; the Django test
            # client's global template-render signals are not thread-local.
            outcome = batch.execute(request, campaign, token, confirm_options=True)
            assert not outcome["skipped"]
            return outcome["created"], outcome["existing"]
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(attempt)
        second = pool.submit(attempt)
        results = sorted([first.result(timeout=30), second.result(timeout=30)])
    assert results == [(0, 1), (1, 0)]
    assert AnnualAssessment.objects.filter(member=member, campaign=campaign).count() == 1
    assert Receivable.objects.filter(member=member, source="annual-fee").count() == 1
    assert AnnualAssessment.objects.get(member=member, campaign=campaign).amount_cents == 1200


def test_local_simulated_date_enables_batch_without_changing_real_time(annual_setup, settings, monkeypatch):
    _, client, schedule, campaign = annual_setup
    member, own = member_for("batch-local-clock", campaign)
    report(member, own, schedule, campaign, 10)
    real_day = date(2026, 12, 16)
    monkeypatch.setattr(timezone, "localdate", lambda *args, **kwargs: real_day)
    settings.ANNUAL_TEST_DATE = date(2027, 1, 2)
    monkeypatch.setattr(reporting_clock, "isolated_local_development", lambda: False)
    assert client.get(path(campaign)).context["counts"]["ready"] == 0
    assert client.post(path(campaign), {"action": "all"}).status_code == 400
    assert not AnnualAssessment.objects.exists()
    monkeypatch.setattr(reporting_clock, "isolated_local_development", lambda: True)
    page = client.get(path(campaign))
    assert page.context["counts"]["ready"] == 1
    assert page.context["annual_simulation_date"] == date(2027, 1, 2)
    token = token_for(client, campaign)
    assert confirm(client, campaign, token).context["outcome"]["created"] == 1
    assert AnnualAssessment.objects.get(member=member).amount_cents == 6288
    assert timezone.localdate() == real_day


def test_batch_review_displays_exact_required_and_optional_lines(annual_setup):
    _, client, schedule, campaign = annual_setup
    member, own = member_for("batch-review", campaign)
    passive, _ = member_for("batch-review-passive", campaign, passive=True)
    option = FeeItem.objects.get(key="IGV_EXTRA_450")
    report(member, own, schedule, campaign, 18, options=[option.pk])
    response = client.post(path(campaign), {"action": "all"})
    assert response.status_code == 200
    review = response.context["confirmation"]
    assert review["count"] == 2
    assert review["required_total"] == "114,46 €"
    assert review["optional_total"] == "4,50 €"
    assert review["total"] == "118,96 €"
    assert review["optional_count"] == 1
    entries = {item["row"].member.pk: item for item in review["rows"]}
    entry = entries[member.pk]
    assert entry["required_total"] == "76,96 €"
    assert entry["amount"] == "81,46 €"
    assert [line["item"] for line in entry["optional_lines"]] == [option.pk]
    assert any("18 × " in line["calculation"] for line in entry["required_lines"])
    assert entries[passive.pk]["optional_lines"] == []
    assert b"Versicherungen und Zusatzpakete" in response.content
    assert entry["optional_lines"][0]["label"].encode() in response.content
    assert "Keine Zusatzoptionen gewählt.".encode() in response.content
    assert not AnnualAssessment.objects.exists()
    assert confirm(client, campaign, review["token"]).context["outcome"]["created"] == 2
    assessment = AnnualAssessment.objects.get(member=member, campaign=campaign)
    assert assessment.lines == entry["row"].prepared.lines
    assert assessment.amount_cents == 8146


def test_association_position_drilldown_matches_booked_snapshots(annual_setup):
    _, client, schedule, campaign = annual_setup
    member, own = member_for("association-extra", campaign)
    other, other_client = member_for("association-no-extra", campaign)
    option = FeeItem.objects.get(key="IGV_EXTRA_450")
    report(member, own, schedule, campaign, 18, options=[option.pk])
    report(other, other_client, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).context["outcome"]["created"] == 2

    _, finance = account("association-reader", PermissionCode.PAYMENTS_READ)
    _, denied = account("association-no-finance", READ)
    summary = association_views.summarize(campaign)
    item = next(item for group in summary["groups"] for item in group["items"] if item["label"] == "IGV-Zusatz Option 2")
    url = reverse("payments:association_position", args=[campaign.pk, item["key"]])
    overview = finance.get(reverse("payments:association"), {"jahr": campaign.pk})
    assert overview.status_code == 200
    assert url.encode() in overview.content
    assert "Externe Meldungen und Abführungen".encode() in overview.content
    assert b'data-association-toggle="' + item["key"].encode() + b'"' in overview.content
    assert b'aria-expanded="false"' in overview.content
    assert member.member_number.encode() not in overview.content
    header = {"X-Association-Drilldown": "1"}
    assert denied.get(url, headers=header).status_code == 403
    assert denied.get(url).status_code == 403
    response = finance.get(url, headers=header)
    assert response.headers["X-Association-Drilldown"] == "1"
    assert b"<html" not in response.content
    assert b'data-association-fragment="' + item["key"].encode() + b'"' in response.content
    assert "no-store" in response.headers["Cache-Control"]
    assert member.member_number.encode() in response.content
    assert b"<html" in finance.get(url).content
    assert response.status_code == 200
    assert response.context["detail"]["total"] == item["total"] == "4,50 €"
    assert response.context["page"].paginator.count == item["members"] == 1
    entry = response.context["page"][0]
    assert entry["number"] == member.member_number
    assert entry["count"] == 18
    assert other.member_number.encode() not in response.content
    assert finance.get(reverse("payments:association_position", args=[campaign.pk, "0" * 64])).status_code == 404

    revision = report(member, own, schedule, campaign, 20, options=[option.pk], reviewer=client)
    assert finance.get(url).context["page"][0]["count"] == 18
    detail = reverse("member_admin:colony_member", args=[member.pk]) + "?jahr=2027"
    assert client.post(detail, {"action": "adjust", "confirm": "on", "expected_revision": revision.pk,
                                "expected_previous": 0, "reason": "Nachmeldung geprüft"}).status_code == 302
    response = finance.get(url)
    assert response.context["page"][0]["count"] == 20
    assert response.context["page"][0]["corrected"]
    assert response.context["detail"]["total"] == "4,50 €"


def test_association_evidence_records_only_verified_external_actions(annual_setup):
    _, client, schedule, campaign = annual_setup
    actor, manager = account("association-evidence-manager", PermissionCode.PAYMENTS_MANAGE)
    member, own = member_for("association-evidence", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(client, campaign, token_for(client, campaign)).context["outcome"]["created"] == 1

    _, reader = account("association-evidence-reader", PermissionCode.PAYMENTS_READ)
    _, denied = account("association-evidence-denied", READ)
    url = reverse("payments:association") + f"?jahr={campaign.pk}"
    payment_count = Payment.objects.count()
    assert denied.get(url).status_code == 403
    assert reader.get(url).status_code == 200
    data = {
        "kind": "report", "recipient": "IVR", "reference": "Meldung 2027",
        "occurred_on": "2027-01-02", "amount": "", "reason": "Meldung fristgerecht übermittelt",
        "confirm": "on",
    }
    assert reader.post(url, data).status_code == 403
    assert manager.post(url, data | {"amount": "12.34"}).status_code == 400
    assert manager.post(url, data | {"occurred_on": "2027-01-03"}).status_code == 400
    assert manager.post(url, data).status_code == 302
    evidence = AssociationEvidence.objects.get(campaign=campaign, kind="report")
    assert evidence.actor == actor
    assert evidence.occurred_on == date(2027, 1, 2)
    assert evidence.amount_cents is None
    assert evidence.snapshot["members"] == 1
    assert evidence.snapshot["groups"] == association_views.summarize(campaign)["groups"]

    # Exact replay is idempotent and keeps the original actor/timestamp/snapshot.
    created_at = evidence.created_at
    assert manager.post(url, data).status_code == 302
    evidence.refresh_from_db()
    assert AssociationEvidence.objects.filter(campaign=campaign, kind="report").count() == 1
    assert evidence.created_at == created_at

    remittance = data | {
        "kind": "remittance", "reference": "Überweisung IVR 2027", "amount": "27.50",
    }
    assert manager.post(url, remittance).status_code == 302
    payment_evidence = AssociationEvidence.objects.get(campaign=campaign, kind="remittance")
    assert payment_evidence.amount_cents == 2750
    assert payment_evidence.snapshot == evidence.snapshot
    assert manager.post(url, remittance | {"amount": "27.51"}).status_code == 400
    assert AssociationEvidence.objects.filter(campaign=campaign, kind="remittance").count() == 1
    assert Payment.objects.count() == payment_count


def test_annual_assessment_and_correction_settle_existing_credit(annual_setup):
    actor, client, schedule, campaign = annual_setup
    member, own = member_for("annual-auto-credit", campaign)
    ledger.record_manual_payment(member=member, source="test", reference="annual-credit",
                                 amount_cents=2000, method="bank", reason="Test", actor=actor)
    report(member, own, schedule, campaign, 18)
    token = token_for(client, campaign)
    assert confirm(client, campaign, token).context["outcome"]["created"] == 1
    assessment = AnnualAssessment.objects.get(member=member)
    assert assessment.amount_cents == 7696
    assert balances.outstanding(assessment.receivable) == 5696
    assert balances.member_totals(member)["credit"] == 0
    assert confirm(client, campaign, token).context["outcome"]["existing"] == 1
    assert balances.outstanding(assessment.receivable) == 5696
    ledger.record_manual_payment(member=member, source="test", reference="correction-credit",
                                 amount_cents=6500, method="cash", reason="Test", actor=actor)
    revision = report(member, own, schedule, campaign, 20, reviewer=client)
    detail = reverse("member_admin:colony_member", args=[member.pk]) + "?jahr=2027"
    data = {"action": "adjust", "confirm": "on", "expected_revision": revision.pk,
            "expected_previous": 0, "reason": "Nachmeldung geprüft"}
    assert client.post(detail, data).status_code == 302
    assert AnnualCorrection.objects.get(assessment=assessment).delta_cents == 352
    assert balances.outstanding(assessment.receivable) == 0
    assert balances.member_totals(member)["credit"] == 452
    assert client.post(detail, data).status_code == 302
    assert balances.member_totals(member)["credit"] == 452


def test_post_assessment_request_preserves_declaration_until_review(annual_setup):
    _, reviewer, schedule, campaign = annual_setup
    member, own = member_for("annual-change-request", campaign)
    initial = report(member, own, schedule, campaign, 10)
    assert confirm(reviewer, campaign, token_for(reviewer, campaign)).context["outcome"]["created"] == 1
    assessment = AnnualAssessment.objects.get(member=member)
    selection = AnnualSelection.objects.get(member=member)
    url = reverse("accounts:colonies") + "?jahr=2027"
    detail = reverse("member_admin:colony_member", args=[member.pk]) + "?jahr=2027"
    submission_id = own.get(url + "&aenderung=1").context["report_form"]["submission_id"].value()
    data = {"action": "request", "count": 12, "expected": initial.pk, "expected_selection": selection.pk,
            "schedule_id": schedule.pk, "reason": "Nachmeldung", "submission_id": submission_id}
    assert own.get(url).context["report_form"] is None
    assert own.get(url + "&aenderung=1").context["report_form"] is not None
    assert own.post(url, data | {"action": "save"}).status_code == 400
    assert own.post(url, data).status_code == 302
    assert own.post(url, data).status_code == 302
    item = AnnualChangeRequest.objects.get(assessment=assessment)
    assert item.status == "pending"
    assert ColonyCount.objects.get(member=member).current_revision_id == initial.pk
    assert AnnualSelection.objects.get(member=member).pk == selection.pk
    assert balances.outstanding(assessment.receivable) == assessment.amount_cents
    withdraw_data = {"action": "withdraw_change", "key": item.pk, "confirm": "on"}
    assert reviewer.post(detail, withdraw_data).status_code == 403
    assert own.post(url, withdraw_data | {"confirm": ""}).status_code == 302
    item.refresh_from_db()
    assert item.status == "pending"
    assert own.get(url).context["can_withdraw_change"]
    assert own.post(url, withdraw_data).status_code == 302
    item.refresh_from_db()
    assert item.status == "withdrawn"
    assert item.withdrawn_by_id == member.user_id
    assert item.withdrawn_at
    assert FeeAudit.objects.filter(
        target_kind="annual-change-request", target_id=item.pk, action="withdraw",
    ).count() == 1
    assert own.post(url, withdraw_data).status_code == 302  # replay is harmless
    assert FeeAudit.objects.filter(
        target_kind="annual-change-request", target_id=item.pk, action="withdraw",
    ).count() == 1
    assert ColonyCount.objects.get(member=member).current_revision_id == initial.pk
    assert AnnualSelection.objects.get(member=member).pk == selection.pk
    assert balances.outstanding(assessment.receivable) == assessment.amount_cents
    assert own.post(url, data).status_code == 302  # stale replay must not recreate it
    assert AnnualChangeRequest.objects.filter(assessment=assessment).count() == 1
    assert not AnnualChangeRequest.objects.filter(assessment=assessment, status="pending").exists()
    fresh_id = own.get(url + "&aenderung=1").context["report_form"]["submission_id"].value()
    assert own.post(url, data | {"submission_id": fresh_id}).status_code == 302
    item = AnnualChangeRequest.objects.get(assessment=assessment, status="pending")
    worklist = reverse("member_admin:colony_batch") + "?aenderungsantraege=1"
    assert reviewer.get(worklist).context["page"].paginator.count == 1
    assert own.get(worklist).status_code == 403
    decision = {"action": "decide_change", "key": item.pk, "outcome": "approved",
                "reason": "Geprüft", "confirm": "on"}
    assert own.post(url, decision).status_code == 403
    assert reviewer.post(detail, decision).status_code == 302
    assert reviewer.post(detail, decision).status_code == 302
    item.refresh_from_db()
    assert item.status == "approved"
    assert ColonyCount.objects.get(member=member).current_revision.count == 12
    assert not assessment.corrections.exists()
    assert reviewer.get(worklist).context["page"].paginator.count == 0
    assert reviewer.get(detail).context["correction"]["pending"]
    response = own.get(url + "&aenderung=1")
    assert response.context["unbilled_change"]
    assert response.context["report_form"] is None
    approved_withdraw_data = {"action": "withdraw_change", "key": item.pk, "confirm": "on"}
    assert own.post(url, approved_withdraw_data).status_code == 302
    item.refresh_from_db()
    assert item.status == "approved"



def test_insurance_change_request_shows_difference_but_cannot_be_approved(annual_setup):
    _, reviewer, schedule, campaign = annual_setup
    member, own = member_for("annual-insurance-change", campaign)
    initial = report(member, own, schedule, campaign, 18)
    assert confirm(reviewer, campaign, token_for(reviewer, campaign)).context["outcome"]["created"] == 1
    assessment = AnnualAssessment.objects.get(member=member)
    option = FeeItem.objects.get(key="IGV_EXTRA_450")
    url = reverse("accounts:colonies") + "?jahr=2027"
    detail = reverse("member_admin:colony_member", args=[member.pk]) + "?jahr=2027"
    data = {"action": "request", "count": 18, "expected": initial.pk,
            "expected_selection": assessment.selection_id, "schedule_id": schedule.pk,
            "reason": "Zusatzversicherung gewünscht", "options": [option.pk]}
    data["submission_id"] = own.get(url + "&aenderung=1").context["report_form"]["submission_id"].value()
    preview = own.post(url, data | {"action": "preview"})
    assert preview.context["current_option_labels"] == []
    assert preview.context["annual"]["total"] == "81,46 €"
    assert not assessment.change_requests.exists()
    assert own.post(url, data).status_code == 302
    item = AnnualChangeRequest.objects.get(assessment=assessment)
    pending = reviewer.get(detail).context["pending_change"]
    assert pending.previous_amount_label == "76,96 €"
    assert pending.amount_label == "81,46 €"
    assert pending.delta_label == "4,50 €"
    assert pending.before_options == []
    assert pending.after_options == ["IGV-Zusatz Option 2"]
    assert pending.approval_blocker
    decision = {"action": "decide_change", "key": item.pk, "outcome": "approved",
                "reason": "Geprüft", "confirm": "on"}
    assert reviewer.post(detail, decision).status_code == 302
    item.refresh_from_db()
    assert item.status == "pending"
    assert not assessment.corrections.exists()
    assert AnnualSelection.objects.get(member=member).items == []
    assert balances.outstanding(assessment.receivable) == 7696
    assert reviewer.post(detail, decision | {"outcome": "rejected"}).status_code == 302
    item.refresh_from_db()
    assert item.status == "rejected"
    assert own.get(url).context["pending_change"] is None


def test_after_association_deadline_request_remains_reviewable_but_not_automatically_effective(annual_setup, monkeypatch):
    _, reviewer, schedule, campaign = annual_setup
    member, own = member_for("annual-after-deadline", campaign)
    initial = report(member, own, schedule, campaign, 10)
    assert confirm(reviewer, campaign, token_for(reviewer, campaign)).context["outcome"]["created"] == 1
    assessment = AnnualAssessment.objects.get(member=member)
    monkeypatch.setattr(reporting_clock, "today", lambda: date(2027, 12, 31))
    url = reverse("accounts:colonies") + "?jahr=2027"
    detail = reverse("member_admin:colony_member", args=[member.pk]) + "?jahr=2027"
    data = {"action": "request", "count": 12, "expected": initial.pk,
            "expected_selection": assessment.selection_id, "schedule_id": schedule.pk, "reason": "Nachmeldung"}
    data["submission_id"] = own.get(url + "&aenderung=1").context["report_form"]["submission_id"].value()
    assert own.post(url, data).status_code == 302
    item = AnnualChangeRequest.objects.get(assessment=assessment)
    assert reviewer.get(detail).context["pending_change"].approval_blocker
    assert reviewer.post(detail, {"action": "decide_change", "key": item.pk, "outcome": "approved",
                                  "reason": "Geprüft", "confirm": "on"}).status_code == 302
    item.refresh_from_db()
    assert item.status == "pending"
    assert ColonyCount.objects.get(member=member).current_revision_id == initial.pk
    assert not assessment.corrections.exists()



def test_annual_feedback_is_own_informational_and_tracks_billing(annual_setup):
    _, reviewer, schedule, campaign = annual_setup
    member, own = member_for("annual-feedback", campaign)
    _, stranger = member_for("annual-feedback-stranger", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(reviewer, campaign, token_for(reviewer, campaign)).context["outcome"]["created"] == 1
    revised = report(member, own, schedule, campaign, 12, reviewer=reviewer)
    home = reverse("accounts:home")

    def feedback(response):
        return [item for section in response.context["dashboard_sections"]
                if section.title == "Rückmeldungen zu deinen Jahresmeldungen" for item in section.items]

    items = feedback(own.get(home))
    assert len(items) == 1
    assert items[0].status == "Freigegeben – Abrechnung ausstehend"
    assert items[0].task_count == 0
    assert items[0].url.endswith("?jahr=2027#annual-change-history")
    assert feedback(stranger.get(home)) == []
    detail = reverse("member_admin:colony_member", args=[member.pk]) + "?jahr=2027"
    assert reviewer.post(detail, {"action": "adjust", "confirm": "on", "expected_revision": revised.pk,
                                  "expected_previous": 0, "reason": "Nachmeldung geprüft"}).status_code == 302
    assert feedback(own.get(home))[0].status == "Nachmeldung abgerechnet"
    response = own.get(reverse("accounts:colonies") + "?jahr=2027")
    assert response.context["change_requests"][0].feedback_status == "Nachmeldung abgerechnet"
    assert reverse("accounts:fees_own_detail", args=[2027]).encode() in response.content
    assert feedback(stranger.get(home)) == []


def test_annual_feedback_is_bounded_and_expires_decided_history(annual_setup):
    actor, reviewer, schedule, campaign = annual_setup
    member, own = member_for("annual-feedback-history", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(reviewer, campaign, token_for(reviewer, campaign)).context["outcome"]["created"] == 1
    assessment = AnnualAssessment.objects.get(member=member)
    now = timezone.now()

    def rejected():
        return AnnualChangeRequest.objects.create(
            assessment=assessment, base_revision=assessment.colony_revision,
            base_selection=assessment.selection, proposed_count=11, proposed_items=[],
            proposed_cents=assessment.amount_cents + 176, reason="Testantrag",
            actor=actor, status="rejected", decision_reason="Testentscheidung",
            decided_by=actor, decided_at=now,
        )

    expired = rejected()
    AnnualChangeRequest.objects.filter(pk=expired.pk).update(decided_at=now - timedelta(days=31))
    assert change_requests.feedback(member) == []
    first = rejected()
    with CaptureQueriesContext(connection) as initial:
        assert [item.pk for item in change_requests.feedback(member)] == [first.pk]
    recent = [rejected() for _ in range(10)]
    with CaptureQueriesContext(connection) as grown:
        rows = change_requests.feedback(member)
        assert [item.pk for item in rows] == [item.pk for item in reversed(recent[-5:])]
        assert all(change_requests.status_label(item) == "Abgelehnt" for item in rows)
        assert all(item.assessment.campaign_id == campaign.pk for item in rows)
    assert len(initial) == len(grown) == 1



def test_decision_mail_is_generic_deduplicated_and_retains_terminal_status(annual_setup, settings, mailoutbox):
    _, reviewer, schedule, campaign = annual_setup
    settings.DEFAULT_FROM_EMAIL = "dev@example.invalid"
    member, own = member_for("annual-mail-history", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(reviewer, campaign, token_for(reviewer, campaign)).context["outcome"]["created"] == 1
    report(member, own, schedule, campaign, 12, reviewer=reviewer)
    item = AnnualChangeRequest.objects.get(assessment__member=member)
    assert notices.schedule_decisions() == 0
    _, token = invitations.issue("verified-annual@example.invalid")
    verified = invitations.accept(invitations.token_digest(token), "Synthetic annual password 91!")
    member.user = verified
    member.contact_email = verified.email
    member.save(update_fields=["user", "contact_email"])
    assert notices.schedule_decisions() == 1
    assert notices.schedule_decisions() == 0
    item.refresh_from_db()
    job = OutboxMessage.objects.get(pk=item.mail_event)
    assert job.kind == "annual_decision"
    assert outbox.run_batch() == {"sent": 1}
    assert len(mailoutbox) == 1
    assert "jahr=2027" in mailoutbox[0].body
    assert item.reason not in mailoutbox[0].body
    assert item.decision_reason not in mailoutbox[0].body
    OutboxMessage.objects.filter(pk=job.pk).update(updated_at=timezone.now() - timedelta(days=31))
    outbox.maintain()
    assert not OutboxMessage.objects.filter(pk=job.pk).exists()
    item.refresh_from_db()
    assert item.mail_state == "sent"
    notices.attach_delivery([item])
    assert item.delivery_label == "Vom Mailserver angenommen"
    assert notices.schedule_decisions() == 0


def test_decision_mail_cancelled_after_verified_account_replacement(annual_setup, settings, mailoutbox):
    _, reviewer, schedule, campaign = annual_setup
    settings.DEFAULT_FROM_EMAIL = "dev@example.invalid"
    member, own = member_for("annual-mail-replaced", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(reviewer, campaign, token_for(reviewer, campaign)).context["outcome"]["created"] == 1
    report(member, own, schedule, campaign, 12, reviewer=reviewer)

    def bind(email):
        _, token = invitations.issue(email)
        user = invitations.accept(invitations.token_digest(token), "Synthetic annual password 91!")
        member.user = user
        member.contact_email = user.email
        member.save(update_fields=["user", "contact_email"])

    bind("annual-old@example.invalid")
    assert notices.schedule_decisions() == 1
    bind("annual-new@example.invalid")
    assert outbox.run_batch() == {"cancelled": 1}
    assert not mailoutbox
    item = AnnualChangeRequest.objects.get(assessment__member=member)
    notices.attach_delivery([item])
    assert item.delivery_label == "Abgebrochen"
    assert notices.schedule_decisions() == 0


@pytest.mark.parametrize(("address", "user_id", "expected"), [
    ("offline@example.org", None, "Versand blockiert: Ungültige E-Mail-Adresse · Kein Onlinekonto"),
    ("offline@example.invalid", None, "Versand blockiert: Kein Onlinekonto"),
    ("", None, "Versand blockiert: Keine E-Mail hinterlegt · Kein Onlinekonto"),
    ("ready@example.invalid", 1, "Noch nicht eingeplant"),
])
def test_unplanned_notice_explains_known_recipient_blocks(address, user_id, expected):
    member = Member(contact_email=address, user_id=user_id)
    with CaptureQueriesContext(connection) as captured:
        assert notices.unplanned_label(member) == expected
    assert len(captured) == 0


def test_offline_notice_delivery_is_scoped_deduplicated_and_removes_task(annual_setup):
    _, reviewer, schedule, campaign = annual_setup
    member, own = member_for("annual-offline", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(reviewer, campaign, token_for(reviewer, campaign)).context["outcome"]["created"] == 1
    assessment = AnnualAssessment.objects.get(member=member)
    notice = assessment.notices.get()
    member.user = None
    member.contact_email = "offline@example.org"
    member.save(update_fields=["user", "contact_email"])
    base = reverse("member_admin:colony_batch") + "?zustellung=1"
    detail = base + f"&beleg={notice.pk}"
    response = reviewer.get(base)
    assert response.context["page"].paginator.count == 1
    expected = "Versand blockiert: Testbetrieb erlaubt nur @example.invalid · Kein Onlinekonto"
    assert expected.encode() in response.content
    assert expected.encode() in reviewer.get(detail).content
    assert not notices.schedule_one(notice.pk)
    notice.refresh_from_db()
    assert notice.mail_event is None
    assert manual_delivery.count(Member.objects.filter(pk=member.pk)) == 1
    home = reverse("accounts:home")
    title = "Offene Zustellungen zu Jahresmeldungen"

    def task_count():
        return next((item.task_count for section in reviewer.get(home).context["dashboard_sections"]
                     for item in section.items if item.title == title), 0)

    assert task_count() == 1
    _, reader = account("annual-delivery-reader", READ, GENERATE)
    assert reader.get(detail).status_code == 403
    data = {"method": "post", "occurred_on": timezone.localdate().isoformat(),
            "reason": "Brief tatsächlich versandt", "confirm": "on"}
    assert reader.post(detail, data).status_code == 403
    assert reviewer.post(detail, data | {"confirm": ""}).status_code == 400
    assert reviewer.post(detail, data | {"occurred_on": "2099-01-01"}).status_code == 400
    assert reviewer.post(detail, data).status_code == 302
    assert reviewer.post(detail, data).status_code == 302
    assert reviewer.post(detail, data | {"method": "personal"}).status_code == 400
    assert notice.manual_deliveries.get(revoked_at__isnull=True).method == "post"
    assert reviewer.get(base).context["page"].paginator.count == 0
    assert manual_delivery.count(Member.objects.filter(pk=member.pk)) == 0
    assert task_count() == 0
    assert not notices.schedule_one(notice.pk)
    assert balances.outstanding(assessment.receivable) == assessment.amount_cents


def test_manual_dispatch_cancels_pending_decision_mail(annual_setup, settings, mailoutbox):
    _, reviewer, schedule, campaign = annual_setup
    settings.DEFAULT_FROM_EMAIL = "dev@example.invalid"
    member, own = member_for("annual-manual-dispatch", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(reviewer, campaign, token_for(reviewer, campaign)).context["outcome"]["created"] == 1
    report(member, own, schedule, campaign, 12, reviewer=reviewer)
    item = AnnualChangeRequest.objects.get(assessment__member=member)
    _, token = invitations.issue("manual-dispatch@example.invalid")
    verified = invitations.accept(invitations.token_digest(token), "Synthetic annual password 91!")
    member.user = verified
    member.contact_email = verified.email
    member.save(update_fields=["user", "contact_email"])
    assert notices.schedule_decisions() == 1
    item.refresh_from_db()
    job = OutboxMessage.objects.get(pk=item.mail_event)
    assert job.state == "pending"
    base = reverse("member_admin:colony_batch") + "?zustellung=1&art=annual_decision"
    detail = base + f"&beleg={item.pk}"
    assert reviewer.get(base).context["page"].paginator.count == 0
    data = {"method": "personal", "occurred_on": timezone.localdate().isoformat(),
            "reason": "Entscheidung persönlich übergeben", "confirm": "on"}
    claimed = outbox.claim()
    assert claimed.pk == job.pk
    assert reviewer.post(detail, data).status_code == 400
    assert not manual_delivery.active(item).exists()
    assert outbox.finish(claimed, "pending", keep_payload=True) == "pending"
    assert reviewer.post(detail, data).status_code == 302
    job.refresh_from_db()
    assert job.state == "cancelled"
    assert job.error_code == "manual_delivery"
    assert not job.encrypted_payload
    assert outbox.run_batch() == {}
    assert not mailoutbox
    assert notices.schedule_decisions() == 0
    assert manual_delivery.count(Member.objects.filter(pk=member.pk)) == 1



def test_archived_statement_bytes_remain_unchanged_after_payments_and_corrections(annual_setup):
    actor, reviewer, schedule, campaign = annual_setup
    member, own = member_for("annual-archive", campaign)
    _, stranger = member_for("annual-archive-stranger", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(reviewer, campaign, token_for(reviewer, campaign)).context["outcome"]["created"] == 1
    assessment = AnnualAssessment.objects.get(member=member)
    pdf = reverse("accounts:fees_own_pdf", args=[campaign.pk])
    original = own.get(pdf)
    assert original.status_code == 200
    assert original.content.startswith(b"%PDF-")
    assert bytes(AssessmentDocument.objects.get(notice__assessment=assessment).content) == original.content
    assert stranger.get(pdf).status_code == 404
    member.family_name = "Geänderter Name"
    member.save(update_fields=["family_name"])
    payment = ledger.record_manual_payment(
        member=member, source="archive-test", reference="payment", amount_cents=1000,
        method="cash", reason="Test", actor=actor,
    )
    ledger.allocate(payment=payment, receivable=assessment.receivable, source="archive-test",
                    reference="allocation", amount_cents=1000, reason="Test", actor=actor)
    assert own.get(pdf).content == original.content
    revised = report(member, own, schedule, campaign, 12, reviewer=reviewer)
    detail = reverse("member_admin:colony_member", args=[member.pk]) + "?jahr=2027"
    assert reviewer.post(detail, {"action": "adjust", "confirm": "on", "expected_revision": revised.pk,
                                  "expected_previous": 0, "reason": "Nachmeldung geprüft"}).status_code == 302
    correction = assessment.corrections.get()
    current = own.get(pdf)
    assert current.status_code == 200
    assert current.content != original.content
    assert own.get(pdf + "?fassung=0").content == original.content
    assert own.get(pdf + f"?fassung={correction.pk}").content == current.content
    assert own.get(pdf + "?fassung=99999999").status_code == 404
    assert own.get(pdf + "?fassung=invalid").status_code == 404
    assert AssessmentDocument.objects.filter(notice__assessment=assessment).count() == 2
    notice = assessment.notices.get(revision=0)
    dispatch_pdf = reverse("member_admin:colony_batch") + f"?zustellung=1&beleg={notice.pk}&pdf=1"
    assert reviewer.get(dispatch_pdf).content == original.content
    assert stranger.get(dispatch_pdf).status_code == 403
    AssessmentDocument.objects.filter(notice=notice).update(sha256="0" * 64)
    assert own.get(pdf + "?fassung=0").status_code == 400
    AssessmentDocument.objects.filter(notice=notice).delete()
    assert own.get(pdf + "?fassung=0").status_code == 400
    assessment.notices.filter(pk=notice.pk).update(document_required=False)
    legacy = own.get(pdf + "?fassung=0")
    assert legacy.status_code == 200
    assert "Rekonstruktion" in legacy["Content-Disposition"]
    assert not AssessmentDocument.objects.filter(notice=notice).exists()



def test_pdf_generation_failure_rolls_back_assessment(annual_setup, monkeypatch):
    _, reviewer, schedule, campaign = annual_setup
    member, own = member_for("annual-archive-failure", campaign)
    report(member, own, schedule, campaign, 10)
    token = token_for(reviewer, campaign)

    def fail(*args, **kwargs):
        raise ValidationError("Synthetischer PDF-Fehler")

    monkeypatch.setattr(statement_pdf, "document", fail)
    result = confirm(reviewer, campaign, token).context["outcome"]
    assert result["created"] == 0
    assert len(result["skipped"]) == 1
    assert not AnnualAssessment.objects.filter(member=member).exists()
    assert not Receivable.objects.filter(member=member).exists()
    assert not AssessmentDocument.objects.filter(notice__assessment__member=member).exists()



@pytest.mark.parametrize("kind", ["assessment", "annual_decision"])
def test_safe_mail_retry_is_scoped_audited_and_idempotent(annual_setup, settings, mailoutbox, kind):
    _, reviewer, schedule, campaign = annual_setup
    settings.DEFAULT_FROM_EMAIL = "dev@example.invalid"
    member, own = member_for("annual-safe-retry", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(reviewer, campaign, token_for(reviewer, campaign)).context["outcome"]["created"] == 1
    if kind == "annual_decision":
        report(member, own, schedule, campaign, 12, reviewer=reviewer)
        notice = AnnualChangeRequest.objects.get(assessment__member=member)
    else:
        notice = AnnualAssessment.objects.get(member=member).notices.get()
    _, token = invitations.issue("annual-retry@example.invalid")
    verified = invitations.accept(invitations.token_digest(token), "Synthetic annual password 91!")
    member.user = verified
    member.contact_email = verified.email
    member.save(update_fields=["user", "contact_email"])
    assert notices.schedule_one(notice.pk, kind=kind)
    notice.refresh_from_db()
    job = OutboxMessage.objects.get(pk=notice.mail_event)
    base = reverse("member_admin:colony_batch") + f"?zustellung=1&art={kind}&beleg={notice.pk}"
    _, reader = account("retry-reader", READ, GENERATE)
    data = {"action": "retry", "event": str(job.pk), "reason": "Verbindung geprüft", "confirm": "on"}

    assert reviewer.post(base, data).status_code == 400
    assert reader.post(base, data).status_code == 403
    OutboxMessage.objects.filter(pk=job.pk).update(state="dead", error_code="connect", attempts=4)
    assert reviewer.get(base).context["retry_allowed"]
    assert reviewer.post(base, data | {"confirm": ""}).status_code == 400
    assert reviewer.post(base, data | {"event": "00000000-0000-0000-0000-000000000001"}).status_code == 400
    member.contact_email = "changed@example.invalid"
    member.save(update_fields=["contact_email"])
    assert reviewer.post(base, data).status_code == 400
    member.contact_email = verified.email
    member.save(update_fields=["contact_email"])
    assert reviewer.post(base, data).status_code == 302
    assert reviewer.post(base, data).status_code == 302
    assert reviewer.post(base, data | {"reason": "Andere Begründung"}).status_code == 400
    job.refresh_from_db()
    assert job.state == "pending"
    assert job.attempts == 0
    assert job.manual_retries == 1
    assert FeeAudit.objects.filter(target_kind=mail_retry.AUDIT_KIND[kind], target_id=notice.pk,
                                   action="mail-retry").count() == 1
    assert not reviewer.get(base).context["retry_allowed"]
    assert outbox.run_batch() == {"sent": 1}
    assert len(mailoutbox) == 1
    assert reviewer.post(base, data).status_code == 302
    assert outbox.run_batch() == {}
    assert len(mailoutbox) == 1
    assert len(mail_retry.audit_rows(notice, kind)) == 1


@pytest.mark.parametrize("state,code", [
    ("uncertain", "send_unknown"), ("sent", ""), ("cancelled", "assessment_unavailable"),
    ("expired", "expired"), ("dead", "invalid_payload"),
])
def test_mail_retry_rejects_non_connection_terminal_states(annual_setup, settings, state, code):
    _, reviewer, schedule, campaign = annual_setup
    settings.DEFAULT_FROM_EMAIL = "dev@example.invalid"
    member, own = member_for("annual-unsafe-retry", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(reviewer, campaign, token_for(reviewer, campaign)).context["outcome"]["created"] == 1
    notice = AnnualAssessment.objects.get(member=member).notices.get()
    _, token = invitations.issue("annual-unsafe@example.invalid")
    verified = invitations.accept(invitations.token_digest(token), "Synthetic annual password 91!")
    member.user = verified
    member.contact_email = verified.email
    member.save(update_fields=["user", "contact_email"])
    assert notices.schedule_one(notice.pk)
    notice.refresh_from_db()
    OutboxMessage.objects.filter(pk=notice.mail_event).update(state=state, error_code=code, encrypted_payload="")
    base = reverse("member_admin:colony_batch") + f"?zustellung=1&beleg={notice.pk}"
    assert not reviewer.get(base).context["retry_allowed"]
    assert reviewer.post(base, {"action": "retry", "event": str(notice.mail_event),
                                "reason": "Test", "confirm": "on"}).status_code == 400
    assert not mail_retry.audit_rows(notice, "assessment").exists()


def test_revoking_external_evidence_preserves_history_and_never_automatically_requeues(annual_setup):
    _, reviewer, schedule, campaign = annual_setup
    member, own = member_for("annual-void-evidence", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(reviewer, campaign, token_for(reviewer, campaign)).context["outcome"]["created"] == 1
    notice = AnnualAssessment.objects.get(member=member).notices.get()
    base = reverse("member_admin:colony_batch") + f"?zustellung=1&beleg={notice.pk}"
    data = {"method": "post", "occurred_on": timezone.localdate().isoformat(),
            "reason": "Brief irrtümlich erfasst", "confirm": "on"}
    assert reviewer.post(base, data).status_code == 302
    evidence = manual_delivery.active(notice).get()
    correction = {"action": "revoke", "evidence": evidence.pk, "reason": "Brief nicht verschickt", "confirm": "on"}
    _, reader = account("annual-void-reader", READ, GENERATE)
    assert reader.post(base, correction).status_code == 403
    assert reviewer.post(base, correction | {"confirm": ""}).status_code == 400
    assert reviewer.post(base, correction).status_code == 302
    assert reviewer.post(base, correction).status_code == 302
    evidence.refresh_from_db()
    assert evidence.reason == data["reason"]
    assert evidence.revoked_at and evidence.revocation_reason == correction["reason"]
    assert not manual_delivery.active(notice).exists()
    assert manual_delivery.count(Member.objects.filter(pk=member.pk)) == 1
    assert not notices.schedule_one(notice.pk)
    assert reviewer.post(base, data).status_code == 400  # stale initial form
    assert reviewer.post(base, data | {"expected": evidence.pk, "method": "personal",
                                       "reason": "Tatsächlich übergeben"}).status_code == 302
    assert notice.manual_deliveries.count() == 2
    assert manual_delivery.active(notice).get().method == "personal"
    assert manual_delivery.count(Member.objects.filter(pk=member.pk)) == 0


def test_new_notification_after_clarification_is_distinct_and_stale_confirmation_fails(
    annual_setup, settings, mailoutbox,
):
    _, reviewer, schedule, campaign = annual_setup
    settings.DEFAULT_FROM_EMAIL = "dev@example.invalid"
    member, own = member_for("annual-new-notification", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(reviewer, campaign, token_for(reviewer, campaign)).context["outcome"]["created"] == 1
    item = AnnualAssessment.objects.get(member=member).notices.get()
    _, token = invitations.issue("new-notification@example.invalid")
    verified = invitations.accept(invitations.token_digest(token), "Synthetic annual password 91!")
    member.user = verified
    member.contact_email = verified.email
    member.save(update_fields=["user", "contact_email"])
    assert notices.schedule_one(item.pk)
    item.refresh_from_db()
    previous = item.mail_event
    OutboxMessage.objects.filter(pk=previous).update(state="uncertain", error_code="send_unknown", encrypted_payload="")
    url = reverse("member_admin:colony_batch") + f"?zustellung=1&beleg={item.pk}"
    response = reviewer.get(url)
    assert response.context["reissue_allowed"]
    data = {"action": "reissue", "token": response.context["reissue_token"], "confirm": "on",
            "reason": "Versand geklärt, erneute Nachricht erforderlich"}
    assert reviewer.post(url, data).status_code == 302
    item.refresh_from_db()
    assert item.mail_event != previous
    assert OutboxMessage.objects.get(pk=previous).state == "uncertain"
    assert reviewer.post(url, data).status_code == 400
    assert FeeAudit.objects.filter(target_kind="assessment-mail", target_id=item.pk, action="mail-reissue").count() == 1
    assert outbox.run_batch() == {"sent": 1}
    assert len(mailoutbox) == 1


def policy_data(**changes):
    return {"expected": 0, "valid_from": timezone.localdate().isoformat(), "recipient": "Synthetischer Verein",
            "iban": "DE36000000000000000000", "before_days": "", "after_days": "",
            "reason": "Testkonfiguration", "confirm": "on"} | changes


def test_bank_policy_is_versioned_scoped_and_archives_are_unchanged(annual_setup):
    from fees.models import FeePaymentPolicy

    _, reviewer, schedule, campaign = annual_setup
    _, cashier = account("payment-policy-cashier", PermissionCode.PAYMENTS_MANAGE)
    url = reverse("payments:fee_policy")
    assert reviewer.get(url).status_code == 403
    assert reviewer.post(url, policy_data()).status_code == 403
    assert cashier.post(url, policy_data(iban="DE00000000000000000000")).status_code == 400
    assert cashier.post(url, policy_data(confirm="")).status_code == 400
    assert cashier.post(url, policy_data()).status_code == 302
    first = FeePaymentPolicy.objects.get()
    member, own = member_for("payment-policy-member", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(reviewer, campaign, token_for(reviewer, campaign)).context["outcome"]["created"] == 1
    detail = reverse("accounts:fees_own_detail", args=[campaign.pk])
    pdf = reverse("accounts:fees_own_pdf", args=[campaign.pk])
    assert own.get(detail).context["payment_policy"].pk == first.pk
    original = own.get(pdf).content
    assert cashier.post(url, policy_data(expected=first.pk, iban="DE09000000000000000001")).status_code == 302
    assert cashier.post(url, policy_data(expected=first.pk, recipient="Stale")).status_code == 400
    assert FeePaymentPolicy.objects.count() == 2
    assert own.get(detail).context["payment_policy"].iban == "DE09000000000000000001"
    assert own.get(pdf).content == original
    first.refresh_from_db()
    assert first.iban == "DE36000000000000000000"


def test_reminders_are_disabled_by_default_and_cancel_if_paid_before_send(annual_setup, settings, mailoutbox, monkeypatch):
    from fees import reminders
    from fees.models import FeePaymentPolicy

    actor, reviewer, schedule, campaign = annual_setup
    settings.DEFAULT_FROM_EMAIL = "dev@example.invalid"
    member, own = member_for("payment-reminder-paid", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(reviewer, campaign, token_for(reviewer, campaign)).context["outcome"]["created"] == 1
    receipt = AnnualAssessment.objects.get(member=member).receivable
    _, token = invitations.issue("verified-payment-reminder@example.invalid")
    verified = invitations.accept(invitations.token_digest(token), "Synthetic annual password 91!")
    member.user = verified
    member.contact_email = verified.email
    member.save(update_fields=["user", "contact_email"])
    monkeypatch.setattr(timezone, "localdate", lambda *args, **kwargs: receipt.due_on - timedelta(days=1))
    assert reminders.count() == 0
    assert reminders.schedule_due() == 0
    FeePaymentPolicy.objects.create(valid_from=timezone.localdate(), before_days=7, actor=actor, reason="Test")
    assert reminders.count() == 1
    assert reminders.schedule_due() == 1
    assert reminders.schedule_due() == 0
    assert reminders.count() == 0
    payment = ledger.record_manual_payment(
        member=member, source="reminder-test", reference="paid", amount_cents=receipt.amount_cents,
        method="cash", reason="Test", actor=actor,
    )
    ledger.allocate(payment=payment, receivable=receipt, source="reminder-test", reference="allocated",
                    amount_cents=receipt.amount_cents, reason="Test", actor=actor)
    assert outbox.run_batch() == {"cancelled": 1}
    assert not mailoutbox
    assert reminders.count() == 0


def test_offline_payment_followup_is_audited_and_scope_checked(annual_setup, monkeypatch):
    from fees import reminders
    from fees.models import FeePaymentPolicy, FeeReminderEvent

    actor, reviewer, schedule, campaign = annual_setup
    member, own = member_for("payment-reminder-offline", campaign)
    report(member, own, schedule, campaign, 10)
    assert confirm(reviewer, campaign, token_for(reviewer, campaign)).context["outcome"]["created"] == 1
    receipt = AnnualAssessment.objects.get(member=member).receivable
    member.user = None
    member.save(update_fields=["user"])
    monkeypatch.setattr(timezone, "localdate", lambda *args, **kwargs: receipt.due_on + timedelta(days=8))
    FeePaymentPolicy.objects.create(valid_from=timezone.localdate(), after_days=7, actor=actor, reason="Test")
    _, cashier = account("payment-followup-cashier", PermissionCode.PAYMENTS_MANAGE)
    _, reader = account("payment-followup-reader", PermissionCode.PAYMENTS_READ)
    worklist = reverse("payments:fee_reminders") + "?phase=after"
    detail = worklist + f"&forderung={receipt.pk}"
    assert reminders.count() == 1
    assert cashier.get(worklist).context["page"].paginator.count == 1
    data = {"expected": 0, "reason": "Mitglied telefonisch an offenen Betrag erinnert", "confirm": "on"}
    assert reader.get(detail).status_code == 403
    assert reader.post(detail, data).status_code == 403
    assert cashier.post(detail, data | {"confirm": ""}).status_code == 400
    assert cashier.post(detail, data).status_code == 302
    assert cashier.post(detail, data).status_code == 302
    event = FeeReminderEvent.objects.get(receivable=receipt, phase="after")
    assert event.manual_at and event.manual_by and event.manual_reason == data["reason"]
    assert not event.mail_event
    assert reminders.count() == 0
    assert balances.outstanding(receipt) == receipt.amount_cents


def test_reminder_worklist_counts_have_bounded_query_growth(annual_setup):
    from fees import reminders
    from fees.models import FeePaymentPolicy

    actor, _, _, campaign = annual_setup
    today = timezone.localdate()
    FeePaymentPolicy.objects.create(valid_from=today, after_days=1, actor=actor, reason="Test")

    def create(index):
        member, _ = member_for(f"reminder-query-{index}", campaign)
        ledger.issue_receivable(member=member, source="annual-fee", reference=f"query-reminder-{index}",
                                amount_cents=1000, description="Testforderung", due_on=today - timedelta(days=2),
                                actor=actor)

    create(0)
    with CaptureQueriesContext(connection) as initial:
        assert reminders.count() == 1
    for index in range(1, 6):
        create(index)
    with CaptureQueriesContext(connection) as grown:
        assert reminders.count() == 6
    assert len(grown) == len(initial) <= 3


def test_admin_insurance_only_change_after_cutoff_needs_no_late_report_exception(annual_setup, monkeypatch):
    _, _, schedule, campaign = annual_setup
    member, own = member_for("annual-late-insurance", campaign)
    initial = report(member, own, schedule, campaign, 10)
    selection = AnnualSelection.objects.filter(member=member, campaign=campaign).order_by("-number").first()
    assert selection is not None and selection.items == []
    monkeypatch.setattr(timezone, "localdate", lambda *args, **kwargs: date(2027, 10, 1))
    option = FeeItem.objects.get(key="IGV_EXTRA_450")
    _, manager = account("annual-late-insurance-admin", PermissionCode.MEMBERS_MANAGE)
    url = reverse("member_admin:colony_member", args=[member.pk]) + f"?jahr={campaign.pk}"
    data = {
        "action": "save", "count": 10, "expected": initial.pk,
        "expected_selection": selection.pk, "schedule_id": schedule.pk,
        "reason": "Synthetischer Versicherungswechsel", "options": [option.pk],
    }
    assert manager.post(url, data).status_code == 302
    latest = AnnualSelection.objects.filter(member=member, campaign=campaign).order_by("-number").first()
    assert latest.items == [option.pk] and latest.number == 2
    assert ColonyCount.objects.get(member=member, reporting_year=campaign).current_revision_id == initial.pk
    # Existing external deadline for normal members remains in force.
    own_url = reverse("accounts:colonies") + f"?jahr={campaign.pk}"
    denied = own.post(own_url, {
        "action": "save", "count": 10, "expected": initial.pk,
        "expected_selection": latest.pk, "schedule_id": schedule.pk,
        "reason": "Synthetischer Versicherungswechsel Mitglied", "options": [],
    })
    assert denied.status_code == 403
    assert AnnualSelection.objects.filter(member=member, campaign=campaign).count() == 2


def test_member_after_deadline_creates_change_request_and_admin_decides(annual_setup, monkeypatch):
    _, reviewer, schedule, campaign = annual_setup
    member, own = member_for("annual-late-member-request", campaign)
    initial = report(member, own, schedule, campaign, 10)
    token = token_for(reviewer, campaign)
    assert confirm(reviewer, campaign, token).context["outcome"]["created"] == 1
    assessment = AnnualAssessment.objects.get(member=member, campaign=campaign)
    selection = AnnualSelection.objects.get(member=member, campaign=campaign)
    monkeypatch.setattr(timezone, "localdate", lambda *args, **kwargs: date(2027, 1, 20))
    assert reporting_clock.today() > campaign.closes_on
    url = reverse("accounts:colonies") + f"?jahr={campaign.pk}"
    detail = reverse("member_admin:colony_member", args=[member.pk]) + f"?jahr={campaign.pk}"
    page = own.get(url + "&aenderung=1")
    assert page.status_code == 200
    form = page.context["report_form"]
    assert form is not None
    data = {
        "action": "request", "count": 12, "expected": initial.pk,
        "expected_selection": selection.pk, "schedule_id": schedule.pk,
        "reason": "Begründete Nachmeldung nach Fristende",
        "submission_id": form["submission_id"].value(),
    }
    assert own.post(url, data | {"action": "save"}).status_code == 403
    assert own.post(url, data).status_code == 302
    assert ColonyCount.objects.get(member=member, reporting_year=campaign).current_revision_id == initial.pk
    item = AnnualChangeRequest.objects.get(assessment=assessment, status="pending")
    assert item.proposed_count == 12 and item.actor_id == member.user_id
    assert own.get(url).context["pending_change"] is not None
    decision = {
        "action": "decide_change", "key": item.pk, "outcome": "approved",
        "reason": "Begründete Ausnahme geprüft", "confirm": "on",
    }
    assert reviewer.post(detail, decision).status_code == 302
    item.refresh_from_db()
    assert item.status == "approved"
    assert item.decision_reason == "Begründete Ausnahme geprüft"
    assert item.approved_revision is not None
    latest = ColonyCount.objects.get(member=member, reporting_year=campaign).current_revision
    assert latest.count == 12 and latest.pk == item.approved_revision_id
    change = member.changes.filter(action="colony_report").order_by("-pk").first()
    assert change.details["source"] == "administration"
    assert change.details["late_report_exception"] is True
    assert change.details["late_report_reason"] == "Begründete Ausnahme geprüft"
