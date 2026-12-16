from importlib import import_module
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.db import connection
from django.utils import timezone

from accounts.permissions import PermissionCode
from fees.models import FeeSchedule

from .helpers import account

pytestmark = pytest.mark.django_db


def test_type_matrix_migration_preserves_maintained_sources_and_approved_history(local_cms):
    actor, _ = account("fee-migration", PermissionCode.FEES_MANAGE)
    original = FeeSchedule.objects.get(year=2027, version=1)
    original.matrix_mode = False
    original.source_note = "Eigene gepflegte Quelle"
    original.save(update_fields=["matrix_mode", "source_note"])
    rate = original.rates.get(item__key="LOCAL_CLUB", membership_type__key="ORDINARY")
    rate.annual_cents = 1700
    rate.save(update_fields=["annual_cents"])
    count = original.rates.count()
    approved = FeeSchedule.objects.create(year=2026, version=1, matrix_mode=False,
                                          source_note="Historischer Stand", approved_at=timezone.now(),
                                          approved_by=actor)
    migration = import_module("fees.migrations.0003_membership_type_matrix")
    editor = SimpleNamespace(connection=connection)
    migration.convert(apps, editor)
    original.refresh_from_db()
    approved.refresh_from_db()
    rate.refresh_from_db()
    assert original.matrix_mode and original.source_note == "Eigene gepflegte Quelle"
    assert original.rates.count() == count and rate.annual_cents == 1700
    assert not approved.matrix_mode and approved.source_note == "Historischer Stand"
    generation = original.generation
    migration.convert(apps, editor)
    original.refresh_from_db()
    assert original.generation == generation
