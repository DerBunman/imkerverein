from django import forms
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods

from . import member_export, member_list
from .models import MemberExportRun


class MemberExportForm(forms.Form):
    q = forms.CharField(max_length=150, required=False, widget=forms.HiddenInput)
    file_format = forms.ChoiceField(
        label="Dateiformat", choices=(
            ("csv", "CSV – für den Wiederimport"),
            ("xlsx", "Excel (XLSX)"),
            ("pdf", "PDF – druckfertige Mitgliederliste"),
        ),
        initial="csv",
    )
    kind = forms.ChoiceField(label="Mitgliedschaftstyp", required=False)
    status = forms.ChoiceField(label="Status", required=False, choices=member_list.STATUS_CHOICES)
    selection = forms.ChoiceField(
        label="Umfang", choices=(("filtered", "Aktuelle Suchtreffer"), ("all", "Alle berechtigten Mitglieder")),
        widget=forms.RadioSelect, initial="filtered",
    )
    as_of = forms.DateField(
        label="Stichtag der Mitgliedschaft", input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        initial=timezone.localdate,
    )
    preset = forms.ChoiceField(
        label="Exportvorlage", choices=member_export.PRESET_CHOICES, required=False,
        help_text="Eine Vorlage verwendet feste Spalten. Für individuelle Spalten freie Auswahl wählen.",
    )
    columns = forms.MultipleChoiceField(
        label="Freie Spaltenauswahl", choices=member_export.COLUMN_CHOICES, widget=forms.CheckboxSelectMultiple,
        initial=member_export.DEFAULT_COLUMNS, required=False,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["kind"].choices = member_list.type_choices()

    def clean(self):
        data = super().clean()
        preset = data.get("preset")
        if "columns" in data:
            if preset in member_export.COLUMN_PRESETS:
                data["columns"] = member_export.COLUMN_PRESETS[preset]
            elif not data["columns"]:
                self.add_error("columns", "Bitte mindestens eine Spalte auswählen.")
        return data

    def clean_as_of(self):
        day = self.cleaned_data["as_of"]
        if day > timezone.localdate():
            raise ValidationError("Der Stichtag darf nicht in der Zukunft liegen.")
        return day


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def index(request):
    form = MemberExportForm(
        request.POST if request.method == "POST" else None,
        initial=member_list.filter_params(request.GET),
    )
    if request.method == "POST" and form.is_valid():
        try:
            content = member_export.export_members(request, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            file_format = form.cleaned_data["file_format"]
            mime = {
                "csv": "text/csv; charset=utf-8",
                "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "pdf": "application/pdf",
            }[file_format]
            response = HttpResponse(content, content_type=mime)
            response["Content-Disposition"] = f'attachment; filename="mitglieder.{file_format}"'
            response["X-Content-Type-Options"] = "nosniff"
            return response
    actor = member_export.authorized_actor(request)
    member_export.authorized_members(request)
    return render(request, "members/member_export.html", {
        "form": form,
        "query": form["q"].value() or "",
        "filter_query": member_list.query_string(member_list.filter_params(
            request.POST if request.method == "POST" else request.GET,
        )),
        "runs": MemberExportRun.objects.filter(actor=actor).order_by("-pk")[:10],
    }, status=400 if request.method == "POST" else 200)
