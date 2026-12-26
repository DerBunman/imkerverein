from django import forms
from django.utils import timezone

from . import entry_rules
from .models import MemberLifecycleEvent, MembershipType

# Navigation and labels are presentation only; lifecycle.apply remains authoritative.
ACTIONS = (
    ("type_change", "Mitgliedschaftstyp ändern", "Zwischen ordentlicher und fördernder Mitgliedschaft wechseln."),
    ("resign", "Kündigung erfassen", "Regulären Austritt zum satzungsgemäßen Jahresende vormerken."),
    ("rejoin", "Mitglied wieder aufnehmen", "Eine beendete Mitgliedschaft erneut beginnen."),
    ("honorary", "Ehrenmitgliedschaft", "Rein lokale Ehrenmitgliedschaft (mit oder ohne Bienen); Verleihung durch die Hauptversammlung, im Portal noch nicht freigegeben."),
    ("exclude", "Ausschluss dokumentieren", "Einen beschlossenen Ausschluss erfassen."),
    ("appeal", "Berufung dokumentieren", "Eine Berufung gegen einen Ausschluss erfassen."),
    ("death", "Todesfall erfassen", "Mitgliedschaft und Onlinezugang beenden."),
    ("dissolve", "Auflösung erfassen", "Ende einer juristischen Person erfassen."),
    ("archive", "Mitglied archivieren", "Einen bereits beendeten Datensatz archivieren."),
)
DATE_KINDS = frozenset({"type_change", "rejoin", "exclude", "appeal", "death", "dissolve"})
TYPE_KINDS = frozenset({"type_change", "rejoin"})


class LifecycleForm(forms.Form):
    expected = forms.CharField(widget=forms.HiddenInput, max_length=64)
    kind = forms.ChoiceField(label="Vorgang", choices=MemberLifecycleEvent.Kind.choices, widget=forms.HiddenInput)
    effective_date = forms.DateField(label="Wirksam ab", required=False,
                                     widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    notice_date = forms.DateField(label="Kündigung eingegangen am", required=False,
                                  widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    membership_type = forms.ModelChoiceField(label="Neuer Mitgliedschaftstyp",
                                             queryset=MembershipType.objects.none(), required=False)
    reference = forms.CharField(label="Nachweis / Beschlussreferenz", max_length=200)
    confirm = forms.BooleanField(label="Ich bestätige die dokumentierte Änderung.")
    reactivate_account = forms.BooleanField(label="Auch das zuvor gesperrte Onlinekonto entsperren", required=False,
                                             help_text="Nur nach Identitätsprüfung durch Recovery-Administration; alte Rechte und Sitzungen bleiben widerrufen.")
    late_entry_exception = forms.BooleanField(
        label=entry_rules.REJOIN_LATE_ENTRY_LABEL, required=False, help_text=entry_rules.REJOIN_LATE_ENTRY_HELP,
    )
    late_entry_reason = forms.CharField(
        label=entry_rules.LATE_ENTRY_REASON_LABEL, max_length=entry_rules.MAX_LATE_ENTRY_REASON,
        required=False, help_text=entry_rules.LATE_ENTRY_REASON_HELP,
    )

    def __init__(self, *args, can_reactivate=False, **kwargs):
        super().__init__(*args, **kwargs)
        kind = self.data.get("kind") if self.is_bound else self.initial.get("kind")
        today = timezone.localdate()
        if kind not in {"death_correct", "event_correct"} or not can_reactivate:
            del self.fields["reactivate_account"]
        self._configure_reference(kind)
        self._configure_fields(kind, today)

    def _configure_fields(self, kind, today):
        if kind not in DATE_KINDS:
            del self.fields["effective_date"]
        else:
            field = self.fields["effective_date"]
            field.required = True
            field.widget.attrs["max"] = today.isoformat()
            if kind == "appeal":
                field.label = "Berufung eingegangen am"
            field.help_text = "Ein Datum bis einschließlich heute wählen."
        if kind != "resign":
            del self.fields["notice_date"]
        else:
            field = self.fields["notice_date"]
            field.required = True
            field.widget.attrs["max"] = today.isoformat()
            field.help_text = "Das Austrittsdatum wird automatisch aus der Kündigungsfrist berechnet."
        if kind not in TYPE_KINDS:
            del self.fields["membership_type"]
        else:
            field = self.fields["membership_type"]
            field.required = True
            field.queryset = MembershipType.objects.filter(
                is_active=True, statutory_class__in=("ordinary", "passive"),
            ).order_by("name")
            field.label_from_instance = lambda membership_type: membership_type.name
        if kind != "rejoin":
            del self.fields["late_entry_exception"]
            del self.fields["late_entry_reason"]

    def _configure_reference(self, kind):
        if kind == "event_correct":
            self.fields["reference"].label = "Grund / Nachweis der Korrektur"
            self.fields["confirm"].label = "Ich bestätige, dass der angezeigte Vorgang irrtümlich erfasst wurde."
        if kind == "resign_correct":
            self.fields["reference"].label = "Grund / Nachweis der Korrektur"
            self.fields["confirm"].label = "Ich bestätige, dass die Kündigung irrtümlich erfasst wurde."
        if kind == "death_correct":
            self.fields["reference"].label = "Grund / Nachweis der Korrektur"
            self.fields["confirm"].label = "Ich bestätige, dass der Todesfall irrtümlich erfasst wurde."
        if kind == "resign":
            self.fields["reference"].label = "Nachweis der Kündigung"
            self.fields["reference"].help_text = "Zum Beispiel Eingangsschreiben oder Ablagereferenz."
        elif kind == "appeal":
            self.fields["reference"].label = "Nachweis der Berufung"
        else:
            self.fields["reference"].help_text = "Zum Beispiel Datum und Referenz des dokumentierten Vorgangs."

    def clean(self):
        data = super().clean()
        for name in ("effective_date", "notice_date"):
            if data.get(name) and data[name] > timezone.localdate():
                self.add_error(name, "Das Datum darf nicht in der Zukunft liegen.")
        if data.get("kind") == "rejoin" and data.get("effective_date") and entry_rules.late_entry(data["effective_date"]):
            if not data.get("late_entry_exception"):
                self.add_error("late_entry_exception", entry_rules.REJOIN_LATE_ENTRY_ERROR)
            if not (data.get("late_entry_reason") or "").strip():
                self.add_error("late_entry_reason", entry_rules.LATE_ENTRY_REASON_ERROR)
        return data
