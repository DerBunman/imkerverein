import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("members", "0015_application_intake"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="MemberEmailChange",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("new_email", models.EmailField(max_length=254)),
                ("old_email_digest", models.CharField(max_length=64)),
                ("credential_digest", models.CharField(max_length=64)),
                ("token_digest", models.CharField(max_length=64, unique=True)),
                ("created_at", models.DateTimeField(default=django.utils.timezone.now)),
                ("expires_at", models.DateTimeField()),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("revoked_at", models.DateTimeField(blank=True, null=True)),
                ("member", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="email_changes", to="members.member")),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=["user"], condition=models.Q(completed_at__isnull=True, revoked_at__isnull=True),
                                        name="members_email_one_pending"),
                models.CheckConstraint(condition=models.Q(expires_at__gt=models.F("created_at")),
                                       name="members_email_interval"),
                models.CheckConstraint(condition=models.Q(completed_at__isnull=True) | models.Q(
                    revoked_at__isnull=True, completed_at__gte=models.F("created_at"), completed_at__lt=models.F("expires_at")),
                    name="members_email_completed_valid"),
            ]},
        ),
    ]
