"""Unified completion client over heterogeneous providers.

Message format (internal convention, OpenAI-flavoured):
    [{"role": "system"|"user"|"assistant", "content": str | [part, ...]}]
part:
    {"type": "text", "text": str}
    {"type": "image", "data": bytes, "mime": "image/png"}
    {"type": "video_url", "url": str}          # YouTube URL (gemini only)
    {"type": "pdf", "data": bytes}             # native PDF (gemini only)

complete(provider, messages)  → str            (sync; summaries, formula OCR)
stream(provider, messages)    → AsyncIterator[str]  (chat SSE)
"""
from __future__ import annotations

import base64
import contextlib
import contextvars
import json
import re
from typing import AsyncIterator

import httpx

from services.ai import usage as usage_log
from services.ai.providers import Provider
from services import privacy

_TIMEOUT = 300
#: A gateway that drops a new connection (AI Grid, live 2026-11-28) hung for the
#: kernel's ~2 min SYN retries before failing. Give up on a connect in 15 s and
#: try again: a dropped connection usually goes through on the next attempt.
_CONNECT_TIMEOUT = 15
_CONNECT_RETRIES = 2


def _anthropic_usage(data: dict) -> None:
    """Report Anthropic's own token counts out of the SSE stream.

    `message_start` carries the input side (including cache hits, which is how
    E3's caching work will be proved); `message_delta` carries the running
    output count. Anything missing is simply not reported — an absent number is
    better than an invented one.
    """
    kind = data.get("type")
    if kind == "message_start":
        u = ((data.get("message") or {}).get("usage") or {})
        usage_log.report(
            input_tokens=u.get("input_tokens") or 0,
            cache_read_tokens=u.get("cache_read_input_tokens") or 0,
            cache_write_tokens=u.get("cache_creation_input_tokens") or 0,
            output_tokens=u.get("output_tokens") or 0,
        )
    elif kind == "message_delta":
        u = data.get("usage") or {}
        usage_log.report(output_tokens=u.get("output_tokens") or 0)


def _raise_stream_error(data: dict) -> None:
    """An OpenAI-compatible gateway can answer 200 and then put the failure
    INSIDE the stream — a rate limit, a provider outage, a moderation block.
    Reading only `delta.content` turns that into an empty string and a
    successful-looking call, which is how an eval came back with a zero score
    and no error to explain it."""
    err = data.get("error")
    if err:
        message = err.get("message") if isinstance(err, dict) else str(err)
        raise RuntimeError(f"LLM stream error: {str(message)[:300]}")


def _openai_usage(data: dict) -> None:
    """OpenAI-compatible servers put usage on a final chunk (OpenRouter and
    llama.cpp both do when asked); absent on gateways that don't."""
    usage_log.report_openai_usage(data)


