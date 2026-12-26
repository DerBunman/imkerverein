"""Bounded, scoped read projections for supplier orders, receipts and pickup (#64/#65)."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Exists, OuterRef, Q, Subquery, Sum
from django.utils import timezone

from notifications.models import OutboxMessage
from orders import access as order_access
from orders import selectors as order_selectors
from orders.models import (
    Campaign,
    OrderShortfallCredit,
    apply_effective_quantities,
    shortfall_credited_quantities,
)

from . import access, aggregation
from .models import (
    POSITIVE_QUANTITY_MAX,
    GoodsReceipt,
    GoodsReceiptLine,
    OrderNotice,
    OrderPickupLegacy,
    OrderPickupLine,
    SupplierOrder,
    SupplierOrderCorrection,
    SupplierOrderCorrectionLine,
    SupplierOrderLine,
)

PAGE_SIZE = 25
DETAIL_PAGE_SIZE = 20
MAX_CAMPAIGN_CHOICES = 200
MAX_SUPPLIER_ORDER_LINES = 500
TERMINAL_MAIL_STATES = ("dead", "expired", "uncertain", "cancelled")


def _as_uuid(value):
    return access.as_uuid(value)


def _supplier_scope(request):
    scope = access.scopes(request)
    if scope is not None and not scope:
        raise PermissionDenied
    return scope


def _eligible_campaigns(scope):
    rows = Campaign.objects.filter(
        access.scope_filter(scope), status__in=("closed", "fulfilling"),
    ).filter(
        Q(price_mode="fixed") | Q(prices_finalized_at__isnull=False),
    ).order_by("-created_at", "-pk")
    return rows[:MAX_CAMPAIGN_CHOICES]


def eligible_campaigns(request):
    return _eligible_campaigns(_supplier_scope(request))


def _campaign_in_scope(scope, campaign_id, *, require_eligible=True):
    key = _as_uuid(campaign_id)
    if key is None:
        raise ValidationError("Ungültige Kampagnenauswahl.")
    campaign = Campaign.objects.filter(access.scope_filter(scope), pk=key).first()
    if campaign is None:
        raise PermissionDenied
    if require_eligible and not supplier_order_campaign_eligible(campaign):
        raise ValidationError(
            "Lieferantenbestellungen sind nur für geschlossene oder abwickelnde Kampagnen "
            "mit festgestellten Preisen bzw. Fixpreisen möglich.",
        )
    return campaign


def campaign_in_scope(request, campaign_id, *, require_eligible=True):
    return _campaign_in_scope(
        _supplier_scope(request), campaign_id, require_eligible=require_eligible,
    )


def supplier_order_campaign_eligible(campaign):
    if campaign.status not in {"closed", "fulfilling"}:
        return False
    return campaign.price_mode == "fixed" or campaign.prices_finalized_at is not None


def supplier_order_queryset(request, *, campaign_id="", search=""):
    scope = _supplier_scope(request)
    rows = SupplierOrder.objects.filter(
        access.scope_filter(scope, field="campaign_id"),
    ).select_related("campaign", "supplier")
    if campaign_id:
        key = _as_uuid(campaign_id)
        if key is None:
            raise ValidationError("Ungültige Kampagnenauswahl.")
        rows = rows.filter(campaign_id=key)
    if search:
        rows = rows.filter(
            Q(order_number__icontains=search)
            | Q(supplier_name__icontains=search)
            | Q(campaign__title__icontains=search),
        )
    return rows.order_by("-confirmed_at", "-pk")


def supplier_order(request, supplier_order_id):
    actor = access.actor(request)
    key = _as_uuid(supplier_order_id)
    if actor is None or key is None:
        raise PermissionDenied
    order = SupplierOrder.objects.select_related(
        "campaign", "supplier", "confirmed_by",
    ).filter(pk=key).first()
    if order is None or not access.can_manage_campaign_for(request, actor, order.campaign):
        raise PermissionDenied
    return order


def supplier_orders_for_campaign(campaign):
    """Latest version per supplier name for campaign previews."""
    rows = (
        SupplierOrder.objects.filter(campaign=campaign)
        .order_by("supplier_name", "-version")
        .distinct("supplier_name")
        .values("supplier_name", "version", "order_number", "pk")
    )
    return {row["supplier_name"]: row for row in rows}


def aggregation_preview(request, *, campaign_id="", supplier_name=""):
    """Read-only supplier grouping for the create/confirmation page."""
    scope = _supplier_scope(request)
    campaigns = list(_eligible_campaigns(scope))
    campaign = None
    rows = []
    supplier_groups = {}
    selected_lines = []
    if campaign_id:
        campaign = _campaign_in_scope(scope, campaign_id)
        projection = order_selectors.aggregation_rows(request, campaign_id=str(campaign.pk))
        rows = projection["rows"]
        for row in rows:
            line = aggregation.line_from_aggregation_row(row)
            if line["ordered_quantity"] < 1:
                continue
            group = supplier_groups.setdefault(row["supplier_name"], {
                "supplier_name": row["supplier_name"],
                "line_count": 0,
                "ordered_quantity": 0,
                "paid_quantity": 0,
                "unpaid_quantity": 0,
            })
            group["line_count"] += 1
            group["ordered_quantity"] += line["ordered_quantity"]
            group["paid_quantity"] += line["paid_quantity"]
            group["unpaid_quantity"] += line["unpaid_quantity"]
        if supplier_name:
            if supplier_name not in supplier_groups:
                raise ValidationError("Für diesen Lieferanten liegen keine bestätigten Bestellmengen vor.")
            selected_lines = aggregation.supplier_lines(rows, supplier_name)
            if len(selected_lines) > MAX_SUPPLIER_ORDER_LINES:
                raise ValidationError(
                    f"Mehr als {MAX_SUPPLIER_ORDER_LINES} Bestellpositionen. Bitte Kampagne eingrenzen.",
                )
            aggregation.validate_quantity_limits(selected_lines, POSITIVE_QUANTITY_MAX)
    elif supplier_name:
        raise ValidationError("Bitte zuerst eine Kampagne auswählen.")
    suppliers = [
        supplier_groups[name] for name in sorted(supplier_groups, key=str.casefold)
    ]
    totals = {
        "line_count": len(selected_lines),
        "ordered_quantity": sum(line["ordered_quantity"] for line in selected_lines),
        "paid_quantity": sum(line["paid_quantity"] for line in selected_lines),
        "unpaid_quantity": sum(line["unpaid_quantity"] for line in selected_lines),
    }
    latest_orders = supplier_orders_for_campaign(campaign) if campaign else {}
    for supplier in suppliers:
        supplier["latest_order"] = latest_orders.get(supplier["supplier_name"])
    for row in selected_lines:
        row["line_total"] = row["ordered_quantity"]
    return {
        "campaigns": campaigns,
        "campaign": campaign,
        "campaign_id": str(campaign.pk) if campaign else "",
        "suppliers": suppliers,
        "supplier_name": supplier_name,
        "selected_lines": selected_lines,
        "totals": totals,
        "preview_digest": aggregation.preview_digest(selected_lines) if selected_lines else "",
        "latest_orders": latest_orders,
    }


def _line_totals(order):
    correction_rows = (
        SupplierOrderCorrectionLine.objects.filter(
            correction__supplier_order=order,
        ).values("supplier_order_line_id").annotate(total=Sum("quantity_delta"))
    )
    receipt_rows = (
        GoodsReceiptLine.objects.filter(
            receipt__supplier_order=order,
        ).values("supplier_order_line_id").annotate(total=Sum("quantity_delta"))
    )
    return (
        {row["supplier_order_line_id"]: row["total"] or 0 for row in correction_rows},
        {row["supplier_order_line_id"]: row["total"] or 0 for row in receipt_rows},
    )


def line_deviation(effective_ordered, received):
    if effective_ordered <= 0 and received == 0:
        return {"key": "none", "label": "Keine Bestellmenge", "tone": "neutral"}
    if received == 0:
        return {"key": "open", "label": "Offen / Fehllieferung", "tone": "warning"}
    if received < effective_ordered:
        return {"key": "partial", "label": "Teillieferung", "tone": "warning"}
    if received == effective_ordered:
        return {"key": "complete", "label": "Vollständig geliefert", "tone": "success"}
    return {"key": "over", "label": "Überlieferung", "tone": "warning"}


def supplier_order_lines_projection(order):
    lines = list(
        SupplierOrderLine.objects.filter(supplier_order=order)
        .select_related("campaign_product")
        .order_by("product_name", "unit_name", "pk"),
    )
    if len(lines) > MAX_SUPPLIER_ORDER_LINES:
        raise ValidationError("Zu viele Bestellpositionen für die Anzeige.")
    correction_totals, receipt_totals = _line_totals(order)
    for line in lines:
        line.correction_delta = correction_totals.get(line.pk, 0)
        line.effective_ordered = line.ordered_quantity + line.correction_delta
        line.received_quantity = receipt_totals.get(line.pk, 0)
        line.open_quantity = max(line.effective_ordered - line.received_quantity, 0)
        line.over_quantity = max(line.received_quantity - line.effective_ordered, 0)
        line.deviation = line_deviation(line.effective_ordered, line.received_quantity)
    return lines


def goods_receipts(order):
    return (
        GoodsReceipt.objects.filter(supplier_order=order)
        .select_related("actor")
        .prefetch_related("lines__supplier_order_line")
        .order_by("-created_at", "-pk")
    )


def supplier_order_corrections(order):
    return (
        SupplierOrderCorrection.objects.filter(supplier_order=order)
        .select_related("actor")
        .prefetch_related("lines__supplier_order_line")
        .order_by("-created_at", "-pk")
    )


def supplier_order_audit(order):
    from .models import FulfillmentAudit

    return FulfillmentAudit.objects.filter(supplier_order=order).select_related("actor").order_by(
        "-created_at", "-id",
    )


def supplier_order_detail(request, supplier_order_id):
    order = supplier_order(request, supplier_order_id)
    lines = supplier_order_lines_projection(order)
    totals = {
        "ordered_quantity": sum(line.ordered_quantity for line in lines),
        "correction_delta": sum(line.correction_delta for line in lines),
        "effective_ordered": sum(line.effective_ordered for line in lines),
        "paid_quantity": sum(line.paid_quantity for line in lines),
        "unpaid_quantity": sum(line.unpaid_quantity for line in lines),
        "received_quantity": sum(line.received_quantity for line in lines),
        "open_quantity": sum(line.open_quantity for line in lines),
        "over_quantity": sum(line.over_quantity for line in lines),
        "deviation_count": sum(1 for line in lines if line.deviation["key"] in {"open", "partial", "over"}),
    }
    return {
        "supplier_order": order,
        "lines": lines,
        "totals": totals,
        "receipts": goods_receipts(order),
        "corrections": supplier_order_corrections(order),
        "audit_queryset": supplier_order_audit(order),
    }


# --- Order pickup projections -------------------------------------------------


def order_pickup_totals(order):
    return {
        row["order_item_id"]: row["total"] or 0
        for row in OrderPickupLine.objects.filter(pickup__order=order).values(
            "order_item_id",
        ).annotate(total=Sum("quantity_delta"))
    }


def _legacy_pickup_marker(order):
    try:
        return order.legacy_pickup
    except OrderPickupLegacy.DoesNotExist:
        return None


def _pickup_display(order, legacy_marker, partial, *, all_full=False, any_credited=False):
    if order.status == "fulfilled":
        if order.pickup_status == "shortfall":
            return "Fehlmenge ausgeglichen", "shortfall", "success"
        if legacy_marker is not None:
            return "Abholung vor #65 dokumentiert", "legacy", "success"
        return "Vollständig abgeholt", "complete", "success"
    if order.status == "confirmed" and all_full and any_credited:
        return "Fehlmenge gutgeschrieben – Abschluss ausstehend", "shortfall_pending", "warning"
    if partial:
        return "Teilweise abgeholt – offen", "partial", "warning"
    if order.status == "confirmed" and order.pickup_status == "ready":
        return "Abholbereit – noch offen", "ready", "warning"
    if order.status == "cancelled":
        return "Storniert", "cancelled", "neutral"
    return order.get_pickup_status_display(), order.pickup_status, "neutral"


def decorate_order_items(order, items, credits=None):
    """Attach Soll/Ist/open quantities and partial-pickup display to order items."""
    items = list(items)
    if not all(hasattr(item, "effective_quantity") for item in items):
        items = apply_effective_quantities(items)
    totals = order_pickup_totals(order)
    legacy_marker = _legacy_pickup_marker(order)
    credit_rows = (
        list(OrderShortfallCredit.objects.filter(order=order)) if credits is None else list(credits)
    )
    credited_totals = shortfall_credited_quantities(credit_rows)
    any_picked = False
    all_full = bool(items)
    for item in items:
        effective = getattr(item, "effective_quantity", item.quantity)
        baseline = effective if legacy_marker is not None else 0
        picked = totals.get(item.pk, 0) + baseline
        credited = credited_totals.get(str(item.campaign_product_id), 0)
        expected = max(effective - credited, 0)
        item.picked_quantity = picked
        item.credited_quantity = credited
        item.open_quantity = max(effective - picked - credited, 0)
        item.over_quantity = max(picked - expected, 0)
        if picked > 0:
            any_picked = True
        if picked + credited < effective:
            all_full = False
    cancelled = order.status == "cancelled"
    if cancelled:
        for item in items:
            item.open_quantity = 0
    partial = (
        order.status == "confirmed"
        and order.pickup_status == "ready"
        and (any_picked or any(item.credited_quantity for item in items))
        and not all_full
    )
    pickup_label, pickup_key, pickup_tone = _pickup_display(
        order, legacy_marker, partial, all_full=all_full,
        any_credited=any(item.credited_quantity for item in items),
    )
    return {
        "items": items,
        "total_ordered": sum(getattr(item, "effective_quantity", item.quantity) for item in items),
        "total_picked": sum(item.picked_quantity for item in items),
        "total_credited": sum(item.credited_quantity for item in items),
        "total_open": sum(item.open_quantity for item in items) if not cancelled else 0,
        "total_over": sum(item.over_quantity for item in items),
        "partial": partial,
        "pickup_label": pickup_label,
        "pickup_key": pickup_key,
        "pickup_tone": pickup_tone,
        "legacy_pickup": legacy_marker is not None,
        "legacy_pickup_note": legacy_marker.note if legacy_marker is not None else "",
    }


def pickup_history(order):
    from .models import OrderPickup

    return (
        OrderPickup.objects.filter(order=order)
        .select_related("actor")
        .prefetch_related("lines__order_item")
        .order_by("-created_at", "-pk")
    )


def _notice_job_annotations(queryset):
    state = OutboxMessage.objects.filter(pk=OuterRef("mail_event")).values("state")[:1]
    error = OutboxMessage.objects.filter(pk=OuterRef("mail_event")).values("error_code")[:1]
    expires = OutboxMessage.objects.filter(pk=OuterRef("mail_event")).values("expires_at")[:1]
    return queryset.annotate(
        job_state=Subquery(state), job_error=Subquery(error), job_expires_at=Subquery(expires),
    )


def notice_for_order(order):
    notice = _notice_job_annotations(OrderNotice.objects.filter(order=order)).first()
    if notice is not None:
        notice.order = order
    return notice


def _notice_open_task(notice, order):
    if notice.state != "pending" or order is None:
        return False
    if order.status != "confirmed" or order.pickup_status != "ready":
        return False
    if notice.mail_event is None or notice.mail_state in TERMINAL_MAIL_STATES:
        return True
    job_state = getattr(notice, "job_state", None) or ""
    if job_state in TERMINAL_MAIL_STATES:
        return True
    expires = getattr(notice, "job_expires_at", None)
    return bool(job_state == "pending" and expires is not None and expires <= timezone.now())


def _pending_notice_task_state(notice):
    job_state = getattr(notice, "job_state", None) or ""
    expires = getattr(notice, "job_expires_at", None)
    if notice.mail_event is None:
        return ("manual", "Manuelle Bestellwart-Aufgabe offen", "warning", True)
    if job_state == "uncertain" or notice.mail_state == "uncertain":
        return ("uncertain", "Mailversand unklar – manuelle Aufgabe offen", "warning", True)
    if (
        (job_state == "pending" and expires is not None and expires <= timezone.now())
        or job_state == "expired" or notice.mail_state == "expired"
    ):
        return ("expired", "Mailauftrag abgelaufen – manuelle Aufgabe offen", "warning", True)
    return ("not_delivered", "Mail nicht zugestellt – manuelle Aufgabe offen", "warning", True)


def _passive_notice_state(notice):
    job_state = getattr(notice, "job_state", None) or ""
    if job_state == "sent" or notice.mail_state == "sent":
        return ("sent", "Mail angenommen (keine Zustellbestätigung)", "success", False)
    if job_state in {"sending", "pending"}:
        labels = {
            "sending": ("Mailauftrag in Bearbeitung", "neutral"),
            "pending": ("Mailauftrag wartend", "neutral"),
        }
        label, tone = labels[job_state]
        return (job_state, label, tone, False)
    return ("unknown", "Versandstatus unbekannt", "neutral", False)


def notice_status(notice, order=None):
    if notice is None:
        state = ("none", "Keine Abholbenachrichtigung", "neutral", False)
    else:
        order = order or getattr(notice, "order", None)
        if order is not None and order.status == "cancelled":
            state = ("cancelled", "Bestellung storniert – keine Abholmitteilung", "neutral", False)
        elif order is not None and order.status == "fulfilled":
            done_label = (
                "Fehlmenge ausgeglichen – Mitteilung beendet"
                if order.pickup_status == "shortfall"
                else "Abholung erfolgt – Mitteilung beendet"
            )
            open_label = (
                "Fehlmenge ausgeglichen – keine offene Aufgabe"
                if order.pickup_status == "shortfall"
                else "Abholung erfolgt – keine offene Aufgabe"
            )
            if notice.state == "done":
                state = ("done", done_label, "success", False)
            else:
                state = ("fulfilled", open_label, "success", False)
        elif notice.state == "done":
            if (
                notice.close_reason in {"pickup_completed", "order_cancelled", "shortfall"}
                and order is not None and order.status == "confirmed"
            ):
                state = (
                    "reopened",
                    "Abholung wieder geöffnet – frühere Mitteilung beendet, keine neue Benachrichtigung",
                    "warning", False,
                )
            else:
                state = ("done", "Manuell dokumentiert", "success", False)
        elif _notice_open_task(notice, order):
            state = _pending_notice_task_state(notice)
        else:
            state = _passive_notice_state(notice)
    key, label, tone, actionable = state
    return {"key": key, "label": label, "tone": tone, "actionable": actionable}


def manual_notice_status(notice):
    if notice.mail_event is None:
        return {"key": "manual", "label": "Keine elektronische Zustellung – manuell informieren",
                "tone": "warning"}
    job_state = getattr(notice, "job_state", None) or ""
    state_value = job_state or notice.mail_state
    if state_value == "uncertain":
        return {"key": "uncertain", "label": "Mailversand unklar – Zustellung prüfen",
                "tone": "warning"}
    expires = getattr(notice, "job_expires_at", None)
    if job_state == "pending" and expires is not None and expires <= timezone.now():
        return {"key": "expired", "label": "Mailauftrag abgelaufen – manuell informieren",
                "tone": "warning"}
    if state_value in {"dead", "expired", "cancelled"} or notice.mail_state in {"dead", "expired", "cancelled"}:
        return {"key": "not_delivered", "label": "Mail nicht zugestellt – manuell informieren",
                "tone": "warning"}
    return {"key": "manual", "label": "Manuelle Bestellwart-Aufgabe offen", "tone": "warning"}


# --- Manual notice tasks ------------------------------------------------------


def manual_order_notices():
    terminal = TERMINAL_MAIL_STATES
    now = timezone.now()
    manual_job = OutboxMessage.objects.filter(
        Q(state__in=terminal) | Q(state="pending", expires_at__lte=now),
        kind="order_pickup_ready", pk=OuterRef("mail_event"),
    )
    return (
        OrderNotice.objects.filter(
            state="pending", order__status="confirmed", order__pickup_status="ready",
        )
        .filter(
            Q(mail_event__isnull=True) | Q(mail_state__in=terminal) | Exists(manual_job),
        )
    )


def _visible_notice_scope(request):
    actor = access.actor(request)
    if actor is None:
        raise PermissionDenied
    scope = access.object_scopes_for(request, actor)
    if scope is not None and not scope:
        raise PermissionDenied
    member_scopes = access.member_scope_projection(request)
    if not access.member_scope_has_any(member_scopes):
        raise PermissionDenied
    return actor, scope, access.visible_members(member_scopes)


def visible_manual_notices(request):
    actor, scope, members = _visible_notice_scope(request)
    return (
        _notice_job_annotations(manual_order_notices())
        .filter(order__campaign__in=Campaign.objects.filter(access.scope_filter(scope)),
                order__member__in=members)
        .select_related("order", "order__campaign", "order__member")
        .order_by("created_at", "pk")
    )


def pending_manual_notice_count(
    request, *, known_grant=False, scopes=None, scopes_resolved=False, member_scopes=None,
):
    if request.method in {"GET", "HEAD"} and not known_grant and not order_access.has_any_grant(request):
        return 0
    if not scopes_resolved:
        actor = access.actor(request)
        if actor is None:
            return 0
        scope = access.object_scopes_for(request, actor)
    else:
        scope = scopes
    if scope is not None and not scope:
        return 0
    if member_scopes is None:
        member_scopes = access.member_scope_projection(request)
    if not access.member_scope_has_any(member_scopes):
        return 0
    members = access.visible_members(member_scopes)
    return manual_order_notices().filter(
        order__campaign__in=Campaign.objects.filter(access.scope_filter(scope)),
        order__member__in=members,
    ).count()


def manual_notice(request, notice_id):
    actor, scope, members = _visible_notice_scope(request)
    key = _as_uuid(notice_id)
    if key is None:
        raise PermissionDenied
    notice = (
        OrderNotice.objects.select_related("order", "order__campaign", "order__member")
        .filter(pk=key, order__member__in=members,
                order__campaign__in=Campaign.objects.filter(access.scope_filter(scope)))
        .first()
    )
    if notice is None:
        raise PermissionDenied
    return notice


def supplier_order_export_scope(request, supplier_order_id):
    order = supplier_order(request, supplier_order_id)
    lines = supplier_order_lines_projection(order)
    if len(lines) > MAX_SUPPLIER_ORDER_LINES:
        raise ValidationError("Zu viele Positionen für den Export.")
    return order, lines
