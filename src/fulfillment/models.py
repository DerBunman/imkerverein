"""Supplier ordering, goods receipts, pickup and pickup notices (#64/#65).

Confirmed supplier orders, receipts, corrections and pickups are append-only
or immutable: existing documents and confirmed OrderItem snapshots are never
edited. Quantities are stored as exact integers; deviations stay visible.
"""
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from typing import ClassVar
from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q, Sum

from orders.models import MAX_QUANTITY, OrderItem

POSITIVE_QUANTITY_MAX = MAX_QUANTITY
SIGNED_QUANTITY_MIN = -MAX_QUANTITY


_CHILD_INSERTS = ContextVar("fulfillment_child_inserts", default=False)


@contextmanager
def allow_document_child_inserts():
    """Internal service context for creating lines of a just-created document."""
    token = _CHILD_INSERTS.set(True)
    try:
        yield
    finally:
        _CHILD_INSERTS.reset(token)


def _immutable_error(message):
    raise ValueError(message)


class ImmutableDocumentQuerySet(models.QuerySet):
    """Reject updates/deletes for append-only and confirmed fulfillment rows."""

    message = "Dieser Beleg ist unveränderlich."

    def update(self, **kwargs):
        if self.exists():
            _immutable_error(self.message)
        return super().update(**kwargs)

    def delete(self):
        if self.exists():
            _immutable_error(self.message)
        return super().delete()

    def bulk_update(self, objs, fields, batch_size=None):
        if any(obj.pk is not None for obj in objs):
            _immutable_error(self.message)
        return super().bulk_update(objs, fields, batch_size=batch_size)

    def bulk_create(self, objs, *args, **kwargs):
        if kwargs.get("update_conflicts"):
            _immutable_error(self.message)
        return super().bulk_create(objs, *args, **kwargs)


class ImmutableChildQuerySet(ImmutableDocumentQuerySet):
    """Reject direct ORM line inserts outside the controlled document path."""

    def bulk_create(self, objs, *args, **kwargs):
        objs = list(objs)
        if objs:
            if not _CHILD_INSERTS.get():
                _immutable_error(
                    "Positionen unveränderlicher Belege können nur über den Belegpfad angelegt werden.",
                )
            self.model.validate_new_objects(objs)
        return super().bulk_create(objs, *args, **kwargs)


class ImmutableDocumentModel(models.Model):
    message: ClassVar[str] = "Dieser Beleg ist unveränderlich."

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if not self._state.adding:
            _immutable_error(self.message)
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        _immutable_error(self.message)


class ImmutableChildModel(ImmutableDocumentModel):
    """Base for append-only positions; inserts require the service context."""

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if self._state.adding:
            if not _CHILD_INSERTS.get():
                _immutable_error(
                    "Positionen unveränderlicher Belege können nur über den Belegpfad angelegt werden.",
                )
            type(self).validate_new_objects([self])
        return super().save(*args, **kwargs)

    @classmethod
    def validate_new_objects(cls, objs):
        return None


class SupplierOrderQuerySet(ImmutableDocumentQuerySet):
    message = "Bestätigte Lieferantenbestellungen sind unveränderlich."


class SupplierOrderLineQuerySet(ImmutableChildQuerySet):
    message = "Bestätigte Lieferantenbestellpositionen sind unveränderlich."


class SupplierOrderCorrectionQuerySet(ImmutableDocumentQuerySet):
    message = "Lieferantenbestell-Korrekturen sind unveränderlich."


class SupplierOrderCorrectionLineQuerySet(ImmutableChildQuerySet):
    message = "Lieferantenbestell-Korrekturpositionen sind unveränderlich."


class GoodsReceiptQuerySet(ImmutableDocumentQuerySet):
    message = "Wareneingangsbelege sind unveränderlich."


class GoodsReceiptLineQuerySet(ImmutableChildQuerySet):
    message = "Wareneingangspositionen sind unveränderlich."


class OrderPickupQuerySet(ImmutableDocumentQuerySet):
    message = "Abholbelege sind unveränderlich."


class OrderPickupLineQuerySet(ImmutableChildQuerySet):
    message = "Abholpositionen sind unveränderlich."


class OrderPickupLegacyQuerySet(ImmutableDocumentQuerySet):
    message = "Die Legacy-Kennzeichnung der Abholung ist unveränderlich."


