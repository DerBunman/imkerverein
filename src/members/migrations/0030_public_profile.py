import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("members", "0029_protected_documents"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(
            name="PublicProfilePreference",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("enabled", models.BooleanField(default=False)),
                ("fields", models.JSONField(default=dict)),
                ("image", models.BinaryField(blank=True, default=bytes)),
                ("image_suffix", models.CharField(blank=True, max_length=3)),
                ("image_size", models.PositiveIntegerField(default=0)),
                ("generation", models.PositiveIntegerField(default=0)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("member", models.OneToOneField(on_delete=django.db.models.deletion.PROTECT,
                                                related_name="public_preference", to="members.member")),
                ("consent_user", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                                   related_name="+", to=settings.AUTH_USER_MODEL)),
                ("consent_status", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                                     related_name="+", to="members.membershipstatusperiod")),
            ],
        ),
        migrations.CreateModel(
            name="PublicProfileEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("before", models.JSONField(default=dict)),
                ("after", models.JSONField(default=dict)),
                ("changed_fields", models.JSONField(default=list)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("preference", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                                 related_name="events", to="members.publicprofilepreference")),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                             related_name="+", to=settings.AUTH_USER_MODEL)),
            ],
        ),
    ]
