"""German presentation of append-only collective-order audit entries (#53-#57)."""
from django.core.paginator import Paginator

from members import audit_history as member_audit_history
from members import member_admin

PAGE_SIZE = 20
TIER_PAIR_SIZE = 2

ACTION_LABELS = {
    "catalog_created": "Katalogeintrag angelegt",
    "catalog_updated": "Katalogeintrag geändert",
    "campaign_created": "Kampagne angelegt",
    "campaign_updated": "Kampagne geändert",
    "campaign_product_created": "Produkt zur Kampagne hinzugefügt",
    "campaign_product_updated": "Kampagnenprodukt geändert",
    "campaign_product_removed": "Produkt aus Kampagne entfernt",
    "campaign_published": "Kampagne veröffentlicht",
    "campaign_closed": "Bestellschluss gesetzt",
    "campaign_prices_finalized": "Endpreise festgestellt",
    "campaign_fulfilling": "Abwicklung gestartet",
    "campaign_completed": "Kampagne abgeschlossen",
    "campaign_cancelled": "Kampagne storniert",
    "order_created": "Bestellung erfasst",
    "order_updated": "Bestellung geändert",
    "order_amended": "Bestellung geändert",
    "order_confirmed": "Bestellung bestätigt",
    "order_shortfall_credited": "Fehlmengen-Gutschrift erfasst",
    "order_shortfall_settled": "Fehlmenge ausgeglichen",
    "order_cancelled": "Bestellung storniert",
    "order_pickup_ready": "Abholung als bereit markiert",
    "order_partial_pickup": "Teilabholung dokumentiert",
    "order_collected": "Abholung dokumentiert",
    "order_pickup_corrected": "Abholung korrigiert",
    "order_pickup_notice_handled": "Abholmitteilung dokumentiert",
    "order_pickup_notice_closed": "Abholmitteilung beendet",
}
FIELD_LABELS = {
    "title": "Titel",
    "description": "Beschreibung",
    "visibility": "Sichtbarkeit",
    "price_mode": "Preismodell",
    "order_opens_at": "Bestellbeginn",
    "order_closes_at": "Bestellschluss",
    "payment_due_mode": "Zahlungsfälligkeit",
    "payment_due_on": "Fälligkeitsdatum",
    "payment_due_days": "Zahlungsfrist (Tage)",
    "name": "Bezeichnung",
    "abbreviation": "Kürzel",
    "note": "Hinweis",
    "is_active": "Aktiv",
    "category": "Kategorie",
    "unit": "Einheit",
    "supplier": "Lieferant",
}
VISIBILITY_LABELS = dict(
    (value, label) for value, label in (("members", "Teilnahmeberechtigte Mitglieder"), ("board", "Nur Verwaltung"))
)
PRICE_MODE_LABELS = dict((value, label) for value, label in (
    ("fixed", "Fixpreis"), ("variable", "Variables Preismodell (verbindlich)"),
))
ORDER_STATUS_LABELS = {
    "reserved": "Verbindlich bestellt (Preis ausstehend)",
    "confirmed": "Bestätigt",
    "fulfilled": "Abgeholt",
    "cancelled": "Storniert",
}
DUE_MODE_LABELS = dict((value, label) for value, label in (
    ("fixed_date", "Festes Datum"), ("days_after_confirmation", "Frist nach Bestätigung"),
))
SOURCE_LABELS = {"member": "Mitglied", "offline": "Offline erfasst", "verwaltung": "Verwaltung",
                 "campaign_cancelled": "Kampagnenstornierung",
                 "finalization": "Preisfeststellung (automatisch)"}
NOTICE_RECIPIENT_LABELS = {"member": "Mitglied", "manager": "Bestellwart"}


def _value(value):
    if value is None or value == "":
        return "Nicht angegeben"
    if isinstance(value, bool):
        return "Ja" if value else "Nein"
    return str(value)


def _money(value):
    if value is None or value == "":
        return "Keine Forderung"
    return f"{int(value) / 100:.2f}".replace(".", ",") + " €"


