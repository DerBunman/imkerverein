from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_POST

from . import office_admin, office_export
from .models import ClubOffice, OfficeAssignment


def date_field(label):
    return forms.DateField(
        label=label, initial=timezone.localdate,
        widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        input_formats=["%Y-%m-%d"],
    )


class ListFilter(forms.Form):
    as_of = date_field("Stichtag")
    kind = forms.ChoiceField(
        label="Kategorie", required=False,
        choices=(("", "Alle Ämter und Funktionen"), *ClubOffice._meta.get_field("kind").choices),
    )
    history = forms.BooleanField(label="Gesamte Historie einschließlich Korrekturen", required=False)
    member = forms.UUIDField(required=False, widget=forms.HiddenInput)

    def clean_as_of(self):
        day = self.cleaned_data["as_of"]
        if day > timezone.localdate():
            raise ValidationError("Der Stichtag darf nicht in der Zukunft liegen.")
        return day


class FunctionForm(forms.Form):
    name = forms.CharField(label="Bezeichnung", max_length=120)
    multiple_holders = forms.BooleanField(label="Mehrere gleichzeitige Inhaber erlauben", required=False)


class AssignmentForm(forms.Form):
    member_number = forms.CharField(
        label="Mitgliedsnummer", max_length=40,
        widget=forms.TextInput(attrs={"list": "office-member-options", "autocomplete": "off"}),
    )
    office = forms.ModelChoiceField(label="Amt oder Funktion", queryset=ClubOffice.objects.order_by("kind", "name"))
    day = date_field("Amtsbeginn")
    reference = forms.CharField(label="Beschlussreferenz", max_length=200)


class EndForm(forms.Form):
    day = date_field("Erster Tag ohne Amt")
    reference = forms.CharField(label="Beschlussreferenz oder Grund", max_length=200)


class VoidForm(forms.Form):
    reference = forms.CharField(
        label="Korrekturgrund", max_length=200, widget=forms.TextInput(attrs={"id": "id_void_reference"}),
    )


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def index(request):
    projection = office_admin.scopes(request)
    members = office_admin.visible_members(projection)
    editable = office_admin.can_manage(projection)
    filter_form = ListFilter({"as_of": timezone.localdate().isoformat(), **request.GET.dict()})
    valid = filter_form.is_valid()
    filters = filter_form.cleaned_data if valid else {}
    day = filters.get("as_of", timezone.localdate())
    history = filters.get("history", False)
    member = get_object_or_404(members, pk=filters["member"]) if filters.get("member") else None
    if member:
        members = members.filter(pk=member.pk)
    action = request.POST.get("action") if request.method == "POST" else ""
    if request.method == "POST" and not editable:
        raise PermissionDenied
    function_form = FunctionForm(request.POST if action == "function" else None)
    assignment_form = AssignmentForm(
        request.POST if action == "assign" else None,
        initial={"member_number": member.member_number} if member else {},
    )
    if request.method == "POST":
        if action == "function" and function_form.is_valid():
            try:
                office_admin.create_function(request, **function_form.cleaned_data)
            except ValidationError as error:
                function_form.add_error(None, error)
            else:
                messages.success(request, "Vereinsfunktion angelegt.")
                return redirect("member_admin:offices")
        elif action == "assign" and assignment_form.is_valid():
            data = assignment_form.cleaned_data
            try:
                office_admin.assign(request, member_number=data["member_number"], office_id=data["office"].pk,
                                    day=data["day"], reference=data["reference"])
            except ValidationError as error:
                assignment_form.add_error(None, error)
            else:
                messages.success(request, "Amtszuordnung erfasst. Keine Kontorechte geändert.")
                return redirect("member_admin:offices")
    kind = filters.get("kind", "")
    rows = (
        office_admin.assignments(members, day=day, history=history, kind=kind)
        if valid else OfficeAssignment.objects.none()
    )
    page = Paginator(rows, 25).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    member_options = (
        list(office_admin.visible_members(projection).order_by("family_name", "given_names", "pk")[:500])
        if editable else []
    )
    return render(request, "members/offices.html", {
        "filter_form": filter_form, "page_obj": page, "filter_query": query.urlencode(),
        "editable": editable, "function_form": function_form, "assignment_form": assignment_form,
        "member_options": member_options,
        "member": member, "history": history, "as_of": day, "kind": kind, "filter_valid": valid,
    }, status=400 if request.method == "POST" or not valid else 200)


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_http_methods(["GET", "HEAD", "POST"])
def change(request, key):
    projection = office_admin.scopes(request)
    if not office_admin.can_manage(projection):
        raise PermissionDenied
    assignment = get_object_or_404(
        OfficeAssignment.objects.select_related("member", "office"), pk=key,
    )
    action = request.POST.get("action") if request.method == "POST" else ""
    end_form = EndForm(request.POST if action == "end" else None)
    void_form = VoidForm(request.POST if action == "void" else None)
    if request.method == "POST":
        if action == "end" and end_form.is_valid():
            try:
                office_admin.end(request, key, **end_form.cleaned_data)
            except ValidationError as error:
                end_form.add_error(None, error)
            else:
                messages.success(request, "Amtsende erfasst.")
                return redirect("member_admin:offices")
        elif action == "void" and void_form.is_valid():
            try:
                office_admin.void(request, key, **void_form.cleaned_data)
            except ValidationError as error:
                void_form.add_error(None, error)
            else:
                messages.success(request, "Fehleintrag korrigiert; Historie bleibt erhalten.")
                return redirect("member_admin:offices")
    return render(request, "members/office_change.html", {
        "assignment": assignment, "end_form": end_form, "void_form": void_form,
    }, status=400 if request.method == "POST" else 200)


@never_cache
@csrf_protect
@sensitive_post_parameters()
@require_POST
def export(request):
    authorization = office_export.authorize(request)
    form = ListFilter(request.POST)
    file_format = request.POST.get("file_format")
    if not form.is_valid() or form.cleaned_data["history"] or file_format not in {"pdf", "xlsx"}:
        return HttpResponse("Ungültige Exportauswahl.", status=400, content_type="text/plain; charset=utf-8")
    try:
        content = office_export.document(request, form.cleaned_data, file_format, authorization=authorization)
    except ValidationError as error:
        return HttpResponse(error.messages[0], status=400, content_type="text/plain; charset=utf-8")
    response = HttpResponse(content, content_type={
        "pdf": "application/pdf",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    }[file_format])
    response["Content-Disposition"] = f'attachment; filename="amtsliste.{file_format}"'
    response["X-Content-Type-Options"] = "nosniff"
    return response
