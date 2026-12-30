"""Prepare one validated task for an independent editor.

Task + linked records + cached channel reads + grader checks -> editor input
"""

import json

from agents.editing.grader_checks import numeric_findings
from agents.editing.semantic_probes import semantic_findings
from agents.types import ChosenIssue, Task
from graph.workplace_graph import WorkplaceGraph
from graph.workplace_reader import WorkplaceReader
from taskgen.workspace import MUTATION_OPERATIONS


def editor_input(
    issue: ChosenIssue, task: Task, graph: WorkplaceGraph, workplace: WorkplaceReader
) -> dict:
    """Give the editor the writer's answer and the evidence needed to question it.

    For example, the witness may claim a deadline of 15:00. The linked policy and
    chat messages help the editor check whether that deadline is actually correct.
    """
    key = issue["issue_key"]
    return {
        "issue_key": key,
        "title": task["title"],
        "instruction": task["instruction"],
        "grader": task["grader"],
        "proposed_witness": task["witness"],
        "sources": _collect_sources(key, task, graph),
        "grading_feasibility": issue["grading_feasibility"],
        "passed_validation": True,
        "cached_channel_reads": _channel_reads(task, workplace),
        "numeric_findings": numeric_findings(task),
        "semantic_findings": semantic_findings(task),
    }


def _collect_sources(key: str, task: Task, graph: WorkplaceGraph) -> list[dict]:
    """Include the issue, its graph neighbors and pages or spaces used in the witness."""
    record_ids = [key]
    record_ids.extend(record["id"] for record in graph.get_related(key))
    for step in task["witness"]:
        for field in ("page_id", "space_id"):
            record_id = step["arguments"].get(field)
            if record_id:
                record_ids.append(record_id)

    # A page may appear in both a read and a write. Include it once, in discovery order.
    sources = []
    for record_id in dict.fromkeys(record_ids):
        record = graph.get(record_id)
        # A search excerpt might omit an exception buried later in a policy.
        if record and record["is_complete"]:
            sources.append({"type": record["type"], **json.loads(record["data"])})
    return sources


def _channel_reads(task: Task, workplace: WorkplaceReader) -> list[dict]:
    """Only reads before the first write can be compared with the cached seed."""
    # A later channel read could include a message posted by this very witness.
    reads = []
    for number, step in enumerate(task["witness"], 1):
        if step["operation"] in MUTATION_OPERATIONS:
            break
        if step["operation"] == "chat.get_channel":
            ids = workplace.cached_channel_message_ids(step["arguments"])
            if ids is not None:
                reads.append({"step": number, "recent_message_ids": ids})
    return reads
