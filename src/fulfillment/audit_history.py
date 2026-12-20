"""German presentation of append-only fulfillment audit entries (#64/#65)."""
from django.core.paginator import Paginator

from members import audit_history as member_audit_history
from members import member_admin

PAGE_SIZE = 20

ACTION_LABELS = {
    "supplier_order_created": "Lieferantenbestellung bestätigt",
    "supplier_order_correction_recorded": "Bestellmenge korrigiert",
    "goods_receipt_recorded": "Wareneingang dokumentiert",
    "goods_receipt_corrected": "Wareneingang korrigiert",
}


def _note(entry, label, value):
    if value is None or value == "":
        return
    entry["notes"].append({"label": label, "value": str(value)})


def _line_notes(entry, details):
    lines = details.get("lines")
    if not isinstance(lines, list):
        return
    for row in lines:
        if not isinstance(row, dict):
            continue
        unit = row.get("unit_abbreviation") or row.get("unit_name") or ""
        product = row.get("product_name", "Produkt")
        parts = [f"{product}: {row.get('quantity', row.get('quantity_delta', ''))} {unit}".strip()]
        for key, label in (
            ("ordered_before", "Bestellt vorher"),
            ("ordered_after", "Bestellt nachher"),
            ("received_before", "Geliefert vorher"),
            ("received_after", "Geliefert nachher"),
            ("open_after", "Offen nachher"),
            ("over_after", "Überlieferung nachher"),
        ):
            if row.get(key) is not None:
                parts.append(f"{label} {row[key]}")
        _note(entry, "Position", " · ".join(parts))


def _decorate(entry, audit, details):
    if audit.action.startswith("supplier_order_"):
        _note(entry, "Bestellnummer", details.get("order_number"))
        _note(entry, "Kampagne", details.get("campaign_title"))
        _note(entry, "Lieferant", details.get("supplier_name"))
        _note(entry, "Version", details.get("version"))
        _note(entry, "Grund", details.get("reason"))
        _line_notes(entry, details)
    elif audit.action.startswith("goods_receipt_"):
        _note(entry, "Bestellnummer", details.get("order_number"))
        _note(entry, "Lieferant", details.get("supplier_name"))
        _note(entry, "Belegart", details.get("receipt_kind_label"))
        _note(entry, "Grund", details.get("reason"))
        _note(entry, "Hinweis", details.get("note"))
        _line_notes(entry, details)


def entries(audits, actor_labels=None):
    labels = actor_labels or {}
    result = []
    for audit in audits:
        details = audit.details if isinstance(audit.details, dict) else {}
        entry = {
            "title": ACTION_LABELS.get(audit.action, "Änderung protokolliert"),
            "created_at": audit.created_at,
            "actor_caption": "Durch",
            "actor": labels.get(audit.actor_id, f"Konto #{audit.actor_id}"),
            "target": details.get("supplier_name") or "Bestellabwicklung",
            "target_number": details.get("order_number") or "",
            "notes": [],
            "changes": [],
        }
        _decorate(entry, audit, details)
        result.append(entry)
    return result


def paginated_entries(request, queryset, *, page_param="audit_page", page_size=PAGE_SIZE,
                      display_scopes=None):
    page = Paginator(queryset.select_related("actor").order_by("-created_at", "-id"), page_size).get_page(
        request.GET.get(page_param),
    )
    audits = list(page)
    if display_scopes is None and request.method in {"GET", "HEAD"}:
        display_scopes = member_admin.detail_display_scopes(request)
    labels = member_audit_history.actor_labels(
        request,
        {audit.actor_id: audit.actor for audit in audits if audit.actor_id and audit.actor},
        reveal_account=False,
        display_scopes=display_scopes,
    )
    return page, entries(audits, actor_labels=labels)
