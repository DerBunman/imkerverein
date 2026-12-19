from concurrent.futures import ThreadPoolExecutor
from datetime import date, time, timedelta
from http import HTTPStatus
from threading import Barrier

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import close_old_connections
from django.test import RequestFactory
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from events import series, services
from events.local_time import BERLIN
from events.models import Event, EventAudit, EventSeries, ManualNotice, Registration
from notifications import outbox
from notifications.models import OutboxMessage

from .helpers import account
from .test_event_services import verify_email
from .test_own_profile import create_profile

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def request_for(user, client):
    request = RequestFactory().post("/")
    request.user = user
    request.session = client.session
    return request


def last_sunday(year, month):
    last = date(year, month + 1, 1) - timedelta(days=1)
    return last - timedelta(days=(last.weekday() + 1) % 7)


def test_recurrence_frequencies_and_invalid_dates_are_explicit():
    assert series._dates(date(2030, 1, 15), frequency="daily", count=3, until=None) == [
        date(2030, 1, 15), date(2030, 1, 16), date(2030, 1, 17),
    ]
    assert series._dates(date(2030, 1, 15), frequency="monthly", count=3, until=None) == [
        date(2030, 1, 15), date(2030, 2, 15), date(2030, 3, 15),
    ]
    assert series._dates(date(2030, 1, 15), frequency="yearly", count=None, until=date(2032, 1, 15)) == [
        date(2030, 1, 15), date(2031, 1, 15), date(2032, 1, 15),
    ]
    assert series._dates(date(2032, 1, 31), frequency="monthly", count=3, until=None) == [
        date(2032, 1, 31), date(2032, 2, 29), date(2032, 3, 31),
    ]
    assert series._dates(date(2030, 1, 31), frequency="monthly", count=None, until=date(2030, 3, 31)) == [
        date(2030, 1, 31), date(2030, 2, 28), date(2030, 3, 31),
    ]
    assert series._dates(date(2032, 2, 29), frequency="yearly", count=5, until=None) == [
        date(2032, 2, 29), date(2033, 2, 28), date(2034, 2, 28), date(2035, 2, 28), date(2036, 2, 29),
    ]
    assert series._dates(date(2030, 1, 31), frequency="monthly", count=None, until=date(2030, 1, 31)) == [
        date(2030, 1, 31),
    ]


def test_weekly_dst_wall_time_and_gap_are_atomic(local_cms):
    actor, client = account("series-dst", PermissionCode.EVENTS_MANAGE)
    request = request_for(actor, client)
    day = last_sunday(timezone.localdate().year + 1, 3)
    group = series.create_weekly(
        request, title="Imkertreff", start_date=day - timedelta(days=7), start_time=time(10),
        end_time=time(11), audience="public", capacity=4, count=3,
    )
    rows = list(group.occurrences.order_by("series_position"))
    assert len(rows) == 3
    assert [row.starts_at.astimezone(BERLIN).hour for row in rows] == [10, 10, 10]
    assert rows[0].starts_at.hour == 9 and rows[1].starts_at.hour == 8
    with pytest.raises(ValidationError):
        series.create_weekly(
            request, title="Ungültig", start_date=day, start_time=time(2, 30),
            end_time=time(4), audience="public", capacity=4, count=2,
        )
    assert EventSeries.objects.count() == 1
    assert not Event.objects.filter(title="Ungültig").exists()


def test_future_scope_preserves_past_ids_and_history(local_cms):
    actor, client = account("series-history", PermissionCode.EVENTS_MANAGE)
    request = request_for(actor, client)
    start = timezone.localdate() + timedelta(days=14)
    group = series.create_weekly(
        request, title="Vorher", start_date=start, start_time=time(10), end_time=time(11),
        audience="public", capacity=4, count=3,
    )
    rows = list(group.occurrences.order_by("series_position"))
    ids = [row.pk for row in rows]
    Event.objects.filter(pk=rows[0].pk).update(
        starts_at=timezone.now() - timedelta(days=2), ends_at=timezone.now() - timedelta(days=2, hours=-1),
    )
    series.change_title(request, rows[1].pk, scope="following", title="Nachher")
    current = list(group.occurrences.order_by("series_position"))
    assert [item.pk for item in current] == ids
    assert [item.title for item in current] == ["Vorher", "Nachher", "Nachher"]
    assert EventAudit.objects.filter(event__series=group, action="series_title_changed").count() == 2
    grant = DirectPermissionGrant.objects.get(user=actor, permission=PermissionCode.EVENTS_MANAGE)
    grant.scope_resource, grant.scope_id = "events", str(rows[1].pk)
    grant.save(update_fields=["scope_resource", "scope_id"])
    with pytest.raises(PermissionDenied):
        series.change_title(request, rows[1].pk, scope="following", title="Unzulässig")
    assert list(group.occurrences.order_by("series_position").values_list("title", flat=True)) == [
        "Vorher", "Nachher", "Nachher",
    ]


