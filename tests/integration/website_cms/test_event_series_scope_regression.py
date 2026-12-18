from datetime import time, timedelta

import pytest
from django.core.exceptions import PermissionDenied
from django.test import RequestFactory
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from events import series
from events.models import EventAudit

from .helpers import account

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def test_series_publish_denies_partial_scope_without_mutating_any_occurrence(local_cms):
    actor, client = account("series-publish-scope", PermissionCode.EVENTS_MANAGE)
    request = RequestFactory().post("/")
    request.user, request.session = actor, client.session
    group = series.create_recurring(
        request, title="Synthetische Serie", start_date=timezone.localdate() + timedelta(days=14),
        start_time=time(10), end_time=time(11), audience="public", capacity=4,
        frequency="daily", count=3,
    )
    rows = list(group.occurrences.order_by("series_position"))
    grant = DirectPermissionGrant.objects.get(user=actor, permission=PermissionCode.EVENTS_MANAGE)
    grant.scope_resource, grant.scope_id = "events", str(rows[0].pk)
    grant.save(update_fields=["scope_resource", "scope_id"])
    before = EventAudit.objects.filter(event__series=group).count()
    with pytest.raises(PermissionDenied):
        series.publish(request, rows[0].pk, scope="future")
    assert not group.occurrences.filter(published=True).exists()
    assert EventAudit.objects.filter(event__series=group).count() == before
