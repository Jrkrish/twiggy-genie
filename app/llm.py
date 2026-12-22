"""Talks to the AI model. This is the only file that knows how the provider's API looks."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import httpx

from .config import LLM_API_KEY, LLM_BASE_URL, LLM_MODEL


class LLMError(Exception):
    """The AI could not answer. The message is safe to show to the user."""


@dataclass
class Reply:
    text: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0


def is_connected() -> bool:
    return bool(LLM_API_KEY) or not LLM_BASE_URL.startswith("https://generativelanguage.")


def merge_tool_call(calls: list[dict], piece: dict) -> None:
    """Tool calls arrive in pieces. Providers normally number them; Gemini sends no number, only ids."""
    index, call_id = piece.get("index"), piece.get("id")
    call = None
    if index is not None:
        call = next((c for c in calls if c["_index"] == index and (not call_id or c["id"] == call_id)), None)
    elif call_id:
        call = next((c for c in calls if c["id"] == call_id), None)
    elif calls and not (piece.get("function") or {}).get("name"):
        call = calls[-1]
    if call is None:
        call = {"_index": index, "id": call_id or f"call_{len(calls)}", "type": "function", "function": {"name": "", "arguments": ""}}
        calls.append(call)
    function = piece.get("function") or {}
    call["function"]["name"] += function.get("name") or ""
    call["function"]["arguments"] += function.get("arguments") or ""
    if piece.get("extra_content"):
        # Gemini's "thought signature". It rejects the next request unless this comes back unchanged.
        call["extra_content"] = piece["extra_content"]


async def stream_reply(messages: list[dict], tools: list[dict], on_text: Callable[[str], Awaitable[None]]) -> Reply:
    """Ask for the next message. Text is passed on as it arrives; tool calls are returned whole."""
    if not is_connected():
        raise LLMError("Genie's AI is not connected yet. Search, cart and orders still work through the API and MCP server.")
    body = {
        "model": LLM_MODEL, "messages": messages, "tools": tools,
        "stream": True, "stream_options": {"include_usage": True},
    }
    headers = {"Authorization": f"Bearer {LLM_API_KEY}"} if LLM_API_KEY else {}
    reply = Reply()
    try:
        async with (
            httpx.AsyncClient(timeout=httpx.Timeout(90, connect=10)) as http,
            http.stream("POST", f"{LLM_BASE_URL}/chat/completions", json=body, headers=headers) as response,
        ):
            if response.status_code != 200:
                detail = (await response.aread()).decode(errors="replace")[:500]
                print(f"AI provider returned {response.status_code}: {ascii(detail)}")
                if response.status_code == 429:
                    raise LLMError("Genie is getting too many requests right now. Please try again in a minute.")
                raise LLMError("Genie's AI had a problem. Please try again.")
            async for line in response.aiter_lines():
                data = line.removeprefix("data:").strip()
                if not line.startswith("data:") or data == "[DONE]":
                    continue
                chunk = json.loads(data)
                if usage := chunk.get("usage"):
                    reply.input_tokens = usage.get("prompt_tokens") or 0
                    # Gemini counts its thinking only in the total, but bills it as output.
                    reply.output_tokens = max(usage.get("completion_tokens") or 0, (usage.get("total_tokens") or 0) - reply.input_tokens)
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if text := delta.get("content"):
                        reply.text += text
                        await on_text(text)
                    for piece in delta.get("tool_calls") or []:
                        merge_tool_call(reply.tool_calls, piece)
    except (httpx.HTTPError, json.JSONDecodeError) as error:
        print(f"AI provider unreachable: {error!r}")
        raise LLMError("Genie could not reach its AI. Please try again.") from error
    for call in reply.tool_calls:
        del call["_index"]
    return reply
