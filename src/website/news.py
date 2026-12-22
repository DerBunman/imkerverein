"""Read-time publication selection; never expose protected titles to public readers."""
from urllib.parse import urlencode

from django.core.exceptions import ValidationError
from django.db.models import Case, DateTimeField, F, OuterRef, Q, Subquery, When
from django.db.models.functions import Coalesce
from django.utils import timezone
from django.utils.text import Truncator

from accounts import role_admin
from accounts.permissions import PermissionCode

from . import cms, media, news_projection
from .models import Document, MediaAsset, Publication


def read_code(audience):
    if not isinstance(audience, str):
        return None
    return {
        "internal": PermissionCode.CONTENT_READ_INTERNAL,
        "board": PermissionCode.CONTENT_READ_BOARD,
    }.get(audience)


def allowed(request, key, audience, *, internal=False):
    if not role_admin.operations_enabled():
        return False
    if not internal:
        return audience == "public"
    code = read_code(audience)
    return code is not None and cms.has_permission(request, key, code)


def effective(doc, now):
    if doc.archived_at is not None:
        return None
    revision = doc.scheduled if doc.scheduled_id and doc.scheduled_for and doc.scheduled_for <= now else doc.published
    return cms.checked_revision(doc, revision)


def reader_scopes(request):
    projection = cms.permission_scopes_many(request, *cms.READ_CODES.values())
    return {audience: projection[code] for audience, code in cms.READ_CODES.items()}


def has_reader_access(request):
    return any(scopes is None or bool(scopes) for scopes in reader_scopes(request).values())


def page_number(request):
    try:
        value = int(request.GET.get("page", "1"))
    except ValueError:
        return 1
    return min(10000, max(1, value))


