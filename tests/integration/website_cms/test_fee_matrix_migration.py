from importlib import import_module
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.db import connection
from django.utils import timezone

from accounts.permissions import PermissionCode
from fees.models import FeeSchedule

from .helpers import account

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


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


def test_chairman_migration_keeps_maintained_amount_and_approved_schedule(local_cms):
    actor, _ = account("fee-chairman-migration", PermissionCode.FEES_MANAGE)
    schedule = FeeSchedule.objects.get(year=2027, version=1)
    rate = schedule.rates.get(item__key="LOCAL_CLUB", membership_type__key="ORDINARY")
    rate.annual_cents = 1700
    rate.source_note = "Eigener Tarifnachweis"
    rate.save(update_fields=["annual_cents", "source_note"])
    schedule.source_note = "Eigene Quelle"
    schedule.save(update_fields=["source_note"])
    missing = schedule.rates.get(item__key="IVR", membership_type__key="PASSIVE")
    missing.delete()
    migration = import_module("fees.migrations.0004_chairman_tariffs_2027")
    editor = SimpleNamespace(connection=connection)
    migration.apply_tariffs(apps, editor)
    schedule.refresh_from_db()
    rate.refresh_from_db()
    assert rate.annual_cents == 1700 and rate.source_note == "Eigener Tarifnachweis"
    assert schedule.source_note == "Eigene Quelle"
    assert schedule.rates.get(item__key="IVR", membership_type__key="PASSIVE").annual_cents == 2550
    generation = schedule.generation
    migration.apply_tariffs(apps, editor)
    schedule.refresh_from_db()
    assert schedule.generation == generation
    schedule.approved_at, schedule.approved_by = timezone.now(), actor
    schedule.save(update_fields=["approved_at", "approved_by"])
    migration.apply_tariffs(apps, editor)
    schedule.refresh_from_db()
    assert schedule.generation == generation and schedule.source_note == "Eigene Quelle"
