"""Check the reader's budget, cache and graph updates without a model."""

import unittest
from pathlib import Path

from graph.workplace_graph import WorkplaceGraph
from graph.workplace_reader import WorkplaceReader
from taskgen.environment import Environment
from taskgen.workspace import Workspace


class WorkplaceReaderTest(unittest.TestCase):
    def setUp(self):
        state = {
            "issues": {
                "tickets": [
                    {"key": "TASK-1", "title": "Fix login", "status": "Open"},
                    {"key": "TASK-2", "title": "Fix upload", "status": "Open"},
                ],
                "comments": [],
            },
            "docs": {"spaces": [], "pages": []},
            "chat": {"channels": [], "messages": []},
        }
        environment = Environment(
            {"profile_id": "test", "current_user": {"id": "user"}, "state": state}
        )
        self.graph = WorkplaceGraph(Path(":memory:"))
        self.reader = WorkplaceReader(Workspace(environment, 2), self.graph, max_calls=2)

    def test_argument_order_does_not_duplicate_calls_or_search_history(self):
        self.reader.read("issues.search", {"query": "login", "limit": 1})
        self.reader.read("issues.search", {"query": "missing"})
        cached = self.reader.read("issues.search", {"limit": 1, "query": "login"})
        self.assertTrue(cached["from_memory"])
        self.assertEqual(self.reader.calls_left, 0)
        self.assertEqual([s["matches"] for s in self.reader.search_history()], [1, 0])

    def test_complete_results_can_answer_different_limits(self):
        self.reader.read("issues.search", {"query": "login", "limit": 1})
        for args in ({}, {"limit": 10}, {"limit": 5}):
            result = self.reader.read("issues.search", {"query": "login", **args})
            self.assertTrue(result["from_memory"])
        self.assertEqual(self.reader.calls_made, 1)
        self.assertFalse(self.reader.read("issues.search", {"query": "login", "limit": 11})["ok"])

    def test_truncated_results_cannot_answer_a_larger_request(self):
        first = self.reader.read("issues.search", {"query": "fix", "limit": 1})
        self.assertEqual(first["result"]["count"], 2)
        second = self.reader.read("issues.search", {"query": "fix"})
        self.assertEqual(len(second["result"]["results"]), 2)
        self.assertEqual(self.reader.calls_made, 2)

    def test_full_issue_with_no_comments_is_distinct_from_a_summary(self):
        self.reader.read("issues.search", {"query": "login"})
        self.assertEqual(self.reader.cached_issues(), [])
        self.assertFalse(self.graph.get("TASK-1")["is_complete"])
        self.reader.read("issues.get", {"key": "TASK-1"})
        self.assertTrue(self.graph.get("TASK-1")["is_complete"])
        self.assertEqual(self.graph.complete_records()[0]["comments"], [])
        self.assertEqual([issue["key"] for issue in self.reader.cached_issues()], ["TASK-1"])

    def test_failed_search_can_be_retried_and_does_not_enter_history(self):
        for _ in range(2):
            self.assertFalse(self.reader.read("issues.search", {"query": ""})["ok"])
        self.assertEqual(self.reader.calls_made, 2)
        self.assertEqual(self.reader.search_history(), [])
        self.assertEqual(self.graph.size(), {})

    def test_missing_record_is_remembered_even_after_the_budget_runs_out(self):
        for _ in range(2):
            self.assertFalse(self.reader.read("issues.get", {"key": "MISSING-1"})["ok"])
        self.assertEqual(self.reader.calls_left, 1)
        self.assertTrue(self.reader.read("issues.get", {"key": "TASK-1"})["ok"])
        self.assertTrue(self.reader.read("issues.get", {"key": "TASK-1"})["from_memory"])
        self.assertEqual(len(self.reader.cached_issues()), 1)
        self.assertIn("exhausted", self.reader.read("issues.get", {"key": "TASK-2"})["error"])
        self.assertEqual(self.reader.calls_made, 2)

    def test_invalid_arguments_cost_no_reads(self):
        for value in ["refund", [], None, {"query": []}, {"query": "refund", "limit": True}]:
            self.assertFalse(self.reader.read("issues.search", value)["ok"])
        self.assertEqual(self.reader.calls_made, 0)

    def test_reservation_is_released_after_an_exception(self):
        with self.assertRaisesRegex(RuntimeError, "reserved"), self.reader.reserve_calls(2):
            self.reader.list_spaces()
        self.reader.list_spaces()
        self.assertEqual(self.reader.calls_made, 1)
