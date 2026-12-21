# Generated for #125: additive per-account in-app notification center.

import uuid

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models

KIND_CHOICES = [
    ('application_approved', 'Mitgliedsantrag aufgenommen'),
    ('application_rejected', 'Mitgliedsantrag abgelehnt'),
    ('profile_request_approved', 'Änderungswunsch genehmigt'),
    ('profile_request_rejected', 'Änderungswunsch abgelehnt'),
    ('membership_type_changed', 'Mitgliedschaftstyp geändert'),
    ('membership_rejoined', 'Wiederaufnahme dokumentiert'),
    ('membership_ended', 'Mitgliedschaftsende vorgemerkt'),
    ('membership_corrected', 'Mitgliedschaftseintrag korrigiert'),
    ('fee_assessment_issued', 'Jahresabrechnung erstellt'),
    ('fee_correction_billed', 'Korrigierte Jahresabrechnung erstellt'),
    ('fee_change_approved', 'Änderungsantrag zur Jahresmeldung freigegeben'),
    ('fee_change_rejected', 'Änderungsantrag zur Jahresmeldung abgelehnt'),
    ('event_registration_confirmed', 'Terminanmeldung bestätigt'),
    ('event_registration_waiting', 'Auf der Warteliste'),
    ('event_confirmed', 'Teilnahme bestätigt'),
    ('event_promoted', 'Von der Warteliste nachgerückt'),
    ('event_registration_cancelled', 'Terminanmeldung abgesagt'),
    ('event_removed', 'Von Termin abgemeldet'),
    ('event_cancelled', 'Termin abgesagt'),
    ('event_changed', 'Termin geändert'),
    ('event_reminder', 'Terminerinnerung'),
    ('equipment_reservation_confirmed', 'Gerätereservierung bestätigt'),
    ('equipment_reservation_rejected', 'Gerätereservierung abgelehnt'),
    ('equipment_reservation_cancelled', 'Gerätereservierung storniert'),
    ('equipment_extension_approved', 'Reservierungsverlängerung genehmigt'),
    ('equipment_extension_rejected', 'Reservierungsverlängerung abgelehnt'),
    ('equipment_loan_issued', 'Gerät ausgegeben'),
    ('equipment_loan_returned', 'Geräterückgabe dokumentiert'),
    ('equipment_loan_extension_approved', 'Leihverlängerung genehmigt'),
    ('equipment_loan_extension_rejected', 'Leihverlängerung abgelehnt'),
    ('equipment_loan_due_soon', 'Geräterückgabe steht an'),
    ('equipment_loan_overdue', 'Geräterückgabe überfällig'),
    ('order_confirmed', 'Bestellung bestätigt'),
    ('order_cancelled', 'Bestellung storniert'),
    ('order_pickup_ready', 'Bestellung abholbereit'),
    ('circular_notice', 'Neues Rundschreiben des Vereins'),
]
TARGET_CHOICES = [
    ('profile', 'Persönliche Daten'),
    ('profile_requests', 'Meine Änderungswünsche'),
    ('fees_own', 'Meine Beiträge'),
    ('notification_center', 'Benachrichtigungszentrale'),
    ('event', 'Termin'),
    ('equipment_reservation', 'Gerätereservierung'),
    ('equipment_loan', 'Geräteausleihe'),
    ('order', 'Bestellung'),
    ('fee_assessment', 'Jahresabrechnung'),
    ('colony_year', 'Jahresmeldung'),
]
AUDIT_ACTIONS = [
    ('create', 'Erstellt'),
    ('read', 'Gelesen'),
    ('read_all', 'Alle gelesen'),
    ('prune', 'Verdrängt'),
    ('opt_out', 'Abbestellt'),
    ('cancel', 'Storniert'),
]
KINDS = [key for key, _label in KIND_CHOICES]
TARGETS = [key for key, _label in TARGET_CHOICES]
AUDIT_ACTION_KEYS = [key for key, _label in AUDIT_ACTIONS]
ROUTE_TARGETS = ['profile', 'profile_requests', 'fees_own', 'notification_center']
OBJECT_TARGETS = ['event', 'equipment_reservation', 'equipment_loan', 'order', 'fee_assessment', 'colony_year']


def preserve_notifications(apps, schema_editor):
    alias = schema_editor.connection.alias
    for model_name in ("InAppNotification", "InAppNotificationAudit"):
        if apps.get_model("notifications", model_name).objects.using(alias).exists():
            raise RuntimeError("Rollback would discard in-app notifications or audit entries.")


class Migration(migrations.Migration):

    dependencies = [
        ("notifications", "0008_restore_generation_token"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="InAppNotification",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("kind", models.CharField(choices=KIND_CHOICES, max_length=48)),
                ("dedup_key", models.CharField(max_length=64)),
                ("target_kind", models.CharField(choices=TARGET_CHOICES, max_length=32)),
                ("target_id", models.CharField(blank=True, default="", max_length=128)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("read_at", models.DateTimeField(blank=True, null=True)),
                ("hidden_at", models.DateTimeField(blank=True, null=True)),
                ("user", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="in_app_notifications",
                    to=settings.AUTH_USER_MODEL,
                )),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(condition=models.Q(kind__in=KINDS), name="notif_kind_known"),
                    models.CheckConstraint(
                        condition=models.Q(target_kind__in=TARGETS), name="notif_target_kind_known",
                    ),
                    models.CheckConstraint(
                        condition=(
                            models.Q(target_kind__in=ROUTE_TARGETS, target_id="")
                            | (models.Q(target_kind__in=OBJECT_TARGETS) & ~models.Q(target_id=""))
                        ),
                        name="notif_target_pair",
                    ),
                    models.CheckConstraint(condition=~models.Q(dedup_key=""), name="notif_dedup_nonempty"),
                    models.UniqueConstraint(fields=("user", "dedup_key"), name="notif_user_dedup_unique"),
                ],
                "indexes": [
                    models.Index(
                        fields=["user", "read_at", "-created_at"], name="notif_user_read_created",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="InAppNotificationAudit",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("notification_id", models.UUIDField()),
                ("action", models.CharField(choices=AUDIT_ACTIONS, max_length=16)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("user", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT,
                    related_name="in_app_notification_audits",
                    to=settings.AUTH_USER_MODEL,
                )),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        condition=models.Q(action__in=AUDIT_ACTION_KEYS),
                        name="notif_audit_action_known",
                    ),
                    models.UniqueConstraint(
                        fields=("notification_id", "action"), name="notif_audit_once",
                    ),
                ],
                "indexes": [
                    models.Index(fields=["user", "created_at"], name="notif_audit_user_created"),
                ],
            },
        ),
        migrations.RunPython(migrations.RunPython.noop, preserve_notifications),
    ]
