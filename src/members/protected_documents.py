"""Private PDF storage and explicit object authorization; no CMS media references."""
from hashlib import sha256
from uuid import UUID, uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import F, Max, Q, Sum
from django.http import Http404
from django.utils import timezone

from accounts import policy, role_admin
from accounts.permissions import PermissionCode
from accounts.request_cache import read_cached
from website.pdf_validation import MAX_PDF_BYTES, validate_pdf

from . import member_admin
from .models import Member, ProtectedDocument, ProtectedDocumentEvent, ProtectedDocumentRevision
from .selectors import active_member

OWN = PermissionCode.DOCUMENTS_READ_OWN
SHARED = PermissionCode.DOCUMENTS_READ_SHARED
MANAGE = PermissionCode.DOCUMENTS_MANAGE
APPROVE = PermissionCode.DOCUMENTS_APPROVE
CODES = (OWN, SHARED, MANAGE, APPROVE)
MAX_STORAGE = 128 * 1024 * 1024
MAX_REVISIONS = 2000


def context(actor, key=""):
    return policy.AccessContext(user_id=actor.pk, active_membership=True, resource="documents",
                                object_id=str(key), object_allowed=True)


def scopes(request):
    def load():
        if request.method in {"GET", "HEAD"}:
            return policy.local_object_scopes_batch_request(request, CODES, resource="documents", require_mfa=True)
        actor = member_admin.actor_for(request)
        if actor is None:
            return dict.fromkeys(CODES, frozenset())
        return {code: policy.object_scopes_request(request, code, context=context(actor)) for code in CODES}

    return read_cached(request, "private-document-render-scopes", load)


def has_scope(scope):
    return scope is None or bool(scope)


def scope_filter(scope):
    if scope is None:
        return Q()
    keys = []
    for key in scope:
        try:
            keys.append(UUID(key))
        except (ValueError, TypeError):
            continue
    return Q(pk__in=keys)


def member_for_reader(request):
    def load():
        member = Member.objects.filter(user_id=request.user.pk).first()
        return member if active_member(member, timezone.localdate()) else None

    return read_cached(request, "private-document-reader-member", load)


def can_read_own(request):
    return has_scope(scopes(request)[OWN]) and member_for_reader(request) is not None


def can_read_shared(request):
    return has_scope(scopes(request)[SHARED]) and member_for_reader(request) is not None


def can_admin(request):
    grants = scopes(request)
    return any(has_scope(grants[code]) for code in (MANAGE, APPROVE))


def can_create(request):
    return scopes(request)[MANAGE] is None


def metadata():
    # Never select PDF bytes for list, navigation, audit or document metadata.
    return ProtectedDocument.objects.select_related("owner", "draft", "published").defer(
        "draft__payload", "published__payload",
    )


def visible(request, *, administrative, audience=None):
    grants = scopes(request)
    docs = metadata().order_by("-updated_at", "pk")
    if administrative:
        if not any(has_scope(grants[code]) for code in (MANAGE, APPROVE)):
            raise PermissionDenied
        return docs.filter(scope_filter(grants[MANAGE]) | scope_filter(grants[APPROVE])) if (
            grants[MANAGE] is not None and grants[APPROVE] is not None
        ) else docs
    if not any(has_scope(grants[code]) for code in (OWN, SHARED)):
        raise PermissionDenied
    member = member_for_reader(request)
    if member is None:
        raise PermissionDenied
    # Draft state and activity must not affect the ordinary reader's listing.
    own = Q(owner=member) & scope_filter(grants[OWN])
    shared = Q(owner__isnull=True) & scope_filter(grants[SHARED])
    if audience == "own" and not has_scope(grants[OWN]):
        raise PermissionDenied
    if audience == "shared" and not has_scope(grants[SHARED]):
        raise PermissionDenied
    visibility = own if audience == "own" else shared if audience == "shared" else own | shared
    return ProtectedDocument.objects.select_related("published").defer(
        "published__payload", "draft", "created_by", "generation",
    ).filter(published__isnull=False, published__document_id=F("pk")).filter(
        visibility,
    ).order_by("-published__created_at", "pk")


def member_documents(request, member):
    """Administrative projection for an already authorized member detail."""
    if not can_admin(request):
        return None
    return visible(request, administrative=True).filter(owner_id=member.pk)


def allowed(request, actor, code, key):
    return actor is not None and policy.allows_request(request, code, context=context(actor, key))


def admin_document(request, key):
    actor = member_admin.actor_for(request)
    if not any(allowed(request, actor, code, key) for code in (MANAGE, APPROVE)):
        raise Http404
    doc = metadata().filter(pk=key).first()
    if doc is None:
        raise Http404
    return doc


def reader_document(request, key):
    actor = member_admin.actor_for(request)
    if actor is None:
        raise Http404
    member = Member.objects.filter(user_id=actor.pk).first()
    if not active_member(member, timezone.localdate()):
        raise Http404
    doc = ProtectedDocument.objects.select_related("published").defer("published__payload").filter(
        pk=key, published__isnull=False, published__document_id=F("pk"),
    ).first()
    if doc is None or (doc.owner_id is not None and doc.owner_id != member.pk):
        raise Http404
    code = OWN if doc.owner_id else SHARED
    if not allowed(request, actor, code, key):
        raise Http404
    return doc


