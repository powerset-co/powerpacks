"""Refresh stale LinkedIn profiles in a people.csv from the shared Modal cache / gateway.

Preserves every non-LinkedIn row and merged channel field (emails, phones, warmth, tags),
while updating any LinkedIn profile whose cache file is older than *max_age_days* (or a
legacy Harmonic dump with no `fetched_at`) via `RapidApiClient.get_profile` (which hits
`proxy.powerset.dev` cache-first with `X-Freshness`).
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from packs.ingestion.primitives.enrich.profile_cache import (  # noqa: E402
    DEFAULT_PROFILE_CACHE_MAX_AGE_DAYS,
    indexed_profile_cache_path,
    is_cached_profile_fresh,
    parse_iso,
    profile_cache_index,
    read_usable_cached_profile,
)
from packs.ingestion.primitives.enrich.profile_transforms import (  # noqa: E402
    merge_provider_profile,
    normalize_rapidapi,
)
from packs.ingestion.primitives.enrich.rapidapi_client import (  # noqa: E402
    PROFILE_CONTENT,
    RapidApiClient,
)
from packs.shared.rate_limiter import StartRateLimiter  # noqa: E402
from packs.ingestion.schemas.people_schema import (  # noqa: E402
    PEOPLE_SCHEMA_COLUMNS,
    extract_public_identifier,
    normalize_linkedin_url,
    normalize_people_row,
)
from packs.shared.csv_io import CsvIO  # noqa: E402

MODAL_GATEWAY_MAX_RPM = float(os.environ.get("POWERPACKS_MODAL_PROFILE_MAX_RPM", "480"))
MODAL_GATEWAY_MAX_WORKERS = int(os.environ.get("POWERPACKS_MODAL_PROFILE_MAX_WORKERS", "32"))


def _row_needs_merge_from_cache(row: dict[str, Any], cached: dict[str, Any]) -> bool:
    """True when the fresh cache entry is newer than the row's embedded enrichment."""
    row_ts = parse_iso(str(row.get("enriched_at") or ""))
    cache_ts = parse_iso(str(cached.get("fetched_at") or cached.get("last_checked_at") or ""))
    if cache_ts is None:
        return False
    if row_ts is None:
        return True
    return cache_ts > row_ts


