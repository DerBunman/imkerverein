"""PostgreSQL integration tests for portal search ACL, snippets and bounds (#125)."""
import logging
import re
from datetime import timedelta
from hashlib import sha256
from http import HTTPStatus
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.logging import RedactResetPath
from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from cashbook.models import CashAccount
from circulars.models import Circular
from equipment import services as equipment_services
from equipment.models import Loan
from events import services as event_services
from events.models import GuestRegistration
from fees.models import FeeItem, FeeRecipient, FeeSchedule
from members.models import (
    Member,
    Membership,
    MembershipStatusPeriod,
    MembershipType,
    MembershipTypeVersion,
    ProtectedDocument,
    ProtectedDocumentRevision,
)
from orders import services as order_services
from orders.models import CampaignProduct, OrderItem, Product
from website import search
from website.models import Document, Revision

from .helpers import (
    EDIT_CONTENT,
    PUBLISH_CONTENT,
    account,
    create_news,
    page_data,
)
from .helpers import path as cms_path
from .helpers import publish as cms_publish
from .orders_helpers import make_campaign, make_catalog, order_preview_token
from .orders_helpers import make_member as make_order_member
from .orders_helpers import request_for as order_request
from .test_equipment import INVENTORY, make_loans, make_reservation, make_type
from .test_equipment import make_member as make_equipment_member
from .test_equipment import request_for as equipment_request
from .test_event_services import event_for, verify_email
from .test_event_services import request_for as event_request
from .test_own_profile import create_profile

# Authentication/MFA/CSRF paths are covered here; retain the real password hasher.
pytestmark = pytest.mark.django_db

SEARCH_URL = reverse("accounts:search")
MAX_GROWTH_QUERIES = 90
MAX_JSON_QUERIES = 50
MAX_ORDER_PROJECTION_QUERIES = 130
TOTAL_HITS = 40
AUTOCOMPLETE_HITS = 12


def member_account(name, *codes, verified=True):
    user, client = account(name, *codes, verified=verified)
    today = timezone.localdate()
    member = Member.objects.create(
        member_number=f"IV-{name}", given_names="Demo", family_name=name,
        user=user, contact_email=user.email,
    )
    Membership.objects.create(
        member=member, membership_type=MembershipType.objects.get(key="ORDINARY"),
        valid_from=today, recorded_by=user,
    )
    MembershipStatusPeriod.objects.create(
        member=member, status="active", valid_from=today, recorded_by=user,
    )
    return user, member, client


def search_page(client, query, **params):
    return client.get(SEARCH_URL, {"q": query, **params})


def search_titles(response):
    return [hit.title for hit in response.context["hits"]]


def search_json(client, query):
    response = client.get(SEARCH_URL, {"q": query, "format": "json"})
    assert response.status_code == HTTPStatus.OK
    assert response["Content-Type"].startswith("application/json")
    assert "no-store" in response["Cache-Control"]
    return response.json()


def ensure_ordinary_version(actor, *, orders=True, loans=True):
    kind = MembershipType.objects.get(key="ORDINARY")
    today = timezone.localdate()
    version = MembershipTypeVersion.objects.filter(
        membership_type=kind, approved_at__isnull=False, valid_from__lte=today,
    ).filter(models_q_valid_until(today)).first()
    if version is not None:
        version.collective_orders_eligible = orders
        version.equipment_loans_eligible = loans
        version.save(update_fields=["collective_orders_eligible", "equipment_loans_eligible"])
        return version
    return MembershipTypeVersion.objects.create(
        membership_type=kind, collective_orders_eligible=orders,
        equipment_loans_eligible=loans, valid_from=today,
        approved_at=timezone.now(), approved_by=actor,
    )


def models_q_valid_until(today):
    from django.db.models import Q

    return Q(valid_until__isnull=True) | Q(valid_until__gt=today)


def test_search_requires_login_mfa_validation_get_only_no_store_and_no_logging(local_cms):
    _, _, client = create_profile("search-basic")
    anonymous = Client()
    assert anonymous.get(SEARCH_URL, {"q": "Demo"}).status_code == HTTPStatus.FOUND
    assert anonymous.get(SEARCH_URL, {"q": "Demo", "format": "json"}).status_code == HTTPStatus.FOUND
    _, no_mfa = account("search-mfa-less", PermissionCode.MEMBERS_MANAGE, verified=False)
    challenge = no_mfa.get(SEARCH_URL, {"q": "Demo"})
    assert challenge.status_code == HTTPStatus.FOUND and "mfa" in challenge.url
    assert no_mfa.post(SEARCH_URL, {"q": "Demo"}).status_code == HTTPStatus.METHOD_NOT_ALLOWED
    secret_query = "GeheimerSuchbegriff"
    secret_challenge = no_mfa.get(SEARCH_URL, {"q": secret_query})
    assert secret_challenge.status_code == HTTPStatus.FOUND and "mfa" in secret_challenge.url
    assert secret_query not in str(dict(no_mfa.session))
    assert no_mfa.session.get("club_mfa_return_to") == SEARCH_URL
    response = search_page(client, "Demo")
    assert response.status_code == HTTPStatus.OK
    assert "no-store" in response["Cache-Control"]
    ids = re.findall(r'\bid="([^"]+)"', response.content.decode())
    assert len(ids) == len(set(ids))
    assert "portal-search-query" in ids
    html = response.content.decode()
    assert 'role="combobox"' in html and 'role="listbox"' in html
    assert 'aria-expanded="false"' in html and 'aria-controls="portal-search-suggestions"' in html
    short = search_page(client, "D")
    assert short.status_code == HTTPStatus.OK
    assert short.context["too_short"] is True and short.context["hits"] == []
    assert b"mindestens 2 Zeichen" in short.content
    empty = search_page(client, "")
    assert empty.status_code == HTTPStatus.OK and not empty.context["hits"]
    long_query = "A" * 300
    capped = search_page(client, long_query)
    assert capped.status_code == HTTPStatus.OK
    assert capped.context["query"] == "A" * search.MAX_QUERY_LENGTH
    payload = search_json(client, "Demo")
    assert payload["query"] == "Demo"
    assert payload["results"] == []
    assert payload["min_length"] == search.MIN_QUERY_LENGTH
    # Portal form and search are reachable without extra permission codes.
    home = client.get(reverse("accounts:home")).content.decode()
    assert SEARCH_URL in home
    for target in (
        "/konto/suche/?q=Privater+Suchtext",
        "/konto/suche?q=Privater+Suchtext",
    ):
        record = logging.LogRecord(
            "django.server", logging.INFO, "", 0,
            f"GET {target} HTTP/1.1", (), None,
        )
        assert RedactResetPath().filter(record)
        assert "Privater" not in record.getMessage() and "Suchtext" not in record.getMessage()
        assert "[redacted]" in record.getMessage()
        assert record.getMessage().startswith("GET /konto/suche")


