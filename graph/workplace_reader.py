"""Share successful workplace reads across discovery and all agents.

Request -> allowed read? -- no --> reject
                |
               yes
                v
           cache lookup -- hit --> return stored result
                |
               miss
                v
           budget check -> workspace API -> success -> cache result
                                                |
                                      normalize records
                                                v
                                        WorkplaceGraph

The lock covers lookup and execution so concurrent requests share one read.
"""

from __future__ import annotations

import inspect
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from graph.record_normalization import normalize_records
from graph.workplace_graph import WorkplaceGraph
from taskgen.workspace import READ_OPERATIONS, execute_operation
from tracing.trace import NoOpTrace, Trace

# Each search defaults to the largest limit accepted by its workspace API.
SEARCH_LIMITS = {"issues.search": 10, "chat.search": 20, "docs.search": 20}


class WorkplaceReader:
    """Share one read budget and cache across all agents in a run."""

    def __init__(
        self, workspace: Any, graph: WorkplaceGraph, max_calls: int, trace: Trace | None = None
    ):
        """Use the same reader for all agents so a writer can reuse an explorer's page read."""
        self._workspace = workspace
        self._graph = graph
        self._trace = trace if trace is not None else NoOpTrace()
        self._max_calls = max_calls
        self._reserved_calls = 0
        self._lock = threading.Lock()
        self._cache: dict[str, dict[str, Any]] = {}
        self._missing: dict[str, dict[str, Any]] = {}
        self._search_history: list[dict[str, Any]] = []

    @property
    def calls_made(self) -> int:
        """Count actual API calls. Reading the same page twice from one reader costs one."""
        return self._workspace.calls_made

    @property
    def calls_left(self) -> int:
        """Include reserved calls. With 30 left and 25 reserved, discovery can spend 5."""
        return self._max_calls - self.calls_made

    @contextmanager
    def reserve_calls(self, calls: int) -> Iterator[None]:
        """Keep part of the budget available after this block, even if selection fails.

        With reserve_calls(25), the explorer can still use cached results when only
        25 calls remain. On leaving the block, writers can spend those calls.
        """
        previous = self._reserved_calls
        self._reserved_calls = calls
        try:
            yield
        finally:
            self._reserved_calls = previous

    def list_spaces(self) -> None:
        """Start discovery by loading spaces into the graph before the first model turn.

        For example, listing three spaces creates three space nodes in one call.
        The explorer chooses its own search terms after seeing their names.
        """
        outcome = self.read("docs.list_spaces", {})
        if not outcome["ok"]:
            raise RuntimeError(f"cannot list the spaces: {outcome['error']}")

    def read(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Check permissions and trace one request, including cache hits and errors.

        read("docs.search", {"query": "release"}) can populate the graph with
        page excerpts. A request for docs.create_page is rejected before execution.
        """
        if not isinstance(operation, str) or operation not in READ_OPERATIONS:
            return {"ok": False, "error": f"use one of {sorted(READ_OPERATIONS)}"}
        if not isinstance(arguments, dict):
            return {"ok": False, "error": "arguments must be a JSON object"}
        for name, value in arguments.items():
            expected = int if name == "limit" else str
            if not isinstance(name, str) or type(value) is not expected:
                return {"ok": False, "error": f"{name} must be a {expected.__name__}"}
        with self._lock:
            before = self.calls_made
            self._trace.graph_event("request", operation=operation, arguments=arguments)
            outcome = self._read_from_cache_or_api(operation, arguments)
            self._trace.record(
                "workspace_read",
                operation=operation,
                arguments=arguments,
                cost=self.calls_made - before,
                count=outcome.get("result", {}).get("count"),
                cached=outcome.get("from_memory", False),
                ok=outcome["ok"],
                error=outcome.get("error"),
                calls_left=self.calls_left,
            )
            return outcome

    def _read_from_cache_or_api(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Check the cache before spending a call. Only fresh successes update the graph.

        A second request for the same issue returns from_memory=True even at
        zero remaining calls. Only missing records are stable failures in a read-only seed.
        """
        key = _cache_key(operation, arguments)
        if key in self._missing:
            return {**self._missing[key], "from_memory": True}
        if key in self._cache:
            return {**self._cache[key], "from_memory": True}
        if operation in SEARCH_LIMITS:
            # A search that found two matches in total also answers a request for five.
            # Never slice a cached page: chat and issue searches use different ordering.
            maximum = SEARCH_LIMITS[operation]
            limit = arguments.get("limit", maximum)
            full = self._cache.get(_cache_key(operation, {**arguments, "limit": maximum}))
            if full and type(limit) is int and 1 <= limit <= maximum:
                result = full["result"]
                if result["count"] == len(result["results"]) and result["count"] <= limit:
                    return {**full, "from_memory": True}
        if self.calls_left <= 0:
            return {"ok": False, "error": "workspace API budget exhausted"}
        if self.calls_left <= self._reserved_calls:
            return {"ok": False, "error": "remaining reads reserved for writing and review"}

        outcome = execute_operation(self._workspace, operation, arguments)
        if not outcome["ok"]:
            # A missing ticket stays missing for this run. Search and budget errors can change.
            if operation in {"issues.get", "chat.get_channel", "docs.get_page"} and outcome[
                "error"
            ].endswith("was not found"):
                self._missing[key] = outcome
            return outcome

        result = outcome["result"]
        self._cache[key] = outcome
        if operation == "chat.get_channel":
            # A lookup by name also answers a later lookup by channel ID.
            for field in ("name", "id"):
                alias = {"name_or_id": result["channel"][field]}
                self._cache[_cache_key(operation, alias)] = outcome

        if operation in SEARCH_LIMITS:
            if result["count"] == len(result["results"]):
                self._cache[
                    _cache_key(operation, {**arguments, "limit": SEARCH_LIMITS[operation]})
                ] = outcome
            self._search_history.append(
                {
                    "operation": operation,
                    "query": arguments["query"],
                    "matches": result["count"],
                    "shown": len(result["results"]),
                }
            )
        for record in normalize_records(operation, result):
            self._graph.save(record)
        return outcome

    def search_history(self) -> list[dict[str, Any]]:
        """Return successful uncached searches in order, including empty searches.

        A search with 50 matches and a limit of 10 records matches=50 and shown=10.
        """
        with self._lock:
            return self._search_history.copy()

    def cached_issues(self) -> list[dict[str, Any]]:
        """Return issues fetched by issues.get, in the order they were first read.

        An issue found only through issues.search has a summary, so it is excluded.
        """
        with self._lock:
            return [
                outcome["result"]["issue"]
                for outcome in self._cache.values()
                if "issue" in outcome["result"]
            ]

    def cached_channel_message_ids(self, arguments: dict[str, Any]) -> list[str] | None:
        """Return IDs from an observed channel read. None means unknown, [] means empty."""
        with self._lock:
            entry = self._cache.get(_cache_key("chat.get_channel", arguments))
            if entry is None:
                return None
            return [message["id"] for message in entry["result"]["recent_messages"]]

    def describe_operations(self, operations: set[str]) -> str:
        """Build prompt text from API signatures and docstrings without making calls.

        For example, issues.get becomes a line beginning with "- issues.get(key)".
        Describing a mutation for a witness never grants permission to execute it.
        """
        lines = []
        for operation in sorted(operations):
            app, method = operation.split(".")
            function = getattr(getattr(self._workspace, app), method)
            arguments = [
                name if parameter.default is parameter.empty else f"{name}={parameter.default!r}"
                for name, parameter in inspect.signature(function).parameters.items()
            ]
            lines.append(f"- {operation}({', '.join(arguments)}): {inspect.getdoc(function)}")
        return "\n".join(lines)


def _cache_key(operation: str, arguments: dict[str, Any]) -> str:
    """Give equivalent argument orders the same key.

    A search with query then limit reuses a search with limit then query.
    An omitted search limit is equivalent to the explicit default.
    """
    if operation in SEARCH_LIMITS:
        arguments = {"limit": SEARCH_LIMITS[operation], **arguments}
    return json.dumps([operation, arguments], sort_keys=True)
