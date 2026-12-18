import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, get_ident
from types import SimpleNamespace

import pytest
from django.core import signing
from django.db import connection, connections, transaction
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts import mfa
from accounts.models import DirectPermissionGrant
from fees import corrections, payment_policy, statement_pdf
from fees.models import (
    AnnualAssessment,
    AnnualCorrection,
    AssessmentDocument,
    AssessmentNotice,
    FeeAudit,
    FeeItem,
    FeePaymentPolicy,
    FeeRate,
)
from members.models import ColonyCountRevision, MembershipTypeAudit
from payments import balances, ledger
from payments.models import Allocation, AllocationRelease, Receivable, ReceivableAdjustment

from .helpers import account
from .test_annual_batch import GENERATE, READ, PermissionCode, member_for, report
from .test_annual_batch import annual_setup as annual_setup
from .test_annual_batch import concurrent_annual_setup as concurrent_annual_setup
from .test_fee_catalog import request_for
from .test_membership_types import detail as type_url
from .test_membership_types import metadata_data

pytestmark = pytest.mark.django_db


def issue_url(member, campaign):
    return reverse("member_admin:colony_member", args=[member.pk]) + f"?jahr={campaign.pk}"


def preview(page):
    return page.context["annual"]["issue"]


def submit(client, url, token, *, options=True, follow=False):
    return client.post(url, {
        "action": "issue", "confirm": "on", "issue_preview": token,
        "confirm_options": "on" if options else "",
    }, follow=follow)


@pytest.mark.parametrize(("changed", "amount"), [
    ("colonies", 7168), ("tariff", 6288), ("type", 6288), ("insurance", 6738), ("statutory_class", 6288),
])
def test_single_confirmation_checks_each_current_basis(annual_setup, changed, amount):
    actor, client, schedule, campaign = annual_setup
    if changed in {"tariff", "type"}:
        schedule.rates.filter(required=False).update(enabled=False)
    member, own = member_for("single-basis", campaign)
    if changed == "statutory_class":
        kind = member.memberships.get().membership_type
        kind.statutory_class = "unclassified"
        kind.save(update_fields=["statutory_class"])
    original_revision = report(member, own, schedule, campaign, 10)
    url = issue_url(member, campaign)
    initial = preview(client.get(url))
    assert initial["amount"] == "62,88 €"
    payment = ledger.record_manual_payment(
        member=member, source="synthetic", reference="before-single", amount_cents=1000,
        method="cash", reason="Synthetische Vorauszahlung", actor=actor,
    )
    if changed == "colonies":
        report(member, own, schedule, campaign, 15)
    elif changed == "tariff":
        rates = list(schedule.rates.all())
        schedule.pk = None
        schedule.version += 1
        schedule.save()
        for rate in rates:
            rate.pk = None
            rate.schedule = schedule
        FeeRate.objects.bulk_create(rates)
    elif changed == "type":
        version = initial["prepared"].version
        version.valid_until = version.valid_from
        version.superseded = True
        version.save(update_fields=["valid_until", "superseded"])
        version.pk = None
        version.valid_until = None
        version.superseded = False
        version.save()
    elif changed == "insurance":
        option = FeeItem.objects.get(key="IGV_EXTRA_450")
        revision = report(member, own, schedule, campaign, 10, options=[option.pk])
        assert revision.pk == original_revision.pk
    else:
        assert initial["statutory_class"] == kind.get_statutory_class_display()
        admin, types = account("single-type-admin", PermissionCode.MEMBERSHIP_TYPES_MANAGE)
        assert types.post(type_url(kind), metadata_data(kind, statutory_class="ordinary")).status_code == 302
        audit = MembershipTypeAudit.objects.get(membership_type=kind, actor=admin, action="metadata")
        before, after = audit.details["before"], audit.details["after"]
        assert {field: value for field, value in after.items() if value != before[field]} == {
            "statutory_class": "ordinary",
        }

    fee_audits = FeeAudit.objects.count()
    type_audits = MembershipTypeAudit.objects.count()
    stale = submit(client, url, initial["token"], follow=True)
    assert stale.redirect_chain == [(url, 302)]
    assert "Abrechnungsgrundlage hat sich geändert".encode() in stale.content
    current = preview(stale)
    assert current["prepared"].total == amount
    assert current["token"] != initial["token"]
    if changed == "insurance":
        assert current["optional_total"] == "4,50 €"
        assert current["optional_lines"][0]["item"] == option.pk
        assert submit(client, url, current["token"], options=False).status_code == 302
    if changed == "statutory_class":
        kind.refresh_from_db()
        assert current["statutory_class"] == kind.get_statutory_class_display()
        assert current["statutory_class"] != initial["statutory_class"]
        assert current["statutory_class"].encode() in stale.content
        assert current["prepared"].lines == initial["prepared"].lines
    assert not AnnualAssessment.objects.exists()
    assert not Receivable.objects.exists()
    assert not Allocation.objects.exists()
    assert FeeAudit.objects.count() == fee_audits
    assert MembershipTypeAudit.objects.count() == type_audits
    assert not AssessmentNotice.objects.exists()
    assert not AssessmentDocument.objects.exists()
    assert balances.credit(payment) == 1000

    assert submit(client, url, current["token"]).status_code == 302
    booked = AnnualAssessment.objects.get()
    assert (booked.member_id, booked.campaign_id, booked.actor_id) == (member.pk, campaign.pk, actor.pk)
    assert booked.lines == current["prepared"].lines
    assert booked.amount_cents == booked.receivable.amount_cents == amount
    allocation = Allocation.objects.get()
    assert (allocation.payment_id, allocation.receivable_id, allocation.amount_cents) == (
        payment.pk, booked.receivable_id, 1000,
    )
    archived = AssessmentDocument.objects.get()
    assert bytes(archived.content).startswith(b"%PDF-")
    assert submit(client, url, current["token"]).status_code == 302
    assert list(AnnualAssessment.objects.values_list("pk", flat=True)) == [booked.pk]
    assert list(Allocation.objects.values_list("pk", flat=True)) == [allocation.pk]
    assert AssessmentDocument.objects.get().sha256 == archived.sha256


