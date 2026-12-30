"""Try temporary changes to witness text without modifying the task or spending validator calls.

Alternative answer -> run the body checks for that destination -> compare with should_pass
    Correct wording rejected -> too strict
    Wrong fact accepted      -> too loose
    Cannot isolate the edit  -> ignored

Only the supplied validator replays operations and evaluates row filters.
"""

import re
from itertools import pairwise
from typing import Any

from agents.editing.numeric_edits import edits as numeric_edits
from agents.types import Criterion, Task

BODY_TABLES = {
    "issues.add_comment": "issues.comments",
    "chat.post_message": "chat.messages",
    "docs.create_page": "docs.pages",
    "docs.update_page": "docs.pages",
}


def try_answer(task: Task, answer: dict[str, Any]) -> str:
    """Test a hypothetical answer against the grader for one witness step.

    For example, replace "15:00" with "3:00 PM" in the comment at step 7.
    If should_pass is true and a criterion rejects the new body, report "too strict".
    """
    number = answer.get("step")
    if type(number) is not int or not 1 <= number <= len(task["witness"]):
        return "ignored: unknown witness step"
    step = task["witness"][number - 1]  # Witness steps count from 1, including reads.
    table = BODY_TABLES.get(step["operation"])
    if not table:
        return "ignored: target must write a body"
    if not has_single_write(task, table):
        return "ignored: multiple writes to this table require full replay"

    body = step["arguments"]["body"]
    try:
        replacements = _unique_replacements(body, answer["edits"])
    except ValueError as error:
        return f"ignored: {error}"
    changed = replace_together(body, replacements)
    if changed == body:
        return "ignored: the edits change nothing"

    # Check the original first so we can attribute any rejection to this specific change.
    checks = [
        check
        for check in task["grader"]["criteria"]
        if check["table"] == table and "body" in check["expect"]
    ]
    if not all(_body_passes(check, body) for check in checks):
        return "ignored: original body does not pass locally"
    failed = [check["name"] for check in checks if not _body_passes(check, changed)]
    target = f"step {number} ({step['operation']})"
    if answer["should_pass"] and failed:
        return f"too strict: {failed} rejects the fair change {replacements} at {target}"
    if not answer["should_pass"] and not failed:
        return f"too loose: the wrong change {replacements} at {target} is accepted"
    return "as expected"


def has_single_write(task: Task, table: str) -> bool:
    """With two chat posts, local checks cannot tell which row each criterion targets."""
    return sum(BODY_TABLES.get(step["operation"]) == table for step in task["witness"]) == 1


def _unique_replacements(body: str, edits: list[dict]) -> dict[str, str]:
    """Each edit needs one unambiguous location in the original text."""
    replacements = {}
    spans = []
    for edit in edits:
        phrase = edit["find"]
        if not phrase or phrase in replacements or body.count(phrase) != 1:
            raise ValueError("each edit must match exactly once in the target body")
        start = body.index(phrase)
        spans.append((start, start + len(phrase)))
        replacements[phrase] = edit["replace"]

    # Replacing both "May 3" and "May" in the same date would be ambiguous.
    for (_, end), (next_start, _) in pairwise(sorted(spans)):
        if end > next_start:
            raise ValueError("edits overlap")
    return replacements


def replace_together(text: str, replacements: dict[str, str]) -> str:
    """Swap 'Ana' and 'Sam' in one pass. Sequential replacements would turn both into Ana."""
    if not replacements:
        return text
    pattern = "|".join(re.escape(phrase) for phrase in replacements)
    return re.sub(pattern, lambda match: replacements[match.group()], text)


def _body_passes(check: Criterion, text: str) -> bool:
    """A contains_all rule for ['Ana', '15:00'] requires both fragments in this body."""
    rule = check["expect"]["body"]
    if "eq" in rule:
        return text == rule["eq"]
    fragments = [rule["contains"]] if "contains" in rule else rule.get("contains_all")
    normalized_body = normalize_text(text)
    return fragments is not None and all(normalize_text(f) in normalized_body for f in fragments)


