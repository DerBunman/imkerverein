import uuid
from typing import ClassVar

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateRangeField, RangeOperators
from django.db import models


class FeeRecipient(models.Model):
    """Economic beneficiary; distinct from future remittance channel."""

    key = models.CharField(max_length=80, unique=True, editable=False)
    name = models.CharField(max_length=180, unique=True)
    is_active = models.BooleanField(default=True)
    generation = models.PositiveIntegerField(default=0)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=~models.Q(key="") & ~models.Q(name=""), name="fees_recipient_nonblank"),
        ]


class AssociationFeeGroup(models.Model):
    """Independent of local membership type."""

    key = models.CharField(max_length=80, unique=True, editable=False)
    name = models.CharField(max_length=180, unique=True)
    description = models.CharField(max_length=500, blank=True, default="")
    is_active = models.BooleanField(default=True)
    generation = models.PositiveIntegerField(default=0)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=~models.Q(key="") & ~models.Q(name=""), name="fees_group_nonblank"),
        ]


class FeeItem(models.Model):
    """Stable catalog identity. Rates snapshot these terms per year."""

    key = models.CharField(max_length=80, unique=True, editable=False)
    name = models.CharField(max_length=180, unique=True)
    recipient = models.ForeignKey("FeeRecipient", on_delete=models.PROTECT, related_name="items")
    purpose = models.CharField(max_length=500, blank=True, default="")
    basis = models.CharField(max_length=12, choices=[["annual", "Jährlich"], ["per_colony", "Je Volk"], ["both", "Jährlich und je Volk"]])
    scope = models.CharField(max_length=12, choices=[["type", "Mitgliedschaftstyp"], ["group", "Verbandsgruppe"]])
    required = models.BooleanField(default=True)
    option_group = models.CharField(max_length=80, blank=True, default="")
    is_active = models.BooleanField(default=True)
    generation = models.PositiveIntegerField(default=0)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=models.Q(basis__in=["annual", "per_colony", "both"], scope__in=["type", "group"]), name="fees_item_basis_scope"),
            models.CheckConstraint(condition=models.Q(required=False) | models.Q(option_group=""), name="fees_item_required_no_option"),
            models.CheckConstraint(condition=~models.Q(key="") & ~models.Q(name=""), name="fees_item_nonblank"),
        ]


class FeeSchedule(models.Model):
    """Annual draft version; approval will be a separate guarded action."""

    matrix_mode = models.BooleanField(default=True)
    year = models.PositiveSmallIntegerField()
    version = models.PositiveIntegerField()
    generation = models.PositiveIntegerField(default=0)
    reporting_date = models.DateField(null=True, blank=True)
    due_date = models.DateField(null=True, blank=True)
    late_report_deadline = models.DateField(null=True, blank=True)
    source_note = models.TextField(blank=True, default="")
    decision = models.CharField(max_length=500, blank=True, default="")
    approved_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["year", "version"], name="fees_schedule_year_version"),
            models.CheckConstraint(condition=models.Q(year__gte=1900, year__lte=9999, version__gte=1), name="fees_schedule_valid_year"),
            models.CheckConstraint(condition=(models.Q(approved_at__isnull=True, approved_by__isnull=True) | models.Q(approved_at__isnull=False, approved_by__isnull=False)), name="fees_schedule_approval_pair"),
        ]