def pagination(number, total, size, search="", *, filters=None):
    def query(page):
        return "?" + urlencode({"page": page, **({"q": search} if search else {}), **(filters or {})})
    last = max(1, (total + size - 1) // size)
    number = min(number, last)
    links = []
    previous = 0
    for page in sorted({1, last, *range(max(1, number - 2), min(last, number + 2) + 1)}):
        if previous and page > previous + 1:
            links.append({"ellipsis": True})
        links.append({"number": page, "url": query(page), "current": page == number})
        previous = page
    return {
        "pagination_enabled": True, "total_count": total, "page_number": number,
        "page_count": last, "first_result": (number - 1) * size + 1 if total else 0,
        "last_result": min(number * size, total),
        "previous_url": query(number - 1) if number > 1 else None,
        "next_url": query(number + 1) if number < last else None,
        "page_links": links, "last_page_url": query(last),
    }


def teaser(payload):
    """Plain-text excerpt and first image from the validated effective revision."""
    parts = []
    first_image = None

    def visit(node):
        nonlocal first_image
        if node["type"] == "mediaImage" and first_image is None:
            first_image = node["attrs"]
        elif node["type"] == "text":
            parts.append(node["text"])
        for child in node.get("content", []):
            visit(child)

    if "rich" in payload:
        visit(payload["rich"])
        fallback = " ".join(parts)
    else:
        fallback = payload.get("body", "")
    excerpt = Truncator(" ".join((payload["description"] or fallback).split())).chars(280)
    if "cover_image" in payload:
        asset_id = payload["cover_image"]
        first_image = {"id": asset_id} if asset_id else None
    return excerpt, first_image


def add_teaser_images(results, *, internal):
    candidates = [entry.pop("_teaser_image", None) for entry in results]
    ids = {candidate["id"] for candidate in candidates if candidate}
    if not ids:
        return
    assets = {str(asset.pk): asset for asset in MediaAsset.objects.filter(
        pk__in=ids, suffix__in=media.MIMES,
    ).only("pk", "document_id", "audience", "suffix", "alt", "caption", "width", "height", "variants")}
    for entry, candidate in zip(results, candidates, strict=True):
        if not candidate:
            continue
        asset = assets.get(candidate["id"])
        if asset and asset.document_id == entry["key"] and asset.audience == entry["page"]["audience"]:
            entry["image"] = {
                **media.image_info(asset, internal=internal),
                "alt": candidate.get("alt", asset.alt),
            }


def visible(request, *, internal=False, key=None, limit=30, offset=0, search="", summary=False,
            teasers=False, include_total=False, full_first=0):
    if not role_admin.operations_enabled() or (key is not None and not cms.is_news(key)):
        return ([], 0) if include_total else []
    if internal and (request is None or not request.user.is_authenticated):
        return ([], 0) if include_total else []
    now = timezone.now()
    if internal:
        # Direct detail/media access runs the object policy below; no list snapshot needed.
        scopes = reader_scopes(request) if key is None else dict.fromkeys(cms.READ_CODES)
    else:
        scopes = {"public": None}
    due = Q(scheduled__isnull=False, scheduled_for__lte=now)
    allowed_filter = Q(pk__in=[])
    for audience, object_scopes in scopes.items():
        allowed_filter |= cms.scope_q(object_scopes) & (
            (due & Q(scheduled__payload__audience=audience))
            | (~due & Q(published__payload__audience=audience))
        )
    published_at = Publication.objects.filter(
        revision_id=OuterRef("published_id"), action="publish",
    ).order_by("-pk").values("effective_at")[:1]
    docs = Document.objects.filter(key__startswith="news-", archived_at__isnull=True).filter(
        allowed_filter,
    ).select_related("published", "scheduled").annotate(
        effective_created=Case(When(due, then=F("scheduled_for")),
                               default=Coalesce(Subquery(published_at), F("published__created_at")),
                               output_field=DateTimeField()),
    ).order_by("-effective_created", "key")
    if key:
        docs = docs.filter(pk=key)
    if search:
        docs = docs.filter((due & Q(scheduled__payload__title__icontains=search))
                           | (~due & Q(published__payload__title__icontains=search)))
    # Exact SQL count/slice only when every matching effective revision has
    # validation evidence for the current unchanged payload. Legacy/corrupt
    # rows retain the exhaustive fail-closed read path, including exact totals.
    if include_total and key is None:
        checked = docs.annotate(news_verified=news_projection.verified_expression(due))
        if not checked.filter(news_verified=False).exists():
            verified = checked.filter(news_verified=True)
            total = verified.count()
            page, _, rejected = collect_entries(
                verified[offset:offset + limit], request, scopes, now, internal=internal,
                key=key, limit=limit, offset=0, summary=summary, teasers=teasers,
                include_total=False, full_first=full_first,
            )
            if not rejected:
                if teasers:
                    add_teaser_images(page, internal=internal)
                return page, total

    results, total, _ = collect_entries(
        docs, request, scopes, now, internal=internal, key=key, limit=limit, offset=offset,
        summary=summary, teasers=teasers, include_total=include_total, full_first=full_first,
    )
    if teasers:
        add_teaser_images(results, internal=internal)
    return (results, total) if include_total else results


def visible_public_keys(keys, *, now=None):
    """Bounded batch check equivalent to visible(None, key=key, summary=True)."""
    if not role_admin.operations_enabled():
        return set()
    key_list = [
        key for key in dict.fromkeys(keys)
        if cms.is_news(key)
    ]
    if not key_list:
        return set()
    now = now or timezone.now()
    due = Q(scheduled__isnull=False, scheduled_for__lte=now)
    allowed_filter = (
        (due & Q(scheduled__payload__audience="public"))
        | (~due & Q(published__payload__audience="public"))
    )
    docs = Document.objects.filter(
        pk__in=key_list, key__startswith="news-", archived_at__isnull=True,
    ).filter(allowed_filter).select_related("published", "scheduled")
    found = set()
    for doc in docs:
        try:
            revision = effective(doc, now)
            if revision is None:
                continue
            payload = revision.payload
            if not isinstance(payload, dict) or payload.get("audience") != "public":
                continue
            cms.validate(doc.pk, payload)
        except ValidationError:
            continue
        found.add(doc.pk)
    return found


def collect_entries(docs, request, scopes, now, *, internal, key, limit, offset, summary,
                    teasers, include_total, full_first):
    results = []
    total = 0
    rejected = False
    for doc in docs.iterator(chunk_size=10):
        try:
            revision = effective(doc, now)
            if revision is None:
                rejected = True
                continue
            audience = revision.payload.get("audience") if isinstance(revision.payload, dict) else None
            if (not isinstance(audience, str) or audience not in scopes
                    or (scopes[audience] is not None and doc.pk not in scopes[audience])):
                rejected = True
                continue
            if key is not None and not allowed(request, doc.pk, audience, internal=internal):
                rejected = True
                continue
            payload = cms.validate(doc.pk, revision.payload)
        except ValidationError:
            rejected = True
            continue
        total += 1
        if total <= offset or len(results) >= limit:
            continue
        entry = {"key": doc.pk, "published_at": doc.effective_created}
        if teasers:
            entry["excerpt"], entry["_teaser_image"] = teaser(payload)
        if summary and len(results) >= full_first:
            payload = {name: payload[name] for name in ("title", "description", "audience")}
        entry["page"] = payload
        results.append(entry)
        if len(results) >= limit and not include_total:
            break
    return results, total, rejected
