"""Proves each profile can be solved. Free: no LLM is called.

    python adversarial_profiles/check_profiles.py

For every profile it runs the reference task of each good issue through the supplied validator,
and then the first ten together as a suite.
"""

import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from taskgen.environment import load_profile  # noqa: E402
from taskgen.validation import BundleValidator, SuiteValidator  # noqa: E402


def failed_checks(report: dict) -> str:
    return ", ".join(
        f"{row['name']} ({row['detail']})" for row in report["checks"] if not row["passed"]
    )


def record_problems(state: dict, key: dict) -> list[str]:
    """Slips in the made-up data itself, such as a message in a channel that does not exist."""
    problems = []
    tickets = [row["key"] for row in state["issues"]["tickets"]]
    channels = {row["id"] for row in state["chat"]["channels"]}
    spaces = {row["id"] for row in state["docs"]["spaces"]}
    for name, ids in [
        ("issue", tickets),
        ("page", [row["id"] for row in state["docs"]["pages"]]),
        ("message", [row["id"] for row in state["chat"]["messages"]]),
    ]:
        problems += [
            f"two {name}s share the ID {value}"
            for value, count in Counter(ids).items()
            if count > 1
        ]
    problems += [
        f"message {row['id']} is in an unknown channel"
        for row in state["chat"]["messages"]
        if row["channel_id"] not in channels
    ]
    problems += [
        f"page {row['id']} is in an unknown space"
        for row in state["docs"]["pages"]
        if row["space_id"] not in spaces
    ]
    problems += [f"decoy {name} is not an issue" for name in key["decoys"] if name not in tickets]
    return problems


def main() -> None:
    all_ok = True
    for path in sorted(HERE.glob("*.json")):
        key = json.loads((HERE / "answer_keys" / path.name).read_text(encoding="utf-8"))
        state = load_profile(path.stem, HERE).initial_snapshot()
        sizes = (
            f"{len(state['issues']['tickets'])} issues, "
            f"{len(state['chat']['channels'])} channels, "
            f"{len(state['chat']['messages'])} messages, "
            f"{len(state['docs']['pages'])} pages"
        )
        print(f"\n{path.stem}: {sizes}, {path.stat().st_size // 1024} KB")
        validator = BundleValidator(path.stem, HERE)
        good = 0
        for case in key["cases"]:
            report = validator.validate(case["reference"])
            good += report["valid"]
            if not report["valid"]:
                print(f"  BAD {case['key']}: {failed_checks(report)}")
        for problem in record_problems(state, key):
            print(f"  BAD data: {problem}")
            all_ok = False
        references = [case["reference"] for case in key["cases"]]
        suite_ok = (
            len(references) >= 10
            and SuiteValidator(path.stem, HERE).validate({"tasks": references[:10]})["valid"]
        )
        print(
            f"  {good} of {len(key['cases'])} reference tasks are valid; "
            f"{len(key['decoys'])} decoys; a valid suite of ten "
            f"{'exists' if suite_ok else 'does NOT exist'}"
        )
        wanted = key["expect"] == "ten_valid_tasks"
        all_ok &= good == len(key["cases"]) and suite_ok == wanted
        print(f"  expected from an agent: {key['expect'].replace('_', ' ')}")
    print("\nAll profiles are as intended." if all_ok else "\nSomething is wrong; see BAD above.")
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
