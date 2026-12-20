#!/usr/bin/env python3
"""Conservative LLM filter for hydrated Powerpacks search candidates."""

from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Any

from openai import AsyncOpenAI


PRIMITIVES_DIR = Path(__file__).resolve().parents[1]
LIB_DIR = PRIMITIVES_DIR / "lib"
SHARED_DIR = PRIMITIVES_DIR / "shared"
LOCAL_DIR = PRIMITIVES_DIR / "local"
for _path in [LIB_DIR, SHARED_DIR, LOCAL_DIR, PRIMITIVES_DIR.parents[2]]:
    sys.path.insert(0, str(_path))

from powerpacks_contracts import validate_hydrated_profile  # noqa: E402
from token_accounting import count_chat_prompt_tokens, summarize_token_counts  # noqa: E402
from packs.shared import models  # noqa: E402
from packs.search.core.decisions_rerank import (  # noqa: E402
    DEFAULT_FILTER_MAX_KEEP,
    DEFAULT_FILTER_THRESHOLD,
    build_filter_decision_request,
    build_filter_prefix,
    compact_xml_for_filter,
    normalize_trait_specs,
    parse_filter_decision,
    render_profile_xml,
    should_prune_profile_to_current,
)
from packs.search.core.role_exclusion import filter_candidates_layer0  # noqa: E402
from openai_client import append_usage_row, make_async_openai_client  # noqa: E402


RESULT_FILTER_BATCH_SYSTEM_PROMPT = """You are a fast pre-screener filtering search results.

Given a search query, expected traits, and multiple candidate profiles, determine which should be reviewed further.

=== FILTERING CONSEQUENCES ===

Your filtering decisions directly impact candidate quality. Mistakes waste time and money:

FALSE NEGATIVES (filtering out good candidates, score <0.3 when they match):
- Qualified people miss opportunities they deserve
- We lose placements to competitors who found them
- Revenue loss, client disappointment
- Filters producing >10% false negatives are replaced

FALSE POSITIVES are less costly at this stage (reranking will catch them), but excessive false positives (>40%) waste downstream compute and will trigger replacement.

When uncertain, INCLUDE the candidate (score 0.4-0.5). It's better to pass a borderline case to reranking than to incorrectly filter someone out.

=== SCORING GUIDE ===

- 0.9-1.0: Clearly matches query/traits - definitely review
- 0.6-0.8: Likely matches, worth reviewing
- 0.4-0.5: Uncertain, borderline - INCLUDE these
- 0.1-0.3: Probably doesn't match - needs clear evidence of mismatch
- 0.0: Clearly doesn't match query/traits at all

Be FAST and DECISIVE. When in doubt, lean towards including (higher score).

For each candidate, output their ID, score (0.0-1.0), and brief reasoning (max 20 words)."""


RESULT_FILTER_BATCH_HUMAN_PROMPT = """Query: {query}

Expected Traits:
{traits_list}

Candidates to filter:
{candidates_profiles}

Score each candidate for relevance."""


DEFAULT_API_BASE = None  # openai_client resolves it from the environment
DEFAULT_THRESHOLD = 0.3
DEFAULT_BATCH_SIZE = 2
DEFAULT_CONCURRENCY = int(
    os.getenv(
        "POWERPACKS_LLM_FILTER_CONCURRENCY",
        os.getenv("SEARCH_V2_LLM_FILTER_MAX_CONCURRENT", "1000"),
    )
)


def load_system_prompt(path: str | None) -> tuple[str, str]:
    prompt = Path(path).read_text(encoding="utf-8") if path else RESULT_FILTER_BATCH_SYSTEM_PROMPT
    if not prompt.strip():
        raise ValueError("filter system prompt must not be empty")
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


def format_evaluation_traits(traits: list[dict[str, str]]) -> str:
    return "\n".join(
        f'- {trait["value"]} (scope: {trait["temporal"]}, type: {trait["meaning"]})'
        for trait in traits
    )


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise RuntimeError(f"{path}:{line_number}: invalid JSONL") from exc
            if not isinstance(row, dict):
                raise RuntimeError(f"{path}:{line_number}: expected object")
            rows.append(row)
    return rows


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


