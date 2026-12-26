"""Synthetic fixtures for supplier ordering, receipts and pickup tests (#64/#65)."""
from datetime import timedelta
from uuid import uuid4

from django.utils import timezone

from accounts.models import Invitation
from fulfillment import selectors as fulfillment_selectors
from fulfillment import services as fulfillment_services
from members.models import MembershipType
from orders import services as order_services
from orders.models import CampaignProduct
from payments import ledger

from .helpers import account
from .orders_helpers import (
    MEMBERS_MANAGE,
    MEMBERS_READ,
    ORDERS_MANAGE,
    approve_orders,
    make_member,
    request_for,
)


def verify_email(user):
    now = timezone.now()
    Invitation.objects.create(
        email=user.email, token_digest=uuid4().hex + uuid4().hex,
        created_at=now - timedelta(minutes=1), expires_at=now + timedelta(days=1),
        accepted_at=now, accepted_user=user,
    )


def setup_manager(name="fulfillment-manager", *extra_codes):
    manager, client = account(name, ORDERS_MANAGE, MEMBERS_READ, MEMBERS_MANAGE, *extra_codes)
    approve_orders("ORDINARY", True, actor=manager)
    return manager, client, request_for(manager, client)


def new_product(manager, client, *, label, supplier_name=None):
    request = request_for(manager, client)
    category = order_services.create_catalog(request, "category", {
        "name": f"Kategorie {label}", "description": "Synthetisch", "is_active": True,
    })
    unit = order_services.create_catalog(request, "unit", {
        "name": f"Einheit {label}", "abbreviation": "EH", "is_active": True,
    })
    supplier = order_services.create_catalog(request, "supplier", {
        "name": supplier_name or f"Lieferant {label}", "note": "Synthetisch", "is_active": True,
    })
    product = order_services.create_catalog(request, "product", {
        "name": f"Produkt {label}", "description": "Synthetisch",
        "category": category, "unit": unit, "supplier": supplier, "is_active": True,
    })
    return category, unit, supplier, product


def _options(options, allowed):
    if not set(options) <= set(allowed):
        raise TypeError("Unbekannte Testoption.")
    return options


def make_supplier_campaign(manager, client, **options):
    options = _options(options, ("title", "products", "price_mode", "close", "start_fulfilling", "tiers"))
    title = options.get("title", "Abwicklungskampagne")
    products = options.get("products", ())
    price_mode = options.get("price_mode", "fixed")
    close = options.get("close", False)
    start_fulfilling = options.get("start_fulfilling", False)
    tiers = options.get("tiers", ((1, 500),))
    request = request_for(manager, client)
    now = timezone.now()
    campaign = order_services.create_campaign(request, {
        "title": title, "description": "Synthetische Abwicklung",
        "visibility": "members", "price_mode": price_mode,
        "order_opens_at": now - timedelta(hours=1), "order_closes_at": now + timedelta(days=5),
        "payment_due_mode": "days_after_confirmation", "payment_due_on": None,
        "payment_due_days": 14,
    })
    for position, spec in enumerate(products):
        campaign.refresh_from_db()
        product = spec["product"]
        order_services.add_campaign_product(request, campaign.pk, campaign.revision, {
            "product": product,
            "fixed_unit_price_cents": spec.get("price", 500) if price_mode == "fixed" else None,
            "min_quantity": spec.get("min_quantity", 1),
            "max_quantity": spec.get("max_quantity", 50),
            "position": position,
            "tiers": [] if price_mode == "fixed" else list(spec.get("tiers") or tiers),
        })
    campaign.refresh_from_db()
    order_services.publish_campaign(request, campaign.pk, campaign.revision)
    campaign.refresh_from_db()
    if close:
        order_services.close_campaign(request, campaign.pk, campaign.revision)
        campaign.refresh_from_db()
    if start_fulfilling:
        order_services.start_fulfilling(request, campaign.pk, campaign.revision)
        campaign.refresh_from_db()
    return campaign


def close_campaign(manager, client, campaign, *, start_fulfilling=False):
    request = request_for(manager, client)
    campaign.refresh_from_db()
    if campaign.status == "open":
        order_services.close_campaign(request, campaign.pk, campaign.revision)
        campaign.refresh_from_db()
    if start_fulfilling and campaign.status == "closed":
        if campaign.price_mode == "variable" and campaign.prices_finalized_at is None:
            preview = order_services.finalize_campaign_preview(request, campaign.pk, campaign.revision)
            order_services.finalize_campaign_prices(
                request, campaign.pk, campaign.revision,
                preview_token=preview["preview_token"],
            )
            campaign.refresh_from_db()
        order_services.start_fulfilling(request, campaign.pk, campaign.revision)
        campaign.refresh_from_db()
    return campaign


def campaign_product(campaign, product):
    return CampaignProduct.objects.get(campaign=campaign, product=product)


