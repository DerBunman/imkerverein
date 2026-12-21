"""Upgrade/reverse rehearsal for #96 association evidence and #124 annual cycle."""
import uuid
from datetime import date
from importlib import import_module

import pytest
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

from annualcycle.models import AnnualCycleVersion
from fees.models import (
    AssociationAudit,
    AssociationEvidence,
    AssociationEvidenceAdjustment,
    FeeRate,
)
from members.models import ColonyReportingYear
from payments import finance_integrity

FEES_OLD = ("fees", "0025_association_report_evidence_keys")
ANNUAL_OLD = ("annualcycle", None)
REBATE_CENTS = 210
IVR_ANNUAL_CENTS = 2750


def migrate(*targets):
    executor = MigrationExecutor(connection)
    executor.migrate(list(targets))
    return executor


def latest_targets():
    return MigrationExecutor(connection).loader.graph.leaf_nodes()


def tables():
    return set(connection.introspection.table_names())


def _create_migration_rates(old_apps, actor_id):
    old_schedule = old_apps.get_model("fees", "FeeSchedule")
    old_rate = old_apps.get_model("fees", "FeeRate")
    old_item = old_apps.get_model("fees", "FeeItem")
    old_group = old_apps.get_model("fees", "AssociationFeeGroup")
    old_recipient = old_apps.get_model("fees", "FeeRecipient")
    old_type = old_apps.get_model("members", "MembershipType")
    recipient, _ = old_recipient.objects.get_or_create(
        key="MIGRATION_IVR", defaults={"name": "Migrationsempfänger IVR"},
    )
    ivr, _ = old_item.objects.get_or_create(
        key="IVR", defaults={
            "name": "IVR-Migrationsposten", "recipient": recipient,
            "basis": "annual", "scope": "type", "required": True,
        },
    )
    local, _ = old_item.objects.get_or_create(
        key="LOCAL_CLUB", defaults={
            "name": "Ortsverein-Migrationsposten", "recipient": recipient,
            "basis": "annual", "scope": "type", "required": True,
        },
    )
    ordinary, _ = old_type.objects.get_or_create(
        key="ORDINARY", defaults={"name": "Migrations-Ordinary", "statutory_class": "ordinary"},
    )
    zero_kind, _ = old_type.objects.get_or_create(
        key="HONORARY_NO_BEES", defaults={"name": "Migrations-Ehrenmitglied", "statutory_class": "honorary"},
    )
    disabled_kind, _ = old_type.objects.get_or_create(
        key="MIG_DISABLED", defaults={"name": "Migrations-deaktiviert"},
    )
    supporter, _ = old_group.objects.get_or_create(
        key="SUPPORTER", defaults={"name": "Migrations-Fördergruppe"},
    )
    full, _ = old_group.objects.get_or_create(
        key="FULL", defaults={"name": "Migrations-Vollmitglied"},
    )
    marked = old_schedule.objects.create(year=2095, version=1, matrix_mode=True)
    unmarked = old_schedule.objects.create(year=2096, version=1, matrix_mode=True)
    approved = old_schedule.objects.create(
        year=2098, version=1, matrix_mode=True,
        approved_at=timezone.now(), approved_by_id=actor_id,
    )
    legacy = old_schedule.objects.create(year=2097, version=1, matrix_mode=False)
    negative_note = old_schedule.objects.create(year=2094, version=1, matrix_mode=True)
    negative_amount = old_schedule.objects.create(year=2093, version=1, matrix_mode=True)
    negative_not_included = old_schedule.objects.create(year=2092, version=1, matrix_mode=True)
    positive_alt = old_schedule.objects.create(year=2091, version=1, matrix_mode=True)
    negative_question = old_schedule.objects.create(year=2090, version=1, matrix_mode=True)
    negative_signed = old_schedule.objects.create(year=2089, version=1, matrix_mode=True)
    marker = "Quelle: Kreisrückvergütung 2,10 EUR im IVR-Beitrag enthalten."
    alt_marker = "Quelle: 2,10 EUR Kreisrückvergütung im IVR-Beitrag enthalten."

    def rate(schedule, item, **options):
        item_recipient = old_recipient.objects.get(pk=item.recipient_id)
        return old_rate.objects.create(
            schedule=schedule, item=item, membership_type=options.get("kind"),
            association_group=options.get("group"), label=item.name,
            recipient_id=item.recipient_id, recipient_name=item_recipient.name,
            purpose="", basis="annual", scope=options.get("scope", "type"), required=True,
            annual_cents=options.get("annual"), per_colony_cents=None,
            enabled=options.get("enabled", True),
            source_note=options.get("note", ""),
        )

    return {
        "ordinary": rate(
            marked, ivr, kind=ordinary, annual=IVR_ANNUAL_CENTS, note=marker,
        ),
        "zero": rate(marked, ivr, kind=zero_kind, annual=0, note=marker),
        "supporter": rate(
            marked, ivr, group=supporter, annual=None, scope="group", note=marker,
        ),
        "non_ivr": rate(marked, local, kind=ordinary, annual=1200, note=marker),
        "disabled": rate(
            marked, ivr, kind=disabled_kind, annual=IVR_ANNUAL_CENTS, note=marker, enabled=False,
        ),
        "unmarked": rate(
            unmarked, ivr, kind=ordinary, annual=IVR_ANNUAL_CENTS,
            note="Mitteilung des Vorsitzenden; siehe Quellen des Jahrestarifs.",
        ),
        "approved": rate(
            approved, ivr, kind=ordinary, annual=IVR_ANNUAL_CENTS, note=marker,
        ),
        "legacy": rate(
            legacy, ivr, group=full, annual=IVR_ANNUAL_CENTS, scope="group",
            note="Legacy " + marker,
        ),
        "negative_note": rate(
            negative_note, ivr, kind=ordinary, annual=IVR_ANNUAL_CENTS,
            note="Keine Kreisrückvergütung 2,10 EUR.",
        ),
        "negative_amount": rate(
            negative_amount, ivr, kind=ordinary, annual=IVR_ANNUAL_CENTS,
            note="Kreisrückvergütung 3,50 EUR im IVR-Beitrag enthalten.",
        ),
        "negative_not_included": rate(
            negative_not_included, ivr, kind=ordinary, annual=IVR_ANNUAL_CENTS,
            note="Kreisrückvergütung 2,10 EUR nicht enthalten.",
        ),
        "positive_alt": rate(
            positive_alt, ivr, kind=ordinary, annual=IVR_ANNUAL_CENTS, note=alt_marker,
        ),
        "negative_question": rate(
            negative_question, ivr, kind=ordinary, annual=IVR_ANNUAL_CENTS,
            note="Kreisrückvergütung: 2,10 EUR?",
        ),
        "negative_signed": rate(
            negative_signed, ivr, kind=ordinary, annual=IVR_ANNUAL_CENTS,
            note="Kreisrückvergütung: -2,10 EUR.",
        ),
    }