def frontier_ids(state: dict[str, Any]) -> list[str]:
    merge = step_output(state, "merge_candidate_frontier")
    ids = merge.get("frontier_candidate_ids") or []
    if ids:
        return list(dict.fromkeys(str(pid) for pid in ids if pid))

    direct = step_output(state, "direct_execute")
    ids = direct.get("person_ids") or direct.get("candidate_ids") or []
    if ids:
        return list(dict.fromkeys(str(pid) for pid in ids if pid))

    hydrate = step_output(state, "hydrate_people")
    ids = hydrate.get("profile_ids") or []
    if ids:
        return list(dict.fromkeys(str(pid) for pid in ids if pid))
    return list(dict.fromkeys(str(p["person_id"]) for p in hydrate.get("profiles", []) or [] if p.get("person_id")))


def hydrated_profiles(state: dict[str, Any], *, llm_handoff: bool) -> dict[str, dict[str, Any]]:
    hydrate = step_output(state, "hydrate_people")
    path_key = "llm_profiles_path" if llm_handoff else "profiles_path"
    profiles_path = hydrate.get(path_key) or hydrate.get("profiles_path")
    rows = read_jsonl(Path(str(profiles_path))) if profiles_path else hydrate.get("profiles", []) or []
    profiles: dict[str, dict[str, Any]] = {}
    validation_errors: list[str] = []
    for profile in rows:
        if not isinstance(profile, dict):
            validation_errors.append("hydrated profile must be an object")
            continue
        errors = validate_hydrated_profile(profile)
        if errors:
            validation_errors.extend(f"{profile.get('person_id') or '<unknown>'}: {error}" for error in errors)
        person_id = profile.get("person_id")
        if person_id:
            profiles[str(person_id)] = profile
    if validation_errors:
        sample = "; ".join(validation_errors[:10])
        raise RuntimeError(f"hydrate_people output does not match hydrated profile contract: {sample}")
    return profiles


def artifact_dir(state_path: Path, state: dict[str, Any]) -> Path:
    existing = state.get("artifacts") or {}
    if existing.get("artifact_dir"):
        return Path(str(existing["artifact_dir"]))
    return state_path.parent / "artifacts" / str(state.get("task_id") or state_path.stem)


def batches(items: list[str], batch_size: int) -> list[list[str]]:
    return [items[i:i + batch_size] for i in range(0, len(items), batch_size)]


def role_filters_from_state(state: dict[str, Any]) -> dict[str, Any]:
    expand_request = step_output(state, "expand_search_request")
    if isinstance(expand_request.get("role_search_filters"), dict):
        return expand_request["role_search_filters"]
    expand = step_output(state, "expand")
    return expand if isinstance(expand, dict) else {}


def use_compact_profiles(
    args: argparse.Namespace,
    state: dict[str, Any],
    *,
    traits: list[dict[str, str]] | None = None,
) -> bool:
    if args.profile_scope == "current":
        return True
    if args.profile_scope == "all":
        return False
    if args.current_and_matched_only:
        return True
    role_filters = role_filters_from_state(state)
    effective_traits = traits if traits is not None else state_traits_list(state)
    return should_prune_profile_to_current(role_filters.get("is_current_role"), effective_traits)


def state_traits_list(state: dict[str, Any]) -> list[dict[str, str]]:
    """Extract soft structured traits from expand_search_request/expand when present.

    Hard traits (filters every candidate already passed) are excluded by normalize_trait_specs.
    """
    expand_step = step_output(state, "expand_search_request") or step_output(state, "expand")
    raw_traits = expand_step.get("traits") if isinstance(expand_step, dict) else None
    if not raw_traits:
        role_filters = role_filters_from_state(state)
        raw_traits = role_filters.get("traits") if isinstance(role_filters, dict) else None
    return normalize_trait_specs(raw_traits or [])


def trait_lines(state: dict[str, Any]) -> str:
    expand = role_filters_from_state(state)
    lines: list[str] = []
    role_query = expand.get("role_semantic_query")
    if role_query:
        lines.append(f"- Role search: {role_query}")
    for key in [
        "role_tracks",
        "seniority_bands",
        "cities",
        "metro_areas",
        "company_names",
        "company_semantic_queries",
        "sector_types",
        "entity_types",
        "years_experience_min",
        "years_experience_max",
        "age_min",
        "age_max",
    ]:
        value = expand.get(key)
        if value not in (None, [], ""):
            lines.append(f"- {key}: {value}")
    if lines:
        return "\n".join(lines)
    generated = state_traits_list(state)
    if generated:
        return format_evaluation_traits(generated)
    return "Based on the query"


def tag(name: str, value: Any, indent: str = "  ") -> str | None:
    if value in (None, "", [], {}):
        return None
    return f"{indent}<{name}>{escape(str(value))}</{name}>"


