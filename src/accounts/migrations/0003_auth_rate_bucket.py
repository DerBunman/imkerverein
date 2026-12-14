from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("accounts", "0002_role_policy")]

    operations = [
        migrations.CreateModel(
            name="AuthRateBucket",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("action", models.CharField(max_length=16)),
                ("key", models.CharField(max_length=64)),
                ("window_start", models.PositiveBigIntegerField()),
                ("attempts", models.PositiveIntegerField(default=0)),
            ],
            options={
                "constraints": [
                    models.UniqueConstraint(fields=["action", "key"], name="accounts_auth_bucket_unique"),
                ],
                "indexes": [
                    models.Index(fields=["action", "window_start"], name="accounts_auth_window_idx"),
                ],
            },
        ),
    ]
