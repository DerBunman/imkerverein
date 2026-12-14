import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def seed_documents(apps, schema_editor):
    document = apps.get_model("website", "Document")
    for key in ("theme", "home", "history", "goals", "board", "join", "contact", "imprint", "privacy"):
        document.objects.using(schema_editor.connection.alias).get_or_create(key=key)


class Migration(migrations.Migration):
    initial = True
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("accounts", "0008_website_permissions"),
    ]
    operations = [
        migrations.CreateModel(
            name="Document",
            fields=[("key", models.CharField(max_length=32, primary_key=True, serialize=False))],
        ),
        migrations.CreateModel(
            name="Revision",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("payload", models.JSONField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("author", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("document", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="revisions", to="website.document")),
                ("restored_from", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="website.revision")),
            ],
        ),
        migrations.AddField(
            model_name="document", name="draft",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="website.revision"),
        ),
        migrations.AddField(
            model_name="document", name="published",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name="+", to="website.revision"),
        ),
        migrations.CreateModel(
            name="Publication",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="+", to=settings.AUTH_USER_MODEL)),
                ("revision", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="website.revision")),
            ],
        ),
        migrations.RunPython(seed_documents, migrations.RunPython.noop),
    ]
