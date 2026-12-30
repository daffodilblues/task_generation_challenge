"""Coordinate validation and editing.

Chosen issues -> writers -> validate ten together -> checkpoint
                                                       |
Final suite <- validate edits together <- parallel editors
        ^                                              |
        +-------- keep checkpoint on failure ----------+
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from agents.editing.editor import edit_suite
from agents.limits import ISSUES_PER_WRITER, TASK_COUNT, LimitReached
from agents.models.openai_model import Model
from agents.parallel import run_together
from agents.types import ChosenIssue
from agents.writing.task_suite import TaskSuite
from agents.writing.writer import Writer
from graph.workplace_graph import WorkplaceGraph
from graph.workplace_reader import WorkplaceReader
from tracing.trace import Trace


class Team:
    def __init__(
        self,
        model: Model,
        workplace: WorkplaceReader,
        graph: WorkplaceGraph,
        validate: Callable[[dict[str, Any]], dict[str, Any]],
        trace: Trace,
        chosen: list[ChosenIssue],
    ):
        self._model = model
        self._workplace = workplace
        self._trace = trace
        self._suite = TaskSuite(validate, trace)
        self._graph = graph
        self._chosen = chosen
        self._writers: list[Writer] = []
        self._spares = list(chosen)  # Unassigned candidates, in selection order.

    def write_tasks(self) -> dict[str, Any]:
        """Return ten tasks that are valid together."""
        try:
            self._write_drafts()
            self._save_initial_suite()
        except LimitReached as limit:
            count = len(self._suite.tasks)
            raise RuntimeError(f"only {count} tasks passed: {limit}") from limit

        # Only editing is optional. Keep the validated suite even if an editor crashes.
        try:
            edit_suite(
                self._model, self._workplace, self._suite, self._graph, self._chosen, self._trace
            )
        except Exception as error:  # noqa: BLE001 - preserve the checkpoint on any editor failure
            self._trace.record(
                "stopped_early", stage="editing", reason=f"{type(error).__name__}: {error}"
            )
        return {"tasks": list(self._suite.checkpoint.values())}

    def _write_drafts(self) -> None:
        """Share the issues out. If a writer gives up on one, a new one gets a spare."""
        while len(self._suite.tasks) < TASK_COUNT:
            issues = self._take_spares(TASK_COUNT - len(self._suite.tasks))
            if not issues:
                raise RuntimeError(f"only {len(self._suite.tasks)} tasks passed; no spares left")
            run_together([writer.write for writer in self._start(issues)])

    def _save_initial_suite(self) -> None:
        problems = self._suite.save_drafts()
        if problems:  # For example, no task changes a page. Nobody could see that alone.
            self._repair_together(problems)

    def _repair_together(self, problems: list[str]) -> None:
        """One writer changes its tasks, so that all ten are valid together."""
        for writer in self._writers:
            own = [key for key in writer.issue_keys if key in self._suite.tasks]
            if own:
                writer.repair({key: ["all 10 together", *problems] for key in own})
                problems = self._suite.save_drafts()
                break
        if problems:
            raise RuntimeError(f"the ten tasks are not valid together: {problems}")

    def _take_spares(self, count: int) -> list[ChosenIssue]:
        taken = self._spares[:count]
        self._spares = self._spares[count:]
        return taken

    def _start(self, issues: list[ChosenIssue]) -> list[Writer]:
        """Start a writer, with a fresh conversation, for every one or two issues."""
        started = []
        for first in range(0, len(issues), ISSUES_PER_WRITER):
            number = len(self._writers) + 1
            group = issues[first : first + ISSUES_PER_WRITER]
            writer = Writer(number, group, self._suite, self._model, self._workplace, self._trace)
            started.append(writer)
            self._writers.append(writer)
        return started
