"""Shared form widgets for the role and permission administration."""
from django import forms

from .permissions import CATALOG, RESOURCE_LABELS, RESOURCE_ORDER


class PermissionCheckboxSelect(forms.CheckboxSelectMultiple):
    """Render permissions grouped by domain with descriptions and privilege badges."""

    template_name = "accounts/widgets/permission_checkbox_select.html"

    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(
            name, value, label, selected, index, subindex=subindex, attrs=attrs,
        )
        rule = CATALOG.get(value)
        option.update({
            "description": rule.description if rule else "",
            "privileged": bool(rule and rule.privileged),
            "template_name": "accounts/widgets/permission_checkbox_option.html",
        })
        return option

    def optgroups(self, name, value, attrs=None):
        grouped = {}
        for _group, group_options, _index in super().optgroups(name, value, attrs):
            for option in group_options:
                rule = CATALOG.get(option["value"])
                resource = rule.resource if rule else "other"
                grouped.setdefault(resource, []).append(option)
        order = {resource: index for index, resource in enumerate(RESOURCE_ORDER)}
        resources = sorted(
            grouped,
            key=lambda resource: (order.get(resource, len(order)), RESOURCE_LABELS.get(resource, resource)),
        )
        return [
            (RESOURCE_LABELS.get(resource, "Weitere Rechte"), grouped[resource], index)
            for index, resource in enumerate(resources)
        ]
