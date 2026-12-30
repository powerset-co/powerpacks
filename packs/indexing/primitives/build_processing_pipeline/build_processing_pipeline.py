#!/usr/bin/env python3
"""Resumable local Powerpacks search-index processing pipeline."""
from __future__ import annotations

import argparse
import array
import concurrent.futures
import hashlib
import json
import os
import shutil
import sys
import time
from argparse import Namespace
from pathlib import Path
from typing import Any, Callable, Iterable

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402
from packs.shared import models  # noqa: E402
from packs.indexing.lib.artifact_io import artifact_id_set, iter_artifact_rows, write_parquet_rows  # noqa: E402
from packs.indexing.lib.artifacts import (  # noqa: E402
    build_company_corpus,
    build_education_corpus,
    build_location_corpus,
    build_summary_records,
    stable_person_uuid,
)
from packs.indexing.lib.career_synthesis import CAREER_SYNTHESIS_VERSION, synthesize_career_summaries  # noqa: E402
from packs.indexing.lib.company_locations import backfill_company_locations_from_rapidapi  # noqa: E402
from packs.indexing.lib.contracts import (  # noqa: E402
    count_defaulted_numeric,
    dropped_fields_for_records,
    load_search_contract,
    normalize_record_for_contract,
    validate_record,
)
from packs.indexing.lib.io import atomic_write_text, emit_json, read_jsonl, write_json, write_jsonl  # noqa: E402
from packs.indexing.lib.ledger import load_ledger, mark_step, now_iso, save_ledger  # noqa: E402
from packs.indexing.lib.llm_config import openai_price_multiplier  # noqa: E402
from packs.indexing.lib.openai_usage_tiers import (  # noqa: E402
    env_or_profile_int,
    openai_usage_tier_profile,
    profile_paid_checkpoint_every,
)
from packs.indexing.lib.people import build_people_records, build_unified_profiles, flatten_people  # noqa: E402
from packs.indexing.primitives.enrich_roles_checkpointed import enrich_roles_checkpointed  # noqa: E402
from packs.indexing.primitives.enrich_companies_checkpointed import enrich_companies_checkpointed  # noqa: E402
from packs.indexing.primitives.embed_records_checkpointed import embed_records_checkpointed  # noqa: E402
from packs.indexing.primitives.detect_ceo_founders import detect_ceo_founders  # noqa: E402
from packs.indexing.primitives.infer_ages import infer_ages  # noqa: E402

STEPS = [
    "flatten_people",
    "build_roles",
    "embed_role_positions",
    "build_company_corpus",
    "embed_companies",
    "build_education_corpus",
    "build_location_corpus",
    "detect_ceo_founders",
    "infer_ages",
    "build_people_records",
    "build_unified_profiles",
    "build_summary_records",
    "embed_summaries",
    "build_vectors",
    "validate_contracts",
]

STEP_DEPENDENCIES: dict[str, tuple[str, ...]] = {
    "flatten_people": (),
    "build_roles": ("flatten_people",),
    "embed_role_positions": ("build_roles",),
    "build_company_corpus": ("flatten_people",),
    "embed_companies": ("build_company_corpus",),
    "build_education_corpus": ("flatten_people",),
    "build_location_corpus": ("build_company_corpus",),
    "detect_ceo_founders": ("flatten_people",),
    "infer_ages": ("flatten_people",),
    "build_people_records": (
        "embed_role_positions",
        "embed_companies",
        "detect_ceo_founders",
        "infer_ages",
    ),
    "build_unified_profiles": ("flatten_people",),
    "build_summary_records": ("build_unified_profiles", "build_company_corpus"),
    "embed_summaries": ("build_summary_records",),
    "build_vectors": ("build_people_records", "embed_companies", "embed_summaries"),
    "validate_contracts": ("build_vectors", "build_education_corpus", "build_location_corpus"),
}
DEFAULT_PIPELINE_WORKERS = 4

CHAT_MODEL_PRICES_PER_1K_USD = {
    "gpt-6-luna": {"input": 0.00010, "output": 0.00050},
    "gpt-5.2": {"input": 0.00175, "output": 0.01400},
    "gpt-5.2-chat-latest": {"input": 0.00175, "output": 0.01400},
    "gpt-5.1": {"input": 0.00125, "output": 0.01000},
    "gpt-5.1-chat-latest": {"input": 0.00125, "output": 0.01000},
    "gpt-5": {"input": 0.00125, "output": 0.01000},
    "gpt-5-chat-latest": {"input": 0.00125, "output": 0.01000},
    "gpt-5-mini": {"input": 0.00025, "output": 0.00200},
    "gpt-5-nano": {"input": 0.00005, "output": 0.00040},
    "gpt-4o-mini": {"input": 0.00015, "output": 0.00060},
    "gpt-4o-mini-2024-07-18": {"input": 0.00015, "output": 0.00060},
}
EMBEDDING_MODEL_PRICES_PER_1K_USD = {
    "text-embedding-3-small": 0.00002,
    "text-embedding-3-large": 0.00013,
}
DEFAULT_ROLE_OUTPUT_TOKENS = 250
DEFAULT_COMPANY_OUTPUT_TOKENS = 350
DEFAULT_EMBEDDING_API_BATCH_SIZE = 128


def run_dir(output_dir: Path) -> Path:
    return output_dir


def paths(rd: Path) -> dict[str, Path]:
    return {
        "ledger": rd / "ledger.json",
        "flattened": rd / "unified/flattened_people.jsonl",
        "profiles": rd / "profiles/hydrated_profiles.jsonl",
        "person_hashes": rd / "unified/person_hashes.json",
        "raw_titles": rd / "roles/raw_titles.jsonl",
        "role_mapping": rd / "roles/role_mapping.csv",
        "roles_dense": rd / "roles/roles_with_dense_text.jsonl",
        "roles_embeddings": rd / "roles/roles_with_embeddings.parquet",
        "companies_raw": rd / "company/companies.raw.jsonl",
        "companies_corpus": rd / "company/companies_corpus_v3.jsonl",
        "companies_corpus_v3": rd / "company/companies_corpus_v3.jsonl",
        "schools_corpus": rd / "education/schools_corpus.jsonl",
        "people_education": rd / "education/people_education.jsonl",
        "locations_corpus": rd / "location/locations_corpus.jsonl",
        "summary_internal": rd / "summaries/summary_records.jsonl",
        "career_syntheses": rd / "summaries/career_syntheses.jsonl",
        "people_records": rd / "records/people.records.parquet",
        "people_record_hashes": rd / "records/people.records.hashes.json",
        "companies_records": rd / "records/companies.records.parquet",
        "companies_record_hashes": rd / "records/companies.records.hashes.json",
        "company_embeddings": rd / "company/company_embeddings_v3.parquet",
        "schools_records": rd / "records/schools.records.parquet",
        "education_records": rd / "records/education.records.parquet",
        "summaries_records": rd / "records/summaries.records.parquet",
        "summaries_record_hashes": rd / "records/summaries.records.hashes.json",
        "vector_checkpoint": rd / "vectors/checkpoint.json",
        "summary_embeddings": rd / "unified/summary_embeddings.parquet",
        "person_tech_skills": rd / "unified/person_tech_skills.jsonl",
        "aleph_roles_dir": rd / "unified/roles",
        "aleph_roles_dense": rd / "unified/roles/roles_with_dense_text_remapped.jsonl",
        "founder_enrichment": rd / "unified/roles/founder_enrichment.jsonl",
        "inferred_ages": rd / "unified/inferred_ages.jsonl",
    }


def stats_path(ledger: dict[str, Any], name: str) -> Path:
    return Path(ledger["run_dir"]) / "stats" / f"{name}.json"


def write_stats(ledger: dict[str, Any], name: str, payload: dict[str, Any]) -> None:
    write_json(stats_path(ledger, name), payload)


def add_timing_stats(stats: dict[str, Any], *, started_at: str, started_perf: float) -> dict[str, Any]:
    completed_at = now_iso()
    elapsed = max(0.0, time.perf_counter() - started_perf)
    return {
        **stats,
        "timing": {
            "started_at": started_at,
            "completed_at": completed_at,
            "duration_seconds": round(elapsed, 3),
        },
    }


def ledger_timing_summary(ledger: dict[str, Any]) -> dict[str, Any]:
    stages: dict[str, Any] = {}
    total = 0.0
    for step in ledger.get("steps", []) or []:
        if not isinstance(step, dict):
            continue
        timing = step.get("stats", {}).get("timing") if isinstance(step.get("stats"), dict) else None
        if not isinstance(timing, dict):
            continue
        duration = float(timing.get("duration_seconds") or 0.0)
        stages[str(step.get("id") or "")] = timing
        total += duration
    return {"total_duration_seconds": round(total, 3), "stages": stages}


def write_json_if_changed(path: str | Path, payload: Any) -> bool:
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    out = Path(path)
    if out.exists() and out.read_text(encoding="utf-8") == text:
        return False
    atomic_write_text(out, text)
    return True


def collect_artifact_paths(value: Any) -> list[str]:
    paths_out: list[str] = []
    if isinstance(value, dict):
        for item in value.values():
            paths_out.extend(collect_artifact_paths(item))
    elif isinstance(value, list):
        for item in value:
            paths_out.extend(collect_artifact_paths(item))
    elif isinstance(value, str):
        text = value.strip()
        if text.startswith(".powerpacks/") or text.startswith("/"):
            paths_out.append(text)
    return paths_out


def check_artifact_paths(ledger: dict[str, Any]) -> dict[str, Any]:
    seen: set[str] = set()
    existing = 0
    missing: list[str] = []
    for path_text in collect_artifact_paths({"artifacts": ledger.get("artifacts", {}), "steps": ledger.get("steps", {})}):
        if path_text in seen:
            continue
        seen.add(path_text)
        path = Path(path_text)
        if path.exists():
            existing += 1
        else:
            missing.append(path_text)
    return {"checked": len(seen), "existing": existing, "missing": missing[:50], "missing_count": len(missing)}


def sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def completed_no_work_payload(ledger_path: Path, ledger: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "completed",
        "cached": True,
        "ledger": str(ledger_path),
        "run_dir": ledger.get("run_dir"),
        "message": "Existing completed search index found; no work was run.",
        "estimated_paid_calls": {
            "role_enrichment": 0,
            "role_embeddings": 0,
            "company_enrichment": 0,
            "company_embeddings": 0,
            "summary_embeddings": 0,
        },
        "estimated_cost_usd": 0.0,
        "estimated_costs": {
            "currency": "USD",
            "total_estimated_usd": 0.0,
            "known_pricing": True,
            "stages": {},
        },
        "artifact_check": check_artifact_paths(ledger),
        "artifacts": ledger.get("artifacts", {}),
    }


