#!/usr/bin/env python3
"""Editable result-driven search harness built from the ordinary search pipeline.

The reviewed JD and initial queries are the one pre-search checkpoint. After
approval, each pond is query -> compiled payload -> reviewed payload -> run ->
one diagnosis and next move. Score bands are display-only and the loop is capped
at four ponds.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import gzip
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tomllib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import httpx

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:  # direct script execution
    from company_context import (
        current_company_ref,
        pull_note, resolve_company_contexts, resolve_hiring_company_ref,
    )
    from legacy import scrub_results
    from location_scope import query_location_label
    from pond_prompts import load_pond_prompt
    from precedents import (
        retrieve_next_moves, retrieve_payload_edits,
    )
    from deep_search_loop import resolve_retrieval_identity
except ImportError:  # pragma: no cover - module execution
    from .company_context import (
        current_company_ref,
        pull_note, resolve_company_contexts, resolve_hiring_company_ref,
    )
    from .legacy import scrub_results
    from .location_scope import query_location_label
    from .pond_prompts import load_pond_prompt
    from .precedents import (
        retrieve_next_moves, retrieve_payload_edits,
    )
    from .deep_search_loop import resolve_retrieval_identity

SHARED_DIR = Path(__file__).resolve().parents[1] / "shared"
LIB_DIR = Path(__file__).resolve().parents[1] / "lib"
for shared_path in (SHARED_DIR, LIB_DIR):
    if str(shared_path) not in sys.path:
        sys.path.insert(0, str(shared_path))
from openai_client import (  # noqa: E402
    append_usage_row,
    create_chat_completion_resilient,
    make_async_openai_client,
    make_openai_client,
)
from search_common import load_env_file  # noqa: E402
from usage_pricing import load_prices, row_cost_usd  # noqa: E402
from packs.indexing.lib.openai_stream import drain_pool  # noqa: E402
from packs.ingestion.primitives.common.jsonio import write_json as _atomic_write_json  # noqa: E402
from packs.search.core.jd_scoring import blend_jd_screen_and_domain  # noqa: E402
from packs.shared import models  # noqa: E402
from packs.search.primitives.shared.human_ratings import QUALIFICATION_SCORE_TYPE, score_1_to_5  # noqa: E402
from packs.search.primitives.deep_search.candidate_judges import (
    JUDGE_CONFIG, candidate_judge_request, domain_effort, domain_model, parse_candidate_judge,
)
from packs.search.primitives.deep_search.person_attribution import HydratePersonAttribution
from packs.search.primitives.deep_search import pin_confidence, team_similarity
from packs.search.primitives.deep_search.results_web.model import index_search, load_catalog


PIPELINE = ROOT / "packs/search/primitives/search_network_pipeline/search_network_pipeline.py"
MAX_PONDS = 4
REVIEW_SCORE_THRESHOLD = .70
PIN_FIELDS = ("taste_score", "pin_confidence", "pin_judgment")
RETRIEVAL_LIMIT = 1000
TASTE_TIMEOUT_SECONDS = 120
CANDIDATE_JUDGE_CONCURRENCY = int(os.environ.get(
    "LLM_RERANK_CONCURRENCY", os.environ.get("SEARCH_V2_RERANK_MAX_CONCURRENT", "400")))
DEFAULT_LOCAL_DB = ".powerpacks/search-index/local-search.duckdb"
SCORE_BANDS = ("0.9+", "0.8-0.9", "0.7-0.8", "0.6-0.7", "below 0.6")
EDITABLE_FILTER_FIELDS = (
    "role_ids", "bm25_queries", "seniority_bands", "cities", "states", "countries",
    "metro_areas", "macro_regions", "is_current_role",
    "fields_of_study", "sector_types", "entity_types",
)
LOCATION_FIELDS = ("cities", "states", "countries", "metro_areas", "macro_regions")
HARD_FILTER_FIELDS = ("fields_of_study", "sector_types", "entity_types")
TEMPORAL_VALUES = {"current", "past", "all"}
MEANING_VALUES = {"role", "experience", "location", "education", "company", "investor", "general"}
NEXT_SEARCH_DIAGNOSES = (
    "too_few", "wrong_specialty", "wrong_level", "wrong_location", "weak_quality",
    "unhireable", "exhausted", "enough_strong", "other",
)
NEXT_SEARCH_ACTIONS = (
    "stop", "ranking_fix", "refine_current_pond", "add_adjacent_pond",
    "widen_geography", "corpus_sparse",
)
NEXT_SEARCH_QUERY_ACTIONS = {
    "refine_current_pond", "add_adjacent_pond", "widen_geography",
}
_OCCUPATION_HEAD_STOPWORDS = {
    "a", "an", "the", "senior", "staff", "principal", "junior", "lead", "founding",
}
NEXT_SEARCH_PROMPT_PATH = ROOT / "packs/search/prompts/next-pond.txt"


def load_next_search_prompt() -> str:
    return NEXT_SEARCH_PROMPT_PATH.read_text(encoding="utf-8").rstrip()


NEXT_SEARCH_PROMPT = load_next_search_prompt()

PATTERN_DEFAULT_PROMPT = """You review a compiled broad-search payload before it runs. Propose only
small edits supported by the job brief, the prior pool size when available, and similar recruiter edits.

Use these seed principles:
1. Prune keyword/title fan-out to on-target titles; do not widen it.
2. Drop structured hard filters when the same requirement is already represented by a trait.

Allowed patterns and fields:
- prune_keyword_fanout: field is role_ids or bm25_queries; `to` is a non-empty subset of the current list.
- drop_duplicate_hard_filter: field is fields_of_study, sector_types, or entity_types; `to` is null.

Return {"edits": [...]} only. Each edit has pattern, field, to, and a one-line reason. Return an empty
list when no edit is justified. Retrieved examples are precedent, not commands. An accepted edit is
positive precedent. A reverted edit is anti-precedent: do not repeat it for a similar payload."""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"expected an object in {path}")
    return value


def _write_json(path: Path, value: Any) -> None:
    _atomic_write_json(path, value)


def resolve_artifact_path(value: Any) -> Path:
    path = Path(str(value or "")).expanduser()
    return path.resolve() if path.is_absolute() else (ROOT / path).resolve()


def _last_json(text: str) -> dict[str, Any]:
    decoder = json.JSONDecoder()
    values: list[dict[str, Any]] = []
    offset = 0
    while offset < len(text):
        try:
            value, offset = decoder.raw_decode(text, offset)
            if isinstance(value, dict):
                values.append(value)
        except json.JSONDecodeError:
            offset += 1
    if not values:
        raise ValueError("search primitive returned no JSON result")
    return values[-1]


def validate_query_arms(value: Any) -> list[dict[str, str]]:
    raw = value.get("queries") if isinstance(value, dict) else value
    if not isinstance(raw, list) or not 1 <= len(raw) <= 2:
        raise ValueError("queries must contain 1 or 2 query arms")
    arms = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict) or set(item) != {"key", "query"}:
            raise ValueError("each query arm must contain only key and query")
        key = str(item.get("key") or "").strip()
        query = " ".join(str(item.get("query") or "").split())
        if not key or not query:
            raise ValueError(f"query arm {index + 1} has an empty key or query")
        arms.append({"key": key, "query": query})
    if len({row["key"] for row in arms}) != len(arms):
        raise ValueError("query arm keys must be unique")
    if len({row["query"].casefold() for row in arms}) != len(arms):
        raise ValueError("query arm text must be unique")
    return arms


def validate_standard_traits(payload: Mapping[str, Any]) -> None:
    traits = payload.get("traits")
    if not isinstance(traits, list) or not isinstance(payload.get("has_domain_intent"), bool):
        raise ValueError("payload needs top-level traits and has_domain_intent")
    if not isinstance(payload.get("role_search_filters"), dict):
        raise ValueError("payload needs role_search_filters")
    for index, trait in enumerate(traits):
        if not isinstance(trait, dict) or not str(trait.get("value") or "").strip():
            raise ValueError(f"trait {index + 1} is invalid")
        if trait.get("temporal") not in TEMPORAL_VALUES or trait.get("meaning") not in MEANING_VALUES:
            raise ValueError(f"trait {index + 1} has invalid temporal or meaning")


def _apply_retrieval_scope(payload: dict[str, Any], *,
                           backend: str, set_id: str | None) -> None:
    filters = payload.setdefault("role_search_filters", {})
    filters.pop("age_min", None)
    filters.pop("age_max", None)
    if backend == "powerset" and set_id:
        filters["set_id"] = set_id


def prepare_review(args: Any, run_dir: Path, queries_path: Path) -> dict[str, Any]:
    run_dir.mkdir(parents=True, exist_ok=True)
    if not queries_path.exists():
        from packs.search.primitives.deep_search.decompose_jd import generate_queries
        load_env_file(Path(args.env_file))
        queries = generate_queries(
            jd=Path(args.jd_file).read_text(encoding="utf-8"),
            model=args.query_model, reasoning_effort=args.query_reasoning_effort,
            raw_response_path=queries_path.with_suffix(".raw.json"))
        _write_json(queries_path, queries)
    arms = validate_query_arms(json.loads(queries_path.read_text(encoding="utf-8")))
    return {
        "primitive": "deep_search_loop", "status": "awaiting_query_review",
        "queries": str(queries_path), "query_arms": arms, "source_started": False,
        "review": "Compare the query locations with the JD before presenting. Review queries.json, then rerun with --query-approved.",
    }


def _usage_cost(path: Path) -> float:
    if not path.is_file():
        return 0.0
    return round(sum(float(json.loads(line).get("cost_usd") or 0)
                     for line in path.read_text(encoding="utf-8").splitlines() if line.strip()), 6)


# The installed release is stamped once; resuming a run keeps its original version.
SEARCH_VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]


def _manifest(results: Mapping[str, Any], run_dir: Path) -> dict[str, Any]:
    """The run's manifest: status, cost and the cells the viewer lists it by."""
    iterations = list(results.get("iterations") or [])
    summary = results.get("summary") or {}
    return {
        "schema_version": "search-harness.manifest.v1", "status": results["status"],
        "jd_id": results["jd_id"],
        "search_version": results.get("search_version"),
        "title": str(results.get("title") or ""),
        "company": str(results.get("company") or ""),
        "created_at": str(results.get("created_at") or ""),
        "updated_at": str(results.get("updated_at") or ""),
        "candidates": int(summary.get("deduped_candidate_count") or 0),
        "ponds_run": max((int(row.get("pond_n") or 0) for row in iterations), default=0),
        "gt_recall": None, "cost_usd": _usage_cost(run_dir / "usage.jsonl"),
        "rapidapi": deepcopy(results.get("rapidapi") or {}),
        "results": str(run_dir / "results.json"),
        "shortlist_csv": summary.get("shortlist_csv"),
        "relationship_csv": summary.get("relationship_csv"),
    }


def backfill_manifests(root: Path) -> list[str]:
    """Give manifests written before the display cells existed their title,
    company, dates and candidate count, read from the saved results. The old
    manifest is kept as `.bkup-<UTC>`; the results file and the absent
    `search_version` stay untouched. Returns the run ids written."""
    written: list[str] = []
    for manifest_path in sorted(root.glob("*/manifest.json")):
        manifest = _read_json(manifest_path)
        if not isinstance(manifest, dict) or "title" in manifest:
            continue
        results_path = manifest_path.parent / "results.json"
        if not results_path.is_file():
            continue
        results = _read_json(results_path)
        if not isinstance(results, dict) or "status" not in results or "jd_id" not in results:
            continue
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        manifest_path.rename(manifest_path.with_name(f"manifest.json.bkup-{stamp}"))
        _write_json(manifest_path, _manifest(results, manifest_path.parent))
        written.append(manifest_path.parent.name)
    return written


def _candidate_key(candidate: Mapping[str, Any]) -> str:
    name = re.sub(r"[^a-z0-9]+", "", str(candidate.get("name") or "").casefold())
    company = re.sub(r"[^a-z0-9]+", "", str(candidate.get("company") or "").split(";", 1)[0].casefold())
    if name and company:
        return f"{name}|{company}"
    key = str(candidate.get("linkedin_url") or "").strip()
    person = str(candidate.get("person") or "").strip()
    key = key or person
    return key or "|".join(str(candidate.get(field) or "").casefold()
                             for field in ("name", "title", "company"))


