"""Central read-only PostgreSQL search with fresh ACL checks before hits (#125).

Every adapter receives the current request context and queries only through
existing policy/scope querysets. Unauthorized modules are skipped before
querying their data; snippets are plain text derived from already authorized
rows (never HTML, markup or user-supplied highlighting). Search text is never
logged, persisted, audited or cached. No extra search service, index or
PostgreSQL extension is used.
"""
import re
from dataclasses import dataclass, field
from itertools import islice

from django.contrib.postgres.expressions import ArraySubquery
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import BooleanField, Case, CharField, Exists, F, OuterRef, Q, Value, When
from django.urls import reverse
from django.utils import timezone

from accounts import mfa, role_admin
from accounts.models import DirectPermissionGrant, RoleAssignment
from accounts.read_snapshot import read_snapshot as auth_read_snapshot
from members.selectors import bound_account_state

MIN_QUERY_LENGTH = 2
MAX_QUERY_LENGTH = 120
MODULE_LIMIT = 6
AUTOCOMPLETE_MODULE_LIMIT = 3
TOTAL_LIMIT = 40
AUTOCOMPLETE_TOTAL_LIMIT = 12
SNIPPET_LENGTH = 180
TITLE_LENGTH = 120
SNIPPET_ITEM_LIMIT = 2
CONTROL_LOW = 32
ASCII_DELETE = 127
PAGE_KEY_PATTERN = re.compile(r"^page-[a-z0-9](?:[a-z0-9-]{0,25}[a-z0-9])?$")
EQUIPMENT_OCCUPANCY_LABELS = {
    "loaned": "Ausgeliehen",
    "overdue": "Ausgeliehen",
    "reserved": "Reserviert",
    "available": "Verfügbar",
}


@dataclass(frozen=True)
class SearchHit:
    module: str
    module_label: str
    icon: str
    title: str
    snippet: str
    url: str

    def as_dict(self):
        return {
            "module": self.module,
            "label": self.module_label,
            "icon": self.icon,
            "title": self.title,
            "snippet": self.snippet,
            "url": self.url,
        }


@dataclass(frozen=True)
class SearchContext:
    request: object
    user: object
    active_bound: bool
    grants: frozenset


@dataclass
class HitCollector:
    limit: int
    hits: list = field(default_factory=list)
    seen: set = field(default_factory=set)

    def add(self, key, hit):
        if key in self.seen or len(self.hits) >= self.limit:
            return
        self.seen.add(key)
        self.hits.append(hit)


def clean_query(value):
    if not isinstance(value, str) or not value:
        return ""
    cleaned = "".join(
        " " if ord(char) < CONTROL_LOW or ord(char) == ASCII_DELETE else char
        for char in value
    )
    return cleaned.strip()[:MAX_QUERY_LENGTH].strip()


def plain_excerpt(value, *, limit=SNIPPET_LENGTH):
    text = "".join(
        " " if ord(char) < CONTROL_LOW or ord(char) == ASCII_DELETE else char
        for char in str(value or "")
    )
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[:limit - 1].rstrip() + "…"


def plain_title(value):
    return plain_excerpt(value, limit=TITLE_LENGTH)


MODULE_META = {
    "members": ("Mitglieder", "member"),
    "news_public": ("Nachrichten", "news"),
    "news_internal": ("Interne Nachrichten", "news"),
    "pages": ("Seiten", "pages"),
    "documents": ("Geschützte Dokumente", "lock"),
    "events": ("Termine", "calendar"),
    "equipment": ("Geräte", "wrench"),
    "orders": ("Bestellungen", "tag"),
    "fees": ("Beiträge", "tag"),
    "finance": ("Finanzen", "tag"),
    "circulars": ("Rundschreiben", "mail"),
}


def _hit(module, title, snippet, url):
    label, icon = MODULE_META[module]
    return SearchHit(
        module=module, module_label=label, icon=icon,
        title=plain_title(title), snippet=plain_excerpt(snippet), url=url,
    )


def _principal(request, user=None):
    """Fresh account, session, MFA and membership facts for this search request."""
    if not role_admin.operations_enabled():
        return None, False
    if user is None:
        user = mfa.current_account(request)
    if user is None:
        return None, False
    allowed, active_bound = bound_account_state(user, timezone.localdate())
    return (user, active_bound) if allowed else (None, False)