def place_order(member_user, member_client, campaign, quantities):
    token = ""
    if campaign.price_mode == "variable":
        from members.models import Member

        member = Member.objects.filter(user=member_user).first()
        token = order_services.issue_order_preview_token(campaign, member, "member", quantities)
    return order_services.create_own_order(
        request_for(member_user, member_client), campaign.pk, quantities, submission_id=uuid4(),
        preview_token=token,
    )


def pay_order(manager, order, member, *, reference=None, amount_cents=None):
    amount = amount_cents if amount_cents is not None else order.total_cents
    reference = reference or f"pay-{uuid4().hex[:10]}"
    payment = ledger.record_manual_payment(
        member=member, source="synthetic", reference=reference, amount_cents=amount,
        method="bank", reason="Synthetische Zahlung", actor=manager,
    )
    ledger.allocate(
        payment=payment, receivable=order.payment_receivable, source="synthetic",
        reference=f"alloc-{reference}", amount_cents=amount, reason="Synthetische Zuordnung",
        actor=manager,
    )
    return payment


def supplier_preview(manager, client, campaign, supplier_name):
    return fulfillment_selectors.aggregation_preview(
        request_for(manager, client, method="get"),
        campaign_id=str(campaign.pk), supplier_name=supplier_name,
    )


def create_supplier_order(manager, client, campaign, supplier_name, **options):
    options = _options(options, ("submission_id", "reason"))
    campaign.refresh_from_db()
    preview = supplier_preview(manager, client, campaign, supplier_name)
    return fulfillment_services.create_supplier_order(
        request_for(manager, client), campaign.pk, supplier_name,
        submission_id=options.get("submission_id") or uuid4(),
        reason=options.get("reason", ""),
        preview_digest=preview["preview_digest"],
        expected_campaign_revision=campaign.revision,
    )


def fixed_order_scenario(manager, client, *, title, label, **options):
    options = _options(options, ("quantity", "price"))
    quantity = options.get("quantity", 1)
    price = options.get("price", 500)
    category, unit, supplier, product = new_product(manager, client, label=label)
    campaign = make_supplier_campaign(
        manager, client, title=title,
        products=[{"product": product, "price": price, "max_quantity": 50}],
    )
    member_user, member, member_client = make_member(f"{label}-member")
    row = campaign_product(campaign, product)
    order = place_order(member_user, member_client, campaign, {str(row.pk): quantity})
    close_campaign(manager, client, campaign)
    return {
        "category": category, "unit": unit, "supplier": supplier, "product": product,
        "campaign": campaign, "row": row, "member_user": member_user, "member": member,
        "member_client": member_client, "order": order,
    }


def mark_ready(manager, client, order):
    request = request_for(manager, client)
    order.refresh_from_db()
    return order_services.mark_pickup_ready(request, order.pk, order.revision)


def record_receipt(manager, client, supplier_order, entries, **options):
    options = _options(options, ("note", "submission_id"))
    return fulfillment_services.record_goods_receipt(
        request_for(manager, client), supplier_order.pk, entries,
        note=options.get("note", ""), submission_id=options.get("submission_id") or uuid4(),
    )


def correct_receipt(manager, client, supplier_order, entries, **options):
    options = _options(options, ("reason", "submission_id"))
    return fulfillment_services.correct_goods_receipt(
        request_for(manager, client), supplier_order.pk, entries,
        reason=options.get("reason", "Korrektur"),
        submission_id=options.get("submission_id") or uuid4(),
    )


def correct_supplier_order(manager, client, supplier_order, entries, **options):
    options = _options(options, ("reason", "submission_id"))
    return fulfillment_services.correct_supplier_order(
        request_for(manager, client), supplier_order.pk, entries,
        reason=options.get("reason", "Korrektur"),
        submission_id=options.get("submission_id") or uuid4(),
    )


def record_pickup(manager, client, order, quantities, **options):
    options = _options(options, ("note", "submission_id", "expected"))
    if not options.get("submission_id"):
        raise ValueError("record_pickup requires an explicit submission_id.")
    order.refresh_from_db()
    return fulfillment_services.record_pickup(
        request_for(manager, client), order.pk,
        order.revision if options.get("expected") is None else options["expected"],
        quantities, note=options.get("note", ""),
        submission_id=options["submission_id"],
    )


def correct_pickup(manager, client, order, deltas, **options):
    options = _options(options, ("reason", "submission_id", "expected"))
    if not options.get("submission_id"):
        raise ValueError("correct_pickup requires an explicit submission_id.")
    order.refresh_from_db()
    return fulfillment_services.correct_pickup(
        request_for(manager, client), order.pk,
        order.revision if options.get("expected") is None else options["expected"],
        deltas, reason=options.get("reason", "Korrektur"),
        submission_id=options["submission_id"],
    )


def ensure_type(key="ORDINARY"):
    return MembershipType.objects.get_or_create(
        key=key, defaults={"name": "Ordentliche Mitglieder"},
    )[0]