def _note(entry, label, value):
    if value is not None and value != "":
        entry["notes"].append({"label": label, "value": _value(value)})


def _delta(entry, label, before, after):
    entry["changes"].append({"label": label, "before": _value(before), "after": _value(after)})


def _format_value(field, value):
    if field == "visibility":
        return VISIBILITY_LABELS.get(value, value)
    if field == "price_mode":
        return PRICE_MODE_LABELS.get(value, value)
    if field == "payment_due_mode":
        return DUE_MODE_LABELS.get(value, value)
    if field == "is_active":
        return "Ja" if value else "Nein"
    if isinstance(value, dict):
        return value.get("name", _value(value))
    return _value(value)


def _changes(entry, details, *, prefix=""):
    changes = details.get("changes") if isinstance(details, dict) else {}
    if not isinstance(changes, dict):
        return
    for field, pair in changes.items():
        if field not in FIELD_LABELS or not isinstance(pair, dict):
            continue
        before = pair.get("before")
        after = pair.get("after")
        if isinstance(before, dict):
            before = before.get("name", before)
        if isinstance(after, dict):
            after = after.get("name", after)
        _delta(entry, prefix + FIELD_LABELS[field], _format_value(field, before), _format_value(field, after))


def _items_summary(details):
    items = details.get("items") if isinstance(details, dict) else None
    if not isinstance(items, list):
        return "Keine Positionen erfasst"
    parts = []
    for item in items:
        if not isinstance(item, dict):
            continue
        label = item.get("product_name", "Produkt")
        unit = item.get("unit_abbreviation") or item.get("unit_name") or ""
        quantity = item.get("quantity")
        price = item.get("unit_price_cents")
        part = f"{label}: {quantity} {unit}".strip()
        if price is not None:
            part += f" × {_money(price)}"
        parts.append(part)
    return ", ".join(parts) if parts else "Keine Positionen erfasst"


def _pickup_items_summary(details):
    items = details.get("items") if isinstance(details, dict) else None
    if not isinstance(items, list):
        return ""
    parts = []
    for item in items:
        if not isinstance(item, dict):
            continue
        unit = item.get("unit_abbreviation") or item.get("unit_name") or ""
        label = item.get("product_name", "Produkt")
        delta = item.get("quantity_delta", item.get("quantity"))
        part = f"{label}: {delta} {unit}".strip()
        after = item.get("picked_after")
        ordered = item.get("ordered_quantity")
        if after is not None and ordered is not None:
            part += f" (abgeholt {after}/{ordered})"
        if item.get("over_after"):
            part += f", Überabholung {item.get('over_after')}"
        parts.append(part)
    return ", ".join(parts)