class FeeRate(models.Model):
    """Versioned terms; null means unknown for each applicable amount."""

    schedule = models.ForeignKey("FeeSchedule", on_delete=models.PROTECT, related_name="rates")
    item = models.ForeignKey("FeeItem", on_delete=models.PROTECT, related_name="rates")
    membership_type = models.ForeignKey("members.MembershipType", on_delete=models.PROTECT, related_name="fee_rates", null=True, blank=True)
    association_group = models.ForeignKey("AssociationFeeGroup", on_delete=models.PROTECT, related_name="rates", null=True, blank=True)
    label = models.CharField(max_length=180)
    recipient = models.ForeignKey("FeeRecipient", on_delete=models.PROTECT, related_name="rates")
    recipient_name = models.CharField(max_length=180)
    purpose = models.CharField(max_length=500, blank=True, default="")
    basis = models.CharField(max_length=12, choices=[["annual", "Jährlich"], ["per_colony", "Je Volk"], ["both", "Jährlich und je Volk"]])
    scope = models.CharField(max_length=12, choices=[["type", "Mitgliedschaftstyp"], ["group", "Verbandsgruppe"]])
    required = models.BooleanField()
    option_group = models.CharField(max_length=80, blank=True, default="")
    annual_cents = models.PositiveBigIntegerField(null=True, blank=True)
    per_colony_cents = models.PositiveBigIntegerField(null=True, blank=True)
    enabled = models.BooleanField(default=True)
    source_note = models.CharField(max_length=500, blank=True, default="")

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["schedule", "item", "membership_type", "association_group"], name="fees_rate_scope_unique", nulls_distinct=False),
            models.CheckConstraint(condition=(models.Q(scope="type", membership_type__isnull=False, association_group__isnull=True) | models.Q(scope="group", membership_type__isnull=True, association_group__isnull=False) | models.Q(enabled=False, membership_type__isnull=True, association_group__isnull=True, scope__in=["type", "group"])), name="fees_rate_scope_valid"),
            models.CheckConstraint(condition=models.Q(basis__in=["annual", "per_colony", "both"]), name="fees_rate_basis_valid"),
            models.CheckConstraint(condition=(models.Q(basis="annual", per_colony_cents__isnull=True) | models.Q(basis="per_colony", annual_cents__isnull=True) | models.Q(basis="both")), name="fees_rate_amount_basis"),
            models.CheckConstraint(condition=models.Q(required=False) | models.Q(option_group=""), name="fees_rate_required_no_option"),
            models.CheckConstraint(condition=models.Q(annual_cents__isnull=True) | models.Q(annual_cents__lte=1000000000), name="fees_rate_annual_cents_limit"),
            models.CheckConstraint(condition=models.Q(per_colony_cents__isnull=True) | models.Q(per_colony_cents__lte=1000000000), name="fees_rate_per_colony_cents_limit"),
        ]


class MemberFeeGroup(models.Model):
    """Explicit evidenced association membership; no inferred assignment."""

    member = models.ForeignKey("members.Member", on_delete=models.PROTECT, related_name="fee_groups")
    group = models.ForeignKey("AssociationFeeGroup", on_delete=models.PROTECT, related_name="memberships")
    valid_from = models.DateField()
    valid_until = models.DateField(null=True, blank=True)
    evidence = models.CharField(max_length=500)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=models.Q(valid_until__isnull=True) | models.Q(valid_until__gt=models.F("valid_from")), name="fees_member_group_interval"),
            ExclusionConstraint(name="fees_member_group_no_overlap", expressions=[("member", RangeOperators.EQUAL), (models.Func("valid_from", "valid_until", models.Value("[)"), function="DATERANGE", output_field=DateRangeField()), RangeOperators.OVERLAPS)]),
        ]


class FeeAudit(models.Model):
    """Atomic before/after record for catalog or draft changes."""

    target_kind = models.CharField(max_length=24)
    target_id = models.PositiveBigIntegerField()
    action = models.CharField(max_length=24)
    before = models.JSONField(default=dict)
    after = models.JSONField(default=dict)
    reason = models.CharField(max_length=300)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)


