import base64
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from accounts.permissions import PermissionCode
from members.models import Member, MemberImportRun, MembershipType

from .helpers import account

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

CSV = (
    "Nr.;Anrede;Vorname;Name;Straße;PLZ;Ort;Telefon;Handy;E-mail;Mitglied seit\n"
    "1;Frau;Änne;Biene;Teststraße 1;01234;Testort;012345;+49123;team@example.invalid;1998\n"
    "2;Herr;Jörg;Wabe;Teststraße 2;01234;Testort;;;team@example.invalid;15.06.2000\n"
    "3;;Maja;Honig;;;;;;;"
)


def upload(text):
    return SimpleUploadedFile("test.csv", text.encode("utf-8-sig"), content_type="text/csv")


def submit(client, text=CSV, action="preview", **data):
    MembershipType.objects.get_or_create(key="ORDINARY", defaults={"name": "Ordentliches Mitglied"})
    return client.post(reverse("member_import:index"), {
        **({"csv_file": upload(text)} if action == "preview" else {
            "preview_payload": base64.b64encode(text.encode("utf-8-sig")).decode("ascii"),
        }),
        "source": "Altbestand-Test", "delimiter": "auto",
        "action": action, "default_type": "ORDINARY", "default_status": "active",
        "default_day": timezone.localdate().isoformat(), **data,
    })


def token(response):
    assert response.status_code == 200
    assert response.context["preview"] is not None
    return response.context["form"].initial["token"]


def test_import_permission_and_template(local_cms):
    index = reverse("member_import:index")
    template = reverse("member_import:template")
    _, importer = account("importer", PermissionCode.MEMBERS_IMPORT)
    _, manager = account("import-manager", PermissionCode.MEMBERS_MANAGE)
    _, unverified = account("import-unverified", PermissionCode.MEMBERS_IMPORT, verified=False)
    _, scoped = account("import-scoped", PermissionCode.MEMBERS_IMPORT, scope=("members", "42"))
    for client in (Client(), manager, unverified, scoped):
        assert client.get(index).status_code == 403
        assert client.get(template).status_code == 403
        assert submit(client).status_code == 403
    response = importer.get(template)
    assert response.status_code == 200
    assert "Mitgliedsnummer;Nr.;Anrede;Vorname;Name" in response.content.decode("utf-8-sig")
    assert response["Content-Disposition"] == 'attachment; filename="mitglieder-vorlage.csv"'
    assert index.encode() in importer.get(reverse("accounts:home")).content
    strict = Client(enforce_csrf_checks=True)
    strict.cookies = importer.cookies
    assert submit(strict).status_code == 403
    with patch("accounts.role_admin.local_enabled", return_value=False):
        assert importer.get(index).status_code == 403


def test_preview_apply_and_repeat_without_accounts_or_mail(local_cms, mailoutbox):
    actor, client = account("import-repeat", PermissionCode.MEMBERS_IMPORT)
    initial_accounts = User.objects.count()
    response = submit(client)
    proof = token(response)
    assert response.context["preview"].counts == {"new": 3}
    assert not Member.objects.exists()
    assert not MemberImportRun.objects.exists()
    assert "Kontozuordnung separat prüfen" in response.content.decode()
    assert submit(client, action="apply", token=proof, preview_payload="").status_code == 400
    result = submit(client, action="apply", token=proof)
    assert result.status_code == 200
    assert result.context["result"].created_count == 3
    assert Member.objects.count() == 3
    first = Member.objects.get(given_names="Änne")
    assert first.postal_code == "01234" and first.phone == "012345" and first.mobile == "+49123"
    assert first.first_entry_year == 1998 and first.first_entry_date is None
    assert first.memberships.get().membership_type.key == "ORDINARY"
    assert first.status_periods.get().status == "active"
    assert first.memberships.get().valid_from == timezone.localdate()
    assert first.status_periods.get().valid_from == timezone.localdate()
    assert Member.objects.filter(contact_email="team@example.invalid", user__isnull=True).count() == 2
    assert Member.objects.get(given_names="Jörg").first_entry_date.isoformat() == "2000-06-15"
    assert User.objects.count() == initial_accounts
    assert not mailoutbox
    run = MemberImportRun.objects.get()
    assert run.actor_id == actor.pk and run.created_count == 3
    assert "Änne" not in str(run.changes)
    assert submit(client, action="apply", token=proof).status_code == 400
    repeat = submit(client)
    assert repeat.context["preview"].counts == {"unchanged": 3}
    repeated = submit(client, action="apply", token=token(repeat))
    assert repeated.status_code == 200
    assert repeated.context["result"].unchanged_count == 3
    assert Member.objects.count() == 3