def test_search_members_enforces_scope_and_never_exposes_contact_or_birth_data(local_cms):
    manager, manager_client = account("search-member-admin", PermissionCode.MEMBERS_READ)
    plain_user, plain_member, plain_client = create_profile("search-member-plain")
    other_user, other_member, _ = create_profile("search-member-other")
    plain_member.given_names = "Suchbar"
    plain_member.family_name = "Bienenvolk"
    plain_member.contact_email = "private-kontakt@example.invalid"
    plain_member.street = "Geheime Straße 99"
    plain_member.phone = "0123456789"
    plain_member.birth_date = timezone.localdate().replace(year=1990)
    plain_member.save()
    other_member.given_names = "Fremd"
    other_member.family_name = "Bienenvolk"
    other_member.save()
    response = search_page(manager_client, "Bienenvolk")
    titles = search_titles(response)
    assert plain_member.display_name in titles and other_member.display_name in titles
    html = response.content.decode()
    assert plain_member.member_number in html
    for secret in (
        "private-kontakt@example.invalid", "Geheime Straße", "0123456789", "1990",
    ):
        assert secret not in html
    # Contact data is not a search field for the central search.
    assert search_page(manager_client, "private-kontakt").context["hits"] == []
    assert search_page(plain_client, "Bienenvolk").context["hits"] == []
    scoped_user, scoped_client = account("search-member-scoped")
    grant = DirectPermissionGrant.objects.create(
        user=scoped_user, permission=PermissionCode.MEMBERS_READ,
        scope_resource="members", scope_id=str(plain_member.pk),
    )
    scoped_titles = search_titles(search_page(scoped_client, "Bienenvolk"))
    assert scoped_titles == [plain_member.display_name]
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert search_page(scoped_client, "Bienenvolk").context["hits"] == []
    # The result link rechecks the object policy on click.
    detail_url = reverse("member_admin:detail", kwargs={"key": plain_member.pk})
    target = DirectPermissionGrant.objects.create(
        user=scoped_user, permission=PermissionCode.MEMBERS_READ,
        scope_resource="members", scope_id=str(plain_member.pk),
    )
    assert scoped_client.get(detail_url).status_code == HTTPStatus.OK
    target.revoked_at = timezone.now()
    target.save(update_fields=["revoked_at"])
    assert scoped_client.get(detail_url).status_code in {HTTPStatus.FORBIDDEN, HTTPStatus.NOT_FOUND}
    del manager, plain_user, other_user


