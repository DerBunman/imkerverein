"""Forms for supplier orders, goods receipts, pickup and pickup notices (#64/#65)."""
from uuid import uuid4

from django import forms

from .aggregation import normalize_preview_digest
from .models import POSITIVE_QUANTITY_MAX, SIGNED_QUANTITY_MIN


class SupplierOrderCreateForm(forms.Form):
    campaign = forms.UUIDField(widget=forms.HiddenInput)
    supplier = forms.CharField(max_length=160, widget=forms.HiddenInput)
    expected_campaign_revision = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    preview_digest = forms.CharField(
        max_length=64, min_length=64, widget=forms.HiddenInput, required=True,
        error_messages={
            "required": "Bitte Vorschau neu laden: Vorschauprüfsumme fehlt.",
            "min_length": "Bitte Vorschau neu laden: Vorschauprüfsumme ist ungültig.",
            "max_length": "Bitte Vorschau neu laden: Vorschauprüfsumme ist ungültig.",
        },
    )
    submission_id = forms.UUIDField(widget=forms.HiddenInput, required=True)
    reason = forms.CharField(
        label="Grund für neue Version (nur nötig, wenn bereits eine Lieferantenbestellung besteht)",
        required=False, max_length=300, widget=forms.Textarea(attrs={"rows": 2}),
    )
    confirm = forms.BooleanField(label="Lieferantenbestellung ausdrücklich bestätigen")

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("auto_id", "supplier-order-create-%s")
        super().__init__(*args, **kwargs)
        if not self.is_bound and not self.initial.get("submission_id"):
            self.initial["submission_id"] = uuid4()

    def clean_preview_digest(self):
        return normalize_preview_digest(self.cleaned_data.get("preview_digest"))


class _LineQuantityForm(forms.Form):
    quantity_kind = "receipt"
    zero_mode = "include"

    def __init__(self, lines, *args, **kwargs):
        self.lines = list(lines)
        super().__init__(*args, **kwargs)
        for line in self.lines:
            name = self._field_name(line)
            if self.quantity_kind == "receipt":
                field = forms.IntegerField(
                    label=f"Menge {line.product_name} ({line.unit_name})",
                    required=False, min_value=0, max_value=POSITIVE_QUANTITY_MAX,
                    widget=forms.NumberInput(attrs={"inputmode": "numeric", "step": "1"}),
                )
            elif self.quantity_kind == "handover":
                field = forms.IntegerField(
                    label=f"Abholmenge {line.product_name} ({line.unit_name})",
                    required=False, min_value=0, max_value=POSITIVE_QUANTITY_MAX,
                    widget=forms.NumberInput(attrs={"inputmode": "numeric", "step": "1"}),
                )
            else:
                field = forms.IntegerField(
                    label=f"Delta {line.product_name} ({line.unit_name})",
                    required=False, min_value=SIGNED_QUANTITY_MIN,
                    max_value=POSITIVE_QUANTITY_MAX,
                    widget=forms.NumberInput(attrs={"inputmode": "numeric", "step": "1"}),
                )
            self.fields[name] = field

    @staticmethod
    def _field_name(line):
        token = line.pk.hex if hasattr(line.pk, "hex") else str(line.pk)
        return f"qty_{token}"

    def rows(self):
        return [
            {"line": line, "name": self._field_name(line), "field": self[self._field_name(line)]}
            for line in self.lines
        ]

    def _raw_value(self, name):
        if not self.is_bound:
            return ""
        return str(self.data.get(self.add_prefix(name), "")).strip()

    def entries(self):
        result = {}
        for line in self.lines:
            name = self._field_name(line)
            raw = self._raw_value(name)
            if raw == "":
                continue
            value = self.cleaned_data.get(name)
            if value is None:
                continue
            if self.quantity_kind in {"handover"} and self.zero_mode == "omit" and value == 0:
                continue
            result[str(line.pk)] = value
        return result

    def clean(self):
        data = super().clean()
        if self.is_bound:
            invalid = any(
                self._field_name(line) in self.errors for line in self.lines
                if self._raw_value(self._field_name(line)) != ""
            )
            if not invalid and not self.entries():
                self.add_error(None, "Bitte mindestens eine Menge angeben.")
            if self.quantity_kind in {"correction"}:
                for line in self.lines:
                    name = self._field_name(line)
                    if name in data and data.get(name) == 0:
                        self.add_error(name, "Korrekturmenge darf nicht 0 sein.")
        return data


