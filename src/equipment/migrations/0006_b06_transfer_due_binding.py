import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.utils.dateparse import parse_datetime


def _latest_event_due(events_by_transfer, transfer_id):
    history = events_by_transfer.get(str(transfer_id), [])
    return history[-1][1] if history else None


def bind_transfer_due_at_safely(apps, schema_editor):
    alias = schema_editor.connection.alias
    LoanTransfer = apps.get_model("equipment", "LoanTransfer")
    Loan = apps.get_model("equipment", "Loan")
    LoanEvent = apps.get_model("equipment", "LoanEvent")
    EquipmentAudit = apps.get_model("equipment", "EquipmentAudit")
    loan_due = dict(Loan.objects.using(alias).values_list("pk", "due_at"))
    events_by_transfer = {}
    for event in LoanEvent.objects.using(alias).order_by("created_at", "pk").iterator():
        details = event.details if isinstance(event.details, dict) else {}
        transfer_id = details.get("transfer_id")
        due = details.get("due_at")
        if not transfer_id or not due:
            continue
        parsed = parse_datetime(due) if isinstance(due, str) else None
        if parsed is not None:
            events_by_transfer.setdefault(str(transfer_id), []).append(
                (event.created_at, parsed),
            )
    for transfer in LoanTransfer.objects.using(alias).all().iterator():
        if transfer.status in ("pending", "accepted"):
            current_due = loan_due.get(transfer.loan_id)
            if current_due is None:
                raise RuntimeError("Cannot bind open loan transfer due date.")
            previous_due = _latest_event_due(events_by_transfer, transfer.pk)
            was_accepted = transfer.status == "accepted"
            previous_status = transfer.status
            previous_confirmed_by_id = transfer.confirmed_by_id
            previous_confirmed_at = transfer.confirmed_at
            previous_confirmed_offline = transfer.confirmed_offline
            previous_confirmation_note = transfer.confirmation_note
            transfer.due_at = current_due
            transfer.revision += 1
            fields = ["due_at", "revision"]
            if was_accepted:
                transfer.status = "pending"
                transfer.confirmed_by_id = None
                transfer.confirmed_at = None
                transfer.confirmed_offline = False
                transfer.confirmation_note = ""
                fields += [
                    "status", "confirmed_by", "confirmed_at", "confirmed_offline",
                    "confirmation_note",
                ]
            transfer.save(update_fields=fields)
            EquipmentAudit.objects.using(alias).create(
                actor_id=None,
                loan_id=transfer.loan_id,
                action="loan_transfer_due_changed",
                details={
                    "transfer_id": str(transfer.pk),
                    "from_member_id": str(transfer.from_member_id),
                    "to_member_id": str(transfer.to_member_id),
                    "member_id": str(transfer.from_member_id),
                    "source": transfer.source,
                    "note": transfer.note,
                    "due_at": current_due.isoformat(),
                    "previous_due_at": previous_due.isoformat() if previous_due else "",
                    "revision": transfer.revision,
                    "invalidated_confirmation": was_accepted,
                    "previous_status": previous_status,
                    "reported_by_id": str(transfer.reported_by_id),
                    "confirmed_by_id": (
                        str(previous_confirmed_by_id)
                        if previous_confirmed_by_id is not None else ""
                    ),
                    "confirmed_at": (
                        previous_confirmed_at.isoformat()
                        if previous_confirmed_at is not None else ""
                    ),
                    "confirmed_offline": bool(previous_confirmed_offline),
                    "confirmation_note": previous_confirmation_note,
                    "automatic_migration": True,
                    "migration": "0006_b06_transfer_due_binding",
                },
            )
            continue
        historical_due = _latest_event_due(events_by_transfer, transfer.pk)
        if historical_due is not None:
            transfer.due_at = historical_due
            transfer.save(update_fields=["due_at"])


def guard_due_binding_rollback(apps, schema_editor):
    alias = schema_editor.connection.alias
    EquipmentAudit = apps.get_model("equipment", "EquipmentAudit")
    if EquipmentAudit.objects.using(alias).filter(
        actor__isnull=True, action="loan_transfer_due_changed",
    ).exists():
        raise RuntimeError("Rollback would discard automatic migration audit evidence.")


class Migration(migrations.Migration):

    dependencies = [
        ("equipment", "0005_b06_review_hardening"),
    ]

    operations = [
        migrations.AlterField(
            model_name="equipmentaudit",
            name="actor",
            field=models.ForeignKey(
                blank=True, null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+", to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="loantransfer",
            name="due_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(bind_transfer_due_at_safely, guard_due_binding_rollback),
    ]
