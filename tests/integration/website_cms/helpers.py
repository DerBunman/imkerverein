import json
from datetime import datetime
from datetime import timezone as datetime_timezone
from io import BytesIO

import pyotp
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from PIL import Image, PngImagePlugin

from accounts import mfa
from accounts.models import DirectPermissionGrant, MFADevice, User
from accounts.permissions import PermissionCode
from website import cms
from website.models import Document
from website.theme import MENU_LABELS, SECTIONS

EDIT_THEME = PermissionCode.WEBSITE_MANAGE_THEME
PUBLISH_THEME = PermissionCode.WEBSITE_PUBLISH_THEME
EDIT_CONTENT = PermissionCode.CONTENT_EDIT
PUBLISH_CONTENT = PermissionCode.CONTENT_PUBLISH


def freeze_business_clock(monkeypatch, day):
    """Freeze business date and timestamps consistently for one test only."""
    moment = datetime(day.year, day.month, day.day, 12, 0, tzinfo=datetime_timezone.utc)
    real_localdate = timezone.localdate
    real_localtime = timezone.localtime

    def localdate(value=None, *args, **kwargs):
        return real_localdate(moment if value is None else value, *args, **kwargs)

    def localtime(value=None, *args, **kwargs):
        return real_localtime(moment if value is None else value, *args, **kwargs)

    monkeypatch.setattr(timezone, "now", lambda *args, **kwargs: moment)
    monkeypatch.setattr(timezone, "localdate", localdate)
    monkeypatch.setattr(timezone, "localtime", localtime)


def path(action, key="theme", **kwargs):
    return reverse("website:cms_" + action, kwargs={"key": key, **kwargs})


def account(name, *codes, verified=True, scope=None):
    user = User.objects.create_user(f"{name}@example.invalid", password="Synthetic cms test passphrase 39!")
    for code in codes:
        DirectPermissionGrant.objects.create(
            user=user, permission=code,
            **({"scope_resource": scope[0], "scope_id": scope[1]} if scope else {}),
        )
    MFADevice.objects.create(user=user, encrypted_seed=mfa.encrypt_seed(user, pyotp.random_base32()))
    client = Client()
    client.force_login(user)
    if verified:
        session = client.session
        session[mfa.MARKER] = {
            "user": user.pk, "epoch": user.mfa_epoch, "at": int(timezone.now().timestamp()),
        }
        session.save()
    return user, client


def theme_data(preset="a", expected=0, **changes):
    return {
        "expected": expected, "preset": preset,
        **{f"section_{index}": value for index, value in enumerate(SECTIONS)},
        **{f"menu_{index}": value for index, value in enumerate(MENU_LABELS)},
        **changes,
    }


def draft_theme(client, preset="a", expected=0, **changes):
    response = client.post(path("edit"), theme_data(preset, expected, **changes))
    assert response.status_code == 302, response.context["form"].errors if response.context else ""
    return Document.objects.get(pk="theme").draft


def identity_data(**changes):
    doc = Document.objects.filter(pk="theme").select_related("draft", "published").first()
    revision = (doc.draft or doc.published) if doc else None
    payload = cms.theme_revision_payload(revision) if revision else cms.DEFAULT_THEME
    return {
        "expected": (doc.draft_id or 0) if doc else 0,
        "publication_version": doc.publication_version if doc else 0,
        "name": payload["name"], "tagline": payload["tagline"],
        **{f"media_{slot}": payload.get("media", {}).get(slot, "") for slot in ("logo", "favicon", "hero")},
        **changes,
    }


def publish(client, key, revision):
    return client.post(path("publish", key), {"expected": revision.pk, "confirm": "on",
                                               "publication_version": Document.objects.get(pk=key).publication_version})


def page_data(expected=0, body="Synthetischer Seiteninhalt"):
    return {"title": "Testseite", "description": "Testbeschreibung", "body": body, "expected": expected}


def create_news(client, *, title, audience, rich=None):
    response = client.post(reverse("website:news_create"))
    assert response.status_code == 302
    key = response.url.rstrip("/").split("/")[-1]
    data = {"expected": 0, "title": title, "description": "Zusammenfassung", "body": "Nachricht", "audience": audience}
    if rich is not None:
        data["rich"] = json.dumps(rich)
    assert client.post(path("edit", key), data).status_code == 302
    return key, Document.objects.get(pk=key).draft


def rich_document(*nodes):
    return {"type": "doc", "content": list(nodes)}


def paragraph(text):
    return {"type": "paragraph", "content": [{"type": "text", "text": text}]}


def image_upload(*, mime="image/png", data=None):
    if data is None:
        buffer = BytesIO()
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text("secret", "private synthetic metadata")
        with Image.new("RGBA", (30, 20), (100, 120, 40, 200)) as image:
            image.save(buffer, format="PNG", pnginfo=metadata)
        data = buffer.getvalue()
    return SimpleUploadedFile("untrusted-name.png", data, content_type=mime)


def upload_image(client, key, audience="public", image=None):
    return client.post(reverse("website:media_upload", kwargs={"key": key}), {
        "image": image or image_upload(), "alt": "Testbild", "caption": "Bildunterschrift", "audience": audience,
    }, HTTP_ACCEPT="application/json")


def media_url(name, key, asset, **kwargs):
    return reverse("website:media_" + name, kwargs={"key": key, "asset_id": asset.pk, **kwargs})


def image_node(asset):
    return {"type": "mediaImage", "attrs": {"id": str(asset.pk), "alt": "Testbild", "caption": "Bildunterschrift"}}
