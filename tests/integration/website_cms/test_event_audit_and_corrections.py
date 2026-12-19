from concurrent.futures import ThreadPoolExecutor
from datetime import time, timedelta
from http import HTTPStatus
from threading import Barrier
from uuid import uuid4

import pytest
from django.core import mail as test_mail
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import close_old_connections, connection, transaction
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from events import manual_delivery, selectors, series, services
from events.models import EventAudit, GuestRegistration, ManualNotice
from members.models import MembershipType
from notifications.models import OutboxMessage

from .helpers import account
from .test_event_services import event_for, request_for
from .test_own_profile import create_profile

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def pending_guest_notice(request, event, name="Gast Nachweis"):
    guest = services.confirm_guest(request, event.pk, uuid4(), name, allow_overbooking=True)
    return guest, ManualNotice.objects.get(event=event, guest=guest, kind="guest")


def documented_guest_notice(manager, client, *, days_ago=3):
    request = request_for(manager, client)
    event = event_for(request, capacity=10)
    guest, notice = pending_guest_notice(request, event, "Gast Dokumentiert")
    occasion = timezone.now() - timedelta(days=days_ago)
    ManualNotice.objects.filter(pk=notice.pk).update(occasion_at=occasion)
    services.record_manual_notice(
        request, notice.pk, method="phone", note="Telefonischer Nachweis",
        occurred_on=timezone.localtime(occasion).date(),
    )
    notice.refresh_from_db()
    return event, guest, notice


def task_counts(response):
    assert response.status_code == 200
    return {
        item["label"]: item["task_count"]
        for group in response.context["portal_groups"] for item in group["items"]
    }


def dashboard_tasks(response):
    return {
        item.title: item.task_count
        for section in response.context["dashboard_sections"]
        if section.title == "Offene Aufgaben" for item in section.items
    }


def expected_fields(notice):
    """Form fields carrying the notice state loaded from the page."""
    return {
        "expected_method": notice.method,
        "expected_note": notice.note,
        "expected_occurred_on": notice.occurred_on.isoformat(),
    }


def expected_args(notice):
    """Keyword args carrying the loaded notice state for a correction input."""
    return {
        "expected_method": notice.method,
        "expected_note": notice.note,
        "expected_occurred_on": notice.occurred_on,
    }


def correction_input(method, note, occurred_on, reason, expected=None):
    """Build the typed correction input from evidence plus the loaded state."""
    return services.ManualNoticeCorrection(
        method=method, note=note, occurred_on=occurred_on, reason=reason,
        **(expected or {}),
    )


def test_event_detail_shows_german_audit_and_hides_it_from_ordinary_members(local_cms):
    manager, client = account("audit-display-manager", PermissionCode.EVENTS_MANAGE,
                              PermissionCode.MEMBERS_READ)
    request = request_for(manager, client)
    event = event_for(request, capacity=5)
    services.set_capacity(request, event.pk, 6)
    writer, writer_member, writer_client = create_profile("audit-display-writer")
    services.register_self(request_for(writer, writer_client), event.pk)
    services.cancel_member(request, event.pk, writer_member.pk)
    path = reverse("events:detail", args=[event.pk])
    page = client.get(path)
    assert page.status_code == 200
    content = page.content.decode()
    assert "Änderungsprotokoll" in content
    assert "Termin angelegt" in content
    assert "Termin veröffentlicht" in content
    assert "Teilnahmeplätze geändert" in content
    assert "Anmeldung gespeichert" in content
    assert "Abmeldung gespeichert" in content
    assert "Vorher:" in content and "Nachher:" in content
    assert writer_member.display_name in content
    _, _, reader_client = create_profile("audit-display-reader")
    ordinary = reader_client.get(path)
    assert ordinary.status_code == 200
    ordinary_content = ordinary.content.decode()
    assert "Änderungsprotokoll" not in ordinary_content
    assert "Teilnahmeplätze geändert" not in ordinary_content


def test_event_audit_actor_labels_do_not_leak_foreign_account_emails(local_cms):
    manager, client = account("audit-label-manager", PermissionCode.EVENTS_MANAGE)
    other, _ = account("audit-label-other", PermissionCode.EVENTS_MANAGE)
    event = event_for(request_for(manager, client))
    EventAudit.objects.create(event=event, actor=other, action="capacity_changed", details={
        "capacity": {"before": 3, "after": 4},
    })
    page = client.get(reverse("events:detail", args=[event.pk]))
    content = page.content.decode()
    assert f"Konto #{other.pk}" in content
    assert other.email not in content


