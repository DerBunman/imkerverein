from typing import ClassVar
from uuid import uuid4

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateRangeField, RangeOperators
from django.db import models
from django.db.models.functions import ExtractYear, Lower
from django.utils import timezone

PERSON_KINDS = (
    ("unknown", "Ungeklärt"),
    ("adult", "Natürliche Person, volljährig"),
    ("minor", "Natürliche Person, minderjährig bei Aufnahme"),
    ("legal", "Juristische Person"),
)


BEEKEEPING_KINDS = (
    ("keeping", "Hält bereits Bienenvölker"),
    ("planning", "Möchte mit der Imkerei beginnen"),
    ("supporting", "Unterstützt den Verein ohne eigene Bienenhaltung"),
)


class Member(models.Model):
    """Stable club identity; optional account binding is owned by #39."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False, serialize=False)
    member_number = models.CharField(max_length=40, unique=True, editable=False)
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="club_member")
    salutation = models.CharField(max_length=80, blank=True)
    birth_date = models.DateField(null=True, blank=True)
    given_names = models.CharField(max_length=150)
    family_name = models.CharField(max_length=150)
    person_kind = models.CharField(max_length=12, choices=PERSON_KINDS, default="unknown")
    organization_name = models.CharField(max_length=200, blank=True, default="")
    street = models.CharField(max_length=200, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    locality = models.CharField(max_length=160, blank=True)
    phone = models.CharField(max_length=80, blank=True)
    mobile = models.CharField(max_length=80, blank=True)
    contact_email = models.EmailField(blank=True)
    initial_beekeeping = models.CharField(max_length=12, choices=BEEKEEPING_KINDS, blank=True, default="")
    initial_colony_count = models.PositiveIntegerField(null=True, blank=True)
    initial_reported_on = models.DateField(null=True, blank=True)
    legacy_source = models.CharField(max_length=100, blank=True)
    legacy_reference = models.CharField(max_length=100, blank=True)
    first_entry_year = models.PositiveSmallIntegerField(null=True, blank=True)
    first_entry_date = models.DateField(null=True, blank=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    rights_suspended = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(name="members_person_kind_valid",
                                   condition=models.Q(person_kind__in=["unknown", "adult", "minor", "legal"])),
            models.CheckConstraint(name="members_organization_pair", condition=(
                (models.Q(person_kind="legal") & ~models.Q(organization_name=""))
                | (~models.Q(person_kind="legal") & models.Q(organization_name=""))
            )),
            models.CheckConstraint(name="members_number_not_blank", condition=~models.Q(member_number="")),
            models.CheckConstraint(name="members_names_not_blank", condition=~models.Q(given_names="") & ~models.Q(family_name="")),
            models.CheckConstraint(name="members_entry_year_range", condition=(models.Q(first_entry_year__isnull=True) | models.Q(first_entry_year__gte=1, first_entry_year__lte=9999))),
            models.CheckConstraint(name="members_entry_date_precision", condition=(models.Q(first_entry_date__isnull=True) | (models.Q(first_entry_year__isnull=False) & models.Q(first_entry_year=ExtractYear("first_entry_date"))))),
        ]

    @property
    def display_name(self):
        return self.organization_name if self.person_kind == "legal" else f"{self.given_names} {self.family_name}"


class MembershipType(models.Model):
    """Configurable label and statutory category; no implicit technical permissions."""

    class StatutoryClass(models.TextChoices):
        UNCLASSIFIED = "unclassified", "Nicht zugeordnet"
        ORDINARY = "ordinary", "Ordentliche Mitgliedschaft"
        PASSIVE = "passive", "Fördernde Mitgliedschaft"
        HONORARY = "honorary", "Ehrenmitgliedschaft"

    colony_reporting_default = models.BooleanField(null=True, blank=True)
    statutory_class = models.CharField(max_length=16, choices=StatutoryClass.choices, default="unclassified")
    key = models.CharField(max_length=40, unique=True, editable=False)
    name = models.CharField(max_length=120, unique=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    archived_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(name="members_archived_type_inactive", condition=(
                models.Q(archived_at__isnull=True) | models.Q(is_active=False))),
            models.UniqueConstraint(Lower("name"), name="members_type_name_ci_unique"),
            models.CheckConstraint(name="members_type_statutory_class", condition=models.Q(
                statutory_class__in=["unclassified", "ordinary", "passive", "honorary"])),
            models.CheckConstraint(name="members_type_nonempty", condition=~models.Q(key="") & ~models.Q(name="")),
        ]


class MembershipTypeVersion(models.Model):
    """Unapproved policy drafts are not effective, even when flags are populated."""

    membership_type = models.ForeignKey("MembershipType", on_delete=models.PROTECT, related_name="versions")
    valid_from = models.DateField(null=True, blank=True)
    valid_until = models.DateField(null=True, blank=True)
    local_fee_exempt = models.BooleanField(null=True, blank=True)
    colony_reporting_required = models.BooleanField(null=True, blank=True)
    voting_eligible = models.BooleanField(null=True, blank=True)
    collective_orders_eligible = models.BooleanField(null=True, blank=True)
    equipment_loans_eligible = models.BooleanField(null=True, blank=True)
    default_association_fee_group = models.CharField(max_length=80, blank=True)
    superseded = models.BooleanField(default=False, editable=False)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(name="members_type_version_interval", condition=(
                models.Q(superseded=False) & (
                    models.Q(valid_from__isnull=True, valid_until__isnull=True)
                    | (models.Q(valid_from__isnull=False) & (
                        models.Q(valid_until__isnull=True) | models.Q(valid_until__gt=models.F("valid_from"))
                    ))
                ) | models.Q(superseded=True, approved_at__isnull=False, valid_from__isnull=False,
                             valid_until__isnull=False, valid_until=models.F("valid_from"))
            )),
            models.CheckConstraint(name="members_type_approval_pair", condition=(models.Q(approved_at__isnull=True, approved_by__isnull=True) | models.Q(approved_at__isnull=False, approved_by__isnull=False, valid_from__isnull=False))),
            ExclusionConstraint(name="members_type_approved_no_overlap", expressions=[
                ("membership_type", RangeOperators.EQUAL),
                (models.Func("valid_from", "valid_until", models.Value("[)"),
                             function="DATERANGE", output_field=DateRangeField()), RangeOperators.OVERLAPS),
            ], condition=models.Q(approved_at__isnull=False)),
        ]


class Membership(models.Model):
    """Exact, half-open type intervals. No record means unresolved type, not a default."""

    member = models.ForeignKey("Member", on_delete=models.PROTECT, related_name="memberships")
    membership_type = models.ForeignKey("MembershipType", on_delete=models.PROTECT, related_name="memberships")
    valid_from = models.DateField()
    valid_until = models.DateField(null=True, blank=True)
    superseded = models.BooleanField(default=False, editable=False)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(name="members_membership_interval", condition=(
                models.Q(superseded=False) & (models.Q(valid_until__isnull=True) | models.Q(valid_until__gt=models.F("valid_from")))
                | models.Q(superseded=True, valid_until__isnull=False, valid_until=models.F("valid_from"))
            )),
            ExclusionConstraint(name="members_membership_no_overlap", expressions=[
                ("member", RangeOperators.EQUAL),
                (models.Func("valid_from", "valid_until", models.Value("[)"),
                             function="DATERANGE", output_field=DateRangeField()), RangeOperators.OVERLAPS),
            ]),
        ]


class MembershipStatusPeriod(models.Model):
    """Status history independent of the membership type and authentication account."""

    member = models.ForeignKey("Member", on_delete=models.PROTECT, related_name="status_periods")
    status = models.CharField(max_length=16, choices=[("pending", "Offen"), ("active", "Aktiv"), ("suspended", "Gesperrt"), ("ended", "Ausgetreten"), ("deceased", "Verstorben"), ("excluded", "Ausgeschlossen"), ("dissolved", "Aufgelöst")])
    valid_from = models.DateField()
    valid_until = models.DateField(null=True, blank=True)
    superseded = models.BooleanField(default=False, editable=False)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(name="members_status_interval", condition=(
                models.Q(superseded=False) & (models.Q(valid_until__isnull=True) | models.Q(valid_until__gt=models.F("valid_from")))
                | models.Q(superseded=True, valid_until__isnull=False, valid_until=models.F("valid_from"))
            )),
            models.CheckConstraint(name="members_status_valid", condition=models.Q(status__in=["pending", "active", "suspended", "ended", "deceased", "excluded", "dissolved"])),
            ExclusionConstraint(name="members_status_no_overlap", expressions=[
                ("member", RangeOperators.EQUAL),
                (models.Func("valid_from", "valid_until", models.Value("[)"),
                             function="DATERANGE", output_field=DateRangeField()), RangeOperators.OVERLAPS),
            ]),
        ]


class HonoraryAward(models.Model):
    """Separate honorary distinction, without deciding whether it has additive policy effect."""

    member = models.ForeignKey("Member", on_delete=models.PROTECT, related_name="honorary_awards")
    valid_from = models.DateField()
    valid_until = models.DateField(null=True, blank=True)
    resolution_reference = models.CharField(max_length=160, blank=True)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(name="members_honorary_interval", condition=(models.Q(valid_until__isnull=True) | models.Q(valid_until__gt=models.F("valid_from")))),
            ExclusionConstraint(name="members_honorary_no_overlap", expressions=[
                ("member", RangeOperators.EQUAL),
                (models.Func("valid_from", "valid_until", models.Value("[)"),
                             function="DATERANGE", output_field=DateRangeField()), RangeOperators.OVERLAPS),
            ]),
        ]


class MembershipPolicyVersion(models.Model):
    """Explicit B01 policy mode; unconfirmed and draft modes confer no rights or fee rules."""

    mode = models.CharField(max_length=16, default="unconfirmed", choices=[("unconfirmed", "Ungeklärt"), ("exclusive", "Eigenständiger Typ"), ("additive", "Zusätzliche Auszeichnung")])
    valid_from = models.DateField(null=True, blank=True)
    valid_until = models.DateField(null=True, blank=True)
    resolution_reference = models.CharField(max_length=160, blank=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(name="members_policy_interval", condition=(models.Q(valid_from__isnull=True, valid_until__isnull=True) | (models.Q(valid_from__isnull=False) & (models.Q(valid_until__isnull=True) | models.Q(valid_until__gt=models.F("valid_from")))))),
            models.CheckConstraint(name="members_policy_mode_valid", condition=models.Q(mode__in=["unconfirmed", "exclusive", "additive"])),
            models.CheckConstraint(name="members_policy_approval_pair", condition=(models.Q(approved_at__isnull=True, approved_by__isnull=True) | (models.Q(approved_at__isnull=False, approved_by__isnull=False, valid_from__isnull=False, mode__in=["exclusive", "additive"]) & ~models.Q(resolution_reference="")))),
            ExclusionConstraint(name="members_policy_no_overlap", expressions=[
                (models.Func("valid_from", "valid_until", models.Value("[)"),
                             function="DATERANGE", output_field=DateRangeField()), RangeOperators.OVERLAPS),
            ], condition=models.Q(approved_at__isnull=False)),
        ]


class MembershipTypeAudit(models.Model):
    """Append-only domain audit written in the same transaction as the change."""

    membership_type = models.ForeignKey(
        MembershipType, on_delete=models.PROTECT, related_name="audit_events",
    )
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    action = models.CharField(max_length=32)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)


class MemberImportRun(models.Model):
    """Minimal import audit; no raw CSV, names or contact values."""

    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    created_count = models.PositiveIntegerField(default=0)
    updated_count = models.PositiveIntegerField(default=0)
    unchanged_count = models.PositiveIntegerField(default=0)
    skipped_count = models.PositiveIntegerField(default=0)
    changes = models.JSONField(default=list)


class MemberExportRun(models.Model):
    """Audit of a generated export; no search text, contacts or file contents."""

    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    file_format = models.CharField(max_length=8)
    row_count = models.PositiveIntegerField()
    columns = models.JSONField(default=list)
    as_of = models.DateField()
    filtered = models.BooleanField()


class MembershipApplication(models.Model):
    """An email-verified request, not a member, account or approved type assignment."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False, serialize=False)
    salutation = models.CharField(max_length=80, blank=True, default="")
    birth_date = models.DateField(null=True, blank=True)
    mobile = models.CharField(max_length=80, blank=True, default="")
    beekeeping = models.CharField(max_length=12, choices=BEEKEEPING_KINDS, blank=True, default="")
    colony_count = models.PositiveIntegerField(null=True, blank=True)
    applicant_message = models.TextField(max_length=2000, blank=True, default="")
    statute_acknowledged = models.BooleanField(null=True, blank=True)
    given_names = models.CharField(max_length=150)
    family_name = models.CharField(max_length=150)
    person_kind = models.CharField(max_length=12, choices=PERSON_KINDS, default="unknown")
    organization_name = models.CharField(max_length=200, blank=True, default="")
    email = models.EmailField()
    street = models.CharField(max_length=200, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    locality = models.CharField(max_length=160, blank=True)
    phone = models.CharField(max_length=80, blank=True)
    # Historical prototype input, never used for admission.
    requested_type = models.ForeignKey("MembershipType", on_delete=models.PROTECT, related_name="applications",
                                       null=True, blank=True, editable=False)
    token_digest = models.CharField(max_length=64, unique=True, null=True, blank=True, editable=False)
    notice_version = models.CharField(max_length=24)
    created_at = models.DateTimeField()
    expires_at = models.DateTimeField()
    verified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(name="members_app_person_kind_valid",
                                   condition=models.Q(person_kind__in=["unknown", "adult", "minor", "legal"])),
            models.CheckConstraint(name="members_app_organization_pair", condition=(
                (models.Q(person_kind="legal") & ~models.Q(organization_name=""))
                | (~models.Q(person_kind="legal") & models.Q(organization_name=""))
            )),
            models.CheckConstraint(condition=~models.Q(given_names="") & ~models.Q(family_name=""), name="members_application_names"),
            models.CheckConstraint(condition=models.Q(email=Lower("email")) & ~models.Q(email=""), name="members_application_email"),
            models.CheckConstraint(condition=models.Q(expires_at__gt=models.F("created_at")), name="members_application_expiry"),
            models.CheckConstraint(condition=(models.Q(verified_at__isnull=True, token_digest__isnull=False) | models.Q(verified_at__isnull=False, token_digest__isnull=True, verified_at__gte=models.F("created_at"), verified_at__lt=models.F("expires_at"))), name="members_application_verification"),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["email", "expires_at"], name="members_app_email_expiry"),
            models.Index(fields=["verified_at", "created_at"], name="members_app_verified_created"),
        ]