def _estimated_tokens(value: Any) -> int:
    return max(1, (len(str(value)) + 3) // 4)


def _round_usd(value: float) -> float:
    return round(float(value), 6)


def _chat_cost_stage(
    *,
    provider: str,
    model: str,
    calls: int,
    input_tokens: int,
    output_tokens: int,
    precomputed: bool,
) -> dict[str, Any]:
    if precomputed or calls == 0:
        return {
            "provider": "precomputed_artifact" if precomputed else provider,
            "model": model,
            "calls": 0,
            "estimated_input_tokens": 0,
            "estimated_output_tokens": 0,
            "estimated_usd": 0.0,
            "known_pricing": True,
        }
    prices = CHAT_MODEL_PRICES_PER_1K_USD.get(model) if provider == "openai" else None
    estimated = None
    if prices:
        estimated = _round_usd(((input_tokens / 1000.0) * prices["input"] + (output_tokens / 1000.0) * prices["output"]) * openai_price_multiplier())
    return {
        "provider": provider,
        "model": model,
        "calls": calls,
        "estimated_input_tokens": input_tokens,
        "estimated_output_tokens": output_tokens,
        "estimated_usd": estimated,
        "known_pricing": estimated is not None,
    }


def _row_id_set(rows: list[dict[str, Any]], key: str) -> set[str]:
    return {str(row.get(key) or "").strip() for row in rows if str(row.get(key) or "").strip()}


def _artifact_id_set(path_text: str | Path | None, key: str, *, require_vector: bool = False) -> set[str]:
    if not path_text:
        return set()
    path = Path(path_text)
    if not path.exists():
        return set()
    return artifact_id_set(path, key, require_vector=require_vector)


def _artifact_id_set_any(paths: list[str | Path | None], key: str, *, require_vector: bool = False) -> set[str]:
    out: set[str] = set()
    for path in paths:
        out.update(_artifact_id_set(path, key, require_vector=require_vector))
    return out


def _person_id(row: dict[str, Any]) -> str:
    return str(row.get("id") or row.get("person_id") or row.get("base_id") or "").strip()


def compute_record_hash(record: dict[str, Any]) -> str:
    """Compute deterministic SHA-256 hash of an indexing record.

    Mirrors Network Search API's incremental upload hash: vectors are hashed as
    deterministic float-array bytes and all other fields are sorted JSON. This
    lets indexing compare current records to the last successful run and skip
    unchanged inserts/updates.
    """

    vector = record.get("vector")
    if vector is not None:
        try:
            vector_bytes = array.array("d", vector).tobytes()
        except (TypeError, ValueError):
            vector_bytes = json.dumps(vector, sort_keys=True, default=str).encode("utf-8")
    else:
        vector_bytes = b""
    other_fields = {key: value for key, value in record.items() if key not in {"vector", "_powerpacks_content_hash"}}
    json_bytes = json.dumps(other_fields, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(vector_bytes + json_bytes).hexdigest()


def load_hashes(hash_file: Path) -> dict[str, str]:
    if not hash_file.exists():
        return {}
    try:
        payload = json.loads(hash_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    if not isinstance(payload, dict):
        return {}
    return {str(key): str(value) for key, value in payload.items() if isinstance(value, str)}


def save_hashes(hashes: dict[str, str], hash_file: Path) -> bool:
    return write_json_if_changed(hash_file, hashes)


def record_id(record: dict[str, Any], id_fields: tuple[str, ...] = ("id",)) -> str:
    for field in id_fields:
        value = str(record.get(field) or "").strip()
        if value:
            return value
    return ""


def compute_record_diff(
    records: list[dict[str, Any]],
    hash_file: Path,
    old_hashes: dict[str, str] | None = None,
    *,
    id_fn: Callable[[dict[str, Any]], str] | None = None,
    id_fields: tuple[str, ...] = ("id",),
) -> dict[str, Any]:
    """Compare current records against a saved per-record hash sidecar.

    Shape intentionally follows Network Search API incremental_upload:
    ``new``, ``changed``, ``unchanged_count``, ``deleted_ids``, and
    ``new_hashes``.
    """

    old_hashes = dict(old_hashes) if old_hashes is not None else load_hashes(hash_file)
    new_hashes: dict[str, str] = {}
    records_by_id: dict[str, dict[str, Any]] = {}
    skipped_unkeyed_rows = 0
    for record in records:
        rid = str(id_fn(record) if id_fn else record_id(record, id_fields)).strip()
        if not rid:
            skipped_unkeyed_rows += 1
            continue
        new_hashes[rid] = compute_record_hash(record)
        records_by_id[rid] = record
    if not old_hashes:
        return {
            "new": [records_by_id[key] for key in new_hashes],
            "changed": [],
            "unchanged_count": 0,
            "deleted_ids": [],
            "new_hashes": new_hashes,
            "old_hashes_present": False,
            "skipped_unkeyed_rows": skipped_unkeyed_rows,
        }
    new_records = []
    changed_records = []
    unchanged_count = 0
    for rid, new_hash in new_hashes.items():
        old_hash = old_hashes.get(rid)
        if old_hash is None:
            new_records.append(records_by_id[rid])
        elif old_hash != new_hash:
            changed_records.append(records_by_id[rid])
        else:
            unchanged_count += 1
    return {
        "new": new_records,
        "changed": changed_records,
        "unchanged_count": unchanged_count,
        "deleted_ids": sorted(set(old_hashes) - set(new_hashes)),
        "new_hashes": new_hashes,
        "old_hashes_present": True,
        "skipped_unkeyed_rows": skipped_unkeyed_rows,
    }


def diff_summary(diff: dict[str, Any]) -> dict[str, Any]:
    return {
        "new_rows": len(diff.get("new") or []),
        "changed_rows": len(diff.get("changed") or []),
        "unchanged_rows": int(diff.get("unchanged_count") or 0),
        "deleted_rows": len(diff.get("deleted_ids") or []),
        "hashes": len(diff.get("new_hashes") or {}),
        "old_hashes_present": bool(diff.get("old_hashes_present")),
        "skipped_unkeyed_rows": int(diff.get("skipped_unkeyed_rows") or 0),
    }


def existing_hashes_by_primary(rows: list[dict[str, Any]]) -> dict[str, str]:
    return {primary_person_key(row): compute_record_hash(row) for row in rows if primary_person_key(row)}


def write_jsonl_if_changed(path: Path, rows: list[dict[str, Any]]) -> bool:
    text = "".join(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n" for record in rows)
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return True


def _record_json_default(value: Any) -> Any:
    if isinstance(value, array.array):
        return list(value)
    return str(value)


def _artifact_content_hash(path: Path) -> str:
    digest = hashlib.sha256()
    for row in iter_artifact_rows(path):
        digest.update(json.dumps(
            row,
            ensure_ascii=False,
            sort_keys=True,
            default=_record_json_default,
        ).encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def write_record_parquet_with_hashes(
    path: Path,
    rows: Iterable[dict[str, Any]],
    hash_file: Path,
    *,
    id_fn: Callable[[dict[str, Any]], str] | None = None,
    id_fields: tuple[str, ...] = ("id",),
) -> dict[str, Any]:
    """Write final records as Parquet while computing hash diffs in one pass."""
    old_hashes = load_hashes(hash_file)
    new_hashes: dict[str, str] = {}
    skipped_unkeyed_rows = 0
    new_rows = 0
    changed_rows = 0
    unchanged_rows = 0
    tmp = path.parent / f".{path.name}.staging.parquet"
    tmp.parent.mkdir(parents=True, exist_ok=True)

    def hashed_rows() -> Iterable[dict[str, Any]]:
        nonlocal skipped_unkeyed_rows, new_rows, changed_rows, unchanged_rows
        for record in rows:
            rid = str(id_fn(record) if id_fn else record_id(record, id_fields)).strip()
            if rid:
                record_hash = compute_record_hash(record)
                new_hashes[rid] = record_hash
                old = old_hashes.get(rid)
                if old is None:
                    new_rows += 1
                elif old != record_hash:
                    changed_rows += 1
                else:
                    unchanged_rows += 1
            else:
                skipped_unkeyed_rows += 1
            yield record

    write_parquet_rows(tmp, hashed_rows(), float_array_fields=("vector",), schema={"id": "VARCHAR"})
    deleted_rows = sum(1 for rid in old_hashes if rid not in new_hashes)
    changed = bool(new_rows or changed_rows or deleted_rows or skipped_unkeyed_rows)
    file_written = False
    should_write = changed or not path.exists()
    content_changed = should_write and (
        not path.exists() or _artifact_content_hash(tmp) != _artifact_content_hash(path)
    )
    if content_changed:
        tmp.replace(path)
        file_written = True
    else:
        tmp.unlink()
    hashes_written = save_hashes(new_hashes, hash_file)
    return {
        "new_rows": new_rows,
        "changed_rows": changed_rows,
        "unchanged_rows": unchanged_rows,
        "deleted_rows": deleted_rows,
        "hashes": len(new_hashes),
        "old_hashes_present": bool(old_hashes),
        "skipped_unkeyed_rows": skipped_unkeyed_rows,
        "file_written": file_written,
        "hashes_written": hashes_written,
    }


def _processed_person_ids(output_dir: Path) -> set[str]:
    return _artifact_id_set_any(
        [
            output_dir / "unified/summary_embeddings.parquet",
            output_dir / "records/summaries.records.parquet",
        ],
        "person_id",
        require_vector=True,
    ) | _artifact_id_set(output_dir / "records/summaries.records.parquet", "id", require_vector=True)


def _processed_person_ids_with_current_hashes(output_dir: Path, people: list[dict[str, Any]]) -> set[str]:
    processed_ids = _processed_person_ids(output_dir)
    hash_file = paths(output_dir)["person_hashes"]
    old_hashes = load_hashes(hash_file)
    ledger_status: str | None = None
    ledger_path = paths(output_dir)["ledger"]
    try:
        ledger = load_ledger(ledger_path)
        ledger_status = str(ledger.get("status") or "")
    except FileNotFoundError:
        ledger_status = None
    except (json.JSONDecodeError, OSError):
        return set()
    if not old_hashes:
        if ledger_status and ledger_status != "completed":
            return set()
        return processed_ids
    if ledger_status != "completed":
        return set()
    current_hashes = {primary_person_key(person): compute_record_hash(person) for person in people if primary_person_key(person)}
    return {
        _person_id(person)
        for person in people
        if _person_id(person) in processed_ids
        and primary_person_key(person)
        and old_hashes.get(primary_person_key(person)) == current_hashes.get(primary_person_key(person))
    }


def _records_role_ids(output_dir: Path, *, require_vector: bool = False) -> set[str]:
    return _artifact_id_set(output_dir / "records/people.records.parquet", "title_hash", require_vector=require_vector)


def _records_company_names(output_dir: Path) -> set[str]:
    path = output_dir / "records/companies.records.parquet"
    if not path.exists():
        return set()
    return {_company_name_key(row.get("company_name")) for row in _iter_rows(path) if _company_name_key(row.get("company_name"))}


def _records_company_index(output_dir: Path, *, needed_keys: set[str]) -> dict[str, dict[str, Any]]:
    """Artifact-compatible index over already-built company records so dry-run
    reuse enforces the exact same domain-conflict and key rules as runtime."""
    path = output_dir / "records/companies.records.parquet"
    if not path.exists() or not needed_keys:
        return {}
    index: dict[str, dict[str, Any]] = {}
    for row in _iter_rows(path):
        for key in enrich_companies_checkpointed.artifact_index_keys(row):
            if key not in needed_keys:
                continue
            existing = index.get(key)
            if existing is None or enrich_companies_checkpointed._artifact_richness(row) > enrich_companies_checkpointed._artifact_richness(existing):
                index[key] = row
    return index


def _records_company_ids(output_dir: Path, *, require_vector: bool = False) -> set[str]:
    return _artifact_id_set(output_dir / "records/companies.records.parquet", "company_urn", require_vector=require_vector) | _artifact_id_set(
        output_dir / "records/companies.records.parquet",
        "id",
        require_vector=require_vector,
    )


def _artifact_has_rows(path: Path) -> bool:
    if not path.exists():
        return False
    if path.suffix.lower() == ".parquet":
        return next(iter_artifact_rows(path), None) is not None
    with path.open(encoding="utf-8", errors="replace") as handle:
        return any(line.strip() for line in handle)


def _vector_value(row: dict[str, Any]) -> list[Any]:
    value = row.get("vector") or row.get("embedding") or row.get("dense_embedding")
    return value if isinstance(value, list) and value else []


def _record_company_to_aleph_corpus(row: dict[str, Any]) -> dict[str, Any]:
    name = str(row.get("company_name") or "")
    return {
        "company_urn": str(row.get("company_urn") or row.get("id") or ""),
        "company_name": name,
        "original_name": name,
        "name_aliases": row.get("aliases") or row.get("name_aliases") or ([name] if name else []),
        "description": str(row.get("description") or ""),
        "city": str(row.get("city") or ""),
        "state": str(row.get("state") or ""),
        "country": str(row.get("country") or ""),
        "metro_area": str(row.get("metro_area") or ""),
        "macro_region": str(row.get("macro_region") or ""),
        "headcount": row.get("headcount") or row.get("company_headcount"),
        "founded_year": row.get("founded_year"),
        "linkedin_url": str(row.get("linkedin_url") or row.get("company_linkedin_url") or ""),
        "logo_url": str(row.get("logo_url") or ""),
        "website_domain": str(row.get("website_domain") or row.get("company_domain") or ""),
        "funding_total": row.get("funding_total") or row.get("company_funding_total"),
        "funding_stage": row.get("funding_stage") or "VENTURE_UNKNOWN",
        "last_funding_at": row.get("last_funding_at"),
        "valuation": row.get("valuation"),
        "investor_urns": row.get("investor_urns") or [],
        "stage": row.get("stage") or row.get("company_stage") or "",
        "accelerators": row.get("accelerators") or [],
        "yc_batches": row.get("yc_batches") or [],
        "customer_type": row.get("customer_type") or "",
        "ownership_status": row.get("ownership_status") or "",
        "company_type": row.get("company_type") or "",
        "entity_types": row.get("entity_types") or row.get("company_entity_types") or [],
        "sector_types": row.get("sector_types") or row.get("company_sector_types") or [],
        "technology_types": row.get("technology_types") or [],
        "word_text": str(row.get("word_text") or row.get("entity_sector_text") or ""),
        "char_text": str(row.get("char_text") or ""),
        "d2q_text": str(row.get("d2q_text") or row.get("doc2query_text") or ""),
        "doc2query": row.get("doc2query") or [],
        "semantic_text": str(row.get("semantic_text") or row.get("description") or name),
        "confidence_score": row.get("confidence_score") or 0.0,
    }


def restore_stage_artifacts_from_records(rd: Path) -> dict[str, Any]:
    """Rehydrate fixed stage cache files from final record artifacts.

    Bootstrap bundles intentionally favor final local-search records. Normal
    processing still expects fixed stage artifacts, so recreate those files when
    records are present and the stage files are missing/empty.
    """

    ps = paths(rd)
    restored: dict[str, Any] = {}
    people_records = list(_iter_rows(ps["people_records"])) if ps["people_records"].exists() else []
    summary_records = list(_iter_rows(ps["summaries_records"])) if ps["summaries_records"].exists() else []
    company_records = list(_iter_rows(ps["companies_records"])) if ps["companies_records"].exists() else []

    role_rows: dict[str, dict[str, Any]] = {}
    role_embedding_rows: dict[str, dict[str, Any]] = {}
    for row in people_records:
        title_hash = str(row.get("title_hash") or "").strip()
        if not title_hash:
            continue
        role = {
            "title_hash": title_hash,
            "raw_title": row.get("raw_title") or row.get("position_title") or "",
            "description": row.get("description") or "",
            "dense_text": row.get("dense_text") or row.get("description") or row.get("position_title") or title_hash,
            "doc2query": row.get("doc2query") or [],
            "inferred_skills": row.get("inferred_skills") or [],
            "role_ids": row.get("role_ids") or [],
            "role_track": row.get("role_track") or "",
            "seniority_band": row.get("seniority_band") or "",
            "cluster": row.get("cluster") or "",
            "role_type": row.get("role_type") or row.get("role_type_category") or "",
            "specialization": row.get("specialization") or "",
        }
        role_rows.setdefault(title_hash, role)
        vector = _vector_value(row)
        if vector:
            role_embedding_rows.setdefault(title_hash, role | {"dense_embedding": vector})

    if role_rows and not _artifact_has_rows(ps["roles_dense"]):
        write_jsonl(ps["roles_dense"], role_rows.values())
        ps["aleph_roles_dir"].mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ps["roles_dense"], ps["aleph_roles_dense"])
        restored["roles_with_dense_text"] = {"path": str(ps["roles_dense"]), "rows": len(role_rows)}
    if role_embedding_rows and not _artifact_has_rows(ps["roles_embeddings"]):
        _write_embedding_parquet(ps["roles_embeddings"], role_embedding_rows.values(), vector_field="dense_embedding")
        restored["roles_with_embeddings"] = {"path": str(ps["roles_embeddings"]), "rows": len(role_embedding_rows)}

    age_rows = []
    for row in people_records:
        person_id = str(row.get("base_id") or row.get("person_id") or "").strip()
        birth_year = row.get("inferred_birth_year")
        if person_id and isinstance(birth_year, (int, float)) and int(birth_year) > 0:
            age_rows.append({"person_id": person_id, "birth_year": int(birth_year)})
    if age_rows and not _artifact_has_rows(ps["inferred_ages"]):
        write_jsonl(ps["inferred_ages"], age_rows)
        restored["inferred_ages"] = {"path": str(ps["inferred_ages"]), "rows": len(age_rows)}

    summary_internal_rows = []
    summary_embedding_rows = []
    tech_skill_rows = []
    for row in summary_records:
        person_id = str(row.get("person_id") or row.get("id") or row.get("base_id") or "").strip()
        if not person_id:
            continue
        text = str(row.get("summary") or row.get("text") or "")
        summary_internal_rows.append({"person_id": person_id, "base_id": row.get("base_id") or person_id, "text": text})
        tech_skill_rows.append({"person_id": person_id, "tech_skills": row.get("tech_skills") or []})
        vector = _vector_value(row)
        if vector:
            summary_embedding_rows.append({"person_id": person_id, "text": text, "embedding": vector})
    if summary_internal_rows and not _artifact_has_rows(ps["summary_internal"]):
        write_jsonl(ps["summary_internal"], summary_internal_rows)
        restored["summary_internal"] = {"path": str(ps["summary_internal"]), "rows": len(summary_internal_rows)}
    if tech_skill_rows and not _artifact_has_rows(ps["person_tech_skills"]):
        write_jsonl(ps["person_tech_skills"], tech_skill_rows)
        restored["person_tech_skills"] = {"path": str(ps["person_tech_skills"]), "rows": len(tech_skill_rows)}
    if summary_embedding_rows and not _artifact_has_rows(ps["summary_embeddings"]):
        _write_embedding_parquet(ps["summary_embeddings"], summary_embedding_rows, vector_field="embedding")
        restored["summary_embeddings"] = {"path": str(ps["summary_embeddings"]), "rows": len(summary_embedding_rows)}

    company_corpus_rows = [_record_company_to_aleph_corpus(row) for row in company_records if str(row.get("company_urn") or row.get("id") or "").strip()]
    if company_corpus_rows and not _artifact_has_rows(ps["companies_corpus_v3"]):
        write_jsonl(ps["companies_corpus_v3"], company_corpus_rows)
        restored["companies_corpus_v3"] = {"path": str(ps["companies_corpus_v3"]), "rows": len(company_corpus_rows)}
    company_embedding_rows = []
    for row in company_records:
        company_urn = str(row.get("company_urn") or row.get("id") or "").strip()
        vector = _vector_value(row)
        if company_urn and vector:
            company_embedding_rows.append({
                "company_urn": company_urn,
                "company_name": row.get("company_name") or "",
                "semantic_text": row.get("semantic_text") or row.get("description") or "",
                "embedding": vector,
            })
    if company_embedding_rows and not _artifact_has_rows(ps["company_embeddings"]):
        _write_embedding_parquet(ps["company_embeddings"], company_embedding_rows, vector_field="embedding")
        restored["company_embeddings"] = {"path": str(ps["company_embeddings"]), "rows": len(company_embedding_rows)}

    return restored


def _company_name_key(value: Any) -> str:
    return enrich_companies_checkpointed.norm_name(value)


def _coverage(required: set[str], available: set[str], artifact: str | None) -> dict[str, Any]:
    missing = sorted(required - available)
    reused = len(required) - len(missing)
    return {
        "artifact": artifact or "",
        "required": len(required),
        "reused": reused,
        "missing": len(missing),
        "complete": bool(artifact) and not missing,
        "missing_sample": missing[:20],
    }


def _embedding_cache_text_by_id(
    path: str | None,
    id_field: str,
    text_field: str,
    needed_keys: set[str],
) -> dict[str, str] | None:
    """Return {id: text} from a Parquet embedding cache when ``text_field`` exists;
    returns None when the parquet lacks ``text_field`` (fallback to ID-only coverage)."""
    if not path or not needed_keys:
        return None
    cache_path = Path(path)
    if not cache_path.exists() or cache_path.suffix.lower() != ".parquet":
        return None
    import duckdb  # type: ignore

    con = duckdb.connect(":memory:")
    try:
        cols = {str(r[0]) for r in con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [str(cache_path)]).fetchall()}
    finally:
        con.close()
    if text_field not in cols or id_field not in cols:
        return None
    out: dict[str, str] = {}
    for row in iter_artifact_rows(cache_path, [id_field, text_field], key_field=id_field, needed_keys=needed_keys):
        rid = str(row.get(id_field) or "").strip()
        if rid:
            out[rid] = str(row.get(text_field) or "").strip()
    return out


def _records_company_embedding_texts(output_dir: Path, needed_keys: set[str]) -> dict[str, str]:
    """Return {company_urn: semantic_text} for already-built company records that have a vector."""
    path = output_dir / "records/companies.records.parquet"
    if not path.exists() or not needed_keys:
        return {}
    out: dict[str, str] = {}
    for row in _iter_rows(path):
        vec = _vector_value(row)
        if not vec:
            continue
        sem = str(row.get("semantic_text") or "").strip()
        for field in ("company_urn", "id"):
            rid = str(row.get(field) or "").strip()
            if rid and rid in needed_keys:
                out[rid] = sem
    return out


def _embedding_cost_stage(
    *,
    provider: str,
    model: str,
    rows: list[dict[str, Any]],
    id_field: str,
    text_fields: str,
    input_embeddings: str | None,
    artifact_id_field: str | None = None,
    available_ids: set[str] | None = None,
    available_texts: dict[str, str] | None = None,
    input_text_field: str | None = None,
    uncached_ids: set[str] | None = None,
) -> dict[str, Any]:
    required = _row_id_set(rows, id_field)
    available: set[str] = set()
    if available_texts is not None and input_text_field:
        for record in rows:
            rid = str(record.get(id_field) or "").strip()
            if not rid or rid not in available_texts:
                continue
            if uncached_ids and rid in uncached_ids:
                continue
            expected = str(record.get(input_text_field) or "").strip()
            if expected and available_texts[rid] != expected:
                continue
            available.add(rid)
    elif available_ids:
        available.update(available_ids - (uncached_ids or set()))
    if input_embeddings:
        cache_id_field = artifact_id_field or id_field
        cached_texts = (
            _embedding_cache_text_by_id(input_embeddings, cache_id_field, input_text_field, required)
            if input_text_field else None
        )
        if cached_texts is not None:
            for record in rows:
                rid = str(record.get(id_field) or "").strip()
                if not rid or rid not in cached_texts:
                    continue
                if uncached_ids and rid in uncached_ids:
                    continue
                expected = str(record.get(input_text_field) or "").strip() if input_text_field else ""
                if expected and cached_texts[rid] != expected:
                    continue
                available.add(rid)
        else:
            cache_ids = _artifact_id_set(input_embeddings, cache_id_field)
            if uncached_ids:
                cache_ids -= uncached_ids
            available.update(cache_ids)
    coverage = _coverage(required, available, input_embeddings)
    if coverage["complete"]:
        return {
            "provider": "precomputed_artifact" if input_embeddings else "existing_output",
            "model": model,
            "calls": 0,
            "rows": 0,
            "estimated_tokens": 0,
            "estimated_api_batches": 0,
            "estimated_usd": 0.0,
            "known_pricing": True,
            "artifact_coverage": coverage,
        }
    fields = [field for field in str(text_fields).split(",") if field]
    tokens = 0
    embeddable_rows = 0
    for record in rows:
        rid = str(record.get(id_field) or "").strip()
        if not rid or rid in available:
            continue
        embeddable_rows += 1
        text = embed_records_checkpointed.text_for_record(record, fields) or rid
        tokens += embed_records_checkpointed.estimate_tokens(text)
    price = EMBEDDING_MODEL_PRICES_PER_1K_USD.get(model) if provider == "openai" else None
    estimated = _round_usd((tokens / 1000.0) * price) if price is not None else None
    return {
        "provider": provider,
        "model": model,
        "calls": embeddable_rows,
        "rows": embeddable_rows,
        "estimated_tokens": tokens,
        "estimated_api_batches": (embeddable_rows + DEFAULT_EMBEDDING_API_BATCH_SIZE - 1) // DEFAULT_EMBEDDING_API_BATCH_SIZE,
        "estimated_usd": estimated,
        "known_pricing": estimated is not None,
        "artifact_coverage": coverage,
    }


def _role_inputs_for_estimate(people: list[dict[str, Any]]) -> list[dict[str, Any]]:
    roles: dict[str, dict[str, Any]] = {}
    for person in people:
        for position in enrich_roles_checkpointed.get_positions(person):
            title_hash = str(position.get("title_hash") or person.get("title_hash") or "").strip()
            if not title_hash:
                continue
            role = enrich_roles_checkpointed.role_input(person, position)
            if role:
                roles.setdefault(str(role["title_hash"]), role)
    return [roles[key] for key in sorted(roles)]


def estimate_costs(args: argparse.Namespace, people: list[dict[str, Any]], companies: list[dict[str, Any]]) -> dict[str, Any]:
    output_dir = Path(args.output_dir)
    role_input = _arg_artifact(args, "role_input_classifications", "unified/roles/roles_with_dense_text_remapped.jsonl")
    role_emb = _arg_artifact(args, "role_input_embeddings", "roles/roles_with_embeddings.parquet")
    company_input = _arg_artifact(args, "company_input_classifications", "company/companies_corpus_v3.jsonl")
    company_emb = _arg_artifact(args, "company_input_embeddings", "company/company_embeddings_v3.parquet")
    career_syn_input = _arg_artifact(args, "career_syntheses_input", "summaries/career_syntheses.jsonl")
    summary_emb = _arg_artifact(args, "summary_input_embeddings", "unified/summary_embeddings.parquet")
    role_provider = str(getattr(args, "role_provider", "openai") or "openai")
    company_provider = "openai" if str(getattr(args, "company_provider", "openai") or "openai") == "llm" else str(getattr(args, "company_provider", "openai") or "openai")
    embedding_provider = str(getattr(args, "embedding_provider", "openai") or "openai")
    role_model = str(getattr(args, "role_openai_model", None) or os.getenv("POWERPACKS_ROLE_OPENAI_MODEL", models.INDEX_ROLE))
    company_model = str(getattr(args, "company_openai_model", None) or os.getenv("POWERPACKS_COMPANY_OPENAI_MODEL", models.INDEX_COMPANY))
    embedding_model = str(getattr(args, "embedding_openai_model", None) or os.getenv("POWERPACKS_OPENAI_EMBEDDING_MODEL", models.EMBEDDING))

    role_inputs = _role_inputs_for_estimate(people)
    role_required = _row_id_set(role_inputs, "title_hash")
    role_available = _artifact_id_set(role_input, "title_hash") | _records_role_ids(output_dir)
    role_coverage = _coverage(role_required, role_available, role_input)
    role_missing = [role for role in role_inputs if str(role.get("title_hash") or "").strip() not in role_available]
    role_calls, role_input_tokens = enrich_roles_checkpointed.estimate_role_call_shape(role_missing, role_model)
    role_stage = _chat_cost_stage(
        provider=role_provider,
        model=role_model,
        calls=role_calls,
        input_tokens=role_input_tokens,
        output_tokens=len(role_missing) * DEFAULT_ROLE_OUTPUT_TOKENS,
        precomputed=not role_missing,
    )
    role_stage["artifact_coverage"] = role_coverage

    # Share the exact runtime matching logic (cached RapidAPI context + domain conflict guard)
    # so dry-run estimates match real enrichment 1:1.
    company_generic_rows = [
        enrich_companies_checkpointed.neutral_generic_company(enrich_companies_checkpointed.shape_company(row))
        for row in companies
        if enrich_companies_checkpointed.is_generic_company_name(row.get("company_name"))
    ]
    company_required_rows = [
        row for row in companies
        if not enrich_companies_checkpointed.is_generic_company_name(row.get("company_name"))
        and (enrich_companies_checkpointed.company_slug(row) or enrich_companies_checkpointed.norm_name(row.get("company_name")))
    ]
    rapidapi_lookup: dict[str, dict[str, Any]] = {}
    if enrich_companies_checkpointed.LinkedInApiConfig.resolve().api_key and company_required_rows:
        rkeys = [k for k in (enrich_companies_checkpointed.rapidapi_key(row) for row in company_required_rows) if k]
        r_ids = [k for k in rkeys if not k.startswith("slug:")]
        r_slugs = [k[len("slug:"):] for k in rkeys if k.startswith("slug:")]
        rapidapi_lookup.update(enrich_companies_checkpointed.rapidapi_company.load_cached_company_details(r_ids))
        rapidapi_lookup.update({
            f"slug:{s}": resp
            for s, resp in enrich_companies_checkpointed.rapidapi_company.load_cached_company_details_by_slug(r_slugs).items()
        })
    company_needed_keys = {
        key
        for row in company_required_rows
        for key in enrich_companies_checkpointed.company_lookup_keys(
            row, enrich_companies_checkpointed.resolve_rapidapi_context(row, rapidapi_lookup)
        )
    }
    company_artifact_index = (
        enrich_companies_checkpointed.load_company_artifact(company_input, needed_keys=company_needed_keys)
        if company_input else {}
    )
    company_record_index = _records_company_index(output_dir, needed_keys=company_needed_keys)
    company_missing_rows = []
    company_matched_semantic_text: dict[str, str] = {}
    for row in company_required_rows:
        rc = enrich_companies_checkpointed.resolve_rapidapi_context(row, rapidapi_lookup)
        hit = enrich_companies_checkpointed.lookup_artifact_row(company_artifact_index, row, rc)
        if not hit:
            hit = enrich_companies_checkpointed.lookup_artifact_row(company_record_index, row, rc)
        if hit:
            urn = str(row.get("company_urn") or "").strip()
            if urn:
                company_matched_semantic_text[urn] = str(hit.get("semantic_text") or "").strip()
            continue
        company_missing_rows.append(row)
    # Optionally skip unresolved (no LinkedIn slug) misses — freetext employer
    # strings with no handle to enrich. Slug-less but real entities still match
    # the corpus by name above, so they never reach this filter.
    company_skipped_rows = []
    if getattr(args, "skip_unresolved_companies", False):
        company_skipped_rows = [
            row for row in company_missing_rows
            if not enrich_companies_checkpointed.company_slug(
                row, enrich_companies_checkpointed.resolve_rapidapi_context(row, rapidapi_lookup)
            )
        ]
        company_missing_rows = [
            row for row in company_missing_rows
            if enrich_companies_checkpointed.company_slug(
                row, enrich_companies_checkpointed.resolve_rapidapi_context(row, rapidapi_lookup)
            )
        ]
    company_coverage = {
        "artifact": company_input or "",
        "required": len(company_required_rows),
        "reused": len(company_required_rows) - len(company_missing_rows) - len(company_skipped_rows),
        "missing": len(company_missing_rows),
        "skipped_unresolved": len(company_skipped_rows),
        "complete": bool(company_input) and not company_missing_rows,
        "missing_sample": [row.get("company_name") for row in company_missing_rows[:20]],
    }
    company_payload_rows = [enrich_companies_checkpointed.shape_company(row) for row in company_missing_rows]
    company_input_tokens = 0
    for row in company_payload_rows:
        payload = enrich_companies_checkpointed.openai_classification_payload(row)
        payload["model"] = company_model
        company_input_tokens += _estimated_tokens(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    company_stage = _chat_cost_stage(
        provider=company_provider,
        model=company_model,
        calls=len(company_payload_rows),
        input_tokens=company_input_tokens,
        output_tokens=len(company_payload_rows) * DEFAULT_COMPANY_OUTPUT_TOKENS,
        precomputed=not company_payload_rows,
    )
    company_stage["artifact_coverage"] = company_coverage

    skipped_company_urns = _row_id_set(company_skipped_rows, "company_urn")
    missing_company_urns = _row_id_set(company_missing_rows, "company_urn")
    company_embedding_rows: list[dict[str, Any]] = list(company_generic_rows)
    for row in company_required_rows:
        urn = str(row.get("company_urn") or "").strip()
        if urn in skipped_company_urns:
            continue
        if urn in company_matched_semantic_text and company_matched_semantic_text[urn]:
            company_embedding_rows.append({**row, "semantic_text": company_matched_semantic_text[urn]})
        else:
            company_embedding_rows.append(row)
    company_embedding_required_ids = _row_id_set(company_embedding_rows, "company_urn")
    company_embedding_stage = _embedding_cost_stage(
        provider=embedding_provider,
        model=embedding_model,
        rows=company_embedding_rows,
        id_field="company_urn",
        text_fields="semantic_text,word_text,d2q_text,company_name,description",
        input_embeddings=company_emb,
        artifact_id_field="company_urn",
        available_texts=_records_company_embedding_texts(output_dir, company_embedding_required_ids),
        input_text_field="semantic_text",
        uncached_ids=missing_company_urns,
    )
    company_embedding_stage["artifact_coverage"]["skipped_unresolved"] = len(company_skipped_rows)

    profile_rows = build_unified_profiles(people)
    cached_synths, _synth_est = synthesize_career_summaries(
        profile_rows,
        person_id_fn=lambda row: str(row.get("base_id") or row.get("person_id") or row.get("id") or "").strip() or stable_person_uuid(row),
        seed_cache_paths=[Path(career_syn_input)] if career_syn_input else (),
        allow_llm=False,
    )
    synth_required_ids = {
        str(row.get("base_id") or row.get("person_id") or row.get("id") or "").strip() or stable_person_uuid(row)
        for row in profile_rows
    }
    synth_available_ids = set(cached_synths) | _processed_person_ids(output_dir)
    synth_uncached_ids = synth_required_ids - synth_available_ids
    synth_stage = _chat_cost_stage(
        provider=role_provider,
        model=models.INDEX_CAREER_SYNTHESIS,
        calls=len(synth_uncached_ids),
        input_tokens=len(synth_uncached_ids) * 650,
        output_tokens=len(synth_uncached_ids) * 200,
        precomputed=not synth_uncached_ids,
    )
    synth_stage["artifact_coverage"] = _coverage(synth_required_ids, synth_available_ids, career_syn_input)
    summary_rows = build_summary_records(
        profile_rows,
        getattr(args, "default_operator_id", None),
        synthesized_summaries=cached_synths,
    )["internal_text"]
    # CEO/founder detection estimate: ~150 input + ~50 output tokens per candidate
    existing_people_record_ids = _artifact_id_set(output_dir / "records/people.records.parquet", "person_id") | _artifact_id_set(output_dir / "records/people.records.parquet", "base_id")
    ceo_candidates = sum(
        1 for person in people
        for exp in (person.get("work_experiences") or [])
        if isinstance(exp, dict)
        and bool(exp.get("is_current") or str(exp.get("end_date", "")).lower() in ("", "present", "current", "now"))
        and detect_ceo_founders.CEO_CTO_RE.search(str(exp.get("title") or exp.get("position_title") or ""))
        and not detect_ceo_founders.FOUNDER_RE.search(str(exp.get("title") or exp.get("position_title") or ""))
    ) if detect_ceo_founders else 0
    if existing_people_record_ids:
        ceo_candidates = sum(
            1 for person in people
            if _person_id(person) not in existing_people_record_ids
            for exp in (person.get("work_experiences") or [])
            if isinstance(exp, dict)
            and bool(exp.get("is_current") or str(exp.get("end_date", "")).lower() in ("", "present", "current", "now"))
            and detect_ceo_founders.CEO_CTO_RE.search(str(exp.get("title") or exp.get("position_title") or ""))
            and not detect_ceo_founders.FOUNDER_RE.search(str(exp.get("title") or exp.get("position_title") or ""))
        ) if detect_ceo_founders else 0
    ceo_stage = _chat_cost_stage(
        provider=role_provider, model=role_model,
        calls=ceo_candidates, input_tokens=ceo_candidates * 150, output_tokens=ceo_candidates * 50,
        precomputed=False,
    )
    # Age inference estimate: ~400 input + ~30 output tokens per person
    existing_age_ids = _artifact_id_set(output_dir / "unified/inferred_ages.jsonl", "person_id") | existing_people_record_ids
    age_candidates = sum(1 for person in people if _person_id(person) and _person_id(person) not in existing_age_ids)
    age_stage = _chat_cost_stage(
        provider=role_provider, model=role_model,
        calls=age_candidates, input_tokens=age_candidates * 400, output_tokens=age_candidates * 30,
        precomputed=False,
    )
    stages = {
        "role_enrichment": role_stage,
        "role_embeddings": _embedding_cost_stage(
            provider=embedding_provider,
            model=embedding_model,
            rows=role_inputs,
            id_field="title_hash",
            text_fields="dense_text,raw_title,description",
            input_embeddings=role_emb,
            artifact_id_field="title_hash",
            available_ids=_records_role_ids(output_dir, require_vector=True),
        ),
        "company_enrichment": company_stage,
        "company_embeddings": company_embedding_stage,
        "career_synthesis": synth_stage,
        "summary_embeddings": _embedding_cost_stage(
            provider=embedding_provider,
            model=embedding_model,
            rows=summary_rows,
            id_field="person_id",
            text_fields="text",
            input_embeddings=summary_emb,
            artifact_id_field="person_id",
            available_ids=_processed_person_ids(output_dir),
            input_text_field="text",
            uncached_ids=synth_uncached_ids,
        ),
        "ceo_founder_detection": ceo_stage,
        "age_inference": age_stage,
    }
    known = all(stage.get("known_pricing") for stage in stages.values())
    total = None
    if known:
        total = _round_usd(sum(float(stage.get("estimated_usd") or 0.0) for stage in stages.values()))
    return {
        "currency": "USD",
        "total_estimated_usd": total,
        "known_pricing": known,
        "effective_models": {
            "roles": role_model,
            "companies": company_model,
            "embeddings": embedding_model,
        },
        "stages": stages,
        "pricing_assumptions": [
            "Pricing uses the effective model names from CLI args, exported env, or .env.",
            "Known OpenAI chat pricing includes gpt-5.2, gpt-5.1, gpt-5, gpt-5-mini, gpt-5-nano, and gpt-4o-mini.",
            "Known OpenAI embedding pricing includes text-embedding-3-small and text-embedding-3-large.",
            "Role enrichment output is estimated at 250 tokens per role; company enrichment output is estimated at 350 tokens per company.",
            "Token counts use a local dry-run approximation and actual provider billing can vary.",
        ],
    }


def default_ledger(
    input_path: Path,
    rd: Path,
    default_operator_id: str | None = None,
    *,
    checkpoint_every: int = 1000,
    role_provider: str = "openai",
    allow_paid_role_provider: bool = False,
    role_openai_api_key: str | None = None,
    role_openai_base_url: str | None = None,
    role_openai_model: str | None = None,
    embedding_provider: str = "openai",
    allow_paid_embeddings: bool = False,
    embedding_openai_api_key: str | None = None,
    embedding_openai_base_url: str | None = None,
    embedding_openai_model: str | None = None,
    company_provider: str = "openai",
    allow_paid_company_provider: bool = False,
    company_artifact_missing_policy: str = "error",
    skip_unresolved_companies: bool = False,
    company_openai_model: str | None = None,
    company_openai_api_key: str | None = None,
    company_openai_base_url: str | None = None,
    aleph_cache_dir: str | None = None,
    role_input_classifications: str | None = None,
    role_input_embeddings: str | None = None,
    career_syntheses_input: str | None = None,
    summary_input_embeddings: str | None = None,
    person_tech_skills_input: str | None = None,
    company_input_classifications: str | None = None,
    company_input_embeddings: str | None = None,
    openai_usage_tier: str | None = None,
) -> dict[str, Any]:
    usage_profile = openai_usage_tier_profile(openai_usage_tier)
    return {
        "primitive": "build_processing_pipeline",
        "version": 1,
        "status": "pending",
        "run_dir": str(rd),
        "input": str(input_path),
        "input_sha256": sha256_file(input_path) if input_path.exists() else "",
        "default_operator_id": default_operator_id,
        "checkpoint_every": checkpoint_every,
        "role_provider": role_provider,
        "allow_paid_role_provider": allow_paid_role_provider,
        "role_openai_api_key": role_openai_api_key,
        "role_openai_base_url": role_openai_base_url,
        "role_openai_model": role_openai_model,
        "embedding_provider": embedding_provider,
        "allow_paid_embeddings": allow_paid_embeddings,
        "embedding_openai_api_key": embedding_openai_api_key,
        "embedding_openai_base_url": embedding_openai_base_url,
        "embedding_openai_model": embedding_openai_model,
        "company_provider": company_provider,
        "allow_paid_company_provider": allow_paid_company_provider,
        "company_artifact_missing_policy": company_artifact_missing_policy,
        "skip_unresolved_companies": skip_unresolved_companies,
        "company_openai_model": company_openai_model,
        "company_openai_api_key": company_openai_api_key,
        "company_openai_base_url": company_openai_base_url,
        "aleph_cache_dir": aleph_cache_dir,
        "role_input_classifications": role_input_classifications,
        "role_input_embeddings": role_input_embeddings,
        "career_syntheses_input": career_syntheses_input,
        "summary_input_embeddings": summary_input_embeddings,
        "person_tech_skills_input": person_tech_skills_input,
        "company_input_classifications": company_input_classifications,
        "company_input_embeddings": company_input_embeddings,
        "openai_usage_tier": usage_profile,
        "steps": [{"id": step, "status": "pending"} for step in STEPS],
        "artifacts": {},
    }


def normalize_linkedin_url(value: Any) -> str:
    text = str(value or "").strip().lower().split("?")[0].rstrip("/")
    if text.startswith("http://"):
        text = "https://" + text[len("http://"):]
    return text


def public_identifier_from_url(value: Any) -> str:
    text = normalize_linkedin_url(value)
    marker = "linkedin.com/in/"
    if marker in text:
        return text.split(marker, 1)[1].split("/", 1)[0].strip().lower()
    return ""


def person_keys(row: dict[str, Any]) -> set[str]:
    keys: set[str] = set()
    for field in ["id", "person_id", "base_id"]:
        value = str(row.get(field) or "").strip().lower()
        if value:
            keys.add(f"id:{value}")
    url = normalize_linkedin_url(row.get("linkedin_url"))
    if url:
        keys.add(f"linkedin_url:{url}")
    public_id = str(row.get("public_identifier") or "").strip().lower() or public_identifier_from_url(url)
    if public_id:
        keys.add(f"public_identifier:{public_id}")
    return keys


def primary_person_key(row: dict[str, Any]) -> str:
    for field in ["id", "person_id", "base_id"]:
        value = str(row.get(field) or "").strip().lower()
        if value:
            return f"id:{value}"
    url = normalize_linkedin_url(row.get("linkedin_url"))
    if url:
        return f"linkedin_url:{url}"
    public_id = str(row.get("public_identifier") or "").strip().lower() or public_identifier_from_url(url)
    if public_id:
        return f"public_identifier:{public_id}"
    return hashlib.sha256(json.dumps(row, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def upsert_people_jsonl(path: Path, incoming: list[dict[str, Any]], hash_file: Path | None = None, *, prune_stale: bool = False) -> dict[str, Any]:
    existing_rows = read_jsonl(path) if path.exists() else []
    rows_by_key: dict[str, dict[str, Any]] = {}
    key_index: dict[str, str] = {}
    order: list[str] = []
    for row in existing_rows:
        primary = primary_person_key(row)
        if primary not in rows_by_key:
            order.append(primary)
        rows_by_key[primary] = row
        for key in person_keys(row) or {primary}:
            key_index[key] = primary

    old_hashes = load_hashes(hash_file) if hash_file else {}
    if not old_hashes and existing_rows:
        old_hashes = existing_hashes_by_primary(existing_rows)
    incoming_by_primary: dict[str, dict[str, Any]] = {}
    inserted = 0
    updated = 0
    unchanged = 0
    for row in incoming:
        keys = person_keys(row)
        primary = next((key_index[key] for key in keys if key in key_index), None) if keys else None
        if not primary:
            primary = primary_person_key(row)
        incoming_by_primary[primary] = row
        new_hash = compute_record_hash(row)
        if primary not in rows_by_key:
            order.append(primary)
            inserted += 1
        elif old_hashes.get(primary) == new_hash:
            unchanged += 1
        else:
            updated += 1
        rows_by_key[primary] = row
        for key in keys or {primary}:
            key_index[key] = primary

    deleted_ids: list[str] = []
    if prune_stale:
        incoming_keys = set(incoming_by_primary)
        deleted_ids = [key for key in order if key not in incoming_keys]
        order = [key for key in order if key in incoming_keys]
    final_rows = [rows_by_key[key] for key in order]
    file_written = write_jsonl_if_changed(path, final_rows)
    hash_written = False
    if hash_file:
        hash_written = save_hashes({primary_person_key(row): compute_record_hash(row) for row in final_rows}, hash_file)
    return {
        "existing_rows": len(existing_rows),
        "incoming_rows": len(incoming),
        "inserted_rows": inserted,
        "updated_rows": updated,
        "unchanged_rows": unchanged,
        "deleted_rows": len(deleted_ids),
        "deleted_ids": deleted_ids[:50],
        "file_written": file_written,
        "hashes_written": hash_written,
        "rows": len(order),
    }


def step_flatten(ledger: dict[str, Any], ps: dict[str, Path]) -> tuple[dict[str, str], dict[str, Any]]:
    people = flatten_people(ledger["input"])
    # This stage owns the canonical flattened JSONL, but deliberately does not
    # persist person_hashes.json. That sidecar is authoritative for dry-run
    # skip decisions, so execute() commits it only after all downstream search
    # sink outputs have completed successfully.
    upsert = upsert_people_jsonl(ps["flattened"], people, prune_stale=True)
    selection = {"mode": "fixed_output_upsert", "input_people": len(people), "selected_people": len(people)}
    stats = {"people": upsert["rows"], "upsert": upsert, "selection": selection}
    write_stats(ledger, "flatten_people", stats)
    return {"flattened_people": str(ps["flattened"])}, stats


class PipelinePartial(Exception):
    def __init__(self, step_id: str, artifacts: dict[str, str], stats: dict[str, Any]) -> None:
        super().__init__(f"partial step: {step_id}")
        self.step_id = step_id
        self.artifacts = artifacts
        self.stats = stats


def paid_checkpoint_every(ledger: dict[str, Any]) -> int:
    configured = int(ledger.get("checkpoint_every") or 1000)
    profile = ledger.get("openai_usage_tier") if isinstance(ledger.get("openai_usage_tier"), dict) else {}
    return profile_paid_checkpoint_every(configured, tier=str(profile.get("tier")) if profile.get("tier") else None)


def openai_concurrency(ledger: dict[str, Any]) -> int:
    profile = ledger.get("openai_usage_tier") if isinstance(ledger.get("openai_usage_tier"), dict) else {}
    configured = env_or_profile_int("POWERPACKS_OPENAI_CONCURRENCY", "openai_concurrency", tier=str(profile.get("tier")) if profile.get("tier") else None, fallback=256)
    return max(1, configured // int(ledger.get("_parallel_provider_divisor") or 1))


def embedding_concurrency(ledger: dict[str, Any]) -> int:
    profile = ledger.get("openai_usage_tier") if isinstance(ledger.get("openai_usage_tier"), dict) else {}
    configured = env_or_profile_int("POWERPACKS_OPENAI_EMBEDDING_CONCURRENCY", "embedding_concurrency", tier=str(profile.get("tier")) if profile.get("tier") else None, fallback=8)
    return max(1, configured // int(ledger.get("_parallel_provider_divisor") or 1))


def step_roles(ledger: dict[str, Any], ps: dict[str, Path]) -> tuple[dict[str, str], dict[str, Any]]:
    """Run mandatory checkpointed role enrichment; no scaffold fallback."""

    role_provider = str(ledger.get("role_provider") or "openai")
    role_input_classifications = _cache_path(ledger, "role_input_classifications", "unified/roles/roles_with_dense_text_remapped.jsonl")
    if role_provider not in {"openai", "tlm"}:
        raise SystemExit("role provider must be openai/tlm; no fake/mock/local provider is available")
    if not role_input_classifications and not ledger.get("allow_paid_role_provider"):
        raise SystemExit(f"role provider '{role_provider}' requires --allow-paid-role-provider or --role-input-classifications; no paid API was called")

    roles_dir = ps["roles_dense"].parent
    checkpoint_every = paid_checkpoint_every(ledger) if ledger.get("allow_paid_role_provider") else int(ledger.get("checkpoint_every") or 1000)
    manifest = enrich_roles_checkpointed.run(
        Namespace(
            flattened=str(ps["flattened"]),
            output_dir=str(roles_dir),
            checkpoint_every=checkpoint_every,
            provider=role_provider,
            input_classifications=role_input_classifications,
            api_key=ledger.get("role_openai_api_key"),
            base_url=ledger.get("role_openai_base_url"),
            model=ledger.get("role_openai_model"),
            concurrency=openai_concurrency(ledger),
            allow_paid=bool(ledger.get("allow_paid_role_provider")),
            dry_run=False,
            force=False,
            stop_after_chunks=None,
        )
    )

    artifacts_out = {
        "roles_with_dense_text": str(ps["roles_dense"]),
        "roles_with_dense_text_remapped": str(roles_dir / "roles_with_dense_text_remapped.jsonl"),
        "raw_titles": str(ps["raw_titles"]),
        "role_mapping": str(ps["role_mapping"]),
        "role_checkpoint": str(roles_dir / "checkpoint.json"),
    }
    if manifest.get("status") == "partial":
        stats = {
            "status": "partial",
            "checkpointed": True,
            "checkpoint": manifest.get("checkpoint"),
            "chunks_written": int(manifest.get("chunks_written_total", 0) or 0),
            "input_rows_processed": int(manifest.get("input_rows_processed", 0) or 0),
            "checkpoint_every": checkpoint_every,
            "provider": role_provider,
        }
        if isinstance(manifest.get("timings"), dict):
            stats["subtimings"] = manifest["timings"]
        write_stats(ledger, "build_roles", stats)
        raise PipelinePartial("build_roles", artifacts_out, stats)

    remapped = roles_dir / "roles_with_dense_text_remapped.jsonl"
    if remapped.exists() and remapped != ps["roles_dense"]:
        shutil.copyfile(remapped, ps["roles_dense"])
    ps["aleph_roles_dir"].mkdir(parents=True, exist_ok=True)
    if remapped.exists():
        shutil.copyfile(remapped, ps["aleph_roles_dense"])

    counts = manifest.get("counts", {}) if isinstance(manifest.get("counts"), dict) else {}
    stats = {
        "status": "completed",
        "roles": int(counts.get("unique_roles", 0) or 0),
        "positions_seen": int(counts.get("positions_seen", 0) or 0),
        "artifact_hits": int(counts.get("artifact_hits", 0) or 0),
        "artifact_misses": int(counts.get("artifact_misses", 0) or 0),
        "paid_calls": int(counts.get("paid_calls", 0) or 0),
        "input_rows_processed": int(counts.get("input_rows_processed", 0) or 0),
        "chunks_written": int(counts.get("chunks_written", 0) or 0),
        "checkpoint_every": checkpoint_every,
        "provider": role_provider,
        "checkpointed": True,
        "provider_equivalence": manifest.get("provider_equivalence", "shape_compatible_not_tlm_equivalent"),
    }
    if isinstance(manifest.get("timings"), dict):
        stats["subtimings"] = manifest["timings"]
    write_stats(ledger, "build_roles", stats)
    return artifacts_out, stats


def _word_tokenize(text: str) -> list[str]:
    import re

    tokens = re.findall(r"[a-z0-9]+", (text or "").lower())
    return tokens + [f"{tokens[idx]} {tokens[idx + 1]}" for idx in range(len(tokens) - 1)]


def _cache_path(ledger: dict[str, Any], explicit_key: str, relative: str) -> str | None:
    explicit = ledger.get(explicit_key)
    if explicit:
        return str(explicit)
    cache_dir = ledger.get("aleph_cache_dir")
    if cache_dir:
        candidate = Path(str(cache_dir)) / relative
        if candidate.exists():
            return str(candidate)
    run_root = ledger.get("run_dir")
    if run_root:
        candidate = Path(str(run_root)) / relative
        if candidate.exists():
            return str(candidate)
    return None


def _embedding_provider_args(ledger: dict[str, Any], input_embeddings: str | None = None) -> tuple[str, bool]:
    provider = str(ledger.get("embedding_provider") or "openai")
    if provider != "openai":
        raise SystemExit(f"embedding provider '{provider}' is not supported; use precomputed embedding artifacts or --embedding-provider openai")
    allow_paid = bool(ledger.get("allow_paid_embeddings"))
    if not input_embeddings and not allow_paid:
        raise SystemExit("embedding provider 'openai' requires --allow-paid-embeddings unless precomputed embedding artifacts are supplied; no paid API was called")
    return provider, allow_paid


def _run_embedding_stage(
    ledger: dict[str, Any],
    input_path: Path,
    output_path: Path,
    checkpoint_dir: Path,
    id_field: str,
    text_fields: str,
    copy_fields: str,
    input_embeddings: str | None = None,
    input_id_field: str | None = None,
    input_embedding_field: str = "embedding",
    input_text_field: str | None = None,
) -> dict[str, Any]:
    provider, allow_paid = _embedding_provider_args(ledger, input_embeddings)
    checkpoint_every = paid_checkpoint_every(ledger) if allow_paid else int(ledger.get("checkpoint_every") or 1000)
    return embed_records_checkpointed.run(
        Namespace(
            input=str(input_path),
            output=str(output_path),
            output_dir=str(checkpoint_dir),
            id_field=id_field,
            text_fields=text_fields,
            copy_fields=copy_fields,
            checkpoint_every=checkpoint_every,
            provider=provider,
            input_embeddings=input_embeddings,
            input_id_field=input_id_field,
            input_embedding_field=input_embedding_field,
            input_text_field=input_text_field,
            allow_paid=allow_paid,
            api_key=ledger.get("embedding_openai_api_key"),
            base_url=ledger.get("embedding_openai_base_url"),
            model=ledger.get("embedding_openai_model") or models.EMBEDDING,
            concurrency=embedding_concurrency(ledger),
            dimension=1536,
            api_batch_size=128,
            cost_per_1k_tokens=0.00002,
            dry_run=False,
            force=False,
            stop_after_chunks=None,
        )
    )


def _embedding_stats(result: dict[str, Any], ledger: dict[str, Any]) -> dict[str, Any]:
    counts = result.get("counts", {}) if isinstance(result.get("counts"), dict) else {}
    stats = {
        "status": result.get("status", "completed"),
        "provider": result.get("provider") or ledger.get("embedding_provider") or "openai",
        "dimension": 1536,
        "embeddings": int(counts.get("embeddings", result.get("embeddings_written", 0)) or 0),
        "artifact_hits": int(counts.get("artifact_hits", result.get("artifact_hits", 0)) or 0),
        "artifact_misses": int(counts.get("artifact_misses", result.get("artifact_misses", 0)) or 0),
        "paid_calls": int(counts.get("paid_calls", result.get("paid_calls", 0)) or 0),
        "input_rows_processed": int(counts.get("input_rows_processed", result.get("input_rows_processed", 0)) or 0),
        "chunks_written": int(counts.get("chunks_written", result.get("chunks_written_total", 0)) or 0),
        "checkpoint_every": int(result.get("checkpoint_every") or ledger.get("checkpoint_every") or 1000),
    }
    if isinstance(result.get("timings"), dict):
        stats["subtimings"] = result["timings"]
    return stats


def step_role_embeddings(ledger: dict[str, Any], ps: dict[str, Path]) -> tuple[dict[str, str], dict[str, Any]]:
    result = _run_embedding_stage(
        ledger,
        ps["roles_dense"],
        ps["roles_embeddings"],
        ps["roles_dense"].parent / "embedding_checkpoints",
        "title_hash",
        "dense_text,raw_title,description",
        "title_hash,raw_title,description,dense_text,doc2query,inferred_skills,role_ids,role_track,seniority_band,cluster,role_type,specialization",
        input_embeddings=_cache_path(ledger, "role_input_embeddings", "roles/roles_with_embeddings.parquet"),
        input_id_field="title_hash",
        input_embedding_field="dense_embedding",
    )
    if result.get("status") == "partial":
        stats = _embedding_stats(result, ledger)
        write_stats(ledger, "embed_role_positions", stats)
        raise PipelinePartial("embed_role_positions", {"role_embeddings_checkpoint": str(ps["roles_dense"].parent / "embedding_checkpoints/checkpoint.json")}, stats)
    # The role cache contract names the vector dense_embedding and keys by title_hash.
    role_fields = [
        "cluster", "dense_text", "description", "doc2query", "inferred_skills",
        "raw_title", "role_ids", "role_track", "role_type", "seniority_band",
        "specialization", "title_hash",
    ]
    _rewrite_embedding_parquet(
        ps["roles_embeddings"],
        ", ".join(f'"{field}"' for field in role_fields)
        + ', CAST("embedding" AS FLOAT[]) AS "dense_embedding"',
    )
    stats = _embedding_stats(result, ledger)
    write_stats(ledger, "embed_role_positions", stats)
    return {"roles_with_embeddings": str(ps["roles_embeddings"])}, stats


def _load_by_id(path: Path, key: str = "id") -> dict[str, dict[str, Any]]:
    return {str(row.get(key)): row for row in _iter_rows(path) if row.get(key)}


def _iter_rows(path: Path) -> Iterable[dict[str, Any]]:
    if not path.exists():
        return
    yield from iter_artifact_rows(path)


def _iter_jsonl(path: Path):
    """Stream newline-delimited JSON objects without materializing the file."""
    if not path.exists():
        return
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                yield json.loads(line)


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _rewrite_embedding_parquet(path: Path, projection: str) -> None:
    """Atomically reshape a native Parquet embedding artifact in place."""
    import duckdb  # type: ignore

    tmp = path.with_name(f".{path.name}.shaped.tmp")
    tmp.unlink(missing_ok=True)
    con = duckdb.connect(":memory:")
    try:
        con.execute("SET enable_progress_bar=false")
        if not int(con.execute(
            f"SELECT count(*) FROM read_parquet({_sql_literal(str(path))})"
        ).fetchone()[0]):
            return
        con.execute(
            f"COPY (SELECT {projection} FROM read_parquet({_sql_literal(str(path))})) "
            f"TO {_sql_literal(str(tmp))} (FORMAT PARQUET, COMPRESSION ZSTD, ROW_GROUP_SIZE 16384)"
        )
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    finally:
        con.close()
    tmp.replace(path)


def _write_embedding_parquet(
    path: Path,
    rows: Iterable[dict[str, Any]],
    *,
    vector_field: str,
) -> int:
    """Restore a native Parquet embedding artifact from final records."""
    return write_parquet_rows(path, rows, float_array_fields=(vector_field,))


def _stream_write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> int:
    """Stream rows to a temp file and atomically replace `path`.

    Safe to consume a generator that reads `path` itself; the replace happens
    only after the generator is exhausted. array.array vectors serialize as
    plain JSON lists.
    """
    tmp = path.parent / (path.name + ".tmp")
    tmp.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with tmp.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True, default=_record_json_default) + "\n")
            count += 1
    tmp.replace(path)
    return count


def _role_hashes_for_flattened(people: list[dict[str, Any]]) -> list[str]:
    hashes: list[str] = []
    for person in people:
        for exp in person.get("work_experiences") or []:
            if not isinstance(exp, dict):
                continue
            upstream_title_hash = str(exp.get("title_hash") or person.get("title_hash") or "").strip()
            title = str(exp.get("title") or exp.get("position_title") or exp.get("role") or "").strip()
            if not upstream_title_hash and title:
                raise RuntimeError(f"missing upstream title_hash for role {title!r}; rebuild import/enrichment artifacts or restore an Aleph bootstrap with title_hash values")
            if upstream_title_hash:
                hashes.append(upstream_title_hash)
    return hashes


FUNDING_STAGE_INT_BY_LABEL = {
    "PRE_SEED": 1, "SEED": 2, "SERIES_A": 3, "SERIES_B": 4, "SERIES_C": 5,
    "SERIES_D": 6, "SERIES_E": 7, "SERIES_F": 8, "SERIES_G": 9, "SERIES_H": 10,
    "SERIES_I": 11, "LATE_STAGE": 50, "IPO": 90, "PUBLIC": 91, "EXITED": 99,
    "VENTURE_UNKNOWN": 0,
}
FUNDING_STAGE_LABEL_BY_INT = {value: label for label, value in FUNDING_STAGE_INT_BY_LABEL.items()}


def _funding_stage_to_int(value: Any) -> int:
    if value in (None, ""):
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return FUNDING_STAGE_INT_BY_LABEL.get(str(value).strip().upper(), 0)


def _funding_stage_label(value: Any) -> str:
    """Map a funding stage (label or int code) back to its canonical label."""
    text = str(value or "").strip().upper()
    if text in FUNDING_STAGE_INT_BY_LABEL:
        return text
    return FUNDING_STAGE_LABEL_BY_INT.get(_funding_stage_to_int(value), "")


def _denormalize_company_onto_position(record: dict[str, Any], company: dict[str, Any]) -> None:
    """Copy canonical company enrichment onto a position record.

    Company classification wins over raw work-experience metadata. Other
    company facts only fill missing position fields.
    """
    if company.get("semantic_text") or company.get("description"):
        record["company_description"] = str(company.get("semantic_text") or company["description"])
    if not record.get("company_domain") and company.get("website_domain"):
        record["company_domain"] = str(company["website_domain"])
    if not record.get("company_headcount") and company.get("headcount"):
        record["company_headcount"] = int(company["headcount"])
    if not record.get("company_funding_total") and company.get("funding_total"):
        record["company_funding_total"] = float(company["funding_total"])
    if not record.get("company_stage"):
        stage = str(company.get("stage") or "").strip() or _funding_stage_label(company.get("funding_stage"))
        if stage:
            record["company_stage"] = stage
    if company.get("sector_types"):
        record["company_sector_types"] = list(company["sector_types"])
    if company.get("entity_types"):
        record["company_entity_types"] = list(company["entity_types"])


ALEPH_COMPANY_CORPUS_FIELDS = [
    "company_urn", "company_name", "original_name", "name_aliases", "description",
    "city", "state", "country", "metro_area", "macro_region", "headcount",
    "founded_year", "linkedin_url", "logo_url", "website_domain", "funding_total",
    "funding_stage", "last_funding_at", "valuation", "investor_urns",
    "stage", "accelerators", "yc_batches", "customer_type", "ownership_status", "company_type", "entity_types",
    "sector_types", "technology_types", "word_text", "char_text", "d2q_text", "doc2query",
    "semantic_text", "confidence_score", "signals_semantic_text", "signals_doc2query",
]


def _strip_aleph_company_corpus(row: dict[str, Any]) -> dict[str, Any]:
    list_fields = {"name_aliases", "investor_urns", "entity_types", "sector_types", "technology_types", "accelerators", "yc_batches", "doc2query", "signals_doc2query"}
    return {field: row.get(field, [] if field in list_fields else "") for field in ALEPH_COMPANY_CORPUS_FIELDS}

def _company_corpus_to_aleph(row: dict[str, Any]) -> dict[str, Any]:
    name = str(row.get("company_name") or "")
    semantic = str(row.get("semantic_text") or row.get("description") or name)
    raw_aliases = row.get("name_aliases") if isinstance(row.get("name_aliases"), list) else row.get("aliases")
    aliases = raw_aliases if isinstance(raw_aliases, list) else ([name] if name else [])
    return {
        "company_urn": str(row.get("id") or row.get("company_urn") or ""),
        "company_name": name,
        "original_name": row.get("original_name") or name,
        "name_aliases": aliases,
        "description": str(row.get("description") or ""),
        "city": str(row.get("city") or ""),
        "state": str(row.get("state") or ""),
        "country": str(row.get("country") or ""),
        "metro_area": str(row.get("metro_area") or ""),
        "macro_region": str(row.get("macro_region") or ""),
        "headcount": row.get("headcount"),
        "founded_year": row.get("founded_year"),
        "linkedin_url": str(row.get("linkedin_url") or ""),
        "logo_url": str(row.get("logo_url") or ""),
        "website_domain": str(row.get("website_domain") or ""),
        "funding_total": row.get("funding_total"),
        "funding_stage": row.get("funding_stage") or "VENTURE_UNKNOWN",
        "last_funding_at": row.get("last_funding_at"),
        "valuation": row.get("valuation"),
        "investor_urns": row.get("investor_urns") or [],
        "stage": row.get("stage") or "",
        "accelerators": row.get("accelerators") or [],
        "yc_batches": row.get("yc_batches") or [],
        "customer_type": row.get("customer_type") or "",
        "ownership_status": row.get("ownership_status") or "",
        "company_type": row.get("company_type") or "",
        "entity_types": row.get("entity_types") or [],
        "sector_types": row.get("sector_types") or [],
        "technology_types": row.get("technology_types") or [],
        "word_text": str(row.get("entity_sector_text") or row.get("word_text") or ""),
        "char_text": str(row.get("char_text") or " ".join([name, str(row.get("website_domain") or "")]).strip()),
        "d2q_text": str(row.get("doc2query_text") or row.get("d2q_text") or ""),
        "doc2query": row.get("doc2query") or [],
        "semantic_text": semantic,
        "confidence_score": row.get("confidence_score") or 0.0,
    }


def _parse_date_to_int(value: Any) -> int:
    if not value:
        return 0
    match = __import__("re").match(r"(\d{4})-(\d{2})-(\d{2})", str(value))
    if not match:
        return 0
    return int(match.group(1)) * 10000 + int(match.group(2)) * 100 + int(match.group(3))


def _customer_type_codes(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if str(item)]
    text = str(value or "")
    return [code for code in ("B2B", "B2C", "B2G") if code in text]


def _company_corpus_to_record(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["company_urn"],
        "company_urn": str(row.get("company_urn") or ""),
        "company_name": row.get("company_name", ""),
        "aliases": row.get("name_aliases") or [],
        "name_aliases_text": " ".join(row.get("name_aliases") or []),
        "semantic_text": row.get("semantic_text", ""),
        "entity_sector_text": row.get("word_text", ""),
        "word_text": row.get("word_text", ""),
        "doc2query_text": row.get("d2q_text", ""),
        "doc2query": row.get("doc2query") or [],
        "website_domain": row.get("website_domain", ""),
        "linkedin_url": row.get("linkedin_url", ""),
        "description": row.get("description", ""),
        "headcount": row.get("headcount"),
        "funding_total": row.get("funding_total"),
        "funding_stage": _funding_stage_to_int(row.get("funding_stage")),
        "stage": row.get("stage") or "",
        "city": row.get("city", ""),
        "state": row.get("state", ""),
        "country": row.get("country", ""),
        "metro_area": row.get("metro_area", ""),
        "macro_region": row.get("macro_region", ""),
        "entity_types": row.get("entity_types") or [],
        "sector_types": row.get("sector_types") or [],
        "technology_types": row.get("technology_types") or [],
        "customer_type": _customer_type_codes(row.get("customer_type")),
        "investor_urns": row.get("investor_urns") or [],
        "accelerators": row.get("accelerators") or [],
        "yc_batches": row.get("yc_batches") or [],
        "founded_year": row.get("founded_year"),
        "last_funding_at": _parse_date_to_int(row.get("last_funding_at")),
        "valuation": row.get("valuation"),
        "logo_url": row.get("logo_url", ""),
        "allowed_operator_ids": row.get("allowed_operator_ids") or [],
    }


def step_company(ledger: dict[str, Any], ps: dict[str, Path]) -> tuple[dict[str, str], dict[str, Any]]:
    raw_started = time.perf_counter()
    raw_corpus = build_company_corpus(read_jsonl(ps["flattened"]), ledger.get("default_operator_id"))
    write_jsonl(ps["companies_raw"], raw_corpus)
    raw_seconds = round(time.perf_counter() - raw_started, 3)
    artifact_path = _cache_path(ledger, "company_input_classifications", "company/companies_corpus_v3.jsonl")
    provider = "artifact" if artifact_path else str(ledger.get("company_provider") or "openai")
    if provider not in {"artifact", "openai", "llm"}:
        raise SystemExit("company provider must be openai/llm or --company-input-classifications; no fake/mock/local provider is available")
    if provider in {"openai", "llm"} and not ledger.get("allow_paid_company_provider"):
        raise SystemExit(f"company provider '{provider}' requires --allow-paid-company-provider or --company-input-classifications; no paid API was called")
    checkpoint_every = paid_checkpoint_every(ledger) if ledger.get("allow_paid_company_provider") else int(ledger.get("checkpoint_every") or 1000)
    enrichment_started = time.perf_counter()
    manifest = enrich_companies_checkpointed.run(Namespace(
        input=str(ps["companies_raw"]),
        output=str(ps["companies_corpus_v3"]),
        output_dir=str(ps["companies_corpus_v3"].parent / "enrichment_checkpoints"),
        checkpoint_every=checkpoint_every,
        provider=provider,
        artifact_path=artifact_path,
        artifact_missing_policy=str(ledger.get("company_artifact_missing_policy") or "error"),
        skip_unresolved=bool(ledger.get("skip_unresolved_companies")),
        dry_run=False,
        estimate=False,
        allow_paid=bool(ledger.get("allow_paid_company_provider")),
        model=ledger.get("company_openai_model"),
        concurrency=openai_concurrency(ledger),
        api_key=ledger.get("company_openai_api_key"),
        base_url=ledger.get("company_openai_base_url"),
        force=False,
        stop_after_chunks=None,
    ))
    enrichment_seconds = round(time.perf_counter() - enrichment_started, 3)
    artifacts_out = {
        "companies_raw": str(ps["companies_raw"]),
        "companies_corpus_v3": str(ps["companies_corpus_v3"]),
        "company_enrichment_checkpoint": str(ps["companies_corpus_v3"].parent / "enrichment_checkpoints/checkpoint.json"),
    }
    if manifest.get("status") == "partial":
        stats = {
            "status": "partial",
            "checkpointed": True,
            "provider": provider,
            "checkpoint": manifest.get("checkpoint"),
            "chunks_written": int(manifest.get("chunks_written_total", 0) or 0),
            "input_rows_processed": int(manifest.get("input_rows_processed", 0) or 0),
            "subtimings": {
                "raw_corpus_seconds": raw_seconds,
                "enrichment_stage_seconds": enrichment_seconds,
                "enrichment_manifest": manifest.get("timings", {}) if isinstance(manifest.get("timings"), dict) else {},
            },
        }
        write_stats(ledger, "build_company_corpus", stats)
        raise PipelinePartial("build_company_corpus", artifacts_out, stats)

    postprocess_started = time.perf_counter()
    allowed_by_urn = {
        str(row.get("id") or row.get("company_urn")): row.get("allowed_operator_ids") or [ledger.get("default_operator_id") or "local:user"]
        for row in raw_corpus
    }
    corpus_rows = list(read_jsonl(ps["companies_corpus_v3"]))
    urn_to_rapidapi_id = {
        str(row.get("id") or row.get("company_urn") or ""): str(row.get("rapidapi_company_id") or "")
        for row in raw_corpus
    }
    location_stats = backfill_company_locations_from_rapidapi(corpus_rows, urn_to_rapidapi_id)
    record_inputs = []
    for aleph in corpus_rows:
        record = _company_corpus_to_record(aleph)
        record["allowed_operator_ids"] = allowed_by_urn.get(str(record.get("id")), [ledger.get("default_operator_id") or "local:user"])
        record_inputs.append(record)
    aleph_corpus_output = [_strip_aleph_company_corpus(row) for row in corpus_rows]
    write_jsonl(ps["companies_corpus_v3"], aleph_corpus_output)
    contract = load_search_contract("turbopuffer/companies.namespace.json")
    records = [normalize_record_for_contract(row, contract) for row in record_inputs]
    record_diff = write_record_parquet_with_hashes(ps["companies_records"], records, ps["companies_record_hashes"], id_fields=("id", "company_urn"))
    counts = manifest.get("counts", {}) if isinstance(manifest.get("counts"), dict) else {}
    stats = {
        "status": "completed",
        "companies": len(records),
        "record_diff": record_diff,
        "aleph_shape": "companies_corpus_v3",
        "provider": provider,
        "checkpointed": True,
        "checkpoint_every": checkpoint_every,
        "provider_equivalence": manifest.get("provider_equivalence"),
        "artifact_hits": int(counts.get("artifact_hits", 0) or 0),
        "artifact_misses": int(counts.get("artifact_misses", 0) or 0),
        "paid_calls": int(counts.get("paid_calls", 0) or 0),
        "company_locations": {"source": "rapidapi_company_cache", **location_stats},
        "defaulted_numeric_fields": {"companies": count_defaulted_numeric(record_inputs, contract)},
        "subtimings": {
            "raw_corpus_seconds": raw_seconds,
            "enrichment_stage_seconds": enrichment_seconds,
            "postprocess_contract_hash_seconds": round(time.perf_counter() - postprocess_started, 3),
            "enrichment_manifest": manifest.get("timings", {}) if isinstance(manifest.get("timings"), dict) else {},
        },
    }
    write_stats(ledger, "build_company_corpus", stats)
    artifacts_out["companies"] = str(ps["companies_records"])
    return artifacts_out, stats


def step_company_embeddings(ledger: dict[str, Any], ps: dict[str, Path]) -> tuple[dict[str, str], dict[str, Any]]:
    result = _run_embedding_stage(
        ledger,
        ps["companies_corpus_v3"],
        ps["company_embeddings"],
        ps["companies_corpus_v3"].parent / "embedding_checkpoints",
        "company_urn",
        "semantic_text,word_text,d2q_text,company_name,description",
        "company_urn,company_name,semantic_text",
        input_embeddings=_cache_path(ledger, "company_input_embeddings", "company/company_embeddings_v3.parquet"),
        input_id_field="company_urn",
        input_embedding_field="embedding",
        input_text_field="semantic_text",
    )
    if result.get("status") == "partial":
        stats = _embedding_stats(result, ledger)
        write_stats(ledger, "embed_companies", stats)
        raise PipelinePartial("embed_companies", {"company_embeddings_checkpoint": str(ps["companies_corpus"].parent / "embedding_checkpoints/checkpoint.json")}, stats)
    _rewrite_embedding_parquet(
        ps["company_embeddings"],
        '"company_urn", "company_name", "semantic_text", '
        'CAST("embedding" AS FLOAT[]) AS "embedding"',
    )
    # Memory: stream the shaped Parquet and keep only urn->vector resident as
    # compact float32 arrays while attaching vectors to company records.
    company_vectors: dict[str, array.array] = {}
    for row in _iter_rows(ps["company_embeddings"]):
        urn = str(row.get("company_urn") or "")
        embedding = row.get("embedding", [])
        if urn and isinstance(embedding, list) and embedding:
            company_vectors[urn] = array.array("f", embedding)

    def _company_record_rows() -> Iterable[dict[str, Any]]:
        for row in _iter_rows(ps["companies_records"]):
            emb = company_vectors.get(str(row.get("id")))
            if emb:
                row["vector"] = emb
            yield row

    record_diff = write_record_parquet_with_hashes(
        ps["companies_records"], _company_record_rows(), ps["companies_record_hashes"], id_fields=("id", "company_urn"))
    stats = _embedding_stats(result, ledger)
    stats["record_diff"] = record_diff
    write_stats(ledger, "embed_companies", stats)
    return {"company_embeddings": str(ps["company_embeddings"]), "companies": str(ps["companies_records"])}, stats


def step_education(ledger: dict[str, Any], ps: dict[str, Path]) -> tuple[dict[str, str], dict[str, Any]]:
    result = build_education_corpus(read_jsonl(ps["flattened"]), ledger.get("default_operator_id"))
    school_contract = load_search_contract("turbopuffer/schools.namespace.json")
    education_contract = load_search_contract("turbopuffer/education.namespace.json")
    school_records = [normalize_record_for_contract(row, school_contract) for row in result["schools"]]
    education_records = [normalize_record_for_contract(row, education_contract) | {"id": row["id"]} for row in result["education"]]
    aleph_schools = [
        {
            "entity_urn": row.get("id"),
            "school_name": row.get("school_name", ""),
            "linkedin_url": row.get("linkedin_url", ""),
            "logo_url": row.get("logo_url", ""),
            "person_count": row.get("person_count", 0),
            "degree_examples": [],
            "field_examples": [],
            "sparse_embedding": {},
            "duplicate_metadata": {},
        }
        for row in result["schools"]
    ]
    aleph_people_education = [
        {
            "person_id": row.get("person_id"),
            "education_id": row.get("canonical_education_id"),
            "degree_normalized": row.get("degree_normalized", ""),
            "field_of_study": row.get("field_of_study") or None,
            "graduation_year": row.get("graduation_year") or row.get("end_year"),
        }
        for row in result["education"]
    ]
    write_jsonl(ps["schools_corpus"], aleph_schools)
    write_jsonl(ps["people_education"], aleph_people_education)
    write_parquet_rows(ps["schools_records"], school_records, schema={"id": "VARCHAR"})
    write_parquet_rows(ps["education_records"], education_records, schema={"id": "VARCHAR"})
    stats = {
        "schools": len(school_records),
        "education": len(education_records),
        "aleph_shape": "schools_corpus/people_education",
        "defaulted_numeric_fields": {
            "schools": count_defaulted_numeric(result["schools"], school_contract),
            "education": count_defaulted_numeric(result["education"], education_contract),
        },
    }
    write_stats(ledger, "build_education_corpus", stats)
    return {"schools_corpus": str(ps["schools_corpus"]), "people_education": str(ps["people_education"]), "schools": str(ps["schools_records"]), "education": str(ps["education_records"])}, stats

def step_location(ledger: dict[str, Any], ps: dict[str, Path]) -> tuple[dict[str, str], dict[str, Any]]:
    locations = build_location_corpus(read_jsonl(ps["flattened"]) + read_jsonl(ps["companies_corpus"]))
    write_jsonl(ps["locations_corpus"], locations)
    stats = {"locations": len(locations), "internal_only": True}
    write_stats(ledger, "build_location_corpus", stats)
    return {"locations": str(ps["locations_corpus"])}, stats


def step_detect_ceo_founders(ledger: dict[str, Any], ps: dict[str, Path]) -> tuple[dict[str, str], dict[str, Any]]:
    result = detect_ceo_founders.run(Namespace(
        flattened=str(ps["flattened"]),
        output=str(ps["founder_enrichment"]),
        model=ledger.get("role_openai_model") or models.INDEX_ROLE,
        confidence_threshold=0.7,
        concurrency=openai_concurrency(ledger),
        limit=None,
        dry_run=False,
    ))
    stats = {
        "status": result.get("status", "completed"),
        "total_candidates": result.get("total_candidates", 0),
        "founders_detected": result.get("founders_detected", 0),
        "founder_rate": result.get("founder_rate", 0),
        "high_confidence_founder_ids": result.get("high_confidence_founder_ids", 0),
    }
    write_stats(ledger, "detect_ceo_founders", stats)
    return {"founder_enrichment": str(ps["founder_enrichment"])}, stats


def step_infer_ages(ledger: dict[str, Any], ps: dict[str, Path]) -> tuple[dict[str, str], dict[str, Any]]:
    result = infer_ages.run(Namespace(
        flattened=str(ps["flattened"]),
        output=str(ps["inferred_ages"]),
        model=ledger.get("role_openai_model") or models.INDEX_ROLE,
        concurrency=openai_concurrency(ledger),
        limit=None,
        dry_run=False,
    ))
    stats = {
        "status": result.get("status", "completed"),
        "total_people": result.get("total_people", 0),
        "inferred": result.get("inferred", 0),
        "coverage": result.get("coverage", 0),
    }
    write_stats(ledger, "infer_ages", stats)
    return {"inferred_ages": str(ps["inferred_ages"])}, stats


def step_people(ledger: dict[str, Any], ps: dict[str, Path]) -> tuple[dict[str, str], dict[str, Any]]:
    role_data = _load_by_id(ps["roles_dense"], "title_hash")
    # Memory: at ~40k roles / ~25k companies the full embedding rows cost multiple
    # GB of boxed floats. This join only needs one vector per title_hash, stored
    # compactly as float64 arrays (bit-identical values, so record hashes do not
    # churn), and the company vectors are never read here.
    role_vectors: dict[str, array.array] = {}
    for row in _iter_rows(ps["roles_embeddings"]):
        key = str(row.get("title_hash") or "")
        vector = row.get("dense_embedding") or row.get("embedding")
        if key and vector:
            role_vectors[key] = array.array("f", vector)
    company_data: dict[str, dict[str, Any]] = {}
    for row in _iter_rows(ps["companies_records"]):
        key = str(row.get("id") or "")
        if key:
            row.pop("vector", None)
            company_data[key] = row
    # Load founder enrichment
    founder_position_ids: set[str] = set()
    founder_person_ids: set[str] = set()
    for row in _iter_jsonl(ps["founder_enrichment"]):
        if row.get("is_founder") and float(row.get("confidence", 0)) >= 0.7:
            founder_position_ids.add(str(row.get("position_id", "")))
            founder_person_ids.add(str(row.get("person_id", "")))
    # Load inferred ages
    age_lookup = _load_age_lookup(ps)
    contract = load_search_contract("turbopuffer/people.namespace.json")
    # Streaming join: people are flattened/enriched/normalized one person at a
    # time and written incrementally, so the full position-record list (with
    # vectors) is never resident.
    totals = {"records": 0, "with_vectors": 0}
    dropped_fields: set[str] = set()
    defaulted_numeric: dict[str, int] = {}

    def normalized_rows() -> Iterable[dict[str, Any]]:
        for person in _iter_jsonl(ps["flattened"]):
            records = build_people_records([person], default_operator_id=ledger.get("default_operator_id"))
            hashes = _role_hashes_for_flattened([person])
            for idx, record in enumerate(records):
                role_hash = hashes[idx] if idx < len(hashes) else ""
                role = role_data.get(role_hash, {})
                if role_hash:
                    record["title_hash"] = role_hash
                if role:
                    record["raw_title"] = role.get("raw_title") or record.get("raw_title") or record.get("position_title", "")
                    record["role_type_category"] = role.get("role_type") or record.get("role_type_category", "")
                    record["description"] = role.get("description") or record.get("description", "")
                    record["dense_text"] = role.get("dense_text") or record.get("dense_text", "")
                    record["seniority_band"] = role.get("seniority_band") or record.get("seniority_band", "")
                    record["role_track"] = role.get("role_track") or record.get("role_track", "")
                    record["role_ids"] = role.get("role_ids") or record.get("role_ids", [])
                    d2q_parts = []
                    for value in role.get("doc2query") or []:
                        if value:
                            d2q_parts.append(str(value))
                    for value in role.get("inferred_skills") or []:
                        if value:
                            d2q_parts.append(str(value))
                    if record.get("role_track"):
                        d2q_parts.append(str(record["role_track"]))
                    record["d2q_tokens"] = _word_tokenize(" ".join(d2q_parts)) if d2q_parts else record.get("d2q_tokens", [])
                vector = role_vectors.get(role_hash)
                if vector:
                    record["vector"] = vector
                # Company enrichment denormalization (local join on the companies corpus)
                company = company_data.get(str(record.get("company_id") or ""))
                if company:
                    _denormalize_company_onto_position(record, company)
                # Founder injection
                rid = str(record.get("id") or "")
                person_id = str(record.get("base_id") or record.get("person_id") or "")
                if rid in founder_position_ids or person_id in founder_person_ids:
                    d2q = record.get("d2q_tokens") or []
                    if "founder" not in d2q:
                        d2q = list(d2q) + _word_tokenize("founder co-founder startup")
                        record["d2q_tokens"] = d2q
                    role_ids = record.get("role_ids") or []
                    if "founder" not in role_ids:
                        record["role_ids"] = list(role_ids) + ["founder"]
                # Inferred birth year
                if person_id in age_lookup and not record.get("inferred_birth_year"):
                    record["inferred_birth_year"] = age_lookup[person_id]
                dropped_fields.update(dropped_fields_for_records([record], contract))
                for field, count in count_defaulted_numeric([record], contract).items():
                    defaulted_numeric[field] = defaulted_numeric.get(field, 0) + count
                out = normalize_record_for_contract(record, contract)
                if record.get("vector") is not None:
                    out["vector"] = record["vector"]
                totals["records"] += 1
                if out.get("vector") is not None:
                    totals["with_vectors"] += 1
                yield out

    record_diff = write_record_parquet_with_hashes(
        ps["people_records"], normalized_rows(), ps["people_record_hashes"], id_fields=("id", "person_id", "base_id"))
    dropped = sorted(dropped_fields)
    if dropped:
        print(f"[build_people_records] contract dropped fields: {', '.join(dropped)}", file=sys.stderr)
    stats = {
        "people_records": totals["records"],
        "record_diff": record_diff,
        "with_vectors": totals["with_vectors"],
        "contract_dropped_fields": {"people": dropped},
        "defaulted_numeric_fields": {"people": defaulted_numeric},
        "allowed_operator_ids_default": ledger.get("default_operator_id") or "local:user",
    }
    write_stats(ledger, "build_people_records", stats)
    return {"people": str(ps["people_records"])}, stats


def _load_age_lookup(ps: dict[str, Path]) -> dict[str, int]:
    age_lookup: dict[str, int] = {}
    for row in _iter_jsonl(ps["inferred_ages"]):
        pid = str(row.get("person_id", "")).strip()
        by = row.get("birth_year")
        if pid and isinstance(by, (int, float)) and int(by) > 0:
            age_lookup[pid] = int(by)
    return age_lookup


def step_profiles(ledger: dict[str, Any], ps: dict[str, Path]) -> tuple[dict[str, str], dict[str, Any]]:
    profiles = build_unified_profiles(read_jsonl(ps["flattened"]), age_lookup=_load_age_lookup(ps))
    write_jsonl(ps["profiles"], profiles)
    stats = {"profiles": len(profiles)}
    write_stats(ledger, "build_unified_profiles", stats)
    return {"profiles": str(ps["profiles"])}, stats


def _load_company_synthesis_lookup(ps: dict[str, Path]) -> dict[str, dict[str, Any]]:
    lookup: dict[str, dict[str, Any]] = {}
    corpus_path = ps.get("companies_corpus_v3")
    if not corpus_path or not corpus_path.exists():
        return lookup
    for row in _iter_jsonl(corpus_path):
        for key in (
            str(row.get("company_urn") or row.get("id") or "").strip(),
            " ".join(str(row.get("company_name") or row.get("name") or "").strip().lower().split()),
        ):
            if key and key not in lookup:
                lookup[key] = row
    return lookup


def step_summary(ledger: dict[str, Any], ps: dict[str, Path]) -> tuple[dict[str, str], dict[str, Any]]:
    profiles = read_jsonl(ps["profiles"])
    company_lookup = _load_company_synthesis_lookup(ps)
    seed_cache = _cache_path(ledger, "career_syntheses_input", "summaries/career_syntheses.jsonl")
    paid_enabled = bool(
        ledger.get("allow_paid_role_provider")
        or ledger.get("allow_paid_embeddings")
        or ledger.get("allow_paid_company_provider")
    )
    allow_llm = bool(
        paid_enabled
        and os.environ.get("OPENAI_API_KEY")
        and str(ledger.get("embedding_provider") or "openai").strip().lower() not in {"mock", "hash", "offline"}
        and str(os.environ.get("POWERPACKS_DISABLE_CAREER_SYNTHESIS") or "").strip().lower() not in {"1", "true", "yes"}
    )
    synthesized_map, synth_stats = synthesize_career_summaries(
        profiles,
        person_id_fn=lambda row: str(row.get("base_id") or row.get("person_id") or row.get("id") or "").strip() or stable_person_uuid(row),
        company_lookup=company_lookup,
        cache_path=ps["career_syntheses"],
        seed_cache_paths=[Path(seed_cache)] if seed_cache else (),
        allow_llm=allow_llm,
        concurrency=openai_concurrency(ledger),
    )
    result = build_summary_records(
        profiles,
        ledger.get("default_operator_id"),
        synthesized_summaries=synthesized_map,
        career_synthesis_version=CAREER_SYNTHESIS_VERSION,
    )
    contract = load_search_contract("turbopuffer/summaries.namespace.json")
    records = [normalize_record_for_contract(row, contract) for row in result["summaries"]]
    write_jsonl(ps["summary_internal"], result["internal_text"])
    skills_rows = [{"person_id": row["id"], "tech_skills": row.get("tech_skills", [])} for row in records]
    skills_cache_path = _cache_path(ledger, "person_tech_skills_input", "unified/person_tech_skills.jsonl")
    if skills_cache_path:
        cached = {str(row.get("person_id")): row.get("tech_skills", []) for row in read_jsonl(skills_cache_path) if row.get("person_id")}
        skills_rows = [{"person_id": row["person_id"], "tech_skills": cached.get(str(row["person_id"]), row.get("tech_skills", []))} for row in skills_rows]
        skill_map = {row["person_id"]: row["tech_skills"] for row in skills_rows}
        for record in records:
            record["tech_skills"] = skill_map.get(record["id"], record.get("tech_skills", []))
    write_jsonl(ps["person_tech_skills"], skills_rows)
    record_diff = write_record_parquet_with_hashes(ps["summaries_records"], records, ps["summaries_record_hashes"], id_fields=("id", "person_id"))
    stats = {
        "summaries": len(records),
        "person_tech_skills": len(records),
        "career_synthesis": synth_stats,
        "defaulted_numeric_fields": {"summaries": count_defaulted_numeric(result["summaries"], contract)},
    }
    stats["record_diff"] = record_diff
    write_stats(ledger, "build_summary_records", stats)
    return {"summaries": str(ps["summaries_records"])}, stats


def step_summary_embeddings(ledger: dict[str, Any], ps: dict[str, Path]) -> tuple[dict[str, str], dict[str, Any]]:
    result = _run_embedding_stage(
        ledger,
        ps["summary_internal"],
        ps["summary_embeddings"],
        ps["summary_internal"].parent / "embedding_checkpoints",
        "person_id",
        "text",
        "person_id,base_id,text",
        input_embeddings=_cache_path(ledger, "summary_input_embeddings", "unified/summary_embeddings.parquet"),
        input_id_field="person_id",
        input_embedding_field="embedding",
        input_text_field="text",
    )
    if result.get("status") == "partial":
        stats = _embedding_stats(result, ledger)
        write_stats(ledger, "embed_summaries", stats)
        raise PipelinePartial("embed_summaries", {"summary_embeddings_checkpoint": str(ps["summary_internal"].parent / "embedding_checkpoints/checkpoint.json")}, stats)
    _rewrite_embedding_parquet(
        ps["summary_embeddings"],
        '"person_id", "text", CAST("embedding" AS FLOAT[]) AS "embedding"',
    )
    embeddings = _load_by_id(ps["summary_embeddings"], "person_id")
    text_by_person = {str(row.get("person_id")): str(row.get("text") or "") for row in read_jsonl(ps["summary_internal"]) if row.get("person_id")}
    rows = []
    for row in _iter_rows(ps["summaries_records"]):
        pid = str(row.get("id"))
        text = text_by_person.get(pid, "")
        row["summary"] = text
        row["summary_tokens"] = _word_tokenize(text)
        emb = embeddings.get(pid, {}).get("embedding")
        if emb:
            row["vector"] = emb
        rows.append(row)
    record_diff = write_record_parquet_with_hashes(ps["summaries_records"], rows, ps["summaries_record_hashes"], id_fields=("id", "person_id"))
    stats = _embedding_stats(result, ledger)
    stats["record_diff"] = record_diff
    write_stats(ledger, "embed_summaries", stats)
    return {"summary_embeddings": str(ps["summary_embeddings"]), "person_tech_skills": str(ps["person_tech_skills"]), "summaries": str(ps["summaries_records"])}, stats


def step_vectors(ledger: dict[str, Any], ps: dict[str, Path]) -> tuple[dict[str, str], dict[str, Any]]:
    """Compatibility aggregate vector checkpoint after per-surface embedding stages."""

    def count_vectors(path: Path) -> int:
        return sum(1 for row in _iter_rows(path) if isinstance(row.get("vector"), list) and len(row.get("vector")) == 1536)

    counts = {
        "people": count_vectors(ps["people_records"]),
        "summaries": count_vectors(ps["summaries_records"]),
        "companies": count_vectors(ps["companies_records"]),
    }
    checkpoint = {
        "status": "completed",
        "stage": "build_vectors",
        "provider": ledger.get("embedding_provider") or "openai",
        "dimension": 1536,
        "checkpoint_every": int(ledger.get("checkpoint_every") or 1000),
        "counts": counts,
        "sources": {
            "people": str(ps["roles_embeddings"]),
            "summaries": str(ps["summary_embeddings"]),
            "companies": str(ps["company_embeddings"]),
        },
    }
    write_json(ps["vector_checkpoint"], checkpoint)
    stats = {"status": "completed", "checkpointed": True, "provider": ledger.get("embedding_provider") or "openai", "dimension": 1536, "counts": counts, "checkpoint": str(ps["vector_checkpoint"])}
    write_stats(ledger, "build_vectors", stats)
    return {"vector_checkpoint": str(ps["vector_checkpoint"])}, stats


def _allow_vector_only_validation(result: dict[str, Any]) -> dict[str, Any]:
    """Allow vector-backed local records even when checked-in TP contracts lag.

    Some local contracts in older commits do not declare vector metadata yet.
    The processing pipeline still needs to emit vector-backed records, so only
    suppress validation failures whose sole issue is an extra `vector` field.
    """

    errors = result.get("errors") or []
    if not errors:
        return result
    filtered = []
    for error in errors:
        extra = set(error.get("extra") or [])
        other = {key: value for key, value in error.items() if key not in {"line", "ok", "missing", "extra", "errors"}}
        nested_errors = error.get("errors") or []
        missing = error.get("missing") or []
        if extra == {"vector"} and not missing and not nested_errors and not other:
            continue
        filtered.append(error)
    if len(filtered) != len(errors):
        result = dict(result)
        result["errors"] = filtered
        result["ok"] = not filtered
        result["vector_extra_allowed"] = True
    return result


def _validate_record_artifact(path: Path, contract_path: str) -> dict[str, Any]:
    contract = load_search_contract(contract_path)
    errors: list[dict[str, Any]] = []
    count = 0
    for count, row in enumerate(_iter_rows(path), start=1):
        result = validate_record(row, contract)
        if not result["ok"]:
            errors.append({"line": count, **result})
    return {"ok": not errors, "path": str(path), "row_count": count, "errors": errors}


def step_validate(ledger: dict[str, Any], ps: dict[str, Path]) -> tuple[dict[str, str], dict[str, Any]]:
    validation = {}
    for name, path, contract in [
        ("people", ps["people_records"], "turbopuffer/people.namespace.json"),
        ("companies", ps["companies_records"], "turbopuffer/companies.namespace.json"),
        ("schools", ps["schools_records"], "turbopuffer/schools.namespace.json"),
        ("education", ps["education_records"], "turbopuffer/education.namespace.json"),
        ("summaries", ps["summaries_records"], "turbopuffer/summaries.namespace.json"),
    ]:
        validation[name] = _allow_vector_only_validation(_validate_record_artifact(path, contract))
    validation["locations"] = {"internal_only": True, "path": str(ps["locations_corpus"])}
    write_stats(ledger, "validate_contracts", validation)
    return {}, {"validation": validation}


STEP_FUNCTIONS = {
    "flatten_people": step_flatten,
    "build_roles": step_roles,
    "embed_role_positions": step_role_embeddings,
    "build_company_corpus": step_company,
    "detect_ceo_founders": step_detect_ceo_founders,
    "infer_ages": step_infer_ages,
    "embed_companies": step_company_embeddings,
    "build_education_corpus": step_education,
    "build_location_corpus": step_location,
    "build_people_records": step_people,
    "build_unified_profiles": step_profiles,
    "build_summary_records": step_summary,
    "embed_summaries": step_summary_embeddings,
    "build_vectors": step_vectors,
    "validate_contracts": step_validate,
}


def commit_processed_person_hashes(ledger: dict[str, Any], ps: dict[str, Path]) -> dict[str, Any]:
    """Persist processed-person hashes only after downstream sinks complete.

    ``person_hashes.json`` is the authoritative dry-run skip sidecar. Writing it
    from flatten would be unsafe because a crash after flatten but before
    summaries/records/DuckDB are rebuilt could make stale sink outputs look
    current. This function is called only at the end of execute(), after all
    processing steps finished successfully.
    """

    rows = read_jsonl(ps["flattened"])
    hashes = {primary_person_key(row): compute_record_hash(row) for row in rows if primary_person_key(row)}
    return {"people": len(rows), "hashes": len(hashes), "hashes_written": save_hashes(hashes, ps["person_hashes"]), "path": str(ps["person_hashes"])}


def pipeline_worker_count() -> int:
    available = os.cpu_count() or DEFAULT_PIPELINE_WORKERS
    return max(1, min(DEFAULT_PIPELINE_WORKERS, available, len(STEPS)))


def _run_step_worker(
    step: str,
    ledger: dict[str, Any],
    run_root: str,
    provider_divisor: int,
) -> dict[str, Any]:
    worker_ledger = dict(ledger)
    worker_ledger["_parallel_provider_divisor"] = max(1, provider_divisor)
    started_at = now_iso()
    started_perf = time.perf_counter()
    try:
        artifacts, stats = STEP_FUNCTIONS[step](worker_ledger, paths(Path(run_root)))
    except PipelinePartial as partial:
        return {
            "status": "partial",
            "step": partial.step_id,
            "artifacts": partial.artifacts,
            "stats": add_timing_stats(partial.stats, started_at=started_at, started_perf=started_perf),
        }
    return {
        "status": "completed",
        "step": step,
        "artifacts": artifacts,
        "stats": add_timing_stats(stats, started_at=started_at, started_perf=started_perf),
    }


def _prepare_ledger(ledger_path: Path) -> tuple[dict[str, Any], dict[str, Path]]:
    ledger = load_ledger(ledger_path)
    existing_steps = {str(item.get("id")) for item in ledger.get("steps", [])}
    for step in STEPS:
        if step not in existing_steps:
            ledger.setdefault("steps", []).append({"id": step, "status": "pending"})
    return ledger, paths(Path(ledger["run_dir"]))


def _execute_serial(ledger_path: Path, ledger: dict[str, Any], ps: dict[str, Path]) -> dict[str, Any]:
    for step in STEPS:
        current = next(item for item in ledger["steps"] if item["id"] == step)
        if current.get("status") == "completed":
            continue
        step_started_at = now_iso()
        step_started_perf = time.perf_counter()
        current.update({"status": "running", "started_at": step_started_at, "updated_at": step_started_at})
        ledger["status"] = "running"
        save_ledger(ledger_path, ledger)
        print(f"[build-processing] start {step}", file=sys.stderr, flush=True)
        try:
            artifacts, stats = STEP_FUNCTIONS[step](ledger, ps)
        except PipelinePartial as partial:
            partial.stats = add_timing_stats(partial.stats, started_at=step_started_at, started_perf=step_started_perf)
            ledger = mark_step(ledger_path, ledger, partial.step_id, "partial", artifacts=partial.artifacts, stats=partial.stats)
            ledger["status"] = "partial"
            ledger["timings"] = ledger_timing_summary(ledger)
            save_ledger(ledger_path, ledger)
            print(f"[build-processing] partial {partial.step_id} in {partial.stats['timing']['duration_seconds']:.3f}s", file=sys.stderr, flush=True)
            return ledger
        stats = add_timing_stats(stats, started_at=step_started_at, started_perf=step_started_perf)
        ledger = mark_step(ledger_path, ledger, step, "completed", artifacts=artifacts, stats=stats)
        ledger["timings"] = ledger_timing_summary(ledger)
        save_ledger(ledger_path, ledger)
        print(f"[build-processing] completed {step} in {stats['timing']['duration_seconds']:.3f}s", file=sys.stderr, flush=True)
    ledger["processed_person_hashes"] = commit_processed_person_hashes(ledger, ps)
    ledger["status"] = "completed"
    ledger["timings"] = ledger_timing_summary(ledger)
    save_ledger(ledger_path, ledger)
    return ledger


def _execute_parallel(
    ledger_path: Path,
    ledger: dict[str, Any],
    ps: dict[str, Path],
    *,
    max_workers: int,
    executor_factory: Callable[..., concurrent.futures.Executor],
) -> dict[str, Any]:
    active_steps = set(STEPS)
    dependencies = {
        step: {dependency for dependency in STEP_DEPENDENCIES.get(step, ()) if dependency in active_steps}
        for step in STEPS
    }
    completed = {
        str(item.get("id"))
        for item in ledger.get("steps", [])
        if item.get("status") == "completed"
    }
    pending = {step for step in STEPS if step not in completed}
    running: dict[concurrent.futures.Future, str] = {}
    failure: BaseException | None = None
    partial_seen = False
    order = {step: index for index, step in enumerate(STEPS)}
    executor = executor_factory(max_workers=max_workers)
    print(f"[build-processing] parallel workers={max_workers}", file=sys.stderr, flush=True)
    try:
        while pending or running:
            if failure is None and not partial_seen:
                ready = sorted(
                    (step for step in pending if dependencies[step].issubset(completed)),
                    key=order.__getitem__,
                )
                for step in ready[: max(0, max_workers - len(running))]:
                    current = next(item for item in ledger["steps"] if item["id"] == step)
                    started_at = now_iso()
                    current.update({"status": "running", "started_at": started_at, "updated_at": started_at})
                    ledger["status"] = "running"
                    pending.remove(step)
                    print(f"[build-processing] start {step}", file=sys.stderr, flush=True)
                    future = executor.submit(
                        _run_step_worker,
                        step,
                        ledger,
                        str(ps["ledger"].parent),
                        max_workers,
                    )
                    running[future] = step
                if ready:
                    save_ledger(ledger_path, ledger)

            if not running:
                if failure is not None or partial_seen:
                    break
                if pending:
                    blocked = {step: sorted(dependencies[step] - completed) for step in sorted(pending, key=order.__getitem__)}
                    raise RuntimeError(f"processing dependency graph is blocked: {blocked}")
                break

            done, _ = concurrent.futures.wait(running, return_when=concurrent.futures.FIRST_COMPLETED)
            finished: list[tuple[str, dict[str, Any] | None, BaseException | None]] = []
            for future in done:
                step = running.pop(future)
                try:
                    finished.append((step, future.result(), None))
                except BaseException as exc:
                    finished.append((step, None, exc))

            for step, result, error in sorted(finished, key=lambda item: order[item[0]]):
                if error is not None:
                    if failure is None:
                        failure = error
                    continue
                assert result is not None
                result_step = str(result["step"])
                stats = result["stats"]
                if result["status"] == "partial":
                    ledger = mark_step(
                        ledger_path,
                        ledger,
                        result_step,
                        "partial",
                        artifacts=result["artifacts"],
                        stats=stats,
                    )
                    ledger["status"] = "partial"
                    partial_seen = True
                    print(
                        f"[build-processing] partial {result_step} in {stats['timing']['duration_seconds']:.3f}s",
                        file=sys.stderr,
                        flush=True,
                    )
                else:
                    ledger = mark_step(
                        ledger_path,
                        ledger,
                        result_step,
                        "completed",
                        artifacts=result["artifacts"],
                        stats=stats,
                    )
                    completed.add(result_step)
                    print(
                        f"[build-processing] completed {result_step} in {stats['timing']['duration_seconds']:.3f}s",
                        file=sys.stderr,
                        flush=True,
                    )
                ledger["timings"] = ledger_timing_summary(ledger)
                save_ledger(ledger_path, ledger)
    finally:
        executor.shutdown(wait=True, cancel_futures=True)

    if failure is not None:
        raise failure
    if partial_seen:
        ledger["status"] = "partial"
        ledger["timings"] = ledger_timing_summary(ledger)
        save_ledger(ledger_path, ledger)
        return ledger

    ledger["processed_person_hashes"] = commit_processed_person_hashes(ledger, ps)
    ledger["status"] = "completed"
    ledger["timings"] = ledger_timing_summary(ledger)
    save_ledger(ledger_path, ledger)
    return ledger


def execute(
    ledger_path: Path,
    *,
    executor_factory: Callable[..., concurrent.futures.Executor] | None = None,
    max_workers: int | None = None,
) -> dict[str, Any]:
    ledger, ps = _prepare_ledger(ledger_path)
    workers = max_workers if max_workers is not None else pipeline_worker_count()
    workers = max(1, min(workers, len(STEPS)))
    if any(step not in STEP_DEPENDENCIES for step in STEPS):
        return _execute_serial(ledger_path, ledger, ps)
    return _execute_parallel(
        ledger_path,
        ledger,
        ps,
        max_workers=workers,
        executor_factory=executor_factory or concurrent.futures.ProcessPoolExecutor,
    )


def reset_processing_checkpoints(rd: Path) -> None:
    """Clear resumable bookkeeping while preserving reusable stage outputs."""

    for path in [
        rd / "roles/checkpoint.json",
        rd / "roles/manifest.json",
        rd / "roles/chunks",
        rd / "roles/embedding_checkpoints",
        rd / "company/enrichment_checkpoints",
        rd / "company/embedding_checkpoints",
        rd / "summaries/embedding_checkpoints",
        rd / "manifest.json",
        rd / "vectors/checkpoint.json",
    ]:
        if path.is_dir():
            shutil.rmtree(path)
        elif path.exists():
            path.unlink()


def _arg_artifact(args: argparse.Namespace, attr: str, relative: str) -> str | None:
    value = getattr(args, attr, None)
    if value:
        return str(value)
    cache_dir = getattr(args, "aleph_cache_dir", None)
    if cache_dir:
        candidate = Path(str(cache_dir)) / relative
        if candidate.exists():
            return str(candidate)
    output_dir = getattr(args, "output_dir", None)
    if output_dir:
        candidate = Path(str(output_dir)) / relative
        if candidate.exists():
            return str(candidate)
    return None


def estimate_run(args: argparse.Namespace) -> dict[str, Any]:
    input_path = Path(args.input)
    if not input_path.exists():
        raise SystemExit(f"missing input: {input_path}")
    all_people = flatten_people(input_path)
    processed_ids = _processed_person_ids_with_current_hashes(Path(args.output_dir), all_people)
    people = [person for person in all_people if not _person_id(person) or _person_id(person) not in processed_ids]
    selection = {
        "mode": "fixed_output_incremental",
        "input_people": len(all_people),
        "processed_people": len(all_people) - len(people),
        "pending_people": len(people),
        "selected_people": len(people),
    }
    role_hashes: set[str] = set()
    missing_title_hashes = 0
    for person in people:
        for exp in person.get("work_experiences") or []:
            if not isinstance(exp, dict):
                continue
            th = str(exp.get("title_hash") or person.get("title_hash") or "").strip()
            title = str(exp.get("title") or exp.get("position_title") or exp.get("role") or "").strip()
            if th:
                role_hashes.add(th)
            elif title:
                missing_title_hashes += 1
    companies = build_company_corpus(people, getattr(args, "default_operator_id", None))
    checkpoint_every = max(1, int(getattr(args, "checkpoint_every", 1000) or 1000))
    role_input = _arg_artifact(args, "role_input_classifications", "unified/roles/roles_with_dense_text_remapped.jsonl")
    company_input = _arg_artifact(args, "company_input_classifications", "company/companies_corpus_v3.jsonl")
    cost_estimate = estimate_costs(args, people, companies)
    stages = cost_estimate.get("stages", {}) if isinstance(cost_estimate.get("stages"), dict) else {}
    return {
        "status": "dry_run" if getattr(args, "dry_run", False) else "estimate",
        "stage": "build_processing_pipeline",
        "input": str(input_path),
        "run_dir": str(run_dir(Path(args.output_dir))),
        "counts": {
            "people": len(people),
            "total_people": len(all_people),
            "processed_people": len(all_people) - len(people),
            "pending_people": len(people),
            "unique_roles": len(role_hashes),
            "companies": len(companies),
            "summaries": len(people),
            "checkpoint_every": checkpoint_every,
            "role_chunks": (len(role_hashes) + checkpoint_every - 1) // checkpoint_every,
            "positions_missing_upstream_title_hash": missing_title_hashes,
            "company_chunks": (len(companies) + checkpoint_every - 1) // checkpoint_every,
            "summary_embedding_chunks": (len(people) + checkpoint_every - 1) // checkpoint_every,
        },
        "selection": selection,
        "providers": {
            "roles": stages.get("role_enrichment", {}).get("provider") or ("precomputed_artifact" if role_input else getattr(args, "role_provider", "openai")),
            "embeddings": getattr(args, "embedding_provider", "openai"),
            "companies": stages.get("company_enrichment", {}).get("provider") or ("precomputed_artifact" if company_input else getattr(args, "company_provider", "openai")),
        },
        "openai_usage_tier": openai_usage_tier_profile(getattr(args, "openai_usage_tier", None)),
        "estimated_paid_calls": {
            "role_enrichment": int(stages.get("role_enrichment", {}).get("calls", 0) or 0),
            "role_embeddings": int(stages.get("role_embeddings", {}).get("calls", 0) or 0),
            "company_enrichment": int(stages.get("company_enrichment", {}).get("calls", 0) or 0),
            "company_embeddings": int(stages.get("company_embeddings", {}).get("calls", 0) or 0),
            "career_synthesis": int(stages.get("career_synthesis", {}).get("calls", 0) or 0),
            "summary_embeddings": int(stages.get("summary_embeddings", {}).get("calls", 0) or 0),
        },
        "estimated_cost_usd": cost_estimate.get("total_estimated_usd"),
        "estimated_costs": cost_estimate,
        "paid_calls_made": 0,
        "writes_made": 0,
        "will_write_artifacts": False,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd")
    plan = sub.add_parser("plan")
    plan.add_argument("--input", required=True)
    plan.add_argument("--output-dir", required=True)
    run = sub.add_parser("run")
    run.add_argument("--input", required=True)
    run.add_argument("--output-dir", required=True)
    run.add_argument("--default-operator-id", default=None)
    run.add_argument("--checkpoint-every", type=int, default=1000)
    run.add_argument("--openai-usage-tier", default=None, help="Powerpacks OpenAI throughput profile; defaults to POWERPACKS_OPENAI_USAGE_TIER or Tier 5; actual OpenAI limits are org/model-specific")
    run.add_argument("--role-provider", choices=["openai", "tlm"], default="openai")
    run.add_argument("--allow-paid-role-provider", action="store_true")
    run.add_argument("--role-openai-api-key")
    run.add_argument("--role-openai-base-url")
    run.add_argument("--role-openai-model")
    run.add_argument("--embedding-provider", choices=["openai"], default="openai")
    run.add_argument("--allow-paid-embeddings", action="store_true")
    run.add_argument("--embedding-openai-api-key")
    run.add_argument("--embedding-openai-base-url")
    run.add_argument("--embedding-openai-model")
    run.add_argument("--company-provider", choices=["artifact", "openai", "llm"], default="openai")
    run.add_argument("--allow-paid-company-provider", action="store_true")
    run.add_argument("--company-artifact-missing-policy", choices=["error", "skip"], default="error")
    run.add_argument("--skip-unresolved-companies", action="store_true",
                     help="skip LLM enrichment for companies with no LinkedIn slug that also miss the corpus (freetext employer strings, no handle to enrich)")
    run.add_argument("--company-openai-model", default=None)
    run.add_argument("--company-openai-api-key")
    run.add_argument("--company-openai-base-url")
    run.add_argument("--aleph-cache-dir", help="Local Aleph pipeline_output directory for precomputed Aleph artifacts")
    run.add_argument("--role-input-classifications")
    run.add_argument("--role-input-embeddings")
    run.add_argument("--career-syntheses-input")
    run.add_argument("--summary-input-embeddings")
    run.add_argument("--person-tech-skills-input")
    run.add_argument("--company-input-classifications")
    run.add_argument("--company-input-embeddings")
    run.add_argument("--dry-run", action="store_true", help="Validate/count/estimate only; no provider calls and no artifact writes")
    cont = sub.add_parser("continue")
    cont.add_argument("--ledger", required=True)
    status = sub.add_parser("status")
    status.add_argument("--ledger", required=True)
    return parser


def main() -> None:
    load_dotenv(ROOT / ".env", override=False)
    args = build_parser().parse_args()
    if args.cmd == "plan":
        rd = run_dir(Path(args.output_dir))
        ps = paths(rd)
        emit_json(
            {
                "run_dir": str(rd),
                "artifacts": {key: str(value) for key, value in ps.items()},
                "steps": STEPS,
                "dvc_scope_matrix": "real OpenAI/precomputed artifact stages only; no fake provider modes",
                "disabled_without_flags": ["remote writes", "network calls", "LLM spend", "paid embeddings"],
            }
        )
        return
    if args.cmd == "run":
        rd = run_dir(Path(args.output_dir))
        ledger_path = paths(rd)["ledger"]
        if args.dry_run:
            emit_json(estimate_run(args))
            return
        previous_ledger: dict[str, Any] | None = None
        if rd.exists():
            if paths(rd)["ledger"].exists():
                ledger = load_ledger(paths(rd)["ledger"])
                if ledger.get("status") in {"pending", "running", "partial"}:
                    ledger = execute(paths(rd)["ledger"])
                    emit_json({"status": ledger["status"], "run_dir": ledger["run_dir"], "counts": {step["id"]: step.get("stats", {}) for step in ledger.get("steps", [])}})
                    return
                previous_ledger = ledger
                reset_processing_checkpoints(rd)
            else:
                reset_processing_checkpoints(rd)
        rd.mkdir(parents=True, exist_ok=True)
        ledger = default_ledger(
            Path(args.input),
            rd,
            args.default_operator_id,
            checkpoint_every=args.checkpoint_every,
            role_provider=args.role_provider,
            allow_paid_role_provider=args.allow_paid_role_provider,
            role_openai_api_key=args.role_openai_api_key,
            role_openai_base_url=args.role_openai_base_url,
            role_openai_model=args.role_openai_model,
            embedding_provider=args.embedding_provider,
            allow_paid_embeddings=args.allow_paid_embeddings,
            embedding_openai_api_key=args.embedding_openai_api_key,
            embedding_openai_base_url=args.embedding_openai_base_url,
            embedding_openai_model=args.embedding_openai_model,
            company_provider=args.company_provider,
            allow_paid_company_provider=args.allow_paid_company_provider,
            company_artifact_missing_policy=args.company_artifact_missing_policy,
            skip_unresolved_companies=getattr(args, "skip_unresolved_companies", False),
            company_openai_model=args.company_openai_model,
            company_openai_api_key=args.company_openai_api_key,
            company_openai_base_url=args.company_openai_base_url,
            aleph_cache_dir=args.aleph_cache_dir,
            role_input_classifications=args.role_input_classifications,
            role_input_embeddings=args.role_input_embeddings,
            career_syntheses_input=args.career_syntheses_input,
            summary_input_embeddings=args.summary_input_embeddings,
            person_tech_skills_input=args.person_tech_skills_input,
            company_input_classifications=args.company_input_classifications,
            company_input_embeddings=args.company_input_embeddings,
            openai_usage_tier=args.openai_usage_tier,
        )
        ledger["sync_mode"] = "fixed_outputs_incremental_diff"
        if previous_ledger:
            ledger["previous_ledger"] = {
                "status": previous_ledger.get("status"),
                "completed_at": previous_ledger.get("updated_at") or previous_ledger.get("completed_at"),
                "artifact_check": check_artifact_paths(previous_ledger),
            }
        restored_stage_artifacts = restore_stage_artifacts_from_records(rd)
        if restored_stage_artifacts:
            ledger["restored_stage_artifacts"] = restored_stage_artifacts
        ledger_path = paths(rd)["ledger"]
        save_ledger(ledger_path, ledger)
        ledger = execute(ledger_path)
        emit_json({"status": ledger["status"], "run_dir": str(rd), "counts": {step["id"]: step.get("stats", {}) for step in ledger["steps"]}})
        return
    if args.cmd == "continue":
        ledger = execute(Path(args.ledger))
        emit_json({"status": ledger["status"], "run_dir": ledger["run_dir"]})
        return
    if args.cmd == "status":
        emit_json(load_ledger(args.ledger))
        return
    build_parser().error("subcommand required")


if __name__ == "__main__":
    main()