def test_event_audit_pagination_and_query_growth(local_cms):
    manager, client = account("audit-page-manager", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request)
    writer, _, writer_client = create_profile("audit-page-writer")
    services.register_self(request_for(writer, writer_client), event.pk)
    path = reverse("events:detail", args=[event.pk])
    with CaptureQueriesContext(connection) as small:
        first = client.get(path)
    assert first.status_code == 200
    initial_count = first.context["audit_page"].paginator.count
    EventAudit.objects.bulk_create([
        EventAudit(event=event, actor=manager, action="capacity_changed", details={
            "capacity": {"before": number, "after": number + 1},
        }) for number in range(28)
    ])
    with CaptureQueriesContext(connection) as large:
        page = client.get(path)
    assert page.status_code == 200
    assert page.context["audit_page"].paginator.count == initial_count + 28
    assert len(page.context["audit"]) == 20
    second = client.get(path, {"audit_page": 2})
    assert len(second.context["audit"]) == initial_count + 28 - 20
    assert len(large) <= len(small)


def test_series_detail_displays_scoped_series_audit(local_cms):
    manager, client = account("series-audit-manager", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    group = series.create_weekly(
        request, title="Original", start_date=timezone.localdate() + timedelta(days=14),
        start_time=time(10), end_time=time(11), audience="public", capacity=3, count=2,
    )
    rows = list(group.occurrences.order_by("series_position"))
    series.change_title(request, rows[0].pk, scope="future", title="Geändert")
    path = reverse("events:series_detail", args=[rows[0].pk])
    page = client.get(path)
    assert page.status_code == 200
    content = page.content.decode()
    assert "Änderungsprotokoll der Serie" in content
    assert "Serientitel geändert" in content
    assert "Original" in content and "Geändert" in content
    assert "Änderungsbereich" in content
    grant = DirectPermissionGrant.objects.get(user=manager, permission=PermissionCode.EVENTS_MANAGE)
    grant.scope_resource, grant.scope_id = "events", str(rows[0].pk)
    grant.save(update_fields=["scope_resource", "scope_id"])
    scoped = client.get(path)
    assert scoped.status_code == 200
    expected = EventAudit.objects.filter(event_id=rows[0].pk).count()
    assert scoped.context["audit_page"].paginator.count == expected
    _, outsider_client = account(
        "series-audit-outsider", PermissionCode.EVENTS_MANAGE, scope=("events", str(uuid4())),
    )
    assert outsider_client.get(path).status_code == 403


def test_manual_notice_correction_keeps_previous_audit_and_does_not_send(local_cms):
    manager, client = account("notice-correction", PermissionCode.EVENTS_MANAGE)
    event, _, notice = documented_guest_notice(manager, client)
    original_delivered_at = notice.delivered_at
    old_date = notice.occurred_on
    original_audit = EventAudit.objects.get(event=event, action="notice_delivered")
    original_audit_details = original_audit.details
    jobs_before = OutboxMessage.objects.count()
    path = reverse("events:manual_notices")
    page = client.get(path)
    assert page.status_code == 200
    content = page.content.decode()
    assert "Dokumentierte Nachweise" in content
    assert "Telefonischer Nachweis" in content
    assert "Gast Dokumentiert" in content
    new_date = timezone.localdate()
    data = {
        "action": "correct", "notice": notice.pk, "method": "post",
        "note": "Korrigierter schriftlicher Nachweis",
        "occurred_on": new_date.isoformat(), "reason": "Zustellweg verwechselt",
        **expected_fields(notice),
    }
    response = client.post(path, data)
    assert response.status_code == 302
    notice.refresh_from_db()
    assert notice.method == "post"
    assert notice.note == "Korrigierter schriftlicher Nachweis"
    assert notice.occurred_on == new_date and notice.occurred_on != old_date
    assert notice.delivered_by == manager and notice.delivered_at == original_delivered_at
    assert OutboxMessage.objects.count() == jobs_before
    assert len(test_mail.outbox) == 0
    correction = EventAudit.objects.get(event=event, action="notice_corrected")
    assert correction.actor == manager
    assert correction.details["reason"] == "Zustellweg verwechselt"
    assert correction.details["changes"]["method"] == {"before": "phone", "after": "post"}
    assert correction.details["changes"]["note"] == {
        "before": "Telefonischer Nachweis", "after": "Korrigierter schriftlicher Nachweis",
    }
    assert correction.details["changes"]["occurred_on"] == {
        "before": old_date.isoformat(), "after": new_date.isoformat(),
    }
    assert "recorded_at" in correction.details
    original_audit.refresh_from_db()
    assert original_audit.details == original_audit_details
    detail = client.get(reverse("events:detail", args=[event.pk]))
    detail_content = detail.content.decode()
    assert "Zustellnachweis korrigiert" in detail_content
    assert "Zustellweg verwechselt" in detail_content
    assert "Korrigierter schriftlicher Nachweis" in detail_content
    replay = client.post(path, data)
    assert replay.status_code == 302
    assert EventAudit.objects.filter(event=event, action="notice_corrected").count() == 1
    request = request_for(manager, client)
    with pytest.raises(ValidationError):
        services.correct_manual_notice(
            request, notice.pk, correction_input(
                "post", "Korrigierter schriftlicher Nachweis", new_date,
                "Anderer Grund ohne Wertänderung", expected_args(notice),
            ),
        )
    assert EventAudit.objects.filter(event=event, action="notice_corrected").count() == 1


def test_manual_notice_correction_rejects_invalid_states_values_and_dates(local_cms):
    manager, client = account("notice-correction-invalid", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=10)
    _, pending = pending_guest_notice(request, event, "Gast Offen")
    with pytest.raises(ValidationError):
        services.correct_manual_notice(
            request, pending.pk,
            correction_input("post", "Nachweis", timezone.localdate(), "Noch offen"),
        )
    ManualNotice.objects.filter(pk=pending.pk).update(state="superseded")
    with pytest.raises(ValidationError):
        services.correct_manual_notice(
            request, pending.pk,
            correction_input("post", "Nachweis", timezone.localdate(), "Bereits überholt"),
        )
    _, _, done = documented_guest_notice(manager, client)
    occasion_date = timezone.localtime(done.occasion_at or done.created_at).date()
    invalid_payloads = [
        {"method": "mail", "note": "Nachweis", "occurred_on": timezone.localdate(), "reason": "Grund"},
        {"method": "post", "note": "   ", "occurred_on": timezone.localdate(), "reason": "Grund"},
        {"method": "post", "note": "x" * 301, "occurred_on": timezone.localdate(), "reason": "Grund"},
        {"method": "post", "note": "Nachweis", "occurred_on": timezone.localdate(), "reason": " "},
        {"method": "post", "note": "Nachweis", "occurred_on": timezone.localdate(), "reason": "x" * 301},
        {"method": "post", "note": "Nachweis", "occurred_on": occasion_date - timedelta(days=1),
         "reason": "Grund"},
        {"method": "post", "note": "Nachweis", "occurred_on": timezone.localdate() + timedelta(days=1),
         "reason": "Grund"},
        {"method": "post", "note": "Nachweis", "occurred_on": "heute", "reason": "Grund"},
    ]
    for payload in invalid_payloads:
        with pytest.raises(ValidationError):
            services.correct_manual_notice(
                request, done.pk,
                correction_input(
                    payload["method"], payload["note"], payload["occurred_on"],
                    payload["reason"], expected_args(done),
                ),
            )
    assert not EventAudit.objects.filter(event=done.event, action="notice_corrected").exists()
    response = client.post(reverse("events:manual_notices"), {
        "action": "correct", "notice": done.pk, "method": "post", "note": "Nachweis",
        "occurred_on": (timezone.localdate() + timedelta(days=1)).isoformat(), "reason": "Grund",
        **expected_fields(done),
    })
    assert response.status_code == 400
    done.refresh_from_db()
    assert done.method == "phone"


def test_manual_notice_correction_enforces_rights_scope_audience_mfa_and_csrf(local_cms):
    manager, client = account("notice-correction-security", PermissionCode.EVENTS_MANAGE,
                              PermissionCode.EVENTS_READ_MEMBER)
    event, _, notice = documented_guest_notice(manager, client)
    path = reverse("events:manual_notices")
    data = {
        "action": "correct", "notice": notice.pk, "method": "post",
        "note": "Korrigierter Nachweis", "occurred_on": timezone.localdate().isoformat(),
        "reason": "Synthetische Korrektur", **expected_fields(notice),
    }
    strict = Client(enforce_csrf_checks=True)
    strict.force_login(manager)
    assert strict.post(path, data).status_code == 403
    no_role, no_role_client = account("notice-correction-no-role", PermissionCode.EVENTS_READ_MEMBER)
    assert no_role_client.post(path, data).status_code == 403
    with pytest.raises(PermissionDenied):
        services.correct_manual_notice(
            request_for(no_role, no_role_client), notice.pk,
            correction_input("post", "Korrigierter Nachweis", timezone.localdate(), "Kein Recht"),
        )
    other, other_client = account(
        "notice-correction-other-scope", PermissionCode.EVENTS_MANAGE, scope=("events", str(uuid4())),
    )
    assert other_client.post(path, data).status_code == 403
    with pytest.raises(PermissionDenied):
        services.correct_manual_notice(
            request_for(other, other_client), notice.pk,
            correction_input("post", "Korrigierter Nachweis", timezone.localdate(), "Falscher Scope"),
        )
    other_page = other_client.get(path)
    assert other_page.status_code == 200
    other_content = other_page.content.decode()
    assert "Telefonischer Nachweis" not in other_content
    assert "Gast Dokumentiert" not in other_content
    full, full_client = account("notice-correction-private", PermissionCode.EVENTS_MANAGE,
                                PermissionCode.EVENTS_READ_MEMBER)
    private_event = event_for(request_for(full, full_client), capacity=5, audience="member")
    full_request = request_for(full, full_client)
    _, private_notice = pending_guest_notice(full_request, private_event, "Privater Gast")
    services.record_manual_notice(
        full_request, private_notice.pk, method="phone", note="Vertraulicher Hinweis",
        occurred_on=timezone.localdate(),
    )
    limited, limited_client = account("notice-correction-limited", PermissionCode.EVENTS_MANAGE)
    limited_data = {**data, "notice": private_notice.pk}
    assert limited_client.get(path).status_code == 200
    assert "Vertraulicher Hinweis" not in limited_client.get(path).content.decode()
    assert "Privater Gast" not in limited_client.get(path).content.decode()
    assert limited_client.post(path, limited_data).status_code == 403
    with pytest.raises(PermissionDenied):
        services.correct_manual_notice(
            request_for(limited, limited_client), private_notice.pk,
            correction_input("post", "Korrigierter Nachweis", timezone.localdate(), "Falsche Zielgruppe"),
        )
    unverified_client = Client()
    unverified_client.force_login(manager)
    assert unverified_client.get(path).status_code == 403
    assert unverified_client.post(path, data).status_code == 403
    with pytest.raises(PermissionDenied):
        services.correct_manual_notice(
            request_for(manager, unverified_client), notice.pk,
            correction_input("post", "Korrigierter Nachweis", timezone.localdate(), "Ohne MFA"),
        )
    grant = DirectPermissionGrant.objects.get(user=manager, permission=PermissionCode.EVENTS_MANAGE)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert client.get(path).status_code == 403
    assert client.post(path, data).status_code == 403
    with pytest.raises(PermissionDenied):
        services.correct_manual_notice(
            request_for(manager, client), notice.pk,
            correction_input("post", "Korrigierter Nachweis", timezone.localdate(), "Widerrufen"),
        )
    notice.refresh_from_db()
    assert notice.method == "phone"
    assert not EventAudit.objects.filter(action="notice_corrected").exists()


def test_documented_notices_are_bounded_and_query_stable(local_cms):
    manager, client = account("notice-documented-pages", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=50)
    now = timezone.now()
    first_guest = GuestRegistration.objects.create(event=event, name="Gast 00", state="confirmed")
    ManualNotice.objects.create(
        event=event, guest=first_guest, kind="guest", state="done", delivered_by=manager,
        delivered_at=now, occurred_on=timezone.localdate(), method="phone", note="Nachweis 00",
    )
    path = reverse("events:manual_notices")
    with CaptureQueriesContext(connection) as small:
        page = client.get(path)
    assert page.status_code == 200
    assert page.context["documented_page"].paginator.count == 1
    guests = GuestRegistration.objects.bulk_create([
        GuestRegistration(event=event, name=f"Gast {number:02d}", state="confirmed")
        for number in range(1, 25)
    ])
    ManualNotice.objects.bulk_create([
        ManualNotice(
            event=event, guest=guest, kind="guest", state="done", delivered_by=manager,
            delivered_at=now, occurred_on=timezone.localdate(), method="post",
            note=f"Nachweis {number:02d}",
        ) for number, guest in enumerate(guests, 1)
    ])
    with CaptureQueriesContext(connection) as large:
        page = client.get(path)
    assert page.context["documented_page"].paginator.count == 25
    assert len(page.context["documented_page"]) == 20
    second = client.get(path, {"done_page": 2})
    assert len(second.context["documented_page"]) == 5
    assert len(large) <= len(small)


@pytest.mark.django_db(transaction=True)
def test_concurrent_correction_replay_creates_only_one_audit_entry(local_cms):
    MembershipType.objects.get_or_create(key="ORDINARY", defaults={"name": "Ordentlich"})
    manager, client = account("notice-correction-race", PermissionCode.EVENTS_MANAGE)
    event, _, notice = documented_guest_notice(manager, client)
    requests = [request_for(manager, client), request_for(manager, client)]
    barrier = Barrier(2)
    today = timezone.localdate()

    def run(index):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            return services.correct_manual_notice(
                requests[index], notice.pk,
                correction_input("post", "Parallel korrigiert", today,
                                 "Abgestimmte Korrektur", expected_args(notice)),
            ).method
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, range(2)))
    assert results == ["post", "post"]
    assert EventAudit.objects.filter(event=event, action="notice_corrected").count() == 1
    notice.refresh_from_db()
    assert notice.method == "post" and notice.note == "Parallel korrigiert"


