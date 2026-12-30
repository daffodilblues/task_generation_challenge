"""Manage one agent's message history and tool results.

Messages -> Model.ask -> reply -> no tool calls -> return False
                           |
                      function calls
                           v
              parse -> dispatch -> trace -> append results -> return True

The caller decides whether to send progress and take another turn.
"""

from __future__ import annotations

import json
from typing import Any

from agents.models.openai_model import Model
from agents.shared_tools import Tools
from tracing.trace import Trace


class Conversation:
    def __init__(
        self,
        agent: str,
        model: Model,
        definitions: list[dict[str, Any]],
        tools: Tools,
        trace: Trace,
        system: str,
        start: str,
    ):
        self._agent = agent
        self._model = model
        self._definitions = definitions
        self._tools = tools
        self._trace = trace
        self._messages: list[Any] = [
            {"role": "developer", "content": system},
            {"role": "user", "content": start},
        ]
        trace.record("instructions", agent=agent, system=system, tools=definitions)

    def take_turn(self) -> bool:
        """Execute one model turn and return whether it requested any tools."""
        reply = self._model.ask(self._agent, self._messages, self._definitions)
        self._messages += reply.output  # Preserve the full reply for the next turn.
        requests = [item for item in reply.output if item.type == "function_call"]
        if self._agent == "Explorer":
            self._trace.graph_event(
                "plan",
                actions=[{"tool": r.name, "input": _parse(r.arguments)} for r in requests],
            )
        for request in requests:
            arguments = _parse(request.arguments)
            try:
                outcome = self._tools.run(request.name, arguments)
            except (TypeError, ValueError, KeyError, AttributeError, IndexError) as error:
                # One malformed tool call must not discard valid siblings in the same batch.
                self._trace.record(
                    "tool_error",
                    agent=self._agent,
                    tool=request.name,
                    reason=f"{type(error).__name__}: {error}",
                )
                outcome = {
                    "ok": False,
                    "error": "Check the argument types and required fields for this tool.",
                }
            self._trace.record(
                "tool_call",
                agent=self._agent,
                tool=request.name,
                input=arguments,
                outcome=outcome,
            )
            self._messages.append(
                {
                    "type": "function_call_output",
                    "call_id": request.call_id,
                    "output": json.dumps(outcome, ensure_ascii=False),
                }
            )
        return bool(requests)

    def send_progress(self, **progress: Any) -> None:
        self._trace.record("progress", agent=self._agent, **progress)
        self._messages.append({"role": "user", "content": f"Progress: {json.dumps(progress)}"})


def _parse(arguments: str) -> dict[str, Any] | None:
    """Reject malformed JSON and non-object arguments before dispatch."""
    try:
        parsed = json.loads(arguments)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None
