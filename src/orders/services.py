"""Transactional domain services for collective orders (#53-#57).

Every write runs under the shared ``RoleControl`` lock, re-checks fresh
authorization/object/member scopes and optimistic revisions, and writes an
append-only ``OrderAudit`` row in the same transaction. Receivables are created
and reduced exclusively through ``payments.ledger`` with stable source keys.
"""
import hashlib
import json
from dataclasses import dataclass
from datetime import date, timedelta
from uuid import UUID, uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from accounts import role_admin
from members import member_admin
from members.models import Member
from members.selectors import active_member
from payments import ledger

from . import access, pricing, selectors
from .eligibility import eligibility_reason, member_orders_eligible
from .models import (
    MAX_CENTS,
    MAX_QUANTITY,
    Campaign,
    CampaignProduct,
    CampaignProductTier,
    Order,
    OrderAudit,
    OrderItem,
    Product,
    ProductCategory,
    Supplier,
    Unit,
    allow_confirmed_amendment,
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
        "reserved_orders": Order.objects.filter(campaign=campaign, status="reserved").count(),
    }, campaign=campaign)
    return campaign


@transaction.atomic
def finalize_campaign_prices(request, campaign_id, expected):
    actor = _lock_actor(request)
    key = _uuid(campaign_id)
    campaign = Campaign.objects.select_for_update().filter(pk=key).first() if key else None
    if campaign is None or not access.can_manage_campaign_for(request, actor, campaign):
        raise PermissionDenied
    if (campaign.price_mode != "variable" or campaign.status != "closed"
            or campaign.prices_finalized_at is not None):
        raise ValidationError("Die Endpreise können nur einmal nach Bestellschluss festgestellt werden.")
    if type(expected) is not int or expected != campaign.revision:
        raise ValidationError("Die Kampagne wurde inzwischen geändert. Bitte neu laden.")
    now = timezone.now()
    rows = list(CampaignProduct.objects.select_for_update().filter(campaign=campaign)
                .select_related("product", "product__unit").prefetch_related("tiers").order_by("position", "pk"))
    totals = dict(
        OrderItem.objects.filter(
            campaign_product__campaign=campaign,
            order__status__in=("reserved", "confirmed", "fulfilled"),
        ).values("campaign_product_id").annotate(total=Sum("quantity"))
        .values_list("campaign_product_id", "total"),
    )
    details = []
    for row in rows:
        total = int(totals.get(row.pk, 0))
        price = pricing.tier_price_for_total(row, total)
        row.final_total_quantity = total
        row.final_unit_price_cents = price
        row.save(update_fields=["final_total_quantity", "final_unit_price_cents", "updated_at"])
        details.append({
            "campaign_product_id": str(row.pk), "product_name": row.product.name,
            "unit_name": row.product.unit.name, "total_quantity": total, "unit_price_cents": price,
        })
    campaign.prices_finalized_at = now
    campaign.revision += 1
    campaign.save(update_fields=["prices_finalized_at", "revision", "updated_at"])
    _audit(actor, "campaign_prices_finalized", {
        "campaign_title": campaign.title, "products": details,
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
    open_orders = Order.objects.filter(campaign=campaign, status__in=("reserved", "confirmed")).count()
    if open_orders:
        raise ValidationError(f"Noch {open_orders} offene Bestellungen. Bitte zuerst bestätigen/stornieren oder abholen.")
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
    if campaign.status not in {"draft", "open", "closed"}:
        raise ValidationError("Diese Kampagne kann nicht mehr storniert werden.")
    if campaign.prices_finalized_at is not None:
        raise ValidationError("Nach Preisfeststellung ist eine Kampagnenstornierung nicht zulässig.")
    if type(expected) is not int or expected != campaign.revision:
        raise ValidationError("Die Kampagne wurde inzwischen geändert. Bitte neu laden.")
    if Order.objects.filter(campaign=campaign, status__in=("confirmed", "fulfilled")).exists():
        raise ValidationError("Kampagne mit verbindlichen Bestellungen kann nicht storniert werden; "
                              "bitte Bestellungen einzeln stornieren.")
    now = timezone.now()
    order_reason = f"Kampagne storniert: {reason}"[:300]
    for order in Order.objects.select_for_update().select_related("member").filter(
        campaign=campaign, status="reserved",
    ):
        order.status = "cancelled"
        order.cancelled_by = actor
        order.cancelled_at = now
        order.cancellation_reason = order_reason
        order.revision += 1
        order.save()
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
    campaign.revision += 1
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
    return {
        "product_name": item.product_name, "supplier_name": item.supplier_name,
        "unit_name": item.unit_name, "unit_abbreviation": item.unit_abbreviation,
        "quantity": item.quantity, "unit_price_cents": item.unit_price_cents,
        "line_total_cents": item.line_total_cents,
    }


def _items_details(order):
    return [_item_details(item) for item in order.items.all().order_by("pk")]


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
    total_cents = _fixed_prices(items) if fixed else None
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
        status="reserved", pickup_status="not_ready", source=draft.source,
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
def create_own_order(request, campaign_id, quantities, submission_id=None):
    actor = _lock_actor(request)
    member = Member.objects.filter(user_id=actor.pk).first()
    key = _uuid(campaign_id)
    campaign = Campaign.objects.select_for_update().filter(pk=key).first() if key else None
    if member is None or campaign is None:
        raise PermissionDenied
    return _create_order(_OrderDraft(
        request, actor, member, campaign, quantities, "member", submission_id,
    ), single_active=True)


def _offline_order_options(args, options):
    allowed = ("submission_id", "reason")
    count = len(allowed)
    if len(args) > count or not set(options) <= set(allowed):
        raise TypeError("Ungültige Optionen für die Offline-Erfassung.")
    if (len(args) >= 1 and "submission_id" in options) or (len(args) >= count and "reason" in options):
        raise TypeError("Option doppelt angegeben.")
    submission_id = args[0] if args else options.get("submission_id")
    reason = args[1] if len(args) >= count else options.get("reason", "")
    return submission_id, reason


@transaction.atomic
def create_offline_order(request, campaign_id, member_id, quantities, *args, **options):
    submission_id, reason = _offline_order_options(args, options)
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


@transaction.atomic
def update_own_order(request, order_id, expected, quantities, reason=""):
    actor = _lock_actor(request)
    member_current = Member.objects.filter(user_id=actor.pk).first()
    if member_current is None or not active_member(member_current, timezone.localdate()):
        raise PermissionDenied
    order, campaign, member = _load_order_locked(request, actor, order_id, admin=False)
    if order.member_id != member_current.pk:
        raise PermissionDenied
    if order.status == "confirmed":
        return _update_confirmed_fixed_order(
            actor, order, campaign, member, expected, quantities, reason,
        )
    if order.status != "reserved":
        raise ValidationError("Nur unbestätigte Reservierungen können geändert werden.")
    if not member_orders_eligible(member, timezone.localdate()) or not selectors.campaign_is_orderable(campaign):
        raise ValidationError("Die Reservierung kann derzeit nicht geändert werden.")
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    return _replace_reserved_items(
        actor, order, campaign, quantities,
        reason=_require_reason(reason, required=False, default="Durch Mitglied geändert"),
    )


def _update_confirmed_fixed_order(
    actor, order, campaign, member, expected, quantities, reason,
):
    if campaign.price_mode != "fixed":
        raise ValidationError(
            "Bestätigte Bestellungen mit variablem Preismodell können nicht geändert werden.",
        )
    if not member_orders_eligible(member, timezone.localdate()) or not selectors.campaign_is_orderable(campaign):
        raise ValidationError("Die Bestellung kann derzeit nicht geändert werden.")
    from fulfillment.models import OrderPickup

    if order.pickup_status != "not_ready" or OrderPickup.objects.filter(order=order).exists():
        raise ValidationError("Bestellung kann nach begonnener Abholung nicht mehr geändert werden.")
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    if order.payment_receivable_id is None or order.total_cents is None:
        raise ValidationError("Bestellung hat keine verknüpfte Forderung.")
    reason = _require_reason(reason, required=False, default="Durch Mitglied geändert")
    items = _normalize_items(campaign, quantities)
    new_total = _fixed_prices(items)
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
                "Änderung nicht möglich: Die Forderung ist bereits (teilweise) zugeordnet oder "
                "anderweitig verwendet. Bitte Finanzzuordnungen prüfen; es erfolgt keine automatische "
                "Erstattung. " + " ".join(error.messages),
            ) from error
    before = _items_details(order)
    with allow_confirmed_amendment(order.pk):
        for item in list(order.items.all()):
            item.delete()
        for product_row, quantity in items:
            OrderItem.objects.create(
                order=order,
                **_item_values(product_row, quantity, product_row.fixed_unit_price_cents),
            )
        order.total_cents = new_total
        order.revision += 1
        order.save(update_fields=["total_cents", "revision", "updated_at"])
    _audit(actor, "order_amended", {
        "order_number": order.order_number, "campaign_title": campaign.title,
        "before": before, "after": _items_details(order), "reason": reason,
        "total_before": old_total, "total_after": new_total,
        "adjustment_id": str(adjustment.pk) if adjustment else None,
        "adjustment_cents": delta if adjustment else 0,
        "receivable_reference": order.order_number if adjustment else None,
        "source": "member",
        **_member_details(order.member), "actor_is_member": _actor_member(actor, order.member),
    }, campaign=campaign, order=order)
    return order


@transaction.atomic
def update_offline_order(request, order_id, expected, quantities, reason):
    actor = _lock_actor(request)
    order, campaign, member = _load_order_locked(request, actor, order_id, admin=True)
    _require_member_scope(request, member)
    if order.status != "reserved":
        raise ValidationError("Nur unbestätigte Reservierungen können korrigiert werden.")
    if campaign.prices_finalized_at is not None or campaign.status not in {"open", "closed"}:
        raise ValidationError("Nach Preisfeststellung oder in diesem Kampagnenstatus ist keine Korrektur möglich.")
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    if not member_orders_eligible(member, timezone.localdate()):
        raise ValidationError(eligibility_reason(member, timezone.localdate()))
    return _replace_reserved_items(
        actor, order, campaign, quantities,
        reason=_require_reason(reason),
    )


def _replace_reserved_items(actor, order, campaign, quantities, *, reason):
    items = _normalize_items(campaign, quantities)
    before = _items_details(order)
    order.items.all().delete()
    for product_row, quantity in items:
        OrderItem.objects.create(order=order, **_item_values(product_row, quantity, None))
    order.revision += 1
    order.save(update_fields=["revision", "updated_at"])
    _audit(actor, "order_updated", {
        "order_number": order.order_number, "campaign_title": campaign.title,
        "before": before, "after": _items_details(order), "reason": reason,
        **_member_details(order.member), "actor_is_member": _actor_member(actor, order.member),
    }, campaign=campaign, order=order)
    return order


def _confirm_locked(order, actor, expected, *, offline, reason=""):
    campaign = order.campaign
    member = order.member
    if order.status != "reserved":
        raise ValidationError("Bestellung kann nicht mehr bestätigt werden.")
    if campaign.price_mode != "variable" or campaign.prices_finalized_at is None:
        raise ValidationError("Endpreise sind noch nicht festgestellt.")
    if campaign.status not in {"closed", "fulfilling"}:
        raise ValidationError("Bestätigung ist in diesem Kampagnenstatus nicht möglich.")
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    if not member_orders_eligible(member, timezone.localdate()):
        raise ValidationError(eligibility_reason(member, timezone.localdate()))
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
    today = timezone.localdate()
    due_on = _calculate_due(campaign, today)
    now = timezone.now()
    for item, price, line_total in priced:
        item.unit_price_cents = price
        item.line_total_cents = line_total
        item.save(update_fields=["unit_price_cents", "line_total_cents"])
    receivable = ledger.issue_receivable(
        member=member, source="orders:order", reference=order.order_number,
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
    details = {
        "order_number": order.order_number, "campaign_title": campaign.title,
        "status": order.status, "source": "offline" if offline else "member",
        "reason": _require_reason(
            reason, required=False, default="Offline bestätigt" if offline else "Durch Mitglied bestätigt",
        ),
        "items": _items_details(order), "total_cents": total_cents, "due_on": _iso(due_on),
        "receivable_reference": order.order_number,
        **_member_details(member), "actor_is_member": _actor_member(actor, member),
    }
    audit = _audit(actor, "order_confirmed", details, campaign=campaign, order=order)
    from notifications import inbox

    inbox.notify_member(
        member, "order_confirmed", target_id=str(order.pk),
        event_key=f"order-confirmed:{audit.pk}",
    )
    return order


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
    return _confirm_locked(order, actor, expected, offline=True, reason=reason)


@transaction.atomic
def cancel_own_order(request, order_id, expected, reason=""):
    actor = _lock_actor(request)
    member_current = Member.objects.filter(user_id=actor.pk).first()
    if member_current is None or not active_member(member_current, timezone.localdate()):
        raise PermissionDenied
    order, campaign, _member = _load_order_locked(request, actor, order_id, admin=False)
    if order.member_id != member_current.pk:
        raise PermissionDenied
    if order.status != "reserved":
        raise ValidationError("Nur eigene unbestätigte Reservierungen können storniert werden.")
    from fulfillment.models import OrderPickup

    if OrderPickup.objects.filter(order=order).exists():
        raise ValidationError(
            "Storno gesperrt: Es liegt bereits eine dokumentierte Abholung vor. "
            "Bitte zuerst Abholkorrektur oder Abrechnung klären.",
        )
    if not selectors.campaign_is_orderable(campaign):
        raise ValidationError("Die Reservierung kann nur in der offenen Bestellphase storniert werden.")
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    reason = _require_reason(reason, required=False, default="Durch Mitglied storniert")
    now = timezone.now()
    order.status = "cancelled"
    order.pickup_status = "not_ready"
    order.cancelled_by = actor
    order.cancelled_at = now
    order.cancellation_reason = reason
    order.revision += 1
    order.save()
    audit = _audit(actor, "order_cancelled", {
        "order_number": order.order_number, "campaign_title": campaign.title,
        "previous_status": "reserved", "reason": reason, "source": "member",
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
    if order.status == "cancelled":
        raise ValidationError("Bestellung ist bereits storniert.")
    if order.status == "fulfilled":
        raise ValidationError("Bereits abgeholte Bestellungen können nicht storniert werden.")
    if order.status not in {"reserved", "confirmed"}:
        raise ValidationError("Bestellung kann nicht storniert werden.")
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
    order.pickup_status = "ready"
    order.revision += 1
    order.save(update_fields=["pickup_status", "revision", "updated_at"])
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
    if order.status != "confirmed" or order.pickup_status != "ready":
        raise ValidationError("Nur abholbereite bestätigte Bestellungen können als abgeholt dokumentiert werden.")
    if type(expected) is not int or expected != order.revision:
        raise ValidationError("Die Bestellung wurde inzwischen geändert. Bitte neu laden.")
    note = _clean_text(note, 300, "Notiz ist zu lang.")
    now = timezone.now()
    from fulfillment import services as fulfillment_services

    _pickup, audit_items = fulfillment_services.record_full_pickup_locked(
        order, actor, note=note,
    )
    order.status = "fulfilled"
    order.pickup_status = "collected"
    order.fulfilled_by = actor
    order.fulfilled_at = now
    order.revision += 1
    order.save()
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
