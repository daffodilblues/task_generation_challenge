"""Low-level application APIs. Candidates turn these into model-facing tools."""

from __future__ import annotations

import copy
import re
from typing import Any

from .environment import Environment


class WorkspaceError(RuntimeError):
    pass


READ_OPERATIONS = {
    "issues.search",
    "issues.get",
    "chat.search",
    "chat.get_channel",
    "docs.list_spaces",
    "docs.search",
    "docs.get_page",
}

MUTATION_OPERATIONS = {
    "issues.add_label",
    "issues.add_comment",
    "issues.set_status",
    "chat.post_message",
    "docs.create_page",
    "docs.update_page",
}

ALL_OPERATIONS = READ_OPERATIONS | MUTATION_OPERATIONS


def operation_app(operation: str) -> str:
    return operation.split(".", 1)[0] if operation in ALL_OPERATIONS else ""


class Workspace:
    """Container for the three ordinary Python application clients."""

    def __init__(self, environment: Environment, max_calls: int = 60):
        self._environment = environment
        self._max_calls = max_calls
        self._calls = 0
        self.profile_id = environment.profile_id
        self.issues = IssuesAPI(self)
        self.chat = ChatAPI(self)
        self.docs = DocsAPI(self)

    @property
    def calls_made(self) -> int:
        return self._calls

    def _touch(self) -> None:
        if self._calls >= self._max_calls:
            raise WorkspaceError(f"workspace API budget of {self._max_calls} calls is exhausted")
        self._calls += 1

    def _table(self, name: str) -> list[dict[str, Any]]:
        return self._environment.table(name)

    def _new_id(self, prefix: str) -> str:
        return self._environment.new_id(prefix)


