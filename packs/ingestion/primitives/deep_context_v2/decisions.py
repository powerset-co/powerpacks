"""OpenAI's Decisions API: typed questions answered by gpt-6-luna as numbers, never text.

A predicate comes back as a probability, a choice as the chosen value with every value's
probability and a confidence, a score as the probability-weighted level (levels count from 0).
Only input tokens are billed: $0.10 per million.

`decide_all` answers requests keyed by `request_digest`, which covers the caller's question
version as well as the request, so a version bump asks again instead of reusing an answer to
other questions. Every answer is cached on disk as it arrives: a request is billed once, and a
stopped run keeps what it paid for. A refusal is not an answer: it is never saved, so the family is
asked again next run.

Created: 2026-10-13
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx
import tiktoken
from openai import AsyncOpenAI

_REAL_ASYNC_OPENAI = AsyncOpenAI

from packs.indexing.lib.openai_usage_tiers import env_or_profile_int
from packs.shared.endpoints import openai_base_url
from packs.ingestion.primitives.deep_context_v2.openai import DEFAULT_OPENAI_CONCURRENCY, load_env
from packs.search.primitives.shared.openai_client import append_usage_row

INPUT_PRICE_PER_MILLION = 0.10
CACHED_INPUT_PRICE_PER_MILLION = 0.01
CACHE_WRITE_PRICE_PER_MILLION = 0.125
DEFAULT_DECISIONS_CONCURRENCY = 256
TIMEOUT_SECONDS = 120
MAX_RETRIES = 3  # the SDK retries transient statuses and honours Retry-After

Answer = dict[str, Any]  # one entry of the response's `answers`, as OpenAI sends it

_ENCODER = tiktoken.get_encoding("o200k_base")


def request_digest(version: str, request: dict[str, Any]) -> str:
    """The cache key: the question version and the exact request."""
    payload = json.dumps({"version": version, "request": request}, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def cache_path(cache_dir: Path, digest: str) -> Path:
    return cache_dir / f"{digest}.json"


def saved_answers(cache_dir: Path, digest: str, refused: Callable[[list[Answer]], bool]) -> list[Answer] | None:
    """The request's saved answers, or None when none are saved or the saved ones are a refusal."""
    path = cache_path(cache_dir, digest)
    if not path.exists():
        return None
    answers: list[Answer] = json.loads(path.read_text(encoding="utf-8"))["answers"]
    if refused(answers):
        return None
    return answers


def input_tokens(request: dict[str, Any]) -> int:
    """The request's size as OpenAI's tokenizer counts it: the estimate's basis."""
    return len(_ENCODER.encode(json.dumps(request, ensure_ascii=False)))


