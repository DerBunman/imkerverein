"""Transactional domain services for collective orders (#53-#57).

Every write runs under the shared ``RoleControl`` lock, re-checks fresh
authorization/object/member scopes and optimistic revisions, and writes an
append-only ``OrderAudit`` row in the same transaction. Receivables are created
and reduced exclusively through ``payments.ledger`` with stable source keys.
"""
import csv
import hashlib
import io
import json
import math
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, timedelta
from uuid import UUID, uuid4

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models import F, IntegerField, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from accounts import mfa, role_admin
from members import member_admin
from members.models import Member
from members.selectors import active_member, member_rights_suspended
from payments import access as payment_access
from payments import balances, ledger

from . import access, pricing, selectors
from .eligibility import eligibility_reason, member_orders_eligible
from .models import (
    MAX_CENTS,
    MAX_QUANTITY,
    Campaign,
    CampaignProduct,
    CampaignProductTier,
    Order,
    OrderAmendment,
    OrderAudit,
    OrderItem,
    OrderItemCorrection,
    OrderShortfallCredit,
    Product,
    ProductCategory,
    Supplier,
    Unit,
    allow_confirmed_amendment,
    allow_pending_amendment,
    apply_effective_quantities,
    shortfall_credited_quantities,
)

MAX_TEXT = 10000
MAX_CAMPAIGN_TITLE_LENGTH = 160
MAX_PAYMENT_DUE_DAYS = 3650
MAX_PRODUCT_POSITION = 10000
CATALOG_LIMITS = {
    "category": {"name": 120},
    "unit": {"name": 60, "abbreviation": 20},
    "supplier": {"name": 160},
    "product": {"name": 160},
}


def _lock_actor(request):
    role_admin.lock_control()
    actor = access.actor(request, lock=True)
    if actor is None:
        raise PermissionDenied
    return actor


def _require_global(request, actor):
    if access.object_scopes_for(request, actor) is not None:
        raise PermissionDenied


def _require_campaign_scope(request, actor, campaign):
    if not access.can_manage_campaign_for(request, actor, campaign):
        raise PermissionDenied


def _require_member_scope(request, member):
    if not (member_admin.allowed(request, member, member_admin.READ)
            or member_admin.allowed(request, member, member_admin.MANAGE)):
        raise PermissionDenied


def _actor_member(actor, member):
    return bool(actor is not None and member is not None and member.user_id == actor.pk)


def _iso(value):
    if value is None:
        return None
    if isinstance(value, (date,)) and not hasattr(value, "hour"):
        return value.isoformat()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _member_details(member):
    return {"member_name": member.display_name, "member_number": member.member_number}


def _audit(actor, action, details, *, campaign=None, order=None):
    clean = {}
    for key, value in details.items():
        if value is None or isinstance(value, (str, int, float, bool, dict, list, tuple)):
            clean[key] = value
        else:
            clean[key] = _iso(value)
    return OrderAudit.objects.create(
        actor=actor, action=action, details=clean, campaign=campaign, order=order,
    )


def _clean_text(value, max_length, message):
    value = (value or "").strip()
    if len(value) > max_length:
        raise ValidationError(message)
    return value


def _require_reason(reason, *, required=True, default="", max_length=300):
    value = (reason or "").strip()
    if required and not value:
        raise ValidationError("Bitte einen Grund angeben.")
    if not value:
        value = default
    if len(value) > max_length:
        raise ValidationError("Grund ist zu lang.")
    return value


def _bump_campaign_revision(campaign):
    campaign.revision += 1
    campaign.save(update_fields=["revision", "updated_at"])


# --- Catalog ------------------------------------------------------------------


def _catalog_text(data, field, error_message):
    value = (data.get(field) or "").strip()
    if len(value) > MAX_TEXT:
        raise ValidationError(error_message)
    return value


def _catalog_product_relations(data, current=None):
    values = {}
    for field, model, label in (
        ("category", ProductCategory, "Kategorie"),
        ("unit", Unit, "Einheit"),
        ("supplier", Supplier, "Lieferant"),
    ):
        identifier = data.get(field)
        if hasattr(identifier, "pk"):
            identifier = identifier.pk
        key = identifier if isinstance(identifier, UUID) else _uuid(identifier)
        obj = model.objects.filter(pk=key).first() if key else None
        if obj is None:
            raise ValidationError(f"Bitte gültige {label} wählen.")
        if not obj.is_active and (current is None or getattr(current, field) != obj):
            raise ValidationError(f"{label} ist inaktiv.")
        values[field] = obj
    return values


def _catalog_values(kind, data, current=None):
    if kind not in selectors.CATALOG_MODELS:
        raise ValidationError("Unbekannte Katalogart.")
    limits = CATALOG_LIMITS[kind]
    name = (data.get("name") or "").strip()
    if not name or len(name) > limits["name"]:
        raise ValidationError("Bitte eine gültige Bezeichnung angeben.")
    values = {"name": name, "is_active": bool(data.get("is_active", True))}
    if kind in {"category", "supplier"}:
        field = "description" if kind == "category" else "note"
        values[field] = _catalog_text(data, field, "Text ist zu lang.")
    elif kind == "unit":
        abbreviation = (data.get("abbreviation") or "").strip()
        if len(abbreviation) > limits["abbreviation"]:
            raise ValidationError("Kürzel ist zu lang.")
        values["abbreviation"] = abbreviation
    elif kind == "product":
        values["description"] = _catalog_text(data, "description", "Beschreibung ist zu lang.")
        values.update(_catalog_product_relations(data, current=current))
    return values


def _uuid(value):
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _catalog_value_snapshot(value):
    if hasattr(value, "pk"):
        return {"id": str(value.pk), "name": getattr(value, "name", str(value))}
    return value


@transaction.atomic
def create_catalog(request, kind, data):
    actor = _lock_actor(request)
    _require_global(request, actor)
    model = selectors.CATALOG_MODELS.get(kind)
    if model is None:
        raise ValidationError("Unbekannte Katalogart.")
    values = _catalog_values(kind, data)
    if model.objects.filter(name__iexact=values["name"]).exists():
        raise ValidationError("Diese Bezeichnung ist bereits vergeben.")
    obj = model(**values)
    try:
        with transaction.atomic():
            obj.full_clean()
            obj.save()
    except IntegrityError:
        raise ValidationError("Diese Bezeichnung ist bereits vergeben.") from None
    label = getattr(obj, "name", str(obj))
    details = {"entity_kind": kind, "entity_id": str(obj.pk), "entity_label": label,
               "values": {key: _catalog_value_snapshot(value) for key, value in values.items()}}
    _audit(actor, "catalog_created", details)
    return obj


@transaction.atomic
def update_catalog(request, kind, entity_id, expected, data):
    actor = _lock_actor(request)
    _require_global(request, actor)
    model = selectors.CATALOG_MODELS.get(kind)
    if model is None:
        raise ValidationError("Unbekannte Katalogart.")
    key = _uuid(entity_id)
    obj = model.objects.select_for_update().filter(pk=key).first() if key else None
    if obj is None:
        raise PermissionDenied
    if type(expected) is not int or expected != obj.revision:
        raise ValidationError("Der Eintrag wurde inzwischen geändert. Bitte neu laden.")
    values = _catalog_values(kind, data, current=obj)
    if model.objects.filter(name__iexact=values["name"]).exclude(pk=obj.pk).exists():
        raise ValidationError("Diese Bezeichnung ist bereits vergeben.")
    changes = {}
    for field in selectors.CATALOG_FIELDS[kind]:
        new = values.get(field)
        old = getattr(obj, field)
        old_value = getattr(old, "pk", old)
        new_value = getattr(new, "pk", new)
        if old_value != new_value:
            changes[field] = {"before": _catalog_value_snapshot(old), "after": _catalog_value_snapshot(new)}
            setattr(obj, field, new)
    if not changes:
        return obj
    obj.revision += 1
    try:
        with transaction.atomic():
            obj.full_clean()
            obj.save()
    except IntegrityError:
        raise ValidationError("Diese Bezeichnung ist bereits vergeben.") from None
    _audit(actor, "catalog_updated", {
        "entity_kind": kind, "entity_id": str(obj.pk), "entity_label": obj.name, "changes": changes,
    })
    return obj


# --- Campaign management ------------------------------------------------------


def _aware_datetime(value, message):
    if value is None or timezone.is_naive(value):
        raise ValidationError(message)
    return value


def _validate_campaign_data(data):
    title = (data.get("title") or "").strip()
    if not title or len(title) > MAX_CAMPAIGN_TITLE_LENGTH:
        raise ValidationError("Bitte einen gültigen Kampagnentitel angeben.")
    description = (data.get("description") or "").strip()
    if len(description) > MAX_TEXT:
        raise ValidationError("Beschreibung ist zu lang.")
    visibility = data.get("visibility")
    if visibility not in dict(Campaign.Visibility.choices):
        raise ValidationError("Ungültige Sichtbarkeit.")
    price_mode = data.get("price_mode")
    if price_mode not in dict(Campaign.PriceMode.choices):
        raise ValidationError("Ungültiges Preismodell.")
    opens = _aware_datetime(data.get("order_opens_at"), "Bitte gültigen Bestellbeginn angeben.")
    closes = _aware_datetime(data.get("order_closes_at"), "Bitte gültiges Bestellende angeben.")
    if closes <= opens:
        raise ValidationError("Das Bestellende muss nach dem Bestellbeginn liegen.")
    due_mode = data.get("payment_due_mode")
    if due_mode not in dict(Campaign.PaymentDueMode.choices):
        raise ValidationError("Ungültige Zahlungsfälligkeit.")
    due_on = data.get("payment_due_on")
    due_days = data.get("payment_due_days")
    if due_mode == Campaign.PaymentDueMode.FIXED_DATE:
        if type(due_on) is not date or due_days not in (None, ""):
            raise ValidationError("Für ein festes Fälligkeitsdatum bitte ein gültiges Datum angeben.")
        due_days = None
    else:
        if (due_on not in (None, "") or type(due_days) is not int
                or not 1 <= due_days <= MAX_PAYMENT_DUE_DAYS):
            raise ValidationError("Die Zahlungsfrist muss zwischen 1 und 3650 Tagen liegen.")
        due_on = None
    return {
        "title": title, "description": description, "visibility": visibility, "price_mode": price_mode,
        "order_opens_at": opens, "order_closes_at": closes, "payment_due_mode": due_mode,
        "payment_due_on": due_on, "payment_due_days": due_days,
    }


def _campaign_audit_snapshot(campaign):
    return {
        "title": campaign.title, "description": campaign.description,
        "visibility": campaign.visibility, "price_mode": campaign.price_mode,
        "order_opens_at": _iso(campaign.order_opens_at),
        "order_closes_at": _iso(campaign.order_closes_at),
        "payment_due_mode": campaign.payment_due_mode,
        "payment_due_on": _iso(campaign.payment_due_on),
        "payment_due_days": campaign.payment_due_days,
    }


@transaction.atomic
def create_campaign(request, data):
    actor = _lock_actor(request)
    _require_global(request, actor)
    values = _validate_campaign_data(data)
    campaign = Campaign.objects.create(status="draft", revision=0, created_by=actor, **values)
    _audit(actor, "campaign_created", {
        "campaign_title": campaign.title, "status": campaign.status,
        "after": _campaign_audit_snapshot(campaign),
    }, campaign=campaign)
    return campaign


@transaction.atomic
def update_campaign(request, campaign_id, expected, data):
    actor = _lock_actor(request)
    key = _uuid(campaign_id)
    campaign = Campaign.objects.select_for_update().filter(pk=key).first() if key else None
    if campaign is None or not access.can_manage_campaign_for(request, actor, campaign):
        raise PermissionDenied
    if campaign.status != "draft":
        raise ValidationError("Nur Entwürfe können bearbeitet werden.")
    if type(expected) is not int or expected != campaign.revision:
        raise ValidationError("Die Kampagne wurde inzwischen geändert. Bitte neu laden.")
    values = _validate_campaign_data(data)
    changes = {}
    before = _campaign_audit_snapshot(campaign)
    for field, value in values.items():
        old = getattr(campaign, field)
        if old != value:
            old_value = _iso(old) if hasattr(old, "isoformat") else old
            new_value = _iso(value) if hasattr(value, "isoformat") else value
            changes[field] = {"before": old_value, "after": new_value}
            setattr(campaign, field, value)
    if not changes:
        return campaign
    campaign.revision += 1
    campaign.save()
    _audit(actor, "campaign_updated", {
        "campaign_title": campaign.title, "changes": changes, "before": before,
        "after": _campaign_audit_snapshot(campaign),
    }, campaign=campaign)
    return campaign


def _parse_tiers(raw_tiers):
    tiers = []
    if raw_tiers is None:
        return tiers
    for item in raw_tiers:
        if isinstance(item, dict):
            minimum, price = item.get("min_quantity"), item.get("unit_price_cents")
        else:
            minimum, price = item
        if type(minimum) is not int or minimum < 1 or minimum > MAX_QUANTITY:
            raise ValidationError("Staffelmengen müssen positive ganze Zahlen sein.")
        if type(price) is not int or not 1 <= price <= MAX_CENTS:
            raise ValidationError("Staffelpreise müssen positiv in Cent angegeben sein.")
        tiers.append((minimum, price))
    if len({minimum for minimum, _ in tiers}) != len(tiers):
        raise ValidationError("Staffelgrenzen dürfen nicht doppelt vorkommen.")
    ordered = sorted(tiers)
    for (_, previous_price), (_, price) in zip(ordered, ordered[1:], strict=False):
        if price > previous_price:
            raise ValidationError("Staffelpreise dürfen mit steigender Menge nicht ansteigen.")
    return ordered


def _campaign_product_target(data):
    product_id = data.get("product")
    if hasattr(product_id, "pk"):
        product_id = product_id.pk
    key = product_id if isinstance(product_id, UUID) else _uuid(product_id)
    product = Product.objects.filter(pk=key).first() if key else None
    if product is None:
        raise ValidationError("Bitte ein gültiges Produkt wählen.")
    if not product.is_active:
        raise ValidationError("Inaktive Produkte können nicht in eine Kampagne aufgenommen werden.")
    return product


def _ensure_campaign_product_unique(campaign, product, existing_id):
    duplicate = CampaignProduct.objects.filter(campaign=campaign, product=product)
    if existing_id is not None:
        duplicate = duplicate.exclude(pk=existing_id)
    if duplicate.exists():
        raise ValidationError("Dieses Produkt ist bereits in der Kampagne enthalten.")


def _campaign_product_quantities(data):
    min_quantity = data.get("min_quantity", 1)
    if type(min_quantity) is not int or not 1 <= min_quantity <= MAX_QUANTITY:
        raise ValidationError("Mindestmenge muss eine positive ganze Zahl sein.")
    max_quantity = data.get("max_quantity")
    if max_quantity in (None, ""):
        max_quantity = None
    elif type(max_quantity) is not int or not min_quantity <= max_quantity <= MAX_QUANTITY:
        raise ValidationError("Höchstmenge muss mindestens der Mindestmenge entsprechen.")
    return min_quantity, max_quantity