class SupplierOrder(ImmutableDocumentModel):
    """Immutable confirmed supplier order derived from confirmed campaign orders.

    All confirmed quantities (including still unpaid orders) are ordered from
    the supplier after B05 price finalization; paid and unpaid quantities are
    snapshotted separately for transparency. New versions require an explicit
    reason and never overwrite earlier ones.
    """

    message = "Bestätigte Lieferantenbestellungen sind unveränderlich."

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    campaign = models.ForeignKey(
        "orders.Campaign", on_delete=models.PROTECT, related_name="supplier_orders",
    )
    supplier = models.ForeignKey(
        "orders.Supplier", on_delete=models.PROTECT, null=True, blank=True,
        related_name="supplier_orders",
    )
    supplier_name = models.CharField(max_length=160)
    order_number = models.CharField(max_length=40, unique=True)
    version = models.PositiveIntegerField(default=1)
    version_reason = models.CharField(max_length=300, blank=True, default="")
    submission_id = models.UUIDField(unique=True)
    submission_digest = models.BinaryField(max_length=32)
    lines_digest = models.BinaryField(max_length=32)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+",
    )
    confirmed_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    objects = SupplierOrderQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=~Q(order_number=""), name="fulfillment_supplier_order_number"),
            models.CheckConstraint(condition=~Q(supplier_name=""), name="fulfillment_supplier_order_supplier"),
            models.CheckConstraint(condition=Q(version__gte=1), name="fulfillment_supplier_order_version"),
            models.CheckConstraint(
                condition=Q(version=1) | ~Q(version_reason=""),
                name="fulfillment_so_version_reason",
            ),
            models.UniqueConstraint(
                fields=("campaign", "supplier_name", "version"),
                name="fulfillment_supplier_order_campaign_supplier_version",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["campaign", "supplier_name", "version"],
                         name="fulf_so_campaign_supplier"),
            models.Index(fields=["confirmed_at", "id"], name="fulfillment_so_confirmed"),
        ]

    def __str__(self):
        return f"{self.order_number} · {self.supplier_name} · Version {self.version}"


class SupplierOrderLine(ImmutableChildModel):
    message = "Bestätigte Lieferantenbestellpositionen sind unveränderlich."

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    supplier_order = models.ForeignKey(
        SupplierOrder, on_delete=models.PROTECT, related_name="lines",
    )
    campaign_product = models.ForeignKey(
        "orders.CampaignProduct", on_delete=models.PROTECT, related_name="supplier_order_lines",
    )
    product_name = models.CharField(max_length=160)
    category_name = models.CharField(max_length=120)
    supplier_name = models.CharField(max_length=160)
    unit_name = models.CharField(max_length=60)
    unit_abbreviation = models.CharField(max_length=20, blank=True, default="")
    ordered_quantity = models.PositiveIntegerField()
    paid_quantity = models.PositiveIntegerField()
    unpaid_quantity = models.PositiveIntegerField()
    objects = SupplierOrderLineQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=~Q(product_name=""), name="fulfillment_so_line_product"),
            models.CheckConstraint(condition=~Q(category_name=""), name="fulfillment_so_line_category"),
            models.CheckConstraint(condition=~Q(supplier_name=""), name="fulfillment_so_line_supplier"),
            models.CheckConstraint(condition=~Q(unit_name=""), name="fulfillment_so_line_unit"),
            models.CheckConstraint(
                condition=Q(ordered_quantity__gte=1, ordered_quantity__lte=POSITIVE_QUANTITY_MAX),
                name="fulfillment_so_line_ordered_positive",
            ),
            models.CheckConstraint(
                condition=Q(
                    paid_quantity__gte=0, unpaid_quantity__gte=0,
                    paid_quantity__lte=F("ordered_quantity"),
                    unpaid_quantity__lte=F("ordered_quantity"),
                    ordered_quantity=F("paid_quantity") + F("unpaid_quantity"),
                ),
                name="fulfillment_so_line_paid_split",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["supplier_order"], name="fulfillment_so_line_order"),
        ]

    def __str__(self):
        return f"{self.product_name} × {self.ordered_quantity}"


class SupplierOrderCorrection(ImmutableDocumentModel):
    message = "Lieferantenbestell-Korrekturen sind unveränderlich."

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    supplier_order = models.ForeignKey(
        SupplierOrder, on_delete=models.PROTECT, related_name="corrections",
    )
    reason = models.CharField(max_length=300)
    submission_id = models.UUIDField(unique=True)
    submission_digest = models.BinaryField(max_length=32)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    objects = SupplierOrderCorrectionQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=~Q(reason=""), name="fulfillment_so_corr_reason"),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["supplier_order", "created_at"], name="fulfillment_so_corr_order"),
        ]

    def __str__(self):
        return f"Korrektur {self.supplier_order.order_number}"


