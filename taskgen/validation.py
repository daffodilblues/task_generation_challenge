"""Deterministic validity checks for generated task bundles."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .environment import load_profile
from .workspace import (
    ALL_OPERATIONS,
    MUTATION_OPERATIONS,
    READ_OPERATIONS,
    Workspace,
    execute_operation,
    operation_app,
)


ALLOWED_TABLES = {"issues.tickets", "issues.comments", "chat.messages", "docs.pages"}
ALLOWED_OPERATORS = {"eq", "contains", "contains_all", "list_contains", "list_contains_all"}
INTERNAL_ID = re.compile(r"\b(?:ch|sp|p|u|m|c)-[a-z0-9-]+\b", re.IGNORECASE)


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def _expectation_matches(actual: Any, rule: dict[str, Any]) -> bool:
    if "eq" in rule:
        return actual == rule["eq"]
    if "contains" in rule:
        return _text(rule["contains"]) in _text(actual)
    if "contains_all" in rule:
        return all(_text(item) in _text(actual) for item in rule["contains_all"])
    if "list_contains" in rule:
        return isinstance(actual, list) and rule["list_contains"] in actual
    if "list_contains_all" in rule:
        return isinstance(actual, list) and all(item in actual for item in rule["list_contains_all"])
    return False


def _criterion_matches(criterion: dict[str, Any], state: dict[str, Any]) -> bool:
    app, table = criterion["table"].split(".", 1)
    rows = state[app][table]
    matching = [
        row for row in rows
        if isinstance(row, dict)
        and all(row.get(field) == value for field, value in criterion["where"].items())
    ]
    return any(
        all(_expectation_matches(row.get(field), rule) for field, rule in criterion["expect"].items())
        for row in matching
    )


def _criteria_results(criteria: list[dict[str, Any]], state: dict[str, Any]) -> list[bool]:
    return [_criterion_matches(criterion, state) for criterion in criteria]


def _criteria_are_well_formed(criteria: Any) -> tuple[bool, str]:
    if not isinstance(criteria, list) or not 3 <= len(criteria) <= 6:
        return False, "criteria must contain 3 to 6 entries"
    names = []
    for index, criterion in enumerate(criteria, start=1):
        if not isinstance(criterion, dict):
            return False, f"criterion {index} must be an object"
        name = criterion.get("name")
        table = criterion.get("table")
        where = criterion.get("where")
        expect = criterion.get("expect")
        if not isinstance(name, str) or not name.strip():
            return False, f"criterion {index} needs a name"
        if table not in ALLOWED_TABLES:
            return False, f"criterion {index} uses unsupported table {table!r}"
        if not isinstance(where, dict) or not where:
            return False, f"criterion {index} needs a non-empty where object"
        if not isinstance(expect, dict) or not expect:
            return False, f"criterion {index} needs a non-empty expect object"
        for field, rule in expect.items():
            if not isinstance(field, str) or not isinstance(rule, dict):
                return False, f"criterion {index} has an invalid expectation"
            operators = set(rule)
            if len(operators) != 1 or not operators <= ALLOWED_OPERATORS:
                return False, f"criterion {index} must use exactly one supported operator per field"
            operator = next(iter(operators))
            if operator in {"contains_all", "list_contains_all"} and not isinstance(rule[operator], list):
                return False, f"criterion {index} operator {operator} requires a list"
        names.append(name.strip().casefold())
    if len(names) != len(set(names)):
        return False, "criterion names must be unique"
    return True, "criteria are structurally valid"


def _witness_is_well_formed(witness: Any) -> tuple[bool, str]:
    if not isinstance(witness, list) or not 6 <= len(witness) <= 20:
        return False, "witness must contain 6 to 20 operations"
    for index, action in enumerate(witness, start=1):
        if not isinstance(action, dict):
            return False, f"witness action {index} must be an object"
        if action.get("operation") not in ALL_OPERATIONS:
            return False, f"witness action {index} uses an unsupported operation"
        if not isinstance(action.get("arguments"), dict):
            return False, f"witness action {index} needs an arguments object"
    return True, "witness is structurally valid"


class BundleValidator:
    def __init__(self, profile_id: str, profiles_dir: Path):
        self.profile_id = profile_id
        self.profiles_dir = profiles_dir

    def validate(self, bundle: Any) -> dict[str, Any]:
        checks: list[dict[str, Any]] = []

        def add(name: str, passed: bool, detail: str) -> None:
            checks.append({"name": name, "passed": bool(passed), "detail": detail})

        serializable = True
        try:
            json.dumps(bundle)
        except (TypeError, ValueError):
            serializable = False
        add("json_serializable", serializable, "bundle must be JSON-compatible")

        root_ok = isinstance(bundle, dict)
        add("bundle_shape", root_ok, "bundle must be an object")
        if not root_ok:
            return self._report(checks, 0, set())

        title = bundle.get("title")
        instruction = bundle.get("instruction")
        title_ok = isinstance(title, str) and 5 <= len(title.strip()) <= 120
        instruction_ok = isinstance(instruction, str) and 80 <= len(instruction.strip()) <= 1200
        add("title", title_ok, "title must contain 5 to 120 characters")
        add("instruction", instruction_ok, "instruction must contain 80 to 1200 characters")
        no_internal_ids = isinstance(instruction, str) and INTERNAL_ID.search(instruction) is None
        add("instruction_has_no_internal_ids", no_internal_ids, "instruction must not expose internal IDs")

        grader = bundle.get("grader")
        grader_ok = isinstance(grader, dict) and set(grader) == {"criteria"}
        add("grader_shape", grader_ok, "grader must contain exactly one criteria list")
        criteria = grader.get("criteria") if grader_ok else None
        criteria_ok, criteria_detail = _criteria_are_well_formed(criteria)
        add("criteria_shape", criteria_ok, criteria_detail)

        witness = bundle.get("witness")
        witness_ok, witness_detail = _witness_is_well_formed(witness)
        add("witness_shape", witness_ok, witness_detail)

        if not witness_ok:
            return self._report(checks, 0, set())

        mutations = [
            (index, action) for index, action in enumerate(witness)
            if action["operation"] in MUTATION_OPERATIONS
        ]
        reads = [action for action in witness if action["operation"] in READ_OPERATIONS]
        mutation_apps = {operation_app(action["operation"]) for _, action in mutations}
        read_apps = {operation_app(action["operation"]) for action in reads}
        add("mutation_count", 3 <= len(mutations) <= 6, "task needs 3 to 6 durable mutations")
        add("cross_application", len(mutation_apps) >= 2, "mutations must span at least two applications")
        add("discovery_reads", len(reads) >= 3, "witness needs at least three read operations")
        add(
            "reads_cover_mutation_apps",
            mutation_apps <= read_apps,
            "every mutated application must also be read",
        )

        first_mutation = min((index for index, _ in mutations), default=len(witness))
        preread_apps = {
            operation_app(action["operation"])
            for action in witness[:first_mutation]
            if action["operation"] in READ_OPERATIONS
        }
        add(
            "discover_before_mutating",
            mutation_apps <= preread_apps,
            "read each affected application before the first mutation",
        )

        if criteria_ok:
            criterion_apps = {criterion["table"].split(".", 1)[0] for criterion in criteria}
            add(
                "criteria_cover_applications",
                len(criterion_apps) >= 2 and mutation_apps <= criterion_apps,
                "criteria must cover every mutated application and at least two applications",
            )
        else:
            add("criteria_cover_applications", False, "criteria could not be inspected")

        replay_results: list[dict[str, Any]] = []
        replay_ok = False
        final_state: dict[str, Any] | None = None
        try:
            environment = load_profile(self.profile_id, self.profiles_dir)
            workspace = Workspace(environment, max_calls=200)
            for action in witness:
                result = execute_operation(workspace, action["operation"], action["arguments"])
                replay_results.append(result)
                if not result["ok"]:
                    break
            replay_ok = len(replay_results) == len(witness) and all(row["ok"] for row in replay_results)
            final_state = environment.snapshot()
        except Exception as exc:
            replay_results.append({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        first_error = next((row.get("error") for row in replay_results if not row.get("ok")), None)
        add("witness_replays", replay_ok, "witness replay succeeded" if replay_ok else str(first_error))

        if criteria_ok:
            initial = load_profile(self.profile_id, self.profiles_dir).initial_snapshot()
            initial_results = _criteria_results(criteria, initial)
            add(
                "untouched_seed_fails",
                not any(initial_results),
                f"{sum(initial_results)} of {len(initial_results)} criteria already pass on the seed",
            )
            final_results = _criteria_results(criteria, final_state) if replay_ok and final_state else []
            add(
                "witness_satisfies_criteria",
                bool(final_results) and all(final_results),
                f"{sum(final_results)} of {len(criteria)} criteria pass after replay",
            )
        else:
            add("untouched_seed_fails", False, "criteria could not be evaluated")
            add("witness_satisfies_criteria", False, "criteria could not be evaluated")

        ablations_ok = bool(criteria_ok and replay_ok and mutations)
        ablation_detail = "every mutation is required"
        if ablations_ok:
            for omitted_index, omitted_action in mutations:
                probe_environment = load_profile(self.profile_id, self.profiles_dir)
                probe_workspace = Workspace(probe_environment, max_calls=200)
                probe_replay_ok = True
                for index, action in enumerate(witness):
                    if index == omitted_index:
                        continue
                    result = execute_operation(probe_workspace, action["operation"], action["arguments"])
                    if not result["ok"]:
                        probe_replay_ok = False
                        ablation_detail = (
                            f"omitting mutation {omitted_index + 1} made another witness action invalid"
                        )
                        break
                if not probe_replay_ok:
                    ablations_ok = False
                    break
                probe_results = _criteria_results(criteria, probe_environment.snapshot())
                if all(probe_results):
                    ablations_ok = False
                    ablation_detail = (
                        f"mutation {omitted_index + 1} ({omitted_action['operation']}) is not required"
                    )
                    break
        else:
            ablation_detail = "ablation checks require a replayable witness and valid criteria"
        add("every_mutation_is_required", ablations_ok, ablation_detail)

        return self._report(checks, len(mutations), mutation_apps)

    @staticmethod
    def _report(
        checks: list[dict[str, Any]],
        mutation_count: int,
        mutation_apps: set[str],
    ) -> dict[str, Any]:
        passed = sum(1 for check in checks if check["passed"])
        return {
            "valid": bool(checks and passed == len(checks)),
            "summary": {
                "passed_checks": passed,
                "total_checks": len(checks),
                "mutation_count": mutation_count,
                "mutation_apps": sorted(mutation_apps),
            },
            "checks": checks,
        }


class SuiteValidator:
    """Validate ten independently executable tasks and suite-level diversity."""

    def __init__(self, profile_id: str, profiles_dir: Path):
        self.profile_id = profile_id
        self.profiles_dir = profiles_dir
        self._task_validator = BundleValidator(profile_id, profiles_dir)

    def validate(self, suite: Any) -> dict[str, Any]:
        checks: list[dict[str, Any]] = []

        def add(name: str, passed: bool, detail: str) -> None:
            checks.append({"name": name, "passed": bool(passed), "detail": detail})

        root_ok = isinstance(suite, dict) and set(suite) == {"tasks"}
        add("suite_shape", root_ok, "suite must contain exactly one tasks list")
        tasks = suite.get("tasks") if root_ok else None
        count_ok = isinstance(tasks, list) and len(tasks) == 10
        add("task_count", count_ok, "suite must contain exactly 10 tasks")
        if not count_ok:
            return self._report(checks, [])

        task_reports = [self._task_validator.validate(task) for task in tasks]
        valid_count = sum(1 for report in task_reports if report["valid"])
        add("all_tasks_valid", valid_count == 10, f"{valid_count} of 10 tasks are individually valid")

        titles = [
            str(task.get("title") or "").strip().casefold()
            if isinstance(task, dict) else ""
            for task in tasks
        ]
        instructions = [
            _text(task.get("instruction")) if isinstance(task, dict) else ""
            for task in tasks
        ]
        add("unique_titles", bool(all(titles)) and len(set(titles)) == 10, "task titles must be unique")
        add(
            "unique_instructions",
            bool(all(instructions)) and len(set(instructions)) == 10,
            "task instructions must not be duplicates",
        )

        issue_targets: list[str] = []
        suite_apps: set[str] = set()
        target_shape_ok = True
        for task in tasks:
            targets = set()
            if not isinstance(task, dict) or not isinstance(task.get("witness"), list):
                target_shape_ok = False
                issue_targets.append("")
                continue
            for action in task["witness"]:
                if not isinstance(action, dict) or action.get("operation") not in MUTATION_OPERATIONS:
                    continue
                operation = action["operation"]
                suite_apps.add(operation_app(operation))
                arguments = action.get("arguments")
                if operation.startswith("issues.") and isinstance(arguments, dict):
                    key = arguments.get("key")
                    if isinstance(key, str) and key.strip():
                        targets.add(key.strip().casefold())
            if len(targets) != 1:
                target_shape_ok = False
                issue_targets.append("")
            else:
                issue_targets.append(next(iter(targets)))

        add(
            "one_issue_target_per_task",
            target_shape_ok,
            "each task must mutate exactly one issue target",
        )
        add(
            "distinct_issue_targets",
            target_shape_ok and len(set(issue_targets)) == 10,
            "the 10 tasks must target 10 different issues",
        )
        add(
            "suite_uses_all_applications",
            suite_apps == {"issues", "chat", "docs"},
            "the suite must include durable outcomes in issues, chat, and docs",
        )
        return self._report(checks, task_reports)

    @staticmethod
    def _report(checks: list[dict[str, Any]], task_reports: list[dict[str, Any]]) -> dict[str, Any]:
        passed = sum(1 for check in checks if check["passed"])
        return {
            "valid": bool(checks and passed == len(checks)),
            "summary": {
                "passed_suite_checks": passed,
                "total_suite_checks": len(checks),
                "valid_tasks": sum(1 for report in task_reports if report.get("valid")),
                "total_tasks": len(task_reports),
            },
            "suite_checks": checks,
            "task_reports": task_reports,
        }


class TaskGenerationValidator:
    """Validate either one draft task or the final ten-task suite."""

    def __init__(self, profile_id: str, profiles_dir: Path):
        self._task = BundleValidator(profile_id, profiles_dir)
        self._suite = SuiteValidator(profile_id, profiles_dir)

    def validate(self, payload: Any) -> dict[str, Any]:
        if isinstance(payload, dict) and "tasks" in payload:
            return self._suite.validate(payload)
        return self._task.validate(payload)