def _enrich_summary_sources(results: Mapping[str, Any]) -> dict[str, Any]:
    enriched = deepcopy(dict(results))
    for iteration in enriched.get("iterations") or []:
        artifacts = (iteration.get("arm") or {}).get("artifacts") or {}
        path = resolve_artifact_path(artifacts.get("jsonl"))
        if not path.is_file():
            continue
        source_by_person = {
            str(row.get("person_id") or ""): row
            for row in (json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
                        if line.strip())
        }
        for candidate in iteration.get("shortlist_grades") or []:
            source = source_by_person.get(str(candidate.get("person") or "")) or {}
            candidate.setdefault("source_operator", source.get("source_operator"))
            candidate.setdefault("source_channel", source.get("source_channel"))
    return enriched


def _run_identity(run_dir: Path, results: Mapping[str, Any]) -> tuple[str, str, str]:
    source_url = str(results.get("url") or "").split("#", 1)[0].split("?", 1)[0]
    return (source_url.rstrip("/").casefold(), str(results.get("company") or "").casefold(),
            str(results.get("title") or "").casefold())


def _same_jd(left: tuple[str, str, str], right: tuple[str, str, str]) -> bool:
    if left[0] and right[0]:
        return left[0] == right[0]
    return bool(left[1] and left[2] and left[1:] == right[1:])


def _related_run_frames(run_dir: Path, results: Mapping[str, Any]) -> list[dict[str, Any]]:
    identity = _run_identity(run_dir, results)
    frames = []
    for path in sorted(run_dir.parent.glob("*/results.json")):
        if path.parent == run_dir:
            continue
        candidate = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(candidate, Mapping) or "iterations" not in candidate:
            continue
        if _same_jd(identity, _run_identity(path.parent, candidate)):
            frames.append({"run": path.parent.name,
                           "results": _enrich_summary_sources(candidate),
                           "cost_usd": _usage_cost(path.parent / "usage.jsonl")})
    return frames