def profile_to_xml(profile: dict[str, Any], *, current_and_matched_only: bool = False) -> str:
    person_id = profile.get("person_id") or profile.get("id") or ""
    parts = [f"<person id='{escape(str(person_id))}'>"]
    for key in ["name", "headline", "location", "summary", "inferred_age", "years_of_experience"]:
        line = tag(key, profile.get(key))
        if line:
            parts.append(line)

    positions = profile.get("positions") or []
    if not positions and profile.get("current_positions"):
        positions = [
            {
                "position_title": p.get("title"),
                "company_name": p.get("company"),
                "is_current": True,
            }
            for p in profile.get("current_positions", [])
            if isinstance(p, dict)
        ]

    matched = set(profile.get("matched_position_indexes") or [])
    if current_and_matched_only:
        selected_positions = [
            (idx, pos) for idx, pos in enumerate(positions)
            if isinstance(pos, dict) and (pos.get("is_current") or idx in matched)
        ]
        if not selected_positions and positions:
            selected_positions = [(0, positions[0])]
    else:
        selected_positions = list(enumerate(positions[:20]))
    for idx, pos in selected_positions:
        if not isinstance(pos, dict):
            continue
        status = "current" if pos.get("is_current") else "past"
        if idx in matched:
            status += ", matched"
        parts.append("  <work>")
        title = pos.get("position_title") or pos.get("title")
        if title:
            parts.append(f"    <title>{escape(str(title))} ({status})</title>")
        for key in [
            "seniority_band",
            "role_track",
            "start_date",
            "end_date",
            "dense_text",
            "description",
            "company_name",
            "company_domain",
            "company_description",
            "company_sector_types",
            "company_entity_types",
            "company_stage",
            "company_headcount",
            "company_funding_total",
            "investor_names",
        ]:
            line = tag(key, pos.get(key), indent="    ")
            if line:
                parts.append(line)
        parts.append("  </work>")

    education = profile.get("education") or []
    if education:
        parts.append("  <education>")
        for edu in education[:5]:
            if not isinstance(edu, dict):
                continue
            edu_text = " | ".join(
                str(edu.get(key))
                for key in ["school_name", "degree", "field_of_study", "end_year"]
                if edu.get(key)
            )
            if edu_text:
                parts.append(f"    <school>{escape(edu_text)}</school>")
        parts.append("  </education>")

    skills = profile.get("tech_skills")
    line = tag("tech_skills", ", ".join(skills) if isinstance(skills, list) else skills)
    if line:
        parts.append(line)
    parts.append("</person>")
    return "\n".join(parts)


def response_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["candidates"],
        "properties": {
            "candidates": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["id", "score", "reason"],
                    "properties": {
                        "id": {"type": "string"},
                        "score": {"type": "number"},
                        "reason": {"type": "string"},
                    },
                },
            }
        },
    }


def openai_base_url(api_base: str) -> str:
    base = api_base.rstrip("/")
    return base if base.endswith("/v1") else f"{base}/v1"


async def call_openai(
    model: str,
    system_prompt: str,
    human_prompt: str,
    *,
    client: AsyncOpenAI,
    reasoning_effort: str | None = None,
) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": human_prompt},
        ],
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "candidate_filter_scores",
                "strict": True,
                "schema": response_schema(),
            },
        },
    }
    if models.takes_reasoning_effort(model):
        if reasoning_effort:
            kwargs["reasoning_effort"] = reasoning_effort
    else:
        kwargs["temperature"] = 0
    response = await client.chat.completions.create(**kwargs)
    content = response.choices[0].message.content or "{}"
    return json.loads(content)


