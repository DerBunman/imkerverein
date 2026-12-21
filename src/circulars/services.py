"""Transactional draft, preview and confirmed immediate-send services (#48)."""
import json
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from accounts import role_admin
from notifications import mail, outbox

from . import access, recipients, rendering
from . import notifications as circular_notifications
from .models import Circular, CircularAudit, CircularDispatch, CircularRecipient

BULK_CHUNK = 500


def _uuid(value):
    try:
        return UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return None


def _audit(actor, action, circular, details):
    return CircularAudit.objects.create(
        circular=circular, actor=actor, action=action, details=details,
    )


def _role_names(roles):
    return [role.name for role in roles]


def _role_snapshot(plan):
    return [
        {"id": row["id"], "name": row["name"], "recipient_count": row["recipient_count"]}
        for row in plan.roles
    ]


def _mode_label(mode):
    return dict(Circular.RecipientMode.choices).get(mode, mode)


@transaction.atomic
def create_circular(request, *, subject):
    role_admin.lock_control()
    actor = access.actor(request, lock=True)
    access.require_edit_for(request, actor)
    subject = rendering.validate_subject(subject)
    circular = Circular.objects.create(
        subject=subject, rich=None, body="",
        recipient_mode=Circular.RecipientMode.ALL_ACTIVE, created_by=actor,
    )
    _audit(actor, "circular_created", circular, {
        "subject": circular.subject,
        "recipient_mode": _mode_label(circular.recipient_mode),
    })
    return circular


def _validate_payload(data):
    if not isinstance(data, dict) or not isinstance(data.get("payload"), dict):
        raise ValidationError("Ungültige Eingaben.")
    payload = data["payload"]
    subject = rendering.validate_subject(payload.get("subject"))
    mode = payload.get("recipient_mode")
    if mode not in dict(Circular.RecipientMode.choices):
        raise ValidationError("Ungültige Empfängerauswahl.")
    raw_rich = payload.get("rich")
    raw_body = payload.get("body")
    if raw_rich is not None:
        document = rendering.validate_content(raw_rich)
        _html, body = rendering.render_bodies(document, origin=rendering.canonical_origin())
    else:
        document = None
        if not isinstance(raw_body, str) or len(raw_body) > rendering.MAX_BODY_LENGTH:
            raise ValidationError("Ungültiger Inhalt.")
        plain_document = rendering.content_document(None, raw_body)
        rendering.render_bodies(plain_document, origin=rendering.canonical_origin())
        body = raw_body
    role_values = list(payload.get("roles") or ())
    if mode == Circular.RecipientMode.ROLES:
        roles = recipients.resolve_roles(role_values)
        if not roles:
            raise ValidationError("Bitte mindestens eine aktive Rolle auswählen.")
    else:
        roles = []
    return {
        "subject": subject, "rich": document, "body": body,
        "recipient_mode": mode, "roles": roles,
    }


@transaction.atomic
def update_circular(request, circular_id, expected, data):
    role_admin.lock_control()
    actor = access.actor(request, lock=True)
    access.require_edit_for(request, actor)
    key = _uuid(circular_id)
    circular = Circular.objects.select_for_update().filter(pk=key).first() if key else None
    if circular is None:
        raise PermissionDenied
    if CircularDispatch.objects.filter(circular=circular).exists():
        raise ValidationError("Bestätigte Rundschreiben können nicht mehr bearbeitet werden.")
    if type(expected) is not int or expected != circular.revision:
        raise ValidationError("Der Entwurf wurde inzwischen geändert. Bitte neu laden.")
    values = _validate_payload(data)
    previous_roles = list(circular.roles.all().order_by("name", "pk"))
    changes = {}
    if circular.subject != values["subject"]:
        changes["subject"] = {"before": circular.subject, "after": values["subject"]}
    if (circular.rich, circular.body) != (values["rich"], values["body"]):
        changes["content"] = {"before": "Vorherige Fassung", "after": "Neue Fassung"}
    if circular.recipient_mode != values["recipient_mode"]:
        changes["recipient_mode"] = {
            "before": _mode_label(circular.recipient_mode),
            "after": _mode_label(values["recipient_mode"]),
        }
    previous_role_names = _role_names(previous_roles)
    new_role_names = _role_names(values["roles"])
    if previous_role_names != new_role_names:
        changes["roles"] = {"before": previous_role_names, "after": new_role_names}
    if not changes:
        return circular
    circular.subject = values["subject"]
    circular.rich = values["rich"]
    circular.body = values["body"]
    circular.recipient_mode = values["recipient_mode"]
    circular.revision += 1
    circular.save(update_fields=[
        "subject", "rich", "body", "recipient_mode", "revision", "updated_at",
    ])
    circular.roles.set(values["roles"])
    _audit(actor, "circular_updated", circular, {
        "subject": circular.subject, "changes": changes,
    })
    return circular


