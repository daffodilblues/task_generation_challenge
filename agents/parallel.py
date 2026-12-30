"""Run independent jobs concurrently within a single workflow stage.

Jobs -> bounded thread pool -> wait for all workers -> collect results
                                                          |
                                               propagate worker errors
"""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from agents.limits import JOBS_AT_THE_SAME_TIME


def run_together(jobs: list[Callable[[], Any]]) -> None:
    """Wait until every job has ended. Only then raise an error, so no finished work is lost."""
    with ThreadPoolExecutor(JOBS_AT_THE_SAME_TIME) as pool:
        running = [pool.submit(job) for job in jobs]
    for job in running:
        job.result()
