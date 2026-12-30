"""Edit a validated suite without losing the last version that passed.

Saved suite -> split tasks and calls -> run editors in parallel -> validate changes together
     |                                                                     |
     +------------------- keep this version on failure --------------------+
"""

import json
from functools import partial
from math import ceil

from agents.conversation import Conversation
from agents.editing.evidence import editor_input
from agents.editing.prompt import system_message
from agents.editing.tools import EDITOR_TOOLS, EditorTools
from agents.limits import JOBS_AT_THE_SAME_TIME
from agents.models.openai_model import Model, ModelFailure
from agents.parallel import run_together
from agents.types import ChosenIssue
from agents.writing.task_suite import TaskSuite
from graph.workplace_graph import WorkplaceGraph
from graph.workplace_reader import WorkplaceReader
from tracing.trace import Trace

MAX_TURNS_PER_EDITOR = 3


def edit_suite(
    model: Model,
    workplace: WorkplaceReader,
    suite: TaskSuite,
    graph: WorkplaceGraph,
    chosen: list[ChosenIssue],
    trace: Trace,
) -> None:
    """Give each task to exactly one editor. Editors can accept it or change it directly."""
    keys = list(suite.checkpoint)
    if not model.calls_left:
        trace.record("editor_coverage", undecided=keys, retained=[])
        return

    issues = {issue["issue_key"]: issue for issue in chosen}
    jobs = []
    editors = []
    assignments = _assign_tasks(keys, model.calls_left)
    for number, (batch, turns) in enumerate(assignments, start=1):
        inputs = [
            editor_input(issues[key], suite.checkpoint[key], graph, workplace) for key in batch
        ]
        # Keep the same records locally so we can verify quotes in proposed corrections.
        sources = {item["issue_key"]: item["sources"] for item in inputs}
        flagged = {
            item["issue_key"]
            for item in inputs
            if item["numeric_findings"] or item["semantic_findings"]
        }
        tools = EditorTools(workplace, suite, sources, flagged=flagged)
        editors.append(tools)
        conversation = Conversation(
            f"Editor {number}",
            model,
            EDITOR_TOOLS,
            tools,
            trace,
            system_message(workplace),
            json.dumps(inputs, ensure_ascii=False),
        )
        jobs.append(partial(_run_editor, conversation, tools, turns, trace))

    run_together(jobs)
    retained = _save_revisions(suite, trace)
    undecided = sorted(key for editor in editors for key in editor.pending)
    trace.record("editor_coverage", undecided=undecided, retained=retained)


def _assign_tasks(keys: list[str], calls_left: int) -> list[tuple[list[str], int]]:
    """Split tasks first, then share the remaining calls before any editor starts.

    With ten tasks, five workers and seven calls, each editor gets two tasks.
    Their turn limits are 2, 2, 1, 1, 1. One turn can decide several tasks.
    """
    worker_limit = min(calls_left, JOBS_AT_THE_SAME_TIME)
    batch_size = max(2, ceil(len(keys) / worker_limit))
    batches = [keys[start : start + batch_size] for start in range(0, len(keys), batch_size)]
    turns_per_editor, extra_calls = divmod(calls_left, len(batches))
    assignments = []
    for index, batch in enumerate(batches):
        turns = turns_per_editor
        if index < extra_calls:
            turns += 1
        assignments.append((batch, min(turns, MAX_TURNS_PER_EDITOR)))
    return assignments


def _run_editor(conversation: Conversation, tools: EditorTools, turns: int, trace: Trace) -> None:
    """After a read or rejected edit, remind the editor which tasks still need a decision."""
    for _ in range(turns):
        try:
            conversation.take_turn()
        except ModelFailure as error:
            trace.record("editor_failed", pending=sorted(tools.pending), reason=str(error))
            return
        if not tools.pending:
            return
        conversation.send_progress(pending=sorted(tools.pending))


def _save_revisions(suite: TaskSuite, trace: Trace) -> list[str]:
    """Individual edits can pass while the ten tasks together fail a coverage rule."""
    changed = [key for key, old in suite.checkpoint.items() if suite.tasks[key] != old]
    if not changed:
        return []  # The original suite already passed. Save a validation call.

    # save_drafts only replaces the checkpoint on success. Team returns that checkpoint.
    failures = suite.save_drafts()
    if failures:
        trace.record("editor_suite_rejected", issue_keys=changed, problems=failures)
        return []
    trace.record("checkpoint_updated", issue_keys=changed)
    return changed
