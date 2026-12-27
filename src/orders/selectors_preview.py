"""Server-side price and order-item preview projections for collective orders."""
from types import SimpleNamespace

from django.core.exceptions import ValidationError

from . import pricing
from .models import apply_effective_quantities


def _preview_quantity(raw):
    if raw in (None, "", 0, "0"):
        return False, None
    quantity = raw
    if isinstance(quantity, str):
        try:
            quantity = int(quantity)
        except ValueError:
            quantity = None
    return True, quantity


def _preview_quantity_error(product_row, quantity):
    if type(quantity) is not int or quantity < 1:
        return "Menge muss eine positive ganze Zahl sein."
    try:
        pricing.validate_quantity(quantity)
    except ValidationError as exc:
        return " ".join(exc.messages)
    if product_row.max_quantity is not None and quantity > product_row.max_quantity:
        return f"Höchstens {product_row.max_quantity} {product_row.product.unit.name} möglich."
    if quantity < product_row.min_quantity:
        return f"Mindestens {product_row.min_quantity} {product_row.product.unit.name} erforderlich."
    return ""


def _preview_unit_price(campaign, product_row):
    if campaign.price_mode == "fixed":
        return product_row.fixed_unit_price_cents
    if campaign.prices_finalized_at:
        return product_row.final_unit_price_cents
    return None


def _empty_preview_row(product_row, quantity, error):
    return {
        "campaign_product": product_row,
        "product": product_row.product,
        "quantity": quantity,
        "unit_price_cents": None,
        "unit_price_min_cents": None,
        "unit_price_max_cents": None,
        "unit_price_label": "—",
        "line_total_cents": None,
        "line_total_min_cents": None,
        "line_total_max_cents": None,
        "line_total_label": "—",
        "error": error,
    }


def _exact_preview_row(product_row, quantity, unit_price, line_total):
    label = pricing.money(unit_price)
    return {
        "campaign_product": product_row,
        "product": product_row.product,
        "quantity": quantity,
        "unit_price_cents": unit_price,
        "unit_price_min_cents": unit_price,
        "unit_price_max_cents": unit_price,
        "unit_price_label": label,
        "line_total_cents": line_total,
        "line_total_min_cents": line_total,
        "line_total_max_cents": line_total,
        "line_total_label": pricing.money(line_total),
        "error": "",
    }


def _range_preview_row(product_row, quantity, unit_range, total_range):
    low_unit, high_unit = unit_range
    low_total, high_total = total_range
    return {
        "campaign_product": product_row,
        "product": product_row.product,
        "quantity": quantity,
        "unit_price_cents": None,
        "unit_price_min_cents": low_unit,
        "unit_price_max_cents": high_unit,
        "unit_price_label": pricing.money_range(low_unit, high_unit),
        "line_total_cents": None,
        "line_total_min_cents": low_total,
        "line_total_max_cents": high_total,
        "line_total_label": pricing.money_range(low_total, high_total),
        "error": "",
    }


def _preview_exact_line(campaign, product_row, quantity):
    unit_price = _preview_unit_price(campaign, product_row)
    if unit_price is None:
        return "Preis für dieses Produkt fehlt.", None
    try:
        line_total = pricing.validate_line(quantity, unit_price)
    except ValidationError as exc:
        return " ".join(exc.messages), None
    return "", _exact_preview_row(product_row, quantity, unit_price, line_total)


def _preview_range_line(product_row, quantity):
    try:
        low_unit, high_unit = pricing.price_range_for_quantity(product_row, quantity)
        low_total = pricing.validate_line(quantity, low_unit)
        high_total = pricing.validate_line(quantity, high_unit)
    except ValidationError as exc:
        return " ".join(exc.messages), None
    return "", _range_preview_row(
        product_row, quantity, (low_unit, high_unit), (low_total, high_total),
    )


def _collect_preview_rows(campaign, product_rows, quantities, variable_pending):
    rows = []
    errors = []
    exact_lines = []
    low_total = 0
    high_total = 0
    all_exact = True
    for product_row in product_rows:
        selected, quantity = _preview_quantity(quantities.get(str(product_row.pk)))
        if not selected:
            continue
        error = _preview_quantity_error(product_row, quantity)
        row = None
        if not error:
            if variable_pending:
                error, row = _preview_range_line(product_row, quantity)
            else:
                error, row = _preview_exact_line(campaign, product_row, quantity)
        if error:
            errors.append(error)
            all_exact = False
            rows.append(_empty_preview_row(product_row, quantity, error))
            continue
        if variable_pending:
            low_total += row["line_total_min_cents"]
            high_total += row["line_total_max_cents"]
        else:
            exact_lines.append((quantity, row["unit_price_cents"]))
        rows.append(row)
    return rows, errors, exact_lines, low_total, high_total, all_exact


def _variable_preview_totals(rows, errors, low_total, high_total):
    if errors:
        return errors, None, None, "Bitte Eingaben prüfen"
    if not rows:
        return errors, None, None, "Noch keine Menge ausgewählt."
    if low_total > pricing.MAX_CENTS or high_total > pricing.MAX_CENTS:
        errors.append("Gesamtbetrag überschreitet das zulässige Limit.")
        return errors, None, None, "Bitte Eingaben prüfen"
    return errors, low_total, high_total, pricing.money_range(low_total, high_total)


