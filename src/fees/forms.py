from decimal import Decimal

from django import forms
from django.db.models import Q

from members.models import MembershipType

from . import catalog
from .models import AssociationFeeGroup, FeeItem, FeeRecipient

MAX_CHOICES = 1000
REASON = "Begründung"


class NamedChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return obj.name


class NamedMultipleChoiceField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, obj):
        return obj.name


def limited_choices(model, current_id=None):
    active = model.objects.filter(is_active=True).order_by("name", "pk")
    return model.objects.filter(
        Q(pk__in=active.values("pk")[:MAX_CHOICES]) | Q(pk=current_id),
    ).order_by("name", "pk")


def initial_for(obj, fields):
    if obj is None:
        return {"expected": 0}
    return catalog.snapshot(obj, fields) | {"expected": obj.generation}


class ReasonForm(forms.Form):
    reason = forms.CharField(label=REASON, max_length=300, widget=forms.Textarea(attrs={"rows": 2}))


class VersionedForm(ReasonForm):
    expected = forms.IntegerField(min_value=0, widget=forms.HiddenInput)


class ScheduleCreateForm(ReasonForm):
    year = forms.IntegerField(label="Beitragsjahr", min_value=1900, max_value=9999)
    field_order = ("year", "reason")


def date_field(label):
    return forms.DateField(
        label=label, required=False, input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )


class ScheduleForm(VersionedForm):
    reporting_date = date_field("Stichtag")
    due_date = date_field("Fälligkeit")
    late_report_deadline = date_field("Nachmeldefrist")
    source_note = forms.CharField(
        label="Quellen und Nachweise", max_length=8000, required=False,
        widget=forms.Textarea(attrs={"rows": 5}),
    )
    decision = forms.CharField(label="Beschlussgrundlage", max_length=500, required=False)
    field_order = (*catalog.SCHEDULE_FIELDS, "reason", "expected")


class ApprovalForm(VersionedForm):
    confirm = forms.BooleanField(label="Geprüften Tarifstand ausdrücklich lokal freigeben")
    field_order = ("reason", "confirm", "expected")


class CatalogForm(VersionedForm):
    name = forms.CharField(label="Bezeichnung", max_length=180)
    is_active = forms.BooleanField(label="Aktiv", required=False, initial=True)

    def __init__(self, kind, *args, obj=None, **kwargs):
        super().__init__(*args, **kwargs)
        if kind == "group":
            self.fields["description"] = forms.CharField(label="Beschreibung", max_length=500, required=False)
        if kind == "item":
            self.fields.update(item_fields(obj))
        self.order_fields([*catalog.CATALOG_MODELS[kind][1], "reason", "expected"])


def item_fields(obj):
    return {
        "recipient": NamedChoiceField(
            label="Empfänger", queryset=limited_choices(FeeRecipient, obj.recipient_id if obj else None),
            help_text="Bis zu 1000 aktive Empfänger und der gespeicherte Eintrag.",
        ),
        "purpose": forms.CharField(label="Zweck", max_length=500, required=False),
        "basis": forms.ChoiceField(label="Berechnungsbasis", choices=FeeItem._meta.get_field("basis").choices),
        "scope": forms.ChoiceField(label="Geltungsbereich", choices=FeeItem._meta.get_field("scope").choices),
        "required": forms.BooleanField(label="Pflichtbeitrag", initial=True, required=False),
        "option_group": forms.CharField(
            label="Exklusive Optionsgruppe", required=False, max_length=80,
            help_text="Nur bei optionalen Beiträgen; je Optionsgruppe ist höchstens eine Variante zulässig.",
        ),
    }


def euro_field(label):
    return forms.DecimalField(
        label=label, required=False, min_value=Decimal("0"), max_value=Decimal("10000000"),
        max_digits=10, decimal_places=2, help_text="Leer = ungeklärt / nicht anwendbar, 0,00 = ausdrücklich null.",
    )


