"""Explicit local-only settings; no real SMTP or payment provider."""
import os
from datetime import date

from django.core.exceptions import ImproperlyConfigured

from .settings import *  # noqa: F403

if (
    os.environ.get("IMKERVEREIN_LOCAL_DEVELOPMENT") != "1"
    or not DEBUG  # noqa: F405
    or DATABASES["default"]["HOST"] != "db"  # noqa: F405
    or DATABASES["default"]["NAME"] != "imkerverein_dev"  # noqa: F405
    or DATABASES["default"]["USER"] != "imkerverein_dev"  # noqa: F405
):
    raise ImproperlyConfigured("Development settings require the isolated local Compose database.")

EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
EMAIL_HOST = "mailpit"
EMAIL_PORT = 1025
EMAIL_USE_TLS = False
EMAIL_USE_SSL = False
EMAIL_TIMEOUT = 5
DEFAULT_FROM_EMAIL = "dev@example.invalid"
PAYMENT_PROVIDER = "mock"

AUTH_RESET_EMAIL_ENABLED = True
AUTH_LOCAL_RESET_ORIGIN = True

CONTACT_FORM_ENABLED = True
CONTACT_RECIPIENT = os.environ.get("CONTACT_RECIPIENT", "kontakt@example.invalid")

NOTIFICATION_ORIGIN = "http://localhost:8000"

MEMBER_APPLICATIONS_ENABLED = True

# Deliberately separate from real time (MFA, sessions, audit, mail and payments).
raw_annual_date = os.environ.get("DEV_ANNUAL_DATE", "")
if raw_annual_date:
    try:
        ANNUAL_TEST_DATE = date.fromisoformat(raw_annual_date)
        if ANNUAL_TEST_DATE.isoformat() != raw_annual_date:
            raise ValueError("noncanonical date")
    except ValueError as error:
        raise ImproperlyConfigured("DEV_ANNUAL_DATE must be YYYY-MM-DD or empty.") from error