def test_autumn_fold_needs_explicit_choice_and_limit_never_truncates(local_cms):
    actor, client = account("series-fold", PermissionCode.EVENTS_MANAGE)
    request = request_for(actor, client)
    day = last_sunday(timezone.localdate().year + 1, 10)
    params = dict(title="Zeitwechsel", start_date=day, start_time=time(2, 30), end_time=time(4),
                  audience="public", capacity=4, count=1)
    with pytest.raises(ValidationError):
        series.create_weekly(request, **params)
    group = series.create_weekly(request, **params, start_occurrence="later")
    assert group.occurrences.get().starts_at.hour == 1
    with pytest.raises(ValidationError):
        series.create_weekly(request, **{**params, "count": 101}, start_occurrence="later")
    assert EventSeries.objects.count() == 1


def test_scopes_and_series_cancellation_preserve_occurrences(local_cms):
    actor, client = account("series-actions", PermissionCode.EVENTS_MANAGE)
    request = request_for(actor, client)
    group = series.create_weekly(
        request, title="Original", start_date=timezone.localdate() + timedelta(days=14),
        start_time=time(10), end_time=time(11), audience="public", capacity=4, count=3,
    )
    rows = list(group.occurrences.order_by("series_position"))
    series.change_title(request, rows[1].pk, scope="single", title="Einzeltermin")
    assert list(group.occurrences.order_by("series_position").values_list("title", flat=True)) == [
        "Original", "Einzeltermin", "Original",
    ]
    series.change_title(request, rows[0].pk, scope="future", title="Gemeinsam")
    assert set(group.occurrences.values_list("title", flat=True)) == {"Gemeinsam"}
    for row in rows:
        services.publish_event(request, row.pk)
    user, member, member_client = create_profile("series-action-member")
    services.register_self(request_for(user, member_client), rows[1].pk)
    series.cancel(request, rows[1].pk, scope="following")
    assert list(group.occurrences.order_by("series_position").values_list("cancelled", flat=True)) == [
        False, True, True,
    ]
    assert ManualNotice.objects.filter(registration__member=member, kind="cancellation").count() == 1
    before = EventAudit.objects.count()
    series.cancel(request, rows[1].pk, scope="following")
    assert EventAudit.objects.count() == before


@pytest.mark.django_db(transaction=True)
def test_series_cancel_and_title_race_is_serialized(local_cms):
    actor, client = account("series-race", PermissionCode.EVENTS_MANAGE)
    request = request_for(actor, client)
    group = series.create_weekly(
        request, title="Original", start_date=timezone.localdate() + timedelta(days=14),
        start_time=time(10), end_time=time(11), audience="public", capacity=4, count=2,
    )
    rows = list(group.occurrences.order_by("series_position"))
    for row in rows:
        services.publish_event(request, row.pk)
    barrier = Barrier(2)

    def run(action):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            if action == "cancel":
                series.cancel(request, rows[0].pk, scope="future")
            else:
                try:
                    series.change_title(request, rows[0].pk, scope="future", title="Korrigiert")
                except ValidationError:
                    return "cancelled_first"
            return "ok"
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, ["cancel", "change"]))
    assert results[0] == "ok"
    assert set(group.occurrences.values_list("cancelled", flat=True)) == {True}
    assert len(set(group.occurrences.values_list("title", flat=True))) == 1


