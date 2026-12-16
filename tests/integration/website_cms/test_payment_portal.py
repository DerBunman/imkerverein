from uuid import uuid4

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from members.models import Member
from payments import balances, ledger
from payments.models import Allocation, Payment
from website import portal

from .helpers import account

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

READ = PermissionCode.PAYMENTS_READ
MANAGE = PermissionCode.PAYMENTS_MANAGE


def payload(**changes):
    return {"reference": str(uuid4()), "received_on": timezone.localdate().isoformat(),
            "method": "cash", "amount": "20.00", "donation": "5.00"} | changes


def test_finance_permissions_and_revocation(local_cms):
    actor, client = account("finance-manager", MANAGE)
    _, reader = account("finance-reader", READ)
    _, scoped = account("finance-scoped", MANAGE, scope=("payments", "1"))
    _, no_mfa = account("finance-no-mfa", MANAGE, verified=False)
    index = reverse("payments:index")
    donation = reverse("payments:donation")
    for denied in (Client(), scoped, no_mfa):
        assert denied.get(index).status_code == 403
        assert denied.post(donation, payload()).status_code == 403
    response = reader.get(index)
    assert response.status_code == 200
    assert portal.navigation_permissions(response.wsgi_request)["finances"]
    assert not portal.navigation_permissions(scoped.get(reverse("accounts:home")).wsgi_request)["finances"]
    assert reader.get(donation).status_code == 403
    assert reader.post(donation, payload()).status_code == 403
    assert client.get(donation).status_code == 200
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = client.cookies
    assert strict.post(donation, payload()).status_code == 403
    DirectPermissionGrant.objects.filter(user=actor, permission=MANAGE).update(revoked_at=timezone.now())
    assert client.post(donation, payload()).status_code == 403
    assert not Payment.objects.exists()


def test_manual_payment_and_spend_without_member(local_cms):
    actor, client = account("finance-booker", MANAGE)
    member = Member.objects.create(member_number="FIN-1", given_names="Demo", family_name="Biene")
    other = Member.objects.create(member_number="FIN-2", given_names="Andere", family_name="Biene")
    claims = [ledger.issue_receivable(member=target, source="test", reference=target.member_number,
                                      amount_cents=1000, description="Beitrag", due_on=timezone.localdate(), actor=actor)
              for target in (member, other)]
    path = reverse("payments:create", args=[member.pk])
    data = payload(**{f"allocation_{claims[0].pk}": "10.00"})
    assert client.get(path).status_code == 200
    assert client.post(path, data | {f"allocation_{claims[1].pk}": "1.00"}).status_code == 400
    assert not Payment.objects.exists()
    response = client.post(path, data)
    assert response.status_code == 302
    payment = Payment.objects.get()
    assert payment.actor == actor
    assert balances.credit(payment) == 500
    assert balances.outstanding(claims[0]) == 0
    assert client.post(path, data).status_code == 302
    assert Payment.objects.count() == 1
    assert client.get(reverse("payments:detail", args=[payment.pk])).status_code == 200
    assert client.post(reverse("payments:donation"), payload(donor_name="Demo")).status_code == 302
    assert Payment.objects.get(member=None).donation_cents == 2000


def test_finance_list_query_growth(local_cms):
    actor, client = account("finance-list", READ)
    index = reverse("payments:index")
    member = Member.objects.create(member_number="FIN-3", given_names="Demo", family_name="Liste")

    def book(number):
        ledger.record_manual_payment(member=member, source="test", reference=str(number),
                                     amount_cents=100, method="cash", reason="Demo", actor=actor)

    def queries():
        with CaptureQueriesContext(connection) as captured:
            response = client.get(index)
        assert response.status_code == 200
        return len(captured)

    book(0)
    baseline = queries()
    for number in range(1, 15):
        book(number)
    assert queries() <= baseline


