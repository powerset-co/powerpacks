#!/usr/bin/env python3
"""Async fan-out LLM rerank for arbitrary candidate items.

Calls an OpenAI-compatible chat completion endpoint once per input item,
in parallel under a configurable concurrency limit. Same shape as the
production configurable fan-out path in network-search-api, but
Powerpacks-local.

Differences from `llm_filter_candidates`:
- Generic per-item prompts (not tied to task_state shape)
- Async fan-out with `asyncio.Semaphore` (configurable, default 50)
- Does NOT require `set_id` or any set context
- Designed for testing concurrency / load / latency without a full
  search-network task

Inputs:
- `--in PATH | -` : JSONL of candidates. Each row is a JSON object.
- `--query STRING` : the search query (for prompt context)
- `--traits TRAIT` : expected traits (repeatable)
- `--concurrency N` : asyncio.Semaphore size (default follows API env; 400)
- `--model NAME` : chat completion model (default: models.SEARCH_RERANK)
- `--reasoning-effort LEVEL` : reasoning effort for supported models (default medium)
- `--api-base URL` : base URL (default https://api.openai.com)
- `--api-key KEY` : OpenAI API key (default $OPENAI_API_KEY)
- `--out PATH | -` : where to write the enriched JSONL (default stdout)
- `--dry-run` : build prompts, do not call the API; emit prompts to stderr
- `--include-prompt` : echo the per-item prompt back into the output row
- `--max-retries N` : retry on 429 / 5xx (default 3)
- `--timeout SEC` : per-call timeout (default 120)

Outputs (JSONL, one line per input):
    {
      "id": "<from input or position>",
      "score": 0.0..1.0,
      "verdict": "include" | "exclude",
      "reason": "...",
      "trait_scores": {
        "<trait>": {"score": 0.0..1.0, "reason": "...", "confidence": 0.0..1.0}
      },
      "model": "...",
      "elapsed_ms": int,
      "error": null | str,
      "input": {...original...}
    }

A summary is printed to stderr at the end:
    rerank: items=N concurrency=M ok=X failed=Y elapsed=Ts
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import gzip
import hashlib
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI


PRIMITIVES_DIR = Path(__file__).resolve().parents[1]
LIB_DIR = PRIMITIVES_DIR / "lib"
SHARED_DIR = PRIMITIVES_DIR / "shared"
LOCAL_DIR = PRIMITIVES_DIR / "local"
for _path in [PRIMITIVES_DIR.parents[2], LIB_DIR, SHARED_DIR, LOCAL_DIR]:
    sys.path.insert(0, str(_path))

from token_accounting import count_chat_prompt_tokens, summarize_token_counts  # noqa: E402
from openai_client import make_async_openai_client  # noqa: E402
from packs.search.core.decisions_rerank import (  # noqa: E402
    format_seniority_bands_line,
    quantize_trait_score_safe,
    render_profile_xml,
    should_disable_recency_penalty,
)
from packs.search.core.rerank_core import (  # noqa: E402
    BULK_SCORING_SYSTEM_PROMPT,
    build_bulk_scoring_human_prompt,
    normalize_rerank_score,
    sort_rerank_items,
)
from packs.search.primitives.clean_job_description import clean_job_description as jd_cleaner  # noqa: E402
from packs.shared import models  # noqa: E402
from packs.search.primitives.llm_rerank_candidates import terra  # noqa: E402
from packs.search.primitives.llm_rerank_candidates import capability_contract  # noqa: E402
from packs.search.primitives.llm_rerank_candidates import luna_screen  # noqa: E402


DEFAULT_API_BASE = None  # openai_client resolves it from the environment
DEFAULT_CONCURRENCY = int(os.environ.get("LLM_RERANK_CONCURRENCY", os.environ.get("SEARCH_V2_RERANK_MAX_CONCURRENT", "400")))
DEFAULT_SECONDS_PER_WAVE = int(os.environ.get("LLM_RERANK_SECONDS_PER_WAVE", "30"))


def load_system_prompt(path: str | None) -> tuple[str, str]:
    prompt = Path(path).read_text(encoding="utf-8") if path else SYSTEM_PROMPT
    if not prompt.strip():
        raise ValueError("rerank system prompt must not be empty")
    return prompt, hashlib.sha256(prompt.encode("utf-8")).hexdigest()


def parse_evaluation_traits(value: str | None) -> list[dict[str, str]]:
    """Parse a canonical evaluation trait list from JSON, @file, or a JSON file path."""
    if not value:
        return []
    source = value
    if value.startswith("@"):
        source = Path(value[1:]).read_text(encoding="utf-8")
    else:
        candidate = Path(value)
        try:
            if candidate.is_file():
                source = candidate.read_text(encoding="utf-8")
        except OSError:
            pass
    parsed = json.loads(source)
    raw: Any = parsed
    if isinstance(parsed, dict):
        raw = parsed.get("traits", parsed)
    if not isinstance(raw, list):
        raise ValueError("evaluation traits JSON must be a list or an object containing traits")
    traits: list[dict[str, str]] = []
    for item in raw:
        if isinstance(item, str):
            trait = {"value": item, "temporal": "all", "meaning": "general"}
        elif isinstance(item, dict):
            text = str(item.get("value") or item.get("trait") or "").strip()
            if not text:
                continue
            trait = {
                "value": text,
                "temporal": str(item.get("temporal") or "all"),
                "meaning": str(item.get("meaning") or item.get("tier") or "general"),
            }
        else:
            continue
        if trait["value"].strip():
            traits.append(trait)
    if not traits:
        raise ValueError("evaluation traits JSON contains no usable traits")
    return traits


LOCAL_JSON_OUTPUT_SUFFIX = """
=== REQUIRED JSON OUTPUT ===

