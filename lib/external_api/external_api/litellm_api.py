import json
import logging
import math
import os
import random
import time
from collections.abc import Callable, Sequence
from email.utils import parsedate_to_datetime
from typing import Any, Literal

from external_api.model_thinking import is_hosted_qwen
from external_api.qwen_thinking import QwenThinkingParser
from external_api.types import TokenUsage
from litellm import RateLimitError, completion
from pydantic import BaseModel, Field

# Silence INFO logs from the litellm library only
logging.getLogger("LiteLLM").setLevel(logging.WARNING)


class TextContent(BaseModel):
    type: Literal["text"] = "text"
    text: str


class ImageURL(BaseModel):
    url: str


class ImageURLContent(BaseModel):
    type: Literal["image_url"] = "image_url"
    image_url: ImageURL = Field(..., alias="image_url")


ContentBlock = TextContent | ImageURLContent


class FunctionCall(BaseModel):
    name: str
    arguments: str


class ToolCall(BaseModel):
    id: str
    type: Literal["function"] = "function"
    function: FunctionCall


class LiteLLMMessage(BaseModel):
    role: str  # "user", "assistant", "system"
    content: list[ContentBlock] = Field(default_factory=list)
    tool_calls: list[ToolCall] = Field(default_factory=list)
    tool_call_id: str | None = None
    # Preserve provider signatures across Pi tool-result round trips.
    pi_message: dict[str, Any] | None = Field(default=None, exclude=True)


def _completion_with_rate_limit_retry(kwargs):
    retries = int(os.environ.get("COCO_LITELLM_RATE_LIMIT_RETRIES", "0"))
    for attempt in range(max(0, retries) + 1):
        try:
            return completion(**kwargs)
        except RateLimitError as exc:
            if attempt >= retries:
                raise
            # Spread concurrent training calls across the next token windows.
            delay = min(60, 10 * 2 ** min(attempt, 3)) + random.uniform(0, 5)
            response = getattr(exc, "response", None)
            if response is not None:
                hint = response.headers.get("retry-after")
                if hint:
                    try:
                        seconds = float(hint)
                    except ValueError:
                        try:
                            seconds = (
                                parsedate_to_datetime(hint).timestamp() - time.time()
                            )
                        except (TypeError, ValueError, OverflowError):
                            seconds = 0
                    if math.isfinite(seconds):
                        delay = max(delay, seconds)
            logging.getLogger(__name__).warning(
                "Rate limited by %s. Retrying in %.1fs (%d/%d)",
                kwargs["model"],
                delay,
                attempt + 1,
                retries,
            )
            time.sleep(delay)