class SupplierOrderCorrectionLine(ImmutableChildModel):
    message = "Lieferantenbestell-Korrekturpositionen sind unveränderlich."

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    correction = models.ForeignKey(
        SupplierOrderCorrection, on_delete=models.PROTECT, related_name="lines",
    )
    supplier_order_line = models.ForeignKey(
        SupplierOrderLine, on_delete=models.PROTECT, related_name="correction_lines",
    )
    quantity_delta = models.IntegerField()
    objects = SupplierOrderCorrectionLineQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=Q(quantity_delta__gte=SIGNED_QUANTITY_MIN,
                           quantity_delta__lte=POSITIVE_QUANTITY_MAX)
                & ~Q(quantity_delta=0),
                name="fulfillment_so_corr_line_delta",
            ),
            models.UniqueConstraint(
                fields=("correction", "supplier_order_line"),
                name="fulfillment_so_corr_line_unique",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["supplier_order_line"], name="fulfillment_so_corr_line_line"),
        ]

    def __str__(self):
        return f"{self.supplier_order_line.product_name}: {self.quantity_delta:+d}"

    @classmethod
    def validate_new_objects(cls, objs):
        _validate_supplier_order_correction_lines(objs)


class GoodsReceipt(ImmutableDocumentModel):
    message = "Wareneingangsbelege sind unveränderlich."

    class Kind(models.TextChoices):
        RECEIPT = "receipt", "Wareneingang"
        CORRECTION = "correction", "Korrektur"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    supplier_order = models.ForeignKey(
        SupplierOrder, on_delete=models.PROTECT, related_name="goods_receipts",
    )
    kind = models.CharField(max_length=12, choices=Kind.choices)
    reason = models.CharField(max_length=300, blank=True, default="")
    note = models.CharField(max_length=300, blank=True, default="")
    submission_id = models.UUIDField(unique=True)
    submission_digest = models.BinaryField(max_length=32)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    objects = GoodsReceiptQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=Q(kind__in=("receipt", "correction")), name="fulfillment_receipt_kind",
            ),
            models.CheckConstraint(
                condition=(
                    Q(kind="receipt", reason="")
                    | Q(kind="correction") & ~Q(reason="")
                ),
                name="fulfillment_receipt_reason_pair",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["supplier_order", "created_at"], name="fulfillment_receipt_order"),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.supplier_order.order_number}"


class GoodsReceiptLine(ImmutableChildModel):
    message = "Wareneingangspositionen sind unveränderlich."

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    receipt = models.ForeignKey(GoodsReceipt, on_delete=models.PROTECT, related_name="lines")
    kind = models.CharField(
        max_length=12, choices=GoodsReceipt.Kind.choices, default=GoodsReceipt.Kind.RECEIPT,
    )
    supplier_order_line = models.ForeignKey(
        SupplierOrderLine, on_delete=models.PROTECT, related_name="receipt_lines",
    )
    quantity_delta = models.IntegerField()
    objects = GoodsReceiptLineQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=Q(quantity_delta__gte=SIGNED_QUANTITY_MIN,
                           quantity_delta__lte=POSITIVE_QUANTITY_MAX),
                name="fulfillment_receipt_line_quantity",
            ),
            models.CheckConstraint(
                condition=(
                    Q(kind__in=("receipt", "correction"))
                    & (Q(kind="receipt", quantity_delta__gte=0) | (Q(kind="correction") & ~Q(quantity_delta=0)))
                ),
                name="fulfillment_receipt_line_kind_quantity",
            ),
            models.UniqueConstraint(
                fields=("receipt", "supplier_order_line"),
                name="fulfillment_receipt_line_unique",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["supplier_order_line"], name="fulfillment_receipt_line_line"),
        ]

    def __str__(self):
        return f"{self.supplier_order_line.product_name}: {self.quantity_delta:+d}"

    @classmethod
    def validate_new_objects(cls, objs):
        _validate_goods_receipt_lines(objs)