def _active_grants(user):
    """Cheap read-only grant presence for fail-closed module skipping only."""
    if user is None or user.pk is None or not role_admin.operations_enabled():
        return frozenset()
    now = timezone.now()
    active = Q(valid_from__lte=now, revoked_at__isnull=True) & (
        Q(valid_until__isnull=True) | Q(valid_until__gt=now)
    )
    roles = RoleAssignment.objects.filter(
        active, user_id=user.pk, role__is_active=True,
    ).values_list(
        "role__permissions__permission", "scope_resource", "scope_id",
    )
    direct = DirectPermissionGrant.objects.filter(
        active, user_id=user.pk,
    ).values_list("permission", "scope_resource", "scope_id")
    grants = set()
    for permission, resource, key in (*roles, *direct):
        if not permission:
            continue
        if (resource == "" and key == "") or (resource and key):
            grants.add((permission, resource, key))
    return frozenset(grants)


def _grant_present(grants, codes, *, resource, global_only=False):
    wanted = set(codes)
    for permission, grant_resource, key in grants or ():
        if permission not in wanted:
            continue
        if grant_resource == "" and key == "":
            return True
        if not global_only and grant_resource == resource and key:
            return True
    return False


def _search_members(ctx, query, limit):
    from accounts.permissions import PermissionCode
    from members import member_admin

    if not _grant_present(
        ctx.grants, (PermissionCode.MEMBERS_READ, PermissionCode.MEMBERS_MANAGE), resource="members",
    ):
        return []
    scopes = member_admin.scopes_many(
        ctx.request, PermissionCode.MEMBERS_READ, PermissionCode.MEMBERS_MANAGE,
    )
    if all(value is not None and not value for value in scopes.values()):
        return []
    members = member_admin.visible_from_scopes(
        scopes[PermissionCode.MEMBERS_READ], scopes[PermissionCode.MEMBERS_MANAGE],
    ).filter(
        Q(given_names__icontains=query) | Q(family_name__icontains=query)
        | Q(member_number__icontains=query) | Q(organization_name__icontains=query),
    ).order_by("family_name", "given_names", "member_number", "pk").only(
        "pk", "member_number", "given_names", "family_name", "organization_name", "person_kind",
    )[:limit]
    return [
        _hit("members", row.display_name,
            f"Mitgliedsnummer {row.member_number}",
            reverse("member_admin:detail", kwargs={"key": row.pk}),
        )
        for row in members
    ]


def _search_news_public(ctx, query, limit):
    from website import news

    entries = news.visible(None, limit=limit, search=query, summary=True)
    return [
        _hit("news_public", entry["page"]["title"],
            entry["page"].get("description") or "Öffentliche Nachricht",
            reverse("website:news_detail", kwargs={"key": entry["key"]}),
        )
        for entry in entries
    ]


def _search_news_internal(ctx, query, limit):
    from accounts.permissions import PermissionCode
    from website import news

    if not _grant_present(
        ctx.grants, (PermissionCode.CONTENT_READ_INTERNAL, PermissionCode.CONTENT_READ_BOARD),
        resource="content",
    ):
        return []
    if not news.has_reader_access(ctx.request):
        return []
    entries = news.visible(ctx.request, internal=True, limit=limit, search=query, summary=True)
    return [
        _hit("news_internal", entry["page"]["title"],
            entry["page"].get("description") or "Interne Nachricht",
            reverse("website:news_internal_detail", kwargs={"key": entry["key"]}),
        )
        for entry in entries
    ]


