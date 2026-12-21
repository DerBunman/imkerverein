#!/usr/bin/env python3
"""Capture the member-manual screenshots from the isolated local demo.

Run from the repository root while the local stack is running:

    python3 devtools/capture_anleitung.py

The script reads the synthetic demo credentials from local-data/, obtains the
current UUIDs from the local PostgreSQL database and uses a local headless
Chromium via CDP. It never prints passwords, TOTP codes, invitation tokens or
other credentials. Local-only hint bars are hidden for the screenshots with
screenshot-scoped CSS; the application itself is not changed.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import re
import shutil
import struct
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import websockets.sync.client

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "docs" / "anleitung" / "bilder"
DEFAULT_MANIFEST = ROOT / "docs" / "anleitung" / "screenshots.yml"
BASE = "http://localhost:8000"
MAILPIT = "http://127.0.0.1:8025"
HIDE_LOCAL_HINTS = """
(() => {
  const id = 'manual-screenshot-hide-local-hints';
  if (document.getElementById(id)) return;
  const style = document.createElement('style');
  style.id = id;
  style.textContent = 'section[aria-label="Lokaler Testmodus"], .preview-panel { display: none !important; }';
  document.head.appendChild(style);
})()
"""


def compose_command(*args: str) -> list[str]:
    return [
        "docker", "--context", "default", "compose",
        "--project-directory", str(ROOT), "--env-file", str(ROOT / ".env"),
        "-p", "imkerverein-dev", "-f", str(ROOT / "compose.yaml"), *args,
    ]


def query_ids() -> dict[str, str]:
    code = """
import json
from accounts.models import Role, User
from equipment.models import EquipmentAsset, EquipmentType, Reservation, Loan
from events.models import Event
from fees.models import FeeSchedule
from members.models import Member, ProtectedDocument
from orders.models import Campaign, Order
from website.models import Revision
email = "maja.sonnenschein@example.invalid"
campaign = Campaign.objects.get(title="Winterbehandlung 2026/2027 – Ameisensäure")
draft_campaign = Campaign.objects.get(title="Winterfutter-Aktion 2027")
order = Order.objects.filter(
    member__contact_email=email, campaign=campaign,
).exclude(status="cancelled").order_by("-pk").first()
event = Event.objects.get(title="Monatsversammlung und Erfahrungsaustausch")
member = Member.objects.get(contact_email=email)
news_key = Revision.objects.filter(
    document__key__startswith="news-",
    payload__title="Hinweis zur Winterbehandlung im Verein",
).values_list("document_id", flat=True).first()
out = {
    "asset_honey_extractor": str(EquipmentAsset.objects.get(inventory_number="HS-2024-01").pk),
    "equipment_type": str(EquipmentType.objects.order_by("pk").first().pk),
    "reservation_maja": str(Reservation.objects.get(member=member).pk),
    "loan_maja": str(Loan.objects.get(member=member).pk),
    "campaign_acid": str(campaign.pk),
    "campaign_draft": str(draft_campaign.pk),
    "order_maja": str(order.pk) if order else "",
    "event_member": str(event.pk),
    "member_maja": str(member.pk),
    "member_maja_user": str(User.objects.get(email=email).pk),
    "role_chair": str(Role.objects.get(template_key="CHAIR").pk),
    "fee_schedule": str(FeeSchedule.objects.order_by("pk").first().pk),
    "doc_shared": str(ProtectedDocument.objects.get(title="Protokoll der Vorstandssitzung (Auszug)").pk),
    "news_internal": news_key or "",
}
print("ANLEITUNG_IDS=" + json.dumps(out))
"""
    result = subprocess.run(
        compose_command("exec", "-T", "app", "python", "src/manage.py", "shell", "-c", code),
        cwd=ROOT, check=True, capture_output=True, text=True,
    )
    match = re.search(r"^ANLEITUNG_IDS=(\{.*\})$", result.stdout, re.MULTILINE)
    if not match:
        raise RuntimeError("Could not read demo UUIDs from the local database.")
    ids = json.loads(match.group(1))
    if not ids.get("order_maja"):
        raise RuntimeError("Seed the demo first: the sample collective order is missing.")
    return ids


def invitation_path() -> str:
    def messages():
        data = json.load(urllib.request.urlopen(f"{MAILPIT}/api/v1/messages?limit=20", timeout=10))
        return data.get("messages", [])

    def find():
        for message in messages():
            if any(
                recipient["Address"] == "beatrix.sommer@example.invalid"
                for recipient in message.get("To", [])
            ):
                return message["ID"]
        return None

    message_id = find()
    if not message_id:
        subprocess.run(["make", "mail-run"], cwd=ROOT, check=True, capture_output=True, text=True)
        deadline = time.time() + 10
        while time.time() < deadline and not message_id:
            message_id = find()
            if not message_id:
                time.sleep(0.5)
    if not message_id:
        # Mailpit is in-memory and a restart can discard the local test mail.
        # Queue a fresh invitation for the synthetic pending member, then deliver it.
        resend = """
