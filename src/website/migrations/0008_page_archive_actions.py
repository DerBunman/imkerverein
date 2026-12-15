from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("website", "0007_club_identity_snapshot")]
    operations = [
        migrations.AlterField(
            model_name="publication",
            name="action",
            field=models.CharField(
                max_length=16,
                default="publish",
                choices=[
                    ("publish", "Veröffentlichung"),
                    ("archive", "Archivierung"),
                    ("cancel_schedule", "Termin aufgehoben"),
                    ("unpublish", "Veröffentlichung zurückgenommen"),
                    ("restore_page", "Seite wiederhergestellt"),
                ],
            ),
        ),
    ]