def build_search_summary(results: Mapping[str, Any], total_cost_usd: float, *,
                         run_name: str = "current",
                         related_runs: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """Deduplicate reviewed candidates across same-JD runs, preserving empty judgments."""
    frames = [{"run": run_name, "results": results, "cost_usd": total_cost_usd},
              *related_runs]
    candidate_judgments = {
        _candidate_key(candidate): candidate["candidate_judgment"]
        for frame in reversed(frames)
        for iteration in (frame.get("results") or {}).get("iterations") or []
        for candidate in iteration.get("shortlist_grades") or []
        if _candidate_judgment_eligible(candidate) and candidate.get("candidate_judgment")
    }
    pin_fields = {
        _candidate_key(candidate): {key: candidate.get(key) for key in PIN_FIELDS}
        for frame in reversed(frames)
        for iteration in (frame.get("results") or {}).get("iterations") or []
        for candidate in iteration.get("shortlist_grades") or []
        if "pin_confidence" in candidate
    }
    occurrences: dict[str, list[dict[str, Any]]] = {}
    found_by: dict[str, list[dict[str, Any]]] = {}
    chain = []
    for frame in frames:
        frame_name = str(frame.get("run") or "current")
        frame_results = frame.get("results") or {}
        for iteration in frame_results.get("iterations") or []:
            pond_n = int(iteration.get("pond_n") or 0)
            query = str(iteration.get("query") or "")
            chain.append({
                "run": frame_name, "pond_n": pond_n, "query": query,
                "diagnosis": iteration.get("diagnosis"),
                "move": (iteration.get("next_move") or {}).get("action"),
                "below_threshold": bool(iteration.get("below_threshold")),
                "result_count": iteration.get("result_count"), "cost_usd": iteration.get("cost_usd"),
            })
            for raw in iteration.get("shortlist_grades") or []:
                candidate = dict(raw)
                key = _candidate_key(candidate)
                occurrences.setdefault(key, []).append(candidate)
                marker = {"run": frame_name, "pond": pond_n, "query": query}
                if marker not in found_by.setdefault(key, []):
                    found_by[key].append(marker)

    groups = {"": []}
    for key, candidates in occurrences.items():
        primary = max(candidates, key=lambda row: float(row.get("score") or 0))
        score = float(primary.get("score") or 0)
        markers = found_by[key]
        groups[""].append({
            "person": str(primary.get("person") or ""), "name": primary.get("name"),
            "title": primary.get("title"), "company": primary.get("company"),
            "linkedin_url": primary.get("linkedin_url"),
            "rerank_score": round(score, 4),
            "cross_encoder_score": primary.get("cross_encoder_score"),
            "cross_encoder_score_1_to_5": primary.get("cross_encoder_score_1_to_5"),
            "cross_encoder_expected_rating": primary.get("cross_encoder_expected_rating"),
            "cross_encoder_score_type": primary.get("cross_encoder_score_type"),
            "cross_encoder_threshold": primary.get("cross_encoder_threshold"),
            "cross_encoder_passed": primary.get("cross_encoder_passed"),
            "cross_encoder_status": primary.get("cross_encoder_status"),
            "cross_encoder_model": primary.get("cross_encoder_model"),
            "candidate_judgment": candidate_judgments.get(key),
            **pin_fields.get(key, dict.fromkeys(PIN_FIELDS)),
            "why": " ".join(str(primary.get("reason") or "").split()),
            "source_operator": primary.get("source_operator"),
            "source_channel": primary.get("source_channel"),
            "runs": sorted({row["run"] for row in markers}),
            "ponds": sorted({int(row["pond"]) for row in markers}),
            "found_by": markers,
        })
    for rows in groups.values():
        rows.sort(key=lambda row: float(row["rerank_score"]), reverse=True)
    return {
        "deduped_candidate_count": sum(len(rows) for rows in groups.values()),
        "counts": {name: len(rows) for name, rows in groups.items()},
        "groups": groups, "pond_chain": chain,
        "total_cost_usd": round(sum(float(frame.get("cost_usd") or 0) for frame in frames), 6),
    }


def build_saved_search_summary(results: Mapping[str, Any], run_dir: Path) -> dict[str, Any]:
    current = _enrich_summary_sources(results)
    related = (_related_run_frames(run_dir, results)
               if results.get("status") == "completed" else [])
    return build_search_summary(
        current, _usage_cost(run_dir / "usage.jsonl"), run_name=run_dir.name,
        related_runs=related)


SHORTLIST_FIELDS = ("Rank", "Name", "LinkedIn URL", "Current Role", "Current Company",
                    "Source", "Channel", "Rationale")


def write_shortlist_csv(path: Path, rows: Sequence[Mapping[str, Any]]) -> None:
    """Write the canonical hiring-manager shortlist shape."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=SHORTLIST_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({field: row.get(field, "") for field in SHORTLIST_FIELDS})


def export_search_summary(summary: Mapping[str, Any], run_dir: Path) -> dict[str, str]:
    def rows(groups: Sequence[str]) -> list[dict[str, Any]]:
        output = []
        for group in groups:
            for candidate in (summary.get("groups") or {}).get(group) or []:
                output.append({
                    "Rank": len(output) + 1, "Name": candidate.get("name") or "",
                    "LinkedIn URL": candidate.get("linkedin_url") or "",
                    "Current Role": candidate.get("title") or "",
                    "Current Company": candidate.get("company") or "",
                    "Source": candidate.get("source_operator") or "",
                    "Channel": candidate.get("source_channel") or "",
                    "Rationale": candidate.get("why") or "",
                })
        return output

    shortlist = run_dir / "shortlist.csv"
    relationship = run_dir / "relationship.csv"
    write_shortlist_csv(shortlist, rows(("",)))
    write_shortlist_csv(relationship, [])
    return {"shortlist_csv": str(shortlist), "relationship_csv": str(relationship)}


def _save(results: dict[str, Any], run_dir: Path) -> None:
    results["updated_at"] = _now()
    results["summary"] = build_saved_search_summary(results, run_dir)
    if results.get("status") == "completed":
        results["summary"].update(export_search_summary(results["summary"], run_dir))
    _write_json(run_dir / "results.json", results)
    manifest = _manifest(results, run_dir)
    _write_json(run_dir / "manifest.json", manifest)
    if any(card.run_id == run_dir.name for card in load_catalog(run_dir.parent)):
        index_search(run_dir.parent, run_dir.name, manifest)


def _occupation_heads(queries: Sequence[Any]) -> set[str]:
    heads: set[str] = set()
    for raw in queries:
        head = re.split(r"\s+with\s+|\s+who\s+|\s+in\s+|,|—|\||/",
                        str(raw or "").lower(), maxsplit=1)[0]
        tokens = [token for token in re.findall(r"[a-z][a-z-]+", head)
                  if token not in _OCCUPATION_HEAD_STOPWORDS]
        if tokens:
            heads.add(" ".join(tokens[-2:]) if len(tokens) >= 2 else tokens[0])
            heads.add(tokens[-1])
    return heads


def _source_occupation(query: Any) -> str:
    heads = _occupation_heads([query])
    return max(heads, key=lambda value: (len(value.split()), len(value)), default="")


def build_initial_results(
    source: Mapping[str, Any], queries: Sequence[Mapping[str, Any]], *,
    job_id: str = "jd",
) -> dict[str, Any]:
    """Build search state from fetched metadata and the reviewed query."""
    hiring_company = {"name": source.get("company_name"),
                      "website_url": source.get("company_website_url")}
    return {
        "schema_version": "search-harness.v1", "search_version": SEARCH_VERSION, "created_at": _now(),
        "jd_id": job_id, "company": str(hiring_company.get("name") or ""),
        "hiring_company": hiring_company,
        "title": str(source.get("source_title") or ""),
        "url": str(source.get("source_url") or ""),
        "brief": {"occupation": _source_occupation(queries[0]["query"]),
                  "defining_capability": None, "geography": ""},
        "traits": [],
        "frozen_initial_queries": deepcopy(list(queries)),
        "pending_query": deepcopy(queries[0]),
        "pending_payload": None, "status": "ready_to_compile", "iterations": [],
        "raw_model_responses": [], "hiring_company_context": None,
        "rapidapi": {"cache_hits": 0, "cache_misses": 0, "live_lookups": 0,
                     "unresolved": 0, "cost_usd": 0.0, "unit_cost_usd": 0.0,
                     "billing_basis": "unit_price_not_configured"},
    }


def initialize_run(*, run_dir: Path, jd_path: Path, queries_path: Path,
                   retrieval: dict[str, Any]) -> Path:
    run_dir.mkdir(parents=True, exist_ok=True)
    queries = validate_query_arms(json.loads(queries_path.read_text(encoding="utf-8")))
    jd_digest = hashlib.sha256(jd_path.read_bytes()).hexdigest()
    results_path = run_dir / "results.json"
    if results_path.exists():
        results = _read_json(results_path)
        if (results.get("retrieval") != retrieval or results.get("jd_sha256") != jd_digest
                or results["frozen_initial_queries"] != queries):
            raise ValueError("JD, queries, or retrieval corpus differs from this run; use a new run directory")
        return results_path
    bound_jd = run_dir / "jd.txt"
    if jd_path.resolve() != bound_jd.resolve():
        if bound_jd.exists() and bound_jd.read_bytes() != jd_path.read_bytes():
            raise ValueError("run already contains a different JD; use a new run directory")
        shutil.copyfile(jd_path, bound_jd)
    source_path = run_dir / "source.json"
    source = _read_json(source_path) if source_path.is_file() else {
        "source_title": jd_path.read_text(encoding="utf-8").strip().splitlines()[0]}
    results = build_initial_results(source, queries, job_id=run_dir.name)
    results.update(retrieval=retrieval, jd_sha256=jd_digest)
    _save(results, run_dir)
    index_search(run_dir.parent, run_dir.name, _manifest(results, run_dir))
    return results_path


def run_search_harness(args: Any, run_dir: Path, decision_path: Path | None) -> dict[str, Any]:
    queries_path = Path(args.queries_file).resolve() if args.queries_file else run_dir / "queries.json"
    if not args.query_approved:
        return prepare_review(args, run_dir, queries_path)
    if not queries_path.is_file():
        raise ValueError("reviewed queries must exist before --query-approved")
    load_env_file(Path(args.env_file))
    retrieval, args.set_id, args.db = resolve_retrieval_identity(args.backend, args.set_id, args.db)
    results_path = initialize_run(run_dir=run_dir, jd_path=Path(args.jd_file),
                                  queries_path=queries_path, retrieval=retrieval)
    return {
        "primitive": "deep_search_loop", "status": "ready_to_compile",
        "results": str(results_path), "manifest": str(run_dir / "manifest.json"),
        "decision": str(decision_path) if decision_path else None,
        "next": f"run {Path(__file__).name} compile-pond --run-dir {run_dir}",
    }


def update_pending_query(*, run_dir: Path, query: str) -> Path:
    query = " ".join(str(query or "").split())
    if not query:
        raise ValueError("query cannot be empty")
    results = _read_json(run_dir / "results.json")
    if results.get("status") not in {"ready_to_compile", "awaiting_payload_review", "ready_to_run"}:
        raise ValueError("the current query is not editable")
    pond_n = max((int(row.get("pond_n") or 0) for row in results.get("iterations") or []), default=0) + 1
    if results.get("iterations"):
        prior = results["iterations"][-1]
        delta = prior.get("proposal_delta")
        if isinstance(delta, dict) and isinstance(delta.get("proposal"), Mapping):
            actual = dict(delta.get("actual") or {})
            actual["next_query"] = query
            delta["actual"] = actual
            proposal = delta["proposal"]
            delta["changed"] = (
                proposal.get("action") != actual.get("action") or
                proposal.get("next_query") != actual.get("next_query")
            )
    results["pending_query"] = {"key": f"pond_{pond_n:02d}", "query": query}
    results["pending_payload"] = None
    results["status"] = "ready_to_compile"
    _save(results, run_dir)
    return run_dir / "results.json"


def _pattern_defaults(payload: Mapping[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    edited = deepcopy(payload)
    filters = edited["role_search_filters"]
    changes = []
    for field in HARD_FILTER_FIELDS:
        if filters.get(field):
            before = deepcopy(filters.pop(field))
            changes.append({"pattern": "drop_duplicate_hard_filter", "field": field,
                            "from": before, "to": None})
    role_trait = next((str(row.get("value") or "").casefold() for row in edited.get("traits") or []
                       if row.get("meaning") == "role"), "")
    bm25 = list(filters.get("bm25_queries") or [])
    if role_trait and len(filters.get("role_ids") or []) <= 1 and len(bm25) > 1:
        words = {word for word in re.findall(r"[a-z0-9]+", role_trait) if len(word) > 2}
        kept = [value for value in bm25
                if words and words <= set(re.findall(r"[a-z0-9]+", str(value).casefold()))]
        if kept and kept != bm25:
            filters["bm25_queries"] = kept
            changes.append({"pattern": "prune_keyword_fanout", "field": "bm25_queries",
                            "from": bm25, "to": kept})
    return edited, changes


def _merge_rapidapi_stats(results: dict[str, Any], stats: Mapping[str, Any]) -> None:
    total = dict(results.get("rapidapi") or {})
    for field in ("cache_hits", "cache_misses", "live_lookups", "unresolved"):
        total[field] = int(total.get(field) or 0) + int(stats.get(field) or 0)
    incoming_cost = stats.get("cost_usd")
    prior_unknown = "cost_usd" in total and total["cost_usd"] is None
    total["cost_usd"] = (None if prior_unknown or incoming_cost is None else
                         round(float(total.get("cost_usd") or 0) + float(incoming_cost), 6))
    total["unit_cost_usd"] = float(stats.get("unit_cost_usd") or
                                   total.get("unit_cost_usd") or 0)
    total["billing_basis"] = stats.get("billing_basis") or total.get("billing_basis")
    results["rapidapi"] = total


def _ensure_hiring_company_context(results: dict[str, Any]) -> None:
    if results.get("hiring_company_context") is not None:
        return
    hiring_company = dict(results.get("hiring_company") or {})
    results["hiring_company"] = hiring_company
    results["company"] = str(hiring_company.get("name") or results.get("company") or "")
    ref = results.get("hiring_company_ref") or resolve_hiring_company_ref(
        hiring_company, results.get("url"))
    results["hiring_company_ref"] = ref
    contexts, stats = resolve_company_contexts([ref])
    context = contexts[0]
    if context:
        context["pull_note"] = pull_note(context)
        if not results.get("company"):
            results["company"] = context.get("name") or ""
    results["hiring_company_context"] = context
    _merge_rapidapi_stats(results, stats)


def _apply_pattern_proposal(payload: Mapping[str, Any], proposal: Mapping[str, Any]
                            ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    edited = deepcopy(payload)
    filters = edited["role_search_filters"]
    changes = []
    for item in proposal.get("edits") or []:
        if not isinstance(item, Mapping):
            raise ValueError("pattern edit must be an object")
        pattern, field = str(item.get("pattern") or ""), str(item.get("field") or "")
        reason = " ".join(str(item.get("reason") or "").split())
        if not reason:
            raise ValueError("pattern edit needs a reason")
        before, target = deepcopy(filters.get(field)), item.get("to")
        if pattern == "drop_duplicate_hard_filter" and field in HARD_FILTER_FIELDS and target is None:
            filters.pop(field, None)
        elif pattern == "prune_keyword_fanout" and field in {"role_ids", "bm25_queries"}:
            if not isinstance(target, list) or not target or not set(target) <= set(before or []):
                raise ValueError("keyword pruning must keep a non-empty subset")
            filters[field] = target
        else:
            raise ValueError("unsupported pattern edit")
        after = deepcopy(filters.get(field))
        if before != after:
            changes.append({"pattern": pattern, "field": field, "from": before,
                            "to": after, "reason": reason, "source": "llm_precedent"})
    return edited, changes


def _llm_pattern_defaults(
    *, payload: Mapping[str, Any], results: dict[str, Any],
    run_dir: Path, pond_n: int, query: str, client: Any | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    checkpoint = run_dir / "ponds" / f"pond-{pond_n:02d}" / "pattern-defaults.raw.json"
    try:
        precedents = retrieve_payload_edits(
            title=str(results.get("title") or ""), brief=results.get("brief") or {}, query=query)
        context = {
            "job": {"title": results.get("title"), "brief": results.get("brief"),
                    "jd": (run_dir / "jd.txt").read_text(encoding="utf-8")},
            "query": query, "compiled_payload": payload,
            "prior_pool": ((results.get("iterations") or [{}])[-1].get("pool_stats")
                           if results.get("iterations") else None),
            "retrieved_precedents": precedents,
        }
        input_sha = hashlib.sha256(json.dumps(context, sort_keys=True).encode()).hexdigest()
        if checkpoint.is_file() and _read_json(checkpoint).get("input_sha") == input_sha:
            record = _read_json(checkpoint)
        else:
            os.environ["POWERPACKS_USAGE_LOG"] = str(run_dir / "usage.jsonl")
            os.environ["POWERPACKS_USAGE_STAGE"] = f"search_harness.pond_{pond_n:02d}.pattern_defaults"
            os.environ["OPENAI_SERVICE_TIER"] = "flex"
            response = (client or make_openai_client(os.environ.get("OPENAI_API_KEY"))).chat.completions.create(
                model=models.JD_PATTERN_DEFAULTS, reasoning_effort=models.JD_PATTERN_DEFAULTS_EFFORT, service_tier="flex",
                messages=[{"role": "system", "content": PATTERN_DEFAULT_PROMPT},
                          {"role": "user", "content": json.dumps(context, indent=2)}],
                response_format={"type": "json_object"},
            )
            record = {"input_sha": input_sha, "raw": response.choices[0].message.content or "{}",
                      "usage": response_usage(response), "precedents": precedents}
            _write_json(checkpoint, record)
        raw_record = {"kind": "pattern_defaults", "pond_n": pond_n, **record}
        replaced = False
        for index, row in enumerate(results.get("raw_model_responses") or []):
            if row.get("kind") == "pattern_defaults" and row.get("pond_n") == pond_n:
                results["raw_model_responses"][index] = raw_record
                replaced = True
                break
        if not replaced:
            results["raw_model_responses"].append(raw_record)
        _save(results, run_dir)
        return _apply_pattern_proposal(payload, json.loads(str(record["raw"])))
    except Exception as exc:
        edited, changes = _pattern_defaults(payload)
        for change in changes:
            change.update({"reason": "LLM proposal failed; applied the prior default.",
                           "source": "deterministic_fallback"})
        results["raw_model_responses"].append({
            "kind": "pattern_defaults_fallback", "pond_n": pond_n,
            "error": f"{type(exc).__name__}: {exc}",
        })
        return edited, changes


def _decision_backend(run_dir: Path, backend: str | None) -> str:
    value = _read_json(run_dir / "results.json")["retrieval"]["backend"]
    decision_path = run_dir / "decision.json"
    if decision_path.is_file() and _read_json(decision_path)["backend"] != value:
        raise ValueError("decision backend differs from the approved retrieval corpus")
    if backend and backend != value:
        raise ValueError(f"backend {backend!r} conflicts with approved retrieval backend {value!r}")
    return value


def _backend_args(backend: str, db: str) -> list[str]:
    """Always explicit: the pipeline's default is the Search-in picker's choice, and a deep run's
    backend is its decision's."""
    return ["--backend", "local", "--db", db] if backend == "local" else ["--backend", "powerset"]


def _approved_retrieval(run_dir: Path, backend: str, db: str,
                        set_id: str | None = None) -> tuple[str | None, str]:
    approved = _read_json(run_dir / "results.json")["retrieval"]
    if approved.get("backend") != backend:
        raise ValueError("decision backend differs from the approved retrieval corpus")
    if set_id and set_id != approved.get("set_id"):
        raise ValueError("--set-id differs from the set bound to this run")
    requested_db = str(approved.get("db_path") or db)
    identity, set_id, resolved_db = resolve_retrieval_identity(
        backend, approved.get("set_id"), requested_db)
    if identity != approved:
        raise ValueError("retrieval corpus differs from the corpus bound to this run")
    return set_id, resolved_db


def _price_usage_log(path: Path) -> None:
    if not path.is_file():
        return
    prices = load_prices()
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for row in rows:
        cost = row_cost_usd(row, prices)
        if cost is not None:
            row["cost_usd"] = cost
    path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8")


def _run_command(command: list[str], *, run_dir: Path, log: Path,
                 stage: str, timeout: int = 7200) -> dict[str, Any]:
    env = os.environ.copy()
    env["POWERPACKS_USAGE_LOG"] = str(run_dir / "usage.jsonl")
    env["POWERPACKS_USAGE_STAGE"] = stage
    env["OPENAI_SERVICE_TIER"] = "flex"
    completed = subprocess.run(command, cwd=ROOT, env=env, text=True,
                               capture_output=True, timeout=timeout)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text((completed.stdout or "") + (completed.stderr or ""), encoding="utf-8")
    if completed.returncode:
        raise RuntimeError(f"search pipeline failed ({completed.returncode}): "
                           f"{(completed.stderr or completed.stdout)[-1600:]}")
    return _last_json(completed.stdout)


def compile_pond(*, run_dir: Path, env_file: str, backend: str | None = None,
                 db: str = DEFAULT_LOCAL_DB, set_id: str | None = None, limit: int = RETRIEVAL_LIMIT,
                 client: Any | None = None) -> Path:
    """Compile the pending query into a payload; `limit` caps retrieval for this pond and is
    carried on the pending payload so run-pond executes the same cap."""
    results = _read_json(run_dir / "results.json")
    if results.get("status") != "ready_to_compile" or not results.get("pending_query"):
        raise ValueError("search has no query ready to compile")
    pond_n = max((int(row.get("pond_n") or 0) for row in results.get("iterations") or []), default=0) + 1
    if pond_n > MAX_PONDS:
        raise ValueError("search already reached the four-pond cap")
    query = str(results["pending_query"]["query"])
    pond_dir = run_dir / "ponds" / f"pond-{pond_n:02d}"
    prepare_dir = pond_dir / "prepare"
    backend = _decision_backend(run_dir, backend)
    set_id, db = _approved_retrieval(run_dir, backend, db, set_id)
    result = _run_command([
        sys.executable, str(PIPELINE), "prepare", "--query", query,
        "--env-file", env_file, "--output-dir", str(prepare_dir),
        "--expand-model", models.SEARCH_EXPAND, "--expand-reasoning-effort", models.SEARCH_EXPAND_EFFORT,
        "--timeout", "600",
        "--limit", str(limit),
        *(["--set-id", set_id] if set_id else []),
        *_backend_args(backend, db),
    ], run_dir=run_dir, log=pond_dir / "compile.log",
       stage=f"search_harness.pond_{pond_n:02d}.compile", timeout=660)
    payload = _read_json(resolve_artifact_path(result["payload_json"]))
    validate_standard_traits(payload)
    results["brief"]["geography"] = query_location_label({key: value for key, value in payload["role_search_filters"].items()
                                                        if key in LOCATION_FIELDS})
    load_env_file(Path(env_file))
    _apply_retrieval_scope(payload, backend=backend, set_id=set_id)
    payload, pattern_edits = _llm_pattern_defaults(
        payload=payload, results=results, run_dir=run_dir,
        pond_n=pond_n, query=query, client=client)
    _price_usage_log(run_dir / "usage.jsonl")
    validate_standard_traits(payload)
    payload_path = pond_dir / "payload.json"
    _write_json(payload_path, payload)
    results["pending_payload"] = {
        "pond_n": pond_n, "query": query, "payload_json": str(payload_path),
        "ledger": str(prepare_dir / "pipeline.ledger.json"), "payload": payload,
        "rerank_exclusions": [], "rerank_only": False, "limit": limit,
        "pattern_default_edits": pattern_edits, "proposed_payload": deepcopy(payload),
    }
    results["status"] = "awaiting_payload_review"
    _save(results, run_dir)
    return run_dir / "results.json"


def review_payload(*, run_dir: Path, payload_path: Path | None = None,
                   rerank_exclusions: Sequence[str] = (), human_reviewed: bool = False) -> Path:
    results = _read_json(run_dir / "results.json")
    if results.get("status") != "awaiting_payload_review" or not results.get("pending_payload"):
        raise ValueError("search has no compiled payload awaiting review")
    pending = dict(results["pending_payload"])
    target = Path(str(pending["payload_json"]))
    reviewed = _read_json(payload_path or target)
    validate_standard_traits(reviewed)
    exclusions = list(dict.fromkeys(" ".join(str(value).split()) for value in rerank_exclusions
                                    if str(value).strip()))
    _write_json(target, reviewed)
    proposed = pending.get("proposed_payload") or pending.get("payload") or {}
    human_delta = _edit_delta(
        _input_snapshot(str(pending["query"]), proposed, []),
        _input_snapshot(str(pending["query"]), reviewed, exclusions),
    )
    pending["human_edit_delta"] = human_delta if any((
        human_delta.get("query"), human_delta.get("traits_added"), human_delta.get("traits_removed"),
        human_delta.get("filters"), human_delta.get("rerank_exclusions"),
    )) else None
    pending["payload"] = reviewed
    pending["rerank_exclusions"] = exclusions
    pending["human_reviewed"] = human_reviewed
    results["pending_payload"] = pending
    results["status"] = "ready_to_rerank" if pending.get("rerank_only") else "ready_to_run"
    _save(results, run_dir)
    return run_dir / "results.json"


def _evaluation_text(text: str, exclusions: Sequence[str]) -> str:
    if exclusions:
        text += "\n\nRecruiter rerank exclusions: candidates primarily specializing in "
        text += "; ".join(exclusions) + " are not a fit for this search."
    return text


def _profiles(path_text: Any) -> dict[str, dict[str, Any]]:
    path = resolve_artifact_path(path_text)
    if not path.is_file():
        return {}
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as handle:
        return {str(row["person_id"]): row for row in (json.loads(line) for line in handle if line.strip())
                if row.get("person_id")}


def _level(title: Any) -> str:
    text = " ".join(str(title or "").lower().split())
    rules = (
        (r"\b(founder|owner|partner|chief|cto|ceo|cfo|coo)\b", "Founder / C-suite"),
        (r"\b(vp|vice president)\b", "VP"), (r"\b(director|head of)\b", "Director / Head"),
        (r"\bmanager\b", "Manager"), (r"\b(staff|principal)\b", "Staff / Principal"),
        (r"\bsenior\b", "Senior"), (r"\b(junior|associate|analyst|intern)\b", "Early career"),
    )
    return next((label for pattern, label in rules if re.search(pattern, text)), "Unspecified")


def _recent_roles(profile: Mapping[str, Any]) -> list[dict[str, Any]]:
    roles = []
    for row in (profile.get("positions") or [])[:3]:
        if not isinstance(row, Mapping):
            continue
        description = " ".join(str(
            row.get("description") or row.get("dense_text") or "").split())[:1200]
        role = {
            "title": str(row.get("title") or row.get("position_title") or "").strip(),
            "company": str(row.get("company_name") or row.get("company") or "").strip(),
            "start_date": row.get("start_date"), "end_date": row.get("end_date"),
            "description": description,
            "company_description": " ".join(str(
                row.get("company_description") or "").split())[:600],
            "company_sector_types": row.get("company_sector_types"),
            "company_entity_types": row.get("company_entity_types"),
            "company_stage": row.get("company_stage"),
            "company_headcount": row.get("company_headcount"),
            "company_funding_total": row.get("company_funding_total"),
            "role_track": row.get("role_track"),
            "role_ids": row.get("role_ids") or [],
            "seniority_band": row.get("seniority_band"),
        }
        roles.append({key: value for key, value in role.items() if value not in (None, "")})
    return roles


def _education(profile: Mapping[str, Any]) -> list[dict[str, Any]]:
    schools = []
    for row in (profile.get("education") or [])[:3]:
        if not isinstance(row, Mapping):
            continue
        school = {
            "school": str(row.get("school_name") or "").strip(),
            "degree": str(row.get("degree") or "").strip(),
            "field": str(row.get("field_of_study") or "").strip(),
            "start_year": row.get("start_year"), "end_year": row.get("end_year"),
        }
        schools.append({key: value for key, value in school.items() if value not in (None, "")})
    return schools


def _trait_scores(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return {}
    return dict(value) if isinstance(value, Mapping) else {}


def _rerank_score(row: Mapping[str, Any]) -> float:
    value = row.get("final_score")
    return float(value if value is not None else row.get("score") or 0)


def _review_candidates(rows: Sequence[Mapping[str, Any]],
                       profiles: Mapping[str, Mapping[str, Any]],
                       company_contexts: Sequence[Mapping[str, Any]] = (),
                       company_refs: Sequence[Mapping[str, Any]] = ()) -> list[dict[str, Any]]:
    candidates = []
    for index, row in enumerate(rows):
        person = str(row.get("person_id") or "")
        profile = profiles.get(person) or {}
        title = row.get("current_titles") or profile.get("current_title")
        context = company_contexts[index] if index < len(company_contexts) else {}
        positions = [position for position in profile.get("positions") or []
                     if isinstance(position, Mapping)]
        current_position = next(
            (position for position in positions if position.get("is_current")),
            positions[0] if positions else {},
        )
        candidates.append({
            "person": person, "name": row.get("name") or profile.get("name"),
            "title": title,
            "company": row.get("current_companies") or profile.get("current_company"),
            "location": row.get("location") or profile.get("location") or profile.get("city"),
            "linkedin_url": row.get("linkedin_url") or profile.get("linkedin_url"),
            "score": round(float(row.get("final_score") or 0), 4),
            "cross_encoder_score": row.get("cross_encoder_score"),
            "cross_encoder_score_1_to_5": row.get("cross_encoder_score_1_to_5"),
            "cross_encoder_expected_rating": row.get("cross_encoder_expected_rating"),
            "cross_encoder_score_type": row.get("cross_encoder_score_type"),
            "cross_encoder_threshold": row.get("cross_encoder_threshold"),
            "cross_encoder_passed": row.get("cross_encoder_passed"),
            "cross_encoder_status": row.get("cross_encoder_status"),
            "cross_encoder_model": row.get("cross_encoder_model"),
            "source_operator": row.get("source_operator"),
            "source_channel": row.get("source_channel"),
            "current_company_headcount": context.get("headcount", current_position.get("company_headcount")),
            "current_company_stage": context.get("stage", current_position.get("company_stage")),
            "current_role_ids": current_position.get("role_ids") or [],
            "current_company_description": " ".join(str(
                current_position.get("company_description") or "").split())[:600],
            "current_company_sector_types": current_position.get("company_sector_types") or [],
            "current_company_entity_types": current_position.get("company_entity_types") or [],
            "current_company_funding": context.get("funding", current_position.get("company_funding_total")),
            "current_company_funding_basis": context.get("funding_basis"),
            "current_company_funding_date": context.get("funding_date"),
            "company_timing": ((company_refs[index].get("company_timing")
                                if index < len(company_refs) else None) or "current"),
            "current_position_start_date": (company_refs[index].get("current_position_start_date")
                                            if index < len(company_refs) else None),
            "months_in_seat": (company_refs[index].get("months_in_seat")
                               if index < len(company_refs) else None),
            "recent_roles": _recent_roles(profile),
            "education": _education(profile),
            "company_card_id": None,
            "trait_scores": _trait_scores(row.get("trait_scores")),
            "reason": " ".join(str(row.get("overall_reasoning") or "").split())[:900],
        })
    return candidates


def _candidate_judgment_eligible(candidate: Mapping[str, Any]) -> bool:
    if candidate.get("cross_encoder_score_type") == QUALIFICATION_SCORE_TYPE:
        return (candidate.get("cross_encoder_status") == "ok"
                and candidate.get("cross_encoder_passed") is True)
    score = candidate.get("cross_encoder_score_1_to_5")
    if score is None:
        raw = candidate.get("cross_encoder_score")
        if isinstance(raw, (int, float)) and math.isfinite(raw):
            score = score_1_to_5(raw)
    return (candidate.get("cross_encoder_status") == "ok"
            and isinstance(score, (int, float)) and math.isfinite(score) and score >= 3)


def _judge_jd_text(run_dir: Path) -> str:
    """Use the already-cleaned structured JD when present to cut noise/tokens; else raw jd.txt."""
    cleaned_dir = run_dir / "structured-jd"
    if cleaned_dir.is_dir():
        cleaned = sorted(cleaned_dir.glob("*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
        for path in cleaned:
            text = path.read_text(encoding="utf-8").strip()
            if text:
                return text
    return (run_dir / "jd.txt").read_text(encoding="utf-8")


def _annotate_candidate_judgments(*, candidates: Sequence[Mapping[str, Any]],
                              profiles: Mapping[str, Mapping[str, Any]], results: dict[str, Any],
                              run_dir: Path, pond_n: int, context: Mapping[str, Any],
                              pond_query: str, client: Any | None = None) -> list[dict[str, Any]]:
    annotated = [{**candidate, "candidate_judgment": None} for candidate in candidates]
    eligible = [index for index, candidate in enumerate(candidates)
                if _candidate_judgment_eligible(candidate)]
    if not eligible:
        return annotated

    jd = _judge_jd_text(run_dir)
    hiring_company = results.get("hiring_company_context") or results.get("hiring_company") or {}
    checkpoint_dir = run_dir / "ponds" / f"pond-{pond_n:02d}" / "candidate-judgments"
    os.environ["POWERPACKS_USAGE_LOG"] = str(run_dir / "usage.jsonl")
    os.environ["POWERPACKS_USAGE_STAGE"] = f"search_harness.pond_{pond_n:02d}.candidate_judgments"
    os.environ["OPENAI_SERVICE_TIER"] = "flex"
    active_domain_model = domain_model()
    active_domain_effort = domain_effort()

    async def annotate_all() -> list[dict[str, Any]]:
        slots = max(1, min(CANDIDATE_JUDGE_CONCURRENCY, len(eligible) * 2))
        semaphore = asyncio.Semaphore(slots)
        api_client = client or make_async_openai_client(
            os.environ.get("OPENAI_API_KEY"),
            timeout=600,
            http2=True,
            max_connections=max(64, slots + 16),
        )

        async def annotate_one(index: int, dimension: str) -> tuple[int, str, Any, dict[str, Any]]:
            candidate = candidates[index]
            profile = profiles.get(str(candidate["person"])) or {}
            judge_dimension = "opportunity" if dimension == "opportunity_review" else dimension
            request = candidate_judge_request(
                dimension=judge_dimension, opportunity_review=dimension == "opportunity_review",
                jd=jd, candidate={**profile, **{
                    key: value for key, value in candidate.items()
                    if key.startswith("current_company_") and value is not None}},
                hiring_company=hiring_company, pond_query=pond_query,
                target_level=context.get("target_level"), comp_band=context.get("comp_band"),
                as_of=str(results["created_at"])[:10])
            input_sha = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
            checkpoint = checkpoint_dir / f"{input_sha}.json"
            record = _read_json(checkpoint) if checkpoint.is_file() else {}
            cached = record.get("input_sha") == input_sha and bool(record.get("raw"))
            if not cached:
                async with semaphore:
                    response = await create_chat_completion_resilient(api_client, **request)
                record = {"input_sha": input_sha, "raw": response.choices[0].message.content or "{}",
                          "finish_reason": getattr(response.choices[0], "finish_reason", None),
                          "usage": response_usage(response)}
                _write_json(checkpoint, record)
            provenance = {
                "candidate_index": index, "dimension": dimension, "input_sha": input_sha,
                "checkpoint": str(checkpoint), "cached": cached, "model": request["model"],
                "reasoning_effort": request["reasoning_effort"], "usage": record.get("usage", {})}
            try:
                if record.get("finish_reason") == "length":
                    raise ValueError("Judge response exceeded completion token limit")
                judgment = parse_candidate_judge(str(record["raw"]), judge_dimension)
            except (ValueError, TypeError) as exc:
                provenance["error"] = f"{type(exc).__name__}: {exc}"
                judgment = None
            return index, dimension, judgment, provenance

        async def guarded(index: int, dimension: str) -> tuple[int, str, Any, dict[str, Any]]:
            try:
                return await annotate_one(index, dimension)
            except Exception as exc:
                if dimension == "opportunity":
                    m, e = models.JD_OPPORTUNITY, models.JD_OPPORTUNITY_EFFORT
                elif dimension == "opportunity_review":
                    m, e = models.JD_OPPORTUNITY_REVIEW, models.JD_OPPORTUNITY_REVIEW_EFFORT
                else:
                    m, e = active_domain_model, active_domain_effort
                return index, dimension, None, {
                    "candidate_index": index, "dimension": dimension,
                    "model": m, "reasoning_effort": e,
                    "error": f"{type(exc).__name__}: {exc}"}

        records: list[dict[str, Any]] = []

        def handle(value: tuple[int, str, Any, dict[str, Any]]) -> None:
            index, dimension, judgment, record = value
            if annotated[index]["candidate_judgment"] is None:
                annotated[index]["candidate_judgment"] = {
                    "domain": None, "opportunity": None, "overall_score": None,
                    "model": f"{active_domain_model} + {models.JD_OPPORTUNITY}", "models": {}, "status": "ok"}
            combined = annotated[index]["candidate_judgment"]
            combined[dimension] = judgment
            combined["models"][dimension] = record["model"]
            if dimension == "opportunity":
                combined["opportunity_initial"] = judgment
                combined["models"]["opportunity_initial"] = record["model"]
                if judgment and judgment["cap"] == 2:
                    combined["opportunity"] = None
            elif dimension == "opportunity_review":
                combined["opportunity"] = judgment
                combined["models"]["opportunity"] = record["model"]
            if judgment is None:
                combined["status"] = "error"
            if combined["domain"] and combined["opportunity"]:
                dom = combined["domain"]
                raw_score = dom["score"]
                screen_expected = candidates[index].get("cross_encoder_expected_rating")
                if raw_score is not None and screen_expected is not None:
                    blended = blend_jd_screen_and_domain(
                        screen_expected_rating=screen_expected,
                        domain_score=raw_score,
                        domain_fit_0_100=dom.get("fit_0_100"),
                    )
                    combined["domain_blended_score"] = blended["blended_score"]
                    effective_score = blended["blended_rating_1_to_5"]
                else:
                    effective_score = raw_score
                combined["overall_score"] = (
                    min(effective_score, combined["opportunity"]["cap"])
                    if effective_score is not None
                    else None
                )
            records.append(record)

        async def run_opportunity_pipeline(index: int) -> None:
            # Per-candidate Wave 2 pipelining: trigger opportunity_review immediately on cap == 2
            # without waiting for every other candidate's slowest domain call.
            res = await guarded(index, "opportunity")
            handle(res)
            if (res[2] or {}).get("cap") == 2:
                rev = await guarded(index, "opportunity_review")
                handle(rev)

        async def run_domain_one(index: int) -> None:
            handle(await guarded(index, "domain"))

        try:
            if len(eligible) > 1:
                # 1-candidate cache warmup (domain + opportunity concurrently) before fanning out
                first = eligible[0]
                await asyncio.gather(run_domain_one(first), run_opportunity_pipeline(first))
                rest = eligible[1:]
                await asyncio.gather(
                    *(run_domain_one(idx) for idx in rest),
                    *(run_opportunity_pipeline(idx) for idx in rest),
                )
            else:
                first = eligible[0]
                await asyncio.gather(run_domain_one(first), run_opportunity_pipeline(first))
        finally:
            if client is None:
                await api_client.close()
        return sorted(records, key=lambda record: record["candidate_index"])

    checkpoints = asyncio.run(annotate_all())
    raw_record = {"kind": "candidate_judgment", "pond_n": pond_n, "checkpoints": checkpoints}
    raw_responses = results.setdefault("raw_model_responses", [])
    prior = next((index for index, row in enumerate(raw_responses)
                  if row.get("kind") == "candidate_judgment" and row.get("pond_n") == pond_n), None)
    if prior is None:
        raw_responses.append(raw_record)
    else:
        raw_responses[prior] = raw_record
    _price_usage_log(run_dir / "usage.jsonl")
    _save(results, run_dir)
    return annotated


def _annotate_pin_confidence(*, candidates: Sequence[Mapping[str, Any]],
                             profiles: Mapping[str, Mapping[str, Any]], results: dict[str, Any],
                             run_dir: Path, pond_n: int, judge_client: Any | None = None,
                             http: Any | None = None) -> list[dict[str, Any]]:
    """Taste for every judged candidate; pin verdict for overall 4/5. All concurrent."""
    rows = [dict(candidate) for candidate in candidates]
    judged = [index for index, row in enumerate(rows) if row.get("candidate_judgment")]
    if not judged:
        return rows
    for index in judged:
        rows[index].update(dict.fromkeys(PIN_FIELDS))
    pinnable = [index for index in judged
                if rows[index]["candidate_judgment"].get("overall_score") in pin_confidence.PIN_ELIGIBLE_OVERALL]
    jd = _judge_jd_text(run_dir)
    hiring_company = results.get("hiring_company_context") or results.get("hiring_company") or {}
    as_of = str(results["created_at"])[:10]
    checkpoint_dir = run_dir / "ponds" / f"pond-{pond_n:02d}" / "pin-confidence"
    keys = {name: os.environ.get(name) for name in ("POWERSET_API_KEY", "OPENAI_API_KEY")}
    urls = {index: pin_confidence.canonical_linkedin(rows[index].get("linkedin_url")) for index in judged}
    os.environ["POWERPACKS_USAGE_LOG"] = str(run_dir / "usage.jsonl")
    os.environ["POWERPACKS_USAGE_STAGE"] = f"search_harness.pond_{pond_n:02d}.pin_confidence"

    def state(index: int) -> dict[str, Any]:
        return pin_confidence.candidate_state(
            jd=jd, profile=profiles.get(str(rows[index]["person"])) or {}, candidate=rows[index],
            hiring_company=hiring_company, as_of=as_of)

    def checkpoint_for(prefix: str, request: Mapping[str, Any]) -> tuple[str, Path, dict[str, Any], bool]:
        input_sha = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        checkpoint = checkpoint_dir / f"{prefix}-{input_sha}.json"
        record = _read_json(checkpoint) if checkpoint.is_file() else {}
        return input_sha, checkpoint, record, record.get("input_sha") == input_sha and bool(record.get("raw"))

    async def annotate_all() -> list[dict[str, Any]]:
        judge_semaphore = asyncio.Semaphore(CANDIDATE_JUDGE_CONCURRENCY)
        judge = judge_client or (
            make_async_openai_client(
                keys["OPENAI_API_KEY"],
                timeout=600,
                http2=True,
                max_connections=max(64, CANDIDATE_JUDGE_CONCURRENCY + 16),
            )
            if keys["OPENAI_API_KEY"]
            else None
        )
        client = http or httpx.AsyncClient(timeout=TASTE_TIMEOUT_SECONDS)

        async def taste(batch: list[str]) -> tuple[None, str, Any, dict[str, Any]]:
            scores = await pin_confidence.fetch_taste(client, batch, keys["POWERSET_API_KEY"])
            return None, "taste", scores, {"kind": "taste", "requested": len(batch),
                                           "scored": sum(score is not None for score in scores.values())}

        async def judge_one(index: int) -> tuple[int, str, Any, dict[str, Any]]:
            request = pin_confidence.judge_request(state(index))
            input_sha, checkpoint, record, cached = checkpoint_for("judge", request)
            if not cached:
                async with judge_semaphore:
                    response = await create_chat_completion_resilient(judge, **request)
                record = {"input_sha": input_sha, "raw": response.choices[0].message.content or "",
                          "finish_reason": getattr(response.choices[0], "finish_reason", None),
                          "usage": response_usage(response)}
                _write_json(checkpoint, record)
            provenance = {"candidate_index": index, "kind": "judge", "model": models.JD_PIN,
                          "input_sha": input_sha, "checkpoint": str(checkpoint), "cached": cached,
                          "usage": record.get("usage", {})}
            try:
                if record.get("finish_reason") == "length":
                    raise ValueError("Pin judgment exceeded completion token limit")
                verdict = pin_confidence.parse_judgment(str(record["raw"]))
            except (ValueError, TypeError) as exc:
                provenance["error"] = f"{type(exc).__name__}: {exc}"
                verdict = None
            return index, "judge", verdict, provenance

        async def guarded(kind: str, coro: Any, index: int | None = None) -> tuple[int | None, str, Any, dict[str, Any]]:
            try:
                return await coro
            except Exception as exc:
                return index, kind, None, {"candidate_index": index, "kind": kind,
                                           "error": f"{type(exc).__name__}: {exc}"}

        records: list[dict[str, Any]] = []

        def handle(value: tuple[int | None, str, Any, dict[str, Any]]) -> None:
            index, kind, payload, record = value
            records.append(record)
            if kind == "taste":
                for row_index, url in urls.items():
                    if url in (payload or {}):
                        rows[row_index]["taste_score"] = payload[url]
                return
            judgment = {"model": models.JD_PIN, "decision": None, "reason": "", "status": "ok"}
            if payload is None:
                judgment["status"] = "error"
            else:
                judgment.update(decision=payload["decision"], reason=payload["reason"])
                rows[index]["pin_confidence"] = payload["priority"]
            rows[index]["pin_judgment"] = judgment

        taste_tasks = []
        wanted = sorted({url for url in urls.values() if url})
        if keys["POWERSET_API_KEY"]:
            taste_tasks = [guarded("taste", taste(wanted[start:start + pin_confidence.TASTE_BATCH_URLS]))
                           for start in range(0, len(wanted), pin_confidence.TASTE_BATCH_URLS)]
        else:
            records.append({"kind": "taste", "error": "POWERSET_API_KEY is not set"})
        if judge is None:
            records.append({"kind": "judge", "error": "OPENAI_API_KEY is not set"})
        try:
            if judge is not None and len(pinnable) > 1:
                # Warm up explicit prompt cache on 1 pin candidate concurrently with Taste fetches,
                # then fan out remaining pin candidates so they hit the warm prefix cache!
                first_pin = pinnable[0]
                await drain_pool(taste_tasks + [guarded("judge", judge_one(first_pin), first_pin)], handle)
                await drain_pool([guarded("judge", judge_one(idx), idx) for idx in pinnable[1:]], handle)
            else:
                tasks = list(taste_tasks)
                if judge is not None:
                    tasks += [guarded("judge", judge_one(idx), idx) for idx in pinnable]
                await drain_pool(tasks, handle)
        finally:
            if judge_client is None and judge is not None:
                await judge.close()
            if http is None:
                await client.aclose()
        return sorted(records, key=lambda record: record.get("candidate_index") if record.get("candidate_index") is not None else -1)

    checkpoints = asyncio.run(annotate_all())
    for record in checkpoints:
        if record.get("candidate_index") is None and record.get("error"):
            print(f"[pin-confidence] {record['kind']}: {record['error']}", file=sys.stderr)
    raw_record = {"kind": "pin_confidence", "pond_n": pond_n, "checkpoints": checkpoints}
    raw_responses = results.setdefault("raw_model_responses", [])
    prior = next((index for index, row in enumerate(raw_responses)
                  if row.get("kind") == "pin_confidence" and row.get("pond_n") == pond_n), None)
    if prior is None:
        raw_responses.append(raw_record)
    else:
        raw_responses[prior] = raw_record
    _price_usage_log(run_dir / "usage.jsonl")
    _save(results, run_dir)
    return rows


def pin_saved(*, run_dir: Path, env_file: str, pond: int | None = None) -> Path:
    """Add pin confidence and taste to saved judged candidates; never searches or re-judges."""
    load_env_file(Path(env_file))
    results = _read_json(run_dir / "results.json")
    iterations = list(results.get("iterations") or [])
    if pond is not None:
        iterations = [row for row in iterations if int(row.get("pond_n") or 0) == pond][-1:]
    for iteration in iterations:
        artifacts = (iteration.get("arm") or {}).get("artifacts") or {}
        iteration["shortlist_grades"] = _annotate_pin_confidence(
            candidates=iteration["shortlist_grades"], profiles=_profiles(artifacts.get("profiles_path")),
            results=results, run_dir=run_dir, pond_n=int(iteration["pond_n"]))
    _save(results, run_dir)
    return run_dir / "results.json"


def _top_counts(values: Sequence[str], limit: int = 10) -> dict[str, int]:
    return dict(Counter(value for value in values if value).most_common(limit))


def _score_histogram(rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    histogram: Counter[str] = Counter()
    for row in rows:
        score = _rerank_score(row)
        band = ("0.9+" if score >= .9 else "0.8-0.9" if score >= .8 else
                "0.7-0.8" if score >= .7 else "0.6-0.7" if score >= .6 else "below 0.6")
        histogram[band] += 1
    return {band: histogram[band] for band in SCORE_BANDS}


def _pool_stats(rows: Sequence[Mapping[str, Any]], reviewed_count: int) -> dict[str, Any]:
    companies = [part.strip() for row in rows
                 for part in str(row.get("current_companies") or row.get("company") or "").split(";")
                 if part.strip()]
    histogram = _score_histogram(rows)
    return {
        "reviewed_count": reviewed_count, "result_count": len(rows),
        "score_histogram": histogram,
        "level_mix": _top_counts([_level(row.get("current_titles") or row.get("title"))
                                  for row in rows]),
        "geo_mix": _top_counts([str(row.get("location") or "Unknown") for row in rows]),
        "top_companies": _top_counts(companies),
        "diagnosis_note": f"Retrieved {len(rows)}; reviewed {reviewed_count}. Score bands: {histogram}.",
    }


def _input_snapshot(query: str, payload: Mapping[str, Any], exclusions: Sequence[str]) -> dict[str, Any]:
    filters = payload.get("role_search_filters") or {}
    return {
        "query": query, "traits": deepcopy(payload.get("traits") or []),
        "filters": {key: deepcopy(filters.get(key)) for key in EDITABLE_FILTER_FIELDS if key in filters},
        "rerank_exclusions": list(exclusions),
    }


def _edit_delta(previous: Mapping[str, Any], current: Mapping[str, Any]) -> dict[str, Any]:
    prior_traits = {(str(row.get("value") or ""), str(row.get("temporal") or ""),
                     str(row.get("meaning") or "")) for row in previous.get("traits") or []}
    current_traits = {(str(row.get("value") or ""), str(row.get("temporal") or ""),
                       str(row.get("meaning") or "")) for row in current.get("traits") or []}
    old_filters, new_filters = previous.get("filters") or {}, current.get("filters") or {}
    return {
        "query": ({"from": previous.get("query"), "to": current.get("query")}
                  if previous.get("query") != current.get("query") else None),
        "traits_added": [list(row) for row in sorted(current_traits - prior_traits)],
        "traits_removed": [list(row) for row in sorted(prior_traits - current_traits)],
        "filters": {key: {"from": old_filters.get(key), "to": new_filters.get(key)}
                    for key in EDITABLE_FILTER_FIELDS if old_filters.get(key) != new_filters.get(key)},
        "rerank_exclusions": ({"from": previous.get("rerank_exclusions") or [],
                               "to": current.get("rerank_exclusions") or []}
                              if (previous.get("rerank_exclusions") or []) !=
                                 (current.get("rerank_exclusions") or []) else None),
    }


def _result_delta(previous: Mapping[str, Any] | None, current: Mapping[str, Any]) -> dict[str, Any]:
    old = ((previous or {}).get("pool_stats") or {}).get("score_histogram") or {}
    new = (current.get("pool_stats") or {}).get("score_histogram") or {}
    return {"score_histogram": {band: int(new.get(band) or 0) - int(old.get(band) or 0)
                                for band in SCORE_BANDS}, "gt_reviewed": None}


def _pond_costs(run_dir: Path) -> dict[int, float]:
    path = run_dir / "usage.jsonl"
    if not path.is_file():
        return {}
    costs: Counter[int] = Counter()
    for row in (json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()):
        match = re.search(r"pond_(\d+)", str(row.get("stage") or ""))
        if match:
            costs[int(match.group(1))] += float(row.get("cost_usd") or 0)
    return {pond: round(cost, 6) for pond, cost in costs.items()}


def _team_candidates(results: Mapping[str, Any]) -> list[dict[str, Any]]:
    shown = {_candidate_key(row): str(row["person"])
             for row in ((results.get("summary") or {}).get("groups") or {}).get("") or []}
    candidates = {}
    for iteration in results.get("iterations") or []:
        profiles = _profiles(((iteration.get("arm") or {}).get("artifacts") or {}).get("profiles_path"))
        for row in iteration.get("shortlist_grades") or []:
            if (row.get("cross_encoder_score_type") != QUALIFICATION_SCORE_TYPE
                    or row.get("cross_encoder_status") != "ok"
                    or row.get("cross_encoder_passed") is not True):
                continue
            person_id = shown.get(_candidate_key(row))
            profile = profiles.get(str(row.get("person") or "")) or {}
            if person_id and profile.get("positions"):
                candidates[person_id] = {
                    "person_id": person_id, "linkedin_url": row.get("linkedin_url") or "",
                    "positions": profile["positions"]}
    return list(candidates.values())


def _record_team_usage(run_dir: Path, pond_n: int, team: dict[str, Any]) -> None:
    usage_path = run_dir / "usage.jsonl"
    prior_usage = (usage_path.read_text().splitlines() if usage_path.is_file() else [])
    recorded = any(str(json.loads(line).get("stage") or "").endswith(".team_similarity.employees")
                   for line in prior_usage if line.strip())
    if team.get("embedding_usage_tokens") and not recorded:
        append_usage_row({
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "model": models.EMBEDDING,
            "stage": f"search_harness.pond_{pond_n:02d}.team_similarity.employees",
            "prompt_tokens": team["embedding_usage_tokens"],
            "cached_tokens": 0, "cache_write_tokens": 0,
            "completion_tokens": 0, "reasoning_tokens": 0,
        }, log_path=str(usage_path))


def _finish_team(run_dir: Path, results: dict[str, Any], future) -> None:
    try:
        team = future.result()
        pond_n = int(results["iterations"][-1]["pond_n"])
        _record_team_usage(run_dir, pond_n, team)
        employees = [row for row in team["employees"] if row.get("embedding_status") == "ready"]
        errors = sum(row.get("embedding_status") == "error" for row in team["employees"])
        people = _team_candidates(results)
        if not employees:
            team_similarity.save_status(run_dir, "no_team_history", "No stored staff work histories",
                                        team_count=len(team["employees"]))
            return
        if not people:
            team_similarity.save_status(run_dir, "no_ce_pass", "No screened candidates with work history",
                                        team_count=len(team["employees"]))
            return
        pond_n = int(results["iterations"][-1]["pond_n"])
        os.environ["POWERPACKS_USAGE_STAGE"] = f"search_harness.pond_{pond_n:02d}.team_similarity"
        vectors = team_similarity.embed_candidates(people, run_dir)
        scores = team_similarity.rank(people, employees, vectors)
        _write_json(run_dir / "team-similarity.json", scores)
        reason = f"Partial staff coverage: {errors} embedding errors" if errors else ""
        team_similarity.save_status(run_dir, "ready", reason, team_count=len(team["employees"]),
                                    team_history_count=len(employees), candidate_count=len(scores))
    except Exception as exc:
        team_similarity.save_status(run_dir, "unavailable", f"{type(exc).__name__}: {exc}")
    finally:
        _price_usage_log(run_dir / "usage.jsonl")
        pond_n = int(results["iterations"][-1]["pond_n"])
        results["iterations"][-1]["cost_usd"] = _pond_costs(run_dir).get(pond_n, 0.0)
        _save(results, run_dir)


def run_pond(*, run_dir: Path, env_file: str, backend: str | None = None,
             db: str = DEFAULT_LOCAL_DB, set_id: str | None = None,
             capability_judge: str = "luna",
             client: Any | None = None) -> Path:
    if capability_judge not in {"terra", "luna"}:
        raise ValueError("capability_judge must be terra or luna")
    results = scrub_results(_read_json(run_dir / "results.json"), default_limit=RETRIEVAL_LIMIT)
    if results.get("status") not in {"ready_to_run", "ready_to_rerank"} or not results.get("pending_payload"):
        raise ValueError("search has no reviewed payload ready to run")
    pending = dict(results["pending_payload"])
    load_env_file(Path(env_file))
    pond_n = int(pending["pond_n"])
    pond_dir = run_dir / "ponds" / f"pond-{pond_n:02d}"
    backend = _decision_backend(run_dir, backend)
    set_id, db = _approved_retrieval(run_dir, backend, db, set_id)
    payload = _read_json(Path(str(pending["payload_json"])))
    _apply_retrieval_scope(payload, backend=backend, set_id=set_id)
    validate_standard_traits(payload)
    _write_json(Path(str(pending["payload_json"])), payload)
    command = [
        sys.executable, str(PIPELINE), "run", "--ledger", str(pending["ledger"]),
        "--env-file", env_file, "--execute-approved",
        "--model", models.SEARCH_JD_SCREEN if capability_judge == "luna" else models.JD_CAPABILITY,
        "--reasoning-effort", "none" if capability_judge == "luna" else models.JD_CAPABILITY_EFFORT,
        "--jd-file", str(run_dir / "jd.txt"), "--job-title", results["title"],
        "--job-company", results["company"],
        "--capability-judge", capability_judge,
        "--jd-cleaner-output-dir", str(run_dir / "structured-jd"),
        "--limit", str(int(pending["limit"])), *_backend_args(backend, db),
    ]
    if pending.get("rerank_exclusions"):
        command += ["--evaluation-query", _evaluation_text(
            str(pending["query"]), pending["rerank_exclusions"])]
    if pending.get("rerank_only"):
        command.append("--force-llm")
    else:
        command += ["--query", str(pending["query"]), "--payload-json", str(pending["payload_json"])]
    os.environ["POWERPACKS_USAGE_LOG"] = str(run_dir / "usage.jsonl")
    os.environ["OPENAI_SERVICE_TIER"] = "flex"
    team_future = None
    team_executor = None
    if backend == "powerset" and capability_judge == "luna":
        try:
            ref = results.get("hiring_company_ref") or resolve_hiring_company_ref(
                results.get("hiring_company") or {}, results.get("url"))
            results["hiring_company_ref"] = ref
            domain = str(ref.get("verified_domain") or "")
            if domain:
                os.environ["POWERPACKS_USAGE_STAGE"] = f"search_harness.pond_{pond_n:02d}.team_department"
                team_executor = ThreadPoolExecutor(max_workers=1)
                team_similarity.save_status(run_dir, "preparing", "Refreshing team similarity")
                team_future = team_executor.submit(
                    team_similarity.prepare_team, domain, Path(env_file), run_dir,
                    jd=(run_dir / "jd.txt").read_text(encoding="utf-8"),
                    as_of=str(results["created_at"])[:10])
                team_executor.shutdown(wait=False)
            else:
                team_similarity.save_status(run_dir, "unavailable", "Hiring company domain unavailable")
        except Exception as exc:
            team_similarity.save_status(run_dir, "unavailable", f"Company lookup: {type(exc).__name__}: {exc}")
    elif backend == "local":
        team_similarity.save_status(run_dir, "unavailable", "Local-only search")
    try:
        result = _run_command(command, run_dir=run_dir, log=pond_dir / "run.log",
                              stage=f"search_harness.pond_{pond_n:02d}.run")
    except BaseException:
        if team_future is not None:
            try:
                _record_team_usage(run_dir, pond_n, team_future.result())
                _price_usage_log(run_dir / "usage.jsonl")
            except Exception as exc:
                team_similarity.save_status(run_dir, "unavailable", f"{type(exc).__name__}: {exc}")
        raise
    _price_usage_log(run_dir / "usage.jsonl")
    artifacts = {key: str(resolve_artifact_path(value))
                 for key, value in (result.get("artifacts") or {}).items()}
    rows_path = resolve_artifact_path(artifacts.get("jsonl"))
    if not rows_path.is_file():
        raise ValueError(f"search result JSONL is missing: {rows_path}")
    rows = [json.loads(line) for line in rows_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    rows.sort(key=lambda row: float(row.get("final_score") or 0), reverse=True)
    arm = {
        "key": f"pond_{pond_n:02d}", "query": str(pending["query"]),
        "payload_json": str(pending["payload_json"]), "ledger": str(pending["ledger"]),
        "limit": int(pending["limit"]),
        "traits": payload["traits"], "has_domain_intent": payload["has_domain_intent"],
        "result_count": len(rows), "artifacts": artifacts,
    }
    profiles = _profiles(artifacts.get("profiles_path"))
    below_threshold = bool(
        rows and _rerank_score(rows[0]) < REVIEW_SCORE_THRESHOLD)
    refs = [current_company_ref(
        profiles.get(str(row.get("person_id") or "")) or {}, row.get("current_companies"))
        for row in rows]
    judge_refs = [ref if _candidate_judgment_eligible(row) else {} for row, ref in zip(rows, refs)]
    company_contexts = []
    if any(_candidate_judgment_eligible(row) for row in rows):
        _ensure_hiring_company_context(results)
        company_contexts, rapidapi_stats = resolve_company_contexts(judge_refs)
        _merge_rapidapi_stats(results, rapidapi_stats)
    candidates = _review_candidates(rows, profiles, company_contexts, refs)
    candidates = _annotate_candidate_judgments(
        candidates=candidates, profiles=profiles, results=results, run_dir=run_dir, pond_n=pond_n,
        context=results, pond_query=str(pending["query"]), client=client)
    candidates = _annotate_pin_confidence(
        candidates=candidates, profiles=profiles, results=results, run_dir=run_dir, pond_n=pond_n)
    snapshot = _input_snapshot(str(pending["query"]), payload, pending.get("rerank_exclusions") or [])
    prior = results["iterations"][-1] if results.get("iterations") else None
    prior_input = (prior or {}).get("input") or {
        "query": str(results["frozen_initial_queries"][0]["query"]),
        "traits": [], "filters": {}, "rerank_exclusions": [],
    }
    iteration = {
        "jd_id": results["jd_id"], "epoch_n": len(results["iterations"]) + 1,
        "pond_n": pond_n, "query": str(pending["query"]),
        "payload_sha": hashlib.sha256(Path(str(pending["payload_json"])).read_bytes()).hexdigest(),
        "input": snapshot, "edit_delta": _edit_delta(prior_input, snapshot),
        "pattern_default_edits": deepcopy(pending.get("pattern_default_edits") or []),
        "human_edit_delta": deepcopy(pending.get("human_edit_delta")),
        "payload_reviewed": bool(pending.get("human_reviewed")),
        "pool_stats": _pool_stats(rows, len(candidates)), "diagnosis": None,
        "below_threshold": below_threshold,
        "human_override": None, "next_move": None, "shortlist_grades": candidates,
        "reviewed_count": len(candidates), "result_count": len(rows), "arm": arm,
        "cost_usd": _pond_costs(run_dir).get(pond_n, 0.0), "gt_recall": None,
    }
    iteration["result_delta"] = _result_delta(prior, iteration)
    if (result.get("summary") or {}).get("cross_encoder"):
        iteration["cross_encoder"] = result["summary"]["cross_encoder"]
    results["iterations"].append(iteration)
    results["pending_query"] = None
    results["pending_payload"] = None
    if pond_n >= MAX_PONDS and not pending.get("rerank_only"):
        iteration["next_move"] = {"action": "stop", "next_query": None,
                                  "rationale": "Four-pond cap reached; candidate quality is unreviewed."}
        results["status"] = "completed"
    else:
        results["status"] = "awaiting_diagnosis"
    results["summary"] = build_saved_search_summary(results, run_dir)
    attribution = HydratePersonAttribution(
        run_dir, env_file=Path(env_file), results=results,
    ).run()
    if attribution["status"] == "failed":
        error = str(attribution.get("error") or "Network attribution lookup failed")
        results["person_attribution_error"] = error
        print(f"[person-attribution] {error}", file=sys.stderr)
    else:
        results.pop("person_attribution_error", None)
    _save(results, run_dir)
    if team_future is not None:
        _finish_team(run_dir, results, team_future)
    return run_dir / "results.json"


def reannotate_saved(*, run_dir: Path, env_file: str, pond: int | None = None,
                     client: Any | None = None) -> Path:
    """Annotate candidate judgments from saved rerank rows; never searches."""
    load_env_file(Path(env_file))
    results = _read_json(run_dir / "results.json")
    iterations = list(results.get("iterations") or [])
    if pond is not None:
        iterations = [row for row in iterations if int(row.get("pond_n") or 0) == pond][-1:]
    for iteration in iterations:
        pond_n = int(iteration["pond_n"])
        artifacts = (iteration.get("arm") or {}).get("artifacts") or {}
        rows_path = resolve_artifact_path(artifacts.get("jsonl"))
        rows = [json.loads(line) for line in rows_path.read_text(encoding="utf-8").splitlines()
                if line.strip()]
        rows.sort(key=lambda row: float(row.get("final_score") or 0), reverse=True)
        profiles = _profiles(artifacts.get("profiles_path"))
        refs = [current_company_ref(
            profiles.get(str(row.get("person_id") or "")) or {}, row.get("current_companies"))
            for row in rows]
        judge_refs = [ref if _candidate_judgment_eligible(row) else {} for row, ref in zip(rows, refs)]
        contexts = []
        if any(_candidate_judgment_eligible(row) for row in rows):
            _ensure_hiring_company_context(results)
            contexts, stats = resolve_company_contexts(judge_refs)
            _merge_rapidapi_stats(results, stats)
        candidates = _review_candidates(rows, profiles, contexts, refs)
        saved = {str(row.get("person") or ""): row
                 for row in iteration.get("shortlist_grades") or []}
        for candidate in candidates:
            prior = saved.get(str(candidate.get("person") or "")) or {}
            if prior.get("fit_override"):
                candidate["fit_override"] = deepcopy(prior["fit_override"])
            for key, value in prior.items():
                if key.startswith("current_company_") and candidate.get(key) in (None, "", []):
                    candidate[key] = deepcopy(value)
        iteration["shortlist_grades"] = _annotate_candidate_judgments(
            candidates=candidates, profiles=profiles, results=results, run_dir=run_dir, pond_n=pond_n,
            context=results, pond_query=str(iteration["query"]), client=client)
        iteration["shortlist_grades"] = _annotate_pin_confidence(
            candidates=iteration["shortlist_grades"], profiles=profiles, results=results,
            run_dir=run_dir, pond_n=pond_n)
        iteration["pool_stats"] = _pool_stats(rows, len(iteration["shortlist_grades"]))
        iteration["reviewed_count"] = len(iteration["shortlist_grades"])
        iteration["below_threshold"] = bool(
            rows and _rerank_score(rows[0]) < REVIEW_SCORE_THRESHOLD)
    _price_usage_log(run_dir / "usage.jsonl")
    costs = _pond_costs(run_dir)
    for iteration in results.get("iterations") or []:
        iteration["cost_usd"] = costs.get(int(iteration["pond_n"]), 0.0)
    _save(results, run_dir)
    return run_dir / "results.json"


def next_move_context(results: Mapping[str, Any], iteration: Mapping[str, Any],
                      diagnosis: str | None, note: str,
                      user_requested_another_round: bool = False) -> dict[str, Any]:
    stats = iteration["pool_stats"]
    iterations = results.get("iterations") or []
    used = {str(row["query"]).casefold() for row in iterations}
    remaining = [row for row in results.get("frozen_initial_queries") or []
                 if str(row.get("query") or "").casefold() not in used]
    return {
        "job": {"title": results["title"], "hiring_company": results["company"] or "unknown",
                "destination_context": None},
        "current_query": iteration["query"], "frozen_brief": results["brief"],
        "pond_chain": [
            {
                "pond_n": int(row.get("pond_n") or 0),
                "query": str(row.get("query") or ""),
                "reviewed_count": int((row.get("pool_stats") or {}).get("reviewed_count") or 0),
                "diagnosis": (diagnosis if row is iteration and diagnosis else row.get("diagnosis")),
                "action": (row.get("next_move") or {}).get("action"),
            }
            for row in iterations
        ],
        "frozen_initial_queries_remaining": remaining,
        "relaxation_order": [
            "prefer one change at a time, but geography and population may change together",
            "the network is predominantly US-based, so expect non-US local ponds to be thin",
            "for non-US roles, widen country to region to global early and consider relocation-plausible US candidates",
            "broaden to someone who could feasibly do the work or a feeder career when useful",
            "never relax the defining capability",
            "use corpus_sparse when the available network is the limit",
        ],
        "human_diagnosis": ({"category": diagnosis, "note": note or None}
                            if diagnosis else None),
        "user_requested_another_round": user_requested_another_round,
        "retrieved_precedents": retrieve_next_moves(
            title=str(results.get("title") or ""), brief=results.get("brief") or {},
            query=str(iteration.get("query") or ""), diagnosis=diagnosis or ""),
        "pool": {key: stats[key] for key in
                 ("result_count", "reviewed_count", "score_histogram", "level_mix", "geo_mix", "top_companies")},
        "anonymized_observations": [
            {"title": row.get("title") or "unknown", "company": row.get("company") or "unknown"}
            for row in iteration.get("shortlist_grades") or []
        ][:20],
    }


def response_usage(response: Any) -> dict[str, Any]:
    usage = response.usage
    prompt_details = getattr(usage, "prompt_tokens_details", None)
    completion_details = getattr(usage, "completion_tokens_details", None)
    return {
        "model": str(getattr(response, "model", "")),
        "input_tokens": int(getattr(usage, "prompt_tokens", 0) or 0),
        "cached_tokens": int(getattr(prompt_details, "cached_tokens", 0) or 0),
        "output_tokens": int(getattr(usage, "completion_tokens", 0) or 0),
        "reasoning_tokens": int(getattr(completion_details, "reasoning_tokens", 0) or 0),
        "service_tier": str(getattr(response, "service_tier", "") or ""),
    }


def _parse_next_move(raw: str) -> dict[str, Any]:
    proposal = json.loads(raw)
    if set(proposal) != {"diagnosis", "action", "next_query", "source", "rationale"}:
        raise ValueError("next move must contain diagnosis, action, next_query, source, and rationale")
    if str(proposal["diagnosis"]) not in NEXT_SEARCH_DIAGNOSES:
        raise ValueError("next move diagnosis is invalid")
    action = str(proposal["action"])
    if action not in NEXT_SEARCH_ACTIONS:
        raise ValueError("next move action is invalid")
    if action in NEXT_SEARCH_QUERY_ACTIONS:
        query = " ".join(str(proposal.get("next_query") or "").split())
        source = " ".join(str(proposal.get("source") or "").split())
        if len(query) < 10 or not source:
            raise ValueError("next search action needs a self-contained query and grounded source")
        proposal["next_query"] = query
        proposal["source"] = source
    elif proposal.get("next_query") is not None or proposal.get("source") is not None:
        raise ValueError("non-search next move must not contain a query or source")
    return proposal


def propose_next_move(
    context: Mapping[str, Any], *, selected: str | None,
    user_continue: bool, iteration: Mapping[str, Any], prompt: str,
    model: str = models.JD_DECIDE, reasoning_effort: str = models.JD_DECIDE_EFFORT,
    client: Any | None = None,
    on_attempt: Callable[[int, str, Mapping[str, Any]], None] | None = None,
) -> tuple[dict[str, Any], str, dict[str, Any]]:
    """Run the production next-pond request, validation, retry, and fallback."""
    client = client or make_openai_client(os.environ.get("OPENAI_API_KEY"))
    messages = [{"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(context, indent=2)}]
    raw = ""
    usage: dict[str, Any] = {}
    for attempt in range(2):
        response = client.chat.completions.create(
            model=model, reasoning_effort=reasoning_effort, service_tier="flex",
            messages=messages, response_format={"type": "json_object"},
        )
        raw = response.choices[0].message.content or "{}"
        usage = response_usage(response)
        if on_attempt is not None:
            on_attempt(attempt + 1, raw, usage)
        try:
            proposal = _parse_next_move(raw)
        except ValueError as exc:
            if attempt:
                raise
            messages.extend([
                {"role": "assistant", "content": raw},
                {"role": "user", "content": (
                    f"Reject that response because {exc}. Return the exact five-field JSON; "
                    "stop, ranking_fix, and corpus_sparse require next_query and source to be null."
                )},
            ])
            continue
        proposed_query = " ".join(str(proposal.get("next_query") or "").split()).casefold()
        duplicate_query = (
            proposal["action"] in NEXT_SEARCH_QUERY_ACTIONS and
            any(" ".join(str(row["query"]).split()).casefold() == proposed_query
                for row in context["pond_chain"])
        )
        source_options = {"inferred"}
        source_options.update(
            str(row.get(key) or "").strip().casefold()
            for row in context.get("retrieved_precedents") or [] if isinstance(row, Mapping)
            for key in ("source", "job", "family") if row.get(key)
        )
        source_options.update(
            str(move.get(key) or "").strip().casefold()
            for row in context.get("retrieved_precedents") or [] if isinstance(row, Mapping)
            for move in row.get("chain") or [] if isinstance(move, Mapping)
            for key in ("query", "next_query") if move.get(key)
        )
        invalid_source = (
            proposal["action"] in NEXT_SEARCH_QUERY_ACTIONS and
            str(proposal.get("source") or "").casefold() not in source_options
        )
        conflicting_diagnosis = selected is not None and proposal["diagnosis"] != selected
        stopping_on_continue = (user_continue and
                                proposal["action"] in {"stop", "corpus_sparse"})
        if (not duplicate_query and not invalid_source and
                not conflicting_diagnosis and not stopping_on_continue):
            break
        if attempt == 0:
            rejection = (
                "Reject that move because the user explicitly requested another round. Return a "
                "non-stopping action; stop and corpus_sparse are not allowed."
                if stopping_on_continue else
                "Reject that next_query because it duplicates a query already in pond_chain. "
                "Return a query with different normalized full text."
                if duplicate_query else
                "Reject that source citation because it does not name an exact candidate-population "
                "phrase or retrieved precedent job or family. Return source exactly equal to one of: "
                f"{json.dumps(sorted(source_options))}."
                if invalid_source else
                f"Reject that move because the human selected diagnosis '{selected}'. Return that "
                "diagnosis exactly and choose an action that addresses it."
            )
            messages.extend([
                {"role": "assistant", "content": raw},
                {"role": "user", "content": rejection},
            ])
            continue
        if stopping_on_continue:
            current_query = str(iteration["query"])
            matches = list(re.finditer(r"\s+in\s+", current_query, flags=re.I))
            widened = (current_query[:matches[-1].start()].strip() if matches else
                       f"{current_query} globally")
            proposal = {
                "diagnosis": selected or proposal["diagnosis"],
                "action": "widen_geography", "next_query": widened,
                "source": _source_occupation(current_query) or "inferred",
                "rationale": ("The user requested another round; widened geography after two "
                              "stopping proposals."),
            }
        elif duplicate_query:
            filters = (iteration.get("input") or {}).get("filters") or {}
            bounded = any(filters.get(field) for field in LOCATION_FIELDS)
            matches = list(re.finditer(r"\s+in\s+", str(iteration["query"]), flags=re.I))
            widened = str(iteration["query"])[:matches[-1].start()].strip() if bounded and matches else ""
            proposal = {
                "diagnosis": selected or proposal["diagnosis"],
                "action": "widen_geography" if widened else "stop",
                "next_query": widened or None,
                "source": _source_occupation(iteration["query"]) if widened else None,
                "rationale": ("Both proposals duplicated a searched query; widened the current "
                              "pond's geography instead."
                              if widened else
                              "Both proposals duplicated a searched query and geography was already unbounded."),
            }
        else:
            proposal = {
                "diagnosis": selected or proposal["diagnosis"], "action": "stop", "next_query": None,
                "source": None,
                "rationale": ("Stopped for human review after two proposals used an ungrounded source."
                              if invalid_source else
                              "Stopped for human review after two proposals conflicted with the selected diagnosis."),
            }
    return proposal, raw, usage


def decide(*, run_dir: Path, choice: int | None = None, diagnosis: str | None = None,
           note: str = "", autonomous: bool = False, model: str = models.JD_DECIDE,
           reasoning_effort: str = models.JD_DECIDE_EFFORT, client: Any | None = None) -> Path:
    results = scrub_results(_read_json(run_dir / "results.json"), default_limit=RETRIEVAL_LIMIT)
    status = results.get("status")
    user_continue = choice == 2
    if (status != "awaiting_diagnosis" and
            not (status == "awaiting_payload_review" and choice == 3) and
            not (status == "completed" and user_continue)):
        raise ValueError("search must await diagnosis")
    if autonomous == (choice is not None):
        raise ValueError("use either --autonomous or an interactive choice")
    if choice not in {None, 2, 3}:
        raise ValueError("interactive choice must be 2 or 3")
    iteration = results["iterations"][-1]
    if choice == 3:
        selected = str(diagnosis or "other")
        if selected not in NEXT_SEARCH_DIAGNOSES:
            raise ValueError("unknown diagnosis")
        iteration["diagnosis"] = selected
        iteration["human_override"] = {"choice": 3, "diagnosis": selected, "note": note}
        iteration["next_move"] = {"action": "stop", "next_query": None,
                                  "source": None, "rationale": note or "Human stopped the search."}
        iteration["proposal_delta"] = {
            "proposal": None,
            "actual": {"diagnosis": selected, "action": "stop", "next_query": None},
            "changed": True,
        }
        results["status"] = "completed"
        _save(results, run_dir)
        return run_dir / "results.json"
    selected = None if autonomous or diagnosis is None else str(diagnosis)
    if selected is not None and selected not in NEXT_SEARCH_DIAGNOSES:
        raise ValueError("unknown diagnosis")
    if not autonomous:
        if selected is not None:
            iteration["diagnosis"] = selected
        iteration["human_override"] = {"choice": 2, "diagnosis": selected, "note": note}
        if status == "completed":
            results["status"] = "awaiting_diagnosis"
        _save(results, run_dir)
    os.environ["POWERPACKS_USAGE_LOG"] = str(run_dir / "usage.jsonl")
    os.environ["POWERPACKS_USAGE_STAGE"] = f"search_harness.pond_{int(iteration['pond_n']):02d}.next_move"
    os.environ["OPENAI_SERVICE_TIER"] = "flex"
    next_context = next_move_context(
        {**results, "brief": {**results["brief"],
                             "defining_capability": (run_dir / "jd.txt").read_text(encoding="utf-8")}},
        iteration, selected, note,
        user_requested_another_round=user_continue,
    )

    def checkpoint(attempt: int, raw: str, usage: Mapping[str, Any]) -> None:
        results["raw_model_responses"].append({
            "kind": "next_move", "pond_n": iteration["pond_n"], "attempt": attempt,
            "raw": raw, "usage": dict(usage),
        })
        iteration["next_move_precedents"] = next_context["retrieved_precedents"]
        _save(results, run_dir)
    proposal, _raw, _usage = propose_next_move(
        next_context, selected=selected, user_continue=user_continue,
        iteration=iteration, prompt=load_pond_prompt({}, "next-pond"),
        model=model, reasoning_effort=reasoning_effort,
        client=client, on_attempt=checkpoint,
    )
    proposed_diagnosis = str(proposal["diagnosis"])
    selected = selected or proposed_diagnosis
    action = str(proposal["action"])
    if action in NEXT_SEARCH_QUERY_ACTIONS:
        query = str(proposal["next_query"])
        pond_n = max((int(row.get("pond_n") or 0) for row in results["iterations"]), default=0) + 1
        results["pending_query"] = {"key": f"pond_{pond_n:02d}", "query": query}
        results["status"] = "ready_to_compile"
    elif action == "ranking_fix":
        prior_payload = _read_json(Path(iteration["arm"]["payload_json"]))
        results["pending_payload"] = {
            "pond_n": int(iteration["pond_n"]), "query": iteration["query"],
            "payload_json": iteration["arm"]["payload_json"], "ledger": iteration["arm"]["ledger"],
            "payload": prior_payload,
            "rerank_exclusions": list((iteration.get("input") or {}).get("rerank_exclusions") or []),
            "rerank_only": True, "limit": int(iteration["arm"]["limit"]),
            "pattern_default_edits": [],
        }
        results["status"] = "awaiting_payload_review"
    else:
        results["status"] = "completed"
    move = {key: proposal[key] for key in ("action", "next_query", "source", "rationale")}
    iteration["diagnosis"] = selected
    iteration["next_move"] = move
    iteration["proposal_delta"] = {
        "proposal": {"diagnosis": proposed_diagnosis, "action": proposal["action"],
                     "next_query": proposal.get("next_query"), "source": proposal.get("source")},
        "actual": {"diagnosis": selected, "action": proposal["action"],
                   "next_query": proposal.get("next_query"), "source": proposal.get("source")},
        "changed": proposed_diagnosis != selected,
    }
    _price_usage_log(run_dir / "usage.jsonl")
    iteration["cost_usd"] = _pond_costs(run_dir).get(int(iteration["pond_n"]), 0.0)
    _save(results, run_dir)
    return run_dir / "results.json"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    backfill = sub.add_parser("backfill-manifests",
                              help="write the display cells into manifests saved before they existed")
    backfill.add_argument("--root", required=True)
    for name in ("set-query", "compile-pond", "review-payload", "run-pond", "decide",
                 "reannotate-saved", "pin-saved"):
        command = sub.add_parser(name)
        command.add_argument("--run-dir", required=True)
        if name in {"compile-pond", "run-pond", "reannotate-saved", "pin-saved"}:
            command.add_argument("--env-file", default=str(ROOT / ".env"))
            if name in {"compile-pond", "run-pond"}:
                command.add_argument("--backend", choices=("powerset", "local"))
                command.add_argument("--db", default=str(ROOT / DEFAULT_LOCAL_DB))
                command.add_argument("--set-id", help="The run's set; must match the one the run was started with")
            if name == "compile-pond":
                command.add_argument("--limit", type=int, default=RETRIEVAL_LIMIT,
                                     help="Retrieval cap for this pond (default 1000)")
            elif name in {"reannotate-saved", "pin-saved"}:
                command.add_argument("--pond", type=int)
            if name == "run-pond":
                command.add_argument("--capability-judge", choices=("terra", "luna"), default="luna")
        elif name == "set-query":
            command.add_argument("--query", required=True)
        elif name == "review-payload":
            command.add_argument("--payload-json")
            command.add_argument("--rerank-exclusion", action="append", default=[])
            command.add_argument("--human-reviewed", action="store_true")
        else:
            command.add_argument("--autonomous", action="store_true")
            command.add_argument("--choice", type=int, choices=(2, 3))
            command.add_argument("--diagnosis", choices=NEXT_SEARCH_DIAGNOSES)
            command.add_argument("--note", default="")
            command.add_argument("--model", default=models.JD_DECIDE)
            command.add_argument("--reasoning-effort", default=models.JD_DECIDE_EFFORT)
    args = parser.parse_args()
    if args.command == "backfill-manifests":
        written = backfill_manifests(Path(args.root).resolve())
        print(json.dumps({"status": "completed", "written": written}, indent=2))
        return
    run_dir = Path(args.run_dir).resolve()
    if args.command == "set-query":
        path = update_pending_query(run_dir=run_dir, query=args.query)
    elif args.command == "compile-pond":
        path = compile_pond(run_dir=run_dir, env_file=args.env_file,
                            backend=args.backend, db=args.db, set_id=args.set_id, limit=args.limit)
    elif args.command == "review-payload":
        path = review_payload(run_dir=run_dir,
                              payload_path=Path(args.payload_json) if args.payload_json else None,
                              rerank_exclusions=args.rerank_exclusion,
                              human_reviewed=args.human_reviewed)
    elif args.command == "run-pond":
        path = run_pond(run_dir=run_dir, env_file=args.env_file,
                        backend=args.backend, db=args.db, set_id=args.set_id,
                        capability_judge=args.capability_judge)
    elif args.command == "reannotate-saved":
        path = reannotate_saved(run_dir=run_dir, env_file=args.env_file, pond=args.pond)
    elif args.command == "pin-saved":
        path = pin_saved(run_dir=run_dir, env_file=args.env_file, pond=args.pond)
    else:
        path = decide(run_dir=run_dir, choice=args.choice, diagnosis=args.diagnosis,
                      note=args.note, autonomous=args.autonomous, model=args.model,
                      reasoning_effort=args.reasoning_effort)
    print(json.dumps({"status": "completed", "results": str(path)}, indent=2))


if __name__ == "__main__":
    main()
