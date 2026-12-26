from typing import ClassVar

from django import forms
from django.utils import timezone

from . import entry_rules, import_csv
from .application_forms import ApplicationForm
from .models import PERSON_KINDS, Member, MembershipType


class ContactForm(forms.ModelForm):
    expected = forms.CharField(max_length=64, widget=forms.HiddenInput)
    birth_date = forms.DateField(label="Geburtsdatum (optional)", required=False,
                                 widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["birth_date"].widget.attrs["max"] = timezone.localdate().isoformat()
        if self.instance.user_id:
            self.fields["contact_email"].widget.attrs["readonly"] = True
            self.fields["contact_email"].help_text = "Gebundenes Onlinekonto: Änderung nur durch das Mitglied unter Passwort und Sicherheit."
        if self.instance.person_kind == "legal":
            self.fields.pop("birth_date")
            self.fields["given_names"].disabled = True
            self.fields["family_name"].disabled = True

    def clean_birth_date(self):
        value = self.cleaned_data["birth_date"]
        if value and value > timezone.localdate():
            raise forms.ValidationError("Das Geburtsdatum darf nicht in der Zukunft liegen.")
        return value

    class Meta:
        model = Member
        fields = (*import_csv.CONTACT_FIELDS, "birth_date")
        labels: ClassVar[dict[str, str]] = {key: import_csv.LABELS[key] for key in import_csv.CONTACT_FIELDS}


class DecisionForm(forms.Form):
    outcome = forms.ChoiceField(label="Entscheidung", choices=[
        ("approved", "Aufnehmen"), ("rejected", "Ablehnen"),
    ], widget=forms.RadioSelect)
    membership_type = forms.ModelChoiceField(label="Mitgliedschaftstyp", required=False,
                                             queryset=MembershipType.objects.none())
    entry_date = forms.DateField(label="Eintrittsdatum", required=False, initial=timezone.localdate,
                                 widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    decision_date = forms.DateField(label="Beschlussdatum", initial=timezone.localdate,
                                    widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    resolution_reference = forms.CharField(label="Beschlussnachweis (z. B. Protokollreferenz)", max_length=200)
    person_kind = forms.ChoiceField(label="Geprüfte Personenart (bei Aufnahme)",
                                    choices=[("", "Bitte auswählen"), *PERSON_KINDS[1:]], required=False)
    organization_name = forms.CharField(label="Name der juristischen Person", max_length=200, required=False)
    representation_reference = forms.CharField(label="Nachweis gesetzliche Zustimmung / Vertretung",
                                               max_length=200, required=False)
    late_entry_exception = forms.BooleanField(
        label=entry_rules.LATE_ENTRY_LABEL, required=False, help_text=entry_rules.LATE_ENTRY_HELP,
    )
    late_entry_reason = forms.CharField(
        label=entry_rules.LATE_ENTRY_REASON_LABEL, max_length=entry_rules.MAX_LATE_ENTRY_REASON,
        required=False, help_text=entry_rules.LATE_ENTRY_REASON_HELP,
    )
    confirm = forms.BooleanField(label="Ich bestätige die Entscheidung des Vorstands.")

    def __init__(self, *args, application=None, **kwargs):
        super().__init__(*args, **kwargs)
        if application is not None and application.person_kind != "unknown":
            self.fields["person_kind"].initial = application.person_kind
            self.fields["person_kind"].disabled = True
            self.fields["organization_name"].initial = application.organization_name
            self.fields["organization_name"].disabled = True
        self.fields["membership_type"].queryset = MembershipType.objects.filter(is_active=True, statutory_class__in=("ordinary", "passive")).order_by("name")
        self.fields["membership_type"].label_from_instance = lambda kind: kind.name
        for name in ("entry_date", "decision_date"):
            self.fields[name].widget.attrs["max"] = timezone.localdate().isoformat()
        # Ignore fields that do not belong to the selected decision even without JavaScript.
        # For known applications the stored person kind is authoritative.
        if self.is_bound:
            self.data = self.data.copy()
            outcome = self.data.get(self.add_prefix("outcome"))
            kind = (application.person_kind if application is not None and application.person_kind != "unknown"
                    else self.data.get(self.add_prefix("person_kind")))
            irrelevant = set()
            if outcome == "rejected":
                irrelevant.update(("membership_type", "entry_date", "late_entry_exception", "late_entry_reason",
                                   "person_kind", "organization_name", "representation_reference"))
            elif outcome == "approved":
                if kind in {"adult", "minor"}:
                    irrelevant.add("organization_name")
                if kind == "adult":
                    irrelevant.add("representation_reference")
            for name in irrelevant:
                self.data.pop(self.add_prefix(name), None)

    def clean(self):
        data = super().clean()
        if data.get("decision_date") and data["decision_date"] > timezone.localdate():
            self.add_error("decision_date", "Beschlussdatum darf nicht in der Zukunft liegen.")
        if data.get("outcome") == "approved":
            kind = data.get("person_kind")
            if kind not in {"adult", "minor", "legal"}:
                self.add_error("person_kind", "Personenart prüfen.")
            if kind == "legal" and not data.get("organization_name"):
                self.add_error("organization_name", "Name der juristischen Person angeben.")
            if kind in {"minor", "legal"} and not data.get("representation_reference"):
                self.add_error("representation_reference", "Zustimmungs- bzw. Vertretungsnachweis erforderlich.")
            if not data.get("membership_type"):
                self.add_error("membership_type", "Bitte auswählen.")
            day = data.get("entry_date")
            if not day or day > timezone.localdate():
                self.add_error("entry_date", "Gültiges Eintrittsdatum bis heute wählen.")
            elif entry_rules.late_entry(day):
                if not data.get("late_entry_exception"):
                    self.add_error("late_entry_exception", entry_rules.LATE_ENTRY_ERROR)
                if not (data.get("late_entry_reason") or "").strip():
                    self.add_error("late_entry_reason", entry_rules.LATE_ENTRY_REASON_ERROR)
        return data


class ManualAdmissionForm(ApplicationForm):
    email = forms.EmailField(label="E-Mail-Adresse (optional)", max_length=254, required=False)
    beekeeping = forms.ChoiceField(label="Angabe zur Bienenhaltung (falls bekannt)", required=False,
                                   choices=ApplicationForm.base_fields["beekeeping"].choices)
    membership_type = forms.ModelChoiceField(label="Mitgliedschaftstyp", queryset=MembershipType.objects.none())
    entry_date = forms.DateField(label="Eintrittsdatum", initial=timezone.localdate,
                                 widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    decision_date = forms.DateField(label="Beschlussdatum", initial=timezone.localdate,
                                    widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    resolution_reference = forms.CharField(label="Beschlussnachweis", max_length=200)
    paper_reference = forms.CharField(label="Nachweis des schriftlichen Aufnahmeantrags", max_length=200)
    representation_reference = forms.CharField(label="Nachweis gesetzliche Zustimmung / Vertretung",
                                               max_length=200, required=False)
    late_entry_exception = forms.BooleanField(
        label=entry_rules.LATE_ENTRY_LABEL, required=False, help_text=entry_rules.LATE_ENTRY_HELP,
    )
    late_entry_reason = forms.CharField(
        label=entry_rules.LATE_ENTRY_REASON_LABEL, max_length=entry_rules.MAX_LATE_ENTRY_REASON,
        required=False, help_text=entry_rules.LATE_ENTRY_REASON_HELP,
    )
    confirm = forms.BooleanField(label="Ich bestätige den vorliegenden Antrag und die Aufnahmeentscheidung des Vorstands.")
    # No simulated email verification or digital acknowledgments for paper applicants.
    website = None
    privacy = None
    statute_acknowledged = None
    applicant_message = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["membership_type"].queryset = MembershipType.objects.filter(
            is_active=True, statutory_class__in=("ordinary", "passive"),
        ).order_by("name")
        self.fields["membership_type"].label_from_instance = lambda kind: kind.name
        for name in ("entry_date", "decision_date"):
            self.fields[name].widget.attrs["max"] = timezone.localdate().isoformat()
        if self.is_bound and self.data.get(self.add_prefix("person_kind")) == "adult":
            self.data.pop(self.add_prefix("representation_reference"), None)

    def clean(self):
        data = super().clean()
        for name in ("entry_date", "decision_date"):
            if data.get(name) and data[name] > timezone.localdate():
                self.add_error(name, "Datum darf nicht in der Zukunft liegen.")
        if data.get("person_kind") in {"minor", "legal"} and not data.get("representation_reference"):
            self.add_error("representation_reference", "Zustimmungs- bzw. Vertretungsnachweis erforderlich.")
        if data.get("entry_date") and entry_rules.late_entry(data["entry_date"]):
            if not data.get("late_entry_exception"):
                self.add_error("late_entry_exception", entry_rules.LATE_ENTRY_ERROR)
            if not (data.get("late_entry_reason") or "").strip():
                self.add_error("late_entry_reason", entry_rules.LATE_ENTRY_REASON_ERROR)
        return data


class PersonClassificationForm(forms.Form):
    expected = forms.CharField(max_length=64, widget=forms.HiddenInput)
    person_kind = forms.ChoiceField(label="Geprüfte Personenart",
                                    choices=[("", "Bitte auswählen"), *PERSON_KINDS[1:]])
    organization_name = forms.CharField(label="Organisationsname (nur juristische Personen)", max_length=200,
                                        required=False)
    reference = forms.CharField(label="Nachweis der Prüfung", max_length=200)
    representation_reference = forms.CharField(label="Zustimmungs- / Vertretungsnachweis", max_length=200,
                                               required=False)
    confirm = forms.BooleanField(label="Ich bestätige die geprüfte Zuordnung.")


class FirstEntryForm(forms.Form):
    expected = forms.CharField(max_length=64, widget=forms.HiddenInput)
    first_entry_date = forms.DateField(label="Genaues Eintrittsdatum (falls bekannt)", required=False,
                                       widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    first_entry_year = forms.IntegerField(label="Eintrittsjahr (wenn kein genaues Datum bekannt)", required=False,
                                          min_value=1)
    adjust_periods = forms.BooleanField(label="Auch den ursprünglichen Mitgliedschafts- und Statusbeginn korrigieren",
                                       required=False, help_text="Nur bei gesichertem exaktem Datum. Historische Meldepflichten können sich ändern.")
    historical_type = forms.ModelChoiceField(label="Damals geltender Mitgliedschaftstyp",
                                             queryset=MembershipType.objects.none(), required=False,
                                             help_text="Bei mehreren bisherigen Zeiträumen für die frühere Ergänzung auswählen. Keine automatische Rückdatierung des heutigen Typs.")
    reason = forms.CharField(label="Änderungsgrund / Nachweis", max_length=300)
    confirm = forms.BooleanField(label="Ich bestätige die Korrektur.")

    def __init__(self, *args, can_adjust=False, **kwargs):
        super().__init__(*args, **kwargs)
        today = timezone.localdate()
        self.fields["first_entry_date"].widget.attrs["max"] = today.isoformat()
        self.fields["first_entry_year"].max_value = today.year
        self.fields["first_entry_year"].widget.attrs["max"] = today.year
        if can_adjust:
            self.fields["historical_type"].queryset = MembershipType.objects.filter(
                is_active=True, statutory_class__in=("ordinary", "passive"),
            ).order_by("name")
            self.fields["historical_type"].label_from_instance = lambda kind: kind.name
        else:
            self.fields.pop("adjust_periods")
            self.fields.pop("historical_type")