def test_payment_member_picker_lists_all_and_filters_across_pages(local_cms):
    _, client = account("finance-picker", MANAGE)
    _, reader = account("finance-picker-reader", READ)
    path = reverse("payments:choose")
    members = Member.objects.bulk_create([
        Member(member_number=f"PICK-{index:02}", given_names="Demo", family_name=f"Biene {index:02}")
        for index in range(27)
    ])
    outsider = Member.objects.create(member_number="PICK-OTHER", given_names="Andere", family_name="Zander")
    assert reader.get(path).status_code == 403
    response = client.get(path)
    assert response.status_code == 200
    assert response.context["page"].paginator.count == 28
    assert list(response.context["page"].object_list) == members[:25]
    assert b"28 Mitglieder" in response.content
    assert reverse("payments:create", args=[members[0].pk]).encode() in response.content
    response = client.get(path, {"q": "biene", "page": 2})
    assert response.context["page"].paginator.count == 27
    assert list(response.context["page"].object_list) == members[25:]
    assert b"q=biene&amp;page=1" in response.content
    response = client.get(path, {"q": "PICK-OTHER"})
    assert list(response.context["page"].object_list) == [outsider]
    response = client.get(path, {"q": "unbekannt"})
    assert response.context["page"].paginator.count == 0
    assert b"Keine passenden Mitglieder gefunden." in response.content
    assert client.get(path, {"q": ""}).context["page"].paginator.count == 28


def test_existing_credit_confirmation_rechecks_balances_and_permissions(local_cms):
    actor, client = account("credit-manager", MANAGE)
    _, reader = account("credit-reader", READ)
    _, scoped = account("credit-scoped", MANAGE, scope=("payments", "1"))
    member = Member.objects.create(member_number="FIN-CREDIT", given_names="Demo", family_name="Guthaben")
    fee = ledger.issue_receivable(member=member, source="test", reference="credit-fee",
                                  amount_cents=8146, description="Beitrag", due_on=timezone.localdate(), actor=actor)
    payment = ledger.record_manual_payment(member=member, source="test", reference="credit-receipt",
                                          amount_cents=2000, method="bank", reason="Test", actor=actor)
    path = reverse("payments:credit")
    for denied in (reader, scoped, Client()):
        assert denied.get(path).status_code == 403
        assert denied.post(path, {"confirm": "on"}).status_code == 403
    response = client.get(path)
    assert response.status_code == 200
    assert response.context["total"] == "20,00 €"
    assert not Allocation.objects.exists()
    payload = {"token": response.context["token"], "confirm": "on"}
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = client.cookies
    assert strict.post(path, payload).status_code == 403
    assert client.post(path, payload | {"token": "invalid"}).status_code == 400
    ledger.allocate(payment=payment, receivable=fee, source="test", reference="manual-change",
                    amount_cents=100, reason="Änderung", actor=actor)
    response = client.post(path, payload)
    assert response.context["outcome"]["skipped"] == 1
    assert balances.outstanding(fee) == 8046
    new_payload = {"token": response.context["token"], "confirm": "on"}
    response = client.post(path, new_payload)
    assert response.context["outcome"]["amount"] == "19,00 €"
    assert balances.outstanding(fee) == 6146
    assert balances.credit(payment) == 0
    assert client.post(path, new_payload).context["outcome"]["repeated"]
    assert Allocation.objects.filter(source="auto-credit").count() == 1


def test_manual_portal_payment_without_explicit_allocation_is_automatically_assigned(local_cms):
    actor, client = account("credit-booker", MANAGE)
    member = Member.objects.create(member_number="FIN-AUTO", given_names="Demo", family_name="Automatik")
    fee = ledger.issue_receivable(member=member, source="test", reference="auto-fee",
                                  amount_cents=8146, description="Beitrag", due_on=timezone.localdate(), actor=actor)
    path = reverse("payments:create", args=[member.pk])
    data = payload(amount="20.00", donation="0.00")
    assert client.post(path, data).status_code == 302
    assert balances.outstanding(fee) == 6146
    assert balances.member_totals(member)["credit"] == 0
    assert client.post(path, data).status_code == 302
    assert Allocation.objects.filter(source="auto-credit").count() == 1


