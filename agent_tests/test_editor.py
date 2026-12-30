"""Check patch isolation and rejection before a revision can replace the validated draft."""

import unittest
from copy import deepcopy
from unittest.mock import Mock, patch

from agent_tests.test_agent import KEYS, PROFILE, ROOT, TASKS
from agents.editing.editor import _assign_tasks
from agents.editing.tools import EditorTools, apply_changes
from agents.writing.task_suite import TaskSuite
from taskgen.validation import BundleValidator


class EditorAssignmentTest(unittest.TestCase):
    @patch("agents.editing.editor.JOBS_AT_THE_SAME_TIME", 5)
    def test_seven_calls_cover_ten_tasks_with_two_retries(self):
        assignments = _assign_tasks(KEYS, 7)
        self.assertEqual([turns for _, turns in assignments], [2, 2, 1, 1, 1])
        self.assertEqual([key for batch, _ in assignments for key in batch], KEYS)

    def test_one_remaining_call_gives_one_editor_the_entire_suite(self):
        self.assertEqual(_assign_tasks(KEYS, 1), [(KEYS, 1)])


class EditorTest(unittest.TestCase):
    def setUp(self):
        self.task = deepcopy(TASKS[0])
        self.suite = TaskSuite(BundleValidator(PROFILE, ROOT / "profiles").validate, Mock())
        self.suite.tasks[KEYS[0]] = self.task
        self.suite.checkpoint = self.suite.tasks.copy()
        self.sources = {KEYS[0]: [{"body": "Owner: Joel Dsouza"}]}
        self.tools = EditorTools(Mock(), self.suite, self.sources)

    def revise(self, **changes):
        return self.tools.run(
            "revise_task", {"issue_key": KEYS[0], "reason": "test", "changes": changes}
        )

    def test_only_a_successful_decision_changes_pending_issues(self):
        before = self.tools.pending
        self.assertIsInstance(before, frozenset)
        self.assertFalse(self.tools.run("accept_task", {"issue_key": KEYS[0]})["ok"])
        self.assertEqual(self.tools.pending, before)
        result = self.tools.run("accept_task", {"issue_key": KEYS[0], "reason": "Supported"})
        self.assertTrue(result["ok"])
        self.assertEqual(before, {KEYS[0]})
        self.assertFalse(self.tools.pending)
        self.assertEqual(self.suite.validation_attempts, 0)

    def test_one_body_patch_leaves_checkpoint_untouched(self):
        body = self.task["witness"][9]["arguments"]["body"]
        self.assertTrue(self.revise(body_edits=[{"step": 10, "body": body + " Verified."}])["ok"])
        self.assertEqual(self.suite.checkpoint[KEYS[0]], TASKS[0])
        self.assertNotEqual(self.suite.tasks[KEYS[0]], TASKS[0])
        self.assertFalse(self.revise(title="Another revision")["ok"])

    def test_cannot_change_other_tasks_or_read_steps(self):
        self.assertFalse(
            self.tools.run("accept_task", {"issue_key": KEYS[1], "reason": "test"})["ok"]
        )
        with self.assertRaises(ValueError):
            apply_changes(self.task, {"body_edits": [{"step": 1, "body": "changed"}]})

    def test_rejects_new_wrong_percentage_even_when_validator_passes(self):
        grader = deepcopy(self.task["grader"])
        check = next(c for c in grader["criteria"] if c["table"] == "issues.comments")
        check["expect"]["body"]["contains_all"].remove("18%")
        result = self.revise(grader=grader)
        self.assertIn("wrong percentage", str(result["problems"]))
        self.assertEqual(self.suite.tasks, self.suite.checkpoint)
        self.assertIn(KEYS[0], self.tools.pending)

    def test_editor_counterexample_must_pass(self):
        result = self.tools.run(
            "revise_task",
            {
                "issue_key": KEYS[0],
                "reason": "test",
                "changes": {"title": "New task title"},
                "probes": [{"step": 10, "find": "18%", "replace": "118%", "should_pass": False}],
            },
        )
        self.assertIn("too loose", str(result))
        self.assertEqual(self.suite.tasks, self.suite.checkpoint)

    def test_reserves_last_validation_for_the_suite(self):
        self.suite.validation_attempts = 29
        self.assertFalse(self.revise(title="Revised title")["ok"])
        self.assertEqual(self.suite.validation_attempts, 29)

    def change_comment(self, old, new, fact, **extra):
        grader = deepcopy(self.task["grader"])
        check = next(c for c in grader["criteria"] if c["table"] == "issues.comments")
        check["expect"]["body"]["contains_all"].append(fact)
        body = self.task["witness"][9]["arguments"]["body"]
        changes = {"grader": grader, "body_edits": [{"step": 10, "body": body.replace(old, new)}]}
        return self.tools.run(
            "revise_task",
            {"issue_key": KEYS[0], "reason": "Check owner", "changes": changes, **extra},
        )

    def test_rejects_grader_tied_to_rewritten_witness(self):
        result = self.change_comment("migration at 18%", "migration: 18%", "migration: 18%")
        self.assertIn("rejects the original witness", str(result))
        self.assertEqual(self.suite.validation_attempts, 2)
        self.assertEqual(self.suite.tasks, self.suite.checkpoint)
        self.assertIn(KEYS[0], self.tools.pending)

    def test_original_still_passes(self):
        result = self.change_comment("Owner:", "Lead:", "AtlasPay")
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.suite.validation_attempts, 2)

    def test_correction_must_be_sourced(self):
        # The first grader accepts a surname alone, but the original names the wrong owner.
        self.task["witness"][9]["arguments"]["body"] = self.task["witness"][9]["arguments"][
            "body"
        ].replace("Joel", "Jane")
        check = next(c for c in self.task["grader"]["criteria"] if c["table"] == "issues.comments")
        check["expect"]["body"]["contains_all"][3] = "Dsouza"
        citation = {"step": 10, "fact": "Joel Dsouza", "source_quote": "Manager: Joel Dsouza"}
        self.assertFalse(
            self.change_comment("Jane", "Joel", "Joel Dsouza", corrections=[citation])["ok"]
        )
        citation["source_quote"] = "Owner: Joel Dsouza"
        result = self.change_comment("Jane", "Joel", "Joel Dsouza", corrections=[citation])
        self.assertTrue(result["ok"], result)

    def test_two_checks_and_final_suite_must_fit(self):
        self.suite.validation_attempts = 28
        self.assertFalse(self.change_comment("Owner:", "Lead:", "AtlasPay")["ok"])
        self.assertEqual(self.suite.validation_attempts, 28)

    def test_failed_probe_requires_a_real_alternative_and_fair_control(self):
        negative = {"step": 10, "find": "18%", "replace": "118%", "should_pass": False}
        fair = {"step": 10, "find": "at 18%", "replace": "has reached 18%", "should_pass": True}
        request = {
            "issue_key": KEYS[0],
            "reason": "Adding at would force wording",
            "probes": [negative],
            "limitations": ["A substring can match a larger number"],
        }
        self.assertFalse(self.tools.run("accept_task", request)["ok"])
        self.assertFalse(
            self.tools.run("accept_task", {"issue_key": KEYS[0], "reason": "Skip"})["ok"]
        )
        original = next(
            c["expect"]["body"]["contains_all"]
            for c in self.task["grader"]["criteria"]
            if c["table"] == "issues.comments"
        )
        request["alternative_fragments"] = ["at 18%" if f == "18%" else f for f in original]
        self.assertFalse(self.tools.run("accept_task", request)["ok"])
        request["probes"].append(fair)
        result = self.tools.run("accept_task", request)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["comparison"]["original_failed_probes"], [1])
        self.assertEqual(result["comparison"]["alternative_failed_probes"], [2])
        self.assertEqual(self.suite.validation_attempts, 0)
        self.assertEqual(self.suite.tasks, self.suite.checkpoint)

    def test_alternative_that_improves_both_answers_goes_to_revision(self):
        original = next(
            c["expect"]["body"]["contains_all"]
            for c in self.task["grader"]["criteria"]
            if c["table"] == "issues.comments"
        )
        old = "2026-09-19 15:00"
        probes = [
            {"step": 10, "find": old, "replace": "15:00 on 2026-09-19", "should_pass": True},
            {"step": 10, "find": old, "replace": "16:00 on 2026-09-19", "should_pass": False},
        ]
        request = {
            "issue_key": KEYS[0],
            "reason": "Time order",
            "probes": probes,
            "alternative_fragments": original,
        }
        self.assertFalse(self.tools.run("accept_task", request)["ok"])
        request["alternative_fragments"] = ["invented phrase"]
        self.assertFalse(self.tools.run("accept_task", request)["ok"])
        request["alternative_fragments"] = [f for f in original if f != old] + old.split()
        result = self.tools.run("accept_task", request)
        self.assertFalse(result["ok"])
        self.assertIn("revise_task", result["error"])
        self.assertIn(KEYS[0], self.tools.pending)
        self.assertEqual(self.suite.validation_attempts, 0)

    def test_contextual_probe_failure_explains_category_and_keeps_issue_pending(self):
        probe = {
            "step": 10,
            "category": "execution",
            "find": "Blocker:",
            "replace": "Already resolved:",
            "should_pass": False,
        }
        result = self.tools.run(
            "revise_task",
            {
                "issue_key": KEYS[0],
                "reason": "Check status",
                "changes": {"title": "Check migration status"},
                "probes": [probe],
            },
        )
        self.assertIn("execution at step 10: too loose", result["problems"][0])
        self.assertIn(KEYS[0], self.tools.pending)

    def test_unknown_category_is_rejected_before_validation(self):
        result = self.tools.run(
            "accept_task",
            {
                "issue_key": KEYS[0],
                "reason": "test",
                "probes": [
                    {
                        "category": "made up",
                        "step": 10,
                        "find": "x",
                        "replace": "y",
                        "should_pass": False,
                    }
                ],
            },
        )
        self.assertFalse(result["ok"])
        self.assertIn(KEYS[0], self.tools.pending)
