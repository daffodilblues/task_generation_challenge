"""Configure shared budgets, batching and concurrency for a generation run.

Environment + defaults -> model limit     -> explorer, writers and editors
                       -> read limit      -> discovery and later reads
                       -> worker settings -> group size and parallelism

The runner independently enforces workspace and validation limits.
"""

import os

TASK_COUNT = 10
VALIDATION_LIMIT = 30  # Runner limit, including checks of the ten tasks together.
ISSUES_TO_CHOOSE = 12  # Two more than we need, as spares.
MODEL_CALL_LIMIT = int(os.environ.get("MODEL_CALL_LIMIT", "24"))
# The explorer may use this many of the model calls, so that enough are left for writing.
EXPLORER_CALL_LIMIT = int(os.environ.get("EXPLORER_CALL_LIMIT", "8"))
SELECTION_TARGET_TURN = max(1, EXPLORER_CALL_LIMIT - 2)
MAX_CALLS_PER_PAGE = 8
WORKSPACE_CALL_LIMIT = int(os.environ.get("WORKSPACE_CALL_LIMIT", "120"))
# Page lookups stop when total workspace reads reach this limit. Direct searches can continue.
PAGE_DISCOVERY_CALL_LIMIT = int(os.environ.get("PAGE_DISCOVERY_CALL_LIMIT", "80"))

WRITING_RESERVE = 25

# Each writing or editing stage runs its own independent jobs in parallel.
JOBS_AT_THE_SAME_TIME = int(os.environ.get("JOBS_AT_THE_SAME_TIME", "5"))
# With 1, each task gets more attention, but the run needs about twice as many model calls.
ISSUES_PER_WRITER = int(os.environ.get("ISSUES_PER_WRITER", "2"))
WRITER_TURNS = 3  # Initial drafts and up to two follow-ups for the assigned pair.
REPAIR_TURNS = 2


class LimitReached(RuntimeError):
    """No LLM calls or validations are left."""
