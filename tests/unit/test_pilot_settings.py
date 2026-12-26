import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_settings(extra_environment):
    environment = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": str(ROOT / "src"),
        "DJANGO_SETTINGS_MODULE": "config.settings",
        "DJANGO_SECRET_KEY": "synthetic-test-secret-key",
        "DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS": "pilot:" + "a" * 64,
        "PYTHONIOENCODING": "utf-8",
        **extra_environment,
    }
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "import config.settings as s; "
            "print(int(s.PILOT_MAILPIT_ENABLED), int(s.MEMBER_APPLICATIONS_ENABLED))",
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_member_applications_are_only_enabled_with_pilot_mailpit():
    default = load_settings({})
    assert default.returncode == 0, default.stderr
    assert default.stdout.strip() == "0 0"

    pilot = load_settings({
        "IMKERVEREIN_OPERATIONS_ENABLED": "1",
        "IMKERVEREIN_MAILPIT": "1",
        "DJANGO_AUTH_RESET_ORIGIN": "https://pilot.example",
        "DEFAULT_FROM_EMAIL": "pilot@example.invalid",
    })
    assert pilot.returncode == 0, pilot.stderr
    assert pilot.stdout.strip() == "1 1"

    operations_without_mailpit = load_settings({
        "IMKERVEREIN_OPERATIONS_ENABLED": "1",
    })
    assert operations_without_mailpit.returncode == 0, operations_without_mailpit.stderr
    assert operations_without_mailpit.stdout.strip() == "0 0"

    mailpit_without_operations = load_settings({
        "IMKERVEREIN_MAILPIT": "1",
    })
    assert mailpit_without_operations.returncode == 0, mailpit_without_operations.stderr
    assert mailpit_without_operations.stdout.strip() == "0 0"
