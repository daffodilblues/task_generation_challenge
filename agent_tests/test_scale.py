"""Exercise explorer retrieval on larger synthetic workplaces through the supplied API."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agents.explorer.prompt import start_message
from agents.explorer.tools import ExplorerTools
from graph.workplace_graph import WorkplaceGraph
from graph.workplace_reader import WorkplaceReader
from taskgen.environment import Environment
from taskgen.workspace import Workspace


def synthetic_workspace(count):
    tickets = [
        {
            "key": f"OPS-{i}",
            "title": f"Investigation {i}",
            "description": f"Private evidence {i}",
            "status": "Closed" if i == 0 else "Open",
        }
        for i in range(count)
    ]
    environment = Environment(
        {
            "profile_id": "synthetic",
            "current_user": {"id": "u-test"},
            "state": {
                "issues": {"tickets": tickets, "comments": []},
                "chat": {"channels": [], "messages": []},
                "docs": {"spaces": [], "pages": []},
            },
        }
    )
    return Workspace(environment, max_calls=count)


class ScaleTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "graph.sqlite"
        self.graph = WorkplaceGraph(self.path)
        self.reader = WorkplaceReader(synthetic_workspace(150), self.graph, 150)
        self.tools = ExplorerTools(self.reader, self.graph)
        for i in range(150):
            self.assertTrue(self.reader.read("issues.get", {"key": f"OPS-{i}"})["ok"])

    def test_listing_spaces_alone_can_require_a_shortlist(self):
        spaces = [{"id": f"s{i}", "name": f"Team {i}", "status": "current"} for i in range(121)]
        environment = Environment(
            {
                "profile_id": "many_spaces",
                "current_user": {"id": "user"},
                "state": {
                    "docs": {"spaces": spaces, "pages": []},
                    "issues": {"tickets": [], "comments": []},
                    "chat": {"channels": [], "messages": []},
                },
            }
        )
        graph = WorkplaceGraph(Path(":memory:"))
        reader = WorkplaceReader(Workspace(environment), graph, 120)
        reader.list_spaces()
        self.assertEqual(graph.size(), {"space": 121})
        self.assertIn("Shortlist", start_message(reader, graph))
        self.assertEqual(reader.calls_made, 1)

    def test_large_prompt_skips_full_records_and_graph_traversal(self):
        with (
            patch.object(self.graph, "complete_records", side_effect=AssertionError),
            patch.object(self.graph, "gaps", side_effect=AssertionError),
        ):
            prompt = start_message(self.reader, self.graph)
        self.assertIn("Shortlist", prompt)
        self.assertNotIn("Private evidence", prompt)
        self.assertLess(len(prompt), 5000)

    def test_page_by_key_without_spending_workspace_calls(self):
        before = self.graph.get_candidate_issues()
        self.graph.save(
            {
                "id": "guide",
                "name": "Handling Guide",
                "title": "Handling Guide",
                "status": "current",
                "type": "page",
                "text": "See OPS-99",
                "data": {"body": "See OPS-99"},
                "container_id": "",
                "is_complete": True,
            }
        )
        # Linking a page changes the evidence, never the order of opened issues.
        self.assertEqual(self.graph.get_candidate_issues(), before)
        self.assertEqual(set(before["issues"][0]), {"issue_key", "title", "status"})
        offset, keys = 0, []
        while offset is not None:
            page = self.tools.run("list_candidates", {"offset": offset})
            self.assertLessEqual(len(page["issues"]), 20)
            keys.extend(row["issue_key"] for row in page["issues"])
            offset = page["next_offset"]
        self.assertEqual(keys, sorted(f"OPS-{i}" for i in range(150)))
        evidence = self.tools.run("get_evidence", {"record_id": "OPS-99"})
        self.assertEqual(evidence["records"][0]["description"], "Private evidence 99")
        self.assertEqual(evidence["records"][1]["body"], "See OPS-99")
        self.assertEqual(self.reader.calls_made, 150)

    def test_listing_skips_search_excerpts_and_stops_after_exactly_twenty(self):
        graph = WorkplaceGraph(Path(":memory:"))
        reader = WorkplaceReader(synthetic_workspace(21), graph, 21)
        reader.read("issues.search", {"query": "Investigation", "limit": 10})
        self.assertEqual(graph.get_candidate_issues(), {"issues": [], "next_offset": None})
        for i in range(20):
            reader.read("issues.get", {"key": f"OPS-{i}"})
        page = graph.get_candidate_issues()
        self.assertEqual(len(page["issues"]), 20)
        self.assertIsNone(page["next_offset"])

    def test_large_record_is_explicitly_omitted_even_in_a_small_graph(self):
        graph = WorkplaceGraph(Path(":memory:"))
        graph.save(
            {
                "id": "big",
                "type": "page",
                "name": "Long guide",
                "title": "Long guide",
                "status": "current",
                "text": "x" * 50000,
                "data": {"body": "x" * 50000},
                "container_id": "",
                "is_complete": True,
            }
        )
        self.assertTrue(graph.needs_shortlist())
        self.assertEqual(graph.evidence("big")["omitted_ids"], ["big"])
        self.assertEqual(graph.evidence("big")["records"], [])

    def test_invalid_arguments_are_recoverable(self):
        for offset in (-1, True, "1", 2**64):
            self.assertFalse(self.tools.run("list_candidates", {"offset": offset})["ok"])
        for key in ([], "missing"):
            self.assertFalse(self.tools.run("get_evidence", {"record_id": key})["ok"])

    def test_reopening_preserves_reverse_lookup_and_exact_key_boundaries(self):
        graph = WorkplaceGraph(self.path)
        graph.save(
            {
                "id": "msg",
                "name": "",
                "title": "",
                "status": "",
                "type": "message",
                "text": "See ops-100",
                "data": {},
                "container_id": "",
                "is_complete": True,
            }
        )
        self.assertEqual([r["id"] for r in graph.get_related("msg")], ["OPS-100"])


if __name__ == "__main__":
    unittest.main()