def test_single_confirmation_expiry_requires_a_new_preview(annual_setup, monkeypatch):
    _, client, schedule, campaign = annual_setup
    member, own = member_for("single-expired", campaign)
    report(member, own, schedule, campaign, 10)
    url = issue_url(member, campaign)
    timestamp = timezone.now().timestamp()
    with monkeypatch.context() as old_clock:
        old_clock.setattr(signing, "time", SimpleNamespace(time=lambda: timestamp - 1801))
        token = preview(client.get(url))["token"]
    response = submit(client, url, token, follow=True)
    assert "ungültig oder abgelaufen".encode() in response.content
    assert not AnnualAssessment.objects.exists()
    assert not Receivable.objects.exists()
    assert not AssessmentDocument.objects.exists()
    refreshed = preview(response)["token"]
    assert refreshed != token
    assert submit(client, url, refreshed).status_code == 302
    assert AnnualAssessment.objects.get().amount_cents == 6288


def test_single_confirmation_is_scoped_and_rechecks_csrf_mfa_and_revocation(annual_setup):
    _, client, schedule, campaign = annual_setup
    member, own = member_for("single-target", campaign)
    report(member, own, schedule, campaign, 10)
    other, _ = member_for("single-other", campaign)
    url = issue_url(member, campaign)
    other_url = issue_url(other, campaign)
    scoped, scoped_client = account("single-scope", GENERATE)
    DirectPermissionGrant.objects.create(user=scoped, permission=READ, scope_resource="members", scope_id=str(member.pk))
    token = preview(scoped_client.get(url))["token"]
    assert submit(client, url, token).status_code == 403
    assert submit(client, other_url, preview(client.get(url))["token"]).status_code == 403
    assert scoped_client.get(other_url).status_code == 404
    assert submit(scoped_client, other_url, token).status_code == 404
    for bad_token in ("", "falsch", token + "a"):
        response = submit(scoped_client, url, bad_token, follow=True)
        assert "ungültig oder abgelaufen".encode() in response.content

    enforce_csrf = Client(enforce_csrf_checks=True)
    enforce_csrf.cookies = scoped_client.cookies.copy()
    assert submit(enforce_csrf, url, token).status_code == 403
    session = scoped_client.session
    marker = session.pop(mfa.MARKER)
    session.save()
    assert submit(scoped_client, url, token).status_code == 404
    session = scoped_client.session
    session[mfa.MARKER] = marker
    session.save()
    assert preview(scoped_client.get(url))
    DirectPermissionGrant.objects.filter(user=scoped, permission=GENERATE).update(revoked_at=timezone.now())
    assert submit(scoped_client, url, token).status_code == 403
    assert not AnnualAssessment.objects.exists()
    assert not Receivable.objects.exists()
    assert not AssessmentDocument.objects.exists()
    DirectPermissionGrant.objects.create(user=scoped, permission=GENERATE)
    DirectPermissionGrant.objects.filter(user=scoped, permission=READ).update(revoked_at=timezone.now())
    assert submit(scoped_client, url, token).status_code == 404
    assert not AnnualAssessment.objects.exists()
    DirectPermissionGrant.objects.create(user=scoped, permission=READ, scope_resource="members", scope_id=str(member.pk))
    page = enforce_csrf.get(url)
    assert page.status_code == 200
    token = preview(page)["token"]
    confirmation_form = page.content.split(b'id="annual-issue"', 1)[1].split(b"</form>", 1)[0]
    csrf_token = re.search(rb'name="csrfmiddlewaretoken" value="([^"]+)"', confirmation_form)[1]
    response = enforce_csrf.post(url, {
        "action": "issue", "confirm": "on", "issue_preview": token,
        "csrfmiddlewaretoken": csrf_token.decode(),
    })
    assert response.status_code == 302
    assert AnnualAssessment.objects.get().actor_id == scoped.pk


