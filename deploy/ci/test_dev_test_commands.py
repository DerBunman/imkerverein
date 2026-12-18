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
    def run_target(self, target, *, fail_test=False, worker_cap=None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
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
            docker = root / "docker"
            docker.write_text(
                "#!/bin/sh\n"
                "printf '%s\\n' \"$*\" >> \"$HOME/docker.log\"\n"
                'printf "worker-cap=%s\\n" "${PYTEST_XDIST_AUTO_NUM_WORKERS:-}" >> "$HOME/docker.log"\n'
                'case "$*" in\n'
                '  *" context inspect "*) echo unix:///var/run/docker.sock ;;\n'
                '  *" volume inspect "*) exit 1 ;;\n'
                '  *" run --rm -T test"*) test ! -f "$HOME/fail-test" ;;\n'
                "esac\n"
            )
            docker.chmod(0o700)
            if fail_test:
                (root / "fail-test").touch()
            env = {"HOME": directory, "PATH": f"{directory}:{os.environ['PATH']}"}
            if worker_cap is not None:
                env["PYTEST_XDIST_AUTO_NUM_WORKERS"] = str(worker_cap)
            result = subprocess.run(
                ["make", target], cwd=root, env=env, capture_output=True, text=True, check=False,
            )
            return result, (root / "docker.log").read_text().splitlines()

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


if __name__ == "__main__":
    unittest.main()