def _require_text(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise WorkspaceError(f"{name} must be a non-empty string")
    return value.strip()


def _limit(value: Any, maximum: int = 20) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1 or value > maximum:
        raise WorkspaceError(f"limit must be an integer from 1 to {maximum}")
    return value


def _tokens(query: str) -> list[str]:
    return [token.casefold() for token in re.findall(r"[A-Za-z0-9_.%-]+", query) if len(token) > 1]


def _matches(query: str, values: list[Any]) -> bool:
    tokens = _tokens(query)
    haystack = " ".join(str(value or "") for value in values).casefold()
    return bool(tokens and all(token in haystack for token in tokens))


class IssuesAPI:
    def __init__(self, workspace: Workspace):
        self._workspace = workspace

    def _ticket(self, key: str) -> dict[str, Any]:
        target = _require_text(key, "key").casefold()
        for ticket in self._workspace._table("issues.tickets"):
            if str(ticket.get("key", "")).casefold() == target:
                return ticket
        raise WorkspaceError(f"issue {key!r} was not found")

    def search(self, query: str, status: str = "", limit: int = 10) -> dict[str, Any]:
        """Search issue content, optionally filtering by exact status."""
        self._workspace._touch()
        query = _require_text(query, "query")
        limit = _limit(limit, 10)
        status_folded = str(status or "").casefold()
        rows = []
        for ticket in self._workspace._table("issues.tickets"):
            if status_folded and str(ticket.get("status", "")).casefold() != status_folded:
                continue
            if _matches(query, [
                ticket.get("key"), ticket.get("title"), ticket.get("description"),
                " ".join(ticket.get("labels") or []), ticket.get("assignee_name"),
            ]):
                rows.append({
                    "key": ticket.get("key"),
                    "title": ticket.get("title"),
                    "status": ticket.get("status"),
                    "priority": ticket.get("priority"),
                    "labels": copy.deepcopy(ticket.get("labels")),
                    "assignee_name": ticket.get("assignee_name"),
                })
        return {"count": len(rows), "results": rows[:limit]}

    def get(self, key: str) -> dict[str, Any]:
        """Read one issue and its comments using the human-facing issue key."""
        self._workspace._touch()
        ticket = self._ticket(key)
        comments = [
            copy.deepcopy(row) for row in self._workspace._table("issues.comments")
            if row.get("ticket_key") == ticket.get("key")
        ]
        return {"issue": copy.deepcopy(ticket), "comments": comments}

    def add_label(self, key: str, label: str) -> dict[str, Any]:
        """Add one label; duplicate labels are rejected."""
        self._workspace._touch()
        ticket = self._ticket(key)
        label = _require_text(label, "label")
        labels = ticket.setdefault("labels", [])
        if any(str(value).casefold() == label.casefold() for value in labels):
            raise WorkspaceError(f"issue {ticket['key']} already has label {label!r}")
        labels.append(label)
        ticket["updated_at"] = self._workspace._environment.clock
        return {"changed": True, "issue": copy.deepcopy(ticket)}

    def add_comment(self, key: str, body: str) -> dict[str, Any]:
        """Add a durable issue comment as the signed-in user."""
        self._workspace._touch()
        ticket = self._ticket(key)
        body = _require_text(body, "body")
        if len(body) < 8:
            raise WorkspaceError("comment body is too short")
        comments = self._workspace._table("issues.comments")
        if any(row.get("ticket_key") == ticket["key"] and row.get("body") == body for row in comments):
            raise WorkspaceError("an exact duplicate comment already exists")
        row = {
            "id": self._workspace._new_id("comment"),
            "ticket_key": ticket["key"],
            "body": body,
            "author_id": self._workspace._environment.current_user["id"],
            "author_name": self._workspace._environment.current_user.get("name"),
            "created_at": self._workspace._environment.clock,
        }
        comments.append(row)
        ticket["updated_at"] = self._workspace._environment.clock
        return {"changed": True, "comment": copy.deepcopy(row)}

    def set_status(self, key: str, status: str) -> dict[str, Any]:
        """Move an issue through an allowed workflow transition."""
        self._workspace._touch()
        ticket = self._ticket(key)
        new_status = _require_text(status, "status")
        old_status = str(ticket.get("status") or "")
        transitions = {
            "Open": {"Investigating", "In Progress"},
            "Investigating": {"In Progress", "Resolved"},
            "In Progress": {"Investigating", "Resolved"},
            "Resolved": set(),
        }
        if new_status == old_status:
            raise WorkspaceError(f"issue is already {new_status!r}")
        if new_status not in transitions.get(old_status, set()):
            raise WorkspaceError(f"status transition {old_status!r} -> {new_status!r} is not allowed")
        ticket["status"] = new_status
        ticket["updated_at"] = self._workspace._environment.clock
        return {"changed": True, "issue": copy.deepcopy(ticket)}


class ChatAPI:
    def __init__(self, workspace: Workspace):
        self._workspace = workspace

    def _channel(self, name_or_id: str) -> dict[str, Any]:
        target = _require_text(name_or_id, "name_or_id").lstrip("#").casefold()
        for channel in self._workspace._table("chat.channels"):
            if (
                str(channel.get("id", "")).casefold() == target
                or str(channel.get("name", "")).casefold() == target
            ):
                return channel
        raise WorkspaceError(f"channel {name_or_id!r} was not found")

    def search(self, query: str, channel: str = "", limit: int = 20) -> dict[str, Any]:
        """Search message text, optionally inside one channel name or ID."""
        self._workspace._touch()
        query = _require_text(query, "query")
        limit = _limit(limit, 20)
        channel_id = self._channel(channel)["id"] if channel else ""
        rows = []
        messages = sorted(self._workspace._table("chat.messages"), key=lambda row: row.get("created_at", ""))
        for message in messages:
            if channel_id and message.get("channel_id") != channel_id:
                continue
            if _matches(query, [message.get("body"), message.get("author_name")]):
                rows.append(copy.deepcopy(message))
        return {"count": len(rows), "results": rows[-limit:]}

    def get_channel(self, name_or_id: str) -> dict[str, Any]:
        """Resolve a channel and return its recent messages."""
        self._workspace._touch()
        channel = self._channel(name_or_id)
        messages = [
            copy.deepcopy(row)
            for row in sorted(self._workspace._table("chat.messages"), key=lambda item: item.get("created_at", ""))
            if row.get("channel_id") == channel.get("id")
        ]
        return {"channel": copy.deepcopy(channel), "recent_messages": messages[-20:]}

    def post_message(self, channel_id: str, body: str) -> dict[str, Any]:
        """Post a durable message as the signed-in user."""
        self._workspace._touch()
        channel = self._channel(channel_id)
        body = _require_text(body, "body")
        if len(body) < 5:
            raise WorkspaceError("message body is too short")
        messages = self._workspace._table("chat.messages")
        if any(row.get("channel_id") == channel["id"] and row.get("body") == body for row in messages):
            raise WorkspaceError("an exact duplicate message already exists")
        row = {
            "id": self._workspace._new_id("message"),
            "channel_id": channel["id"],
            "body": body,
            "author_id": self._workspace._environment.current_user["id"],
            "author_name": self._workspace._environment.current_user.get("name"),
            "created_at": self._workspace._environment.clock,
        }
        messages.append(row)
        return {"changed": True, "message": copy.deepcopy(row)}


class DocsAPI:
    def __init__(self, workspace: Workspace):
        self._workspace = workspace

    def _space(self, space_id: str) -> dict[str, Any]:
        target = _require_text(space_id, "space_id")
        for space in self._workspace._table("docs.spaces"):
            if space.get("id") == target:
                return space
        raise WorkspaceError(f"space {space_id!r} was not found")

    def _page(self, page_id: str) -> dict[str, Any]:
        target = _require_text(page_id, "page_id")
        for page in self._workspace._table("docs.pages"):
            if page.get("id") == target:
                return page
        raise WorkspaceError(f"page {page_id!r} was not found")

    def list_spaces(self, query: str = "", status: str = "") -> dict[str, Any]:
        """List knowledge-base spaces with optional name and status filters."""
        self._workspace._touch()
        query_folded = str(query or "").casefold()
        status_folded = str(status or "").casefold()
        rows = []
        for space in self._workspace._table("docs.spaces"):
            if query_folded and query_folded not in str(space.get("name", "")).casefold():
                continue
            if status_folded and status_folded != str(space.get("status", "")).casefold():
                continue
            rows.append(copy.deepcopy(space))
        return {"count": len(rows), "spaces": rows}

    def search(self, query: str, space_id: str = "", limit: int = 20) -> dict[str, Any]:
        """Search page titles and bodies, optionally inside one space."""
        self._workspace._touch()
        query = _require_text(query, "query")
        limit = _limit(limit, 20)
        rows = []
        for page in self._workspace._table("docs.pages"):
            if space_id and page.get("space_id") != space_id:
                continue
            if _matches(query, [page.get("title"), page.get("body")]):
                rows.append({
                    "id": page.get("id"),
                    "space_id": page.get("space_id"),
                    "title": page.get("title"),
                    "status": page.get("status"),
                    "excerpt": str(page.get("body") or "")[:240],
                    "updated_at": page.get("updated_at"),
                })
        return {"count": len(rows), "results": rows[:limit]}

    def get_page(self, page_id: str) -> dict[str, Any]:
        """Read one page and its containing space."""
        self._workspace._touch()
        page = self._page(page_id)
        space = self._space(page["space_id"])
        return {"page": copy.deepcopy(page), "space": copy.deepcopy(space)}

    def create_page(self, space_id: str, title: str, body: str) -> dict[str, Any]:
        """Create a page in a current knowledge-base space."""
        self._workspace._touch()
        space = self._space(space_id)
        if str(space.get("status", "")).casefold() != "current":
            raise WorkspaceError("only a current space can accept new pages")
        title = _require_text(title, "title")
        body = _require_text(body, "body")
        if len(title) < 4 or len(body) < 12:
            raise WorkspaceError("page title or body is too short")
        pages = self._workspace._table("docs.pages")
        if any(
            row.get("space_id") == space["id"]
            and str(row.get("title", "")).casefold() == title.casefold()
            and str(row.get("status", "")).casefold() == "current"
            for row in pages
        ):
            raise WorkspaceError("a current page with that title already exists")
        row = {
            "id": self._workspace._new_id("page"),
            "space_id": space["id"],
            "title": title,
            "body": body,
            "status": "current",
            "author_id": self._workspace._environment.current_user["id"],
            "author_name": self._workspace._environment.current_user.get("name"),
            "created_at": self._workspace._environment.clock,
            "updated_at": self._workspace._environment.clock,
        }
        pages.append(row)
        return {"changed": True, "page": copy.deepcopy(row)}

    def update_page(self, page_id: str, body: str) -> dict[str, Any]:
        """Replace the body of a current page."""
        self._workspace._touch()
        page = self._page(page_id)
        if str(page.get("status", "")).casefold() != "current":
            raise WorkspaceError("only a current page can be updated")
        body = _require_text(body, "body")
        if len(body) < 12:
            raise WorkspaceError("page body is too short")
        if page.get("body") == body:
            raise WorkspaceError("replacement body is unchanged")
        page["body"] = body
        page["updated_at"] = self._workspace._environment.clock
        page["last_edited_by"] = self._workspace._environment.current_user["id"]
        return {"changed": True, "page": copy.deepcopy(page)}


def execute_operation(workspace: Workspace, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Execute one witness operation and normalize success or failure."""
    if operation not in ALL_OPERATIONS:
        return {"ok": False, "operation": operation, "error": "unsupported operation"}
    if not isinstance(arguments, dict):
        return {"ok": False, "operation": operation, "error": "arguments must be an object"}
    app_name, method_name = operation.split(".", 1)
    try:
        result = getattr(getattr(workspace, app_name), method_name)(**arguments)
        return {"ok": True, "operation": operation, "result": result}
    except (TypeError, WorkspaceError) as exc:
        return {"ok": False, "operation": operation, "error": str(exc)}
