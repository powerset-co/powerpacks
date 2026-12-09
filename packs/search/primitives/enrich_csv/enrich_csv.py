#!/usr/bin/env python3
"""Enrich any candidate CSV with free Talent Index scores or approval-gated Apollo emails.

Reuses existing Powerpacks clients (no duplicate HTTP wrappers):
- Talent Index (free read): ``packs.search.primitives.deep_search.pin_confidence``
- Work emails (Apollo, approval-gated): ``packs.apollo.primitives.build_outbound.build_outbound``
- CSV I/O and formula safety: ``packs.shared.csv_io.CsvIO``
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packs.apollo.primitives.build_outbound.build_outbound import (  # noqa: E402
    ApolloClient,
    email_from_person,
    mask_for_console,
)
from packs.search.primitives.deep_search import pin_confidence as pc  # noqa: E402
from packs.shared.csv_io import CsvIO  # noqa: E402

LINKEDIN_COLUMNS = ("linkedin_url", "linkedin", "linkedin_profile_url", "profile_url", "url")
EMAIL_COLUMNS = ("email", "email_address", "work_email")
_UNFINISHED_EMAIL_STATUSES = {"", "skipped_cap", "no_linkedin_url"}
APOLLO_BATCH_SIZE = 10


def _write_csv_atomic(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as handle:
        writer = CsvIO.dict_writer(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({col: CsvIO.safe_csv_cell(row.get(col, "")) for col in fieldnames})
    tmp.replace(path)


def _linkedin_of(row: dict[str, Any]) -> str | None:
    for col in LINKEDIN_COLUMNS:
        raw = str(row.get(col) or "").strip()
        if raw:
            canon = pc.canonical_linkedin(raw)
            if canon:
                return canon
    return None


def _existing_email(row: dict[str, Any]) -> str:
    for col in EMAIL_COLUMNS:
        val = str(row.get(col) or "").strip()
        if "@" in val:
            return val
    return ""


def _read_rows(path: Path) -> tuple[list[str], list[dict[str, Any]]]:
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as handle:
        reader = CsvIO.dict_reader(handle)
        fieldnames = list(reader.fieldnames or [])
        rows = [dict(row) for row in reader]
    return fieldnames, rows


def _extend_fields(fieldnames: list[str], additions: tuple[str, ...]) -> list[str]:
    out = list(fieldnames)
    for col in additions:
        if col not in out:
            out.append(col)
    return out


def _emit(payload: dict[str, Any]) -> None:
    print(json.dumps(mask_for_console(payload), indent=2, sort_keys=True))


def enrich_talent_index(
    input_path: Path,
    output_path: Path,
    *,
    api_key: str,
    scoring_mode: str = "employee",
    http: httpx.Client | None = None,
) -> dict[str, Any]:
    if not api_key:
        raise RuntimeError("POWERSET_API_KEY is required for Talent Index lookup")
    fieldnames, rows = _read_rows(input_path)
    out_fields = _extend_fields(fieldnames, ("talent_index", "talent_index_scored_at"))
    row_urls = [_linkedin_of(row) for row in rows]
    unique_urls = list(dict.fromkeys(url for url in row_urls if url))

    records: dict[str, dict[str, Any]] = {}
    own_client = http is None
    client = http or httpx.Client(timeout=60.0)
    try:
        headers = {"Authorization": f"Bearer {api_key}"}
        for start in range(0, len(unique_urls), pc.TASTE_BATCH_URLS):
            chunk = unique_urls[start : start + pc.TASTE_BATCH_URLS]
            resp = client.get(pc.taste_url(chunk, scoring_mode=scoring_mode), headers=headers)
            resp.raise_for_status()
            records.update(pc.parse_taste_records(resp.json()))
    finally:
        if own_client:
            client.close()

    scored_rows = 0
    unscored_rows = 0
    invalid_rows = 0
    for row, url in zip(rows, row_urls):
        if not url:
            invalid_rows += 1
            row.setdefault("talent_index", "")
            row.setdefault("talent_index_scored_at", "")
            continue
        rec = records.get(url) or {}
        score = rec.get("score")
        if score is not None:
            scored_rows += 1
            row["talent_index"] = score
            row["talent_index_scored_at"] = rec.get("scored_at") or ""
        else:
            unscored_rows += 1
            row["talent_index"] = ""
            row["talent_index_scored_at"] = ""

    _write_csv_atomic(output_path, out_fields, rows)
    return {
        "primitive": "enrich_csv",
        "command": "talent-index",
        "status": "completed",
        "scoring_mode": scoring_mode,
        "total_rows": len(rows),
        "unique_urls": len(unique_urls),
        "scored": scored_rows,
        "unscored": unscored_rows,
        "skipped_invalid_urls": invalid_rows,
        "output": str(output_path),
    }


def _extract_matches_in_order(resp: dict[str, Any], chunk_urls: list[str]) -> dict[str, tuple[str, str]]:
    """Map requested canonical LinkedIn URL -> (email, status) from one Apollo /people/bulk_match response.

    Matches by canonical URL first (safe even if response order ever differs); falls back to
    positional alignment only for items whose echoed URL is redirected/missing when lengths match.
    """
    raw_items: list[Any] = []
    for key in ("matches", "people", "contacts", "data"):
        val = resp.get(key)
        if isinstance(val, list):
            raw_items = val
            break

    requested_set = set(chunk_urls)
    found: dict[str, tuple[str, str]] = {}
    unmatched_positional: list[tuple[int, str, str]] = []
    positional = len(raw_items) == len(chunk_urls)

    for index, item in enumerate(raw_items):
        if not isinstance(item, dict):
            continue
        email = email_from_person(item)
        status = str(item.get("email_status") or ("found" if email else "not_found"))
        val_pair = (email, status if email else "not_found")
        url = pc.canonical_linkedin(item.get("linkedin_url") or item.get("linkedin_profile_url") or "")
        if url and url in requested_set:
            found[url] = val_pair
        elif positional:
            unmatched_positional.append((index, val_pair[0], val_pair[1]))

    for index, email, status in unmatched_positional:
        target_url = chunk_urls[index]
        if target_url not in found:
            found[target_url] = (email, status)

    for url in chunk_urls:
        found.setdefault(url, ("", "not_found"))
    return found


def _seed_completed_lookups(rows: list[dict[str, Any]]) -> dict[str, tuple[str, str]]:
    """Extract already-completed email lookups (both hits and terminal not_found) by canonical URL."""
    completed: dict[str, tuple[str, str]] = {}
    for row in rows:
        url = _linkedin_of(row)
        if not url:
            continue
        email = _existing_email(row)
        status = str(row.get("email_status") or "").strip()
        if email:
            completed[url] = (email, status or "existing")
        elif status and status not in _UNFINISHED_EMAIL_STATUSES and url not in completed:
            completed[url] = ("", status)
    return completed


def enrich_emails(
    input_path: Path,
    output_path: Path,
    *,
    api_key: str,
    max_credits: int = 50,
    confirm_spend: bool = False,
    apollo_client: ApolloClient | None = None,
) -> tuple[int, dict[str, Any]]:
    if max_credits < 0:
        raise RuntimeError("--max-credits must be >= 0")
    fieldnames, rows = _read_rows(input_path)
    out_fields = _extend_fields(fieldnames, ("email", "email_status"))

    # Reuse completed lookups (hits and terminal not_found) from both input rows and any prior
    # checkpoint at output_path so resuming after a cap or mid-run failure never repeats lookups.
    completed_by_url: dict[str, tuple[str, str]] = {}
    if output_path.exists() and output_path.resolve() != input_path.resolve():
        _, checkpoint_rows = _read_rows(output_path)
        completed_by_url.update(_seed_completed_lookups(checkpoint_rows))
    completed_by_url.update(_seed_completed_lookups(rows))

    row_urls = [_linkedin_of(row) for row in rows]
    preexisting_rows: set[int] = set()
    no_url_count = 0
    pending_urls: list[str] = []
    seen_pending: set[str] = set()
    for index, (row, url) in enumerate(zip(rows, row_urls)):
        if _existing_email(row) or (url and url in completed_by_url):
            preexisting_rows.add(index)
        elif not url:
            no_url_count += 1
        elif url not in seen_pending:
            seen_pending.add(url)
            pending_urls.append(url)
    existing_count = len(preexisting_rows)

    capped_urls = pending_urls[:max_credits]
    if capped_urls and not confirm_spend:
        return 20, {
            "primitive": "enrich_csv",
            "command": "emails",
            "status": "blocked_approval",
            "message": (
                f"Look up work emails for {len(capped_urls)} people via Apollo "
                f"(cap {max_credits}; {len(pending_urls)} remaining lookups, {existing_count} already completed)? "
                "Re-run with --confirm-spend after user confirmation."
            ),
            "total_rows": len(rows),
            "existing_emails": existing_count,
            "missing_unique_urls": len(pending_urls),
            "will_lookup": len(capped_urls),
            "max_credits": max_credits,
            "no_linkedin_url": no_url_count,
        }

    if capped_urls and not api_key and apollo_client is None:
        raise RuntimeError("APOLLO_API_KEY is required for Apollo email lookup")

    client = apollo_client or (ApolloClient(api_key=api_key) if capped_urls else None)
    newly_matched: dict[str, tuple[str, str]] = {}
    batches_run = 0

    def _apply_and_write() -> tuple[int, int, int]:
        found_rows = 0
        not_found_rows = 0
        capped_rows = 0
        for index, (row, url) in enumerate(zip(rows, row_urls)):
            if index in preexisting_rows:
                existing = _existing_email(row)
                if existing:
                    row["email"] = existing
                    row["email_status"] = row.get("email_status") or "existing"
                elif url and url in completed_by_url:
                    email, status = completed_by_url[url]
                    row["email"] = email
                    row["email_status"] = status
            elif not url:
                row.setdefault("email", "")
                row["email_status"] = "no_linkedin_url"
            elif url in newly_matched:
                email, status = newly_matched[url]
                row["email"] = email
                row["email_status"] = status if email else "not_found"
                if email:
                    found_rows += 1
                else:
                    not_found_rows += 1
            else:
                row.setdefault("email", "")
                row["email_status"] = "skipped_cap"
                capped_rows += 1
        _write_csv_atomic(output_path, out_fields, rows)
        return found_rows, not_found_rows, capped_rows

    if client and capped_urls:
        for start in range(0, len(capped_urls), APOLLO_BATCH_SIZE):
            chunk = capped_urls[start : start + APOLLO_BATCH_SIZE]
            responses = client.bulk_match(chunk)
            batches_run += 1
            resp = responses[0] if responses else {}
            newly_matched.update(_extract_matches_in_order(resp, chunk))
            _apply_and_write()

    found_rows, not_found_rows, capped_rows = _apply_and_write()
    return 0, {
        "primitive": "enrich_csv",
        "command": "emails",
        "status": "completed",
        "total_rows": len(rows),
        "existing_emails": existing_count,
        "looked_up_urls": len(capped_urls),
        "batches": batches_run,
        "found": found_rows,
        "not_found": not_found_rows,
        "skipped_cap": capped_rows,
        "no_linkedin_url": no_url_count,
        "output": str(output_path),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Enrich a candidate CSV with Talent Index scores or Apollo emails.")
    sub = parser.add_subparsers(dest="command", required=True)

    ti = sub.add_parser("talent-index", help="Free read of saved Talent Index scores (GET /api/taste/scores)")
    ti.add_argument("--input", required=True, type=Path)
    ti.add_argument("--output", required=True, type=Path)
    ti.add_argument("--scoring-mode", choices=("employee", "founder"), default="employee")

    em = sub.add_parser("emails", help="Approval-gated Apollo work email lookup (POST /people/bulk_match)")
    em.add_argument("--input", required=True, type=Path)
    em.add_argument("--output", required=True, type=Path)
    em.add_argument("--max-credits", type=int, default=50)
    em.add_argument("--confirm-spend", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.command == "talent-index":
            payload = enrich_talent_index(
                args.input,
                args.output,
                api_key=(os.environ.get("POWERSET_API_KEY") or "").strip(),
                scoring_mode=args.scoring_mode,
            )
            _emit(payload)
            return 0
        code, payload = enrich_emails(
            args.input,
            args.output,
            api_key=(os.environ.get("APOLLO_API_KEY") or "").strip(),
            max_credits=args.max_credits,
            confirm_spend=args.confirm_spend,
        )
        _emit(payload)
        return code
    except Exception as exc:
        _emit({"primitive": "enrich_csv", "command": args.command, "status": "failed", "error": str(exc)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
