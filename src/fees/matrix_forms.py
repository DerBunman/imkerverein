"""Django forms for the directly editable fee matrix."""
from decimal import Decimal

from django import forms

from . import presentation
from .forms import VersionedForm, as_cents, euro_field


class MatrixForm(VersionedForm):
    shape = forms.CharField(widget=forms.HiddenInput, max_length=64)

    def __init__(self, projection, schedule, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial.update(expected=schedule.generation, shape=projection["shape"])
        self.projection = projection
        for row in projection["rows"]:
            for cell in row["cells"]:
                self.add_cell(row, cell)

    def add_cell(self, row, cell):
        rate = cell["rate"]
        cell["amounts"] = []
        cell["checked"] = rate.enabled if rate else row["required"] and cell["available"]
        prefix = cell["prefix"]
        if not row["required"] and cell["available"]:
            name = prefix + "_enabled"
            label = f"{row['label']} / {cell['kind'].name}: optional zulässig"
            self.fields[name] = forms.BooleanField(label=label, required=False, initial=cell["checked"])
            cell["enabled_field"] = self[name]
        for basis, suffix in (("annual", "jährlich"), ("per_colony", "je Volk")):
            if row["basis"] not in {basis, "both"}:
                continue
            cents = getattr(rate, basis + "_cents") if rate else None
            value = None if cents is None else f"{Decimal(cents) / 100:.2f}".replace(".", ",")
            amount = {"label": suffix, "display": "Offen" if cents is None else presentation.money(cents)}
            if cell["available"]:
                name = prefix + "_" + basis
                label = f"{row['label']} / {cell['kind'].name}: {suffix} (EUR)"
                field = euro_field(label)
                field.initial = value
                field.widget.attrs.update({"aria-label": label, "placeholder": "Offen", "inputmode": "decimal"})
                self.fields[name] = field
                amount["field"] = self[name]
            cell["amounts"].append(amount)
        cell["rebate"] = None
        if row["item"].key == "IVR":
            rebate_cents = rate.includes_district_rebate_cents if rate else None
            rebate_value = (None if rebate_cents is None
                            else f"{Decimal(rebate_cents) / 100:.2f}".replace(".", ","))
            rebate = {
                "label": "Rückvergütung enthalten",
                "display": "unbekannt" if rebate_cents is None else presentation.money(rebate_cents),
            }
            if cell["available"]:
                name = prefix + "_rebate"
                label = f"{row['label']} / {cell['kind'].name}: Rückvergütung enthalten (EUR)"
                field = euro_field(label)
                field.initial = rebate_value
                field.widget.attrs.update({
                    "aria-label": label, "placeholder": "unbekannt", "inputmode": "decimal",
                })
                self.fields[name] = field
                rebate["field"] = self[name]
            cell["rebate"] = rebate

    def clean(self):
        data = super().clean()
        if data.get("shape") != self.projection["shape"]:
            raise forms.ValidationError("Die Matrix wurde inzwischen geändert. Bitte neu laden.")
        for name in self.fields:
            if not name.startswith("cell_") or name.endswith("_enabled"):
                continue
            if name not in self.data:
                self.add_error(name, "Eingabefeld fehlt. Bitte Seite neu laden.")
            elif name in data:
                data[name] = as_cents(data[name])
        return data
