from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = [migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.CreateModel(
            name="ContactSettings",
            fields=[
                ("id", models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False, serialize=False)),
                ("enabled", models.BooleanField(default=False)),
                ("recipients", models.JSONField(default=list)),
                ("confirmation", models.CharField(max_length=500)),
                ("revision", models.PositiveBigIntegerField(default=0)),
                ("updated_by", models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"constraints": [
                models.CheckConstraint(condition=models.Q(id=1), name="notifications_contact_singleton"),
            ]},
        ),
        migrations.CreateModel(
            name="ContactSettingsAudit",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("revision", models.PositiveBigIntegerField(unique=True)),
                ("changed_fields", models.JSONField(default=list)),
                ("recipient_count", models.PositiveSmallIntegerField()),
                ("enabled", models.BooleanField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")),
            ],
        ),
    ]
