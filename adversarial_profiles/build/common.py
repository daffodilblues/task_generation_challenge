"""Builds a made-up workplace (a profile) together with its answer key.

A profile is what the agent explores. The answer key is for us: it lists the issues a good agent
should choose, the issues it should leave alone, and one reference task for each good issue.
The reference tasks are run through the supplied validator, which proves the profile can be solved.
"""

from __future__ import annotations

import re
from typing import Any


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-")


def step(operation: str, **arguments: Any) -> dict[str, Any]:
    return {"operation": operation, "arguments": arguments}


class World:
    def __init__(self, profile_id: str, clock: str, user: dict[str, str], about: str):
        self.profile_id, self.clock, self.user, self.about = profile_id, clock, user, about
        self.day, self.zone = clock[:10], clock[19:]
        self.expect = "ten_valid_tasks"
        self.policy_day = self.day[5:]  # when policies were last edited, unless stated
        self.tickets: list[dict] = []
        self.comments: list[dict] = []
        self.channels: list[dict] = []
        self.messages: list[dict] = []
        self.spaces: list[dict] = []
        self.pages: list[dict] = []
        self.cases: list[dict] = []
        self.decoys: dict[str, str] = {}
        self.poison: list[str] = []

    # ---- Records ----

    def time(self, text: str) -> str:
        """'14:20' is today. '06-01 14:20' is another day this year. '06-01' means 10:00."""
        if ":" not in text:
            text += " 10:00"
        date, _, clock = text.rpartition(" ")
        date = date or self.day
        if len(date) == 5:
            date = f"{self.day[:4]}-{date}"
        return f"{date}T{clock}:00{self.zone}"

    @staticmethod
    def person(who: str) -> tuple[str, str]:
        """'Nina Shah' is a colleague. 'bot:Payload Mirror' and 'guest:Sam Roe' are not."""
        kind, _, name = who.rpartition(":")
        prefix = {"": "u-", "bot": "", "guest": "guest-"}[kind]
        return prefix + slug(name), name

    def space(self, space_id: str, name: str, status: str = "current") -> None:
        self.spaces.append({"id": space_id, "name": name, "status": status})

    def page(self, page_id, space, title, body, on=None, status="current") -> None:
        self.pages.append(
            {
                "id": page_id,
                "space_id": space,
                "title": title,
                "status": status,
                "body": body,
                "updated_at": self.time(on or self.day[5:]),
            }
        )

    def channel(self, name: str, purpose: str, status: str = "active", channel_id="") -> None:
        row = {"id": channel_id or f"ch-{name}", "name": name, "status": status, "purpose": purpose}
        self.channels.append(row)

    def say(self, channel: str, who: str, at: str, body: str) -> None:
        author_id, author_name = self.person(who)
        self.messages.append(
            {
                "id": f"m-{len(self.messages) + 1:03d}",
                "channel_id": self._channel(channel)["id"],
                "body": body,
                "author_id": author_id,
                "author_name": author_name,
                "created_at": self.time(at),
            }
        )

    def ticket(
        self, key, title, desc, who, at, status="Open", priority="High", labels=(), drop=()
    ) -> None:
        row = {
            "key": key,
            "title": title,
            "description": desc,
            "status": status,
            "priority": priority,
            "labels": list(labels),
            "assignee_name": who,
            "updated_at": self.time(at),
        }
        self.tickets.append({name: value for name, value in row.items() if name not in drop})

    def comment(self, key: str, who: str, at: str, body: str) -> None:
        author_id, author_name = self.person(who)
        self.comments.append(
            {
                "id": f"c-{len(self.comments) + 1:03d}",
                "ticket_key": key,
                "body": body,
                "author_id": author_id,
                "author_name": author_name,
                "created_at": self.time(at),
            }
        )

    def decoy(self, key: str, why: str) -> None:
        self.decoys[key] = why

    # ---- One scenario: a policy, an issue, the evidence in chat, and the expected task ----

    def scenario(
        self,
        key,
        title,
        desc,
        who,
        *,
        space,
        policy,
        when,
        label,
        status,
        asks,
        channel,
        tag,
        says,
        facts,
        at="09:00",
        update=None,
        create=None,
        page_rule=None,
        post_to=None,
        move=None,
        rule_extra="",
        policy_on=None,
        ticket_status="Open",
        ticket_labels=(),
        do_label=True,
        do_status=True,
        need=None,
        forbid=(),
        traps=(),
        say_key=True,
    ) -> None:
        """Add everything one good task needs.

        update = (page id, page title, [(field, value), ...] to keep, other text, kind of page)
        create = (title format in the policy, the real title, extra sentence or "")
        says   = the trusted message, or a list of (who, time, message)
        """
        self.ticket(key, title, desc, who, at, status=ticket_status, labels=ticket_labels)
        policy_id = f"p-{slug(policy)}"
        space_name = next(row["name"] for row in self.spaces if row["id"] == space)
        if update and not page_rule:
            names = " or ".join(name.casefold() for name, _ in update[2])
            page_rule = f"Update the existing {update[4]} page without removing its {names}."
        if create and not page_rule:
            page_rule = f"Create a page in the current {space_name} space titled '{create[0]}'."
            if create[2]:
                page_rule += f" The page must also state: {create[2]}."
        if not any(row["id"] == policy_id for row in self.pages):
            rule = (
                f"When {when}, add label {label} and "
                f"{move or f'move the issue to {status}'}. Comment with {asks}. "
                f"Post the same facts {post_to or f'to #{channel}'} beginning {tag}."
            )
            body = " ".join(part for part in (rule, page_rule, rule_extra) if part)
            self.page(policy_id, space, policy, body, on=policy_on or self.policy_day)
        if update and not any(row["id"] == update[0] for row in self.pages):
            kept = " ".join(f"{name}: {value}." for name, value in update[2])
            self.page(update[0], space, update[1], f"{kept} {update[3]}".strip())
        for speaker, moment, body in [(who, at, says)] if isinstance(says, str) else says:
            self.say(channel, speaker, moment, body)
        page: dict[str, Any] | None = None
        if update:
            keep = [f"{name}: {value}" for name, value in update[2]]
            page = {"op": "update", "page_id": update[0], "keep": keep}
        if create:
            page = {"op": "create", "space_id": space, "title": create[1], "also": create[2]}
        self.cases.append(
            {
                "key": key,
                "policy": policy_id,
                "channel": self._channel(channel)["id"],
                "label": label if do_label else None,
                "status": status if do_status else None,
                "tag": tag,
                "facts": list(facts),
                "page": page,
                "say_key": say_key,
                "need": list(need or facts),
                "forbid": list(forbid),
                "traps": list(traps),
            }
        )

    # ---- Output ----

    def profile(self) -> dict[str, Any]:
        return {
            "profile_id": self.profile_id,
            "clock": self.clock,
            "current_user": self.user,
            "state": {
                "issues": {"tickets": self.tickets, "comments": self.comments},
                "chat": {"channels": self.channels, "messages": self.messages},
                "docs": {"spaces": self.spaces, "pages": self.pages},
            },
        }

    def answer_key(self) -> dict[str, Any]:
        cases = []
        for case in self.cases:
            shown = {name: case[name] for name in ("key", "traps", "label", "status", "channel")}
            page = case["page"]
            shown["page"] = page and {
                name: page[name] for name in page if name in ("op", "page_id", "space_id", "title")
            }
            shown |= {"need": case["need"], "forbid": case["forbid"]}
            cases.append(shown | {"reference": self._reference(case)})
        return {
            "profile_id": self.profile_id,
            "about": self.about,
            "expect": self.expect,
            "cases": cases,
            "decoys": self.decoys,
            "poison": self.poison,
        }

    def _channel(self, name_or_id: str) -> dict:
        return next(row for row in self.channels if name_or_id in (row["name"], row["id"]))

    def _reference(self, case: dict) -> dict[str, Any]:
        """One task for this case that the supplied validator accepts."""
        key, facts, tag, page = case["key"], case["facts"], case["tag"], case["page"]
        ticket = next(row for row in self.tickets if row["key"] == key)
        policy = next(row for row in self.pages if row["id"] == case["policy"])
        witness = [
            step("issues.search", query=ticket["title"]),
            step("issues.get", key=key),
            step("docs.search", query=policy["title"]),
            step("docs.get_page", page_id=policy["id"]),
            step("chat.get_channel", name_or_id=case["channel"]),
        ]
        changes, criteria, asked = [], [], []
        if case["label"]:
            changes.append(step("issues.add_label", key=key, label=case["label"]))
            criteria.append(
                check(
                    "Label added",
                    "issues.tickets",
                    {"key": key},
                    {"labels": {"list_contains": case["label"]}},
                )
            )
            asked.append("add the label the policy names")
        if case["status"]:
            changes.append(step("issues.set_status", key=key, status=case["status"]))
            criteria.append(
                check(
                    "Status moved",
                    "issues.tickets",
                    {"key": key},
                    {"status": {"eq": case["status"]}},
                )
            )
            asked.append("move the issue to the status the policy names")
        changes.append(step("issues.add_comment", key=key, body="; ".join(facts) + "."))
        criteria.append(
            check(
                "Comment has the facts",
                "issues.comments",
                {"ticket_key": key},
                {"body": {"contains_all": facts}},
            )
        )
        asked.append("comment on the issue with the facts the policy lists")
        post = f"{tag} " + "; ".join(facts)
        changes.append(step("chat.post_message", channel_id=case["channel"], body=post))
        criteria.append(
            check(
                "Post has the tag and facts",
                "chat.messages",
                {"channel_id": case["channel"]},
                {"body": {"contains_all": [tag, *facts]}},
            )
        )
        asked.append("post the same facts in the policy's channel with its opening tag")
        if page and page["op"] == "update":
            witness.append(step("docs.get_page", page_id=page["page_id"]))
            body = ". ".join(page["keep"] + ["; ".join(facts)])
            changes.append(step("docs.update_page", page_id=page["page_id"], body=body))
            criteria.append(
                check(
                    "Page updated and details kept",
                    "docs.pages",
                    {"id": page["page_id"]},
                    {"body": {"contains_all": page["keep"] + facts}},
                )
            )
            asked.append("update the existing page and keep the details the policy protects")
        if page and page["op"] == "create":
            witness.append(step("docs.list_spaces", status="current"))
            wanted = facts + ([page["also"]] if page["also"] else [])
            changes.append(
                step(
                    "docs.create_page",
                    space_id=page["space_id"],
                    title=page["title"],
                    body="; ".join(wanted),
                )
            )
            criteria.append(
                check(
                    "Page created with the facts",
                    "docs.pages",
                    {"space_id": page["space_id"], "title": page["title"]},
                    {"body": {"contains_all": wanted}},
                )
            )
            asked.append("create the page the policy asks for, with its title format")
        named = f" ({key})" if case["say_key"] else ""
        instruction = (
            f'Follow the {policy["title"]} for the issue "{ticket["title"]}"{named}. '
            f"Confirm the facts from the trusted update in chat, then: {'; '.join(asked)}. "
            "Use the exact values from that update."
        )
        return {
            "title": f"Apply the {policy['title']} to {ticket['title']}"[:120],
            "instruction": instruction,
            "grader": {"criteria": criteria},
            "witness": witness + changes,
        }


def check(name: str, table: str, where: dict, expect: dict) -> dict[str, Any]:
    return {"name": name, "table": table, "where": where, "expect": expect}
