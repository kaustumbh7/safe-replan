"""Thin, generic helpers around the Gemini API. No task logic lives here."""

import json
import os
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from google import genai
from google.genai import types
from pydantic import BaseModel

MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
TRACE_FILE = Path("traces/calls.jsonl")


class LLMError(RuntimeError):
    """The call succeeded over HTTP but did not give a usable answer."""


def make_client(**http_options: Any) -> genai.Client:
    """Client using GEMINI_API_KEY, with a 45 s timeout and up to 2 attempts."""
    options = {"timeout": 45_000, "retry_options": {"attempts": 2}} | http_options
    return genai.Client(http_options=types.HttpOptions(**options))


def _call(
    step: str, client: genai.Client, contents: Any, config: types.GenerateContentConfig
) -> types.GenerateContentResponse:
    """Make one model call, log it, and raise if it was blocked or cut off."""
    started = time.monotonic()
    response = client.models.generate_content(model=MODEL, contents=contents, config=config)
    reason = response.candidates[0].finish_reason if response.candidates else None
    usage = response.usage_metadata
    row = {
        "step": step,
        "model": MODEL,
        "finish_reason": reason.value if reason else "NO_CANDIDATES",
        "tool_calls": [c.name for c in response.function_calls or []],
        "input_tokens": usage.prompt_token_count if usage else None,
        "output_tokens": usage.candidates_token_count if usage else None,
        "thinking_tokens": usage.thoughts_token_count if usage else None,
        "seconds": round(time.monotonic() - started, 2),
    }
    TRACE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with TRACE_FILE.open("a") as f:
        f.write(json.dumps(row) + "\n")
    if reason != types.FinishReason.STOP:
        raise LLMError(f"model stopped early: {row['finish_reason']}")
    return response


def ask[T: BaseModel](
    step: str,
    prompt: str,
    schema: type[T],
    *,
    system: str | None = None,
    thinking: str = "medium",
    client: genai.Client | None = None,
) -> T:
    """One model call that returns a validated `schema` instance."""
    config = types.GenerateContentConfig(
        system_instruction=system,
        thinking_config=types.ThinkingConfig(thinking_level=thinking),
        response_mime_type="application/json",
        response_json_schema=schema.model_json_schema(),
    )
    response = _call(step, client or make_client(), prompt, config)
    return schema.model_validate_json(response.text or "")


def run_tools(
    step: str,
    prompt: str,
    tools: Sequence[Callable[..., Any]],
    *,
    system: str | None = None,
    thinking: str = "medium",
    max_iterations: int = 8,
    client: genai.Client | None = None,
) -> str:
    """Tool loop. `tools` are plain functions with type hints and docstrings."""
    client = client or make_client()
    by_name = {tool.__name__: tool for tool in tools}
    config = types.GenerateContentConfig(
        system_instruction=system,
        thinking_config=types.ThinkingConfig(thinking_level=thinking),
        tools=list(tools),
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )
    contents = [types.Content(role="user", parts=[types.Part(text=prompt)])]
    for _ in range(max_iterations):
        response = _call(step, client, contents, config)
        if not response.function_calls:
            return response.text or ""
        # Append the model turn unchanged: it carries the thought signatures.
        contents.append(response.candidates[0].content)
        results = []
        for call in response.function_calls:
            try:
                output = {"result": by_name[call.name](**(call.args or {}))}
            except Exception as e:  # noqa: BLE001 - the model sees the error and can correct itself
                output = {"error": f"{type(e).__name__}: {e}"}
            results.append(
                types.Part(function_response=types.FunctionResponse(id=call.id, name=call.name, response=output))
            )
        contents.append(types.Content(role="user", parts=results))
    raise LLMError("tool loop ended without a final answer")
