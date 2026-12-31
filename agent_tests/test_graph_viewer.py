"""Graph events -> reconstruct records and links -> compare against persisted SQLite."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from agents.explorer.page_issue_finder import PageIssueFinder
from graph.graph_viewer import ROOT, discover, follow, html
from graph.workplace_graph import WorkplaceGraph
from graph.workplace_reader import WorkplaceReader
from taskgen.environment import load_profile
from taskgen.workspace import Workspace
from tracing.trace import Trace


class ViewerTest(unittest.TestCase):
    def test_old_replay_flags_are_translated_without_rewriting_the_trace(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "graph.jsonl"
            events = [
                {"event": "node", "type": "page", "is_open": False},
                {"event": "update", "type": "page", "is_open": True},
                {"event": "run_finished"},
            ]
            original = "".join(json.dumps(event) + "\n" for event in events)
            path.write_text(original)
            replay = []
            follow(path, replay.append)
            self.assertFalse(replay[0]["is_complete"])
            self.assertTrue(replay[1]["is_complete"])
            self.assertEqual(path.read_text(), original)

    def test_discovery_records_explorer_plan_before_execution_and_replays_without_model(self):
        action = SimpleNamespace(
            type="function_call",
            name="read_workplace",
            call_id="search",
            arguments=json.dumps({"operation": "chat.search", "arguments": {"query": "release"}}),
        )
        with tempfile.TemporaryDirectory() as folder, patch("graph.graph_viewer.Model") as model:
            path = Path(folder)
            model.return_value.ask.side_effect = [
                SimpleNamespace(output=[action]),
                RuntimeError("stop"),
            ]
            with self.assertRaisesRegex(RuntimeError, "stop"):
                discover(path)
            events = []
            follow(path / "graph.jsonl", events.append)
            self.assertEqual(events[-1]["event"], "run_failed")
            steps = [e for e in events if e["event"] in {"request", "plan"}]
            self.assertEqual(steps[0]["operation"], "docs.list_spaces")
            self.assertEqual(steps[1]["actions"][0]["input"], json.loads(action.arguments))
            self.assertEqual(steps[2]["operation"], "chat.search")
            replay = []
            follow(path / "graph.jsonl", replay.append)
            self.assertEqual(events, replay)
            self.assertEqual(model.return_value.ask.call_count, 2)

    def test_explorer_exchange_pairs_same_tool_calls_in_order_and_excludes_other_agents(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            trace = Trace(path)
            trace.record(
                "instructions", agent="Explorer", system="List spaces", tools=[{"name": "read"}]
            )
            first = {"role": "user", "content": "Choose a source"}
            trace.record("model_request", agent="Explorer", new_message=first)
            calls = [
                {"type": "function_call", "call_id": key, "name": "read", "arguments": "{}"}
                for key in ("a", "b")
            ]
            trace.record("model_reply", agent="Explorer", output=calls, usage={"input_tokens": 10})
            trace.record("tool_call", agent="Reviewer", tool="read", outcome={"text": "unrelated"})
            for value in ("α", "β"):
                trace.record("tool_call", agent="Explorer", tool="read", outcome={"text": value})
            progress = {"role": "user", "content": "Progress"}
            trace.record("model_request", agent="Explorer", new_message=progress)
            trace.record("run_finished")
            events = []
            follow(path / "graph.jsonl", events.append)
            start, reply, second = [e for e in events if e["event"].startswith("model_")]
            self.assertEqual(
                start["messages"], [{"role": "developer", "content": "List spaces"}, first]
            )
            self.assertEqual(start["tools"], [{"name": "read"}])
            self.assertEqual(reply["output"], calls)
            self.assertEqual(reply["usage"]["input_tokens"], 10)
            self.assertEqual(
                second["messages"],
                [
                    {"type": "function_call_output", "call_id": "a", "output": '{"text": "α"}'},
                    {"type": "function_call_output", "call_id": "b", "output": '{"text": "β"}'},
                    progress,
                ],
            )

    def test_inventory_is_viewer_only_and_comments_require_an_open_issue(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            trace = Trace(path)
            trace.record("run_started", profile_id="enterprise_operations")
            graph = WorkplaceGraph(path / "graph.sqlite", trace)
            workspace = Workspace(load_profile("enterprise_operations", ROOT / "profiles"), 120)
            reader = WorkplaceReader(workspace, graph, 120, trace)
            reader.read("issues.search", {"query": "PAY-248"})
            result = reader.read("issues.get", {"key": "PAY-248"})["result"]
            trace.record("run_finished")
            events = []
            follow(path / "graph.jsonl", events.append)
            inventory = events[0]["inventory"]
            self.assertEqual(len(inventory), 119)
            self.assertEqual(sum(r["type"] == "comment" for r in inventory), 6)
            self.assertFalse(any("body" in r for r in inventory))
            self.assertNotIn('"inventory"', (path / "graph.jsonl").read_text())
            excerpt, opened = [
                e for e in events if e.get("id") == "PAY-248" and e["event"] in ("node", "update")
            ]
            self.assertNotIn("comments", excerpt)
            self.assertEqual(opened["comments"], result["comments"])
            self.assertEqual(opened["description"], result["issue"]["description"])
            self.assertEqual(graph.size(), {"issue": 1})
            self.assertEqual(workspace.calls_made, 2)

    def test_replay_matches_database_after_correction_and_cache_hit(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            trace = Trace(path)
            graph = WorkplaceGraph(path / "graph.sqlite", trace)
            workspace = Workspace(load_profile("enterprise_operations", ROOT / "profiles"), 120)
            reader = WorkplaceReader(workspace, graph, 120, trace)
            finder = PageIssueFinder(reader, graph, trace, 80)
            reader.read("docs.list_spaces", {})
            reader.read("docs.search", {"query": "policy"})
            finder.find_issues_for_page("p-handoff-policy")
            reader.read("docs.list_spaces", {})
            graph.save_evidence_links("PAY-248", "p-release-policy", "wrong", ["sp-ops"])
            graph.save_evidence_links("PAY-248", "p-handoff-policy", "corrected", [])
            trace.record("run_finished", workspace_calls_left=reader.calls_left)
            events = []
            follow(path / "graph.jsonl", events.append)
            nodes, links = {}, set()
            for event in events:
                kind = event["event"]
                if kind in {"node", "update"}:
                    nodes[event["id"]] = int(event["is_complete"])
                elif kind == "link":
                    links.add((event["source"], event["target"], event["type"]))
                elif kind == "clear_references":
                    links = {l for l in links if l[2] != "names" or event["id"] not in l[:2]}
                elif kind == "clear_selection":
                    links = {
                        l
                        for l in links
                        if l[1] != event["id"] or l[2] not in {"applies to", "is needed for"}
                    }
            with sqlite3.connect(path / "graph.sqlite") as db:
                self.assertEqual(nodes, dict(db.execute("SELECT id,is_complete FROM records")))
                self.assertEqual(links, set(db.execute("SELECT from_id,to_id,type FROM links")))
            reads = [e for e in events if e["event"] == "workspace_read"]
            self.assertTrue(reads[-1]["cached"])
            self.assertEqual(sum(e["cost"] for e in reads), workspace.calls_made)
            self.assertEqual(len(reads), sum(e["event"] == "request" for e in events))

    def test_untrusted_titles_cannot_end_the_script(self):
        title = "</script><script>alert(1)</script>"
        page = html([{"title": title}])
        self.assertNotIn(title, page)
        self.assertIn("alert(1)", page)