async def decide_all(requests: dict[str, dict[str, Any]], cache_dir: Path, *, cache_only: bool, stage: str,
                     on_progress: Callable[[int, int], None],
                     refused: Callable[[list[Answer]], bool]) -> dict[str, list[Answer]]:
    """Every request's answers by digest, cached ones first. `cache_only` never calls OpenAI: an
    answer that is not cached stops the run before any write. `on_progress(done, total)` follows
    the requests sent. Answers `refused` says are a refusal are returned but never saved."""
    answers: dict[str, list[Answer]] = {}
    missing: dict[str, dict[str, Any]] = {}
    for digest, request in requests.items():
        saved = saved_answers(cache_dir, digest, refused)
        if saved is not None:
            answers[digest] = saved
        else:
            missing[digest] = request
    if not missing:
        return answers
    if cache_only:
        raise ValueError(f"{len(missing)} answers are not saved yet. Check the cost again.")
    load_env()
    if not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("Luna requires OPENAI_API_KEY")
    cache_dir.mkdir(parents=True, exist_ok=True)
    if os.getenv("POWERPACKS_DECISIONS_CONCURRENCY"):
        slots = max(1, int(os.environ["POWERPACKS_DECISIONS_CONCURRENCY"]))
    elif os.getenv("POWERPACKS_OPENAI_CONCURRENCY"):
        slots = env_or_profile_int("POWERPACKS_OPENAI_CONCURRENCY", "openai_concurrency",
                                   fallback=DEFAULT_OPENAI_CONCURRENCY)
    else:
        slots = max(DEFAULT_DECISIONS_CONCURRENCY, DEFAULT_OPENAI_CONCURRENCY)
    semaphore = asyncio.Semaphore(slots)
    answered: list[str] = []
    on_progress(0, len(missing))
    client_kwargs: dict[str, Any] = {
        "api_key": os.getenv("OPENAI_API_KEY"),
        "base_url": openai_base_url(),
        "timeout": TIMEOUT_SECONDS,
        "max_retries": MAX_RETRIES,
    }
    owned_http: httpx.AsyncClient | None = None
    if AsyncOpenAI is _REAL_ASYNC_OPENAI:
        owned_http = httpx.AsyncClient(
            http2=True,
            timeout=TIMEOUT_SECONDS,
            limits=httpx.Limits(max_connections=slots + 16, max_keepalive_connections=min(slots, 256)),
        )
        client_kwargs["http_client"] = owned_http
    try:
        async with AsyncOpenAI(**client_kwargs) as client:

            async def ask(digest: str, request: dict[str, Any]) -> None:
                async with semaphore:
                    started = time.monotonic()
                    response: dict[str, Any] = await client.post("/decisions", cast_to=dict[str, Any], body=request)
                    latency_ms = round((time.monotonic() - started) * 1000)
                answers[digest] = response["answers"]
                if not refused(response["answers"]):
                    path = cache_path(cache_dir, digest)
                    partial = path.with_suffix(".partial")
                    partial.write_text(json.dumps({"answers": response["answers"], "usage": response.get("usage")},
                                                  ensure_ascii=False), encoding="utf-8")
                    partial.replace(path)
                _log_usage(request, response, stage, latency_ms)
                answered.append(digest)
                on_progress(len(answered), len(missing))

            missing_items = list(missing.items())
            if len(missing_items) > 1:
                # 1-call prompt-cache warmup before fanning out prevents cold-write storms on explicit prefixes.
                first_digest, first_req = missing_items[0]
                await ask(first_digest, first_req)
                await asyncio.gather(*(ask(digest, request) for digest, request in missing_items[1:]))
            else:
                await asyncio.gather(*(ask(digest, request) for digest, request in missing_items))
    finally:
        if owned_http is not None:
            await owned_http.aclose()
    return answers


def _log_usage(request: dict[str, Any], response: dict[str, Any], stage: str, latency_ms: int) -> None:
    """One usage row per paid call: OpenAI's own input count when the response carries one, else ours."""
    usage = response.get("usage") or {}
    reported = usage.get("input_tokens")
    tokens: int = reported if isinstance(reported, int) else input_tokens(request)
    details = usage.get("input_tokens_details") or {}  # cache reads and writes, both inside input_tokens
    cached_tok = int(details.get("cached_tokens") or 0)
    write_tok = int(details.get("cache_write_tokens") or 0)
    uncached_tok = max(0, tokens - cached_tok - write_tok)
    cost_usd = (
        uncached_tok * INPUT_PRICE_PER_MILLION
        + cached_tok * CACHED_INPUT_PRICE_PER_MILLION
        + write_tok * CACHE_WRITE_PRICE_PER_MILLION
    ) / 1_000_000
    append_usage_row({
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "model": request["model"],
        "stage": stage,
        "prompt_tokens": tokens,
        "cached_tokens": cached_tok,
        "cache_write_tokens": write_tok,
        "completion_tokens": 0,
        "reasoning_tokens": 0,
        "latency_ms": latency_ms,
        "cost_usd": cost_usd,
        "cost_basis": "reported_input_tokens" if isinstance(reported, int) else "tiktoken_estimate",
    })