def _search_pages(ctx, query, limit):
    from website import cms
    from website.models import Document

    public_keys = tuple(key for key in cms.PAGES if key not in cms.RESTRICTED)
    base = Document.objects.filter(
        published__isnull=False, archived_at__isnull=True,
    ).filter(Q(pk__in=public_keys) | Q(pk__regex=PAGE_KEY_PATTERN.pattern)).filter(
        Q(published__payload__title__icontains=query)
        | Q(published__payload__description__icontains=query)
        | Q(published__payload__body__icontains=query),
    ).select_related("published").order_by("pk")[:limit]
    hits = []
    for doc in base:
        try:
            revision = cms.checked_revision(doc, doc.published)
            payload = cms.validate(doc.pk, revision.payload)
        except ValidationError:
            continue
        if doc.pk in cms.RESTRICTED or (doc.pk not in cms.PAGES and not cms.is_custom_page(doc.pk)):
            continue
        url = reverse("website:home") if doc.pk == "home" else reverse(
            "website:page", kwargs={"key": doc.pk},
        )
        hits.append(_hit("pages", payload["title"],
            payload.get("description") or payload.get("body") or "Seite",
            url,
        ))
    return hits


def _collect_document_hits(collector, request, query, *, administrative):
    from members import protected_documents as docs

    try:
        rows = docs.visible(request, administrative=administrative)
    except PermissionDenied:
        return
    for doc in rows.filter(title__icontains=query)[:collector.limit]:
        if administrative:
            snippet = "Dokumentverwaltung"
            url = reverse("protected_docs:detail", kwargs={"key": doc.pk})
        else:
            snippet = "Eigenes Dokument" if doc.owner_id else "Vereinsdokument"
            url = reverse("protected_docs:download", kwargs={"key": doc.pk})
        collector.add(("document", doc.pk), _hit("documents", doc.title, snippet, url))

def _search_documents(ctx, query, limit):
    from members import protected_documents as docs

    if not _grant_present(ctx.grants, docs.CODES, resource="documents"):
        return []
    scopes = docs.scopes(ctx.request)
    collector = HitCollector(limit)
    if any(docs.has_scope(scopes[code]) for code in (docs.OWN, docs.SHARED)):
        _collect_document_hits(collector, ctx.request, query, administrative=False)
    if len(collector.hits) < limit and any(
        docs.has_scope(scopes[code]) for code in (docs.MANAGE, docs.APPROVE)
    ):
        _collect_document_hits(collector, ctx.request, query, administrative=True)
    return collector.hits


def _search_events(ctx, query, limit):
    from accounts.permissions import PermissionCode
    from events import selectors

    if not ctx.active_bound and not _grant_present(
        ctx.grants,
        (PermissionCode.EVENTS_MANAGE, PermissionCode.EVENTS_READ_MEMBER,
         PermissionCode.EVENTS_READ_BOARD),
        resource="events",
    ):
        return []
    try:
        rows = selectors.visible_events(ctx.request)
    except PermissionDenied:
        return []
    rows = rows.filter(title__icontains=query).order_by("starts_at", "pk")[:limit]
    hits = []
    for row in rows:
        when = timezone.localtime(row.starts_at).strftime("%d.%m.%Y %H:%M")
        snippet = f"Termin am {when}"
        if row.cancelled:
            snippet += " · abgesagt"
        hits.append(_hit("events", row.title, snippet,
            reverse("events:detail", kwargs={"event_id": row.pk}),
        ))
    return hits


def _scope_covers(scope, *keys):
    if scope is None:
        return True
    return any(str(key) in scope for key in keys if key is not None)


def _equipment_description_allowed(inventory, item):
    if hasattr(item, "equipment_type_id"):
        return _scope_covers(inventory, item.pk, item.equipment_type_id)
    return _scope_covers(inventory, item.pk)


def _equipment_snippet(name, inventory_number, description, *, allowed, status=""):
    parts = [part for part in (name, inventory_number, status) if part]
    snippet = " · ".join(parts)
    if allowed and description:
        snippet += " · " + plain_excerpt(description, limit=80)
    return snippet


def _equipment_status_text(asset):
    from equipment import selectors

    status = selectors.overview_occupancy_status(asset)
    if status == selectors.OVERVIEW_UNKNOWN_STATUS:
        return f"Bestand: {asset.get_status_display()} · Belegung nicht sichtbar"
    label = EQUIPMENT_OCCUPANCY_LABELS.get(status)
    if label is None:
        return f"Bestand: {asset.get_status_display()} · Belegung nicht sichtbar"
    return f"Bestand: {asset.get_status_display()} · Belegung: {label}"


