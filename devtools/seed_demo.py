"""Idempotent synthetic demo seed for the isolated local development stack.

The script refuses any other environment. It reads declarative data from
``devtools/demo-data.json`` and credentials (password and TOTP secrets) only
from the ``DEMO_SEED_CREDENTIALS`` environment variable or a credentials file
passed explicitly. Secrets are never stored in this repository.
"""
import argparse
import json
import os
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

import django

BASE_DIR = Path(__file__).resolve().parent
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings_dev")
django.setup()

from django.conf import settings  # noqa: E402
from django.contrib.auth import HASH_SESSION_KEY  # noqa: E402
from django.contrib.sessions.backends.db import SessionStore  # noqa: E402
from django.core.exceptions import ValidationError  # noqa: E402
from django.core.files.uploadedfile import SimpleUploadedFile  # noqa: E402
from django.test import RequestFactory  # noqa: E402
from django.utils import timezone  # noqa: E402

from accounts import invitations, mfa, role_admin  # noqa: E402
from accounts.models import (  # noqa: E402
    DirectPermissionGrant,
    MFADevice,
    Role,
    RoleAdministration,
    RoleAssignment,
    RoleControl,
    User,
)
from accounts.permissions import CATALOG  # noqa: E402
from equipment import services as equipment_services  # noqa: E402
from equipment.models import EquipmentAsset, EquipmentType, Loan, Reservation  # noqa: E402
from events import services as event_services  # noqa: E402
from events.models import Event  # noqa: E402
from members import (  # noqa: E402
    colonies,
    member_admin,
    member_invites,
    protected_documents,
    public_profiles,
    type_admin,
)
from members.models import (  # noqa: E402
    ColonyReportingYear,
    Member,
    MemberInvitation,
    MembershipType,
    ProtectedDocument,
)
from orders import services as order_services  # noqa: E402
from orders.models import (  # noqa: E402
    Campaign,
    CampaignProduct,
    Order,
    Product,
    ProductCategory,
    Supplier,
    Unit,
)
from website import club_identity, cms, legal_drafts, media  # noqa: E402
from website.models import Document, MediaAsset  # noqa: E402

BERLIN = ZoneInfo("Europe/Berlin")
ADMIN_EMAIL = "kassandra.system@example.invalid"


def require_local_development():
    """Replicate the strict local-only guard from devtools/seed.py."""
    db = settings.DATABASES["default"]
    if (
        settings.SETTINGS_MODULE != "config.settings_dev"
        or os.environ.get("IMKERVEREIN_LOCAL_DEVELOPMENT") != "1"
        or not settings.DEBUG
        or db["HOST"] != "db"
        or db["NAME"] != "imkerverein_dev"
        or db["USER"] != "imkerverein_dev"
    ):
        raise SystemExit("Demo seeding refused outside the isolated local development stack.")


def load_credentials(path=None):
    raw = os.environ.get("DEMO_SEED_CREDENTIALS")
    if not raw and path:
        raw = Path(path).read_text(encoding="utf-8")
    if not raw:
        raise SystemExit(
            "DEMO_SEED_CREDENTIALS is required (JSON with password and mfa secrets); "
            "read it from local-data/demo-credentials.json.",
        )
    data = json.loads(raw)
    if not isinstance(data.get("password"), str) or not data["password"]:
        raise SystemExit("Credentials must contain a non-empty password.")
    if not isinstance(data.get("mfa"), dict):
        raise SystemExit("Credentials must contain an mfa object.")
    return data


