"""Check the matched fixtures and the offline scoring independently of paid runs."""

import tempfile
import unittest
from pathlib import Path

from agent_tests.compare_discovery import measure
from agent_tests.discovery_profiles import PROFILES, fixture
from graph.workplace_graph import WorkplaceGraph
from tracing.trace import Trace


class ProfileComparisonTest(unittest.TestCase):
    def test_only_the_location_of_the_decisions_changes(self):
        first, expected = fixture("engineering_rfcs")
        second, other = fixture("engineering_chat")
        self.assertEqual(expected, other)
        self.assertEqual(len(expected), 12)
        self.assertEqual(first.table("issues.tickets"), second.table("issues.tickets"))
        self.assertEqual(len(first.table("issues.tickets")), 16)
        self.assertEqual(second.table("docs.pages"), [])
        self.assertEqual(first.table("docs.spaces"), second.table("docs.spaces"))
        self.assertEqual(first.table("chat.channels"), second.table("chat.channels"))
        pages = {p["id"]: p["body"] for p in first.table("docs.pages")}
        chat = {m["id"]: m["body"] for m in second.table("chat.messages")}
        self.assertEqual({key: chat[key] for key in pages}, pages)
        self.assertEqual(len(pages), 4)
        for message in first.table("chat.messages"):
            self.assertIn(message, second.table("chat.messages"))

    def test_wrong_sources_and_threshold_equality_are_separate_failures(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            trace = Trace(path)
            trace.record("run_started", profile_id=PROFILES[0])
            graph = WorkplaceGraph(path / "graph.sqlite")
            graph.save_evidence_links("RELEASE-150", "decision-release", "above", [])
            graph.save_evidence_links("STORAGE-160", "decision-release", "wrong source", [])
            graph.save_evidence_links("STORAGE-162", "decision-storage", "equal", [])
            trace.record("run_finished")
            result = measure(path)
            self.assertEqual(result["correct_pairs"], 1)
            self.assertEqual(result["wrong_source"], ["STORAGE-160"])
            self.assertEqual(result["ineligible"], ["STORAGE-162"])
            self.assertEqual(len(result["missed"]), 10)
