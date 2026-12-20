"""Manual bank and cash book (#66-cash).

The member ledger in ``payments`` remains authoritative for receivables,
payments, allocations, credit, donations and refunds. This app documents the
club's actual bank/cash balances and movements without automatic postings from
the ledger, orders or fulfillment. Ledger-linked entries are explicit, unique
documentation only; reports keep both views separate and never add them into a
single income total.
"""
from typing import ClassVar
from uuid import uuid4

from django.conf import settings
from django.db import models, transaction
from django.db.models import F, Q
from django.db.models.functions import Lower

MAX_CENTS = 10**12
MIN_YEAR = 1900
MAX_YEAR = 9999
LEDGER_LINK_MESSAGE = "Ledger-Verknüpfungen werden nur über den Storno-Dienst freigegeben."
BULK_ARG_UPDATE_CONFLICTS = 3


def signed_expression():
    return models.Case(
        models.When(direction="in", then=F("amount_cents")),
        default=-F("amount_cents"),
        output_field=models.BigIntegerField(),
    )


class ImmutableQuerySet(models.QuerySet):
    message = "Dieser Kassenbeleg ist unveränderlich."

    def update(self, **kwargs):
        if self.exists():
            raise ValueError(self.message)
        return super().update(**kwargs)

    def delete(self):
        if self.exists():
            raise ValueError(self.message)
        return super().delete()

    def bulk_update(self, objs, fields, batch_size=None):
        if any(obj.pk is not None for obj in objs):
            raise ValueError(self.message)
        return super().bulk_update(objs, fields, batch_size=batch_size)

    def bulk_create(self, objs, *args, **kwargs):
        if kwargs.get("update_conflicts"):
            raise ValueError(self.message)
        return super().bulk_create(objs, *args, **kwargs)


class ImmutableModel(models.Model):
    message: ClassVar[str] = "Dieser Kassenbeleg ist unveränderlich."

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError(self.message)
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError(self.message)


class CashAccountQuerySet(models.QuerySet):
    immutable_fields = frozenset({
        "opening_on", "opening_cents", "opening_reference", "created_by", "created_at",
    })
    immutable_message = "Anfangsbestand, Belegnachweis und Eröffnungsdatum des Kontos sind unveränderlich."

    def update(self, **kwargs):
        if set(kwargs) & self.immutable_fields:
            raise ValueError(self.immutable_message)
        return super().update(**kwargs)

    def bulk_update(self, objs, fields, batch_size=None):
        if set(fields) & self.immutable_fields:
            raise ValueError(self.immutable_message)
        return super().bulk_update(objs, fields, batch_size=batch_size)

    def bulk_create(self, objs, *args, **kwargs):
        if kwargs.get("update_conflicts"):
            update_fields = kwargs.get("update_fields") or ()
            if not update_fields or set(update_fields) & self.immutable_fields:
                raise ValueError(self.immutable_message)
        return super().bulk_create(objs, *args, **kwargs)

    def delete(self):
        raise ValueError("Kassenkonten werden nicht gelöscht; sie können deaktiviert werden.")


