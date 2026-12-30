"""Find issues related to a page the explorer selected.

Open page -> issue keys in page and recent channel messages -> open issues
          -> if none are active, search by page title -> save possible matches
"""

from __future__ import annotations

import re
from itertools import combinations, pairwise

from agents.limits import MAX_CALLS_PER_PAGE
from graph.workplace_graph import WorkplaceGraph
from graph.workplace_reader import WorkplaceReader
from tracing.trace import Trace

GENERIC_DOCUMENT_WORDS = ("policy", "runbook", "playbook", "guideline", "procedure")
ISSUE_KEY = re.compile(r"\b[A-Z][A-Z0-9]*-\d+\b")
# Unknown identifiers need a clue. "M-318: inspect truck LT-22" points to M-318.
ISSUE_CONTEXT = re.compile(r"\b(?:issue|ticket)\s*[:#]?\s*$", re.IGNORECASE)
CHANNEL = re.compile(r"#([a-z][\w-]*)")
GENERIC_TITLE_WORDS = {
    *GENERIC_DOCUMENT_WORDS,
    "policies",
    "runbooks",
    "playbooks",
    "guidelines",
    "procedures",
}


class PageIssueFinder:
    def __init__(
        self, workplace: WorkplaceReader, graph: WorkplaceGraph, trace: Trace, max_calls: int
    ):
        self._workplace = workplace
        self._graph = graph
        self._trace = trace
        self._max_calls = max_calls
        self._stop = max_calls

    def find_issues_for_page(self, page_id: str) -> dict:
        """Follow issue keys on the page and in chat, then try the title if needed."""
        page = self._graph.get(page_id)
        if not page or page["type"] != "page" or page["status"].casefold() != "current":
            return {"ok": False, "error": "choose a current page from search results"}
        start = self._workplace.calls_made
        self._stop = min(self._max_calls, start + MAX_CALLS_PER_PAGE)
        try:
            if not self._read("docs.get_page", page_id=page_id):
                return {"ok": False, "error": "could not open page within discovery budget"}
            keys = self._find_issues_in_references(page_id)
            if not keys:
                keys = self._search_issues_by_page_title(page_id, page["title"])
            used = self._workplace.calls_made - start
            self._trace.record("branch", page_id=page_id, issues=keys, calls=used)
            return {
                "ok": True,
                "calls": used,
                "issues": keys,
                "evidence": self._graph.evidence(page_id),
            }
        finally:
            self._stop = self._max_calls

    def _find_issues_in_references(self, page_id: str) -> list[str]:
        text = self._graph.get(page_id)["text"]
        names = set(CHANNEL.findall(text))
        keys = self._issue_references(text)
        for name in sorted(names)[:2]:
            channel = self._read("chat.get_channel", name_or_id=name)
            for message in channel.get("recent_messages", []):
                keys.update(self._issue_references(message["body"], in_chat=True))
        opened = []
        for key in sorted(keys):
            result = self._read("issues.get", key=key)
            if result and result["issue"]["status"].casefold() != "resolved":
                opened.append(key)
        return opened

    def _issue_references(self, text: str, *, in_chat: bool = False) -> set[str]:
        """Prefer known tickets, explicit references and keys heading a message."""
        keys = set()
        matches = list(ISSUE_KEY.finditer(text))
        # A list like "OPS-1 OPS-2 OPS-3" is useful even without an "issue" label.
        for match in matches:
            key = match.group()
            known = self._graph.get(key)
            if known and known["type"] == "issue":
                keys.add(key)
                continue
            before = text[: match.start()]
            after = text[match.end() :]
            # Chat often starts with a key and free text, e.g. "REL-10 build ready".
            heading = not before.strip(" [") and (in_chat or after.startswith((":", "]")))
            if heading or ISSUE_CONTEXT.search(before):
                keys.add(key)
        for left, right in pairwise(matches):
            separator = text[left.end() : right.start()]
            if (
                not separator.strip(" ,")
                and left.group().split("-")[0] == right.group().split("-")[0]
            ):
                keys.update((left.group(), right.group()))
        return keys

    def _search_issues_by_page_title(self, page_id: str, title: str) -> list[str]:
        words = [
            word
            for word in re.findall(r"\w{4,}", title.casefold())
            if word not in GENERIC_TITLE_WORDS
        ]
        if not words:
            return []
        queries = [" ".join(words)]
        if len(words) > 2:
            queries.extend(" ".join(pair) for pair in combinations(words[:3], 2))
        for query in queries:
            results = self._read("issues.search", query=query).get("results", [])
            active = [i["key"] for i in results if i["status"].casefold() != "resolved"]
            keys = [key for key in active[:3] if self._read("issues.get", key=key)]
            for key in keys:
                self._graph.save_possible_match(page_id, key, f"both contain {query!r}")
            if keys:
                return keys
        return []

    def _read(self, operation: str, **arguments) -> dict:
        if self._workplace.calls_made >= self._stop:
            return {}
        outcome = self._workplace.read(operation, arguments)
        return outcome["result"] if outcome["ok"] else {}
