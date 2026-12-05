"""Explicit local DuckDB backend adapter for search primitives.

A Powerset set is searched through the Powerset API (cloud_search). The functions in
this module are the local branch used when a primitive is run with an
explicit DuckDB path through `configure_local_backend` (from its `--local-db` / `--db` argument).
"""

from __future__ import annotations

import functools
import sys
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))  # for packs.search.core


_EXPLICIT_LOCAL_SEARCH_DB: str | None = None
LOCAL_BACKEND_TABLES = {
    "people": "local_people_positions",
    "profiles": "local_person_profiles",
    "summaries": "local_summaries",
    "company_signals": "local_company_signals",
    "education": "local_people_education",
    "schools": "local_education",
    "companies": "local_companies",
}
LOCAL_BACKEND_NAMESPACES = set(LOCAL_BACKEND_TABLES)


def configure_local_backend(db_path: str | Path | None) -> None:
    global _EXPLICIT_LOCAL_SEARCH_DB
    _EXPLICIT_LOCAL_SEARCH_DB = str(db_path) if db_path else None


def explicit_local_backend_path() -> str | None:
    return _EXPLICIT_LOCAL_SEARCH_DB


def is_local_backend() -> bool:
    return bool(explicit_local_backend_path())


_STORE_LOCK = threading.Lock()


@functools.lru_cache(maxsize=None)
def _local_store_for_path(path: str) -> Any:
    from local_duckdb_store import LocalDuckDBSearchStore

    return LocalDuckDBSearchStore(path)


def local_store() -> Any:
    """Return a per-call store forked from one shared root connection.

    A DuckDB connection must not execute queries concurrently from multiple
    threads. The chunked prefilter paths fan out via asyncio.to_thread, and
    handing every caller the same cached connection corrupted catalog reads
    under load (PRAGMA table_info coming back empty, _table_exists reporting
    existing tables as missing). Each call therefore gets a cursor fork of
    the cached root, which is DuckDB's sanctioned per-thread pattern.
    """
    db_path = explicit_local_backend_path()
    if not db_path:
        raise RuntimeError("configure_local_backend(db_path) is required for local DuckDB search")
    with _STORE_LOCK:
        return _local_store_for_path(db_path).fork()


def local_namespace_has_vectors(logical_name: str, field: str = "vector") -> bool:
    if not is_local_backend() or logical_name not in LOCAL_BACKEND_NAMESPACES:
        return False
    try:
        return bool(local_store().has_nonempty_vectors(logical_name, field))
    except Exception:
        return False


def local_namespace_exists(logical_name: str) -> bool:
    if not is_local_backend() or logical_name not in LOCAL_BACKEND_NAMESPACES:
        return False
    try:
        return bool(local_store().namespace_exists(logical_name))
    except Exception:
        return False


def local_namespace_row_count(logical_name: str) -> int:
    if not is_local_backend() or logical_name not in LOCAL_BACKEND_NAMESPACES:
        return 0
    try:
        return int(local_store().namespace_row_count(logical_name))
    except Exception:
        return 0


def namespace_name(logical_name: str = "people") -> str:
    return LOCAL_BACKEND_TABLES[logical_name]


def namespace(logical_name: str = "people") -> Any:
    return local_store().namespace(logical_name)


# The local index rolls schools up when it is built, so a parent's rows already carry its id.
SCHOOL_FILTER_FIELD = "canonical_education_id"


async def school_families(school_ids: list[str]) -> dict[str, list[str]]:
    return {school_id: [school_id] for school_id in school_ids}


async def filter_only_rows_for_namespace(
    logical_name: str,
    filters: tuple,
    include_attributes: list[str],
    *,
    page_size: int = 10000,
    max_results: int = 0,
) -> list[dict[str, Any]]:
    import asyncio

    return await asyncio.to_thread(
        local_store().filter_only_rows_for_namespace,
        logical_name,
        filters,
        include_attributes,
        page_size,
        max_results,
    )


async def filter_only_rows(
    filters: tuple,
    include_attributes: list[str],
    *,
    page_size: int = 10000,
    max_results: int = 0,
) -> list[dict[str, Any]]:
    return await filter_only_rows_for_namespace(
        "people",
        filters,
        include_attributes,
        page_size=page_size,
        max_results=max_results,
    )