class CashAccount(models.Model):
    class Kind(models.TextChoices):
        BANK = "bank", "Bankkonto (manuell)"
        CASH = "cash", "Barkasse"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    name = models.CharField(max_length=120)
    kind = models.CharField(max_length=8, choices=Kind.choices)
    description = models.CharField(max_length=500, blank=True, default="")
    opening_on = models.DateField()
    opening_cents = models.PositiveBigIntegerField()
    opening_reference = models.CharField(max_length=160, blank=True, default="")
    is_active = models.BooleanField(default=True)
    revision = models.PositiveIntegerField(default=0)
    submission_id = models.UUIDField(unique=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    objects = CashAccountQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(Lower("name"), name="cashbook_account_name_ci_unique"),
            models.CheckConstraint(condition=~Q(name=""), name="cashbook_account_name_nonempty"),
            models.CheckConstraint(condition=Q(kind__in=["bank", "cash"]), name="cashbook_account_kind_valid"),
            models.CheckConstraint(
                condition=Q(opening_cents__gte=0, opening_cents__lte=MAX_CENTS),
                name="cashbook_account_opening_range",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.get_kind_display()})"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            previous = type(self).objects.filter(pk=self.pk).values(
                "opening_on", "opening_cents", "opening_reference", "created_by_id",
            ).first()
            if previous and (
                previous["opening_on"] != self.opening_on
                or previous["opening_cents"] != self.opening_cents
                or previous["opening_reference"] != self.opening_reference
                or previous["created_by_id"] != self.created_by_id
            ):
                raise ValueError(
                    "Anfangsbestand, Belegnachweis und Eröffnungsdatum des Kontos sind unveränderlich.",
                )
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Kassenkonten werden nicht gelöscht; sie können deaktiviert werden.")


class CashTransfer(ImmutableModel):
    message = "Umbuchungen sind unveränderlich."

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    from_account = models.ForeignKey(CashAccount, on_delete=models.PROTECT, related_name="transfers_out")
    to_account = models.ForeignKey(CashAccount, on_delete=models.PROTECT, related_name="transfers_in")
    booking_date = models.DateField(db_index=True)
    amount_cents = models.PositiveBigIntegerField()
    reference = models.CharField(max_length=160, blank=True, default="")
    purpose = models.CharField(max_length=300)
    reason = models.CharField(max_length=300, blank=True, default="")
    reversal_of = models.OneToOneField("self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversed_by")
    submission_id = models.UUIDField(unique=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    objects = ImmutableQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=~Q(from_account=F("to_account")),
                name="cashbook_transfer_accounts_distinct",
            ),
            models.CheckConstraint(
                condition=Q(amount_cents__gte=1, amount_cents__lte=MAX_CENTS),
                name="cashbook_transfer_amount_range",
            ),
            models.CheckConstraint(condition=~Q(purpose=""), name="cashbook_transfer_purpose_nonblank"),
            models.CheckConstraint(
                condition=(
                    (Q(reversal_of__isnull=True) & Q(reason=""))
                    | (Q(reversal_of__isnull=False) & ~Q(reason=""))
                ),
                name="cashbook_transfer_reversal_reason",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["booking_date", "id"], name="cashbook_transfer_date"),
        ]

    def __str__(self):
        return f"Umbuchung {self.pk}"


class CashEntryQuerySet(ImmutableQuerySet):
    def bulk_create(self, objs, *args, **kwargs):
        if kwargs.get("update_conflicts"):
            return super().bulk_create(objs, *args, **kwargs)
        objects = list(objs)
        with transaction.atomic():
            created = super().bulk_create(objects, *args, **kwargs)
            for obj in created:
                if obj.payment_id is not None or obj.refund_id is not None:
                    CashLedgerLink.objects.create(
                        entry=obj, payment_id=obj.payment_id, refund_id=obj.refund_id,
                    )
            return created


