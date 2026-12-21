"""Bounded read projections and pure synthetic previews."""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q

from accounts.audit_display import snapshot_changes
from members.audit_history import actor_labels
from members.selectors import approved_type_version

from . import calculation, catalog, validation
from .models import FeeAudit, FeeItem

PAGE_SIZE = 25
CATALOG_LABELS = {"item": "Beitragsarten", "recipient": "Empfänger"}
AUDIT_FIELDS = {
    "name": "Bezeichnung", "is_active": "Aktiv", "description": "Beschreibung",
    "recipient": "Empfänger-ID", "purpose": "Zweck", "basis": "Berechnungsbasis",
    "scope": "Geltungsbereich", "required": "Pflichtbeitrag", "option_group": "Optionsgruppe",
    "year": "Beitragsjahr", "version": "Version", "copy_from": "Vorlagen-ID",
    "reporting_date": "Stichtag", "due_date": "Fälligkeit", "late_report_deadline": "Nachmeldefrist",
    "source_note": "Quelle", "decision": "Beschluss", "item": "Beitragsart-ID",
    "membership_type": "Mitgliedschaftstyp-ID", "membership_type_name": "Mitgliedschaftstyp", "association_group": "Verbandsgruppen-ID",
    "annual_cents": "Jahresbetrag", "per_colony_cents": "Betrag je Volk",
    "includes_district_rebate_cents": "Enthaltene Kreisrückvergütung", "enabled": "Tarif aktiv",
    "label": "Tarifbezeichnung", "recipient_name": "Empfängername",
    "approved_at": "Freigegeben am", "approved_by": "Freigabekonto-ID", "generation": "Bearbeitungsstand",
}


def money(cents):
    if cents is None:
        return "—"
    return f"{Decimal(cents) / 100:.2f}".replace(".", ",") + " €"


def rate_amount(rate, basis):
    if rate.basis not in {basis, "both"}:
        return "—"
    amount = getattr(rate, basis + "_cents")
    return "Ungeklärt" if amount is None else money(amount)


def audit_values(snapshot):
    return {
        key: money(value)
        if key in {"annual_cents", "per_colony_cents", "includes_district_rebate_cents"} and value is not None
        else value
        for key, value in snapshot.items()
    }


def audit_rows(request, events, target):
    actors = actor_labels(request, {event.actor_id: event.actor for event in events}, reveal_account=True)
    return [{
        "title": {"create": "Angelegt", "update": "Geändert", "approve": "Jahrestarif freigegeben"}.get(
            event.action, event.action,
        ),
        "created_at": event.created_at, "actor": actors[event.actor_id],
        "target": event.after.get("label") or event.after.get("name") or target,
        "target_number": f"#{event.target_id}",
        "notes": [{"label": "Grund", "value": event.reason}],
        "changes": snapshot_changes(audit_values(event.before), audit_values(event.after), AUDIT_FIELDS),
    } for event in events]


def audit_page(request, events, target):
    page = Paginator(events.select_related("actor").order_by("-created_at", "-pk"), PAGE_SIZE).get_page(
        request.GET.get("audit_page"),
    )
    return page, audit_rows(request, list(page), target)


def schedule_audit(schedule):
    return FeeAudit.objects.filter(
        Q(target_kind="schedule", target_id=schedule.pk) |
        Q(target_kind="rate", after__schedule_id=schedule.pk),
    )


def catalog_rows(kind, search, *, include_inactive=False):
    model, _ = catalog.CATALOG_MODELS[kind]
    rows = model.objects.order_by("-is_active", "name", "pk")
    if not include_inactive:
        rows = rows.filter(is_active=True)
    if kind == "item":
        rows = rows.select_related("recipient")
    return rows.filter(name__icontains=search) if search else rows


def rate_rows(schedule, search):
    rows = schedule.rates.select_related("membership_type", "association_group").order_by(
        "scope", "membership_type__name", "association_group__name", "label", "pk",
    )
    if search:
        rows = rows.filter(Q(label__icontains=search) | Q(membership_type__name__icontains=search) |
                           Q(association_group__name__icontains=search))
    return rows


def preview_exemption(schedule, kind, assumption):
    version = approved_type_version(kind, schedule.reporting_date) if schedule.reporting_date else None
    return exemption_from_version(version, assumption)


def exemption_from_version(version, assumption):
    if version is None or version.local_fee_exempt is None:
        if assumption is None:
            raise ValidationError("Ortsvereinsbefreiung ungeklärt. Für die Simulation eine Annahme wählen.")
        return assumption, "Manuelle Simulationsannahme, keine bestätigte Vereinsregel."
    if assumption is not None and assumption != version.local_fee_exempt:
        raise ValidationError("Die Annahme widerspricht der bestätigten Typregel.")
    return version.local_fee_exempt, f"Bestätigte Typregel #{version.pk} am Tarifstichtag."


def preview_rates(schedule, kind, group):
    scope = Q(membership_type=kind)
    if not schedule.matrix_mode:
        scope |= Q(association_group=group)
    rates = list(schedule.rates.filter(scope).select_related("item__recipient", "membership_type").order_by("pk")[:1001])
    if len(rates) > 1000:
        raise ValidationError("Zu viele Tarifpositionen.")
    return rates


def selected_rates(schedule, kind, group, options, *, rates=None):
    if rates is None:
        rates = preview_rates(schedule, kind, group)
    if schedule.approved_at is None:
        items = FeeItem.objects.filter(is_active=True).filter(Q(required=True) | Q(pk__in=options))
        errors = validation.validate_rates(
            list(items.select_related("recipient")),
            [rate for rate in rates if rate.required or rate.item_id in options],
            {"type": {kind.pk: kind.name}, "group": {group.pk: group.name} if group else {}},
            matrix_mode=schedule.matrix_mode,
        )
        if errors:
            raise ValidationError(errors)
    return rates