def _exact_preview_totals(exact_lines, errors, all_exact):
    total_cents = None
    if all_exact and not errors:
        if exact_lines:
            try:
                total_cents = pricing.exact_total(exact_lines)
            except ValidationError as exc:
                errors.append(" ".join(exc.messages))
        else:
            total_cents = 0
    total_label = pricing.money(total_cents) if total_cents is not None else "Bitte Eingaben prüfen"
    return errors, total_cents, total_cents, total_cents, total_label, total_cents is not None


def preview_for_campaign(campaign, product_rows, quantities):
    """Server-side live preview. Empty selection is allowed (zero rows)."""
    variable_pending = campaign.price_mode == "variable" and campaign.prices_finalized_at is None
    rows, errors, exact_lines, low_total, high_total, all_exact = _collect_preview_rows(
        campaign, product_rows, quantities, variable_pending,
    )
    if variable_pending:
        errors, total_min_cents, total_max_cents, total_label = _variable_preview_totals(
            rows, errors, low_total, high_total,
        )
        total_cents = None
        all_priced = False
    else:
        errors, total_cents, total_min_cents, total_max_cents, total_label, all_priced = (
            _exact_preview_totals(exact_lines, errors, all_exact)
        )
    return {
        "rows": rows,
        "errors": errors,
        "has_errors": bool(errors),
        "all_priced": all_priced,
        "total_cents": total_cents,
        "total_min_cents": total_min_cents,
        "total_max_cents": total_max_cents,
        "total_label": total_label,
        "variable_pending": variable_pending,
    }


def _snapshot_preview_row(item):
    product = SimpleNamespace(
        name=item.product_name,
        category=SimpleNamespace(name=item.category_name),
        supplier=SimpleNamespace(name=item.supplier_name),
        unit=SimpleNamespace(name=item.unit_name, abbreviation=item.unit_abbreviation),
    )
    tiers_list = [
        SimpleNamespace(min_quantity=tier.min_quantity, unit_price_cents=tier.unit_price_cents)
        for tier in item.campaign_product.tiers.all()
    ]
    snapshot_price = item.unit_price_cents
    return SimpleNamespace(
        pk=item.campaign_product_id,
        product=product,
        min_quantity=item.campaign_product.min_quantity,
        max_quantity=item.campaign_product.max_quantity,
        fixed_unit_price_cents=(
            snapshot_price if snapshot_price is not None
            else item.campaign_product.fixed_unit_price_cents
        ),
        final_unit_price_cents=(
            snapshot_price if snapshot_price is not None
            else item.campaign_product.final_unit_price_cents
        ),
        tiers_list=tiers_list,
    )


def preview_for_order_items(campaign, items):
    items = list(items)
    if not all(hasattr(item, "effective_quantity") for item in items):
        items = apply_effective_quantities(items)
    quantities = {
        str(item.campaign_product_id): getattr(item, "effective_quantity", item.quantity)
        for item in items
    }
    return preview_for_campaign(campaign, [_snapshot_preview_row(item) for item in items], quantities)


def _item_price_labels(items, preview=None):
    preview_rows = {
        str(row["campaign_product"].pk): row for row in (preview or {}).get("rows", [])
    }
    for item in items:
        effective_quantity = getattr(item, "effective_quantity", item.quantity)
        unit_price = item.unit_price_cents
        if unit_price is not None:
            item.effective_line_total_cents = effective_quantity * unit_price
        else:
            item.effective_line_total_cents = item.line_total_cents
        row = preview_rows.get(str(item.campaign_product_id))
        if row is not None and not row["error"]:
            item.unit_price_label = row["unit_price_label"]
            item.line_total_label = row["line_total_label"]
        else:
            item.unit_price_label = pricing.money(unit_price)
            item.line_total_label = pricing.money(item.effective_line_total_cents)
    return items


def _snapshot_order_products(items):
    rows = []
    for item in items:
        campaign_product = item.campaign_product
        product = SimpleNamespace(
            name=item.product_name,
            category=SimpleNamespace(name=item.category_name),
            supplier=SimpleNamespace(name=item.supplier_name),
            unit=SimpleNamespace(name=item.unit_name, abbreviation=item.unit_abbreviation),
        )
        unit = product.unit
        unit_label = f"{unit.name} ({unit.abbreviation})" if unit.abbreviation else unit.name
        price_label = (
            f"{pricing.money(item.unit_price_cents)} je {unit_label}"
            if item.unit_price_cents is not None else "Preis ausstehend"
        )
        row = SimpleNamespace(
            pk=item.campaign_product_id,
            product=product,
            min_quantity=campaign_product.min_quantity,
            max_quantity=campaign_product.max_quantity,
            fixed_unit_price_cents=item.unit_price_cents,
            final_unit_price_cents=item.unit_price_cents,
            price_label=price_label,
            tiers_list=[],
            tier_labels=[],
            max_label=(
                f"Höchstens {campaign_product.max_quantity} {unit_label}"
                if campaign_product.max_quantity else ""
            ),
            min_label=(
                f"Mindestens {campaign_product.min_quantity} {unit_label}"
                if campaign_product.min_quantity > 1 else ""
            ),
        )
        rows.append(row)
    return rows
