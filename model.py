"""Streaming model adapter; imports the SDK only when a model call is made."""
from __future__ import annotations

import asyncio
import os


class IncompleteStream(ConnectionError):
    pass


class Model:
    def __init__(self):
        from openai import AsyncOpenAI

        self.name = os.environ["MODEL_NAME"]
        self.output_limit = int(os.getenv("MAX_OUTPUT_TOKENS", "12000"))
        self.client = AsyncOpenAI(
            base_url=os.getenv("MODEL_BASE_URL") or os.getenv("OPENAI_BASE_URL"),
            api_key=os.getenv("MODEL_API_KEY") or os.getenv("OPENAI_API_KEY"),
            max_retries=0, timeout=1800)

    async def close(self):
        await self.client.close()

    async def complete(self, messages, tools):
        self.last_response_stats = {}
        options = dict(model=self.name, messages=messages, tools=tools,
                       stream=True, stream_options={"include_usage": True},
                       max_tokens=self.output_limit)
        if os.getenv("REASONING_EFFORT"):
            options["reasoning_effort"] = os.environ["REASONING_EFFORT"]
        # Explicit local-server opt-in. Never send this Splash extension to a
        # sponsored endpoint unless its manifest deliberately configures it.
        if os.getenv("SPLASH_THINKING_TOKEN_BUDGET"):
            budget = int(os.environ["SPLASH_THINKING_TOKEN_BUDGET"])
            if not 0 <= budget < self.output_limit:
                raise ValueError("Thinking budget must leave room for a complete tool call")
            options["extra_body"] = {"thinking_token_budget": budget}
        if "claude" in self.name.lower():
            # Preserve a stable cacheable prefix without modifying stored turns.
            options["messages"] = [dict(m) for m in messages]
            for index in {0, len(messages) - 1}:
                content = messages[index].get("content")
                if isinstance(content, str) and content:
                    options["messages"][index]["content"] = [{
                        "type": "text", "text": content,
                        "cache_control": {"type": "ephemeral"}}]
        for attempt in range(4):
            try:
                return await self._stream(options)
            except Exception as exc:
                status = getattr(exc, "status_code", None)
                transient = status in (408, 429, 500, 502, 503, 504) or isinstance(
                    exc, IncompleteStream) or type(exc).__name__ in (
                    "APIConnectionError", "APITimeoutError")
                if not transient or attempt == 3:
                    raise
                await asyncio.sleep((2, 5, 10)[attempt])

    async def _stream(self, options):
        stream = await self.client.chat.completions.create(**options)
        content, calls, usage, finish = [], {}, {}, None
        reasoning_chars, reasoning_tokens = 0, None
        try:
            async for chunk in stream:
                if chunk.usage is not None:
                    details = getattr(chunk.usage, "prompt_tokens_details", None)
                    output_details = getattr(chunk.usage, "completion_tokens_details", None)
                    reasoning_tokens = getattr(output_details, "reasoning_tokens", None)
                    usage = {"input_tokens": chunk.usage.prompt_tokens,
                             "output_tokens": chunk.usage.completion_tokens,
                             "cache_read_tokens": getattr(details, "cached_tokens", 0) or 0}
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                finish = choice.finish_reason or finish
                delta = choice.delta
                # Count only; never persist or replay private reasoning text.
                reasoning_chars += len(getattr(delta, "reasoning_content", None) or "")
                if delta.content:
                    content.append(delta.content)
                for call in delta.tool_calls or []:
                    item = calls.setdefault(call.index, {"id": "", "type": "function",
                        "function": {"name": "", "arguments": ""}})
                    if call.id:
                        item["id"] = call.id
                    if call.function:
                        item["function"]["name"] += call.function.name or ""
                        item["function"]["arguments"] += call.function.arguments or ""
        finally:
            await stream.close()
            self.last_response_stats = {"finish_reason": finish,
                "reasoning_chars": reasoning_chars, "reasoning_tokens": reasoning_tokens,
                "content_chars": sum(map(len, content)),
                "tool_argument_chars": sum(len(c["function"]["arguments"]) for c in calls.values()),
                "tool_calls": len(calls), "output_limit": self.output_limit}
        if finish is None:
            raise IncompleteStream("Stream ended without a finish reason")
        message = {"role": "assistant", "content": "".join(content) or None}
        if calls:
            message["tool_calls"] = [calls[i] for i in sorted(calls)]
            if any(not call["id"] for call in message["tool_calls"]):
                raise ValueError("Provider returned a tool call without an id")
        # Missing streaming usage is charged conservatively for budget control,
        # but never reported as measured usage to the evaluator.
        estimate = sum(len(str(m)) for m in options["messages"]) // 3 + self.output_limit
        return message, usage, finish, estimate