def test_single_review_query_growth_is_bounded(annual_setup):
    _, client, schedule, campaign = annual_setup
    member, own = member_for("single-growth", campaign)
    revision = report(member, own, schedule, campaign, 10)
    url = issue_url(member, campaign)
    with CaptureQueriesContext(connection) as initial:
        assert preview(client.get(url))
    ColonyCountRevision.objects.bulk_create([
        ColonyCountRevision(report_id=revision.report_id, number=number, count=10,
                            reference_date=campaign.reference_date, author_id=revision.author_id,
                            reason="Synthetische Historie")
        for number in range(2, 31)
    ])
    with CaptureQueriesContext(connection) as grown:
        page = client.get(url)
        assert preview(page)["prepared"].revision.pk == revision.pk
        assert len(page.context["page_obj"].object_list) == 25
    assert len(grown) == len(initial)
    assert len(grown) <= 125


def database_identity():
    with connections["default"].cursor() as cursor:
        cursor.execute("SELECT pg_backend_pid(), current_setting('transaction_isolation')")
        return cursor.fetchone()


@pytest.mark.django_db(transaction=True)
def test_single_confirmation_checks_report_committed_on_another_connection(concurrent_annual_setup):
    _, client, schedule, campaign, member, own = concurrent_annual_setup
    revision = report(member, own, schedule, campaign, 10)
    url = issue_url(member, campaign)
    initial = preview(client.get(url))

    def revise():
        try:
            identity = database_identity()
            return identity, report(member, own, schedule, campaign, 15)
        finally:
            connections.close_all()

    reader, _ = database_identity()
    with ThreadPoolExecutor(max_workers=1) as pool:
        (writer, _), current_revision = pool.submit(revise).result(timeout=10)
    assert writer != reader and current_revision.pk != revision.pk
    response = submit(client, url, initial["token"], follow=True)
    assert preview(response)["prepared"].revision.pk == current_revision.pk
    assert not AnnualAssessment.objects.exists()
    assert not Receivable.objects.exists()
    assert not AssessmentDocument.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_parallel_single_posts_commit_only_one_claim_and_archive(concurrent_annual_setup):
    actor, client, schedule, campaign, member, own = concurrent_annual_setup
    report(member, own, schedule, campaign, 10)
    url = issue_url(member, campaign)
    booking = preview(client.get(url))
    barrier = Barrier(2, timeout=10)

    def post():
        try:
            parallel = Client()
            parallel.cookies = client.cookies.copy()
            pid, _ = database_identity()
            barrier.wait()
            return pid, submit(parallel, url, booking["token"]).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        posts = [pool.submit(post) for _ in range(2)]
        results = [posting.result(timeout=20) for posting in posts]
    assert len({pid for pid, _ in results}) == 2
    assert all(status == 302 for _, status in results)
    assessment = AnnualAssessment.objects.get()
    claim = Receivable.objects.get()
    assert assessment.receivable_id == claim.pk and claim.actor_id == assessment.actor_id == actor.pk
    assert assessment.lines == booking["prepared"].lines
    assert assessment.amount_cents == claim.amount_cents == booking["prepared"].total
    assert AssessmentDocument.objects.get().notice.assessment_id == assessment.pk


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("surface", ["detail", "pdf"])
def test_payment_guidance_reads_one_snapshot_during_atomic_correction(concurrent_annual_setup, monkeypatch, surface):
    actor, issuer, schedule, campaign, member, own = concurrent_annual_setup
    revision = report(member, own, schedule, campaign, 10)
    url = issue_url(member, campaign)
    if surface == "pdf":
        # A pre-archive record, without removing an existing original.
        original = preview(issuer.get(url))["prepared"]
        claim = ledger.issue_receivable(
            member=member, source="annual-fee", reference=f"{campaign.pk}:{member.pk}", amount_cents=original.total,
            description="Synthetischer Altbestand", due_on=schedule.due_date, actor=actor,
        )
        AnnualAssessment.objects.create(
            member=member, campaign=campaign, schedule=schedule, type_version=original.version,
            colony_revision=revision, selection=original.selection, receivable=claim, lines=original.lines,
            amount_cents=original.total, due_on=schedule.due_date, actor=actor,
        )
    else:
        assert submit(issuer, url, preview(issuer.get(url))["token"]).status_code == 302
        claim = AnnualAssessment.objects.get().receivable
    archive = list(AssessmentDocument.objects.values_list("pk", "sha256", "content"))
    payment = ledger.record_manual_payment(
        member=member, source="synthetic", reference="balance-snapshot", amount_cents=claim.amount_cents,
        method="cash", reason="Testzahlung", actor=actor,
    )
    allocation = ledger.allocate(
        payment=payment, receivable=claim, source="synthetic", reference="balance-snapshot",
        amount_cents=claim.amount_cents, reason="Testzuordnung", actor=actor,
    )
    rows = []
    render_cells = statement_pdf.export_pdf._cells

    def capture_cells(row, widths, font):
        rows.append(row)
        return render_cells(row, widths, font)

    if surface == "pdf":
        monkeypatch.setattr(statement_pdf.export_pdf, "_cells", capture_cells)

    def correct():
        try:
            identity = database_identity()
            with transaction.atomic():
                for number in range(20):
                    ledger.release(
                        allocation=allocation, source="synthetic", reference=f"balance-snapshot:{number}",
                        amount_cents=50, reason="Synthetische gemeinsame Korrektur", actor=actor,
                    )
                ledger.adjust_receivable(
                    receivable=claim, source="synthetic", reference="balance-snapshot", delta_cents=-1000,
                    reason="Synthetische gemeinsame Korrektur", actor=actor,
                )
            return identity
        finally:
            connections.close_all()

    path = reverse(f"accounts:fees_own_{surface}", args=[campaign.pk])
    assert balances.outstanding(claim) == 0
    with CaptureQueriesContext(connection) as initial:
        assert own.get(path).status_code == 200
    reader, isolation = database_identity()
    commits = []
    with ThreadPoolExecutor(max_workers=1) as pool:
        def after_first_balance_statement(execute, sql, params, many, context):
            result = execute(sql, params, many, context)
            if not commits and "SUM(" in sql and 'FROM "payments_receivableadjustment"' in sql:
                # The read statement has executed; resume consuming its result only after the commit.
                commits.append(pool.submit(correct).result(timeout=10))
            return result

        rows.clear()
        with CaptureQueriesContext(connection) as raced, connection.execute_wrapper(after_first_balance_statement):
            response = own.get(path)

    assert isolation == "read committed"
    assert len(commits) == 1 and commits[0][0] != reader
    assert response.status_code == 200
    if surface == "detail":
        assert response.context["open"] == "0,00 €" and not response.context["has_open"]
        assert "<h2>Überweisung</h2>".encode() not in response.content
    else:
        assert response.content.startswith(b"%PDF-")
        assert "Rekonstruktion" in response.headers["Content-Disposition"]
        assert ("Offener Betrag beim Abruf", "0,00 €") in rows
        assert not any(label in {"Bankverbindung", "IBAN"} for label, _ in rows)
    balance_sql = [query["sql"] for query in raced if "SUM(" in query["sql"]
                   and 'FROM "payments_receivableadjustment"' in query["sql"]]
    assert len(balance_sql) == (2 if surface == "detail" else 1)  # Detail also renders the navigation count.
    assert all('FROM "payments_allocationrelease"' in sql for sql in balance_sql)
    assert len(raced) == len(initial)
    assert len(initial) <= (106 if surface == "detail" else 27)
    assert balances.outstanding(claim) == 0
    assert list(AllocationRelease.objects.values_list("amount_cents", flat=True)) == [50] * 20
    assert ReceivableAdjustment.objects.get().delta_cents == -1000
    assert Allocation.objects.count() == Receivable.objects.count() == AnnualAssessment.objects.count() == 1
    assert list(AssessmentDocument.objects.values_list("pk", "sha256", "content")) == archive
    assert AssessmentNotice.objects.count() == len(archive)
    _, outsider = account("balance-outsider")
    assert outsider.get(path).status_code == 403


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("surface", ["detail", "pdf"])
def test_statement_payment_policy_and_revision_share_a_snapshot(concurrent_annual_setup, monkeypatch, surface):
    actor, issuer, schedule, campaign, member, own = concurrent_annual_setup
    cashier, cashier_client = account("snapshot-bank-policy", PermissionCode.PAYMENTS_MANAGE)
    initial_revision = report(member, own, schedule, campaign, 10)
    url = issue_url(member, campaign)
    booking = preview(issuer.get(url))
    revised = report(member, own, schedule, campaign, 15)
    # Legacy starting point: the first statement refers to the previous report and has no archive.
    prepared = booking["prepared"]
    claim = ledger.issue_receivable(
        member=member, source="annual-fee", reference=f"{campaign.pk}:{member.pk}", amount_cents=prepared.total,
        description="Synthetischer Altbestand", due_on=schedule.due_date, actor=actor,
    )
    assessment = AnnualAssessment.objects.create(
        member=member, campaign=campaign, schedule=schedule, type_version=prepared.version,
        colony_revision=initial_revision, selection=prepared.selection, receivable=claim,
        lines=prepared.lines, amount_cents=prepared.total, due_on=schedule.due_date, actor=actor,
    )
    assert balances.outstanding(claim) == 1200
    assert not FeePaymentPolicy.objects.exists()
    reader_thread = get_ident()
    pdf_rows = []
    render_cells = statement_pdf.export_pdf._cells

    def observe_pdf(row, widths, font):
        if get_ident() == reader_thread:
            assert not connection.in_atomic_block
            pdf_rows.append(row)
        return render_cells(row, widths, font)

    monkeypatch.setattr(statement_pdf.export_pdf, "_cells", observe_pdf)

    def change_payment_policy_and_revision():
        try:
            pid, _ = database_identity()
            with transaction.atomic():
                correction = corrections.apply(
                    request_for(actor, issuer), member, campaign,
                    expected_revision=revised.pk, expected_previous=0, reason="Synthetische neue Fassung",
                )
                payment = ledger.record_manual_payment(
                    member=member, source="synthetic", reference="before-bank-policy", amount_cents=1200,
                    method="cash", reason="Zeitgleicher Zahlungseingang", actor=cashier,
                )
                ledger.allocate(
                    payment=payment, receivable=claim, source="synthetic", reference="before-bank-policy",
                    amount_cents=1200, reason="Zeitgleicher Zahlungseingang", actor=cashier,
                )
                payment_policy.record(
                    request_for(cashier, cashier_client), expected=0, valid_from=timezone.localdate(),
                    recipient="Synthetisch neue Bankverbindung", iban="DE36000000000000000000",
                    before_days=None, after_days=None, reason="Zeitgleiche Bankverbindung",
                )
            return pid, correction.pk
        finally:
            connections.close_all()

    path = reverse(f"accounts:fees_own_{surface}", args=[campaign.pk])
    reader, isolation = database_identity()
    committed = []
    with ThreadPoolExecutor(max_workers=1) as pool:
        def finish_write_before_read_is_consumed(execute, sql, params, many, context):
            result = execute(sql, params, many, context)
            if not committed and "SUM(" in sql and 'FROM "payments_receivableadjustment"' in sql:
                committed.append(pool.submit(change_payment_policy_and_revision).result(timeout=10))
            return result

        with CaptureQueriesContext(connection) as captured, connection.execute_wrapper(finish_write_before_read_is_consumed):
            response = own.get(path)

    assert isolation == "read committed"
    [(writer, correction_id)] = committed
    assert reader != writer
    assert response.status_code == 200
    statements = [query["sql"] for query in captured if 'FROM "fees_feepaymentpolicy"' in query["sql"]]
    assert len(statements) == 1
    assert all(f'FROM "{table}"' in statements[0] for table in (
        "fees_annualassessment", "fees_annualcorrection", "payments_receivableadjustment", "payments_allocationrelease",
    ))
    if surface == "detail":
        assert response.context["current"].pk == assessment.pk
        assert response.context["current"].colony_revision_id == initial_revision.pk
        assert response.context["open"] == "12,00 €" and response.context["payment_policy"] is None
        assert "Bankverbindung beim Kassenwart erfragen.".encode() in response.content
        assert b"Synthetisch neue Bankverbindung" not in response.content
    else:
        assert "Rekonstruktion-Original" in response.headers["Content-Disposition"]
        assert ("Völker", "10") in pdf_rows
        assert ("Offener Betrag beim Abruf", "12,00 €") in pdf_rows
        assert ("Bankverbindung", "Beim Kassenwart erfragen.") in pdf_rows
        assert not any(label in {"Empfänger", "IBAN"} for label, _ in pdf_rows)
    updated = own.get(reverse("accounts:fees_own_detail", args=[campaign.pk]))
    assert updated.context["current"].pk == correction_id
    assert updated.context["open"] == "0,00 €" and updated.context["payment_policy"] is None
    original_bytes = bytes(AssessmentDocument.objects.get(notice__revision=correction_id).content)
    download = own.get(reverse("accounts:fees_own_pdf", args=[campaign.pk]))
    assert download.content == original_bytes
    assert AnnualCorrection.objects.count() == Receivable.objects.count() == Allocation.objects.count() == 1
    assert FeePaymentPolicy.objects.count() == AssessmentDocument.objects.count() == 1