def _equipment_admin_url(item, *, inventory, reservation, issue, loan_return):
    keys = ((item.pk, item.equipment_type_id) if hasattr(item, "equipment_type_id")
            else (item.pk,))
    if _scope_covers(inventory, *keys):
        route = "equipment_admin:type_detail" if not hasattr(item, "equipment_type_id") else (
            "equipment_admin:asset_detail"
        )
        parameter = "type_id" if route.endswith("type_detail") else "asset_id"
        return reverse(route, kwargs={parameter: item.pk})
    if _scope_covers(reservation, *keys):
        return reverse("equipment_admin:reservation_list")
    if _scope_covers(issue, *keys) or _scope_covers(loan_return, *keys):
        return reverse("equipment_admin:loan_list")
    return None


def _add_equipment_catalog(collector, ctx, query, scopes):
    from equipment import access, selectors
    from equipment.models import EquipmentAsset

    inventory = scopes[access.INVENTORY_MANAGE]
    match = Q(equipment_type__name__icontains=query) | Q(inventory_number__icontains=query)
    match |= Q(description__icontains=query) & selectors.asset_scope_filter(inventory)
    base_assets = EquipmentAsset.objects.exclude(status="retired").select_related(
        "equipment_type",
    ).filter(match)
    assets = selectors.annotate_search_assets(
        scopes, base_assets, member_view=True,
    ).order_by("equipment_type__name", "inventory_number", "pk")[:collector.limit]
    for asset in assets:
        snippet = _equipment_snippet(
            asset.equipment_type.name, asset.inventory_number, asset.description,
            allowed=_equipment_description_allowed(inventory, asset),
            status=_equipment_status_text(asset),
        )
        collector.add(("asset", asset.pk), _hit("equipment", asset.equipment_type.name, snippet,
            reverse("equipment:asset_detail", kwargs={"asset_id": asset.pk}),
        ))


def _add_equipment_admin_types(collector, query, scopes, union_scope):
    from equipment import access, selectors
    from equipment.models import EquipmentType

    inventory = scopes[access.INVENTORY_MANAGE]
    type_match = Q(name__icontains=query)
    type_match |= Q(description__icontains=query) & selectors.type_scope_filter(inventory)
    types = EquipmentType.objects.filter(
        selectors.type_scope_filter(union_scope),
    ).filter(type_match).order_by("name", "pk")[:collector.limit]
    for type_ in types:
        url = _equipment_admin_url(
            type_, inventory=inventory, reservation=scopes[access.RESERVATION_MANAGE],
            issue=scopes[access.LOAN_ISSUE], loan_return=scopes[access.LOAN_RETURN],
        )
        if url is None:
            continue
        snippet = "Gerätetyp"
        if _scope_covers(inventory, type_.pk) and type_.description:
            snippet += " · " + plain_excerpt(type_.description, limit=80)
        collector.add(("type", type_.pk), _hit("equipment", type_.name, snippet, url,
        ))


def _add_equipment_admin_assets(collector, query, scopes, union_scope):
    from equipment import access, selectors
    from equipment.models import EquipmentAsset

    inventory = scopes[access.INVENTORY_MANAGE]
    asset_match = Q(equipment_type__name__icontains=query) | Q(inventory_number__icontains=query)
    asset_match |= Q(description__icontains=query) & selectors.asset_scope_filter(inventory)
    base_assets = EquipmentAsset.objects.filter(
        selectors.asset_scope_filter(union_scope),
    ).filter(asset_match).select_related("equipment_type")
    assets = selectors.annotate_search_assets(
        scopes, base_assets, member_view=False,
    ).order_by(
        "equipment_type__name", "inventory_number", "pk",
    )[:collector.limit]
    for asset in assets:
        url = _equipment_admin_url(
            asset, inventory=inventory, reservation=scopes[access.RESERVATION_MANAGE],
            issue=scopes[access.LOAN_ISSUE], loan_return=scopes[access.LOAN_RETURN],
        )
        if url is None:
            continue
        snippet = _equipment_snippet(
            asset.equipment_type.name, asset.inventory_number, asset.description,
            allowed=_equipment_description_allowed(inventory, asset),
            status=_equipment_status_text(asset),
        )
        collector.add(("asset", asset.pk), _hit(
            "equipment", f"{asset.equipment_type.name} · {asset.inventory_number}", snippet, url,
        ))


