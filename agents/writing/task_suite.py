"""Validate incoming tasks and preserve a complete fallback suite.

Submission -------------------------> individual validation -> current tasks
                                                           |
Suite checkpoint <----------- suite validation <-----------+
       |
Editor revisions -> validate updated checkpoint -> final suite
       +------------- fall back if invalid ----------^
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any, cast

from agents.limits import VALIDATION_LIMIT, LimitReached
from agents.types import Task, TasksByIssue
from taskgen.workspace import MUTATION_OPERATIONS
from tracing.trace import Trace


class TaskSuite:
    def __init__(self, validate: Callable[[dict[str, Any]], dict[str, Any]], trace: Trace):
        self._validate = validate
        self._trace = trace
        self._lock = threading.Lock()
        self.tasks: TasksByIssue = {}  # The latest version of each task, by issue key.
        self.checkpoint: TasksByIssue = {}  # Latest ten safe to return together.
        self.validation_attempts = 0

    def add(
        self,
        issue_key: str,
        task: dict[str, Any],
        *,
        check_edit: Callable[[Task, bool], list[str]] | None = None,
    ) -> list[str]:
        """Validate every submission before replacing the current task."""
        rigid = _checks_of_whole_text(task["grader"])
        if rigid:
            return [f"{rigid}: check short facts, not the whole text"]
        with self._lock:  # Writers submit tasks at the same time.
            original = self.checkpoint.get(issue_key) if check_edit else None
            replay = (
                original is not None
                and task.get("grader") != original["grader"]
                and task.get("witness") != original["witness"]
            )
            attempts_needed = 2 if replay else 1
            # A passing draft is only useful if we can still check the ten together.
            if self.validation_attempts + attempts_needed >= VALIDATION_LIMIT:
                return ["Insufficient checks left before final suite validation."]
            problems = self._validate_one(issue_key, task)
            if problems:
                return problems
            submitted = cast(Task, task)
            problems = self._clashes(issue_key, submitted)
            if not problems and check_edit:
                rejected_original = False
                if replay and original is not None:
                    passed = self._replay_original(issue_key, original, submitted)
                    if passed is None:
                        return ["Could not verify original witness. Keep the original task."]
                    rejected_original = not passed
                problems = check_edit(submitted, rejected_original)
            if not problems:
                self.tasks[issue_key] = submitted
            return problems

    def _replay_original(self, key: str, original: Task, revised: Task) -> bool | None:
        """Score the old actions under the new grader. Ablation checks are separate."""
        trial = {**revised, "witness": original["witness"]}
        self.validation_attempts += 1
        report = self._validate(trial)
        self._trace.record("original_witness_replay", issue_key=key, input=trial, report=report)
        if "error" in report:
            raise LimitReached(report["error"])
        checks = {c["name"]: c["passed"] for c in report.get("checks", [])}
        if not checks.get("witness_replays"):
            return None
        return checks.get("witness_satisfies_criteria")

    def _validate_one(self, key: str, task: dict[str, Any] | Task) -> list[str]:
        self.validation_attempts += 1
        report = self._validate(task)
        # Preserve every check for the viewer. The writer only receives _failures(report).
        self._trace.record("task_validation", issue_key=key, report=report)
        self._trace.graph_event("validation", issue_key=key, valid=report["valid"])
        return _failures(report)

    def _clashes(self, issue_key: str, task: Task) -> list[str]:
        """Writers do not see each other's tasks, so look for clashes here."""
        changed = {
            step["arguments"].get("key")
            for step in task["witness"]
            if step["operation"] in MUTATION_OPERATIONS and step["operation"].startswith("issues.")
        }
        if changed != {issue_key}:
            return [f"the witness must change {issue_key} and no other issue"]
        others = [other["title"] for key, other in self.tasks.items() if key != issue_key]
        if task["title"].strip().casefold() in [title.strip().casefold() for title in others]:
            return ["another task has this title"]
        return []

    def save_drafts(self) -> list[str]:
        """Save the ten tasks if they are valid together. Otherwise return the problems."""
        problems = self._problems_together(self.tasks)
        if not problems:
            self.checkpoint = dict(self.tasks)
        return problems

    def _problems_together(self, tasks: TasksByIssue) -> list[str]:
        if self.validation_attempts >= VALIDATION_LIMIT:
            raise LimitReached("no validation attempts are left")
        self.validation_attempts += 1
        report = self._validate({"tasks": list(tasks.values())})
        self._trace.graph_event("validation", issue_key="suite", valid=report["valid"])
        self._trace.record("suite_validation", input={"tasks": list(tasks.values())}, report=report)
        return _failures(report)


def _checks_of_whole_text(grader: Any) -> list[str]:
    """Names of checks that only one exact text can pass. The validator allows them; we do not."""
    criteria = grader.get("criteria") if isinstance(grader, dict) else None
    return [
        str(check.get("name"))
        for check in (criteria if isinstance(criteria, list) else [])
        if isinstance(check, dict)
        and isinstance(check.get("expect"), dict)
        and isinstance(check["expect"].get("body"), dict)
        and "eq" in check["expect"]["body"]
    ]


def _failures(report: dict[str, Any]) -> list[str]:
    """What the validator did not accept. Nothing means that it is valid."""
    if "error" in report:
        raise LimitReached(report["error"])  # No validation attempts are left.
    if report["valid"]:
        return []
    checks = [*report.get("checks", []), *report.get("suite_checks", [])]
    return [f"{check['name']}: {check['detail']}" for check in checks if not check["passed"]]
