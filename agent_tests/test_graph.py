"""Our own tests for exploring and choosing. Run: python -m unittest discover -s agent_tests"""

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agents.explorer.progress import suggest_issue_labels
from agents.explorer.tools import ExplorerTools
from graph.workplace_graph import WorkplaceGraph
from graph.workplace_reader import WorkplaceReader
from taskgen.environment import load_profile
from taskgen.workspace import Workspace


class GraphTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.environment = load_profile("enterprise_operations", ROOT / "profiles")
        self.api = Workspace(self.environment, max_calls=120)
        self.graph = WorkplaceGraph(Path(temporary.name) / "graph.sqlite")
        self.workplace = WorkplaceReader(self.api, self.graph, max_calls=120)

    def read(self, operation, **arguments):
        outcome = self.workplace.read(operation, arguments)
        self.assertTrue(outcome["ok"], outcome)
        return outcome

    def related(self, record_id):
        return {record["id"]: record["path"] for record in self.graph.get_related(record_id)}

    def test_sqlite_accepts_only_the_five_relationship_types(self):
        insert = "INSERT INTO links (from_id, to_id, type) VALUES ('a', 'b', ?)"
        for kind in ("is in", "names", "may apply to", "applies to", "is needed for"):
            self.graph._db.execute(insert, (kind,))
        for invalid in ("apply to", "", None):
            with self.subTest(invalid=invalid), self.assertRaises(sqlite3.IntegrityError):
                self.graph._db.execute(insert, (invalid,))

    def test_graph_rejects_a_typo_before_writing_to_sqlite(self):
        with self.assertRaisesRegex(ValueError, "Unknown relationship type"):
            self.graph._link("a", "b", "apply to")

    def test_an_issue_reaches_its_policy_through_the_channel(self):
        self.read("docs.get_page", page_id="p-recovery-policy")
        self.read("chat.get_channel", name_or_id="storage-oncall")
        self.read("issues.get", key="RELI-118")
        self.assertEqual(
            self.related("RELI-118")["p-recovery-policy"],
            [
                "m-reli-1 names RELI-118",
                "m-reli-1 is in ch-storage-oncall",
                "p-recovery-policy names ch-storage-oncall",
            ],
        )

    def test_busy_channel_does_not_hide_policy_or_create_a_false_gap(self):
        self.read("docs.get_page", page_id="p-recovery-policy")
        self.read("chat.get_channel", name_or_id="storage-oncall")
        self.read("issues.get", key="RELI-118")
        for i in range(25):
            self.graph.save(
                {
                    "id": f"noise-{i}",
                    "type": "message",
                    "title": "Update",
                    "name": "",
                    "text": "Unrelated",
                    "status": "",
                    "is_complete": True,
                    "container_id": "ch-storage-oncall",
                    "data": {},
                }
            )
        related = self.related("RELI-118")
        self.assertEqual(len(related), 20)
        self.assertIn("p-recovery-policy", related)
        gaps = self.graph.gaps()
        self.assertNotIn("RELI-118", gaps["issues_without_a_page"])
        self.assertNotIn("p-recovery-policy", gaps["pages_without_an_issue"])

    def test_the_order_of_reading_does_not_matter(self):
        self.read("issues.get", key="RELI-118")
        self.read("chat.get_channel", name_or_id="storage-oncall")
        self.read("docs.get_page", page_id="p-recovery-policy")
        self.assertIn("p-recovery-policy", self.related("RELI-118"))

    def test_a_disconnected_policy_is_a_gap_until_it_is_matched(self):
        self.read("docs.get_page", page_id="p-handoff-policy")
        self.read("chat.search", query="PAY-248")
        self.read("issues.get", key="PAY-248")
        self.assertEqual(self.graph.gaps()["pages_without_an_issue"], ["p-handoff-policy"])
        self.assertEqual(self.graph.gaps()["issues_without_a_page"], ["PAY-248"])

        self.graph.save_evidence_links("PAY-248", "p-handoff-policy", "8.4% is above 5%", [])
        self.assertEqual(self.graph.gaps()["pages_without_an_issue"], [])
        self.assertEqual(
            self.related("PAY-248")["p-handoff-policy"],
            ["p-handoff-policy applies to PAY-248: 8.4% is above 5%"],
        )

    def test_supporting_records_exclude_unrelated_pages(self):
        for page in ("p-release-policy", "p-rel-310", "p-recovery-policy"):
            self.read("docs.get_page", page_id=page)
        self.read("chat.get_channel", name_or_id="mobile-release")
        self.read("issues.get", key="REL-310")
        self.graph.save_evidence_links("REL-310", "p-release-policy", "a reason", ["p-rel-310"])

        records = self.graph.get_supporting_records("REL-310", "p-release-policy")
        found = {record.get("key") or record["id"] for record in records}
        self.assertLessEqual({"REL-310", "p-release-policy", "p-rel-310"}, found)
        self.assertIn("channel", {record["type"] for record in records})
        self.assertNotIn("p-recovery-policy", found)

    def test_a_corrected_issue_replaces_the_old_one(self):
        self.graph.save_evidence_links("REL-310", "p-first", "wrong", ["p-old"])
        self.graph.save_evidence_links("PAY-248", "p-pay", "payment", [])
        self.graph.save_evidence_links("REL-310", "p-second", "right", [])
        links = self.graph.get_links("applies to")
        self.assertEqual(self.graph.count_links("applies to"), 2)
        self.assertEqual([link["to_id"] for link in links], ["PAY-248", "REL-310"])
        self.assertEqual(links[1]["from_id"], "p-second")
        self.assertEqual(links[1]["reason"], "right")
        self.assertEqual(self.graph.get_links("is needed for"), [])

    def test_a_space_with_no_page_is_a_gap(self):
        self.read("docs.list_spaces")
        self.read("docs.search", query="policy")
        self.assertEqual(self.graph.gaps()["spaces_without_a_page"], ["sp-eng"])

    def test_label_suggestions_are_local_and_require_an_open_active_issue(self):
        self.read("issues.search", query="checkout")
        self.read("issues.get", key="PAY-241")  # Resolved
        self.assertEqual(suggest_issue_labels(self.workplace), [])
        self.read("issues.get", key="PAY-248")
        self.read("issues.get", key="VEND-67")
        calls = self.api.calls_made
        self.assertEqual(
            suggest_issue_labels(self.workplace), ["payments", "vendor", "apac", "renewal"]
        )
        self.assertEqual(self.api.calls_made, calls)
        self.read("issues.search", query="PAYMENTS")
        self.assertNotIn("payments", suggest_issue_labels(self.workplace))
        self.assertFalse(self.graph.get("PAY-251")["is_complete"])

    def test_without_tracing_reads_still_build_links_and_create_no_logs(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "graph.sqlite"
            graph = WorkplaceGraph(path)
            reader = WorkplaceReader(self.api, graph, max_calls=120)
            reader.read("issues.get", {"key": "RELI-118"})
            reader.read("chat.get_channel", {"name_or_id": "storage-oncall"})
            self.assertIn("m-reli-1", {row["id"] for row in graph.get_related("RELI-118")})
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_the_same_read_is_made_once(self):
        self.read("issues.get", key="PAY-248")
        again = self.read("issues.get", key="PAY-248")
        self.assertTrue(again["from_memory"])
        self.assertEqual(self.api.calls_made, 1)

    def test_a_channel_is_read_once_by_name_or_id(self):
        self.read("chat.get_channel", name_or_id="storage-oncall")
        self.assertTrue(
            self.read("chat.get_channel", name_or_id="ch-storage-oncall")["from_memory"]
        )
        self.assertEqual(self.api.calls_made, 1)

    def test_a_search_result_does_not_replace_an_opened_record(self):
        self.read("issues.get", key="RELI-118")
        self.read("issues.search", query="backup")
        self.assertTrue(self.graph.get("RELI-118")["is_complete"])
        self.assertFalse(self.graph.get("RELI-109")["is_complete"])

    def test_page_excerpt_upgrades_to_complete_and_stays_complete(self):
        page_id = "p-recovery-policy"
        self.read("docs.search", query="policy")
        excerpt = self.graph.get(page_id)
        self.assertFalse(excerpt["is_complete"])
        self.read("docs.get_page", page_id=page_id)
        page = self.graph.get(page_id)
        self.assertTrue(page["is_complete"])
        self.assertGreater(len(page["text"]), len(excerpt["text"]))
        self.read("docs.search", query="recovery")
        self.assertEqual(self.graph.get(page_id), page)

    def test_changes_are_refused(self):
        change = {"key": "PAY-248", "status": "Resolved"}
        self.assertFalse(self.workplace.read("issues.set_status", change)["ok"])
        self.assertEqual(self.environment.snapshot(), self.environment.initial_snapshot())

    def test_a_strange_operation_is_refused_and_does_not_crash(self):
        for operation in (["issues.get"], {}, None):
            self.assertFalse(self.workplace.read(operation, {})["ok"])

    def test_a_chosen_issue_without_a_chat_search_has_a_warning(self):
        self.read("issues.get", key="PAY-248")
        self.read("docs.get_page", page_id="p-handoff-policy")
        self.api._max_calls = self.api.calls_made  # No workspace calls are left.
        issue = {
            "issue_key": "PAY-248",
            "source_id": "p-handoff-policy",
            "selection_reason": "test",
            "required_outcomes": ["Update status"],
            "grading_feasibility": {"verifiable": "status", "limitations": ""},
            "supporting_record_ids": [],
        }
        tools = ExplorerTools(self.workplace, self.graph)
        outcome = tools.run("choose_issue", issue)
        self.assertTrue(outcome["ok"])
        self.assertIn("messages may be missing", outcome["warning"])

    def test_a_plain_word_is_a_channel_name_only_with_a_hash(self):
        def record(id, type, name, text):
            return {
                "id": id, "type": type, "name": name, "title": "", "status": "", "text": text,
                "is_complete": True, "data": {}, "container_id": "",
            }  # fmt: skip

        self.graph.save(record("c1", "channel", "general", ""))
        self.graph.save(record("p1", "page", "", "Give a general update."))
        self.graph.save(record("p2", "page", "", "Post in #general."))
        self.assertEqual(list(self.related("c1")), ["p2"])


if __name__ == "__main__":
    unittest.main()
