"""Server-side exact-cent price calculation; no client price logic or duplicates."""
from decimal import Decimal

from django.core.exceptions import ValidationError

from .models import MAX_CENTS, MAX_QUANTITY


def money(cents):
    if cents is None:
        return "Preis ausstehend"
    return f"{Decimal(cents) / 100:.2f}".replace(".", ",") + " €"


def money_range(min_cents, max_cents):
    return f"von {money(min_cents)} bis {money(max_cents)}"


def validate_quantity(value):
    if type(value) is not int or not 1 <= value <= MAX_QUANTITY:
        raise ValidationError("Menge muss eine positive ganze Zahl sein.")
    return value


def validate_line(quantity, unit_price_cents):
    validate_quantity(quantity)
    if type(unit_price_cents) is not int or not 1 <= unit_price_cents <= MAX_CENTS:
        raise ValidationError("Preis muss positiv in Cent angegeben sein.")
    total = quantity * unit_price_cents
    if not 1 <= total <= MAX_CENTS:
        raise ValidationError("Positionsbetrag überschreitet das zulässige Limit.")
    return total


def exact_total(lines):
    total = 0
    for quantity, unit_price_cents in lines:
        total += validate_line(quantity, unit_price_cents)
        if total > MAX_CENTS:
            raise ValidationError("Gesamtbetrag überschreitet das zulässige Limit.")
    if total < 1:
        raise ValidationError("Bestellung muss mindestens eine Position enthalten.")
    return total


def _tiers(campaign_product):
    prefetched = getattr(campaign_product, "tiers_list", None)
    if prefetched is not None:
        return list(prefetched)
    return list(campaign_product.tiers.all())


def _configured_tiers(campaign_product):
    tiers = _tiers(campaign_product)
    if not tiers:
        raise ValidationError("Für dieses Produkt sind keine Staffelpreise konfiguriert.")
    if min(tier.min_quantity for tier in tiers) != 1:
        raise ValidationError("Die Preisstaffel muss bei Menge 1 beginnen.")
    return tiers


def choose_tier(tiers, total_quantity):
    """Select the highest tier threshold reached by the campaign total quantity."""
    ordered = sorted(tiers, key=lambda tier: tier.min_quantity)
    if not ordered:
        raise ValidationError("Für dieses Produkt sind keine Staffelpreise konfiguriert.")
    selected = ordered[0] if total_quantity < ordered[0].min_quantity else None
    for tier in ordered:
        if tier.min_quantity <= total_quantity:
            selected = tier
        else:
            break
    if selected is None:
        raise ValidationError("Für dieses Produkt fehlt eine passende Staffel.")
    return selected


def tier_price_for_total(campaign_product, total_quantity):
    return choose_tier(_configured_tiers(campaign_product), total_quantity).unit_price_cents


def price_range_for_quantity(campaign_product, quantity):
    """Return cheapest possible and highest currently guaranteed unit prices.

    The campaign total is not bounded by one order, so the lowest configured
    unit price is theoretically reachable. The highest price is the tier that
    the member's own quantity already reaches at minimum.
    """
    tiers = _configured_tiers(campaign_product)
    lowest = min(tier.unit_price_cents for tier in tiers)
    highest = choose_tier(tiers, quantity).unit_price_cents
    return lowest, highest


def expected_total_range(items):
    """Validate and sum the per-position expected invoice range in exact cents."""
    low_total = 0
    high_total = 0
    for campaign_product, quantity in items:
        low_unit, high_unit = price_range_for_quantity(campaign_product, quantity)
        low_total += validate_line(quantity, low_unit)
        high_total += validate_line(quantity, high_unit)
        if low_total > MAX_CENTS or high_total > MAX_CENTS:
            raise ValidationError("Gesamtbetrag überschreitet das zulässige Limit.")
    if low_total < 1:
        raise ValidationError("Bestellung muss mindestens eine Position enthalten.")
    return low_total, high_total
