"""The entry point that runner.py calls. The agents are in agents/."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from agents.explorer.explorer import Explorer
from agents.limits import MODEL_CALL_LIMIT, WORKSPACE_CALL_LIMIT, WRITING_RESERVE
from agents.models.openai_model import Model
from agents.team import Team
from graph.workplace_graph import WorkplaceGraph
from graph.workplace_reader import WorkplaceReader
from tracing.trace import Trace


def generate_tasks(
    *,
    profile_id: str,
    workspace: Any,
    validate: Callable[[dict[str, Any]], dict[str, Any]],
    run_dir: Path,
) -> dict[str, Any]:
    """Return a ten-task suite matching the contract in README.md."""
    trace = Trace(run_dir)
    trace.record(
        "run_started",
        profile_id=profile_id,
        model_limit=MODEL_CALL_LIMIT,
        workspace_limit=WORKSPACE_CALL_LIMIT,
    )
    try:
        model = Model(MODEL_CALL_LIMIT, trace)
        graph = WorkplaceGraph(run_dir / "graph.sqlite", trace)
        workplace = WorkplaceReader(workspace, graph, WORKSPACE_CALL_LIMIT, trace)

        with workplace.reserve_calls(WRITING_RESERVE):
            chosen = Explorer(model, workplace, graph, trace).discover_and_select_issues()
        suite = Team(model, workplace, graph, validate, trace, chosen).write_tasks()
    except Exception as error:
        trace.record("run_failed", error=f"{type(error).__name__}: {error}")
        raise
    trace.record("run_finished", suite=suite, workspace_calls_left=workplace.calls_left)
    return suite