Return exactly one JSON object with this shape:
{
  "final_score": 0.00,
  "verdict": "include" or "exclude",
  "confidence": 0.00,
  "overall_reasoning": "1-2 concise sentences summarizing fit and key caveat.",
  "trait_scores": [
    {
      "trait_name": "Exact quoted trait text from the input",
      "score": 0.00,
      "reason": "1 concise sentence citing concrete profile evidence or gap.",
      "confidence": 0.00
    }
  ]
}

Output one trait_scores entry per input trait, in the same order, using the exact
quoted trait text. Every trait entry must have its own reason; do not repeat the
overall reasoning as a substitute. Explain observable evidence and reasonable
inferences concisely. Do not reveal hidden chain-of-thought or invent evidence.
"""

SYSTEM_PROMPT = BULK_SCORING_SYSTEM_PROMPT.rstrip() + "\n" + LOCAL_JSON_OUTPUT_SUFFIX


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class RerankItem:
    """One input candidate."""

    position: int
    payload: dict[str, Any]

    @property
    def id(self) -> str:
        for key in ("id", "person_id", "member_id", "candidate_id"):
            v = self.payload.get(key)
            if v is not None:
                return str(v)
        return f"pos-{self.position}"


@dataclass
class RerankResult:
    """One rerank verdict."""

    id: str
    score: float
    verdict: str
    reason: str
    model: str
    elapsed_ms: int
    input: dict[str, Any]
    confidence: float = 0.0
    trait_scores: dict[str, dict[str, Any]] = field(default_factory=dict)
    prompt_tokens_estimate: int = 0
    error: Optional[str] = None
    prompt: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "score": self.score,
            "verdict": self.verdict,
            "reason": self.reason,
            "model": self.model,
            "elapsed_ms": self.elapsed_ms,
            "confidence": self.confidence,
            "trait_scores": self.trait_scores,
            "prompt_tokens_estimate": self.prompt_tokens_estimate,
            "error": self.error,
            "input": self.input,
        }
        if self.prompt is not None:
            out["prompt"] = self.prompt
        return out


# ---------------------------------------------------------------------------
# Prompt building
# ---------------------------------------------------------------------------


def _is_hydrated_person_payload(payload: dict[str, Any]) -> bool:
    return isinstance(payload, dict) and (
        "positions" in payload or "person_id" in payload or "education" in payload
    )


def build_user_prompt(
    query: str,
    traits: list[dict[str, str]],
    item: RerankItem,
    *,
    profile_format: str = "json",
    disable_recency_penalty: bool = False,
    seniority_bands: list[Any] | None = None,
) -> str:
    traits_block = format_traits_block(traits)
    use_xml = (
        profile_format == "xml"
        or (profile_format == "auto" and _is_hydrated_person_payload(item.payload))
    )
    if use_xml:
        profile_block = render_profile_xml(
            item.payload,
            max_positions=10,
            disable_recency_penalty=disable_recency_penalty,
        )
        return (
            build_bulk_scoring_human_prompt(
                traits_block,
                profile_block,
                query=query,
                seniority_bands=seniority_bands,
            ).rstrip()
            + "\n\nReturn the JSON verdict object only.\n"
        )
    payload_json = json.dumps(item.payload, sort_keys=True, indent=2)
    seniority_line = format_seniority_bands_line(seniority_bands)
    seniority_section = f"\n{seniority_line}" if seniority_line else ""
    return f"""Query: {query}{seniority_section}

Expected traits:
{traits_block}

Candidate (JSON):
{payload_json}

