#!/usr/bin/env python3
"""Execute a Powerpacks role search in the local DuckDB index."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PRIMITIVES_DIR = Path(__file__).resolve().parents[1]
LIB_DIR = PRIMITIVES_DIR / "lib"
SHARED_DIR = PRIMITIVES_DIR / "shared"
LOCAL_DIR = PRIMITIVES_DIR / "local"
for _path in [LIB_DIR, SHARED_DIR, LOCAL_DIR]:
    sys.path.insert(0, str(_path))

import local_search_backend  # noqa: E402
from local_search_backend import local_namespace_exists, local_namespace_row_count  # noqa: E402
from local_search_verticals import company_signal_rows, summary_search_rows  # noqa: E402
from search_result_merge import dedupe_people, merge_agentic_sql_candidates, merge_company_union_candidates  # noqa: E402
from search_common import (  # noqa: E402
    filters_from_role_payload,
    has_role_constraint,
    is_filter_only_payload,
    latest_step_output,
    load_env_file,
    role_payload_from_state,
    search_mode_for_payload,
    strip_is_current_filter,
    summarize_filter,
)


INCLUDE_ATTRIBUTES = [
    "position_title",
    "base_id",
    "city",
    "state",
    "country",
    "macro_region",
    "metro_areas",
    "role_track",
    "seniority_band",
    "company_id",
    "is_current",
]


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text())


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def append_event(state_path: Path, event: dict[str, Any]) -> None:
    log_path = state_path.with_suffix(state_path.suffix + ".events.jsonl")
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a") as handle:
        handle.write(json.dumps(event, sort_keys=True) + "\n")


def artifact_path(state_path: Path, state: dict[str, Any]) -> Path:
    task_id = state.get("task_id") or state_path.stem
    return state_path.parent / "artifacts" / str(task_id) / "retrieval.json"


def _source_counts(candidates: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for candidate in candidates:
        for source in candidate.get("vertical_sources") or []:
            counts[str(source)] = counts.get(str(source), 0) + 1
    return counts


def record_step(state_path: Path, state: dict[str, Any], output: dict[str, Any], elapsed_ms: int) -> None:
    now = now_iso()
    state.setdefault("steps", []).append({
        "id": "execute_role_search",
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
        "step_id": "execute_role_search",
        "status": "completed",
        "timestamp": now,
        "elapsed_ms": elapsed_ms,
        "returned_people": output.get("returned_people"),
    })


async def run(args: argparse.Namespace) -> dict[str, Any]:
    load_env_file(Path(args.env_file) if args.env_file else None)
    state_path = Path(args.state) if args.state else None
    state = read_json(state_path) if state_path else {}
    payload = json.loads(args.payload_json) if args.payload_json else role_payload_from_state(state)
    filters = filters_from_role_payload(payload)
    prefilters = latest_step_output(state, "apply_prefilters") if state else {}
    search_mode = search_mode_for_payload(payload)
    verticals: dict[str, dict[str, Any]] = {
        "role": {"status": "pending", "row_count": 0},
        "summary": {"status": "pending", "row_count": 0},
        "company_signal": {"status": "pending", "row_count": 0},
    }
    prefilter_short_circuit = bool(prefilters.get("role_prefilter_ran") and not prefilters.get("base_candidate_ids"))
    if search_mode == "COMPANY_UNION" and not has_role_constraint(payload):
        rows = []
        verticals["role"].update(status="skipped_no_role_constraint")
        verticals["summary"].update(status="skipped_no_role_constraint")
        verticals["company_signal"].update(status="skipped_no_role_constraint")
    elif prefilter_short_circuit:
        rows = []
        verticals["role"].update(status="skipped_empty_prefilter")
        verticals["summary"].update(status="skipped_empty_prefilter")
        verticals["company_signal"].update(status="skipped_empty_prefilter")
    else:
        # Run verticals in parallel; search_embeddings deduplicates & caches
        # concurrent embedding requests for the same query text.
        from packs.search.core.fusion import fuse_vertical_scores

        shared_payload = dict(payload)
        if state.get("query") and not shared_payload.get("query"):
            shared_payload["query"] = state.get("query")

        role_rows, summary_rows, signal_rows = await asyncio.gather(
            local_search_backend.hybrid_role_rows(
                shared_payload, filters, top_k=args.top_k, include_attributes=INCLUDE_ATTRIBUTES
            ),
            summary_search_rows(
                shared_payload, strip_is_current_filter(filters), top_k=args.top_k, include_attributes=INCLUDE_ATTRIBUTES
            ),
            company_signal_rows(
                shared_payload, filters, top_k=args.top_k, include_attributes=INCLUDE_ATTRIBUTES
            ),
        )
        verticals["role"].update(status="completed", row_count=len(role_rows))
        verticals["summary"].update(status="completed" if summary_rows or local_namespace_exists("summaries") else "skipped_missing_namespace", row_count=len(summary_rows))
        signal_row_count = local_namespace_row_count("company_signals")
        if signal_rows:
            signal_status = "completed"
        elif not local_namespace_exists("company_signals"):
            signal_status = "blocked_missing_local_company_signals"
        elif signal_row_count == 0:
            signal_status = "unavailable_empty_local_company_signals"
        else:
            signal_status = "completed"
        verticals["company_signal"].update(status=signal_status, row_count=len(signal_rows), namespace_row_count=signal_row_count)

        # Normalize cross-vertical scores via shared RRF when multiple verticals
        # contribute so incompatible raw score scales cannot scramble ranking.
        active_verticals = [name for name, rlist in [("role", role_rows), ("summary", summary_rows), ("company_signal", signal_rows)] if rlist]
        if len(active_verticals) > 1:
            per_vertical: dict[str, dict[str, float]] = {}
            for vname, rlist in [("role", role_rows), ("summary", summary_rows), ("company_signal", signal_rows)]:
                if not rlist:
                    continue
                vmap: dict[str, float] = {}
                for row in rlist:
                    pid = str(row.get("person_id") or row.get("base_id") or row.get("id") or "")
                    if pid:
                        vmap[pid] = max(vmap.get(pid, 0.0), float(row.get("score") or 0.0))
                per_vertical[vname] = vmap
            fused_scores = fuse_vertical_scores(per_vertical)
            rows = [*role_rows, *summary_rows, *signal_rows]
            for row in rows:
                pid = str(row.get("person_id") or row.get("base_id") or row.get("id") or "")
                if pid in fused_scores:
                    row["score"] = fused_scores[pid]
            rows.sort(key=lambda r: (-float(r.get("score") or 0.0), str(r.get("id") or "")))
        else:
            rows = [*role_rows, *summary_rows, *signal_rows]
    candidates = dedupe_people(rows, limit=args.limit)
    company_union_candidates = prefilters.get("company_union_candidates") or prefilters.get("company_union_candidate_ids") or []
    candidates = merge_company_union_candidates(candidates, company_union_candidates, limit=args.limit)
    extra_sql_candidates: list[Any] = []
    if getattr(args, "extra_candidates_json", None):
        extra_payload = read_json(Path(args.extra_candidates_json))
        extra_sql_candidates = extra_payload.get("people") if isinstance(extra_payload, dict) else extra_payload
        candidates = merge_agentic_sql_candidates(candidates, extra_sql_candidates or [], limit=args.limit)
    retrieval_mode = "filter_only" if is_filter_only_payload(payload) else "hybrid"
    batched_base_ids = any(row.get("retrieval_batched_base_ids") for row in rows)
    union_added = sum(1 for candidate in candidates if "company_filter" in (candidate.get("vertical_sources") or []))
    agentic_sql_tagged = sum(1 for candidate in candidates if "agentic_sql" in (candidate.get("vertical_sources") or []))
    vertical_source_counts = _source_counts(candidates)

    retrieval_artifact = None
    if state_path and (args.write_state or getattr(args, "write_artifact", False)):
        path = artifact_path(state_path, state)
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, {
            "query": state.get("query"),
            "namespace": local_search_backend.namespace_name("people"),
            "semantic_query": payload.get("semantic_query"),
            "bm25_queries": payload.get("bm25_queries") or [],
            "applied_filter": summarize_filter(filters),
            "candidate_count": len(candidates),
            "retrieval_mode": retrieval_mode,
            "search_mode": search_mode,
            "verticals": verticals,
            "vertical_source_counts": vertical_source_counts,
            "batched_base_ids": batched_base_ids,
            "base_id_batch_count": rows[0].get("base_id_batch_count") if rows else 0,
            "base_id_batch_size": rows[0].get("base_id_batch_size") if rows else None,
            "prefilter_short_circuit": prefilter_short_circuit,
            "company_union_candidate_count": prefilters.get("company_union_candidate_count") or len(company_union_candidates),
            "company_union_added": union_added,
            "agentic_sql_candidate_count": len(extra_sql_candidates or []),
            "agentic_sql_tagged": agentic_sql_tagged,
            "candidates": candidates,
        })
        retrieval_artifact = str(path)

    return {
        "namespace": local_search_backend.namespace_name("people"),
        "limit": args.limit,
        "top_k": args.top_k,
        "applied_filter": summarize_filter(filters),
        "search_mode": search_mode,
        "retrieval_mode": retrieval_mode,
        "verticals": verticals,
        "vertical_source_counts": vertical_source_counts,
        "batched_base_ids": batched_base_ids,
        "base_id_batch_count": rows[0].get("base_id_batch_count") if rows else 0,
        "base_id_batch_size": rows[0].get("base_id_batch_size") if rows else None,
        "prefilter_short_circuit": prefilter_short_circuit,
        "company_union_candidate_count": prefilters.get("company_union_candidate_count") or len(company_union_candidates),
        "company_union_added": union_added,
        "agentic_sql_candidate_count": len(extra_sql_candidates or []),
        "agentic_sql_tagged": agentic_sql_tagged,
        "returned_people": len(candidates),
        "candidate_ids": [candidate["person_id"] for candidate in candidates],
        "candidates": candidates,
        "retrieval_artifact": retrieval_artifact,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Execute role search in the local DuckDB index")
    parser.add_argument("--state")
    parser.add_argument("--payload-json")
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--write-state", action="store_true")
    parser.add_argument("--write-artifact", action="store_true")
    parser.add_argument("--limit", type=int, default=0, help="Max unique people to keep after retrieval; 0 means keep full retrieved frontier")
    parser.add_argument("--top-k", type=int, default=1000)
    parser.add_argument(
        "--extra-candidates-json",
        help="JSON file with agentic SQL vertical people ({'people': [{person_id, evidence, ...}]} or a bare list); unioned into candidates so they flow through the same hydration and LLM filter/rerank steps",
    )
    parser.add_argument("--local-db", help="The local DuckDB index to search")
    args = parser.parse_args()
    if args.local_db:
        local_search_backend.configure_local_backend(args.local_db)

    started = time.time()
    output = asyncio.run(run(args))
    elapsed_ms = int((time.time() - started) * 1000)
    if args.write_state:
        if not args.state:
            raise SystemExit("--write-state requires --state")
        state_path = Path(args.state)
        record_step(state_path, read_json(state_path), output, elapsed_ms)
    print(json.dumps(output, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
