"""Measure enterprise graph construction and local queries without touching the saved graph.

Saved read sequence -> in-memory replay -> candidate counts and exhaustive reference check
Saved SQLite copy   -> query counters   -> local statement counts after selection
"""

import json
import sqlite3
import sys
from pathlib import Path

from graph.reference_index import ReferenceIndex
from graph.workplace_graph import WorkplaceGraph, _mentions_name
from graph.workplace_reader import WorkplaceReader
from taskgen.environment import load_profile
from taskgen.workspace import Workspace

ROOT = Path(__file__).resolve().parents[1]


class CountingIndex(ReferenceIndex):
    def __init__(self):
        super().__init__()
        self.saves = self.pairs = self.scan_pairs = self.largest_batch = 0

    def update(self, record):
        self.saves += 1
        self.scan_pairs += len(self._known) - int(record["id"] in self._known)
        candidates = super().update(record)
        self.pairs += len(candidates)
        self.largest_batch = max(self.largest_batch, len(candidates))
        return candidates


def inspect_run(path):
    events = [json.loads(line) for line in (path / "graph.jsonl").read_text().splitlines()]
    if (
        events[0].get("profile_id") != "enterprise_operations"
        or events[-1]["event"] != "run_finished"
    ):
        raise ValueError("Supply a completed enterprise_operations run")
    graph = WorkplaceGraph(Path(":memory:"))
    index = CountingIndex()
    graph._references = index
    seed = load_profile("enterprise_operations", ROOT / "profiles")
    reader = WorkplaceReader(Workspace(seed, 120), graph, 120)
    for event in events:
        if event["event"] == "workspace_read":
            reader.read(event["operation"], event["arguments"])

    # Membership, guesses and explorer choices are outside the text matching algorithm.
    rows = graph._query("SELECT * FROM records")
    exhaustive = {
        (a["id"], b["id"])
        for a in rows
        for b in rows
        if a["id"] != b["id"] and _mentions_name(a, b)
    }
    replayed = set(
        graph._db.execute("SELECT from_id,to_id FROM links WHERE type='names'").fetchall()
    )
    saved = WorkplaceGraph(Path(":memory:"))
    with sqlite3.connect((path / "graph.sqlite").resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.backup(saved._db)
        recorded = set(db.execute("SELECT from_id,to_id FROM links WHERE type='names'"))
    if exhaustive != recorded or exhaustive != {tuple(r) for r in replayed}:
        raise AssertionError("Saved graph, replay and exhaustive reference check disagree")
    print(f"{index.saves} saves, {index.pairs} candidate pairs vs {index.scan_pairs} scanning all")
    print(f"Largest candidate batch: {index.largest_batch}. Final names links: {len(recorded)}")

    def load_handoff_records():
        for link in saved.get_links("applies to"):
            saved.get_supporting_records(link["to_id"], link["from_id"])

    print("Final snapshot, SQL statements per invocation")
    for name, operation in [
        ("gaps", saved.gaps),
        ("evidence(RELI-118)", lambda: saved.evidence("RELI-118")),
        ("count_links", lambda: saved.count_links("applies to")),
        ("handoff records", load_handoff_records),
        ("get_candidate_issues", saved.get_candidate_issues),
        ("needs_shortlist", saved.needs_shortlist),
    ]:
        statements = []
        saved._db.set_trace_callback(statements.append)
        operation()
        saved._db.set_trace_callback(None)
        print(name, len(statements))


if __name__ == "__main__":
    inspect_run(Path(sys.argv[1]))
