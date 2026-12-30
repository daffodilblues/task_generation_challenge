"""Turn editor decisions into changes to the current suite.

accept_task -> keep the original and mark the issue complete
revise_task -> copy original -> apply changes -> validator -> RevisionChecks
                                      ^                              |
                                      +--- retry on failure ---------+
"""

from copy import deepcopy

from agents.editing.grader_checks import compare_body_rule
from agents.editing.regressions import RevisionChecks
from agents.editing.semantic_probes import CATEGORIES, evaluate_editor_probes
from agents.shared_tools import READ_WORKPLACE, Tools, tool
from agents.writing.task_suite import TaskSuite
from agents.writing.tools import WRITER_TOOLS
from graph.workplace_reader import WorkplaceReader

TEXT = {"type": "string"}
STEP = {"type": "integer", "minimum": 1}
DECISION = {"issue_key": TEXT, "reason": TEXT, "limitations": {"type": "array", "items": TEXT}}
FIELDS = {"title", "instruction", "grader", "witness"}
# Reuse the writer's task schema so both agents agree on the four editable fields.
SUBMIT_TASK = next(tool for tool in WRITER_TOOLS if tool["name"] == "submit_task")
CHANGES = {
    name: schema
    for name, schema in SUBMIT_TASK["parameters"]["properties"].items()
    if name in FIELDS
}
CHANGES["body_edits"] = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {"step": STEP, "body": TEXT},
        "required": ["step", "body"],
    },
}
# body_edits change the submitted task. Probes change only a temporary test answer.
PROBES = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "step": STEP,
            "category": {"type": "string", "enum": list(CATEGORIES)},
            "find": TEXT,
            "replace": TEXT,
            "should_pass": {"type": "boolean"},
        },
        "required": ["step", "find", "replace", "should_pass"],
    },
}
EDITOR_TOOLS = [
    READ_WORKPLACE,
    tool(
        "accept_task",
        "Keep the validated task and record any limitations.",
        {
            **DECISION,
            "probes": PROBES,
            "alternative_fragments": {
                "type": "array",
                "minItems": 1,
                "items": TEXT,
                "description": "Full replacement body fragments for the single step tested by the probes.",
            },
        },
        ["issue_key", "reason"],
    ),
    tool(
        "revise_task",
        "Apply and validate only the changed parts of this task.",
        {
            **DECISION,
            "changes": {"type": "object", "properties": CHANGES, "additionalProperties": False},
            "probes": PROBES,
            "corrections": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"step": STEP, "fact": TEXT, "source_quote": TEXT},
                    "required": ["step", "fact", "source_quote"],
                },
            },
        },
        ["issue_key", "reason", "changes"],
    ),
]


def apply_changes(original, changes):
    """Apply a partial edit to a copy. Every retry starts from the saved task.

    For example, {"body_edits": [{"step": 7, "body": "Owner: Sam Lee"}]} replaces
    the full text at step 7 and keeps its destination, other steps and grader intact.
    """
    if not isinstance(changes, dict) or not changes or changes.keys() - CHANGES.keys():
        raise ValueError("Provide only changed task fields or body_edits")
    if "witness" in changes and "body_edits" in changes:
        raise ValueError("Use either witness or body_edits")
    task = deepcopy(original)
    task.update({name: value for name, value in changes.items() if name in FIELDS})
    bodies = changes.get("body_edits", [])
    if not isinstance(bodies, list):
        raise TypeError("body_edits must be a list")
    seen = set()
    for edit in bodies:
        number = edit.get("step") if isinstance(edit, dict) else None
        if type(number) is not int or not 1 <= number <= len(task["witness"]) or number in seen:
            raise ValueError("Use unique 1-based witness step numbers")
        seen.add(number)
        args = task["witness"][number - 1]["arguments"]
        if "body" not in args or not isinstance(edit.get("body"), str):
            raise ValueError(f"Step {number} needs an existing body and replacement text")
        args["body"] = edit["body"]
    if task == original:
        raise ValueError("No change. Use accept_task to keep this version")
    return task