class CashEntry(ImmutableModel):
    class Category(models.TextChoices):
        INCOME = "income", "Sonstige Einnahme"
        EXPENSE = "expense", "Sonstige Ausgabe"
        TRANSFER = "transfer", "Umbuchung"
        LEDGER_PAYMENT = "ledger_payment", "Zugeordnete Mitgliedszahlung (Ledger)"
        LEDGER_REFUND = "ledger_refund", "Zugeordnete Mitgliedsrückbuchung (Ledger)"
        REVERSAL = "reversal", "Storno / Korrektur"

    class Direction(models.TextChoices):
        IN = "in", "Eingang"
        OUT = "out", "Ausgang"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    account = models.ForeignKey(CashAccount, on_delete=models.PROTECT, related_name="entries")
    booking_date = models.DateField(db_index=True)
    amount_cents = models.PositiveBigIntegerField()
    direction = models.CharField(max_length=3, choices=Direction.choices)
    category = models.CharField(max_length=16, choices=Category.choices)
    voucher_number = models.CharField(max_length=40, unique=True)
    reference = models.CharField(max_length=160, blank=True, default="")
    purpose = models.CharField(max_length=300)
    counterparty = models.CharField(max_length=180, blank=True, default="")
    transfer = models.ForeignKey(CashTransfer, null=True, blank=True, on_delete=models.PROTECT, related_name="entries")
    payment = models.ForeignKey(
        "payments.Payment", null=True, blank=True, on_delete=models.PROTECT, related_name="cashbook_entries",
    )
    refund = models.ForeignKey(
        "payments.Refund", null=True, blank=True, on_delete=models.PROTECT, related_name="cashbook_entries",
    )
    reversal_of = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversed_by",
    )
    corrects = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="corrected_by",
    )
    reason = models.CharField(max_length=300, blank=True, default="")
    submission_id = models.UUIDField(unique=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    objects = CashEntryQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=Q(amount_cents__gte=1, amount_cents__lte=MAX_CENTS),
                name="cashbook_entry_amount_range",
            ),
            models.CheckConstraint(
                condition=~Q(voucher_number="") & ~Q(purpose=""),
                name="cashbook_entry_text_nonblank",
            ),
            models.CheckConstraint(
                condition=Q(category__in=["income", "expense", "transfer", "ledger_payment", "ledger_refund", "reversal"]),
                name="cashbook_entry_category_valid",
            ),
            models.CheckConstraint(
                condition=Q(direction__in=["in", "out"]),
                name="cashbook_entry_direction_valid",
            ),
            models.CheckConstraint(
                condition=(
                    Q(category__in=["income", "ledger_payment"], direction="in")
                    | Q(category__in=["expense", "ledger_refund"], direction="out")
                    | Q(category__in=["transfer", "reversal"])
                ),
                name="cashbook_entry_direction_category",
            ),
            models.CheckConstraint(
                condition=(
                    (Q(category="reversal") & Q(reversal_of__isnull=False))
                    | (~Q(category="reversal") & Q(reversal_of__isnull=True))
                ),
                name="cashbook_entry_reversal_pair",
            ),
            models.CheckConstraint(
                condition=(
                    (Q(category="transfer") & Q(transfer__isnull=False))
                    | (~Q(category="transfer") & Q(transfer__isnull=True))
                ),
                name="cashbook_entry_transfer_pair",
            ),
            models.CheckConstraint(
                condition=(
                    Q(category="ledger_payment", payment__isnull=False, refund__isnull=True)
                    | Q(category="ledger_refund", refund__isnull=False, payment__isnull=True)
                    | Q(category__in=["income", "expense", "transfer", "reversal"],
                        payment__isnull=True, refund__isnull=True)
                ),
                name="cashbook_entry_ledger_pair",
            ),
            models.CheckConstraint(
                condition=(
                    Q(corrects__isnull=True)
                    | (~Q(category__in=["reversal", "transfer"]) & ~Q(reason=""))
                ),
                name="cashbook_entry_corrects_pair",
            ),
            models.CheckConstraint(
                condition=(
                    Q(category="reversal", corrects__isnull=True)
                    | ~Q(category="reversal")
                ),
                name="cashbook_entry_reversal_not_corrects",
            ),
            models.CheckConstraint(
                condition=(
                    (Q(category="reversal") & ~Q(reason=""))
                    | ~Q(category="reversal")
                ),
                name="cashbook_entry_reversal_reason",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["account", "booking_date", "id"], name="cashbook_entry_account_date"),
            models.Index(fields=["booking_date", "id"], name="cashbook_entry_date"),
            models.Index(fields=["category"], name="cashbook_entry_category"),
        ]

    def __str__(self):
        return f"{self.voucher_number} · {self.get_category_display()}"

    def save(self, *args, **kwargs):
        adding = self._state.adding
        with transaction.atomic():
            super().save(*args, **kwargs)
            if adding and (self.payment_id is not None or self.refund_id is not None):
                CashLedgerLink.objects.create(
                    entry=self, payment_id=self.payment_id, refund_id=self.refund_id,
                )


class CashLedgerLinkQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValueError(LEDGER_LINK_MESSAGE)

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValueError(LEDGER_LINK_MESSAGE)

    def bulk_create(self, objs, *args, **kwargs):
        if kwargs.get("update_conflicts") or (
            len(args) >= BULK_ARG_UPDATE_CONFLICTS and args[BULK_ARG_UPDATE_CONFLICTS - 1]
        ):
            raise ValueError(LEDGER_LINK_MESSAGE)
        return super().bulk_create(objs, *args, **kwargs)

    def release_for_reversal(self, link_id, reversal_id):
        return models.QuerySet.update(
            self.filter(pk=link_id, released_by__isnull=True),
            released_by_id=reversal_id,
        )

    def delete(self):
        raise ValueError(LEDGER_LINK_MESSAGE)


class CashLedgerLink(models.Model):
    """Active/historical ledger link; release is tracked without mutating entries."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    entry = models.OneToOneField(CashEntry, on_delete=models.PROTECT, related_name="ledger_link")
    payment = models.ForeignKey(
        "payments.Payment", null=True, blank=True, on_delete=models.PROTECT, related_name="cashbook_links",
    )
    refund = models.ForeignKey(
        "payments.Refund", null=True, blank=True, on_delete=models.PROTECT, related_name="cashbook_links",
    )
    released_by = models.OneToOneField(
        CashEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="released_ledger_link",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    objects = CashLedgerLinkQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=(
                    Q(payment__isnull=False, refund__isnull=True)
                    | Q(payment__isnull=True, refund__isnull=False)
                ),
                name="cashbook_ledger_link_exactly_one",
            ),
            models.UniqueConstraint(
                fields=["payment"], condition=Q(payment__isnull=False, released_by__isnull=True),
                name="cashbook_ledger_link_active_payment",
            ),
            models.UniqueConstraint(
                fields=["refund"], condition=Q(refund__isnull=False, released_by__isnull=True),
                name="cashbook_ledger_link_active_refund",
            ),
        ]

    def __str__(self):
        target = self.payment_id or self.refund_id
        return f"Ledger-Verknüpfung {target} · {self.entry.voucher_number}"

    def save(self, *args, **kwargs):
        if not self._state.adding or self.released_by_id is not None:
            raise ValueError(LEDGER_LINK_MESSAGE)
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError(LEDGER_LINK_MESSAGE)


class CashPeriodEvent(ImmutableModel):
    class Kind(models.TextChoices):
        CLOSE = "close", "Abgeschlossen"
        REOPEN = "reopen", "Wiedereröffnet"

    id = models.BigAutoField(primary_key=True)
    account = models.ForeignKey(CashAccount, on_delete=models.PROTECT, related_name="period_events")
    year = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=8, choices=Kind.choices)
    balance_cents = models.PositiveBigIntegerField(null=True, blank=True)
    reopens = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reopenings",
    )
    reason = models.CharField(max_length=300, blank=True, default="")
    submission_id = models.UUIDField(unique=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    objects = ImmutableQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=Q(year__gte=MIN_YEAR, year__lte=MAX_YEAR),
                name="cashbook_period_year_range",
            ),
            models.CheckConstraint(
                condition=Q(kind__in=["close", "reopen"]),
                name="cashbook_period_kind_valid",
            ),
            models.CheckConstraint(
                condition=(
                    Q(kind="close", balance_cents__isnull=False, balance_cents__lte=MAX_CENTS)
                    | (Q(kind="reopen", balance_cents__isnull=True) & ~Q(reason=""))
                ),
                name="cashbook_period_event_consistent",
            ),
            models.CheckConstraint(
                condition=(
                    (Q(kind="close", reopens__isnull=True))
                    | (Q(kind="reopen", reopens__isnull=False))
                ),
                name="cashbook_period_event_reopen_link",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["account", "year", "id"], name="cashbook_period_account_year"),
        ]

    def __str__(self):
        return f"{self.year} · {self.get_kind_display()}"


class CashReconciliation(ImmutableModel):
    message = "Kassenabgleiche sind unveränderlich."

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    account = models.ForeignKey(CashAccount, on_delete=models.PROTECT, related_name="reconciliations")
    as_of_date = models.DateField(db_index=True)
    book_balance_cents = models.BigIntegerField()
    actual_balance_cents = models.PositiveBigIntegerField()
    difference_cents = models.BigIntegerField()
    note = models.CharField(max_length=300)
    submission_id = models.UUIDField(unique=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    objects = ImmutableQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=Q(book_balance_cents__gte=0, book_balance_cents__lte=MAX_CENTS),
                name="cashbook_recon_book_range",
            ),
            models.CheckConstraint(
                condition=Q(actual_balance_cents__gte=0, actual_balance_cents__lte=MAX_CENTS),
                name="cashbook_recon_actual_range",
            ),
            models.CheckConstraint(
                condition=Q(difference_cents=F("actual_balance_cents") - F("book_balance_cents")),
                name="cashbook_recon_difference",
            ),
            models.CheckConstraint(condition=~Q(note=""), name="cashbook_recon_note_nonblank"),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["account", "as_of_date", "id"], name="cashbook_recon_account_date"),
        ]

    def __str__(self):
        return f"Abgleich {self.as_of_date} · {self.difference_cents} Cent"


class CashAudit(ImmutableModel):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    account = models.ForeignKey(CashAccount, null=True, blank=True, on_delete=models.PROTECT, related_name="audit_events")
    entry = models.ForeignKey(CashEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="audit_events")
    transfer = models.ForeignKey(CashTransfer, null=True, blank=True, on_delete=models.PROTECT, related_name="audit_events")
    action = models.CharField(max_length=40)
    reason = models.CharField(max_length=300, blank=True, default="")
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    objects = ImmutableQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=~Q(action=""), name="cashbook_audit_action_nonblank"),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["account", "created_at", "id"], name="cashbook_audit_account_time"),
            models.Index(fields=["created_at", "id"], name="cashbook_audit_time"),
        ]

    def __str__(self):
        return self.action


class FinanceExportRun(ImmutableModel):
    """Minimal audit of successful finance exports; no file content or PII."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    file_format = models.CharField(max_length=8)
    year = models.PositiveSmallIntegerField(null=True, blank=True)
    date_from = models.DateField(null=True, blank=True)
    date_to = models.DateField(null=True, blank=True)
    account = models.ForeignKey(CashAccount, null=True, blank=True, on_delete=models.PROTECT, related_name="export_runs")
    row_count = models.PositiveIntegerField()
    sections = models.JSONField(default=list)
    filtered = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    objects = ImmutableQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=Q(file_format__in=["csv", "xlsx"]), name="cashbook_export_format_valid"),
            models.CheckConstraint(
                condition=Q(year__isnull=True) | Q(year__gte=MIN_YEAR, year__lte=MAX_YEAR),
                name="cashbook_export_year_range",
            ),
            models.CheckConstraint(
                condition=Q(date_from__isnull=True) | Q(date_to__isnull=True) | Q(date_from__lte=F("date_to")),
                name="cashbook_export_date_order",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["actor", "created_at", "id"], name="cashbook_export_actor_time"),
        ]

    def __str__(self):
        return f"Finanzexport {self.file_format} · {self.row_count} Zeilen"
