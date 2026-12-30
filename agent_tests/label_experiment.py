"""Replay enterprise_operations reads with optional label searches, without a model.

Run python -m agent_tests.label_experiment RUN_DIRECTORY. The recorded model's later
requests stay fixed, so this measures retrieval only, not changes in selection.
"""

import json
import sys
from pathlib import Path

from agents.explorer.progress import suggest_issue_labels
from agents.limits import WORKSPACE_CALL_LIMIT, WRITING_RESERVE
from graph.workplace_graph import WorkplaceGraph
from graph.workplace_reader import WorkplaceReader
from taskgen.environment import load_profile
from taskgen.workspace import Workspace

ROOT = Path(__file__).resolve().parents[1]
PROFILE = "enterprise_operations"


def replay(path: Path, extra_limit: int) -> dict:
    events = [json.loads(line) for line in (path / "graph.jsonl").read_text().splitlines()]
    if events[0].get("profile_id") != PROFILE or events[-1]["event"] != "run_finished":
        raise ValueError("Supply a completed enterprise_operations run")
    baseline = sum(e["cost"] for e in events if e["event"] == "workspace_read")
    allowance = min(extra_limit, WORKSPACE_CALL_LIMIT - WRITING_RESERVE - baseline)
    graph = WorkplaceGraph(Path(":memory:"))
    workspace = Workspace(load_profile(PROFILE, ROOT / "profiles"), WORKSPACE_CALL_LIMIT)
    reader = WorkplaceReader(workspace, graph, WORKSPACE_CALL_LIMIT)
    turn = 0
    probes = []
    for event in events:
        if event["event"] == "workspace_read":
            reader.read(event["operation"], event["arguments"])
        if event["event"] != "progress" or event["agent"] not in ("Explorer", "Lead"):
            continue
        turn += 1
        if event["turns_left"] < 2 or len(probes) >= allowance:
            continue
        # At most two per turn. Keep a later turn for checking the evidence.
        for term in suggest_issue_labels(reader)[: min(2, allowance - len(probes))]:
            before = graph.size().get("issue", 0)
            reader.read("issues.search", {"query": term})
            probes.append((turn, term, graph.size().get("issue", 0) - before))
    tickets = graph._query("SELECT id,status FROM records WHERE type='issue'")
    active = sorted(t["id"] for t in tickets if t["status"] != "Resolved")
    return {"reads": reader.calls_made, "found": len(tickets), "active": active, "probes": probes}


if __name__ == "__main__":
    path = Path(sys.argv[1])
    baseline = replay(path, 0)
    for limit in (0, 2, 4, 8, 9):
        result = replay(path, limit)
        print(
            "Reads",
            result["reads"],
            "found",
            result["found"],
            "active",
            len(result["active"]),
            "new active",
            sorted(set(result["active"]) - set(baseline["active"])),
        )
        print(result["probes"])