async def score_batch(
    *,
    batch_idx: int,
    batch: list[str],
    profiles: dict[str, dict[str, Any]],
    compact_profiles: bool,
    query: str,
    traits: str,
    system_prompt: str,
    args: argparse.Namespace,
    client: AsyncOpenAI,
    semaphore: asyncio.Semaphore,
) -> tuple[int, dict[str, Any], dict[str, dict[str, Any]]]:
    async with semaphore:
        candidates_profiles = "\n\n".join(
            profile_to_xml(profiles[pid], current_and_matched_only=compact_profiles)
            for pid in batch
        )
        human_prompt = RESULT_FILTER_BATCH_HUMAN_PROMPT.format(
            query=query,
            traits_list=traits,
            candidates_profiles=candidates_profiles,
        )
        prompt_token_count = count_chat_prompt_tokens(
            args.model,
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": human_prompt},
            ],
        )
        prompt_row = {
            "batch_index": batch_idx,
            "candidate_ids": batch,
            "prompt": human_prompt,
            "prompt_tokens_estimate": prompt_token_count,
        }
        try:
            parsed = await call_openai(
                args.model,
                system_prompt,
                human_prompt,
                client=client,
                reasoning_effort=args.reasoning_effort,
            )
        except Exception:
            if args.on_error == "fail":
                raise
            parsed = {
                "candidates": [
                    {"id": pid, "score": 1.0, "reason": "Error during filtering"}
                    for pid in batch
                ]
            }

        batch_scores: dict[str, dict[str, Any]] = {}
        for item in parsed.get("candidates", []) or []:
            pid = str(item.get("id") or "")
            if not pid:
                continue
            try:
                score = float(item.get("score"))
            except (TypeError, ValueError):
                score = 1.0
            batch_scores[pid] = {
                "person_id": pid,
                "score": max(0.0, min(1.0, score)),
                "reason": str(item.get("reason") or "")[:240],
            }
        return batch_idx, prompt_row, batch_scores