def _preview_token(circular, roles, plan, content_digest_value, restore_generation):
    payload = json.dumps({
        "circular": str(circular.pk), "revision": circular.revision,
        "subject": circular.subject, "mode": circular.recipient_mode,
        "role_ids": sorted(str(role.pk) for role in roles),
        "recipient_digest": plan.recipient_digest,
        "content_digest": content_digest_value,
        "restore_generation": restore_generation,
    }, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return outbox.digest(payload, "circular.preview")


def preview_context(circular):
    """Compute fresh content, rendered bodies, recipient aggregates and token."""
    document = rendering.content_document(circular.rich, circular.body)
    body_html, body_plain = rendering.render_bodies(
        document, origin=rendering.dispatch_origin(),
    )
    subject = rendering.validate_subject(circular.subject)
    roles = recipients.circular_roles(circular)
    plan = recipients.compute_plan(circular.recipient_mode, roles)
    html_text = str(body_html)
    content_digest_value = circular_notifications.content_digest(
        subject, document, html_text, body_plain,
    )
    token = _preview_token(
        circular, roles, plan, content_digest_value, outbox.restore_generation(),
    )
    return {
        "document": document,
        "body_html": body_html,
        "body_plain": body_plain,
        "subject": subject,
        "roles": roles,
        "plan": plan,
        "preview_token": token,
        "content_digest": content_digest_value,
    }


def _confirmed_preview(circular, expected, preview_token):
    if CircularDispatch.objects.filter(circular=circular).exists():
        raise ValidationError("Dieses Rundschreiben wurde bereits bestätigt und versendet.")
    if type(expected) is not int or expected != circular.revision:
        raise ValidationError("Der Entwurf wurde inzwischen geändert. Bitte Vorschau neu laden.")
    if not mail.transport_ready():
        raise ValidationError("Mailversand nicht freigegeben.")
    context = preview_context(circular)
    if not context["body_plain"].strip():
        raise ValidationError("Bitte zuerst einen Inhalt für das Rundschreiben speichern.")
    if context["plan"].recipient_count == 0:
        raise ValidationError("Keine zustellbaren Empfänger in der aktuellen Auswahl.")
    if (
        not isinstance(preview_token, str)
        or not constant_time_compare(context["preview_token"], preview_token)
    ):
        raise ValidationError(
            "Die Vorschau ist nicht mehr aktuell. Bitte Inhalt und Empfängerauswahl erneut prüfen und bestätigen.",
        )
    return context


def _create_dispatch(circular, actor, context):
    plan = context["plan"]
    roles_snapshot = _role_snapshot(plan) if plan.roles else []
    dispatch = CircularDispatch.objects.create(
        circular=circular, confirmed_by=actor, confirmed_at=timezone.now(),
        subject=context["subject"], rich=context["document"],
        body_html=str(context["body_html"]), body_plain=context["body_plain"],
        content_digest=context["content_digest"], preview_token=context["preview_token"],
        recipient_mode=circular.recipient_mode, roles_snapshot=roles_snapshot,
        recipient_count=plan.recipient_count, excluded_summary=plan.excluded,
        excluded_total=plan.excluded_total,
    )
    chunk = []
    for recipient in plan.recipients:
        chunk.append(CircularRecipient(
            dispatch=dispatch, member_id=recipient["member_id"],
            email_digest=recipient["email_digest"], position=recipient["position"],
        ))
        if len(chunk) >= BULK_CHUNK:
            CircularRecipient.objects.bulk_create(chunk)
            chunk = []
    if chunk:
        CircularRecipient.objects.bulk_create(chunk)
    dispatch.seal(
        recipient_digest=plan.recipient_digest,
        recipient_scope_digest=recipients.recipient_scope_digest(
            circular.recipient_mode, roles_snapshot,
        ),
    )
    return dispatch


@transaction.atomic
def confirm_and_send(request, circular_id, *, expected, preview_token):
    role_admin.lock_control()
    actor = access.actor(request, lock=True)
    access.require_send_for(request, actor)
    if outbox.restore_quarantine_active(lock=True):
        raise ValidationError("Mailversand nach Wiederherstellung gesperrt.")
    key = _uuid(circular_id)
    circular = Circular.objects.select_for_update().filter(pk=key).first() if key else None
    if circular is None:
        raise PermissionDenied
    context = _confirmed_preview(circular, expected, preview_token)
    dispatch = _create_dispatch(circular, actor, context)
    plan = context["plan"]
    _audit(actor, "circular_confirmed", circular, {
        "dispatch_id": str(dispatch.pk), "subject": context["subject"],
        "recipient_mode": _mode_label(circular.recipient_mode),
        "recipient_count": plan.recipient_count,
        "excluded_total": plan.excluded_total,
        "excluded": plan.excluded,
        "roles": dispatch.roles_snapshot,
        "revision": circular.revision,
    })
    from notifications import inbox

    inbox.notify_circular_dispatch(dispatch)
    circular_notifications.materialize_due(dispatch_id=dispatch.pk)
    return dispatch
