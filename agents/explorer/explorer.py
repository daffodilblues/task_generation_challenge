"""Plan discovery and select issues supported by workplace evidence.

Spaces -> model picks searches -> graph -> choose_issue
                ^                                  |
                +--- more discovery if needed -----+
End of selection -> enough distinct issues -> hand off to Team
                 -> too few issues         -> stop the run
"""

from __future__ import annotations

from typing import Any

from agents.conversation import Conversation
from agents.explorer.page_issue_finder import PageIssueFinder
from agents.explorer.progress import discovery_summary
from agents.explorer.prompt import start_message, system_message
from agents.explorer.tools import EXPLORER_TOOLS, ExplorerTools
from agents.limits import (
    EXPLORER_CALL_LIMIT,
    ISSUES_TO_CHOOSE,
    PAGE_DISCOVERY_CALL_LIMIT,
    TASK_COUNT,
)
from agents.models.openai_model import Model
from agents.types import ChosenIssue
from graph.workplace_graph import WorkplaceGraph
from graph.workplace_reader import WorkplaceReader
from tracing.trace import Trace


class Explorer:
    def __init__(
        self, model: Model, workplace: WorkplaceReader, graph: WorkplaceGraph, trace: Trace
    ):
        self._model = model
        self._workplace = workplace
        self._graph = graph
        self._trace = trace

    def discover_and_select_issues(self) -> list[ChosenIssue]:
        """Explore the workspace and select at least ten issues with supporting evidence."""
        # Start by listing spaces. The explorer chooses what to search next.
        self._workplace.list_spaces()

        finder = PageIssueFinder(
            self._workplace, self._graph, self._trace, PAGE_DISCOVERY_CALL_LIMIT
        )
        start = start_message(self._workplace, self._graph)
        self._trace.record(
            "explorer_context",
            shortlist=self._graph.needs_shortlist(),
            characters=len(start),
            records=self._graph.size(),
        )
        tools = ExplorerTools(self._workplace, self._graph, finder)
        conversation = Conversation(
            "Explorer",
            self._model,
            EXPLORER_TOOLS,
            tools,
            self._trace,
            system_message(self._workplace),
            start,
        )
        for turn in range(EXPLORER_CALL_LIMIT):
            used_tools = conversation.take_turn()
            count = self._graph.count_links("applies to")
            # Ten is enough to write, but a rejected task can leave the suite short.
            # Stop looking for backups if the explorer has exhausted its leads.
            if count >= ISSUES_TO_CHOOSE or (count >= TASK_COUNT and not used_tools):
                break
            conversation.send_progress(
                issues_chosen=count,
                issues_needed=TASK_COUNT,
                spares_still_needed=ISSUES_TO_CHOOSE - max(count, TASK_COUNT),
                **discovery_summary(self._workplace, self._graph),
                turns_left=EXPLORER_CALL_LIMIT - turn - 1,
                workspace_calls_left=self._workplace.calls_left,
            )
        chosen = self.get_chosen_issues(tools)
        self._trace.record(
            "issues_chosen",
            issues=[_summary(issue) for issue in chosen],
            workspace_calls_left=self._workplace.calls_left,
        )
        if len(chosen) < TASK_COUNT:
            raise RuntimeError(f"only {len(chosen)} issues chosen, but {TASK_COUNT} are needed")
        return chosen

    def get_chosen_issues(self, tools: ExplorerTools) -> list[ChosenIssue]:
        """Assemble the writer handoff once, after the last discovery turn."""
        chosen: list[ChosenIssue] = []
        for link in self._graph.get_links("applies to"):
            issue_key = link["to_id"]
            source_id = link["from_id"]
            chosen.append(
                {
                    "issue_key": issue_key,
                    "source_id": source_id,
                    "reason": link["reason"],
                    **tools.plans[issue_key],
                    "records": self._graph.get_supporting_records(issue_key, source_id),
                }
            )
        return chosen


def _summary(issue: ChosenIssue) -> dict[str, Any]:
    return {
        "issue_key": issue["issue_key"],
        "source_id": issue["source_id"],
        "reason": issue["reason"],
        "grading_feasibility": issue["grading_feasibility"],
    }
