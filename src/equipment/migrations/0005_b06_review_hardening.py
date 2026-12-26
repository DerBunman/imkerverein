import django.db.models.deletion
from django.db import migrations, models


def backfill_notice_members(apps, schema_editor):
    alias = schema_editor.connection.alias
    EquipmentNotice = apps.get_model("equipment", "EquipmentNotice")
    Reservation = apps.get_model("equipment", "Reservation")
    Loan = apps.get_model("equipment", "Loan")
    LoanTransfer = apps.get_model("equipment", "LoanTransfer")
    reservation_members = dict(
        Reservation.objects.using(alias).values_list("pk", "member_id"),
    )
    loan_members = dict(Loan.objects.using(alias).values_list("pk", "member_id"))
    transfers = {}
    for transfer in LoanTransfer.objects.using(alias).order_by("created_at", "pk").values(
        "loan_id", "from_member_id", "to_member_id", "status", "decided_at", "created_at",
    ):
        transfers.setdefault(transfer["loan_id"], []).append(transfer)
    for notice in EquipmentNotice.objects.using(alias).all().iterator():
        if notice.reservation_id:
            member_id = reservation_members.get(notice.reservation_id)
        elif notice.loan_id:
            loan_transfers = transfers.get(notice.loan_id, [])
            member_id = (
                loan_transfers[0]["from_member_id"] if loan_transfers
                else loan_members.get(notice.loan_id)
            )
            approved = sorted(
                (
                    transfer for transfer in loan_transfers
                    if transfer["status"] == "approved" and transfer["decided_at"] is not None
                ),
                key=lambda transfer: transfer["decided_at"],
            )
            for transfer in approved:
                if transfer["decided_at"] <= notice.created_at:
                    member_id = transfer["to_member_id"]
                else:
                    break
        else:
            member_id = None
        if member_id is not None and notice.member_id != member_id:
            notice.member_id = member_id
            notice.save(update_fields=["member"])
    missing = EquipmentNotice.objects.using(alias).filter(member__isnull=True).exists()
    if missing:
        raise RuntimeError("Cannot backfill equipment notice member binding.")


def guard_offline_confirmations(apps, schema_editor):
    alias = schema_editor.connection.alias
    LoanTransfer = apps.get_model("equipment", "LoanTransfer")
    if LoanTransfer.objects.using(alias).filter(confirmed_offline=True).exists():
        raise RuntimeError("Rollback would discard offline transfer confirmations.")
    EquipmentNotice = apps.get_model("equipment", "EquipmentNotice")
    duplicate_cycles = (
        EquipmentNotice.objects.using(alias)
        .exclude(state="superseded")
        .filter(kind__in=("loan_due_soon", "loan_overdue"), loan_id__isnull=False)
        .values(
            "loan_id", "kind", "reminder_due_at", "reminder_scheduled_for",
        )
        .annotate(total=models.Count("pk"))
        .filter(total__gt=1)
    )
    if duplicate_cycles.exists():
        raise RuntimeError("Rollback would collapse member-bound reminder cycles.")


class Migration(migrations.Migration):

    dependencies = [
        ("equipment", "0004_b06_loan_transfers"),
    ]

    operations = [
        migrations.AddField(
            model_name="loantransfer",
            name="confirmed_offline",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="loantransfer",
            name="confirmation_note",
            field=models.CharField(blank=True, default="", max_length=300),
        ),
        migrations.AddConstraint(
            model_name="loantransfer",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(confirmed_offline=False, confirmation_note="")
                    | (
                        models.Q(
                            confirmed_offline=True,
                            status__in=("accepted", "approved", "rejected", "cancelled"),
                            confirmed_by__isnull=False,
                            confirmed_at__isnull=False,
                        )
                        & ~models.Q(confirmation_note="")
                    )
                ),
                name="equipment_loan_transfer_offline_evidence",
            ),
        ),
        migrations.RemoveConstraint(
            model_name="loanevent",
            name="equipment_loan_event_action_valid",
        ),
        migrations.AlterField(
            model_name="loanevent",
            name="action",
            field=models.CharField(
                choices=[
                    ("issued", "Ausgabe dokumentiert"),
                    ("extension_requested", "Verlängerung beantragt"),
                    ("extension_approved", "Verlängerung genehmigt"),
                    ("extension_rejected", "Verlängerung abgelehnt"),
                    ("extension_superseded", "Verlängerung überholt"),
                    ("transfer_reported", "Weiterverleihung gemeldet"),
                    ("transfer_phone_recorded", "Telefonische Weiterverleihung dokumentiert"),
                    ("transfer_accepted", "Übernahme durch neues Mitglied bestätigt"),
                    ("transfer_offline_confirmed", "Übernahme durch Gerätewart dokumentiert"),
                    ("transfer_approved", "Weiterverleihung durch Gerätewart bestätigt"),
                    ("transfer_rejected", "Weiterverleihung abgelehnt"),
                    ("transfer_cancelled", "Weiterverleihung abgebrochen"),
                    ("returned", "Rückgabe dokumentiert"),
                    ("due_soon_reminder", "Fälligkeitserinnerung vorgemerkt"),
                    ("overdue_reminder", "Überfälligkeitserinnerung vorgemerkt"),
                ],
                max_length=32,
            ),
        ),
        migrations.AddConstraint(
            model_name="loanevent",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    action__in=(
                        "issued", "extension_requested", "extension_approved",
                        "extension_rejected", "extension_superseded",
                        "transfer_reported", "transfer_phone_recorded", "transfer_accepted",
                        "transfer_offline_confirmed", "transfer_approved", "transfer_rejected",
                        "transfer_cancelled", "returned", "due_soon_reminder", "overdue_reminder",
                    ),
                ),
                name="equipment_loan_event_action_valid",
            ),
        ),
        migrations.AddField(
            model_name="equipmentnotice",
            name="member",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="equipment_notices",
                to="members.member",
            ),
        ),
        migrations.RunPython(backfill_notice_members, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="equipmentnotice",
            name="member",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="equipment_notices",
                to="members.member",
            ),
        ),
        migrations.RemoveConstraint(
            model_name="equipmentnotice",
            name="equipment_notice_one_due_soon_per_cycle",
        ),
        migrations.RemoveConstraint(
            model_name="equipmentnotice",
            name="equipment_notice_one_overdue_per_cycle",
        ),
        migrations.AddConstraint(
            model_name="equipmentnotice",
            constraint=models.UniqueConstraint(
                condition=models.Q(
                    ("kind", "loan_due_soon"),
                    models.Q(("state", "superseded"), _negated=True),
                ),
                fields=("loan", "member", "reminder_due_at"),
                name="equipment_notice_one_due_soon_per_cycle",
            ),
        ),
        migrations.AddConstraint(
            model_name="equipmentnotice",
            constraint=models.UniqueConstraint(
                condition=models.Q(
                    ("kind", "loan_overdue"),
                    models.Q(("state", "superseded"), _negated=True),
                ),
                fields=("loan", "member", "reminder_due_at", "reminder_scheduled_for"),
                name="equipment_notice_one_overdue_per_cycle",
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop, guard_offline_confirmations),
    ]