def test_payment_detail_shows_net_amounts_and_preserves_history(local_cms):
    actor, client = account("receipt-detail", MANAGE)
    _, reader = account("receipt-detail-reader", READ)
    _, denied = account("receipt-detail-denied", PermissionCode.MEMBERS_READ)
    member = Member.objects.create(member_number="FIN-DETAIL", given_names="Demo", family_name="Beleg")
    payment = ledger.record_manual_payment(
        member=member, source="test", reference="detail", amount_cents=2000, donation_cents=500,
        method="cash", reason="Testbeleg", actor=actor,
    )
    path = reverse("payments:detail", args=[payment.pk])
    empty = client.get(path)
    assert empty.status_code == 200
    assert empty.context["credit"] == "15,00 €"
    assert empty.context["assigned"] == "0,00 €"
    assert b"Keine Zuordnungen." in empty.content
    assert "Keine Rückbuchungen.".encode() in empty.content
    fee = ledger.issue_receivable(
        member=member, source="test", reference="detail-fee", amount_cents=1000,
        description="Jahresbeitrag", due_on=timezone.localdate(), actor=actor,
    )
    allocation = ledger.allocate(
        payment=payment, receivable=fee, source="auto-credit", reference="detail-assignment",
        amount_cents=1000, reason="Automatik", actor=actor,
    )
    ledger.release(
        allocation=allocation, source="test", reference="detail-release",
        amount_cents=300, reason="Korrektur", actor=actor,
    )
    response = reader.get(path)
    assert response.status_code == 200
    assert response.context["assigned"] == "7,00 €"
    assert response.context["credit"] == "8,00 €"
    assert response.context["donation"] == "5,00 €"
    assert response.context["refunded"] == "0,00 €"
    assert response.context["allocation_page"][0].released_label == "3,00 €"
    assert response.context["allocation_page"][0].effective_label == "7,00 €"
    assert b"Automatisch verrechnet" in response.content
    assert denied.get(path).status_code == 403
    assert client.post(path).status_code == 405
    assert Allocation.objects.filter(payment=payment).count() == 1


def test_explicit_allocation_changes_are_atomic_and_replay_safe(local_cms):
    actor, client = account("allocation-editor", MANAGE)
    _, reader = account("allocation-reader", READ)
    member = Member.objects.create(member_number="ALLOC-1", given_names="Demo", family_name="Biene")
    other = Member.objects.create(member_number="ALLOC-2", given_names="Andere", family_name="Biene")
    claims = [
        ledger.issue_receivable(member=person, source="allocation-test", reference=str(index),
                                amount_cents=amount, description=f"Forderung {index}",
                                due_on=timezone.localdate(), actor=actor)
        for index, (person, amount) in enumerate(((member, 1000), (member, 700), (other, 1000)))
    ]
    payment = ledger.record_manual_payment(
        member=member, source="allocation-test", reference="receipt", amount_cents=1500,
        method="cash", reason="Test", actor=actor, donation_cents=500,
    )

    def action(name, **changes):
        path = reverse("payments:allocation_edit", args=[payment.pk, name])
        form = client.get(path).context["form"]
        return path, {"token": form.initial["token"], "amount": "5.00", "reason": "Test", "confirm": "on"} | changes

    path, data = action("allocate", target=claims[0].pk)
    assert reader.get(path).status_code == 403
    assert reader.post(path, data).status_code == 403
    assert client.post(path, data | {"target": claims[2].pk}).status_code == 400
    assert client.post(path, data).status_code == 302
    assert client.post(path, data).status_code == 302
    allocation = payment.allocations.get()
    assert balances.credit(payment) == 500
    assert balances.outstanding(claims[0]) == 500

    path, data = action("move", allocation=allocation.pk, target=claims[1].pk)
    assert client.post(path, data | {"amount": "6.00"}).status_code == 400
    assert balances.releasable(allocation) == 500
    competing = ledger.record_manual_payment(
        member=member, source="allocation-test", reference="competing", amount_cents=300,
        method="cash", reason="Test", actor=actor,
    )
    competing_allocation = ledger.allocate(
        payment=competing, receivable=claims[1], source="allocation-test", reference="competing",
        amount_cents=300, reason="Test", actor=actor,
    )
    assert client.post(path, data).status_code == 400
    assert balances.releasable(allocation) == 500
    assert not allocation.releases.exists()
    assert balances.outstanding(claims[0]) == 500
    ledger.release(allocation=competing_allocation, source="allocation-test", reference="competing-release",
                   amount_cents=300, reason="Test", actor=actor)
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = client.cookies
    assert strict.post(path, data).status_code == 403
    assert client.post(path, data | {"token": "invalid"}).status_code == 400
    assert client.post(path, data).status_code == 302
    assert client.post(path, data).status_code == 302
    assert balances.outstanding(claims[0]) == 1000
    assert balances.outstanding(claims[1]) == 200
    assert balances.credit(payment) == 500
    assert payment.allocations.count() == 2

    current = payment.allocations.get(receivable=claims[1])
    path, data = action("release", allocation=current.pk, amount="2.00")
    assert client.post(path, data).status_code == 302
    assert client.post(path, data).status_code == 302
    assert balances.credit(payment) == 700
    assert balances.donation(payment) == 500
    assert balances.outstanding(claims[1]) == 400
    assert current.releases.count() == 1
    assert client.post(path, data | {"amount": "3.00"}).status_code == 400

    DirectPermissionGrant.objects.filter(user=actor, permission=MANAGE).update(revoked_at=timezone.now())
    assert client.post(path, data).status_code == 403


