"""Offline audit of a saved discovery run. The label experiment uses observed records only."""

import json
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path

from agents.limits import WORKSPACE_CALL_LIMIT, WRITING_RESERVE
from graph.graph_viewer import viewer_profile
from taskgen.workspace import Workspace


def audit(path):
    events = [json.loads(line) for line in (path / "graph.jsonl").read_text().splitlines()]
    env = viewer_profile(events[0]["profile_id"])
    with sqlite3.connect((path / "graph.sqlite").resolve().as_uri() + "?mode=ro", uri=True) as db:
        found = {
            key: json.loads(data)
            for key, data in db.execute("SELECT id,data FROM records WHERE type='issue'")
        }
        selected = {row[0] for row in db.execute("SELECT to_id FROM links WHERE type='applies to'")}
    # Replay additional searches on a separate workspace. Never update the saved graph.
    remaining = (
        WORKSPACE_CALL_LIMIT
        - WRITING_RESERVE
        - sum(e.get("cost", 0) for e in events if e["event"] == "workspace_read")
    )
    workspace = Workspace(env, WORKSPACE_CALL_LIMIT)
    terms = {}
    for event in events:
        if (
            event["event"] in {"node", "update"}
            and event["type"] == "issue"
            and event.get("is_complete", event.get("is_open"))
        ):
            labels = found[event["id"]].get("labels", [])
            if labels:
                terms.setdefault(labels[0], None)
    extra = set()
    probes = {}
    for term in terms:
        if workspace.calls_made >= remaining:
            break
        hits = workspace.issues.search(query=term)["results"]
        new = {hit["key"] for hit in hits} - found.keys() - extra
        probes[term] = sorted(new)
        extra.update(new)

    # Only the evaluator reads the complete inventory to score baseline and extra results.
    seed = env.initial_snapshot()
    tickets = {t["key"]: t for t in seed["issues"]["tickets"]}
    messages = seed["chat"]["messages"]

    def describe(keys):
        keys = sorted(keys)
        return {
            "count": len(keys),
            "status": dict(Counter(tickets[k]["status"] for k in keys)),
            "with_key_in_chat": sum(
                any(
                    re.search(rf"(?<![\w-]){re.escape(k)}(?![\w-])", m["body"], re.IGNORECASE)
                    for m in messages
                )
                for k in keys
            ),
            "with_comments": sum(
                any(c["ticket_key"] == k for c in seed["issues"]["comments"]) for k in keys
            ),
            "active": [k for k in keys if tickets[k]["status"] != "Resolved"],
        }

    missed = tickets.keys() - found.keys()
    return {
        "selected": describe(selected),
        "found_unselected": describe(found.keys() - selected),
        "unseen": describe(missed),
        "extra_searches": probes,
        "additional": describe(extra),
        "still_unseen": describe(missed - extra),
    }


if __name__ == "__main__":
    print(json.dumps(audit(Path(sys.argv[1])), indent=2))