def _order_notes(entry, action, details, *, member_view=False):
    _note(entry, "Mitglied", details.get("member_name"))
    _note(entry, "Mitgliedsnummer", details.get("member_number"))
    _note(entry, "Herkunft", SOURCE_LABELS.get(details.get("source"), details.get("source")))
    if action == "order_created":
        _note(entry, "Bestellnummer", details.get("order_number"))
        _note(entry, "Positionen", _items_summary(details))
        _note(entry, "Gesamtbetrag", _money(details.get("total_cents")) if details.get("total_cents") is not None else "Preis ausstehend (Feststellung nach Bestellschluss)")
        _note(entry, "Zahlungsfälligkeit", details.get("due_on"))
        if details.get("reason"):
            _note(entry, "Grund", details.get("reason"))
    elif action in {"order_updated", "order_amended"}:
        _note(entry, "Bestellnummer", details.get("order_number"))
        _note(entry, "Bisher", _items_summary({"items": details.get("before")}))
        _note(entry, "Neu", _items_summary({"items": details.get("after")}))
        if action == "order_amended":
            _note(entry, "Bisheriger Betrag", _money(details.get("total_before")))
            _note(entry, "Neuer Betrag", _money(details.get("total_after")))
            if details.get("adjustment_cents"):
                _note(entry, "Forderungskorrektur", _money(details.get("adjustment_cents")))
                _note(entry, "Forderungsreferenz", details.get("receivable_reference"))
        _note(entry, "Grund", details.get("reason"))
    elif action == "order_confirmed":
        _note(entry, "Bestellnummer", details.get("order_number"))
        _note(entry, "Positionen", _items_summary(details))
        _note(entry, "Verbindlicher Betrag", _money(details.get("total_cents")))
        _note(entry, "Zahlungsfälligkeit", details.get("due_on"))
        _note(entry, "Forderungsreferenz", details.get("receivable_reference"))
        if details.get("reason"):
            _note(entry, "Grund", details.get("reason"))
    elif action == "order_shortfall_credited":
        _note(entry, "Bestellnummer", details.get("order_number"))
        _note(entry, "Positionen", _items_summary({"items": details.get("positions")}))
        _note(entry, "Gutschriftbetrag", _money(details.get("total_cents")))
        _note(entry, "Grund", details.get("reason"))
        _note(entry, "Nachweisreferenz", details.get("short_delivery_reference"))
        _note(entry, "Endgültige Minderlieferung bestätigt", "Ja" if details.get("final_short_delivery_confirmed") else None)
        _note(entry, "Forderungskorrektur", _money(details.get("adjustment_cents")))
        _note(entry, "Forderungsreferenz", details.get("receivable_reference"))
        if details.get("release_cents"):
            _note(entry, "Freigegebene Zuordnungen", _money(details.get("release_cents")))
    elif action == "order_shortfall_settled":
        _note(entry, "Bestellnummer", details.get("order_number"))
        _note(entry, "Status", "Fehlmenge ausgeglichen")
        _note(entry, "Abschlusszeitpunkt", details.get("fulfilled_at"))
        if not member_view:
            _note(entry, "Notiz", details.get("note"))
    elif action == "order_cancelled":
        _note(entry, "Bestellnummer", details.get("order_number"))
        _note(entry, "Bisheriger Status", ORDER_STATUS_LABELS.get(details.get("previous_status"), details.get("previous_status")))
        _note(entry, "Grund", details.get("reason"))
        if details.get("adjustment_cents") is not None:
            _note(entry, "Forderungskorrektur", _money(details.get("adjustment_cents")))
            _note(entry, "Forderungsreferenz", details.get("receivable_reference"))
    elif action == "order_pickup_ready":
        _note(entry, "Bestellnummer", details.get("order_number"))
    elif action == "order_collected":
        _order_collected_notes(entry, details, member_view=member_view)


def _order_collected_notes(entry, details, *, member_view):
    _note(entry, "Bestellnummer", details.get("order_number"))
    _note(entry, "Abholzeitpunkt", details.get("fulfilled_at"))
    if not member_view:
        _note(entry, "Notiz", details.get("note"))


def _pickup_notes(entry, action, details, *, member_view=False):
    if action in {"order_collected", "order_shortfall_settled"}:
        _note(entry, "Positionen", _pickup_items_summary(details))
    elif action == "order_partial_pickup":
        _note(entry, "Bestellnummer", details.get("order_number"))
        _note(entry, "Offene Menge gesamt", details.get("open_total"))
        if not member_view:
            _note(entry, "Notiz", details.get("note"))
        _note(entry, "Positionen", _pickup_items_summary(details))
    elif action == "order_pickup_corrected":
        _note(entry, "Bestellnummer", details.get("order_number"))
        if not member_view:
            _note(entry, "Grund", details.get("reason"))
        _note(entry, "Wieder geöffnet", "Ja" if details.get("reopened") else "Nein")
        _note(entry, "Abholzeitpunkt", details.get("fulfilled_at"))
        _note(entry, "Positionen", _pickup_items_summary(details))
    elif action == "order_pickup_notice_handled":
        _note(entry, "Bestellnummer", details.get("order_number"))
        _note(
            entry, "Empfänger",
            NOTICE_RECIPIENT_LABELS.get(details.get("recipient_kind"), details.get("recipient_kind")),
        )
        _note(entry, "Nachweis", details.get("note"))
    elif action == "order_pickup_notice_closed":
        _note(entry, "Bestellnummer", details.get("order_number"))
        _note(
            entry, "Empfänger",
            NOTICE_RECIPIENT_LABELS.get(details.get("recipient_kind"), details.get("recipient_kind")),
        )
        _note(entry, "Grund", details.get("reason_label") or details.get("reason"))