def _messages_chars(messages: list[dict]) -> int:
    """Rough prompt size, for the estimate fallback when a provider reports no
    usage at all."""
    total = 0
    for m in messages:
        content = m.get("content")
        if isinstance(content, str):
            total += len(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    total += len(part["text"])
    return total


# ── helpers ──────────────────────────────────────────────────────────────────

def _openai_url(p: Provider) -> str:
    if p.provider == "openai":
        return "https://api.openai.com/v1/chat/completions"
    base = (p.base_url or "").rstrip("/")
    return f"{base}/chat/completions"


def _to_openai_messages(messages: list[dict]) -> list[dict]:
    out = []
    for m in messages:
        content = m["content"]
        if isinstance(content, str):
            out.append({"role": m["role"], "content": content})
            continue
        parts = []
        for part in content:
            if part["type"] == "text":
                parts.append({"type": "text", "text": part["text"]})
            elif part["type"] == "image":
                b64 = base64.b64encode(part["data"]).decode()
                parts.append({"type": "image_url", "image_url": {
                    "url": f"data:{part.get('mime', 'image/png')};base64,{b64}"}})
            elif part["type"] == "text_fallback":
                parts.append({"type": "text", "text": part["text"]})
            # video_url / pdf parts are silently dropped for OpenAI-style APIs —
            # the ai.router never routes video/pdf-native jobs here.
        out.append({"role": m["role"], "content": parts})
    return out


def _to_anthropic(messages: list[dict]) -> tuple[str, list[dict]]:
    system = ""
    out = []
    for m in messages:
        if m["role"] == "system":
            system += (m["content"] if isinstance(m["content"], str) else "") + "\n"
            continue
        content = m["content"]
        if isinstance(content, str):
            out.append({"role": m["role"], "content": content})
            continue
        parts = []
        for part in content:
            if part["type"] == "text":
                block = {"type": "text", "text": part["text"]}
                # A stable prefix the caller marked for reuse (E3). Only this
                # dialect has the field; the OpenAI converter drops the flag.
                if part.get("cache"):
                    block["cache_control"] = {"type": "ephemeral"}
                parts.append(block)
            elif part["type"] == "image":
                parts.append({"type": "image", "source": {
                    "type": "base64",
                    "media_type": part.get("mime", "image/png"),
                    "data": base64.b64encode(part["data"]).decode(),
                }})
        out.append({"role": m["role"], "content": parts})
    return system.strip(), out


_ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
_ANTHROPIC_VERSION = "2023-06-01"


def _anthropic_headers(p: Provider) -> dict:
    return {"x-api-key": p.api_key, "anthropic-version": _ANTHROPIC_VERSION,
            "Content-Type": "application/json"}


def _anthropic_payload(p: Provider, messages: list[dict], max_tokens: int,
                       stream: bool) -> dict:
    system, msgs = _to_anthropic(messages)
    payload: dict = {"model": p.model, "messages": msgs, "max_tokens": max_tokens}
    if system:                       # the API rejects an empty system string
        payload["system"] = system
    if stream:
        payload["stream"] = True
    if _temperature.get() is not None:
        payload["temperature"] = _temperature.get()
    return payload


def _anthropic_error(status: int, body: bytes | str) -> RuntimeError:
    """Anthropic puts the actual cause — unknown model, bad key, overloaded —
    in the response body. `raise_for_status()` throws that away and leaves a
    bare status code, which is the least useful thing to see right after
    swapping providers."""
    text = body.decode() if isinstance(body, bytes) else body
    return RuntimeError(f"Anthropic API error {status}: {text[:300]}")


def _anthropic_text_delta(data: dict) -> str | None:
    """Text out of one SSE event, or None. Only `text_delta` payloads are
    collected — a thinking block streams as `thinking_delta` with no `text`
    key, so reasoning can never leak into the returned content the way it did
    with OpenRouter's reasoning models."""
    if data.get("type") == "error":
        raise RuntimeError(
            f"Anthropic stream error: {(data.get('error') or {}).get('message', '')}"[:300])
    if data.get("type") != "content_block_delta":
        return None
    return (data.get("delta") or {}).get("text")


def _gemini_contents(messages: list[dict]):
    """Flatten to google-genai contents; system messages prepended as text."""
    from google.genai import types as gt
    parts = []
    for m in messages:
        content = m["content"]
        if isinstance(content, str):
            parts.append(gt.Part.from_text(text=content))
            continue
        for part in content:
            if part["type"] == "text":
                parts.append(gt.Part.from_text(text=part["text"]))
            elif part["type"] == "image":
                parts.append(gt.Part.from_bytes(
                    data=part["data"], mime_type=part.get("mime", "image/png")))
            elif part["type"] == "pdf":
                parts.append(gt.Part.from_bytes(
                    data=part["data"], mime_type="application/pdf"))
            elif part["type"] == "video_url":
                parts.append(gt.Part.from_uri(
                    file_uri=part["url"], mime_type="video/*"))
    return parts


def _gemini_client(p: Provider):
    from google import genai
    return genai.Client(api_key=p.api_key)


def _local_endpoint() -> dict:
    from services.router import smart_router
    return smart_router.get_endpoint()


# ── sync completion ──────────────────────────────────────────────────────────

#: Why the most recent `complete()` in this context stopped, as the provider
#: said it: Anthropic "max_tokens" / OpenAI "length" mean the answer was CUT
#: OFF. The first real lecture pair hit a 16K cap on every run and nothing
#: noticed — the note simply ended mid-section.
_last_stop: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "ai_last_stop", default=None)

_TRUNCATED = {"max_tokens", "length"}


def last_call_truncated() -> bool:
    """True if the last completion in this context ran out of output tokens."""
    return _last_stop.get() in _TRUNCATED


_temperature: contextvars.ContextVar[float | None] = contextvars.ContextVar(
    "completion_temperature", default=None)


@contextlib.contextmanager
def sampling(temperature: float | None):
    """Completions inside this block use `temperature` (None: the provider's
    default). For a job that must come out the same every run: the worksheet
    solver at the default gave a different revision sheet each time."""
    token = _temperature.set(temperature)
    try:
        yield
    finally:
        _temperature.reset(token)


def complete(p: Provider, messages: list[dict], max_tokens: int = 4096) -> str:
    """Every completion in the app comes through here, so this is where the run
    log is written — one place, no call site to forget."""
    # Before anything leaves: a job reading a private note never reaches a
    # provider that may not see it, whoever picked the provider.
    privacy.check_provider(p)
    # estimate_chars covers the failure path (a call that dies mid-stream still
    # spent its input); on success the estimate is redone below with the real
    # output length, unless the provider reported actual usage.
    _last_stop.set(None)
    with usage_log.track(p.provider, p.model,
                         estimate_chars=(_messages_chars(messages), 0)) as u:
        text = _complete_inner(p, messages, max_tokens)
        if not u.reported:
            u.set_estimate(usage_log.tokens_from_chars(_messages_chars(messages)),
                           usage_log.tokens_from_chars(len(text)))
        return text


