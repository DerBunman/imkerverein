"""Equipment inventory type, asset and communication operations (#78)."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction

from accounts import role_admin

from . import access
from .models import EquipmentAsset, EquipmentAudit, EquipmentType
from .services_common import (
    MAX_LOAN_DAYS,
    MAX_NUMBER_LENGTH,
    MAX_TEXT_LENGTH,
    _actor,
    _audit,
    _validated_fields,
)


def _validate_max_loan_days(value):
    if value is None or value == "":
        return None
    if type(value) is not int or not 1 <= value <= MAX_LOAN_DAYS:
        raise ValidationError("Die Höchstleihdauer muss zwischen 1 und 3650 Tagen liegen.")
    return value


def _checked_name(value, message):
    value = (value or "").strip()
    if not value or len(value) > MAX_NUMBER_LENGTH:
        raise ValidationError(message)
    return value


@transaction.atomic
def create_type(request, *, name, description, max_loan_days):
    role_admin.lock_control()
    actor = _actor(request)
    if not access.global_inventory_for(request, actor):
        raise PermissionDenied
    name = _checked_name(name, "Bitte einen gültigen Namen angeben.")
    max_loan_days = _validate_max_loan_days(max_loan_days)
    type_ = EquipmentType(name=name, description=(description or "").strip(), max_loan_days=max_loan_days)
    try:
        with transaction.atomic():
            type_.full_clean()
            type_.save()
    except IntegrityError:
        raise ValidationError("Dieser Gerätetyp existiert bereits.") from None
    _audit(actor, "type_created", {
        "name": type_.name, "description": type_.description, "max_loan_days": type_.max_loan_days,
    }, target=type_)
    return type_


@transaction.atomic
def update_type(request, type_id, **fields):
    fields = _validated_fields(
        fields, ("expected", "name", "description", "max_loan_days"),
    )
    role_admin.lock_control()
    actor = _actor(request)
    type_ = EquipmentType.objects.select_for_update().filter(pk=type_id).first()
    if type_ is None or not access.can_manage_type_for(request, actor, type_):
        raise PermissionDenied
    if type_.revision != fields["expected"]:
        raise ValidationError("Der Datensatz wurde inzwischen geändert. Bitte neu laden.")
    name = _checked_name(fields["name"], "Bitte einen gültigen Namen angeben.")
    max_loan_days = _validate_max_loan_days(fields["max_loan_days"])
    description = (fields["description"] or "").strip()
    changes = {}
    if type_.name != name:
        changes["name"] = {"before": type_.name, "after": name}
    if type_.description != description:
        changes["description"] = {"before": type_.description, "after": description}
    if type_.max_loan_days != max_loan_days:
        changes["max_loan_days"] = {"before": type_.max_loan_days, "after": max_loan_days}
    if not changes:
        return type_
    type_.name = name
    type_.description = description
    type_.max_loan_days = max_loan_days
    type_.revision += 1
    try:
        with transaction.atomic():
            type_.full_clean()
            type_.save()
    except IntegrityError:
        raise ValidationError("Dieser Gerätetyp existiert bereits.") from None
    _audit(actor, "type_updated", {"changes": changes}, target=type_)
    return type_


@transaction.atomic
def create_asset(request, **fields):
    fields = _validated_fields(fields, (
        "equipment_type_id", "inventory_number", "description", "condition",
        "accessories", "storage_location", "max_loan_days",
    ), ("public_location",))
    role_admin.lock_control()
    actor = _actor(request)
    type_ = EquipmentType.objects.select_for_update().filter(pk=fields["equipment_type_id"]).first()
    if type_ is None:
        raise PermissionDenied
    scope = access.object_scopes_for(request, actor, access.INVENTORY_MANAGE)
    if scope is not None and str(type_.pk) not in scope:
        raise PermissionDenied
    inventory_number = _checked_name(
        fields["inventory_number"], "Bitte eine gültige Inventarnummer angeben.",
    )
    max_loan_days = _validate_max_loan_days(fields["max_loan_days"])
    asset = EquipmentAsset(
        equipment_type=type_, inventory_number=inventory_number,
        description=(fields["description"] or "").strip(),
        condition=(fields["condition"] or "").strip(),
        accessories=(fields["accessories"] or "").strip(),
        storage_location=(fields["storage_location"] or "").strip(),
        public_location=(fields.get("public_location") or "").strip(),
        max_loan_days=max_loan_days,
    )
    try:
        with transaction.atomic():
            asset.full_clean()
            asset.save()
    except IntegrityError:
        raise ValidationError("Diese Inventarnummer existiert bereits.") from None
    _audit(actor, "asset_created", {
        "type": str(type_.pk), "type_name": type_.name, "inventory_number": asset.inventory_number,
        "description": asset.description, "accessories": asset.accessories,
        "storage_location": asset.storage_location, "public_location": asset.public_location,
        "status": asset.status, "condition": asset.condition, "max_loan_days": asset.max_loan_days,
    }, target=asset)
    return asset


@transaction.atomic
def update_asset(request, asset_id, **fields):
    fields = _validated_fields(fields, (
        "expected", "inventory_number", "description", "condition", "accessories",
        "storage_location", "max_loan_days",
    ), ("public_location",))
    role_admin.lock_control()
    actor = _actor(request)
    asset = EquipmentAsset.objects.select_for_update().select_related("equipment_type").filter(pk=asset_id).first()
    if asset is None or not access.can_manage_asset_for(request, actor, asset):
        raise PermissionDenied
    if asset.revision != fields["expected"]:
        raise ValidationError("Der Datensatz wurde inzwischen geändert. Bitte neu laden.")
    inventory_number = _checked_name(
        fields["inventory_number"], "Bitte eine gültige Inventarnummer angeben.",
    )
    max_loan_days = _validate_max_loan_days(fields["max_loan_days"])
    values = {
        "inventory_number": inventory_number,
        "description": (fields["description"] or "").strip(),
        "condition": (fields["condition"] or "").strip(),
        "accessories": (fields["accessories"] or "").strip(),
        "storage_location": (fields["storage_location"] or "").strip(),
        "public_location": (
            fields["public_location"] if "public_location" in fields
            else asset.public_location
        ).strip(),
        "max_loan_days": max_loan_days,
    }
    changes = {
        key: {"before": getattr(asset, key), "after": value}
        for key, value in values.items() if getattr(asset, key) != value
    }
    if not changes:
        return asset
    for key, value in values.items():
        setattr(asset, key, value)
    asset.revision += 1
    try:
        with transaction.atomic():
            asset.full_clean()
            asset.save()
    except IntegrityError:
        raise ValidationError("Diese Inventarnummer existiert bereits.") from None
    _audit(actor, "asset_updated", {"changes": changes}, target=asset)
    return asset


def _checked_status(asset, status, reason):
    if status not in ("available", "maintenance", "retired"):
        raise ValidationError("Ungültiger Gerätestatus.")
    if asset.status == "retired" and status != "retired":
        raise ValidationError("Ein ausgemustertes Gerät kann nicht wieder aktiviert werden.")
    reason = (reason or "").strip()
    if status in ("maintenance", "retired") and not reason:
        raise ValidationError("Bitte einen Grund für die Wartung bzw. Ausmusterung angeben.")
    return "" if status == "available" else reason


@transaction.atomic
def set_asset_status(request, asset_id, **fields):
    """Set maintenance/available/retired with reason and condition; retirement is final."""
    fields = _validated_fields(fields, ("expected", "status", "reason", "condition"))
    role_admin.lock_control()
    actor = _actor(request)
    asset = EquipmentAsset.objects.select_for_update().select_related("equipment_type").filter(pk=asset_id).first()
    if asset is None or not access.can_manage_asset_for(request, actor, asset):
        raise PermissionDenied
    if asset.revision != fields["expected"]:
        raise ValidationError("Der Datensatz wurde inzwischen geändert. Bitte neu laden.")
    status = fields["status"]
    reason = _checked_status(asset, status, fields["reason"])
    condition = (fields["condition"] or "").strip()
    changes = {}
    if asset.status != status:
        changes["status"] = {"before": asset.status, "after": status}
    if asset.status_reason != reason:
        changes["status_reason"] = {"before": asset.status_reason, "after": reason}
    if asset.condition != condition:
        changes["condition"] = {"before": asset.condition, "after": condition}
    if not changes:
        return asset
    asset.status = status
    asset.status_reason = reason
    asset.condition = condition
    asset.revision += 1
    asset.full_clean()
    asset.save()
    _audit(actor, "asset_status_changed", {"changes": changes}, target=asset)
    return asset


@transaction.atomic
def record_inventory_communication(request, change_id, *, note):
    from .selectors import inventory_changes

    role_admin.lock_control()
    actor = _actor(request)
    change = inventory_changes().select_for_update().filter(pk=change_id).first()
    if change is None:
        raise PermissionDenied
    if change.asset_id:
        if not access.can_manage_asset_for(request, actor, change.asset):
            raise PermissionDenied
    elif not change.equipment_type_id or not access.can_manage_type_for(request, actor, change.equipment_type):
        raise PermissionDenied
    if EquipmentAudit.objects.filter(communicated_change=change).exists():
        raise ValidationError("Die Mitteilung wurde bereits dokumentiert.")
    if not note.strip() or len(note) > MAX_TEXT_LENGTH:
        raise ValidationError("Bitte einen kurzen Nachweis angeben.")
    return _audit(actor, "inventory_communicated", {"note": note.strip()},
                  target=change.asset or change.equipment_type, communicated_change=change)
