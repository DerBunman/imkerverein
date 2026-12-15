from uuid import uuid4

from django.db import migrations, models
from django.db.models.functions import Lower


class Migration(migrations.Migration):
    dependencies = [("members", "0004_member_import_run")]
    operations = [
        migrations.CreateModel(
            name="MembershipApplication",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid4, editable=False, serialize=False)),
                ("given_names", models.CharField(max_length=150)),
                ("family_name", models.CharField(max_length=150)),
                ("email", models.EmailField()),
                ("street", models.CharField(max_length=200, blank=True)),
                ("postal_code", models.CharField(max_length=20, blank=True)),
                ("locality", models.CharField(max_length=160, blank=True)),
                ("phone", models.CharField(max_length=80, blank=True)),
                ("requested_type", models.ForeignKey("members.membershiptype", on_delete=models.PROTECT, related_name="applications")),
                ("token_digest", models.CharField(max_length=64, unique=True, null=True, blank=True, editable=False)),
                ("notice_version", models.CharField(max_length=24)),
                ("created_at", models.DateTimeField()),
                ("expires_at", models.DateTimeField()),
                ("verified_at", models.DateTimeField(null=True, blank=True)),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(condition=~models.Q(given_names="") & ~models.Q(family_name=""), name="members_application_names"),
                    models.CheckConstraint(condition=models.Q(email=Lower("email")) & ~models.Q(email=""), name="members_application_email"),
                    models.CheckConstraint(condition=models.Q(expires_at__gt=models.F("created_at")), name="members_application_expiry"),
                    models.CheckConstraint(condition=(models.Q(verified_at__isnull=True, token_digest__isnull=False) | models.Q(verified_at__isnull=False, token_digest__isnull=True, verified_at__gte=models.F("created_at"), verified_at__lt=models.F("expires_at"))), name="members_application_verification"),
                ],
                "indexes": [
                    models.Index(fields=["email", "expires_at"], name="members_app_email_expiry"),
                    models.Index(fields=["verified_at", "created_at"], name="members_app_verified_created"),
                ],
            },
        ),
    ]
