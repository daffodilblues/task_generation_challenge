"""Build your task-generation agent here, or call into your own modules."""

from pathlib import Path
from typing import Any, Callable


def generate_tasks(
    *,
    profile_id: str,
    workspace: Any,
    validate: Callable[[dict[str, Any]], dict[str, Any]],
    run_dir: Path,
) -> dict[str, Any]:
    """Return a ten-task suite matching the contract in README.md."""
    raise NotImplementedError("Implement your task-generation agent in solution.py")
