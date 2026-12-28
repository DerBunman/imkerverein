"""Catalog maintenance services for collective orders (#53-#57)."""
from uuid import UUID

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction

from . import selectors
from .models import ProductCategory, Supplier, Unit
from .services_common import MAX_TEXT, _audit, _lock_actor, _require_global, _uuid

CATALOG_LIMITS = {
    "category": {"name": 120},
    "unit": {"name": 60, "abbreviation": 20},
    "supplier": {"name": 160},
    "product": {"name": 160},
}


def _catalog_text(data, field, error_message):
    value = (data.get(field) or "").strip()
    if len(value) > MAX_TEXT:
        raise ValidationError(error_message)
    return value


def _catalog_product_relations(data, current=None):
    values = {}
    for field, model, label in (
        ("category", ProductCategory, "Kategorie"),
        ("unit", Unit, "Einheit"),
        ("supplier", Supplier, "Lieferant"),
    ):
        identifier = data.get(field)
        if hasattr(identifier, "pk"):
            identifier = identifier.pk
        key = identifier if isinstance(identifier, UUID) else _uuid(identifier)
        obj = model.objects.filter(pk=key).first() if key else None
        if obj is None:
            raise ValidationError(f"Bitte gültige {label} wählen.")
        if not obj.is_active and (current is None or getattr(current, field) != obj):
            raise ValidationError(f"{label} ist inaktiv.")
        values[field] = obj
    return values


def _catalog_values(kind, data, current=None):
    if kind not in selectors.CATALOG_MODELS:
        raise ValidationError("Unbekannte Katalogart.")
    limits = CATALOG_LIMITS[kind]
    name = (data.get("name") or "").strip()
    if not name or len(name) > limits["name"]:
        raise ValidationError("Bitte eine gültige Bezeichnung angeben.")
    values = {"name": name, "is_active": bool(data.get("is_active", True))}
    if kind in {"category", "supplier"}:
        field = "description" if kind == "category" else "note"
        values[field] = _catalog_text(data, field, "Text ist zu lang.")
    elif kind == "unit":
        abbreviation = (data.get("abbreviation") or "").strip()
        if len(abbreviation) > limits["abbreviation"]:
            raise ValidationError("Kürzel ist zu lang.")
        values["abbreviation"] = abbreviation
    elif kind == "product":
        values["description"] = _catalog_text(data, "description", "Beschreibung ist zu lang.")
        values.update(_catalog_product_relations(data, current=current))
    return values


def _catalog_value_snapshot(value):
    if hasattr(value, "pk"):
        return {"id": str(value.pk), "name": getattr(value, "name", str(value))}
    return value


@transaction.atomic
def create_catalog(request, kind, data):
    actor = _lock_actor(request)
    _require_global(request, actor)
    model = selectors.CATALOG_MODELS.get(kind)
    if model is None:
        raise ValidationError("Unbekannte Katalogart.")
    values = _catalog_values(kind, data)
    if model.objects.filter(name__iexact=values["name"]).exists():
        raise ValidationError("Diese Bezeichnung ist bereits vergeben.")
    obj = model(**values)
    try:
        with transaction.atomic():
            obj.full_clean()
            obj.save()
    except IntegrityError:
        raise ValidationError("Diese Bezeichnung ist bereits vergeben.") from None
    label = getattr(obj, "name", str(obj))
    details = {"entity_kind": kind, "entity_id": str(obj.pk), "entity_label": label,
               "values": {key: _catalog_value_snapshot(value) for key, value in values.items()}}
    _audit(actor, "catalog_created", details)
    return obj


@transaction.atomic
def update_catalog(request, kind, entity_id, expected, data):
    actor = _lock_actor(request)
    _require_global(request, actor)
    model = selectors.CATALOG_MODELS.get(kind)
    if model is None:
        raise ValidationError("Unbekannte Katalogart.")
    key = _uuid(entity_id)
    obj = model.objects.select_for_update().filter(pk=key).first() if key else None
    if obj is None:
        raise PermissionDenied
    if type(expected) is not int or expected != obj.revision:
        raise ValidationError("Der Eintrag wurde inzwischen geändert. Bitte neu laden.")
    values = _catalog_values(kind, data, current=obj)
    if model.objects.filter(name__iexact=values["name"]).exclude(pk=obj.pk).exists():
        raise ValidationError("Diese Bezeichnung ist bereits vergeben.")
    changes = {}
    for field in selectors.CATALOG_FIELDS[kind]:
        new = values.get(field)
        old = getattr(obj, field)
        old_value = getattr(old, "pk", old)
        new_value = getattr(new, "pk", new)
        if old_value != new_value:
            changes[field] = {"before": _catalog_value_snapshot(old), "after": _catalog_value_snapshot(new)}
            setattr(obj, field, new)
    if not changes:
        return obj
    obj.revision += 1
    try:
        with transaction.atomic():
            obj.full_clean()
            obj.save()
    except IntegrityError:
        raise ValidationError("Diese Bezeichnung ist bereits vergeben.") from None
    _audit(actor, "catalog_updated", {
        "entity_kind": kind, "entity_id": str(obj.pk), "entity_label": obj.name, "changes": changes,
    })
    return obj