def _assert_rebate_backfill(rates):
    ordinary = FeeRate.objects.get(pk=rates["ordinary"].pk)
    assert ordinary.annual_cents == IVR_ANNUAL_CENTS
    assert ordinary.includes_district_rebate_cents == REBATE_CENTS
    positive_alt = FeeRate.objects.get(pk=rates["positive_alt"].pk)
    assert positive_alt.includes_district_rebate_cents == REBATE_CENTS
    positive_matrix_ivr = FeeRate.objects.filter(
        schedule_id=ordinary.schedule_id, schedule__matrix_mode=True, scope="type",
        membership_type__isnull=False, association_group__isnull=True,
        item__key="IVR", enabled=True, annual_cents__gt=0,
    )
    assert set(
        positive_matrix_ivr.values_list("includes_district_rebate_cents", flat=True),
    ) == {REBATE_CENTS}
    for key in (
        "zero", "supporter", "disabled", "unmarked", "approved", "legacy", "non_ivr",
        "negative_note", "negative_amount", "negative_not_included",
        "negative_question", "negative_signed",
    ):
        assert FeeRate.objects.get(pk=rates[key].pk).includes_district_rebate_cents is None, key
    # Seed-2027 tariffs have no explicit 2.10 rebate marker and stay unknown.
    assert not FeeRate.objects.filter(
        schedule__year=2027, includes_district_rebate_cents__isnull=False,
    ).exists()
    non_ivr = FeeRate.objects.get(pk=rates["non_ivr"].pk)
    with pytest.raises(IntegrityError), transaction.atomic():
        FeeRate.objects.filter(pk=non_ivr.pk).update(
            includes_district_rebate_cents=REBATE_CENTS,
        )
    assert FeeRate.objects.get(pk=non_ivr.pk).includes_district_rebate_cents is None


