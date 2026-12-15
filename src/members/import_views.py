from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_http_methods, require_safe

from . import import_csv, import_service
from .import_forms import MemberImportForm
from .models import MemberImportRun


@never_cache
@require_safe
def template(request):
    if not import_service.can_import(request):
        raise PermissionDenied
    response = HttpResponse(import_csv.template_csv(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = 'attachment; filename="mitglieder-vorlage.csv"'
    response["X-Content-Type-Options"] = "nosniff"
    return response


def selected_rows(request):
    values = request.POST.getlist("update_rows")
    if len(values) > import_csv.MAX_ROWS or any(
        not value.isascii() or not value.isdigit() or len(value) > 3 for value in values
    ):
        raise ValidationError("Ungültige Zeilenauswahl.")
    result = {int(value) for value in values}
    if len(result) != len(values):
        raise ValidationError("Ungültige Zeilenauswahl.")
    return result


@never_cache
@sensitive_post_parameters()
@csrf_protect
@require_http_methods(["GET", "POST"])
def index(request):
    actor = import_service.authorized_actor(request)
    action = request.POST.get("action") if request.method == "POST" else None
    form = MemberImportForm(request.POST or None, request.FILES or None, confirmation=action == "apply")
    preview = None
    result = None
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            data = form.cleaned_data
            try:
                options = (data["delimiter"], data["source"], form.overrides(),
                           data["default_type"], data["default_status"], data["default_day"])
                if action == "preview":
                    upload = data["csv_file"]
                    preview = import_service.build_preview(upload, *options)
                    initial = {key: value for key, value in data.items() if key != "csv_file"}
                    if not preview.blocked:
                        initial.update(token=import_service.issue_token(request, preview),
                                       preview_payload=import_csv.preview_payload(upload))
                    form = MemberImportForm(initial=initial, confirmation=True)
                    status = 200
                elif action == "apply":
                    if data["csv_file"] is not None:
                        raise ValidationError("Bitte eine neue Datei zuerst in der Vorschau prüfen.")
                    upload = import_csv.restore_upload(data["preview_payload"])
                    result = import_service.apply_import(
                        request, upload, *options, data["token"], selected_rows(request),
                    )
                    form = MemberImportForm()
                    status = 200
                else:
                    raise ValidationError("Ungültige Aktion.")
            except ValidationError as error:
                preview = None
                form.add_error(None, error)
            except IntegrityError:
                # The whole transaction rolls back; never expose database errors or row data.
                form.add_error(None, "Import wegen einer Datenbankkollision vollständig zurückgerollt. Bitte neu prüfen.")
    page = "members/import_preview.html" if preview is not None else "members/import.html"
    return render(request, page, {
        "form": form, "preview": preview, "result": result,
        "runs": MemberImportRun.objects.filter(actor=actor).order_by("-pk")[:10],
    }, status=status)
