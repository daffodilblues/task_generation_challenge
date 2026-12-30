"""Decide whether an individually validated revision can replace its original task.

Original vs revised -> did a previously working numeric check break?
Editor probes       -> do the proposed examples behave as expected?
Old witness fails   -> can the supplied sources explain every newly required fact?
"""

import json
from dataclasses import dataclass

from agents.editing.grader_checks import (
    BODY_TABLES,
    has_single_write,
    normalize_text,
    try_replacement,
)
from agents.editing.numeric_edits import edits as numeric_edits
from agents.editing.semantic_probes import evaluate_editor_probes
from agents.types import Task


@dataclass(frozen=True)
class RevisionChecks:
    """Keep the baseline, evidence and test cases for one proposed revision together.

    TaskSuite calls check() after validation. A list of problems goes back to the
    editor for another attempt. An empty list lets the suite keep the revision.
    """

    original: Task
    sources: list[dict]
    probes: list[dict]
    corrections: list[dict] | None

    def check(self, revised: Task, rejected_original: bool) -> list[str]:
        """A failed replay needs extra evidence even if every local probe passed."""
        problems = self._numeric_regressions(revised)
        problems.extend(self._failed_editor_probes(revised))
        if rejected_original and not self._corrections_explain_rejection(revised):
            problems.append(
                "Revised grader rejects the original witness. Compare it with the "
                "evidence. Preserve equivalent wording or justify each factual "
                "correction with a source quote. If uncertain, accept_task."
            )
        return problems

    def _numeric_regressions(self, revised: Task) -> list[str]:
        """Report new failures only. An existing limitation is already in numeric_findings."""
        problems = []
        for step, action in enumerate(self.original["witness"], 1):
            operation = action["operation"]
            if operation not in BODY_TABLES:
                continue

            # Adding a read can move a comment from step 7 to 8. Match by operation.
            matches = [
                number
                for number, write in enumerate(revised["witness"], 1)
                if write["operation"] == operation
            ]
            if not matches:
                problems.append(f"Missing original destination: {operation}")
                continue
            if len(matches) > 1:
                continue  # Only a full replay can tell which row was changed.

            for edit in numeric_edits(action["arguments"]["body"]):
                # Example: the old grader rejected 16:00 for 15:00. Does the new one?
                before = try_replacement(
                    self.original, step, edit.before, edit.after, edit.should_pass
                )
                if before != "as expected":
                    continue
                after = try_replacement(
                    revised, matches[0], edit.before, edit.after, edit.should_pass
                )
                if after.startswith("too "):
                    problems.append(f"{edit.kind}: {after}")
        return problems

    def _failed_editor_probes(self, revised: Task) -> list[str]:
        """The editor chose these examples explicitly, so even an unusable probe needs feedback."""
        problems = []
        for test in evaluate_editor_probes(revised, self.probes):
            if test["result"] != "as expected":
                problems.append(f"{test['category']} at step {test['step']}: {test['result']}")
        return problems

    def _corrections_explain_rejection(self, revised: Task) -> bool:
        """Allow a sourced correction, such as replacing the wrong owner with Sam Lee.

        The editor judges whether the owner matters. We verify that the source says
        'Sam Lee' and the new check requires that fact at the cited step. A quote for
        a comment cannot justify an additional wording change on a page.
        """
        cited = self._verified_facts()
        if not cited:
            return False
        changed = self._original_bodies_by_table(revised)
        if not changed:
            return False
        missing = self._new_requirements_missing_from_original(revised, changed)
        changed_steps = {step for step, _ in changed.values()}
        cited_steps = {step for step, _ in cited}
        return missing == cited and changed_steps == cited_steps

    def _verified_facts(self) -> set[tuple[int, str]]:
        """Verify each fact appears in its quote and each quote appears in a supplied record."""
        if not isinstance(self.corrections, list) or not self.corrections:
            return set()
        records = [
            normalize_text(json.dumps(record, ensure_ascii=False)) for record in self.sources
        ]
        facts = set()
        for citation in self.corrections:
            if not isinstance(citation, dict) or type(citation.get("step")) is not int:
                return set()
            fact = normalize_text(citation.get("fact"))
            quote = normalize_text(citation.get("source_quote"))
            if not fact or fact not in quote or not any(quote in record for record in records):
                return set()
            facts.add((citation["step"], fact))
        return facts

    def _original_bodies_by_table(self, revised: Task) -> dict[str, tuple[int, str]]:
        """Only body replacements qualify. A moved step or a different channel disqualifies the edit."""
        original_steps = self.original["witness"]
        revised_steps = revised["witness"]
        if len(original_steps) != len(revised_steps):
            return {}

        changed = {}
        for step, (old, new) in enumerate(zip(original_steps, revised_steps), 1):
            if old == new:
                continue
            table = BODY_TABLES.get(old["operation"])
            if not table or not has_single_write(self.original, table):
                return {}
            # Reconstruct the one allowed change and compare the entire operation.
            arguments = {**old["arguments"], "body": new["arguments"].get("body")}
            if new != {**old, "arguments": arguments}:
                return {}
            changed[table] = (step, normalize_text(old["arguments"]["body"]))
        return changed

    def _new_requirements_missing_from_original(
        self, revised: Task, changed: dict[str, tuple[int, str]]
    ) -> set[tuple[int, str]]:
        """Find exactly what the revised grader now requires, e.g. {(7, "sam lee")}.

        Return an empty set if the editor also changed the row selector, a structured
        field or the number of criteria. A body quote cannot explain those changes.
        """
        original_checks = self.original["grader"]["criteria"]
        revised_checks = revised["grader"]["criteria"]
        if len(original_checks) != len(revised_checks):
            return set()

        missing = set()
        for old, new in zip(original_checks, revised_checks):
            if old == new:
                continue
            table = new["table"]
            if table not in changed or old["table"] != table or old["where"] != new["where"]:
                return set()
            rule = new["expect"].get("body")
            if not rule or new["expect"] != {**old["expect"], "body": rule}:
                return set()

            step, old_body = changed[table]
            fragments = [rule["contains"]] if "contains" in rule else rule.get("contains_all", [])
            for fragment in fragments:
                fact = normalize_text(fragment)
                if fact not in old_body:
                    missing.add((step, fact))
        return missing
