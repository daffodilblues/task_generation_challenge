"""Score a saved discovery run offline. No model, workspace calls or grading of drafts.

Saved graph -> actual handoff records -> compare with a human-reviewed reference set
Saved trace -> discovery coverage and cost -> JSON report with individual reasons
"""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from agent_tests.compare_discovery import measure
from graph.workplace_graph import WorkplaceGraph

REFERENCE = Path(__file__).with_name("enterprise_selection.json")


def score_selection(graph: WorkplaceGraph, cases: dict) -> dict:
    """Check issue identity, source and handoff separately. Reasons need human review."""
    links = graph.get_links("applies to")
    selected = {link["to_id"]: link for link in links}
    if len(selected) != len(links):
        raise ValueError("Multiple primary sources for one selected issue")

    results = []
    for key, link in selected.items():
        source = link["from_id"]
        case = cases.get(key)
        records = graph.get_supporting_records(key, source)
        ids = {r["key"] if r["type"] == "issue" else r["id"] for r in records}
        messages = {r["id"] for r in records if r["type"] == "message"}
        required = {key, source}
        if case:
            required.update(case["evidence"])
        results.append(
            {
                "issue": key,
                "source": source,
                "source_matches": bool(case and case["source"] == source),
                "missing_records": sorted(required - ids),
                "additional_messages": sorted(messages - required),
                "review_against": case["check"]
                if case
                else "Outside the reference set. Review manually.",
                "reason": link["reason"],
            }
        )

    return {
        "reference_issues": len(cases),
        "matched_issues": len(cases.keys() & selected.keys()),
        "missed": sorted(cases.keys() - selected.keys()),
        "outside_reference": sorted(selected.keys() - cases.keys()),
        "correct_pairs": sum(row["source_matches"] for row in results),
        "complete_handoffs": sum(
            row["source_matches"] and not row["missing_records"] and bool(row["reason"].strip())
            for row in results
        ),
        "selections": results,
    }


def evaluate(directory: Path, reference: Path = REFERENCE) -> dict:
    """Run against a snapshot so even graph initialization cannot modify the original."""
    metrics = measure(directory)
    expected = json.loads(reference.read_text())
    if metrics["profile"] != expected["profile"]:
        raise ValueError("Choose a reference set for the recorded profile")
    graph = WorkplaceGraph(Path(":memory:"))
    uri = (directory / "graph.sqlite").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as saved:
        saved.backup(graph._db)
    return {**metrics, **score_selection(graph, expected["cases"])}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.directory, args.reference), indent=2, ensure_ascii=False))