def test_search_news_pages_audience_draft_and_plaintext_snippet_rules(local_cms):
    editor, editor_client = account(
        "search-cms-editor", EDIT_CONTENT, PUBLISH_CONTENT,
        PermissionCode.CONTENT_READ_INTERNAL, PermissionCode.CONTENT_READ_BOARD,
    )
    public_key, public_rev = create_news(
        editor_client, title="Öffentliches Bienenvolk", audience="public",
    )
    internal_key, internal_rev = create_news(
        editor_client, title="Internes Bienenvolk", audience="internal",
    )
    board_key, board_rev = create_news(
        editor_client, title="Vertrauliches Bienenvolk", audience="board",
    )
    draft_key, _draft = create_news(
        editor_client, title="Entwurf Bienenvolk", audience="public",
    )
    for key, revision in (
        (public_key, public_rev), (internal_key, internal_rev), (board_key, board_rev),
    ):
        assert cms_publish(editor_client, key, revision).status_code == HTTPStatus.FOUND
    # Published page with markup-like plain text is escaped in snippets.
    data = page_data(body="Inhalt zum Bienenvolk")
    data["title"] = "Seite Bienenvolk"
    data["description"] = "<b>Bienenvolk</b> Beschreibung"
    assert editor_client.post(cms_path("edit", "about"), data).status_code == HTTPStatus.FOUND
    about_rev = Document.objects.get(pk="about").draft
    assert cms_publish(editor_client, "about", about_rev).status_code == HTTPStatus.FOUND
    draft_page = page_data(body="Geheimer Seitenentwurf Bienenvolk")
    draft_page["title"] = "Entwurf Seite Bienenvolk"
    assert editor_client.post(cms_path("edit", "history"), draft_page).status_code == HTTPStatus.FOUND

    _, _, plain_client = create_profile("search-cms-plain")
    public = search_page(plain_client, "Bienenvolk")
    titles = search_titles(public)
    assert "Öffentliches Bienenvolk" in titles
    assert "Seite Bienenvolk" in titles
    for hidden in (
        "Internes Bienenvolk", "Vertrauliches Bienenvolk", "Entwurf Bienenvolk",
        "Entwurf Seite Bienenvolk",
    ):
        assert hidden not in titles
    html = public.content.decode()
    assert "&lt;b&gt;Bienenvolk&lt;/b&gt;" in html
    assert "<b>Bienenvolk</b>" not in html

    _, internal_client = account("search-cms-internal", PermissionCode.CONTENT_READ_INTERNAL)
    internal_titles = search_titles(search_page(internal_client, "Bienenvolk"))
    assert "Internes Bienenvolk" in internal_titles
    assert "Vertrauliches Bienenvolk" not in internal_titles
    assert "Entwurf Bienenvolk" not in internal_titles
    board_client = account(
        "search-cms-board", PermissionCode.CONTENT_READ_BOARD,
    )[1]
    board_titles = search_titles(search_page(board_client, "Bienenvolk"))
    assert "Vertrauliches Bienenvolk" in board_titles
    assert "Internes Bienenvolk" not in board_titles
    # Even the editor only sees published revisions in central search.
    editor_titles = search_titles(search_page(editor_client, "Bienenvolk"))
    assert "Entwurf Bienenvolk" not in editor_titles
    assert "Entwurf Seite Bienenvolk" not in editor_titles
    # Revoking the board read grant removes the hidden title immediately.
    DirectPermissionGrant.objects.filter(
        user__email="search-cms-board@example.invalid",
        permission=PermissionCode.CONTENT_READ_BOARD,
    ).update(revoked_at=timezone.now())
    assert "Vertrauliches Bienenvolk" not in search_titles(search_page(board_client, "Bienenvolk"))


def test_search_protected_documents_metadata_only_acl_and_revocation(local_cms):
    owner_user, owner_member, owner_client = member_account(
        "search-doc-owner", PermissionCode.DOCUMENTS_READ_OWN,
    )
    _, _, stranger_client = create_profile("search-doc-stranger")
    manager, manager_client = account("search-doc-manager", PermissionCode.DOCUMENTS_MANAGE)
    raw = b"%PDF-1.4\nGeheimer Dokumentinhalt"
    own = ProtectedDocument.objects.create(
        title="Persönliches Bienenvolk", owner=owner_member, created_by=manager,
    )
    rev = ProtectedDocumentRevision.objects.create(
        document=own, number=1, payload=raw, size=len(raw),
        sha256=sha256(raw).hexdigest(), author=manager,
    )
    own.published = rev
    own.save(update_fields=["published"])
    shared = ProtectedDocument.objects.create(
        title="Gemeinschaftliches Bienenvolk", created_by=manager,
    )
    shared_rev = ProtectedDocumentRevision.objects.create(
        document=shared, number=1, payload=raw, size=len(raw),
        sha256=sha256(raw).hexdigest(), author=manager,
    )
    shared.published = shared_rev
    shared.save(update_fields=["published"])
    own_hits = search_page(owner_client, "Bienenvolk")
    assert search_titles(own_hits) == ["Persönliches Bienenvolk"]
    html = own_hits.content.decode()
    assert "Geheimer Dokumentinhalt" not in html and "%PDF" not in html
    assert reverse("protected_docs:download", kwargs={"key": own.pk}) in html
    assert reverse("protected_docs:detail", kwargs={"key": shared.pk}) not in html
    assert search_page(stranger_client, "Bienenvolk").context["hits"] == []
    manager_hits = search_page(manager_client, "Bienenvolk")
    manager_titles = search_titles(manager_hits)
    assert set(manager_titles) == {
        "Persönliches Bienenvolk", "Gemeinschaftliches Bienenvolk",
    }
    assert "Geheimer Dokumentinhalt" not in manager_hits.content.decode()
    assert reverse("protected_docs:detail", kwargs={"key": own.pk}) in manager_hits.content.decode()
    grant = DirectPermissionGrant.objects.get(user=owner_user, permission=PermissionCode.DOCUMENTS_READ_OWN)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert search_page(owner_client, "Bienenvolk").context["hits"] == []
    assert owner_client.get(reverse("protected_docs:download", kwargs={"key": own.pk})).status_code == HTTPStatus.NOT_FOUND
    del stranger_client