def load_data(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SystemExit("Demo data must be a JSON object.")
    return data


def synthetic_request(user, *, method="post"):
    """Build a request carrying the user's real session auth hash and MFA marker."""
    request = getattr(RequestFactory(), method)(f"/seed/{method}/")
    request.user = user
    session = SessionStore()
    session[HASH_SESSION_KEY] = user.get_session_auth_hash()
    session[mfa.MARKER] = {
        "user": user.pk,
        "epoch": user.mfa_epoch,
        "at": int(timezone.now().timestamp()),
    }
    session.save()
    request.session = session
    return request


def ensure_user(email, password, *, first_name="", last_name=""):
    email = User.objects.normalize_email(email)
    user = User.objects.filter(email__iexact=email).first()
    created = False
    if user is None:
        user = User.objects.create_user(
            email=email, password=password, first_name=first_name, last_name=last_name,
        )
        created = True
    else:
        changed = False
        if not user.has_usable_password() or not user.check_password(password):
            user.set_password(password)
            changed = True
        if first_name and user.first_name != first_name:
            user.first_name = first_name
            changed = True
        if last_name and user.last_name != last_name:
            user.last_name = last_name
            changed = True
        if changed:
            user.save()
    return user, created


def ensure_mfa(user, secret):
    if not secret:
        raise SystemExit(f"No TOTP secret configured for {user.email}.")
    device = MFADevice.objects.filter(user=user).first()
    if device is None:
        MFADevice.objects.create(user=user, encrypted_seed=mfa.encrypt_seed(user, secret))
        return True
    try:
        current = mfa.decrypt_seed(user, device.encrypted_seed)
    except Exception:
        current = None
    if current != secret:
        device.encrypted_seed = mfa.encrypt_seed(user, secret)
        device.last_timecode = -1
        device.save(update_fields=["encrypted_seed", "last_timecode"])
        return True
    return False


def ensure_direct_business_grants(admin):
    request = synthetic_request(admin)
    existing = set(role_admin.live_grants(
        DirectPermissionGrant.objects.filter(user=admin, scope_resource="", scope_id=""),
    ).values_list("permission", flat=True))
    missing = sorted(set(CATALOG) - set(role_admin.ADMIN_CODES) - existing)
    if missing:
        role_admin.assign(request, user_id=admin.pk, permissions=missing)
        return len(missing)
    return 0


def ensure_admin(password, mfa_secrets):
    user, created = ensure_user(ADMIN_EMAIL, password, first_name="Kassandra", last_name="System")
    mfa_created = ensure_mfa(user, mfa_secrets.get("kassandra"))
    RoleControl.objects.get_or_create(pk=1)
    if not RoleAdministration.objects.filter(user=user, revoked_at__isnull=True).exists():
        if RoleAdministration.objects.exists():
            raise SystemExit(
                "Another role administrator already exists; cannot bootstrap the demo recovery account.",
            )
        role_admin.bootstrap_local(user.email)
    grants = ensure_direct_business_grants(user)
    return user, {"admin_created": created, "admin_mfa_created": mfa_created, "admin_grants": grants}


def ensure_role(request, spec):
    key = spec["key"]
    if key in {"MEMBER", "CHAIR", "DEPUTY_CHAIR", "SECRETARY", "TREASURER",
               "EQUIPMENT_STEWARD", "FINANCE_AUDITOR"}:
        role = Role.objects.filter(template_key=key).first()
    else:
        role = Role.objects.filter(name=spec["name"], archived_at__isnull=True).first()
    desired = {
        "name": spec["name"],
        "description": spec.get("description", ""),
        "office_hint": spec.get("office_hint", ""),
        "active": True,
        "codes": sorted(spec.get("codes", [])),
    }
    if role is None:
        role = role_admin.save_role(
            request, name=desired["name"], description=desired["description"],
            office_hint=desired["office_hint"], active=True, codes=desired["codes"],
        )
        return role, "created"
    current_codes = sorted(role.permissions.values_list("permission", flat=True))
    current = {
        "name": role.name, "description": role.description,
        "office_hint": role.office_hint, "active": role.is_active,
        "codes": current_codes,
    }
    if current == desired:
        return role, "kept"
    role_admin.save_role(
        request, role_id=role.pk, name=desired["name"], description=desired["description"],
        office_hint=desired["office_hint"], active=True, codes=desired["codes"],
    )
    role.refresh_from_db()
    return role, "updated"


def ensure_membership_rules(request, data):
    results = {}
    today = timezone.localdate()
    for spec in data["membership_rules"]:
        kind = MembershipType.objects.filter(key=spec["type_key"]).first()
        if kind is None:
            raise SystemExit(f"Unknown membership type: {spec['type_key']}")
        flags = {name: spec[name] for name in (
            "local_fee_exempt", "colony_reporting_required", "voting_eligible",
            "collective_orders_eligible", "equipment_loans_eligible",
        )}
        current = type_admin.current_version(kind)
        if current is not None and type_admin.complete(current) and all(
            getattr(current, field) is value for field, value in flags.items()
        ):
            results[kind.key] = "kept"
            continue
        type_admin.save_rules(request, kind.key, {
            "expected": type_admin.revision_token(kind),
            "valid_from": today,
            "valid_until": None,
            **flags,
        })
        results[kind.key] = "created"
    return results


def _member_identity(data):
    email = User.objects.normalize_email(data.get("email") or "")
    if email:
        return Member.objects.filter(contact_email__iexact=email, archived_at__isnull=True).first()
    return Member.objects.filter(
        given_names__iexact=data["given_names"], family_name__iexact=data["family_name"],
        archived_at__isnull=True,
    ).first()


def ensure_member(request, spec):
    member = _member_identity(spec)
    if member is not None:
        return member, "kept"
    kind = MembershipType.objects.filter(key=spec["membership_type"], is_active=True).first()
    if kind is None:
        raise SystemExit(f"Unknown membership type: {spec['membership_type']}")
    data = {
        "person_kind": spec["person_kind"],
        "given_names": spec["given_names"],
        "family_name": spec["family_name"],
        "salutation": spec.get("salutation", ""),
        "email": spec.get("email", ""),
        "street": spec.get("street", ""),
        "postal_code": spec.get("postal_code", ""),
        "locality": spec.get("locality", ""),
        "phone": spec.get("phone", ""),
        "mobile": spec.get("mobile", ""),
        "birth_date": date.fromisoformat(spec["birth_date"]) if spec.get("birth_date") else None,
        "beekeeping": spec.get("beekeeping", ""),
        "colony_count": spec.get("colony_count"),
        "entry_date": date.fromisoformat(spec["first_entry_date"]),
        "decision_date": date.fromisoformat(spec["decision_date"]),
        "resolution_reference": spec["resolution_reference"],
        "paper_reference": spec["paper_reference"],
        "membership_type": kind,
        "confirm": True,
    }
    return member_admin.admit_manually(request, data), "created"


def ensure_member_account(request, member, spec, password, mfa_secrets):
    if not spec.get("account"):
        return member.user, {"account": "none", "mfa": "none"}
    user = member.user
    account_created = False
    if user is None:
        invite, token = invitations.issue(member.contact_email, member_bound=True)
        MemberInvitation.objects.create(member=member, invitation=invite, actor=request.user)
        invitations.accept(invite.token_digest, password)
        member.refresh_from_db()
        user = member.user
        account_created = True
    if user is None:
        raise SystemExit(f"Member invitation did not bind an account for {member.display_name}.")
    ensure_user(user.email, password, first_name=member.given_names, last_name=member.family_name)
    mfa_created = False
    if spec.get("mfa"):
        mfa_created = ensure_mfa(user, mfa_secrets.get(spec["key"]))
    return user, {
        "account": "created" if account_created else "kept",
        "mfa": "created" if mfa_created else "kept",
    }


def ensure_member_roles(request, user, spec, roles_by_key):
    assigned = []
    role_valid_until = spec.get("role_valid_until") or {}
    for key in spec.get("roles", []):
        role = roles_by_key.get(key)
        if role is None:
            raise SystemExit(f"Unknown role key: {key}")
        valid_until = role_valid_until.get(key)
        parsed_until = datetime.fromisoformat(valid_until) if valid_until else None
        existing = role_admin.live_grants(RoleAssignment.objects.filter(
            user=user, role=role, scope_resource="", scope_id="",
            automatic_member_role=False,
        )).order_by("pk").first()
        if existing is not None and existing.valid_until == parsed_until:
            continue
        if existing is not None:
            role_admin.revoke(request, kind="role", grant_id=existing.pk)
        role_admin.assign(
            request, user_id=user.pk, role_id=role.pk, valid_until=parsed_until,
        )
        assigned.append(key)
    return assigned


def ensure_pending_invitation(request, member, spec):
    if not spec.get("pending_invitation") or member.user_id:
        return "none"
    existing = MemberInvitation.objects.filter(member=member).select_related("invitation").order_by("-pk").first()
    now = timezone.now()
    if (
        existing is not None and existing.invitation.accepted_at is None
        and existing.invitation.revoked_at is None and existing.invitation.expires_at > now
    ):
        return "kept"
    member_invites.send(request, member.pk)
    return "queued"


def _media_content_type(path):
    return "image/jpeg" if path.suffix.lower() in {".jpg", ".jpeg"} else "image/png"


def ensure_asset(request, key, file_name, *, alt, audience="public"):
    path = BASE_DIR / file_name
    if not path.exists():
        raise SystemExit(f"Asset file missing: {path}")
    existing = MediaAsset.objects.filter(
        document_id=key, audience=audience, suffix__in=("jpg", "png"), alt=alt,
    ).order_by("pk").first()
    if existing is not None:
        return existing, "kept"
    upload = SimpleUploadedFile(path.name, path.read_bytes(), content_type=_media_content_type(path))
    asset = media.create(
        request, key, upload, alt=alt, caption="", audience=audience,
        theme_slot=None, expected_revision=None, publication_version=None,
    )
    return asset, "created"


def ensure_branding(request, branding):
    logo, logo_status = ensure_asset(
        request, "theme", branding["logo_file"],
        alt=branding.get("logo_alt", "Vereinswappen"),
    )
    hero_status = "none"
    state = club_identity.read_state()
    media_values = {**state.selected.get("media", {}), "logo": str(logo.pk), "favicon": str(logo.pk)}
    if branding.get("hero_file"):
        hero, hero_status = ensure_asset(
            request, "theme", branding["hero_file"],
            alt=branding.get("hero_alt", "Titelbild des Imkervereins Brohltal"),
        )
        media_values["hero"] = str(hero.pk)
    values = {
        "name": branding["name"],
        "tagline": branding.get("tagline", ""),
        "media": media_values,
    }
    if state.selected == values and state.live == values:
        return {"logo": logo_status, "hero": hero_status, "identity": "kept"}
    club_identity.save(
        request,
        expected=state.expected,
        publication_version=state.publication_version,
        values=values,
    )
    return {"logo": logo_status, "hero": hero_status, "identity": "updated"}


def _published_matches(doc, payload):
    if doc is None or doc.published is None or doc.archived_at is not None:
        return False
    try:
        revision = cms.checked_revision(doc, doc.published)
    except ValidationError:
        return False
    stored = revision.payload if isinstance(revision.payload, dict) else {}
    return all(stored.get(key) == value for key, value in payload.items())


def ensure_legal_draft(request, key):
    """Prefill restricted legal pages only as drafts; never publish them."""
    doc = Document.objects.filter(pk=key).select_related("draft", "published").first()
    if doc is not None and (doc.draft_id or doc.published_id):
        return "kept"
    cms.save_draft(request, key, legal_drafts.payload(key), expected=0)
    return "draft-created"


def ensure_page(request, spec):
    key = spec["key"]
    payload = {
        "title": spec["title"],
        "description": spec.get("description", ""),
        "body": spec.get("body", ""),
    }
    if spec.get("cover_file"):
        cover, _ = ensure_asset(
            request, key, spec["cover_file"],
            alt=spec.get("cover_alt", spec["title"]),
        )
        payload["cover_image"] = str(cover.pk)
    doc = Document.objects.filter(pk=key).select_related("draft", "published").first()
    if _published_matches(doc, payload):
        return "kept"
    expected = doc.draft_id or 0 if doc is not None else 0
    revision = cms.save_draft(request, key, payload, expected)
    doc = Document.objects.get(pk=key)
    cms.publish_revision(request, key, revision.pk, publication_version=doc.publication_version)
    return "published"


def _existing_news_title(title):
    for doc in Document.objects.filter(key__startswith="news-").select_related("draft", "published"):
        for revision in (doc.draft, doc.published):
            if revision is not None and isinstance(revision.payload, dict) and revision.payload.get("title") == title:
                return doc.pk
    return None


def ensure_news(request, spec):
    doc_key = _existing_news_title(spec["title"])
    if doc_key is None:
        doc = cms.create_news(request, audience=spec.get("audience", "public"))
    else:
        doc = Document.objects.select_related("draft", "published").get(pk=doc_key)
    payload = {
        "title": spec["title"],
        "description": spec.get("description", ""),
        "body": spec.get("body", ""),
        "audience": spec.get("audience", "public"),
    }
    if spec.get("cover_file"):
        cover, _ = ensure_asset(
            request, doc.pk, spec["cover_file"],
            alt=spec.get("cover_alt", spec["title"]),
            audience=spec.get("audience", "public"),
        )
        payload["cover_image"] = str(cover.pk)
    if _published_matches(doc, payload):
        return "kept"
    expected = doc.draft_id or 0
    revision = cms.save_draft(request, doc.pk, payload, expected)
    doc.refresh_from_db()
    cms.publish_revision(request, doc.pk, revision.pk, publication_version=doc.publication_version)
    return "published"


def ensure_public_profile(member, spec):
    item = public_profiles.preferences().filter(member=member).first()
    desired_fields = {
        key: spec.get("fields", {})[key]
        for key in public_profiles.TEXT_FIELDS
        if spec.get("fields", {}).get(key)
    }
    has_image = not spec.get("image_file")
    if item is not None:
        has_image = has_image or item.image_size > 0
    stored_fields = {
        key: value for key, value in (item.fields if item is not None else {}).items()
        if key != "image"
    }
    if item is not None and item.enabled and stored_fields == desired_fields and has_image:
        return "kept"
    upload = None
    if spec.get("image_file"):
        path = BASE_DIR / spec["image_file"]
        if not path.exists():
            raise SystemExit(f"Profile image missing: {path}")
        upload = SimpleUploadedFile(
            path.name, path.read_bytes(), content_type=_media_content_type(path),
        )
    data = {
        "expected": item.generation if item else 0,
        "enabled": True,
        "confirm": True,
        "remove_image": False,
        "upload": upload,
        "colonies": "",
        **{key: desired_fields.get(key, "") for key in public_profiles.TEXT_FIELDS},
    }
    public_profiles.save(synthetic_request(member.user), data)
    return "published"


def ensure_event(request, spec, members):
    starts_at = datetime.fromisoformat(spec["starts_at"])
    ends_at = datetime.fromisoformat(spec["ends_at"])
    event = Event.objects.filter(title=spec["title"], starts_at=starts_at).first()
    status = "kept"
    if event is None:
        event = event_services.create_event(
            request,
            title=spec["title"],
            starts_at=starts_at,
            ends_at=ends_at,
            audience=spec.get("audience", "public"),
            capacity=spec["capacity"],
            reminder_enabled=spec.get("reminder_enabled", False),
            reminder_hours=spec.get("reminder_hours"),
        )
        event_services.publish_event(request, event.pk)
        status = "published"
    elif not event.published and not event.cancelled and event.starts_at > timezone.now():
        event_services.publish_event(request, event.pk)
        status = "published"
    for member_key in spec.get("register_members", []):
        member = members[member_key]
        if not event.registrations.filter(member=member, state__in=("confirmed", "waiting")).exists():
            event_services.register_self(synthetic_request(member.user), event.pk)
            status = status if status != "kept" else "registered"
    return status


def ensure_colony_reporting(request, data, members):
    results = {}
    for spec in data.get("colony_years", []):
        campaign = ColonyReportingYear.objects.filter(pk=spec["year"]).first()
        if campaign is None:
            campaign = colonies.create_year(
                request,
                year=spec["year"],
                reference_date=date.fromisoformat(spec["reference_date"]),
                opens_on=date.fromisoformat(spec["opens_on"]),
                closes_on=date.fromisoformat(spec["closes_on"]),
                notify_on_creation=False,
                reminder_days=spec.get("reminder_days", 7),
            )
            results[f"year:{spec['year']}"] = "created"
        else:
            results[f"year:{spec['year']}"] = "kept"
        for report in spec.get("reports", []):
            member = members[report["member"]]
            existing = colonies.report_for(member, campaign)
            if existing is not None and existing.current_revision_id:
                results[f"{spec['year']}:{report['member']}"] = "kept"
                continue
            expected = existing.current_revision_id if existing and existing.current_revision_id else 0
            colonies.record(
                synthetic_request(member.user), year=campaign.pk, expected=expected,
                count=report["count"], reason=report.get("reason", ""),
            )
            results[f"{spec['year']}:{report['member']}"] = "created"
    return results


def _minimal_pdf_bytes():
    stream = b"q\nQ\n"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Resources << >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"endstream",
    ]
    content = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(content))
        content.extend(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = len(content)
    content.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        content.extend(f"{offset:010d} 00000 n \n".encode())
    content.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return bytes(content)


def ensure_protected_documents(request, data, members):
    results = {}
    for spec in data.get("protected_documents", []):
        if ProtectedDocument.objects.filter(title=spec["title"]).exists():
            results[spec["key"]] = "kept"
            continue
        owner = members[spec["member"]] if spec.get("member") else None
        upload = SimpleUploadedFile(
            "dokument.pdf", _minimal_pdf_bytes(), content_type="application/pdf",
        )
        doc = protected_documents.create(request, title=spec["title"], owner=owner, upload=upload)
        if owner is None:
            doc.refresh_from_db()
            protected_documents.publish(
                request, doc.pk, expected=doc.generation, confirm=True,
                reason="Synthetische Freigabe für die lokale Demo",
            )
        results[spec["key"]] = "created"
    return results


def ensure_orders_catalog(request, spec):
    results = {}
    categories, units, suppliers, products = {}, {}, {}, {}
    collections = {"category": "categories", "unit": "units", "supplier": "suppliers"}
    for kind, model, mapping, fields in (
        ("category", ProductCategory, categories, ("name", "description")),
        ("unit", Unit, units, ("name", "abbreviation")),
        ("supplier", Supplier, suppliers, ("name", "note")),
    ):
        for entry in spec.get(collections[kind], []):
            obj = model.objects.filter(name__iexact=entry["name"]).first()
            if obj is None:
                data = {field: entry.get(field, "") for field in fields}
                data["name"] = entry["name"]
                data["is_active"] = True
                obj = order_services.create_catalog(request, kind, data)
                results[f"{kind}:{entry['key']}"] = "created"
            else:
                results[f"{kind}:{entry['key']}"] = "kept"
            mapping[entry["key"]] = obj
    for entry in spec.get("products", []):
        obj = Product.objects.filter(name__iexact=entry["name"]).first()
        if obj is None:
            data = {
                "name": entry["name"],
                "description": entry.get("description", ""),
                "is_active": True,
                "category": categories[entry["category"]].pk,
                "unit": units[entry["unit"]].pk,
                "supplier": suppliers[entry["supplier"]].pk,
            }
            obj = order_services.create_catalog(request, "product", data)
            results[f"product:{entry['key']}"] = "created"
        else:
            results[f"product:{entry['key']}"] = "kept"
        products[entry["key"]] = obj
    return {"categories": categories, "units": units, "suppliers": suppliers, "products": products}, results


def ensure_orders_campaign(request, spec, catalog):
    campaign = Campaign.objects.filter(title=spec["title"]).first()
    if campaign is None:
        opens = _berlin_moment(spec.get("opens_offset_days", -5), spec.get("opens_time", "08:00"))
        closes = _berlin_moment(spec.get("closes_offset_days", 20), spec.get("closes_time", "18:00"))
        due_on = _berlin_moment(spec.get("payment_due_offset_days", 35), "12:00").date()
        campaign = order_services.create_campaign(request, {
            "title": spec["title"],
            "description": spec.get("description", ""),
            "visibility": spec.get("visibility", "members"),
            "price_mode": spec.get("price_mode", "fixed"),
            "order_opens_at": opens,
            "order_closes_at": closes,
            "payment_due_mode": spec.get("payment_due_mode", "fixed_date"),
            "payment_due_on": due_on,
            "payment_due_days": None,
        })
        created = True
    else:
        created = False
    campaign.refresh_from_db()
    for entry in spec.get("products", []):
        product = catalog["products"][entry["product"]]
        if CampaignProduct.objects.filter(campaign=campaign, product=product).exists():
            continue
        if campaign.status != "draft":
            raise SystemExit("Campaign is already open but a seeded product is missing.")
        order_services.add_campaign_product(
            request, campaign.pk, campaign.revision, {
                "product": product.pk,
                "fixed_unit_price_cents": entry.get("fixed_unit_price_cents"),
                "min_quantity": entry.get("min_quantity", 1),
                "max_quantity": entry.get("max_quantity"),
                "position": entry.get("position", 0),
                "tiers": entry.get("tiers"),
            },
        )
        campaign.refresh_from_db()
    if campaign.status == "draft" and spec.get("publish", True):
        order_services.publish_campaign(request, campaign.pk, campaign.revision)
        return "published"
    if campaign.status == "draft":
        return "created" if created else "kept"
    return "created" if created else "kept"


def ensure_member_order(member, spec, catalog):
    if not spec.get("member_order"):
        return "none"
    member_spec = spec["member_order"]
    campaign = Campaign.objects.get(title=spec["title"])
    if Order.objects.filter(member=member, campaign=campaign).exclude(status="cancelled").exists():
        return "kept"
    quantities = {}
    for product_key, quantity in member_spec.get("quantities", {}).items():
        product = catalog["products"][product_key]
        row = CampaignProduct.objects.filter(campaign=campaign, product=product).first()
        if row is None:
            raise SystemExit(f"Campaign product missing for seeded order: {product_key}")
        quantities[str(row.pk)] = quantity
    if not quantities:
        raise SystemExit("Seeded member order requires at least one quantity.")
    member_request = synthetic_request(member.user)
    order_services.create_own_order(
        member_request,
        campaign.pk,
        quantities,
        submission_id=uuid5(NAMESPACE_URL, f"imkerverein-seed-order:{campaign.pk}:{member.pk}"),
    )
    return "created"


def _berlin_moment(day_offset, clock):
    day = timezone.localtime(timezone.now(), BERLIN).date() + timedelta(days=day_offset)
    hours, minutes = (int(part) for part in clock.split(":"))
    return datetime.combine(day, time(hours, minutes), tzinfo=BERLIN)


def ensure_equipment_type(request, spec):
    current = EquipmentType.objects.filter(name=spec["name"]).first()
    if current is not None:
        return current, "kept"
    created = equipment_services.create_type(
        request, name=spec["name"], description=spec.get("description", ""),
        max_loan_days=spec.get("max_loan_days"),
    )
    return created, "created"


def ensure_equipment_asset(request, spec, types):
    current = EquipmentAsset.objects.filter(inventory_number=spec["inventory_number"]).first()
    type_ = types[spec["type_key"]]
    desired_status = spec.get("status", "available")
    if current is None:
        current = equipment_services.create_asset(
            request,
            equipment_type_id=type_.pk,
            inventory_number=spec["inventory_number"],
            description=spec.get("description", ""),
            condition=spec.get("condition", ""),
            accessories=spec.get("accessories", ""),
            storage_location=spec.get("storage_location", ""),
            max_loan_days=spec.get("max_loan_days"),
        )
        status = "created"
    else:
        status = "kept"
    if current.status != desired_status:
        equipment_services.set_asset_status(
            request, current.pk, expected=current.revision, status=desired_status,
            reason=spec.get("status_reason", ""), condition=current.condition,
        )
        current.refresh_from_db()
        status = "status-updated"
    return current, status


def ensure_equipment_loan(request, spec, members, assets):
    member = members[spec["member"]]
    asset = assets[spec["asset"]]
    active = Loan.objects.filter(asset=asset, member=member, status="active").first()
    if active is not None:
        return active, "kept"
    due_at = _berlin_moment(spec["due_offset_days"], spec.get("due_time", "17:00"))
    created = equipment_services.issue_loan(
        request,
        asset_id=asset.pk,
        member_id=member.pk,
        due_at=due_at,
        condition=spec.get("condition", ""),
        accessories=spec.get("accessories", ""),
        note=spec.get("note", ""),
    )
    return created, "created"


def ensure_equipment_reservation(request, admin_request, spec, members, assets):
    member = members[spec["member"]]
    asset = assets[spec["asset"]]
    starts_at = _berlin_moment(spec["start_offset_days"], spec.get("start_time", "09:00"))
    ends_at = _berlin_moment(spec["end_offset_days"], spec.get("end_time", "17:00"))
    existing = Reservation.objects.filter(
        member=member, asset=asset, starts_at=starts_at, ends_at=ends_at,
    ).exclude(status="cancelled").first()
    if existing is not None:
        if spec.get("status") == "confirmed" and existing.status == "requested":
            equipment_services.confirm_reservation(
                admin_request, existing.pk, expected=existing.revision,
            )
            existing.refresh_from_db()
            return existing, "confirmed"
        return existing, "kept"
    member_request = synthetic_request(member.user)
    created = equipment_services.request_reservation(
        member_request, asset_id=asset.pk, starts_at=starts_at, ends_at=ends_at,
    )
    status = "requested"
    if spec.get("status") == "confirmed":
        equipment_services.confirm_reservation(admin_request, created.pk, expected=created.revision)
        created.refresh_from_db()
        status = "confirmed"
    return created, status


def seed(data, credentials):
    password = credentials["password"]
    mfa_secrets = credentials["mfa"]
    summary = {}
    admin, admin_summary = ensure_admin(password, mfa_secrets)
    summary["admin"] = admin_summary
    request = synthetic_request(admin)

    roles_by_key = {}
    role_results = {}
    for spec in data.get("roles", []):
        role, status = ensure_role(request, spec)
        roles_by_key[spec["key"]] = role
        role_results[spec["key"]] = status
    summary["roles"] = role_results

    summary["membership_rules"] = ensure_membership_rules(request, data)

    members = {}
    member_results = {}
    for spec in data.get("members", []):
        member, member_status = ensure_member(request, spec)
        members[spec["key"]] = member
        account_user, account_summary = ensure_member_account(
            request, member, spec, password, mfa_secrets,
        )
        if account_user is not None:
            assigned = ensure_member_roles(request, account_user, spec, roles_by_key)
        else:
            assigned = []
        invitation_status = ensure_pending_invitation(request, member, spec)
        member_results[spec["key"]] = {
            "member": member_status,
            "roles_assigned": assigned,
            **account_summary,
            "invitation": invitation_status,
        }
    summary["members"] = member_results

    summary["branding"] = ensure_branding(request, data["branding"])

    page_results = {}
    for spec in data.get("pages", []):
        page_results[spec["key"]] = ensure_page(request, spec)
    summary["pages"] = page_results

    legal_results = {}
    for key in legal_drafts.DRAFTS:
        legal_results[key] = ensure_legal_draft(request, key)
    summary["legal_drafts"] = legal_results

    news_results = {}
    for spec in data.get("news", []):
        news_results[spec["title"]] = ensure_news(request, spec)
    summary["news"] = news_results

    types = {}
    type_results = {}
    for spec in data.get("equipment_types", []):
        type_, status = ensure_equipment_type(request, spec)
        types[spec["key"]] = type_
        type_results[spec["key"]] = status
    summary["equipment_types"] = type_results

    assets = {}
    asset_results = {}
    for spec in data.get("equipment_assets", []):
        asset, status = ensure_equipment_asset(request, spec, types)
        assets[spec["key"]] = asset
        asset_results[spec["key"]] = status
    summary["equipment_assets"] = asset_results

    loan_results = {}
    for spec in data.get("equipment_loans", []):
        loan, status = ensure_equipment_loan(request, spec, members, assets)
        loan_results[f"{spec['member']}:{spec['asset']}"] = status
    summary["equipment_loans"] = loan_results

    reservation_results = {}
    for spec in data.get("equipment_reservations", []):
        reservation, status = ensure_equipment_reservation(
            request, request, spec, members, assets,
        )
        reservation_results[f"{spec['member']}:{spec['asset']}"] = status
    summary["equipment_reservations"] = reservation_results

    profile_results = {}
    for spec in data.get("public_profiles", []):
        profile_results[spec["member"]] = ensure_public_profile(members[spec["member"]], spec)
    summary["public_profiles"] = profile_results

    event_results = {}
    for spec in data.get("events", []):
        event_results[spec["title"]] = ensure_event(request, spec, members)
    summary["events"] = event_results

    summary["colony_reporting"] = ensure_colony_reporting(request, data, members)
    summary["protected_documents"] = ensure_protected_documents(request, data, members)

    catalog_results = {}
    order_results = {}
    member_order_results = {}
    if data.get("orders_catalog"):
        catalog, catalog_results = ensure_orders_catalog(request, data["orders_catalog"])
        for spec in data.get("orders_campaigns", []):
            order_results[spec["title"]] = ensure_orders_campaign(request, spec, catalog)
            if spec.get("member_order"):
                member = members[spec["member_order"]["member"]]
                member_order_results[spec["title"]] = ensure_member_order(member, spec, catalog)
    summary["orders_catalog"] = catalog_results
    summary["orders_campaigns"] = order_results
    summary["orders_member"] = member_order_results

    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--data", default=str(BASE_DIR / "demo-data.json"),
        help="Path to the declarative demo JSON file.",
    )
    parser.add_argument(
        "--credentials-file", default=None,
        help="Optional path to credentials JSON; otherwise DEMO_SEED_CREDENTIALS is used.",
    )
    args = parser.parse_args(argv)
    require_local_development()
    credentials = load_credentials(args.credentials_file)
    data = load_data(args.data)
    try:
        summary = seed(data, credentials)
    except ValidationError as error:
        raise SystemExit("Demo seed validation failed: " + " ".join(error.messages)) from error
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
