"""Compare saved explorer runs offline with python -m agent_tests.compare_discovery RUN_DIR ..."""

import json
import sqlite3
import sys
from pathlib import Path

from agent_tests.discovery_profiles import PROFILES, fixture
from graph.graph_viewer import viewer_inventory


def measure(directory):
    events = [json.loads(line) for line in (directory / "graph.jsonl").read_text().splitlines()]
    if events[-1]["event"] not in {"run_finished", "run_failed"}:
        raise ValueError(f"Run has not finished in {directory}")
    profile = events[0]["profile_id"]
    inventory, comments = viewer_inventory(profile)
    with sqlite3.connect(
        (directory / "graph.sqlite").resolve().as_uri() + "?mode=ro", uri=True
    ) as db:
        records = list(db.execute("SELECT id,type,is_complete FROM records"))
        selected = dict(db.execute("SELECT to_id,from_id FROM links WHERE type='applies to'"))
    issues = {key: opened for key, kind, opened in records if kind == "issue"}
    embedded = sum(len(comments.get(key, [])) for key, opened in issues.items() if opened)
    reads = [e for e in events if e["event"] == "workspace_read" and e["cost"]]
    result = {
        "profile": profile,
        "status": events[-1]["event"],
        "turns": sum(e["event"] == "model_request" for e in events),
        "reads": sum(e["cost"] for e in reads),
        "errors": sum(not e["ok"] for e in reads),
        "empty_searches": sum(
            e["operation"].endswith(".search") and e["count"] == 0 for e in reads
        ),
        "nodes": len(records),
        "found": len(records) + embedded,
        "total": len(inventory),
        "issues_found": len(issues),
        "issues_opened": sum(issues.values()),
        "issues_total": sum(r["type"] == "issue" for r in inventory),
        "selected": len(selected),
    }
    if profile in PROFILES:
        _, expected = fixture(profile)
        result.update(
            correct_pairs=sum(expected.get(key) == source for key, source in selected.items()),
            eligible=len(expected),
            missed=sorted(expected.keys() - selected.keys()),
            ineligible=sorted(selected.keys() - expected.keys()),
            wrong_source=sorted(
                k for k in selected.keys() & expected.keys() if selected[k] != expected[k]
            ),
        )
    return result


if __name__ == "__main__":
    print(json.dumps([measure(Path(arg)) for arg in sys.argv[1:]], indent=2))