class AnnualSelection(models.Model):
    """Append-only annual choice, including an explicit empty selection."""

    member = models.ForeignKey("members.Member", on_delete=models.PROTECT, related_name="annual_selections")
    campaign = models.ForeignKey("members.ColonyReportingYear", on_delete=models.PROTECT)
    schedule = models.ForeignKey(FeeSchedule, on_delete=models.PROTECT)
    type_version = models.ForeignKey("members.MembershipTypeVersion", on_delete=models.PROTECT)
    colony_revision = models.ForeignKey("members.ColonyCountRevision", null=True, blank=True, on_delete=models.PROTECT)
    number = models.PositiveIntegerField()
    items = models.JSONField(default=list)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    reason = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["member", "campaign", "number"], name="fees_selection_revision_unique"),
            models.CheckConstraint(condition=models.Q(number__gte=1), name="fees_selection_revision_positive"),
        ]


class AnnualAssessment(models.Model):
    """Immutable annual base assessment; never recalculated in place."""

    member = models.ForeignKey("members.Member", on_delete=models.PROTECT, related_name="annual_assessments")
    campaign = models.ForeignKey("members.ColonyReportingYear", on_delete=models.PROTECT)
    schedule = models.ForeignKey(FeeSchedule, on_delete=models.PROTECT)
    type_version = models.ForeignKey("members.MembershipTypeVersion", on_delete=models.PROTECT)
    colony_revision = models.ForeignKey("members.ColonyCountRevision", null=True, blank=True, on_delete=models.PROTECT)
    selection = models.ForeignKey(AnnualSelection, null=True, blank=True, on_delete=models.PROTECT)
    receivable = models.OneToOneField("payments.Receivable", null=True, blank=True, on_delete=models.PROTECT)
    lines = models.JSONField(default=list)
    amount_cents = models.PositiveBigIntegerField()
    due_on = models.DateField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["member", "campaign"], name="fees_assessment_one_year"),
            models.CheckConstraint(condition=(
                models.Q(amount_cents=0, receivable__isnull=True)
                | models.Q(amount_cents__gt=0, receivable__isnull=False)
            ), name="fees_assessment_receivable_positive"),
        ]


class AnnualCorrection(models.Model):
    """Reviewed colony revision against immutable original tariff lines."""

    assessment = models.ForeignKey(AnnualAssessment, on_delete=models.PROTECT, related_name="corrections")
    colony_revision = models.ForeignKey("members.ColonyCountRevision", on_delete=models.PROTECT)
    selection = models.ForeignKey(AnnualSelection, null=True, blank=True, on_delete=models.PROTECT)
    receivable = models.ForeignKey("payments.Receivable", null=True, blank=True, on_delete=models.PROTECT)
    adjustment = models.OneToOneField("payments.ReceivableAdjustment", null=True, blank=True, on_delete=models.PROTECT)
    lines = models.JSONField(default=list)
    previous_cents = models.PositiveBigIntegerField()
    amount_cents = models.PositiveBigIntegerField()
    delta_cents = models.BigIntegerField()
    reason = models.CharField(max_length=300)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["assessment", "colony_revision"], name="fees_correction_revision_unique"),
            models.CheckConstraint(
                condition=models.Q(amount_cents=models.F("previous_cents") + models.F("delta_cents")),
                name="fees_correction_amount_delta",
            ),
            models.CheckConstraint(condition=~models.Q(reason=""), name="fees_correction_reason"),
        ]


class AssessmentNotice(models.Model):
    """Durable one-event-per-revision record; outbox payload retention is independent."""

    assessment = models.ForeignKey(AnnualAssessment, on_delete=models.PROTECT, related_name="notices")
    revision = models.PositiveBigIntegerField(default=0)
    document_required = models.BooleanField(default=False)
    mail_event = models.UUIDField(null=True, blank=True)
    mail_state = models.CharField(max_length=16, blank=True, default="")
    mail_state_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["assessment", "revision"], name="fees_notice_revision_unique"),
        ]


