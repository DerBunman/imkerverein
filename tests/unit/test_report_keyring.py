import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from config.report_keyring import parse_report_hmac_keys

ROOT = Path(__file__).resolve().parents[2]


def test_report_keyring_parses_active_and_fallback_without_normalizing():
    parsed = parse_report_hmac_keys(f"active:{'a' * 64},previous:{'b' * 64}")

    assert parsed == [("active", b"\xaa" * 32), ("previous", b"\xbb" * 32)]


@pytest.mark.parametrize(
    ("value", "expected_status"),
    [
        (f"active:{'a' * 64},previous:{'b' * 64}", 0),
        (",,,", 1),
        (f"BadID:{'a' * 64}", 1),
        (f"active:{'a' * 64},active:{'b' * 64}", 1),
    ],
)
def test_local_cli_uses_the_same_strict_parser_without_echoing_input(value, expected_status):
    result = subprocess.run(
        [sys.executable, str(ROOT / "src/config/report_keyring.py")],
        input=value, capture_output=True, text=True, check=False,
    )

    assert result.returncode == expected_status
    assert value not in result.stderr


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        ",,,",
        f"active:{'a' * 64},",
        f",active:{'a' * 64}",
        f"active:{'a' * 64},active:{'b' * 64}",
        f"Active:{'a' * 64}",
        f"clé:{'a' * 64}",
        f"active :{'a' * 64}",
        f"active:{'A' * 64}",
        f"active:{'a' * 63}",
        f"active:{'a' * 64}:extra",
    ],
)
def test_report_keyring_rejects_missing_empty_noncanonical_or_duplicate_entries(value):
    with pytest.raises(ValueError):
        parse_report_hmac_keys(value)


def production_settings_startup(keyring=None, *, mode="app", settings_module=True):
    environment = {
        "DJANGO_DEBUG": "0",
        "DJANGO_SECRET_KEY": "synthetic-settings-startup-key",
        "PATH": os.environ.get("PATH", ""),
        "POSTGRES_HOST": "127.0.0.1",
        "POSTGRES_DB": "synthetic_only",
        "POSTGRES_USER": "synthetic_only",
        "POSTGRES_PASSWORD": "synthetic_only",
    }
    if settings_module:
        environment["DJANGO_SETTINGS_MODULE"] = "config.settings"
    if keyring is not None:
        environment["DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS"] = keyring
    if mode == "worker-shell":
        command = ["sh", str(ROOT / "src/notifications/worker.sh")]
    else:
        command = [sys.executable, "src/manage.py", "check"]
    return subprocess.run(
        command,
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    "keyring",
    [
        None,
        "",
        ",,,",
        f"active:{'c' * 64},active:{'d' * 64}",
        f"BadID:{'c' * 64}",
        f"active:{'c' * 64}:extra",
    ],
)
@pytest.mark.parametrize(
    ("mode", "settings_module"),
    [("app", True), ("worker-shell", True), ("worker-shell", False)],
    ids=["app", "worker-rendered-env", "worker-default-settings"],
)
def test_production_django_startup_fails_closed_without_echoing_key_material(
    keyring, mode, settings_module,
):
    result = production_settings_startup(keyring, mode=mode, settings_module=settings_module)

    assert result.returncode != 0
    assert "DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS" in result.stderr
    assert "c" * 64 not in result.stderr
    assert "d" * 64 not in result.stderr
    assert "Mailworker gestartet" not in result.stdout


@pytest.mark.parametrize(
    ("mode", "settings_module"),
    [("app", True), ("app", False), ("worker-preflight", True)],
    ids=["app-rendered-env", "app-default-settings", "worker-preflight"],
)
def test_production_django_startup_accepts_independent_rotation_ring(mode, settings_module):
    result = production_settings_startup(
        f"active:{'a' * 64},previous:{'b' * 64}", mode=mode,
        settings_module=settings_module,
    )
    assert result.returncode == 0, result.stderr


def test_actual_worker_startup_uses_production_environment_without_running_mail_jobs():
    keyring = f"active:{'a' * 64},previous:{'b' * 64}"
    with tempfile.TemporaryDirectory() as temporary:
        stub_dir = Path(temporary)
        (stub_dir / "timeout").write_text("#!/bin/sh\nexit 0\n")
        (stub_dir / "sleep").write_text("#!/bin/sh\nexec /bin/sleep 60\n")
        for stub in (stub_dir / "timeout", stub_dir / "sleep"):
            stub.chmod(0o755)
        environment = {
            "DJANGO_SETTINGS_MODULE": "config.settings",
            "DJANGO_SECRET_KEY": "synthetic-settings-startup-key",
            "DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS": keyring,
            "DJANGO_DEBUG": "0",
            "DJANGO_ALLOWED_HOSTS": "example.invalid,localhost",
            "POSTGRES_HOST": "db",
            "POSTGRES_DB": "synthetic_only",
            "POSTGRES_USER": "synthetic_only",
            "POSTGRES_PASSWORD": "synthetic_only",
            "PATH": f"{temporary}:{os.environ.get('PATH', '')}",
        }
        process = subprocess.Popen(
            ["sh", str(ROOT / "src/notifications/worker.sh")],
            cwd=ROOT, env=environment, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            startup_lines = []
            while line := process.stdout.readline():
                startup_lines.append(line)
                if "Mailworker gestartet (Intervall 60s)." in line:
                    break
            assert startup_lines and "Mailworker gestartet (Intervall 60s)." in startup_lines[-1]
        finally:
            process.terminate()
        stdout, stderr = process.communicate(timeout=5)

    assert process.returncode == 0
    assert "System check identified no issues" in "".join(startup_lines) + stdout
    assert keyring not in stdout + stderr
