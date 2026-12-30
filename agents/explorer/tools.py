"""Explorer -> inspect candidates and evidence -> validate choices -> save evidence links"""

from __future__ import annotations

from typing import Any

from agents.explorer.page_issue_finder import PageIssueFinder
from agents.limits import MAX_CALLS_PER_PAGE
from agents.shared_tools import NOTE, READ_WORKPLACE, Tools, tool
from graph.workplace_graph import WorkplaceGraph
from graph.workplace_reader import WorkplaceReader

EXPLORER_TOOLS = [
    READ_WORKPLACE,
    tool(
        "find_issues_for_page",
        "Open one current page seen in search and follow references to issues. Costs up to "
        f"{MAX_CALLS_PER_PAGE} reads. Returns nearby evidence and candidate keys. Inspect omitted records separately.",
        {"page_id": {"type": "string"}},
        ["page_id"],
    ),
    tool(
        "list_candidates",
        "List up to 20 opened, unresolved issues in issue-key order. Use next_offset from the previous page.",
        {"offset": {"type": "integer", "minimum": 0}},
        ["offset"],
    ),
    tool(
        "get_evidence",
        "Read one opened record and nearby evidence from the graph. No workspace call.",
        {"record_id": {"type": "string"}},
        ["record_id"],
    ),
    tool(
        "choose_issue",
        "Choose an issue, and its independent source. Open every record first. To correct "
        "it, choose it again with the same issue_key.",
        {
            "issue_key": {"type": "string"},
            "source_id": {
                "type": "string",
                "description": "ID of a current page, message or separate issue establishing the requirement",
            },
            "selection_reason": {
                "type": "string",
                "description": "The requirement and evidence it applies",
            },
            "required_outcomes": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "description": "Brief required changes by destination, without drafting a witness.",
            },
            "grading_feasibility": {
                "type": "object",
                "properties": {
                    "verifiable": {
                        "type": "string",
                        "description": "Which final fields or facts prove completion?",
                    },
                    "limitations": {
                        "type": "string",
                        "description": "What cannot be verified reliably? Empty if none.",
                    },
                },
                "required": ["verifiable", "limitations"],
            },
            "supporting_record_ids": {
                "type": "array",
                "items": {"type": "string"},
                "description": "IDs of other records the task needs, such as a page to update or "
                "a message with facts that does not name the issue. May be empty",
            },
        },
        [
            "issue_key",
            "source_id",
            "selection_reason",
            "supporting_record_ids",
            "required_outcomes",
            "grading_feasibility",
        ],
    ),
]


class ExplorerTools(Tools):
    def __init__(
        self,
        workplace: WorkplaceReader,
        graph: WorkplaceGraph,
        finder: PageIssueFinder | None = None,
    ):
        super().__init__(workplace)
        self._graph = graph
        # Task plans belong to selection. Only the evidence links go in the graph.
        self.plans: dict[str, dict[str, Any]] = {}
        if finder:
            self._tools["find_issues_for_page"] = lambda request: finder.find_issues_for_page(
                str(request.get("page_id"))
            )
        self._tools["choose_issue"] = self._choose_issue
        self._tools["list_candidates"] = self._list_candidates
        self._tools["get_evidence"] = self._get_evidence

    def _list_candidates(self, request: dict) -> dict:
        offset = request.get("offset")
        if type(offset) is not int or not 0 <= offset < 2**63:
            return {"ok": False, "error": "offset must be a non-negative integer"}
        return {"ok": True, "note": NOTE, **self._graph.get_candidate_issues(offset)}

    def _get_evidence(self, request: dict) -> dict:
        key = request.get("record_id")
        if not isinstance(key, str) or not key:
            return {"ok": False, "error": "provide a record_id"}
        return {"note": NOTE, **self._graph.evidence(key)}

    def _choose_issue(self, request: dict[str, Any]) -> dict[str, Any]:
        """Save a chosen issue, but only if every record it needs was really opened."""
        issue = self._graph.get(str(request.get("issue_key")))
        source = self._graph.get(str(request.get("source_id")))
        other_ids = request.get("supporting_record_ids")
        if not issue or issue["type"] != "issue" or not issue["is_complete"]:
            return {"ok": False, "error": "open the issue with issues.get first"}
        if issue["status"].casefold() == "resolved":
            return {"ok": False, "error": "choose an unresolved issue"}
        if (
            not source
            or not source["is_complete"]
            or source["type"] not in {"page", "message", "issue"}
        ):
            return {"ok": False, "error": "open the supporting page, message or issue first"}
        if source["id"] == issue["id"]:
            return {"ok": False, "error": "provide an independent source"}
        if source["type"] == "page" and source["status"].casefold() != "current":
            return {"ok": False, "error": "find the current page"}
        reason = request.get("selection_reason")
        if not isinstance(reason, str) or not reason.strip():
            return {"ok": False, "error": "give a reason"}
        outcomes = request.get("required_outcomes")
        if (
            not isinstance(outcomes, list)
            or not outcomes
            or not all(isinstance(x, str) and x.strip() for x in outcomes)
        ):
            return {"ok": False, "error": "list the required outcomes by destination"}
        grading = request.get("grading_feasibility")
        if (
            not isinstance(grading, dict)
            or not isinstance(grading.get("verifiable"), str)
            or not grading["verifiable"].strip()
            or not isinstance(grading.get("limitations"), str)
        ):
            return {"ok": False, "error": "describe what is verifiable and any grading limitations"}
        if not isinstance(other_ids, list) or not all(isinstance(x, str) for x in other_ids):
            return {"ok": False, "error": "supporting_record_ids must be a list of IDs"}
        for other_id in other_ids:
            other = self._graph.get(str(other_id))
            if not other or not other["is_complete"]:
                return {"ok": False, "error": f"open {other_id} first"}
        others = [str(id) for id in other_ids if id not in (issue["id"], source["id"])]
        self._graph.save_evidence_links(issue["id"], source["id"], reason, others)
        self.plans[issue["id"]] = {"required_outcomes": outcomes, "grading_feasibility": grading}
        # The facts are often in chat, so make sure that we have every message about the issue.
        chat = self._workplace.read("chat.search", {"query": issue["id"]})
        if not chat["ok"]:
            return {"ok": True, "warning": f"messages may be missing: {chat['error']}"}
        return {"ok": True}