async def bm25_adjacency_rows(
    queries: list[str],
    filters: tuple | None,
    *,
    top_k: int,
    include_attributes: list[str],
) -> list[dict[str, Any]]:
    import asyncio

    return await asyncio.to_thread(
        local_store().bm25_adjacency_rows,
        queries,
        filters,
        top_k,
        include_attributes,
    )


def _prior_mode_for_payload(payload: dict[str, Any] | None) -> str:
    from packs.search.core.retriever import resolve_prior_mode

    if not payload:
        return "balanced"
    return resolve_prior_mode(
        role_function=str(payload.get("role_function") or ""),
        role_ids=payload.get("role_ids") or (),
    )


def _has_extra_filters(filters: tuple | None) -> bool:
    """True when ``filters`` contains any constraint beyond ``base_id In [...]``."""
    from search_common import strip_base_candidate_filter

    return strip_base_candidate_filter(filters) is not None


async def _filter_only_role_rows(
    filters: tuple | None,
    *,
    top_k: int,
    include_attributes: list[str],
    payload: dict[str, Any] | None = None,
    prior_mode: str | None = None,
    allow_shortcut: bool = True,
) -> list[dict[str, Any]]:
    import asyncio

    from packs.search.core.prefilter import can_shortcut_base_ids
    from search_result_merge import base_person_id

    if filters is None:
        return []

    base_ids = [str(v) for v in (payload or {}).get("base_candidate_ids") or [] if v]
    effective_prior_mode = prior_mode or _prior_mode_for_payload(payload)
    if allow_shortcut and can_shortcut_base_ids(
        has_base_ids=bool(base_ids),
        has_position_level_filters=_has_extra_filters(filters),
    ):
        # Pure base_candidate_ids pre-filter (no other filter clauses): return
        # base_ids directly ordered by internal prior_score so 0-position people
        # (e.g. students) aren't dropped by the position-level table.
        priors = await asyncio.to_thread(local_store().person_priors, base_ids, effective_prior_mode)
        ordered = sorted(dict.fromkeys(base_ids), key=lambda pid: (-priors.get(pid, 0.25), pid))
        if top_k and top_k > 0:
            ordered = ordered[:top_k]
        return [
            {
                "id": pid,
                "person_id": pid,
                "base_id": pid,
                "position_id": None,
                "score": float(priors.get(pid, 0.25)),
                "prior_score": float(priors.get(pid, 0.25)),
                "retrieval_mode": "filter_only",
                "filter_rank": idx,
            }
            for idx, pid in enumerate(ordered, start=1)
        ]

    max_results = top_k if top_k and top_k > 0 else 0
    rows = await asyncio.to_thread(
        local_store().filter_only_people_rows,
        filters,
        include_attributes,
        max_results,
        effective_prior_mode,
    )
    out: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        doc_id = str(row.get("id") or "")
        if not doc_id:
            continue
        item = dict(row)
        item["score"] = float(item.get("score") if item.get("score") is not None else 1.0)
        item["person_id"] = item.get("base_id") or base_person_id(doc_id)
        item["position_id"] = item.get("position_id") or doc_id
        item["retrieval_mode"] = "filter_only"
        item["filter_rank"] = index
        out.append(item)
    return out


async def _hybrid_role_rows_single(
    payload: dict[str, Any],
    filters: tuple | None,
    *,
    top_k: int,
    include_attributes: list[str],
    query_embedding: list[float] | None = None,
) -> list[dict[str, Any]]:
    from search_embeddings import embedding

    local_payload = dict(payload)
    semantic_query = str(payload.get("semantic_query") or "").strip()
    if query_embedding is None and semantic_query:
        query_embedding = local_payload.get("query_embedding") or await embedding(semantic_query)
    if query_embedding is not None:
        local_payload["query_embedding"] = query_embedding
    store = local_store()
    rows = await store.hybrid_role_rows(local_payload, filters, top_k, include_attributes)
    if payload.get("role_core_patterns"):
        rows = rows + await _title_match_rows(rows, filters, payload["role_core_patterns"], include_attributes)
    return rows


