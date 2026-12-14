"""Read-time publication selection; never expose protected titles to public readers."""
from urllib.parse import urlencode

from django.core.exceptions import ValidationError
from django.db.models import Case, DateTimeField, F, OuterRef, Q, Subquery, When
from django.db.models.functions import Coalesce
from django.utils import timezone

from accounts import role_admin
from accounts.permissions import PermissionCode

from . import cms
from .models import Document, Publication


def read_code(audience):
    if not isinstance(audience, str):
        return None
    return {
        "internal": PermissionCode.CONTENT_READ_INTERNAL,
        "board": PermissionCode.CONTENT_READ_BOARD,
    }.get(audience)


def allowed(request, key, audience, *, internal=False):
    if not role_admin.local_enabled():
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
    return {audience: cms.permission_scopes(request, code) for audience, code in cms.READ_CODES.items()}


def has_reader_access(request):
    return any(scopes is None or bool(scopes) for scopes in reader_scopes(request).values())


def page_number(request):
    try:
        value = int(request.GET.get("page", "1"))
    except ValueError:
        return 1
    return min(10000, max(1, value))


def pagination(number, more, search=""):
    def query(page):
        return "?" + urlencode({"page": page, **({"q": search} if search else {})})
    return {"previous_url": query(number - 1) if number > 1 else None,
            "next_url": query(number + 1) if more else None, "page_number": number}


def visible(request, *, internal=False, key=None, limit=30, offset=0, search="", summary=False):
    if not role_admin.local_enabled() or (key is not None and not cms.is_news(key)):
        return []
    if internal and (request is None or not request.user.is_authenticated):
        return []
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
    results = []
    skipped = 0
    for doc in docs.iterator(chunk_size=10):
        try:
            revision = effective(doc, now)
            if revision is None:
                continue
            audience = revision.payload.get("audience") if isinstance(revision.payload, dict) else None
            if not isinstance(audience, str) or audience not in scopes or (scopes[audience] is not None and doc.pk not in scopes[audience]):
                continue
            if key is not None and not allowed(request, doc.pk, audience, internal=internal):
                continue
            payload = cms.validate(doc.pk, revision.payload)
        except ValidationError:
            continue
        if skipped < offset:
            skipped += 1
            continue
        if summary:
            payload = {name: payload[name] for name in ("title", "description", "audience")}
        results.append({"key": doc.pk, "page": payload, "published_at": doc.effective_created})
        if len(results) >= limit:
            break
    return results