def normalize_text(text: Any) -> str:
    """Match the validator's containment rules. 'Due   TODAY' becomes 'due today'."""
    return re.sub(r"\s+", " ", str(text or "")).strip().casefold()


def try_replacement(task: Task, step: int, before: str, after: str, should_pass: bool) -> str:
    """Run one replacement from either the editor's probes or the automatic numeric tests."""
    return try_answer(
        task,
        {
            "step": step,
            "should_pass": should_pass,
            "edits": [{"find": before, "replace": after}],
        },
    )


def numeric_findings(task: Task) -> list[dict[str, Any]]:
    """Tell the editor once if the same unexpected result occurs in several places.

    For example, both a comment and a page might accept 142% for 42%. Group the
    finding with steps [7, 9] so the editor can inspect both destinations.
    """
    groups = {}
    for number, step in enumerate(task["witness"], 1):
        if step["operation"] not in BODY_TABLES:
            continue
        for edit in numeric_edits(step["arguments"].get("body", "")):
            result = try_replacement(task, number, edit.before, edit.after, edit.should_pass)
            if result.startswith("too "):
                groups.setdefault(edit, []).append(number)

    # Only unexpected results are reported, so acceptance is opposite to should_pass.
    return [
        {
            "case": edit.kind,
            "from": edit.before,
            "to": edit.after,
            "accepted": not edit.should_pass,
            "steps": steps,
        }
        for edit, steps in groups.items()
    ]


def compare_body_rule(task: Task, fragments: list[str], probes: list[dict]) -> dict:
    """Test a possible replacement for one body rule before keeping a known limitation.

    Example: "18%" accepts "118%". "at 18%" may fix that but reject "18% migrated".
    Keep the witness, other expectations and row filters unchanged.
    """
    if (
        not isinstance(fragments, list)
        or not fragments
        or not all(isinstance(value, str) and value.strip() for value in fragments)
    ):
        raise ValueError("Supply alternative_fragments with the proposed full body rule")
    if {p["should_pass"] for p in probes} != {True, False}:
        raise ValueError("Supply both a fair alternative and a wrong answer")
    step = probes[0]["step"]
    if not 1 <= step <= len(task["witness"]) or any(p["step"] != step for p in probes):
        raise ValueError("Use one existing witness step for the comparison")
    action = task["witness"][step - 1]
    table = BODY_TABLES.get(action["operation"])
    checks = [
        c for c in task["grader"]["criteria"] if c["table"] == table and "body" in c["expect"]
    ]
    if not table or not has_single_write(task, table) or len(checks) != 1:
        raise ValueError("Choose a destination with one write and one body criterion")

    old = checks[0]["expect"]["body"]
    old_fragments = [old["contains"]] if "contains" in old else old.get("contains_all", [])
    if set(map(normalize_text, fragments)) == set(map(normalize_text, old_fragments)):
        raise ValueError("Try a different rule, not the same fragments in a different order")

    # Only one criterion controls this body. Score identical examples under each rule.
    rule = {"contains": fragments[0]} if len(fragments) == 1 else {"contains_all": fragments}
    alternative = {**checks[0], "expect": {**checks[0]["expect"], "body": rule}}
    body = action["arguments"]["body"]
    original_errors, alternative_errors = [], []
    answers = set()
    for number, probe in enumerate(probes, 1):
        if not probe["find"] or body.count(probe["find"]) != 1:
            raise ValueError("Each probe must change one unique fragment of this body")
        answer = body.replace(probe["find"], probe["replace"], 1)
        if answer == body or answer in answers:
            raise ValueError("Use distinct alternative answers")
        answers.add(answer)
        if _body_passes(checks[0], answer) != probe["should_pass"]:
            original_errors.append(number)
        if _body_passes(alternative, answer) != probe["should_pass"]:
            alternative_errors.append(number)

    witness_passes = _body_passes(alternative, body)
    return {
        "step": step,
        "original_failed_probes": original_errors,
        "alternative_failed_probes": alternative_errors,
        "alternative_accepts_witness": witness_passes,
        "improves_without_regression": witness_passes
        and set(alternative_errors) < set(original_errors),
    }
