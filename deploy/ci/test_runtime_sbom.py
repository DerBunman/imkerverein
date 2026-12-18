"""Minimum runtime SBOM contract and optimized-interpreter regression tests."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class RuntimeSbomTests(unittest.TestCase):
    def test_contract_and_optimized_python(self):
        bom = {"bomFormat": "CycloneDX", "specVersion": "1.7", "version": 1,
               "metadata": {"component": {"type": "container", "name": "/scan/app.tar"}},
               "components": [{"type": "library", "name": "synthetic"}]}
        cases = [({}, False), ({"bomFormat": "CycloneDX"}, False), (bom, True),
                 (dict(bom, specVersion="1.6"), False), (dict(bom, version=True), False),
                 (dict(bom, components=[]), False),
                 (dict(bom, components=[{"type": "unknown", "name": "x"}]), False),
                 (dict(bom, components=[{"type": "library"}]), False),
                 (dict(bom, metadata={}), False)]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sbom.json"
            for document, valid in cases:
                path.write_text(json.dumps(document))
                for optimize in ([], ["-O"]):
                    result = subprocess.run(
                        ["python3", *optimize, "deploy/ci/validate_runtime_sbom.py", "app", str(path)],
                        cwd=ROOT, capture_output=True, text=True, check=False,
                    )
                    self.assertEqual(result.returncode == 0, valid, (document, optimize, result.stderr))

    def test_error_output_escapes_legacy_and_modern_commands(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sbom.json"
            path.write_text('{"bad##[error]x\\r\\n::error::forged\\u001b":1,'
                            '"bad##[error]x\\r\\n::error::forged\\u001b":2}')
            result = subprocess.run(
                ["python3", "deploy/ci/validate_runtime_sbom.py", "app", str(path)],
                cwd=ROOT, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("##[", result.stderr)
            self.assertNotIn("\n::error::", result.stderr)
            self.assertNotIn("\r", result.stderr)
            self.assertNotIn("\x1b", result.stderr)
            self.assertNotIn("forged", result.stderr)
            self.assertIn("Duplicate JSON key", result.stderr)
            missing = Path(directory) / "prefix##[error]mid::error::marker"
            result = subprocess.run(
                ["python3", "deploy/ci/validate_runtime_sbom.py", "app", str(missing)],
                cwd=ROOT, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("##[", result.stderr)
            self.assertNotIn("::error::", result.stderr)
            self.assertIn(r"\u0023\u0023[error]", result.stderr)