def preview_line(rate, amount, colony_count):
    line = {"rate_id": rate.pk, "label": rate.label, "recipient": rate.recipient_name, "amount": money(amount)}
    if rate.basis in {"per_colony", "both"}:
        unit = money(rate.per_colony_cents)
        if colony_count is None:
            # A zero unit price can be calculated without a reported colony count.
            line["note"] = f"{unit} je Volk (Völkerzahl nicht angegeben)"
        else:
            expression = f"{colony_count} × {unit}"
            if rate.basis == "both":
                expression = f"{money(rate.annual_cents)} + {expression}"
            line["calculation"] = expression
    return line


def simulate(schedule, data, *, rates=None, rule=None):
    kind, group = data["membership_type"], data.get("association_group")
    selected = tuple(option.pk for option in data["options"])
    exemption, evidence = rule if rule is not None else preview_exemption(schedule, kind, data["assumption"])
    rates = selected_rates(schedule, kind, group, selected, rates=rates)
    lines = calculation.preview(
        rates, membership_type_id=kind.pk, association_group_id=group.pk if group else None,
        colony_count=data["colony_count"], local_fee_exempt=exemption, selected_items=selected,
        matrix_mode=schedule.matrix_mode,
    )
    return {
        "lines": [preview_line(rate, amount, data["colony_count"]) for rate, amount in lines],
        "total": money(sum(amount for _, amount in lines)), "evidence": evidence,
    }


def tariff_price(rate):
    parts = []
    if rate.basis in {"annual", "both"}:
        parts.append(f"{rate_amount(rate, 'annual')} / Jahr")
    if rate.basis in {"per_colony", "both"}:
        parts.append(f"{rate_amount(rate, 'per_colony')} / Volk")
    return " + ".join(parts)


def preview_row(rate, data, exemption, calculated):
    line = calculated.get(rate.pk)
    if line is None:
        try:
            amount = calculation.line_amount(rate, data.get("colony_count"), local_fee_exempt=exemption)
        except ValidationError:
            line = {"label": rate.label, "recipient": rate.recipient_name, "amount": None}
        else:
            line = preview_line(rate, amount, data.get("colony_count"))
    return {
        **line, "item_id": rate.item_id, "option_group": rate.option_group,
        "price": tariff_price(rate), "basis": rate.basis, "purpose": rate.purpose,
    }


def preview_state(schedule, data, *, valid):
    """Render the selected scope and compute its total from the same bounded tariff set."""
    state = {"result": None, "required_rows": [], "optional_rows": [], "show_assumption": False,
             "rule_label": "", "scope_selected": False}
    kind, group = data.get("membership_type"), data.get("association_group")
    if kind is None or (not schedule.matrix_mode and group is None):
        return state
    state["scope_selected"] = True
    version = approved_type_version(kind, schedule.reporting_date) if schedule.reporting_date else None
    known = version is not None and version.local_fee_exempt is not None
    state["show_assumption"] = not known
    exemption = version.local_fee_exempt if known else data.get("assumption")
    if known:
        state["rule_label"] = "Vom Ortsvereinsbeitrag befreit" if exemption else "Ortsvereinsbeitrag regulär"
    try:
        rates = preview_rates(schedule, kind, group)
    except ValidationError as error:
        state["error"] = error
        return state
    if valid:
        try:
            rule = exemption_from_version(version, data.get("assumption"))
            state["result"] = simulate(schedule, data, rates=rates, rule=rule)
        except ValidationError as error:
            state["error"] = error
    calculated = {line["rate_id"]: line for line in (state["result"] or {}).get("lines", [])}
    selected = {option.pk for option in data.get("options", ())}
    for rate in rates:
        if not rate.enabled:
            continue
        row = preview_row(rate, data, exemption, calculated)
        if rate.required:
            state["required_rows"].append(row)
        else:
            state["optional_rows"].append({**row, "selected": rate.item_id in selected})
    state["optional_rows"].sort(key=lambda row: (row["option_group"], row["label"], row["item_id"]))
    return state


def assessment_line(line):
    """Format the actual immutable-ready line, without consulting the live catalog."""
    parts = []
    if line["basis"] in {"annual", "both"}:
        parts.append(f"{money(line['annual_cents'])} jährlich")
    if line["basis"] in {"per_colony", "both"}:
        unit = money(line["per_colony_cents"])
        count = line["colony_count"]
        parts.append(f"{count} × {unit}" if count is not None else f"{unit} je Volk (keine Meldung)")
    return {**line, "amount": money(line["amount_cents"]), "calculation": " + ".join(parts)}


def assessment_review(prepared, membership_type):
    required = [assessment_line(line) for line in prepared.lines if line["required"]]
    optional = [assessment_line(line) for line in prepared.lines if not line["required"]]
    required_cents = sum(line["amount_cents"] for line in required)
    optional_cents = sum(line["amount_cents"] for line in optional)
    return {
        "amount": money(prepared.total), "membership_type": membership_type,
        "required_lines": required, "optional_lines": optional,
        "required_cents": required_cents, "optional_cents": optional_cents,
        "required_total": money(required_cents), "optional_total": money(optional_cents),
    }


def assessment_review_summary(rows):
    entries = [
        {"row": row, **assessment_review(row.prepared, row.prepared.version.membership_type.name)}
        for row in rows
    ]
    return {
        "rows": entries,
        "required_total": money(sum(item["required_cents"] for item in entries)),
        "optional_total": money(sum(item["optional_cents"] for item in entries)),
        "optional_count": sum(len(item["optional_lines"]) for item in entries),
        "total": money(sum(row.prepared.total for row in rows)),
    }
