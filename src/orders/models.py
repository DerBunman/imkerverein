"""Collective order campaigns, freely maintained catalog, orders and audit (#53-#57).

Deny-by-default authorization and transactional rules live in ``orders.access``
and ``orders.services``. The database enforces unique identities, status
pairings and immutable snapshot fields; confirmed order items are never edited.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from typing import ClassVar
from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower

MAX_CENTS = 10**12
MAX_QUANTITY = 1_000_000

_AMENDMENT_ORDER_ID: ContextVar[str | None] = ContextVar(
    "orders_confirmed_amendment_order_id", default=None,
)


@contextmanager
def allow_confirmed_amendment(order_id):
    """Allow the controlled fixed-price amendment service to replace its own items.

    This is intentionally narrow: only the explicitly wrapped order (and its
    order items) may be changed by the service while the normal model and
    queryset protections remain active for every other code path.
    """
    token = _AMENDMENT_ORDER_ID.set(str(order_id))
    try:
        yield
    finally:
        _AMENDMENT_ORDER_ID.reset(token)


def _amendment_unlocked(order_id):
    active = _AMENDMENT_ORDER_ID.get()
    return active is not None and order_id is not None and str(order_id) == active

ORDER_SNAPSHOT_FIELDS = (
    "order_number", "member_id", "campaign_id", "source", "submission_id",
    "total_cents", "due_on", "payment_receivable_id", "created_by_id",
    "confirmed_by_id", "confirmed_at",
)
ORDER_BINDING_FIELDS = ("submission_id", "submission_digest")
CAMPAIGN_PRODUCT_FINAL_FIELDS = (
    "product_id", "campaign_id", "fixed_unit_price_cents", "final_unit_price_cents",
    "final_total_quantity", "min_quantity", "max_quantity", "position",
)


def _order_locked_q(prefix=""):
    return ~Q(**{f"{prefix}status": "reserved"}) | Q(**{f"{prefix}confirmed_at__isnull": False})


def _campaign_product_finalized_q(prefix=""):
    return (
        Q(**{f"{prefix}final_unit_price_cents__isnull": False})
        | Q(**{f"{prefix}final_total_quantity__isnull": False})
        | Q(**{f"{prefix}campaign__prices_finalized_at__isnull": False})
    )


def _order_row_locked(row):
    return row["confirmed_at"] is not None or row["status"] != "reserved"


def _campaign_product_row_finalized(row):
    return (
        row["final_unit_price_cents"] is not None
        or row["final_total_quantity"] is not None
        or row["campaign_prices_finalized_at"] is not None
    )


class OrderQuerySet(models.QuerySet):
    def update(self, **kwargs):
        if set(kwargs) & set(ORDER_BINDING_FIELDS) and self.exists():
            raise ValueError("Vorgangsbindung ist unveränderlich.")
        if self.filter(_order_locked_q()).exists():
            raise ValueError("Bestätigte Bestellungen sind unveränderlich.")
        return super().update(**kwargs)

    def delete(self):
        if self.filter(_order_locked_q()).exists():
            raise ValueError("Bestätigte Bestellungen sind unveränderlich und können nicht gelöscht werden.")
        return super().delete()

    def bulk_update(self, objs, fields, batch_size=None):
        pks = [obj.pk for obj in objs if obj.pk is not None]
        if pks and set(fields) & set(ORDER_BINDING_FIELDS) and self.model.objects.filter(pk__in=pks).exists():
            raise ValueError("Vorgangsbindung ist unveränderlich.")
        if pks and self.model.objects.filter(pk__in=pks).filter(_order_locked_q()).exists():
            raise ValueError("Bestätigte Bestellungen sind unveränderlich.")
        return super().bulk_update(objs, fields, batch_size=batch_size)


class OrderItemQuerySet(models.QuerySet):
    def update(self, **kwargs):
        if self.filter(_order_locked_q(prefix="order__")).exists():
            raise ValueError("Bestätigte Bestellpositionen sind unveränderlich.")
        return super().update(**kwargs)

    def delete(self):
        if self.filter(_order_locked_q(prefix="order__")).exists():
            raise ValueError("Bestätigte Bestellpositionen sind unveränderlich.")
        return super().delete()

    def bulk_update(self, objs, fields, batch_size=None):
        pks = [obj.pk for obj in objs if obj.pk is not None]
        order_ids = {obj.order_id for obj in objs if obj.order_id}
        if pks and self.model.objects.filter(pk__in=pks).filter(
            _order_locked_q(prefix="order__"),
        ).exists():
            raise ValueError("Bestätigte Bestellpositionen sind unveränderlich.")
        if order_ids and Order.objects.filter(pk__in=order_ids).filter(_order_locked_q()).exists():
            raise ValueError("Bestätigte Bestellpositionen sind unveränderlich.")
        return super().bulk_update(objs, fields, batch_size=batch_size)

    def bulk_create(self, objs, *args, **kwargs):
        order_ids = {obj.order_id for obj in objs if obj.order_id}
        if order_ids and Order.objects.filter(pk__in=order_ids).filter(_order_locked_q()).exists():
            raise ValueError("Bestätigte Bestellpositionen sind unveränderlich.")
        return super().bulk_create(objs, *args, **kwargs)


class CampaignProductQuerySet(models.QuerySet):
    def update(self, **kwargs):
        if self.filter(_campaign_product_finalized_q()).exists():
            raise ValueError("Finalisierte Kampagnenpreise und -mengen sind unveränderlich.")
        return super().update(**kwargs)

    def delete(self):
        if self.filter(_campaign_product_finalized_q()).exists():
            raise ValueError("Finalisierte Kampagnenprodukte sind unveränderlich und können nicht gelöscht werden.")
        return super().delete()

    def bulk_update(self, objs, fields, batch_size=None):
        pks = [obj.pk for obj in objs if obj.pk is not None]
        campaign_ids = {obj.campaign_id for obj in objs if obj.campaign_id}
        if pks and self.model.objects.filter(pk__in=pks).filter(
            _campaign_product_finalized_q(),
        ).exists():
            raise ValueError("Finalisierte Kampagnenpreise und -mengen sind unveränderlich.")
        if campaign_ids and Campaign.objects.filter(
            pk__in=campaign_ids, prices_finalized_at__isnull=False,
        ).exists():
            raise ValueError("Finalisierte Kampagnenpreise und -mengen sind unveränderlich.")
        return super().bulk_update(objs, fields, batch_size=batch_size)


class ProductCategory(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    revision = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(Lower("name"), name="orders_category_name_ci_unique"),
            models.CheckConstraint(condition=~Q(name=""), name="orders_category_name_nonempty"),
        ]

    def __str__(self):
        return self.name


class Unit(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    name = models.CharField(max_length=60)
    abbreviation = models.CharField(max_length=20, blank=True, default="")
    is_active = models.BooleanField(default=True)
    revision = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(Lower("name"), name="orders_unit_name_ci_unique"),
            models.CheckConstraint(condition=~Q(name=""), name="orders_unit_name_nonempty"),
        ]

    def __str__(self):
        return f"{self.name} ({self.abbreviation})" if self.abbreviation else self.name


class Supplier(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    name = models.CharField(max_length=160)
    note = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    revision = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(Lower("name"), name="orders_supplier_name_ci_unique"),
            models.CheckConstraint(condition=~Q(name=""), name="orders_supplier_name_nonempty"),
        ]

    def __str__(self):
        return self.name


class Product(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    category = models.ForeignKey(ProductCategory, on_delete=models.PROTECT, related_name="products")
    unit = models.ForeignKey(Unit, on_delete=models.PROTECT, related_name="products")
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="products")
    name = models.CharField(max_length=160)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    revision = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(Lower("name"), name="orders_product_name_ci_unique"),
            models.CheckConstraint(condition=~Q(name=""), name="orders_product_name_nonempty"),
        ]

    def __str__(self):
        return self.name


class Campaign(models.Model):
    class Visibility(models.TextChoices):
        MEMBERS = "members", "Teilnahmeberechtigte Mitglieder"
        BOARD = "board", "Nur Verwaltung"

    class Status(models.TextChoices):
        DRAFT = "draft", "Entwurf"
        OPEN = "open", "Bestellbar"
        CLOSED = "closed", "Bestellschluss"
        FULFILLING = "fulfilling", "Abwicklung"
        COMPLETED = "completed", "Abgeschlossen"
        CANCELLED = "cancelled", "Storniert"

    class PriceMode(models.TextChoices):
        FIXED = "fixed", "Fixpreis (sofort verbindlich)"
        VARIABLE = "variable", "Variables Preismodell (unverbindliche Reservierung)"

    class PaymentDueMode(models.TextChoices):
        FIXED_DATE = "fixed_date", "Festes Fälligkeitsdatum"
        DAYS_AFTER_CONFIRMATION = "days_after_confirmation", "Frist nach Bestätigung"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    title = models.CharField(max_length=160)
    description = models.TextField(blank=True)
    visibility = models.CharField(max_length=12, choices=Visibility.choices, default=Visibility.MEMBERS)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.DRAFT)
    price_mode = models.CharField(max_length=12, choices=PriceMode.choices, default=PriceMode.FIXED)
    order_opens_at = models.DateTimeField()
    order_closes_at = models.DateTimeField()
    payment_due_mode = models.CharField(
        max_length=24, choices=PaymentDueMode.choices, default=PaymentDueMode.FIXED_DATE,
    )
    payment_due_on = models.DateField(null=True, blank=True)
    payment_due_days = models.PositiveSmallIntegerField(null=True, blank=True)
    prices_finalized_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.CharField(max_length=300, blank=True, default="")
    revision = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=~Q(title=""), name="orders_campaign_title_nonempty"),
            models.CheckConstraint(
                condition=Q(visibility__in=("members", "board")), name="orders_campaign_visibility_valid",
            ),
            models.CheckConstraint(
                condition=Q(status__in=("draft", "open", "closed", "fulfilling", "completed", "cancelled")),
                name="orders_campaign_status_valid",
            ),
            models.CheckConstraint(
                condition=Q(price_mode__in=("fixed", "variable")), name="orders_campaign_price_mode_valid",
            ),
            models.CheckConstraint(
                condition=Q(order_closes_at__gt=F("order_opens_at")), name="orders_campaign_window_order",
            ),
            models.CheckConstraint(
                condition=(
                    Q(payment_due_mode="fixed_date", payment_due_on__isnull=False, payment_due_days__isnull=True)
                    | Q(payment_due_mode="days_after_confirmation", payment_due_on__isnull=True,
                        payment_due_days__isnull=False, payment_due_days__gte=1, payment_due_days__lte=3650)
                ),
                name="orders_campaign_due_config",
            ),
            models.CheckConstraint(
                condition=Q(payment_due_mode__in=("fixed_date", "days_after_confirmation")),
                name="orders_campaign_due_mode_valid",
            ),
            models.CheckConstraint(
                condition=(
                    Q(prices_finalized_at__isnull=True)
                    | Q(price_mode="variable", status__in=("closed", "fulfilling", "completed"))
                ),
                name="orders_campaign_finalized_state",
            ),
            models.CheckConstraint(
                condition=(
                    (Q(status="cancelled") & ~Q(cancellation_reason=""))
                    | (~Q(status="cancelled") & Q(cancellation_reason=""))
                ),
                name="orders_campaign_cancellation_reason",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["status", "order_closes_at"], name="orders_campaign_status_window"),
            models.Index(fields=["visibility", "status"], name="orders_campaign_visibility"),
        ]

    def __str__(self):
        return self.title


class CampaignProduct(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    campaign = models.ForeignKey(Campaign, on_delete=models.PROTECT, related_name="products")
    product = models.ForeignKey(Product, on_delete=models.PROTECT, related_name="campaign_products")
    fixed_unit_price_cents = models.PositiveBigIntegerField(null=True, blank=True)
    final_unit_price_cents = models.PositiveBigIntegerField(null=True, blank=True)
    final_total_quantity = models.PositiveBigIntegerField(null=True, blank=True)
    min_quantity = models.PositiveIntegerField(default=1)
    max_quantity = models.PositiveIntegerField(null=True, blank=True)
    position = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    objects = CampaignProductQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=("campaign", "product"), name="orders_campaign_product_unique"),
            models.CheckConstraint(condition=Q(min_quantity__gte=1), name="orders_campaign_product_min"),
            models.CheckConstraint(
                condition=Q(max_quantity__isnull=True) | Q(max_quantity__gte=F("min_quantity")),
                name="orders_campaign_product_max",
            ),
            models.CheckConstraint(
                condition=Q(fixed_unit_price_cents__isnull=True)
                | Q(fixed_unit_price_cents__gte=1, fixed_unit_price_cents__lte=MAX_CENTS),
                name="orders_campaign_product_fixed_price",
            ),
            models.CheckConstraint(
                condition=(
                    Q(final_unit_price_cents__isnull=True, final_total_quantity__isnull=True)
                    | Q(final_unit_price_cents__isnull=False, final_unit_price_cents__gte=1,
                        final_unit_price_cents__lte=MAX_CENTS, final_total_quantity__isnull=False)
                ),
                name="orders_campaign_product_final_price",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["campaign", "position"], name="orders_cp_campaign_order"),
        ]

    def __str__(self):
        return f"{self.campaign.title} · {self.product.name}"

    def save(self, *args, **kwargs):
        if not self._state.adding and self.pk is not None:
            original = type(self).objects.filter(pk=self.pk).values(
                *CAMPAIGN_PRODUCT_FINAL_FIELDS, campaign_prices_finalized_at=F("campaign__prices_finalized_at"),
            ).first()
            if original is not None and _campaign_product_row_finalized(original):
                for field in CAMPAIGN_PRODUCT_FINAL_FIELDS:
                    current = getattr(self, field)
                    if current != original[field]:
                        raise ValueError("Finalisierte Kampagnenpreise und -mengen sind unveränderlich.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if not self._state.adding and self.pk is not None and type(self).objects.filter(
            pk=self.pk,
        ).filter(_campaign_product_finalized_q()).exists():
            raise ValueError("Finalisierte Kampagnenprodukte sind unveränderlich und können nicht gelöscht werden.")
        return super().delete(*args, **kwargs)


class CampaignProductTier(models.Model):
    campaign_product = models.ForeignKey(CampaignProduct, on_delete=models.PROTECT, related_name="tiers")
    min_quantity = models.PositiveIntegerField()
    unit_price_cents = models.PositiveBigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=("campaign_product", "min_quantity"),
                                    name="orders_tier_unique_threshold"),
            models.CheckConstraint(condition=Q(min_quantity__gte=1), name="orders_tier_min_quantity"),
            models.CheckConstraint(
                condition=Q(unit_price_cents__gte=1, unit_price_cents__lte=MAX_CENTS),
                name="orders_tier_price",
            ),
        ]

    def __str__(self):
        return f"ab {self.min_quantity}: {self.unit_price_cents} Cent"


class Order(models.Model):
    class Status(models.TextChoices):
        RESERVED = "reserved", "Unverbindlich reserviert"
        CONFIRMED = "confirmed", "Bestätigt"
        FULFILLED = "fulfilled", "Abgeholt"
        CANCELLED = "cancelled", "Storniert"

    class Source(models.TextChoices):
        MEMBER = "member", "Mitglied"
        OFFLINE = "offline", "Offline erfasst"

    class PickupStatus(models.TextChoices):
        NOT_READY = "not_ready", "Noch nicht bereit"
        READY = "ready", "Abholbereit"
        COLLECTED = "collected", "Abgeholt"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    order_number = models.CharField(max_length=40, unique=True)
    member = models.ForeignKey("members.Member", on_delete=models.PROTECT, related_name="collective_orders")
    campaign = models.ForeignKey(Campaign, on_delete=models.PROTECT, related_name="orders")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.RESERVED)
    pickup_status = models.CharField(
        max_length=12, choices=PickupStatus.choices, default=PickupStatus.NOT_READY,
    )
    source = models.CharField(max_length=10, choices=Source.choices)
    submission_id = models.UUIDField(null=True, blank=True, unique=True)
    submission_digest = models.BinaryField(max_length=32, null=True, blank=True)
    total_cents = models.PositiveBigIntegerField(null=True, blank=True)
    due_on = models.DateField(null=True, blank=True)
    payment_receivable = models.OneToOneField(
        "payments.Receivable", on_delete=models.PROTECT, null=True, blank=True, related_name="collective_order",
    )
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                     related_name="+")
    confirmed_at = models.DateTimeField(null=True, blank=True)
    cancelled_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                     related_name="+")
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancellation_reason = models.CharField(max_length=300, blank=True, default="")
    fulfilled_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
                                     related_name="+")
    fulfilled_at = models.DateTimeField(null=True, blank=True)
    revision = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    objects = OrderQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.CheckConstraint(condition=~Q(order_number=""), name="orders_order_number_nonempty"),
            models.CheckConstraint(
                condition=Q(status__in=("reserved", "confirmed", "fulfilled", "cancelled")),
                name="orders_order_status_valid",
            ),
            models.CheckConstraint(
                condition=Q(source__in=("member", "offline")), name="orders_order_source_valid",
            ),
            models.CheckConstraint(
                condition=Q(pickup_status__in=("not_ready", "ready", "collected")),
                name="orders_order_pickup_valid",
            ),
            models.CheckConstraint(
                condition=Q(total_cents__isnull=True) | Q(total_cents__gte=1, total_cents__lte=MAX_CENTS),
                name="orders_order_total_positive",
            ),
            models.CheckConstraint(
                condition=(
                    Q(status="reserved", pickup_status="not_ready", confirmed_at__isnull=True,
                      confirmed_by__isnull=True, total_cents__isnull=True, due_on__isnull=True,
                      payment_receivable__isnull=True, fulfilled_at__isnull=True,
                      fulfilled_by__isnull=True)
                    | Q(status="confirmed", pickup_status__in=("not_ready", "ready"),
                        confirmed_at__isnull=False, confirmed_by__isnull=False, total_cents__isnull=False,
                        total_cents__gte=1, due_on__isnull=False, payment_receivable__isnull=False,
                        fulfilled_at__isnull=True, fulfilled_by__isnull=True)
                    | Q(status="fulfilled", pickup_status="collected", confirmed_at__isnull=False,
                        confirmed_by__isnull=False, total_cents__isnull=False, total_cents__gte=1,
                        due_on__isnull=False, payment_receivable__isnull=False,
                        fulfilled_at__isnull=False, fulfilled_by__isnull=False)
                    | Q(status="cancelled")
                ),
                name="orders_order_confirmation_pair",
            ),
            models.CheckConstraint(
                condition=(
                    (Q(status="cancelled", cancelled_at__isnull=False, cancelled_by__isnull=False)
                     & ~Q(cancellation_reason=""))
                    | (~Q(status="cancelled") & Q(cancelled_at__isnull=True, cancelled_by__isnull=True,
                                                 cancellation_reason=""))
                ),
                name="orders_order_cancellation_pair",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["member", "status", "created_at"], name="orders_order_member_status"),
            models.Index(fields=["campaign", "status"], name="orders_order_campaign_status"),
            models.Index(fields=["status", "due_on"], name="orders_order_status_due"),
        ]

    def __str__(self):
        return f"{self.order_number} · {self.get_status_display()}"

    def save(self, *args, **kwargs):
        if not self._state.adding and self.pk is not None:
            original = type(self).objects.filter(pk=self.pk).values(
                *ORDER_SNAPSHOT_FIELDS, "submission_digest", "status",
            ).first()
            if original is not None:
                for field in ORDER_BINDING_FIELDS:
                    if getattr(self, field) != original[field]:
                        raise ValueError("Vorgangsbindung ist unveränderlich.")
                if _order_row_locked(original):
                    allowed = {"total_cents"} if _amendment_unlocked(self.pk) else set()
                    for field in ORDER_SNAPSHOT_FIELDS:
                        if field not in allowed and getattr(self, field) != original[field]:
                            raise ValueError("Bestätigte Bestell-Snapshots sind unveränderlich.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if not self._state.adding and self.pk is not None and type(self).objects.filter(
            pk=self.pk,
        ).filter(_order_locked_q()).exists():
            raise ValueError("Bestätigte Bestellungen sind unveränderlich und können nicht gelöscht werden.")
        return super().delete(*args, **kwargs)


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name="items")
    campaign_product = models.ForeignKey(CampaignProduct, on_delete=models.PROTECT, related_name="order_items")
    product_name = models.CharField(max_length=160)
    category_name = models.CharField(max_length=120)
    supplier_name = models.CharField(max_length=160)
    unit_name = models.CharField(max_length=60)
    unit_abbreviation = models.CharField(max_length=20, blank=True, default="")
    quantity = models.PositiveIntegerField()
    unit_price_cents = models.PositiveBigIntegerField(null=True, blank=True)
    line_total_cents = models.PositiveBigIntegerField(null=True, blank=True)
    objects = OrderItemQuerySet.as_manager()

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=("order", "campaign_product"), name="orders_item_unique_product"),
            models.CheckConstraint(condition=Q(quantity__gte=1, quantity__lte=MAX_QUANTITY),
                                   name="orders_item_quantity"),
            models.CheckConstraint(
                condition=(
                    Q(unit_price_cents__isnull=True, line_total_cents__isnull=True)
                    | Q(unit_price_cents__isnull=False, unit_price_cents__gte=1,
                        unit_price_cents__lte=MAX_CENTS, line_total_cents__isnull=False,
                        line_total_cents__gte=1, line_total_cents__lte=MAX_CENTS)
                ),
                name="orders_item_price_pair",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["order"], name="orders_item_order"),
            models.Index(fields=["campaign_product"], name="orders_item_campaign_product"),
        ]

    def __str__(self):
        return f"{self.product_name} × {self.quantity}"

    def save(self, *args, **kwargs):
        existing_locked = (
            not self._state.adding and self.pk is not None
            and type(self).objects.filter(pk=self.pk).filter(_order_locked_q(prefix="order__")).exists()
        )
        target_locked = (
            self.order_id is not None
            and Order.objects.filter(pk=self.order_id).filter(_order_locked_q()).exists()
        )
        if (existing_locked or target_locked) and not _amendment_unlocked(self.order_id):
            raise ValueError("Bestätigte Bestellpositionen sind unveränderlich.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if not self._state.adding and self.pk is not None and type(self).objects.filter(
            pk=self.pk,
        ).filter(_order_locked_q(prefix="order__")).exists() and not _amendment_unlocked(self.order_id):
            raise ValueError("Bestätigte Bestellpositionen sind unveränderlich.")
        return super().delete(*args, **kwargs)


class OrderAuditQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise ValueError("Das Bestellprotokoll ist unveränderlich.")

    def delete(self):
        raise ValueError("Das Bestellprotokoll ist unveränderlich.")


class OrderAudit(models.Model):
    """Append-only historical evidence for catalog, campaign and order events."""

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    campaign = models.ForeignKey(Campaign, on_delete=models.PROTECT, null=True, blank=True,
                                 related_name="audit_events")
    order = models.ForeignKey(Order, on_delete=models.PROTECT, null=True, blank=True,
                              related_name="audit_events")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    action = models.CharField(max_length=48)
    details = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = OrderAuditQuerySet.as_manager()

    class Meta:
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["campaign", "created_at"], name="orders_audit_campaign_created"),
            models.Index(fields=["order", "created_at"], name="orders_audit_order_created"),
        ]

    def __str__(self):
        return f"{self.action} · {self.created_at:%Y-%m-%d %H:%M}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValueError("Das Bestellprotokoll ist unveränderlich.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Das Bestellprotokoll ist unveränderlich.")


class OrderExportRun(models.Model):
    """Minimized audit of successful authorized CSV exports (no PII/search text)."""

    class Kind(models.TextChoices):
        AGGREGATION = "aggregation", "Mengenaggregation"

    id = models.BigAutoField(primary_key=True)
    kind = models.CharField(max_length=20, choices=Kind.choices)
    row_count = models.PositiveIntegerField()
    columns = models.JSONField(default=list)
    campaign = models.ForeignKey(Campaign, on_delete=models.PROTECT, null=True, blank=True,
                                 related_name="export_runs")
    filtered = models.BooleanField(default=False)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.get_kind_display()} · {self.row_count} Zeilen"