def _campaign_product_position(data):
    position = data.get("position", 0)
    if type(position) is not int or not 0 <= position <= MAX_PRODUCT_POSITION:
        raise ValidationError("Ungültige Sortierposition.")
    return position


def _campaign_product_prices(campaign, data, max_quantity=None):
    fixed_price = data.get("fixed_unit_price_cents")
    if fixed_price in (None, ""):
        fixed_price = None
    tiers = _parse_tiers(data.get("tiers"))
    if campaign.price_mode == Campaign.PriceMode.FIXED:
        if type(fixed_price) is not int or not 1 <= fixed_price <= MAX_CENTS:
            raise ValidationError("Fixpreis muss positiv in Cent angegeben sein.")
        if tiers:
            raise ValidationError("Staffelpreise sind nur beim variablen Preismodell zulässig.")
    else:
        if fixed_price is not None:
            raise ValidationError("Beim variablen Preismodell wird kein Fixpreis gepflegt.")
        if not tiers or min(minimum for minimum, _ in tiers) != 1:
            raise ValidationError("Variable Preise benötigen Staffeln, die bei Menge 1 beginnen.")
        if max_quantity is not None and any(minimum > max_quantity for minimum, _ in tiers):
            raise ValidationError("Staffelgrenzen dürfen die Höchstmenge je Bestellung nicht überschreiten.")
    return fixed_price, tiers


def _validate_campaign_product(campaign, data, *, existing_id=None):
    product = _campaign_product_target(data)
    _ensure_campaign_product_unique(campaign, product, existing_id)
    min_quantity, max_quantity = _campaign_product_quantities(data)
    position = _campaign_product_position(data)
    fixed_price, tiers = _campaign_product_prices(campaign, data, max_quantity)
    return {"product": product, "fixed_unit_price_cents": fixed_price, "min_quantity": min_quantity,
            "max_quantity": max_quantity, "position": position}, tiers

def _campaign_product_snapshot(row):
    return {
        "campaign_product_id": str(row.pk), "product_id": str(row.product_id),
        "product_name": row.product.name, "unit_name": row.product.unit.name,
        "fixed_unit_price_cents": row.fixed_unit_price_cents,
        "min_quantity": row.min_quantity, "max_quantity": row.max_quantity,
        "position": row.position,
        "tiers": [[tier.min_quantity, tier.unit_price_cents] for tier in row.tiers.all().order_by("min_quantity")],
    }


@transaction.atomic
def add_campaign_product(request, campaign_id, expected, data):
    actor = _lock_actor(request)
    key = _uuid(campaign_id)
    campaign = Campaign.objects.select_for_update().filter(pk=key).first() if key else None
    if campaign is None or not access.can_manage_campaign_for(request, actor, campaign):
        raise PermissionDenied
    if campaign.status != "draft":
        raise ValidationError("Produkte können nur im Entwurf gepflegt werden.")
    if type(expected) is not int or expected != campaign.revision:
        raise ValidationError("Die Kampagne wurde inzwischen geändert. Bitte neu laden.")
    values, tiers = _validate_campaign_product(campaign, data)
    row = CampaignProduct.objects.create(campaign=campaign, **values)
    CampaignProductTier.objects.bulk_create([
        CampaignProductTier(campaign_product=row, min_quantity=minimum, unit_price_cents=price)
        for minimum, price in tiers
    ])
    campaign.revision += 1
    campaign.save(update_fields=["revision", "updated_at"])
    _audit(actor, "campaign_product_created", {
        "campaign_title": campaign.title, "product_name": row.product.name,
        "row": _campaign_product_snapshot(row),
    }, campaign=campaign)
    return row


@transaction.atomic
def update_campaign_product(request, campaign_id, row_id, expected, data):
    actor = _lock_actor(request)
    key = _uuid(campaign_id)
    campaign = Campaign.objects.select_for_update().filter(pk=key).first() if key else None
    if campaign is None or not access.can_manage_campaign_for(request, actor, campaign):
        raise PermissionDenied
    if campaign.status != "draft":
        raise ValidationError("Produkte können nur im Entwurf gepflegt werden.")
    if type(expected) is not int or expected != campaign.revision:
        raise ValidationError("Die Kampagne wurde inzwischen geändert. Bitte neu laden.")
    row_key = _uuid(row_id)
    row = CampaignProduct.objects.select_for_update().filter(pk=row_key, campaign=campaign).first()
    if row is None:
        raise PermissionDenied
    before = _campaign_product_snapshot(row)
    values, tiers = _validate_campaign_product(campaign, data, existing_id=row.pk)
    for field, value in values.items():
        setattr(row, field, value)
    row.save()
    row.tiers.all().delete()
    CampaignProductTier.objects.bulk_create([
        CampaignProductTier(campaign_product=row, min_quantity=minimum, unit_price_cents=price)
        for minimum, price in tiers
    ])
    campaign.revision += 1
    campaign.save(update_fields=["revision", "updated_at"])
    _audit(actor, "campaign_product_updated", {
        "campaign_title": campaign.title, "product_name": row.product.name,
        "before": before, "after": _campaign_product_snapshot(row),
    }, campaign=campaign)
    return row


@transaction.atomic
def remove_campaign_product(request, campaign_id, row_id, expected):
    actor = _lock_actor(request)
    key = _uuid(campaign_id)
    campaign = Campaign.objects.select_for_update().filter(pk=key).first() if key else None
    if campaign is None or not access.can_manage_campaign_for(request, actor, campaign):
        raise PermissionDenied
    if campaign.status != "draft":
        raise ValidationError("Produkte können nur im Entwurf entfernt werden.")
    if type(expected) is not int or expected != campaign.revision:
        raise ValidationError("Die Kampagne wurde inzwischen geändert. Bitte neu laden.")
    row_key = _uuid(row_id)
    row = CampaignProduct.objects.select_for_update().filter(pk=row_key, campaign=campaign).first()
    if row is None:
        raise PermissionDenied
    if OrderItem.objects.filter(campaign_product=row).exists():
        raise ValidationError("Produkt wird bereits in Bestellungen verwendet.")
    before = _campaign_product_snapshot(row)
    row.tiers.all().delete()
    row.delete()
    campaign.revision += 1
    campaign.save(update_fields=["revision", "updated_at"])
    _audit(actor, "campaign_product_removed", {
        "campaign_title": campaign.title, "product_name": before["product_name"], "before": before,
    }, campaign=campaign)


def _validate_publishable_products(campaign):
    rows = list(selectors.campaign_products(campaign))
    if not rows:
        raise ValidationError("Bitte mindestens ein Produkt hinzufügen, bevor die Kampagne veröffentlicht wird.")
    for row in rows:
        if not row.product.is_active:
            raise ValidationError(f"Produkt „{row.product.name}“ ist inaktiv.")
        tiers = list(row.tiers.all())
        if campaign.price_mode == Campaign.PriceMode.FIXED:
            if row.fixed_unit_price_cents is None or tiers:
                raise ValidationError(f"Fixpreis für „{row.product.name}“ unvollständig.")
        else:
            ordered_tiers = sorted((tier.min_quantity, tier.unit_price_cents) for tier in tiers)
            if (row.fixed_unit_price_cents is not None or not ordered_tiers
                    or ordered_tiers[0][0] != 1):
                raise ValidationError(f"Staffelpreise für „{row.product.name}“ unvollständig.")
            if any(later[1] > earlier[1] for earlier, later in zip(ordered_tiers, ordered_tiers[1:], strict=False)):
                raise ValidationError(f"Staffelpreise für „{row.product.name}“ steigen mit der Menge an.")
            if row.max_quantity is not None and any(minimum > row.max_quantity for minimum, _ in ordered_tiers):
                raise ValidationError(f"Staffelpreise für „{row.product.name}“ überschreiten die Höchstmenge.")
    return rows


@transaction.atomic
def publish_campaign(request, campaign_id, expected):
    actor = _lock_actor(request)
    key = _uuid(campaign_id)
    campaign = Campaign.objects.select_for_update().filter(pk=key).first() if key else None
    if campaign is None or not access.can_manage_campaign_for(request, actor, campaign):
        raise PermissionDenied
    if campaign.status != "draft":
        raise ValidationError("Nur Entwürfe können veröffentlicht werden.")
    if type(expected) is not int or expected != campaign.revision:
        raise ValidationError("Die Kampagne wurde inzwischen geändert. Bitte neu laden.")
    rows = _validate_publishable_products(campaign)
    campaign.status = "open"
    campaign.revision += 1
    campaign.save(update_fields=["status", "revision", "updated_at"])
    _audit(actor, "campaign_published", {
        "campaign_title": campaign.title, "status": campaign.status,
        "products": [_campaign_product_snapshot(row) for row in rows],
        "order_opens_at": _iso(campaign.order_opens_at), "order_closes_at": _iso(campaign.order_closes_at),
        "price_mode": campaign.price_mode,
    }, campaign=campaign)
    return campaign


@transaction.atomic
def close_campaign(request, campaign_id, expected):
    actor = _lock_actor(request)
    key = _uuid(campaign_id)
    campaign = Campaign.objects.select_for_update().filter(pk=key).first() if key else None
    if campaign is None or not access.can_manage_campaign_for(request, actor, campaign):
        raise PermissionDenied
    if campaign.status != "open":
        raise ValidationError("Nur offene Kampagnen können geschlossen werden.")
    if type(expected) is not int or expected != campaign.revision:
        raise ValidationError("Die Kampagne wurde inzwischen geändert. Bitte neu laden.")
    campaign.status = "closed"
    campaign.revision += 1
    campaign.save(update_fields=["status", "revision", "updated_at"])
    _audit(actor, "campaign_closed", {
        "campaign_title": campaign.title, "status": campaign.status,
        "binding_orders": Order.objects.filter(
            campaign=campaign, binding=True, status__in=("reserved", "confirmed"),
        ).count(),
        "legacy_open_orders": Order.objects.filter(
            campaign=campaign, binding=False, status="reserved",
        ).count(),
    }, campaign=campaign)
    return campaign


FINALIZATION_PREVIEW_SALT = "orders.finalization.preview.v1"
FINALIZATION_PREVIEW_MAX_AGE = 1800
FINALIZATION_PREVIEW_ORDER_LIMIT = 100
FINALIZATION_CSV_MAX_ROWS = 1000
FINALIZATION_CSV_MAX_BYTES = 512 * 1024
FINALIZATION_ACTIVE_STATUSES = ("reserved", "confirmed", "fulfilled")


@contextmanager
def _consistent_read():
    """One consistent database snapshot for a preview/CSV read (prefer REPEATABLE READ).

    Inside an existing outer transaction (for example Django tests) the current
    transaction/savepoint is reused; in normal requests the top-level read-only
    transaction uses REPEATABLE READ on PostgreSQL so products, digest and page
    rows never come from different database moments.
    """
    if connection.in_atomic_block:
        yield
        return
    with transaction.atomic():
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        yield


def _finalization_preconditions(campaign, expected):
    if (campaign.price_mode != "variable" or campaign.status != "closed"
            or campaign.prices_finalized_at is not None):
        raise ValidationError("Die Endpreise können nur einmal nach Bestellschluss festgestellt werden.")
    if type(expected) is not int or expected != campaign.revision:
        raise ValidationError("Die Kampagne wurde inzwischen geändert. Bitte neu laden.")


def _finalization_member_access(request, pending_members):
    if not pending_members:
        return
    member_scopes = selectors.member_scope_projection(request)
    if any(value is None for value in member_scopes.values()):
        return
    visible = selectors.visible_members_from_scopes(member_scopes)
    visible_ids = set(visible.filter(pk__in=pending_members).values_list("pk", flat=True))
    if not set(pending_members) <= visible_ids:
        raise PermissionDenied


def _finalization_correction_delta_subquery():
    return Subquery(
        OrderItemCorrection.objects.filter(order_item_id=OuterRef("pk"))
        .values("order_item_id").annotate(total=Sum("quantity_delta")).values("total")[:1],
        output_field=IntegerField(),
    )


def _finalization_products(campaign, *, lock=False):
    products_query = CampaignProduct.objects.filter(campaign=campaign).select_related(
        "product", "product__unit",
    ).prefetch_related("tiers").order_by("position", "pk")
    if lock:
        products_query = products_query.select_for_update(of=("self",))
    rows = list(products_query)
    correction_subquery = _finalization_correction_delta_subquery()
    totals = dict(
        OrderItem.objects.filter(
            campaign_product__campaign=campaign,
            order__status__in=FINALIZATION_ACTIVE_STATUSES,
        ).annotate(
            correction_delta=Coalesce(correction_subquery, Value(0), output_field=IntegerField()),
        ).annotate(
            effective_quantity=F("quantity") + F("correction_delta"),
        ).values("campaign_product_id").annotate(
            total=Sum("effective_quantity"),
        ).values_list("campaign_product_id", "total")
    )
    product_rows = []
    price_map = {}
    for row in rows:
        total = int(totals.get(row.pk, 0))
        price = pricing.tier_price_for_total(row, total)
        price_map[row.pk] = price
        product_rows.append({
            "row": row, "campaign_product_id": str(row.pk),
            "product_name": row.product.name, "unit_name": row.product.unit.name,
            "total_quantity": total, "unit_price_cents": price,
            "unit_price_label": pricing.money(price),
        })
    return rows, product_rows, price_map


def _finalization_order_total(items, price_map, order_label=""):
    lines = []
    for campaign_product_id, quantity in items:
        if quantity <= 0:
            continue
        price = price_map.get(campaign_product_id)
        if price is None:
            raise ValidationError(
                f"Endpreis für eine Bestellposition{order_label} fehlt.",
            )
        lines.append((quantity, price))
    if not lines:
        raise ValidationError(
            f"Bestellung{order_label} enthält keine positiven Positionen.",
        )
    return pricing.exact_total(lines)


def _iter_finalization_full_rows(campaign, price_map, due_on):
    """Stream all pending binding orders with totals without materializing objects."""
    orders = (
        Order.objects.filter(campaign=campaign, status="reserved", binding=True)
        .order_by("pk")
        .values_list(
            "pk", "member_id", "order_number",
            "member__person_kind", "member__organization_name",
            "member__given_names", "member__family_name",
        )
        .iterator(chunk_size=500)
    )
    correction_subquery = _finalization_correction_delta_subquery()
    items = (
        OrderItem.objects.filter(
            order__campaign=campaign, order__status="reserved", order__binding=True,
        ).annotate(
            correction_delta=Coalesce(correction_subquery, Value(0), output_field=IntegerField()),
        ).annotate(
            effective_quantity=F("quantity") + F("correction_delta"),
        ).values_list("order_id", "campaign_product_id", "effective_quantity")
        .order_by("order_id", "pk").iterator(chunk_size=500)
    )
    item_iter = iter(items)
    next_item = next(item_iter, None)
    for (
        order_id, member_id, order_number, person_kind, organization_name,
        given_names, family_name,
    ) in orders:
        member_name = (
            organization_name if person_kind == "legal"
            else f"{given_names} {family_name}"
        )
        lines_input = []
        while next_item is not None and next_item[0] == order_id:
            lines_input.append((next_item[1], next_item[2]))
            next_item = next(item_iter, None)
        total_cents = _finalization_order_total(lines_input, price_map)
        yield {
            "order_id": str(order_id),
            "member_id": str(member_id),
            "order_number": order_number,
            "member_name": member_name,
            "total_cents": total_cents,
            "total_label": pricing.money(total_cents),
            "due_on": due_on,
            "due_on_label": due_on.strftime("%d.%m.%Y"),
        }


