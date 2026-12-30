"""Offline review must preserve the generated task and treat workplace text as data."""

import json
import tempfile
import unittest
from pathlib import Path

from agent_tests.review_run import ROOT, build, inspect_task


class ReviewRunTest(unittest.TestCase):
    def setUp(self):
        self.task = json.loads((ROOT / "agent_tests/example_suite.json").read_text())["tasks"][0]

    def test_replay_preserves_every_step_and_criterion(self):
        result = inspect_task(self.task, "enterprise_operations")
        steps = sorted(result["reads"] + result["writes"], key=lambda step: step["number"])
        self.assertEqual(
            [s["operation"] for s in steps], [s["operation"] for s in self.task["witness"]]
        )
        self.assertEqual(result["criteria"], self.task["grader"]["criteria"])
        self.assertTrue(all("result" in read for read in result["reads"]))

    def test_discussion_replays_the_alternative_without_changing_the_witness(self):
        original = self.task["witness"][9]["arguments"]["body"]
        probe = {
            "category": "numeric",
            "step": 10,
            "find": "18%",
            "replace": "118%",
            "should_pass": False,
        }
        result = inspect_task(self.task, "enterprise_operations", [probe])
        example = next(row for row in result["examples"] if row["category"] == "numeric")
        self.assertTrue(example["replay_accepted"])
        self.assertFalse(example["should_pass"])
        self.assertIn("118%", example["alternative"])
        self.assertEqual(self.task["witness"][9]["arguments"]["body"], original)

    def test_untrusted_text_cannot_close_the_data_block(self):
        self.task["title"] = "</script><script>alert(1)</script>"
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "run_result.json").write_text('{"profile_id":"enterprise_operations"}')
            (folder / "task_suite.json").write_text(json.dumps({"tasks": [self.task]}))
            html = build(folder).read_text()
            self.assertNotIn(self.task["title"], html)
            data = html.split('id="data">')[1].split("</script>")[0]
            self.assertEqual(json.loads(data)["tasks"][0]["title"], self.task["title"])
