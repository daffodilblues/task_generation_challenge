"""Run with python -m agent_tests.measure_scale. No network or model calls."""

from pathlib import Path
from time import perf_counter

from agent_tests.test_scale import synthetic_workspace
from agents.explorer.prompt import start_message
from graph.workplace_graph import WorkplaceGraph
from graph.workplace_reader import WorkplaceReader


def measure(count: int) -> None:
    graph = WorkplaceGraph(Path(":memory:"))
    reader = WorkplaceReader(synthetic_workspace(count), graph, count)
    start = perf_counter()
    for i in range(count):
        result = reader.read("issues.get", {"key": f"OPS-{i}"})
        if not result["ok"]:
            raise RuntimeError(result["error"])
    opened = perf_counter()
    prompt = start_message(reader, graph)
    end = perf_counter()
    print(count, reader.calls_made, len(prompt), round(opened - start, 3), round(end - opened, 3))


if __name__ == "__main__":
    print("issues reads prompt_chars ingest_seconds prompt_seconds")
    for size in (119, 1190, 11900):
        measure(size)