def get_litellm_completion(
    messages: Sequence[LiteLLMMessage | dict],
    model: str = "anthropic/claude-sonnet-4-20250514",
    temperature: float | None = 1.0,
    max_tokens: int | None = None,
    top_p: float | None = None,
    reasoning_effort: Literal["none", "minimal", "low", "medium", "high", "default"]
    | None = None,
    extra_body: dict[str, Any] | None = None,
    stream: bool = False,
    on_chunk: Callable[[str], None] | None = None,
    on_reasoning_chunk: Callable[[str], None] | None = None,
    tools: list[dict[str, Any]] | None = None,
    tool_choice: str | dict[str, Any] | None = None,
    stream_read_timeout: float | None = None,
    on_stream_progress: Callable[[], None] | None = None,
) -> tuple[LiteLLMMessage, TokenUsage]:
    """
    Get completion from LiteLLM API.

    Doc: https://docs.litellm.ai/docs
    """
    # Gemini 3 accepts sampling parameters for now, but its provider warns that
    # they are deprecated and will be removed. Let the model use its defaults;
    # behavioral guidance belongs in the system prompt for this model family.
    model_name = model.rsplit("/", 1)[-1].lower()
    uses_prompt_only_sampling = model_name.startswith("gemini-3")
    kwargs: dict = {
        "model": model,
        "messages": [
            message.model_dump(
                exclude_none=True,
                exclude={"tool_calls"} if not message.tool_calls else None,
            )
            if isinstance(message, LiteLLMMessage)
            else message
            for message in messages
        ],
        "stream": stream,
    }
    # The desktop can configure several OpenAI-compatible endpoints. Select
    # routing per request; mutating os.environ would race with other chats and
    # instant suggestions running in this same process.
    routes_json = os.environ.get("COCO_HOSTED_MODEL_ROUTES")
    if model.startswith("hosted_vllm/") and routes_json:
        route = json.loads(routes_json).get(model)
        if route is None or not route.get("api_base"):
            raise ValueError("No endpoint configured for the selected model.")
        kwargs["api_base"] = route["api_base"]
        kwargs["api_key"] = route["api_key"]
    if not uses_prompt_only_sampling and temperature is not None:
        kwargs["temperature"] = temperature
    # max_tokens is required by some providers (e.g. Anthropic); only include
    # it when explicitly provided so providers with built-in defaults aren't
    # forced into a None value that their API rejects.
    if max_tokens is not None:
        kwargs["max_tokens"] = max_tokens
    # reasoning_effort and top_p are optional — omit them when not set to
    # avoid passing unsupported parameters to providers that don't accept them.
    if reasoning_effort is not None:
        kwargs["reasoning_effort"] = reasoning_effort
    if top_p is not None and not uses_prompt_only_sampling:
        kwargs["top_p"] = top_p
    if extra_body is not None:
        kwargs["extra_body"] = extra_body
    if stream:
        kwargs["stream_options"] = {"include_usage": True}
    if tools is not None:
        kwargs["tools"] = tools
    if tool_choice is not None:
        kwargs["tool_choice"] = tool_choice

    if stream and stream_read_timeout is not None:
        kwargs.update(timeout=stream_read_timeout, max_retries=0, num_retries=0)
    response = _completion_with_rate_limit_retry(kwargs)
    template_options = (extra_body or {}).get("chat_template_kwargs", {})
    parser = (
        QwenThinkingParser(template_options.get("enable_thinking", False))
        if is_hosted_qwen(model)
        else None
    )
    if stream:
        text_parts: list[str] = []
        tool_call_parts: dict[int, dict[str, str]] = {}
        usage_data: Any = {}
        structured_reasoning = False

        def emit(delta: dict) -> None:
            if text := delta.get("content"):
                text_parts.append(text)
                if on_chunk is not None:
                    on_chunk(text)
            if thought := delta.get("reasoning_content"):
                if on_reasoning_chunk is not None:
                    on_reasoning_chunk(thought)

        for chunk in response:
            chunk_usage = getattr(chunk, "usage", None)
            if chunk_usage is not None:
                usage_data = chunk_usage
            choices = getattr(chunk, "choices", None) or []
            if not choices:
                continue
            delta = getattr(choices[0], "delta", None)
            content = getattr(delta, "content", None) if delta is not None else None
            reasoning = next(
                (
                    getattr(delta, key, None)
                    for key in ("reasoning_content", "reasoning", "reasoning_text")
                    if getattr(delta, key, None)
                ),
                None,
            )
            if on_stream_progress and (
                content or reasoning or getattr(delta, "tool_calls", None)
            ):
                on_stream_progress()
            if reasoning:
                structured_reasoning = True
                emit({"reasoning_content": reasoning})
            if content:
                for parsed in (
                    parser.feed(content)
                    if parser and not structured_reasoning
                    else [{"content": content}]
                ):
                    emit(parsed)
            for call in getattr(delta, "tool_calls", None) or []:
                index = int(getattr(call, "index", 0) or 0)
                part = tool_call_parts.setdefault(
                    index,
                    {"id": "", "name": "", "arguments": ""},
                )
                call_id = getattr(call, "id", None)
                if call_id:
                    part["id"] = call_id
                function = getattr(call, "function", None)
                if function is not None:
                    name = getattr(function, "name", None)
                    arguments = getattr(function, "arguments", None)
                    if name:
                        part["name"] += name
                    if arguments:
                        part["arguments"] += arguments
        if parser and not structured_reasoning:
            for parsed in parser.feed("", final=True):
                emit(parsed)
        raw_content = "".join(text_parts)
        raw_tool_calls = [
            ToolCall(
                id=part["id"],
                function=FunctionCall(
                    name=part["name"],
                    arguments=part["arguments"],
                ),
            )
            for _, part in sorted(tool_call_parts.items())
        ]
    else:
        # print(f"Raw LiteLLM response: {response}")
        response_message = response["choices"][0]["message"]  # type: ignore
        raw_content = response_message["content"]
        if parser and not any(
            response_message.get(key)
            for key in ("reasoning_content", "reasoning", "reasoning_text")
        ):
            raw_content = "".join(
                delta.get("content", "")
                for delta in parser.feed(raw_content or "", final=True)
            )
        raw_tool_calls = [
            ToolCall(
                id=call["id"],
                function=FunctionCall(
                    name=call["function"]["name"],
                    arguments=call["function"]["arguments"],
                ),
            )
            for call in (response_message.get("tool_calls") or [])
        ]
        usage_data = response["usage"]  # type: ignore
    # Thinking models (e.g. gemini-2.5-pro) may return None for the visible
    # content field when only reasoning tokens are emitted.  Fall back to the
    # reasoning_content field so callers always get a non-empty string.
    if raw_content is None and parser is not None:
        raw_content = ""
    if raw_content is None:
        raw_content = (
            getattr(response["choices"][0]["message"], "reasoning_content", None)  # type: ignore
            or ""
        )

    output = LiteLLMMessage(
        role="assistant",
        content=[TextContent(text=raw_content)],
        tool_calls=raw_tool_calls,
    )

    def usage_value(name: str) -> int:
        value = getattr(usage_data, name, None)
        if value is not None:
            return int(value or 0)
        if isinstance(usage_data, dict):
            return int(usage_data.get(name, 0) or 0)
        return 0

    usage = TokenUsage(
        completion_tokens=usage_value("completion_tokens"),
        prompt_tokens=usage_value("prompt_tokens"),
        cache_creation_input_tokens=usage_value("cache_creation_input_tokens"),
        cache_read_input_tokens=usage_value("cache_read_input_tokens"),
    )

    return output, usage
