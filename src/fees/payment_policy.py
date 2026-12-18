"""Versioned instructions and disabled-by-default reminder settings."""

import re
from datetime import date

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from accounts import role_admin
from members import member_admin
from payments import access

from . import catalog
from .models import FeePaymentPolicy

FIELDS = ("valid_from", "recipient", "iban", "before_days", "after_days")


def effective_rows(today=None):
    return FeePaymentPolicy.objects.filter(valid_from__lte=today or timezone.localdate()).order_by(
        "-valid_from", "-pk",
    )


def current(today=None):
    return effective_rows(today).first()


def latest():
    return FeePaymentPolicy.objects.order_by("-pk").first()


def locked_actor(request):
    role_admin.lock_control()
    actor = member_admin.actor_for(request, lock=True)
    if actor is None:
        raise PermissionDenied
    access.require(request, manage=True)
    return actor


def normalize_iban(value):
    iban = "".join(value.split()).upper()
    if not iban:
        return ""
    if not re.fullmatch(r"[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}", iban):
        raise ValidationError("Ungültiges IBAN-Format.")
    if iban.startswith("DE") and not re.fullmatch(r"DE[0-9]{20}", iban):
        raise ValidationError("Eine deutsche IBAN muss 22 Stellen haben.")
    digits = "".join(str(ord(char) - 55) if char.isalpha() else char for char in iban[4:] + iban[:4])
    if int(digits) % 97 != 1:
        raise ValidationError("IBAN-Prüfsumme ungültig.")
    return iban


@transaction.atomic
def record(request, *, expected, valid_from, recipient, iban, before_days, after_days, reason):
    actor = locked_actor(request)
    reason = catalog.required_reason(reason)
    previous = latest()
    if expected != (previous.pk if previous else 0):
        raise ValidationError("Einstellungen inzwischen geändert. Bitte neu laden.")
    if type(valid_from) is not date or valid_from < timezone.localdate():
        raise ValidationError("Wirksamkeitsdatum darf nicht in der Vergangenheit liegen.")
    iban = normalize_iban(iban)
    recipient = recipient.strip()
    if bool(iban) != bool(recipient) or len(recipient) > 180:
        raise ValidationError("Empfänger und IBAN gemeinsam angeben oder beide leer lassen.")
    obj = FeePaymentPolicy(valid_from=valid_from, recipient=recipient, iban=iban,
                           before_days=before_days, after_days=after_days, actor=actor, reason=reason)
    obj.full_clean()
    if previous and all(getattr(previous, key) == getattr(obj, key) for key in FIELDS):
        raise ValidationError("Keine Änderung vorhanden.")
    obj.save()
    return obj
