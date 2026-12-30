"""Records what happened: trace.jsonl for programs, trace.md for people."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class Trace:
    def __init__(self, run_dir: Path, listener: Callable[[dict], None] | None = None):
        self._listener = listener
        self._run_dir = run_dir
        self._count = 0
        self._lock = threading.Lock()

    def record(self, event: str, **details: Any) -> None:
        """Write each event at once, so the trace survives a crash."""
        with self._lock:  # Agents that work at the same time must not mix their lines.
            self._count += 1
            time = datetime.now(timezone.utc).isoformat(timespec="seconds")
            entry = {"number": self._count, "time": time, "event": event, **details}
            self._append("trace.jsonl", json.dumps(entry, ensure_ascii=False, default=str))

            # Four backticks, so that three of them inside a record cannot end the block.
            pretty = json.dumps(details, ensure_ascii=False, indent=2, default=str)
            self._append(
                "trace.md", f"## {self._count}. {event} ({time})\n````json\n{pretty}\n````\n"
            )

        # The viewer joins explorer events with their already-written trace entries.
        if event in {
            "run_started",
            "run_finished",
            "run_failed",
            "model_request",
            "model_reply",
            "tool_call",
            "progress",
            "branch",
            "workspace_read",
        }:
            # Keep large prompts, task bundles and replies out of the viewer.
            fields = {
                k: v
                for k, v in details.items()
                if k not in {"suite", "new_message", "output", "outcome", "input", "usage"}
            }
            self.graph_event(event, **fields)

    def graph_event(self, event: str, **details: Any) -> None:
        """Append a replayable sequence, independent of the verbose model trace."""
        with self._lock:
            entry = {
                "time": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                "event": event,
                **details,
            }
            self._append("graph.jsonl", json.dumps(entry, ensure_ascii=False, default=str))
            if self._listener:
                self._listener(entry)

    def _append(self, name: str, text: str) -> None:
        with (self._run_dir / name).open("a", encoding="utf-8") as file:
            file.write(text + "\n")


class NoOpTrace:
    """Discard events when tests or offline tools run without a trace directory."""

    def record(self, event: str, **details: Any) -> None:
        pass

    def graph_event(self, event: str, **details: Any) -> None:
        pass
