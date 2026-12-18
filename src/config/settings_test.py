"""Isolated test settings; never use for deployment."""
import os

from django.core.exceptions import ImproperlyConfigured
from django.core.management.utils import get_random_secret_key

from .settings import *  # noqa: F403

SECRET_KEY = get_random_secret_key()
MEMBERSHIP_REPORT_HMAC_KEYS = [("test-key", SECRET_KEY.encode("utf-8"))]
DEBUG = False
ALLOWED_HOSTS = ["testserver", "localhost"]
test_db = os.environ.get("TEST_POSTGRES_DB", "imkerverein_test")
test_runner_db = os.environ.get("TEST_POSTGRES_DATABASE_NAME", "test_imkerverein")
if (
    not test_db.endswith(("_test", "_ci"))
    or not test_runner_db.startswith("test_")
    or test_db == test_runner_db
):
    raise ImproperlyConfigured("Test databases must be explicitly isolated.")
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": test_db,
        "USER": os.environ.get("TEST_POSTGRES_USER", "imkerverein_test"),
        "PASSWORD": os.environ.get("TEST_POSTGRES_PASSWORD", ""),
        "HOST": os.environ.get("TEST_POSTGRES_HOST", "127.0.0.1"),
        "PORT": os.environ.get("TEST_POSTGRES_PORT", "5432"),
        "TEST": {"NAME": test_runner_db},
    }
}
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
# Only this isolated settings profile may use the contact form in-memory.
# Tests explicitly enable the form; ordinary test settings keep it disabled.
CONTACT_FORM_TEST_MODE = True
CONTACT_RECIPIENT = "kontakt@example.invalid"
DEFAULT_FROM_EMAIL = "dev@example.invalid"

AUTH_RESET_EMAIL_ENABLED = True
AUTH_RESET_ORIGIN = "https://testserver"
AUTH_TRUST_PROXY = False

NOTIFICATION_ORIGIN = "https://testserver"

# Test clients run without collectstatic; production image smoke tests verify the manifest.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}
WHITENOISE_USE_FINDERS = True
WHITENOISE_AUTOREFRESH = True
