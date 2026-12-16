import csv
import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from members import import_csv, import_service, member_export
from members.models import Member, MemberExportRun

from .helpers import account

pytestmark = pytest.mark.django_db


def export_data(**changes):
    return {
        "q": "", "selection": "filtered", "columns": member_export.DEFAULT_COLUMNS,
        "as_of": timezone.localdate().isoformat(), **changes,
    }


def exported_rows(response):
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig")), delimiter=";"))


def create_member(number, name="Test", **fields):
    return Member.objects.create(member_number=number, given_names=name, family_name="Biene", **fields)


def test_export_requires_both_permissions_mfa_and_scope(local_cms):
    first = create_member("IV-1", "Erste")
    create_member("IV-2", "Zweite")
    path = reverse("member_admin:export")
    listing = reverse("member_admin:index")
    assert Client().post(path, export_data()).status_code == 403
    _, reader = account("export-reader", PermissionCode.MEMBERS_READ)
    assert reader.get(path).status_code == 403
    assert path.encode() not in reader.get(listing).content
    _, export_only = account("export-only", PermissionCode.MEMBERS_EXPORT)
    assert export_only.post(path, export_data()).status_code == 403
    _, unverified = account("export-unverified", PermissionCode.MEMBERS_EXPORT,
                            PermissionCode.MEMBERS_READ, verified=False)
    assert unverified.post(path, export_data()).status_code == 403
    actor, client = account("export-scoped", PermissionCode.MEMBERS_READ, scope=("members", str(first.pk)))
    grant = DirectPermissionGrant.objects.create(user=actor, permission=PermissionCode.MEMBERS_EXPORT)
    assert path.encode() in client.get(listing).content
    response = client.post(path, export_data(selection="all"))
    assert response.status_code == 200
    assert [row["member_number"] for row in exported_rows(response)] == ["IV-1"]
    assert "no-store" in response["Cache-Control"]
    assert MemberExportRun.objects.get().actor == actor
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert client.post(path, export_data()).status_code == 403
    assert MemberExportRun.objects.count() == 1


def test_csv_roundtrip_and_formula_protection(local_cms):
    member = create_member(
        "IV-0001", "Änne", postal_code="01234", mobile="+49 1234", phone="+49 (0)123",
        first_entry_year=1998, street="'Wiesenweg", contact_email="shared@example.invalid",
    )
    create_member("IV-0002", "Andere", contact_email=member.contact_email)
    create_member("IV-0003", "Formel", street="=1+1")
    actor, client = account("export-roundtrip", PermissionCode.MEMBERS_EXPORT, PermissionCode.MEMBERS_READ)
    path = reverse("member_admin:export")
    response = client.post(path, export_data(q="IV-0001"))
    assert response.status_code == 200
    row, = exported_rows(response)
    assert row["postal_code"] == "01234"
    assert row["entry"] == "1998"
    assert row["mobile"] == "'+49 1234"
    assert row["street"] == "''Wiesenweg"
    assert "user" not in row and "completed_login_at" not in row
    upload = SimpleUploadedFile("export.csv", response.content)
    preview = import_service.build_preview(upload, "auto", "synthetic", {}, "ORDINARY", "active", timezone.localdate())
    assert len(preview.rows) == 1
    assert preview.rows[0].state == "unchanged"
    assert MemberExportRun.objects.get(actor=actor).filtered
    response = client.post(path, export_data(q="IV-0003", columns=["street"]))
    assert exported_rows(response)[0]["street"] == "'=1+1"
    assert import_csv.spreadsheet_safe_cell("  =1+1") == "'  =1+1"
    assert Member.objects.count() == 3


def test_export_before_pagination_and_bounded_query_growth(local_cms):
    _, client = account("export-query", PermissionCode.MEMBERS_EXPORT, PermissionCode.MEMBERS_READ)
    path = reverse("member_admin:export")
    for number in range(5):
        create_member(f"IV-{number:03}", "Treffer")
    data = export_data(q="Treffer", columns=["member_number", "membership_type", "status"])
    with CaptureQueriesContext(connection) as small:
        response = client.post(path, data)
    assert response.status_code == 200
    assert len(exported_rows(response)) == 5
    Member.objects.bulk_create([
        Member(member_number=f"IV-{number:03}", given_names="Treffer", family_name="Biene")
        for number in range(5, 100)
    ])
    create_member("IV-other", "Andere")
    with CaptureQueriesContext(connection) as large:
        response = client.post(path, data)
    assert response.status_code == 200
    assert len(exported_rows(response)) == 100
    assert len(large) == len(small)
    assert len(large) <= 65
    run = MemberExportRun.objects.latest("pk")
    assert run.row_count == 100
    assert "effective_from" in run.columns
    assert "Treffer" not in str(run.columns)


def test_export_rejects_unlisted_columns_and_excess_rows(local_cms):
    _, client = account("export-limits", PermissionCode.MEMBERS_EXPORT, PermissionCode.MEMBERS_READ)
    path = reverse("member_admin:export")
    assert client.post(path, export_data(columns=["completed_login_at"])).status_code == 400
    Member.objects.bulk_create([
        Member(member_number=f"IV-{number:03}", given_names="Test", family_name="Biene")
        for number in range(501)
    ])
    assert client.post(path, export_data(selection="all")).status_code == 400
    assert not MemberExportRun.objects.exists()