def _finalization_orders_digest(campaign, price_map, due_on):
    digest = hashlib.sha256()
    count = 0
    total_receivable = 0
    for row in _iter_finalization_full_rows(campaign, price_map, due_on):
        payload = json.dumps(
            [row["order_id"], row["member_id"], row["total_cents"], row["due_on"].isoformat()],
            separators=(",", ":"), ensure_ascii=False,
        ).encode("utf-8")
        digest.update(payload + b"\n")
        count += 1
        total_receivable += row["total_cents"]
    return digest.hexdigest(), count, total_receivable


def _finalization_order_page(campaign, price_map, due_on, offset, limit):
    rows = list(
        Order.objects.filter(campaign=campaign, status="reserved", binding=True)
        .order_by("pk")[offset:offset + limit]
        .values(
            "pk", "member_id", "order_number", "member__person_kind",
            "member__organization_name", "member__given_names", "member__family_name",
        )
    )
    if not rows:
        return []
    ids = [row["pk"] for row in rows]
    correction_subquery = _finalization_correction_delta_subquery()
    items_by_order = {order_id: [] for order_id in ids}
    for order_id, campaign_product_id, effective_quantity in (
        OrderItem.objects.filter(order_id__in=ids).annotate(
            correction_delta=Coalesce(correction_subquery, Value(0), output_field=IntegerField()),
        ).annotate(
            effective_quantity=F("quantity") + F("correction_delta"),
        ).values_list("order_id", "campaign_product_id", "effective_quantity")
        .order_by("order_id", "pk")
    ):
        items_by_order[order_id].append((campaign_product_id, effective_quantity))
    result = []
    for row in rows:
        total_cents = _finalization_order_total(
            items_by_order.get(row["pk"], []), price_map,
        )
        member_name = (
            row["member__organization_name"] if row["member__person_kind"] == "legal"
            else f"{row['member__given_names']} {row['member__family_name']}"
        )
        result.append({
            "order_id": str(row["pk"]),
            "member_id": str(row["member_id"]),
            "order_number": row["order_number"],
            "member_name": member_name,
            "total_cents": total_cents,
            "total_label": pricing.money(total_cents),
            "due_on": due_on,
            "due_on_label": due_on.strftime("%d.%m.%Y"),
        })
    return result


def _finalization_snapshot_payload(actor, campaign, today, product_rows, digest, count):
    return {
        "v": 2,
        "actor_id": str(actor.pk),
        "campaign_id": str(campaign.pk),
        "campaign_revision": campaign.revision,
        "today": today.isoformat(),
        "products": [
            [row["campaign_product_id"], row["total_quantity"], row["unit_price_cents"]]
            for row in product_rows
        ],
        "orders_digest": digest,
        "orders_count": count,
    }


def _finalization_snapshot(
    request, actor, campaign, now, *, lock=False, page=1, page_size=None,
):
    if page_size is None:
        page_size = FINALIZATION_PREVIEW_ORDER_LIMIT
    active_orders = list(
        Order.objects.filter(
            campaign=campaign, status__in=FINALIZATION_ACTIVE_STATUSES,
        ).values("pk", "binding"),
    )
    binding_active = [row for row in active_orders if row["binding"]]
    legacy_active = [row for row in active_orders if not row["binding"]]
    if binding_active and legacy_active:
        raise ValidationError(
            "Die Kampagne enthält gleichzeitig verbindliche Bestellungen und unverbindliche "
            "Altreservierungen. Bitte Altreservierungen stornieren oder fachlich klären, bevor "
            "Endpreise festgestellt werden.",
        )
    pending_base = Order.objects.filter(campaign=campaign, status="reserved", binding=True)
    pending_orders = []
    if lock:
        pending_orders = list(
            pending_base.select_for_update(of=("self",)).select_related("member").order_by("pk"),
        )
        pending_member_ids = {order.member_id for order in pending_orders}
        _finalization_member_access(request, pending_member_ids)
        if pending_member_ids:
            members = {
                member.pk: member for member in Member.objects.select_for_update().filter(
                    pk__in=pending_member_ids,
                ).order_by("pk")
            }
            for order in pending_orders:
                order.member = members[order.member_id]
    else:
        pending_member_ids = set(pending_base.values_list("member_id", flat=True).distinct())
        _finalization_member_access(request, pending_member_ids)

    rows, product_rows, price_map = _finalization_products(campaign, lock=lock)
    today = timezone.localdate(now)
    due_on = _calculate_due(campaign, today)
    orders_digest, orders_count, total_receivable_cents = _finalization_orders_digest(
        campaign, price_map, due_on,
    )
    page_count = max(1, math.ceil(orders_count / page_size)) if orders_count else 1
    page = min(max(int(page or 1), 1), page_count)
    display_rows = _finalization_order_page(
        campaign, price_map, due_on, (page - 1) * page_size, page_size,
    )
    snapshot = _finalization_snapshot_payload(
        actor, campaign, today, product_rows, orders_digest, orders_count,
    )
    return {
        "rows": rows,
        "product_rows": product_rows,
        "price_map": price_map,
        "pending_orders": pending_orders,
        "orders": display_rows,
        "orders_total_count": orders_count,
        "orders_page_number": page,
        "orders_page_count": page_count,
        "orders_page_size": page_size,
        "orders_truncated": orders_count > len(display_rows),
        "snapshot": snapshot,
        "today": today,
        "total_receivable_cents": total_receivable_cents,
        "total_receivable_label": pricing.money(total_receivable_cents),
    }


def _finalization_token(data):
    return signing.dumps(data["snapshot"], salt=FINALIZATION_PREVIEW_SALT, compress=True)


def _finalization_preview_data_unlocked(request, campaign_id, expected, *, page=1):
    actor = access.actor(request)
    if actor is None:
        raise PermissionDenied
    key = _uuid(campaign_id)
    campaign = Campaign.objects.filter(pk=key).first() if key else None
    if campaign is None or not access.can_manage_campaign_for(request, actor, campaign):
        raise PermissionDenied
    _finalization_preconditions(campaign, expected)
    now = timezone.now()
    data = _finalization_snapshot(
        request, actor, campaign, now, lock=False, page=page,
    )
    return {
        **data,
        "campaign": campaign,
        "preview_token": _finalization_token(data),
    }


def _finalization_preview_data(request, campaign_id, expected, *, page=1):
    with _consistent_read():
        return _finalization_preview_data_unlocked(
            request, campaign_id, expected, page=page,
        )


def finalize_campaign_preview(request, campaign_id, expected, page=1):
    return _finalization_preview_data(request, campaign_id, expected, page=page)


def finalization_preview_page(request, campaign_id, expected, page=1):
    return _finalization_preview_data(request, campaign_id, expected, page=page)


def finalization_preview_csv(request, campaign_id, expected):
    with _consistent_read():
        actor = access.actor(request)
        if actor is None:
            raise PermissionDenied
        key = _uuid(campaign_id)
        campaign = Campaign.objects.filter(pk=key).first() if key else None
        if campaign is None or not access.can_manage_campaign_for(request, actor, campaign):
            raise PermissionDenied
        _finalization_preconditions(campaign, expected)
        now = timezone.now()
        # Validate mixed legacy/binding orders and the fresh member scope of all
        # affected members through the same snapshot path as the HTML preview.
        data = _finalization_snapshot(request, actor, campaign, now, lock=False)
        price_map = data["price_map"]
        snapshot = data["snapshot"]
        due_on = _calculate_due(campaign, data["today"])
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer, delimiter=";", quoting=csv.QUOTE_ALL)
        writer.writerow([
            "Bestellnummer", "Mitglied", "Forderung", "Fälligkeit", "Kampagne", "Stand",
        ])
        from members import import_csv

        digest = hashlib.sha256()
        count = 0
        total_receivable = 0
        for row in _iter_finalization_full_rows(campaign, price_map, due_on):
            count += 1
            if count > FINALIZATION_CSV_MAX_ROWS:
                raise ValidationError(
                    f"Die CSV-Vorschau überschreitet die zulässige Zeilenzahl "
                    f"({FINALIZATION_CSV_MAX_ROWS}). Bitte Kampagne eingrenzen.",
                )
            payload = json.dumps(
                [row["order_id"], row["member_id"], row["total_cents"],
                 row["due_on"].isoformat()],
                separators=(",", ":"), ensure_ascii=False,
            ).encode("utf-8")
            digest.update(payload + b"\n")
            total_receivable += row["total_cents"]
            writer.writerow([
                import_csv.spreadsheet_safe_cell(row["order_number"]),
                import_csv.spreadsheet_safe_cell(row["member_name"]),
                import_csv.spreadsheet_safe_cell(row["total_label"]),
                import_csv.spreadsheet_safe_cell(row["due_on_label"]),
                import_csv.spreadsheet_safe_cell(campaign.title),
                import_csv.spreadsheet_safe_cell(str(campaign.revision)),
            ])
            if buffer.tell() > FINALIZATION_CSV_MAX_BYTES:
                raise ValidationError(
                    f"Die CSV-Vorschau ist größer als {FINALIZATION_CSV_MAX_BYTES // 1024} KiB. "
                    "Bitte Kampagne eingrenzen.",
                )
        content = buffer.getvalue().encode("utf-8-sig")
        if len(content) > FINALIZATION_CSV_MAX_BYTES:
            raise ValidationError(
                f"Die CSV-Vorschau ist größer als {FINALIZATION_CSV_MAX_BYTES // 1024} KiB. "
                "Bitte Kampagne eingrenzen.",
            )
        if (
            count != snapshot["orders_count"]
            or digest.hexdigest() != snapshot["orders_digest"]
            or total_receivable != data["total_receivable_cents"]
        ):
            raise ValidationError(
                "Die CSV-Vorschau stimmt nicht mit dem gebundenen Vorschau-Digest überein. "
                "Bitte neu laden.",
            )
        return {
            **data,
            "campaign": campaign,
            "preview_token": _finalization_token(data),
            "csv_content": content,
            "row_count": count,
        }


def _verify_finalization_token(token, snapshot):
    if not isinstance(token, str) or not token.strip():
        raise ValidationError(
            "Bitte zuerst die Vorschau der Endpreise, Forderungen und Fälligkeiten laden und bestätigen.",
        )
    try:
        submitted = signing.loads(
            token, salt=FINALIZATION_PREVIEW_SALT, max_age=FINALIZATION_PREVIEW_MAX_AGE,
        )
    except signing.BadSignature:
        raise ValidationError(
            "Die Vorschau der Endpreise ist abgelaufen oder ungültig. Bitte neu laden.",
        ) from None
    if submitted != snapshot:
        raise ValidationError(
            "Die Vorschau der Endpreise ist veraltet: Bestellungen, Mengen, Preise, Fälligkeiten "
            "oder das Tagesdatum haben sich geändert. Bitte neu laden.",
        )


@transaction.atomic
def finalize_campaign_prices(request, campaign_id, expected, preview_token=""):  # nosec B107 - signed preview, not a password
    actor = _lock_actor(request)
    key = _uuid(campaign_id)
    campaign = Campaign.objects.select_for_update().filter(pk=key).first() if key else None
    if campaign is None or not access.can_manage_campaign_for(request, actor, campaign):
        raise PermissionDenied
    mfa.require_recent(request, actor)
    _finalization_preconditions(campaign, expected)
    now = timezone.now()
    data = _finalization_snapshot(request, actor, campaign, now, lock=True, page=1)
    _verify_finalization_token(preview_token, data["snapshot"])
    details = []
    for row_data in data["product_rows"]:
        row = row_data["row"]
        row.final_total_quantity = row_data["total_quantity"]
        row.final_unit_price_cents = row_data["unit_price_cents"]
        row.save(update_fields=["final_total_quantity", "final_unit_price_cents", "updated_at"])
        details.append({
            "campaign_product_id": row_data["campaign_product_id"],
            "product_name": row_data["product_name"],
            "unit_name": row_data["unit_name"],
            "total_quantity": row_data["total_quantity"],
            "unit_price_cents": row_data["unit_price_cents"],
        })
    campaign.prices_finalized_at = now
    campaign.revision += 1
    campaign.save(update_fields=["prices_finalized_at", "revision", "updated_at"])
    pending_orders = data["pending_orders"]
    for order in pending_orders:
        _confirm_reserved_order(
            order, actor, now=now,
            reason="Automatisch bei Preisfeststellung", source="finalization",
            campaign=campaign,
        )
    legacy_pending = Order.objects.filter(
        campaign=campaign, status="reserved", binding=False,
    ).count()
    _audit(actor, "campaign_prices_finalized", {
        "campaign_title": campaign.title, "products": details,
        "confirmed_orders": len(pending_orders), "legacy_open_orders": legacy_pending,
    }, campaign=campaign)
    return campaign

@transaction.atomic
def start_fulfilling(request, campaign_id, expected):
    actor = _lock_actor(request)
    key = _uuid(campaign_id)
    campaign = Campaign.objects.select_for_update().filter(pk=key).first() if key else None
    if campaign is None or not access.can_manage_campaign_for(request, actor, campaign):
        raise PermissionDenied
    if campaign.status != "closed":
        raise ValidationError("Nur geschlossene Kampagnen können in die Abwicklung wechseln.")
    if campaign.price_mode == "variable" and campaign.prices_finalized_at is None:
        raise ValidationError("Vor der Abwicklung müssen die Endpreise festgestellt sein.")
    if type(expected) is not int or expected != campaign.revision:
        raise ValidationError("Die Kampagne wurde inzwischen geändert. Bitte neu laden.")
    campaign.status = "fulfilling"
    campaign.revision += 1
    campaign.save(update_fields=["status", "revision", "updated_at"])
    _audit(actor, "campaign_fulfilling", {
        "campaign_title": campaign.title, "status": campaign.status,
    }, campaign=campaign)
    return campaign