def test_event_delivery_task_visibility_scope_mfa_revocation_and_completion(local_cms):
    manager, client = account("event-task-manager", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=50)
    _, first = pending_guest_notice(request, event, "Gast Aufgabe Eins")
    second_event = event_for(request, capacity=50)
    _, second = pending_guest_notice(request, second_event, "Gast Aufgabe Zwei")
    home = reverse("accounts:home")
    page = client.get(home)
    assert task_counts(page)["Terminbenachrichtigungen"] == 2
    assert dashboard_tasks(page)["Offene Terminbenachrichtigungen"] == 2
    assert page.context["portal_task_total"] == 2
    assert reverse("events:manual_notices") in page.content.decode()
    scoped, scoped_client = account(
        "event-task-scoped", PermissionCode.EVENTS_MANAGE, scope=("events", str(event.pk)),
    )
    scoped_page = scoped_client.get(home)
    assert task_counts(scoped_page)["Terminbenachrichtigungen"] == 1
    assert dashboard_tasks(scoped_page)["Offene Terminbenachrichtigungen"] == 1
    scoped_request = request_for(scoped, scoped_client)
    services.record_manual_notice(
        scoped_request, first.pk, method="phone", note="Erledigt", occurred_on=timezone.localdate(),
    )
    page = client.get(home)
    assert task_counts(page)["Terminbenachrichtigungen"] == 1
    assert dashboard_tasks(page)["Offene Terminbenachrichtigungen"] == 1
    services.record_manual_notice(
        request, second.pk, method="phone", note="Erledigt", occurred_on=timezone.localdate(),
    )
    page = client.get(home)
    assert dashboard_tasks(page) == {}
    assert task_counts(page).get("Terminbenachrichtigungen", 0) == 0
    assert page.context["portal_task_total"] == 0
    assert b'class="portal-task-count"' not in page.content
    board_manager, board_client = account(
        "event-task-board", PermissionCode.EVENTS_MANAGE, PermissionCode.EVENTS_READ_BOARD,
    )
    board_event = event_for(request_for(board_manager, board_client), capacity=10, audience="board")
    pending_guest_notice(request_for(board_manager, board_client), board_event, "Gast Vorstand")
    hidden = client.get(home)
    assert task_counts(hidden).get("Terminbenachrichtigungen", 0) == 0
    board_page = board_client.get(home)
    assert task_counts(board_page)["Terminbenachrichtigungen"] == 1
    _, no_mfa_client = account("event-task-no-mfa", PermissionCode.EVENTS_MANAGE, verified=False)
    assert no_mfa_client.get(home).status_code == 302
    grant = DirectPermissionGrant.objects.get(user=manager, permission=PermissionCode.EVENTS_MANAGE)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    page = client.get(home)
    assert task_counts(page).get("Terminbenachrichtigungen", 0) == 0
    assert reverse("events:manual_notices") not in page.content.decode()


