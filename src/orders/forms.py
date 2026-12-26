"""Forms for collective order administration and checkout (#53-#57)."""
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from django import forms
from django.db.models import Q

from events.local_time import InvalidLocalTime, resolve_berlin_time
from members.models import Member

from .models import (
    MAX_CENTS,
    MAX_QUANTITY,
    Campaign,
    Product,
    ProductCategory,
    Supplier,
    Unit,
)

OCCURRENCE_CHOICES = [
    ("", "Keine doppelte Uhrzeit"),
    ("earlier", "Frühere Uhrzeit"),
    ("later", "Spätere Uhrzeit"),
]
TIER_PAIR_PARTS = 2
EURO_CENTS_PATTERN = re.compile(r"^[+-]?\d+(?:[.,]\d{1,2})?$")
DATE_INPUT_FORMAT = "%Y-%m-%d"


class EuroField(forms.DecimalField):
    def to_python(self, value):
        if isinstance(value, str):
            value = value.strip().replace(",", ".")
            if value and EURO_CENTS_PATTERN.fullmatch(value) is None:
                raise forms.ValidationError("Ungültiger Preis (höchstens zwei Dezimalstellen).")
        return super().to_python(value)


def euro_field(label, *, required=False):
    return EuroField(
        label=label, required=required, min_value=Decimal("0"), max_value=Decimal("10000000"),
        max_digits=12, decimal_places=2, widget=forms.TextInput(attrs={"inputmode": "decimal"}),
    )


def to_cents(value):
    if value in (None, ""):
        return None
    if isinstance(value, str):
        text = value.strip().replace(",", ".")
        if not text or EURO_CENTS_PATTERN.fullmatch(text) is None:
            raise forms.ValidationError("Ungültiger Preis (höchstens zwei Dezimalstellen).")
        value = text
    if not isinstance(value, Decimal):
        try:
            value = Decimal(str(value))
        except (InvalidOperation, ValueError):
            raise forms.ValidationError("Ungültiger Preis.") from None
    if not value.is_finite():
        raise forms.ValidationError("Ungültiger Preis.")
    try:
        scaled = value * 100
        if not scaled.is_finite() or scaled != scaled.to_integral_value():
            raise forms.ValidationError("Preis darf höchstens zwei Dezimalstellen haben.")
        cents = int(scaled)
    except (InvalidOperation, ValueError, OverflowError):
        raise forms.ValidationError("Ungültiger Preis.") from None
    if cents < 1 or cents > MAX_CENTS:
        raise forms.ValidationError("Preis muss positiv und im zulässigen Bereich sein.")
    return cents


def _resolve_berlin(date_value, time_value, occurrence):
    if not date_value or not time_value:
        return None
    try:
        return resolve_berlin_time(
            datetime.combine(date_value, time_value), occurrence=occurrence or None,
        )
    except InvalidLocalTime as error:
        raise forms.ValidationError(str(error)) from error


def _limited(model, current=None, current_id=None, *filters):
    rows = model.objects.filter(*filters)
    if current_id is not None:
        rows = rows.filter(Q(is_active=True) | Q(pk=current_id))
    else:
        rows = rows.filter(is_active=True)
    limited_ids = rows.order_by("name", "pk").values("pk")[:1000]
    return model.objects.filter(pk__in=limited_ids).order_by("name", "pk")


