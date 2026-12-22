"""Shared fail-closed guards for synthetic local-only and controlled pilot operations."""
import os

from django.conf import settings


def isolated_local_development():
    db = settings.DATABASES["default"]
    return (
        settings.SETTINGS_MODULE == "config.settings_dev"
        and settings.DEBUG
        and os.environ.get("IMKERVEREIN_LOCAL_DEVELOPMENT") == "1"
        and db["HOST"] == "db"
        and db["NAME"] == "imkerverein_dev"
        and db["USER"] == "imkerverein_dev"
    )


def production_operations_enabled():
    """Explicit production-like real-account mode; never active in dev/test defaults."""
    db = settings.DATABASES["default"]
    return (
        settings.SETTINGS_MODULE == "config.settings"
        and not settings.DEBUG
        and os.environ.get("IMKERVEREIN_OPERATIONS_ENABLED") == "1"
        and bool(db.get("NAME"))
        and bool(db.get("USER"))
        and db.get("NAME") != "imkerverein_dev"
        and db.get("USER") != "imkerverein_dev"
    )