def test_search_events_audience_published_manager_and_no_participants(local_cms):
    manager, manager_client = account(
        "search-event-manager", PermissionCode.EVENTS_MANAGE,
        PermissionCode.EVENTS_READ_MEMBER, PermissionCode.EVENTS_READ_BOARD,
    )
    request = event_request(manager, manager_client)
    public = event_for(request, capacity=5, audience="public")
    member_event = event_for(request, capacity=5, audience="member")
    board_event = event_for(request, capacity=5, audience="board")
    draft_event = event_services.create_event(
        request, title="Entwurf Bienenabend", starts_at=timezone.now() + timedelta(days=3),
        ends_at=timezone.now() + timedelta(days=3, hours=1), audience="public", capacity=5,
    )
    public.title = "Öffentlicher Bienenabend"
    public.save(update_fields=["title"])
    member_event.title = "Mitglieder-Bienenabend"
    member_event.save(update_fields=["title"])
    board_event.title = "Vorstands-Bienenabend"
    board_event.save(update_fields=["title"])
    draft_event.title = "Entwurf Bienenabend"
    draft_event.save(update_fields=["title"])
    GuestRegistration.objects.create(
        event=public, name="Geheimer Gastname", state="confirmed",
    )
    _, _, plain_client = create_profile("search-event-plain")
    titles = search_titles(search_page(plain_client, "Bienenabend"))
    assert titles == ["Öffentlicher Bienenabend"]
    _, _, member_reader = member_account("search-event-member", PermissionCode.EVENTS_READ_MEMBER)
    titles = search_titles(search_page(member_reader, "Bienenabend"))
    assert "Öffentlicher Bienenabend" in titles
    assert "Mitglieder-Bienenabend" in titles
    assert "Vorstands-Bienenabend" not in titles and "Entwurf Bienenabend" not in titles
    _, _, board_reader = member_account("search-event-board", PermissionCode.EVENTS_READ_BOARD)
    titles = search_titles(search_page(board_reader, "Bienenabend"))
    assert "Vorstands-Bienenabend" in titles and "Mitglieder-Bienenabend" in titles
    manager_titles = search_titles(search_page(manager_client, "Bienenabend"))
    assert "Entwurf Bienenabend" in manager_titles
    participant = search_page(manager_client, "Geheimer Gastname")
    assert participant.context["hits"] == []
    assert "Geheimer Gastname" not in search_page(manager_client, "Bienenabend").content.decode()
    # Revocation of the member read grant hides the protected event immediately.
    DirectPermissionGrant.objects.filter(
        user__email="search-event-member@example.invalid",
        permission=PermissionCode.EVENTS_READ_MEMBER,
    ).update(revoked_at=timezone.now())
    assert "Mitglieder-Bienenabend" not in search_titles(search_page(member_reader, "Bienenabend"))


def test_search_equipment_catalog_description_scope_and_no_borrower_data(local_cms):
    manager, manager_client = account(
        "search-equip-manager", INVENTORY, PermissionCode.EQUIPMENT_RESERVATION_MANAGE,
        PermissionCode.MEMBERS_READ, PermissionCode.MEMBERS_MANAGE,
    )
    make_loans(True, actor=manager)
    type_ = make_type(manager, manager_client, name="Bienenschleuder")
    request = equipment_request(manager, manager_client)
    asset = equipment_services.create_asset(
        request, equipment_type_id=type_.pk, inventory_number="INV-BIENEN-1",
        description="Geheimer Beschreibungstext", condition="", accessories="",
        storage_location="Geheimer Standort", max_loan_days=None,
    )
    asset.status = "available"
    asset.save(update_fields=["status"])
    user, member, member_client = make_equipment_member("search-equip-member")
    verify_email(user)
    reservation = make_reservation(user, member_client, asset)
    equipment_services.confirm_reservation(
        equipment_request(manager, manager_client), reservation.pk, expected=0,
    )
    # Normal member sees catalog/reservation hits, but not the admin description.
    member_hits = search_page(member_client, "Bienenschleuder")
    titles = search_titles(member_hits)
    assert any("Bienenschleuder" in title for title in titles)
    assert any("Bestand: Verfügbar · Belegung: Reserviert" in hit.snippet
               for hit in member_hits.context["hits"])
    html = member_hits.content.decode()
    assert "Geheimer Beschreibungstext" not in html
    assert "Geheimer Standort" not in html
    description_search = search_page(member_client, "Geheimer Beschreibungstext")
    assert description_search.context["hits"] == []
    # Inventory managers may search and see the description in their scope.
    inventory_client = account("search-equip-inventory", INVENTORY)[1]
    inv_hits = search_page(inventory_client, "Geheimer Beschreibungstext")
    assert any("INV-BIENEN-1" in hit.title for hit in inv_hits.context["hits"])
    assert "Geheimer Beschreibungstext" in inv_hits.content.decode()
    # Scoped inventory grant only covers its own type/asset.
    other_type = make_type(manager, manager_client, name="Anderer Gerätetyp")
    other_asset = equipment_services.create_asset(
        request, equipment_type_id=other_type.pk, inventory_number="INV-FREMD-2",
        description="Fremder Beschreibungstext", condition="", accessories="",
        storage_location="", max_loan_days=None,
    )
    scoped_user, scoped_client = account(
        "search-equip-scoped", INVENTORY, scope=("equipment", str(asset.pk)),
    )
    assert search_page(scoped_client, "Geheimer Beschreibungstext").context["hits"]
    assert search_page(scoped_client, "Fremder Beschreibungstext").context["hits"] == []
    assert search_page(scoped_client, "INV-FREMD-2").context["hits"] == []
    # Borrower names are never a search field or snippet.
    member.family_name = "Geheimausleiher"
    member.save(update_fields=["family_name"])
    assert search_page(inventory_client, "Geheimausleiher").context["hits"] == []
    assert "Geheimausleiher" not in search_page(manager_client, "Bienenschleuder").content.decode()
    del scoped_user, other_asset


