from itertools import islice

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.utils.crypto import salted_hmac


def link_existing_events(apps, schema_editor):
    binding_model = apps.get_model("members", "MemberInvitation")
    outbox_model = apps.get_model("notifications", "OutboxMessage")
    alias = schema_editor.connection.alias
    bindings = binding_model.objects.using(alias)
    outbox = outbox_model.objects.using(alias)
    secrets = (settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS)
    pending = bindings.filter(mail_event__isnull=True).order_by("pk").iterator(chunk_size=200)
    while batch := list(islice(pending, 200)):
        keys = {
            binding.pk: [
                salted_hmac(
                    "imkerverein.outbox.invitation.event", str(binding.invitation_id),
                    secret=secret, algorithm="sha256",
                ).hexdigest()
                for secret in secrets
            ]
            for binding in batch
        }
        events = dict(outbox.filter(
            kind="invitation", dedup_key__in=[key for values in keys.values() for key in values],
        ).values_list("dedup_key", "pk"))
        linked = []
        for binding in batch:
            matches = {events[key] for key in keys[binding.pk] if key in events}
            if len(matches) == 1:
                binding.mail_event_id = matches.pop()
                linked.append(binding)
        if linked:
            bindings.bulk_update(linked, ["mail_event"], batch_size=200)


class Migration(migrations.Migration):
    dependencies = [
        ("members", "0019_member_export_run"),
        ("notifications", "0002_outbox"),
    ]
    operations = [
        migrations.AddField(
            model_name="memberinvitation",
            name="mail_event",
            field=models.OneToOneField(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name="+", to="notifications.outboxmessage",
            ),
        ),
        migrations.RunPython(link_existing_events, migrations.RunPython.noop),
    ]