def test_event_delivery_task_query_growth(local_cms):
    manager, client = account("event-task-queries", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=50)
    pending_guest_notice(request, event, "Gast Abfrage 00")
    home = reverse("accounts:home")
    with CaptureQueriesContext(connection) as small:
        page = client.get(home)
    assert dashboard_tasks(page)["Offene Terminbenachrichtigungen"] == 1
    for number in range(1, 21):
        pending_guest_notice(request, event, f"Gast Abfrage {number:02d}")
    with CaptureQueriesContext(connection) as large:
        grown_page = client.get(home)
    assert dashboard_tasks(grown_page)["Offene Terminbenachrichtigungen"] == 21
    assert len(large) <= len(small) + 1


def test_event_calendar_navigation_respects_permissions_mfa_and_revocation(local_cms):
    manager, client = account("event-nav-manager", PermissionCode.EVENTS_MANAGE)
    home = reverse("accounts:home")
    content = client.get(home).content.decode()
    assert reverse("events:calendar") in content
    assert reverse("events:manual_notices") in content
    _, ordinary_client = account("event-nav-ordinary")
    ordinary_content = ordinary_client.get(home).content.decode()
    assert reverse("events:calendar") not in ordinary_content
    assert reverse("events:manual_notices") not in ordinary_content
    _, no_mfa_client = account("event-nav-no-mfa", PermissionCode.EVENTS_MANAGE, verified=False)
    assert no_mfa_client.get(home).status_code == 302
    grant = DirectPermissionGrant.objects.get(user=manager, permission=PermissionCode.EVENTS_MANAGE)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    revoked_content = client.get(home).content.decode()
    assert reverse("events:calendar") not in revoked_content
    assert reverse("events:manual_notices") not in revoked_content