def test_refund_evidence_and_explicit_releases(local_cms):
    actor, client = account("refund-manager", MANAGE)
    _, reader = account("refund-reader", READ)
    member = Member.objects.create(member_number="REFUND-1", given_names="Demo", family_name="Biene")
    day = timezone.localdate()
    claim = ledger.issue_receivable(member=member, source="refund-test", reference="claim",
                                    amount_cents=1000, description="Beitrag", due_on=day, actor=actor)
    payment = ledger.record_manual_payment(
        member=member, source="refund-test", reference="receipt", amount_cents=2000,
        method="cash", reason="Test", actor=actor, donation_cents=500,
        details=ledger.ReceiptDetails(received_on=day),
    )
    allocation = ledger.allocate(payment=payment, receivable=claim, source="refund-test",
                                 reference="allocation", amount_cents=1000, reason="Test", actor=actor)
    path = reverse("payments:refund", args=[payment.pk])

    def data(**changes):
        form = client.get(path).context["form"]
        return {"token": form.initial["token"], "kind": "refund", "occurred_on": day.isoformat(),
                "external_reference": "Auszahlung 1", "amount": "8.00", "reason": "Test",
                "confirm": "on"} | changes

    first = data(**{f"release_{allocation.pk}": "3.00"})
    assert reader.get(path).status_code == 403
    assert reader.post(path, first).status_code == 403
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = client.cookies
    assert strict.post(path, first).status_code == 403
    assert client.post(path, first | {"confirm": ""}).status_code == 400
    assert client.post(path, first | {f"release_{allocation.pk}": "2.00"}).status_code == 400
    assert client.post(path, first | {"release_999999": "1.00"}).status_code == 400
    assert not payment.refunds.exists()
    assert balances.outstanding(claim) == 0
    assert client.post(path, first).status_code == 302
    assert client.post(path, first).status_code == 302
    assert client.post(path, first | {"reason": "Anders"}).status_code == 400
    refund = payment.refunds.get()
    assert refund.occurred_on == day
    assert refund.external_reference == "Auszahlung 1"
    assert refund.amount_cents == 800
    assert balances.credit(payment) == 0
    assert balances.outstanding(claim) == 300
    assert balances.donation(payment) == 500
    assert refund.releases.get().amount_cents == 300

    second = data(external_reference="Auszahlung 2", amount="12.00", donation="5.00",
                  **{f"release_{allocation.pk}": "7.00"})
    assert client.post(path, second | {"external_reference": "Auszahlung 1"}).status_code == 400
    assert client.post(path, second).status_code == 302
    assert client.post(path, second).status_code == 302
    assert balances.outstanding(claim) == 1000
    assert balances.donation(payment) == 0
    assert balances.credit(payment) == 0
    assert balances.total(payment.refunds) == 2000
    assert payment.refunds.count() == 2
    assert client.get(reverse("payments:detail", args=[payment.pk])).status_code == 200
    DirectPermissionGrant.objects.filter(user=actor, permission=MANAGE).update(revoked_at=timezone.now())
    assert client.post(path, second).status_code == 403


def test_manual_duplicate_review_is_explicit_bound_and_audited(local_cms):
    _, client = account("duplicate-manager", MANAGE)
    member = Member.objects.create(member_number="DUP-1", given_names="Demo", family_name="Biene")
    other = Member.objects.create(member_number="DUP-2", given_names="Andere", family_name="Biene")
    path = reverse("payments:create", args=[member.pk])
    first = payload(external_reference="Bankbeleg 1", method="bank")
    assert client.post(path, first).status_code == 302
    assert client.post(path, first).status_code == 302
    original = Payment.objects.get()
    second = payload(external_reference="Bankbeleg 2", method="bank")
    response = client.post(path, second)
    assert response.status_code == 400
    assert Payment.objects.count() == 1
    review = response.context["duplicate_review"]
    assert [row.pk for row in review.candidates] == [original.pk]
    assert client.post(path, second | {"duplicate_reason": "Eigenständig"}).status_code == 400
    confirmed = second | {"duplicate_token": review.token, "duplicate_reason": "Zweiter Beleg geprüft"}
    assert client.post(path, confirmed | {"external_reference": "Bankbeleg 3"}).status_code == 400
    assert Payment.objects.count() == 1
    assert client.post(path, confirmed).status_code == 302
    assert client.post(path, confirmed).status_code == 302
    new = Payment.objects.get(reference=second["reference"])
    assert new.manual_decision.duplicate_reason == "Zweiter Beleg geprüft"
    assert new.manual_decision.candidate_ids == [original.pk]
    assert client.post(path, confirmed | {"keep_credit": "on"}).status_code == 400
    assert "Zweiter Beleg geprüft".encode() in client.get(reverse("payments:detail", args=[new.pk])).content
    other_path = reverse("payments:create", args=[other.pk])
    cross = client.post(other_path, payload(external_reference="bankbeleg 1", method="bank", amount="25.00"))
    assert cross.status_code == 400
    assert [row.pk for row in cross.context["duplicate_review"].candidates] == [original.pk]
    assert Payment.objects.count() == 2