def test_search_equipment_separates_inventory_and_anonymized_occupancy(local_cms):
    manager, manager_client = account(
        "search-equip-occupancy-mgr", INVENTORY,
        PermissionCode.EQUIPMENT_RESERVATION_MANAGE,
        PermissionCode.EQUIPMENT_LOAN_ISSUE,
        PermissionCode.MEMBERS_READ, PermissionCode.MEMBERS_MANAGE,
    )
    make_loans(True, actor=manager)
    type_ = make_type(manager, manager_client, name="Statusgerät")
    request = equipment_request(manager, manager_client)
    loaned_asset = equipment_services.create_asset(
        request, equipment_type_id=type_.pk, inventory_number="OCC-LOANED-1",
        description="", condition="", accessories="", storage_location="", max_loan_days=None,
    )
    free_asset = equipment_services.create_asset(
        request, equipment_type_id=type_.pk, inventory_number="OCC-FREE-2",
        description="", condition="", accessories="", storage_location="", max_loan_days=None,
    )
    _user, _member, member_client = make_equipment_member("search-equip-occupancy-member")
    holder_user, holder_member, _ = make_equipment_member("search-equip-occupancy-holder")
    verify_email(holder_user)
    now = timezone.now()
    Loan.objects.create(
        asset=loaned_asset, member=holder_member, status="active",
        issued_at=now, due_at=now + timedelta(days=3), issued_by=manager,
    )
    member_response = search_page(member_client, "OCC-LOANED-1")
    member_hit = next(
        hit for hit in member_response.context["hits"]
        if hit.module == "equipment" and "OCC-LOANED-1" in hit.snippet
    )
    assert "Bestand: Verfügbar · Belegung: Ausgeliehen" in member_hit.snippet
    html = member_response.content.decode()
    assert holder_member.display_name not in html
    assert holder_user.email not in html
    assert search_page(member_client, holder_member.display_name).context["hits"] == []

    # Inventory-only and crossed scopes never report an unseen loan as free.
    inventory_only = account("search-equip-occupancy-inv", INVENTORY)[1]
    for query in ("OCC-LOANED-1", "OCC-FREE-2"):
        hits = search_page(inventory_only, query).context["hits"]
        assert any(
            "Bestand: Verfügbar · Belegung nicht sichtbar" in hit.snippet
            for hit in hits
        )
        assert all("Belegung: Verfügbar" not in hit.snippet for hit in hits)
    inventory_reservation = account(
        "search-equip-occupancy-inv-res", INVENTORY,
        PermissionCode.EQUIPMENT_RESERVATION_MANAGE,
    )[1]
    loaned_hits = search_page(inventory_reservation, "OCC-LOANED-1").context["hits"]
    assert any("Belegung nicht sichtbar" in hit.snippet for hit in loaned_hits)
    assert all("Ausgeliehen" not in hit.snippet for hit in loaned_hits)
    inventory_loan = account(
        "search-equip-occupancy-inv-loan", INVENTORY,
        PermissionCode.EQUIPMENT_LOAN_ISSUE,
    )[1]
    free_hits = search_page(inventory_loan, "OCC-FREE-2").context["hits"]
    assert any("Belegung nicht sichtbar" in hit.snippet for hit in free_hits)
    assert all("Belegung: Verfügbar" not in hit.snippet for hit in free_hits)
    loaned_full = search_page(manager_client, "OCC-LOANED-1").context["hits"]
    assert any("Belegung: Ausgeliehen" in hit.snippet for hit in loaned_full)
    free_full = search_page(manager_client, "OCC-FREE-2").context["hits"]
    assert any("Belegung: Verfügbar" in hit.snippet for hit in free_full)
    del loaned_asset, free_asset, holder_member