class DuckDBBackend:
    """`packs.search.core` backend over the local DuckDB index (see packs/search/core/backend.py)."""

    async def filter_rows(self, namespace: str, filters: Any, include_attributes: list[str]) -> list[dict[str, Any]]:
        import asyncio

        return await asyncio.to_thread(local_store().filter_only_rows_for_namespace, namespace, filters, include_attributes)


async def _title_match_rows(
    rows: list[dict[str, Any]],
    filters: tuple | None,
    core_patterns: list[dict[str, Any]],
    include_attributes: list[str],
) -> list[dict[str, Any]]:
    """Core-title matches the ranked channels cut off at top_k, as hail_mary rows (same as cloud)."""
    from search_result_merge import base_person_id

    from packs.search.core.title_filter import fetch_title_matches

    matches = await fetch_title_matches(DuckDBBackend(), "people", filters, core_patterns, include_attributes)
    if not matches:
        return []
    seen = {row.get("position_id") or row.get("id") for row in rows}
    floor = min((float(row.get("score") or 0.0) for row in rows), default=0.0)
    extra = []
    for position_id, match in matches.items():
        if position_id in seen:
            continue
        extra.append({
            **match,
            "id": position_id,
            "score": floor,
            "person_id": match.get("person_id") or match.get("base_id") or base_person_id(position_id),
            "position_id": match.get("position_id") or position_id,
            "retrieval_mode": "title_filter",
            "has_core_regex": True,
            "has_adjacent_regex": False,
            "bucket": "hail_mary",
        })
    return extra


async def _batched_base_id_rows(
    payload: dict[str, Any],
    filters: tuple | None,
    *,
    top_k: int,
    include_attributes: list[str],
    force_filter_only: bool = False,
) -> list[dict[str, Any]]:
    import asyncio

    from search_common import (
        BASE_ID_BATCH_CONCURRENCY,
        BASE_ID_BATCH_SIZE,
        and_filters,
        chunks,
        comparison,
        is_filter_only_payload,
        merge_ranked_rows,
        strip_base_candidate_filter,
    )
    from search_embeddings import embedding

    base_ids = [str(value) for value in payload.get("base_candidate_ids") or [] if value]
    batch_values = chunks(base_ids, BASE_ID_BATCH_SIZE)
    base_filter = strip_base_candidate_filter(filters)
    filter_only = force_filter_only or is_filter_only_payload(payload)
    prior_mode = _prior_mode_for_payload(payload)
    semantic_query = str(payload.get("semantic_query") or "").strip()
    query_embedding = None if filter_only or not semantic_query else await embedding(semantic_query)
    semaphore = asyncio.Semaphore(max(1, BASE_ID_BATCH_CONCURRENCY))

    async def run_batch(batch_index: int, batch: list[str]) -> list[dict[str, Any]]:
        async with semaphore:
            batch_filters = and_filters(base_filter, comparison("base_id", "In", batch))
            if filter_only:
                rows = await _filter_only_role_rows(
                    batch_filters,
                    top_k=top_k,
                    include_attributes=include_attributes,
                    prior_mode=prior_mode,
                    allow_shortcut=False,
                )
            else:
                rows = await _hybrid_role_rows_single(
                    payload,
                    batch_filters,
                    top_k=top_k,
                    include_attributes=include_attributes,
                    query_embedding=query_embedding,
                )
            for row in rows:
                row["base_id_batch_index"] = batch_index
            return rows

    row_batches = await asyncio.gather(*(run_batch(index, batch) for index, batch in enumerate(batch_values)))
    rows = merge_ranked_rows(row_batches)
    for row in rows:
        row["retrieval_batched_base_ids"] = True
        row["base_id_batch_size"] = BASE_ID_BATCH_SIZE
        row["base_id_batch_count"] = len(batch_values)
    return rows


async def hybrid_role_rows(
    payload: dict[str, Any],
    filters: tuple | None,
    *,
    top_k: int,
    include_attributes: list[str],
) -> list[dict[str, Any]]:
    from search_common import is_filter_only_payload, should_batch_base_ids

    if should_batch_base_ids(payload):
        if is_filter_only_payload(payload) and not _has_extra_filters(filters):
            return await _filter_only_role_rows(filters, top_k=top_k, include_attributes=include_attributes, payload=payload)
        return await _batched_base_id_rows(payload, filters, top_k=top_k, include_attributes=include_attributes)
    if is_filter_only_payload(payload):
        return await _filter_only_role_rows(filters, top_k=top_k, include_attributes=include_attributes, payload=payload)
    return await _hybrid_role_rows_single(payload, filters, top_k=top_k, include_attributes=include_attributes)


