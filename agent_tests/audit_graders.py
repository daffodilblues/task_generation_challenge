"""Offline grader probes. Run python -m agent_tests.audit_graders .runs/<run>.

Replay one edited destination at a time. Inspect flagged examples against the
instruction before calling them defects. A value may be optional or a format
may be prescribed. No model calls or changes to the original suite.
"""

import argparse
import json
from copy import deepcopy
from pathlib import Path

from agents.editing.numeric_edits import edits
from taskgen.validation import BundleValidator

ROOT = Path(__file__).resolve().parents[1]
def audit(task, validator):
    """Use the final criteria result, since full validation also tests write necessity."""
    if not validator.validate(task)["valid"]:
        raise ValueError(f"Invalid original witness or task: {task['title']}")
    for index, step in enumerate(task["witness"]):
        body = step["arguments"].get("body", "")
        for kind, expected, before, after in edits(body):
            trial = deepcopy(task)
            trial["witness"][index]["arguments"]["body"] = body.replace(before, after, 1)
            checks = {c["name"]: c["passed"] for c in validator.validate(trial)["checks"]}
            yield {
                "task": task["title"],
                "step": index + 1,
                "operation": step["operation"],
                "case": kind,
                "before": before,
                "after": after,
                "expected": expected,
                "accepted": checks["witness_satisfies_criteria"]
                if checks["witness_replays"]
                else None,
            }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--profiles-dir", type=Path, default=ROOT / "profiles")
    args = parser.parse_args()
    profile = json.loads((args.run / "run_result.json").read_text())["profile_id"]
    tasks = json.loads((args.run / "task_suite.json").read_text())["tasks"]
    validator = BundleValidator(profile, args.profiles_dir)
    rows = [row for task in tasks for row in audit(task, validator)]
    (args.run / "grader_audit.json").write_text(
        json.dumps(rows, indent=2, ensure_ascii=False) + "\n"
    )
    print(f"Probed {len({r['task'] for r in rows})}/{len(tasks)} tasks")
    print("Replay failures:", sum(r["accepted"] is None for r in rows))
    for kind in sorted({r["case"] for r in rows}):
        cases = [r for r in rows if r["case"] == kind and r["accepted"] is not None]
        correct = sum(r["expected"] == r["accepted"] for r in cases)
        print(f"{kind}: {correct}/{len(cases)} as expected")


if __name__ == "__main__":
    main()