class AssociationEvidence(models.Model):
    """Manual evidence of an external action, never an automatic bank transaction."""

    campaign = models.ForeignKey("members.ColonyReportingYear", on_delete=models.PROTECT)
    kind = models.CharField(max_length=12, choices=[("report", "Meldung"), ("remittance", "Abführung")])
    recipient = models.CharField(max_length=180)
    reference = models.CharField(max_length=160)
    occurred_on = models.DateField()
    amount_cents = models.PositiveBigIntegerField(null=True, blank=True)
    snapshot = models.JSONField(default=dict)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["campaign", "kind", "recipient", "reference"],
                                    name="fees_association_evidence_unique"),
            models.CheckConstraint(condition=(
                models.Q(kind="report", amount_cents__isnull=True)
                | models.Q(kind="remittance", amount_cents__gt=0, amount_cents__isnull=False)
            ), name="fees_association_evidence_amount"),
        ]


class AssociationReport(models.Model):
    """Explicitly confirmed external membership report, separate from financial evidence."""

    class Kind(models.TextChoices):
        UNKNOWN = "unknown", "Unbekannt"
        FULL = "full", "Vollmeldung"
        PARTIAL = "partial", "Teilmeldung"

    campaign = models.ForeignKey("members.ColonyReportingYear", on_delete=models.PROTECT)
    kind = models.CharField(max_length=8, choices=Kind.choices, default=Kind.UNKNOWN)
    predecessor = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="successors",
    )
    reporting_date = models.DateField()
    occurred_on = models.DateField()
    recipient = models.CharField(max_length=180)
    reference = models.CharField(max_length=160)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    # When true, actor and created_at identify who recorded the original review and when.
    original_reviewed = models.BooleanField(default=False)
    snapshot_count = models.PositiveIntegerField(null=True, blank=True, editable=False)
    snapshot_digest = models.CharField(max_length=64, null=True, blank=True, editable=False)
    snapshot_digest_version = models.PositiveSmallIntegerField(null=True, blank=True, editable=False)
    snapshot_key_id = models.CharField(max_length=16, null=True, blank=True, editable=False)
    snapshot_evidence_status = models.CharField(
        max_length=12, default="legacy", choices=[
            ("legacy", "Ungeprüfter Altbestand"),
            ("verified", "Integritätsnachweis geprüft"),
        ],
    )

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["campaign", "recipient", "reference"],
                                    name="fees_member_report_reference"),
            models.CheckConstraint(
                condition=models.Q(kind__in=["unknown", "full", "partial"]),
                name="fees_report_kind_valid",
            ),
            models.CheckConstraint(
                condition=~models.Q(kind="partial") | models.Q(predecessor__isnull=False),
                name="fees_report_partial_has_base",
            ),
            models.UniqueConstraint(fields=["predecessor"], condition=models.Q(predecessor__isnull=False),
                                    name="fees_report_single_successor"),
            models.UniqueConstraint(fields=["campaign", "recipient"],
                                    condition=models.Q(kind="full", predecessor__isnull=True),
                                    name="fees_report_single_full_root"),
            models.CheckConstraint(
                condition=models.Q(original_reviewed=False) | models.Q(kind="full"),
                name="fees_report_review_is_full",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(snapshot_evidence_status="legacy", snapshot_count__isnull=True,
                             snapshot_digest__isnull=True, snapshot_digest_version__isnull=True,
                             snapshot_key_id__isnull=True)
                    | models.Q(
                        snapshot_evidence_status="verified",
                        kind__in=["full", "partial"],
                        snapshot_count__isnull=False,
                        snapshot_digest__isnull=False,
                        snapshot_digest_version__isnull=False,
                        snapshot_digest_version=2,
                        snapshot_key_id__isnull=False,
                    )
                ),
                name="fees_report_snapshot_evidence_consistent",
            ),
        ]