def test_audit_hides_board_era_history_for_non_board_manager(local_cms):
    creator, creator_client = account(
        "audit-board-history", PermissionCode.EVENTS_MANAGE, PermissionCode.EVENTS_READ_BOARD,
    )
    request = request_for(creator, creator_client)
    group = series.create_weekly(
        request, title="Vorstandsbudget", start_date=timezone.localdate() + timedelta(days=14),
        start_time=time(10), end_time=time(11), audience="board", capacity=3, count=1,
    )
    row = group.occurrences.get()
    series.change(request, row.pk, scope="single", title="Öffentlicher Termin", audience="public")
    path = reverse("events:detail", args=[row.pk])
    # A non-board manager sees no board-era titles, labels or deltas at all.
    _, plain_client = account("audit-board-plain", PermissionCode.EVENTS_MANAGE)
    plain_content = plain_client.get(path).content.decode()
    assert "Vorstandsbudget" not in plain_content
    assert "Termin angelegt" not in plain_content
    assert "Terminserie zugeordnet" not in plain_content
    assert "Serientermin geändert" not in plain_content
    assert "Vorstand" not in plain_content
    assert "Öffentlicher Termin" in plain_content
    # The board-authorized creator still sees the full board-era history.
    creator_content = creator_client.get(path).content.decode()
    assert "Vorstandsbudget" in creator_content
    assert "Vorstand" in creator_content


