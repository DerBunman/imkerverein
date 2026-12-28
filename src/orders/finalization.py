"""Read-side finalization previews and price finalization for collective orders.

The preview, CSV and price finalization flow writes one consistent snapshot
token, keeps the existing locks/guards and transactional boundaries, and keeps
the legacy facade seams for the ``orders.services.FINALIZATION_*`` constants
and ``orders.services._finalization_products`` effective through the facade.
"""
import csv
import hashlib
import io
import json
import math
from contextlib import contextmanager

from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.db.models import F, IntegerField, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from accounts import mfa
from members.models import Member

from . import access, pricing, selectors
from .models import Campaign, CampaignProduct, Order, OrderItem, OrderItemCorrection
from .services_common import (
    _audit,
    _calculate_due,
    _confirm_reserved_order,
    _lock_actor,
    _uuid,
)


def _service_module():
    """Resolve legacy patch seams on the stable ``orders.services`` facade."""
    from . import services
    return services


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
            order__status__in=_service_module().FINALIZATION_ACTIVE_STATUSES,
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


def _finalization_order_digest_bytes(row):
    """Canonical newline-terminated byte payload for one finalized order digest row."""
    payload = json.dumps(
        [row["order_id"], row["member_id"], row["total_cents"], row["due_on"].isoformat()],
        separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")
    return payload + b"\n"


def _finalization_orders_digest(campaign, price_map, due_on):
    digest = hashlib.sha256()
    count = 0
    total_receivable = 0
    for row in _iter_finalization_full_rows(campaign, price_map, due_on):
        digest.update(_finalization_order_digest_bytes(row))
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
        page_size = _service_module().FINALIZATION_PREVIEW_ORDER_LIMIT
    active_orders = list(
        Order.objects.filter(
            campaign=campaign, status__in=_service_module().FINALIZATION_ACTIVE_STATUSES,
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
        if pending_member_ids:
            members = {
                member.pk: member for member in Member.objects.select_for_update().filter(
                    pk__in=pending_member_ids,
                ).order_by("pk")
            }
            for order in pending_orders:
                order.member = members[order.member_id]
        _finalization_member_access(request, pending_member_ids)
    else:
        pending_member_ids = set(pending_base.values_list("member_id", flat=True).distinct())
        _finalization_member_access(request, pending_member_ids)

    rows, product_rows, price_map = _service_module()._finalization_products(
        campaign, lock=lock,
    )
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
    return signing.dumps(
        data["snapshot"], salt=_service_module().FINALIZATION_PREVIEW_SALT, compress=True,
    )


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
        max_rows = _service_module().FINALIZATION_CSV_MAX_ROWS
        max_bytes = _service_module().FINALIZATION_CSV_MAX_BYTES
        for row in _iter_finalization_full_rows(campaign, price_map, due_on):
            count += 1
            if count > max_rows:
                raise ValidationError(
                    f"Die CSV-Vorschau überschreitet die zulässige Zeilenzahl "
                    f"({max_rows}). Bitte Kampagne eingrenzen.",
                )
            digest.update(_finalization_order_digest_bytes(row))
            total_receivable += row["total_cents"]
            writer.writerow([
                import_csv.spreadsheet_safe_cell(row["order_number"]),
                import_csv.spreadsheet_safe_cell(row["member_name"]),
                import_csv.spreadsheet_safe_cell(row["total_label"]),
                import_csv.spreadsheet_safe_cell(row["due_on_label"]),
                import_csv.spreadsheet_safe_cell(campaign.title),
                import_csv.spreadsheet_safe_cell(str(campaign.revision)),
            ])
            if buffer.tell() > max_bytes:
                raise ValidationError(
                    f"Die CSV-Vorschau ist größer als {max_bytes // 1024} KiB. "
                    "Bitte Kampagne eingrenzen.",
                )
        content = buffer.getvalue().encode("utf-8-sig")
        if len(content) > max_bytes:
            raise ValidationError(
                f"Die CSV-Vorschau ist größer als {max_bytes // 1024} KiB. "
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
        service_module = _service_module()
        submitted = signing.loads(
            token, salt=service_module.FINALIZATION_PREVIEW_SALT,
            max_age=service_module.FINALIZATION_PREVIEW_MAX_AGE,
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
    if not access.can_manage_campaign_for(request, actor, campaign):
        raise PermissionDenied
    _finalization_member_access(request, {order.member_id for order in data["pending_orders"]})
    mfa.require_recent(request, actor)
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
