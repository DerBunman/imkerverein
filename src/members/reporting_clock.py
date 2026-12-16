"""Local simulation of annual business dates, never authentication or audit time."""

from django.conf import settings
from django.utils import timezone

from config.environment import isolated_local_development


def simulated_date():
    configured = settings.ANNUAL_TEST_DATE
    return configured if configured is not None and isolated_local_development() else None


def today():
    return simulated_date() or timezone.localdate()
