import django.db.models.deletion
import django.db.models.functions.text
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0004_mfa")]

    operations = [
        migrations.CreateModel(
            name="Invitation",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("email", models.EmailField(max_length=254)),
                ("token_digest", models.CharField(editable=False, max_length=64, unique=True)),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("expires_at", models.DateTimeField()),
                ("revoked_at", models.DateTimeField(blank=True, null=True)),
                ("accepted_at", models.DateTimeField(blank=True, null=True)),
                ("accepted_user", models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="accepted_invitation", to="accounts.user")),
            ],
            options={"constraints": [
                models.UniqueConstraint(
                    django.db.models.functions.text.Lower("email"),
                    condition=models.Q(accepted_at__isnull=True, revoked_at__isnull=True),
                    name="accounts_invite_one_open_email",
                ),
                models.CheckConstraint(
                    condition=models.Q(email=django.db.models.functions.text.Lower("email")) & ~models.Q(email=""),
                    name="accounts_invite_normalized_email",
                ),
                models.CheckConstraint(
                    condition=models.Q(expires_at__gt=models.F("created_at")),
                    name="accounts_invite_valid_interval",
                ),
                models.CheckConstraint(
                    condition=(
                        models.Q(accepted_at__isnull=True, accepted_user__isnull=True)
                        | models.Q(
                            accepted_at__isnull=False, accepted_user__isnull=False,
                            revoked_at__isnull=True, accepted_at__gte=models.F("created_at"),
                            accepted_at__lt=models.F("expires_at"),
                        )
                    ),
                    name="accounts_invite_acceptance_pair",
                ),
            ]},
        ),
    ]