def _equipment_union_scope(scopes):
    from equipment import access

    values = tuple(scopes[code] for code in access.EQUIPMENT_CODES)
    if any(value is None for value in values):
        return None
    return frozenset().union(*values)


def _add_equipment_own_records(collector, member, query):
    from equipment.models import Loan, Reservation

    match = (
        Q(asset__equipment_type__name__icontains=query)
        | Q(asset__inventory_number__icontains=query)
    )
    reservations = Reservation.objects.filter(member=member).select_related(
        "asset__equipment_type",
    ).filter(match).order_by("-starts_at", "pk")[:collector.limit]
    for reservation in reservations:
        collector.add(("reservation", reservation.pk), _hit("equipment", f"Reservierung · {reservation.asset.equipment_type.name} · "
            f"{reservation.asset.inventory_number}",
            reservation.get_status_display(),
            reverse("equipment:reservation_detail", kwargs={"reservation_id": reservation.pk}),
        ))
    loans = Loan.objects.filter(member=member).select_related(
        "asset__equipment_type",
    ).filter(match).order_by("-issued_at", "pk")[:collector.limit]
    for loan in loans:
        collector.add(("loan", loan.pk), _hit("equipment", f"Ausleihe · {loan.asset.equipment_type.name} · {loan.asset.inventory_number}",
            loan.get_status_display(),
            reverse("equipment:member_loan_detail", kwargs={"loan_id": loan.pk}),
        ))


def _search_equipment(ctx, query, limit):
    from equipment import access

    if not ctx.active_bound and not _grant_present(
        ctx.grants, access.EQUIPMENT_CODES, resource="equipment",
    ):
        return []
    scopes = access.render_scopes(ctx.request)
    member = access.current_member(ctx.request)
    collector = HitCollector(limit)
    if member is not None:
        _add_equipment_catalog(collector, ctx, query, scopes)
    union_scope = _equipment_union_scope(scopes)
    if union_scope is None or union_scope:
        _add_equipment_admin_types(collector, query, scopes, union_scope)
        _add_equipment_admin_assets(collector, query, scopes, union_scope)
    if member is not None:
        _add_equipment_own_records(collector, member, query)
    return collector.hits[:limit]


def _own_order_hit(order):
    title = f"Bestellung {order.order_number}"
    if order.campaign_visible and order.visible_campaign_title:
        title += f" · {order.visible_campaign_title}"
    created = timezone.localtime(order.created_at).strftime("%d.%m.%Y %H:%M")
    snippet = f"{order.get_status_display()} · erfasst {created}"
    names = list(dict.fromkeys(
        name for name in (order.item_names or ()) if name
    ))
    if names:
        snippet += " · " + ", ".join(names[:SNIPPET_ITEM_LIMIT])
        if len(names) > SNIPPET_ITEM_LIMIT:
            snippet += " …"
    return _hit(
        "orders", title, snippet,
        reverse("orders:order_detail", kwargs={"order_id": order.pk}),
    )


def _own_order_filter(query, eligible):
    from orders.models import Order, OrderItem

    item_match = OrderItem.objects.filter(order=OuterRef("pk")).filter(
        Q(product_name__icontains=query) | Q(supplier_name__icontains=query)
        | Q(category_name__icontains=query) | Q(unit_name__icontains=query),
    )
    order_filter = Q(order_number__icontains=query) | Exists(item_match)
    statuses = [
        value for value, label in Order.Status.choices
        if query.casefold() in label.casefold() or query.casefold() in value.casefold()
    ]
    if statuses:
        order_filter |= Q(status__in=statuses)
    if eligible:
        # Campaign title is only a searchable/displayable field while the
        # regular member order UI would show it (members visibility + eligibility).
        order_filter |= Q(campaign__visibility="members", campaign__title__icontains=query)
    return order_filter


