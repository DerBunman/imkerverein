from django.contrib.auth import get_user_model
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

INITIAL = ("members", "0001_initial")
LATEST = ("members", "0002_seed_types")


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
