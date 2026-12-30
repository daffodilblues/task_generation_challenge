"""Build a private offline review sheet. Run python -m agent_tests.review_run [run_dir]."""

import argparse
import json
from copy import deepcopy
from pathlib import Path

from agent_tests.audit_semantic_probes import audit
from agent_tests.check_witnesses import problems_in
from taskgen.environment import load_profile
from taskgen.validation import BundleValidator
from taskgen.workspace import READ_OPERATIONS, Workspace, execute_operation

ROOT = Path(__file__).resolve().parents[1]


def discussion_examples(task: dict, validator: BundleValidator, probes: list[dict]) -> list[dict]:
    """Replay saved editor examples against the final task. Show one per category."""
    examples = {}
    for probe in probes:
        step = probe.get("step")
        if type(step) is not int or not 1 <= step <= len(task["witness"]):
            continue
        original = task["witness"][step - 1]["arguments"].get("body", "")
        if not probe.get("find") or original.count(probe["find"]) != 1:
            continue  # An earlier draft can differ from the retained task.
        alternative = original.replace(probe["find"], probe["replace"], 1)
        trial = deepcopy(task)
        trial["witness"][step - 1]["arguments"]["body"] = alternative
        checks = {c["name"]: c["passed"] for c in validator.validate(trial)["checks"]}
        accepted = checks["witness_satisfies_criteria"]
        if checks["witness_replays"] and accepted != probe["should_pass"]:
            category = probe.get("category", "other")
            examples.setdefault(
                category,
                {
                    "category": category,
                    "step": step,
                    "original": original,
                    "alternative": alternative,
                    "replay_accepted": accepted,
                    "should_pass": probe["should_pass"],
                },
            )
    for row in audit(task, validator):
        if row["replay_accepted"] is not None and row["should_pass"] != row["replay_accepted"]:
            examples.setdefault(row["category"], row)
    return list(examples.values())


def inspect_task(task: dict, profile: str, probes=()) -> dict:
    """Replay in a fresh sandbox so the reviewer can inspect what each read returned."""
    profiles = ROOT / "profiles"
    workspace = Workspace(load_profile(profile, profiles), max_calls=200)
    validator = BundleValidator(profile, profiles)
    report = validator.validate(task)
    issues = [check["detail"] for check in report["checks"] if not check["passed"]]
    issues.extend(problems_in(task, profile))
    reads, writes = [], []
    for number, step in enumerate(task["witness"], 1):
        result = execute_operation(workspace, step["operation"], step["arguments"])
        item = {"number": number, **step}
        if not result["ok"]:
            issues.append(f"Step {number} failed: {result['error']}")
            break
        if step["operation"] in READ_OPERATIONS:
            data = result["result"]
            if data.get("count") == 0:
                issues.append(f"Step {number} returned no matches")
            reads.append({**item, "result": data})
        else:
            writes.append(item)
    return {
        "title": task["title"],
        "instruction": task["instruction"],
        "criteria": task["grader"]["criteria"],
        "reads": reads,
        "writes": writes,
        "warnings": issues,
        "examples": discussion_examples(task, validator, probes) if report["valid"] else [],
    }


def build(folder: Path) -> Path:
    run = json.loads((folder / "run_result.json").read_text())
    tasks = json.loads((folder / "task_suite.json").read_text())["tasks"]
    probes = {}
    trace = folder / "trace.jsonl"
    if trace.exists():
        with trace.open() as events:
            for line in events:
                event = json.loads(line)
                if event.get("tool") in ("accept_task", "revise_task") and event.get(
                    "outcome", {}
                ).get("ok"):
                    request = event["input"]
                    probes[request["issue_key"]] = request.get("probes", [])
    reviewed = []
    for task in tasks:
        key = next(
            (
                step["arguments"].get("key")
                for step in task["witness"]
                if step["operation"].startswith("issues.")
                and step["operation"] not in READ_OPERATIONS
            ),
            None,
        )
        reviewed.append(inspect_task(task, run["profile_id"], probes.get(key, [])))
    data = {"name": folder.name, "tasks": reviewed}
    # Prevent record text from closing the HTML data block.
    encoded = json.dumps(data, ensure_ascii=False).replace("<", r"\u003c")
    template = Path(__file__).with_name("review_run.html").read_text()
    output = folder / "review.html"
    output.write_text(template.replace("REVIEW_DATA", encoded), encoding="utf-8")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, nargs="?")
    folder = parser.parse_args().folder
    if folder is None:
        latest = max((ROOT / ".runs").glob("*/task_suite.json"), key=lambda p: p.stat().st_mtime)
        folder = latest.parent
    print(build(folder))