class MemberChange(models.Model):
    """Protected domain audit; only changed, explicitly allowed values, never secrets."""

    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="changes")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    action = models.CharField(max_length=32)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)


class ProfileChangeRequest(models.Model):
    """One protected-field proposal, resolved once by member administration."""

    FIELDS = (
        ("salutation", "Anrede"), ("given_names", "Vorname"),
        ("family_name", "Nachname"), ("birth_date", "Geburtsdatum"),
    )
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="profile_requests")
    requester = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    field = models.CharField(max_length=16, choices=FIELDS)
    old_value = models.CharField(max_length=150, blank=True)
    new_value = models.CharField(max_length=150, blank=True)
    reason = models.CharField(max_length=300)
    created_at = models.DateTimeField(auto_now_add=True)
    outcome = models.CharField(max_length=9, choices=[
        ("pending", "Offen"), ("approved", "Genehmigt"), ("rejected", "Abgelehnt"),
        ("withdrawn", "Zurückgezogen"),
    ], default="pending")
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                   related_name="+", null=True, blank=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    decision_reason = models.CharField(max_length=300, blank=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["member", "field"], condition=models.Q(outcome="pending"),
                                    name="members_profile_pending_field"),
            models.CheckConstraint(name="members_profile_decision_pair", condition=(
                models.Q(outcome="pending", decided_by__isnull=True, decided_at__isnull=True, decision_reason="")
                | (models.Q(outcome__in=["approved", "rejected", "withdrawn"], decided_by__isnull=False,
                            decided_at__isnull=False) & ~models.Q(decision_reason=""))
            )),
        ]


