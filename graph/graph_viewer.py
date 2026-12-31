"""Follow a real agent run or replay it locally with python -m graph.graph_viewer.

--discover runs the production explorer once. The viewer pairs graph events with the explorer's saved conversation.
"""

import argparse
import json
import re
import tempfile
import time
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agent_tests.discovery_profiles import PROFILES, fixture
from agents.explorer.explorer import Explorer
from agents.limits import EXPLORER_CALL_LIMIT, WORKSPACE_CALL_LIMIT, WRITING_RESERVE
from agents.models.openai_model import Model
from graph.workplace_graph import WorkplaceGraph
from graph.workplace_reader import WorkplaceReader
from taskgen.environment import load_profile
from taskgen.workspace import Workspace
from tracing.trace import Trace

ROOT = Path(__file__).resolve().parents[1]


def viewer_profile(profile_id):
    if profile_id in PROFILES:
        return fixture(profile_id)[0]
    return load_profile(profile_id, ROOT / "profiles")


def discover(path: Path, profile_id="enterprise_operations"):
    """Use the same explorer, tools and read reservation as solution.generate_tasks."""
    trace = Trace(path)
    workspace = Workspace(viewer_profile(profile_id), 120)
    trace.record("run_started", profile_id=workspace.profile_id, mode="Adaptive discovery")
    try:
        graph = WorkplaceGraph(path / "graph.sqlite", trace)
        reader = WorkplaceReader(workspace, graph, WORKSPACE_CALL_LIMIT, trace)
        model = Model(EXPLORER_CALL_LIMIT, trace)
        with reader.reserve_calls(WRITING_RESERVE):
            chosen = Explorer(model, reader, graph, trace).discover_and_select_issues()
    except Exception as error:
        trace.record("run_failed", error=str(error))
        raise
    trace.record("run_finished", workspace_calls_left=reader.calls_left, chosen=len(chosen))


def latest():
    streams = (ROOT / ".runs").glob("*/graph.jsonl")
    return max(streams, key=lambda path: path.stat().st_mtime, default=None)


def explorer_messages(stream):
    """Recreate Conversation.take_turn history from logged messages and ordered tool calls.

    Emit only the new input items each turn. The browser retains earlier items for the
    full request view. No other agent's prompts or results enter the inspector.
    """
    pending = []
    tools = []
    calls = iter(())
    for line in stream:
        row = json.loads(line)
        if row.get("agent") not in ("Explorer", "Lead"):
            continue
        event = row["event"]
        if event == "instructions":
            pending = [{"role": "developer", "content": row["system"]}]
            tools = row["tools"]
        elif event == "model_request":
            yield event, {"messages": [*pending, row["new_message"]], "tools": tools}
            pending = []
        elif event == "model_reply":
            output = [
                item for item in row["output"] if item["type"] in {"function_call", "message"}
            ]
            calls = iter(item for item in output if item["type"] == "function_call")
            yield event, {"output": output, "usage": row.get("usage", {})}
        elif event == "tool_call":
            call = next(calls, None)
            if not call or call["name"] != row["tool"]:
                return  # An incomplete trace cannot reliably identify the next tool result.
            pending.append(
                {
                    "type": "function_call_output",
                    "call_id": call["call_id"],
                    "output": json.dumps(row["outcome"], ensure_ascii=False),
                }
            )


def viewer_inventory(profile_id):
    """Offline denominator for the viewer only. Never send this to the reader or model."""
    if not isinstance(profile_id, str) or not re.fullmatch(r"[\w-]+", profile_id):
        return [], {}
    profiles = ROOT / "profiles"
    if profile_id not in PROFILES and not (profiles / f"{profile_id}.json").is_file():
        return [], {}
    seed = viewer_profile(profile_id).initial_snapshot()
    inventory = []
    for app, table, kind in (
        ("docs", "spaces", "space"),
        ("docs", "pages", "page"),
        ("chat", "channels", "channel"),
        ("chat", "messages", "message"),
        ("issues", "tickets", "issue"),
        ("issues", "comments", "comment"),
    ):
        for row in seed.get(app, {}).get(table, []):
            key = row["key"] if kind == "issue" else row["id"]
            title = row.get("title") or row.get("name") or row.get("author_name") or key
            item = {"type": kind, "id": key, "title": title}
            if kind == "comment":
                item["parent"] = row["ticket_key"]
            inventory.append(item)
    comments = {}
    for comment in seed.get("issues", {}).get("comments", []):
        comments.setdefault(comment["ticket_key"], []).append(comment)
    return inventory, comments