def test_explicit_update_and_stale_preview(local_cms):
    _, client = account("import-update", PermissionCode.MEMBERS_IMPORT)
    person = Member.objects.create(member_number="IV-TEST", given_names="Demo", family_name="Biene",
                                   locality="Alt", phone="01234")
    data = "Mitgliedsnummer;Vorname;Name;Ort\nIV-TEST;Demo;Biene;Neu\n"
    response = submit(client, data)
    assert response.context["preview"].counts == {"update": 1}
    proof = token(response)
    person.locality = "Zwischenstand"
    person.save(update_fields=["locality"])
    assert submit(client, data, action="apply", token=proof, update_rows=["2"]).status_code == 400
    person.refresh_from_db()
    assert person.locality == "Zwischenstand"
    preview = submit(client, data)
    skipped = submit(client, data, action="apply", token=token(preview))
    assert skipped.context["result"].skipped_count == 1
    person.refresh_from_db()
    assert person.locality == "Zwischenstand"
    proof = token(submit(client, data))
    changed = submit(client, data, action="apply", token=proof, update_rows=["2"])
    assert changed.status_code == 200
    assert changed.context["result"].updated_count == 1
    person.refresh_from_db()
    assert person.locality == "Neu" and person.phone == "01234"
    assert submit(client, "Vorname;Name;Ort\nDemo;Biene;Anders\n").context["preview"].blocked


def test_mapping_domain_and_conflicts(local_cms):
    _, client = account("import-mapping", PermissionCode.MEMBERS_IMPORT)
    MembershipType.objects.get_or_create(key="ORDINARY", defaults={"name": "Ordentliches Mitglied"})
    data = "First,Last,Art,Status,Datum\nTest,Biene,ORDINARY,Aktiv,2026-01-01\n"
    mapping = {"map_given_names": "First", "map_family_name": "Last",
               "map_membership_type": "Art", "map_effective_from": "Datum"}
    response = submit(client, data, **mapping)
    assert response.context["preview"].counts == {"new": 1}
    assert submit(client, data, action="apply", token=token(response), **mapping).status_code == 200
    person = Member.objects.get()
    assert person.memberships.get().membership_type.key == "ORDINARY"
    assert person.status_periods.get().status == "active"
    assert person.user_id is None
    conflict = submit(client, data.replace("Aktiv", "Ausgetreten"), **mapping)
    assert conflict.context["preview"].blocked
    assert not conflict.context["form"].initial.get("token")
    assert 'name="preview_payload"' not in conflict.content.decode()
    assert submit(client, data.replace("Aktiv", "Ausgetreten"), action="apply",
                  token="", **mapping).status_code == 400
    person.refresh_from_db()
    assert person.status_periods.get().status == "active"


def test_invalid_and_duplicate_rows_and_atomic_rollback(local_cms):
    _, client = account("import-invalid", PermissionCode.MEMBERS_IMPORT)
    duplicate = "Nr.;Vorname;Name\n1;Test;Biene\n1;Test;Wabe\n"
    assert submit(client, duplicate).context["preview"].counts == {"conflict": 2}
    formula = "Vorname;Name;Ort\nTest;Biene;=1+1\n"
    assert submit(client, formula).context["preview"].counts == {"error": 1}
    assert submit(client, "Vorname;Name\nTest;Biene;Extra").status_code == 400
    assert submit(client, "Vorname;Vorname;Name\nA;B;C").status_code == 400
    proof = token(submit(client))
    with patch("members.import_service.MemberImportRun.objects.create", side_effect=IntegrityError):
        assert submit(client, action="apply", token=proof).status_code == 400
    assert not Member.objects.exists() and not MemberImportRun.objects.exists()


def test_import_defaults_are_configurable_and_bound_to_preview(local_cms):
    _, client = account("import-defaults", PermissionCode.MEMBERS_IMPORT)
    passive, _ = MembershipType.objects.get_or_create(key="PASSIVE", defaults={"name": "Passives Mitglied"})
    data = "Vorname;Name;Mitglied seit\nDemo;Biene;1998\n"
    preview = submit(client, data, default_type=passive.key)
    row = preview.context["preview"].rows[0]
    assert row.type_label == passive.name and row.status == "active"
    proof = token(preview)
    assert submit(client, data, action="apply", token=proof).status_code == 400
    assert submit(client, data, action="apply", token=proof,
                  default_type=passive.key).status_code == 200
    person = Member.objects.get()
    assert person.memberships.get().membership_type_id == passive.pk
    assert person.first_entry_year == 1998 and person.first_entry_date is None
    # Defaults never replace the membership/status of an existing record.
    assert submit(client, data).context["preview"].counts == {"unchanged": 1}
    passive.is_active = False
    passive.save(update_fields=["is_active"])
    assert submit(client, "Vorname;Name\nAndere;Biene", default_type=passive.key).status_code == 400


def test_confirmation_is_separate_page_without_second_upload(local_cms):
    _, client = account("import-two-steps", PermissionCode.MEMBERS_IMPORT)
    response = submit(client)
    proof = token(response)
    html = response.content.decode()
    assert "Schritt 2 von 2" in html
    assert 'type="file"' not in html
    assert 'name="confirm"' not in html
    assert 'name="preview_payload"' in html
    assert 'href="#import-confirmation"' in html
    assert "no-store" in response["Cache-Control"]
    assert submit(client, action="apply", token=proof, preview_payload="!").status_code == 400
    assert submit(client, CSV.replace("Änne", "Andere"), action="apply", token=proof).status_code == 400
    assert not Member.objects.exists()
    # Submit exactly the values from the preview, no uploaded file and no checkbox.
    values = response.context["form"].initial
    result = client.post(reverse("member_import:index"), {**values, "action": "apply"})
    assert result.status_code == 200
    assert result.context["result"].created_count == 3
    assert 'name="preview_payload"' not in result.content.decode()
    assert client.get(reverse("member_import:index")).status_code == 200