class ApplicationDecision(models.Model):
    """One immutable decision per verified application; admission is atomic."""

    application = models.OneToOneField(MembershipApplication, on_delete=models.PROTECT, related_name="decision")
    member = models.OneToOneField(Member, on_delete=models.PROTECT, null=True, blank=True,
                                  related_name="admission_decision")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    outcome = models.CharField(max_length=12, choices=[("approved", "Aufgenommen"), ("rejected", "Abgelehnt")])
    decision_date = models.DateField(null=True, blank=True)
    resolution_reference = models.CharField(max_length=200, blank=True, default="")
    representation_reference = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(name="members_application_decision_pair", condition=(
                models.Q(outcome="approved", member__isnull=False)
                | models.Q(outcome="rejected", member__isnull=True)
            )),
        ]


class MemberInvitation(models.Model):
    """Stable member identity bound to a single existing invitation."""

    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="account_invitations")
    invitation = models.OneToOneField("accounts.Invitation", on_delete=models.PROTECT, related_name="member_binding")
    mail_event = models.OneToOneField(
        "notifications.OutboxMessage", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

class MemberLifecycleEvent(models.Model):
    """Effective-dated, explicitly recorded domain events; never delete history."""

    class Kind(models.TextChoices):
        RESIGN = "resign", "Austritt"
        EXCLUDE = "exclude", "Ausschluss"
        DEATH = "death", "Tod"
        DISSOLVE = "dissolve", "Auflösung juristischer Person"
        TYPE_CHANGE = "type_change", "Typwechsel"
        REJOIN = "rejoin", "Wiederaufnahme"
        ARCHIVE = "archive", "Archivierung"
        APPEAL = "appeal", "Berufung"
        DEATH_CORRECT = "death_correct", "Todesfall korrigiert"
        RESIGN_CORRECT = "resign_correct", "Kündigungseintrag korrigiert"
        EVENT_CORRECT = "event_correct", "Mitgliedschaftsvorgang korrigiert"

    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="lifecycle_events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    kind = models.CharField(max_length=16, choices=Kind.choices)
    effective_date = models.DateField()
    notice_date = models.DateField(null=True, blank=True)
    reference = models.CharField(max_length=200)
    related_event = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True,
                                      related_name="related_events")
    created_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(name="members_lifecycle_kind_valid",
                                   condition=models.Q(kind__in=["resign", "exclude", "death", "dissolve",
                                                               "type_change", "rejoin", "archive", "appeal", "death_correct", "resign_correct", "event_correct"])),
            models.CheckConstraint(name="members_lifecycle_reference_required",
                                   condition=~models.Q(reference="")),
            models.CheckConstraint(name="members_lifecycle_notice_pair", condition=(
                models.Q(kind="resign", notice_date__isnull=False)
                | (~models.Q(kind="resign") & models.Q(notice_date__isnull=True))
            )),
            models.CheckConstraint(name="members_lifecycle_appeal_pair", condition=(
                models.Q(kind__in=["appeal", "death_correct", "resign_correct", "event_correct"], related_event__isnull=False)
                | (~models.Q(kind__in=["appeal", "death_correct", "resign_correct", "event_correct"]) & models.Q(related_event__isnull=True))
            )),
            models.UniqueConstraint(fields=["related_event"],
                                    condition=models.Q(kind__in=["death_correct", "resign_correct", "event_correct"]),
                                    name="members_event_correction_once"),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["processed_at", "effective_date"], name="members_lifecycle_due"),
        ]