def snapshot(doc):
    return {"title": doc.title, "owner": str(doc.owner_id) if doc.owner_id else "Gemeinschaftlich",
            "draft": doc.draft.number if doc.draft_id else None,
            "published": doc.published.number if doc.published_id else None}


def audit(doc, actor, action, before, reason=""):
    ProtectedDocumentEvent.objects.create(document=doc, actor=actor, action=action,
                                          before=before, after=snapshot(doc), reason=reason)


def check_quota(size):
    revisions = ProtectedDocumentRevision.objects
    if revisions.count() >= MAX_REVISIONS or revisions.aggregate(total=Sum("size", default=0))["total"] + size > MAX_STORAGE:
        raise ValidationError("Speicherkontingent für geschützte Dokumente ausgeschöpft.")


def lock_actor(request):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    if actor is None:
        raise PermissionDenied
    return actor


def check_owner_access(request, owner):
    if owner is not None and not any(member_admin.allowed(request, owner, code)
                                    for code in (member_admin.READ, member_admin.MANAGE)):
        raise PermissionDenied


def append_revision(doc, actor, raw):
    check_quota(len(raw))
    number = (doc.revisions.aggregate(last=Max("number"))["last"] or 0) + 1
    doc.draft = ProtectedDocumentRevision.objects.create(
        document=doc, number=number, payload=raw, size=len(raw),
        sha256=sha256(raw).hexdigest(), author=actor,
    )
    fields = ["draft", "generation", "updated_at"]
    if doc.owner_id is not None:
        doc.published = doc.draft
        fields.append("published")
    doc.generation += 1
    doc.save(update_fields=fields)


def create(request, *, title, owner, upload):
    actor = member_admin.actor_for(request)
    key = uuid4()
    if not allowed(request, actor, MANAGE, key):
        raise PermissionDenied
    check_owner_access(request, owner)
    title = title.strip()
    if not title or len(title) > 180:
        raise ValidationError("Bitte eine Bezeichnung mit maximal 180 Zeichen angeben.")
    raw = validate_pdf(upload)
    return create_validated(request, key, title, owner, raw)


@transaction.atomic
def create_validated(request, key, title, owner, raw):
    actor = lock_actor(request)
    if not allowed(request, actor, MANAGE, key):
        raise PermissionDenied
    check_owner_access(request, owner)
    doc = ProtectedDocument.objects.create(pk=key, title=title, owner=owner, created_by=actor)
    append_revision(doc, actor, raw)
    audit(doc, actor, "create_personal" if doc.owner_id else "create", {})
    return doc


def locked_document(request, key, code, expected):
    actor = lock_actor(request)
    if not allowed(request, actor, code, key):
        raise PermissionDenied
    doc = ProtectedDocument.objects.select_for_update().filter(pk=key).first()
    if doc is None:
        raise Http404
    if doc.generation != expected:
        raise ValidationError("Der Stand wurde inzwischen geändert. Bitte neu laden.")
    # Resolve pointer metadata only, not the binary column.
    for field in ("draft", "published"):
        revision_id = getattr(doc, field + "_id")
        if revision_id:
            revision = doc.revisions.defer("payload").filter(pk=revision_id).first()
            if revision is None:
                raise ValidationError("Ungültiger Dokumentstand.")
            setattr(doc, field, revision)
    return doc, actor


def require_reason(reason):
    if not reason.strip() or len(reason) > 300:
        raise ValidationError("Bitte einen Änderungsgrund mit maximal 300 Zeichen angeben.")


def upload_revision(request, key, *, expected, upload, reason):
    actor = member_admin.actor_for(request)
    if not allowed(request, actor, MANAGE, key):
        raise PermissionDenied
    require_reason(reason)
    raw = validate_pdf(upload)
    return append_validated(request, key, expected, raw, reason)


@transaction.atomic
def append_validated(request, key, expected, raw, reason):
    doc, actor = locked_document(request, key, MANAGE, expected)
    before = snapshot(doc)
    append_revision(doc, actor, raw)
    audit(doc, actor, "personal_update" if doc.owner_id else "revision", before, reason)
    return doc


@transaction.atomic
def publish(request, key, *, expected, confirm, reason, withdraw=False):
    # The immutable recipient determines the permission, never a submitted audience.
    personal = ProtectedDocument.objects.filter(pk=key, owner__isnull=False).exists()
    code = MANAGE if personal else APPROVE
    doc, actor = locked_document(request, key, code, expected)
    require_reason(reason)
    if not confirm:
        raise ValidationError("Bitte Änderung ausdrücklich bestätigen.")
    before = snapshot(doc)
    if withdraw:
        if not doc.published_id:
            raise ValidationError("Keine Freigabe vorhanden.")
        doc.published = None
    else:
        if not doc.draft_id or doc.draft_id == doc.published_id:
            raise ValidationError("Keine neue Version zur Freigabe vorhanden.")
        doc.published = doc.draft
    doc.generation += 1
    doc.save(update_fields=["published", "generation", "updated_at"])
    action = "withdraw" if withdraw else "publish"
    if personal:
        action = "recall_personal" if withdraw else "publish_personal"
    audit(doc, actor, action, before, reason)
    return doc


def download_bytes(doc, revision_id):
    revision = doc.revisions.filter(pk=revision_id).only("payload", "size", "sha256").first()
    if revision is None:
        raise Http404
    raw = bytes(revision.payload)
    if len(raw) != revision.size or len(raw) > MAX_PDF_BYTES or sha256(raw).hexdigest() != revision.sha256:
        raise Http404
    return raw