def test_audit_hides_member_era_history_for_non_member_manager(local_cms):
    creator, creator_client = account(
        "audit-member-history", PermissionCode.EVENTS_MANAGE, PermissionCode.EVENTS_READ_MEMBER,
    )
    request = request_for(creator, creator_client)
    group = series.create_weekly(
        request, title="Mitgliederrundbrief", start_date=timezone.localdate() + timedelta(days=14),
        start_time=time(10), end_time=time(11), audience="member", capacity=3, count=1,
    )
    row = group.occurrences.get()
    series.change(request, row.pk, scope="single", title="Öffentlicher Termin", audience="public")
    path = reverse("events:detail", args=[row.pk])
    # A manager with only events.manage sees no member-era history.
    _, plain_client = account("audit-member-plain", PermissionCode.EVENTS_MANAGE)
    plain_content = plain_client.get(path).content.decode()
    assert "Mitgliederrundbrief" not in plain_content
    assert "Termin angelegt" not in plain_content
    # A member-read manager still sees the member-era history.
    _, member_client = account(
        "audit-member-read", PermissionCode.EVENTS_MANAGE, PermissionCode.EVENTS_READ_MEMBER,
    )
    member_content = member_client.get(path).content.decode()
    assert "Mitgliederrundbrief" in member_content


