import csv
import io
from datetime import timedelta
from zipfile import ZipFile

import pytest
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from members import import_csv, import_service, member_export
from members.models import (
    Member,
    MemberExportRun,
    Membership,
    MembershipStatusPeriod,
    MembershipType,
)

from .helpers import account

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]


def export_data(**changes):
    return {
        "q": "", "selection": "filtered", "columns": member_export.DEFAULT_COLUMNS, "file_format": "csv",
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
    response = client.post(path, export_data(q="IV-0003"))
    headers, records, _ = import_csv.read_csv(SimpleUploadedFile("export.csv", response.content), "auto")
    mapping = import_csv.resolve_mapping(headers, {})
    with pytest.raises(ValidationError, match="Formelausdruck"):
        import_csv.normalize_row(records[0][1], mapping)


def test_export_before_pagination_and_bounded_query_growth(local_cms):
    actor, client = account("export-query", PermissionCode.MEMBERS_EXPORT, PermissionCode.MEMBERS_READ)
    path = reverse("member_admin:export")
    day = timezone.localdate()
    kind = MembershipType.objects.get(key="ORDINARY")
    create_member("IV-other", "Andere")
    data = export_data(q="Treffer", columns=["member_number", "membership_type", "status"])
    counts = []
    previous = 0
    for size in (5, 25, 100):
        members = Member.objects.bulk_create([
            Member(member_number=f"IV-{number:03}", given_names="Treffer", family_name="Biene")
            for number in range(previous, size)
        ])
        Membership.objects.bulk_create([
            Membership(member=member, membership_type=kind, valid_from=day, recorded_by=actor)
            for member in members
        ])
        MembershipStatusPeriod.objects.bulk_create([
            MembershipStatusPeriod(member=member, status="active", valid_from=day, recorded_by=actor)
            for member in members
        ])
        with CaptureQueriesContext(connection) as captured:
            response = client.post(path, data)
        assert response.status_code == 200
        rows = exported_rows(response)
        assert len(rows) == size
        assert {row["status"] for row in rows} == {"active"}
        assert {row["membership_type"] for row in rows} == {"ORDINARY"}
        counts.append(len(captured))
        previous = size
    assert len(set(counts)) == 1
    assert max(counts) <= 65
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


def test_export_post_requires_csrf(local_cms):
    create_member("IV-1")
    _, client = account("export-csrf", PermissionCode.MEMBERS_EXPORT, PermissionCode.MEMBERS_READ)
    client.handler.enforce_csrf_checks = True
    assert client.post(reverse("member_admin:export"), export_data()).status_code == 403
    assert not MemberExportRun.objects.exists()


@pytest.mark.parametrize("file_format", ["xlsx", "pdf"])
def test_other_export_formats_preserve_scope_and_literal_values(local_cms, file_format, monkeypatch):
    first = create_member(
        "IV-xlsx", "Änne & <Biene>", postal_code="01234", mobile="+49 1234", street="=1+1",
    )
    create_member("IV-hidden", "Nicht sichtbar")
    actor, client = account("format-reader", PermissionCode.MEMBERS_READ, scope=("members", str(first.pk)))
    DirectPermissionGrant.objects.create(user=actor, permission=PermissionCode.MEMBERS_EXPORT)
    path = reverse("member_admin:export")
    captured = []
    if file_format == "pdf":
        original = member_export.export_pdf.document

        def capture(columns, headers, rows, *args):
            captured.extend(rows)
            return original(columns, headers, rows, *args)

        monkeypatch.setattr(member_export.export_pdf, "document", capture)
    response = client.post(path, export_data(file_format=file_format, selection="all"))
    assert response.status_code == 200
    assert "no-store" in response["Cache-Control"]
    if file_format == "xlsx":
        assert response["Content-Disposition"].endswith('mitglieder.xlsx"')
        with ZipFile(io.BytesIO(response.content)) as archive:
            sheet = archive.read("xl/worksheets/sheet1.xml").decode()
            assert archive.testzip() is None
        assert 't="inlineStr"' in sheet
        assert "<f>" not in sheet
        assert "IV-hidden" not in sheet
        assert all(value in sheet for value in ("Änne &amp; &lt;Biene&gt;", "01234", "+49 1234", "=1+1"))
        assert "<Biene>" not in sheet
    else:
        assert response["Content-Type"] == "application/pdf"
        assert response["Content-Disposition"] == 'attachment; filename="mitglieder.pdf"'
        assert response.content.startswith(b"%PDF-")
        assert response.content.rstrip().endswith(b"%%EOF")
        assert len(captured) == 1
        assert all(value in captured[0] for value in ("Änne & <Biene>", "01234", "+49 1234", "=1+1"))
        assert "IV-hidden" not in captured[0]
    run = MemberExportRun.objects.get()
    assert run.file_format == file_format
    assert run.row_count == 1


def test_member_filters_match_export_and_historical_periods(local_cms):
    actor, client = account("export-filters", PermissionCode.MEMBERS_READ, PermissionCode.MEMBERS_EXPORT)
    today = timezone.localdate()
    yesterday = today - timedelta(days=1)
    ordinary = MembershipType.objects.get(key="ORDINARY")
    passive = MembershipType.objects.get(key="PASSIVE")
    first = create_member("IV-filter-1", "Treffer")
    second = create_member("IV-filter-2", "Treffer")
    for member, kind in ((first, ordinary), (second, passive)):
        Membership.objects.create(member=member, membership_type=kind, valid_from=yesterday, recorded_by=actor)
    MembershipStatusPeriod.objects.create(
        member=first, status="active", valid_from=yesterday, valid_until=today, recorded_by=actor,
    )
    MembershipStatusPeriod.objects.create(member=first, status="ended", valid_from=today, recorded_by=actor)
    MembershipStatusPeriod.objects.create(member=second, status="active", valid_from=yesterday, recorded_by=actor)
    data = {"q": "Treffer", "kind": "ORDINARY", "status": "active"}
    index = reverse("member_admin:index")
    path = reverse("member_admin:export")
    listing = client.get(index, data)
    assert listing.context["page_obj"].paginator.count == 0
    assert b"kind=ORDINARY&amp;status=active" in listing.content
    current = client.post(path, export_data(**data))
    assert exported_rows(current) == []
    past = client.post(path, export_data(**data, as_of=yesterday.isoformat()))
    assert [row["member_number"] for row in exported_rows(past)] == [first.member_number]
    full = client.post(path, export_data(**data, selection="all"))
    assert {row["member_number"] for row in exported_rows(full)} == {first.member_number, second.member_number}
    assert MemberExportRun.objects.latest("pk").filtered is False
    assert client.post(path, export_data(status="not-a-status")).status_code == 400


@pytest.mark.parametrize(("preset", "expected"), [
    ("legacy", ("legacy_reference", *import_csv.CONTACT_FIELDS, "entry")),
    ("contacts", ("member_number", "given_names", "family_name", "phone", "mobile", "contact_email")),
    ("membership", ("member_number", "given_names", "family_name", "entry",
                    "membership_type", "status", "effective_from")),
])
def test_export_presets_resolve_columns_and_audit(local_cms, preset, expected):
    create_member("IV-preset", legacy_reference="0012")
    _, client = account("export-preset", PermissionCode.MEMBERS_READ, PermissionCode.MEMBERS_EXPORT)
    path = reverse("member_admin:export")
    response = client.post(path, export_data(preset=preset, columns=[]))
    assert response.status_code == 200
    row, = exported_rows(response)
    assert tuple(row) == (*expected, import_csv.MACHINE_MARKER)
    assert MemberExportRun.objects.get().columns == list(expected)
    if preset == "legacy":
        assert row["legacy_reference"] == "0012"


def test_invalid_export_presets_and_empty_custom_selection_are_rejected(local_cms):
    create_member("IV-preset")
    _, client = account("invalid-preset", PermissionCode.MEMBERS_READ, PermissionCode.MEMBERS_EXPORT)
    path = reverse("member_admin:export")
    assert client.post(path, export_data(preset="invalid")).status_code == 400
    assert client.post(path, export_data(columns=[])).status_code == 400
    assert client.post(path, export_data(preset="contacts", columns=["user_id"])).status_code == 400
    assert not MemberExportRun.objects.exists()
