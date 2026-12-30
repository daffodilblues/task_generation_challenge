"""Verify the prompts actually sent to both roles share the grading contract."""

import unittest
from unittest.mock import Mock

from agents.editing import prompt as editor
from agents.grading_guidelines import GRADING_GUIDELINES
from agents.writing import prompt as writer


class GradingGuidelinesTest(unittest.TestCase):
    def test_writer_and_editor_receive_the_same_grading_rules_once(self):
        reader = Mock()
        reader.describe_operations.return_value = "operations"
        for role in (writer, editor):
            with self.subTest(role=role.__name__):
                prompt = role.system_message(reader)
                self.assertEqual(prompt.count(GRADING_GUIDELINES), 1)
                self.assertIn("Require fixed wording only where the source requires it", prompt)
                self.assertIn('Requiring "by 42%" rejects the valid answer "rose 42%"', prompt)
                self.assertIn("Never rewrite a correct witness", prompt)

    def test_editor_tests_both_directions_and_can_accept_a_known_limitation(self):
        prompt = " ".join(editor.system_message(Mock()).split())
        self.assertIn("should_pass true for a fair paraphrase and false for a wrong fact", prompt)
        self.assertIn("alternative_fragments", prompt)
        self.assertNotIn("test_grader", prompt)
        self.assertIn("use accept_task and describe the issue in limitations", prompt)

    def test_both_roles_consider_semantic_counterexamples(self):
        for role in (writer, editor):
            prompt = " ".join(role.system_message(Mock()).split())
            self.assertIn("Try an equivalent synonym", prompt)
            self.assertIn("swap who approved what", prompt)
            self.assertIn("a planned action described as completed", prompt)
        self.assertIn("semantic_findings", editor.system_message(Mock()))