@transaction.atomic
def complete_campaign(request, campaign_id, expected):
    actor = _lock_actor(request)
    key = _uuid(campaign_id)
    campaign = Campaign.objects.select_for_update().filter(pk=key).first() if key else None
    if campaign is None or not access.can_manage_campaign_for(request, actor, campaign):
        raise PermissionDenied
    if campaign.status != "fulfilling":
        raise ValidationError("Nur Kampagnen in Abwicklung können abgeschlossen werden.")
    if type(expected) is not int or expected != campaign.revision:
        raise ValidationError("Die Kampagne wurde inzwischen geändert. Bitte neu laden.")
    open_qs = Order.objects.filter(campaign=campaign, status__in=("reserved", "confirmed"))
    open_orders = open_qs.count()
    if open_orders:
        member_scopes = selectors.member_scope_projection(request)
        if any(value is None for value in member_scopes.values()):
            message = (
                f"Noch {open_orders} offene Bestellungen. Bitte zuerst bestätigen/stornieren oder abholen."
            )
        else:
            visible = selectors.visible_members_from_scopes(member_scopes)
            scoped_open = open_qs.filter(member__in=visible).count()
            if scoped_open:
                message = (
                    f"Noch {scoped_open} offene Bestellungen im sichtbaren Mitgliedsbereich. "
                    "Bitte zuerst bestätigen/stornieren oder abholen."
                )
            else:
                message = (
                    "Es sind noch offene Bestellungen vorhanden. Bitte zuerst mit passendem "
                    "Mitglieds-Scope bestätigen, stornieren oder abholen."
                )
        raise ValidationError(message)
    campaign.status = "completed"
    campaign.revision += 1
    campaign.save(update_fields=["status", "revision", "updated_at"])
    _audit(actor, "campaign_completed", {
        "campaign_title": campaign.title, "status": campaign.status,
    }, campaign=campaign)
    return campaign


@transaction.atomic
def cancel_campaign(request, campaign_id, expected, reason):
    actor = _lock_actor(request)
    reason = _require_reason(reason, max_length=300)
    key = _uuid(campaign_id)
    campaign = Campaign.objects.select_for_update().filter(pk=key).first() if key else None
    if campaign is None or not access.can_manage_campaign_for(request, actor, campaign):
        raise PermissionDenied
    mfa.require_recent(request, actor)
    if campaign.status not in {"draft", "open", "closed"}:
        raise ValidationError("Diese Kampagne kann nicht mehr storniert werden.")
    if campaign.prices_finalized_at is not None:
        raise ValidationError("Nach Preisfeststellung ist eine Kampagnenstornierung nicht zulässig.")
    if type(expected) is not int or expected != campaign.revision:
        raise ValidationError("Die Kampagne wurde inzwischen geändert. Bitte neu laden.")
    if Order.objects.filter(
        campaign=campaign, binding=True, status__in=("reserved", "confirmed", "fulfilled"),
    ).exists() or Order.objects.filter(
        campaign=campaign, status__in=("confirmed", "fulfilled"),
    ).exists():
        raise ValidationError("Kampagne mit verbindlichen Bestellungen kann nicht storniert werden; "
                              "bitte Bestellungen einzeln stornieren.")
    now = timezone.now()
    order_reason = f"Kampagne storniert: {reason}"[:300]
    legacy_meta = list(Order.objects.filter(
        campaign=campaign, status="reserved", binding=False,
    ).order_by("pk").values_list("pk", "member_id"))
    legacy_members = {
        member.pk: member for member in Member.objects.select_for_update().filter(
            pk__in={row[1] for row in legacy_meta},
        ).order_by("pk")
    } if legacy_meta else {}
    # Check every member scope before the first mutation, audit or notification.
    for _order_id, member_id in legacy_meta:
        member = legacy_members.get(member_id)
        if member is None:
            raise PermissionDenied
        _require_member_scope(request, member)
    legacy_reserved = list(Order.objects.select_for_update(of=("self",)).filter(
        pk__in=[row[0] for row in legacy_meta],
    ).select_related("member").order_by("pk"))
    for order in legacy_reserved:
        order.member = legacy_members[order.member_id]
        order.status = "cancelled"
        order.pickup_status = "not_ready"
        order.cancelled_by = actor
        order.cancelled_at = now
        order.cancellation_reason = order_reason
        order.revision += 1
        order.save()
        _bump_campaign_revision(campaign)
        audit = _audit(actor, "order_cancelled", {
            "order_number": order.order_number, "campaign_title": campaign.title,
            "previous_status": "reserved", "reason": order_reason,
            "source": "campaign_cancelled", **_member_details(order.member),
            "actor_is_member": _actor_member(actor, order.member),
        }, campaign=campaign, order=order)
        from notifications import inbox

        inbox.notify_member(
            order.member, "order_cancelled", target_id=str(order.pk),
            event_key=f"order-cancelled:{audit.pk}",
        )
    campaign.status = "cancelled"
    campaign.cancellation_reason = reason
    _bump_campaign_revision(campaign)
    campaign.save(update_fields=["status", "cancellation_reason", "revision", "updated_at"])
    _audit(actor, "campaign_cancelled", {
        "campaign_title": campaign.title, "status": campaign.status, "reason": reason,
    }, campaign=campaign)
    return campaign


# --- Orders -------------------------------------------------------------------


_BLANK_QUANTITIES = (None, "", "0", 0)


def _parse_order_quantity(raw):
    if raw in _BLANK_QUANTITIES:
        return None
    quantity = raw
    if isinstance(quantity, str):
        quantity = quantity.strip()
        if not quantity:
            return None
        try:
            quantity = int(quantity)
        except ValueError:
            raise ValidationError("Menge muss eine positive ganze Zahl sein.") from None
    if type(quantity) is not int or quantity < 1:
        raise ValidationError("Menge muss eine positive ganze Zahl sein.")
    return quantity


def _validated_line_quantity(product_row, raw):
    quantity = _parse_order_quantity(raw)
    if quantity is None:
        return None
    pricing.validate_quantity(quantity)
    if quantity < product_row.min_quantity:
        raise ValidationError(f"Mindestmenge für „{product_row.product.name}“: {product_row.min_quantity}.")
    if product_row.max_quantity is not None and quantity > product_row.max_quantity:
        raise ValidationError(f"Höchstmenge für „{product_row.product.name}“: {product_row.max_quantity}.")
    return quantity


def _normalize_items(campaign, quantities):
    if not isinstance(quantities, dict):
        raise ValidationError("Ungültige Mengenangaben.")
    rows = {
        str(row.pk): row for row in CampaignProduct.objects.filter(campaign=campaign).select_related(
            "product", "product__category", "product__unit", "product__supplier",
        ).prefetch_related("tiers")
    }
    selected = []
    for key, raw in quantities.items():
        product_row = rows.get(str(key))
        if product_row is None:
            raise ValidationError("Unbekanntes Produkt für diese Kampagne.")
        quantity = _validated_line_quantity(product_row, raw)
        if quantity is not None:
            selected.append((product_row, quantity))
    if not selected:
        raise ValidationError("Bitte mindestens eine Menge größer als 0 angeben.")
    selected.sort(key=lambda pair: (pair[0].position, str(pair[0].pk)))
    return selected

def _item_values(product_row, quantity, unit_price_cents=None):
    product = product_row.product
    line_total = pricing.validate_line(quantity, unit_price_cents) if unit_price_cents is not None else None
    return {
        "campaign_product": product_row,
        "product_name": product.name,
        "category_name": product.category.name,
        "supplier_name": product.supplier.name,
        "unit_name": product.unit.name,
        "unit_abbreviation": product.unit.abbreviation,
        "quantity": quantity,
        "unit_price_cents": unit_price_cents,
        "line_total_cents": line_total,
    }


def _item_details(item):
    quantity = getattr(item, "effective_quantity", item.quantity)
    unit_price = item.unit_price_cents
    if quantity != item.quantity and unit_price is not None:
        line_total = quantity * unit_price
    else:
        line_total = item.line_total_cents
    return {
        "product_name": item.product_name, "supplier_name": item.supplier_name,
        "unit_name": item.unit_name, "unit_abbreviation": item.unit_abbreviation,
        "quantity": quantity, "original_quantity": item.quantity,
        "correction_quantity": getattr(item, "correction_quantity", 0),
        "unit_price_cents": unit_price, "line_total_cents": line_total,
    }


def _items_details(order):
    items = apply_effective_quantities(list(order.items.all().order_by("pk")))
    return [_item_details(item) for item in items]


def _calculate_due(campaign, today):
    if campaign.payment_due_mode == Campaign.PaymentDueMode.FIXED_DATE:
        if campaign.payment_due_on is None:
            raise ValidationError("Keine Zahlungsfälligkeit konfiguriert.")
        return campaign.payment_due_on
    if campaign.payment_due_days is None:
        raise ValidationError("Keine Zahlungsfrist konfiguriert.")
    return today + timedelta(days=campaign.payment_due_days)


def _new_order_number(now):
    local = timezone.localtime(now)
    for _ in range(5):
        candidate = f"SB-{local:%y%m%d}-{uuid4().hex[:10].upper()}"
        if not Order.objects.filter(order_number=candidate).exists():
            return candidate
    return f"SB-{local:%y%m%d}-{uuid4().hex.upper()}"


def _order_description(campaign, order_number):
    return f"Sammelbestellung {campaign.title} ({order_number})"[:180]


def _fixed_prices(items):
    lines = []
    for product_row, quantity in items:
        if product_row.fixed_unit_price_cents is None:
            raise ValidationError(f"Für „{product_row.product.name}“ fehlt ein Fixpreis.")
        lines.append((quantity, product_row.fixed_unit_price_cents))
    return pricing.exact_total(lines)


def _canonical_submission_quantities(quantities):
    if not isinstance(quantities, dict):
        return None
    normalized = {}
    for key, value in quantities.items():
        if value in (None, "", 0, "0"):
            continue
        if isinstance(value, str):
            text = value.strip()
            if not text or text == "0":
                continue
            try:
                quantity = int(text)
            except ValueError:
                return None
        elif type(value) is int:
            quantity = value
        else:
            return None
        if quantity < 1:
            return None
        normalized[str(key)] = quantity
    return normalized


def _submission_digest(member, campaign, source, quantities):
    canonical = _canonical_submission_quantities(quantities)
    if canonical is None:
        return None
    payload = json.dumps({
        "member_id": str(member.pk), "campaign_id": str(campaign.pk),
        "source": source, "quantities": canonical,
    }, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).digest()


ORDER_PREVIEW_SALT = "orders.order-preview"
ORDER_PREVIEW_MAX_AGE = 30 * 60


def _order_preview_payload(campaign, member, source, items, low_total, high_total):
    return {
        "v": 1,
        "campaign_id": str(campaign.pk),
        "member_id": str(getattr(member, "pk", member)),
        "source": source,
        "quantities": {str(row.pk): quantity for row, quantity in items},
        "min_total_cents": low_total,
        "max_total_cents": high_total,
    }


def issue_order_preview_token(campaign, member, source, quantities):
    """Create a signed short-lived preview token bound to campaign/member/quantities/range."""
    if campaign.price_mode != Campaign.PriceMode.VARIABLE:
        return ""
    items = _normalize_items(campaign, quantities)
    low_total, high_total = pricing.expected_total_range(items)
    payload = _order_preview_payload(campaign, member, source, items, low_total, high_total)
    return signing.dumps(payload, salt=ORDER_PREVIEW_SALT, compress=True)


def _verify_order_preview_token(token, campaign, member, source, items, low_total, high_total):
    if not isinstance(token, str) or not token.strip():
        raise ValidationError(
            "Bitte zuerst die Preisspanne über die Vorschau berechnen und den Abschluss bestätigen.",
        )
    try:
        payload = signing.loads(
            token, salt=ORDER_PREVIEW_SALT, max_age=ORDER_PREVIEW_MAX_AGE,
        )
    except signing.BadSignature:
        raise ValidationError(
            "Die Vorschau ist abgelaufen oder ungültig. Bitte die Preisspanne neu berechnen.",
        ) from None
    expected = _order_preview_payload(campaign, member, source, items, low_total, high_total)
    if not isinstance(payload, dict) or payload != expected:
        raise ValidationError(
            "Die Vorschau passt nicht zu den aktuellen Angaben. Bitte die Preisspanne neu berechnen.",
        )


@dataclass(frozen=True)
class _OrderDraft:
    request: object
    actor: object
    member: Member
    campaign: Campaign
    quantities: dict
    source: str
    submission_id: object = None
    reason: str = ""
    preview_token: str = ""


def _submission_key(submission_id):
    if submission_id is None or isinstance(submission_id, UUID):
        return submission_id
    key = _uuid(submission_id)
    if key is None:
        raise ValidationError("Ungültige Vorgangskennung.")
    return key


def _replayed_order(submission_key, draft):
    if submission_key is None:
        return None
    existing = Order.objects.filter(submission_id=submission_key).select_related("member", "campaign").first()
    if existing is None:
        return None
    if (existing.member_id != draft.member.pk or existing.campaign_id != draft.campaign.pk
            or existing.source != draft.source):
        raise ValidationError("Vorgangskennung ist bereits anderweitig verwendet.")
    digest = _submission_digest(draft.member, draft.campaign, draft.source, draft.quantities)
    if existing.submission_digest and digest and digest == existing.submission_digest:
        return existing
    raise ValidationError("Vorgang wurde bereits mit anderen Angaben verwendet.")


def _prepare_order_member(draft):
    member = Member.objects.select_for_update().get(pk=draft.member.pk)
    today = timezone.localdate()
    if draft.source == "offline":
        if not access.can_manage_campaign_for(draft.request, draft.actor, draft.campaign):
            raise PermissionDenied
        _require_member_scope(draft.request, member)
    elif not active_member(member, today) or draft.campaign.visibility != "members":
        raise PermissionDenied
    if not member_orders_eligible(member, today):
        raise ValidationError(eligibility_reason(member, today))
    if not selectors.campaign_is_orderable(draft.campaign):
        if draft.campaign.status != "open":
            raise ValidationError("Die Kampagne ist nicht mehr bestellbar.")
        raise ValidationError("Die Bestellfrist ist nicht geöffnet oder bereits abgelaufen.")
    return member


