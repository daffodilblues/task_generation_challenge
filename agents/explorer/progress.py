"""Summarize observed records for the explorer without making extra workspace calls.

Recent searches -> optional vocabulary and labels
Graph size      -> counts for large graphs or missing connections for small graphs
"""

import re
from itertools import zip_longest
from typing import Any

from agents.explorer.page_issue_finder import GENERIC_DOCUMENT_WORDS
from graph.workplace_graph import WorkplaceGraph
from graph.workplace_reader import WorkplaceReader


def discovery_summary(workplace: WorkplaceReader, graph: WorkplaceGraph) -> dict[str, Any]:
    """Keep follow-up messages small when the graph outgrows the initial prompt."""
    searches = workplace.search_history()[-6:]
    summary: dict[str, Any] = {"recent_searches": searches}
    if labels := suggest_issue_labels(workplace):
        summary["optional_issue_labels"] = labels
    if searches and all(search["matches"] == 0 for search in searches):
        summary["optional_document_terms"] = GENERIC_DOCUMENT_WORDS
    if graph.needs_shortlist():
        summary["records_by_type"] = graph.size()
    else:
        summary["not_connected_yet"] = graph.gaps()
    return summary


def suggest_issue_labels(workplace: WorkplaceReader) -> list[str]:
    """Suggest up to four untried labels from fully fetched, non-resolved issues.

    For labels [release, mobile] and [billing, refund], try release and billing
    before mobile and refund. This only suggests terms. The explorer chooses searches.
    """
    searched = {
        row["query"].strip().casefold()
        for row in workplace.search_history()
        if row["operation"] == "issues.search"
    }
    groups = []
    for ticket in workplace.cached_issues():
        if ticket["status"].casefold() == "resolved":
            continue
        groups.append(
            dict.fromkeys(
                label.strip().casefold()
                for label in ticket.get("labels") or []
                if isinstance(label, str)
                and len(label) <= 64
                and re.search(r"[a-zA-Z0-9]{2}", label)
            )
        )
    suggestions = []
    for batch in zip_longest(*groups):
        for label in batch:
            if not label or label in searched:
                continue
            searched.add(label)
            # A ubiquitous tag rarely helps distinguish areas of work.
            if len(groups) >= 4 and all(label in group for group in groups):
                continue
            suggestions.append(label)
            if len(suggestions) == 4:
                return suggestions
    return suggestions
