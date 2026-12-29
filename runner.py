#!/usr/bin/env python3
"""Runner around the supplied workplace and candidate-owned generator agent."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from taskgen.environment import EnvironmentError, load_profile
from taskgen.validation import SuiteValidator, TaskGenerationValidator
from taskgen.workspace import Workspace


ROOT = Path(__file__).resolve().parent


def write_json(path: Path, payload: Any) -> None:
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )


def list_profiles(profiles_dir: Path) -> list[str]:
    return sorted(path.stem for path in profiles_dir.glob("*.json"))


class ValidationAccess:
    def __init__(self, validator: TaskGenerationValidator, max_attempts: int = 30):
        self._validator = validator
        self._max_attempts = max_attempts
        self.attempts = 0

    def __call__(self, bundle: dict[str, Any]) -> dict[str, Any]:
        if self.attempts >= self._max_attempts:
            return {
                "valid": False,
                "error": f"validation budget of {self._max_attempts} attempts is exhausted",
            }
        self.attempts += 1
        return self._validator.validate(bundle)


def default_run_dir(profile_id: str) -> Path:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return ROOT / ".runs" / f"{timestamp}-{profile_id}-{uuid4().hex[:8]}"


def check_environment(profiles_dir: Path) -> int:
    checks = []
    for profile_id in list_profiles(profiles_dir):
        environment = load_profile(profile_id, profiles_dir)
        workspace = Workspace(environment)
        result = workspace.docs.list_spaces()
        checks.append({
            "profile_id": profile_id,
            "ok": result["count"] > 0,
            "applications": ["issues", "chat", "docs"],
        })
    ok = bool(checks) and all(row["ok"] for row in checks)
    print(json.dumps({"ok": ok, "python": sys.version.split()[0], "profiles": checks}, indent=2))
    return 0 if ok else 1


def run_profile(profile_id: str, profiles_dir: Path, output_dir: Path | None) -> int:
    from solution import generate_tasks

    environment = load_profile(profile_id, profiles_dir)
    workspace = Workspace(environment, max_calls=120)
    validator = TaskGenerationValidator(profile_id, profiles_dir)
    final_validator = SuiteValidator(profile_id, profiles_dir)
    validation_access = ValidationAccess(validator)
    run_dir = (output_dir or default_run_dir(profile_id)).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)

    bundle: Any = None
    error: dict[str, str] | None = None
    try:
        bundle = generate_tasks(
            profile_id=profile_id,
            workspace=workspace,
            validate=validation_access,
            run_dir=run_dir,
        )
    except Exception as exc:
        error = {"type": type(exc).__name__, "message": str(exc)}

    final_validation = final_validator.validate(bundle) if error is None else None
    if bundle is not None:
        write_json(run_dir / "task_suite.json", bundle)
    if final_validation is not None:
        write_json(run_dir / "validation.json", final_validation)
    summary = {
        "ok": error is None,
        "valid": bool(final_validation and final_validation.get("valid")),
        "profile_id": profile_id,
        "workspace_api_calls": workspace.calls_made,
        "validation_attempts": validation_access.attempts,
        "error": error,
        "run_dir": str(run_dir),
    }
    write_json(run_dir / "run_result.json", summary)
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if summary["ok"] and summary["valid"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run the Evaratus task-generation challenge")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--list-profiles", action="store_true")
    action.add_argument("--profile")
    parser.add_argument("--profiles-dir", type=Path, default=ROOT / "profiles", help=argparse.SUPPRESS)
    parser.add_argument("--output-dir", type=Path, help=argparse.SUPPRESS)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    profiles_dir = args.profiles_dir.resolve()
    try:
        if args.check:
            return check_environment(profiles_dir)
        if args.list_profiles:
            print(json.dumps({"profiles": list_profiles(profiles_dir)}, indent=2))
            return 0
        return run_profile(args.profile, profiles_dir, args.output_dir)
    except EnvironmentError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, indent=2), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
