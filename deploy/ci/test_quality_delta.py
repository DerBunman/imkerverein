import json
import unittest
from collections import Counter
from unittest.mock import patch

from quality_delta import FINDINGS, finding_counts, report, scan


class QualityDeltaTests(unittest.TestCase):
    def test_findings_ignore_line_shifts_but_preserve_multiplicity(self):
        row = {"filename": "/repo/src/a.py", "code": "B006", "message": "example"}
        result = finding_counts(json.dumps([
            {**row, "location": {"row": 1}},
            {**row, "location": {"row": 99}},
        ]))
        self.assertEqual(result, Counter({("src/a.py", "B006", "example"): 2}))

    def test_invalid_report_is_rejected(self):
        with self.assertRaises(ValueError):
            finding_counts("{}")
        with self.assertRaises(ValueError):
            finding_counts(json.dumps([{"filename": "/outside/a.py", "code": "B006", "message": "x"}]))

    @patch("builtins.print")
    def test_removing_one_finding_does_not_allow_new_other_finding(self, _print):
        old = Counter({("a.py", "B006", "old"): 2})
        new = Counter({("b.py", "B006", "new"): 1})
        self.assertEqual(report(old, new), FINDINGS)
        self.assertEqual(report(old, Counter()), 0)
        self.assertEqual(report(old, old), 0)

    @patch("quality_delta.docker")
    def test_scanner_error_does_not_pass(self, docker):
        docker.return_value.returncode = 2
        docker.return_value.stderr = "scanner failed"
        with self.assertRaises(RuntimeError):
            scan("/tmp/fixture", "image")
