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


def date_field(label, *, required=False):
    return forms.DateField(
        label=label, required=required, input_formats=["%Y-%m-%d"],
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
        "required": forms.BooleanField(label="Pflichtbeitrag", initial=True, required=False),
        "option_group": forms.CharField(
            label="Exklusive Optionsgruppe", required=False, max_length=80,
            help_text="Nur bei optionalen Beiträgen; je Optionsgruppe ist höchstens eine Variante zulässig.",
        ),
    }


class EuroField(forms.DecimalField):
    def to_python(self, value):
        if isinstance(value, str):
            value = value.strip().replace(",", ".")
        return super().to_python(value)


def euro_field(label):
    return EuroField(
        label=label, required=False, min_value=Decimal("0"), max_value=Decimal("10000000"),
        max_digits=10, decimal_places=2, widget=forms.TextInput(attrs={"inputmode": "decimal"}),
        help_text="Leer = ungeklärt, 0,00 = ausdrücklich null.",
    )


def as_cents(value):
    return None if value is None else int(value * 100)


class PreviewForm(forms.Form):
    membership_type = NamedChoiceField(label="Mitgliedschaftstyp", queryset=MembershipType.objects.none())
    association_group = NamedChoiceField(label="Verbandsgruppe", queryset=AssociationFeeGroup.objects.none())
    colony_count = forms.IntegerField(
        label="Anzahl Bienenvölker", min_value=0, max_value=10**9, required=False,
        help_text="Leer bedeutet keine Meldung. Eine ausdrückliche Null ist davon verschieden.",
    )
    assumption = forms.TypedChoiceField(
        label="Ortsvereinsbefreiung für diese Simulation",
        choices=[("", "Keine Annahme"), ("yes", "Befreit"), ("no", "Nicht befreit")],
        coerce=lambda value: value == "yes", empty_value=None, required=False,
        help_text="Für diesen Typ fehlt eine gültige Befreiungsregel am Tarifstichtag.",
    )
    options = NamedMultipleChoiceField(
        label="Freiwillige Versicherungen", queryset=FeeItem.objects.none(), required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="Standardmäßig keine Zusatzversicherung. Je Optionsgruppe höchstens eine Variante; "
                  "nur für den gewählten Mitgliedschaftstyp freigegebene Angebote.",
    )

    def __init__(self, schedule, *args, **kwargs):
        super().__init__(*args, **kwargs)
        rates = schedule.rates.filter(enabled=True)
        choices = [("membership_type", MembershipType)]
        if schedule.matrix_mode:
            self.fields.pop("association_group")
            rates = rates.filter(scope="type", membership_type__isnull=False)
        else:
            choices.append(("association_group", AssociationFeeGroup))
        for field, model in choices:
            self.fields[field].queryset = model.objects.filter(
                pk__in=rates.values(field + "_id"),
            ).order_by("name", "pk")
        self.fields["options"].queryset = FeeItem.objects.filter(
            pk__in=rates.filter(required=False).values("item_id"),
        ).order_by("name", "pk")
