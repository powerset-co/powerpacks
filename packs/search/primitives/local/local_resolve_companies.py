#!/usr/bin/env python3
"""Resolve company names and company-attribute filters to company IDs."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import openai


PRIMITIVES_DIR = Path(__file__).resolve().parents[1]
LIB_DIR = PRIMITIVES_DIR / "lib"
SHARED_DIR = PRIMITIVES_DIR / "shared"
LOCAL_DIR = PRIMITIVES_DIR / "local"
for _path in [LIB_DIR, SHARED_DIR, LOCAL_DIR]:
    sys.path.insert(0, str(_path))

import local_search_backend as local_backend  # noqa: E402
from local_duckdb_store import LocalDuckDBSearchStore  # noqa: E402
from search_common import (  # noqa: E402
    comparison,
    location_filter_from_payload,
    load_env_file,
    reciprocal_rank_fusion,
    role_payload_from_state,
    row_attrs,
)
from search_embeddings import embedding  # noqa: E402
from ce_rerank import ce_rerank_companies  # noqa: E402
from packs.shared import models  # noqa: E402
from packs.ingestion.primitives.deep_context_v2 import decisions  # noqa: E402


STRONG_CONSISTENCY = {"level": "strong"}


def local_namespace_has_vectors(logical_name: str, field: str = "vector") -> bool:
    return local_backend.local_namespace_has_vectors(logical_name, field)


FUNDING_STAGE_MAP = {
    "pre_seed": 1,
    "pre-seed": 1,
    "seed": 2,
    "series_a": 3,
    "series a": 3,
    "series-a": 3,
    "series_b": 4,
    "series b": 4,
    "series-b": 4,
    "series_c": 5,
    "series c": 5,
    "series_d": 6,
    "series d": 6,
    "series_e": 7,
    "series e": 7,
    "series_f": 8,
    "series f": 8,
    "series_g": 9,
    "series g": 9,
    "series_h": 10,
    "series h": 10,
    "series_i": 11,
    "series i": 11,
    "late_stage": 50,
    "ipo": 90,
    "public": 91,
    "exited": 99,
}

COMPANY_ALIASES = {
    "facebook": ["Facebook", "Meta"],
    "meta": ["Meta", "Facebook"],
    "twitter": ["Twitter", "X"],
    "x": ["X", "Twitter"],
    "google": ["Google", "Alphabet"],
    "alphabet": ["Alphabet", "Google"],
}

SECTOR_STRATEGIES = {"hard_filter", "soft_union", "semantic_only", "staged"}


# Luna's question about one semantic company: would a search for people in this industry want
# its people. Measured 2026-11-17 on ten industries with no sector tag, judged blind: at 0.5 it
# kept 470 of 478 real matches and dropped 81% of the companies it was asked about, most of them
# a bare name with no description. It counts suppliers and sellers to the industry as matches: a
# stricter wording dropped a mining drilling contractor and a wine retailer.
KEEP_PROBABILITY = 0.5
COMPANY_QUESTION_VERSION = "company-match-1"


def company_question(description: str) -> dict[str, Any]:
    return {"type": "predicate", "name": "matches", "instructions": (
        f'Would someone searching for people who work in this industry want people from the company in `company`: '
        f'"{description}"? Answer yes when the company operates in, supplies, serves or sells in that industry as a '
        "real part of its business. Answer no when the connection is only investing in, advising or writing about "
        "it. When `company` is only a name with no description, answer no unless the name itself clearly says so. "
        "Judge only the supplied text.")}


def _refused(answers: list[decisions.Answer]) -> bool:
    return answers[0]["type"] != "predicate"


async def matching_companies(description: str, rows: list[dict[str, Any]], cache_dir: Path) -> list[dict[str, Any]]:
    """The rows Luna says match the description (Decisions API, answers saved under `cache_dir`).
    A company Luna refuses to answer for is kept; so is every row when a request still fails after
    its retries (decisions.MAX_RETRIES), and the answers that did arrive stay saved."""
    question = company_question(description)
    digests: list[str] = []
    requests: dict[str, dict[str, Any]] = {}
    for row in rows:
        text = row.get("semantic_text") or row.get("description") or row.get("company_name") or ""
        request = {"model": models.SEARCH_COMPANY_FILTER, "questions": [question],
                   "input": json.dumps({"company": text}, ensure_ascii=False)}
        digest = decisions.request_digest(COMPANY_QUESTION_VERSION, request)
        digests.append(digest)
        requests[digest] = request
    try:
        answers = await decisions.decide_all(requests, cache_dir, cache_only=False, stage="resolve_companies",
                                             on_progress=lambda done, total: None, refused=_refused)
    except openai.OpenAIError as e:
        print(f"[resolve_companies] Luna's company match failed, keeping every company: {e}", file=sys.stderr)
        return rows
    return [row for row, digest in zip(rows, digests)
            if _refused(answers[digest]) or answers[digest][0]["probability"] >= KEEP_PROBABILITY]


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


def normalize_stage(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    return FUNDING_STAGE_MAP.get(str(value).strip().lower().replace("-", "_")) or FUNDING_STAGE_MAP.get(str(value).strip().lower())


def date_to_yyyymmdd(value: Any) -> int | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if len(text) == 4 and text.isdigit():
        return int(f"{text}0101")
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return int(dt.strftime("%Y%m%d"))


def expanded_company_names(names: list[str]) -> list[str]:
    expanded: list[str] = []
    for name in names:
        key = name.strip().lower()
        expanded.extend(COMPANY_ALIASES.get(key, [name]))
    return list(dict.fromkeys(name for name in expanded if name))


def company_location_filter(payload: dict[str, Any]) -> tuple | None:
    return location_filter_from_payload(payload, [
        ("company_cities", "city", "In"),
        ("company_states", "state", "In"),
        ("company_countries", "country", "In"),
        ("company_metro_areas", "metro_area", "In"),
        ("company_macro_regions", "macro_region", "In"),
    ])


_CUSTOMER_TYPE_ALIASES: dict[str, tuple[str, ...]] = {
    "b2b": ("B2B",),
    "business": ("B2B",),
    "business (b2b)": ("B2B",),
    "business_(b2b)": ("B2B",),
    "b2c": ("B2C",),
    "consumer": ("B2C",),
    "consumer (b2c)": ("B2C",),
    "consumer_(b2c)": ("B2C",),
    "b2g": ("B2G",),
    "government": ("B2G",),
    "government (b2g)": ("B2G",),
    "government_(b2g)": ("B2G",),
    "business (b2g)": ("B2G",),
    "business_(b2g)": ("B2G",),
    "both": ("B2B", "B2C"),
    "b2b and b2c": ("B2B", "B2C"),
    "b2b/b2c": ("B2B", "B2C"),
    "b2b_b2c": ("B2B", "B2C"),
}


def _normalize_customer_type_values(values: Any) -> list[str]:
    if isinstance(values, str):
        items = [values]
    elif isinstance(values, (list, tuple, set)):
        items = list(values)
    else:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for raw in items:
        if raw is None:
            continue
        text = str(raw).strip()
        if not text:
            continue
        mapped = _CUSTOMER_TYPE_ALIASES.get(text.lower())
        for tok in (mapped if mapped is not None else (text,)):
            if tok not in seen:
                seen.add(tok)
                out.append(tok)
    return out


def company_attribute_filters(payload: dict[str, Any], *, include_soft: bool = True, only_soft: bool = False) -> tuple | None:
    filters: list[tuple] = []
    mapping = [
        ("entity_types", "entity_types", "ContainsAny"),
        ("technology_types", "technology_types", "ContainsAny"),
        ("customer_types", "customer_type", "ContainsAny"),
        ("customer_type", "customer_type", "ContainsAny"),
        ("investors", "investor_urns", "ContainsAny"),
        ("investor_urns", "investor_urns", "ContainsAny"),
        ("accelerators", "accelerators", "ContainsAny"),
        ("yc_batches", "yc_batches", "ContainsAny"),
        ("stages", "stage", "In"),
        ("company_stages", "stage", "In"),
        ("stage", "stage", "In"),
    ]
    soft_mapping = [
        ("sector_types", "sector_types", "ContainsAny"),
    ]
    if not only_soft:
        loc_filter = company_location_filter(payload)
        if loc_filter is not None:
            filters.append(loc_filter)
    active_mapping = soft_mapping if only_soft else mapping + (soft_mapping if include_soft else [])
    for payload_key, field, op in active_mapping:
        values = payload.get(payload_key)
        if field == "customer_type" and values:
            values = _normalize_customer_type_values(values)
        if values:
            filters.append(comparison(field, op, values))


    if only_soft:
        return None if not filters else filters[0] if len(filters) == 1 else ("And", filters)

    for field, min_key, max_key in [
        ("funding_total", "funding_amount_min", "funding_amount_max"),
        ("headcount", "headcount_min", "headcount_max"),
        ("valuation", "valuation_min", "valuation_max"),
        ("founded_year", "founded_year_min", "founded_year_max"),
    ]:
        if payload.get(min_key) is not None or payload.get(max_key) is not None:
            filters.append(comparison(field, "Gt", 0))

    for payload_key, field, op in [
        ("funding_amount_min", "funding_total", "Gte"),
        ("funding_amount_max", "funding_total", "Lte"),
        ("headcount_min", "headcount", "Gte"),
        ("headcount_max", "headcount", "Lte"),
        ("valuation_min", "valuation", "Gte"),
        ("valuation_max", "valuation", "Lte"),
        ("founded_year_min", "founded_year", "Gte"),
        ("founded_year_max", "founded_year", "Lte"),
    ]:
        if payload.get(payload_key) is not None:
            filters.append(comparison(field, op, payload[payload_key]))

    last_funding_after = date_to_yyyymmdd(payload.get("last_funding_after"))
    last_funding_before = date_to_yyyymmdd(payload.get("last_funding_before"))
    if last_funding_after is not None:
        filters.append(comparison("last_funding_at", "Gte", last_funding_after))
    if last_funding_before is not None:
        filters.append(comparison("last_funding_at", "Lte", last_funding_before))

    min_stage = normalize_stage(payload.get("funding_stage_min"))
    max_stage = normalize_stage(payload.get("funding_stage_max"))
    if min_stage is not None or max_stage is not None:
        filters.append(comparison("funding_stage", "Gt", 0))
    if min_stage is not None:
        filters.append(comparison("funding_stage", "Gte", min_stage))
    if max_stage is not None:
        filters.append(comparison("funding_stage", "Lte", max_stage))

    if not filters:
        return None
    return filters[0] if len(filters) == 1 else ("And", filters)


def combine_filters(*filters: tuple | None) -> tuple | None:
    active = [flt for flt in filters if flt is not None]
    if not active:
        return None
    return active[0] if len(active) == 1 else ("And", active)


def sector_strategy(payload: dict[str, Any], default: str) -> str:
    value = str(payload.get("company_sector_strategy") or default).strip().lower()
    if value not in SECTOR_STRATEGIES:
        raise ValueError(f"invalid company_sector_strategy: {value}")
    return value


def sector_min_results(payload: dict[str, Any], default: int) -> int:
    value = payload.get("company_sector_min_results", default)
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid company_sector_min_results: {value}") from exc
    return max(parsed, 0)


COMPANY_INCLUDE_ATTRIBUTES = [
    "company_name",
    "name_aliases_text",
    "semantic_text",
    "doc2query_text",
    "entity_sector_text",
    "headcount",
    "funding_stage",
    "funding_total",
    "sector_types",
    "entity_types",
    "technology_types",
    "customer_type",
    "investor_urns",
    "yc_batches",
    "founded_year",
    "last_funding_at",
    "valuation",
    "stage",
    "accelerators",
    "city",
    "state",
    "country",
    "metro_area",
    "macro_region",
    "website_domain",
    "linkedin_url",
    "logo_url",
    "description",
]


def company_attrs(row: Any) -> dict[str, Any]:
    return row_attrs(row, COMPANY_INCLUDE_ATTRIBUTES)


async def exact_name_lookup(names: list[str], filters: tuple | None, *, top_k: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    ns = local_backend.namespace("companies")
    for name in names:
        name_filter = comparison("company_name", "Eq", name)
        query_filter = ("And", [filters, name_filter]) if filters else name_filter

        def run_query() -> Any:
            return ns.query(
                filters=query_filter,
                rank_by=["id", "asc"],
                top_k=top_k,
                include_attributes=COMPANY_INCLUDE_ATTRIBUTES,
                consistency=STRONG_CONSISTENCY,
            )

        response = await asyncio.to_thread(run_query)
        rows.extend(company_attrs(row) for row in (response.rows or []))
    return rows


async def name_bm25_lookup(names: list[str], filters: tuple | None, *, top_k: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    ns = local_backend.namespace("companies")
    for name in names:
        def run_query() -> Any:
            return ns.query(
                rank_by=("name_aliases_text", "BM25", name),
                filters=filters,
                top_k=top_k,
                include_attributes=COMPANY_INCLUDE_ATTRIBUTES,
                consistency=STRONG_CONSISTENCY,
            )

        response = await asyncio.to_thread(run_query)
        rows.extend(company_attrs(row) for row in (response.rows or []))
    return rows


async def company_rows_for_names(
    names: list[str], filters: tuple | None, *, top_k: int,
) -> list[dict[str, Any]]:
    names = expanded_company_names(names)
    rows = await exact_name_lookup(names, filters, top_k=top_k)
    rows = rows or await name_bm25_lookup(names, filters, top_k=top_k)
    if rows:
        return rows
    store = local_backend.local_store()
    try:
        for name in names:
            found, _ = await asyncio.to_thread(name_directory_lookup, name, filters, top_k=top_k, store=store)
            rows.extend(found)
    finally:
        store.conn.close()
    return rows


# The directory's orders within a match tier: `sort` picks the leading column, `direction` its way.
DIRECTORY_ORDERS = {
    "people": "people_count {d}, headcount {d} NULLS LAST, company_name, id",
    "headcount": "headcount {d} NULLS LAST, people_count {d}, company_name, id",
    "name": "company_name {d}, id",
}


def name_directory_lookup(name: str, filters: tuple | None, *, top_k: int | None, store: LocalDuckDBSearchStore,
                          offset: int = 0, include_attributes: list[str] = COMPANY_INCLUDE_ATTRIBUTES,
                          sort: str = "people", direction: str = "desc",
                          current_only: bool = False) -> tuple[list[dict[str, Any]], int]:
    """Match directory tiers, then order by `sort` (distinct local people, company headcount or name).
    Each row carries `people_count`, the people it was ordered by: everyone who held a position there,
    or with `current_only` those who hold one now.

    Two narrow reads: the tiers and the order run over ids, names, domains and headcounts alone,
    with `total` counting every match, and the page's attributes come by id afterwards; the
    vectors and long text never leave disk for the rows not shown. An empty name matches every
    company (tier 1). top_k None returns every match from `offset`. Returns the page and the total."""
    query = name.strip().lower()
    order = DIRECTORY_ORDERS[sort].format(d={"asc": "ASC", "desc": "DESC"}[direction])
    page = store.query_rows_sql(
        "companies",
        r"""WITH people AS (
            SELECT company_id, count(DISTINCT person_id) AS people_count
            FROM local_people_positions""" + (" WHERE is_current" if current_only else "") + r""" GROUP BY company_id
        ), ranked AS (
            SELECT filtered.*, coalesce(people.people_count, 0) AS people_count, CASE
                WHEN ? <> '' AND (lower(company_name) = ? OR lower(website_domain) = ?
                    OR split_part(lower(website_domain), '.', 1) = ?) THEN 0
                WHEN starts_with(lower(company_name), ?) OR starts_with(lower(website_domain), ?) THEN 1
                WHEN regexp_matches(lower(company_name), ?) THEN 2
                WHEN jaro_winkler_similarity(lower(company_name), ?) >= 0.94
                    OR jaro_winkler_similarity(split_part(lower(website_domain), '.', 1), ?) >= 0.94 THEN 3
                ELSE 4 END AS tier
            FROM filtered
            LEFT JOIN people ON people.company_id = filtered.id
        )
        SELECT *, count(*) OVER () AS total FROM ranked WHERE tier < 4
        ORDER BY tier, """ + order + r"""
        LIMIT ? OFFSET ?""",
        # The query and the pattern bind as constants, each where it is used: a CROSS JOIN'd value is a
        # column, and a regex given as a column is compiled again for every row (120 ms at 50k).
        [*[query] * 6, r"(^|\W)" + re.escape(query), query, query, top_k, offset],
        filters=filters, include_attributes=["company_name", "headcount", "website_domain"], carry=("total", "people_count"),
    )
    if not page:
        return [], 0
    ids = [row["id"] for row in page]
    by_id = {row["id"]: row for row in store.filter_only_rows_for_namespace("companies", ("id", "In", ids), include_attributes)}
    return [dict(by_id[row["id"]], people_count=int(row["people_count"])) for row in page], int(page[0]["total"])


def dedupe_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for row in rows:
        cid = str(row.get("id") or "")
        if not cid or cid in seen:
            continue
        seen.add(cid)
        result.append(row)
    return result


def vector_from_payload(payload: dict[str, Any]) -> list[float] | None:
    for key in ("company_query_vector", "company_query_embedding", "query_vector", "query_embedding"):
        value = payload.get(key)
        if isinstance(value, list) and value:
            try:
                return [float(item) for item in value]
            except (TypeError, ValueError):
                raise ValueError(f"invalid {key}: expected a numeric vector")
    return None


async def semantic_lookup(queries: list[str], filters: tuple | None, *, top_k: int, query_vector: list[float] | None = None) -> list[dict[str, Any]]:
    query = " ".join(str(value).strip() for value in queries if str(value).strip())
    if not query and query_vector is None:
        return []

    ns = local_backend.namespace("companies")
    include_attributes = COMPANY_INCLUDE_ATTRIBUTES
    subqueries = []
    weights = []
    if True:
        if query:
            for field, weight in [
                ("name_aliases_text", 0.25),
                ("semantic_text", 0.45),
                ("doc2query_text", 0.35),
                ("entity_sector_text", 0.25),
                ("word_text", 0.25),
            ]:
                subqueries.append({
                    "rank_by": (field, "BM25", query),
                    "top_k": top_k,
                    "include_attributes": include_attributes,
                    "filters": filters,
                })
                weights.append(weight)
        if local_namespace_has_vectors("companies") and (query_vector is not None or os.getenv("POWERPACKS_LOCAL_COMPANY_VECTOR_SEARCH") == "1"):
            query_embedding = query_vector if query_vector is not None else await embedding(query)
            subqueries.append({
                "rank_by": ("vector", "kNN", query_embedding),
                "top_k": top_k,
                "include_attributes": include_attributes,
                "filters": filters if filters is not None else ("id", "NotEq", "__impossible__"),
            })
            weights.append(0.6)
    else:
        query_embedding = query_vector if query_vector is not None else await embedding(query)
        subqueries = []
        weights = []
        if query:
            subqueries.extend([
                {
                    "rank_by": ("semantic_text", "BM25", query),
                    "top_k": top_k,
                    "include_attributes": include_attributes,
                    "filters": filters,
                },
                {
                    "rank_by": ("doc2query_text", "BM25", query),
                    "top_k": top_k,
                    "include_attributes": include_attributes,
                    "filters": filters,
                },
                {
                    "rank_by": ("entity_sector_text", "BM25", query),
                    "top_k": top_k,
                    "include_attributes": include_attributes,
                    "filters": filters,
                },
            ])
            weights.extend([0.45, 0.35, 0.25])
        subqueries.append({
            "rank_by": ("vector", "kNN", query_embedding),
            "top_k": top_k,
            "include_attributes": include_attributes,
            "filters": filters if filters is not None else ("id", "NotEq", "__impossible__"),
        })
        weights.append(0.6)

    if not subqueries:
        return []

    def run_query() -> Any:
        return ns.multi_query(queries=subqueries, consistency=STRONG_CONSISTENCY)

    response = await asyncio.to_thread(run_query)
    result_sets = response.results or []
    result_lists = [result_set.rows or [] for result_set in result_sets]
    fused = reciprocal_rank_fusion(result_lists, weights[: len(result_lists)])

    attrs: dict[str, dict[str, Any]] = {}
    for result_set in result_sets:
        for row in result_set.rows or []:
            attrs.setdefault(str(row.id), company_attrs(row))

    rows: list[dict[str, Any]] = []
    for cid, score in fused[:top_k]:
        row = dict(attrs.get(cid) or {"id": cid})
        row["score"] = score
        row["source"] = "semantic"
        rows.append(row)
    return rows


async def filter_only_company_rows(filters: tuple | None, *, page_size: int, max_results: int) -> list[dict[str, Any]]:
    if filters is None:
        return []
    return await local_backend.filter_only_rows_for_namespace(
        "companies",
        filters,
        COMPANY_INCLUDE_ATTRIBUTES,
        page_size=page_size,
        max_results=max_results,
    )


async def run(args: argparse.Namespace) -> dict[str, Any]:
    load_env_file(Path(args.env_file) if args.env_file else None)
    state_path = Path(args.state) if args.state else None
    state = read_json(state_path) if state_path else {}
    payload = json.loads(args.payload_json) if args.payload_json else role_payload_from_state(state)

    existing = [str(cid) for cid in payload.get("company_ids") or [] if cid]
    # Local company ids are UUIDs. Remote-id-space values (e.g. prod harmonic
    # URNs) can never match the local index, so passing them through would
    # silently zero downstream company intersections. Fail loudly instead.
    foreign = [cid for cid in existing if cid.startswith("urn:")]
    if foreign:
        raise SystemExit(
            "local company resolution received non-local company_ids "
            f"({', '.join(foreign[:3])}{'…' if len(foreign) > 3 else ''}); "
            "pass company_names so they resolve against the local index"
        )
    names = [str(name) for name in payload.get("company_names") or [] if name]
    semantic_queries = [str(query).strip() for query in payload.get("company_semantic_queries") or [] if str(query).strip()]
    query_vector = vector_from_payload(payload)
    filters = company_attribute_filters(payload)
    hard_filters = company_attribute_filters(payload, include_soft=False)
    soft_filters = company_attribute_filters(payload, only_soft=True)
    soft_union_filters = combine_filters(hard_filters, soft_filters)
    strategy = sector_strategy(payload, args.company_sector_strategy)
    min_results = sector_min_results(payload, args.company_sector_min_results)

    rows: list[dict[str, Any]] = []
    hard_semantic_count = 0
    sector_strategy_broadened = False
    ce_result = None
    matched = None
    if names:
        rows.extend(await company_rows_for_names(names, filters, top_k=args.name_top_k))
    if semantic_queries or query_vector is not None:
        # Collect semantic/vector rows separately for CE filtering
        semantic_rows_all: list[dict[str, Any]] = []
        if strategy == "hard_filter":
            semantic_rows = await semantic_lookup(semantic_queries, filters, top_k=args.semantic_top_k, query_vector=query_vector)
            hard_semantic_count = len(dedupe_rows(semantic_rows))
            semantic_rows_all.extend(semantic_rows)
        elif strategy == "semantic_only" or soft_filters is None:
            semantic_rows = await semantic_lookup(semantic_queries, hard_filters, top_k=args.semantic_top_k, query_vector=query_vector)
            hard_semantic_count = len(dedupe_rows(semantic_rows))
            semantic_rows_all.extend(semantic_rows)
        elif strategy == "staged":
            hard_rows = await semantic_lookup(semantic_queries, filters, top_k=args.semantic_top_k, query_vector=query_vector)
            hard_semantic_count = len(dedupe_rows(hard_rows))
            semantic_rows_all.extend(hard_rows)
            sector_strategy_broadened = hard_semantic_count < min_results
            if sector_strategy_broadened:
                semantic_rows_all.extend(await semantic_lookup(semantic_queries, hard_filters, top_k=args.semantic_top_k, query_vector=query_vector))
        else:
            semantic_rows = await semantic_lookup(semantic_queries, hard_filters, top_k=args.semantic_top_k, query_vector=query_vector)
            hard_semantic_count = len(dedupe_rows(semantic_rows))
            semantic_rows_all.extend(semantic_rows)

        # The semantic rows are cut by the models before the union with sector filter rows: the
        # cross-encoder when there are many, then Luna on whether each one matches the description.
        semantic_rows_kept = dedupe_rows(semantic_rows_all)
        query_text = " ".join(semantic_queries)
        if len(semantic_rows_kept) > args.ce_threshold and not args.no_ce:
            ce_result = await ce_rerank_companies(
                query_text,
                semantic_rows_kept,
                top_n=args.ce_top_n or len(semantic_rows_kept),
                model=args.ce_model,
                batch_size=args.ce_batch_size,
                concurrency=args.ce_concurrency,
            )
            semantic_rows_kept = ce_result["scored_companies"]
        if query_text and not args.no_ce:
            unmatched_count = len(semantic_rows_kept)
            semantic_rows_kept = await matching_companies(
                query_text, semantic_rows_kept,
                Path(local_backend.explicit_local_backend_path()).parent / "company-decisions")
            matched = {"asked": unmatched_count, "matched": len(semantic_rows_kept)}
        rows.extend(semantic_rows_kept)

        # Soft filter rows always pass through (sector/entity type matches)
        if semantic_queries and soft_filters is not None and (strategy == "soft_union" or sector_strategy_broadened):
            soft_rows = await filter_only_company_rows(
                soft_union_filters,
                page_size=args.page_size,
                max_results=args.max_soft_companies,
            )
            for row in soft_rows:
                row["source"] = row.get("source") or "soft_filter"
            rows.extend(soft_rows)
    if filters is not None and not names and not semantic_queries:
        rows.extend(await filter_only_company_rows(filters, page_size=args.page_size, max_results=args.max_companies))

    rows = dedupe_rows(rows)

    # Optional: CE on all rows (semantic + sector) for testing
    if semantic_queries and args.ce_all and len(rows) > args.ce_threshold and not args.no_ce:
        query_text = " ".join(semantic_queries)
        ce_all_result = await ce_rerank_companies(
            query_text,
            rows,
            top_n=args.ce_top_n or len(rows),
            model=args.ce_model,
            batch_size=args.ce_batch_size,
            concurrency=args.ce_concurrency,
        )
        rows = ce_all_result["scored_companies"]
        if not ce_result:
            ce_result = ce_all_result
        else:
            ce_result["ce_all"] = {
                "pre_ce_count": ce_all_result["total_scored"],
                "post_ce_count": ce_all_result["kept"],
                "threshold": ce_all_result.get("threshold"),
                "mean_score": ce_all_result.get("mean_score"),
                "std_score": ce_all_result.get("std_score"),
            }

    company_ids = list(dict.fromkeys([*existing, *(str(row["id"]) for row in rows if row.get("id"))]))
    result = {
        "namespace": local_backend.namespace_name("companies"),
        "company_names": expanded_company_names(names),
        "company_semantic_queries": semantic_queries,
        "company_ids": company_ids[:args.max_companies] if args.max_companies else company_ids,
        "resolved_count": min(len(company_ids), args.max_companies) if args.max_companies else len(company_ids),
        "truncated": bool(args.max_companies and len(company_ids) > args.max_companies),
        "sample_companies": rows[:20],
        "used_attribute_filters": filters is not None,
        "used_semantic_search": bool(semantic_queries or query_vector is not None),
        "company_sector_strategy": strategy,
        "company_sector_min_results": min_results,
        "hard_semantic_count": hard_semantic_count,
        "sector_strategy_broadened": sector_strategy_broadened,
        "soft_filter_unioned": bool(semantic_queries and soft_filters is not None and (strategy == "soft_union" or sector_strategy_broadened)),
    }
    if ce_result:
        result["ce_rerank"] = {
            "pre_ce_count": ce_result["total_scored"],
            "post_ce_count": ce_result["kept"],
            "model": ce_result["ce_model"],
            "elapsed_ms": ce_result["elapsed_ms"],
            "threshold": ce_result.get("threshold"),
            "mean_score": ce_result.get("mean_score"),
            "std_score": ce_result.get("std_score"),
            # Absent when the cross-encoder was skipped for want of a key and passed every company through.
            "score_distribution": ce_result.get("score_distribution"),
        }
    if matched:
        result["company_match"] = matched
    return result


def record_step(state_path: Path, state: dict[str, Any], output: dict[str, Any], elapsed_ms: int) -> None:
    now = now_iso()
    state.setdefault("steps", []).append({
        "id": "resolve_companies",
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
        "step_id": "resolve_companies",
        "status": "completed",
        "timestamp": now,
        "elapsed_ms": elapsed_ms,
        "resolved_count": output.get("resolved_count"),
    })


def main() -> None:
    parser = argparse.ArgumentParser(description="Resolve company constraints to company IDs")
    parser.add_argument("--state")
    parser.add_argument("--payload-json")
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--write-state", action="store_true")
    parser.add_argument("--name-top-k", type=int, default=20)
    parser.add_argument("--semantic-top-k", type=int, default=1000, help="Per-subquery VSS/BM25 top_k for company semantic lookup; CE adaptively prunes the fused pool")
    parser.add_argument("--company-sector-strategy", choices=sorted(SECTOR_STRATEGIES), default="soft_union")
    parser.add_argument("--company-sector-min-results", type=int, default=500)
    parser.add_argument("--max-soft-companies", type=int, default=0, help="Max soft filter companies (0 = paginate all)")
    parser.add_argument("--page-size", type=int, default=10000)
    parser.add_argument("--max-companies", type=int, default=0, help="Max companies in output (0 = no cap)")
    # CE rerank args
    parser.add_argument("--no-ce", action="store_true", help="Skip the model steps on semantic rows: the cross-encoder and Luna's match")
    parser.add_argument("--ce-all", action="store_true", help="Run CE on ALL rows (semantic + sector filter), not just semantic")
    parser.add_argument("--ce-threshold", type=int, default=500, help="Min companies to trigger CE rerank")
    parser.add_argument("--ce-top-n", type=int, default=0, help="Hard cap after CE (0 = use adaptive threshold only)")
    parser.add_argument("--ce-model", default=None, help="Model for CE scoring (default: ce_rerank's)")
    parser.add_argument("--ce-batch-size", type=int, default=20, help="Companies per CE API call")
    parser.add_argument("--ce-concurrency", type=int, default=64, help="Max parallel CE API calls")
    parser.add_argument("--local-db", help="The local DuckDB index to resolve against")
    args = parser.parse_args()
    if args.local_db:
        local_backend.configure_local_backend(args.local_db)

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