def test_explicit_rebate_note_rejects_question_sign_and_uncertain_wording():
    migration = import_module(
        "fees.migrations.0026_associationaudit_associationevidenceadjustment_and_more",
    )
    for note in (
        "Kreisrückvergütung: 2,10 EUR?",
        "Kreisrückvergütung: -2,10 EUR.",
        "Kreisrückvergütung: - 2,10 EUR.",
        "Kreisrückvergütung: +2,10 EUR.",
        "Kreisrückvergütung: −2,10 EUR.",
        "Kreisrückvergütung: 2,10 EUR (fraglich)",
        "Frage: Kreisrückvergütung 2,10 EUR",
        "Kreisrückvergütung 2,10 EUR eventuell enthalten",
        "Kreisrückvergütung 2,10 EUR zu klären",
        "Kreisrückvergütung: 2,10 EUR negativ",
        "Kreisrückvergütung: 2,10 EUR？",
        "Kreisrückvergütung: maximal 2,10 EUR",
        "Kreisrückvergütung: 2,10 EUR oder 3,50 EUR je nach Beschluss",
        "Kreisrückvergütung 2,10 EUR und weitere Hinweise",
    ):
        assert not migration._explicit_rebate_note(note), note
    for note in (
        "Quelle: Kreisrückvergütung 2,10 EUR im IVR-Beitrag enthalten.",
        "Quelle: 2,10 EUR Kreisrückvergütung im IVR-Beitrag enthalten.",
        "Kreisrückvergütung: 2,10 € im Beitrag enthalten.",
        "Kreisrückvergütung: 2.10 EUR im Beitrag enthalten.",
    ):
        assert migration._explicit_rebate_note(note), note


@pytest.mark.django_db(transaction=True)
def test_fees_migration_preserves_evidence_backfills_rebate_and_guards_reverse():
    assert connection.vendor == "postgresql"
    latest = latest_targets()
    actor = get_user_model().objects.create_user("migration-close@example.invalid")
    campaign = ColonyReportingYear.objects.create(
        year=2099, reference_date=date(2099, 1, 1), opens_on=date(2098, 12, 1),
        closes_on=date(2099, 1, 15), recorded_by=actor,
    )
    evidence = AssociationEvidence.objects.create(
        campaign=campaign, kind="remittance", recipient="IVR Test",
        reference="Altbeleg", occurred_on=date(2099, 1, 2), amount_cents=100,
        actor=actor, snapshot={"synthetic": True},
    )
    assert evidence.reason == "" and evidence.submission_id is None
    try:
        executor = migrate(FEES_OLD)
        old_apps = executor.loader.project_state([FEES_OLD]).apps
        assert "fees_associationevidenceadjustment" not in tables()
        assert "fees_associationaudit" not in tables()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT recipient, amount_cents FROM fees_associationevidence WHERE id = %s",
                [evidence.pk],
            )
            assert cursor.fetchone() == ("IVR Test", 100)
            cursor.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'fees_associationevidence'",
            )
            columns = {row[0] for row in cursor.fetchall()}
            assert "reason" not in columns and "submission_id" not in columns
        rates = _create_migration_rates(old_apps, actor.pk)
        migrate(*latest)
        # Existing evidence survives with empty new fields and remains immutable.
        evidence.refresh_from_db()
        assert evidence.reason == "" and evidence.submission_id is None
        _assert_rebate_backfill(rates)
        with pytest.raises(RuntimeError, match="rebate"):
            migrate(FEES_OLD)
        assert FeeRate.objects.filter(pk=rates["ordinary"].pk).exists()
        with pytest.raises(IntegrityError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "UPDATE fees_associationevidence SET reason = 'x' WHERE id = %s",
                [evidence.pk],
            )
        # Documented corrections block a destructive rollback.
        adjustment = AssociationEvidenceAdjustment.objects.create(
            evidence=evidence, submission_id=uuid.uuid4(),
            amount_delta_cents=50, occurred_on=date(2099, 1, 3),
            reference="Nachtrag", reason="Ergänzung", actor=actor,
        )
        AssociationAudit.objects.create(
            campaign=campaign, evidence=evidence, adjustment=adjustment,
            actor=actor, action="evidence_adjust", reason="Ergänzung",
        )
        with pytest.raises(RuntimeError, match="association"):
            migrate(FEES_OLD)
        assert "fees_associationevidenceadjustment" in tables()
        assert AssociationEvidenceAdjustment.objects.filter(pk=adjustment.pk).exists()
    finally:
        migrate(*latest)


