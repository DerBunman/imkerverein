from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError
from django.http import HttpResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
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
@csrf_protect
@require_http_methods(["GET", "POST"])
def index(request):
    actor = import_service.authorized_actor(request)
    form = MemberImportForm(request.POST or None, request.FILES or None)
    preview = None
    result = None
    status = 200
    if request.method == "POST":
        status = 400
        if form.is_valid():
            data = form.cleaned_data
            try:
                action = request.POST.get("action")
                args = (data["csv_file"], data["delimiter"], data["source"], form.overrides(),
                        data["default_type"], data["default_status"], data["default_day"])
                if action == "preview":
                    preview = import_service.build_preview(*args)
                    token = import_service.issue_token(request, preview)
                    # Preserve mapping and source, but never embed CSV content or a file path in HTML.
                    initial = {key: value for key, value in data.items() if key != "csv_file"}
                    initial.update(token=token, confirm=False)
                    form = MemberImportForm(initial=initial)
                    status = 200
                elif action == "apply":
                    if not data["confirm"]:
                        raise ValidationError("Bitte die Übernahme ausdrücklich bestätigen.")
                    result = import_service.apply_import(
                        request, *args, data["token"], selected_rows(request),
                    )
                    form = MemberImportForm()
                    status = 200
                else:
                    raise ValidationError("Ungültige Aktion.")
            except ValidationError as error:
                form.add_error(None, error)
            except IntegrityError:
                # The whole transaction rolls back; never expose database errors or row data.
                form.add_error(None, "Import wegen einer Datenbankkollision vollständig zurückgerollt. Bitte neu prüfen.")
    return render(request, "members/import.html", {
        "form": form, "preview": preview, "result": result,
        "runs": MemberImportRun.objects.filter(actor=actor).order_by("-pk")[:10],
    }, status=status)