class MemberEmailChange(models.Model):
    """Single-use verification of a new login address for an existing account."""

    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="email_changes")
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    new_email = models.EmailField()
    old_email_digest = models.CharField(max_length=64)
    credential_digest = models.CharField(max_length=64)
    token_digest = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField()
    completed_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["user"], condition=models.Q(completed_at__isnull=True, revoked_at__isnull=True),
                                    name="members_email_one_pending"),
            models.CheckConstraint(condition=models.Q(expires_at__gt=models.F("created_at")),
                                   name="members_email_interval"),
            models.CheckConstraint(condition=models.Q(completed_at__isnull=True) | models.Q(
                revoked_at__isnull=True, completed_at__gte=models.F("created_at"), completed_at__lt=models.F("expires_at")),
                name="members_email_completed_valid"),
        ]


class ColonyReportingYear(models.Model):
    """Explicit club configuration; no automatically assumed deadline."""

    year = models.PositiveSmallIntegerField(primary_key=True)
    reference_date = models.DateField()
    opens_on = models.DateField()
    closes_on = models.DateField()
    notify_on_creation = models.BooleanField(default=True)
    reminder_days = models.PositiveSmallIntegerField(default=7)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(name="members_colony_reminder_days", condition=models.Q(reminder_days__lte=30)),
            models.CheckConstraint(name="members_colony_year_dates", condition=(
                models.Q(year__gte=1900, year__lte=9999)
                & models.Q(reference_date__year=models.F("year"))
                & models.Q(closes_on__gte=models.F("opens_on"))
            )),
        ]