def _persist_order(draft, member, items, submission_key):
    now = timezone.now()
    order_number = _new_order_number(now)
    today = timezone.localdate()
    fixed = draft.campaign.price_mode == Campaign.PriceMode.FIXED
    if fixed:
        total_cents = _fixed_prices(items)
    else:
        low_total, high_total = pricing.expected_total_range(items)
        _verify_order_preview_token(
            draft.preview_token, draft.campaign, member, draft.source, items, low_total, high_total,
        )
        total_cents = None
    due_on = _calculate_due(draft.campaign, today) if fixed else None
    receivable = None
    if fixed:
        receivable = ledger.issue_receivable(
            member=member, source="orders:order", reference=order_number,
            amount_cents=total_cents, description=_order_description(draft.campaign, order_number),
            due_on=due_on, actor=draft.actor,
        )
    digest = _submission_digest(
        member, draft.campaign, draft.source, {str(row.pk): quantity for row, quantity in items},
    )
    order = Order.objects.create(
        order_number=order_number, member=member, campaign=draft.campaign,
        status="reserved", pickup_status="not_ready", source=draft.source, binding=True,
        submission_id=submission_key, submission_digest=digest, created_by=draft.actor, revision=0,
    )
    for product_row, quantity in items:
        unit_price = product_row.fixed_unit_price_cents if fixed else None
        OrderItem.objects.create(order=order, **_item_values(product_row, quantity, unit_price))
    if fixed:
        order.status = "confirmed"
        order.total_cents = total_cents
        order.due_on = due_on
        order.payment_receivable = receivable
        order.confirmed_by = draft.actor
        order.confirmed_at = now
        order.save()
    _bump_campaign_revision(draft.campaign)
    details = {
        "order_number": order.order_number, "campaign_title": draft.campaign.title,
        "campaign_id": str(draft.campaign.pk), "source": draft.source, "status": order.status,
        "reason": _clean_text(draft.reason, 300, "Grund ist zu lang."),
        "items": _items_details(order), "total_cents": order.total_cents,
        "due_on": _iso(order.due_on), "price_mode": draft.campaign.price_mode,
        "receivable_reference": order_number if fixed else None,
        **_member_details(member), "actor_is_member": _actor_member(draft.actor, member),
    }
    audit = _audit(draft.actor, "order_created", details, campaign=draft.campaign, order=order)
    if fixed:
        from notifications import inbox

        inbox.notify_member(
            member, "order_confirmed", target_id=str(order.pk),
            event_key=f"order-confirmed:{audit.pk}",
        )
    return order


def _create_order(draft, *, single_active=False):
    submission_key = _submission_key(draft.submission_id)
    existing = _replayed_order(submission_key, draft)
    if existing is not None:
        return existing
    member = _prepare_order_member(draft)
    if single_active and Order.objects.filter(
        campaign=draft.campaign, member=member,
    ).exclude(status="cancelled").exists():
        raise ValidationError(
            "Für diese Kampagne besteht bereits eine Bestellung. Bitte ändere die bestehende Bestellung.",
        )
    items = _normalize_items(draft.campaign, draft.quantities)
    return _persist_order(draft, member, items, submission_key)


def _replay_existing(draft, submission_id):
    if submission_id in (None, ""):
        return None
    submission_key = _submission_key(submission_id)
    if submission_key is None:
        return None
    return _replayed_order(submission_key, draft)


@transaction.atomic
def replay_own_order(request, campaign_id, quantities, submission_id):
    actor = _lock_actor(request)
    member = Member.objects.filter(user_id=actor.pk).first()
    key = _uuid(campaign_id)
    campaign = Campaign.objects.select_for_update().filter(pk=key).first() if key else None
    if member is None or campaign is None:
        return None
    return _replay_existing(
        _OrderDraft(request, actor, member, campaign, quantities, "member", submission_id), submission_id,
    )


@transaction.atomic
def replay_offline_order(request, campaign_id, member_id, quantities, submission_id):
    actor = _lock_actor(request)
    campaign_key = _uuid(campaign_id)
    campaign = Campaign.objects.select_for_update().filter(pk=campaign_key).first() if campaign_key else None
    if campaign is None:
        return None
    _require_campaign_scope(request, actor, campaign)
    member_key = _uuid(member_id)
    member = Member.objects.filter(pk=member_key).first() if member_key else None
    if member is None:
        return None
    _require_member_scope(request, member)
    return _replay_existing(
        _OrderDraft(request, actor, member, campaign, quantities, "offline", submission_id), submission_id,
    )


@transaction.atomic
def create_own_order(request, campaign_id, quantities, submission_id=None, preview_token=""):  # nosec B107 - signed preview, not a password
    actor = _lock_actor(request)
    member = Member.objects.filter(user_id=actor.pk).first()
    key = _uuid(campaign_id)
    campaign = Campaign.objects.select_for_update().filter(pk=key).first() if key else None
    if member is None or campaign is None:
        raise PermissionDenied
    return _create_order(_OrderDraft(
        request, actor, member, campaign, quantities, "member", submission_id,
        preview_token=preview_token,
    ), single_active=True)


def _offline_order_options(args, options):
    allowed = ("submission_id", "reason", "preview_token")
    count = 2
    if len(args) > count or not set(options) <= set(allowed):
        raise TypeError("Ungültige Optionen für die Offline-Erfassung.")
    if (len(args) >= 1 and "submission_id" in options) or (len(args) >= count and "reason" in options):
        raise TypeError("Option doppelt angegeben.")
    submission_id = args[0] if args else options.get("submission_id")
    reason = args[1] if len(args) >= count else options.get("reason", "")
    preview_token = options.get("preview_token", "")
    return submission_id, reason, preview_token


@transaction.atomic
def create_offline_order(request, campaign_id, member_id, quantities, *args, **options):
    submission_id, reason, preview_token = _offline_order_options(args, options)
    actor = _lock_actor(request)
    campaign_key = _uuid(campaign_id)
    campaign = Campaign.objects.select_for_update().filter(pk=campaign_key).first() if campaign_key else None
    if campaign is None:
        raise PermissionDenied
    _require_campaign_scope(request, actor, campaign)
    member_key = _uuid(member_id)
    member = Member.objects.filter(pk=member_key).first() if member_key else None
    if member is None:
        raise PermissionDenied
    _require_member_scope(request, member)
    return _create_order(_OrderDraft(
        request, actor, member, campaign, quantities, "offline", submission_id, reason,
        preview_token=preview_token,
    ))


def _load_order_locked(request, actor, order_id, *, admin, lock_campaign=True):
    key = _uuid(order_id)
    if key is None:
        raise PermissionDenied
    preview = Order.objects.filter(pk=key).values("campaign_id", "member_id").first()
    if preview is None:
        raise PermissionDenied
    campaign = Campaign.objects.select_for_update().get(pk=preview["campaign_id"]) if lock_campaign else Campaign.objects.get(pk=preview["campaign_id"])
    if admin:
        _require_campaign_scope(request, actor, campaign)
    member = Member.objects.select_for_update().get(pk=preview["member_id"])
    order = Order.objects.select_for_update(of=("self",)).select_related(
        "campaign", "member", "payment_receivable",
    ).get(pk=key)
    return order, campaign, member


ORDER_AMENDMENT_SALT = "orders.amendment.preview.v1"
ORDER_AMENDMENT_MAX_AGE = 1800


def _amendment_preview_identity(actor, order, campaign, quantities):
    if order.status == "confirmed":
        allow_positions = campaign.price_mode == Campaign.PriceMode.FIXED
        rows, new_total = _confirmed_target_rows(
            order, quantities, allow_new=allow_positions, allow_remove=True,
        )
        quantities_payload = sorted(
            [
                [str(row["campaign_product_id"]), row["after_quantity"]]
                for row in rows
            ],
            key=lambda value: value[0],
        )
        return {
            "v": 2,
            "actor_id": str(actor.pk),
            "order_id": str(order.pk),
            "order_revision": order.revision,
            "confirmed": True,
            "price_mode": campaign.price_mode,
            "finalized": campaign.prices_finalized_at is not None,
            "quantities": quantities_payload,
            "total_cents": new_total,
            "min_total_cents": new_total,
            "max_total_cents": new_total,
        }, rows
    items = _normalize_items(campaign, quantities)
    quantities_payload = sorted(
        [[str(row.pk), quantity] for row, quantity in items],
        key=lambda value: value[0],
    )
    if campaign.price_mode == Campaign.PriceMode.VARIABLE:
        low_total, high_total = pricing.expected_total_range(items)
        total_cents = None
    else:
        total_cents = _fixed_prices(items)
        low_total = high_total = total_cents
    return {
        "v": 1,
        "actor_id": str(actor.pk),
        "order_id": str(order.pk),
        "order_revision": order.revision,
        "confirmed": False,
        "price_mode": campaign.price_mode,
        "finalized": campaign.prices_finalized_at is not None,
        "quantities": quantities_payload,
        "total_cents": total_cents,
        "min_total_cents": low_total,
        "max_total_cents": high_total,
    }, items


def _verify_amendment_preview(token, identity):
    if not isinstance(token, str) or not token.strip():
        raise ValidationError(
            "Bitte zuerst die Vorschau der geänderten Mengen und Preise berechnen und bestätigen.",
        )
    try:
        submitted = signing.loads(
            token, salt=ORDER_AMENDMENT_SALT, max_age=ORDER_AMENDMENT_MAX_AGE,
        )
    except signing.BadSignature:
        raise ValidationError(
            "Die Vorschau ist abgelaufen oder ungültig. Bitte neu berechnen.",
        ) from None
    if submitted != identity:
        raise ValidationError(
            "Die Vorschau passt nicht zu den aktuellen Angaben oder dem Bestellstand. Bitte neu berechnen.",
        )


@transaction.atomic
def order_amendment_preview(request, order_id, expected, quantities, *, admin=False):
    actor = _lock_actor(request)
    if admin:
        order, campaign, member = _load_order_locked(request, actor, order_id, admin=True)
        _require_member_scope(request, member)
    else:
        member_current = Member.objects.filter(user_id=actor.pk).first()
        if member_current is None or not active_member(member_current, timezone.localdate()):
            raise PermissionDenied
        order, campaign, member = _load_order_locked(request, actor, order_id, admin=False)
        if order.member_id != member_current.pk:
            raise PermissionDenied
        if member_rights_suspended(member):
            raise ValidationError("Mitgliedsrechte ruhen derzeit.")
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    identity, _data = _amendment_preview_identity(actor, order, campaign, quantities)
    token = signing.dumps(identity, salt=ORDER_AMENDMENT_SALT, compress=True)
    return {"preview_token": token, "identity": identity}


@transaction.atomic
def update_own_order(request, order_id, expected, quantities, reason="", preview_token=""):  # nosec B107 - signed preview, not a password
    actor = _lock_actor(request)
    member_current = Member.objects.filter(user_id=actor.pk).first()
    if member_current is None or not active_member(member_current, timezone.localdate()):
        raise PermissionDenied
    order, campaign, member = _load_order_locked(request, actor, order_id, admin=False)
    if order.member_id != member_current.pk:
        raise PermissionDenied
    if member_rights_suspended(member):
        raise ValidationError("Mitgliedsrechte ruhen derzeit.")
    if order.status == "confirmed":
        return _update_confirmed_fixed_order(
            actor, order, campaign, member, expected, quantities, reason, preview_token,
        )
    if order.status != "reserved":
        raise ValidationError("Nur offene verbindliche Bestellungen können geändert werden.")
    if not member_orders_eligible(member, timezone.localdate()) or not selectors.campaign_is_orderable(campaign):
        raise ValidationError("Die Bestellung kann derzeit nicht geändert werden.")
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    identity, _items = _amendment_preview_identity(actor, order, campaign, quantities)
    _verify_amendment_preview(preview_token, identity)
    return _replace_reserved_items(
        actor, order, campaign, quantities,
        reason=_require_reason(reason, required=False, default="Durch Mitglied geändert"),
    )


def _parse_confirmed_quantity(raw, *, allow_zero=False, blank_is_zero=False):
    if raw in (None, ""):
        return 0 if blank_is_zero and allow_zero else None
    value = raw
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            value = int(text)
        except ValueError:
            raise ValidationError("Menge muss eine ganze Zahl sein.") from None
    if type(value) is not int:
        raise ValidationError("Menge muss eine ganze Zahl sein.")
    if value < 0 or value > MAX_QUANTITY:
        raise ValidationError("Menge liegt außerhalb des zulässigen Bereichs.")
    if value == 0 and not allow_zero:
        raise ValidationError("Menge muss eine positive ganze Zahl sein.")
    return value


def _confirmed_target_rows(order, quantities, *, allow_new=False, allow_remove=False):
    if not isinstance(quantities, dict):
        raise ValidationError("Ungültige Mengenangaben.")
    items = apply_effective_quantities(list(
        order.items.select_related(
            "campaign_product", "campaign_product__product",
            "campaign_product__product__unit",
        ).order_by("pk"),
    ))
    if not items:
        raise ValidationError("Bestellung enthält keine Positionen.")
    by_key = {str(item.campaign_product_id): item for item in items}
    normalized = {}
    for raw_key, raw_value in quantities.items():
        key = str(raw_key)
        normalized[key] = raw_value
    new_product_rows = {}
    new_keys = [key for key in normalized if key not in by_key]
    if new_keys:
        if not allow_new:
            for key in new_keys:
                if _parse_confirmed_quantity(normalized[key], allow_zero=True) not in (None, 0):
                    raise ValidationError(
                        "Nach Bestätigung können nur bestehende Positionen in der Menge korrigiert werden; "
                        "neue Produkte sind nicht zulässig.",
                    )
        else:
            product_rows = {
                str(row.pk): row for row in CampaignProduct.objects.filter(
                    campaign=order.campaign,
                ).select_related(
                    "product", "product__category", "product__supplier", "product__unit",
                )
            }
            for key in new_keys:
                quantity = _parse_confirmed_quantity(normalized[key])
                if quantity is None or quantity == 0:
                    continue
                product_row = product_rows.get(key)
                if product_row is None:
                    raise ValidationError("Unbekanntes Produkt für diese Bestellung.")
                new_product_rows[key] = product_row
    rows = []
    lines = []
    for item in items:
        key = str(item.campaign_product_id)
        before = item.effective_quantity
        quantity = before
        if key in normalized:
            parsed = _parse_confirmed_quantity(
                normalized[key], allow_zero=allow_remove, blank_is_zero=allow_remove,
            )
            if parsed is not None:
                quantity = parsed
        product_row = item.campaign_product
        price = item.unit_price_cents
        if type(price) is not int or not 1 <= price <= MAX_CENTS:
            raise ValidationError(f"Einzelpreis für „{item.product_name}“ fehlt.")
        if quantity == 0:
            line_total = 0
        else:
            pricing.validate_quantity(quantity)
            if quantity < product_row.min_quantity:
                raise ValidationError(f"Mindestmenge für „{item.product_name}“: {product_row.min_quantity}.")
            if product_row.max_quantity is not None and quantity > product_row.max_quantity:
                raise ValidationError(f"Höchstmenge für „{item.product_name}“: {product_row.max_quantity}.")
            line_total = pricing.validate_line(quantity, price)
            lines.append((quantity, price))
        delta = quantity - before
        rows.append({
            "item": item, "campaign_product_id": product_row.pk,
            "product_row": product_row,
            "before_quantity": before, "after_quantity": quantity,
            "quantity_delta": delta,
            "unit_price_cents": price, "line_total_cents": line_total,
            "amount_delta_cents": delta * price,
        })
    for key in sorted(
        new_product_rows,
        key=lambda value: (
            new_product_rows[value].position, str(new_product_rows[value].pk),
        ),
    ):
        product_row = new_product_rows[key]
        quantity = _parse_confirmed_quantity(normalized[key])
        if quantity is None or quantity == 0:
            continue
        if quantity < product_row.min_quantity:
            raise ValidationError(
                f"Mindestmenge für „{product_row.product.name}“: {product_row.min_quantity}.",
            )
        if product_row.max_quantity is not None and quantity > product_row.max_quantity:
            raise ValidationError(
                f"Höchstmenge für „{product_row.product.name}“: {product_row.max_quantity}.",
            )
        price = product_row.fixed_unit_price_cents
        if type(price) is not int or not 1 <= price <= MAX_CENTS:
            raise ValidationError(f"Einzelpreis für „{product_row.product.name}“ fehlt.")
        line_total = pricing.validate_line(quantity, price)
        lines.append((quantity, price))
        rows.append({
            "item": None, "campaign_product_id": product_row.pk,
            "product_row": product_row,
            "before_quantity": 0, "after_quantity": quantity,
            "quantity_delta": quantity,
            "unit_price_cents": price, "line_total_cents": line_total,
            "amount_delta_cents": quantity * price,
        })
    new_total = pricing.exact_total(lines)
    return rows, new_total


