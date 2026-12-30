"""Shared data contracts for selection, generation and editing.

    ChosenIssue -> writer -> Task -> editor -> revised Task
                                    |
                          Grader + WitnessStep list

TypedDict documents the internal shapes. Model submissions still need runtime validation.
"""

from typing import Any, TypedDict


class ChosenIssue(TypedDict):
    issue_key: str
    source_id: str
    reason: str
    required_outcomes: list[str]
    grading_feasibility: dict[str, str]
    records: list[dict[str, Any]]


class WitnessStep(TypedDict):
    operation: str
    arguments: dict[str, Any]


class Criterion(TypedDict):
    name: str
    table: str
    where: dict[str, Any]
    expect: dict[str, dict[str, Any]]


class Grader(TypedDict):
    criteria: list[Criterion]


class Task(TypedDict):
    title: str
    instruction: str
    grader: Grader
    witness: list[WitnessStep]


TasksByIssue = dict[str, Task]
ProblemsByIssue = dict[str, list[str]]