class DuckDBRetrievalDriver:
    """``packs.search.core.backend.RetrievalDriver`` backed by local DuckDB."""

    def __init__(
        self,
        payload: dict[str, Any],
        filters: tuple | None,
        *,
        top_k: int,
        include_attributes: list[str],
        role_fn: Any = None,
        summary_fn: Any = None,
        company_signal_fn: Any = None,
    ) -> None:
        self.payload = dict(payload)
        self.filters = filters
        self.top_k = top_k
        self.include_attributes = list(include_attributes)
        self._role_fn = role_fn
        self._summary_fn = summary_fn
        self._company_signal_fn = company_signal_fn

    async def search_vertical(self, vertical: str, plan: Any) -> Any:
        from local_search_verticals import company_signal_rows, summary_search_rows
        from packs.search.core.retriever import VerticalOutput
        from search_common import strip_is_current_filter

        role_fn = self._role_fn or hybrid_role_rows
        summary_fn = self._summary_fn or summary_search_rows
        signal_fn = self._company_signal_fn or company_signal_rows

        if vertical == "role":
            rows = await role_fn(
                self.payload,
                self.filters,
                top_k=self.top_k,
                include_attributes=self.include_attributes,
            )
        elif vertical == "summary":
            rows = await summary_fn(
                self.payload,
                strip_is_current_filter(self.filters),
                top_k=self.top_k,
                include_attributes=self.include_attributes,
            )
        elif vertical == "company_signal":
            rows = await signal_fn(
                self.payload,
                self.filters,
                top_k=self.top_k,
                include_attributes=self.include_attributes,
            )
        else:
            rows = []

        scores: dict[str, float] = {}
        for row in rows:
            pid = str(row.get("person_id") or row.get("base_id") or row.get("id") or "").strip()
            if pid:
                scores[pid] = max(scores.get(pid, 0.0), float(row.get("score") or 0.0))
        return VerticalOutput(vertical=vertical, scores=scores, rows=rows)

    async def filter_only_people(self, plan: Any) -> Any:
        from packs.search.core.retriever import FilterOnlyOutput
        from search_common import should_batch_base_ids

        if self.filters is None:
            return FilterOnlyOutput()

        if self._role_fn is not None and self._role_fn is not hybrid_role_rows:
            rows = await self._role_fn(
                self.payload,
                self.filters,
                top_k=self.top_k,
                include_attributes=self.include_attributes,
            )
        elif should_batch_base_ids(self.payload):
            rows = await _batched_base_id_rows(
                self.payload,
                self.filters,
                top_k=self.top_k,
                include_attributes=self.include_attributes,
                force_filter_only=True,
            )
        else:
            rows = await _filter_only_role_rows(
                self.filters,
                top_k=self.top_k,
                include_attributes=self.include_attributes,
                payload=self.payload,
                prior_mode=plan.prior_mode,
                allow_shortcut=False,
            )
        person_ids = list(dict.fromkeys(
            str(r.get("person_id") or r.get("base_id") or r.get("id") or "").strip()
            for r in rows
            if (r.get("person_id") or r.get("base_id") or r.get("id"))
        ))
        return FilterOnlyOutput(person_ids=person_ids, rows=rows)

    async def scope_person_ids(self, person_ids: list[str], plan: Any) -> list[str]:
        # Local DuckDB is single-tenant — no cross-operator filtering needed.
        return list(person_ids)

    async def fetch_priors(self, person_ids: list[str], prior_mode: str) -> dict[str, float]:
        import asyncio

        if not person_ids or not is_local_backend():
            return {}
        if self._role_fn is not None and self._role_fn is not hybrid_role_rows:
            return {}
        try:
            return await asyncio.to_thread(local_store().person_priors, person_ids, prior_mode)
        except Exception:
            return {}
