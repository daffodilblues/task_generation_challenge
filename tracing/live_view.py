"""Watch a run in the browser, live or afterwards. It only reads the trace, so it is free.

python -m tracing.live_view                   the latest run
python -m tracing.live_view .runs/<folder>    one run
"""

from __future__ import annotations

import json
import sys
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

PAGE = Path(__file__).with_name("live_view.html")
RUNS = Path(__file__).resolve().parents[1] / ".runs"
PORT = 8001
QUIET_SECONDS = 1_800  # The longest wait for one LLM reply. After that, a run has stopped.


class Handler(BaseHTTPRequestHandler):
    run: Path

    def do_GET(self) -> None:
        # Refuse other host names, so that a website cannot read the trace through the browser.
        if self.headers.get("Host") != f"localhost:{PORT}":
            self.send_error(403)
            return
        url = urlparse(self.path)
        query = {name: values[0] for name, values in parse_qs(url.query).items()}
        if url.path == "/":
            self._send(PAGE.read_bytes(), "text/html; charset=utf-8")
        elif url.path == "/runs":
            self._send_json([describe(run) for run in self._runs().values()])
        elif url.path == "/events":
            # Look the name up in our own list, so a request can never open another folder.
            run = self._runs().get(query.get("run", self.run.name))
            if run is None:
                self.send_error(404)
                return
            events = read_events(run)
            news = events[int(query.get("after", 0)) :]
            self._send_json({"run": run.name, "running": is_running(run, events), "events": news})
        else:
            self.send_error(404)

    def _runs(self) -> dict[str, Path]:
        return {run.name: run for run in [*saved_runs(), self.run]}

    def _send_json(self, value: Any) -> None:
        self._send(json.dumps(value, ensure_ascii=False).encode(), "application/json")

    def _send(self, body: bytes, kind: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: object) -> None:
        """Stay quiet: the page asks for news every second."""


def saved_runs() -> list[Path]:
    """Runs of this version of the agent, newest first. Other branches left other traces."""
    traces = sorted(RUNS.glob("*/trace.jsonl"), key=lambda path: path.stat().st_mtime, reverse=True)
    return [path.parent for path in traces if '"event": "instructions"' in path.read_text("utf-8")]


def read_events(run: Path) -> list[dict[str, Any]]:
    # Leave out what follows the last line break: it is still being written.
    lines = (run / "trace.jsonl").read_text("utf-8").split("\n")[:-1]
    return [json.loads(line) for line in lines]


def has_ended(events: list[dict[str, Any]]) -> bool:
    return bool(events) and events[-1]["event"] in ("run_finished", "run_failed")


def is_running(run: Path, events: list[dict[str, Any]]) -> bool:
    quiet = time.time() - (run / "trace.jsonl").stat().st_mtime
    return not has_ended(events) and quiet < QUIET_SECONDS


def describe(run: Path) -> dict[str, Any]:
    """What the list of runs shows about one run."""
    events = read_events(run)
    results = {"run_finished": "finished", "run_failed": "failed"}
    return {
        "name": run.name,
        "profile": events[0].get("profile_id"),
        "started": events[0]["time"],
        "model_calls": sum(event["event"] == "model_reply" for event in events),
        "result": results.get(events[-1]["event"], "no result yet"),
    }


def main() -> None:
    if len(sys.argv) == 2:
        Handler.run = Path(sys.argv[1]).resolve()
    elif saved_runs():
        Handler.run = saved_runs()[0]
    else:
        sys.exit("There are no runs yet.")
    if not (Handler.run / "trace.jsonl").is_file():
        sys.exit(f"{Handler.run} has no trace.jsonl")
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Showing {Handler.run.name} at http://localhost:{PORT} (Ctrl+C stops the page only)")
    webbrowser.open(f"http://localhost:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()


if __name__ == "__main__":
    main()
