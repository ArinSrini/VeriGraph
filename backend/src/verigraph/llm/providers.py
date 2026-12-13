"""Concrete providers.

Groq, Google AI Studio (Gemini), OpenRouter and Ollama all expose an OpenAI-compatible
``/chat/completions`` endpoint, so one well-tested client covers all four. That keeps the
fallback chain honest: the same request, the same parsing, the same error taxonomy. The model is
chosen per call, because routing is per stage: one Groq client serves gpt-oss-120b for synthesis
and qwen3.8-27b for extraction.

Reasoning models (DeepSeek, gpt-oss, Qwen thinking) may put their chain of thought in the content
as ``<think>…</think>``; it is stripped before JSON parsing and never reaches the user.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

from verigraph.domain.models import Usage
from verigraph.errors import ProviderError
from verigraph.llm.base import LLMRequest, LLMResult
from verigraph.text import approx_tokens

_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)
_THINK = re.compile(r"<think>.*?</think>\s*|^.*?</think>\s*", re.DOTALL)


def strip_reasoning(text: str) -> str:
    """Drop a reasoning model's visible chain of thought (closed or opened-and-closed only)."""
    return _THINK.sub("", text, count=1).strip() if "</think>" in text else text


def parse_json_loose(text: str) -> Any:
    """Parse model JSON, tolerating ```json fences and prose around the object."""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.DOTALL)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = _JSON_BLOCK.search(text)
        if not m:
            raise
        return json.loads(m.group(0))


class OpenAICompatibleProvider:
    def __init__(
        self,
        *,
        name: str,
        base_url: str,
        model: str,
        api_key: str = "",
        timeout_s: float = 30.0,
        billed: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.name = name
        self.model = model
        self.billed = billed
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        headers.update(extra_headers or {})
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers=headers,
            timeout=httpx.Timeout(timeout_s, connect=5.0),
            transport=transport,
        )

    async def complete(self, request: LLMRequest, model: str | None = None) -> LLMResult:
        model = model or self.model
        messages = [{"role": m.role, "content": m.content} for m in request.messages]
        if request.json_schema is not None:
            schema_hint = json.dumps(request.json_schema, separators=(",", ":"))
            messages[0]["content"] += (
                "\n\nRespond with a single JSON object only, no prose, matching this JSON schema:\n"
                + schema_hint
            )
        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": request.temperature,
            "max_tokens": request.max_tokens,
        }
        if request.json_schema is not None:
            body["response_format"] = {"type": "json_object"}

        t0 = time.perf_counter()
        resp = await self._post(body)
        if resp.status_code == 400 and "response_format" in body and "response_format" in resp.text:
            # some models reject JSON mode; the schema is in the prompt and parsing is tolerant
            body.pop("response_format")
            resp = await self._post(body)
        ms = (time.perf_counter() - t0) * 1000

        if resp.status_code == 429 or resp.status_code >= 500:
            raise ProviderError(self.name, f"HTTP {resp.status_code}", retryable=True)
        if resp.status_code >= 400:
            # 4xx other than 429 are configuration errors (bad key, unknown model): don't hammer.
            raise ProviderError(
                self.name, f"HTTP {resp.status_code}: {resp.text[:200]}", retryable=False
            )

        payload = resp.json()
        try:
            text = strip_reasoning(payload["choices"][0]["message"]["content"] or "")
        except (KeyError, IndexError, TypeError) as e:
            raise ProviderError(self.name, "malformed response") from e

        u = payload.get("usage") or {}
        usage = Usage(
            prompt_tokens=int(u.get("prompt_tokens") or 0),
            completion_tokens=int(u.get("completion_tokens") or 0),
        )
        if usage.total == 0:
            usage = Usage(
                prompt_tokens=sum(approx_tokens(m["content"]) for m in messages),
                completion_tokens=approx_tokens(text),
                estimated=True,
            )

        data = None
        if request.json_schema is not None:
            try:
                data = parse_json_loose(text)
            except (json.JSONDecodeError, ValueError) as e:
                raise ProviderError(self.name, "invalid JSON output") from e

        return LLMResult(text=text, provider=self.name, model=model, usage=usage, ms=ms, data=data)

    async def _post(self, body: dict[str, Any]) -> httpx.Response:
        try:
            return await self._client.post("/chat/completions", json=body)
        except httpx.TimeoutException as e:
            raise ProviderError(self.name, "timeout") from e
        except httpx.HTTPError as e:
            raise ProviderError(self.name, f"transport error: {e.__class__.__name__}") from e

    async def aclose(self) -> None:
        await self._client.aclose()
