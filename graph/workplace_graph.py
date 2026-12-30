"""Store records and labeled relationships in one SQLite graph per run.

API records -> save -> ReferenceIndex -> exact match -> names
                  +--> container membership           -> is in
Page title match    ---------------------------------> may apply to
Explorer selection --------------------------------------> applies to / is needed for

Graph queries
    |-- get_related    -> paths up to 3 hops, at most 20 neighbors
    |-- get_candidate_issues -> opened issues in key order
    |-- evidence       -> local records within a character budget
    +-- get_supporting_records -> full evidence linked to an issue
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from collections.abc import Iterator
from itertools import islice
from pathlib import Path
from typing import Any

from graph.reference_index import ReferenceIndex
from tracing.trace import NoOpTrace, Trace

LINK_TYPES = ("is in", "names", "may apply to", "applies to", "is needed for")

TABLES = f"""
CREATE TABLE IF NOT EXISTS records (
    id TEXT PRIMARY KEY,
    type TEXT,        -- space, page, channel, message or issue
    name TEXT,        -- how other records refer to it: an issue key, page title or channel name
    title TEXT,
    status TEXT,
    text TEXT,
    is_complete INTEGER,  -- 1 for full data, 0 for a page excerpt or issue summary
    data TEXT         -- the original record, as JSON
);
CREATE TABLE IF NOT EXISTS links (
    from_id TEXT,
    to_id TEXT,
    type TEXT NOT NULL CHECK (type IN {LINK_TYPES}),
    reason TEXT,
    PRIMARY KEY (from_id, to_id, type)
);
CREATE INDEX IF NOT EXISTS incoming ON links(to_id, type);
CREATE INDEX IF NOT EXISTS by_type ON records(type, is_complete);
"""
# An issue reaches its policy in 3 steps: issue < message > channel < policy.
MAX_STEPS = 3
MAX_RELATED = 20


class WorkplaceGraph:
    def __init__(self, path: Path, trace: Trace | None = None):
        """Open a SQLite graph and rebuild its in-memory index from saved records.

        WorkplaceGraph(Path("graph.sqlite")) can reopen yesterday's graph.
        WorkplaceGraph(Path(":memory:")) starts a temporary graph for a test.
        """
        self._trace = trace if trace is not None else NoOpTrace()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.RLock()  # Agents that work at the same time share this graph.
        self._db.row_factory = sqlite3.Row
        self._db.executescript(TABLES)
        self._references = ReferenceIndex()
        for record in self._query("SELECT id, name, title, text FROM records"):
            self._references.update(record)

    # Saving
    def save(self, record: dict[str, Any]) -> None:
        """Insert or update a record, then link it to records already in the graph.

        A message mentions an issue key. Saving it links the message to its
        channel. Once both the issue and message are present, the graph adds
        message --names--> issue, whichever record arrived first.

        A full issue replaces its search summary. A later summary cannot erase it.
        """
        old = self.get(record["id"])
        if old and old["is_complete"] and not record["is_complete"]:
            return  # A search result must not replace the full record.
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR REPLACE INTO records VALUES "
                "(:id, :type, :name, :title, :status, :text, :is_complete, :data)",
                {**record, "data": json.dumps(record["data"], ensure_ascii=False)},
            )
            self._trace.graph_event(
                "update" if old else "node",
                **_summary(record),
                is_complete=record["is_complete"],
                text=record["text"],
            )
            if record["container_id"]:
                self._link(record["id"], record["container_id"], "is in")
            # Search excerpts can change when opened. Rebuild their reference links.
            if old:
                self._trace.graph_event("clear_references", id=record["id"])
                self._db.execute(
                    "DELETE FROM links WHERE type = 'names' AND (from_id = ? OR to_id = ?)",
                    (record["id"], record["id"]),
                )
            for other_id in sorted(self._references.update(record)):
                other = self.get(other_id)
                if _mentions_name(record, other):
                    self._link(record["id"], other["id"], "names")
                if _mentions_name(other, record):
                    self._link(other["id"], record["id"], "names")

    def save_evidence_links(
        self, issue_key: str, source_id: str, reason: str, other_ids: list[str]
    ) -> None:
        """Replace the primary source and supporting links for one issue.

        Suppose a page sets a deadline and a message confirms it was missed.

            graph.save_evidence_links(issue_key, page_id, "Deadline missed", [message_id])

            page    --applies to-----> issue    reason = "Deadline missed"
            message --is needed for--> issue

        Calling it again with an empty list removes the previous supporting links.
        If the message also mentions the issue key, that separate reference remains.
        """
        with self._lock, self._db:
            self._trace.graph_event("clear_selection", id=issue_key)
            self._db.execute(  # A corrected one replaces the old one.
                "DELETE FROM links WHERE to_id = ? AND type IN ('applies to', 'is needed for')",
                (issue_key,),
            )
            self._link(source_id, issue_key, "applies to", reason)
            for other_id in other_ids:
                self._link(other_id, issue_key, "is needed for")

    def save_possible_match(self, page_id: str, issue_key: str, reason: str) -> None:
        """Store a tentative match found by searching with words from a page title.

        graph.save_possible_match(page_id, issue_key, "Shared title words")
        adds page --may apply to--> issue. This alone does not select the issue.
        """
        with self._lock, self._db:
            self._link(page_id, issue_key, "may apply to", reason)

    def _link(self, from_id: str, to_id: str, type: str, reason: str = "") -> None:
        """Write one directed edge and emit the same edge to the viewer.

        _link(message_id, channel_id, "is in") records the message’s channel.
        Repeating the same source, target and type updates the existing edge.
        """
        if type not in LINK_TYPES:
            raise ValueError(f"Unknown relationship type: {type!r}")
        self._db.execute(
            "INSERT OR REPLACE INTO links VALUES (?, ?, ?, ?)", (from_id, to_id, type, reason)
        )

        self._trace.graph_event("link", source=from_id, target=to_id, type=type, reason=reason)

    # Looking things up

    def get(self, record_id: str) -> dict[str, Any] | None:
        """Look up one stored row by ID, including partial records.

        graph.get(issue_key) returns None before discovery. After an issue search
        it can return a row with is_complete = 0 and data stored as JSON text.
        """
        rows = self._query("SELECT * FROM records WHERE id = ?", record_id)
        return rows[0] if rows else None

    def get_links(self, link_type: str) -> list[dict[str, str]]:
        """Read edges of one type in insertion order.

        If a page governs an issue, graph.get_links("applies to") includes
        a row with from_id=page_id, to_id=issue_key, type and the explorer's reason.
        """
        return self._query("SELECT * FROM links WHERE type = ? ORDER BY rowid", link_type)

    def count_links(self, link_type: str) -> int:
        """Count edges of one type without loading their records.

        One primary source and two supporting messages for a single issue give
        count_links("applies to") == 1 and count_links("is needed for") == 2.
        """
        rows = self._query("SELECT COUNT(*) AS count FROM links WHERE type = ?", link_type)
        return rows[0]["count"]

    def get_supporting_records(self, issue_key: str, source_id: str) -> list[dict[str, Any]]:
        """Collect complete records for the writer, deduplicated by ID.

        get_supporting_records(issue_key, page_id) can return the issue, page,
        space, message and channel. A message that both mentions the issue
        and was selected as evidence appears only once.
        """
        about = self._query(
            "SELECT from_id AS id FROM links "
            "WHERE to_id = ? AND type IN ('names', 'is needed for')",
            issue_key,
        )
        ids = [issue_key, source_id, *(row["id"] for row in about)]
        places = []
        for id in ids[1:]:
            places += self._query(
                "SELECT to_id AS id FROM links WHERE from_id = ? AND type = 'is in'", id
            )
        channels = self._query(
            "SELECT to_id AS id FROM links JOIN records ON id = to_id "
            "WHERE from_id = ? AND links.type = 'names' AND records.type = 'channel'",
            source_id,
        )
        ids += [row["id"] for row in [*places, *channels]]
        records = [self.get(id) for id in dict.fromkeys(ids)]
        return [_record_data(record) for record in records if record and record["is_complete"]]

    def get_related(self, record_id: str) -> list[dict[str, Any]]:
        """Follow edges in either direction, breadth-first, and keep the first path.

        A message mentions an issue. A page names the channel containing that message.
        Starting from the issue, get_related(issue_key) can reach the page in three hops.
            issue <--names-- message --is in--> channel <--names-- page

        The result includes each neighbor's summary and the path in stored edge
        directions. Stop at 3 hops or 20 neighbors. Never use a space as a bridge.
        """
        return list(islice(self._walk_related(record_id), MAX_RELATED))

    def _walk_related(self, record_id: str) -> Iterator[dict[str, Any]]:
        """Limit displayed neighbors separately from reachability checks in gaps()."""
        paths: dict[str, list[str]] = {record_id: []}
        nearest = [record_id]
        for _ in range(MAX_STEPS):
            found = []
            for current in nearest:
                for link in self._query(
                    # Visit the channel's policy before filling the display with chat messages.
                    """SELECT links.* FROM links
                    JOIN records ON records.id = CASE WHEN from_id = ? THEN to_id ELSE from_id END
                    WHERE from_id = ? OR to_id = ?
                    ORDER BY records.type = 'message', links.type, from_id, to_id""",
                    current,
                    current,
                    current,
                ):
                    other = link["to_id"] if link["from_id"] == current else link["from_id"]
                    record = self.get(other)
                    # A space holds unrelated pages, so it does not connect them.
                    if other in paths or record is None or record["type"] == "space":
                        continue
                    step = f"{link['from_id']} {link['type']} {link['to_id']}"
                    if link["reason"]:
                        step += f": {link['reason']}"
                    paths[other] = [*paths[current], step]
                    yield {**_summary(record), "path": paths[other]}
                    found.append(other)
            nearest = found

    def needs_shortlist(self) -> bool:
        """Decide whether the explorer needs a smaller opening prompt.

        121 records trigger a shortlist. So do just 10 records if their stored
        JSON exceeds 40,000 characters in total.
        """
        totals = self._query("SELECT COUNT(*) AS n, SUM(length(data)) AS chars FROM records")[0]
        return totals["n"] > 120 or (totals["chars"] or 0) > 40_000

    def sample_current_pages_and_spaces(self) -> list[dict]:
        """Give the explorer up to 20 current page or space titles to start searching.

        For example, a space named "Reliability" can suggest a search even when
        the graph has no issues. Each result includes id, type and a short title.
        """
        return self._query(
            "SELECT id, type, substr(title, 1, 100) AS title FROM records "
            "WHERE type IN ('space', 'page') AND lower(status) = 'current' "
            "ORDER BY type, id LIMIT 20"
        )

    def get_candidate_issues(self, offset: int = 0) -> dict:
        """List opened issues in key order. The explorer decides which to investigate.

        Fetch one extra row to tell whether another page exists. For example,
        23 issues yield 20 with next_offset=20, then three with next_offset=None.
        """
        rows = self._query(
            """
            SELECT id AS issue_key, substr(title, 1, 100) AS title,
                   substr(status, 1, 40) AS status
            FROM records
            WHERE type = 'issue' AND is_complete = 1 AND lower(status) != 'resolved'
            ORDER BY id
            LIMIT 21 OFFSET ?
            """,
            offset,
        )
        return {"issues": rows[:20], "next_offset": offset + 20 if len(rows) > 20 else None}

    def evidence(self, record_id: str) -> dict:
        """Collect nearby complete records within 6,000 characters of stored JSON.

        If the issue uses 5,500 characters and a message needs 700, evidence(issue_key)
        lists the message ID in omitted_ids. A partial starting record returns an error.
        Even the starting record is omitted if it alone exceeds the budget.
        """
        root = self.get(record_id)
        if not root or not root["is_complete"]:
            return {"ok": False, "error": "Open this record with read_workplace first"}
        records, omitted = [], []
        remaining = 6000
        for key in [record_id, *(item["id"] for item in self.get_related(record_id))]:
            record = self.get(key)
            if not record["is_complete"] or len(record["data"]) > remaining:
                omitted.append(key)
                continue
            records.append(_record_data(record))
            remaining -= len(record["data"])
        return {"ok": True, "records": records, "omitted_ids": omitted}

    def complete_records(self) -> list[dict[str, Any]]:
        """Return all fully fetched records for the explorer's initial prompt.

        A page found by docs.search is absent until docs.get_page fetches its
        body. A resolved issue fetched by issues.get is included.
        """
        return [
            _record_data(record)
            for record in self._query(
                "SELECT * FROM records WHERE is_complete = 1 ORDER BY type, id"
            )
        ]

    def gaps(self) -> dict[str, list[str]]:
        """Suggest where to search next based on missing links in the observed graph.

        A fully fetched issue appears in issues_without_a_page until a page is
        reachable within the traversal limits. A space leaves spaces_without_a_page
        as soon as a page excerpt links to it.
        """
        complete = self._query("SELECT * FROM records WHERE is_complete = 1 ORDER BY id")
        spaces = self._query(
            """
            SELECT * FROM records AS space WHERE type = 'space' AND lower(status) = 'current'
            AND NOT EXISTS (SELECT 1 FROM links WHERE to_id = space.id AND type = 'is in')
            ORDER BY id
            """
        )
        return {
            "pages_without_an_issue": [
                record["id"]
                for record in complete
                if record["type"] == "page"
                and record["status"].casefold() == "current"
                and not self._reaches_type(record["id"], "issue")
            ],
            "issues_without_a_page": [
                record["id"]
                for record in complete
                if record["type"] == "issue" and not self._reaches_type(record["id"], "page")
            ],
            "spaces_without_a_page": [space["id"] for space in spaces],
        }

    def size(self) -> dict[str, int]:
        """Count distinct records by type, including partial records.

        One issue and two messages give {"issue": 1, "message": 2}. Fetching
        the full issue after its summary leaves the count unchanged.
        """
        rows = self._query(
            "SELECT type, COUNT(*) AS count FROM records GROUP BY type ORDER BY type"
        )
        return {row["type"]: row["count"] for row in rows}

    def _reaches_type(self, record_id: str, record_type: str) -> bool:
        """Check whether a nearby record has the requested type.

        _reaches_type(issue_key, "page") is true if a path through a message
        and its channel reaches a page within three hops, even beyond the display limit.
        """
        return any(record["type"] == record_type for record in self._walk_related(record_id))

    def _query(self, query: str, *values: Any) -> list[dict[str, Any]]:
        """Run a parameterized query under the shared lock and return dictionaries.

        _query("SELECT type FROM records WHERE id = ?", issue_key) returns
        [{"type": "issue"}] if the issue exists, otherwise [].
        """
        with self._lock:
            return [dict(row) for row in self._db.execute(query, values)]


def _mentions_name(record: dict[str, Any], other: dict[str, Any]) -> bool:
    """Check whether a title or body mentions another record's complete name.

    A page titled "Release Guide" matches "See Release Guide" but not "Release Guides".
    A single plain word such as "general" only matches as "#general".
    """
    name = other["name"].casefold()
    text = f"{record['title']}\n{record['text']}".casefold()
    if not name or name not in text:
        return False
    is_plain_word = re.fullmatch(r"\w+", name) is not None
    start = "#" if is_plain_word else r"(?<![\w-])"
    return re.search(rf"{start}{re.escape(name)}(?![\w-])", text) is not None


def _record_data(record: dict[str, Any]) -> dict[str, Any]:
    """Decode a stored row into the original payload with its record type.

    For an issue, the stored JSON becomes a dictionary with type="issue".
    The caller can read the issue key and comments directly from that dictionary.
    """
    return {"type": record["type"], **json.loads(record["data"])}


def _summary(record: dict[str, Any]) -> dict[str, Any]:
    """Keep just the fields needed to identify a node in a path or trace.

    For a long issue, keep id, type, title and status. Leave out the description
    and comments so a list of neighbors stays small.
    """
    return {field: record[field] for field in ("id", "type", "title", "status")}
