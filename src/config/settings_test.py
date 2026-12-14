"""Isolated test settings; never use for deployment."""
import os

from . import settings as base_settings
from .settings import *  # noqa: F403

SECRET_KEY = "test-only-not-a-production-secret"
DEBUG = False
ALLOWED_HOSTS = ["testserver", "localhost"]
DATABASES = {
    "default": {
        **base_settings.DATABASES["default"],
        "NAME": os.environ.get("TEST_POSTGRES_DB", "imkerverein_test"),
        "TEST": {"NAME": os.environ.get("TEST_POSTGRES_DATABASE_NAME", "test_imkerverein")},
    }
}
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