def test_manual_notice_correction_conflicts_on_stale_expected_values(local_cms):
    manager, client = account("notice-correction-conflict", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=10)
    _, notice = pending_guest_notice(request, event, "Gast Konflikt")
    occasion = timezone.now() - timedelta(days=3)
    ManualNotice.objects.filter(pk=notice.pk).update(occasion_at=occasion)
    services.record_manual_notice(
        request, notice.pk, method="phone", note="Erster Nachweis",
        occurred_on=timezone.localtime(occasion).date(),
    )
    # Another correction changes the notice; a stale correction must conflict.
    notice.refresh_from_db()
    services.correct_manual_notice(
        request, notice.pk,
        correction_input("post", "Zweiter Nachweis", timezone.localdate(),
                         "Erste Korrektur", expected_args(notice)),
    )
    with pytest.raises(ValidationError):
        services.correct_manual_notice(
            request, notice.pk,
            correction_input("phone", "Veraltet", timezone.localdate(), "Veraltete Korrektur", {
                "expected_method": "phone", "expected_note": "Erster Nachweis",
                "expected_occurred_on": timezone.localtime(occasion).date(),
            }),
        )
    notice.refresh_from_db()
    assert notice.method == "post" and notice.note == "Zweiter Nachweis"
    assert EventAudit.objects.filter(event=event, action="notice_corrected").count() == 1


