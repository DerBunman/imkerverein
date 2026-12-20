"""Server-side exact-cent price calculation; no client price logic or duplicates."""
from decimal import Decimal

from django.core.exceptions import ValidationError

from .models import MAX_CENTS, MAX_QUANTITY


def money(cents):
    if cents is None:
        return "Preis offen"
    return f"{Decimal(cents) / 100:.2f}".replace(".", ",") + " €"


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


def tier_price_for_total(campaign_products, total_quantity):
    tiers = list(campaign_products.tiers.all())
    if not tiers:
        raise ValidationError("Für dieses Produkt sind keine Staffelpreise konfiguriert.")
    if min(tier.min_quantity for tier in tiers) != 1:
        raise ValidationError("Die Preisstaffel muss bei Menge 1 beginnen.")
    return choose_tier(tiers, total_quantity).unit_price_cents