def test_series_change_times_audience_and_notify_existing_participants(local_cms):
    actor, client = account("series-edit", PermissionCode.EVENTS_MANAGE, PermissionCode.EVENTS_READ_MEMBER)
    request = request_for(actor, client)
    day = last_sunday(timezone.localdate().year + 1, 3)
    group = series.create_weekly(
        request, title="Vorher", start_date=day - timedelta(days=7), start_time=time(10),
        end_time=time(11), audience="public", capacity=4, count=2,
    )
    rows = list(group.occurrences.order_by("series_position"))
    for row in rows:
        services.publish_event(request, row.pk)
    user, member, member_client = create_profile("series-edit-recipient")
    verify_email(user)
    services.register_self(request_for(user, member_client), rows[1].pk)
    first_ids = [item.pk for item in rows]
    series.change(request, rows[0].pk, scope="future", title="Nachher", start_time=time(12),
                  end_time=time(13), capacity=5)
    updated = list(group.occurrences.order_by("series_position"))
    assert [item.pk for item in updated] == first_ids
    assert [item.starts_at.astimezone(BERLIN).hour for item in updated] == [12, 12]
    assert [item.starts_at.hour for item in updated] == [11, 10]
    assert all(item.revision == 1 and item.capacity == 5 for item in updated)
    job = OutboxMessage.objects.get(kind="event_change")
    assert outbox.delivery_allowed(job, outbox.decode(job))
    audit = EventAudit.objects.get(event=updated[1], action="series_changed")
    assert audit.details["changes"]["title"] == {"before": "Vorher", "after": "Nachher"}
    series.change(request, rows[1].pk, scope="single", title="Geschützt", audience="member")
    assert not outbox.delivery_allowed(job, outbox.decode(job))
    assert ManualNotice.objects.filter(registration__member=member, kind="change", state="pending").exists()
    assert Registration.objects.get(event=rows[1], member=member).state == "confirmed"


def test_series_time_gap_and_new_audience_right_fail_atomically(local_cms):
    actor, client = account("series-edit-denied", PermissionCode.EVENTS_MANAGE)
    request = request_for(actor, client)
    day = last_sunday(timezone.localdate().year + 1, 3)
    group = series.create_weekly(
        request, title="Original", start_date=day - timedelta(days=7), start_time=time(10),
        end_time=time(11), audience="public", capacity=4, count=2,
    )
    first = group.occurrences.order_by("series_position").first()
    with pytest.raises(ValidationError):
        series.change(request, first.pk, scope="future", title="Fehler", start_time=time(2, 30))
    assert set(group.occurrences.values_list("title", flat=True)) == {"Original"}
    with pytest.raises(PermissionDenied):
        series.change(request, first.pk, scope="future", title="Geheim", audience="board")
    assert set(group.occurrences.values_list("audience", flat=True)) == {"public"}