def _campaign_created_notes(entry, details):
    after = details.get("after") if isinstance(details.get("after"), dict) else {}
    for field in ("visibility", "price_mode", "order_opens_at", "order_closes_at", "payment_due_mode"):
        if field in after:
            _note(entry, FIELD_LABELS[field], _format_value(field, after[field]))


def _campaign_published_notes(entry, details):
    _note(entry, "Status", "Bestellbar")
    _note(entry, "Bestellfenster", f"{details.get('order_opens_at')} bis {details.get('order_closes_at')}")
    _note(entry, "Preismodell", PRICE_MODE_LABELS.get(details.get("price_mode"), details.get("price_mode")))
    products = details.get("products")
    if isinstance(products, list):
        _note(entry, "Produkte", ", ".join(
            str(row.get("product_name")) for row in products if isinstance(row, dict)
        ))


def _campaign_finalized_notes(entry, details):
    products = details.get("products")
    if isinstance(products, list):
        for row in products:
            if isinstance(row, dict):
                unit = row.get("unit_name") or "Einheit"
                _note(
                    entry, f"Endpreis {row.get('product_name', 'Produkt')}",
                    f"{row.get('total_quantity')} {unit} · "
                    f"{_money(row.get('unit_price_cents'))} je Einheit",
                )
    if details.get("confirmed_orders") is not None:
        _note(entry, "Automatisch bestätigte Bestellungen", details.get("confirmed_orders"))
    if details.get("legacy_open_orders") is not None:
        _note(entry, "Unverbindliche Altreservierungen", details.get("legacy_open_orders"))


def _tier_text(tiers):
    if not isinstance(tiers, (list, tuple)) or not tiers:
        return "—"
    parts = [
        f"ab {tier[0]}: {_money(tier[1])}"
        for tier in tiers
        if isinstance(tier, (list, tuple)) and len(tier) == TIER_PAIR_SIZE
    ]
    return ", ".join(parts) if parts else "—"


def _campaign_product_summary(row):
    parts = []
    if row.get("unit_name"):
        parts.append(f"Einheit {row['unit_name']}")
    if row.get("fixed_unit_price_cents"):
        parts.append(f"Fixpreis {_money(row['fixed_unit_price_cents'])}")
    if row.get("min_quantity") is not None:
        parts.append(f"Mindestmenge {row['min_quantity']}")
    if row.get("max_quantity") is not None:
        parts.append(f"Höchstmenge {row['max_quantity']}")
    if row.get("tiers"):
        parts.append(f"Staffeln {_tier_text(row['tiers'])}")
    return ", ".join(parts) if parts else _value(row)


def _campaign_product_notes(entry, action, details):
    row = details.get("row") or details.get("after") or details.get("before")
    product_name = details.get("product_name")
    if not product_name and isinstance(row, dict):
        product_name = row.get("product_name")
    _note(entry, "Produkt", product_name)
    if isinstance(row, dict):
        _note(entry, "Einheit", row.get("unit_name"))
        _note(entry, "Fixpreis", _money(row.get("fixed_unit_price_cents")) if row.get("fixed_unit_price_cents") else "—")
        _note(entry, "Mindestmenge", row.get("min_quantity"))
        _note(entry, "Höchstmenge", row.get("max_quantity"))
        _note(entry, "Staffeln", _tier_text(row.get("tiers")))
    if action == "campaign_product_removed":
        before = details.get("before")
        if isinstance(before, dict):
            _note(entry, "Entfernt", _campaign_product_summary(before))
        else:
            _note(entry, "Entfernt", _value(before))