class GoodsReceiptForm(_LineQuantityForm):
    quantity_kind = "receipt"
    zero_mode = "include"
    submission_id = forms.UUIDField(widget=forms.HiddenInput, required=True)
    note = forms.CharField(
        label="Hinweis zum Wareneingang (optional)", required=False, max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    confirm = forms.BooleanField(label="Wareneingang ausdrücklich dokumentieren")

    def __init__(self, lines, *args, **kwargs):
        kwargs.setdefault("auto_id", "receipt-%s")
        super().__init__(lines, *args, **kwargs)
        if not self.is_bound and not self.initial.get("submission_id"):
            self.initial["submission_id"] = uuid4()


class GoodsReceiptCorrectionForm(_LineQuantityForm):
    quantity_kind = "correction"
    zero_mode = "reject"
    submission_id = forms.UUIDField(widget=forms.HiddenInput, required=True)
    reason = forms.CharField(
        label="Grund der Korrektur", max_length=300, widget=forms.Textarea(attrs={"rows": 2}),
    )
    confirm = forms.BooleanField(label="Korrektur ausdrücklich bestätigen")

    def __init__(self, lines, *args, **kwargs):
        kwargs.setdefault("auto_id", "receipt-corr-%s")
        super().__init__(lines, *args, **kwargs)
        if not self.is_bound and not self.initial.get("submission_id"):
            self.initial["submission_id"] = uuid4()


class SupplierOrderCorrectionForm(_LineQuantityForm):
    quantity_kind = "correction"
    zero_mode = "reject"
    submission_id = forms.UUIDField(widget=forms.HiddenInput, required=True)
    reason = forms.CharField(
        label="Grund der Bestellmengen-Korrektur", max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    confirm = forms.BooleanField(label="Bestellmengen-Korrektur ausdrücklich bestätigen")

    def __init__(self, lines, *args, **kwargs):
        kwargs.setdefault("auto_id", "supplier-corr-%s")
        super().__init__(lines, *args, **kwargs)
        if not self.is_bound and not self.initial.get("submission_id"):
            self.initial["submission_id"] = uuid4()


class OrderPickupForm(_LineQuantityForm):
    quantity_kind = "handover"
    zero_mode = "omit"
    expected = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    submission_id = forms.UUIDField(widget=forms.HiddenInput, required=True)
    note = forms.CharField(
        label="Notiz zur Abholung (optional)", required=False, max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    confirm = forms.BooleanField(label="Übergabe / Abholung ausdrücklich dokumentieren")

    def __init__(self, lines, *args, **kwargs):
        kwargs.setdefault("auto_id", "admin-pickup-%s")
        super().__init__(lines, *args, **kwargs)
        if not self.is_bound and not self.initial.get("submission_id"):
            self.initial["submission_id"] = uuid4()


class OrderPickupCorrectionForm(_LineQuantityForm):
    quantity_kind = "correction"
    zero_mode = "reject"
    expected = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    submission_id = forms.UUIDField(widget=forms.HiddenInput, required=True)
    reason = forms.CharField(
        label="Grund der Abholkorrektur", max_length=300, widget=forms.Textarea(attrs={"rows": 2}),
    )
    confirm = forms.BooleanField(label="Abholkorrektur ausdrücklich bestätigen")

    def __init__(self, lines, *args, **kwargs):
        kwargs.setdefault("auto_id", "admin-pickup-correct-%s")
        super().__init__(lines, *args, **kwargs)
        if not self.is_bound and not self.initial.get("submission_id"):
            self.initial["submission_id"] = uuid4()


class ManualNoticeCompleteForm(forms.Form):
    notice = forms.UUIDField(widget=forms.HiddenInput)
    expected = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    note = forms.CharField(
        label="Nachweis", max_length=300, widget=forms.Textarea(attrs={"rows": 2}),
    )
    confirm = forms.BooleanField(label="Dokumentation ausdrücklich bestätigen")