def refresh_people_csv_profiles(
    people_csv: Path,
    out_csv: Path,
    cache_dir: Path,
    *,
    max_age_days: float = DEFAULT_PROFILE_CACHE_MAX_AGE_DAYS,
    max_rpm: float = MODAL_GATEWAY_MAX_RPM,
    max_workers: int = MODAL_GATEWAY_MAX_WORKERS,
    client: RapidApiClient | None = None,
) -> dict[str, int]:
    """Refresh stale LinkedIn profiles in *people_csv* and write the result to *out_csv*.

    When *max_age_days* <= 0, no gateway calls are made and *people_csv* is copied unchanged.
    Transient gateway errors fall back to the existing row so no person is ever dropped.
    """
    rows = CsvIO.read_dict_rows(people_csv)
    stats = {
        "rows": len(rows),
        "linkedin_rows": 0,
        "fresh_cache_hits": 0,
        "merged_from_cache": 0,
        "fetched_from_gateway": 0,
        "unchanged": 0,
        "errors": 0,
    }
    if not rows or max_age_days <= 0:
        if people_csv.resolve() != out_csv.resolve():
            CsvIO.write_dict_rows(out_csv, PEOPLE_SCHEMA_COLUMNS, [normalize_people_row(r) for r in rows])
        stats["unchanged"] = len(rows)
        return stats

    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_index = profile_cache_index(cache_dir)
    api_client = client or RapidApiClient()
    rate_limiter = StartRateLimiter(max_rpm, 0.0)

    # Deduplicate slugs so overlapping rows only fetch once per run.
    slug_to_url: dict[str, str] = {}
    row_slugs: list[str] = []
    for row in rows:
        url = normalize_linkedin_url(str(row.get("linkedin_url") or row.get("public_profile_url") or ""))
        slug = str(row.get("public_identifier") or extract_public_identifier(url) or "").strip().lower()
        if slug:
            stats["linkedin_rows"] += 1
            slug_to_url.setdefault(slug, url or f"https://www.linkedin.com/in/{slug}")
        row_slugs.append(slug)

    fresh_records: dict[str, dict[str, Any]] = {}
    stale_slugs: list[str] = []

    def inspect_slug(slug: str) -> tuple[str, dict[str, Any] | None]:
        path = indexed_profile_cache_path(cache_dir, slug, cache_index)
        usable = read_usable_cached_profile(path, max_age_days=max_age_days)
        return slug, usable

    if slug_to_url:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(32, len(slug_to_url))) as pool:
            for slug, usable in pool.map(inspect_slug, slug_to_url):
                if usable is not None and is_cached_profile_fresh(usable, max_age_days):
                    fresh_records[slug] = usable
                else:
                    stale_slugs.append(slug)

    stats["fresh_cache_hits"] = len(fresh_records)
    print(
        f"[refresh-profiles] {len(slug_to_url)} unique LinkedIn slugs: "
        f"{len(fresh_records)} fresh (<={max_age_days:g}d), {len(stale_slugs)} stale/missing to check via gateway",
        flush=True,
    )

    if stale_slugs and api_client.api_key:
        started = time.monotonic()
        done = 0

        def fetch_slug(slug: str) -> tuple[str, dict[str, Any]]:
            return slug, api_client.get_profile(
                slug,
                slug_to_url[slug],
                cache_dir=cache_dir,
                max_age_days=max_age_days,
                wait_for_attempt=rate_limiter.wait,
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(stale_slugs)))) as pool:
            for slug, result in pool.map(fetch_slug, stale_slugs):
                done += 1
                if result.get("state") == PROFILE_CONTENT and result.get("data"):
                    fetched_at = ""
                    path = indexed_profile_cache_path(cache_dir, slug, None)
                    disk = read_usable_cached_profile(path)
                    if disk:
                        fetched_at = str(disk.get("fetched_at") or disk.get("last_checked_at") or "")
                    fresh_records[slug] = {
                        "fetched_at": fetched_at,
                        "raw_response": result["data"],
                        "normalized_profile": result.get("normalized_profile") or {},
                    }
                    if result.get("fetched"):
                        stats["fetched_from_gateway"] += 1
                elif result.get("state") != PROFILE_CONTENT:
                    stats["errors"] += 1
                if done == len(stale_slugs) or done % 500 == 0:
                    elapsed = max(0.1, time.monotonic() - started)
                    print(
                        f"[refresh-profiles] {done}/{len(stale_slugs)} checked "
                        f"({stats['fetched_from_gateway']} updated, {stats['errors']} empty/err, "
                        f"{done / elapsed * 60:.0f} rpm)",
                        flush=True,
                    )

    updated_rows: list[dict[str, Any]] = []
    for row, slug in zip(rows, row_slugs):
        norm_row = normalize_people_row(row)
        cached = fresh_records.get(slug) if slug else None
        if cached and _row_needs_merge_from_cache(norm_row, cached):
            raw = cached.get("raw_response")
            rapid = normalize_rapidapi(raw, slug, str(norm_row.get("linkedin_url") or slug_to_url.get(slug, "")))
            if rapid:
                merged = merge_provider_profile(norm_row, rapid, raw if isinstance(raw, dict) else None)
                if rapid.get("work_experiences") is not None:
                    merged["work_experiences"] = json.dumps(rapid["work_experiences"])
                if rapid.get("education") is not None:
                    merged["education"] = json.dumps(rapid["education"])
                if cached.get("fetched_at"):
                    merged["enriched_at"] = cached["fetched_at"]
                updated_rows.append(merged)
                stats["merged_from_cache"] += 1
                continue
        updated_rows.append(norm_row)
        stats["unchanged"] += 1

    tmp_out = out_csv.with_name(f".{out_csv.name}.tmp.{os.getpid()}")
    CsvIO.write_dict_rows(tmp_out, PEOPLE_SCHEMA_COLUMNS, updated_rows)
    tmp_out.replace(out_csv)
    return stats