class ColonyCount(models.Model):
    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="colony_counts")
    reporting_year = models.ForeignKey(ColonyReportingYear, on_delete=models.PROTECT, related_name="reports")
    current_revision = models.OneToOneField(
        "ColonyCountRevision", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["member", "reporting_year"], name="members_colony_one_year"),
        ]


class ColonyCountRevision(models.Model):
    """Append-only through the colony service; no edit/delete endpoint."""

    report = models.ForeignKey(ColonyCount, on_delete=models.PROTECT, related_name="revisions")
    number = models.PositiveIntegerField()
    count = models.PositiveIntegerField()
    reference_date = models.DateField()
    reported_at = models.DateTimeField(auto_now_add=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    reason = models.CharField(max_length=300, blank=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["report", "number"], name="members_colony_revision_unique"),
            models.CheckConstraint(name="members_colony_revision_number", condition=models.Q(number__gte=1)),
            models.CheckConstraint(name="members_colony_revision_reason", condition=(
                models.Q(number=1) | ~models.Q(reason="")
            )),
        ]


class ColonyReminderEvent(models.Model):
    """Durable deduplication independent of the outbox's short retention."""

    member = models.ForeignKey(Member, on_delete=models.PROTECT, related_name="+")
    reporting_year = models.ForeignKey(ColonyReportingYear, on_delete=models.PROTECT, related_name="+")
    phase = models.CharField(max_length=8, choices=[("initial", "Anlage"), ("deadline", "Frist")])
    mail_event = models.ForeignKey(
        "notifications.OutboxMessage", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["member", "reporting_year", "phase"],
                                    name="members_colony_reminder_once"),
        ]


