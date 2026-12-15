import django.db.models.deletion
from django.db import migrations, models


def split_identity(apps, schema_editor):
    Revision = apps.get_model("website", "Revision")
    Snapshot = apps.get_model("website", "ClubIdentitySnapshot")
    alias = schema_editor.connection.alias
    for revision in Revision.objects.using(alias).filter(document_id="theme").iterator(chunk_size=100):
        payload = revision.payload
        if not isinstance(payload, dict) or set(payload) not in (
            {"preset", "overrides", "name", "tagline"},
            {"preset", "overrides", "name", "tagline", "media"},
        ):
            raise ValueError(f"Unrecognized legacy theme revision {revision.pk}")
        name, tagline, media = payload["name"], payload["tagline"], payload.get("media", {})
        if (not isinstance(name, str) or not name.strip() or len(name) > 100
                or not isinstance(tagline, str) or len(tagline) > 140 or not isinstance(media, dict)):
            raise ValueError(f"Invalid legacy identity in revision {revision.pk}")
        # Keep the original payload, revision ID, timestamps, pointers and audit events.
        Snapshot.objects.using(alias).create(revision_id=revision.pk, name=name, tagline=tagline, media=media)


def join_identity(apps, schema_editor):
    Revision = apps.get_model("website", "Revision")
    alias = schema_editor.connection.alias
    for revision in Revision.objects.using(alias).filter(document_id="theme").select_related("identity_snapshot").iterator(chunk_size=100):
        payload = revision.payload
        if not isinstance(payload, dict):
            raise ValueError(f"Invalid theme revision {revision.pk}")
        if set(payload) in (
            {"preset", "overrides", "name", "tagline"},
            {"preset", "overrides", "name", "tagline", "media"},
        ):
            # Historical JSON is already compatible with the old application.
            continue
        if set(payload) != {"preset", "overrides"}:
            raise ValueError(f"Unrecognized theme revision {revision.pk}")
        snapshot = getattr(revision, "identity_snapshot", None)
        if snapshot is None:
            raise ValueError(f"Missing identity snapshot for revision {revision.pk}")
        # Convert only post-migration revisions, preserving all audit and pointer IDs.
        Revision.objects.using(alias).filter(pk=revision.pk).update(payload={
            **payload, "name": snapshot.name, "tagline": snapshot.tagline, "media": snapshot.media,
        })


class Migration(migrations.Migration):
    dependencies = [("website", "0006_publication_cancel_action")]
    operations = [
        migrations.CreateModel(
            name="ClubIdentitySnapshot",
            fields=[
                ("revision", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE,
                    primary_key=True, related_name="identity_snapshot", serialize=False, to="website.revision")),
                ("name", models.CharField(max_length=100)),
                ("tagline", models.CharField(blank=True, max_length=140)),
                ("media", models.JSONField(blank=True, default=dict)),
            ],
        ),
        migrations.RunPython(split_identity, join_identity),
    ]