from accounts.models import User
from accounts import mfa
from django.contrib.auth import HASH_SESSION_KEY
from django.contrib.sessions.backends.db import SessionStore
from django.test import RequestFactory
from django.utils import timezone
from members.models import Member
from members import member_invites
user = User.objects.get(email="kassandra.system@example.invalid")
request = RequestFactory().post("/seed/invite/")
request.user = user
session = SessionStore()
session[HASH_SESSION_KEY] = user.get_session_auth_hash()
session[mfa.MARKER] = {"user": user.pk, "epoch": user.mfa_epoch, "at": int(timezone.now().timestamp())}
session.save()
request.session = session
member = Member.objects.get(contact_email="beatrix.sommer@example.invalid")
member_invites.send(request, member.pk)
"""
        subprocess.run(
            compose_command("exec", "-T", "app", "python", "src/manage.py", "shell", "-c", resend),
            cwd=ROOT, check=True, capture_output=True, text=True,
        )
        subprocess.run(["make", "mail-run"], cwd=ROOT, check=True, capture_output=True, text=True)
        deadline = time.time() + 10
        while time.time() < deadline and not message_id:
            message_id = find()
            if not message_id:
                time.sleep(0.5)
    if not message_id:
        raise RuntimeError("Invitation test mail not found in local Mailpit; run make mail-run first.")
    detail = json.load(urllib.request.urlopen(f"{MAILPIT}/api/v1/message/{message_id}", timeout=10))
    match = re.search(r"https?://[^\s]+(/konto/einladung/link/[A-Za-z0-9_-]+/)", detail.get("Text", ""))
    if not match:
        raise RuntimeError("Invitation link not found in local Mailpit message.")
    return match.group(1)


def totp(secret: str) -> str:
    key = base64.b32decode(secret)
    counter = int(time.time() // 30)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1000000
    return f"{code:06d}"


class CDP:
    def __init__(self, port: int, width: int, height: int):
        self.port = port
        self.profile = Path(f"/tmp/opencode/chrome-profile-{port}")
        if self.profile.exists():
            shutil.rmtree(self.profile)
        self.proc = subprocess.Popen([
            "/usr/bin/chromium", "--headless=new", f"--remote-debugging-port={port}",
            f"--user-data-dir={self.profile}", "--no-sandbox", "--disable-dev-shm-usage",
            "--disable-gpu", "--hide-scrollbars", f"--window-size={width},{height}",
            "--force-device-scale-factor=1", "--no-first-run", "--no-default-browser-check",
            "about:blank",
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ws_url = None
        for _ in range(100):
            try:
                tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2))
                target = next(tab for tab in tabs if tab.get("type") == "page")
                ws_url = target["webSocketDebuggerUrl"]
                break
            except Exception:
                time.sleep(0.1)
        if not ws_url:
            raise RuntimeError("Chromium did not start.")
        self.ws = websockets.sync.client.connect(ws_url, max_size=50_000_000, legacy=True)
        self.next_id = 0
        self.send("Page.enable")
        self.send("Runtime.enable")
        self.send("Network.enable")
        self.send("Emulation.setDeviceMetricsOverride", {
            "width": width, "height": height, "deviceScaleFactor": 1, "mobile": False,
        })

    def send(self, method: str, params: dict | None = None) -> dict:
        self.next_id += 1
        request_id = self.next_id
        self.ws.send(json.dumps({"id": request_id, "method": method, "params": params or {}}))
        while True:
            message = json.loads(self.ws.recv())
            if message.get("id") == request_id:
                if "error" in message:
                    raise RuntimeError(f"{method}: {message['error']}")
                return message.get("result", {})

    def eval(self, expression: str):
        result = self.send("Runtime.evaluate", {
            "expression": expression, "awaitPromise": False, "returnByValue": True,
        })
        if "exceptionDetails" in result:
            raise RuntimeError(result["exceptionDetails"])
        return result.get("result", {}).get("value")

    def goto(self, url: str, wait_text: str | None = None, timeout: float = 20) -> None:
        self.send("Page.navigate", {"url": url})
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if self.eval("document.readyState") == "complete":
                    text = self.eval("document.body ? document.body.innerText : ''") or ""
                    if wait_text is None or wait_text in text:
                        self.eval(HIDE_LOCAL_HINTS)
                        time.sleep(0.25)
                        return
            except Exception:
                pass
            time.sleep(0.15)
        raise TimeoutError(f"Navigation timeout for {url}")

    def screenshot(self, path: Path) -> None:
        result = self.send("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": False})
        path.write_bytes(base64.b64decode(result["data"]))

    def set_viewport(self, width: int, height: int, mobile: bool = False) -> None:
        self.send("Emulation.setDeviceMetricsOverride", {
            "width": width, "height": height, "deviceScaleFactor": 1, "mobile": mobile,
        })

    def scroll_to(self, selector: str) -> None:
        self.eval(
            "(() => {const el=document.querySelector(%s);"
            "if(el){el.scrollIntoView({block:'start'}); window.scrollBy(0,-24);}})()" % json.dumps(selector)
        )
        time.sleep(0.35)

    def scroll_to_text(self, text: str) -> None:
        self.eval(
            "(() => {const needle=%s; const els=[...document.querySelectorAll('h1,h2,h3,summary,strong,label')];"
            "const el=els.find(x=>x.textContent.includes(needle));"
            "if(el){el.scrollIntoView({block:'start'}); window.scrollBy(0,-24);}})()" % json.dumps(text)
        )
        time.sleep(0.35)

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass
        try:
            self.proc.terminate()
            self.proc.wait(timeout=3)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass


def manifest_text(entries: list[dict], git_sha: str, dirty: bool) -> str:
    lines = [
        "schema: 1",
        "project: Imkerverein Brohltal – Benutzeranleitung",
        f"generated_on: {time.strftime('%Y-%m-%d')}",
        f"git_sha: {git_sha}",
        f"git_dirty: {'true' if dirty else 'false'}",
        "capture:",
        f"  base_url: \"{BASE}\"",
        "  browser: \"Chromium (headless, CDP), deviceScaleFactor 1\"",
        "  desktop_viewport: \"1280x800\"",
        "  mobile_viewport: \"360x800\"",
        "  language: \"deutsch (Seitensprache); native Datumsfelder folgen der Browser-Locale\"",
        "  environment: \"lokaler Entwicklungsstack; synthetische Daten; DEV_ANNUAL_DATE=2027-01-02\"",
        "  screenshot_preparation: \"Lokale Hinweisbalken (section[aria-label='Lokaler Testmodus'], .preview-panel) werden ausschließlich für die Aufnahme per CSS ausgeblendet; die Anwendung bleibt unverändert.\"",
        "  secrets_policy: \"Keine Passwörter, TOTP-Codes, QR-Codes, Einladungstokens oder Wiederherstellungscodes abgebildet.\"",
        "screenshots:",
    ]
    for entry in entries:
        lines += [
            f"  - file: {entry['file']}",
            f"    route: {entry['route']}",
            f"    role: {entry['role']}",
            f"    state: \"{entry['state']}\"",
            f"    viewport: {entry['viewport']}",
        ]
    return "\n".join(lines) + "\n"


def login(cdp: CDP, credentials: dict, key: str, email: str) -> None:
    cdp.send("Network.clearBrowserCookies")
    cdp.goto(BASE + "/konto/anmelden/", wait_text="Anmelden")
    cdp.eval(
        "(() => {const f=document.querySelector('form');"
        f"f.querySelector('[name=username]').value={json.dumps(email)};"
        "f.querySelector('[name=password]').value=" + json.dumps(credentials["password"]) + ";"
        "f.requestSubmit();})()"
    )
    for _ in range(120):
        try:
            if cdp.eval("location.pathname") not in ("/konto/anmelden/", ""):
                break
        except Exception:
            pass
        time.sleep(0.15)
    if cdp.eval("location.pathname") == "/konto/mfa/pruefen/":
        for attempt in range(3):
            cdp.goto(BASE + "/konto/mfa/pruefen/", wait_text="Zwei-Faktor-Anmeldung")
            cdp.eval(
                "(() => {const el=document.querySelector('[name=code]');"
                "el.value=" + json.dumps(totp(credentials["mfa"][key])) + ";"
                "el.form.requestSubmit();})()"
            )
            for _ in range(120):
                try:
                    if cdp.eval("location.pathname") not in ("/konto/mfa/pruefen/", ""):
                        break
                except Exception:
                    pass
                time.sleep(0.15)
            if cdp.eval("location.pathname") not in ("/konto/mfa/pruefen/",):
                break
            if attempt < 2:
                time.sleep(32 - (int(time.time()) % 30))
        if cdp.eval("location.pathname") == "/konto/mfa/pruefen/":
            raise RuntimeError(f"MFA confirmation failed for {email}.")
    elif cdp.eval("location.pathname") != "/konto/":
        raise RuntimeError(f"Unexpected login result for {email}: " + str(cdp.eval("location.href")))
    cdp.goto(BASE + "/konto/", wait_text="Dashboard")


def capture(out_dir: Path, manifest_path: Path) -> None:
    credentials = json.loads((ROOT / "local-data" / "demo-credentials.json").read_text(encoding="utf-8"))
    ids = query_ids()
    invitation = invitation_path()
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("[0-9][0-9]-*.png"):
        old.unlink()
    entries: list[dict] = []

    def shot(cdp: CDP, filename: str, route: str, role: str, state: str, viewport: str) -> None:
        cdp.screenshot(out_dir / filename)
        entries.append({
            "file": f"bilder/{filename}", "route": route, "role": role, "state": state, "viewport": viewport,
        })

    cdp = CDP(port=9226, width=1280, height=800)
    try:
        # Public pages and invitation.
        cdp.goto(BASE + "/", wait_text="Imkerverein Brohltal")
        shot(cdp, "01-startseite.png", "/", "gast",
             "Öffentliche Startseite mit Logo, Titelbild und Zugang zum Mitgliederbereich", "1280x800")
        cdp.goto(BASE + "/konto/anmelden/", wait_text="Anmelden")
        shot(cdp, "02-anmeldung.png", "/konto/anmelden/", "gast", "Anmeldeformular, leer", "1280x800")
        cdp.goto(BASE + "/konto/passwort-vergessen/", wait_text="Passwort vergessen")
        shot(cdp, "03-passwort-vergessen.png", "/konto/passwort-vergessen/", "gast",
             "Formular zum Anfordern eines Passwort-Links, leer", "1280x800")
        cdp.goto(BASE + invitation, wait_text="Einladung annehmen")
        shot(cdp, "04-einladung.png", "/konto/einladung/annehmen/", "gast",
             "Einladungsseite nach Öffnen des Einladungslinks für Beatrix Sommer; Formular leer, Link nicht abgeschickt", "1280x800")

        # Normal member Maja.
        cdp.send("Network.clearBrowserCookies")
        cdp.goto(BASE + "/konto/anmelden/", wait_text="Anmelden")
        cdp.eval(
            "(() => {const f=document.querySelector('form');"
            "f.querySelector('[name=username]').value='maja.sonnenschein@example.invalid';"
            "f.querySelector('[name=password]').value=" + json.dumps(credentials["password"]) + ";"
            "f.requestSubmit();})()"
        )
        for _ in range(100):
            try:
                if cdp.eval("location.pathname") not in ("/konto/anmelden/", ""):
                    break
            except Exception:
                pass
            time.sleep(0.15)
        if cdp.eval("location.pathname") != "/konto/mfa/pruefen/":
            raise RuntimeError("Unexpected login result: " + str(cdp.eval("location.href")))
        cdp.goto(BASE + "/konto/mfa/pruefen/", wait_text="Zwei-Faktor-Anmeldung")
        shot(cdp, "05-mfa.png", "/konto/mfa/pruefen/", "mitglied",
             "Zwei-Faktor-Anmeldung für Maja Sonnenschein nach Passwortprüfung; Codefeld leer", "1280x800")
        for attempt in range(3):
            cdp.eval(
                "(() => {const el=document.querySelector('[name=code]');"
                "el.value=" + json.dumps(totp(credentials["mfa"]["maja"])) + ";"
                "el.form.requestSubmit();})()"
            )
            for _ in range(100):
                try:
                    if cdp.eval("location.pathname") != "/konto/mfa/pruefen/":
                        break
                except Exception:
                    pass
                time.sleep(0.15)
            if cdp.eval("location.pathname") != "/konto/mfa/pruefen/":
                break
            if attempt < 2:
                time.sleep(32 - (int(time.time()) % 30))
        if cdp.eval("location.pathname") == "/konto/mfa/pruefen/":
            raise RuntimeError("MFA confirmation failed; check the local demo credentials.")
        cdp.goto(BASE + "/konto/", wait_text="Dashboard")
        shot(cdp, "06-dashboard.png", "/konto/", "mitglied",
             "Dashboard nach erfolgreicher MFA-Anmeldung als Maja Sonnenschein", "1280x800")
        cdp.goto(BASE + "/konto/profil/", wait_text="Persönliche Daten")
        shot(cdp, "07-mein-profil.png", "/konto/profil/", "mitglied",
             "Persönliche Daten mit Mitgliedschaft, Stammdaten und bearbeitbaren Kontaktdaten", "1280x800")
        cdp.goto(BASE + "/konto/sicherheit/", wait_text="Passwort und Sicherheit")
        shot(cdp, "08-sicherheit.png", "/konto/sicherheit/", "mitglied",
             "Passwort und Sicherheit; MFA aktiviert, E-Mail-Änderung und Sitzungsabmeldung", "1280x800")
        cdp.goto(BASE + "/konto/profil/oeffentlich/", wait_text="Öffentliches Profil")
        shot(cdp, "09-oeffentliches-profil.png", "/konto/profil/oeffentlich/", "mitglied",
             "Öffentliches Profil von Maja Sonnenschein mit aktivierter Freigabe, Profilbild und Vorschau", "1280x800")

        cdp.goto(BASE + "/konto/geraete/", wait_text="Geräte")
        shot(cdp, "10-geraetekatalog.png", "/konto/geraete/", "mitglied",
             "Gerätekatalog mit verfügbaren und in Wartung befindlichen Vereinsgeräten", "1280x800")
        asset_path = "/konto/geraete/" + ids["asset_honey_extractor"] + "/"
        cdp.goto(BASE + asset_path, wait_text="Reservierung anfragen")
        shot(cdp, "11-geraetedetail.png", asset_path, "mitglied",
             "Detailseite Honigschleuder HS-2024-01 mit Belegungsübersicht und leerem Reservierungsformular", "1280x800")
        cdp.goto(BASE + "/konto/geraete/reservierungen/", wait_text="Meine Reservierungen")
        shot(cdp, "12-meine-reservierungen.png", "/konto/geraete/reservierungen/", "mitglied",
             "Eigene Reservierungen mit bestätigter Reservierung für das Entdeckelungsgeschirr", "1280x800")
        reservation_path = "/konto/geraete/reservierung/" + ids["reservation_maja"] + "/"
        cdp.goto(BASE + reservation_path, wait_text="Reservierung")
        shot(cdp, "13-reservierungsdetail.png", reservation_path, "mitglied",
             "Bestätigte Reservierung mit Stornierungs- und Verlängerungsbereich", "1280x800")
        cdp.goto(BASE + "/konto/geraete/ausleihen/", wait_text="Meine Ausleihen")
        shot(cdp, "14-meine-ausleihen.png", "/konto/geraete/ausleihen/", "mitglied",
             "Eigene Ausleihen mit aktiver Ausleihe des Refraktometers RF-2025-01", "1280x800")
        loan_path = "/konto/geraete/ausleihen/" + ids["loan_maja"] + "/"
        cdp.goto(BASE + loan_path, wait_text="Ausleihe")
        shot(cdp, "15-ausleihdetail.png", loan_path, "mitglied",
             "Aktive Ausleihe mit Fälligkeit, Zustand, Zubehör und Verlängerungsformular", "1280x800")
        cdp.set_viewport(360, 800, mobile=True)
        cdp.goto(BASE + "/konto/geraete/", wait_text="Geräte")
        shot(cdp, "16-mobil-geraetekatalog.png", "/konto/geraete/", "mitglied",
             "Mobile Ansicht des Gerätekatalogs mit eingeklappter Navigation", "360x800")
        cdp.set_viewport(1280, 800)

        cdp.goto(BASE + "/konto/bestellungen/", wait_text="Sammelbestellungen")
        shot(cdp, "17-sammelbestellungen.png", "/konto/bestellungen/", "mitglied",
             "Sammelbestellungen mit offener Kampagne Winterbehandlung 2026/2027 – Ameisensäure", "1280x800")
        campaign_path = "/konto/bestellungen/kampagne/" + ids["campaign_acid"] + "/"
        cdp.goto(BASE + campaign_path, wait_text="Bestehende Bestellung")
        shot(cdp, "18-sammelbestellung-detail.png", campaign_path, "mitglied",
             "Kampagnendetail mit Bestellfenster, bestehender Bestellung und Produktübersicht", "1280x800")
        cdp.goto(BASE + "/konto/bestellungen/meine/", wait_text="Meine Bestellungen")
        shot(cdp, "19-meine-bestellungen.png", "/konto/bestellungen/meine/", "mitglied",
             "Meine Bestellungen mit einer verbindlichen Beispielbestellung und Fälligkeit", "1280x800")
        order_path = "/konto/bestellungen/bestellung/" + ids["order_maja"] + "/"
        cdp.goto(BASE + order_path, wait_text="Bestellstatus")
        shot(cdp, "20-bestelldetail.png", order_path, "mitglied",
             "Bestelldetail mit Status, Abholung, Betrag, Fälligkeit, Positionen und Verlauf", "1280x800")

        # Additional normal-member functions.
        cdp.goto(BASE + "/verwaltung/termine/", wait_text="Termine")
        shot(cdp, "21-termine.png", "/verwaltung/termine/", "mitglied",
             "Terminübersicht im Mitgliederbereich mit veröffentlichten Terminen", "1280x800")
        event_path = "/verwaltung/termine/" + ids["event_member"] + "/"
        cdp.goto(BASE + event_path, wait_text="Meine Teilnahme")
        shot(cdp, "22-termindetail.png", event_path, "mitglied",
             "Termindetail mit „Meine Teilnahme“ und bestätigten Teilnehmenden", "1280x800")
        cdp.goto(BASE + "/konto/voelker/", wait_text="Jahresmeldungen")
        shot(cdp, "23-meine-jahresmeldungen.png", "/konto/voelker/", "mitglied",
             "Jahresmeldungen mit Meldejahr, Stichtag und gemeldeter Völkerzahl", "1280x800")
        cdp.goto(BASE + "/konto/beitraege/", wait_text="Meine Beiträge")
        shot(cdp, "24-meine-beitraege.png", "/konto/beitraege/", "mitglied",
             "Meine Beiträge mit Kennzahlen und Forderungsübersicht", "1280x800")
        cdp.goto(BASE + "/interne-nachrichten/", wait_text="Hinweis zur Winterbehandlung")
        shot(cdp, "25-nachrichten.png", "/interne-nachrichten/", "mitglied",
             "Interne Nachrichten des Vereins im Mitgliederbereich", "1280x800")
        cdp.goto(BASE + "/konto/dokumente/meine/", wait_text="Mitgliedsbescheinigung")
        shot(cdp, "26-meine-dokumente.png", "/konto/dokumente/meine/", "mitglied",
             "Meine Dokumente mit persönlichem PDF-Dokument und Download", "1280x800")
        cdp.goto(BASE + "/konto/dokumente/verein/", wait_text="Protokoll der Vorstandssitzung")
        shot(cdp, "27-vereinsdokumente.png", "/konto/dokumente/verein/", "mitglied",
             "Vereinsdokumente mit freigegebenem PDF-Dokument", "1280x800")

        # Function PDFs: equipment management (Gerätewart Alexander).
        login(cdp, credentials, "alexander", "alexander.weise@example.invalid")
        cdp.goto(BASE + "/verwaltung/geraete/", wait_text="Geräteverwaltung")
        shot(cdp, "28-geraeteverwaltung.png", "/verwaltung/geraete/", "geraetewart",
             "Geräteverwaltung mit Übersicht, Reservierungen und Ausleihen", "1280x800")
        cdp.goto(BASE + "/verwaltung/geraete/typen/")
        shot(cdp, "46-geraetetypen.png", "/verwaltung/geraete/typen/", "geraetewart",
             "Liste der Gerätetypen mit Anlage- und Bearbeitungszugang", "1280x800")
        cdp.goto(BASE + "/verwaltung/geraete/typen/anlegen/")
        shot(cdp, "47-geraetetyp-anlegen.png", "/verwaltung/geraete/typen/anlegen/", "geraetewart",
             "Formular zum Anlegen eines Gerätetyps", "1280x800")
        cdp.goto(BASE + "/verwaltung/geraete/geraete/")
        shot(cdp, "48-geraete-liste.png", "/verwaltung/geraete/geraete/", "geraetewart",
             "Liste der einzelnen Geräte mit Status und Bearbeitungszugang", "1280x800")
        cdp.goto(BASE + "/verwaltung/geraete/geraete/anlegen/")
        shot(cdp, "49-geraet-anlegen.png", "/verwaltung/geraete/geraete/anlegen/", "geraetewart",
             "Formular zum Anlegen eines Geräts", "1280x800")
        admin_asset_path = "/verwaltung/geraete/geraete/" + ids["asset_honey_extractor"] + "/"
        cdp.goto(BASE + admin_asset_path)
        shot(cdp, "50-geraetedetail-verwaltung.png", admin_asset_path, "geraetewart",
             "Gerätedetail mit Status, Stammdaten und Änderungsprotokoll", "1280x800")
        cdp.goto(BASE + "/verwaltung/geraete/reservierungen/")
        shot(cdp, "51-reservierungsliste.png", "/verwaltung/geraete/reservierungen/", "geraetewart",
             "Reservierungsliste mit offenen Anfragen und Entscheidungszugängen", "1280x800")
        admin_res_path = "/verwaltung/geraete/reservierung/" + ids["reservation_maja"] + "/"
        cdp.goto(BASE + admin_res_path)
        shot(cdp, "52-reservierungsdetail-verwaltung.png", admin_res_path, "geraetewart",
             "Reservierungsdetail mit Bestätigungs- und Stornierungsaktionen", "1280x800")
        cdp.goto(BASE + "/verwaltung/geraete/ausleihen/")
        shot(cdp, "53-ausleihliste.png", "/verwaltung/geraete/ausleihen/", "geraetewart",
             "Ausleihliste mit aktiven und überfälligen Ausleihen", "1280x800")
        cdp.goto(BASE + "/verwaltung/geraete/ausleihen/ausgeben/")
        shot(cdp, "54-geraet-ausgeben.png", "/verwaltung/geraete/ausleihen/ausgeben/", "geraetewart",
             "Formular „Gerät ausgeben“ mit Mitgliedssuche und Ausgabedaten", "1280x800")
        admin_loan_path = "/verwaltung/geraete/ausleihen/" + ids["loan_maja"] + "/"
        cdp.goto(BASE + admin_loan_path)
        shot(cdp, "55-ausleihdetail-verwaltung.png", admin_loan_path, "geraetewart",
             "Ausleihdetail mit Rückgabe- und Verlängerungsaktionen", "1280x800")
        cdp.goto(BASE + "/verwaltung/geraete/einstellungen/")
        shot(cdp, "56-erinnerungseinstellungen.png", "/verwaltung/geraete/einstellungen/", "geraetewart",
             "Erinnerungseinstellungen für Geräteausleihen", "1280x800")

        # Collective orders management (Bestellverwaltung Ben).
        login(cdp, credentials, "ben", "ben.sonnenblume@example.invalid")
        cdp.goto(BASE + "/verwaltung/bestellungen/", wait_text="Bestellverwaltung")
        shot(cdp, "29-sammelbestellungen-verwaltung.png", "/verwaltung/bestellungen/", "bestellverwaltung",
             "Bestellverwaltung mit Katalog, Kampagnen und Handlungsbedarf", "1280x800")
        admin_campaign_path = "/verwaltung/bestellungen/kampagnen/" + ids["campaign_acid"] + "/"
        cdp.goto(BASE + admin_campaign_path, wait_text="Kampagnenstatus")
        shot(cdp, "30-sammelbestellung-kampagne.png", admin_campaign_path, "bestellverwaltung",
             "Kampagnendetail mit Status, Aktionen und Produkten", "1280x800")
        cdp.goto(BASE + "/verwaltung/bestellungen/katalog/product/")
        shot(cdp, "57-katalog-produkte.png", "/verwaltung/bestellungen/katalog/product/", "bestellverwaltung",
             "Produktliste im Katalog der Sammelbestellungen", "1280x800")
        cdp.goto(BASE + "/verwaltung/bestellungen/katalog/product/anlegen/")
        shot(cdp, "58-katalog-produkt-anlegen.png", "/verwaltung/bestellungen/katalog/product/anlegen/", "bestellverwaltung",
             "Formular zum Anlegen eines Katalogprodukts", "1280x800")
        cdp.goto(BASE + "/verwaltung/bestellungen/kampagnen/")
        shot(cdp, "59-kampagnen-liste.png", "/verwaltung/bestellungen/kampagnen/", "bestellverwaltung",
             "Liste der Bestellkampagnen mit Anlage- und Filterzugang", "1280x800")
        cdp.goto(BASE + "/verwaltung/bestellungen/kampagnen/anlegen/")
        shot(cdp, "60-kampagne-anlegen.png", "/verwaltung/bestellungen/kampagnen/anlegen/", "bestellverwaltung",
             "Formular zum Anlegen einer Bestellkampagne", "1280x800")
        cdp.goto(BASE + "/verwaltung/bestellungen/kampagnen/" + ids["campaign_draft"] + "/produkte/anlegen/")
        shot(cdp, "61-kampagnenprodukt-anlegen.png", "/verwaltung/bestellungen/kampagnen/…/produkte/anlegen/", "bestellverwaltung",
             "Formular zum Hinzufügen eines Produkts mit Preis und Mengen zur Kampagne", "1280x800")
        cdp.goto(BASE + "/verwaltung/bestellungen/bestellungen/")
        shot(cdp, "62-bestellungen-liste.png", "/verwaltung/bestellungen/bestellungen/", "bestellverwaltung",
             "Bestellliste mit Filtern und Bestellstatus", "1280x800")
        admin_order_path = "/verwaltung/bestellungen/bestellung/" + ids["order_maja"] + "/"
        cdp.goto(BASE + admin_order_path)
        shot(cdp, "63-bestellung-detail-admin.png", admin_order_path, "bestellverwaltung",
             "Bestelldetail in der Verwaltung mit Positionen, Status und Aktionen", "1280x800")
        cdp.goto(BASE + "/verwaltung/bestellungen/bestellungen/erfassen/")
        shot(cdp, "64-offline-bestellung.png", "/verwaltung/bestellungen/bestellungen/erfassen/", "bestellverwaltung",
             "Offline-Bestellung für ein Mitglied erfassen", "1280x800")
        cdp.goto(BASE + "/verwaltung/bestellungen/auswertung/")
        shot(cdp, "65-mengenauswertung.png", "/verwaltung/bestellungen/auswertung/", "bestellverwaltung",
             "Mengenauswertung über Bestellungen mit CSV-Export", "1280x800")
        cdp.goto(BASE + "/verwaltung/bestellungen/abwicklung/")
        shot(cdp, "66-bestellabwicklung.png", "/verwaltung/bestellungen/abwicklung/", "bestellverwaltung",
             "Bestellabwicklung mit Lieferantenbestellungen und Abholmitteilungen", "1280x800")

        # Editorial system (Redaktion Fred).
        login(cdp, credentials, "fred", "fred.wiesenblume@example.invalid")
        cdp.goto(BASE + "/verwaltung/webseite/", wait_text="Seiteninhalte")
        shot(cdp, "31-redaktion-seiten.png", "/verwaltung/webseite/", "redaktion",
             "Seiteninhalte mit Seitenliste und Bearbeitungszugängen", "1280x800")
        cdp.goto(BASE + "/verwaltung/webseite/about/", wait_text="Entwurf speichern")
        cdp.scroll_to(".rich-editor")
        shot(cdp, "32-wysiwyg-editor.png", "/verwaltung/webseite/about/", "redaktion",
             "WYSIWYG-Editor mit Formatierungsleiste, Schreibfläche und Einfügewerkzeugen", "1280x800")
        cdp.scroll_to("#publication-status")
        shot(cdp, "67-veroeffentlichungsstatus.png", "/verwaltung/webseite/about/", "redaktion",
             "Veröffentlichungsstatus, Vorschau und Veröffentlichungsaktionen einer Seite", "1280x800")
        cdp.goto(BASE + "/verwaltung/nachrichten/", wait_text="Nachrichten verwalten")
        shot(cdp, "33-redaktion-nachrichten.png", "/verwaltung/nachrichten/", "redaktion",
             "Nachrichtenverwaltung mit Suche, Liste und Anlage neuer Nachrichten", "1280x800")
        if ids.get("news_internal"):
            news_path = "/verwaltung/webseite/" + ids["news_internal"] + "/"
            cdp.goto(BASE + news_path, wait_text="Entwurf speichern")
            cdp.scroll_to(".rich-editor")
            shot(cdp, "68-nachricht-editor.png", "/verwaltung/webseite/…/", "redaktion",
                 "WYSIWYG-Editor für eine Nachricht mit Zielgruppe und Sichtbarkeit", "1280x800")

        # Events management (Schriftführerin Thekla).
        login(cdp, credentials, "thekla", "thekla.klug@example.invalid")
        cdp.goto(BASE + "/verwaltung/termine/", wait_text="Termine")
        shot(cdp, "34-terminverwaltung.png", "/verwaltung/termine/", "terminverwaltung",
             "Terminverwaltung mit Übersicht und Anlage von Terminen", "1280x800")
        cdp.goto(BASE + "/verwaltung/termine/anlegen/", wait_text="Termin anlegen")
        shot(cdp, "35-termin-anlegen.png", "/verwaltung/termine/anlegen/", "terminverwaltung",
             "Formular zum Anlegen eines Termins", "1280x800")
        manager_event_path = "/verwaltung/termine/" + ids["event_member"] + "/"
        cdp.goto(BASE + manager_event_path)
        shot(cdp, "69-termindetail-verwaltung.png", manager_event_path, "terminverwaltung",
             "Termindetail in der Verwaltung mit Veröffentlichung, Erinnerung und Teilnahmeplätzen", "1280x800")
        cdp.scroll_to_text("Anmeldungen verwalten")
        shot(cdp, "100-termin-anmeldungen.png", manager_event_path, "terminverwaltung",
             "Anmeldungen und Gäste im Termindetail verwalten", "1280x800")
        cdp.goto(BASE + "/verwaltung/termine/anlegen/serie/")
        shot(cdp, "70-terminserie-anlegen.png", "/verwaltung/termine/anlegen/serie/", "terminverwaltung",
             "Formular zum Anlegen einer Terminserie", "1280x800")
        cdp.goto(BASE + "/verwaltung/termine/zustellung/")
        shot(cdp, "71-termin-zustellung.png", "/verwaltung/termine/zustellung/", "terminverwaltung",
             "Manuelle Terminbenachrichtigungen und Zustellnachweise", "1280x800")

        # Member administration (Mitgliederverwaltung Beatrice).
        login(cdp, credentials, "beatrice", "beatrice.linde@example.invalid")
        cdp.goto(BASE + "/verwaltung/mitglieder/", wait_text="Mitglieder")
        shot(cdp, "36-mitgliederverwaltung.png", "/verwaltung/mitglieder/", "mitgliederverwaltung",
             "Mitgliederliste mit Suche und Filtern", "1280x800")
        member_path = "/verwaltung/mitglieder/" + ids["member_maja"] + "/"
        cdp.goto(BASE + member_path, wait_text="Maja Sonnenschein")
        shot(cdp, "37-mitglied-detail.png", member_path, "mitgliederverwaltung",
             "Mitgliedsdetail mit Mitgliedschaft, Konto und Aktionen", "1280x800")
        cdp.goto(BASE + "/verwaltung/mitglieder/aufnehmen/")
        shot(cdp, "72-mitglied-aufnehmen.png", "/verwaltung/mitglieder/aufnehmen/", "mitgliederverwaltung",
             "Formular für die dokumentierte manuelle Mitgliedsaufnahme", "1280x800")
        cdp.goto(BASE + "/verwaltung/mitgliedsantraege/")
        shot(cdp, "73-mitgliedsantraege.png", "/verwaltung/mitgliedsantraege/", "mitgliederverwaltung",
             "Übersicht der Mitgliedsanträge mit Entscheidungszugang", "1280x800")
        cdp.goto(BASE + "/verwaltung/mitglieder/aenderungswuensche/")
        shot(cdp, "74-aenderungswuensche.png", "/verwaltung/mitglieder/aenderungswuensche/", "mitgliederverwaltung",
             "Übersicht der Änderungswünsche zu Mitgliedsdaten", "1280x800")
        cdp.goto(BASE + "/verwaltung/mitgliedschaftstypen/")
        shot(cdp, "75-mitgliedschaftstypen.png", "/verwaltung/mitgliedschaftstypen/", "mitgliederverwaltung",
             "Übersicht der Mitgliedschaftstypen mit Regeln und Status", "1280x800")
        cdp.goto(BASE + "/verwaltung/mitgliedschaftstypen/ORDINARY/")
        shot(cdp, "76-mitgliedschaftstyp-detail.png", "/verwaltung/mitgliedschaftstypen/ORDINARY/", "mitgliederverwaltung",
             "Mitgliedschaftstyp mit Stammdaten, Regeln und Gültigkeitsverlauf", "1280x800")
        cdp.goto(BASE + "/verwaltung/mitglieder/import/")
        shot(cdp, "77-mitglied-import.png", "/verwaltung/mitglieder/import/", "mitgliederverwaltung",
             "CSV-Import mit Vorschau und Bestätigung", "1280x800")
        cdp.goto(BASE + "/verwaltung/mitglieder/export/")
        shot(cdp, "78-mitglied-export.png", "/verwaltung/mitglieder/export/", "mitgliederverwaltung",
             "Mitgliederexport mit Spalten- und Filterauswahl", "1280x800")
        cdp.goto(BASE + "/verwaltung/mitglieder/" + ids["member_maja"] + "/lebenszyklus/")
        shot(cdp, "79-lebenszyklus.png", "/verwaltung/mitglieder/…/lebenszyklus/", "mitgliederverwaltung",
             "Mitgliedschaftslebenszyklus mit dokumentierten Vorgängen", "1280x800")

        # Roles and permissions (Recovery-Administration Kassandra).
        login(cdp, credentials, "kassandra", "kassandra.system@example.invalid")
        cdp.goto(BASE + "/konto/rollen/", wait_text="Rollen und Berechtigungen")
        shot(cdp, "38-rollen-rechte.png", "/konto/rollen/", "recovery-administration",
             "Rollen und Berechtigungen mit Rollenvorlagen, Zuordnungen und Delegation", "1280x800")
        cdp.goto(BASE + "/konto/rollen/neu/")
        shot(cdp, "81-rolle-anlegen.png", "/konto/rollen/neu/", "recovery-administration",
             "Formular zum Anlegen oder Bearbeiten einer Rolle", "1280x800")
        cdp.goto(BASE + "/konto/rollen/zuweisen/")
        shot(cdp, "82-rechte-zuweisen.png", "/konto/rollen/zuweisen/", "recovery-administration",
             "Rollen oder Einzelrechte einem Konto zuweisen", "1280x800")
        cdp.goto(BASE + "/konto/rollen/grundrolle/")
        shot(cdp, "83-grundrolle.png", "/konto/rollen/grundrolle/", "recovery-administration",
             "Automatische Grundrolle konfigurieren", "1280x800")
        cdp.goto(BASE + "/konto/rollen/delegieren/")
        shot(cdp, "84-verwaltungsdelegation.png", "/konto/rollen/delegieren/", "recovery-administration",
             "Verwaltungsdelegation für ein Konto festlegen", "1280x800")
        if ids.get("member_maja_user"):
            account_path = "/konto/rollen/konto/" + ids["member_maja_user"] + "/"
            cdp.goto(BASE + account_path)
            shot(cdp, "85-konto-rechte.png", account_path, "recovery-administration",
                 "Rechteübersicht eines Mitgliedskontos mit Zuordnungen und Widerruf", "1280x800")

        # Finances and fees (Kassenwart Puck).
        login(cdp, credentials, "puck", "puck.munter@example.invalid")
        cdp.goto(BASE + "/verwaltung/finanzen/", wait_text="Finanzen")
        shot(cdp, "39-finanzen.png", "/verwaltung/finanzen/", "finanzverwaltung",
             "Finanzübersicht mit Zahlungserfassung, Kasse, Prüfung und Export", "1280x800")
        cdp.goto(BASE + "/verwaltung/beitraege/", wait_text="Beitragsverwaltung")
        shot(cdp, "40-beitraege.png", "/verwaltung/beitraege/", "finanzverwaltung",
             "Beitragsverwaltung mit Jahrestarifen und Beitragskatalog", "1280x800")
        fee_path = "/verwaltung/beitraege/" + ids["fee_schedule"] + "/"
        cdp.goto(BASE + fee_path)
        shot(cdp, "86-jahrestarif.png", fee_path, "finanzverwaltung",
             "Jahrestarif mit Tarifpositionen, Matrix und Freigabe", "1280x800")
        cdp.goto(BASE + "/verwaltung/beitraege/katalog/item/")
        shot(cdp, "87-beitragskatalog.png", "/verwaltung/beitraege/katalog/item/", "finanzverwaltung",
             "Beitragskatalog mit Beitragsarten und Pflege", "1280x800")
        cdp.goto(BASE + "/verwaltung/finanzen/erfassen/")
        shot(cdp, "88-zahlung-erfassen.png", "/verwaltung/finanzen/erfassen/", "finanzverwaltung",
             "Auswahl für die Erfassung einer Zahlung oder Spende", "1280x800")
        cdp.goto(BASE + "/verwaltung/finanzen/kasse/")
        shot(cdp, "89-kasse.png", "/verwaltung/finanzen/kasse/", "finanzverwaltung",
             "Kasse und Kassenbuch mit Kassenkonten und Belegen", "1280x800")
        cdp.goto(BASE + "/verwaltung/finanzen/pruefung/")
        shot(cdp, "90-kassenpruefung.png", "/verwaltung/finanzen/pruefung/", "finanzverwaltung",
             "Kassenprüfung mit schreibgeschütztem Überblick", "1280x800")
        cdp.goto(BASE + "/verwaltung/finanzen/zahlungserinnerungen/")
        shot(cdp, "91-zahlungserinnerungen.png", "/verwaltung/finanzen/zahlungserinnerungen/", "finanzverwaltung",
             "Zahlungserinnerungen und offene Forderungen", "1280x800")
        cdp.goto(BASE + "/verwaltung/finanzen/beitragszahlungen/")
        shot(cdp, "92-beitragszahlungen.png", "/verwaltung/finanzen/beitragszahlungen/", "finanzverwaltung",
             "Beitragszahlungen und Zahlungsregeln", "1280x800")
        cdp.goto(BASE + "/verwaltung/finanzen/verbandsabgaben/")
        shot(cdp, "93-verbandsabgaben.png", "/verwaltung/finanzen/verbandsabgaben/", "finanzverwaltung",
             "Verbandsabgaben und Meldungen je Jahr", "1280x800")

        # Club appearance (Vorsitzender Flip).
        login(cdp, credentials, "flip", "flip.flink@example.invalid")
        cdp.goto(BASE + "/verwaltung/webseite/vereinsidentitaet/", wait_text="Vereinsidentität")
        shot(cdp, "41-vereinsidentitaet.png", "/verwaltung/webseite/vereinsidentitaet/", "vereinsauftritt",
             "Vereinsidentität mit Name, Untertitel, Bildplätzen und Bildbibliothek", "1280x800")
        cdp.goto(BASE + "/verwaltung/webseite/theme/")
        shot(cdp, "94-design-theme.png", "/verwaltung/webseite/theme/", "vereinsauftritt",
             "Designvorlage mit Farben, Schriften, Startseitenreihenfolge und Navigation", "1280x800")
        cdp.goto(BASE + "/verwaltung/webseite/kontakteinstellungen/")
        shot(cdp, "95-kontakteinstellungen.png", "/verwaltung/webseite/kontakteinstellungen/", "vereinsauftritt",
             "Kontakteinstellungen für das öffentliche Kontaktformular", "1280x800")
        cdp.goto(BASE + "/konto/dokumente/verwaltung/", wait_text="Dokument")
        shot(cdp, "42-dokumente-verwaltung.png", "/konto/dokumente/verwaltung/", "dokumentverwaltung",
             "Dokumentverwaltung mit Suche, Zuordnung und Freigabestatus", "1280x800")
        cdp.goto(BASE + "/konto/dokumente/verwaltung/anlegen/")
        shot(cdp, "96-dokument-anlegen.png", "/konto/dokumente/verwaltung/anlegen/", "dokumentverwaltung",
             "Formular zum Anlegen eines Vereinsdokuments", "1280x800")
        if ids.get("doc_shared"):
            doc_path = "/konto/dokumente/verwaltung/" + ids["doc_shared"] + "/"
            cdp.goto(BASE + doc_path)
            shot(cdp, "97-dokument-detail.png", doc_path, "dokumentverwaltung",
                 "Dokumentdetail mit Versionen, Freigabe, Widerruf und Verlauf", "1280x800")

        # Circulars (Redaktion Fred).
        login(cdp, credentials, "fred", "fred.wiesenblume@example.invalid")
        cdp.goto(BASE + "/verwaltung/rundschreiben/", wait_text="Rundschreiben")
        shot(cdp, "43-rundschreiben.png", "/verwaltung/rundschreiben/", "rundschreiben",
             "Rundschreiben-Verwaltung mit Übersicht und Anlage", "1280x800")
        cdp.goto(BASE + "/verwaltung/rundschreiben/neu/")
        shot(cdp, "98-rundschreiben-neu.png", "/verwaltung/rundschreiben/neu/", "rundschreiben",
             "Formular für ein neues Rundschreiben mit Betreff und Inhalt", "1280x800")

        # Annual cycle and colony reporting (Kassenwart Puck, finance/view rights).
        login(cdp, credentials, "puck", "puck.munter@example.invalid")
        cdp.goto(BASE + "/verwaltung/jahresablauf/", wait_text="Jahresablauf")
        shot(cdp, "44-jahresablauf.png", "/verwaltung/jahresablauf/", "jahresablauf",
             "Jahresablauf mit Jahresvorlagen, Versionen und Prozessen", "1280x800")
        cdp.goto(BASE + "/verwaltung/jahresablauf/neu/")
        shot(cdp, "99-jahresvorlage-neu.png", "/verwaltung/jahresablauf/neu/", "jahresablauf",
             "Formular zum Anlegen einer neuen Jahresvorlage", "1280x800")
        cdp.goto(BASE + "/verwaltung/mitglieder/voelker/")
        shot(cdp, "45-voelkermeldungen.png", "/verwaltung/mitglieder/voelker/", "jahresablauf",
             "Völkermeldungen mit Meldejahr, Kennzahlen und Filterung", "1280x800")
    finally:
        cdp.close()

    git_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, check=True, capture_output=True, text=True,
    ).stdout.strip()
    dirty = bool(subprocess.run(
        ["git", "status", "--porcelain"], cwd=ROOT, check=True, capture_output=True, text=True,
    ).stdout.strip())
    manifest_path.write_text(manifest_text(entries, git_sha, dirty), encoding="utf-8")
    print(f"Captured {len(entries)} screenshots into {out_dir}")

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    args = parser.parse_args()
    try:
        capture(args.output, args.manifest)
    except (OSError, RuntimeError, TimeoutError, subprocess.CalledProcessError) as error:
        print(f"Screenshot capture failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
