from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from accounts.models import DirectPermissionGrant
from accounts.permissions import PermissionCode
from members.models import (
    ColonyCount,
    ColonyCountRevision,
    ColonyReportingYear,
    PublicProfilePreference,
)

from .helpers import account
from .test_own_profile import create_profile

# Fixture accounts use force_login; real authentication tests retain Argon2.
pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("fast_fixture_passwords")]

READ = PermissionCode.PROFILE_READ_OWN
EDIT = PermissionCode.PROFILE_EDIT_OWN


def settings_url():
    return reverse("accounts:public_profile")


def public_url(name, item=None):
    return reverse("public_profiles:" + name, kwargs={"key": item.pk} if item else None)


def payload(item=None, **changes):
    return {"expected": item.generation if item else 0, **changes}


def image_file():
    stream = BytesIO()
    with Image.new("RGB", (32, 32), "white") as image:
        image.save(stream, format="PNG")
    return SimpleUploadedFile("test.png", stream.getvalue(), content_type="image/png")


def test_public_profile_consent_private_preview_and_each_field(local_cms):
    user, member, owner = create_profile("public-profile-owner", READ, EDIT)
    member.locality = "Synthetischer Ort"
    member.save(update_fields=["locality"])
    today = timezone.localdate()
    year = ColonyReportingYear.objects.create(year=today.year, reference_date=today, opens_on=today,
                                               closes_on=today, recorded_by=user)
    count = ColonyCount.objects.create(member=member, reporting_year=year)
    count.current_revision = ColonyCountRevision.objects.create(
        report=count, number=1, count=0, reference_date=today, author=user,
    )
    count.save(update_fields=["current_revision"])
    fields = {
        "name": member.display_name, "locality": member.locality, "colonies": f"0 Völker ({today.year})",
        "email": "honey@example.invalid", "phone": "0123456789",
        "function": "Eigene Funktion", "honey": "Frühtracht",
        "description": "Synthetische Beschreibung", "website": "https://example.invalid/honig",
    }
    anonymous = Client()
    assert member.display_name.encode() not in anonymous.get(public_url("directory")).content
    assert owner.post(settings_url(), payload(upload=image_file(), **fields)).status_code == 302
    item = PublicProfilePreference.objects.get(member=member)
    assert not item.enabled and len(item.fields) == 10
    detail, photo = public_url("detail", item), public_url("image", item)
    assert item.pk != member.pk
    assert anonymous.get(detail).status_code == anonymous.get(photo).status_code == 404
    assert owner.get(reverse("accounts:public_profile_image")).status_code == 200
    assert owner.post(settings_url(), payload(item, enabled="on", **fields)).status_code == 400
    assert owner.post(settings_url(), payload(item, enabled="on", confirm="on", **fields)).status_code == 302
    item.refresh_from_db()
    response = anonymous.get(detail)
    body = response.content.decode()
    assert response.status_code == 200 and "no-store" in response["Cache-Control"]
    assert member.display_name in body and "Synthetischer Ort" in body
    directory = anonymous.get(public_url("directory"))
    assert directory.status_code == 200 and "no-store" in directory["Cache-Control"]
    overview = directory.content.decode()
    assert 'class="news-teaser-media"' in overview
    assert photo in overview and detail in overview and member.display_name in overview
    assert overview.count(photo) == 1
    for icon in ("map-pin", "phone", "mail", "hive", "award", "honey", "paragraph", "globe"):
        assert f'data-portal-icon="{icon}"' in overview
        assert f'data-portal-icon="{icon}"' in body
    preview = owner.get(settings_url()).content.decode()
    assert 'class="public-profile-preview-card"' in preview
    assert 'data-portal-icon="honey"' in preview
    for value in ("honey@example.invalid", "0123456789", "Eigene Funktion", "Frühtracht",
                  "Synthetische Beschreibung", "https://example.invalid/honig", f"0 Völker ({today.year})"):
        assert value in body and value in overview
    for private in (member.member_number, member.street, user.email, str(member.pk)):
        assert private not in body and private not in overview
    image_response = anonymous.get(photo)
    assert image_response.status_code == 200 and "no-store" in image_response["Cache-Control"]
    assert anonymous.get(photo, HTTP_IF_NONE_MATCH='"old"').status_code == 200
    assert owner.post(settings_url(), payload(item, enabled="on", confirm="on", name=member.display_name, remove_image="on")).status_code == 302
    item.refresh_from_db()
    assert list(item.fields) == ["name"]
    assert anonymous.get(photo).status_code == 404
    body = anonymous.get(detail).content.decode()
    assert member.display_name in body and "honey@example.invalid" not in body
    assert "Synthetischer Ort" not in body and "Frühtracht" not in body
    overview = anonymous.get(public_url("directory")).content.decode()
    assert member.display_name in overview and photo not in overview
    assert "honey@example.invalid" not in overview and "Frühtracht" not in overview
    assert owner.post(reverse("accounts:public_profile_withdraw")).status_code == 302
    assert anonymous.get(detail).status_code == 404
    assert member.display_name.encode() not in anonymous.get(public_url("directory")).content
    item.refresh_from_db()
    assert not item.enabled
    assert item.events.count() == 4


