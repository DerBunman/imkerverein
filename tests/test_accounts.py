from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase


class AccountTests(SimpleTestCase):
    def test_email_is_account_identifier(self):
        user_model = get_user_model()
        self.assertEqual(user_model.USERNAME_FIELD, "email")
        self.assertEqual(user_model.REQUIRED_FIELDS, [])

    def test_manager_normalizes_email_and_hashes_password(self):
        user_model = get_user_model()
        with patch.object(user_model, "save"):
            user = user_model.objects.create_user(" Example@Example.INVALID ", "local-test-password")
        self.assertEqual(user.email, "example@example.invalid")
        self.assertTrue(user.check_password("local-test-password"))
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)

    def test_missing_email_rejected(self):
        with self.assertRaises(ValueError):
            get_user_model().objects.create_user("  ")

    def test_regular_creation_cannot_grant_privileges(self):
        with self.assertRaises(ValueError):
            get_user_model().objects.create_user("example@example.invalid", is_superuser=True)
