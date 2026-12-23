"""Tests for production backup encryption and atomic state helpers."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CRYPTO = ROOT / "deploy" / "production" / "backup_crypto.py"
STATE = ROOT / "deploy" / "production" / "state_tool.py"


def run_tool(script: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script), *arguments],
        capture_output=True,
        text=True,
    )


class BackupCryptoTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.root = Path(self.work.name)
        self.passphrase = self.root / "passphrase"
        self.passphrase.write_text("synthetic-test-passphrase-0123456789\n", encoding="utf-8")
        os.chmod(self.passphrase, 0o600)
        self.plain = self.root / "plain.tar.gz"
        self.plain.write_bytes(b"synthetic backup payload " * 1000)
        self.encrypted = self.root / "backup.enc"
        self.manifest = self.root / "manifest.json"
        self.decrypted = self.root / "decrypted.tar.gz"

    def tearDown(self):
        self.work.cleanup()

    def encrypt(self, passphrase: Path | None = None) -> subprocess.CompletedProcess[str]:
        return run_tool(
            CRYPTO, "encrypt",
            "--passphrase-file", str(passphrase or self.passphrase),
            "--input", str(self.plain),
            "--output", str(self.encrypted),
            "--manifest", str(self.manifest),
        )

    def test_encrypt_verify_decrypt_and_manifest(self):
        self.assertEqual(self.encrypt().returncode, 0)
        manifest = json.loads(self.manifest.read_text(encoding="utf-8"))
        self.assertEqual(manifest["format"], "imkerverein-backup-v1")
        self.assertNotIn("synthetic backup payload", self.encrypted.read_bytes().decode("latin-1"))
        verified = run_tool(
            CRYPTO, "verify",
            "--passphrase-file", str(self.passphrase),
            "--input", str(self.encrypted),
            "--manifest", str(self.manifest),
        )
        self.assertEqual(verified.returncode, 0, verified.stderr)
        decrypted = run_tool(
            CRYPTO, "decrypt",
            "--passphrase-file", str(self.passphrase),
            "--input", str(self.encrypted),
            "--manifest", str(self.manifest),
            "--output", str(self.decrypted),
        )
        self.assertEqual(decrypted.returncode, 0, decrypted.stderr)
        self.assertEqual(self.decrypted.read_bytes(), self.plain.read_bytes())

    def test_wrong_passphrase_and_tampering_fail(self):
        self.assertEqual(self.encrypt().returncode, 0)
        wrong = self.root / "wrong"
        wrong.write_text("another-synthetic-passphrase-0123456789\n", encoding="utf-8")
        os.chmod(wrong, 0o600)
        result = run_tool(
            CRYPTO, "decrypt",
            "--passphrase-file", str(wrong),
            "--input", str(self.encrypted),
            "--manifest", str(self.manifest),
            "--output", str(self.decrypted),
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.decrypted.exists())
        data = bytearray(self.encrypted.read_bytes())
        data[-1] ^= 0xFF
        self.encrypted.write_bytes(bytes(data))
        verify = run_tool(
            CRYPTO, "verify",
            "--passphrase-file", str(self.passphrase),
            "--input", str(self.encrypted),
            "--manifest", str(self.manifest),
        )
        self.assertNotEqual(verify.returncode, 0)
        self.assertIn("authentication failed", verify.stderr)

    def test_permissions_and_manifest_validation_fail_closed(self):
        os.chmod(self.passphrase, 0o644)
        result = self.encrypt()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("must not be accessible", result.stderr)
        os.chmod(self.passphrase, 0o600)
        self.assertEqual(self.encrypt().returncode, 0)
        manifest = json.loads(self.manifest.read_text(encoding="utf-8"))
        manifest["iterations"] = 1000
        self.manifest.write_text(json.dumps(manifest), encoding="utf-8")
        verify = run_tool(
            CRYPTO, "verify",
            "--passphrase-file", str(self.passphrase),
            "--input", str(self.encrypted),
            "--manifest", str(self.manifest),
        )
        self.assertNotEqual(verify.returncode, 0)
        self.assertIn("iterations", verify.stderr)


class StateToolTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.root = Path(self.work.name)
        self.migrations = self.root / "migrations.txt"
        self.migrations.write_text("accounts.0001\nmembers.0002\n", encoding="utf-8")
        self.release = self.root / "release.json"

    def tearDown(self):
        self.work.cleanup()

    def test_release_roundtrip_and_migration_match(self):
        result = run_tool(
            STATE, "write-release",
            "--output", str(self.release),
            "--instance-id", "instance-test",
            "--app", "ghcr.io/derbunman/imkerverein@sha256:" + "a" * 64,
            "--postgres", "ghcr.io/derbunman/imkerverein-postgres@sha256:" + "b" * 64,
            "--caddy", "ghcr.io/derbunman/imkerverein-caddy@sha256:" + "c" * 64,
            "--migrations-file", str(self.migrations),
            "--backup-dir", "/tmp/synthetic-backup",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        read = run_tool(STATE, "read-field", "--file", str(self.release), "--field", "images.app")
        self.assertEqual(read.returncode, 0)
        self.assertTrue(read.stdout.strip().startswith("ghcr.io/derbunman/imkerverein@sha256:"))
        match = run_tool(
            STATE, "migrations-match",
            "--release-file", str(self.release),
            "--migrations-file", str(self.migrations),
        )
        self.assertEqual(match.returncode, 0)
        changed = self.root / "changed.txt"
        changed.write_text("accounts.0001\nmembers.0002\nextra.0003\n", encoding="utf-8")
        mismatch = run_tool(
            STATE, "migrations-match",
            "--release-file", str(self.release),
            "--migrations-file", str(changed),
        )
        self.assertNotEqual(mismatch.returncode, 0)

    def test_env_image_update_preserves_other_lines_and_mode(self):
        env_file = self.root / ".env.production"
        env_file.write_text(
            "# synthetic\nDOMAIN=example.invalid\nAPP_IMAGE=old-app\n"
            "POSTGRES_IMAGE=old-postgres\nCADDY_IMAGE=old-caddy\n"
            "DJANGO_SECRET_KEY=unchanged\n",
            encoding="utf-8",
        )
        os.chmod(env_file, 0o600)
        result = run_tool(
            STATE, "update-env-images",
            "--env-file", str(env_file),
            "--app", "new-app", "--postgres", "new-postgres", "--caddy", "new-caddy",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(env_file.stat().st_mode & 0o777, 0o600)
        text = env_file.read_text(encoding="utf-8")
        self.assertIn("APP_IMAGE=new-app\n", text)
        self.assertIn("POSTGRES_IMAGE=new-postgres\n", text)
        self.assertIn("CADDY_IMAGE=new-caddy\n", text)
        self.assertIn("DJANGO_SECRET_KEY=unchanged\n", text)
        self.assertNotIn("old-app", text)


if __name__ == "__main__":
    unittest.main()
