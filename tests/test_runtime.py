import unittest
from pathlib import Path

from taskgen.environment import load_profile
from taskgen.validation import BundleValidator
from taskgen.workspace import Workspace


ROOT = Path(__file__).resolve().parents[1]


class RuntimeTests(unittest.TestCase):
    def test_workspace_apis_load(self):
        workspace = Workspace(load_profile("enterprise_operations", ROOT / "profiles"))
        issues = workspace.issues.search("checkout retries")
        channels = workspace.chat.get_channel("payments-oncall")
        pages = workspace.docs.search("Payment Incident Handoff Policy")
        self.assertGreaterEqual(issues["count"], 1)
        self.assertEqual(channels["channel"]["name"], "payments-oncall")
        self.assertGreaterEqual(pages["count"], 1)

    def test_validator_rejects_incomplete_bundle(self):
        validator = BundleValidator("enterprise_operations", ROOT / "profiles")
        report = validator.validate({"title": "Incomplete"})
        self.assertFalse(report["valid"])


if __name__ == "__main__":
    unittest.main()
