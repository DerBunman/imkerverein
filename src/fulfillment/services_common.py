"""Shared validation, idempotency and audit primitives for fulfillment services."""
import hashlib
import json
from datetime import date

from django.core.exceptions import PermissionDenied, ValidationError

from accounts import role_admin
from orders.models import OrderAudit

from . import access
from .models import POSITIVE_QUANTITY_MAX, SIGNED_QUANTITY_MIN, FulfillmentAudit

MAX_TEXT = 300


def _as_uuid(value):
    return access.as_uuid(value)


def _lock_actor(request):
    role_admin.lock_control()
    actor = access.actor(request, lock=True)
    if actor is None:
        raise PermissionDenied
    return actor


def _clean_text(value, max_length, message):
    value = (value or "").strip()
    if len(value) > max_length:
        raise ValidationError(message)
    return value


def _require_reason(value, *, max_length=MAX_TEXT):
    text = _clean_text(value, max_length, "Grund ist zu lang.")
    if not text:
        raise ValidationError("Bitte einen Grund angeben.")
    return text


def _submission_key(value):
    key = _as_uuid(value)
    if key is None:
        raise ValidationError("Ungültige Vorgangskennung.")
    return key


def _digest(payload):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).digest()


def _iso(value):
    if value is None:
        return None
    if isinstance(value, date) and not hasattr(value, "hour"):
        return value.isoformat()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _audit(actor, action, details, *, campaign, supplier_order=None):
    clean = {}
    for key, value in details.items():
        if value is None or isinstance(value, (str, int, float, bool, dict, list, tuple)):
            clean[key] = value
        else:
            clean[key] = _iso(value)
    return FulfillmentAudit.objects.create(
        actor=actor, action=action, details=clean,
        campaign=campaign, supplier_order=supplier_order,
    )


def _order_audit(actor, action, details, *, campaign, order):
    clean = {}
    for key, value in details.items():
        if value is None or isinstance(value, (str, int, float, bool, dict, list, tuple)):
            clean[key] = value
        else:
            clean[key] = _iso(value)
    return OrderAudit.objects.create(
        actor=actor, action=action, details=clean, campaign=campaign, order=order,
    )


def _member_details(member):
    return {"member_name": member.display_name, "member_number": member.member_number}


def _quantity_int(value, *, message="Ungültige Menge."):
    if isinstance(value, bool):
        raise ValidationError(message)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            value = int(text)
        except ValueError:
            raise ValidationError(message) from None
    if type(value) is not int:
        raise ValidationError(message)
    return value


def _validate_input_quantity(quantity, kind):
    if kind == "receipt":
        if not 0 <= quantity <= POSITIVE_QUANTITY_MAX:
            raise ValidationError("Wareneingangsmenge muss zwischen 0 und 1.000.000 liegen.")
    elif kind == "handover":
        if not 1 <= quantity <= POSITIVE_QUANTITY_MAX:
            raise ValidationError("Abholmenge muss eine positive ganze Zahl sein.")
    elif quantity == 0 or not SIGNED_QUANTITY_MIN <= quantity <= POSITIVE_QUANTITY_MAX:
        raise ValidationError(
            "Korrekturmenge muss ungleich 0 und zwischen -1.000.000 und 1.000.000 liegen.",
        )


def _entry_payload(parsed):
    return [[str(key), parsed[key]] for key in sorted(parsed, key=str)]


def _required_submission_key(value):
    if value in (None, ""):
        raise ValidationError("Vorgangskennung fehlt. Bitte Formular neu laden.")
    return _submission_key(value)
