from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

INITIAL = ("members", "0001_initial")
LATEST = ("members", "0002_seed_types")
RIGHTS_PREVIOUS = ("members", "0035_local_honorary_description")
RIGHTS_SUSPENDED = ("members", "0036_member_rights_suspended")
EQUIPMENT_PREVIOUS = ("equipment", "0003_reminder_settings_and_intervals")
EQUIPMENT_TRANSFERS = ("equipment", "0004_b06_loan_transfers")


def migrate(*targets):
    MigrationExecutor(connection).migrate(list(targets))


def historical_member_model(target):
    apps = MigrationExecutor(connection).loader.project_state([target]).apps
    return apps.get_model("members", "Member")


class MemberSchemaMigrationTests(TransactionTestCase):
    def test_seed_reverse_forward_preserves_existing_accounts_members_and_types(self):
        self.assertEqual(connection.vendor, "postgresql")
        user = get_user_model().objects.create_user("migration-member@example.invalid")
        try:
            executor = MigrationExecutor(connection)
            executor.migrate([INITIAL])
            apps = executor.loader.project_state([INITIAL]).apps
            member = apps.get_model("members", "Member")
            kinds = apps.get_model("members", "MembershipType")
            saved = member.objects.create(member_number="MIGRATION-TEST", given_names="Demo",
                                          family_name="Biene", first_entry_year=1995, user_id=user.pk)
            # Seed only missing rows; existing owner-managed rows stay untouched.
            ordinary, _ = kinds.objects.get_or_create(key="ORDINARY", defaults={"name": "Ordentlich Test"})
            ordinary.name = "Ordentlich Test"
            ordinary.save(update_fields=["name"])
            for _ in range(2):
                executor = MigrationExecutor(connection)
                executor.migrate([LATEST])
                apps = executor.loader.project_state([LATEST]).apps
                self.assertEqual(apps.get_model("members", "MembershipType").objects.get(key="ORDINARY").name,
                                 "Ordentlich Test")
                self.assertEqual(apps.get_model("members", "Member").objects.get(pk=saved.pk).user_id, user.pk)
                self.assertEqual(apps.get_model("members", "Member").objects.get(pk=saved.pk).first_entry_year, 1995)
                MigrationExecutor(connection).migrate([INITIAL])
        finally:
            executor = MigrationExecutor(connection)
            executor.migrate(executor.loader.graph.leaf_nodes())

    def test_rights_suspended_reverse_guard_blocks_loss_of_active_flags(self):
        self.assertEqual(connection.vendor, "postgresql")
        latest = MigrationExecutor(connection).loader.graph.leaf_nodes()
        try:
            applied = set(MigrationExecutor(connection).loader.applied_migrations)
            if EQUIPMENT_TRANSFERS in applied:
                migrate(EQUIPMENT_PREVIOUS)
            migrate(RIGHTS_SUSPENDED)
            Member = historical_member_model(RIGHTS_SUSPENDED)
            plain = Member.objects.create(
                member_number="MIG-RIGHTS-PLAIN", given_names="Demo", family_name="Biene",
                rights_suspended=False,
            )
            # No active flag: downgrade and re-upgrade are allowed.
            migrate(RIGHTS_PREVIOUS)
            migrate(RIGHTS_SUSPENDED)
            Member = historical_member_model(RIGHTS_SUSPENDED)
            self.assertFalse(Member.objects.get(pk=plain.pk).rights_suspended)
            flagged = Member.objects.create(
                member_number="MIG-RIGHTS-FLAGGED", given_names="Demo", family_name="Biene",
                rights_suspended=True,
            )
            with self.assertRaisesMessage(RuntimeError, "rights_suspended=True"):
                migrate(RIGHTS_PREVIOUS)
            self.assertTrue(Member.objects.get(pk=flagged.pk).rights_suspended)
            Member.objects.filter(pk=flagged.pk).update(rights_suspended=False)
            migrate(RIGHTS_PREVIOUS)
            migrate(RIGHTS_SUSPENDED)
            self.assertFalse(historical_member_model(RIGHTS_SUSPENDED).objects.get(pk=flagged.pk).rights_suspended)
        finally:
            MigrationExecutor(connection).migrate(latest)
