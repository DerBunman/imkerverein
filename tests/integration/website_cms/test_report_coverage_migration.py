from datetime import date

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

from members.models import ColonyReportingYear, Member

LEGACY = ("fees", "0021_annualchangerequest_submission_id_and_more")
CHAIN = ("fees", "0022_association_report_chain")
COVERAGE = ("fees", "0023_association_report_coverage")
EVIDENCE = ("fees", "0024_association_report_snapshot_evidence")
KEYS = ("fees", "0025_association_report_evidence_keys")


def migrate(target):
    executor = MigrationExecutor(connection)
    executor.migrate([target])
    return executor.loader.project_state([target]).apps


@pytest.mark.django_db(transaction=True)
def test_upgrade_preserves_legacy_report_and_exact_rows_without_inventing_coverage():
    assert connection.vendor == "postgresql"
    actor = get_user_model().objects.create_user("report-migration@example.invalid")
    member = Member.objects.create(member_number="REPORT-MIGRATION", given_names="Demo", family_name="Biene")
    day = date(2027, 1, 1)
    campaign = ColonyReportingYear.objects.create(
        year=day.year, reference_date=day, opens_on=day, closes_on=day, recorded_by=actor,
    )
    try:
        legacy = migrate(LEGACY)
        old_report = legacy.get_model("fees", "AssociationReport")
        old_rows = legacy.get_model("fees", "AssociationReportRow")
        report = old_report.objects.create(campaign_id=campaign.pk, actor_id=actor.pk, reporting_date=day,
                                          occurred_on=day, recipient="IVR", reference="Historisch")
        old_rows.objects.create(report_id=report.pk, member_id=member.pk,
                                snapshot={"id": str(member.pk), "count": None, "insurance": []})
        report_before = old_report.objects.values().get(pk=report.pk)
        rows_before = list(old_rows.objects.values())

        chain = migrate(CHAIN)
        assert chain.get_model("fees", "AssociationReport").objects.values().get(pk=report.pk) == (
            report_before | {"kind": "unknown", "predecessor_id": None}
        )
        coverage = migrate(COVERAGE)
        assert coverage.get_model("fees", "AssociationReport").objects.values().get(pk=report.pk) == (
            report_before | {"kind": "unknown", "predecessor_id": None, "original_reviewed": False}
        )
        assert list(coverage.get_model("fees", "AssociationReportRow").objects.values()) == rows_before
        assert not coverage.get_model("fees", "AssociationReportCoverage").objects.exists()
        # A known historical report is not silently attested during upgrade.
        historical_report = coverage.get_model("fees", "AssociationReport")
        historical_report.objects.filter(pk=report.pk).update(kind="full", original_reviewed=True)
        before_evidence = historical_report.objects.values().get(pk=report.pk)
        evidence = migrate(EVIDENCE)
        assert evidence.get_model("fees", "AssociationReport").objects.values().get(pk=report.pk) == (
            before_evidence | {"snapshot_count": None, "snapshot_digest": None}
        )
        keyed = migrate(KEYS)
        upgraded = keyed.get_model("fees", "AssociationReport").objects.values().get(pk=report.pk)
        assert upgraded == before_evidence | {
            "snapshot_count": None, "snapshot_digest": None, "snapshot_digest_version": None,
            "snapshot_key_id": None, "snapshot_evidence_status": "legacy",
        }
        assert list(keyed.get_model("fees", "AssociationReportRow").objects.values()) == rows_before
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
