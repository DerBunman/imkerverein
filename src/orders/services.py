"""Transactional domain services for collective orders (#53-#57).

This module stays the stable public facade. Finalization previews/price
finalization, catalog maintenance, shortfall credits and confirmed-order
corrections live in focused ``orders`` submodules; their names stay
re-exported here for existing callers and test seams. Every write runs under
the shared ``RoleControl`` lock, re-checks fresh authorization/object/member
scopes and optimistic revisions, and writes an append-only ``OrderAudit`` row
in the same transaction. Receivables are created and reduced exclusively
through ``payments.ledger`` with stable source keys.
"""
import hashlib
import json
from dataclasses import dataclass
from datetime import date
from uuid import UUID, uuid4

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from accounts import mfa
from members.models import Member
from members.selectors import active_member, member_rights_suspended
from payments import ledger

from . import access, pricing, selectors
from .catalog import CATALOG_LIMITS as CATALOG_LIMITS
from .catalog import _catalog_product_relations as _catalog_product_relations
from .catalog import _catalog_text as _catalog_text
from .catalog import _catalog_value_snapshot as _catalog_value_snapshot
from .catalog import _catalog_values as _catalog_values
from .catalog import create_catalog as create_catalog
from .catalog import update_catalog as update_catalog
from .corrections import ORDER_AMENDMENT_MAX_AGE as ORDER_AMENDMENT_MAX_AGE
from .corrections import ORDER_AMENDMENT_SALT as ORDER_AMENDMENT_SALT
from .corrections import _amendment_preview_identity as _amendment_preview_identity
from .corrections import _apply_confirmed_correction as _apply_confirmed_correction
from .corrections import _confirmed_target_rows as _confirmed_target_rows
from .corrections import _new_confirmed_order_item as _new_confirmed_order_item
from .corrections import _parse_confirmed_quantity as _parse_confirmed_quantity
from .corrections import _update_confirmed_fixed_order as _update_confirmed_fixed_order
from .corrections import _update_confirmed_variable_order as _update_confirmed_variable_order
from .corrections import _verify_amendment_preview as _verify_amendment_preview
from .corrections import confirmed_order_preview as confirmed_order_preview
from .corrections import order_amendment_preview as order_amendment_preview
from .eligibility import eligibility_reason, member_orders_eligible
from .finalization import FINALIZATION_ACTIVE_STATUSES as FINALIZATION_ACTIVE_STATUSES
from .finalization import FINALIZATION_CSV_MAX_BYTES as FINALIZATION_CSV_MAX_BYTES
from .finalization import FINALIZATION_CSV_MAX_ROWS as FINALIZATION_CSV_MAX_ROWS
from .finalization import FINALIZATION_PREVIEW_MAX_AGE as FINALIZATION_PREVIEW_MAX_AGE
from .finalization import FINALIZATION_PREVIEW_ORDER_LIMIT as FINALIZATION_PREVIEW_ORDER_LIMIT
from .finalization import FINALIZATION_PREVIEW_SALT as FINALIZATION_PREVIEW_SALT
from .finalization import _consistent_read as _consistent_read
from .finalization import (
    _finalization_correction_delta_subquery as _finalization_correction_delta_subquery,
)
from .finalization import _finalization_member_access as _finalization_member_access
from .finalization import _finalization_order_page as _finalization_order_page
from .finalization import _finalization_order_total as _finalization_order_total
from .finalization import _finalization_orders_digest as _finalization_orders_digest
from .finalization import _finalization_preconditions as _finalization_preconditions
from .finalization import _finalization_preview_data as _finalization_preview_data
from .finalization import _finalization_preview_data_unlocked as _finalization_preview_data_unlocked
from .finalization import _finalization_products as _finalization_products
from .finalization import _finalization_snapshot as _finalization_snapshot
from .finalization import _finalization_snapshot_payload as _finalization_snapshot_payload
from .finalization import _finalization_token as _finalization_token
from .finalization import _iter_finalization_full_rows as _iter_finalization_full_rows
from .finalization import _verify_finalization_token as _verify_finalization_token
from .finalization import finalization_preview_csv as finalization_preview_csv
from .finalization import finalization_preview_page as finalization_preview_page
from .finalization import finalize_campaign_preview as finalize_campaign_preview
from .finalization import finalize_campaign_prices as finalize_campaign_prices
from .models import (
    MAX_CENTS,
    MAX_QUANTITY,
    Campaign,
    CampaignProduct,
    CampaignProductTier,
    Order,
    OrderItem,
    OrderShortfallCredit,
    Product,
    shortfall_credited_quantities,
)
from .services_common import _BLANK_QUANTITIES as _BLANK_QUANTITIES
from .services_common import MAX_TEXT as MAX_TEXT
from .services_common import _actor_member as _actor_member
from .services_common import _audit as _audit
from .services_common import _bump_campaign_revision as _bump_campaign_revision
from .services_common import _calculate_due as _calculate_due
from .services_common import _clean_text as _clean_text
from .services_common import _confirm_reserved_order as _confirm_reserved_order
from .services_common import _fixed_prices as _fixed_prices
from .services_common import _iso as _iso
from .services_common import _item_details as _item_details
from .services_common import _items_details as _items_details
from .services_common import _load_order_locked as _load_order_locked
from .services_common import _lock_actor as _lock_actor
from .services_common import _member_details as _member_details
from .services_common import _normalize_items as _normalize_items
from .services_common import _order_description as _order_description
from .services_common import _parse_order_quantity as _parse_order_quantity
from .services_common import _require_campaign_scope as _require_campaign_scope
from .services_common import _require_global as _require_global
from .services_common import _require_member_scope as _require_member_scope
from .services_common import _require_reason as _require_reason
from .services_common import _submission_key as _submission_key
from .services_common import _uuid as _uuid
from .services_common import _validated_line_quantity as _validated_line_quantity
from .shortfall import MAX_SHORTFALL_RELEASES as MAX_SHORTFALL_RELEASES
from .shortfall import SHORTFALL_RELEASE_MAX_AGE as SHORTFALL_RELEASE_MAX_AGE
from .shortfall import SHORTFALL_RELEASE_SALT as SHORTFALL_RELEASE_SALT
from .shortfall import _shortfall_amounts as _shortfall_amounts
from .shortfall import _shortfall_entries as _shortfall_entries
from .shortfall import _shortfall_existing_payload as _shortfall_existing_payload
from .shortfall import _shortfall_payload as _shortfall_payload
from .shortfall import _shortfall_picked_quantities as _shortfall_picked_quantities
from .shortfall import _shortfall_prepare as _shortfall_prepare
from .shortfall import _shortfall_release_identity as _shortfall_release_identity
from .shortfall import _shortfall_release_plan as _shortfall_release_plan
from .shortfall import _shortfall_release_token as _shortfall_release_token
from .shortfall import _verify_shortfall_release_token as _verify_shortfall_release_token
from .shortfall import credit_shortfall as credit_shortfall
from .shortfall import shortfall_credit_preview as shortfall_credit_preview

MAX_CAMPAIGN_TITLE_LENGTH = 160
MAX_PAYMENT_DUE_DAYS = 3650
MAX_PRODUCT_POSITION = 10000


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


def _new_order_number(now):
    local = timezone.localtime(now)
    for _ in range(5):
        candidate = f"SB-{local:%y%m%d}-{uuid4().hex[:10].upper()}"
        if not Order.objects.filter(order_number=candidate).exists():
            return candidate
    return f"SB-{local:%y%m%d}-{uuid4().hex.upper()}"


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
