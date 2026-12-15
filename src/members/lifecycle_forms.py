from django import forms

from .models import MemberLifecycleEvent, MembershipType


class LifecycleForm(forms.Form):
    expected = forms.CharField(widget=forms.HiddenInput, max_length=64)
    kind = forms.ChoiceField(label="Vorgang", choices=MemberLifecycleEvent.Kind.choices)
    effective_date = forms.DateField(label="Wirksamkeitsdatum / Eingang Berufung (nicht für Austritt)",
                                     required=False,
                                     widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    notice_date = forms.DateField(label="Eingang der Kündigung (nur bei Austritt)", required=False,
                                  widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    membership_type = forms.ModelChoiceField(label="Neuer Typ (nur Typwechsel/Wiederaufnahme)",
                                             queryset=MembershipType.objects.none(), required=False)
    reference = forms.CharField(label="Nachweis / Beschlussreferenz", max_length=200)
    confirm = forms.BooleanField(label="Ich bestätige die dokumentierte Änderung.")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["membership_type"].queryset = MembershipType.objects.filter(
            is_active=True, statutory_class__in=("ordinary", "passive"),
        ).order_by("name")
        self.fields["membership_type"].label_from_instance = lambda kind: kind.name
