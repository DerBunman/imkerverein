"""Synthetic fixtures for collective-order integration tests (#53-#57)."""
from datetime import timedelta

from django.test import Client, RequestFactory
from django.utils import timezone

from accounts.models import DirectPermissionGrant, User
from accounts.permissions import PermissionCode
from members.models import (
    Member,
    Membership,
    MembershipStatusPeriod,
    MembershipType,
    MembershipTypeVersion,
)
from orders import services
from orders.models import Campaign

ORDERS_MANAGE = PermissionCode.ORDERS_MANAGE
MEMBERS_READ = PermissionCode.MEMBERS_READ
MEMBERS_MANAGE = PermissionCode.MEMBERS_MANAGE


def request_for(user, client, *, method="post", path="/"):
    request = getattr(RequestFactory(), method)(path)
    request.user = user
    request.session = client.session
    return request


def order_preview_token(campaign, member, quantities, source="member"):
    return services.issue_order_preview_token(campaign, member, source, quantities)


def finalization_preview_token(request, campaign):
    return services.finalize_campaign_preview(
        request, campaign.pk, campaign.revision,
    )["preview_token"]


def amendment_preview_token(request, order, quantities, *, admin=False, expected=None):
    return services.order_amendment_preview(
        request, order.pk,
        order.revision if expected is None else expected,
        quantities, admin=admin,
    )["preview_token"]


def advance_to_fulfilling(request, campaign):
    campaign.refresh_from_db()
    if campaign.status == "open":
        services.close_campaign(request, campaign.pk, campaign.revision)
        campaign.refresh_from_db()
    if campaign.status == "closed":
        services.start_fulfilling(request, campaign.pk, campaign.revision)
        campaign.refresh_from_db()
    return campaign


def shortfall_preview_token(
    request, order, quantities, submission_id, reason,
    *, reference="Lieferschein synthetisch", confirmed=True,
):
    return services.shortfall_credit_preview(
        request, order.pk, order.revision, quantities, submission_id, reason,
        short_delivery_reference=reference,
        final_short_delivery_confirmed=confirmed,
    )["release_token"]


def ensure_types():
    for key, name in (
        ("ORDINARY", "Ordentliches Mitglied"),
        ("PASSIVE", "Passives Mitglied"),
        ("HONORARY", "Ehrenmitglied mit Bienen"),
        ("HONORARY_NO_BEES", "Ehrenmitglied ohne Bienen"),
    ):
        MembershipType.objects.get_or_create(key=key, defaults={"name": name})


def approve_orders(kind_key, eligible, *, actor, valid_from=None):
    ensure_types()
    kind = MembershipType.objects.get(key=kind_key)
    today = valid_from or timezone.localdate()
    existing = MembershipTypeVersion.objects.filter(
        membership_type=kind, approved_at__isnull=False, superseded=False,
        valid_until__isnull=True,
    ).first()
    if existing is not None:
        existing.collective_orders_eligible = eligible
        existing.save(update_fields=["collective_orders_eligible"])
        return existing
    return MembershipTypeVersion.objects.create(
        membership_type=kind, collective_orders_eligible=eligible,
        valid_from=today, approved_at=timezone.now(), approved_by=actor,
    )

def make_member(name, **options):
    allowed = {"codes", "scope", "online", "active", "kind_key", "rights_suspended"}
    if not set(options) <= allowed:
        raise TypeError("Unbekannte Mitgliedsoption.")
    codes = options.get("codes", ())
    scope = options.get("scope")
    online = options.get("online", True)
    active = options.get("active", True)
    kind_key = options.get("kind_key", "ORDINARY")
    ensure_types()
    user = User.objects.create_user(f"{name}@example.invalid", password="Synthetic orders passphrase 39!")
    member = Member.objects.create(
        member_number=f"IV-{name}", given_names="Demo", family_name=name,
        user=user if online else None, contact_email=user.email if online else "",
        rights_suspended=options.get("rights_suspended", False),
    )
    day = timezone.localdate()
    kind = MembershipType.objects.get(key=kind_key)
    Membership.objects.create(member=member, membership_type=kind, valid_from=day, recorded_by=user)
    MembershipStatusPeriod.objects.create(
        member=member, status="active" if active else "ended", valid_from=day, recorded_by=user,
    )
    for code in codes:
        DirectPermissionGrant.objects.create(
            user=user, permission=code,
            **({"scope_resource": scope[0], "scope_id": scope[1]} if scope else {}),
        )
    client = Client()
    client.force_login(user)
    return user, member, client


