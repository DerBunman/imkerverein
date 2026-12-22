"""Only explicitly shared, separately stored fields are exposed to anonymous readers."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q, Sum
from django.utils import timezone

from accounts import mfa, role_admin
from website import media

from . import profile
from .models import (
    ColonyCount,
    Member,
    Membership,
    PublicProfileEvent,
    PublicProfilePreference,
)
from .selectors import effective_period, effective_periods

LABELS = {
    "name": "Name", "locality": "Ort", "email": "Öffentliche E-Mail",
    "phone": "Öffentliche Telefonnummer", "colonies": "Völkerzahl", "function": "Funktion im Verein",
    "honey": "Honigangebot", "description": "Beschreibung", "website": "Website", "image": "Profilbild",
}
TEXT_FIELDS = ("name", "locality", "email", "phone", "function", "honey", "description", "website")
MAX_IMAGE = 512 * 1024
MAX_STORAGE = 64 * 1024 * 1024


def preferences():
    return PublicProfilePreference.objects.defer("image")


def own_member(request, *, lock=False):
    user = mfa.current_account(request, lock=lock)
    return profile.editable_member(request, user, lock=lock)


def own_preference(member):
    return preferences().filter(member=member, consent_user_id=member.user_id).first()


def latest_colonies(member):
    return ColonyCount.objects.filter(
        member=member, current_revision__isnull=False, current_revision__report_id=F("pk"),
        current_revision__reference_date__lte=timezone.localdate(),
    ).order_by("-reporting_year_id").values("reporting_year_id", "current_revision__count").first()


def visible(today):
    """Public consent is tied to the same active membership period and account."""
    if not role_admin.operations_enabled():
        return preferences().none()
    memberships = effective_periods(Membership.objects.filter(member_id=OuterRef("member_id")), today)
    return preferences().filter(
        enabled=True, member__archived_at__isnull=True, member__user_id=F("consent_user_id"),
        member__user__is_active=True, consent_status__member_id=F("member_id"),
        consent_status__status="active", consent_status__superseded=False,
        consent_status__valid_from__lte=today,
    ).filter(
        Q(consent_status__valid_until__isnull=True) | Q(consent_status__valid_until__gt=today),
        Exists(memberships),
    )


def projection(preference):
    """No model or raw JSON is passed to the public template or future consumers."""
    data = preference.fields if isinstance(preference.fields, dict) else {}
    fields = {key: data[key] for key in LABELS if key != "image" and isinstance(data.get(key), str)}
    if "website" in fields and not fields["website"].startswith(("https://", "http://")):
        fields.pop("website")
    return {
        "key": preference.pk, "fields": fields, "title": fields.get("name") or "Vereinsmitglied",
        "has_image": data.get("image") is True and 0 < preference.image_size <= MAX_IMAGE
        and preference.image_suffix in media.MIMES,
    }


def snapshot(preference):
    if preference is None:
        return {"enabled": False, "fields": [], "generation": 0}
    return {"enabled": preference.enabled, "fields": sorted(preference.fields),
            "generation": preference.generation}


def colony_label(member):
    latest = latest_colonies(member)
    if latest is None:
        return ""
    return f'{latest["current_revision__count"]} Völker ({latest["reporting_year_id"]})'


def selected_fields(member, data, image_size):
    values = {field: data[field] for field in TEXT_FIELDS if data.get(field)}
    colonies = data.get("colonies")
    if colonies:
        if colonies != colony_label(member):
            raise ValidationError("Die letzte Völkermeldung wurde geändert. Bitte Profil neu laden.")
        values["colonies"] = colonies
    if image_size:
        values["image"] = True
    return values


def image_values(data, existing, encoded):
    if data.get("remove_image") and encoded:
        raise ValidationError("Bitte entweder ein neues Bild hochladen oder das vorhandene entfernen.")
    if data.get("remove_image"):
        return b"", "", 0
    if encoded:
        suffix, _, _, raw = encoded
        if len(raw) > MAX_IMAGE:
            raise ValidationError("Das aufbereitete Profilbild darf höchstens 512 KiB groß sein. Bitte verkleinern.")
        used = preferences().exclude(member_id=existing.member_id if existing else None).aggregate(
            total=Sum("image_size", default=0),
        )["total"]
        if used + len(raw) > MAX_STORAGE:
            raise ValidationError("Das Kontingent für Profilbilder ist ausgeschöpft.")
        return raw, suffix, len(raw)
    # Legacy images saved without field consent must not become public implicitly.
    # Require a fresh upload instead; remove the hidden bytes on explicit save.
    if existing and existing.image_size and existing.fields.get("image") is not True:
        return b"", "", 0
    return None, existing.image_suffix if existing else "", existing.image_size if existing else 0


def save(request, data):
    own_member(request)
    encoded = media.encode_image(data["upload"], max_output=MAX_IMAGE) if data.get("upload") else None
    return save_validated(request, data, encoded)


@transaction.atomic
def save_validated(request, data, encoded):
    role_admin.lock_control()
    member = own_member(request, lock=True)
    status = effective_period(member.status_periods.filter(status="active"), timezone.localdate())
    if status is None:
        raise PermissionDenied
    existing = preferences().select_for_update().filter(member=member).first()
    if existing is not None and existing.consent_user_id != member.user_id:
        raise ValidationError("Die bisherige Profilzuordnung muss zuerst datenschutzgerecht geklärt werden.")
    before = snapshot(existing)
    if before["generation"] != data["expected"]:
        raise ValidationError("Die Einstellungen wurden inzwischen geändert. Bitte neu laden.")
    raw, suffix, size = image_values(data, existing, encoded)
    fields = selected_fields(member, data, size)
    enabled = bool(data.get("enabled"))
    if enabled and (not fields or not data.get("confirm")):
        raise ValidationError("Mindestens eine öffentliche Angabe oder ein Profilbild hinterlegen und die Veröffentlichung bestätigen.")
    old_fields = existing.fields if existing else {}
    changed = sorted(key for key in set(old_fields) | set(fields) if old_fields.get(key) != fields.get(key))
    if raw is not None and "image" not in changed:
        changed.append("image")
    item = existing or PublicProfilePreference(member=member)
    item.enabled = enabled
    item.fields = fields
    item.consent_user_id = member.user_id
    item.consent_status = status
    item.generation = before["generation"] + 1
    item.image_suffix, item.image_size = suffix, size
    if raw is not None:
        item.image = raw
    update_fields = ["enabled", "fields", "consent_user", "consent_status", "generation",
                     "image_suffix", "image_size", "updated_at"]
    if raw is not None:
        update_fields.append("image")
    item.save(update_fields=update_fields if existing else None)
    PublicProfileEvent.objects.create(preference=item, actor_id=member.user_id, before=before,
                                      after=snapshot(item), changed_fields=sorted(changed))
    return item


def withdraw_for_member(member, actor):
    """Call under the role-control lock and locked member for explicit or lifecycle withdrawal."""
    item = preferences().select_for_update().filter(member=member, enabled=True).first()
    if item is not None:
        before = snapshot(item)
        item.enabled = False
        item.generation += 1
        item.save(update_fields=["enabled", "generation", "updated_at"])
        PublicProfileEvent.objects.create(preference=item, actor=actor, before=before,
                                          after=snapshot(item), changed_fields=[])


def withdrawal_member(request, *, lock=False):
    """Revoking consent never depends on holding an editable-profile grant."""
    user = mfa.current_account(request, lock=lock)
    if (user is None or not role_admin.operations_enabled()
            or (mfa.requires_mfa(user) and not mfa.verified_for(request, user))):
        raise PermissionDenied
    qs = Member.objects.select_for_update() if lock else Member.objects
    member = qs.filter(user_id=user.pk).first()
    if member is None:
        raise PermissionDenied
    return member, user


@transaction.atomic
def withdraw(request):
    role_admin.lock_control()
    member, user = withdrawal_member(request, lock=True)
    withdraw_for_member(member, user)
