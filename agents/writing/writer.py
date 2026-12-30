"""Write and repair tasks in the same issue-specific conversation.

Assigned issues -> submit_task -> validation -> accepted tasks
                        ^              |
                        +--- feedback -+
Suite validation feedback -> revisit affected tasks -> submit revisions
"""

from __future__ import annotations

from agents.conversation import Conversation
from agents.limits import REPAIR_TURNS, WRITER_TURNS
from agents.models.openai_model import Model
from agents.types import ChosenIssue, ProblemsByIssue
from agents.writing.prompt import start_message, system_message
from agents.writing.task_suite import TaskSuite
from agents.writing.tools import WRITER_TOOLS, WriterTools
from graph.workplace_reader import WorkplaceReader
from tracing.trace import Trace


class Writer:
    def __init__(
        self,
        number: int,
        issues: list[ChosenIssue],
        suite: TaskSuite,
        model: Model,
        workplace: WorkplaceReader,
        trace: Trace,
    ):
        self.issue_keys = [issue["issue_key"] for issue in issues]
        self._suite = suite
        self._trace = trace
        self._workplace = workplace
        self.name = f"Writer {number}"
        self._conversation = Conversation(
            self.name,
            model,
            WRITER_TOOLS,
            WriterTools(workplace, suite, self.issue_keys),
            trace,
            system_message(workplace),
            start_message(workplace, issues),
        )

    def write(self) -> None:
        """Keep accepted drafts. Team assigns any shortfall to a fresh writer with spares."""
        for turn in range(1, WRITER_TURNS + 1):
            used_tools = self._conversation.take_turn()
            missing = [key for key in self.issue_keys if key not in self._suite.tasks]
            if not missing:
                return
            if not used_tools or turn == WRITER_TURNS:
                self._trace.record("writer_stopped", agent=self.name, missing=missing, turns=turn)
                return
            self._conversation.send_progress(
                issues_without_a_task=missing,
                turns_left=WRITER_TURNS - turn,
                workspace_calls_left=self._workplace.calls_left,
            )

    def repair(self, problems: ProblemsByIssue, *, max_turns: int = REPAIR_TURNS) -> None:
        """Write one new version of each task. Retry rejected revisions when budget permits."""
        original = {key: self._suite.tasks[key] for key in problems}
        for remaining in range(max_turns, 0, -1):
            self._conversation.send_progress(
                problems_to_repair=problems,
                repair_turns_including_this_one=remaining,
                workspace_calls_left=self._workplace.calls_left,
            )
            used_tools = self._conversation.take_turn()
            problems = {
                key: feedback
                for key, feedback in problems.items()
                if self._suite.tasks[key] == original[key]
            }
            if not problems or not used_tools:
                return