class ColonyYearChange(models.Model):
    """Append-only audit of changes to the annual reporting configuration."""

    reporting_year = models.ForeignKey(ColonyReportingYear, on_delete=models.PROTECT, related_name="changes")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    reason = models.CharField(max_length=300)
    before = models.JSONField()
    after = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)


class ProtectedDocument(models.Model):
    """Private, immutable audience and stable identity for a document's revisions."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    title = models.CharField(max_length=180)
    owner = models.ForeignKey(Member, null=True, blank=True, on_delete=models.PROTECT, related_name="documents")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    draft = models.ForeignKey("ProtectedDocumentRevision", null=True, blank=True, on_delete=models.PROTECT,
                              related_name="+")
    published = models.ForeignKey("ProtectedDocumentRevision", null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="+")
    generation = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)


class ProtectedDocumentRevision(models.Model):
    document = models.ForeignKey(ProtectedDocument, on_delete=models.PROTECT, related_name="revisions")
    number = models.PositiveIntegerField()
    payload = models.BinaryField()
    size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["document", "number"], name="members_private_doc_revision_unique"),
            models.CheckConstraint(condition=models.Q(size__gte=1, size__lte=4194304),
                                   name="members_private_doc_size"),
        ]


class ProtectedDocumentEvent(models.Model):
    document = models.ForeignKey(ProtectedDocument, on_delete=models.PROTECT, related_name="events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    action = models.CharField(max_length=16)
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    reason = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class PublicProfilePreference(models.Model):
    """Self-approved public snapshot; no private member fields in the public projection."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    member = models.OneToOneField(Member, on_delete=models.PROTECT, related_name="public_preference")
    enabled = models.BooleanField(default=False)
    fields = models.JSONField(default=dict)
    image = models.BinaryField(default=bytes, blank=True)
    image_suffix = models.CharField(max_length=3, blank=True)
    image_size = models.PositiveIntegerField(default=0)
    consent_user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    consent_status = models.ForeignKey(MembershipStatusPeriod, on_delete=models.PROTECT, related_name="+")
    generation = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)


class PublicProfileEvent(models.Model):
    preference = models.ForeignKey(PublicProfilePreference, on_delete=models.PROTECT, related_name="events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    changed_fields = models.JSONField(default=list)
    created_at = models.DateTimeField(auto_now_add=True)
