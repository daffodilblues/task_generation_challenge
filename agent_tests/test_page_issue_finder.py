"""Find issues by following references or searching by page title."""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agents.explorer.page_issue_finder import PageIssueFinder
from graph.workplace_graph import WorkplaceGraph
from graph.workplace_reader import WorkplaceReader
from taskgen.environment import Environment, load_profile
from taskgen.workspace import Workspace
from tracing.trace import Trace


class PageIssueFinderTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        self.api = Workspace(load_profile("enterprise_operations", ROOT / "profiles"), 120)
        self.graph = WorkplaceGraph(folder / "graph.sqlite")
        self.reader = WorkplaceReader(self.api, self.graph, max_calls=120)
        self.trace = Trace(folder)
        self.finder = PageIssueFinder(self.reader, self.graph, self.trace, 80)

    def test_it_links_by_channel_and_by_title(self):
        self.reader.read("docs.search", {"query": "policy"})
        self.assertIn("RELI-118", self.finder.find_issues_for_page("p-recovery-policy")["issues"])
        self.assertIn("PAY-248", self.finder.find_issues_for_page("p-handoff-policy")["issues"])
        for key, page in [("RELI-118", "p-recovery-policy"), ("PAY-248", "p-handoff-policy")]:
            self.assertIn(page, {r["id"] for r in self.graph.get_related(key)})

    def test_page_lookup_stops_at_the_discovery_budget(self):
        finder = PageIssueFinder(self.reader, self.graph, self.trace, 3)
        self.reader.read("docs.list_spaces", {})
        self.reader.read("docs.search", {"query": "policy"})
        finder.find_issues_for_page("p-recovery-policy")
        self.assertEqual(self.api.calls_made, 3)
        self.assertFalse(self.graph.get("p-handoff-policy")["is_complete"])
        self.assertIn("sp-eng", self.graph.gaps()["spaces_without_a_page"])

    def test_message_can_start_with_an_issue_key_without_a_colon(self):
        self.assertEqual(self.finder._issue_references("REL-10 build ready",in_chat=True),{"REL-10"})

    def test_identifiers_need_context(self):
        text = "M-318: inspect LT-22, booking BK-7730192. See ticket A-7."
        self.assertEqual(self.finder._issue_references(text), {"M-318", "A-7"})

    def test_title_search_finds_issues_without_the_word_policy(self):
        space = {"id": "sp-x", "name": "Operations", "status": "current"}
        page = {
            "id": "p-x",
            "space_id": "sp-x",
            "title": "Queue Policies",
            "status": "current",
            "body": "Escalate on-call hand-offs. Use ISO-27001 and UTF-8. Check device AP-384.",
        }
        issue = {"key": "OPS-1", "title": "Queue delay", "status": "Open"}
        environment = Environment(
            {
                "profile_id": "other",
                "current_user": {"id": "u-x"},
                "state": {
                    "docs": {"spaces": [space], "pages": [page]},
                    "chat": {"channels": [], "messages": []},
                    "issues": {"tickets": [issue], "comments": []},
                },
            }
        )
        with tempfile.TemporaryDirectory() as folder:
            graph = WorkplaceGraph(Path(folder) / "graph.sqlite")
            reader = WorkplaceReader(Workspace(environment), graph, 12)
            reader.read("docs.search", {"query": "policies"})
            PageIssueFinder(reader, graph, Trace(Path(folder)), 9).find_issues_for_page("p-x")
            self.assertEqual(reader.calls_made, 4)  # Two searches, one page, one ticket.
            self.assertIn("OPS-1", {item["id"] for item in graph.get_related("p-x")})
            self.assertEqual(graph.get_links("applies to"), [])

    def test_a_guess_is_a_possible_match_but_not_chosen(self):
        self.reader.read("docs.search", {"query": "handoff"})
        self.finder.find_issues_for_page("p-handoff-policy")
        related = self.graph.get_related("p-handoff-policy")
        payment = next(item for item in related if item["id"] == "PAY-248")
        self.assertTrue(payment["path"][0].startswith("p-handoff-policy may apply to PAY-248"))
        self.assertEqual(self.graph.get_links("applies to"), [])


if __name__ == "__main__":
    unittest.main()