def confirmed_order_preview(order, quantities):
    from types import SimpleNamespace

    allow_new = order.campaign.price_mode == Campaign.PriceMode.FIXED
    try:
        rows, total_cents = _confirmed_target_rows(
            order, quantities, allow_new=allow_new, allow_remove=True,
        )
    except ValidationError as error:
        return {
            "rows": [], "errors": list(error.messages), "has_errors": True,
            "all_priced": False, "total_cents": None, "total_min_cents": None,
            "total_max_cents": None, "total_label": "Bitte Eingaben prüfen",
            "variable_pending": False,
        }
    preview_rows = []
    for row in rows:
        if row["after_quantity"] <= 0:
            continue
        item = row["item"]
        if item is None:
            product_row = row["product_row"]
            product = SimpleNamespace(
                name=product_row.product.name,
                category=SimpleNamespace(name=product_row.product.category.name),
                supplier=SimpleNamespace(name=product_row.product.supplier.name),
                unit=SimpleNamespace(
                    name=product_row.product.unit.name,
                    abbreviation=product_row.product.unit.abbreviation,
                ),
            )
            campaign_product = product_row
        else:
            product = SimpleNamespace(
                name=item.product_name,
                category=SimpleNamespace(name=item.category_name),
                supplier=SimpleNamespace(name=item.supplier_name),
                unit=SimpleNamespace(
                    name=item.unit_name, abbreviation=item.unit_abbreviation,
                ),
            )
            campaign_product = item.campaign_product
        preview_rows.append({
            "campaign_product": campaign_product,
            "product": product,
            "quantity": row["after_quantity"],
            "unit_price_cents": row["unit_price_cents"],
            "unit_price_min_cents": row["unit_price_cents"],
            "unit_price_max_cents": row["unit_price_cents"],
            "unit_price_label": pricing.money(row["unit_price_cents"]),
            "line_total_cents": row["line_total_cents"],
            "line_total_min_cents": row["line_total_cents"],
            "line_total_max_cents": row["line_total_cents"],
            "line_total_label": pricing.money(row["line_total_cents"]),
            "error": "",
        })
    label = pricing.money(total_cents)
    return {
        "rows": preview_rows, "errors": [], "has_errors": False,
        "all_priced": True, "total_cents": total_cents,
        "total_min_cents": total_cents, "total_max_cents": total_cents,
        "total_label": label, "variable_pending": False,
    }


def _new_confirmed_order_item(order, product_row, price):
    product = product_row.product
    return OrderItem.objects.create(
        order=order, campaign_product=product_row,
        product_name=product.name, category_name=product.category.name,
        supplier_name=product.supplier.name, unit_name=product.unit.name,
        unit_abbreviation=product.unit.abbreviation,
        quantity=0, unit_price_cents=price, line_total_cents=0,
    )


def _apply_confirmed_correction(
    actor, order, campaign, member, expected, quantities, reason, *,
    source, require_reason, member_orderable, error_prefix, preview_token="",
):
    if order.shortfall_credits.exists():
        raise ValidationError(
            f"{error_prefix}: Für die Bestellung wurde bereits eine Fehlmengen-Gutschrift erfasst.",
        )
    if member_orderable and (
        not member_orders_eligible(member, timezone.localdate())
        or not selectors.campaign_is_orderable(campaign)
    ):
        raise ValidationError("Die Bestellung kann derzeit nicht geändert werden.")
    from fulfillment.models import OrderPickup

    if order.pickup_status != "not_ready" or OrderPickup.objects.filter(order=order).exists():
        raise ValidationError("Bestellung kann nach begonnener Abholung nicht mehr geändert werden.")
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    if order.payment_receivable_id is None or order.total_cents is None:
        raise ValidationError("Bestellung hat keine verknüpfte Forderung.")
    if balances.assigned(order.payment_receivable) != 0:
        raise ValidationError(
            f"{error_prefix}: Die Forderung ist bereits zugeordnet. Bitte Finanzzuordnungen prüfen; "
            "es erfolgt keine automatische Erstattung.",
        )
    reason = _require_reason(
        reason, required=require_reason,
        default="" if require_reason else "Durch Mitglied geändert",
    )
    allow_positions = campaign.price_mode == Campaign.PriceMode.FIXED
    rows, new_total = _confirmed_target_rows(
        order, quantities, allow_new=allow_positions, allow_remove=True,
    )
    changed = [
        row for row in rows if row["quantity_delta"] != 0 or row["item"] is None
    ]
    if not changed:
        return order
    identity, _target_rows = _amendment_preview_identity(actor, order, campaign, quantities)
    _verify_amendment_preview(preview_token, identity)
    old_total = order.total_cents
    delta = new_total - old_total
    adjustment = None
    if delta:
        try:
            adjustment = ledger.adjust_receivable(
                receivable=order.payment_receivable, source="orders:amend",
                reference=f"{order.order_number}:{order.revision + 1}", delta_cents=delta,
                reason=f"Änderung Bestellung {order.order_number}: {reason}"[:300],
                actor=actor,
            )
        except ValidationError as error:
            raise ValidationError(
                f"{error_prefix}: Die Forderung ist bereits (teilweise) zugeordnet oder "
                "anderweitig verwendet. Bitte Finanzzuordnungen prüfen; es erfolgt keine automatische "
                "Erstattung. " + " ".join(error.messages),
            ) from error
    before = _items_details(order)
    amendment = OrderAmendment.objects.create(
        order=order, actor=actor, source=source, reason=reason,
        total_before_cents=old_total, total_after_cents=new_total, delta_cents=delta,
        adjustment=adjustment,
    )
    correction_details = []
    with allow_confirmed_amendment(order.pk), allow_pending_amendment(amendment.pk):
        for row in changed:
            item = row["item"]
            if item is None:
                item = _new_confirmed_order_item(order, row["product_row"], row["unit_price_cents"])
                row["item"] = item
                row["before_quantity"] = 0
            OrderItemCorrection.objects.create(
                amendment=amendment, order_item=item,
                quantity_delta=row["quantity_delta"], before_quantity=row["before_quantity"],
                after_quantity=row["after_quantity"], unit_price_cents=row["unit_price_cents"],
                amount_delta_cents=row["amount_delta_cents"],
            )
            correction_details.append({
                "order_item_id": str(item.pk), "product_name": item.product_name,
                "quantity_delta": row["quantity_delta"],
                "before_quantity": row["before_quantity"],
                "after_quantity": row["after_quantity"],
                "unit_price_cents": row["unit_price_cents"],
                "amount_delta_cents": row["amount_delta_cents"],
            })
        amendment.ensure_consistent()
        order.total_cents = new_total
        order.revision += 1
        order.save(update_fields=["total_cents", "revision", "updated_at"])
    _bump_campaign_revision(campaign)
    _audit(actor, "order_amended", {
        "order_number": order.order_number, "campaign_title": campaign.title,
        "before": before, "after": _items_details(order), "reason": reason,
        "total_before": old_total, "total_after": new_total,
        "adjustment_id": str(adjustment.pk) if adjustment else None,
        "adjustment_cents": delta if adjustment else 0,
        "receivable_reference": order.order_number if adjustment else None,
        "amendment_id": str(amendment.pk), "corrections": correction_details,
        "source": source, "price_mode": campaign.price_mode,
        **_member_details(member), "actor_is_member": _actor_member(actor, member),
    }, campaign=campaign, order=order)
    return order


def _update_confirmed_fixed_order(
    actor, order, campaign, member, expected, quantities, reason, preview_token="",  # nosec B107 - signed preview, not a password
):
    if campaign.price_mode != "fixed":
        raise ValidationError(
            "Nach der Preisfeststellung können Bestellungen nicht mehr geändert werden.",
        )
    return _apply_confirmed_correction(
        actor, order, campaign, member, expected, quantities, reason,
        source="member", require_reason=False, member_orderable=True,
        error_prefix="Änderung nicht möglich", preview_token=preview_token,
    )


@transaction.atomic
def update_offline_order(request, order_id, expected, quantities, reason, preview_token=""):  # nosec B107 - signed preview, not a password
    actor = _lock_actor(request)
    order, campaign, member = _load_order_locked(request, actor, order_id, admin=True)
    _require_member_scope(request, member)
    if (
        order.status == "confirmed"
        and campaign.status in {"open", "closed", "fulfilling"}
        and (campaign.price_mode == Campaign.PriceMode.FIXED or campaign.prices_finalized_at is not None)
    ):
        mfa.require_recent(request, actor)
        return _update_confirmed_variable_order(
            actor, order, campaign, member, expected, quantities, reason, preview_token,
        )
    if campaign.prices_finalized_at is not None or campaign.status not in {"open", "closed"}:
        raise ValidationError("Nach Preisfeststellung oder in diesem Kampagnenstatus ist keine Korrektur möglich.")
    if order.status != "reserved":
        raise ValidationError("Nur offene verbindliche Bestellungen vor Preisfeststellung können korrigiert werden.")
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    reason = _require_reason(reason)
    identity, _items = _amendment_preview_identity(actor, order, campaign, quantities)
    _verify_amendment_preview(preview_token, identity)
    return _replace_reserved_items(
        actor, order, campaign, quantities, reason=reason,
    )


def _update_confirmed_variable_order(
    actor, order, campaign, member, expected, quantities, reason, preview_token="",  # nosec B107 - signed preview, not a password
):
    return _apply_confirmed_correction(
        actor, order, campaign, member, expected, quantities, reason,
        source="verwaltung", require_reason=True, member_orderable=False,
        error_prefix="Korrektur nicht möglich", preview_token=preview_token,
    )


def _replace_reserved_items(actor, order, campaign, quantities, *, reason):
    items = _normalize_items(campaign, quantities)
    if campaign.price_mode == Campaign.PriceMode.FIXED:
        _fixed_prices(items)
    else:
        pricing.expected_total_range(items)
    before = _items_details(order)
    order.items.all().delete()
    for product_row, quantity in items:
        OrderItem.objects.create(order=order, **_item_values(product_row, quantity, None))
    order.revision += 1
    order.save(update_fields=["revision", "updated_at"])
    _bump_campaign_revision(campaign)
    _audit(actor, "order_updated", {
        "order_number": order.order_number, "campaign_title": campaign.title,
        "before": before, "after": _items_details(order), "reason": reason,
        **_member_details(order.member), "actor_is_member": _actor_member(actor, order.member),
    }, campaign=campaign, order=order)
    return order


def _confirm_reserved_order(order, actor, *, now, reason, source, campaign=None):
    campaign = campaign or order.campaign
    today = timezone.localdate(now)
    items = list(order.items.select_related("campaign_product").order_by("pk"))
    if not items:
        raise ValidationError("Bestellung enthält keine Positionen.")
    priced = []
    lines = []
    for item in items:
        price = item.campaign_product.final_unit_price_cents
        if price is None:
            raise ValidationError(f"Endpreis für „{item.product_name}“ fehlt.")
        line_total = pricing.validate_line(item.quantity, price)
        priced.append((item, price, line_total))
        lines.append((item.quantity, price))
    total_cents = pricing.exact_total(lines)
    due_on = _calculate_due(campaign, today)
    for item, price, line_total in priced:
        item.unit_price_cents = price
        item.line_total_cents = line_total
        item.save(update_fields=["unit_price_cents", "line_total_cents"])
    receivable = ledger.issue_receivable(
        member=order.member, source="orders:order", reference=order.order_number,
        amount_cents=total_cents, description=_order_description(campaign, order.order_number),
        due_on=due_on, actor=actor,
    )
    order.status = "confirmed"
    order.pickup_status = "not_ready"
    order.total_cents = total_cents
    order.due_on = due_on
    order.payment_receivable = receivable
    order.confirmed_by = actor
    order.confirmed_at = now
    order.revision += 1
    order.save()
    _bump_campaign_revision(campaign)
    details = {
        "order_number": order.order_number, "campaign_title": campaign.title,
        "status": order.status, "source": source, "reason": reason,
        "items": _items_details(order), "total_cents": total_cents, "due_on": _iso(due_on),
        "receivable_reference": order.order_number,
        **_member_details(order.member), "actor_is_member": _actor_member(actor, order.member),
    }
    audit = _audit(actor, "order_confirmed", details, campaign=campaign, order=order)
    from notifications import inbox

    inbox.notify_member(
        order.member, "order_confirmed", target_id=str(order.pk),
        event_key=f"order-confirmed:{audit.pk}",
    )
    return order


def _confirm_locked(order, actor, expected, *, offline, reason=""):
    campaign = order.campaign
    member = order.member
    if order.status == "confirmed":
        raise ValidationError("Bestellung ist bereits bestätigt; eine erneute Bestätigung ist nicht möglich.")
    if order.status != "reserved":
        raise ValidationError("Bestellung kann nicht mehr bestätigt werden.")
    if campaign.price_mode != "variable" or campaign.prices_finalized_at is None:
        raise ValidationError("Endpreise sind noch nicht festgestellt.")
    if campaign.status not in {"closed", "fulfilling"}:
        raise ValidationError("Bestätigung ist in diesem Kampagnenstatus nicht möglich.")
    if order.binding:
        raise ValidationError(
            "Bestellungen werden nach der Preisfeststellung automatisch bestätigt; "
            "eine zusätzliche Bestätigung ist nicht möglich.",
        )
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    if not member_orders_eligible(member, timezone.localdate()):
        raise ValidationError(eligibility_reason(member, timezone.localdate()))
    default_reason = "Offline bestätigt" if offline else "Durch Mitglied bestätigt"
    return _confirm_reserved_order(
        order, actor, now=timezone.now(),
        reason=_require_reason(reason, required=False, default=default_reason),
        source="offline" if offline else "member",
        campaign=campaign,
    )

@transaction.atomic
def confirm_own_order(request, order_id, expected, reason=""):
    actor = _lock_actor(request)
    member_current = Member.objects.filter(user_id=actor.pk).first()
    if member_current is None or not active_member(member_current, timezone.localdate()):
        raise PermissionDenied
    order, campaign, member = _load_order_locked(request, actor, order_id, admin=False)
    if order.member_id != member_current.pk:
        raise PermissionDenied
    return _confirm_locked(order, actor, expected, offline=False, reason=reason)