class OrderPickup(ImmutableDocumentModel):
    message = "Abholbelege sind unveränderlich."

    class Kind(models.TextChoices):
        HANDOVER = "handover", "Übergabe"
        CORRECTION = "correction", "Korrektur"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    order = models.ForeignKey(
        "orders.Order", on_delete=models.PROTECT, related_name="pickups",
    )
    kind = models.CharField(max_length=12, choices=Kind.choices)
    reason = models.CharField(max_length=300, blank=True, default="")
    note = models.CharField(max_length=300, blank=True, default="")
    submission_id = models.UUIDField(unique=True)
    submission_digest = models.BinaryField(max_length=32)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    objects = OrderPickupQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=Q(kind__in=("handover", "correction")), name="fulfillment_pickup_kind",
            ),
            models.CheckConstraint(
                condition=(
                    Q(kind="handover", reason="")
                    | Q(kind="correction") & ~Q(reason="")
                ),
                name="fulfillment_pickup_reason_pair",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["order", "created_at"], name="fulfillment_pickup_order"),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.order.order_number}"


class OrderPickupLine(ImmutableChildModel):
    message = "Abholpositionen sind unveränderlich."

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    pickup = models.ForeignKey(OrderPickup, on_delete=models.PROTECT, related_name="lines")
    order_item = models.ForeignKey(
        "orders.OrderItem", on_delete=models.PROTECT, related_name="pickup_lines",
    )
    quantity_delta = models.IntegerField()
    objects = OrderPickupLineQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(
                condition=Q(quantity_delta__gte=SIGNED_QUANTITY_MIN,
                           quantity_delta__lte=POSITIVE_QUANTITY_MAX)
                & ~Q(quantity_delta=0),
                name="fulfillment_pickup_line_quantity",
            ),
            models.UniqueConstraint(
                fields=("pickup", "order_item"),
                name="fulfillment_pickup_line_unique",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["order_item"], name="fulfillment_pickup_line_item"),
        ]

    def __str__(self):
        return f"{self.order_item.product_name}: {self.quantity_delta:+d}"

    @classmethod
    def validate_new_objects(cls, objs):
        _validate_order_pickup_lines(objs)


class OrderPickupLegacy(ImmutableDocumentModel):
    """Explicitly marks orders fully picked up before #65 without line records."""

    message = "Die Legacy-Kennzeichnung der Abholung ist unveränderlich."

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    order = models.OneToOneField(
        "orders.Order", on_delete=models.PROTECT, related_name="legacy_pickup",
    )
    reason = models.CharField(max_length=64, default="pre_65_fulfilled")
    note = models.CharField(
        max_length=300,
        default="Abholung vor #65 dokumentiert; Mengen aus dem Bestellstatus übernommen.",
    )
    marked_at = models.DateTimeField(auto_now_add=True)
    objects = OrderPickupLegacyQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=~Q(reason=""), name="fulfillment_legacy_pickup_reason"),
            models.CheckConstraint(condition=~Q(note=""), name="fulfillment_legacy_pickup_note"),
        ]

    def __str__(self):
        return f"Legacy-Abholung · {self.order.order_number}"


class OrderNotice(models.Model):
    """Pickup obligation tracked as durable mail or manual order-manager task."""

    class Kind(models.TextChoices):
        PICKUP_READY = "pickup_ready", "Abholbereit"

    class RecipientKind(models.TextChoices):
        MEMBER = "member", "Mitglied"
        MANAGER = "manager", "Bestellwart"

    class State(models.TextChoices):
        PENDING = "pending", "Offen"
        DONE = "done", "Dokumentiert"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    order = models.ForeignKey(
        "orders.Order", on_delete=models.PROTECT, related_name="notices",
    )
    kind = models.CharField(max_length=20, choices=Kind.choices)
    recipient_kind = models.CharField(max_length=10, choices=RecipientKind.choices)
    state = models.CharField(max_length=12, choices=State.choices, default=State.PENDING)
    revision = models.PositiveIntegerField(default=0)
    mail_event = models.UUIDField(null=True, blank=True, unique=True)
    mail_state = models.CharField(max_length=16, blank=True, default="")
    mail_error = models.CharField(max_length=32, blank=True, default="")
    close_reason = models.CharField(max_length=24, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+",
    )
    completed_at = models.DateTimeField(null=True, blank=True)
    note = models.CharField(max_length=300, blank=True, default="")

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=Q(kind__in=("pickup_ready",)),
                                   name="fulfillment_notice_kind"),
            models.CheckConstraint(condition=Q(recipient_kind__in=("member", "manager")),
                                   name="fulfillment_notice_recipient"),
            models.CheckConstraint(condition=Q(state__in=("pending", "done")),
                                   name="fulfillment_notice_state"),
            models.CheckConstraint(
                condition=(
                    Q(state="pending", completed_by__isnull=True, completed_at__isnull=True, note="")
                    | Q(state="done", completed_by__isnull=False, completed_at__isnull=False)
                ),
                name="fulfillment_notice_completion_pair",
            ),
            models.CheckConstraint(
                condition=Q(close_reason__in=("", "manual", "order_cancelled", "pickup_completed",
                                                "shortfall")),
                name="fulfillment_notice_close_reason",
            ),
            models.UniqueConstraint(
                fields=("order", "kind"), name="fulfillment_notice_one_per_order_kind",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["state", "created_at"], name="fulf_notice_state_created"),
            models.Index(fields=["mail_event"], name="fulfillment_notice_mail_event"),
        ]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.order.order_number}"


class FulfillmentAuditQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValueError("Das Abwicklungsprotokoll ist unveränderlich.")

    def delete(self):
        raise ValueError("Das Abwicklungsprotokoll ist unveränderlich.")

    def bulk_update(self, objs, fields, batch_size=None):
        raise ValueError("Das Abwicklungsprotokoll ist unveränderlich.")

    def bulk_create(self, objs, *args, **kwargs):
        if kwargs.get("update_conflicts"):
            raise ValueError("Das Abwicklungsprotokoll ist unveränderlich.")
        return super().bulk_create(objs, *args, **kwargs)


class FulfillmentAudit(models.Model):
    """Append-only historical evidence for supplier orders and goods receipts."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    campaign = models.ForeignKey(
        "orders.Campaign", on_delete=models.PROTECT, related_name="fulfillment_audit_events",
    )
    supplier_order = models.ForeignKey(
        SupplierOrder, on_delete=models.PROTECT, null=True, blank=True,
        related_name="audit_events",
    )
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    action = models.CharField(max_length=48)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
    objects = FulfillmentAuditQuerySet.as_manager()

    class Meta:
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["supplier_order", "created_at"], name="fulfillment_audit_order"),
            models.Index(fields=["campaign", "created_at"], name="fulfillment_audit_campaign"),
        ]

    def __str__(self):
        return f"{self.action} · {self.created_at:%Y-%m-%d %H:%M}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("Das Abwicklungsprotokoll ist unveränderlich.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Das Abwicklungsprotokoll ist unveränderlich.")


class FulfillmentExportRun(models.Model):
    """Minimized audit of successful authorized fulfillment CSV exports (no PII)."""

    class Kind(models.TextChoices):
        SUPPLIER_ORDER = "supplier_order", "Lieferantenbestellung"

    id = models.BigAutoField(primary_key=True)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    supplier_order = models.ForeignKey(
        SupplierOrder, on_delete=models.PROTECT, null=True, blank=True,
        related_name="export_runs",
    )
    row_count = models.PositiveIntegerField()
    columns = models.JSONField(default=list)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.get_kind_display()} · {self.row_count} Zeilen"

def _validate_goods_receipt_lines(objs):
    receipt_ids = {obj.receipt_id for obj in objs if obj.receipt_id}
    line_ids = {obj.supplier_order_line_id for obj in objs if obj.supplier_order_line_id}
    receipts = GoodsReceipt.objects.in_bulk(receipt_ids)
    lines = SupplierOrderLine.objects.in_bulk(line_ids)
    deltas = defaultdict(int)
    for obj in objs:
        receipt = receipts.get(obj.receipt_id)
        line = lines.get(obj.supplier_order_line_id)
        if receipt is None or line is None:
            _immutable_error("Wareneingangsposition verweist auf keinen gültigen Beleg.")
        if receipt.supplier_order_id != line.supplier_order_id:
            _immutable_error("Wareneingangsposition gehört nicht zum Lieferbeleg.")
        if obj.kind != receipt.kind:
            _immutable_error("Belegart der Wareneingangsposition muss zur Belegart passen.")
        deltas[obj.supplier_order_line_id] += obj.quantity_delta
    existing = {
        row["supplier_order_line_id"]: row["total"] or 0
        for row in GoodsReceiptLine.objects.filter(
            supplier_order_line_id__in=deltas,
        ).values("supplier_order_line_id").annotate(total=Sum("quantity_delta"))
    }
    for line_id, delta in deltas.items():
        if existing.get(line_id, 0) + delta < 0:
            _immutable_error("Wareneingangsmenge darf nicht negativ werden.")


def _validate_supplier_order_correction_lines(objs):
    correction_ids = {obj.correction_id for obj in objs if obj.correction_id}
    line_ids = {obj.supplier_order_line_id for obj in objs if obj.supplier_order_line_id}
    corrections = SupplierOrderCorrection.objects.in_bulk(correction_ids)
    lines = SupplierOrderLine.objects.in_bulk(line_ids)
    deltas = defaultdict(int)
    for obj in objs:
        correction = corrections.get(obj.correction_id)
        line = lines.get(obj.supplier_order_line_id)
        if correction is None or line is None:
            _immutable_error("Bestellkorrekturposition verweist auf keinen gültigen Datensatz.")
        if correction.supplier_order_id != line.supplier_order_id:
            _immutable_error("Bestellkorrekturposition gehört nicht zur Lieferantenbestellung.")
        deltas[obj.supplier_order_line_id] += obj.quantity_delta
    existing = {
        row["supplier_order_line_id"]: row["total"] or 0
        for row in SupplierOrderCorrectionLine.objects.filter(
            supplier_order_line_id__in=deltas,
        ).values("supplier_order_line_id").annotate(total=Sum("quantity_delta"))
    }
    for line_id, delta in deltas.items():
        line = lines[line_id]
        effective = line.ordered_quantity + existing.get(line_id, 0) + delta
        if effective < 0:
            _immutable_error("Bestellmenge darf nicht negativ werden.")
        if effective > POSITIVE_QUANTITY_MAX:
            _immutable_error("Bestellmenge überschreitet die zulässige Höchstmenge.")


def _validate_order_pickup_lines(objs):
    from orders.models import (
        OrderItemCorrection,
        OrderShortfallCredit,
        shortfall_credited_quantities,
    )

    pickup_ids = {obj.pickup_id for obj in objs if obj.pickup_id}
    item_ids = {obj.order_item_id for obj in objs if obj.order_item_id}
    pickups = OrderPickup.objects.in_bulk(pickup_ids)
    items = {item.pk: item for item in OrderItem.objects.filter(pk__in=item_ids)}
    order_ids = {pickup.order_id for pickup in pickups.values()}
    legacy_orders = set(
        OrderPickupLegacy.objects.filter(order_id__in=order_ids).values_list("order_id", flat=True),
    )
    credited_by_order = {}
    for order_id in order_ids:
        credited_by_order[order_id] = shortfall_credited_quantities(
            list(OrderShortfallCredit.objects.filter(order_id=order_id)),
        )
    correction_totals = {
        row["order_item_id"]: row["total"] or 0
        for row in OrderItemCorrection.objects.filter(order_item_id__in=item_ids).values(
            "order_item_id",
        ).annotate(total=Sum("quantity_delta"))
    }
    deltas = defaultdict(int)
    kinds_by_item = defaultdict(set)
    for obj in objs:
        pickup = pickups.get(obj.pickup_id)
        item = items.get(obj.order_item_id)
        if pickup is None or item is None:
            _immutable_error("Abholposition verweist auf keinen gültigen Beleg.")
        if pickup.order_id != item.order_id:
            _immutable_error("Abholposition gehört nicht zur Bestellung.")
        deltas[obj.order_item_id] += obj.quantity_delta
        kinds_by_item[obj.order_item_id].add(pickup.kind)
    existing = {
        row["order_item_id"]: row["total"] or 0
        for row in OrderPickupLine.objects.filter(
            order_item_id__in=deltas,
        ).values("order_item_id").annotate(total=Sum("quantity_delta"))
    }
    for item_id, delta in deltas.items():
        item = items[item_id]
        effective = item.quantity + correction_totals.get(item_id, 0)
        baseline = effective if item.order_id in legacy_orders else 0
        picked = existing.get(item_id, 0) + baseline + delta
        if picked < 0:
            _immutable_error("Abholmenge darf nicht negativ werden.")
        if picked > POSITIVE_QUANTITY_MAX:
            _immutable_error("Abholmenge überschreitet die zulässige Höchstmenge.")
        credited = credited_by_order.get(item.order_id, {}).get(
            str(item.campaign_product_id), 0,
        )
        allowed = max(effective - credited, 0)
        if effective <= 0 and picked > 0:
            _immutable_error("Abholmenge betrifft eine entfernte oder reduzierte Position.")
        if (credited or "handover" in kinds_by_item[item_id]) and picked > allowed:
            _immutable_error(
                "Abholmenge überschreitet die wirksame bestellte Menge nach Korrekturen und Gutschriften.",
            )
