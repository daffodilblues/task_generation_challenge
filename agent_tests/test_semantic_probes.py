"""Exercise automatic language probes on small, profile-independent witness examples."""

import unittest
from copy import deepcopy

from agents.editing.semantic_probes import probes_for_body, semantic_findings


def comment_task(body, fragments):
    return {
        "instruction": "Record the decision.",
        "witness": [{"operation": "issues.add_comment", "arguments": {"body": body}}],
        "grader": {
            "criteria": [
                {
                    "table": "issues.comments",
                    "name": "Decision",
                    "expect": {"body": {"contains_all": fragments}},
                }
            ]
        },
    }


class SemanticProbeTest(unittest.TestCase):
    def test_opposite_roles_and_fair_synonym_expose_different_failures(self):
        task = comment_task("Approved A, denied B.", ["approved", "denied", "A", "B"])
        snapshot = deepcopy(task)
        findings = {row["category"]: row for row in semantic_findings(task)}
        self.assertFalse(findings["synonym"]["accepted"])
        self.assertTrue(findings["relationship"]["accepted"])
        self.assertEqual(
            findings["relationship"]["replacements"], {"Approved": "denied", "denied": "Approved"}
        )
        self.assertEqual(task, snapshot)

    def test_ambiguous_repeated_decision_or_identifier_is_skipped(self):
        for body in ("approved and approved", "disapproved", "case-approved-8"):
            self.assertEqual(list(probes_for_body(body)), [])

    def test_negation_can_be_inserted_or_removed(self):
        for before, after in [
            ("is excluded", "is not excluded"),
            ("is not excluded", "is excluded"),
        ]:
            findings = semantic_findings(comment_task("Archive " + before, ["excluded"]))
            test = next(row for row in findings if row["category"] == "negation")
            self.assertEqual(test["replacements"], {before: after})
            self.assertTrue(test["accepted"])

    def test_common_stem_accepts_an_opposite_outcome(self):
        findings = semantic_findings(comment_task("Restore succeeded.", ["succe"]))
        self.assertIn({"succeeded": "was unsuccessful"}, [row["replacements"] for row in findings])

    def test_units_are_checked_independently_of_the_number(self):
        self.assertEqual(semantic_findings(comment_task("Wait 23 minutes", ["23 minutes"])), [])
        findings = semantic_findings(comment_task("Wait 23 minutes", ["23"]))
        self.assertEqual(findings[0]["replacements"], {"23 minutes": "23 seconds"})

    def test_marker_position_is_conditional_on_instruction_and_destination(self):
        task = comment_task("[WARN] Delayed", ["[WARN]"])
        task["witness"][0]["operation"] = "chat.post_message"
        task["grader"]["criteria"][0]["table"] = "chat.messages"
        self.assertEqual(semantic_findings(task), [])
        task["instruction"] = "Use the required prefix."
        findings = semantic_findings(task)
        self.assertEqual(findings[0]["replacements"], {"[WARN] Delayed": "Delayed [WARN]"})

    def test_local_check_skips_multiple_writes_to_the_same_table(self):
        task = comment_task("Access is approved", ["approved"])
        task["witness"] *= 2
        self.assertEqual(semantic_findings(task), [])