@transaction.atomic
def confirm_offline_order(request, order_id, expected, reason=""):
    actor = _lock_actor(request)
    order, campaign, member = _load_order_locked(request, actor, order_id, admin=True)
    _require_member_scope(request, member)
    mfa.require_recent(request, actor)
    return _confirm_locked(order, actor, expected, offline=True, reason=reason)


def _member_cancel_preconditions(order, campaign):
    if order.status not in {"reserved", "confirmed"}:
        raise ValidationError("Nur eigene offene verbindliche Bestellungen können storniert werden.")
    if order.status == "confirmed" and campaign.price_mode != "fixed":
        raise ValidationError("Nach der Preisfeststellung können Bestellungen nicht mehr selbst storniert werden.")
    if order.shortfall_credits.exists():
        raise ValidationError(
            "Storno nicht möglich: Für die Bestellung wurde bereits eine Fehlmengen-Gutschrift erfasst.",
        )
    from fulfillment.models import OrderPickup

    if OrderPickup.objects.filter(order=order).exists() or (
        order.status == "confirmed" and order.pickup_status != "not_ready"
    ):
        raise ValidationError(
            "Storno gesperrt: Es liegt bereits eine dokumentierte Abholung vor. "
            "Bitte zuerst Abholkorrektur oder Abrechnung klären.",
        )
    if not selectors.campaign_is_orderable(campaign):
        raise ValidationError("Die Bestellung kann nur in der offenen Bestellphase storniert werden.")


def _member_cancel_receivable_adjustment(order, actor, reason):
    if order.payment_receivable_id is None:
        raise ValidationError("Bestellung hat keine verknüpfte Forderung.")
    ledger_reason = f"Storno Bestellung {order.order_number}: {reason}"[:300]
    try:
        return ledger.adjust_receivable(
            receivable=order.payment_receivable, source="orders:cancel",
            reference=order.order_number, delta_cents=-order.total_cents,
            reason=ledger_reason, actor=actor,
        )
    except ValidationError as error:
        raise ValidationError(
            "Storno nicht möglich: Die Forderung ist bereits zugeordnet oder anderweitig "
            "verwendet. Bitte Finanzzuordnungen prüfen; es erfolgt keine automatische Erstattung. "
            + " ".join(error.messages),
        ) from error


@transaction.atomic
def cancel_own_order(request, order_id, expected, reason=""):
    actor = _lock_actor(request)
    member_current = Member.objects.filter(user_id=actor.pk).first()
    if member_current is None or not active_member(member_current, timezone.localdate()):
        raise PermissionDenied
    order, campaign, member = _load_order_locked(request, actor, order_id, admin=False)
    if order.member_id != member_current.pk:
        raise PermissionDenied
    if member_rights_suspended(member) or not member_orders_eligible(member, timezone.localdate()):
        message = eligibility_reason(member, timezone.localdate())
        raise ValidationError(message or "Die Bestellung kann derzeit nicht storniert werden.")
    _member_cancel_preconditions(order, campaign)
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    reason = _require_reason(reason, required=False, default="Durch Mitglied storniert")
    previous = order.status
    adjustment = (
        _member_cancel_receivable_adjustment(order, actor, reason) if previous == "confirmed" else None
    )
    now = timezone.now()
    order.status = "cancelled"
    order.pickup_status = "not_ready"
    order.cancelled_by = actor
    order.cancelled_at = now
    order.cancellation_reason = reason
    order.revision += 1
    order.save()
    _bump_campaign_revision(campaign)
    if previous == "confirmed":
        _close_fulfillment_notices(order, actor, "order_cancelled")
    audit = _audit(actor, "order_cancelled", {
        "order_number": order.order_number, "campaign_title": campaign.title,
        "previous_status": previous, "reason": reason, "source": "member",
        "adjustment_id": str(adjustment.pk) if adjustment else None,
        "adjustment_cents": -order.total_cents if adjustment else None,
        "receivable_reference": order.order_number if adjustment else None,
        **_member_details(order.member), "actor_is_member": True,
    }, campaign=campaign, order=order)
    from notifications import inbox

    inbox.notify_member(
        order.member, "order_cancelled", target_id=str(order.pk),
        event_key=f"order-cancelled:{audit.pk}",
    )
    return order

@transaction.atomic
def cancel_offline_order(request, order_id, expected, reason):
    actor = _lock_actor(request)
    order, campaign, member = _load_order_locked(request, actor, order_id, admin=True)
    _require_member_scope(request, member)
    mfa.require_recent(request, actor)
    if order.status == "cancelled":
        raise ValidationError("Bestellung ist bereits storniert.")
    if order.status == "fulfilled":
        raise ValidationError("Bereits abgeholte Bestellungen können nicht storniert werden.")
    if order.status not in {"reserved", "confirmed"}:
        raise ValidationError("Bestellung kann nicht storniert werden.")
    if order.shortfall_credits.exists():
        raise ValidationError(
            "Storno nicht möglich: Für die Bestellung wurde bereits eine Fehlmengen-Gutschrift erfasst.",
        )
    from fulfillment.models import OrderPickup

    if OrderPickup.objects.filter(order=order).exists():
        raise ValidationError(
            "Storno gesperrt: Bestellung hat bereits dokumentierte (Teil-)Abholungen. "
            "Die Forderung bleibt erhalten; bitte zuerst Abholkorrektur oder Abrechnung klären.",
        )
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    reason = _require_reason(reason)
    previous = order.status
    adjustment = None
    if previous == "confirmed":
        if order.payment_receivable_id is None:
            raise ValidationError("Bestellung hat keine verknüpfte Forderung.")
        ledger_reason = f"Storno Bestellung {order.order_number}: {reason}"[:300]
        try:
            adjustment = ledger.adjust_receivable(
                receivable=order.payment_receivable, source="orders:cancel",
                reference=order.order_number, delta_cents=-order.total_cents,
                reason=ledger_reason, actor=actor,
            )
        except ValidationError as error:
            raise ValidationError(
                "Storno nicht möglich: Die Forderung ist bereits zugeordnet oder anderweitig "
                "verwendet. Bitte Finanzzuordnungen prüfen; es erfolgt keine automatische Erstattung. "
                + " ".join(error.messages),
            ) from error
    now = timezone.now()
    order.status = "cancelled"
    order.pickup_status = "not_ready"
    order.cancelled_by = actor
    order.cancelled_at = now
    order.cancellation_reason = reason
    order.revision += 1
    order.save()
    _bump_campaign_revision(campaign)
    if previous == "confirmed":
        _close_fulfillment_notices(order, actor, "order_cancelled")
    audit = _audit(actor, "order_cancelled", {
        "order_number": order.order_number, "campaign_title": campaign.title,
        "previous_status": previous, "reason": reason, "source": "verwaltung",
        "adjustment_id": str(adjustment.pk) if adjustment else None,
        "adjustment_cents": -order.total_cents if adjustment else None,
        "receivable_reference": order.order_number if adjustment else None,
        **_member_details(member), "actor_is_member": _actor_member(actor, member),
    }, campaign=campaign, order=order)
    from notifications import inbox

    inbox.notify_member(
        member, "order_cancelled", target_id=str(order.pk),
        event_key=f"order-cancelled:{audit.pk}",
    )
    return order


# B05: Short deliveries and non-pickup do not trigger automatic refunds, fees or
# ledger changes. Short deliveries are settled through the explicit documented
# shortfall credit service below; an unpicked order keeps its receivable unchanged.


def _shortfall_entries(order, quantities):
    if not isinstance(quantities, dict):
        raise ValidationError("Ungültige Mengenangaben.")
    items = {str(item.campaign_product_id): item for item in order.items.all()}
    entries = []
    for raw_key, raw_quantity in quantities.items():
        key = str(raw_key)
        item = items.get(key)
        if item is None:
            raise ValidationError("Unbekannte Position für diese Bestellung.")
        quantity = _parse_order_quantity(raw_quantity)
        if quantity is None:
            continue
        pricing.validate_quantity(quantity)
        entries.append((item, quantity))
    if not entries:
        raise ValidationError("Bitte mindestens eine Fehlmenge größer als 0 angeben.")
    entries.sort(key=lambda pair: str(pair[0].campaign_product_id))
    return entries


def _shortfall_payload(order, entries, reason, reference, confirmed):
    return {
        "order_id": str(order.pk),
        "reason": reason,
        "short_delivery_reference": reference,
        "final_short_delivery_confirmed": confirmed,
        "positions": [
            {"campaign_product_id": str(item.campaign_product_id), "quantity": quantity}
            for item, quantity in entries
        ],
    }


def _shortfall_existing_payload(credit):
    positions = credit.positions if isinstance(credit.positions, list) else []
    normalized = []
    for row in positions:
        if not isinstance(row, dict):
            continue
        normalized.append({
            "campaign_product_id": str(row.get("campaign_product_id", "")),
            "quantity": row.get("quantity"),
        })
    normalized.sort(key=lambda row: row["campaign_product_id"])
    return {
        "order_id": str(credit.order_id),
        "reason": credit.reason,
        "short_delivery_reference": credit.short_delivery_reference,
        "final_short_delivery_confirmed": credit.final_short_delivery_confirmed,
        "positions": normalized,
    }


SHORTFALL_RELEASE_SALT = "orders.shortfall.release.v1"
SHORTFALL_RELEASE_MAX_AGE = 1800
MAX_SHORTFALL_RELEASES = 500


def _shortfall_picked_quantities(order):
    from fulfillment.models import OrderPickupLegacy, OrderPickupLine

    totals = {
        row["order_item_id"]: row["total"] or 0
        for row in OrderPickupLine.objects.filter(pickup__order=order).values(
            "order_item_id",
        ).annotate(total=Sum("quantity_delta"))
    }
    if OrderPickupLegacy.objects.filter(order=order).exists():
        for item in order.items.all():
            totals[item.pk] = totals.get(item.pk, 0) + getattr(
                item, "effective_quantity", item.quantity,
            )
    return totals


def _shortfall_amounts(order, entries):
    items = apply_effective_quantities(list(
        order.items.select_related("campaign_product", "campaign_product__product").order_by("pk"),
    ))
    by_key = {str(item.campaign_product_id): item for item in items}
    picked = _shortfall_picked_quantities(order)
    credits = list(OrderShortfallCredit.objects.filter(order=order))
    credited = shortfall_credited_quantities(credits)
    positions = []
    lines = []
    for entry_item, quantity in entries:
        item = by_key.get(str(entry_item.campaign_product_id), entry_item)
        key = str(item.campaign_product_id)
        effective = getattr(item, "effective_quantity", item.quantity)
        picked_qty = picked.get(item.pk, 0)
        already_credited = credited.get(key, 0)
        remaining = effective - picked_qty - already_credited
        if quantity > remaining:
            if remaining <= 0 and picked_qty >= effective:
                raise ValidationError(
                    f"Die Position „{item.product_name}“ ist bereits vollständig abgeholt; "
                    "keine Fehlmengen-Gutschrift möglich.",
                )
            if remaining <= 0:
                raise ValidationError(
                    f"Die Position „{item.product_name}“ ist bereits vollständig gutgeschrieben.",
                )
            raise ValidationError(
                f"Fehlmenge für „{item.product_name}“ überschreitet die noch offene Menge "
                f"({remaining} = bestellt - abgeholt - gutgeschrieben).",
            )
        price = item.unit_price_cents
        if type(price) is not int or not 1 <= price <= MAX_CENTS:
            raise ValidationError(f"Einzelpreis für „{item.product_name}“ fehlt.")
        line_total = pricing.validate_line(quantity, price)
        lines.append((quantity, price))
        positions.append({
            "order_item_id": item.pk,
            "campaign_product_id": key,
            "product_name": item.product_name,
            "category_name": item.category_name,
            "supplier_name": item.supplier_name,
            "unit_name": item.unit_name,
            "unit_abbreviation": item.unit_abbreviation,
            "quantity": quantity,
            "unit_price_cents": price,
            "amount_cents": line_total,
        })
    return positions, pricing.exact_total(lines)


def _shortfall_release_plan(receivable, new_liability, *, lock=False):
    assigned = balances.assigned(receivable)
    needed = max(0, assigned - new_liability)
    if needed <= 0:
        return [], assigned
    query = (
        receivable.allocations.select_related("payment")
        .filter(payment__method__in=["bank", "cash"], payment__donation_cents=0)
        .exclude(payment__refunds__isnull=False)
        .order_by("-created_at", "-pk")
    )
    if lock:
        query = query.select_for_update(of=("self",))
    allocations = list(query[:MAX_SHORTFALL_RELEASES + 1])
    if len(allocations) > MAX_SHORTFALL_RELEASES:
        raise ValidationError(
            "Fehlmengen-Gutschrift nicht möglich: Zu viele Zuordnungen für die Freigabe. "
            "Bitte Finanzbestand fachlich prüfen.",
        )
    plan = []
    for allocation in allocations:
        if needed <= 0:
            break
        available = balances.releasable(allocation)
        if available <= 0:
            continue
        release_amount = min(needed, available)
        plan.append([allocation.pk, allocation.payment_id, release_amount, available])
        needed -= release_amount
    if needed > 0:
        raise ValidationError(
            "Fehlmengen-Gutschrift nicht möglich: Der Freibetrag wird durch nicht freigabefähige "
            "Zuordnungen (z. B. Provider-Zahlung, Spende oder Sonderbindung) blockiert. "
            "Bitte Finanzzuordnungen manuell prüfen.",
        )
    return plan, assigned


def _shortfall_release_identity(
    actor, order, submission, reason, reference, confirmed, positions,
    liability, assigned, new_liability, plan,
):
    return {
        "v": 2,
        "actor_id": str(actor.pk),
        "order_id": str(order.pk),
        "order_revision": order.revision,
        "submission_id": str(submission),
        "reason": reason,
        "short_delivery_reference": reference,
        "final_short_delivery_confirmed": confirmed,
        "positions": [
            [row["campaign_product_id"], row["quantity"]] for row in positions
        ],
        "liability_cents": liability,
        "assigned_cents": assigned,
        "new_liability_cents": new_liability,
        "release_plan": plan,
    }


def _shortfall_release_token(identity):
    return signing.dumps(identity, salt=SHORTFALL_RELEASE_SALT, compress=True)


def _verify_shortfall_release_token(token, identity):
    if not isinstance(token, str) or not token.strip():
        raise ValidationError(
            "Bitte zuerst die Gutschriftvorschau mit Freigabeplan berechnen und bestätigen.",
        )
    try:
        submitted = signing.loads(
            token, salt=SHORTFALL_RELEASE_SALT, max_age=SHORTFALL_RELEASE_MAX_AGE,
        )
    except signing.BadSignature:
        raise ValidationError(
            "Die Gutschriftvorschau ist abgelaufen oder ungültig. Bitte neu berechnen.",
        ) from None
    if submitted != identity:
        raise ValidationError(
            "Die Vorschau oder der Freigabeplan hat sich geändert. Bitte neu laden.",
        )