@pytest.mark.django_db(transaction=True)
def test_annualcycle_migration_guard_preserves_version_and_audit():
    assert connection.vendor == "postgresql"
    latest = latest_targets()
    assert "annualcycle_annualcycleversion" in tables()
    actor = get_user_model().objects.create_user("migration-cycle@example.invalid")
    version = AnnualCycleVersion.objects.create(
        year=2098, version=1, state=AnnualCycleVersion.State.DRAFT,
        created_by=actor,
    )
    try:
        with pytest.raises(RuntimeError, match="annual"):
            migrate(ANNUAL_OLD)
        assert "annualcycle_annualcycleversion" in tables()
        assert AnnualCycleVersion.objects.filter(pk=version.pk).exists()
        # Empty-app rollback still works after removing synthetic data via truncate.
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("TRUNCATE annualcycle_annualcycleaudit, annualcycle_annualcyclestep, "
                           "annualcycle_annualcyclereminder, annualcycle_annualcycleversion CASCADE")
        migrate(ANNUAL_OLD)
        assert "annualcycle_annualcycleversion" not in tables()
        migrate(*latest)
        assert "annualcycle_annualcycleversion" in tables()
    finally:
        migrate(*latest)

OLD_EVIDENCE_SNAPSHOT = {
    "members": 1,
    "colonies": 0,
    "missing_counts": 0,
    "groups": [{
        "recipient": "Imkerverband Rheinland",
        "cents": 100,
        "total": "1,00 €",
        "items": [{
            "label": "IVR-Mitgliedsbeitrag",
            "amount": 100,
            "members": 1,
            "colonies": 0,
            "total": "1,00 €",
        }],
    }],
}


@pytest.mark.django_db(transaction=True)
def test_old_association_snapshot_without_item_key_survives_upgrade_and_scans_clean():
    assert connection.vendor == "postgresql"
    latest = latest_targets()
    actor = get_user_model().objects.create_user("migration-old-snapshot@example.invalid")
    campaign = ColonyReportingYear.objects.create(
        year=2020, reference_date=date(2020, 1, 1), opens_on=date(2019, 12, 1),
        closes_on=date(2020, 1, 15), recorded_by=actor,
    )
    try:
        executor = migrate(FEES_OLD)
        old_apps = executor.loader.project_state([FEES_OLD]).apps
        old_evidence = old_apps.get_model("fees", "AssociationEvidence")
        created = old_evidence.objects.create(
            campaign_id=campaign.pk, kind="remittance", recipient="Imkerverband Rheinland",
            reference="Alt-Snapshot-ohne-Key", occurred_on=date(2020, 1, 2),
            amount_cents=100, actor_id=actor.pk, snapshot=OLD_EVIDENCE_SNAPSHOT,
        )
        assert "key" not in created.snapshot["groups"][0]["items"][0]
        migrate(*latest)
        evidence = AssociationEvidence.objects.get(pk=created.pk)
        assert evidence.snapshot == OLD_EVIDENCE_SNAPSHOT
        assert "key" not in evidence.snapshot["groups"][0]["items"][0]
        assert finance_integrity.scan() == {}
    finally:
        migrate(*latest)
