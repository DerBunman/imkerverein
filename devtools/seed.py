"""Create only missing, non-privileged synthetic accounts in the local development DB."""
import os

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings_dev")
django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth import get_user_model  # noqa: E402
from django.db import transaction  # noqa: E402

if (
    os.environ.get("DJANGO_SETTINGS_MODULE") != "config.settings_dev"
    or os.environ.get("IMKERVEREIN_LOCAL_DEVELOPMENT") != "1"
    or not settings.DEBUG
    or settings.DATABASES["default"]["HOST"] != "db"
    or settings.DATABASES["default"]["NAME"] != "imkerverein_dev"
):
    raise SystemExit("Demo seeding refused outside local development.")

User = get_user_model()
with transaction.atomic():
    for email, first_name in (
        ("demo.anna@example.invalid", "Anna"),
        ("demo.ben@example.invalid", "Ben"),
        ("demo.clara@example.invalid", "Clara"),
    ):
        if not User.objects.filter(email__iexact=email).exists():
            User.objects.create_user(email=email, first_name=first_name, last_name="Demo")
print("Local demo accounts ready; existing accounts unchanged.")