def test_series_ui_create_change_publish_and_stale_guard(local_cms):
    manager, client = account("series-ui", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    start = timezone.localdate() + timedelta(days=14)
    response = client.post(reverse("events:create_series"), {
        "title": "Testserie", "date": str(start), "start": "10:00", "end": "11:00",
        "audience": "public", "capacity": "3", "frequency": "daily", "count": "3", "until": "",
    })
    assert response.status_code == 302
    group = EventSeries.objects.get()
    rows = list(group.occurrences.order_by("series_position"))
    assert len(rows) == 3 and group.frequency == "daily"
    path = response.url
    revision = series.series_audit_revision(request, group.pk)
    assert client.post(path, {
        "action": "change", "scope": "following", "title": "Korrigiert",
        "day_shift": "0", "expected_audit": str(revision), "confirm": "on",
    }).status_code == 302
    assert set(group.occurrences.values_list("title", flat=True)) == {"Korrigiert"}
    assert client.post(path, {
        "action": "publish", "scope": "future", "expected_audit": str(revision), "confirm": "on",
    }).status_code == 400
    revision = series.series_audit_revision(request, group.pk)
    assert client.post(path, {
        "action": "publish", "scope": "future", "expected_audit": str(revision), "confirm": "on",
    }).status_code == 302
    assert group.occurrences.filter(published=True).count() == 3


def test_series_revision_only_uses_visible_occurrences(local_cms):
    manager, client = account("series-visible-revision", PermissionCode.EVENTS_MANAGE)
    privileged, privileged_client = account(
        "series-hidden-revision", PermissionCode.EVENTS_MANAGE, PermissionCode.EVENTS_READ_BOARD,
    )
    request = request_for(manager, client)
    privileged_request = request_for(privileged, privileged_client)
    group = series.create_weekly(
        request, title="Öffentlich", start_date=timezone.localdate() + timedelta(days=14),
        start_time=time(10), end_time=time(11), audience="public", capacity=3, count=2,
    )
    visible, hidden = list(group.occurrences.order_by("series_position"))
    series.change(
        privileged_request, hidden.pk, scope="single", title="Interner Titel",
        audience="board",
    )
    path = reverse("events:series_detail", args=[visible.pk])
    token = series.series_audit_revision(request, group.pk, event_id=visible.pk)
    response = client.get(path)
    assert response.status_code == HTTPStatus.OK
    assert response.context["change_form"]["expected_audit"].value() == token
    assert "Interner Titel" not in response.content.decode()
    hidden_max = EventAudit.objects.filter(event=hidden).order_by("-pk").first().pk
    assert hidden_max > token
    # A later change to a hidden occurrence does not alter the visible token
    # or invalidate the already displayed form for the visible occurrence.
    series.change(
        privileged_request, hidden.pk, scope="single", title="Intern geändert",
    )
    assert series.series_audit_revision(request, group.pk, event_id=visible.pk) == token
    assert client.post(path, {
        "action": "change", "scope": "single", "title": "Sichtbar geändert",
        "day_shift": "0", "expected_audit": str(token), "confirm": "on",
    }).status_code == HTTPStatus.FOUND
    visible.refresh_from_db()
    hidden.refresh_from_db()
    assert visible.title == "Sichtbar geändert"
    assert hidden.title == "Intern geändert"


def test_series_revision_ignores_unrelated_visible_change_but_rejects_target(local_cms):
    manager, client = account("series-target-revision", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    group = series.create_weekly(
        request, title="Serie", start_date=timezone.localdate() + timedelta(days=14),
        start_time=time(10), end_time=time(11), audience="public", capacity=3, count=3,
    )
    target, other, unrelated = list(group.occurrences.order_by("series_position"))
    path = reverse("events:series_detail", args=[target.pk])
    token = series.series_audit_revision(request, group.pk, event_id=target.pk)
    # A visible occurrence outside the chosen single target does not stale it.
    series.change(request, unrelated.pk, scope="single", title="Anderer Termin")
    assert client.post(path, {
        "action": "change", "scope": "single", "title": "Nur Ziel",
        "day_shift": "0", "expected_audit": str(token), "confirm": "on",
    }).status_code == HTTPStatus.FOUND
    target.refresh_from_db()
    assert target.title == "Nur Ziel"
    # Within the target scope a newer audit still fails closed as stale.
    token = series.series_audit_revision(request, group.pk, event_id=target.pk)
    series.change(request, other.pk, scope="single", title="Zwischenänderung")
    response = client.post(path, {
        "action": "change", "scope": "following", "title": "Überschreibt nicht",
        "day_shift": "0", "expected_audit": str(token), "confirm": "on",
    })
    assert response.status_code == HTTPStatus.BAD_REQUEST
    assert Event.objects.get(pk=target.pk).title == "Nur Ziel"
    assert Event.objects.get(pk=other.pk).title == "Zwischenänderung"


def test_series_historical_scope_read_only_and_target_fail_closed(local_cms):
    manager, client = account("series-history-scope", PermissionCode.EVENTS_MANAGE)
    privileged, privileged_client = account(
        "series-history-scope-privileged", PermissionCode.EVENTS_MANAGE,
        PermissionCode.EVENTS_READ_BOARD,
    )
    request = request_for(manager, client)
    privileged_request = request_for(privileged, privileged_client)
    group = series.create_weekly(
        request, title="Start", start_date=timezone.localdate() + timedelta(days=14),
        start_time=time(10), end_time=time(11), audience="public", capacity=3, count=2,
    )
    visible, hidden_history = list(group.occurrences.order_by("series_position"))
    for title, audience in (("Vorstand intern", "board"), ("Wieder öffentlich", "public")):
        series.change(
            privileged_request, hidden_history.pk, scope="single", title=title, audience=audience,
        )
    path = reverse("events:series_detail", args=[visible.pk])
    hidden_path = reverse("events:series_detail", args=[hidden_history.pk])
    response = client.get(path)
    assert response.status_code == HTTPStatus.OK
    token = response.context["change_form"]["expected_audit"].value()
    # The currently public occurrence stays visible as a read-only page, but
    # neither its hidden history nor its actions are exposed.
    hidden_page = client.get(hidden_path)
    assert hidden_page.status_code == HTTPStatus.OK
    assert hidden_page.context["can_edit_series"] is False
    hidden_content = hidden_page.content.decode()
    assert "Serienänderungen nicht verfügbar" in hidden_content
    assert "Änderung speichern" not in hidden_content
    assert client.post(hidden_path, {
        "action": "change", "scope": "single", "title": "Unzulässig",
        "day_shift": "0", "expected_audit": "0", "confirm": "on",
    }).status_code == HTTPStatus.FORBIDDEN
    # A future scope reaching the history-protected occurrence fails closed,
    # while the single visible occurrence remains editable.
    response = client.post(path, {
        "action": "change", "scope": "future", "title": "Zu weit",
        "day_shift": "0", "expected_audit": str(token), "confirm": "on",
    })
    assert response.status_code == HTTPStatus.FORBIDDEN
    assert set(group.occurrences.values_list("title", flat=True)) == {
        "Start", "Wieder öffentlich",
    }
    assert client.post(path, {
        "action": "change", "scope": "single", "title": "Sichtbar zulässig",
        "day_shift": "0", "expected_audit": str(token), "confirm": "on",
    }).status_code == HTTPStatus.FOUND


@pytest.mark.django_db(transaction=True)
def test_series_concurrent_hidden_change_keeps_visible_form_valid(local_cms):
    manager, client = account("series-race-visible", PermissionCode.EVENTS_MANAGE)
    privileged, privileged_client = account(
        "series-race-hidden", PermissionCode.EVENTS_MANAGE, PermissionCode.EVENTS_READ_BOARD,
    )
    request = request_for(manager, client)
    privileged_request = request_for(privileged, privileged_client)
    group = series.create_weekly(
        request, title="Serie", start_date=timezone.localdate() + timedelta(days=14),
        start_time=time(10), end_time=time(11), audience="public", capacity=3, count=2,
    )
    visible, hidden = list(group.occurrences.order_by("series_position"))
    series.change(privileged_request, hidden.pk, scope="single", title="Intern", audience="board")
    token = series.series_audit_revision(request, group.pk, event_id=visible.pk)
    barrier = Barrier(2)

    def run(change_request, event_id, title, expected):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            series.change(change_request, event_id, scope="single", title=title,
                          expected_audit=expected)
            return "ok"
        except ValidationError:
            return "stale"
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda args: run(*args), [
            (request, visible.pk, "Sichtbar", token),
            (privileged_request, hidden.pk, "Intern parallel", None),
        ]))
    assert results == ["ok", "ok"]
    assert Event.objects.get(pk=visible.pk).title == "Sichtbar"
    assert Event.objects.get(pk=hidden.pk).title == "Intern parallel"


@pytest.mark.django_db(transaction=True)
def test_series_concurrent_target_change_rejects_one_stale_form(local_cms):
    manager, client = account("series-race-target", PermissionCode.EVENTS_MANAGE)
    request = request_for(manager, client)
    group = series.create_weekly(
        request, title="Serie", start_date=timezone.localdate() + timedelta(days=14),
        start_time=time(10), end_time=time(11), audience="public", capacity=3, count=1,
    )
    target = group.occurrences.get()
    token = series.series_audit_revision(request, group.pk, event_id=target.pk)
    barrier = Barrier(2)

    def run(title):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            series.change(request_for(manager, client), target.pk, scope="single", title=title,
                          expected_audit=token)
            return "ok"
        except ValidationError:
            return "stale"
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, ["Parallel eins", "Parallel zwei"]))
    assert sorted(results) == ["ok", "stale"]
    assert Event.objects.get(pk=target.pk).title in {"Parallel eins", "Parallel zwei"}
    assert EventAudit.objects.filter(event=target, action="series_title_changed").count() == 1
