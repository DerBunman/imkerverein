"""Pure draft calculation; never issues receivables or activates a tariff."""
from django.core.exceptions import ValidationError

MAX_CENTS = 10**12


def known_amounts(rate):
    if rate.basis in {"annual", "both"} and rate.annual_cents is None:
        return False
    return not (rate.basis in {"per_colony", "both"} and rate.per_colony_cents is None)


def line_amount(rate, colony_count, *, local_fee_exempt=None):
    if not rate.enabled or not known_amounts(rate):
        raise ValidationError("Tarif deaktiviert oder Pflichtbetrag ungeklärt.")
    if rate.item.key == "LOCAL_CLUB":
        if type(local_fee_exempt) is not bool:
            raise ValidationError("Ortsvereinsbefreiung ungeklärt.")
        if local_fee_exempt and rate.annual_cents != 0:
            raise ValidationError("Ortsvereinsbeitrag widerspricht der Befreiung.")
    fixed = rate.annual_cents if rate.basis in {"annual", "both"} else 0
    per_colony = rate.per_colony_cents if rate.basis in {"per_colony", "both"} else 0
    if per_colony:
        if type(colony_count) is not int or colony_count < 0:
            raise ValidationError("Völkermeldung fehlt oder ist ungültig.")
        fixed += per_colony * colony_count
    if not 0 <= fixed <= MAX_CENTS:
        raise ValidationError("Beitragsbetrag außerhalb des zulässigen Bereichs.")
    return fixed


def applicable_rates(rates, *, membership_type_id, association_group_id=None, selected_items=(), matrix_mode=False):
    if membership_type_id is None or (not matrix_mode and association_group_id is None):
        raise ValidationError("Mitgliedschaftstyp oder Verbandsgruppe ungeklärt.")
    selected = set(selected_items)
    result, options, found = [], set(), set()
    for rate in rates:
        if not rate.enabled or not (
            rate.membership_type_id == membership_type_id or (
                not matrix_mode and rate.association_group_id == association_group_id
            )
        ):
            continue
        if not rate.required and rate.item_id not in selected:
            continue
        if rate.option_group:
            if rate.option_group in options:
                raise ValidationError("Pro Versicherungsoption ist nur eine Tarifvariante zulässig.")
            options.add(rate.option_group)
        if not rate.required:
            found.add(rate.item_id)
        result.append(rate)
    if selected != found:
        raise ValidationError("Gewählte Option ist für diese Beitragsgruppe nicht verfügbar.")
    if sum(rate.item.key == "LOCAL_CLUB" for rate in result) != 1:
        raise ValidationError("Genau eine Ortsvereinsposition ist erforderlich.")
    return result


def preview(rates, *, membership_type_id, colony_count, local_fee_exempt, association_group_id=None,
            selected_items=(), matrix_mode=False):
    chosen = applicable_rates(rates, membership_type_id=membership_type_id,
                              association_group_id=association_group_id, selected_items=selected_items, matrix_mode=matrix_mode)
    return [(rate, line_amount(rate, colony_count, local_fee_exempt=local_fee_exempt)) for rate in chosen]
