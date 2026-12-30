"""Matched engineering fixtures for offline evaluation. No answer key enters the workspace."""

from taskgen.environment import Environment

PROFILES = ("engineering_rfcs", "engineering_chat")
# Each row is a service, its observed value and its limit. Equality is a negative control.
CASES = [
    (
        "Release",
        "canary failures",
        "percent",
        "pause the rollout",
        [("Aurora", 4, 2), ("Tamarind", 1, 2), ("Larch", 7, 5), ("Harbor", 3, 1)],
    ),
    (
        "Storage",
        "replica lag",
        "minutes",
        "defer the cutover",
        [("Maple", 31, 15), ("Kite", 8, 5), ("Pebble", 10, 10), ("Delta", 18, 12)],
    ),
    (
        "Build",
        "queue wait",
        "minutes",
        "reserve overflow capacity",
        [("Atlas", 24, 20), ("Juniper", 18, 10), ("Saffron", 42, 30), ("Fjord", 6, 10)],
    ),
    (
        "Gateway",
        "request latency",
        "ms",
        "hold the routing change",
        [("Cedar", 210, 210), ("Birch", 390, 300), ("Beacon", 425, 400), ("Orchid", 330, 250)],
    ),
]


def fixture(profile_id):
    if profile_id not in PROFILES:
        raise ValueError(profile_id)
    spaces, pages, channels, messages, tickets = [], [], [], [], []
    expected = {}
    for index, (team, metric, unit, action, services) in enumerate(CASES):
        name = team.lower()
        room = f"{name}-review"
        space_id = f"s-{name}"
        channel_id = f"ch-{name}"
        spaces.append(
            {"id": space_id, "name": f"{team} engineering decisions", "status": "current"}
        )
        channels.append(
            {"id": channel_id, "name": room, "status": "current", "purpose": f"{team} reviews"}
        )
        rule = (
            f"{team} engineering decision for this week's reviews. Only when {metric} strictly "
            f"exceed the service limit, {action}. Add the {name}-hold label, comment on the "
            f"ticket with the measurement, limit and decision, and post the decision with the "
            f"service name, owner and next check in #{room}. Otherwise no work is required."
        )
        source = f"decision-{name}"
        if profile_id == "engineering_rfcs":
            pages.append(
                {
                    "id": source,
                    "space_id": space_id,
                    "title": f"RFC {index + 1} · {team} review",
                    "body": rule,
                    "status": "current",
                    "updated_at": "2026-12-28T09:00:00Z",
                }
            )
        else:
            messages.append(
                {
                    "id": source,
                    "channel_id": channel_id,
                    "author_name": "Engineering lead",
                    "author_id": "lead",
                    "created_at": "2026-12-28T09:00:00Z",
                    "body": rule,
                }
            )
        for j, (service, actual, limit) in enumerate(services):
            key = f"{team.upper()}-{150 + index * 10 + j}"
            owner = ("Ellis", "Robin", "Devi", "Sam")[(index + j) % 4]
            tickets.append(
                {
                    "key": key,
                    "title": f"{service} {name} review",
                    "status": "Open",
                    "priority": "Medium",
                    "labels": [name],
                    "assignee_name": owner,
                    "description": f"{service} limit for {metric} is {limit} {unit}. "
                    f"Check the latest sample in #{room} before deciding.",
                    "updated_at": "2026-12-29T10:00:00Z",
                }
            )
            messages.append(
                {
                    "id": f"sample-{key}",
                    "channel_id": channel_id,
                    "author_name": owner,
                    "author_id": owner.lower(),
                    "created_at": "2026-12-29T11:00:00Z",
                    "body": f"{key} {service} {name} review: {metric} measured {actual} "
                    f"{unit}. Next check at {14 + j}:00 UTC today.",
                }
            )
            if actual > limit:
                expected[key] = source
    env = Environment(
        {
            "profile_id": profile_id,
            "clock": "2026-12-29T12:00:00Z",
            "current_user": {"id": "reviewer", "name": "Reviewer"},
            "state": {
                "issues": {"tickets": tickets, "comments": []},
                "docs": {"spaces": spaces, "pages": pages},
                "chat": {"channels": channels, "messages": messages},
            },
        }
    )
    return env, expected