class CatalogForm(forms.Form):
    expected = forms.IntegerField(widget=forms.HiddenInput, required=False, min_value=0)

    def __init__(self, kind, *args, obj=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.kind = kind
        limits = {"category": 120, "unit": 60, "supplier": 160, "product": 160}
        self.fields["name"] = forms.CharField(label="Bezeichnung", max_length=limits[kind])
        if kind in {"category", "supplier"}:
            field = "description" if kind == "category" else "note"
            self.fields[field] = forms.CharField(
                label="Beschreibung" if kind == "category" else "Hinweis", required=False,
                widget=forms.Textarea(attrs={"rows": 3}),
            )
        elif kind == "unit":
            self.fields["abbreviation"] = forms.CharField(label="Kürzel (optional)", max_length=20, required=False)
        elif kind == "product":
            self.fields["description"] = forms.CharField(
                label="Beschreibung", required=False, widget=forms.Textarea(attrs={"rows": 3}),
            )
            self.fields["category"] = forms.ModelChoiceField(
                label="Kategorie", queryset=_limited(ProductCategory, current_id=obj.category_id if obj else None),
            )
            self.fields["unit"] = forms.ModelChoiceField(
                label="Einheit", queryset=_limited(Unit, current_id=obj.unit_id if obj else None),
            )
            self.fields["supplier"] = forms.ModelChoiceField(
                label="Lieferant", queryset=_limited(Supplier, current_id=obj.supplier_id if obj else None),
            )
        self.fields["is_active"] = forms.BooleanField(label="Aktiv", required=False, initial=True)
        order = ["name"]
        if kind == "product":
            order += ["category", "unit", "supplier", "description", "is_active"]
        elif kind == "unit":
            order += ["abbreviation", "is_active"]
        else:
            order += ["description" if kind == "category" else "note", "is_active"]
        order.append("expected")
        self.order_fields(order)


class CampaignForm(forms.Form):
    title = forms.CharField(label="Titel", max_length=160)
    description = forms.CharField(label="Beschreibung", required=False, widget=forms.Textarea(attrs={"rows": 4}))
    visibility = forms.ChoiceField(label="Sichtbarkeit", choices=Campaign.Visibility.choices)
    price_mode = forms.ChoiceField(label="Preismodell", choices=Campaign.PriceMode.choices)
    opens_date = forms.DateField(
        label="Bestellbeginn am",
        widget=forms.DateInput(format=DATE_INPUT_FORMAT, attrs={"type": "date"}),
    )
    opens_time = forms.TimeField(label="Bestellbeginn um", widget=forms.TimeInput(attrs={"type": "time"}))
    opens_occurrence = forms.ChoiceField(label="Beginn bei doppelter Uhrzeit", required=False,
                                         choices=OCCURRENCE_CHOICES)
    closes_date = forms.DateField(
        label="Bestellschluss am",
        widget=forms.DateInput(format=DATE_INPUT_FORMAT, attrs={"type": "date"}),
    )
    closes_time = forms.TimeField(label="Bestellschluss um", widget=forms.TimeInput(attrs={"type": "time"}))
    closes_occurrence = forms.ChoiceField(label="Schluss bei doppelter Uhrzeit", required=False,
                                          choices=OCCURRENCE_CHOICES)
    payment_due_mode = forms.ChoiceField(label="Zahlungsfälligkeit", choices=Campaign.PaymentDueMode.choices)
    payment_due_on = forms.DateField(
        label="Fälligkeitsdatum", required=False,
        widget=forms.DateInput(format=DATE_INPUT_FORMAT, attrs={"type": "date"}),
        help_text="Nur bei festem Fälligkeitsdatum.",
    )
    payment_due_days = forms.IntegerField(
        label="Zahlungsfrist nach Bestätigung (Tage)", required=False, min_value=1, max_value=3650,
        help_text="Nur bei Frist nach Bestätigung (1 bis 3650 Tage).",
    )
    expected = forms.IntegerField(widget=forms.HiddenInput, required=False, min_value=0)

    def __init__(self, *args, campaign=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.campaign = campaign

    def clean(self):
        data = super().clean()
        data["order_opens_at"] = _resolve_berlin(
            data.get("opens_date"), data.get("opens_time"), data.get("opens_occurrence"),
        )
        data["order_closes_at"] = _resolve_berlin(
            data.get("closes_date"), data.get("closes_time"), data.get("closes_occurrence"),
        )
        if data["order_opens_at"] and data["order_closes_at"] and data["order_closes_at"] <= data["order_opens_at"]:
            raise forms.ValidationError("Das Bestellende muss nach dem Bestellbeginn liegen.")
        mode = data.get("payment_due_mode")
        if mode == Campaign.PaymentDueMode.FIXED_DATE:
            if not data.get("payment_due_on"):
                self.add_error("payment_due_on", "Bitte ein Fälligkeitsdatum angeben.")
            if data.get("payment_due_days") not in (None, ""):
                self.add_error("payment_due_days", "Bei festem Datum ist keine Frist zulässig.")
            data["payment_due_days"] = None
        elif mode == Campaign.PaymentDueMode.DAYS_AFTER_CONFIRMATION:
            if data.get("payment_due_days") in (None, ""):
                self.add_error("payment_due_days", "Bitte eine Frist in Tagen angeben.")
            if data.get("payment_due_on"):
                self.add_error("payment_due_on", "Bei Frist nach Bestätigung ist kein festes Datum zulässig.")
            data["payment_due_on"] = None
        return data

    @classmethod
    def initial_for(cls, campaign):
        from django.utils import timezone
        opens = timezone.localtime(campaign.order_opens_at)
        closes = timezone.localtime(campaign.order_closes_at)
        return {
            "title": campaign.title, "description": campaign.description,
            "visibility": campaign.visibility, "price_mode": campaign.price_mode,
            "opens_date": opens.date(), "opens_time": opens.time().replace(microsecond=0),
            "closes_date": closes.date(), "closes_time": closes.time().replace(microsecond=0),
            "payment_due_mode": campaign.payment_due_mode,
            "payment_due_on": campaign.payment_due_on, "payment_due_days": campaign.payment_due_days,
            "expected": campaign.revision,
        }


def _parse_euro_cents(raw):
    text = (raw or "").strip().replace("€", "").strip()
    if not text:
        return None
    if EURO_CENTS_PATTERN.fullmatch(text) is None:
        raise forms.ValidationError("Ungültiger Preis (höchstens zwei Dezimalstellen).")
    try:
        value = Decimal(text.replace(",", "."))
    except InvalidOperation:
        raise forms.ValidationError("Ungültiger Preis.") from None
    return to_cents(value)


def _parse_tier_line(index, line):
    parts = [part.strip() for part in line.split(";")]
    if len(parts) != TIER_PAIR_PARTS:
        raise forms.ValidationError(f"Zeile {index}: Bitte „Menge; Preis“ angeben.")
    try:
        minimum = int(parts[0])
    except ValueError:
        raise forms.ValidationError(f"Zeile {index}: Menge ist keine ganze Zahl.") from None
    if minimum < 1 or minimum > MAX_QUANTITY:
        raise forms.ValidationError(f"Zeile {index}: Ungültige Menge.")
    try:
        price = _parse_euro_cents(parts[1])
    except forms.ValidationError as error:
        raise forms.ValidationError(f"Zeile {index}: {error.messages[0]}") from None
    if price is None:
        raise forms.ValidationError(f"Zeile {index}: Bitte Preis angeben.")
    return minimum, price


def _validate_tier_order(ordered):
    if ordered and ordered[0][0] != 1:
        raise forms.ValidationError("Die erste Staffel muss bei Menge 1 beginnen.")
    for (_, previous_price), (_, price) in zip(ordered, ordered[1:], strict=False):
        if price > previous_price:
            raise forms.ValidationError("Staffelpreise dürfen mit steigender Menge nicht ansteigen.")


class CampaignProductForm(forms.Form):
    product = forms.ModelChoiceField(label="Produkt", queryset=Product.objects.none())
    fixed_price = euro_field("Fixpreis je Einheit (EUR), nur Fixpreismodell")
    min_quantity = forms.IntegerField(label="Mindestmenge je Bestellung", min_value=1, max_value=MAX_QUANTITY,
                                      initial=1)
    max_quantity = forms.IntegerField(label="Höchstmenge je Bestellung (optional)", required=False,
                                      min_value=1, max_value=MAX_QUANTITY)
    position = forms.IntegerField(label="Sortierposition", min_value=0, max_value=10000, initial=0)
    tiers = forms.CharField(
        label="Staffelpreise (nur variables Preismodell)", required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
        help_text="Je Zeile „ab Menge; Preis in EUR“, z. B. 1; 12,50. Die erste Staffel muss bei Menge 1 beginnen.",
    )
    expected = forms.IntegerField(widget=forms.HiddenInput, required=False, min_value=0)

    def __init__(self, campaign, *args, obj=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.campaign = campaign
        self.obj = obj
        self.fields["product"].queryset = _limited(
            Product, current_id=obj.product_id if obj else None,
        )
        if obj is not None:
            self.initial.setdefault("product", obj.product_id)
            self.initial.setdefault("min_quantity", obj.min_quantity)
            self.initial.setdefault("max_quantity", obj.max_quantity)
            self.initial.setdefault("position", obj.position)
            if obj.fixed_unit_price_cents is not None:
                self.initial.setdefault("fixed_price", Decimal(obj.fixed_unit_price_cents) / 100)
            tiers = list(obj.tiers.all().order_by("min_quantity"))
            if tiers:
                self.initial.setdefault("tiers", "\n".join(
                    f"{tier.min_quantity}; {Decimal(tier.unit_price_cents) / 100:.2f}".replace(".", ",")
                    for tier in tiers
                ))

    def clean_fixed_price(self):
        return to_cents(self.cleaned_data.get("fixed_price"))

    def clean_tiers(self):
        raw = self.cleaned_data.get("tiers") or ""
        parsed = [
            _parse_tier_line(index, line.strip())
            for index, line in enumerate(raw.splitlines(), start=1)
            if line.strip()
        ]
        if len({minimum for minimum, _ in parsed}) != len(parsed):
            raise forms.ValidationError("Staffelgrenzen dürfen nicht doppelt vorkommen.")
        ordered = sorted(parsed)
        if self.campaign.price_mode == Campaign.PriceMode.VARIABLE:
            _validate_tier_order(ordered)
        return ordered

    def clean(self):
        data = super().clean()
        if (data.get("min_quantity") and data.get("max_quantity") is not None
                and data["max_quantity"] < data["min_quantity"]):
            self.add_error("max_quantity", "Höchstmenge muss mindestens der Mindestmenge entsprechen.")
        tiers = data.get("tiers") or []
        max_quantity = data.get("max_quantity")
        if (self.campaign.price_mode == Campaign.PriceMode.VARIABLE and max_quantity is not None
                and any(minimum > max_quantity for minimum, _ in tiers)):
            self.add_error("tiers", "Staffelgrenzen dürfen die Höchstmenge je Bestellung nicht überschreiten.")
        return data


class OrderCreateForm(forms.Form):
    submission_id = forms.UUIDField(widget=forms.HiddenInput, required=True)

    def __init__(self, campaign, products, *args, member=None, include_reason=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.campaign = campaign
        self.products = list(products)
        self.quantity_fields = []
        for row in self.products:
            name = f"qty_{row.pk.hex}"
            max_value = row.max_quantity or MAX_QUANTITY
            field = forms.IntegerField(
                label=f"{row.product.name} ({row.product.unit.name})",
                min_value=1, max_value=max_value, required=False,
                widget=forms.NumberInput(attrs={"inputmode": "numeric", "step": "1"}),
                help_text=(f"Mindestens {row.min_quantity}" if row.min_quantity > 1 else "")
                + (f", höchstens {max_value}" if row.max_quantity else ""),
            )
            self.fields[name] = field
            self.quantity_fields.append((row, self[name]))
        self.fields["reason"] = forms.CharField(
            label="Grund / Hinweis zur Offline-Erfassung", required=False, max_length=300,
            widget=forms.Textarea(attrs={"rows": 2}),
        ) if include_reason else None
        if not include_reason:
            self.fields.pop("reason")
        self.initial.setdefault("submission_id", kwargs.get("initial", {}).get("submission_id"))
        self.fields["submission_id"].initial = kwargs.get("initial", {}).get("submission_id")

    def quantities(self):
        result = {}
        for row, _field in self.quantity_fields:
            value = self.cleaned_data.get(f"qty_{row.pk.hex}")
            if value is not None:
                result[str(row.pk)] = value
        return result


class OrderEditForm(forms.Form):
    expected = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    reason = forms.CharField(label="Grund der Korrektur", required=False, max_length=300,
                             widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, campaign, products, *args, initial_quantities=None, require_reason=False,
                 allow_zero=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.campaign = campaign
        self.products = list(products)
        self.quantity_fields = []
        initial_quantities = initial_quantities or {}
        for row in self.products:
            name = f"qty_{row.pk.hex}"
            max_value = row.max_quantity or MAX_QUANTITY
            field = forms.IntegerField(
                label=f"{row.product.name} ({row.product.unit.name})",
                min_value=0 if allow_zero else 1, max_value=max_value, required=False,
                widget=forms.NumberInput(attrs={"inputmode": "numeric", "step": "1"}),
                help_text=(f"Mindestens {row.min_quantity}" if row.min_quantity > 1 else "")
                + (f", höchstens {max_value}" if row.max_quantity else ""),
            )
            self.fields[name] = field
            self.quantity_fields.append((row, self[name]))
            if str(row.pk) in initial_quantities:
                self.initial[name] = initial_quantities[str(row.pk)]
        if not require_reason:
            self.fields["reason"].required = False

    def quantities(self):
        return {
            str(row.pk): self.cleaned_data.get(f"qty_{row.pk.hex}")
            for row, _field in self.quantity_fields
        }


class AdminOrderEditForm(OrderEditForm):
    def __init__(self, *args, **kwargs):
        kwargs["require_reason"] = True
        super().__init__(*args, **kwargs)
        self.fields["reason"].required = True


class RevisionConfirmForm(forms.Form):
    expected = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    confirm = forms.BooleanField(label="Aktion ausdrücklich bestätigen")


class CampaignCancelForm(forms.Form):
    expected = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    reason = forms.CharField(label="Grund", max_length=300, widget=forms.Textarea(attrs={"rows": 2}))
    confirm = forms.BooleanField(label="Kampagnenstornierung ausdrücklich bestätigen")


class OrderConfirmForm(forms.Form):
    expected = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    reason = forms.CharField(label="Grund / Hinweis", required=False, max_length=300,
                             widget=forms.Textarea(attrs={"rows": 2}))
    confirm = forms.BooleanField(
        label="Verbindlichen Endpreis und Mengen ausdrücklich bestätigen",
    )


class OrderShortfallCreditForm(forms.Form):
    expected = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    submission_id = forms.UUIDField(widget=forms.HiddenInput, required=True)
    reason = forms.CharField(
        label="Grund der Fehlmengen-Gutschrift", required=True, max_length=300,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    short_delivery_reference = forms.CharField(
        label="Nachweisreferenz der endgültigen Minderlieferung", required=True, max_length=160,
        help_text="z. B. Lieferschein-, Wareneingangs- oder Übergabereferenz.",
    )
    final_short_delivery_confirmed = forms.BooleanField(
        label="Endgültige Minderlieferung ausdrücklich bestätigt", required=False,
    )
    confirm = forms.BooleanField(
        label="Fehlmengen-Gutschrift ausdrücklich bestätigen", required=False,
    )

    def __init__(self, items, *args, credited_quantities=None, prepared_quantities=None,
                 open_quantities=None, **kwargs):
        kwargs.setdefault("auto_id", "admin-shortfall-%s")
        super().__init__(*args, **kwargs)
        self.items = list(items)
        credited_quantities = credited_quantities or {}
        prepared_quantities = prepared_quantities or {}
        open_quantities = open_quantities or {}
        self.quantity_fields = []
        self.credit_rows = []
        for item in self.items:
            key = str(item.campaign_product_id)
            credited = credited_quantities.get(key, 0)
            effective = getattr(item, "effective_quantity", item.quantity)
            remaining = open_quantities.get(key, max(effective - credited, 0))
            unit = item.unit_name + (f" ({item.unit_abbreviation})" if item.unit_abbreviation else "")
            name = f"shortfall_{item.campaign_product_id.hex}"
            field = forms.IntegerField(
                label=f"Fehlmenge {item.product_name} ({unit})",
                required=False, min_value=1, max_value=max(effective, 1),
                widget=forms.NumberInput(attrs={"inputmode": "numeric", "step": "1"}),
                help_text=(
                    f"Bestellt {effective}, bereits gutgeschrieben {credited}, verfügbar {remaining}."
                ),
            )
            self.fields[name] = field
            bound = self[name]
            self.quantity_fields.append((item, bound))
            if key in prepared_quantities and not self.is_bound:
                self.initial[name] = prepared_quantities[key]
            self.credit_rows.append({
                "item": item, "remaining": remaining, "credited": credited,
                "field": bound if remaining > 0 else None,
            })
        if not self.is_bound and not self.initial.get("submission_id"):
            self.initial["submission_id"] = uuid4()

    def quantities(self):
        result = {}
        for item, field in self.quantity_fields:
            value = self.cleaned_data.get(field.name)
            if value is not None:
                result[str(item.campaign_product_id)] = value
        return result

    def clean(self):
        data = super().clean()
        if self.is_bound:
            reference = (data.get("short_delivery_reference") or "").strip()
            if not reference and "short_delivery_reference" not in self.errors:
                self.add_error(
                    "short_delivery_reference",
                    "Bitte eine Nachweisreferenz für die endgültige Minderlieferung angeben.",
                )
            if not data.get("final_short_delivery_confirmed") and (
                "final_short_delivery_confirmed" not in self.errors
            ):
                self.add_error(
                    "final_short_delivery_confirmed",
                    "Bitte die endgültige Minderlieferung ausdrücklich bestätigen.",
                )
            invalid = any(field.name in self.errors for _item, field in self.quantity_fields)
            if not invalid and not self.quantities():
                self.add_error(None, "Bitte mindestens eine Fehlmenge größer als 0 angeben.")
        return data


class OrderCancelForm(forms.Form):
    expected = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    reason = forms.CharField(label="Grund der Stornierung", required=False, max_length=300,
                             widget=forms.Textarea(attrs={"rows": 2}))
    confirm = forms.BooleanField(label="Stornierung ausdrücklich bestätigen")


class AdminOrderCancelForm(OrderCancelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["reason"].required = True


class PickupForm(forms.Form):
    expected = forms.IntegerField(widget=forms.HiddenInput, min_value=0)
    note = forms.CharField(label="Notiz zur Abholung (optional)", required=False, max_length=300,
                           widget=forms.Textarea(attrs={"rows": 2}))
    confirm = forms.BooleanField(label="Status ausdrücklich bestätigen")


class OfflineMemberForm(forms.Form):
    member = forms.ModelChoiceField(label="Mitglied", queryset=Member.objects.none())

    def __init__(self, members, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["member"].queryset = members


class AggregationFilterForm(forms.Form):
    campaign = forms.UUIDField(label="Kampagne", required=False)
