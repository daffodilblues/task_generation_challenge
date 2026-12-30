"""Exercise the offline scoring rules with small, isolated handoffs."""

import unittest
from unittest.mock import Mock

from agent_tests.evaluate_selection import score_selection


class SelectionEvaluationTest(unittest.TestCase):
    def setUp(self):
        self.cases = {"issue": {"source": "rule", "evidence": ["fact"], "check": "Check the limit"}}
        self.link = {"to_id": "issue", "from_id": "rule", "reason": "Above the limit"}
        self.graph = Mock()
        self.graph.get_links.return_value = [self.link]
        self.records = [
            {"type": "issue", "key": "issue"},
            {"type": "page", "id": "rule"},
            {"type": "message", "id": "fact"},
        ]
        self.graph.get_supporting_records.return_value = self.records

    def test_extra_message_is_flagged_without_penalizing_coverage(self):
        self.records.append({"type": "message", "id": "other"})
        result = score_selection(self.graph, self.cases)
        self.assertEqual(result["complete_handoffs"], 1)
        self.assertEqual(result["selections"][0]["additional_messages"], ["other"])

    def test_right_issue_with_wrong_source(self):
        self.link["from_id"] = "old-rule"
        result = score_selection(self.graph, self.cases)
        self.assertEqual(result["matched_issues"], 1)
        self.assertEqual(result["correct_pairs"], 0)
        self.assertEqual(result["complete_handoffs"], 0)

    def test_correct_pair_without_the_fact(self):
        self.records.pop()
        result = score_selection(self.graph, self.cases)
        self.assertEqual(result["correct_pairs"], 1)
        self.assertEqual(result["complete_handoffs"], 0)
        self.assertEqual(result["selections"][0]["missing_records"], ["fact"])

    def test_outside_selection_and_omission_are_reported_separately(self):
        self.link["to_id"] = "another"
        result = score_selection(self.graph, self.cases)
        self.assertEqual(result["missed"], ["issue"])
        self.assertEqual(result["outside_reference"], ["another"])

    def test_duplicate_primary_source_cannot_inflate_counts(self):
        self.graph.get_links.return_value.append(self.link.copy())
        with self.assertRaisesRegex(ValueError, "Multiple primary sources"):
            score_selection(self.graph, self.cases)

    def test_blank_reason_is_incomplete(self):
        self.link["reason"] = " "
        self.assertEqual(score_selection(self.graph, self.cases)["complete_handoffs"], 0)
