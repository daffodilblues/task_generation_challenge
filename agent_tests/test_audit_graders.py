import json
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

from agent_tests.audit_graders import ROOT, audit, edits
from taskgen.validation import BundleValidator


class GraderAuditTest(unittest.TestCase):
    def test_clock_format_and_rollover(self):
        cases = list(edits("00:15, 12:20, 23:55"))
        self.assertIn(("clock format", True, "00:15", "12:15 AM"), cases)
        self.assertIn(("clock format", True, "12:20", "12:20 PM"), cases)
        self.assertIn(("wrong hour", False, "23:55", "00:55"), cases)

    def test_skip_repeated_values_and_unsupported_times(self):
        self.assertEqual(list(edits("09:00 and 09:00, 3:45 pm, 12:30:15, 8% vs 8%")), [])

    def test_swapping_preserves_context(self):
        text = "8.4% before and 1.2% after"
        self.assertIn(
            ("swapped percentages", False, "8.4% before and 1.2%", "1.2% before and 8.4%"),
            list(edits(text)),
        )

    def test_real_replay_exposes_substring_false_positive(self):
        task = json.loads(Path(__file__).with_name("example_suite.json").read_text())["tasks"][0]
        original = deepcopy(task)
        results = list(audit(task, BundleValidator("enterprise_operations", ROOT / "profiles")))
        self.assertEqual(task, original)
        accepted = {
            r["after"]: r["accepted"] for r in results if r["operation"] == "issues.add_comment"
        }
        self.assertTrue(accepted["118%"])
        self.assertFalse(accepted["19%"])
        self.assertFalse(accepted["18 percent"])

    def test_failed_replay_is_not_a_rejection(self):
        task = {
            "title": "Test",
            "witness": [{"operation": "issues.add_comment", "arguments": {"body": "16:05"}}],
        }
        validator = Mock()
        validator.validate.return_value = {
            "valid": True,
            "checks": [{"name": "witness_replays", "passed": False}],
        }
        self.assertEqual([r["accepted"] for r in audit(task, validator)], [None, None])
