"""Checks the witnesses of a finished run. Run it yourself; it is not part of the agent.

    python agent_tests/check_witnesses.py .runs/<folder>

The supplied validator checks that a witness replays and satisfies the grader. This adds one
question: was every ID found by an earlier read, the way an agent would have to find it?
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from taskgen.environment import load_profile  # noqa: E402
from taskgen.workspace import READ_OPERATIONS, Workspace, execute_operation  # noqa: E402

ID_ARGUMENTS = ("key", "page_id", "channel_id", "space_id")


def problems_in(task: dict, profile_id: str) -> list[str]:
    workspace = Workspace(load_profile(profile_id, ROOT / "profiles"), max_calls=200)
    seen, problems = "", []
    for number, step in enumerate(task["witness"], start=1):
        for name in ID_ARGUMENTS:
            value = step["arguments"].get(name)
            if isinstance(value, str) and json.dumps(value) not in seen:
                problems.append(f"step {number} uses {value} before any read returned it")
        outcome = execute_operation(workspace, step["operation"], step["arguments"])
        if step["operation"] in READ_OPERATIONS:
            seen += json.dumps(outcome.get("result", ""))
    return problems


def main() -> None:
    run_dir = Path(sys.argv[1])
    profile_id = json.loads((run_dir / "trace.jsonl").read_text().splitlines()[0])["profile_id"]
    tasks = json.loads((run_dir / "task_suite.json").read_text())["tasks"]
    for task in tasks:
        problems = problems_in(task, profile_id)
        print(f"{'ok ' if not problems else 'BAD'} {len(task['witness']):2} steps  {task['title']}")
        for problem in problems:
            print(f"      {problem}")


if __name__ == "__main__":
    main()