def _valid_probe(probe: dict) -> bool:
    """Check the tool arguments here. The grader check verifies the step and text later."""
    return (
        isinstance(probe, dict)
        and type(probe.get("step")) is int
        and probe.get("category", "other") in CATEGORIES
        and isinstance(probe.get("should_pass"), bool)
        and isinstance(probe.get("find"), str)
        and isinstance(probe.get("replace"), str)
    )


class EditorTools(Tools):
    """One editor owns a batch. Only a successful decision removes an issue from pending."""

    def __init__(
        self,
        workplace: WorkplaceReader,
        suite: TaskSuite,
        sources: dict[str, list[dict]],
        *,
        flagged: set[str] | None = None,
    ):
        super().__init__(workplace)
        self._suite = suite
        self._sources = sources
        self._pending = set(sources)
        self._flagged = set(flagged or ())
        self._tools.update(accept_task=self._accept, revise_task=self._revise)

    @property
    def pending(self) -> frozenset[str]:
        """Expose outstanding issues without letting the caller mark one complete."""
        return frozenset(self._pending)

    def _decision_error(self, request: dict) -> str | None:
        key = request.get("issue_key")
        if not isinstance(key, str) or key not in self._pending:
            return "Choose an assigned, pending issue"
        if not isinstance(request.get("reason"), str) or not request["reason"].strip():
            return "Explain your decision"
        limitations = request.get("limitations", [])
        if not isinstance(limitations, list) or not all(
            isinstance(item, str) and item.strip() for item in limitations
        ):
            return "Supply remaining limitations as a list of explanations"
        probes = request.get("probes", [])
        if not isinstance(probes, list) or not all(_valid_probe(probe) for probe in probes):
            return "Supply a valid category, step, find, replace and should_pass for each probe"
        return None

    def _accept(self, request: dict) -> dict:
        """The original already passed validation, so accepting it costs no extra call."""
        if "changes" in request:
            return {"ok": False, "error": "Use revise_task for changes"}
        error = self._decision_error(request)
        if error:
            return {"ok": False, "error": error}
        key = request["issue_key"]
        outcome = {"ok": True, "decision": "unchanged"}
        # Acceptance records known limitations. Only a proposed revision has to fix its probes.
        if request.get("probes"):
            outcome["probe_results"] = evaluate_editor_probes(
                self._suite.checkpoint[key], request["probes"]
            )
        if request.get("limitations") or any(
            p["result"] != "as expected" for p in outcome.get("probe_results", [])
        ):
            self._flagged.add(key)
        if key in self._flagged or "alternative_fragments" in request:
            try:
                comparison = compare_body_rule(
                    self._suite.checkpoint[key],
                    request.get("alternative_fragments"),
                    request.get("probes", []),
                )
            except ValueError as error:
                return {"ok": False, "error": str(error)}
            if not comparison["alternative_accepts_witness"]:
                return {"ok": False, "error": "Try a rule that still accepts the original body"}
            if comparison["improves_without_regression"]:
                return {
                    "ok": False,
                    "comparison": comparison,
                    "error": "This alternative improved the examples. Submit it via revise_task or show a counterexample.",
                }
            outcome["comparison"] = comparison
        self._pending.remove(key)
        return outcome

    def _revise(self, request: dict) -> dict:
        """Validate the proposal. Leave a rejected issue pending so the editor can retry."""
        error = self._decision_error(request)
        if error:
            return {"ok": False, "error": error}
        key = request["issue_key"]
        original = self._suite.checkpoint[key]
        try:
            revised = apply_changes(original, request.get("changes"))
        except (TypeError, ValueError) as error:
            return {"ok": False, "error": str(error)}

        checks = RevisionChecks(
            original=original,
            sources=self._sources[key],
            probes=request.get("probes", []),
            corrections=request.get("corrections"),
        )
        # TaskSuite calls checks.check after validation, before replacing the draft.
        problems = self._suite.add(key, revised, check_edit=checks.check)
        if problems:
            return {"ok": False, "problems": problems}
        self._pending.remove(key)
        return {"ok": True, "decision": "revised"}