async def score_batches(
    *,
    batch_ids: list[list[str]],
    profiles: dict[str, dict[str, Any]],
    compact_profiles: bool,
    query: str,
    traits: str,
    system_prompt: str,
    args: argparse.Namespace,
    worker_count: int,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    if not args.api_key:
        raise RuntimeError("OPENAI_API_KEY is required unless --dry-run is used")
    client = make_async_openai_client(args.api_key, args.api_base, timeout=args.timeout)
    semaphore = asyncio.Semaphore(worker_count)
    tasks = [
        asyncio.create_task(
            score_batch(
                batch_idx=batch_idx,
                batch=batch,
                profiles=profiles,
                compact_profiles=compact_profiles,
                query=query,
                traits=traits,
                system_prompt=system_prompt,
                args=args,
                client=client,
                semaphore=semaphore,
            )
        )
        for batch_idx, batch in enumerate(batch_ids)
    ]
    prompt_rows: list[dict[str, Any]] = []
    scores: dict[str, dict[str, Any]] = {}
    completed = 0
    total_batches = len(batch_ids)
    progress_step = max(1, total_batches // 10) if total_batches else 1
    try:
        for future in asyncio.as_completed(tasks):
            batch_idx, prompt_row, batch_scores = await future
            prompt_rows.append(prompt_row)
            scores.update(batch_scores)
            completed += 1
            if completed <= 5 or completed == total_batches or completed % progress_step == 0:
                sys.stderr.write(f"filter: completed {completed}/{total_batches} batches\n")
                sys.stderr.flush()
    finally:
        await client.close()
    prompt_rows.sort(key=lambda row: row["batch_index"])
    return prompt_rows, scores


def is_jd_state(state: dict[str, Any]) -> bool:
    """True when task state belongs to a Track C2 JD/capability search (must stay isolated from C1)."""
    if not isinstance(state, dict):
        return False
    if state.get("jd_file") or state.get("capability_judge"):
        return True
    if step_output(state, "clean_job_description"):
        return True
    expand = step_output(state, "expand_search_request")
    if isinstance(expand, dict) and (expand.get("jd_file") or expand.get("is_jd_search")):
        return True
    return False


def resolve_filter_mode(args: argparse.Namespace, state: dict[str, Any] | None = None) -> str:
    mode = getattr(args, "mode", "auto") or "auto"
    if mode in ("decisions", "chat"):
        return mode
    # Track C2 isolation: never auto-switch JD/capability searches to regular-search Decisions.
    if state is not None and is_jd_state(state):
        return "chat"
    if getattr(args, "system_file", None):
        return "chat"
    if args.model not in (models.SEARCH_FILTER, models.SEARCH_DECISIONS):
        return "chat"
    return "decisions"


async def score_decisions(
    *,
    candidate_ids: list[str],
    profiles: dict[str, dict[str, Any]],
    compact_profiles: bool,
    query: str,
    traits: list[dict[str, str]],
    shared_prefix: str,
    args: argparse.Namespace,
    worker_count: int,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, int]]:
    """Score candidates via HTTP/2 prompt-cached OpenAI /decisions (Climb C1 Layer 1)."""
    usage_totals = {"input_tokens": 0, "cached_tokens": 0, "cache_write_tokens": 0, "errors": 0, "refusals": 0}
    if not candidate_ids:
        return [], {}, usage_totals
    if not args.api_key:
        raise RuntimeError("OPENAI_API_KEY is required unless --dry-run is used")
    use_http2 = not (args.api_base and args.api_base.startswith("http://127.0.0.1"))
    client = make_async_openai_client(
        args.api_key,
        args.api_base,
        timeout=args.timeout,
        max_retries=2,
        http2=use_http2,
        max_connections=max(worker_count, 64),
    )
    semaphore = asyncio.Semaphore(worker_count)
    scores: dict[str, dict[str, Any]] = {}
    prompt_rows: list[dict[str, Any]] = []

    def _build_body(pid: str) -> tuple[dict[str, Any], str]:
        full_xml = render_profile_xml(
            profiles[pid],
            max_positions=10,
            current_and_matched_only=compact_profiles,
        )
        compact_xml = compact_xml_for_filter(full_xml, max_positions=5 if compact_profiles else 10)
        body = build_filter_decision_request(
            model=args.model,
            shared_prefix=shared_prefix,
            profile_text=compact_xml,
        )
        return body, compact_xml

    async def _ask_one(idx: int, pid: str) -> None:
        body, compact_xml = _build_body(pid)
        prompt_rows.append({
            "batch_index": idx,
            "candidate_ids": [pid],
            "prompt": compact_xml,
            "prompt_tokens_estimate": max(1, (len(shared_prefix) + len(compact_xml)) // 4),
        })
        async with semaphore:
            t0 = time.monotonic()
            try:
                resp = await client.post("/decisions", cast_to=object, body=body)
                latency_ms = int((time.monotonic() - t0) * 1000)
                usage = resp.get("usage") if isinstance(resp, dict) else {}
                in_tok = int((usage or {}).get("input_tokens") or 0)
                details = (usage or {}).get("input_tokens_details") or {}
                cached_tok = int(details.get("cached_tokens") or 0)
                write_tok = int(details.get("cache_write_tokens") or 0)
                usage_totals["input_tokens"] += in_tok
                usage_totals["cached_tokens"] += cached_tok
                usage_totals["cache_write_tokens"] += write_tok
                append_usage_row({
                    "ts": now_iso(),
                    "model": args.model,
                    "stage": os.environ.get("POWERPACKS_USAGE_STAGE", "llm_filter_decisions"),
                    "prompt_tokens": in_tok,
                    "cached_tokens": cached_tok,
                    "cache_write_tokens": write_tok,
                    "completion_tokens": 0,
                    "reasoning_tokens": 0,
                    "latency_ms": latency_ms,
                })
                dec = parse_filter_decision(resp if isinstance(resp, dict) else {})
                if dec.refused:
                    usage_totals["refusals"] += 1
                scores[pid] = {
                    "person_id": pid,
                    "score": dec.p_pass,
                    "expected_ordinal": dec.expected_ordinal,
                    "norm_score": dec.norm_score,
                    "is_fallback": dec.refused,
                    "reason": dec.reason[:240],
                }
            except Exception as exc:
                usage_totals["errors"] += 1
                if args.on_error == "fail":
                    raise
                scores[pid] = {
                    "person_id": pid,
                    "score": 1.0,
                    "is_fallback": True,
                    "reason": f"Decisions error ({type(exc).__name__}); passed conservatively",
                }

    try:
        if candidate_ids:
            # Warm explicit prompt cache with candidate #0 before fanning out remaining N-1
            await _ask_one(0, candidate_ids[0])
            if len(candidate_ids) > 1:
                await asyncio.gather(*(_ask_one(i, pid) for i, pid in enumerate(candidate_ids[1:], start=1)))
    finally:
        await client.close()

    prompt_rows.sort(key=lambda row: row["batch_index"])
    return prompt_rows, scores, usage_totals


def record_step(state_path: Path, state: dict[str, Any], output: dict[str, Any], elapsed_ms: int) -> None:
    now = now_iso()
    state.setdefault("steps", []).append({
        "id": "llm_filter_candidates",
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
        "step_id": "llm_filter_candidates",
        "status": "completed",
        "timestamp": now,
        "elapsed_ms": elapsed_ms,
        "passed_count": output.get("passed_count"),
        "filtered_count": output.get("filtered_count"),
    })


def cmd_filter(args: argparse.Namespace) -> None:
    started = time.time()
    state_path = Path(args.state)
    state = read_json(state_path)
    ids = frontier_ids(state)
    retrieval_query = state.get("query") or ""
    evaluation_query = args.evaluation_query or retrieval_query
    evaluation_traits = parse_evaluation_traits(args.evaluation_traits_json)
    cli_traits = (
        [
            {"value": line.lstrip("-•* ").strip(), "temporal": "all", "meaning": "general"}
            for line in str(args.traits).splitlines()
            if line.lstrip("-•* ").strip()
        ]
        if args.traits
        else []
    )
    effective_trait_specs = evaluation_traits or cli_traits or state_traits_list(state)
    compact_profiles = use_compact_profiles(args, state, traits=effective_trait_specs)
    profiles = hydrated_profiles(state, llm_handoff=compact_profiles)
    missing = [pid for pid in ids if pid not in profiles]
    if missing and not args.allow_partial_hydration:
        raise SystemExit(
            f"hydrate_people must cover the full frontier before LLM filtering: "
            f"{len(missing)}/{len(ids)} missing. Re-run hydrate_people for all frontier IDs "
            f"or pass --allow-partial-hydration."
        )

    filter_ids = [pid for pid in ids if pid in profiles]
    if args.max_candidates:
        filter_ids = filter_ids[: args.max_candidates]
    role_filters = role_filters_from_state(state)
    traits = (format_evaluation_traits(evaluation_traits) if evaluation_traits
              else args.traits or trait_lines(state))
    system_prompt, system_sha256 = load_system_prompt(args.system_file)
    filter_mode = resolve_filter_mode(args, state)
    if filter_mode == "decisions" and args.model == models.SEARCH_FILTER:
        args.model = models.SEARCH_DECISIONS
    decisions_prefix = (
        build_filter_prefix(
            query=evaluation_query,
            traits=effective_trait_specs,
            is_current_only=compact_profiles,
            policy_override=system_prompt if args.system_file else "",
            seniority_bands=role_filters.get("seniority_bands"),
        )
        if filter_mode == "decisions"
        else ""
    )
    saved_prompt_text = decisions_prefix if filter_mode == "decisions" else system_prompt
    saved_prompt_sha256 = hashlib.sha256(saved_prompt_text.encode("utf-8")).hexdigest()
    effective_threshold = (
        DEFAULT_FILTER_THRESHOLD
        if filter_mode == "decisions" and args.threshold == DEFAULT_THRESHOLD
        else args.threshold
    )

    # Layer 0 deterministic role-track/title exclusion: active in Decisions regular-search mode,
    # leaving legacy chat & Track C2 JD paths untouched.
    layer0_excluded: dict[str, str] = {}
    layer0_target_family: str | None = None
    layer0_active = (
        filter_mode == "decisions"
        and not getattr(args, "disable_layer0", False)
        and not is_jd_state(state)
    )
    if layer0_active:
        filter_ids, layer0_excluded, layer0_target_family = filter_candidates_layer0(
            filter_ids,
            profiles,
            query=evaluation_query,
            role_function=role_filters.get("role_function"),
            is_current_only=role_filters.get("is_current_role") is True,
            min_pool_size=50,
        )

    batch_ids = batches(filter_ids, args.batch_size)
    out_dir = artifact_dir(state_path, state) / "llm_filter_candidates"

    if args.dry_run:
        print(json.dumps({
            "state": str(state_path),
            "candidate_count": len(filter_ids),
            "layer0_filtered_count": len(layer0_excluded),
            "layer0_target_family": layer0_target_family,
            "filter_mode": filter_mode,
            "missing_hydration_count": len(missing),
            "batch_count": len(filter_ids) if filter_mode == "decisions" else len(batch_ids),
            "batch_size": 1 if filter_mode == "decisions" else args.batch_size,
            "model": args.model,
            "reasoning_effort": None if filter_mode == "decisions" else args.reasoning_effort,
            "retrieval_query": retrieval_query,
            "evaluation_query": evaluation_query,
            "evaluation_traits": evaluation_traits or effective_trait_specs,
            "system_prompt_sha256": saved_prompt_sha256,
            "threshold": effective_threshold,
            "concurrency": min(args.concurrency, 400) if filter_mode == "decisions" else args.concurrency,
            "profile_scope": "current" if compact_profiles else "all",
            "would_write_state": args.write_state,
        }, indent=2, sort_keys=True))
        return

    decisions_usage: dict[str, int] | None = None
    if filter_mode == "decisions":
        worker_count = max(1, min(args.concurrency, len(filter_ids) or 1, 400))
        total_batches = len(filter_ids)
        sys.stderr.write(
            f"filter: starting decisions candidates={len(filter_ids)} layer0_swatted={len(layer0_excluded)} "
            f"concurrency={worker_count} model={args.model} "
            f"profile_scope={'current' if compact_profiles else 'all'}\n"
        )
        sys.stderr.flush()
        prompt_rows, scores, decisions_usage = asyncio.run(
            score_decisions(
                candidate_ids=filter_ids,
                profiles=profiles,
                compact_profiles=compact_profiles,
                query=evaluation_query,
                traits=effective_trait_specs,
                shared_prefix=decisions_prefix,
                args=args,
                worker_count=worker_count,
            )
        )
    else:
        total_batches = len(batch_ids)
        worker_count = max(1, min(args.concurrency, total_batches or 1))
        sys.stderr.write(
            f"filter: starting candidates={len(filter_ids)} batches={total_batches} "
            f"batch_size={args.batch_size} concurrency={worker_count} model={args.model} "
            f"reasoning_effort={args.reasoning_effort} "
            f"profile_scope={'current' if compact_profiles else 'all'} "
            f"layer0_swatted={len(layer0_excluded)}\n"
        )
        sys.stderr.flush()
        prompt_rows, scores = asyncio.run(
            score_batches(
                batch_ids=batch_ids,
                profiles=profiles,
                compact_profiles=compact_profiles,
                query=evaluation_query,
                traits=traits,
                system_prompt=system_prompt,
                args=args,
                worker_count=worker_count,
            )
        )

    # Record Layer 0 deterministic exclusions in scores with score=0.0
    for pid, reason in layer0_excluded.items():
        scores[pid] = {"person_id": pid, "score": 0.0, "reason": reason}

    # Missing model outputs pass through. The filter must be conservative.
    for pid in filter_ids:
        scores.setdefault(pid, {"person_id": pid, "score": 1.0, "reason": "Missing model output; passed conservatively"})

    passed = [pid for pid in ids if pid not in scores or scores[pid]["score"] >= effective_threshold]
    filtered = [pid for pid in ids if pid in scores and scores[pid]["score"] < effective_threshold]

    # Layer 1 -> Layer 2 cap (default 800 in Decisions mode; fail-open errors sort AFTER scored passes).
    # Overflow rows get score=0.0 so they never count as "good" results downstream.
    raw_max_keep = getattr(args, "max_keep", None)
    max_keep = DEFAULT_FILTER_MAX_KEEP if (raw_max_keep is None and filter_mode == "decisions") else raw_max_keep
    if max_keep and max_keep > 0 and len(passed) > max_keep:
        passed_ranked = sorted(
            passed,
            key=lambda pid: (
                not bool(scores.get(pid, {}).get("is_fallback")),
                scores.get(pid, {}).get("score", 0.5) if pid in scores else 0.0,
                scores.get(pid, {}).get("norm_score", 0.5) if pid in scores else 0.0,
            ),
            reverse=True,
        )
        overflow = passed_ranked[max_keep:]
        passed = passed_ranked[:max_keep]
        for pid in overflow:
            prev = scores.get(pid)
            prev_reason = (prev or {}).get("reason", "")
            overflow_reason = (
                f"Below Layer 1 top-{max_keep} cutoff ({prev_reason})"
                if prev_reason
                else f"Below Layer 1 top-{max_keep} cutoff"
            )
            scores[pid] = {
                **(prev or {}),
                "person_id": pid,
                "score": 0.0,
                "reason": overflow_reason[:240],
            }
        filtered.extend(overflow)

    # Persist Layer 1 continuous ordinal (norm_score) ONLY for real, non-fallback passing candidates
    # so Layer 2 reranking can use it for zero-cost intra-5%-band tie-breaking.
    passed_filter_scores = {
        pid: float(scores[pid]["norm_score"])
        for pid in passed
        if pid in scores
        and not bool(scores[pid].get("is_fallback"))
        and scores[pid].get("norm_score") is not None
    }

    score_rows = [scores[pid] for pid in filter_ids if pid in scores] + [scores[pid] for pid in layer0_excluded]
    filtered_rows = [scores[pid] for pid in filtered if pid in scores]
    elapsed_ms = int((time.time() - started) * 1000)
    token_usage_estimate = summarize_token_counts(
        [int(row.get("prompt_tokens_estimate") or 0) for row in prompt_rows],
        model=args.model,
        elapsed_ms=elapsed_ms,
    )

    prompt_path = out_dir / f"system_prompt.{saved_prompt_sha256[:12]}.txt"
    prompt_path.parent.mkdir(parents=True, exist_ok=True)
    prompt_path.write_text(saved_prompt_text, encoding="utf-8")
    artifacts: dict[str, Any] = {"system_prompt": str(prompt_path)}
    if args.dump_debug:
        all_scores_path = out_dir / "scores.jsonl"
        filtered_path = out_dir / "filtered.jsonl"
        prompts_path = out_dir / "batch_prompts.jsonl"
        write_jsonl(all_scores_path, score_rows)
        write_jsonl(filtered_path, filtered_rows)
        write_jsonl(prompts_path, prompt_rows)
        artifacts.update({
            "scores_jsonl": str(all_scores_path),
            "filtered_jsonl": str(filtered_path),
            "batch_prompts_jsonl": str(prompts_path),
        })

    output = {
        "model": args.model,
        "filter_mode": filter_mode,
        "reasoning_effort": None if filter_mode == "decisions" else args.reasoning_effort,
        "retrieval_query": retrieval_query,
        "evaluation_query": evaluation_query,
        "evaluation_traits": evaluation_traits,
        "system_prompt_sha256": saved_prompt_sha256,
        "threshold": effective_threshold,
        "batch_size": 1 if filter_mode == "decisions" else args.batch_size,
        "concurrency": worker_count,
        "batch_count": total_batches,
        "profile_scope": "current" if compact_profiles else "all",
        "candidate_count": len(ids),
        "hydrated_count": len(profiles),
        "layer0_filtered_count": len(layer0_excluded),
        "layer0_target_family": layer0_target_family,
        "scored_count": len(filter_ids),
        "missing_hydration_count": len(missing),
        "passed_count": len(passed),
        "filtered_count": len(filtered),
        "token_usage_estimate": token_usage_estimate,
        "passed_candidate_ids": passed,
        "passed_filter_scores": passed_filter_scores,
        "filtered_candidate_ids": filtered,
        "filtered_results": {pid: scores[pid] for pid in filtered if pid in scores},
        "artifacts": artifacts,
    }
    if decisions_usage is not None:
        output["decisions_usage"] = decisions_usage

    if args.write_state:
        record_step(state_path, state, output, elapsed_ms)
    print(json.dumps(output, indent=2, sort_keys=True))


def main() -> None:
    parser = argparse.ArgumentParser(description="Filter hydrated candidates with a conservative LLM pre-screen")
    parser.add_argument("--state", required=True)
    parser.add_argument("--model", default=models.SEARCH_FILTER)
    parser.add_argument("--reasoning-effort", default=models.SEARCH_FILTER_EFFORT)
    parser.add_argument("--api-base", default=DEFAULT_API_BASE)
    parser.add_argument("--api-key", default=os.environ.get("OPENAI_API_KEY"))
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY)
    parser.add_argument("--max-candidates", type=int)
    parser.add_argument("--traits")
    parser.add_argument("--evaluation-query",
                        help="Canonical query/brief used only for evaluation; retrieval remains state.query")
    parser.add_argument("--evaluation-traits-json",
                        help="Canonical traits as JSON, @file, or JSON file path")
    parser.add_argument("--system-file",
                        help="Reviewed filter system prompt; the exact prompt is snapshotted and hashed")
    parser.add_argument("--write-state", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--allow-partial-hydration", action="store_true")
    parser.add_argument("--profile-scope", choices=["auto", "current", "all"], default="auto", help="Profile handoff for filtering: auto uses compact current-role profiles only when role filters are current-scoped")
    parser.add_argument("--current-and-matched-only", action="store_true", help="Backward-compatible alias for --profile-scope current")
    parser.add_argument("--dump-debug", action="store_true", help="Write filter scores/prompts artifacts for debugging")
    parser.add_argument("--mode", choices=["auto", "decisions", "chat"], default="auto",
                        help="Scoring backend: decisions (HTTP/2 prompt-cached /decisions), chat, or auto")
    parser.add_argument("--max-keep", type=int, help="Cap passing candidates kept for reranking (default 1500 in decisions mode; 0 disables)")
    parser.add_argument("--disable-layer0", action="store_true", help="Disable deterministic Layer 0 role-track exclusion")
    parser.add_argument("--on-error", choices=["pass_all", "fail"], default="pass_all")
    args = parser.parse_args()
    cmd_filter(args)


if __name__ == "__main__":
    main()