def follow(path, send):
    trace = path.with_name("trace.jsonl")
    source = trace.open(encoding="utf-8") if trace.exists() else nullcontext(())
    with path.open(encoding="utf-8") as stream, source as rows:
        messages = explorer_messages(rows)
        comments = {}
        while True:
            position = stream.tell()
            line = stream.readline()
            if not line.endswith("\n"):
                stream.seek(position)
                time.sleep(0.2)
                continue
            entry = json.loads(line)
            event = entry["event"]
            if "is_open" in entry:  # Replay traces from before the field rename.
                entry["is_complete"] = entry.pop("is_open")
            if event == "run_started":
                entry["inventory"], comments = viewer_inventory(entry.get("profile_id"))
            if event in {"node", "update"} and entry["type"] == "issue" and entry["is_complete"]:
                # The reader joined these bodies to the description. Only annotate a match.
                thread = comments.get(entry["id"], [])
                suffix = "".join("\n" + comment["body"] for comment in thread)
                if suffix and entry["text"].endswith(suffix):
                    entry["comments"] = thread
                    entry["description"] = entry["text"].removesuffix(suffix)
            if entry.get("agent") in ("Explorer", "Lead") and event in {
                "model_request",
                "model_reply",
            }:
                kind, details = next(messages, (None, None))
                if kind == event:
                    entry.update(details)
            send(entry)
            if event in {"run_finished", "run_failed"}:
                return


def html(events=None):
    data = json.dumps(events, ensure_ascii=False).replace("<", "\\u003c")
    template = Path(__file__).with_name("viewer.html").read_text(encoding="utf-8")
    return template.replace(
        "const recording = null; // EMBED_RECORDING", f"const recording = {data};"
    )


def serve(port, path):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.headers.get("Host") not in {f"127.0.0.1:{port}", f"localhost:{port}"}:
                return self.send_error(403)
            if self.path not in {"/", "/events"}:
                return self.send_error(404)
            self.send_response(200)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header(
                "Content-Type",
                "text/html; charset=utf-8" if self.path == "/" else "application/x-ndjson",
            )
            self.end_headers()
            if self.path == "/":
                self.wfile.write(html().encode())
                return

            def send(entry):
                self.wfile.write((json.dumps(entry) + "\n").encode())
                self.wfile.flush()

            try:
                follow(path, send)
            except (BrokenPipeError, ConnectionResetError):
                return
            except (ValueError, OSError, RuntimeError) as error:
                send({"event": "run_failed", "error": str(error)})

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        print(f"Graph viewer at http://127.0.0.1:{port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8876)
    parser.add_argument(
        "--profile", choices=["enterprise_operations", *PROFILES], default="enterprise_operations"
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--follow", type=Path, help="Run directory containing graph.jsonl")
    source.add_argument(
        "--discover", action="store_true", help="Run the paid explorer once and save its trace"
    )
    parser.add_argument("--export", type=Path, help="Write a standalone HTML replay and exit")
    args = parser.parse_args()
    if args.discover:
        runs = ROOT / ".runs"
        runs.mkdir(exist_ok=True)
        directory = Path(tempfile.mkdtemp(prefix=f"discovery-{args.profile}-", dir=runs))
        print(f"Discovery trace: {directory}", flush=True)
        discover(directory, args.profile)
        path = directory / "graph.jsonl"
    else:
        path = args.follow / "graph.jsonl" if args.follow else latest()
    if not path or not path.is_file():
        parser.error("No graph stream. Supply --follow RUN_DIRECTORY or run --discover once.")
    if args.export:
        events = []
        follow(path, events.append)
        args.export.write_text(html(events), encoding="utf-8")
    elif not args.discover:
        serve(args.port, path)