def _search_orders(ctx, query, limit):
    from accounts.permissions import PermissionCode
    from orders import access, eligibility, selectors
    from orders.models import Campaign, Order, OrderItem

    if not ctx.active_bound and not _grant_present(
        ctx.grants, (PermissionCode.ORDERS_MANAGE,), resource="orders",
    ):
        return []
    collector = HitCollector(limit)
    member = access.current_member(ctx.request)
    eligible = member is not None and eligibility.member_orders_eligible(
        member, timezone.localdate(),
    )
    if eligible:
        campaigns = selectors.open_member_campaigns().filter(
            Q(title__icontains=query) | Q(description__icontains=query),
        ).only("pk", "title", "description")[:limit]
        for campaign in campaigns:
            collector.add(("campaign", campaign.pk), _hit(
                "orders", campaign.title,
                campaign.description or "Bestellbare Kampagne",
                reverse("orders:campaign_detail", kwargs={"campaign_id": campaign.pk}),
            ))
    if member is not None:
        item_names = OrderItem.objects.filter(order_id=OuterRef("pk")).order_by(
            "campaign_product__position", "pk",
        ).values("product_name")[:SNIPPET_ITEM_LIMIT + 1]
        orders = Order.objects.filter(member=member).filter(
            _own_order_filter(query, eligible),
        )
        if eligible:
            orders = orders.annotate(
                campaign_visible=Case(
                    When(campaign__visibility="members", then=Value(True)),
                    default=Value(False), output_field=BooleanField(),
                ),
                visible_campaign_title=Case(
                    When(campaign__visibility="members", then=F("campaign__title")),
                    default=Value(""), output_field=CharField(),
                ),
            )
        else:
            orders = orders.annotate(
                campaign_visible=Value(False, output_field=BooleanField()),
                visible_campaign_title=Value("", output_field=CharField()),
            )
        orders = orders.annotate(
            item_names=ArraySubquery(item_names),
        ).only("pk", "order_number", "status", "created_at").order_by(
            "-created_at", "-pk",
        )[:limit]
        for order in orders:
            collector.add(("order", order.pk), _own_order_hit(order))
    if _grant_present(ctx.grants, (PermissionCode.ORDERS_MANAGE,), resource="orders"):
        scope = access.scopes(ctx.request)
        if scope is None or scope:
            campaigns = Campaign.objects.filter(access.scope_filter(scope)).filter(
                Q(title__icontains=query) | Q(description__icontains=query),
            ).only("pk", "title", "description", "status").order_by(
                "-updated_at", "pk",
            )[:limit]
            for campaign in campaigns:
                collector.add(("campaign", campaign.pk), _hit(
                    "orders", campaign.title,
                    campaign.description or campaign.get_status_display(),
                    reverse("orders_admin:campaign_detail", kwargs={"campaign_id": campaign.pk}),
                ))
    return collector.hits[:limit]


def _fees_schedule_hits(query, limit):
    from fees.models import FeeSchedule

    schedule_filter = Q(source_note__icontains=query) | Q(decision__icontains=query)
    if query.isascii() and query.isdecimal():
        value = int(query)
        schedule_filter |= Q(year=value) | Q(version=value)
    schedules = FeeSchedule.objects.filter(schedule_filter).only(
        "pk", "year", "version", "approved_at",
    ).order_by("-year", "-version", "pk")[:limit]
    return [
        _hit("fees", f"Jahrestarif {schedule.year} · Version {schedule.version}",
            "Freigegeben" if schedule.approved_at else "Entwurf",
            reverse("fees:detail", kwargs={"schedule_id": schedule.pk}),
        )
        for schedule in schedules
    ]


def _search_fees(ctx, query, limit):
    from fees import access
    from fees.models import FeeItem, FeeRecipient

    if not _grant_present(ctx.grants, access.READ_CODES, resource="fees", global_only=True):
        return []
    if not access.global_permissions(ctx.request):
        return []
    hits = _fees_schedule_hits(query, limit)
    if len(hits) < limit:
        items = FeeItem.objects.filter(
            Q(name__icontains=query) | Q(purpose__icontains=query),
        ).only("pk", "name", "purpose").order_by("name", "pk")[:limit]
        hits.extend([
            _hit("fees", item.name,
                item.purpose or "Beitragsart",
                reverse("fees:catalog", kwargs={"kind": "item"}),
            )
            for item in items
        ])
    if len(hits) < limit:
        recipients = FeeRecipient.objects.filter(name__icontains=query).only(
            "pk", "name",
        ).order_by("name", "pk")[:limit]
        hits.extend([
            _hit("fees", recipient.name, "Empfänger",
                reverse("fees:catalog", kwargs={"kind": "recipient"}),
            )
            for recipient in recipients
        ])
    return hits[:limit]


