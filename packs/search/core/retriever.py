"""Shared retrieval orchestration for Powerset cloud search and Powerpacks local search.

Both cloud (TurboPuffer + Postgres) and local (DuckDB) run the exact same retrieval
policy through a pluggable ``RetrievalDriver``:

1. Decide which verticals should execute (``active_verticals_for_plan``) and what
   summary query applies (``effective_summary_query`` — never falls back to the raw
   query when hard filters are active).
2. Run active verticals concurrently and fuse multi-vertical results via shared
   rank-based RRF (``fuse_vertical_scores`` / ``fuse_vertical_rows``), preserving
   each person's highest-scoring position on tie-break.
3. When no verticals match (or the plan is filter-only), fall back to
   ``run_filter_only_fallback``:
   - If ONLY ``base_candidate_ids`` constrain the query (``not plan.has_extra_filters``),
     shortcut directly through ``driver.scope_person_ids`` (enforcing tenant/operator
     isolation once at the boundary while preserving 0-position profiles like students).
   - Otherwise query ``driver.filter_only_people``.
   - Order all filter-only candidates by ``prior_score DESC`` via ``driver.fetch_priors``.
4. If neither verticals nor hard filters apply (bare unindexed query), return an
   empty result cleanly without crashing or burning LLM budget.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple, TYPE_CHECKING

from .fusion import fuse_vertical_scores
from .prefilter import can_shortcut_base_ids

if TYPE_CHECKING:
    from .backend import RetrievalDriver


def resolve_prior_mode(
    *,
    role_function: str = "",
    role_ids: Iterable[str] = (),
) -> str:
    """Choose ``'founder'`` or ``'balanced'`` prior weighting consistently."""
    rf = str(role_function or "").strip().lower()
    rids = {str(v or "").strip().lower() for v in (role_ids or ()) if v}
    if rf == "founder" or "founder" in rids:
        return "founder"
    return "balanced"


@dataclass
class RetrievalPlan:
    """Backend-agnostic retrieval specification shared by cloud and local search."""

    raw_query: str = ""
    role_semantic_query: str = ""
    role_bm25_queries: List[str] = field(default_factory=list)
    role_core_patterns: List[Any] = field(default_factory=list)
    role_adjacent_patterns: List[Any] = field(default_factory=list)
    has_query_embedding: bool = False
    company_semantic_queries: List[str] = field(default_factory=list)
    base_candidate_ids: Optional[List[str]] = None
    has_any_filter: bool = False
    has_extra_filters: bool = False
    enable_role: bool = True
    enable_summary: bool = True
    enable_company_signal: bool = False
    allow_bare_query_summary: bool = False
    prior_mode: str = "balanced"
    limit: int = 0
    default_prior: float = 0.25
    vertical_weights: Optional[Dict[str, float]] = None


@dataclass
class VerticalOutput:
    """Result returned by a single vertical execution on a ``RetrievalDriver``."""

    vertical: str
    scores: Dict[str, float] = field(default_factory=dict)
    rows: List[Dict[str, Any]] = field(default_factory=list)
    metadata: Any = None
    elapsed_ms: float = 0.0


@dataclass
class FilterOnlyOutput:
    """Result returned by ``RetrievalDriver.filter_only_people``."""

    person_ids: List[str] = field(default_factory=list)
    rows: List[Dict[str, Any]] = field(default_factory=list)
    matched_position_ids: Set[str] = field(default_factory=set)
    metadata: Any = None


@dataclass
class VerticalRunResult:
    """Merged result across all active verticals."""

    active_verticals: List[str] = field(default_factory=list)
    outputs: Dict[str, VerticalOutput] = field(default_factory=dict)
    person_scores: Dict[str, float] = field(default_factory=dict)
    rows: List[Dict[str, Any]] = field(default_factory=list)
    fused: bool = False


@dataclass
class FilterOnlyRunResult:
    """Ordered result of filter-only retrieval (shortcut or backend scan)."""

    person_ids: List[str] = field(default_factory=list)
    person_scores: Dict[str, float] = field(default_factory=dict)
    rows: List[Dict[str, Any]] = field(default_factory=list)
    matched_position_ids: Set[str] = field(default_factory=set)
    shortcut_used: bool = False
    prior_applied: bool = False
    mode: str = "empty"


@dataclass
class RetrievalResult:
    """End-to-end result of ``run_retrieval``."""

    mode: str  # "hybrid", "filter_only", or "empty"
    person_ids: List[str] = field(default_factory=list)
    person_scores: Dict[str, float] = field(default_factory=dict)
    rows: List[Dict[str, Any]] = field(default_factory=list)
    vertical_run: Optional[VerticalRunResult] = None
    filter_only_run: Optional[FilterOnlyRunResult] = None


def effective_summary_query(plan: RetrievalPlan) -> str:
    """Return the semantic query for summary search, or ``''`` if none applies.

    Never falls back to ``plan.raw_query`` when hard filters are active so
    filter-only queries stay purely prior-ordered and skip wasted embedding calls.
    Bare-query fallback only runs when ``plan.allow_bare_query_summary`` is
    explicitly enabled AND no hard filters are present.
    """
    role_q = str(plan.role_semantic_query or "").strip()
    if role_q:
        return role_q
    if plan.allow_bare_query_summary and not plan.has_any_filter:
        return str(plan.raw_query or "").strip()
    return ""


def active_verticals_for_plan(plan: RetrievalPlan) -> List[str]:
    """Return the ordered list of verticals that should run for ``plan``."""
    has_role_signal = bool(
        str(plan.role_semantic_query or "").strip()
        or any(str(q or "").strip() for q in plan.role_bm25_queries)
        or plan.role_core_patterns
        or plan.role_adjacent_patterns
        or plan.has_query_embedding
    )
    summary_q = effective_summary_query(plan)
    has_summary_signal = bool(
        summary_q
        or any(str(q or "").strip() for q in plan.role_bm25_queries)
        or plan.role_core_patterns
        or plan.role_adjacent_patterns
        or plan.has_query_embedding
    )
    has_company_signal = bool(
        any(str(q or "").strip() for q in plan.company_semantic_queries)
        or has_role_signal
    )

    verticals: List[str] = []
    if plan.enable_role and has_role_signal:
        verticals.append("role")
    if plan.enable_summary and has_summary_signal:
        verticals.append("summary")
    if plan.enable_company_signal and has_company_signal:
        verticals.append("company_signal")
    return verticals


def cap_scored_results(
    scores: Mapping[str, float],
    buckets: Optional[Mapping[str, Sequence[str]]] = None,
    *,
    limit: int,
) -> Tuple[Dict[str, float], Dict[str, List[str]]]:
    """Globally cap merged ``{person_id: score}`` and optional bucket lists to ``limit``.

    Used by chunked server-side summary search so N chunks of ``limit`` hits
    never emit ``N * limit`` people into downstream hydration and LLM filtering.
    """
    bucket_keys = ("good", "maybe", "hail_mary")
    if limit <= 0 or len(scores) <= limit:
        kept_scores = {str(k): float(v) for k, v in scores.items()}
        kept_buckets = {
            name: list((buckets or {}).get(name, ()))
            for name in bucket_keys
        }
        return kept_scores, kept_buckets

    ranked_ids = [
        pid
        for pid, _score in sorted(
            ((str(k), float(v)) for k, v in scores.items()),
            key=lambda item: (-item[1], item[0]),
        )[:limit]
    ]
    allowed = set(ranked_ids)
    kept_scores = {pid: float(scores[pid]) for pid in ranked_ids}
    kept_buckets = {
        name: [pid for pid in (buckets or {}).get(name, ()) if pid in allowed]
        for name in bucket_keys
    }
    return kept_scores, kept_buckets


def _row_person_id(row: Mapping[str, Any]) -> str:
    return str(row.get("person_id") or row.get("base_id") or row.get("id") or "").strip()


def fuse_vertical_rows(
    vertical_rows: Mapping[str, Sequence[Dict[str, Any]]],
    *,
    weights: Optional[Mapping[str, float]] = None,
    k: int = 60,
) -> Tuple[List[Dict[str, Any]], Dict[str, float], bool]:
    """Fuse row-oriented vertical outputs via shared RRF, preserving best-position tie-break.

    - If 0 or 1 verticals produced rows, preserves original scores and row ordering.
    - If >=2 verticals produced rows, computes person-level RRF scores via
      ``fuse_vertical_scores`` and sorts rows by
      ``(-fused_person_score, -original_row_score, row_id)`` so downstream
      person deduplication picks each person's highest-scoring position.
    """
    non_empty = {name: list(rlist) for name, rlist in vertical_rows.items() if rlist}
    if not non_empty:
        return [], {}, False

    if len(non_empty) == 1:
        only_rows = [dict(r) for r in next(iter(non_empty.values()))]
        person_scores: Dict[str, float] = {}
        for row in only_rows:
            pid = _row_person_id(row)
            if pid:
                person_scores[pid] = max(person_scores.get(pid, 0.0), float(row.get("score") or 0.0))
        return only_rows, person_scores, False

    per_vertical: Dict[str, Dict[str, float]] = {}
    for vname, rlist in non_empty.items():
        vmap: Dict[str, float] = {}
        for row in rlist:
            pid = _row_person_id(row)
            if pid:
                vmap[pid] = max(vmap.get(pid, 0.0), float(row.get("score") or 0.0))
        if vmap:
            per_vertical[vname] = vmap

    fused_scores = fuse_vertical_scores(per_vertical, weights=weights, k=k)
    tagged_rows: List[Tuple[float, float, str, Dict[str, Any]]] = []
    for rlist in non_empty.values():
        for raw_row in rlist:
            row = dict(raw_row)
            orig_score = float(row.get("score") or 0.0)
            pid = _row_person_id(row)
            fused_score = fused_scores.get(pid, orig_score)
            row["score"] = fused_score
            tagged_rows.append((fused_score, orig_score, str(row.get("id") or ""), row))

    tagged_rows.sort(key=lambda item: (-item[0], -item[1], item[2]))
    return [item[3] for item in tagged_rows], fused_scores, True


async def run_verticals(
    plan: RetrievalPlan,
    driver: "RetrievalDriver",
) -> VerticalRunResult:
    """Run all active verticals concurrently and fuse their scores/rows."""
    vertical_names = active_verticals_for_plan(plan)
    if not vertical_names:
        return VerticalRunResult(active_verticals=[])

    async def _run_one(name: str) -> VerticalOutput:
        return await driver.search_vertical(name, plan)

    raw_outputs = await asyncio.gather(*(_run_one(name) for name in vertical_names))
    outputs: Dict[str, VerticalOutput] = {out.vertical: out for out in raw_outputs}

    # Row-oriented fusion (used by local DuckDB driver)
    vertical_rows = {name: out.rows for name, out in outputs.items() if out.rows}
    fused_rows, row_person_scores, rows_fused = fuse_vertical_rows(
        vertical_rows,
        weights=plan.vertical_weights,
    )

    # Person-score fusion (used by cloud TurboPuffer driver & as canonical score map)
    per_vertical_scores: Dict[str, Dict[str, float]] = {}
    for name, out in outputs.items():
        if out.scores:
            per_vertical_scores[name] = dict(out.scores)
        elif out.rows:
            vmap: Dict[str, float] = {}
            for row in out.rows:
                pid = _row_person_id(row)
                if pid:
                    vmap[pid] = max(vmap.get(pid, 0.0), float(row.get("score") or 0.0))
            if vmap:
                per_vertical_scores[name] = vmap

    if len(per_vertical_scores) > 1:
        person_scores = fuse_vertical_scores(per_vertical_scores, weights=plan.vertical_weights)
        fused = True
    elif len(per_vertical_scores) == 1:
        person_scores = dict(next(iter(per_vertical_scores.values())))
        fused = rows_fused
    else:
        person_scores = row_person_scores
        fused = rows_fused

    return VerticalRunResult(
        active_verticals=vertical_names,
        outputs=outputs,
        person_scores=person_scores,
        rows=fused_rows,
        fused=fused,
    )


def _dedupe_ids(values: Iterable[str]) -> List[str]:
    seen: Set[str] = set()
    out: List[str] = []
    for raw in values:
        pid = str(raw or "").strip()
        if pid and pid not in seen:
            seen.add(pid)
            out.append(pid)
    return out


async def run_filter_only_fallback(
    plan: RetrievalPlan,
    driver: "RetrievalDriver",
) -> FilterOnlyRunResult:
    """Shared filter-only fallback with 0-position shortcut, operator scoping, and prior ordering."""
    if not plan.has_any_filter:
        return FilterOnlyRunResult(mode="empty")

    base_ids = _dedupe_ids(plan.base_candidate_ids or ())
    shortcut_used = can_shortcut_base_ids(
        has_base_ids=bool(base_ids),
        has_position_level_filters=plan.has_extra_filters,
    )

    matched_position_ids: Set[str] = set()
    raw_rows: List[Dict[str, Any]] = []

    if shortcut_used:
        # Single invariant boundary: enforce tenant/operator membership before returning
        # shortcutted base_candidate_ids, preserving 0-position profiles (e.g. students).
        candidate_ids = _dedupe_ids(await driver.scope_person_ids(base_ids, plan))
    else:
        fo = await driver.filter_only_people(plan)
        matched_position_ids = set(fo.matched_position_ids)
        raw_rows = [dict(r) for r in fo.rows]
        if fo.person_ids:
            candidate_ids = _dedupe_ids(fo.person_ids)
        else:
            candidate_ids = _dedupe_ids(_row_person_id(r) for r in raw_rows)

    if not candidate_ids:
        return FilterOnlyRunResult(
            shortcut_used=shortcut_used,
            mode="empty",
        )

    priors = await driver.fetch_priors(candidate_ids, plan.prior_mode)
    default_prior = float(plan.default_prior)
    if priors:
        ordered_ids = sorted(
            candidate_ids,
            key=lambda pid: (-float(priors.get(pid, default_prior)), pid),
        )
    else:
        ordered_ids = list(candidate_ids)
    if plan.limit and plan.limit > 0:
        ordered_ids = ordered_ids[: plan.limit]

    person_scores = {
        pid: float(priors.get(pid, default_prior)) if priors else 1.0
        for pid in ordered_ids
    }

    if shortcut_used or not raw_rows:
        ordered_rows = [
            {
                "id": pid,
                "person_id": pid,
                "base_id": pid,
                "position_id": None,
                "score": person_scores[pid],
                "prior_score": person_scores[pid],
                "retrieval_mode": "filter_only",
                "filter_rank": idx,
            }
            for idx, pid in enumerate(ordered_ids, start=1)
        ]
    else:
        allowed = set(ordered_ids)
        rank_index = {pid: idx for idx, pid in enumerate(ordered_ids)}
        kept_rows: List[Tuple[int, int, str, Dict[str, Any]]] = []
        for orig_idx, row in enumerate(raw_rows):
            pid = _row_person_id(row)
            if pid not in allowed:
                continue
            p_score = person_scores[pid]
            row["score"] = p_score
            row["prior_score"] = p_score
            row["person_id"] = row.get("person_id") or pid
            row["retrieval_mode"] = "filter_only"
            kept_rows.append((rank_index[pid], orig_idx, str(row.get("id") or ""), row))
        kept_rows.sort(key=lambda item: (item[0], item[1], item[2]))
        ordered_rows = []
        for idx, (_r, _o, _id, row) in enumerate(kept_rows, start=1):
            row["filter_rank"] = idx
            ordered_rows.append(row)

    return FilterOnlyRunResult(
        person_ids=ordered_ids,
        person_scores=person_scores,
        rows=ordered_rows,
        matched_position_ids=matched_position_ids,
        shortcut_used=shortcut_used,
        prior_applied=bool(priors),
        mode="filter_only",
    )


async def run_retrieval(
    plan: RetrievalPlan,
    driver: "RetrievalDriver",
) -> RetrievalResult:
    """Execute the full unified retrieval pipeline on ``driver``."""
    vertical_run = await run_verticals(plan, driver)
    if vertical_run.person_scores or vertical_run.rows:
        ordered_ids = [
            pid
            for pid, _score in sorted(
                vertical_run.person_scores.items(),
                key=lambda item: (-float(item[1]), item[0]),
            )
        ]
        if plan.limit and plan.limit > 0:
            ordered_ids = ordered_ids[: plan.limit]
        return RetrievalResult(
            mode="hybrid",
            person_ids=ordered_ids,
            person_scores=vertical_run.person_scores,
            rows=vertical_run.rows,
            vertical_run=vertical_run,
            filter_only_run=None,
        )

    fallback = await run_filter_only_fallback(plan, driver)
    return RetrievalResult(
        mode=fallback.mode,
        person_ids=fallback.person_ids,
        person_scores=fallback.person_scores,
        rows=fallback.rows,
        vertical_run=vertical_run,
        filter_only_run=fallback,
    )
