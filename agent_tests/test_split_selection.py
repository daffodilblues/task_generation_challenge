"""Verify independent histories, parallel requests and the boundary between the roles."""

import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from agent_tests.split_selection import (
    DISCOVERY_TOOLS,
    SELECTION_TOOLS,
    ExperimentTools,
    run_split,
)
from graph.workplace_graph import WorkplaceGraph
from graph.workplace_reader import WorkplaceReader
from taskgen.environment import load_profile
from taskgen.workspace import Workspace
from tracing.trace import NoOpTrace


class SplitTest(unittest.TestCase):
    def setUp(self):
        self.graph = WorkplaceGraph(Path(":memory:"))
        profile = load_profile(
            "enterprise_operations", Path(__file__).resolve().parents[1] / "profiles"
        )
        self.reader = WorkplaceReader(Workspace(profile, 120), self.graph, 120)

    def test_role_boundaries_before_and_after_refresh(self):
        discover = ExperimentTools(self.reader, self.graph, DISCOVERY_TOOLS)
        select = ExperimentTools(self.reader, self.graph, SELECTION_TOOLS)
        self.assertFalse(discover.run("choose_issue", {})["ok"])
        self.assertFalse(select.run("read_workplace", {"operation": "docs.list_spaces"})["ok"])
        self.assertIn("Wait", select.run("choose_issue", {})["error"])
        select.can_select = True
        self.assertIn("issues.get", select.run("choose_issue", {})["error"])
        self.assertEqual(self.reader.calls_made, 0)

    def test_parallel_turns_share_no_messages_and_too_few_choices_stop_run(self):
        barrier = threading.Barrier(2, timeout=5)
        calls = {"Explorer Discovery": [], "Explorer Selection": []}

        def respond(agent, messages, tools):
            history = calls[agent]
            history.append(list(messages))
            names = {tool["name"] for tool in tools}
            if agent == "Explorer Discovery":
                self.assertEqual(names, DISCOVERY_TOOLS)
                if len(history) == 5:
                    barrier.wait()
            else:
                self.assertEqual(names, SELECTION_TOOLS)
                if len(history) == 1:
                    barrier.wait()
            return SimpleNamespace(output=[])

        model = Mock()
        model.ask.side_effect = respond
        with self.assertRaisesRegex(RuntimeError, "only 0 issues chosen"):
            run_split(model, self.reader, self.graph, NoOpTrace())
        self.assertEqual(len(calls["Explorer Discovery"]), 5)
        selector = calls["Explorer Selection"]
        self.assertEqual(len(selector), 3)
        self.assertEqual(len(selector[0]), 2)
        self.assertIn("graph_update", selector[1][-1]["content"])
        self.assertEqual(self.reader.calls_made, 1)