def make_member_for_existing_user(user, name, *, active=True, kind_key="ORDINARY"):
    ensure_types()
    member = Member.objects.create(
        member_number=f"IV-{name}", given_names="Demo", family_name=name,
        user=user, contact_email=user.email,
    )
    day = timezone.localdate()
    kind = MembershipType.objects.get(key=kind_key)
    Membership.objects.create(member=member, membership_type=kind, valid_from=day, recorded_by=user)
    MembershipStatusPeriod.objects.create(
        member=member, status="active" if active else "ended", valid_from=day, recorded_by=user,
    )
    return member


def make_catalog(admin, client, *, suffix=""):
    request = request_for(admin, client)
    category = services.create_catalog(request, "category", {
        "name": f"Futter{suffix}", "description": "Synthetische Kategorie", "is_active": True,
    })
    unit = services.create_catalog(request, "unit", {
        "name": f"Sack{suffix}", "abbreviation": "Sck", "is_active": True,
    })
    supplier = services.create_catalog(request, "supplier", {
        "name": f"Lieferant{suffix}", "note": "Synthetischer Lieferant", "is_active": True,
    })
    product = services.create_catalog(request, "product", {
        "name": f"Winterfutter{suffix}", "description": "Synthetisches Produkt",
        "category": category, "unit": unit, "supplier": supplier, "is_active": True,
    })
    return category, unit, supplier, product


CAMPAIGN_OPTIONS = {
    "title": "Testkampagne",
    "price_mode": "fixed",
    "product": None,
    "fixed_price_cents": 1250,
    "tiers": ((1, 1250),),
    "min_quantity": 1,
    "max_quantity": None,
    "visibility": "members",
    "publish": True,
    "opens_at": None,
    "closes_at": None,
    "due_mode": "fixed_date",
    "due_on": None,
    "due_days": None,
    "suffix": "",
}


def make_campaign(admin, client, **options):
    if not set(options) <= set(CAMPAIGN_OPTIONS):
        raise TypeError("Unbekannte Kampagnenoption.")
    values = {**CAMPAIGN_OPTIONS, **options}
    ensure_types()
    request = request_for(admin, client)
    now = timezone.now()
    opens = values["opens_at"] or now - timedelta(days=1)
    closes = values["closes_at"] or now + timedelta(days=10)
    due_on = values["due_on"]
    due_days = values["due_days"]
    if values["due_mode"] == "fixed_date":
        due_on = due_on or (timezone.localdate() + timedelta(days=20))
        due_days = None
    else:
        due_on = None
        due_days = due_days or 14
    data = {
        "title": values["title"], "description": "Synthetische Bestellkampagne",
        "visibility": values["visibility"], "price_mode": values["price_mode"],
        "order_opens_at": opens, "order_closes_at": closes,
        "payment_due_mode": values["due_mode"], "payment_due_on": due_on,
        "payment_due_days": due_days,
    }
    campaign = services.create_campaign(request, data)
    product = values["product"]
    if product is None:
        _, _, _, product = make_catalog(
            admin, client, suffix=f"-{campaign.pk.hex[:6]}{values['suffix']}",
        )
    campaign = Campaign.objects.get(pk=campaign.pk)
    fixed = values["price_mode"] == "fixed"
    product_data = {
        "product": product,
        "fixed_unit_price_cents": values["fixed_price_cents"] if fixed else None,
        "min_quantity": values["min_quantity"], "max_quantity": values["max_quantity"],
        "position": 0, "tiers": [] if fixed else list(values["tiers"]),
    }
    services.add_campaign_product(request, campaign.pk, campaign.revision, product_data)
    campaign.refresh_from_db()
    if values["publish"]:
        services.publish_campaign(request, campaign.pk, campaign.revision)
        campaign.refresh_from_db()
    return campaign