class AssociationReportCoverage(models.Model):
    """An individually attested link from a full report to a superseded unknown report."""

    anchor = models.ForeignKey(AssociationReport, on_delete=models.PROTECT, related_name="legacy_coverage")
    legacy_report = models.ForeignKey(AssociationReport, on_delete=models.PROTECT, related_name="+", db_index=False)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["legacy_report"], name="fees_report_legacy_covered_once"),
            models.CheckConstraint(
                condition=~models.Q(anchor=models.F("legacy_report")), name="fees_report_coverage_not_self",
            ),
        ]


class AssociationReportRow(models.Model):
    """Exact submitted values, not a live join to mutable member data."""

    report = models.ForeignKey(AssociationReport, on_delete=models.PROTECT, related_name="rows")
    member = models.ForeignKey("members.Member", on_delete=models.PROTECT, related_name="+")
    snapshot = models.JSONField()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["report", "member"], name="fees_member_report_row_unique"),
        ]


class AnnualChangeRequest(models.Model):
    """Proposed post-assessment changes; no declaration or ledger effect until reviewed."""

    assessment = models.ForeignKey(AnnualAssessment, on_delete=models.PROTECT, related_name="change_requests")
    base_revision = models.ForeignKey("members.ColonyCountRevision", null=True, blank=True,
                                      on_delete=models.PROTECT, related_name="+")
    base_selection = models.ForeignKey(AnnualSelection, null=True, blank=True, on_delete=models.PROTECT)
    proposed_count = models.PositiveIntegerField(null=True, blank=True)
    proposed_items = models.JSONField(default=list)
    proposed_cents = models.PositiveBigIntegerField()
    reason = models.CharField(max_length=300)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=12, default="pending", choices=[
        ("pending", "In Prüfung"), ("approved", "Meldung freigegeben"), ("rejected", "Abgelehnt"),
        ("withdrawn", "Zurückgenommen"),
    ])
    decision_reason = models.CharField(max_length=300, blank=True)
    decided_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                   related_name="+")
    decided_at = models.DateTimeField(null=True, blank=True)
    mail_event = models.UUIDField(null=True, blank=True)
    mail_state = models.CharField(max_length=16, blank=True, default="")
    mail_state_at = models.DateTimeField(null=True, blank=True)
    approved_revision = models.ForeignKey("members.ColonyCountRevision", null=True, blank=True,
                                           on_delete=models.PROTECT, related_name="+")
    withdrawn_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+")
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    submission_id = models.UUIDField(default=uuid.uuid4, editable=False)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["assessment", "submission_id"], name="fees_change_submission_unique"),
            models.UniqueConstraint(fields=["assessment"], condition=models.Q(status="pending"),
                                    name="fees_one_pending_change"),
            models.CheckConstraint(condition=(
                models.Q(status="pending", decided_by__isnull=True, decided_at__isnull=True,
                         decision_reason="", approved_revision__isnull=True,
                         withdrawn_by__isnull=True, withdrawn_at__isnull=True)
                | (models.Q(status="approved", decided_by__isnull=False, decided_at__isnull=False,
                            approved_revision__isnull=False, withdrawn_by__isnull=True, withdrawn_at__isnull=True)
                   & ~models.Q(decision_reason=""))
                | (models.Q(status="rejected", decided_by__isnull=False, decided_at__isnull=False,
                            approved_revision__isnull=True, withdrawn_by__isnull=True, withdrawn_at__isnull=True)
                   & ~models.Q(decision_reason=""))
                | models.Q(status="withdrawn", decided_by__isnull=True, decided_at__isnull=True,
                           decision_reason="", approved_revision__isnull=True,
                           withdrawn_by__isnull=False, withdrawn_at__isnull=False)
            ), name="fees_change_decision_consistent"),
        ]