def test_manual_notice_correction_requires_expected_values(local_cms):
    manager, client = account("notice-correction-expected", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    event = event_for(request, capacity=10)
    _, notice = pending_guest_notice(request, event, "Gast Erwartet")
    occasion = timezone.now() - timedelta(days=3)
    ManualNotice.objects.filter(pk=notice.pk).update(occasion_at=occasion)
    services.record_manual_notice(
        request, notice.pk, method="phone", note="Erster Nachweis",
        occurred_on=timezone.localtime(occasion).date(),
    )
    # Missing expected values fail closed instead of silently overwriting.
    with pytest.raises(ValidationError):
        services.correct_manual_notice(
            request, notice.pk,
            correction_input("post", "Ohne erwarteten Stand", timezone.localdate(),
                             "Kein erwarteter Stand"),
        )
    notice.refresh_from_db()
    assert notice.method == "phone" and notice.note == "Erster Nachweis"
    # The form rejects a POST without the expected fields (required).
    path = reverse("events:manual_notices")
    response = client.post(path, {
        "action": "correct", "notice": notice.pk, "method": "post",
        "note": "Ohne erwarteten Stand", "occurred_on": timezone.localdate().isoformat(),
        "reason": "Kein erwarteter Stand",
    })
    assert response.status_code == HTTPStatus.BAD_REQUEST
    notice.refresh_from_db()
    assert notice.method == "phone"


@pytest.mark.parametrize("audience", ["board", "member"])
@pytest.mark.django_db(transaction=True)
def test_history_rechecks_each_occurrence_in_output_snapshot(local_cms, audience):
    MembershipType.objects.get_or_create(key="ORDINARY", defaults={"name": "Ordentlich"})
    owner, client = account("history-owner", PermissionCode.EVENTS_MANAGE,
                            PermissionCode.EVENTS_READ_BOARD, PermissionCode.MEMBERS_READ)
    manager, limited = account("history-limited", PermissionCode.EVENTS_MANAGE, PermissionCode.MEMBERS_READ)
    request = request_for(owner, client)
    read = request_for(manager, limited)
    group = series.create_weekly(
        request, title="Allgemein", start_date=timezone.localdate() + timedelta(days=14),
        start_time=time(10), end_time=time(11), audience="public", capacity=4, count=2,
    )
    event, other = group.occurrences.order_by("series_position")
    services.publish_event(request, event.pk)
    _, member, _ = create_profile("historical-name")

    def switch_audience():
        close_old_connections()
        try:
            with transaction.atomic():
                series.change(request, event.pk, scope="single", title="Intern", audience=audience)
                guest, notice = pending_guest_notice(request, event, "Geschützter Gast")
                services.record_manual_notice(request, notice.pk, method="phone", note="Geschützter Nachweis",
                                              occurred_on=timezone.localdate())
                services.confirm_member(request, event.pk, member.pk)
                services.cancel_member(request, event.pk, member.pk)
                services.cancel_guest(request, event.pk, guest.pk)
                series.change(request, event.pk, scope="single", title="Wieder offen", audience="public")
                EventAudit.objects.filter(event=event).update(created_at=timezone.now())
                return notice.pk
        finally:
            close_old_connections()

    # A writer commits a complete public/private/public cycle between pagination
    # count and page evaluation. No historical grant may carry over from count.
    with ThreadPoolExecutor(max_workers=1) as pool, transaction.atomic():
        rows = selectors.event_audit_queryset(read, series_id=group.pk)
        done = manual_delivery.documented(read)
        assert rows.filter(event=event).count() > 0
        assert not done.exists()
        key = pool.submit(switch_audience).result(timeout=15)
        assert {row.event_id for row in rows} == {other.pk}
        assert not list(done)
    for path in (reverse("events:detail", args=[event.pk]), reverse("events:series_detail", args=[event.pk]),
                 reverse("events:manual_notices")):
        page = limited.get(path)
        assert page.status_code == HTTPStatus.OK
        for secret in ("Geschützter Gast", "Geschützter Nachweis", member.display_name):
            assert secret not in page.content.decode()
    notice = ManualNotice.objects.get(pk=key)
    assert manual_delivery.documented(request).filter(pk=key).exists()
    assert selectors.event_audit_queryset(request, event=event).count() == event.audit.count()
    with pytest.raises(PermissionDenied):
        services.correct_manual_notice(
            read, key,
            correction_input("post", "Neu", timezone.localdate(), "Unzulässig", expected_args(notice)),
        )
    assert limited.post(reverse("events:manual_notices"), {
        "action": "correct", "notice": key, "method": "post", "note": "Neu",
        "occurred_on": timezone.localdate().isoformat(), "reason": "Unzulässig", **expected_fields(notice),
    }).status_code == HTTPStatus.FORBIDDEN
    assert not event.audit.filter(action="notice_corrected").exists()


def test_incomplete_or_discontinuous_history_denies_all_evidence(local_cms):
    owner, client = account("history-broken", PermissionCode.EVENTS_MANAGE, PermissionCode.EVENTS_READ_BOARD)
    request = request_for(owner, client)
    group = series.create_weekly(
        request, title="Vertraulich", start_date=timezone.localdate() + timedelta(days=14),
        start_time=time(10), end_time=time(11), audience="board", capacity=3, count=1,
    )
    event = group.occurrences.get()
    services.publish_event(request, event.pk)
    _, notice = pending_guest_notice(request, event)
    services.record_manual_notice(request, notice.pk, method="phone", note="Vertraulich",
                                  occurred_on=timezone.localdate())
    series.change(request, event.pk, scope="single", title="Offen", audience="public")
    change = event.audit.get(action="series_changed")
    for broken in (
        {**change.details, "unchanged_audience": "board"},
        {**change.details, "audience": "public"},
        {"changes": None}, {"changes": ["audience"]}, {"changes": {"audience": {"before": "board"}}},
        {"changes": {"audience": {"after": "public"}}},
        {"changes": {"audience": {"before": "member", "after": "public"}}},
        {"changes": {"audience": {"before": "board", "after": "other"}}},
        {"changes": {"audience": {"before": "board", "after": "member"}}},
    ):
        event.audit.filter(pk=change.pk).update(details=broken)
        assert not selectors.event_audit_queryset(request, series_id=group.pk).exists()
        assert not manual_delivery.documented(request).exists()
        with pytest.raises(PermissionDenied):
            services.correct_manual_notice(
                request, notice.pk,
                correction_input("post", "Neu", timezone.localdate(), "Unklar"),
            )
    event.audit.filter(pk=change.pk).update(details=change.details)
    created = event.audit.get(action="created").details
    for broken in ({}, {**created, "changes": {}}, {**created, "unchanged_audience": "board"}):
        event.audit.filter(action="created").update(details=broken)
        assert not selectors.event_audit_queryset(request, event=event).exists()
