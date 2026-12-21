"""Static and disposable-runtime checks for Caddy search-query redaction."""
import os
import shutil
import socket
import subprocess
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
CONFIGS = (ROOT / "deploy/ci/Caddyfile", ROOT / "deploy/caddy/Caddyfile")
MARK_SEARCH = "SyntheticMarkSearch125"
MARK_SUPPLIER = "SyntheticMarkSupplier125"
MARK_REFERRER = "SyntheticMarkReferrer125"
MARK_REFERRER_PATH = "SyntheticMarkReferrerPath125"
MARK_INVITE_PATH = "SyntheticMarkInvitePath125"
MARK_RESET_UID = "SyntheticMarkResetUid125"
MARK_RESET_PATH = "SyntheticMarkResetPath125"
MARK_FEED_PATH = "SyntheticMarkFeedPath125"
MARK_APPLICATION_PATH = "SyntheticMarkApplicationPath125"
MARK_EMAIL_CHANGE_PATH = "SyntheticMarkEmailChangePath125"


def docker(*args, **kwargs):
    return subprocess.run(
        ["docker", "--context", "default", *args],
        check=True, capture_output=True, text=True, timeout=20, **kwargs,
    )


def available_caddy_image():
    explicit = os.environ.get("CADDY_TEST_IMAGE", "").strip()
    if explicit:
        return explicit
    if shutil.which("docker") is None:
        return None
    for candidate in ("imkerverein-ci:caddy", "imkerverein-local-check:caddy"):
        result = subprocess.run(
            ["docker", "--context", "default", "image", "inspect", candidate],
            capture_output=True, text=True, timeout=10,
        )
        if result.returncode == 0:
            return candidate
    return None


def free_loopback_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class CaddyLoggingConfigTests(unittest.TestCase):
    def test_both_configs_redact_all_queries_and_sensitive_token_paths(self):
        for path in CONFIGS:
            with self.subTest(path=str(path.relative_to(ROOT))):
                text = path.read_text()
                self.assertIn("format filter", text)
                self.assertEqual(text.count(r'regexp "\?.*$" "?[redacted]"'), 2)
                for prefix in (
                    "request>uri", "request>headers>Referer",
                ):
                    for pattern in (
                        "(/konto/einladung/link/)[^/?#]+",
                        "(/konto/email-aendern/link/)[^/?#]+",
                        "(/konto/passwort-zuruecksetzen/)[^/?#]+/[^/?#]+",
                        "(/mitglied-werden/link/)[^/?#]+",
                        "(/termine/abo/)[^/?#]+",
                    ):
                        self.assertIn(f'{prefix} regexp "{pattern}"', text)
                self.assertIn("wrap json", text)

    def test_502_error_log_redacts_queries_referrer_and_token_paths(self):
        image = available_caddy_image()
        if image is None:
            self.skipTest("Caddy test image not available")
        if shutil.which("docker") is None:
            self.skipTest("Docker not available")
        port = free_loopback_port()
        name = f"caddy-log-redaction-{uuid4().hex[:12]}"
        started = False
        try:
            docker(
                "run", "-d", "--name", name, "-p", f"127.0.0.1:{port}:8080",
                "--add-host", "app:127.0.0.1",
                "-v", f"{ROOT / 'deploy/ci/Caddyfile'}:/etc/caddy/Caddyfile:ro",
                "--entrypoint", "caddy", image, "run", "--config", "/etc/caddy/Caddyfile",
                "--adapter", "caddyfile",
            )
            started = True
            requests = (
                (
                    f"http://127.0.0.1:{port}/konto/einladung/link/{MARK_INVITE_PATH}/"
                    f"?q={MARK_SEARCH}&supplier={MARK_SUPPLIER}",
                    f"http://example.invalid/konto/einladung/link/{MARK_REFERRER_PATH}/"
                    f"?supplier={MARK_REFERRER}&other=REFERRER_OTHER_MARKER",
                ),
                (
                    f"http://127.0.0.1:{port}/konto/passwort-zuruecksetzen/"
                    f"{MARK_RESET_UID}/{MARK_RESET_PATH}/?foo=RESET_QUERY_MARKER",
                    None,
                ),
                (
                    f"http://127.0.0.1:{port}/termine/abo/{MARK_FEED_PATH}/?supplier=FEED_QUERY_MARKER",
                    None,
                ),
                (
                    f"http://127.0.0.1:{port}/mitglied-werden/link/"
                    f"{MARK_APPLICATION_PATH}/?x=APPLICATION_QUERY_MARKER",
                    None,
                ),
                (
                    f"http://127.0.0.1:{port}/konto/email-aendern/link/"
                    f"{MARK_EMAIL_CHANGE_PATH}/?x=EMAIL_QUERY_MARKER",
                    None,
                ),
            )
            statuses = []
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and len(statuses) < len(requests):
                url, referer = requests[len(statuses)]
                headers = {"Referer": referer} if referer else {}
                request = urllib.request.Request(url, headers=headers)
                try:
                    with urllib.request.urlopen(request, timeout=2) as response:
                        statuses.append(response.status)
                except urllib.error.HTTPError as error:
                    statuses.append(error.code)
                    error.close()
                except (urllib.error.URLError, ConnectionError):
                    time.sleep(0.1)
            self.assertEqual(statuses, [502] * len(requests))
            logs = ""
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                logs = docker("logs", name).stdout + docker("logs", name).stderr
                if (
                    "http.log.error" in logs
                    and all(prefix in logs for prefix in (
                        "/konto/einladung/link/", "/konto/passwort-zuruecksetzen/",
                        "/termine/abo/", "/mitglied-werden/link/", "/konto/email-aendern/link/",
                    ))
                ):
                    break
                time.sleep(0.1)
            self.assertIn("http.log.error", logs)
            self.assertIn('"status":502', logs)
            for secret in (
                MARK_SEARCH, MARK_SUPPLIER, MARK_REFERRER, MARK_REFERRER_PATH,
                MARK_INVITE_PATH, MARK_RESET_UID, MARK_RESET_PATH, MARK_FEED_PATH,
                MARK_APPLICATION_PATH, MARK_EMAIL_CHANGE_PATH, "RESET_QUERY_MARKER",
                "FEED_QUERY_MARKER", "APPLICATION_QUERY_MARKER", "EMAIL_QUERY_MARKER",
                "REFERRER_OTHER_MARKER",
            ):
                self.assertNotIn(secret, logs)
            self.assertIn("/konto/einladung/link/[redacted]/?[redacted]", logs)
            self.assertIn("/konto/passwort-zuruecksetzen/[redacted]/?[redacted]", logs)
            self.assertIn("/termine/abo/[redacted]/?[redacted]", logs)
            self.assertIn("/mitglied-werden/link/[redacted]/?[redacted]", logs)
            self.assertIn("/konto/email-aendern/link/[redacted]/?[redacted]", logs)
            self.assertIn("http://example.invalid/konto/einladung/link/[redacted]/?[redacted]", logs)
        finally:
            if started:
                subprocess.run(
                    ["docker", "--context", "default", "rm", "-f", name],
                    capture_output=True, text=True, timeout=20,
                )


if __name__ == "__main__":
    unittest.main()
