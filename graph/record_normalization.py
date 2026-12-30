"""Translate workplace responses into the records that WorkplaceGraph.save expects.

API result -> normalize_records -> one record per space, page, channel, message or issue
    docs.get_page    -> space + complete page
    chat.get_channel -> channel + recent messages
    issues.get       -> one issue with its comments
"""

from typing import Any


def normalize_records(operation: str, result: dict[str, Any]) -> list[dict[str, Any]]:
    """Convert one successful response into zero or more graph records.

    A document search returning three pages creates three partial records.
    Opening one page returns two records, its space and the complete page.
    """
    if operation == "docs.list_spaces":
        return [_space_record(space) for space in result["spaces"]]
    if operation == "docs.search":
        return [_page_record(page, is_complete=False) for page in result["results"]]
    if operation == "docs.get_page":
        return [_space_record(result["space"]), _page_record(result["page"], is_complete=True)]
    if operation == "chat.search":
        return [_message_record(message) for message in result["results"]]
    if operation == "chat.get_channel":
        messages = [_message_record(message) for message in result["recent_messages"]]
        return [_channel_record(result["channel"]), *messages]
    if operation == "issues.search":
        return [_issue_record(issue) for issue in result["results"]]
    if operation == "issues.get":
        return [_issue_record(result["issue"], result["comments"])]
    return []  # A new API operation needs a mapping before it can populate the graph.


def _space_record(space: dict) -> dict:
    """Use the space name for display only. Mentioning a team name should not link its space."""
    return _graph_record("space", space["id"], space["name"], space, status=space["status"])


def _page_record(page: dict, *, is_complete: bool) -> dict:
    """Use the excerpt for a search hit and the body for a full page read.

    If a current and archived page share a title, only the current page
    can be referenced by that title. Both still belong to their space.
    """
    return _graph_record(
        "page",
        page["id"],
        page["title"],
        page,
        reference_name=page["title"] if page["status"].casefold() == "current" else "",
        status=page["status"],
        text=page["body"] if is_complete else page["excerpt"],
        container_id=page["space_id"],
        is_complete=is_complete,
    )


def _channel_record(channel: dict) -> dict:
    """Use the channel name for references such as #support and its purpose as searchable text."""
    return _graph_record(
        "channel",
        channel["id"],
        channel["name"],
        channel,
        reference_name=channel["name"],
        status=channel["status"],
        text=channel.get("purpose", ""),
    )


def _message_record(message: dict) -> dict:
    """A message belongs to its channel. Its body can mention an issue or a page."""
    return _graph_record(
        "message",
        message["id"],
        f"Message from {message['author_name']}",
        message,
        text=message["body"],
        container_id=message["channel_id"],
    )


def _issue_record(issue: dict, comments: list[dict] | None = None) -> dict:
    """Keep comments on the issue and include their text when finding references.

    A search summary has no comment thread (None). A full issue with no
    comments has an empty thread ([]) and still counts as complete.
    """
    thread = comments or []
    text = "\n".join([issue.get("description", ""), *(comment["body"] for comment in thread)])
    return _graph_record(
        "issue",
        issue["key"],
        issue["title"],
        {**issue, "comments": thread},
        reference_name=issue["key"],
        status=issue["status"],
        text=text,
        is_complete=comments is not None,
    )


def _graph_record(
    record_type: str,
    record_id: str,
    title: str,
    data: dict,
    *,
    reference_name: str = "",
    status: str = "",
    text: str = "",
    container_id: str = "",
    is_complete: bool = True,
) -> dict[str, Any]:
    """Keep the API payload alongside the fields used for display and linking.

    For an issue, title is what the reader sees, name is the issue key that
    other records can mention, and text combines the description and comments.
    """
    return {
        "id": record_id,
        "type": record_type,
        "name": reference_name,
        "title": title,
        "status": status,
        "text": text,
        "is_complete": is_complete,
        "data": data,
        "container_id": container_id,
    }
