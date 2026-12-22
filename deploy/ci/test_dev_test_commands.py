"""Exercise the local test entrypoints without a Docker daemon or persistent data."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SMOKE_FILES = (
    "tests/integration/test_postgresql.py",
    "tests/test_health.py",
    "tests/unit/test_member_export_pdf.py",
)


class DevTestCommands(unittest.TestCase):
    @staticmethod
    def _write_workspace(root):
        (root / "deploy/dev").mkdir(parents=True)
        (root / "src/config").mkdir(parents=True)
        shutil.copyfile(ROOT / "deploy/dev/dev.sh", root / "deploy/dev/dev.sh")
        shutil.copyfile(ROOT / "src/config/report_keyring.py", root / "src/config/report_keyring.py")
        shutil.copyfile(ROOT / "Makefile", root / "Makefile")
        (root / ".env").write_text(
            "POSTGRES_DB=imkerverein_dev\nPOSTGRES_USER=imkerverein_dev\n"
            + f"DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS=test-only:{'b' * 64}\n"
            + "".join(f"{key}={'a' * 64}\n" for key in
                      ("DJANGO_SECRET_KEY", "POSTGRES_PASSWORD", "TEST_POSTGRES_PASSWORD"))
        )

    @staticmethod
    def _write_docker_stub(root):
        docker = root / "docker"
        docker.write_text(
            "#!/bin/sh\n"
            "printf '%s\\n' \"$*\" >> \"$HOME/docker.log\"\n"
            'printf "worker-cap=%s\\n" "${PYTEST_XDIST_AUTO_NUM_WORKERS:-}" >> "$HOME/docker.log"\n'
            'case "$*" in\n'
            '  *" context inspect "*) echo unix:///var/run/docker.sock ;;\n'
            '  *" volume inspect "*) exit 1 ;;\n'
            '  *" mail_outbox --restore-state") cat "$HOME/mail-state" ;;\n'
            '  *" audit_cms_media --check"*) test ! -f "$HOME/fail-audit" ;;\n'
            '  *" db pg_restore --list") cat ;;\n'
            '  *" db mktemp") echo "$HOME/list" ;;\n'
            '  *" db sh -ec "*) cat > "$HOME/list" ;;\n'
            '  *" db pg_restore -U "*) grep -q notifications_mail_fence "$HOME/list" && '
            '! grep -q notifications_restorequarantine "$HOME/list" ;;\n'
            '  *" run --rm -T test"*) test ! -f "$HOME/fail-test" ;;\n'
            "esac\n"
        )
        docker.chmod(0o700)

    @staticmethod
    def _restore_env(root, mail_state, *, tamper_checksum, symlink_backup):
        source = root / "backups/local-synthetic"
        source.mkdir(parents=True)
        archive = "1; 0 123 TABLE DATA public notifications_restorequarantine dev\n"
        if mail_state != "legacy":
            archive += "2; 0 234 TRIGGER public notifications_outboxmessage notifications_mail_fence dev\n"
        (source / "database.dump").write_text(archive)
        (source / "media.tar").touch()
        (source / "SHA256SUMS").write_bytes(subprocess.check_output(
            ["sha256sum", "database.dump", "media.tar"], cwd=source,
        ))
        if tamper_checksum:
            (source / "database.dump").write_text(archive + "tampered\n")
        backup_path = source
        if symlink_backup:
            backup_path = root / "backups/local-link"
            backup_path.symlink_to(source)
        return {"CONFIRM": "local-dev", "BACKUP": str(backup_path)}

    def run_target(self, target, **options):
        fail_test = options.pop("fail_test", False)
        worker_cap = options.pop("worker_cap", None)
        mail_state = options.pop("mail_state", None)
        tamper_checksum = options.pop("tamper_checksum", False)
        symlink_backup = options.pop("symlink_backup", False)
        fail_audit = options.pop("fail_audit", False)
        env_extra = options.pop("env_extra", None)
        inspect = options.pop("inspect", None)
        setup_root = options.pop("setup_root", None)
        if options:
            raise TypeError(f"Unexpected options: {sorted(options)}")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self._write_workspace(root)
            self._write_docker_stub(root)
            if fail_test:
                (root / "fail-test").touch()
            if fail_audit:
                (root / "fail-audit").touch()
            if mail_state is not None:
                (root / "mail-state").write_text(mail_state)
            env = {"HOME": directory, "PATH": f"{directory}:{os.environ['PATH']}"}
            if target == "restore":
                env.update(self._restore_env(
                    root, mail_state, tamper_checksum=tamper_checksum,
                    symlink_backup=symlink_backup,
                ))
            if worker_cap is not None:
                env["PYTEST_XDIST_AUTO_NUM_WORKERS"] = str(worker_cap)
            if env_extra:
                env.update(env_extra)
            if setup_root:
                setup_root(root)
            result = subprocess.run(
                ["make", target], cwd=root, env=env, capture_output=True, text=True, check=False,
            )
            calls = (root / "docker.log").read_text().splitlines()
            if inspect:
                inspect(root, result, calls)
            return result, calls

    def test_worker_start_requires_an_explicit_open_mail_gate(self):
        for action in ("up", "update", "backup"):
            for state in ("blocked", "open", "unknown", None):
                with self.subTest(action=action, state=state):
                    result, calls = self.run_target(action, mail_state=state)
                    self.assertEqual(result.returncode == 0, state in {"open", "blocked"}, result.stderr)
                    self.assertTrue(any("stop worker" in line for line in calls))
                    starts = [line for line in calls if " up -d --wait" in line]
                    self.assertEqual(any("worker" in line for line in starts), state == "open")
                    self.assertEqual(any("mailpit" in line for line in starts), state == "open")
                    self.assertEqual(any("app" in line.split() for line in starts), state in {"open", "blocked"})

    def test_restore_requires_fenced_archive_and_confirmed_quarantine(self):
        for state in ("blocked", "open", "legacy", None):
            with self.subTest(state=state):
                result, calls = self.run_target("restore", mail_state=state)
                self.assertEqual(result.returncode == 0, state == "blocked", result.stderr)
                self.assertEqual(any("pg_restore -U" in line for line in calls), state != "legacy")
                self.assertEqual(any("--quarantine-restored" in line for line in calls), state != "legacy")
                starts = [line for line in calls if " up -d --wait" in line]
                self.assertFalse(any("worker" in line or "mailpit" in line for line in starts))
                self.assertEqual(any("app" in line.split() for line in starts), state == "blocked")

    def test_restore_rejects_tampered_and_symlinked_backups_before_mutation(self):
        for options, message in (
            ({"tamper_checksum": True}, "Backup checksum mismatch."),
            ({"symlink_backup": True}, "Specify a local backup directory."),
        ):
            with self.subTest(options=options):
                result, calls = self.run_target("restore", mail_state="blocked", **options)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertFalse(any("pg_restore -U" in line for line in calls))
                self.assertFalse(any("--quarantine-restored" in line for line in calls))

    def test_backup_aborts_before_dump_when_media_audit_fails(self):
        result, calls = self.run_target("backup", mail_state="open", fail_audit=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Local backup:", result.stdout)
        self.assertTrue(any("stop worker app" in line for line in calls))
        self.assertFalse(any("pg_dump" in line for line in calls))

    def test_default_target_runs_full_suite(self):
        result, calls = self.run_target("test")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(any(call.endswith("run --rm -T test") for call in calls))
        compose = (ROOT / "compose.test.yaml").read_text()
        self.assertIn('command: ["pytest", "-n", "auto", "--dist", "load"', compose)
        self.assertIn("PYTEST_XDIST_AUTO_NUM_WORKERS: ${PYTEST_XDIST_AUTO_NUM_WORKERS:-}", compose)
        self.assertIn("worker-cap=", calls)
        self.assertTrue(any(call.endswith("down --volumes --remove-orphans") for call in calls))

    def test_worker_override_survives_local_docker_environment_sanitization(self):
        result, calls = self.run_target("test", worker_cap=1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("worker-cap=1", calls)

    def test_production_compose_keyring_requirement_has_synthetic_workflow_input(self):
        compose = (ROOT / "compose.production.yaml").read_text()
        workflow = (ROOT / ".github/workflows/infrastructure.yml").read_text()

        self.assertIn(
            "DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS: ${DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS:?Set dedicated report integrity keyring}",
            compose,
        )
        self.assertIn(
            "export DJANGO_MEMBERSHIP_REPORT_HMAC_KEYS=ci-only:$CI_REPORT_HMAC_KEY",
            workflow,
        )

    def test_smoke_target_uses_isolated_built_image_and_fixed_nodes(self):
        result, calls = self.run_target("test-smoke")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(all((ROOT / path).is_file() for path in SMOKE_FILES))
        self.assertTrue(any(call.endswith("build app db") for call in calls))
        self.assertTrue(any(" -p imkerverein-dev-test " in call
                            and call.endswith("up -d --wait test-db") for call in calls))
        command = "run --rm -T test pytest -p no:cacheprovider " + " ".join(SMOKE_FILES)
        self.assertTrue(any(" -p imkerverein-dev-test " in call and call.endswith(command) for call in calls))
        self.assertTrue(any(" -p imkerverein-dev-test " in call
                            and call.endswith("down --volumes --remove-orphans") for call in calls))

    def test_smoke_failure_propagates_and_cleans_up(self):
        result, calls = self.run_target("test-smoke", fail_test=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(any(call.endswith("down --volumes --remove-orphans") for call in calls))

    @staticmethod
    def add_local_backup(root, name, *, old=False):
        directory = root / "backups" / name
        directory.mkdir(parents=True, exist_ok=True)
        stamp = 1_700_000_000 if old else 1_700_000_100
        os.utime(directory, (stamp, stamp))
        (directory / "marker").write_text(name, encoding="utf-8")
        return directory

    def test_backup_list_and_prune_require_confirmation_and_keep_newest(self):
        def setup(root):
            self.add_local_backup(root, "local-20260101T000000Z-old", old=True)
            self.add_local_backup(root, "local-20260102T000000Z-new")

        result, _ = self.run_target("backup-list", setup_root=setup)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("local-20260101T000000Z-old", result.stdout)
        self.assertIn("local-20260102T000000Z-new", result.stdout)

        def inspect_prune(root, outcome, _calls):
            if outcome.returncode == 0:
                self.assertTrue((root / "backups/local-20260102T000000Z-new").is_dir())
                self.assertFalse((root / "backups/local-20260101T000000Z-old").exists())

        refused, _ = self.run_target("backup-prune", setup_root=setup,
                                     env_extra={"KEEP": "1"}, inspect=inspect_prune)
        self.assertNotEqual(refused.returncode, 0)
        accepted, _ = self.run_target("backup-prune", setup_root=setup,
                                      env_extra={"KEEP": "1", "CONFIRM": "local-dev"},
                                      inspect=inspect_prune)
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertIn("Removed old local backup", accepted.stdout)

    def test_backup_verify_checks_hashes_and_archives(self):
        def setup(root):
            directory = self.add_local_backup(root, "local-fixture")
            (directory / "database.dump").write_text("PGDMP", encoding="utf-8")
            (directory / "media.tar").write_bytes(b"synthetic-tar")
            checksums = subprocess.check_output(
                ["sha256sum", "database.dump", "media.tar"], cwd=directory,
            )
            (directory / "SHA256SUMS").write_bytes(checksums)

        result, calls = self.run_target(
            "backup-verify", setup_root=setup,
            env_extra={"BACKUP": "backups/local-fixture"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Local backup verified", result.stdout)
        self.assertTrue(any("--entrypoint pg_restore" in call for call in calls))
        self.assertTrue(any("media_archive.py validate" in call for call in calls))

    def test_status_reports_health_and_never_fails_without_running_stack(self):
        def setup(root):
            curl = root / "curl"
            curl.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            curl.chmod(0o700)

        result, calls = self.run_target("status", setup_root=setup)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("healthz=unavailable readyz=unavailable", result.stdout)
        self.assertTrue(any(" volume ls " in call for call in calls))


if __name__ == "__main__":
    unittest.main()
