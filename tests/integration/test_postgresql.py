from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase


class PostgreSQLAccountTests(TestCase):
    def test_readiness_with_real_postgresql(self):
        response = self.client.get("/readyz/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok"})

    def test_postgresql_is_required(self):
        self.assertEqual(connection.vendor, "postgresql")

    def test_account_roundtrip_and_case_insensitive_lookup(self):
        user_model = get_user_model()
        account = user_model.objects.create_user(" Example@Example.INVALID ", "local-test-password")
        account.refresh_from_db()
        self.assertEqual(account.email, "example@example.invalid")
        self.assertTrue(account.check_password("local-test-password"))
        self.assertEqual(user_model.objects.get_by_natural_key("EXAMPLE@EXAMPLE.INVALID"), account)
        self.assertFalse(account.is_staff)
        self.assertFalse(account.is_superuser)

    def test_case_insensitive_database_constraint(self):
        user_model = get_user_model()
        user_model.objects.create_user("duplicate@example.invalid")
        # bulk_create bypasses model save(), exercising the actual database constraint.
        with self.assertRaises(IntegrityError), transaction.atomic():
            user_model.objects.bulk_create([user_model(email="DUPLICATE@example.invalid")])

    def test_empty_email_database_constraint(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            user_model = get_user_model()
            user_model.objects.bulk_create([user_model(email="")])

    def test_email_change_preserves_account_identity(self):
        user_model = get_user_model()
        account = user_model.objects.create_user("before@example.invalid")
        pk = account.pk
        account.email = "After@Example.INVALID"
        account.save(update_fields=["email"])
        account.refresh_from_db()
        self.assertEqual(account.pk, pk)
        self.assertEqual(account.email, "after@example.invalid")


class MigrationPreservationTests(TransactionTestCase):
    def test_reapplying_current_migration_target_preserves_existing_account(self):
        # No previous release exists yet. Exercise the real migration executor against
        # populated PostgreSQL without rolling back or destroying the schema.
        user_model = get_user_model()
        account = user_model.objects.create_user("retained@example.invalid", "local-test-password")
        pk, password_hash = account.pk, account.password
        executor = MigrationExecutor(connection)
        targets = executor.loader.graph.leaf_nodes()
        self.assertEqual(executor.migration_plan(targets), [])
        executor.migrate(targets)
        account.refresh_from_db()
        self.assertEqual(account.pk, pk)
        self.assertEqual(account.email, "retained@example.invalid")
        self.assertEqual(account.password, password_hash)