def test_wrong_member_correction_preserves_cash_and_reopens_claim(local_cms):
    actor, client = account("wrong-member-manager", MANAGE)
    _, reader = account("wrong-member-reader", READ)
    old = Member.objects.create(member_number="WRONG-1", given_names="Alt", family_name="Biene")
    new = Member.objects.create(member_number="WRONG-2", given_names="Neu", family_name="Biene")
    claim = ledger.issue_receivable(member=old, source="wrong", reference="claim",
                                    amount_cents=1000, description="Beitrag", due_on=timezone.localdate(), actor=actor)
    payment = ledger.record_manual_payment(member=old, source="wrong", reference="receipt",
                                          amount_cents=1500, method="cash", reason="Test", actor=actor)
    allocation = ledger.allocate(payment=payment, receivable=claim, source="wrong", reference="allocation",
                                 amount_cents=1000, reason="Test", actor=actor)
    path = reverse("payments:member_correction_confirm", args=[payment.pk, new.pk])
    assert reader.get(path).status_code == 403
    response = client.get(path)
    assert response.status_code == 200
    data = {"token": response.context["form"].initial["token"], "reason": "Falsches Konto", "confirm": "on"}
    assert reader.post(path, data).status_code == 403
    assert client.post(path, data).status_code == 302
    assert client.post(path, data).status_code == 302
    assert client.post(path, data | {"reason": "Anders"}).status_code == 400
    payment.refresh_from_db()
    assert payment.member_id == new.pk
    assert payment.amount_cents == 1500
    assert Payment.objects.count() == 1
    assert not payment.refunds.exists()
    assert balances.releasable(allocation) == 0
    assert balances.outstanding(claim) == 1000
    assert balances.member_totals(old)["credit"] == 0
    assert balances.member_totals(new)["credit"] == 1500
    assert payment.member_corrections.count() == 1


def test_finance_filters_totals_and_live_list_permission(local_cms):
    actor, client = account("finance-filter-reader", READ)
    member = Member.objects.create(member_number="FIN-FILTER", given_names="Demo", family_name="Biene")
    payment = ledger.record_manual_payment(
        member=member, source="test", reference="filter-bank", amount_cents=2000,
        method="bank", reason="Filtertest", actor=actor,
    )
    ledger.record_manual_payment(
        member=member, source="test", reference="filter-cash", amount_cents=500,
        method="cash", reason="Filtertest", actor=actor,
    )
    url = reverse("payments:index")
    response = client.get(url, {"q": "Demo Biene", "method": "bank", "status": "credit"})
    assert response.status_code == 200
    assert list(response.context["page"]) == [payment]
    assert response.context["received_total"] == "20,00 €"
    assert b'data-live-list="payments"' in response.content
    assert client.get(url, {"from": "2027-01-02", "to": "2027-01-01"}).context["error"]
    assert client.get(url, {"status": "refunded"}).context["page"].paginator.count == 0
    assert Client().get(url, headers={"X-Requested-With": "XMLHttpRequest"}).status_code == 403