def test_search_orders_member_eligibility_own_orders_and_admin_scope(local_cms):
    manager, manager_client = account(
        "search-order-manager", PermissionCode.ORDERS_MANAGE,
        PermissionCode.MEMBERS_READ, PermissionCode.MEMBERS_MANAGE,
    )
    ensure_ordinary_version(manager, orders=True, loans=True)
    _category, _unit, _supplier, product = make_catalog(manager, manager_client, suffix="-search")
    campaign = make_campaign(
        manager, manager_client, title="Bienenfutter Sammelbestellung",
        product=product, price_mode="fixed", fixed_price_cents=500,
    )
    second_campaign = make_campaign(
        manager, manager_client, title="Fremde Bienenfutter Kampagne",
        product=product, price_mode="fixed", fixed_price_cents=600,
        visibility="board",
    )
    user, member, member_client = make_order_member("search-order-member")
    ineligible_user, _, ineligible_client = make_order_member(
        "search-order-ineligible", kind_key="PASSIVE",
    )
    other_user, other_member, other_client = make_order_member("search-order-other")
    row = CampaignProduct.objects.get(campaign=campaign, product=product)
    order = order_services.create_own_order(
        order_request(user, member_client), campaign.pk, {str(row.pk): 2},
        submission_id=uuid4(),
    )
    assert order.status == "confirmed"
    board_row = CampaignProduct.objects.get(campaign=second_campaign, product=product)
    board_order = order_services.create_offline_order(
        order_request(manager, manager_client), second_campaign.pk, member.pk,
        {str(board_row.pk): 1}, reason="Synthetischer Board-Auftrag",
    )
    assert board_order.status == "confirmed"
    member_titles = search_titles(search_page(member_client, "Bienenfutter"))
    assert "Bienenfutter Sammelbestellung" in member_titles
    assert "Fremde Bienenfutter Kampagne" not in member_titles
    # The hidden board campaign title is neither searchable nor an oracle for
    # the member's own order.
    assert search_page(member_client, "Fremde Bienenfutter Kampagne").context["hits"] == []
    board_hits = search_page(member_client, board_order.order_number).context["hits"]
    board_hit = next(
        hit for hit in board_hits
        if hit.module == "orders" and board_order.order_number in hit.title
    )
    assert board_hit.title == f"Bestellung {board_order.order_number}"
    assert "Fremde Bienenfutter Kampagne" not in board_hit.snippet
    board_order_html = search_page(member_client, board_order.order_number).content.decode()
    assert "Fremde Bienenfutter Kampagne" not in board_order_html
    assert search_page(ineligible_client, "Bienenfutter").context["hits"] == []
    own_order_hits = search_page(member_client, order.order_number)
    assert any(order.order_number in hit.title for hit in own_order_hits.context["hits"])
    assert search_page(other_client, order.order_number).context["hits"] == []
    assert search_page(other_client, board_order.order_number).context["hits"] == []
    assert member.display_name not in search_page(manager_client, order.order_number).content.decode()
    assert str(order.pk) not in search_page(manager_client, order.order_number).content.decode()
    # Admin campaign search is bound to orders.manage scope.
    admin_board_hits = search_page(manager_client, "Fremde Bienenfutter")
    assert any(
        hit.module == "orders" and hit.title == "Fremde Bienenfutter Kampagne"
        for hit in admin_board_hits.context["hits"]
    )
    scoped_user, scoped_client = account(
        "search-order-scoped", PermissionCode.ORDERS_MANAGE,
        scope=("orders", str(campaign.pk)),
    )
    scoped_titles = search_titles(search_page(scoped_client, "Bienenfutter"))
    assert "Bienenfutter Sammelbestellung" in scoped_titles
    assert "Fremde Bienenfutter Kampagne" not in scoped_titles
    detail = reverse("orders_admin:campaign_detail", kwargs={"campaign_id": campaign.pk})
    assert scoped_client.get(detail).status_code == HTTPStatus.OK
    DirectPermissionGrant.objects.filter(
        user=scoped_user, permission=PermissionCode.ORDERS_MANAGE,
    ).update(revoked_at=timezone.now())
    assert search_page(scoped_client, "Bienenfutter").context["hits"] == []
    assert scoped_client.get(detail).status_code == HTTPStatus.FORBIDDEN
    # Own order snapshots remain discoverable by safe fields even when the
    # member is no longer eligible; the campaign title stays hidden.
    member.memberships.update(membership_type=MembershipType.objects.get(key="PASSIVE"))
    ineligible_own_hits = search_page(member_client, order.order_number).context["hits"]
    ineligible_hit = next(
        hit for hit in ineligible_own_hits if hit.module == "orders" and order.order_number in hit.title
    )
    assert ineligible_hit.title == f"Bestellung {order.order_number}"
    assert "Bienenfutter Sammelbestellung" not in ineligible_hit.snippet
    assert "Bienenfutter Sammelbestellung" not in search_page(
        member_client, order.order_number,
    ).content.decode()
    assert search_page(member_client, "Bienenfutter Sammelbestellung").context["hits"] == []
    del second_campaign, ineligible_user, other_user, other_member


def test_search_fees_finance_and_circulars_require_global_privileges(local_cms):
    fees_user, fees_client = account("search-fees-admin", PermissionCode.FEES_MANAGE)
    recipient = FeeRecipient.objects.create(key="SEARCH-FEES", name="Suchverband Bienen")
    item = FeeItem.objects.create(
        key="SEARCH-ITEM", name="Bienenpflegebeitrag", recipient=recipient,
        purpose="Synthetischer Zweck", basis="annual", scope="type", required=True,
    )
    schedule = FeeSchedule.objects.create(year=2091, version=1, created_by=fees_user)
    assert "Bienenpflegebeitrag" in search_titles(search_page(fees_client, "Bienenpflege"))
    assert "Suchverband Bienen" in search_titles(search_page(fees_client, "Suchverband"))
    assert any("2091" in title for title in search_titles(search_page(fees_client, "2091")))
    _, fees_scoped = account("search-fees-scoped", PermissionCode.FEES_MANAGE, scope=("fees", "x"))
    _, _, plain_client = create_profile("search-fees-plain")
    assert search_page(fees_scoped, "Bienenpflege").context["hits"] == []
    assert search_page(plain_client, "Bienenpflege").context["hits"] == []
    finance_user, finance_client = account("search-finance-admin", PermissionCode.PAYMENTS_READ)
    account_row = CashAccount.objects.create(
        name="Suchkonto Bienenkasse", kind="cash", opening_on=timezone.localdate(),
        opening_cents=0, submission_id=uuid4(), created_by=finance_user,
    )
    assert "Suchkonto Bienenkasse" in search_titles(search_page(finance_client, "Bienenkasse"))
    _, finance_scoped = account(
        "search-finance-scoped", PermissionCode.PAYMENTS_READ, scope=("payments", "x"),
    )
    assert search_page(finance_scoped, "Bienenkasse").context["hits"] == []
    assert search_page(plain_client, "Bienenkasse").context["hits"] == []
    editor, editor_client = account(
        "search-circular-editor", EDIT_CONTENT, PUBLISH_CONTENT,
    )
    circular = Circular.objects.create(
        subject="Rundschreiben Bienenjahr", body="Geheimer Rundschreibeninhalt",
        created_by=editor,
    )
    sender, sender_client = account("search-circular-sender", PermissionCode.MEMBERS_CIRCULARS_SEND)
    hits = search_page(editor_client, "Bienenjahr")
    assert "Rundschreiben Bienenjahr" in search_titles(hits)
    assert "Geheimer Rundschreibeninhalt" not in hits.content.decode()
    assert search_page(sender_client, "Bienenjahr").context["hits"] == []
    assert search_page(plain_client, "Bienenjahr").context["hits"] == []
    del fees_user, finance_user, sender, sender_client, item, schedule, account_row, circular


