"""Separate point-in-time office report; never a member-import file."""
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404

from website import cms

from . import export_pdf, export_xlsx, member_export, office_admin
from .models import ClubOffice, MemberExportRun

COLUMNS = ("office_name", "member_number", "member_name", "office_start", "office_end", "office_as_of")
HEADERS = ("Amt / Funktion", "Mitgliedsnummer", "Name", "Beginn", "Ende (exklusiv)", "Stichtag")
MAX_ROWS = 500


def authorize(request):
    return member_export.authorized_actor(request), member_export.authorized_members(request)


def document(request, filters, file_format, *, authorization):
    actor, members = authorization
    member = get_object_or_404(members, pk=filters["member"]) if filters["member"] else None
    if member:
        members = members.filter(pk=member.pk)
    day, kind = filters["as_of"], filters["kind"]
    assignments = list(office_admin.assignments(members, day=day, kind=kind)[:MAX_ROWS + 1])
    if len(assignments) > MAX_ROWS:
        raise ValidationError("Maximal 500 Amtszuordnungen pro Export. Bitte Auswahl eingrenzen.")
    rows = [
        [item.office.name, item.member.member_number, item.member.display_name,
         item.valid_from.strftime("%d.%m.%Y"),
         item.effective_until.strftime("%d.%m.%Y") if item.effective_until else "",
         day.strftime("%d.%m.%Y")]
        for item in assignments
    ]
    if file_format == "pdf":
        title = "Vorstandsliste" if kind == "board" else "Amts- und Funktionsliste"
        label = dict(ClubOffice._meta.get_field("kind").choices).get(kind, "Alle Ämter und Funktionen")
        payload = cms.published_payload("theme", request=request) or cms.DEFAULT_THEME
        content = export_pdf.document(
            COLUMNS, HEADERS, rows, payload["name"], day,
            f"{label} | nur berechtigte Zuordnungen" + (" | ein Mitglied" if member else ""),
            title=title, count_label="Zuordnungen",
        )
    else:
        content = export_xlsx.workbook(HEADERS, rows, sheet_name="Amtsliste")
    MemberExportRun.objects.create(
        actor=actor, file_format=file_format, row_count=len(rows), columns=list(COLUMNS),
        as_of=day, filtered=bool(member or kind),
    )
    return content
