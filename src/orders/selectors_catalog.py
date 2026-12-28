"""Catalog read projections and audit entries for collective orders (#53-#57)."""
from django.db.models import Q

from .models import OrderAudit, Product, ProductCategory, Supplier, Unit

CATALOG_MODELS = {
    "category": ProductCategory,
    "unit": Unit,
    "supplier": Supplier,
    "product": Product,
}
CATALOG_LABELS = {
    "category": "Kategorien",
    "unit": "Einheiten",
    "supplier": "Lieferanten",
    "product": "Produkte",
}
CATALOG_SINGULAR = {
    "category": "Kategorie",
    "unit": "Einheit",
    "supplier": "Lieferant",
    "product": "Produkt",
}
CATALOG_FIELDS = {
    "category": ("name", "description", "is_active"),
    "unit": ("name", "abbreviation", "is_active"),
    "supplier": ("name", "note", "is_active"),
    "product": ("name", "description", "category", "unit", "supplier", "is_active"),
}
CATALOG_SEARCH_FIELDS = {
    "category": ("name", "description"),
    "unit": ("name", "abbreviation"),
    "supplier": ("name", "note"),
    "product": ("name", "description"),
}


def catalog_queryset(kind, *, search="", include_inactive=False):
    model = CATALOG_MODELS[kind]
    rows = model.objects.all()
    if kind == "product":
        rows = rows.select_related("category", "unit", "supplier")
    if not include_inactive:
        rows = rows.filter(is_active=True)
    if search:
        query = Q()
        for field in CATALOG_SEARCH_FIELDS[kind]:
            query |= Q(**{f"{field}__icontains": search})
        rows = rows.filter(query)
    order = ("category__name", "name", "pk") if kind == "product" else ("name", "pk")
    return rows.order_by(*order)


def catalog_audit(kind, entity):
    return OrderAudit.objects.filter(
        action__startswith="catalog_",
        details__entity_kind=kind,
        details__entity_id=str(entity.pk),
    ).select_related("actor").order_by("-created_at", "-id")
