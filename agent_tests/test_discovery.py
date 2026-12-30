"""Workspace -> search sample -> page lookup -> evidence -> selection."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from agents.explorer.explorer import Explorer
from agents.explorer.page_issue_finder import PageIssueFinder
from agents.explorer.tools import ExplorerTools
from graph.workplace_graph import WorkplaceGraph
from graph.workplace_reader import WorkplaceReader
from taskgen.environment import Environment
from taskgen.workspace import Workspace
from tracing.trace import Trace


class DiscoveryTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        folder = Path(directory.name)
        spaces = [
            {"id": "s1", "name": "Deploy", "status": "Current"},
            {"id": "s2", "name": "Support", "status": "current"},
        ]
        pages = [
            {
                "id": f"p{i}",
                "title": f"Policy {i}",
                "space_id": "s1" if i < 20 else "s2",
                "status": "current",
                "body": "Follow #dispatch for decisions.",
            }
            for i in range(21)
        ]
        tickets = [
            {"key": f"OPS-{i}", "title": f"Dispatch {i}", "status": "Open"} for i in range(12)
        ]
        message = {
            "id": "m1",
            "author_name": "Ada",
            "channel_id": "c1",
            "body": "Review dispatch before sending " + " ".join(t["key"] for t in tickets),
        }
        state = {
            "docs": {"spaces": spaces, "pages": pages},
            "chat": {
                "channels": [{"id": "c1", "name": "dispatch", "status": "current"}],
                "messages": [message],
            },
            "issues": {"tickets": tickets, "comments": []},
        }
        env = Environment({"profile_id": "unseen", "current_user": {"id": "user"}, "state": state})
        self.trace = Trace(folder)
        self.graph = WorkplaceGraph(folder / "graph.sqlite", self.trace)
        self.reader = WorkplaceReader(Workspace(env, 120), self.graph, 120, self.trace)
        finder = PageIssueFinder(self.reader, self.graph, self.trace, 80)
        self.tools = ExplorerTools(self.reader, self.graph, finder)

    def test_explorer_search_shows_truncation_and_no_full_pages(self):
        self.reader.read("docs.list_spaces", {})
        response = self.tools.run(
            "read_workplace", {"operation": "docs.search", "arguments": {"query": "dispatch"}}
        )
        self.assertEqual(self.reader.calls_made, 2)
        self.assertEqual(response["result"]["count"], 21)
        self.assertEqual(len(response["result"]["results"]), 20)
        self.assertFalse(self.graph.get("p0")["is_complete"])
        self.assertEqual(self.reader.search_history()[0]["matches"], 21)

    def test_explorer_can_narrow_a_truncated_search_and_open_the_missing_page(self):
        self.reader.read("docs.search", {"query": "dispatch"})
        self.assertIsNone(self.graph.get("p20"))
        self.tools.run(
            "read_workplace",
            {"operation": "docs.search", "arguments": {"query": "dispatch", "space_id": "s2"}},
        )
        self.tools.run("find_issues_for_page", {"page_id": "p20"})
        self.assertTrue(self.graph.get("p20")["is_complete"])

    def test_explorer_can_find_issues_within_the_page_limit(self):
        self.reader.read("docs.list_spaces", {})
        self.reader.read("docs.search", {"query": "dispatch"})
        result = self.tools.run("find_issues_for_page", {"page_id": "p0"})
        self.assertEqual(result["calls"], 8)
        self.assertTrue(result["issues"])
        self.assertFalse(self.graph.get("p1")["is_complete"])
        self.assertFalse(self.tools.run("find_issues_for_page", {"page_id": "unknown"})["ok"])
        self.assertEqual(self.reader.calls_made, 10)

    def test_chat_decision_can_support_issue_without_a_page(self):
        self.reader.read("chat.search", {"query": "dispatch"})
        self.reader.read("issues.get", {"key": "OPS-1"})
        selection = {
            "issue_key": "OPS-1",
            "source_id": "OPS-1",
            "selection_reason": "Review required",
            "required_outcomes": ["Update status"],
            "grading_feasibility": {"verifiable": "status", "limitations": ""},
            "supporting_record_ids": [],
        }
        self.assertFalse(self.tools.run("choose_issue", selection)["ok"])
        selection["source_id"] = "m1"
        self.assertTrue(self.tools.run("choose_issue", selection)["ok"])
        explorer = Explorer(Mock(), self.reader, self.graph, self.trace)
        chosen = explorer.get_chosen_issues(self.tools)[0]
        self.assertEqual(chosen["issue_key"], "OPS-1")
        self.assertEqual(chosen["reason"], "Review required")
        self.assertEqual(chosen["source_id"], "m1")
        self.assertIn("message", [r["type"] for r in chosen["records"]])

    def test_reserve_allows_cache_and_releases_after_selection(self):
        with self.reader.reserve_calls(119):
            self.reader.read("docs.list_spaces", {})
            self.assertTrue(self.reader.read("docs.list_spaces", {})["from_memory"])
            self.assertFalse(self.reader.read("docs.search", {"query": "deploy"})["ok"])
        self.assertTrue(self.reader.read("docs.search", {"query": "deploy"})["ok"])
        self.assertEqual(self.reader.calls_made, 2)
