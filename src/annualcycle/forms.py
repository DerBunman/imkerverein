"""Native GET/POST forms for annual plan configuration."""
import uuid

from django import forms

from accounts.models import Role
from accounts.permissions import CATALOG, PermissionCode

from .models import PROCESS_CHOICES

MIN_YEAR = 1900
MAX_YEAR = 9998


def date_field(label, *, required=False):
    return forms.DateField(
        label=label, required=required,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        input_formats=["%Y-%m-%d"],
    )


class CreateVersionForm(forms.Form):
    year = forms.IntegerField(label="Jahr", min_value=MIN_YEAR, max_value=MAX_YEAR)
    reason = forms.CharField(label="Grund / Hinweis zur Vorlage", max_length=300, required=False)
    submission_id = forms.UUIDField(widget=forms.HiddenInput, initial=uuid.uuid4)

    def clean_year(self):
        year = self.cleaned_data["year"]
        if year > MAX_YEAR:
            raise forms.ValidationError("Bitte ein gültiges Jahr angeben.")
        return year


class ActivationForm(forms.Form):
    reason = forms.CharField(label="Grund der Aktivierung", max_length=300, required=True)


class PlanEditForm(forms.Form):
    reason = forms.CharField(label="Änderungsgrund / Hinweis", max_length=300, required=False)

    def __init__(self, *args, version=None, **kwargs):
        super().__init__(*args, **kwargs)
        steps = {step.process: step for step in version.steps.all()} if version else {}
        role_ids = list(
            Role.objects.filter(archived_at__isnull=True, is_active=True)
            .order_by("name", "pk").values_list("pk", flat=True)[:200]
        )
        roles = Role.objects.filter(pk__in=role_ids).order_by("name", "pk")
        role_choices = [("", "Keine Rolle")] + [(str(role.pk), role.name) for role in roles]
        code_choices = [("", "Kein Recht")] + [
            (code, label) for code, label in PermissionCode.choices
            if (rule := CATALOG.get(code)) is not None and rule.privileged
        ]
        for process, label in PROCESS_CHOICES:
            step = steps.get(process)
            self.fields[f"{process}_title"] = forms.CharField(
                label=f"{label} · Bezeichnung", max_length=160, required=True,
                initial=step.title if step else label,
            )
            self.fields[f"{process}_opens_on"] = date_field(f"{label} · Beginn", required=False)
            self.fields[f"{process}_due_on"] = date_field(f"{label} · Frist", required=True)
            self.fields[f"{process}_reminder_on"] = date_field(
                f"{label} · Erinnerung am", required=False,
            )
            self.fields[f"{process}_responsible_role"] = forms.ChoiceField(
                label=f"{label} · Verantwortliche Rolle",
                choices=role_choices, required=False,
                initial=str(step.responsible_role_id) if step and step.responsible_role_id else "",
            )
            self.fields[f"{process}_responsible_code"] = forms.ChoiceField(
                label=f"{label} · Verantwortliches Recht",
                choices=code_choices, required=False,
                initial=step.responsible_code if step else "",
            )
            self.fields[f"{process}_notes"] = forms.CharField(
                label=f"{label} · Hinweise", max_length=1000, required=False,
                initial=step.notes if step else "", widget=forms.Textarea(attrs={"rows": 2}),
            )
            if step:
                self.fields[f"{process}_opens_on"].initial = step.opens_on
                self.fields[f"{process}_due_on"].initial = step.due_on
                self.fields[f"{process}_reminder_on"].initial = step.reminder_on
        self.role_ids = set(role_ids)

    def clean(self):
        data = super().clean()
        for process, _label in PROCESS_CHOICES:
            title = (data.get(f"{process}_title") or "").strip()
            due = data.get(f"{process}_due_on")
            if not title:
                self.add_error(f"{process}_title", "Bitte eine Bezeichnung angeben.")
            if due is None:
                self.add_error(f"{process}_due_on", "Bitte eine Frist angeben.")
            opens = data.get(f"{process}_opens_on")
            reminder = data.get(f"{process}_reminder_on")
            if due and opens and opens > due:
                self.add_error(f"{process}_opens_on", "Der Beginn darf nicht nach der Frist liegen.")
            if due and reminder and reminder > due:
                self.add_error(f"{process}_reminder_on", "Die Erinnerung darf nicht nach der Frist liegen.")
            role = data.get(f"{process}_responsible_role") or ""
            code = data.get(f"{process}_responsible_code") or ""
            if role and int(role) not in self.role_ids:
                self.add_error(f"{process}_responsible_role", "Bitte eine aktive, nicht archivierte Rolle wählen.")
            if code and code not in CATALOG:
                self.add_error(f"{process}_responsible_code", "Unbekanntes Recht.")
            if not role and not code:
                self.add_error(f"{process}_responsible_role",
                               "Bitte eine verantwortliche Rolle oder ein bestehendes Recht wählen.")
        return data

    def step_payloads(self):
        payloads = []
        for process, label in PROCESS_CHOICES:
            payloads.append({
                "process": process,
                "label": label,
                "title": self.cleaned_data[f"{process}_title"].strip(),
                "opens_on": self.cleaned_data[f"{process}_opens_on"],
                "due_on": self.cleaned_data[f"{process}_due_on"],
                "reminder_on": self.cleaned_data[f"{process}_reminder_on"],
                "responsible_role_id": (int(self.cleaned_data[f"{process}_responsible_role"])
                                        if self.cleaned_data[f"{process}_responsible_role"] else None),
                "responsible_code": self.cleaned_data[f"{process}_responsible_code"] or "",
                "notes": self.cleaned_data[f"{process}_notes"].strip(),
            })
        return payloads


def step_rows_for_template(form):
    rows = []
    for process, label in PROCESS_CHOICES:
        rows.append({
            "process": process,
            "label": label,
            "title": form[f"{process}_title"],
            "opens_on": form[f"{process}_opens_on"],
            "due_on": form[f"{process}_due_on"],
            "reminder_on": form[f"{process}_reminder_on"],
            "responsible_role": form[f"{process}_responsible_role"],
            "responsible_code": form[f"{process}_responsible_code"],
            "notes": form[f"{process}_notes"],
        })
    return rows
