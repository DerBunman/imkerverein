"""Read-time publication selection; never expose protected titles to public readers."""
from django.db.models import Q
from django.utils import timezone

from accounts import role_admin
from accounts.permissions import PermissionCode

from . import cms
from .models import Document


def read_code(audience):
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


def visible(request, *, internal=False, key=None, limit=30):
    if not role_admin.local_enabled() or (key is not None and not cms.is_news(key)):
        return []
    if internal and not request.user.is_authenticated:
        return []
    now = timezone.now()
    audiences = ("internal", "board") if internal else ("public",)
    due = Q(scheduled__isnull=False, scheduled_for__lte=now)
    docs = Document.objects.filter(key__startswith="news-", archived_at__isnull=True).filter(
        (due & Q(scheduled__payload__audience__in=audiences))
        | (~due & Q(published__payload__audience__in=audiences)),
    ).select_related("published", "scheduled").order_by("-published__created_at", "-scheduled__created_at", "key")
    if key:
        docs = docs.filter(pk=key)
    results = []
    for doc in docs[:100 if internal else limit]:
        revision = effective(doc, now)
        if revision is None:
            continue
        audience = revision.payload.get("audience") if isinstance(revision.payload, dict) else None
        if not allowed(request, doc.pk, audience, internal=internal):
            continue
        try:
            payload = cms.validate(doc.pk, revision.payload)
        except cms.ValidationError:
            continue
        results.append({"key": doc.pk, "page": payload})
        if len(results) >= limit:
            break
    return results
