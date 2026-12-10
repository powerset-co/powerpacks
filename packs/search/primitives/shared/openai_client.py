"""Shared OpenAI client construction for search primitives.

One place that interprets the OpenAI base URL (see packs/shared/endpoints.py), so every primitive resolves the same
base URL whether or not the configured value carries the /v1 suffix the SDK
needs. Same normalization as llm_filter_candidates/llm_rerank_candidates'
openai_base_url; without it, a custom OPENAI_API_BASE like
"https://proxy.example.com" works in the older primitives but 404s in any
primitive that passes the raw value through.

Usage capture is ALWAYS ON — it all sits local. Both factories return clients
whose chat/embeddings/responses create() calls append one JSONL row per response
carrying a usage block: {ts, model, stage, prompt_tokens, cached_tokens, cache_write_tokens,
completion_tokens, reasoning_tokens, latency_ms}. Rows land in
.powerpacks/usage/usage.jsonl unless
POWERPACKS_USAGE_LOG points somewhere else (the deep loop and the fast pipeline
point it into their run dirs for per-run cost attribution). The stage tag comes
from POWERPACKS_USAGE_STAGE. completion_tokens EXCLUDES reasoning tokens (they
are broken out into their own field) so downstream pricing never double-counts.
Capture is fail-open: a logging error never breaks or delays the underlying
call. Nothing here uploads anything — sharing usage is the $reflect skill's
explicit opt-in, elsewhere.

Changelog:
  2026-07-30  usage-capture hooks + make_async_openai_client; capture always on.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from typing import Any

import sys

import httpx
import openai

if str(Path(__file__).resolve().parents[4]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[4]))
from packs.shared import endpoints  # noqa: E402

HOOKED_METHODS = ("chat.completions.create", "embeddings.create", "responses.create")
DEFAULT_USAGE_LOG = Path(__file__).resolve().parents[4] / ".powerpacks" / "usage" / "usage.jsonl"


def openai_base_url(api_base: str | None = None) -> str:
    """Resolve explicit arg > packs.shared.endpoints.openai_base_url(), always /v1-suffixed."""
    base = (api_base or endpoints.openai_base_url()).rstrip("/")
    return base if base.endswith("/v1") else f"{base}/v1"


def _usage_row(requested_model: Any, resp: Any, latency_ms: int) -> dict[str, Any] | None:
    usage = getattr(resp, "usage", None)
    if usage is None:
        return None
    prompt = int(getattr(usage, "prompt_tokens", None) or getattr(usage, "input_tokens", 0) or 0)
    completion = int(getattr(usage, "completion_tokens", None) or getattr(usage, "output_tokens", 0) or 0)
    prompt_details = getattr(usage, "prompt_tokens_details", None) or getattr(usage, "input_tokens_details", None)
    cached = int(getattr(prompt_details, "cached_tokens", 0) or 0) if prompt_details is not None else 0
    cache_writes = int(getattr(prompt_details, "cache_write_tokens", 0) or 0) if prompt_details is not None else 0
    completion_details = getattr(usage, "completion_tokens_details", None) or getattr(usage, "output_tokens_details", None)
    reasoning = int(getattr(completion_details, "reasoning_tokens", 0) or 0) if completion_details is not None else 0
    row = {
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "model": str(getattr(resp, "model", None) or requested_model or ""),
        "stage": os.environ.get("POWERPACKS_USAGE_STAGE", "unknown"),
        "prompt_tokens": prompt,
        "cached_tokens": cached,
        "cache_write_tokens": cache_writes,
        "completion_tokens": max(0, completion - reasoning),
        "reasoning_tokens": reasoning,
        "latency_ms": latency_ms,
    }
    tier = getattr(resp, "service_tier", None)
    if tier and tier != "default":
        row["service_tier"] = str(tier)  # flex is billed at half rate; pricing needs to know
    return row


def append_usage_row(row: dict[str, Any], *, log_path: str | None = None) -> None:
    """Append one local usage row; non-OpenAI paid clients use this public sink too."""
    resolved_path = log_path or os.environ.get("POWERPACKS_USAGE_LOG") or str(DEFAULT_USAGE_LOG)
    try:
        Path(resolved_path).parent.mkdir(parents=True, exist_ok=True)
        with open(resolved_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
    except OSError:
        pass  # capture is best-effort; the call result is what matters


def _resolve_method(client: Any, dotted: str) -> tuple[Any, str] | None:
    parent = client
    parts = dotted.split(".")
    for name in parts[:-1]:
        parent = getattr(parent, name, None)
        if parent is None:
            return None
    if not callable(getattr(parent, parts[-1], None)):
        return None
    return parent, parts[-1]


def _instrument(client: Any, *, is_async: bool) -> Any:
    log_path = os.environ.get("POWERPACKS_USAGE_LOG") or str(DEFAULT_USAGE_LOG)
    for dotted in HOOKED_METHODS:
        resolved = _resolve_method(client, dotted)
        if resolved is None:
            continue
        parent, attr = resolved
        method = getattr(parent, attr)
        if is_async:
            @wraps(method)
            async def hooked(*args: Any, _method=method, _dotted=dotted, **kwargs: Any) -> Any:
                tier = os.environ.get("OPENAI_SERVICE_TIER")
                if tier and _dotted != "embeddings.create":
                    kwargs.setdefault("service_tier", tier)
                t0 = time.monotonic()
                resp = await _method(*args, **kwargs)
                row = _usage_row(kwargs.get("model"), resp, int((time.monotonic() - t0) * 1000))
                if row is not None:
                    append_usage_row(row, log_path=log_path)
                return resp
        else:
            @wraps(method)
            def hooked(*args: Any, _method=method, _dotted=dotted, **kwargs: Any) -> Any:
                tier = os.environ.get("OPENAI_SERVICE_TIER")
                if tier and _dotted != "embeddings.create":
                    kwargs.setdefault("service_tier", tier)
                t0 = time.monotonic()
                resp = _method(*args, **kwargs)
                row = _usage_row(kwargs.get("model"), resp, int((time.monotonic() - t0) * 1000))
                if row is not None:
                    append_usage_row(row, log_path=log_path)
                return resp
        setattr(parent, attr, hooked)
    return client


def _client_kwargs(api_key: str | None, api_base: str | None, timeout: float | None,
                   max_retries: int | None) -> dict[str, Any]:
    kwargs: dict[str, Any] = {"base_url": openai_base_url(api_base)}
    if api_key is not None:
        kwargs["api_key"] = api_key
    if timeout is not None:
        kwargs["timeout"] = timeout
    if max_retries is not None:
        kwargs["max_retries"] = max_retries
    return kwargs


def _is_flex_capacity_error(exc: BaseException) -> bool:
    """True only when OpenAI rejects a Flex request due to Flex resource/capacity exhaustion (HTTP 429).

    Excludes ordinary TPM/RPM quota rate limits so those continue to follow normal retry/error handling.
    """
    status = getattr(exc, "status_code", None)
    if status != 429 and not isinstance(exc, openai.RateLimitError):
        return False
    msg = str(exc).lower()
    if any(token in msg for token in ("tokens per minute", "requests per minute", "tpm", "rpm", "quota")):
        return False
    return any(
        token in msg
        for token in (
            "sufficient resources",
            "insufficient resources",
            "resource unavailable",
            "resources available",
            "capacity",
            "temporarily unavailable",
            "overloaded",
        )
    )


async def create_chat_completion_resilient(client: Any, **kwargs: Any) -> Any:
    """Call chat.completions.create, falling back once from service_tier='flex' to standard on 429 capacity errors."""
    try:
        return await client.chat.completions.create(**kwargs)
    except Exception as exc:
        if kwargs.get("service_tier") == "flex" and _is_flex_capacity_error(exc):
            fallback = {k: v for k, v in kwargs.items() if k != "service_tier"}
            fallback["service_tier"] = "default"
            return await client.chat.completions.create(**fallback)
        raise


def create_chat_completion_resilient_sync(client: Any, **kwargs: Any) -> Any:
    """Sync version of create_chat_completion_resilient."""
    try:
        return client.chat.completions.create(**kwargs)
    except Exception as exc:
        if kwargs.get("service_tier") == "flex" and _is_flex_capacity_error(exc):
            fallback = {k: v for k, v in kwargs.items() if k != "service_tier"}
            fallback["service_tier"] = "default"
            return client.chat.completions.create(**fallback)
        raise


def make_openai_client(api_key: str | None = None, api_base: str | None = None,
                       timeout: float | None = None, max_retries: int | None = None) -> openai.OpenAI:
    return _instrument(openai.OpenAI(**_client_kwargs(api_key, api_base, timeout, max_retries)), is_async=False)


def make_async_openai_client(
    api_key: str | None = None,
    api_base: str | None = None,
    timeout: float | None = None,
    max_retries: int | None = None,
    *,
    http2: bool = False,
    max_connections: int | None = None,
) -> openai.AsyncOpenAI:
    kwargs = _client_kwargs(api_key, api_base, timeout, max_retries)
    if http2 or max_connections is not None:
        limits = httpx.Limits(
            max_connections=max_connections or 400,
            max_keepalive_connections=min(max_connections or 400, 200),
        )
        kwargs["http_client"] = httpx.AsyncClient(
            limits=limits,
            timeout=timeout or 120.0,
            http2=http2,
        )
    return _instrument(openai.AsyncOpenAI(**kwargs), is_async=True)
