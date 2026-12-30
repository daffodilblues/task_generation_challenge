"""Check that the offline comparison isolates one change per replay."""

import json
import unittest
from copy import deepcopy

from agent_tests.compare_graders import ROOT, comment, compare
from taskgen.validation import BundleValidator


class GraderComparisonTest(unittest.TestCase):
    def setUp(self):
        self.task = json.loads((ROOT / "agent_tests/example_suite.json").read_text())["tasks"][0]
        self.validator = BundleValidator("enterprise_operations", ROOT / "profiles")
        self.example = {
            "context": ["migration at 18%"],
            "cases": [
                {"name": "extra digit", "before": "18%", "after": "118%", "should_pass": False},
                {
                    "name": "rephrase",
                    "before": "migration at",
                    "after": "migration reached",
                    "should_pass": True,
                },
            ],
        }

    def test_tradeoff_and_unmodified_input(self):
        original = deepcopy(self.task)
        rows = compare(self.task, original, self.example, self.validator)
        self.assertEqual(self.task, original)
        decisions = {(r["strategy"], r["name"]): r["accepted"] for r in rows}
        self.assertTrue(decisions["Draft", "extra digit"])
        self.assertFalse(decisions["Context", "extra digit"])
        self.assertTrue(decisions["Revised", "rephrase"])
        self.assertFalse(decisions["Context", "rephrase"])

    def test_changed_witness_is_ineligible(self):
        draft = deepcopy(self.task)
        comment(draft)["body"] += " Extra detail."
        with self.assertRaisesRegex(ValueError, "identical"):
            compare(self.task, draft, self.example, self.validator)

    def test_missing_edit_is_not_a_pass(self):
        self.example["cases"][0]["before"] = "missing text"
        with self.assertRaisesRegex(ValueError, "exactly one match"):
            compare(self.task, self.task, self.example, self.validator)
