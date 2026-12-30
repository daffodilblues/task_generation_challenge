"""Writer -> submit_task -> check assignment -> validate with TaskSuite"""

from __future__ import annotations

from typing import Any

from agents.shared_tools import READ_WORKPLACE, Tools, tool
from agents.writing.task_suite import TaskSuite
from graph.workplace_reader import WorkplaceReader
from taskgen.validation import ALLOWED_OPERATORS, ALLOWED_TABLES
from taskgen.workspace import ALL_OPERATIONS

# The schema guides the model. The supplied validator checks the actual submission,
# including trimmed lengths, unique names, row matches and witness replay.
FIELD_RULE = {
    "type": "object",
    "minProperties": 1,
    "maxProperties": 1,
    "propertyNames": {"enum": sorted(ALLOWED_OPERATORS)},
    "properties": {
        "contains_all": {"type": "array", "items": {"type": "string"}},
        "list_contains_all": {"type": "array", "items": {"type": "string"}},
    },
}

CRITERION = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "minLength": 1},
        "table": {"type": "string", "enum": sorted(ALLOWED_TABLES)},
        "where": {"type": "object", "minProperties": 1},
        "expect": {"type": "object", "minProperties": 1, "additionalProperties": FIELD_RULE},
    },
    "required": ["name", "table", "where", "expect"],
}

STEP = {
    "type": "object",
    "properties": {
        "operation": {"type": "string", "enum": sorted(ALL_OPERATIONS)},
        "arguments": {"type": "object"},
    },
    "required": ["operation", "arguments"],
}

WRITER_TOOLS = [
    {
        **READ_WORKPLACE,
        "description": (
            "Retrieve evidence missing from the assignment. The validator runs the witness "
            "separately. Do not rehearse its reads or reopen supplied records."
        ),
    },
    tool(
        "submit_task",
        "Validate one finished task. It passes, or you are told what failed.",
        {
            "issue_key": {"type": "string", "description": "The issue the task is about"},
            "title": {"type": "string", "minLength": 5, "maxLength": 120},
            "instruction": {"type": "string", "minLength": 80, "maxLength": 1200},
            "grader": {
                "type": "object",
                "properties": {
                    "criteria": {"type": "array", "minItems": 3, "maxItems": 6, "items": CRITERION}
                },
                "required": ["criteria"],
                "additionalProperties": False,
            },
            "witness": {"type": "array", "minItems": 6, "maxItems": 20, "items": STEP},
        },
        ["issue_key", "title", "instruction", "grader", "witness"],
    ),
]


class WriterTools(Tools):
    def __init__(self, workplace: WorkplaceReader, suite: TaskSuite, issue_keys: list[str]):
        super().__init__(workplace)
        self._suite = suite
        self._issue_keys = issue_keys
        self._tools["submit_task"] = self._submit_task

    def _submit_task(self, request: dict[str, Any]) -> dict[str, Any]:
        issue_key = str(request.get("issue_key"))
        if issue_key not in self._issue_keys:
            return {
                "passed": False,
                "problems": [f"use one of your issues: {self._issue_keys}"],
            }
        task = {name: request.get(name) for name in ("title", "instruction", "grader", "witness")}
        problems = self._suite.add(issue_key, task)
        if problems:
            return {"passed": False, "problems": problems}
        return {"passed": True}