Return the JSON verdict object only.
"""


# ---------------------------------------------------------------------------
# OpenAI call
# ---------------------------------------------------------------------------


def openai_base_url(api_base: str) -> str:
    base = api_base.rstrip("/")
    return base if base.endswith("/v1") else f"{base}/v1"


async def call_chat_completion(
    client: AsyncOpenAI,
    model: str,
    system_prompt: str,
    user_prompt: str,
    reasoning_effort: str | None,
    *,
    prompt_cache_key: str | None = None,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "response_format": {"type": "json_object"},
    }
    if prompt_cache_key:
        kwargs["prompt_cache_key"] = prompt_cache_key
    if not models.takes_reasoning_effort(model):
        kwargs["temperature"] = 0
    if reasoning_effort and models.takes_reasoning_effort(model):
        kwargs["reasoning_effort"] = reasoning_effort
    response = await client.chat.completions.create(**kwargs)
    return {
        "choices": [
            {
                "message": {
                    "content": response.choices[0].message.content or "{}",
                }
            }
        ]
    }


def _bounded_float(value: Any, default: float = 0.0) -> float:
    return normalize_rerank_score(value, default=default)


def _reason_text(value: Any) -> str:
    """Normalize current and legacy reason/evidence shapes to display text."""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        return "; ".join(
            text for item in value if (text := _reason_text(item))
        )
    if isinstance(value, dict):
        for key in ("reason", "evidence", "text", "summary"):
            if key in value:
                return _reason_text(value[key])
    return ""


def normalize_trait_score(
    value: Any,
    *,
    fallback_score: float,
    fallback_reason: str,
    fallback_confidence: float,
) -> dict[str, Any]:
    """Return the QueryResultV2-compatible per-trait score object.

    Older results used a bare number, ``reasons`` arrays, or list entries. The
    workbench needs one stable object without discarding richer new responses.
    """
    if isinstance(value, dict):
        raw_score = value.get("score", value.get("match_score", fallback_score))
        raw_reason = value.get(
            "reason",
            value.get("evidence", value.get("reasons", fallback_reason)),
        )
        raw_confidence = value.get("confidence", fallback_confidence)
    else:
        raw_score = value
        raw_reason = fallback_reason
        raw_confidence = fallback_confidence
    return {
        "score": _bounded_float(raw_score, fallback_score),
        "reason": _reason_text(raw_reason) or fallback_reason,
        "confidence": _bounded_float(raw_confidence, fallback_confidence),
    }


def parse_verdict(
    raw_response: dict[str, Any],
    traits: list[dict[str, str]],
) -> tuple[float, str, str, float, dict[str, dict[str, Any]]]:
    """Extract (score, verdict, reason, confidence, trait_scores) from a chat response."""
    try:
        content = raw_response["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as e:
        raise ValueError(f"unexpected response shape: {e}")
    # Tolerate occasional markdown fences even though we asked for json_object.
    content = content.strip()
    if content.startswith("```"):
        match = re.search(r"\{.*\}", content, re.DOTALL)
        content = match.group(0) if match else content
    parsed = json.loads(content)
    reason = _reason_text(
        parsed.get("overall_reasoning", parsed.get("reasoning", parsed.get("reason", "")))
    )
    confidence = _bounded_float(parsed.get("confidence", 0.0))
    trait_scores_raw = parsed.get("trait_scores") or parsed.get("traits") or {}
    raw_by_trait: dict[str, Any] = {}
    if isinstance(trait_scores_raw, dict):
        for key, value in trait_scores_raw.items():
            raw_by_trait[str(key)] = value
    elif isinstance(trait_scores_raw, list):
        for item in trait_scores_raw:
            if not isinstance(item, dict):
                continue
            key = (
                item.get("trait")
                or item.get("trait_name")
                or item.get("name")
                or item.get("key")
            )
            if not key:
                continue
            raw_by_trait[str(key)] = item
    raw_score_values = []
    for value in raw_by_trait.values():
        raw_score = value.get("score") if isinstance(value, dict) else value
        if raw_score is None:
            continue
        try:
            float(raw_score)
        except (TypeError, ValueError):
            continue
        raw_score_values.append(_bounded_float(raw_score))
    score_raw = parsed.get("score", parsed.get("final_score", parsed.get("overall_trait_score")))
    if score_raw is None and raw_score_values:
        score_raw = sum(raw_score_values) / len(raw_score_values)
    score = _bounded_float(score_raw)
    verdict_raw = parsed.get("verdict")
    verdict = str(verdict_raw).lower() if verdict_raw is not None else ""
    if verdict not in ("include", "exclude"):
        verdict = "include" if score >= 0.5 else "exclude"
    # Canonicalize requested trait keys while accepting old casing and shapes.
    casefold_keys = {key.casefold(): key for key in raw_by_trait}
    trait_scores: dict[str, dict[str, Any]] = {}
    for trait in traits:
        trait_name = trait["value"]
        source_key = trait_name if trait_name in raw_by_trait else casefold_keys.get(trait_name.casefold())
        value = raw_by_trait.get(source_key, score) if source_key is not None else score
        trait_scores[trait_name] = normalize_trait_score(
            value,
            fallback_score=score,
            fallback_reason=reason,
            fallback_confidence=confidence,
        )
    return score, verdict, reason, confidence, trait_scores


# ---------------------------------------------------------------------------
# Async fan-out
# ---------------------------------------------------------------------------


def _retry_delay_seconds(attempt: int, exc: Exception) -> float:
    """Compute retry backoff, honoring numeric Retry-After headers when present."""
    base = 0.5 * (2**attempt)
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is not None:
        raw_after = headers.get("retry-after") or headers.get("Retry-After")
        if raw_after is not None:
            try:
                parsed = float(str(raw_after).strip())
                if parsed > 0:
                    return min(parsed, 30.0)
            except ValueError:
                pass
    return base


async def rerank_one(
    item: RerankItem,
    *,
    query: str,
    traits: list[dict[str, str]],
    client: AsyncOpenAI,
    model: str,
    reasoning_effort: str | None,
    system_prompt: str,
    semaphore: asyncio.Semaphore,
    max_retries: int,
    include_prompt: bool,
    profile_format: str = "auto",
    disable_recency_penalty: bool = False,
    seniority_bands: list[Any] | None = None,
    prompt_cache_key: str | None = None,
) -> RerankResult:
    user_prompt = build_user_prompt(
        query,
        traits,
        item,
        profile_format=profile_format,
        disable_recency_penalty=disable_recency_penalty,
        seniority_bands=seniority_bands,
    )
    prompt_tokens_estimate = count_chat_prompt_tokens(
        model,
        [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    )
    started = time.monotonic()
    error: Optional[str] = None
    score = 0.5
    verdict = "include"
    reason = ""
    raw_response: dict[str, Any] = {}
    confidence = 0.0
    trait_scores: dict[str, dict[str, Any]] = {}

    async with semaphore:
        attempt = 0
        while True:
            try:
                raw_response = await call_chat_completion(
                    client,
                    model,
                    system_prompt,
                    user_prompt,
                    reasoning_effort,
                    prompt_cache_key=prompt_cache_key,
                )
                score, verdict, reason, confidence, trait_scores = parse_verdict(raw_response, traits)
                error = None
                break
            except APIStatusError as e:
                status_code = int(getattr(e, "status_code", 0) or 0)
                if (status_code in (408, 429) or status_code >= 500) and attempt < max_retries:
                    await asyncio.sleep(_retry_delay_seconds(attempt, e))
                    attempt += 1
                    continue
                error = f"http {status_code}: {e.message}"
                break
            except (APIConnectionError, APITimeoutError, TimeoutError, asyncio.TimeoutError) as e:
                if attempt < max_retries:
                    await asyncio.sleep(_retry_delay_seconds(attempt, e))
                    attempt += 1
                    continue
                error = f"network: {e}"
                break
            except Exception as e:  # noqa: BLE001
                error = f"{type(e).__name__}: {e}"
                break

    if error is not None and not reason:
        reason = f"Error during scoring: {error}"

    elapsed_ms = int((time.monotonic() - started) * 1000)
    return RerankResult(
        id=item.id,
        score=score,
        verdict=verdict,
        reason=reason,
        model=model,
        elapsed_ms=elapsed_ms,
        input=item.payload,
        confidence=confidence,
        trait_scores=trait_scores,
        prompt_tokens_estimate=prompt_tokens_estimate,
        error=error,
        prompt=user_prompt if include_prompt else None,
    )


async def rerank_all(
    items: list[RerankItem],
    *,
    query: str,
    traits: list[dict[str, str]],
    api_base: str | None,
    api_key: str,
    model: str,
    reasoning_effort: str | None,
    system_prompt: str,
    concurrency: int,
    timeout: int,
    max_retries: int,
    include_prompt: bool,
    disable_recency_penalty: bool = False,
    seniority_bands: list[Any] | None = None,
) -> list[RerankResult]:
    worker_count = max(1, min(concurrency, len(items) or 1, 400))
    use_http2 = not (api_base and api_base.startswith("http://127.0.0.1"))
    semaphore = asyncio.Semaphore(worker_count)
    client = make_async_openai_client(
        api_key,
        api_base,
        timeout=timeout,
        max_retries=0,
        http2=use_http2,
        max_connections=max(worker_count, 64),
    )
    seniority_key = format_seniority_bands_line(seniority_bands)
    cache_key = "rerank_" + hashlib.sha256(
        f"{model}:{reasoning_effort or ''}:{query}:{seniority_key}:{format_traits_block(traits)}:{hashlib.sha256(system_prompt.encode('utf-8')).hexdigest()[:12]}".encode("utf-8")
    ).hexdigest()[:24]

    async def _score_one(item: RerankItem) -> RerankResult:
        return await rerank_one(
            item,
            query=query,
            traits=traits,
            client=client,
            model=model,
            reasoning_effort=reasoning_effort,
            system_prompt=system_prompt,
            semaphore=semaphore,
            max_retries=max_retries,
            include_prompt=include_prompt,
            disable_recency_penalty=disable_recency_penalty,
            seniority_bands=seniority_bands,
            prompt_cache_key=cache_key,
        )

    try:
        if not items:
            return []
        # Warm automatic prefix cache with candidate #0 before fanning out larger pools (> 10).
        if len(items) > 10:
            first = await _score_one(items[0])
            rest = await asyncio.gather(*(_score_one(item) for item in items[1:]))
            return [first, *rest]
        return list(await asyncio.gather(*(_score_one(item) for item in items)))
    finally:
        await client.close()


def resolve_rerank_mode(args: argparse.Namespace) -> str:
    if args.jd_file:
        return "jd"
    return "chat"


# ---------------------------------------------------------------------------
# State helpers / I/O
# ---------------------------------------------------------------------------


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")



def estimate_rerank_seconds(item_count: int, concurrency: int) -> int:
    """Return a conservative user-facing runtime estimate for LLM reranking."""
    if item_count <= 0:
        return 0
    concurrency = max(1, concurrency)
    waves = (item_count + concurrency - 1) // concurrency
    return waves * DEFAULT_SECONDS_PER_WAVE

def rerank_status_note(estimate_seconds: int) -> str:
    if estimate_seconds >= 120:
        return "LLM filtering+reranking can take 2-3 minutes; do not cancel while this step is running"
    return "async fan-out is running; small runs should complete quickly"

def append_event(state_path: Path, event: dict[str, Any]) -> None:
    event_path = state_path.with_suffix(state_path.suffix + ".events.jsonl")
    event_path.parent.mkdir(parents=True, exist_ok=True)
    with event_path.open("a") as handle:
        handle.write(json.dumps(event, sort_keys=True) + "\n")


def step_output(state: dict[str, Any], step_id: str) -> dict[str, Any]:
    for step in reversed(state.get("steps", [])):
        if step.get("id") == step_id:
            return step.get("output", {}) or {}
    return {}


def latest_step(state: dict[str, Any], step_id: str) -> dict[str, Any] | None:
    for step in reversed(state.get("steps", [])):
        if isinstance(step, dict) and step.get("id") == step_id:
            return step
    return None


def state_frontier_ids(state: dict[str, Any]) -> list[str]:
    # The newest frontier is authoritative, including an empty one: a retried
    # filter is appended after the prior rerank, and a --force rerun appends a
    # fresh hydrate (the whole frontier on the Luna screen path, which has no filter).
    for step in reversed(state.get("steps", [])):
        output = step.get("output", {}) if isinstance(step, dict) else {}
        key = ({"llm_rerank_candidates": "ranked_candidate_ids",
                "llm_filter_candidates": "passed_candidate_ids",
                "hydrate_people": "profile_ids"}.get(step.get("id"))
               if isinstance(step, dict) else None)
        ids = output.get(key) if key else None
        if isinstance(ids, list):
            return list(dict.fromkeys(str(pid) for pid in ids if pid))
    for step_id, key in [
        ("merge_candidate_frontier", "frontier_candidate_ids"),
        ("execute_role_search", "candidate_ids"),
        ("execute_search_slice", "candidate_ids"),
        ("direct_execute", "person_ids"),
    ]:
        ids = step_output(state, step_id).get(key) or []
        if ids:
            return list(dict.fromkeys(str(pid) for pid in ids if pid))
    hydrate = step_output(state, "hydrate_people")
    ids = hydrate.get("profile_ids") or []
    if ids:
        return list(dict.fromkeys(str(pid) for pid in ids if pid))
    return list(dict.fromkeys(str(p["person_id"]) for p in hydrate.get("profiles", []) or [] if p.get("person_id")))


def valid_empty_filtered_state(state: dict[str, Any]) -> bool:
    """Return true only for an explicit completed zero-result filter frontier."""
    filter_step = latest_step(state, "llm_filter_candidates")
    hydrate_step = latest_step(state, "hydrate_people")
    if not filter_step or filter_step.get("status") != "completed":
        return False
    if not hydrate_step or hydrate_step.get("status") != "completed":
        return False
    filter_output = filter_step.get("output")
    hydrate_output = hydrate_step.get("output")
    if not isinstance(filter_output, dict) or not isinstance(hydrate_output, dict):
        return False
    passed_ids = filter_output.get("passed_candidate_ids")
    passed_count = filter_output.get("passed_count")
    if not isinstance(passed_ids, list) or passed_ids or passed_count != 0:
        return False
    # A completed hydrate handoff must still be present. This keeps a missing
    # or malformed state from being mistaken for a legitimate empty search.
    return bool(
        hydrate_output.get("profiles_path")
        or isinstance(hydrate_output.get("profiles"), list)
    )


def state_hydrated_profiles(state: dict[str, Any], *, llm_handoff: bool) -> dict[str, dict[str, Any]]:
    hydrate = step_output(state, "hydrate_people")
    path_key = "llm_profiles_path" if llm_handoff else "profiles_path"
    profiles_path = hydrate.get(path_key) or hydrate.get("profiles_path")
    rows = load_items(str(profiles_path)) if profiles_path else [RerankItem(position=i, payload=profile) for i, profile in enumerate(hydrate.get("profiles", []) or [])]
    out: dict[str, dict[str, Any]] = {}
    for item in rows:
        profile = item.payload
        if isinstance(profile, dict) and profile.get("person_id"):
            out[str(profile["person_id"])] = profile
    return out


def state_traits(state: dict[str, Any]) -> list[dict[str, str]]:
    """Get structured traits from the trait generator in expand_search_request.

    Returns list of {"value": ..., "temporal": ..., "meaning": ...} dicts
    directly from the trait generator output. No string conversion.
    """
    expand = step_output(state, "expand_search_request") or step_output(state, "expand")
    generated = expand.get("traits") or []
    traits = []
    for t in generated:
        # A hard trait is a filter every candidate already passed: nothing for the judge to score.
        if isinstance(t, dict) and t.get("value") and t.get("hard") is not True:
            traits.append({
                "value": t["value"],
                "temporal": t.get("temporal", "all"),
                "meaning": t.get("meaning", "general"),
            })
    if not traits:
        # Fallback: wrap query as a single trait
        query = state.get("query") or "Relevant to the original query"
        traits = [{"value": query, "temporal": "all", "meaning": "general"}]
    return traits


def format_traits_block(traits: list[dict[str, str]]) -> str:
    """Format structured traits for the reranker prompt.

    Matches the app's format: 1. "value" (scope: temporal, type: meaning)
    """
    if not traits:
        return "(none specified)"
    lines = []
    for i, t in enumerate(traits, 1):
        lines.append(f'{i}. "{t["value"]}" (scope: {t["temporal"]}, type: {t["meaning"]})')
    return "\n".join(lines)


def trait_values(traits: list[dict[str, str]]) -> list[str]:
    """Extract just the value strings from structured traits."""
    return [t["value"] for t in traits]


def artifact_dir(state_path: Path, state: dict[str, Any]) -> Path:
    existing = state.get("artifacts") or {}
    if existing.get("artifact_dir"):
        return Path(str(existing["artifact_dir"]))
    return state_path.parent / "artifacts" / str(state.get("task_id") or state_path.stem)


def compact_llm_profile(profile: dict[str, Any]) -> dict[str, Any]:
    positions = profile.get("positions") or []
    matched = set(profile.get("matched_position_indexes") or [])
    selected = []
    for idx, pos in enumerate(positions):
        if isinstance(pos, dict) and (pos.get("is_current") or idx in matched):
            selected.append(pos)
    if not selected and positions:
        selected = [positions[0]]
    out = dict(profile)
    out["positions"] = selected
    return out


def load_items_from_state(state_path: Path, *, max_candidates: Optional[int] = None) -> tuple[dict[str, Any], list[RerankItem]]:
    state = read_json(state_path)
    ids = state_frontier_ids(state)
    # Rerank needs the full hydrated profile. LLM filtering may use the compact
    # handoff, but reranking should see all profile evidence for final ordering.
    profiles = state_hydrated_profiles(state, llm_handoff=False)
    items: list[RerankItem] = []
    for pid in ids:
        profile = profiles.get(pid)
        if not profile:
            continue
        items.append(RerankItem(position=len(items), payload=profile))
        if max_candidates and len(items) >= max_candidates:
            break
    return state, items


def load_items(path: str) -> list[RerankItem]:
    if path == "-":
        data = sys.stdin.read()
    else:
        path_obj = Path(path)
        if path_obj.suffix == ".gz":
            with gzip.open(path_obj, "rt") as handle:
                data = handle.read()
        else:
            data = path_obj.read_text()
    items: list[RerankItem] = []
    for i, line in enumerate(data.splitlines()):
        line = line.strip()
        if not line:
            continue
        payload = json.loads(line)
        if not isinstance(payload, dict):
            raise ValueError(f"input line {i} is not a JSON object: {line[:80]}")
        items.append(RerankItem(position=i, payload=payload))
    return items


def write_results(results: list[RerankResult], path: str) -> None:
    lines = [json.dumps(r.to_dict(), sort_keys=True) for r in results]
    body = "\n".join(lines) + ("\n" if lines else "")
    if path == "-":
        sys.stdout.write(body)
    else:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(body)


QUERY_RESULTS_V2_FIELDS = [
    "conversation_id",
    "query",
    "person_id",
    "result_index",
    "matched_position_indexes",
    "final_score",
    "trait_scores",
    "overall_reasoning",
    "pre_rerank_score",
    "tags",
    "vertical_sources",
    "created_at",
]


def build_query_result_rows(
    results: list[RerankResult],
    *,
    state: dict[str, Any],
    query: str,
    created_at: str,
    jd: bool = False,
) -> list[dict[str, Any]]:
    """Return rows shaped exactly like network-search-api QueryResultV2.to_full_dict()."""
    conversation_id = str(state.get("conversation_id") or state.get("task_id") or "")
    if jd:
        ordered = sorted(results, key=lambda r: r.score, reverse=True)
    else:
        layer1_scores = step_output(state, "llm_filter_candidates").get("passed_filter_scores") or {}
        ordered = sort_rerank_items(
            results,
            get_final_score=lambda r: r.score,
            get_person_id=lambda r: r.id,
            get_original_score=lambda r: float((r.input or {}).get("base_score") or (r.input or {}).get("score") or 0.0),
            layer1_scores=layer1_scores if isinstance(layer1_scores, dict) else None,
        )
    rows: list[dict[str, Any]] = []
    for index, result in enumerate(ordered):
        profile = result.input or {}
        final_score = result.score if jd else quantize_trait_score_safe(result.score)
        per_trait = result.trait_scores if jd else result.trait_scores or {"overall": final_score}
        trait_scores = {}
        for trait, value in per_trait.items():
            norm_trait = normalize_trait_score(
                value,
                fallback_score=final_score,
                fallback_reason=result.reason,
                fallback_confidence=result.confidence,
            )
            if not jd:
                norm_trait["score"] = quantize_trait_score_safe(norm_trait["score"])
            trait_scores[trait] = norm_trait
        rows.append({
            "conversation_id": conversation_id,
            "query": query,
            "person_id": result.id,
            "result_index": index,
            "matched_position_indexes": profile.get("matched_position_indexes") or [],
            "final_score": final_score,
            "trait_scores": trait_scores,
            "overall_reasoning": result.reason,
            "pre_rerank_score": profile.get("base_score") or profile.get("score"),
            "tags": profile.get("tags"),
            "vertical_sources": profile.get("vertical_sources"),
            "created_at": created_at,
        })
    return rows


def write_query_results_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=QUERY_RESULTS_V2_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({
                key: json.dumps(row.get(key), sort_keys=True) if isinstance(row.get(key), (dict, list)) else row.get(key)
                for key in QUERY_RESULTS_V2_FIELDS
            })


def record_state_step(state_path: Path, state: dict[str, Any], output: dict[str, Any], elapsed_ms: int) -> None:
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    state.setdefault("steps", []).append({
        "id": "llm_rerank_candidates",
        "status": "completed",
        "recorded_at": now,
        "elapsed_ms": elapsed_ms,
        "output": output,
    })
    state["updated_at"] = now
    write_json(state_path, state)
    append_event(state_path, {
        "event": "record_step",
        "task_id": state.get("task_id"),
        "state": str(state_path),
        "step_id": "llm_rerank_candidates",
        "status": "completed",
        "timestamp": now,
        "ranked_count": output.get("ranked_count"),
    })


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


async def _clean_capability_jd(*, jd: str, title: str, company_name: str,
                               evaluation_query: str, output_dir: Path,
                               api_key: str | None) -> str:
    cleaned_jd = await asyncio.to_thread(
        jd_cleaner.clean_job_description,
        jd=jd, title=title, company_name=company_name,
        output_dir=output_dir, api_key=api_key,
    )
    if evaluation_query:
        cleaned_jd += f"\nUser-reviewed criteria:\n{evaluation_query}"
    return cleaned_jd


async def _rerank_with_terra(items: list[RerankItem], *, jd: str, title: str,
                             company_name: str, evaluation_query: str, as_of: str,
                             output_dir: Path, cleaner_output_dir: Path,
                             api_key: str, concurrency: int,
                             ) -> tuple[list[RerankResult], dict[str, Any]]:
    cleaned_jd = await _clean_capability_jd(
        jd=jd, title=title, company_name=company_name, evaluation_query=evaluation_query,
        output_dir=cleaner_output_dir, api_key=api_key)
    scores = await terra.score_candidates(
        jd=cleaned_jd, profiles={item.id: item.payload for item in items},
        output_dir=output_dir, as_of=as_of, api_key=api_key, concurrency=concurrency)
    by_id = {row["id"]: row for row in scores["scores"]}
    results = [RerankResult(
        id=item.id, score=by_id[item.id]["score"] / 5,
        verdict="pass" if by_id[item.id]["score"] >= 3 else "fail",
        reason=by_id[item.id]["evidence"], model=models.JD_CAPABILITY,
        elapsed_ms=0, input=item.payload,
    ) for item in items]
    return results, scores


async def _rerank_with_luna(items: list[RerankItem], *, jd: str, title: str,
                            company_name: str, evaluation_query: str, as_of: str,
                            output_dir: Path, cleaner_output_dir: Path, api_key: str | None,
                            ) -> tuple[list[RerankResult], dict[str, Any]]:
    cleaned_jd = await _clean_capability_jd(
        jd=jd, title=title, company_name=company_name, evaluation_query=evaluation_query,
        output_dir=cleaner_output_dir, api_key=api_key)
    scores = await luna_screen.score_candidates(
        jd=cleaned_jd, profiles={item.id: item.payload for item in items},
        output_dir=output_dir, as_of=as_of)
    by_id = {row["id"]: row for row in scores["scores"]}
    results = [RerankResult(
        id=item.id, score=by_id[item.id]["score"],
        verdict="pass" if by_id[item.id]["passed"] else "fail",
        reason=by_id[item.id]["evidence"], model=models.SEARCH_JD_SCREEN,
        elapsed_ms=0, input=item.payload,
    ) for item in items]
    return results, scores


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Async fan-out LLM rerank over a JSONL of candidates."
    )
    parser.add_argument("--in", dest="in_path", help="JSONL path or '-' for stdin")
    parser.add_argument("--state", help="Powerpacks task-state path; reads full hydrate_people profiles_path and writes rerank artifacts")
    parser.add_argument("--out", dest="out_path", default="-", help="JSONL path or '-' for stdout")
    parser.add_argument("--query", help="Search query (prompt context); defaults to state.query in --state mode")
    parser.add_argument("--jd-file", help="JD for capability ranking instead of trait reranking")
    parser.add_argument("--capability-judge", choices=("terra", "luna"),
                        help="JD judge: luna (default with --jd-file) screens on the Decisions API; "
                             "terra rates each candidate with a written reason")
    parser.add_argument("--job-title", default="")
    parser.add_argument("--job-company", default="")
    parser.add_argument("--jd-cleaner-output-dir",
                        help="Shared exact-request JD cleaner cache; defaults beside rerank artifacts")
    parser.add_argument("--traits", action="append", default=[], help="Expected trait string (repeatable, wrapped to structured dict at parse time)")
    parser.add_argument("--evaluation-query",
                        help="Canonical query/brief used only for evaluation; retrieval remains state.query")
    parser.add_argument("--evaluation-traits-json",
                        help="Canonical traits as JSON, @file, or JSON file path")
    parser.add_argument("--system-file",
                        help="Reviewed rerank system prompt; the exact prompt is snapshotted and hashed")
    parser.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY)
    parser.add_argument("--model", default=models.SEARCH_RERANK)
    parser.add_argument("--reasoning-effort", default=models.SEARCH_RERANK_EFFORT)
    parser.add_argument("--api-base", default=DEFAULT_API_BASE)
    parser.add_argument("--api-key", default=os.environ.get("OPENAI_API_KEY"))
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--max-retries", type=int, default=3)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--include-prompt", action="store_true")
    parser.add_argument("--current-and-matched-only", action="store_true", help="Deprecated no-op in --state mode; rerank always reads full profiles_path")
    parser.add_argument("--include-all-positions", action="store_true", help="Deprecated no-op in --state mode; rerank always reads full profiles_path")
    parser.add_argument("--max-candidates", type=int)
    parser.add_argument("--write-state", action="store_true")
    parser.add_argument("--dump-debug", action="store_true", help="Write raw rerank JSONL for debugging")
    args = parser.parse_args()
    if args.capability_judge == "luna" and not args.jd_file:
        parser.error("--capability-judge luna requires --jd-file")
    if args.jd_file and args.capability_judge is None:
        args.capability_judge = capability_contract.DEFAULT_JUDGE
    judge = luna_screen if args.capability_judge == "luna" else terra
    if args.jd_file and args.system_file:
        parser.error("--jd-file uses the selected judge's reviewed prompt, not --system-file")

    # Normalize explicit canonical traits before falling back to legacy repeated strings/state.
    try:
        evaluation_traits = parse_evaluation_traits(args.evaluation_traits_json)
        if evaluation_traits:
            args.traits = evaluation_traits
        elif args.traits and isinstance(args.traits[0], str):
            args.traits = [{"value": t, "temporal": "all", "meaning": "general"} for t in args.traits]
        system_prompt, system_sha256 = load_system_prompt(args.system_file)
        if args.jd_file:
            as_of = time.strftime("%Y-%m-%d")
            raw_jd = Path(args.jd_file).read_text(encoding="utf-8")
            capability_request_sha256 = capability_contract.request_sha256(
                jd=raw_jd, title=args.job_title, company_name=args.job_company,
                evaluation_query=args.evaluation_query or "", judge=args.capability_judge)
            args.model = (models.SEARCH_JD_SCREEN if args.capability_judge == "luna" else models.JD_CAPABILITY)
            args.reasoning_effort = "none" if args.capability_judge == "luna" else models.JD_CAPABILITY_EFFORT
            args.concurrency = min(args.concurrency, 32)
            system_prompt = terra.system_prompt(as_of)
            if args.capability_judge == "luna":
                system_prompt = json.dumps(capability_contract.prompt_spec(
                    judge="luna", as_of=as_of), ensure_ascii=False, sort_keys=True)
            system_sha256 = hashlib.sha256(system_prompt.encode()).hexdigest()
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if not args.in_path and not args.state:
        print("error: --in or --state required", file=sys.stderr)
        return 2

    state: Optional[dict[str, Any]] = None
    state_path: Optional[Path] = Path(args.state) if args.state else None
    try:
        if state_path:
            state, items = load_items_from_state(
                state_path,
                max_candidates=args.max_candidates,
            )
            retrieval_query = state.get("query") or ""
            if not args.query:
                args.query = retrieval_query
            if not args.traits:
                args.traits = state_traits(state)
        else:
            items = load_items(args.in_path)
            retrieval_query = args.query or ""
            if args.max_candidates:
                items = items[: args.max_candidates]
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    evaluation_query = args.evaluation_query or args.query
    if not evaluation_query:
        print("error: --query required unless --state has query", file=sys.stderr)
        return 2

    empty_filtered_state = bool(
        state_path is not None
        and state is not None
        and valid_empty_filtered_state(state)
    )
    if not items and not empty_filtered_state:
        print("error: no input items", file=sys.stderr)
        return 2

    estimate_seconds = estimate_rerank_seconds(len(items), args.concurrency)
    ce_result = None
    rerank_mode = resolve_rerank_mode(args)
    role_filters = (
        (step_output(state, "expand_search_request").get("role_search_filters") or {})
        if isinstance(state, dict)
        else {}
    )
    seniority_bands = role_filters.get("seniority_bands") or None
    disable_recency = should_disable_recency_penalty(
        args.traits,
        is_current_role=role_filters.get("is_current_role") if role_filters else True,
        is_current_company=role_filters.get("is_current_company") if role_filters else None,
        position_after_date=role_filters.get("position_after_date") if role_filters else None,
        position_before_date=role_filters.get("position_before_date") if role_filters else None,
    )

    saved_prompt_text = system_prompt
    saved_prompt_sha256 = system_sha256

    if args.dry_run:
        if args.jd_file:
            request = jd_cleaner.build_request(
                jd=raw_jd.strip(), title=" ".join(args.job_title.split()) or "Not stated",
                company_name=" ".join(args.job_company.split()) or "Not stated")
            sys.stderr.write(
                f"--- structured JD request ---\n{json.dumps(request, ensure_ascii=False)}\n\n")
            sys.stderr.write("Capability prompts are built from the cached structured output.\n")
        else:
            for item in items:
                prompt = build_user_prompt(
                    evaluation_query,
                    args.traits,
                    item,
                    profile_format="auto",
                    disable_recency_penalty=disable_recency,
                    seniority_bands=seniority_bands,
                )
                sys.stderr.write(f"--- {item.id} ---\n{prompt}\n\n")
        sys.stderr.write(
            f"rerank: dry-run items={len(items)} "
            f"concurrency={args.concurrency} "
            f"estimated={estimate_seconds}s profile_scope=full mode={rerank_mode} model={args.model}\n"
        )
        return 0

    started = time.monotonic()
    if items and args.jd_file:
        if not args.api_key:
            print("error: --api-key or OPENAI_API_KEY required", file=sys.stderr)
            return 2
        output_dir = (artifact_dir(state_path, state) if state_path else Path(args.out_path).resolve().parent)
        cleaner_output_dir = (Path(args.jd_cleaner_output_dir) if args.jd_cleaner_output_dir
                              else output_dir / "structured-jd")
        if args.capability_judge == "luna":
            results, ce_result = asyncio.run(_rerank_with_luna(
                items, jd=raw_jd, title=args.job_title, company_name=args.job_company,
                evaluation_query=args.evaluation_query or "", as_of=as_of,
                output_dir=output_dir / "luna-capability", cleaner_output_dir=cleaner_output_dir,
                api_key=args.api_key))
        else:
            results, ce_result = asyncio.run(_rerank_with_terra(
                items, jd=raw_jd, title=args.job_title, company_name=args.job_company,
                evaluation_query=args.evaluation_query or "", as_of=as_of,
                output_dir=output_dir / "terra-capability", cleaner_output_dir=cleaner_output_dir,
                api_key=args.api_key, concurrency=args.concurrency))
    elif items:
        if not args.api_key:
            print("error: --api-key or OPENAI_API_KEY required", file=sys.stderr)
            return 2
        sys.stderr.write(
            f"rerank: starting items={len(items)} concurrency={args.concurrency} "
            f"estimated={estimate_seconds}s note={rerank_status_note(estimate_seconds)}\n"
        )
        results = asyncio.run(
            rerank_all(
                items,
                query=evaluation_query,
                traits=args.traits,
                api_base=args.api_base,
                api_key=args.api_key,
                model=args.model,
                reasoning_effort=args.reasoning_effort,
                system_prompt=system_prompt,
                concurrency=args.concurrency,
                timeout=args.timeout,
                max_retries=args.max_retries,
                include_prompt=args.include_prompt,
                disable_recency_penalty=disable_recency,
                seniority_bands=seniority_bands,
            )
        )
    else:
        results = []
        if args.jd_file:
            ce_result = {"status": "empty", "model": (models.SEARCH_JD_SCREEN if args.capability_judge == "luna" else models.JD_CAPABILITY), "score_type": judge.SCORE_TYPE,
                         "scores": []}
    elapsed = time.monotonic() - started
    elapsed_ms = int(elapsed * 1000)
    token_usage_estimate = summarize_token_counts(
        [result.prompt_tokens_estimate for result in results],
        model=args.model,
        elapsed_ms=elapsed_ms,
    )

    ok = sum(1 for r in results if r.error is None)
    failed = len(results) - ok

    artifacts: dict[str, Any] = {}
    if state_path and state is not None:
        out_dir = artifact_dir(state_path, state) / "llm_rerank_candidates"
        csv_path = out_dir / "query_results.csv"
        raw_jsonl_path = out_dir / "raw_rerank_results.jsonl"
        prompt_path = out_dir / f"system_prompt.{saved_prompt_sha256[:12]}.txt"
        prompt_path.parent.mkdir(parents=True, exist_ok=True)
        prompt_path.write_text(saved_prompt_text, encoding="utf-8")
        created_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        query_result_rows = build_query_result_rows(
            results,
            state=state,
            query=retrieval_query,
            created_at=created_at,
            jd=bool(args.jd_file),
        )
        write_query_results_csv(csv_path, query_result_rows)
        if args.dump_debug:
            write_results(results, str(raw_jsonl_path))
        ordered_ids = [row["person_id"] for row in query_result_rows]
        artifacts = {
            "query_results_csv": str(csv_path),
            "system_prompt": str(prompt_path),
        }
        if args.dump_debug:
            artifacts["raw_rerank_results_jsonl"] = str(raw_jsonl_path)
        output = {
            "model": args.model,
            "rerank_mode": rerank_mode,
            "reasoning_effort": args.reasoning_effort if models.takes_reasoning_effort(args.model) else None,
            "retrieval_query": retrieval_query,
            "evaluation_query": evaluation_query,
            "evaluation_traits": args.traits,
            "system_prompt_sha256": saved_prompt_sha256,
            "concurrency": args.concurrency,
            "estimated_seconds": estimate_seconds,
            "ranked_count": len(results),
            "errors": failed,
            "ranked_candidate_ids": ordered_ids,
            "profile_scope": "full",
            "token_usage_estimate": token_usage_estimate,
            "artifacts": artifacts,
        }
        if ce_result is not None:
            output["cross_encoder"] = ce_result
        if args.jd_file:
            output["capability_request_sha256"] = capability_request_sha256
        if args.write_state:
            record_state_step(state_path, state, output, elapsed_ms)
        print(json.dumps(output, indent=2, sort_keys=True))
    else:
        write_results(results, args.out_path)

    sys.stderr.write(
        f"rerank: items={len(results)} concurrency={args.concurrency} "
        f"ok={ok} failed={failed} elapsed={elapsed:.2f}s estimated={estimate_seconds}s\n"
    )
    return 0 if ok or not results else 1


if __name__ == "__main__":
    raise SystemExit(main())
