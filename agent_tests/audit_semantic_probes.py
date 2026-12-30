"""Cross-check automatic semantic warnings against full replay on a saved run.

Run python -m agent_tests.audit_semantic_probes .runs/<folder> from the repo root.
Agreement confirms how the grader scores the example. Inspect the underlying policy
before treating an automatic expectation as a business requirement.
"""

import argparse
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

from agents.editing.grader_checks import replace_together
from agents.editing.semantic_probes import semantic_findings
from taskgen.validation import BundleValidator


def audit(task, validator):
    """Change a single destination at a time, starting again from the original task."""
    if not validator.validate(task)["valid"]:
        raise ValueError(f"Invalid baseline: {task['title']}")
    for finding in semantic_findings(task):
        trial = deepcopy(task)
        step = trial["witness"][finding["step"] - 1]
        original = step["arguments"]["body"]
        changed = replace_together(original, finding["replacements"])
        step["arguments"]["body"] = changed
        report = validator.validate(trial)
        checks = {check["name"]: check["passed"] for check in report["checks"]}
        accepted = checks["witness_satisfies_criteria"] if checks["witness_replays"] else None
        yield {
            "task": task["title"],
            "operation": step["operation"],
            **finding,
            "original": original,
            "alternative": changed,
            "replay_accepted": accepted,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("--profiles-dir", type=Path, default=Path("profiles"))
    args = parser.parse_args()
    profile = json.loads((args.run / "run_result.json").read_text())["profile_id"]
    tasks = json.loads((args.run / "task_suite.json").read_text())["tasks"]
    validator = BundleValidator(profile, args.profiles_dir)
    rows = [row for task in tasks for row in audit(task, validator)]
    (args.run / "semantic_audit.json").write_text(
        json.dumps(rows, indent=2, ensure_ascii=False) + "\n"
    )
    print("Tasks with warnings:", len({r["task"] for r in rows}), "of", len(tasks))
    print(
        "Full replays matching local scores:",
        sum(r["replay_accepted"] == r["accepted"] for r in rows),
        "of",
        len(rows),
    )
    print(Counter((r["category"], r["replay_accepted"]) for r in rows))


if __name__ == "__main__":
    main()