def test_search_autocomplete_limits_bounds_and_constant_query_growth(local_cms):
    manager, manager_client = account(
        "search-growth-admin", PermissionCode.MEMBERS_READ, PermissionCode.MEMBERS_MANAGE,
    )
    for index in range(12):
        Member.objects.create(
            member_number=f"SEARCH-{index:03d}", given_names="Suchhund",
            family_name=f"Biene{index:02d}",
        )

    def count_queries(client, query, **params):
        with CaptureQueriesContext(connection) as captured:
            response = client.get(SEARCH_URL, {"q": query, **params})
            assert response.status_code == HTTPStatus.OK
        return len(captured), response

    baseline, full = count_queries(manager_client, "Suchhund")
    json_baseline, _json = count_queries(manager_client, "Suchhund", format="json")
    data = search_json(manager_client, "Suchhund")
    assert len(data["results"]) <= search.MODULE_LIMIT
    assert len([hit for hit in data["results"] if hit["module"] == "members"]) <= search.AUTOCOMPLETE_MODULE_LIMIT
    assert len(data["results"]) <= search.AUTOCOMPLETE_TOTAL_LIMIT
    # More matching rows must not change the number of queries.
    for index in range(12, 40):
        Member.objects.create(
            member_number=f"SEARCH-{index:03d}", given_names="Suchhund",
            family_name=f"Biene{index:02d}",
        )
    grown, response = count_queries(manager_client, "Suchhund")
    assert grown == baseline, (baseline, grown)
    assert len(response.context["hits"]) <= search.MODULE_LIMIT
    assert grown <= MAX_GROWTH_QUERIES, grown
    # HTML, JSON and empty/too-short results stay bounded and deterministic.
    json_grown, _json = count_queries(manager_client, "Suchhund", format="json")
    assert json_grown == json_baseline and json_grown <= MAX_JSON_QUERIES, json_grown
    assert count_queries(manager_client, "S")[0] <= baseline


def test_search_planned_news_restricted_pages_and_snippet_bounds(local_cms):
    editor, editor_client = account(
        "search-planned-editor", EDIT_CONTENT, PUBLISH_CONTENT,
        PermissionCode.CONTENT_READ_INTERNAL,
    )
    key, old = create_news(editor_client, title="Alt Bienenvolk", audience="public")
    assert cms_publish(editor_client, key, old).status_code == HTTPStatus.FOUND
    assert editor_client.post(cms_path("edit", key), {
        "expected": old.pk, "title": "Geplant Bienenvolk", "description": "",
        "body": "Text", "audience": "public",
    }).status_code == HTTPStatus.FOUND
    new = Document.objects.get(pk=key).draft
    future = timezone.now() + timedelta(hours=2)
    future_text = timezone.localtime(future).strftime("%Y-%m-%dT%H:%M")
    assert editor_client.post(cms_path("publish", key), {
        "expected": new.pk, "confirm": "on", "publish_at": future_text,
        "publication_version": 1,
    }).status_code == HTTPStatus.FOUND
    _user, _member, plain_client = create_profile("search-planned-plain")
    before = search_titles(search_page(plain_client, "Bienenvolk"))
    assert "Alt Bienenvolk" in before and "Geplant Bienenvolk" not in before
    assert search_page(plain_client, "Geplant").context["hits"] == []
    with patch("website.news.timezone.now", return_value=future + timedelta(minutes=1)):
        after = search_titles(search_page(plain_client, "Bienenvolk"))
    assert "Geplant Bienenvolk" in after

    # Restricted pages stay hidden even if a corrupted/local row is published.
    restricted, _ = Document.objects.get_or_create(pk="privacy")
    restricted_revision = Revision.objects.create(
        document=restricted, author=editor,
        payload={"title": "Geheim Bienenvolk", "description": "", "body": "Rechtstext Bienenvolk"},
    )
    restricted.published = restricted_revision
    restricted.save(update_fields=["published"])
    assert "Geheim Bienenvolk" not in search_titles(search_page(plain_client, "Bienenvolk"))

    # Long plain text snippets are normalized, escaped and bounded.
    long_body = "Bienenvolk " + ("x" * 250)
    data = page_data(body=long_body)
    data["title"] = "Lange Bienenvolk Seite"
    data["description"] = ""
    assert editor_client.post(cms_path("edit", "about"), data).status_code == HTTPStatus.FOUND
    about_revision = Document.objects.get(pk="about").draft
    assert cms_publish(editor_client, "about", about_revision).status_code == HTTPStatus.FOUND
    hits = search_page(plain_client, "Lange Bienenvolk").context["hits"]
    page_hit = next(hit for hit in hits if hit.title == "Lange Bienenvolk Seite")
    assert len(page_hit.snippet) == search.SNIPPET_LENGTH
    assert page_hit.snippet.endswith("…")
    assert search.plain_excerpt("A\x00B", limit=10) == "A B"