def _shortfall_prepare(
    request, actor, order, campaign, member, expected, quantities, submission_id, reason,
    short_delivery_reference, final_short_delivery_confirmed,
):
    submission = _submission_key(submission_id)
    if submission is None:
        raise ValidationError("Ungültige Vorgangskennung.")
    entries = _shortfall_entries(order, quantities)
    reason = _require_reason(reason)
    if final_short_delivery_confirmed is not True:
        raise ValidationError(
            "Bitte die endgültige Minderlieferung ausdrücklich bestätigen.",
        )
    reference = _clean_text(
        short_delivery_reference, 160, "Nachweisreferenz ist zu lang.",
    )
    if not reference:
        raise ValidationError(
            "Bitte eine Nachweisreferenz für die endgültige Minderlieferung angeben.",
        )
    payload = _shortfall_payload(
        order, entries, reason, reference, final_short_delivery_confirmed,
    )
    existing = OrderShortfallCredit.objects.filter(submission_id=submission).first()
    if existing is not None:
        if _shortfall_existing_payload(existing) == payload:
            return existing, None
        if existing.order_id != order.pk:
            raise ValidationError("Vorgangskennung ist bereits anderweitig verwendet.")
        raise ValidationError("Vorgang wurde bereits mit anderen Angaben verwendet.")
    if order.status not in {"confirmed", "fulfilled"}:
        raise ValidationError(
            "Fehlmengen-Gutschriften sind nur für bestätigte oder abgeholte Bestellungen möglich.",
        )
    if campaign.status != Campaign.Status.FULFILLING:
        raise ValidationError(
            "Fehlmengen-Gutschriften sind nur in der Abwicklung bestätigter Bestellungen möglich.",
        )
    if order.payment_receivable_id is None or type(order.total_cents) is not int:
        raise ValidationError("Bestellung hat keine verknüpfte Forderung.")
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    positions, total_cents = _shortfall_amounts(order, entries)
    receivable = order.payment_receivable
    liability = balances.liability(receivable)
    new_liability = liability - total_cents
    if new_liability < 0:
        raise ValidationError("Fehlmengen-Gutschrift überschreitet die bestehende Forderung.")
    plan, assigned = _shortfall_release_plan(receivable, new_liability, lock=True)
    identity = _shortfall_release_identity(
        actor, order, submission, reason, reference, final_short_delivery_confirmed,
        positions, liability, assigned, new_liability, plan,
    )
    prepared = {
        "existing": None,
        "submission": submission,
        "reason": reason,
        "short_delivery_reference": reference,
        "final_short_delivery_confirmed": final_short_delivery_confirmed,
        "entries": entries,
        "positions": positions,
        "total_cents": total_cents,
        "receivable": receivable,
        "liability_cents": liability,
        "assigned_cents": assigned,
        "new_liability_cents": new_liability,
        "release_plan": plan,
        "identity": identity,
    }
    return None, prepared


@transaction.atomic
def shortfall_credit_preview(
    request, order_id, expected, quantities, submission_id, reason,
    short_delivery_reference="", final_short_delivery_confirmed=False,
):
    actor = _lock_actor(request)
    payment_access.require(request, manage=True)
    mfa.require_recent(request, actor)
    order, campaign, member = _load_order_locked(request, actor, order_id, admin=True)
    _require_member_scope(request, member)
    existing, prepared = _shortfall_prepare(
        request, actor, order, campaign, member, expected, quantities, submission_id, reason,
        short_delivery_reference, final_short_delivery_confirmed,
    )
    if existing is not None:
        return {
            "existing": existing, "release_plan": [], "total_cents": existing.total_cents,
            "release_token": "",  # nosec B105 - signed preview, not a password
            "positions": existing.positions,
        }
    token = _shortfall_release_token(prepared["identity"])
    plan_rows = []
    plan = prepared["release_plan"]
    if plan:
        allocations = {
            row.pk: row for row in prepared["receivable"].allocations
            .select_related("payment").filter(pk__in=[entry[0] for entry in plan])
        }
        for allocation_id, _payment_id, release_cents, available_cents in plan:
            allocation = allocations.get(allocation_id)
            payment = allocation.payment if allocation is not None else None
            plan_rows.append({
                "allocation_id": allocation_id,
                "payment_id": _payment_id,
                "payment_reference": payment.reference if payment is not None else "",
                "payment_method": payment.get_method_display() if payment is not None else "",
                "payment_received_on": payment.received_on if payment is not None else None,
                "release_cents": release_cents,
                "available_cents": available_cents,
                "release_label": pricing.money(release_cents),
                "available_label": pricing.money(available_cents),
            })
    positions = [
        {
            **row,
            "unit_price_label": pricing.money(row["unit_price_cents"]),
            "amount_label": pricing.money(row["amount_cents"]),
        }
        for row in prepared["positions"]
    ]
    return {
        "existing": None,
        "positions": positions,
        "total_cents": prepared["total_cents"],
        "total_label": pricing.money(prepared["total_cents"]),
        "liability_cents": prepared["liability_cents"],
        "assigned_cents": prepared["assigned_cents"],
        "new_liability_cents": prepared["new_liability_cents"],
        "liability_label": pricing.money(prepared["liability_cents"]),
        "assigned_label": pricing.money(prepared["assigned_cents"]),
        "new_liability_label": pricing.money(prepared["new_liability_cents"]),
        "release_plan": plan,
        "release_plan_rows": plan_rows,
        "release_cents": sum(row[2] for row in plan),
        "release_cents_label": pricing.money(sum(row[2] for row in plan)),
        "release_token": token,
        "submission_id": prepared["submission"],
        "reason": prepared["reason"],
        "short_delivery_reference": prepared["short_delivery_reference"],
    }


@transaction.atomic
def credit_shortfall(
    request, order_id, expected, quantities, submission_id, reason, release_token="",  # nosec B107 - signed preview, not a password
    short_delivery_reference="", final_short_delivery_confirmed=False,
):
    actor = _lock_actor(request)
    payment_access.require(request, manage=True)
    mfa.require_recent(request, actor)
    order, campaign, member = _load_order_locked(request, actor, order_id, admin=True)
    _require_member_scope(request, member)
    existing, prepared = _shortfall_prepare(
        request, actor, order, campaign, member, expected, quantities, submission_id, reason,
        short_delivery_reference, final_short_delivery_confirmed,
    )
    if existing is not None:
        return existing
    _verify_shortfall_release_token(release_token, prepared["identity"])
    positions = prepared["positions"]
    total_cents = prepared["total_cents"]
    receivable = prepared["receivable"]
    submission = prepared["submission"]
    reason = prepared["reason"]
    reference = prepared["short_delivery_reference"]
    plan = prepared["release_plan"]
    release_reason = f"Fehlmengen-Gutschrift Bestellung {order.order_number}: {reason}"[:300]
    releases = []
    if plan:
        allocations = {
            row.pk: row for row in receivable.allocations.select_for_update(of=("self",))
            .filter(pk__in=[entry[0] for entry in plan])
        }
        for allocation_id, _payment_id, release_amount, _available in plan:
            allocation = allocations.get(allocation_id)
            if allocation is None:
                raise ValidationError(
                    "Der Freigabeplan hat sich geändert. Bitte Vorschau neu laden.",
                )
            releases.append(ledger.release(
                allocation=allocation, source="orders:shortfall",
                reference=f"{submission}:{allocation_id}", amount_cents=release_amount,
                reason=release_reason, actor=actor,
            ))
    adjustment = ledger.adjust_receivable(
        receivable=receivable, source="orders:shortfall",
        reference=f"{order.order_number}:{submission}", delta_cents=-total_cents,
        reason=release_reason, actor=actor,
    )
    try:
        with transaction.atomic():
            credit = OrderShortfallCredit.objects.create(
                order=order, submission_id=submission, reason=reason, actor=actor,
                positions=positions, total_cents=total_cents,
                short_delivery_reference=reference,
                final_short_delivery_confirmed=True,
                payment_receivable=receivable, adjustment=adjustment,
            )
    except IntegrityError:
        raise ValidationError("Vorgangskennung ist bereits anderweitig verwendet.") from None
    order.revision += 1
    order.save(update_fields=["revision", "updated_at"])
    _bump_campaign_revision(campaign)
    release_cents = sum(release.amount_cents for release in releases)
    _audit(actor, "order_shortfall_credited", {
        "order_number": order.order_number, "campaign_title": campaign.title,
        "reason": reason, "positions": positions, "items": positions,
        "short_delivery_reference": reference,
        "final_short_delivery_confirmed": True,
        "total_cents": total_cents, "status": order.status,
        "adjustment_id": str(adjustment.pk),
        "adjustment_reference": adjustment.reference,
        "adjustment_cents": -total_cents,
        "receivable_reference": order.order_number,
        "release_ids": [str(release.pk) for release in releases],
        "release_references": [release.reference for release in releases],
        "release_cents": release_cents,
        "release_plan": plan,
        "source": "verwaltung",
        **_member_details(member), "actor_is_member": _actor_member(actor, member),
    }, campaign=campaign, order=order)
    return credit


def _shortfall_completion_details(order):
    from fulfillment import selectors as fulfillment_selectors

    projection = fulfillment_selectors.decorate_order_items(order, list(order.items.all()))
    details = []
    for item in projection["items"]:
        details.append({
            "order_item_id": str(item.pk), "product_name": item.product_name,
            "unit_name": item.unit_name, "unit_abbreviation": item.unit_abbreviation,
            "ordered_quantity": getattr(item, "effective_quantity", item.quantity),
            "original_quantity": item.quantity,
            "credited_quantity": item.credited_quantity,
            "quantity": 0, "quantity_delta": 0,
            "picked_before": item.picked_quantity,
            "picked_after": item.picked_quantity,
            "open_after": item.open_quantity,
            "over_after": item.over_quantity,
        })
    return details


def _complete_shortfall_locked(actor, order, campaign, member, *, note=""):
    now = timezone.now()
    details = _shortfall_completion_details(order)
    order.status = "fulfilled"
    order.pickup_status = "shortfall"
    order.fulfilled_by = actor
    order.fulfilled_at = now
    order.revision += 1
    order.save()
    _bump_campaign_revision(campaign)
    _close_fulfillment_notices(order, actor, "shortfall")
    _audit(actor, "order_shortfall_settled", {
        "order_number": order.order_number, "campaign_title": campaign.title,
        "status": order.status, "pickup_status": order.pickup_status,
        "completion_reason": "shortfall", "note": note,
        "fulfilled_at": _iso(now), "items": details,
        "open_total": 0,
        "over_total": sum(item["over_after"] for item in details),
        **_member_details(member), "actor_is_member": _actor_member(actor, member),
    }, campaign=campaign, order=order)
    return order


def _close_fulfillment_notices(order, actor, reason):
    from fulfillment import services as fulfillment_services

    fulfillment_services.close_order_notices_locked(order, actor, reason)


@transaction.atomic
def mark_pickup_ready(request, order_id, expected):
    actor = _lock_actor(request)
    order, campaign, member = _load_order_locked(request, actor, order_id, admin=True)
    _require_member_scope(request, member)
    if order.status != "confirmed" or order.pickup_status != "not_ready":
        raise ValidationError("Nur bestätigte, noch nicht bereite Bestellungen können als abholbereit markiert werden.")
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    from fulfillment import services as fulfillment_services

    if fulfillment_services.order_remaining_pickup(order) <= 0:
        raise ValidationError(
            "Keine abholbare offene Menge vorhanden (bereits abgeholt oder gutgeschrieben).",
        )
    order.pickup_status = "ready"
    order.revision += 1
    order.save(update_fields=["pickup_status", "revision", "updated_at"])
    _bump_campaign_revision(campaign)
    audit = _audit(actor, "order_pickup_ready", {
        "order_number": order.order_number, "campaign_title": campaign.title,
        "status": order.status, "pickup_status": order.pickup_status,
        **_member_details(member), "actor_is_member": _actor_member(actor, member),
    }, campaign=campaign, order=order)
    from fulfillment import notifications as fulfillment_notifications

    fulfillment_notifications.notify_pickup_ready(order, actor, audit)
    return order


@transaction.atomic
def mark_collected(request, order_id, expected, note=""):
    actor = _lock_actor(request)
    order, campaign, member = _load_order_locked(request, actor, order_id, admin=True)
    _require_member_scope(request, member)
    from fulfillment import services as fulfillment_services

    remaining = fulfillment_services.order_remaining_pickup(order)
    credits = list(OrderShortfallCredit.objects.filter(order=order))
    credited = shortfall_credited_quantities(credits)
    any_credited = any(quantity > 0 for quantity in credited.values())
    fully_credited = remaining == 0 and any_credited
    if order.status != "confirmed" or (
        order.pickup_status != "ready" and not fully_credited
    ):
        raise ValidationError(
            "Nur abholbereite oder vollständig gutgeschriebene bestätigte Bestellungen "
            "können abgeschlossen werden.",
        )
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    note = _clean_text(note, 300, "Notiz ist zu lang.")
    if fully_credited:
        return _complete_shortfall_locked(actor, order, campaign, member, note=note)
    now = timezone.now()
    _pickup, audit_items = fulfillment_services.record_full_pickup_locked(
        order, actor, note=note,
    )
    order.status = "fulfilled"
    if any_credited:
        order.pickup_status = "shortfall"
        order.fulfilled_by = actor
        order.fulfilled_at = now
        order.revision += 1
        order.save()
        _bump_campaign_revision(campaign)
        _close_fulfillment_notices(order, actor, "shortfall")
        _audit(actor, "order_shortfall_settled", {
            "order_number": order.order_number, "campaign_title": campaign.title,
            "status": order.status, "pickup_status": order.pickup_status,
            "completion_reason": "shortfall", "note": note,
            "fulfilled_at": _iso(now), "items": audit_items,
            "open_total": sum(item["open_after"] for item in audit_items),
            "over_total": sum(item["over_after"] for item in audit_items),
            **_member_details(member), "actor_is_member": _actor_member(actor, member),
        }, campaign=campaign, order=order)
        return order
    order.pickup_status = "collected"
    order.fulfilled_by = actor
    order.fulfilled_at = now
    order.revision += 1
    order.save()
    _bump_campaign_revision(campaign)
    _close_fulfillment_notices(order, actor, "pickup_completed")
    _audit(actor, "order_collected", {
        "order_number": order.order_number, "campaign_title": campaign.title,
        "status": order.status, "pickup_status": order.pickup_status, "note": note,
        "fulfilled_at": _iso(now), "items": audit_items,
        "open_total": sum(item["open_after"] for item in audit_items),
        "over_total": sum(item["over_after"] for item in audit_items),
        **_member_details(member), "actor_is_member": _actor_member(actor, member),
    }, campaign=campaign, order=order)
    return order
