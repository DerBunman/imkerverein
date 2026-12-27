"""Static safety checks for the #73 production provisioning and operations scripts."""
from __future__ import annotations

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PRODUCTION = ROOT / "deploy" / "production"


class ProductionRunbookTests(unittest.TestCase):
    def test_shell_syntax_is_valid(self):
        for script in ("lib.sh", "init-pg.sh", "provision.sh", "ops.sh"):
            result = subprocess.run(["sh", "-n", str(PRODUCTION / script)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_provisioning_is_explicit_and_non_destructive(self):
        provision = (PRODUCTION / "provision.sh").read_text(encoding="utf-8")
        self.assertIn('confirm_required "provision-$IMKERVEREIN_INSTANCE_ID"', provision)
        self.assertIn("acquire_lock", provision)
        self.assertIn("volume create --label", provision)
        self.assertIn("Refusing existing volume with unexpected identity", provision)
        self.assertIn("Refusing existing state data without instance marker", provision)
        self.assertIn("Refusing incompatible PostgreSQL major", provision)
        for forbidden in ("volume rm", "volume prune", "--volumes", "rm -rf", "down -v"):
            self.assertNotIn(forbidden, provision)
        init_pg = (PRODUCTION / "init-pg.sh").read_text(encoding="utf-8")
        self.assertIn("Refusing to initialize: PostgreSQL data directory already initialized.", init_pg)
        self.assertIn("Refusing to initialize: PostgreSQL data directory is not empty.", init_pg)
        self.assertIn("--auth-local=trust --auth-host=scram-sha-256", init_pg)
        self.assertIn("host all all 0.0.0.0/0 scram-sha-256", init_pg)

    def test_database_network_boundary_is_documented_and_guarded(self):
        compose = (ROOT / "compose.production.yaml").read_text(encoding="utf-8")
        init_pg = (PRODUCTION / "init-pg.sh").read_text(encoding="utf-8")
        operations = (ROOT / "docs" / "OPERATIONS.md").read_text(encoding="utf-8")
        db_service = compose.split("  db:\n", 1)[1].split("  app:\n", 1)[0]
        self.assertIn("networks: [backend]", db_service)
        self.assertNotIn("ports:", db_service)
        self.assertIn("backend:\n    internal: true", compose)
        self.assertIn("private Compose network boundary is the", init_pg)
        self.assertIn("internal Compose network `backend` (`internal: true`)", operations)
        self.assertIn("publishes no database port", operations)

    def test_operations_script_locks_pauses_writers_and_is_fail_closed(self):
        ops = (PRODUCTION / "ops.sh").read_text(encoding="utf-8")
        lib = (PRODUCTION / "lib.sh").read_text(encoding="utf-8")
        self.assertIn("flock -n 9", lib)
        self.assertIn("stop worker app", ops)
        self.assertIn("stop worker app caddy", ops)
        self.assertIn("Backup created and verified", ops)
        self.assertIn("Pre-migration backup failed; no migration was run", ops)
        self.assertIn("Rollback refused: applied database migrations differ", ops)
        self.assertIn('confirm_required "restore-$IMKERVEREIN_INSTANCE_ID"', ops)
        self.assertIn('confirm_required "rollback-$IMKERVEREIN_INSTANCE_ID"', ops)
        self.assertIn("mail_outbox --quarantine-restored", ops)
        self.assertIn('[ "$restore_state" = "blocked" ]', ops)
        self.assertIn("Worker remains stopped until reconciliation", ops)
        self.assertIn("trap cleanup EXIT", ops)
        for forbidden in ("volume rm", "volume prune", "--volumes", "down -v", "docker system prune"):
            self.assertNotIn(forbidden, ops)

    def test_backup_encryption_is_required_and_verified(self):
        ops = (PRODUCTION / "ops.sh").read_text(encoding="utf-8")
        lib = (PRODUCTION / "lib.sh").read_text(encoding="utf-8")
        self.assertIn("BACKUP_DEST", lib)
        self.assertIn("BACKUP_PASSPHRASE_FILE", lib)
        self.assertIn("backup_crypto.py", lib)
        self.assertIn("run_backup_crypto encrypt", ops)
        self.assertIn("run_backup_crypto verify", ops)
        self.assertIn("backup.tar.gz.enc", ops)
        self.assertIn("manifest.json", ops)

    def test_production_compose_passes_operations_flag_fail_closed(self):
        compose = (ROOT / "compose.production.yaml").read_text(encoding="utf-8")
        env_example = (ROOT / ".env.production.example").read_text(encoding="utf-8")
        self.assertIn('IMKERVEREIN_OPERATIONS_ENABLED: "${IMKERVEREIN_OPERATIONS_ENABLED:-}"', compose)
        self.assertIn("IMKERVEREIN_OPERATIONS_ENABLED=\n", env_example)
        self.assertIn("production/ops.sh", (ROOT / "docs/INSTALLATION.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