def _finance_hit(row):
    snippet = f"{row.get_kind_display()} · {'aktiv' if row.is_active else 'inaktiv'}"
    if row.description:
        snippet += " · " + plain_excerpt(row.description, limit=80)
    return _hit("finance", row.name, snippet,
        reverse("cashbook:account_detail", kwargs={"account_id": row.pk}),
    )


def _search_finance(ctx, query, limit):
    from cashbook.models import CashAccount
    from payments import access

    if not _grant_present(
        ctx.grants, access.READ_CODES, resource="payments", global_only=True,
    ):
        return []
    if not access.global_permissions(ctx.request):
        return []
    rows = CashAccount.objects.filter(
        Q(name__icontains=query) | Q(description__icontains=query),
    ).only("pk", "name", "kind", "description", "is_active").order_by("name", "pk")[:limit]
    return [_finance_hit(row) for row in rows]


def _search_circulars(ctx, query, limit):
    from accounts.permissions import PermissionCode
    from circulars import access, selectors

    if not _grant_present(
        ctx.grants, (PermissionCode.CONTENT_EDIT, PermissionCode.CONTENT_PUBLISH),
        resource="content", global_only=True,
    ):
        return []
    if not access.can_read(ctx.request):
        return []
    rows = selectors.admin_circulars(search=query)[:limit]
    return [
        _hit("circulars", row.subject, "Rundschreiben",
            reverse("circulars_admin:detail", kwargs={"circular_id": row.pk}),
        )
        for row in rows
    ]


MODULES = (
    ("members", "Mitglieder", "member", _search_members),
    ("news_public", "Nachrichten", "news", _search_news_public),
    ("news_internal", "Interne Nachrichten", "news", _search_news_internal),
    ("pages", "Seiten", "pages", _search_pages),
    ("documents", "Geschützte Dokumente", "lock", _search_documents),
    ("events", "Termine", "calendar", _search_events),
    ("equipment", "Geräte", "wrench", _search_equipment),
    ("orders", "Bestellungen", "tag", _search_orders),
    ("fees", "Beiträge", "tag", _search_fees),
    ("finance", "Finanzen", "tag", _search_finance),
    ("circulars", "Rundschreiben", "mail", _search_circulars),
)


def _empty_result(query, *, too_short, autocomplete):
    return {
        "query": query,
        "too_short": too_short,
        "hits": [],
        "truncated": False,
        "autocomplete": autocomplete,
    }


def search(request, raw_query, *, autocomplete=False, user=None):
    """Run the bounded search for the current request; never leaks hidden modules."""
    query = clean_query(raw_query)
    if len(query) < MIN_QUERY_LENGTH:
        return _empty_result(query, too_short=bool(query), autocomplete=autocomplete)
    if user is None:
        user = mfa.current_account(request)
    if user is None or not role_admin.operations_enabled():
        return _empty_result(query, too_short=False, autocomplete=autocomplete)
    module_limit = AUTOCOMPLETE_MODULE_LIMIT if autocomplete else MODULE_LIMIT
    total_limit = AUTOCOMPLETE_TOTAL_LIMIT if autocomplete else TOTAL_LIMIT
    hits = []
    with auth_read_snapshot(user):
        principal, active_bound = _principal(request, user)
        if principal is None:
            return _empty_result(query, too_short=False, autocomplete=autocomplete)
        ctx = SearchContext(request, principal, active_bound, _active_grants(principal))
        for _key, _label, _icon, adapter in MODULES:
            try:
                module_hits = adapter(ctx, query, module_limit)
            except PermissionDenied:
                module_hits = []
            hits.extend(islice(module_hits, module_limit))
    truncated = len(hits) > total_limit
    return {
        "query": query,
        "too_short": False,
        "hits": hits[:total_limit],
        "truncated": truncated,
        "autocomplete": autocomplete,
    }
