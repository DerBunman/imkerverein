from uuid import uuid4

from django.db import migrations, models

STATES = [("pending", "Wartend"), ("sending", "In Bearbeitung"), ("sent", "Angenommen"), ("dead", "Fehlgeschlagen"), ("uncertain", "Unklar"), ("cancelled", "Abgebrochen"), ("expired", "Abgelaufen")]


class Migration(migrations.Migration):
    dependencies = [("notifications", "0001_initial")]
    operations = [
        migrations.CreateModel(
            name="OutboxMessage",
            fields=[
                ("id", models.UUIDField(primary_key=True, default=uuid4, editable=False, serialize=False)),
                ("dedup_key", models.CharField(max_length=64, unique=True)),
                ("payload_digest", models.CharField(max_length=64)),
                ("kind", models.CharField(max_length=24)),
                ("state", models.CharField(max_length=16, default="pending", choices=STATES)),
                ("encrypted_payload", models.TextField(blank=True, default="")),
                ("attempts", models.PositiveSmallIntegerField(default=0)),
                ("manual_retries", models.PositiveSmallIntegerField(default=0)),
                ("available_at", models.DateTimeField()),
                ("expires_at", models.DateTimeField()),
                ("lease_until", models.DateTimeField(null=True, blank=True)),
                ("lease_token", models.UUIDField(null=True, blank=True)),
                ("error_code", models.CharField(max_length=32, blank=True, default="")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(condition=models.Q(state__in=[key for key, _ in STATES]), name="notifications_outbox_state_known"),
                    models.CheckConstraint(condition=(models.Q(state="sending", lease_until__isnull=False, lease_token__isnull=False) | (~models.Q(state="sending") & models.Q(lease_until__isnull=True, lease_token__isnull=True))), name="notifications_outbox_lease_pair"),
                    models.CheckConstraint(condition=models.Q(attempts__lte=4, manual_retries__lte=1), name="notifications_outbox_attempt_bounds"),
                    models.CheckConstraint(condition=(~models.Q(state__in=["sent", "uncertain", "cancelled", "expired"]) | models.Q(encrypted_payload="")), name="notifications_outbox_terminal_payload"),
                ],
                "indexes": [
                    models.Index(fields=["state", "available_at"], name="notifications_outbox_ready"),
                    models.Index(fields=["state", "lease_until"], name="notifications_outbox_lease"),
                    models.Index(fields=["expires_at"], name="notifications_outbox_expiry"),
                ],
            },
        ),
    ]