def _complete_inner(p: Provider, messages: list[dict], max_tokens: int) -> str:
    if p.provider == "gemini":
        client = _gemini_client(p)
        resp = client.models.generate_content(
            model=p.model, contents=_gemini_contents(messages))
        meta = getattr(resp, "usage_metadata", None)
        if meta:
            usage_log.report(
                input_tokens=getattr(meta, "prompt_token_count", 0) or 0,
                output_tokens=getattr(meta, "candidates_token_count", 0) or 0,
                cache_read_tokens=getattr(meta, "cached_content_token_count", 0) or 0,
            )
        return resp.text or ""

    if p.provider == "anthropic":
        return _anthropic_complete(p, messages, max_tokens)

    if p.provider in ("openai", "openai_compatible"):
        return _with_connect_retries(lambda: _openai_compatible_complete(
            _openai_url(p), {"Authorization": f"Bearer {p.api_key}",
                             "Content-Type": "application/json"},
            p.model, messages, max_tokens))

    if p.provider == "local":
        ep = _local_endpoint()
        return _openai_compatible_complete(
            ep["url"], ep["headers"], ep["model"], messages, max_tokens)

    raise RuntimeError(f"Unknown provider: {p.provider}")


def _with_connect_retries(call):
    """Run `call` again when the connection never opened: nothing was sent or
    billed, and a gateway that dropped one connection usually takes the next."""
    for attempt in range(_CONNECT_RETRIES + 1):
        try:
            return call()
        except (httpx.ConnectError, httpx.ConnectTimeout):
            if attempt == _CONNECT_RETRIES:
                raise


def _anthropic_complete(p: Provider, messages: list[dict], max_tokens: int) -> str:
    """Goes over the wire streaming even though the caller wants one string.

    Note synthesis asks for a whole mastery guide in one call, and a
    non-streamed request that large can outrun the HTTP read timeout with
    nothing to show for it. Same reason `_openai_compatible_complete` streams.
    """
    chunks: list[str] = []
    with httpx.stream(
        "POST", _ANTHROPIC_URL,
        headers=_anthropic_headers(p),
        json=_anthropic_payload(p, messages, max_tokens, stream=True),
        timeout=httpx.Timeout(_TIMEOUT, connect=_CONNECT_TIMEOUT),
    ) as resp:
        if resp.status_code != 200:
            raise _anthropic_error(resp.status_code, resp.read())
        for line in resp.iter_lines():
            if not line.startswith("data: "):
                continue
            try:
                data = json.loads(line[6:])
            except json.JSONDecodeError:
                continue
            _anthropic_usage(data)
            if data.get("type") == "message_delta":
                stop = (data.get("delta") or {}).get("stop_reason")
                if stop:
                    _last_stop.set(stop)
            text = _anthropic_text_delta(data)
            if text:
                chunks.append(text)
    return "".join(chunks)


def _openai_compatible_complete(url: str, headers: dict, model: str,
                                messages: list[dict], max_tokens: int) -> str:
    """Non-streaming callers still go over the wire with stream=True and collect
    only `delta.content` — reasoning models (e.g. Nemotron on OpenRouter) don't
    reliably separate chain-of-thought from the final answer in a single
    non-streamed `message.content` field, but DO expose it as distinct
    `reasoning`/`reasoning_content` deltas when streamed, which we simply never
    collect. Non-reasoning models are unaffected either way.

    Discarding those deltas keeps them out of the *content* we return, but the
    model still spends `max_tokens` generating them — on a long, detailed
    prompt (e.g. the mastery-guide synthesis prompt) a reasoning-heavy free
    model can burn most of the budget planning and leave only a few hundred
    tokens for the actual answer, truncating it right after the outline. For
    OpenRouter specifically, ask it to skip reasoning generation entirely
    instead of just hiding it after the fact — this is an OpenRouter-specific
    field, so only send it when we know we're talking to OpenRouter.
    """
    payload = {"model": model, "messages": _to_openai_messages(messages),
               "max_tokens": max_tokens, "stream": True}
    if _temperature.get() is not None:
        payload["temperature"] = _temperature.get()
    if "openrouter.ai" in url:
        payload["reasoning"] = {"exclude": True}
    from services import nebius                     # HACKATHON-NEBIUS
    payload.update(nebius.no_thinking(url))
    from services.ai import thinking
    payload.update(thinking.one_shot_extras(model, max_tokens))
    # Only ask gateways known to accept it: a strict server rejects unknown
    # fields outright, and losing the call to get its token count is a bad deal.
    if "openrouter.ai" in url or "api.openai.com" in url:
        payload["stream_options"] = {"include_usage": True}

    chunks: list[str] = []
    with httpx.stream(
        "POST", url, headers=headers,
        json=payload,
        timeout=httpx.Timeout(_TIMEOUT, connect=_CONNECT_TIMEOUT),
    ) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line.startswith("data: "):
                continue
            raw = line[6:]
            if raw == "[DONE]":
                break
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue
            _raise_stream_error(data)
            _openai_usage(data)
            finish = (data.get("choices") or [{}])[0].get("finish_reason")
            if finish:
                _last_stop.set(finish)
            text = (data.get("choices") or [{}])[0].get("delta", {}).get("content")
            if text:
                chunks.append(text)
    return strip_thinking("".join(chunks))