def _campaign_notes(entry, action, details):
    _note(entry, "Kampagne", details.get("campaign_title"))
    if action == "campaign_updated":
        _changes(entry, details)
    elif action == "campaign_created":
        _campaign_created_notes(entry, details)
    elif action == "campaign_published":
        _campaign_published_notes(entry, details)
    elif action == "campaign_closed":
        _note(entry, "Status", "Bestellschluss")
        _note(
            entry, "Offene verbindliche Bestellungen",
            details.get("binding_orders", details.get("reserved_orders")),
        )
        _note(entry, "Unverbindliche Altreservierungen", details.get("legacy_open_orders"))
    elif action == "campaign_prices_finalized":
        _campaign_finalized_notes(entry, details)
    elif action in {"campaign_fulfilling", "campaign_completed", "campaign_cancelled"}:
        _note(entry, "Status", details.get("status"))
        _note(entry, "Grund", details.get("reason"))
    elif action in {"campaign_product_created", "campaign_product_updated", "campaign_product_removed"}:
        _campaign_product_notes(entry, action, details)


def _catalog_notes(entry, action, details):
    _note(entry, "Art", details.get("entity_kind"))
    _note(entry, "Bezeichnung", details.get("entity_label"))
    if action == "catalog_updated":
        _changes(entry, details)
    elif action == "catalog_created":
        values = details.get("values") if isinstance(details.get("values"), dict) else {}
        for field, value in values.items():
            if field in FIELD_LABELS:
                _note(entry, FIELD_LABELS[field], _format_value(field, value))


def _decorate(entry, action, details, *, member_view=False):
    if action.startswith("catalog_"):
        _catalog_notes(entry, action, details)
    elif action.startswith(("campaign_product_", "campaign_")):
        _campaign_notes(entry, action, details)
    elif action.startswith("order_"):
        if member_view and action in {"order_pickup_notice_handled", "order_pickup_notice_closed"}:
            return
        _order_notes(entry, action, details, member_view=member_view)
        _pickup_notes(entry, action, details, member_view=member_view)


def order_entries(audits, actor_labels=None, *, member_view=False):
    labels = actor_labels or {}
    entries = []
    for audit in audits:
        details = audit.details if isinstance(audit.details, dict) else {}
        if member_view:
            actor = "Mitglied" if details.get("actor_is_member") else "Verwaltung"
        elif (audit.order_id or audit.action.startswith("order_")) and details.get("actor_is_member"):
            actor = f"{details.get('member_name', 'Mitglied')} (Mitglied)"
        else:
            actor = labels.get(audit.actor_id, f"Konto #{audit.actor_id}")
        target = "Bestellung" if member_view else (
            details.get("campaign_title") or details.get("entity_label") or "Sammelbestellungen"
        )
        number = details.get("order_number") or ""
        entry = {
            "title": ACTION_LABELS.get(audit.action, "Änderung protokolliert"),
            "created_at": audit.created_at,
            "actor_caption": "Durch",
            "actor": actor,
            "target": target,
            "target_number": number,
            "notes": [],
            "changes": [],
        }
        _decorate(entry, audit.action, details, member_view=member_view)
        entries.append(entry)
    return entries


def paginated_entries(request, queryset, *, page_param="audit_page", member_view=False,
                      display_scopes=None):
    page = Paginator(queryset.select_related("actor").order_by("-created_at", "-id"), PAGE_SIZE).get_page(
        request.GET.get(page_param),
    )
    audits = list(page)
    if member_view:
        labels = {}
    else:
        if display_scopes is None and request.method in {"GET", "HEAD"}:
            display_scopes = member_admin.detail_display_scopes(request)
        labels = member_audit_history.actor_labels(
            request,
            {audit.actor_id: audit.actor for audit in audits if audit.actor_id and audit.actor},
            reveal_account=False,
            display_scopes=display_scopes,
        )
    return page, order_entries(audits, actor_labels=labels, member_view=member_view)