def as_cents(value):
    return None if value is None else int(value * 100)


class RateForm(VersionedForm):
    item = NamedChoiceField(label="Beitragsart", queryset=FeeItem.objects.none())
    membership_type = NamedChoiceField(
        label="Mitgliedschaftstyp", queryset=MembershipType.objects.none(), required=False,
    )
    association_group = NamedChoiceField(
        label="Verbandsgruppe", queryset=AssociationFeeGroup.objects.none(), required=False,
    )
    annual_euro = euro_field("Jahresbetrag (EUR)")
    per_colony_euro = euro_field("Betrag je Volk (EUR)")
    enabled = forms.BooleanField(label="Tarifposition aktiv", required=False, initial=True)
    source_note = forms.CharField(label="Quelle / Nachweis", max_length=500, required=False)
    field_order = ("item", "membership_type", "association_group", "annual_euro", "per_colony_euro",
                   "enabled", "source_note", "reason", "expected")

    def __init__(self, *args, rate=None, **kwargs):
        super().__init__(*args, **kwargs)
        for field, model in (("item", FeeItem), ("membership_type", MembershipType),
                             ("association_group", AssociationFeeGroup)):
            self.fields[field].queryset = limited_choices(model, getattr(rate, field + "_id", None))
            self.fields[field].help_text = "Bis zu 1000 aktive Einträge und der gespeicherte Eintrag."

    def rate_data(self):
        data = {field: self.cleaned_data[field] for field in catalog.RATE_FIELDS
                if field not in {"annual_cents", "per_colony_cents"}}
        return data | {
            "annual_cents": as_cents(self.cleaned_data["annual_euro"]),
            "per_colony_cents": as_cents(self.cleaned_data["per_colony_euro"]),
        }


def rate_initial(schedule, rate):
    initial = {"expected": schedule.generation, "enabled": True}
    if rate is None:
        return initial
    initial.update(catalog.snapshot(rate, catalog.RATE_FIELDS))
    for name in ("annual", "per_colony"):
        cents = getattr(rate, name + "_cents")
        initial[name + "_euro"] = None if cents is None else Decimal(cents) / 100
    return initial


class PreviewForm(forms.Form):
    membership_type = NamedChoiceField(label="Mitgliedschaftstyp", queryset=MembershipType.objects.none())
    association_group = NamedChoiceField(label="Verbandsgruppe", queryset=AssociationFeeGroup.objects.none())
    colony_count = forms.IntegerField(
        label="Anzahl Bienenvölker", min_value=0, max_value=10**9, required=False,
        help_text="Leer bedeutet keine Meldung. Eine ausdrückliche Null ist davon verschieden.",
    )
    assumption = forms.TypedChoiceField(
        label="Annahme zur Ortsvereinsbefreiung (nur Simulation)",
        choices=[("", "Keine Annahme"), ("yes", "Befreit"), ("no", "Nicht befreit")],
        coerce=lambda value: value == "yes", empty_value=None, required=False,
        help_text="Nur wenn keine bestätigte Typregel am Stichtag vorliegt.",
    )
    options = NamedMultipleChoiceField(
        label="Optionale Beiträge", queryset=FeeItem.objects.none(), required=False,
        help_text="Nur zum gewählten Typ bzw. zur Verbandsgruppe passende Optionen auswählen.",
    )

    def __init__(self, schedule, *args, **kwargs):
        super().__init__(*args, **kwargs)
        rates = schedule.rates.filter(enabled=True)
        for field, model in (("membership_type", MembershipType), ("association_group", AssociationFeeGroup)):
            self.fields[field].queryset = model.objects.filter(
                pk__in=rates.values(field + "_id"),
            ).order_by("name", "pk")
        self.fields["options"].queryset = FeeItem.objects.filter(
            pk__in=rates.filter(required=False).values("item_id"),
        ).order_by("name", "pk")
