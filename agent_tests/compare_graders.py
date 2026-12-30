"""Replay a fixed Enterprise Operations experiment without making model calls.

Run python -m agent_tests.compare_graders .runs/<run> with the December 30 run
ending in 2c533e26. Only this offline experiment knows the example records.
The generator and submitted tasks are unchanged.
"""

import argparse
import json
from copy import deepcopy
from pathlib import Path

from taskgen.validation import BundleValidator

ROOT = Path(__file__).resolve().parents[1]


def comment(task):
    return next(
        step["arguments"] for step in task["witness"] if step["operation"] == "issues.add_comment"
    )


def body_rule(task):
    return next(c["expect"] for c in task["grader"]["criteria"] if c["table"] == "issues.comments")


def compare(task, draft, example, validator):
    """Hold the final task fixed. Vary only the comment predicate and one example at a time."""
    body = comment(task)["body"]
    if body != comment(draft)["body"]:
        raise ValueError("Draft and final comment must be identical for this comparison")
    strategies = {
        "Draft": body_rule(draft)["body"],
        "Revised": body_rule(task)["body"],
        "Context": {"contains_all": example["context"]},
    }
    results = []
    for name, rule in strategies.items():
        trial = deepcopy(task)
        body_rule(trial)["body"] = rule
        if not validator.validate(trial)["valid"]:
            raise ValueError(f"{name} does not pass the unchanged control")
        for case in example["cases"]:
            if body.count(case["before"]) != 1:
                raise ValueError(f"Expected exactly one match for {case['before']!r}")
            comment(trial)["body"] = body.replace(case["before"], case["after"])
            checks = {c["name"]: c["passed"] for c in validator.validate(trial)["checks"]}
            if not checks["witness_replays"]:
                raise ValueError(f"Witness did not replay for {case['name']}")
            results.append(
                {"strategy": name, **case, "accepted": checks["witness_satisfies_criteria"]}
            )
            comment(trial)["body"] = body
    return results


def run(folder):
    examples = json.loads(Path(__file__).with_name("grader_cases.json").read_text())
    drafts = {}
    with (folder / "trace.jsonl").open() as trace:
        for event in map(json.loads, trace):
            if event.get("tool") == "submit_task" and event["outcome"]["passed"]:
                task = event["input"]
                drafts.setdefault(task["issue_key"], task)
    tasks = json.loads((folder / "task_suite.json").read_text())["tasks"]
    validator = BundleValidator("enterprise_operations", ROOT / "profiles")
    results = {}
    for key, example in examples.items():
        task = next(t for t in tasks if comment(t)["key"] == key)
        rows = compare(task, drafts[key], example, validator)
        results[key] = rows
        for strategy in dict.fromkeys(row["strategy"] for row in rows):
            trials = [r for r in rows if r["strategy"] == strategy]
            errors = [r for r in trials if r["accepted"] != r["should_pass"]]
            print(
                key,
                strategy,
                "wrong accepted",
                sum(r["accepted"] for r in errors),
                "correct rejected",
                sum(not r["accepted"] for r in errors),
            )
    (folder / "grader_comparison.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False)
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    run(parser.parse_args().folder)