def test_public_profile_owner_scope_invalid_upload_and_withdraw_without_edit(local_cms):
    user, member, owner = create_profile("public-owner-acl", READ, EDIT)
    _, administrator = account("public-admin-acl", PermissionCode.MEMBERS_MANAGE)
    _, other, stranger = create_profile("public-other-acl", READ, EDIT)
    assert administrator.post(settings_url(), payload(enabled="on", confirm="on", name="Öffentlicher Testname")).status_code == 403
    assert Client().post(settings_url(), payload(enabled="on", confirm="on", name="Öffentlicher Testname")).status_code == 403
    invalid = SimpleUploadedFile("bad.png", b"not a png", content_type="image/png")
    assert owner.post(settings_url(), payload(upload=invalid)).status_code == 400
    assert owner.post(settings_url(), payload(website="ftp://example.invalid")).status_code == 400
    assert owner.post(settings_url(), payload(enabled="on", confirm="on", name="Öffentlicher Testname",
                                               member_id=other.pk)).status_code == 302
    item = PublicProfilePreference.objects.get(member=member)
    assert not PublicProfilePreference.objects.filter(member=other).exists()
    assert stranger.post(reverse("accounts:public_profile_withdraw")).status_code == 302
    assert Client().get(public_url("detail", item)).status_code == 200
    grant = DirectPermissionGrant.objects.get(user=user, permission=EDIT)
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    assert owner.post(settings_url(), payload(item, enabled="on", confirm="on", name="Öffentlicher Testname")).status_code == 403
    assert owner.get(settings_url()).status_code == 200
    assert owner.post(reverse("accounts:public_profile_withdraw")).status_code == 302
    assert Client().get(public_url("detail", item)).status_code == 404


def test_public_visibility_requires_same_active_membership_period(local_cms):
    _, member, owner = create_profile("public-status", READ, EDIT)
    assert owner.post(settings_url(), payload(enabled="on", confirm="on", name="Öffentlicher Testname")).status_code == 302
    item = PublicProfilePreference.objects.get(member=member)
    status = member.status_periods.get()
    status.status = "suspended"
    status.save(update_fields=["status"])
    assert Client().get(public_url("detail", item)).status_code == 404
    assert member.display_name.encode() not in Client().get(public_url("directory")).content
    status.status = "active"
    status.valid_until = status.valid_from
    status.superseded = True
    status.save(update_fields=["status", "valid_until", "superseded"])
    member.status_periods.create(status="active", valid_from=timezone.localdate(), recorded_by=member.user)
    assert Client().get(public_url("detail", item)).status_code == 404


def test_public_directory_projection_has_bounded_queries_and_no_image_bytes(local_cms):
    from members.public_profiles import projection, visible

    _, member, owner = create_profile("public-list-query", READ, EDIT)
    assert owner.post(settings_url(), payload(enabled="on", confirm="on", name="Öffentlicher Testname")).status_code == 302
    with CaptureQueriesContext(connection) as captured:
        cards = [projection(item) for item in visible(timezone.localdate()).order_by("pk")[:20]]
    assert len(cards) == len(captured) == 1
    assert '"members_publicprofilepreference"."image"' not in captured[0]["sql"]
    assert cards[0]["title"] == "Öffentlicher Testname"