def test_old_refund_token_cannot_survive_member_correction_roundtrip(local_cms):
    actor, client = account("stale-refund-manager", MANAGE)
    first = Member.objects.create(member_number="STALE-A", given_names="Demo", family_name="A")
    second = Member.objects.create(member_number="STALE-B", given_names="Demo", family_name="B")
    payment = ledger.record_manual_payment(
        member=first, source="stale", reference="receipt", amount_cents=1000,
        method="bank", reason="Test", actor=actor,
    )
    refund_path = reverse("payments:refund", args=[payment.pk])
    data = {"token": client.get(refund_path).context["form"].initial["token"],
            "kind": "refund", "occurred_on": timezone.localdate().isoformat(),
            "external_reference": "R-1", "amount": "1.00", "reason": "Test", "confirm": "on"}

    for member in (second, first):
        path = reverse("payments:member_correction_confirm", args=[payment.pk, member.pk])
        token = client.get(path).context["form"].initial["token"]
        assert client.post(path, {"token": token, "reason": "Korrektur", "confirm": "on"}).status_code == 302
        assert client.post(refund_path, data).status_code == 400
        assert not payment.refunds.exists()

    payment.refresh_from_db()
    assert payment.member_id == first.pk
    assert payment.member_corrections.count() == 2
    assert balances.member_totals(first)["credit"] == 1000
    assert balances.member_totals(second)["credit"] == 0
    data["token"] = client.get(refund_path).context["form"].initial["token"]
    assert client.post(refund_path, data).status_code == 302
    assert balances.credit(payment) == 900


def test_booking_preview_uses_existing_credit_without_writing(local_cms):
    actor, client = account("preview-manager", MANAGE)
    _, reader = account("preview-reader", READ)
    member = Member.objects.create(member_number="FIN-PREVIEW", given_names="Demo", family_name="Vorschau")
    claim = ledger.issue_receivable(member=member, source="preview", reference="claim",
                                    amount_cents=2500, description="Beitrag", due_on=timezone.localdate(), actor=actor)
    existing = ledger.record_manual_payment(
        member=member, source="preview", reference="credit", amount_cents=1000,
        method="cash", reason="Test", actor=actor,
        details=ledger.ReceiptDetails(received_on=timezone.localdate()),
    )
    url = reverse("payments:booking_preview", args=[member.pk])
    data = payload(amount="20.00", donation="0.00")
    assert client.get(url).status_code == 405
    assert reader.post(url, data).status_code == 403
    response = client.post(url, data)
    assert response.status_code == 200
    metrics = {row["label"]: row["amount"] for row in response.json()["metrics"]}
    assert metrics["Verrechnung dieses Eingangs"] == "15,00 €"
    assert metrics["Rest aus diesem Eingang"] == "5,00 €"
    assert metrics["Zusätzlich aus bisherigem Guthaben"] == "10,00 €"
    assert balances.outstanding(claim) == 2500
    assert balances.credit(existing) == 1000
    assert Payment.objects.count() == 1
    assert not Allocation.objects.exists()
    assert client.post(url, data | {"donation": "30.00"}).status_code == 400
    assert client.post(reverse("payments:create", args=[member.pk]), data).status_code == 302
    assert balances.outstanding(claim) == 0
    assert balances.member_totals(member)["credit"] == 500


def test_correction_previews_do_not_mutate_ledger(local_cms):
    actor, client = account("correction-preview", MANAGE)
    member = Member.objects.create(member_number="FIN-CORR-PREVIEW", given_names="Demo", family_name="Korrektur")
    payment = ledger.record_manual_payment(
        member=member, source="preview", reference="payment", amount_cents=2000,
        method="cash", reason="Test", actor=actor,
    )
    claim = ledger.issue_receivable(member=member, source="preview", reference="claim",
                                    amount_cents=1500, description="Beitrag", due_on=timezone.localdate(), actor=actor)
    path = reverse("payments:allocation_edit", args=[payment.pk, "allocate"])
    token = client.get(path).context["form"].initial["token"]
    url = reverse("payments:allocation_preview", args=[payment.pk, "allocate"])
    response = client.post(url, {"token": token, "target": claim.pk, "amount": "10.00"})
    assert response.status_code == 200
    assert {row["label"]: row["amount"] for row in response.json()["metrics"]}["Guthaben danach"] == "10,00 €"
    assert not Allocation.objects.exists()
    refund_path = reverse("payments:refund", args=[payment.pk])
    refund_token = client.get(refund_path).context["form"].initial["token"]
    response = client.post(reverse("payments:refund_preview", args=[payment.pk]), {
        "token": refund_token, "kind": "refund", "occurred_on": timezone.localdate().isoformat(),
        "amount": "5.00", "donation": "0.00",
    })
    assert response.status_code == 200
    assert {row["label"]: row["amount"] for row in response.json()["metrics"]}["Guthaben danach"] == "15,00 €"
    assert balances.credit(payment) == 2000
    assert not payment.refunds.exists()
