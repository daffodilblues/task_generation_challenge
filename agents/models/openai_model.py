"""Account for each model request and connect to the configured provider.

Role -> reserve shared call -> trace request -> Responses API
                |                                  |
          LimitReached                complete -> trace usage -> reply
                                      API error or incomplete -> ModelFailure
"""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from openai import APIConnectionError, APIError, APIStatusError, OpenAI

from agents.limits import LimitReached
from tracing.trace import Trace

MAX_OUTPUT_TOKENS = 32_000  # For one reply, including the LLM's thinking.
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"  # In the project folder.
TIMEOUT_SECONDS = 1_800  # A long reply can take minutes, and asking again costs money.


class ModelFailure(RuntimeError):
    """The provider could not deliver a complete reply."""


class Model:
    """Counts and records every call. All agents share one limit."""

    def __init__(self, limit: int, trace: Trace):
        self.calls_left = limit
        self._trace = trace
        self._lock = threading.Lock()

    def _reserve_call(self) -> None:
        with self._lock:  # Two agents must not both take the last call.
            if self.calls_left == 0:
                raise LimitReached("no model calls are left")
            self.calls_left -= 1

    def ask(self, agent: str, messages: list[Any], tools: list[dict[str, Any]]) -> Any:
        """Retry a transient provider failure once. Both attempts cost a model call."""
        self._reserve_call()
        self._trace.record("model_request", agent=agent, new_message=messages[-1])
        send = connect_to_model(agent)
        for attempt in range(2):
            try:
                reply = send(messages, tools)
                break
            except APIError as error:
                transient = isinstance(error, APIConnectionError) or (
                    isinstance(error, APIStatusError)
                    and (error.status_code in {408, 429} or error.status_code >= 500)
                )
                if attempt or not transient:
                    raise ModelFailure(f"{agent}: {type(error).__name__}") from error
                self._reserve_call()
                self._trace.record("model_retry", agent=agent, reason=type(error).__name__)
                time.sleep(1)
        self._trace.record(
            "model_reply",
            agent=agent,
            output=[
                item.model_dump(exclude={"encrypted_content"}, exclude_none=True)
                for item in reply.output
            ],
            usage=reply.usage.to_dict(),
        )
        return reply


def connect_to_model(agent: str) -> Callable[..., Any]:
    """Return a function that sends the conversation and returns the LLM's reply.

    Each role can have its own model. For example, "Editor 1" uses EDITOR_MODEL_NAME, if set.
    """
    settings = {**_read_env_file(), **os.environ}
    role = agent.split()[0].upper()
    model_name = settings.get(f"{role}_MODEL_NAME") or settings.get("MODEL_NAME")
    if not settings.get("MODEL_API_KEY") or not model_name:
        raise ValueError("set MODEL_NAME and MODEL_API_KEY; copy .env.example to .env")
    client = OpenAI(
        api_key=settings["MODEL_API_KEY"],
        base_url=settings.get("MODEL_BASE_URL") or "https://api.openai.com/v1",
        max_retries=0,
        timeout=TIMEOUT_SECONDS,
    )

    def ask(messages: list[Any], tools: list[dict[str, Any]]) -> Any:
        reply = client.responses.create(
            model=model_name,
            input=messages,
            tools=tools,
            max_output_tokens=MAX_OUTPUT_TOKENS,
            store=False,  # OpenAI does not keep the conversation, so we send all of it each time.
        )
        if reply.status != "completed":
            raise ModelFailure(
                f"the model stopped early: {reply.incomplete_details or reply.error}"
            )
        return reply

    return ask


def _read_env_file() -> dict[str, str]:
    lines = ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.is_file() else []
    pairs = [line.split("=", 1) for line in lines if "=" in line and not line.startswith("#")]
    return {name.strip(): value.strip().strip("\"'") for name, value in pairs}