_THINK = re.compile(r"^\s*<think>.*?</think>\s*", re.S)


def strip_thinking(text: str) -> str:
    """A reasoning model's thinking, written into the answer (Qwen3 and
    others put `<think>…</think>` first), is not the answer. Unclosed, the
    model never got to answering: nothing, so the caller's check fails and
    the next provider is tried instead of a note full of thoughts."""
    if not text.lstrip().startswith("<think>"):
        return text
    m = _THINK.match(text)
    return text[m.end():] if m else ""


# ── async streaming (text deltas) ────────────────────────────────────────────

async def stream(p: Provider, messages: list[dict],
                 max_tokens: int = 2048) -> AsyncIterator[str]:
    """Same run-log contract as complete(): one row per call, whatever the
    provider. The accumulator lives for the whole generator, so a chat turn is
    one row rather than one per delta."""
    privacy.check_provider(p)
    out_chars = 0
    with usage_log.track(p.provider, p.model,
                         estimate_chars=(_messages_chars(messages), 0)) as u:
        async for piece in _stream_inner(p, messages, max_tokens):
            out_chars += len(piece)
            yield piece
        if not u.reported:
            u.set_estimate(usage_log.tokens_from_chars(_messages_chars(messages)),
                           usage_log.tokens_from_chars(out_chars))


async def _stream_inner(p: Provider, messages: list[dict],
                        max_tokens: int) -> AsyncIterator[str]:
    if p.provider == "gemini":
        client = _gemini_client(p)
        # google-genai streaming is sync-iterable; wrap it
        for chunk in client.models.generate_content_stream(
                model=p.model, contents=_gemini_contents(messages)):
            if chunk.text:
                yield chunk.text
        return

    if p.provider == "anthropic":
        async with httpx.AsyncClient(timeout=httpx.Timeout(_TIMEOUT, connect=_CONNECT_TIMEOUT), transport=httpx.AsyncHTTPTransport(retries=_CONNECT_RETRIES)) as client:
            async with client.stream(
                "POST", _ANTHROPIC_URL,
                headers=_anthropic_headers(p),
                json=_anthropic_payload(p, messages, max_tokens, stream=True),
            ) as resp:
                if resp.status_code != 200:
                    raise _anthropic_error(resp.status_code, await resp.aread())
                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    try:
                        data = json.loads(line[6:])
                    except json.JSONDecodeError:
                        continue
                    _anthropic_usage(data)
                    text = _anthropic_text_delta(data)
                    if text:
                        yield text
        return

    # OpenAI-compatible (openai / openai_compatible / local)
    if p.provider == "local":
        ep = _local_endpoint()
        url, headers, model = ep["url"], ep["headers"], ep["model"]
    else:
        url = _openai_url(p)
        headers = {"Authorization": f"Bearer {p.api_key}",
                   "Content-Type": "application/json"}
        model = p.model

    async with httpx.AsyncClient(timeout=httpx.Timeout(_TIMEOUT, connect=_CONNECT_TIMEOUT), transport=httpx.AsyncHTTPTransport(retries=_CONNECT_RETRIES)) as client:
        async with client.stream(
            "POST", url, headers=headers,
            json={"model": model, "messages": _to_openai_messages(messages),
                  "max_tokens": max_tokens, "stream": True,
                  **({"stream_options": {"include_usage": True}}
                     if ("openrouter.ai" in url or "api.openai.com" in url) else {})},
        ) as resp:
            if resp.status_code != 200:
                body = await resp.aread()
                raise RuntimeError(f"LLM error {resp.status_code}: {body.decode()[:300]}")
            async for line in resp.aiter_lines():
                if not line.startswith("data: "):
                    continue
                raw = line[6:]
                if raw == "[DONE]":
                    break
                try:
                    data = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                _raise_stream_error(data)
                _openai_usage(data)
                text = (data.get("choices") or [{}])[0].get("delta", {}).get("content")
                if text:
                    yield text