def test_public_profile_accepts_static_webp_and_rejects_animation_and_mime_forgery(local_cms):
    _, member, owner = create_profile("public-webp-owner", READ, EDIT)
    stream = BytesIO()
    with Image.new("RGB", (2048, 1365), "green") as first:
        first.save(stream, format="WEBP")
        animation = BytesIO()
        with Image.new("RGB", first.size, "blue") as second:
            first.save(animation, format="WEBP", save_all=True, append_images=[second], duration=100, loop=0)
    raw = stream.getvalue()
    for data, mime in ((raw, "image/png"), (animation.getvalue(), "image/webp")):
        upload = SimpleUploadedFile("test.webp", data, content_type=mime)
        assert owner.post(settings_url(), payload(upload=upload)).status_code == 400
    assert not PublicProfilePreference.objects.filter(member=member).exists()
    upload = SimpleUploadedFile("test.webp", raw, content_type="image/webp")
    response = owner.post(settings_url(), payload(enabled="on", confirm="on", upload=upload))
    assert response.status_code == 302
    item = PublicProfilePreference.objects.get(member=member)
    assert item.image_suffix == "jpg" and item.image_size <= 512 * 1024
    with Image.open(BytesIO(bytes(item.image))) as result:
        assert result.format == "JPEG" and max(result.size) <= 1600
        assert not result.getexif()
    response = Client().get(public_url("image", item))
    assert response.status_code == 200 and response["Content-Type"] == "image/jpeg"


def test_profile_image_server_reduces_dense_image_and_reports_request_limit(local_cms):
    _, member, owner = create_profile("public-profile-dense", READ, EDIT)
    stream = BytesIO()
    with Image.effect_noise((1100, 1100), 100).convert("RGB") as image:
        image.save(stream, format="PNG")
    raw = stream.getvalue()
    assert 512 * 1024 < len(raw) <= 4 * 1024 * 1024
    upload = SimpleUploadedFile("dense.png", raw, content_type="image/png")
    assert owner.post(settings_url(), payload(upload=upload)).status_code == 302
    item = PublicProfilePreference.objects.get(member=member)
    assert 0 < item.image_size <= 512 * 1024
    oversized = SimpleUploadedFile("large.png", b"x" * (4 * 1024 * 1024 + 65537), content_type="image/png")
    response = owner.post(settings_url(), payload(item, upload=oversized))
    assert response.status_code == 413
    assert "automatische Bildverkleinerung" in response.content.decode()
    item.refresh_from_db()
    assert item.generation == 1


def test_public_profile_form_has_no_redundant_field_permissions_and_keeps_legacy_data_private(local_cms):
    _, member, owner = create_profile("public-profile-simple-form", READ, EDIT)
    page = owner.get(settings_url())
    assert page.status_code == 200
    form = page.context["form"]
    assert not any(name.startswith("share_") for name in form.fields)
    assert form.initial["name"] == form.initial["locality"] == ""
    assert owner.post(settings_url(), payload(name="Imker im Brohltal", phone="12345", upload=image_file())).status_code == 302
    item = PublicProfilePreference.objects.get(member=member)
    assert item.fields == {"name": "Imker im Brohltal", "phone": "12345", "image": True}
    # Simulate a previously uploaded but not shared image from the old UI.
    item.fields = {"name": "Imker im Brohltal", "phone": "12345"}
    item.save(update_fields=["fields"])
    page = owner.get(settings_url())
    assert page.context["hidden_legacy_image"]
    assert page.context["form"].initial["phone"] == "12345"
    assert owner.post(settings_url(), payload(item, enabled="on", confirm="on", name="Imker im Brohltal")).status_code == 302
    item.refresh_from_db()
    assert item.fields == {"name": "Imker im Brohltal"}
    assert item.image_size == 0
    assert Client().get(public_url("image", item)).status_code == 404
    assert owner.post(settings_url(), payload(item, enabled="on", confirm="on", colonies="99 Völker (2000)")).status_code == 400
    assert Client().get(public_url("detail", item)).status_code == 200
