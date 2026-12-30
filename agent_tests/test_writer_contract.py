"""Compare the writer's rendered instructions and tool limits with the supplied validator."""

import json
import unittest
from pathlib import Path

from agents.writing.prompt import system_message
from agents.writing.tools import WRITER_TOOLS
from graph.workplace_reader import WorkplaceReader
from taskgen.validation import ALLOWED_OPERATORS, ALLOWED_TABLES, BundleValidator
from taskgen.workspace import ALL_OPERATIONS

ROOT = Path(__file__).resolve().parents[1]
TASK = json.loads((ROOT / "agent_tests/example_suite.json").read_text())["tasks"][0]
SUBMIT = next(tool for tool in WRITER_TOOLS if tool["name"] == "submit_task")
FIELDS = SUBMIT["parameters"]["properties"]
CRITERIA = FIELDS["grader"]["properties"]["criteria"]


class WriterContractTest(unittest.TestCase):
    def setUp(self):
        self.validator = BundleValidator("enterprise_operations", ROOT / "profiles")

    def check_passed(self, task, check):
        report = self.validator.validate(task)
        return next(c["passed"] for c in report["checks"] if c["name"] == check)

    def test_text_limits_match_validator_after_trimming(self):
        for field in ("title", "instruction"):
            low, high = FIELDS[field]["minLength"], FIELDS[field]["maxLength"]
            for length in (low - 1, low, high, high + 1):
                with self.subTest(field=field, length=length):
                    task = {**TASK, field: "  " + "x" * length + "  "}
                    self.assertEqual(self.check_passed(task, field), low <= length <= high)

    def test_array_limits_match_validator_shape_checks(self):
        # Only the shape check matters here. These synthetic actions need not solve the task.
        for schema, check in [(CRITERIA, "criteria_shape"), (FIELDS["witness"], "witness_shape")]:
            low, high = schema["minItems"], schema["maxItems"]
            for size in (low - 1, low, high, high + 1):
                with self.subTest(check=check, size=size):
                    task = TASK.copy()
                    if check == "criteria_shape":
                        first = TASK["grader"]["criteria"][0]
                        task["grader"] = {
                            "criteria": [dict(first, name=str(i)) for i in range(size)]
                        }
                    else:
                        task["witness"] = [TASK["witness"][0]] * size
                    self.assertEqual(self.check_passed(task, check), low <= size <= high)

    def test_criterion_and_operation_vocabulary(self):
        criterion = CRITERIA["items"]
        fields = criterion["properties"]
        self.assertEqual(set(criterion["required"]), {"name", "table", "where", "expect"})
        self.assertEqual(set(fields["table"]["enum"]), ALLOWED_TABLES)
        self.assertEqual(fields["where"]["minProperties"], 1)
        self.assertEqual(fields["expect"]["minProperties"], 1)
        rule = fields["expect"]["additionalProperties"]
        self.assertEqual((rule["minProperties"], rule["maxProperties"]), (1, 1))
        self.assertEqual(set(rule["propertyNames"]["enum"]), ALLOWED_OPERATORS)
        for op in ALLOWED_OPERATORS:
            if op.endswith("_all"):
                self.assertEqual(rule["properties"][op]["type"], "array")
        operations = FIELDS["witness"]["items"]["properties"]["operation"]["enum"]
        self.assertEqual(set(operations), ALL_OPERATIONS)

    def test_rendered_prompt_includes_limits_and_replay_rules(self):
        from graph.workplace_graph import WorkplaceGraph
        from taskgen.environment import load_profile
        from taskgen.workspace import Workspace

        profile = load_profile("enterprise_operations", ROOT / "profiles")
        reader = WorkplaceReader(Workspace(profile), WorkplaceGraph(Path(":memory:")), 120)
        prompt = " ".join(system_message(reader).split())
        example, _ = json.JSONDecoder().raw_decode(prompt.split("Example criterion: ")[1])
        self.assertEqual(example["table"], "issues.tickets")
        self.assertEqual(set(example["expect"]["labels"]), {"list_contains"})
        self.assertEqual(set(example["expect"]["status"]), {"eq"})
        for text in (
            "The validator will execute them from a clean seed",
            "Do not reopen supplied issues or pages",
            "Batch independent lookups",
            "identify the required facts for each destination",
            "If both destinations require the same facts, grade them in both",
            "list_contains_all for multiple required labels",
            "contains for one required text fragment",
            "contains_all for several facts in the same record",
            "Preserve complete values, units and decisions",
            "two correct answers in different words",
            "a single required fact changed",
            "Apply your actual operators to all three",
            "Retest both the old and new wording",
            "Title: 5 to 120 characters",
            "Instruction: 80 to 1200 characters",
            "3 to 6 entries",
            "6 to 20 operations",
            "at least 3 reads",
            "3 to 6 necessary changes",
            "Every criterion must fail on the untouched seed",
            "every criterion must pass afterward",
            "Remove each write in turn",
            *ALLOWED_TABLES,
            *ALLOWED_OPERATORS,
            *ALL_OPERATIONS,
        ):
            with self.subTest(text=text):
                self.assertIn(text, prompt)
