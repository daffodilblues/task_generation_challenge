"""Tests the trial answers on real tasks from our first full run with OpenAI, which had faults."""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agents.editing.grader_checks import try_answer

SUITE = json.loads((ROOT / "agent_tests" / "unfair_suite.json").read_text(encoding="utf-8"))


def attempt(title, should_pass, *edits):
    task = next(task for task in SUITE["tasks"] if task["title"].startswith(title))
    edits = [{"find": find, "replace": replace} for find, replace in edits]
    step = next(
        i for i, s in enumerate(task["witness"], 1) if s["operation"] == "issues.add_comment"
    )
    return try_answer(task, {"step": step, "should_pass": should_pass, "edits": edits})


class TryAnswerTest(unittest.TestCase):
    def test_a_fair_answer_that_is_rejected_is_too_strict(self):
        result = attempt("Track the EU", True, ("5 hours 15 minutes", "5h 15m"))
        self.assertTrue(result.startswith("too strict"), result)

    def test_an_extra_deletion_target_is_detected(self):
        change = ("Billing, and Analytics", "Billing, Analytics, and Support Archive")
        result = attempt("Document the Aster", False, change)
        self.assertTrue(result.startswith("too loose"), result)

    def test_a_wrong_answer_that_is_rejected_is_as_expected(self):
        self.assertEqual(attempt("Track the EU", False, ("5 hours 15 minutes", "")), "as expected")

    def test_role_specific_checks_reject_swapped_durations(self):
        swap = [("4 hours", "5 hours 15 minutes"), ("5 hours 15 minutes", "4 hours")]
        self.assertEqual(attempt("Track the EU", False, *swap), "as expected")

    def test_case_does_not_matter(self):
        self.assertEqual(attempt("Track the EU", True, ("Vikram", "VIKRAM")), "as expected")

    def test_a_mistake_in_one_place_is_not_hidden_by_the_other_places(self):
        task = json.loads(json.dumps(next(t for t in SUITE["tasks"] if "EU backup" in t["title"])))
        for check in task["grader"]["criteria"]:
            if check["table"] == "chat.messages":
                check["expect"]["body"]["contains_all"].remove("RPO: 4 hours")
        edits = [{"find": "RPO: 4 hours", "replace": ""}]
        result = try_answer(task, {"step": 10, "should_pass": False, "edits": edits})
        self.assertIn("(chat.post_message) is accepted", result)

    def made_up(self, **answer):
        check = {"name": "c", "table": "docs.pages", "expect": {"body": {"contains": "Tier 1"}}}
        step = {"operation": "docs.update_page", "arguments": {"body": "Tier 1. Owner: Ana."}}
        return try_answer(
            {"grader": {"criteria": [check]}, "witness": [step]}, {"step": 1, **answer}
        )

    def test_overlapping_replacements_cannot_be_scored_independently(self):
        edits = [{"find": "Tier 1", "replace": "Tier 2"}, {"find": "1", "replace": "3"}]
        result = self.made_up(should_pass=False, edits=edits)
        self.assertEqual(result, "ignored: edits overlap")

    def test_a_longer_number_exposes_a_substring_match(self):
        edits = [{"find": "Tier 1", "replace": "Tier 10"}]
        self.assertTrue(self.made_up(should_pass=False, edits=edits).startswith("too loose"))

    def test_a_fact_in_the_middle_can_be_removed(self):
        edits = [{"find": "Tier 1. Owner: Ana.", "replace": "Tier 1."}]
        self.assertTrue(self.made_up(should_pass=False, edits=edits).startswith("too loose"))

    def test_a_fact_that_is_not_checked_is_reported(self):
        edits = [{"find": " Owner: Ana.", "replace": ""}]
        self.assertTrue(self.made_up(should_pass=False, edits=edits).startswith("too loose"))

    def test_an_edit_that_changes_nothing_is_ignored(self):
        self.assertTrue(attempt("Track the EU", True, ("not there", "x")).startswith("ignored"))


if __name__ == "__main__":
    unittest.main()