class ManualNoticeDelivery(models.Model):
    """Evidence of an actual external dispatch or handover of one exact notice."""

    notice = models.ForeignKey(AssessmentNotice, null=True, blank=True, on_delete=models.PROTECT,
                               related_name="manual_deliveries")
    decision = models.ForeignKey(AnnualChangeRequest, null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="manual_deliveries")
    method = models.CharField(max_length=12, choices=[("post", "Brief"), ("personal", "Persönliche Übergabe")])
    occurred_on = models.DateField()
    reason = models.CharField(max_length=300)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    revoked_at = models.DateTimeField(null=True, blank=True)
    revoked_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                   related_name="+")
    revocation_reason = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["notice"], condition=models.Q(revoked_at__isnull=True),
                                    name="fees_active_notice_delivery"),
            models.UniqueConstraint(fields=["decision"], condition=models.Q(revoked_at__isnull=True),
                                    name="fees_active_decision_delivery"),
            models.CheckConstraint(condition=(
                models.Q(revoked_at__isnull=True, revoked_by__isnull=True, revocation_reason="")
                | (models.Q(revoked_at__isnull=False, revoked_by__isnull=False) & ~models.Q(revocation_reason=""))
            ), name="fees_delivery_revocation_consistent"),
            models.CheckConstraint(
                condition=(models.Q(notice__isnull=False, decision__isnull=True)
                           | models.Q(notice__isnull=True, decision__isnull=False)),
                name="fees_manual_delivery_one_target",
            ),
            models.CheckConstraint(condition=models.Q(method__in=["post", "personal"]) & ~models.Q(reason=""),
                                   name="fees_manual_delivery_evidence"),
        ]


class AssessmentDocument(models.Model):
    """Exact PDF bytes captured at issue, separate from read-heavy fee projections."""

    notice = models.OneToOneField(AssessmentNotice, on_delete=models.PROTECT, related_name="document")
    content = models.BinaryField(editable=False)
    sha256 = models.CharField(max_length=64, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)


class FeePaymentPolicy(models.Model):
    """Append-only effective-dated collection instructions; no payment execution."""

    valid_from = models.DateField(db_index=True)
    recipient = models.CharField(max_length=180, blank=True)
    iban = models.CharField(max_length=34, blank=True)
    before_days = models.PositiveSmallIntegerField(null=True, blank=True)
    after_days = models.PositiveSmallIntegerField(null=True, blank=True)
    reason = models.CharField(max_length=300)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=(
                models.Q(recipient="", iban="") | (~models.Q(recipient="") & ~models.Q(iban=""))
            ), name="fees_payment_policy_bank_pair"),
            models.CheckConstraint(condition=(
                models.Q(before_days__isnull=True) | models.Q(before_days__gte=1, before_days__lte=30)
            ), name="fees_payment_policy_before_range"),
            models.CheckConstraint(condition=(
                models.Q(after_days__isnull=True) | models.Q(after_days__gte=1, after_days__lte=90)
            ), name="fees_payment_policy_after_range"),
            models.CheckConstraint(condition=~models.Q(reason=""), name="fees_payment_policy_reason"),
        ]


class FeeReminderEvent(models.Model):
    """One follow-up per receivable and phase, independent of financial movements."""

    receivable = models.ForeignKey("payments.Receivable", on_delete=models.PROTECT, related_name="fee_reminders")
    phase = models.CharField(max_length=8, choices=[("before", "Vor Fälligkeit"), ("after", "Nach Fälligkeit")])
    mail_event = models.UUIDField(null=True, blank=True)
    mail_state = models.CharField(max_length=16, default="", blank=True)
    mail_state_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    manual_at = models.DateTimeField(null=True, blank=True)
    manual_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                   related_name="+")
    manual_reason = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["receivable", "phase"], name="fees_reminder_phase_unique"),
            models.CheckConstraint(condition=models.Q(phase__in=["before", "after"]), name="fees_reminder_phase_known"),
            models.CheckConstraint(condition=(
                models.Q(manual_at__isnull=True, manual_by__isnull=True, manual_reason="")
                | (models.Q(manual_at__isnull=False, manual_by__isnull=False) & ~models.Q(manual_reason=""))
            ), name="fees_reminder_manual_consistent"),
        ]
