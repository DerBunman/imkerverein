"""Remove the obsolete Rundschreiben opt-in category (#48).

Circulars are mandatory club notices for active members with an e-mail address
and are never gated by an account preference. RemoveField drops the obsolete
column and its per-account values; existing preference rows and append-only
preference events are preserved. Reversing the migration re-adds the column
with the documented default false; previous opt-in values are not reconstructed.
"""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0005_notification_preferences"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="notificationpreference",
            name="circulars_enabled",
        ),
    ]