def test_search_truncates_html_and_autocomplete_totals(monkeypatch, local_cms):
    _user, _member, client = create_profile("search-truncate")

    def adapter(label):
        def load(_ctx, _query, limit):
            return [
                search.SearchHit(
                    module="members", module_label="Mitglieder", icon="member",
                    title=f"{label} {index}", snippet="Synthetischer Treffer", url=SEARCH_URL,
                )
                for index in range(limit)
            ]
        return load

    monkeypatch.setattr(
        search, "MODULES",
        tuple((f"m{index}", f"M{index}", "member", adapter(f"M{index}")) for index in range(7)),
    )
    response = search_page(client, "Demo")
    assert response.status_code == HTTPStatus.OK
    assert search.TOTAL_LIMIT == TOTAL_HITS
    assert len(response.context["hits"]) == search.TOTAL_LIMIT
    assert response.context["truncated"] is True
    assert "weitere Treffer" in response.content.decode()
    payload = search_json(client, "Demo")
    assert search.AUTOCOMPLETE_TOTAL_LIMIT == AUTOCOMPLETE_HITS
    assert len(payload["results"]) == search.AUTOCOMPLETE_TOTAL_LIMIT
    assert payload["truncated"] is True


def test_search_orders_projects_bounded_positions_and_constant_queries(local_cms):
    manager, manager_client = account(
        "search-order-projection-mgr", PermissionCode.ORDERS_MANAGE,
        PermissionCode.MEMBERS_READ, PermissionCode.MEMBERS_MANAGE,
    )
    ensure_ordinary_version(manager, orders=True, loans=True)
    category, unit, supplier, product = make_catalog(manager, manager_client, suffix="-proj")
    campaign = make_campaign(
        manager, manager_client, title="Projektionskampagne", product=product,
        price_mode="variable", tiers=((1, 500),),
    )
    user, member, member_client = member_account(
        "search-order-projection-member", PermissionCode.ORDERS_MANAGE,
    )
    row = CampaignProduct.objects.get(campaign=campaign, product=product)
    order = order_services.create_own_order(
        order_request(user, member_client), campaign.pk, {str(row.pk): 1},
        submission_id=uuid4(),
        preview_token=order_preview_token(campaign, member, {str(row.pk): 1}),
    )
    assert order.status == "reserved"
    extra_products = Product.objects.bulk_create([
        Product(
            category=category, unit=unit, supplier=supplier,
            name=f"Projektpos {index:02d}", description="", is_active=True,
        ) for index in range(60)
    ])
    extra_rows = CampaignProduct.objects.bulk_create([
        CampaignProduct(
            campaign=campaign, product=prod, fixed_unit_price_cents=None,
            min_quantity=1, position=index + 1,
        ) for index, prod in enumerate(extra_products)
    ])

    def item_for(campaign_product, name):
        return OrderItem(
            order=order, campaign_product=campaign_product, product_name=name,
            category_name=category.name, supplier_name=supplier.name,
            unit_name=unit.name, unit_abbreviation=unit.abbreviation,
            quantity=1, unit_price_cents=None, line_total_cents=None,
        )

    OrderItem.objects.bulk_create([item_for(extra_rows[0], "Projektpos 00")])
    with CaptureQueriesContext(connection) as few:
        small = search_page(member_client, order.order_number)
        assert small.status_code == HTTPStatus.OK
    OrderItem.objects.bulk_create([
        item_for(extra_rows[index], f"Projektpos {index:02d}") for index in range(1, 60)
    ])
    with CaptureQueriesContext(connection) as many:
        large = search_page(member_client, order.order_number)
        assert large.status_code == HTTPStatus.OK
    assert len(many) == len(few)
    assert len(many) <= MAX_ORDER_PROJECTION_QUERIES
    item_queries = [query["sql"] for query in many.captured_queries if "orders_orderitem" in query["sql"]]
    assert len(item_queries) <= 1
    hit = next(
        hit for hit in large.context["hits"]
        if hit.module == "orders" and order.order_number in hit.title
    )
    assert hit.snippet.endswith(" …")
    assert "Projektpos 01" not in hit.snippet
    assert len(hit.snippet) <= search.SNIPPET_LENGTH


def test_search_static_assets_cover_focus_loss_and_hidden_listbox():
    root = Path(__file__).resolve().parents[3]
    script = (root / "src/website/static/website/search.js").read_text()
    css = (root / "src/website/static/website/portal.css").read_text()
    template = (root / "src/website/templates/website/search.html").read_text()
    for token in (
        "focusout", "pointerdown", "abortPending", "aria-expanded",
        "Keine Vorschläge gefunden.", "if (status && data.results.length)",
    ):
        assert token in script
    assert ".portal-search-suggestions[hidden]" in css
    assert "display:none" in css
    assert 'role="combobox"' in template and 'role="listbox"' in template
