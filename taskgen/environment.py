"""Deterministic state container for the supplied workplace."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any


class EnvironmentError(RuntimeError):
    pass


class Environment:
    def __init__(self, profile: dict[str, Any]):
        self.profile_id = str(profile.get("profile_id") or profile.get("world_id") or "")
        self.clock = str(profile.get("clock") or "")
        self.current_user = copy.deepcopy(profile.get("current_user") or {})
        self._initial = copy.deepcopy(profile.get("state") or {})
        self.state = copy.deepcopy(self._initial)
        self._counters: dict[str, int] = {}
        self._validate()

    def _validate(self) -> None:
        if not self.profile_id or not self.current_user.get("id"):
            raise EnvironmentError("profile metadata is incomplete")
        required = {
            "issues": ("tickets", "comments"),
            "chat": ("channels", "messages"),
            "docs": ("spaces", "pages"),
        }
        for app, tables in required.items():
            if not isinstance(self.state.get(app), dict):
                raise EnvironmentError(f"profile is missing app {app!r}")
            for table in tables:
                if not isinstance(self.state[app].get(table), list):
                    raise EnvironmentError(f"profile is missing table {app}.{table}")

    def table(self, dotted_name: str) -> list[dict[str, Any]]:
        try:
            app, table = dotted_name.split(".", 1)
            rows = self.state[app][table]
        except (ValueError, KeyError, TypeError) as exc:
            raise EnvironmentError(f"unknown table {dotted_name!r}") from exc
        return rows

    def snapshot(self) -> dict[str, Any]:
        return copy.deepcopy(self.state)

    def initial_snapshot(self) -> dict[str, Any]:
        return copy.deepcopy(self._initial)

    def new_id(self, prefix: str) -> str:
        value = self._counters.get(prefix, 0) + 1
        self._counters[prefix] = value
        return f"{prefix}-generated-{value}"


def load_profile(profile_id: str, profiles_dir: Path) -> Environment:
    path = profiles_dir / f"{profile_id}.json"
    if not path.is_file():
        raise EnvironmentError(f"profile {profile_id!r} was not found")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise EnvironmentError(f"failed to load profile {profile_id!r}: {exc}") from exc
    if not isinstance(data, dict):
        raise EnvironmentError("profile must contain a JSON object")
    environment = Environment(data)
    if environment.profile_id != profile_id:
        raise EnvironmentError("profile filename and profile_id disagree")
    return environment
