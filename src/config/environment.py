"""Shared fail-closed guard for synthetic local-only features."""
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
