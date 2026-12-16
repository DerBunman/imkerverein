import io
from datetime import timedelta
from zipfile import ZipFile

import pytest
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant, RoleAssignment
from accounts.permissions import PermissionCode
from members.models import (
    ClubOffice,
    Member,
    MemberExportRun,
    Membership,
    MembershipStatusPeriod,
    MembershipType,
    OfficeAssignment,
)

from .helpers import account

pytestmark = pytest.mark.django_db


def create_member(actor, number, day):
    member = Member.objects.create(member_number=number, given_names="Demo", family_name="Biene")
    Membership.objects.create(
        member=member, membership_type=MembershipType.objects.get(key="ORDINARY"),
        valid_from=day, recorded_by=actor,
    )
    MembershipStatusPeriod.objects.create(member=member, status="active", valid_from=day, recorded_by=actor)
    return member


def test_office_history_and_membership_end_do_not_grant_permissions(local_cms):
    actor, client = account("office-manager", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    today = timezone.localdate()
    start = today - timedelta(days=30)
    first = create_member(actor, "IV-office-1", start)
    second = create_member(actor, "IV-office-2", start)
    office = ClubOffice.objects.get(key="CHAIR")
    path = reverse("member_admin:offices")
    assert client.post(path, {"action": "assign", "office": office.pk, "member_number": first.member_number,
                              "day": start, "reference": "Wahlprotokoll 1"}).status_code == 302
    assignment = OfficeAssignment.objects.get()
    assert first.user_id is None
    assert not RoleAssignment.objects.exists()
    assert client.post(path, {"action": "assign", "office": office.pk, "member_number": second.member_number,
                              "day": today, "reference": "Wahlprotokoll 2"}).status_code == 400
    boundary = today - timedelta(days=5)
    first.status_periods.update(valid_until=boundary)
    first.memberships.update(valid_until=boundary)
    MembershipStatusPeriod.objects.create(
        member=first, status="ended", valid_from=boundary, valid_until=today, recorded_by=actor,
    )
    MembershipStatusPeriod.objects.create(member=first, status="active", valid_from=today, recorded_by=actor)
    Membership.objects.create(
        member=first, membership_type=MembershipType.objects.get(key="ORDINARY"),
        valid_from=today, recorded_by=actor,
    )
    assert client.get(path).context["page_obj"].paginator.count == 0
    historical = client.get(path, {"as_of": start.isoformat()})
    assert list(historical.context["page_obj"])[0].effective_until == boundary
    change = reverse("member_admin:office_change", args=[assignment.pk])
    assert client.post(change, {"action": "end", "day": boundary, "reference": "Mitgliedschaftsende"}).status_code == 302
    assert client.post(path, {"action": "assign", "office": office.pk, "member_number": second.member_number,
                              "day": today, "reference": "Neuwahl"}).status_code == 302
    assert [row.member_id for row in client.get(path).context["page_obj"]] == [second.pk]
    assert first.changes.filter(action="office_ended").exists()
    assert client.post(change, {"action": "void", "reference": "Fehlerhafte Erfassung"}).status_code == 302
    assignment.refresh_from_db()
    assert assignment.voided_at
    assert client.get(path, {"as_of": start.isoformat()}).context["page_obj"].paginator.count == 0
    assert client.get(path, {"history": "on"}).context["page_obj"].paginator.count == 2


def test_office_scope_and_multi_holder_functions(local_cms):
    actor, client = account("office-function", PermissionCode.MEMBERS_MANAGE, PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    day = timezone.localdate()
    first = create_member(actor, "IV-office-first", day)
    second = create_member(actor, "IV-office-second", day)
    path = reverse("member_admin:offices")
    assert client.post(path, {"action": "function", "name": "Gerätewart",
                              "multiple_holders": "on"}).status_code == 302
    office = ClubOffice.objects.get(name="Gerätewart")
    for member in (first, second):
        assert client.post(path, {"action": "assign", "office": office.pk, "member_number": member.member_number,
                                  "day": day, "reference": "Bestellung"}).status_code == 302
    assert client.get(path).context["page_obj"].paginator.count == 2
    _, reader = account("office-scoped", PermissionCode.MEMBERS_READ, scope=("members", str(first.pk)))
    assert [row.member_id for row in reader.get(path).context["page_obj"]] == [first.pk]
    assert reader.get(path, {"member": second.pk}).status_code == 404
    assert reader.post(path, {"action": "function", "name": "Nicht erlaubt"}).status_code == 403
    target = OfficeAssignment.objects.get(member=first)
    assert reader.get(reverse("member_admin:office_change", args=[target.pk])).status_code == 403
    _, manager = account("office-no-lifecycle", PermissionCode.MEMBERS_MANAGE)
    assert manager.post(path, {"action": "function", "name": "Nicht erlaubt"}).status_code == 403
    assert not RoleAssignment.objects.exists()


def test_office_exports_are_scoped_and_separate_from_member_import(local_cms):
    actor, manager = account("office-export-manager", PermissionCode.MEMBERS_MANAGE,
                             PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    day = timezone.localdate()
    first = create_member(actor, "IV-office-visible", day)
    second = create_member(actor, "IV-office-hidden", day)
    path = reverse("member_admin:offices")
    for member, key in ((first, "CHAIR"), (second, "TREASURER")):
        office = ClubOffice.objects.get(key=key)
        response = manager.post(path, {"action": "assign", "office": office.pk,
                                       "member_number": member.member_number,
                                       "day": day, "reference": "Wahlprotokoll"})
        assert response.status_code == 302
    _, reader = account("office-export-denied", PermissionCode.MEMBERS_READ)
    export_path = reverse("member_admin:office_export")
    data = {"as_of": day.isoformat(), "kind": "board", "file_format": "xlsx"}
    assert reader.post(export_path, data).status_code == 403
    scoped_actor, scoped = account("office-export-scoped", PermissionCode.MEMBERS_READ,
                                   scope=("members", str(first.pk)))
    DirectPermissionGrant.objects.create(user=scoped_actor, permission=PermissionCode.MEMBERS_EXPORT)
    response = scoped.post(export_path, data)
    assert response.status_code == 200
    assert response["Content-Disposition"] == 'attachment; filename="amtsliste.xlsx"'
    assert "no-store" in response["Cache-Control"]
    with ZipFile(io.BytesIO(response.content)) as archive:
        sheet = archive.read("xl/worksheets/sheet1.xml").decode()
        assert "IV-office-visible" in sheet
        assert "IV-office-hidden" not in sheet
        assert "imkerverein_csv_v1" not in sheet
    pdf = scoped.post(export_path, {**data, "file_format": "pdf"})
    assert pdf.status_code == 200
    assert pdf["Content-Type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF-")
    assert scoped.post(export_path, {**data, "member": second.pk}).status_code == 404
    assert scoped.post(export_path, {**data, "history": "on"}).status_code == 400
    assert MemberExportRun.objects.filter(actor=scoped_actor, row_count=1).count() == 2


def test_retroactive_membership_correction_excludes_invalid_office_start(local_cms):
    actor, client = account("office-correction", PermissionCode.MEMBERS_MANAGE,
                            PermissionCode.MEMBER_LIFECYCLE_MANAGE)
    today = timezone.localdate()
    yesterday = today - timedelta(days=1)
    member = create_member(actor, "IV-office-correction", yesterday)
    office = ClubOffice.objects.get(key="SECRETARY")
    path = reverse("member_admin:offices")
    assert client.post(path, {"action": "assign", "office": office.pk,
                              "member_number": member.member_number,
                              "day": yesterday, "reference": "Wahlprotokoll"}).status_code == 302
    assert client.get(path).context["page_obj"].paginator.count == 1
    member.status_periods.update(valid_from=today)
    assert client.get(path).context["page_obj"].paginator.count == 0
    history = client.get(path, {"history": "on"})
    assert history.context["page_obj"].paginator.count == 1
    assert not list(history.context["page_obj"])[0].start_status_valid
    assert "Klärfall".encode() in history.content
