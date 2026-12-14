import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("website", "0001_initial"),
        ("accounts", "0009_news_read_permissions"),
    ]
    operations = [
        migrations.AddField(
            model_name="document", name="scheduled",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="website.revision"),
        ),
        migrations.AddField(
            model_name="document", name="scheduled_for",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="document", name="archived_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="publication", name="action",
            field=models.CharField(choices=[("publish", "Veröffentlichung"), ("archive", "Archivierung")], default="publish", max_length=16),
        ),
        migrations.AddField(
            model_name="publication", name="effective_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="document",
            constraint=models.CheckConstraint(condition=models.Q(scheduled__isnull=True, scheduled_for__isnull=True) | models.Q(scheduled__isnull=False, scheduled_for__isnull=False, archived_at__isnull=True), name="website_schedule_pair"),
        ),
    ]
