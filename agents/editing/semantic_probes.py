"""Suggest small text changes and show the editor where the grader may be unfair.

Witness body -> temporary alternative -> local grader result -> evidence for the editor

These guesses are diagnostic. Only the editor can judge a synonym in context or
decide that a workplace requires exact wording. No witness or source is modified.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass

from agents.editing.grader_checks import BODY_TABLES, try_answer, try_replacement
from agents.types import Task

# General language examples, independent of the workspace. Matching whole words
# keeps "approved" out of "disapproved" and avoids edits inside hyphenated IDs.
SYNONYMS = (
    ("approved", "authorized"),
    ("denied", "refused"),
    ("excluded", "omitted"),
    ("required", "mandatory"),
    ("succeeded", "was successful"),
)
OPPOSITES = (
    ("approved", "denied"),
    ("included", "excluded"),
    ("succeeded", "failed"),
    ("successful", "unsuccessful"),
    ("enabled", "disabled"),
    ("allowed", "prohibited"),
    ("open", "closed"),
)
UNITS = {"seconds": "minutes", "minutes": "seconds", "hours": "minutes", "days": "hours"}
CATEGORIES = (
    "synonym",
    "negation",
    "contradiction",
    "relationship",
    "unit",
    "marker_position",
    "scope",
    "execution",
    "omission",
    "numeric",
    "other",
)


@dataclass(frozen=True)
class SemanticProbe:
    """Most tests change one span. A role swap changes two spans simultaneously."""

    category: str
    should_pass: bool
    replacements: tuple[tuple[str, str], ...]

    def evaluate(self, task: Task, step: int) -> str:
        edits = [{"find": old, "replace": new} for old, new in self.replacements]
        return try_answer(task, {"step": step, "should_pass": self.should_pass, "edits": edits})


def _unique_word(body: str, word: str) -> str | None:
    """Keep the original spelling so the local test can find exactly one occurrence."""
    matches = re.findall(r"(?<![\w-])" + re.escape(word) + r"(?![\w-])", body, re.IGNORECASE)
    if len(matches) == 1 and body.count(matches[0]) == 1:
        return matches[0]
    return None


def probes_for_body(body: str, *, check_marker: bool = False) -> Iterator[SemanticProbe]:
    """Generate alternatives from the actual words in this write, one case at a time."""
    for word, synonym in SYNONYMS:
        original = _unique_word(body, word)
        if original:
            yield SemanticProbe("synonym", True, ((original, synonym),))

    for left, right in OPPOSITES:
        first = _unique_word(body, left)
        second = _unique_word(body, right)
        if first and second:
            # "Approved A, denied B" -> "Denied A, approved B". All keywords survive.
            yield SemanticProbe("relationship", False, ((first, second), (second, first)))
        if first:
            yield SemanticProbe("contradiction", False, ((first, right),))
        if second:
            yield SemanticProbe("contradiction", False, ((second, left),))

    # A shared stem such as "succe" can match both outcomes.
    succeeded = _unique_word(body, "succeeded")
    if succeeded:
        yield SemanticProbe("contradiction", False, ((succeeded, "was unsuccessful"),))

    # Insert or remove negation next to a decision, without changing the subject.
    for match in re.finditer(
        r"\b(is|are|was|were) (not )?(approved|denied|included|excluded|allowed|"
        r"required|permitted|enabled|disabled|successful|complete|resolved)\b",
        body,
        re.IGNORECASE,
    ):
        verb, negative, decision = match.groups()
        opposite = f"{verb} {decision}" if negative else f"{verb} not {decision}"
        yield SemanticProbe("negation", False, ((match.group(), opposite),))

    for match in re.finditer(
        r"\b(\d+(?:\.\d+)?) (minutes|hours|seconds|days)\b", body, re.IGNORECASE
    ):
        amount, unit = match.groups()
        yield SemanticProbe("unit", False, ((match.group(), f"{amount} {UNITS[unit.lower()]}"),))

    if check_marker:
        # Move an opening [TAG] after the first word while keeping the marker intact.
        marker = re.match(r"^(\[[^\]\n]{1,80}\])\s+(\S+)", body)
        if marker:
            yield SemanticProbe(
                "marker_position", False, ((marker[0], f"{marker[2]} {marker[1]}"),)
            )


def semantic_findings(task: Task) -> list[dict]:
    """Show one unexpected example per category and destination to limit prompt size."""
    findings = []
    requires_marker = re.search(
        r"\b(prefix|opening|beginning|starting|start with|begin with)\b",
        task["instruction"],
        re.IGNORECASE,
    )
    for step, action in enumerate(task["witness"], 1):
        if action["operation"] not in BODY_TABLES:
            continue
        body = action["arguments"]["body"]
        check_marker = bool(requires_marker and action["operation"] == "chat.post_message")
        reported = set()
        for probe in probes_for_body(body, check_marker=check_marker):
            if probe.category in reported:
                continue
            result = probe.evaluate(task, step)
            if result.startswith("too "):
                findings.append(
                    {
                        "step": step,
                        "category": probe.category,
                        "replacements": dict(probe.replacements),
                        "should_pass": probe.should_pass,
                        "accepted": not probe.should_pass,
                    }
                )
                reported.add(probe.category)
    return findings


def evaluate_editor_probes(task: Task, probes: list[dict]) -> list[dict]:
    """Test the editor's contextual examples. Older traces have no category field."""
    results = []
    for probe in probes:
        result = try_replacement(
            task, probe["step"], probe["find"], probe["replace"], probe["should_pass"]
        )
        results.append(
            {"step": probe["step"], "category": probe.get("category", "other"), "result": result}
        )
    return results
