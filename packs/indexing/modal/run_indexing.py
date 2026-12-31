#!/usr/bin/env python3
"""In-sandbox orchestrator: seed -> pipeline -> duckdb -> persist -> status -> cache merge.

Runs as the Modal sandbox entrypoint so the whole processing run completes
server-side even if the dispatching laptop disconnects. Progress and the final
outcome land on the volume as <run-vol>/status.json; artifacts the local
machine consumes (local-search.duckdb, manifest.json) are persisted alongside.

Multi-operator volume layout: inputs and runs are per-operator
(operators/<operator-id>/...), while the enrichment caches under /data/cache
are shared by every operator. Cache keys are content-derived (title_hash,
company name, person_id from the linkedin slug), so rows are operator-agnostic
and overlap across networks means free cache hits. After a successful run the
caches are refreshed by KEY-UNION merge - never overwrite - because a run's
output only contains rows for that operator's network and a plain copy would
drop other operators' cached rows.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path("/repo")
sys.path.insert(0, str(REPO))

from packs.indexing.lib.people import index_fingerprint  # noqa: E402
from packs.indexing.modal.refresh_profiles import refresh_people_csv_profiles  # noqa: E402
from packs.indexing.modal.sandbox_common import (  # noqa: E402
    APP_COMMIT_BARRIER_ENV,
    READY_STATUS_NAME,
    copy_atomic_with_digest,
    merge_cache_file,
    now_iso,
    sync_volume,
    write_status,
)
from packs.ingestion.primitives.enrich.profile_cache import (  # noqa: E402
    DEFAULT_PROFILE_CACHE_MAX_AGE_DAYS,
)
from packs.indexing.primitives.build_processing_pipeline.build_processing_pipeline import STEPS  # noqa: E402
from packs.indexing.primitives.enrich_companies_checkpointed.rapidapi_company import DEFAULT_COMPANY_MAX_RPM  # noqa: E402

_STEP_START = re.compile(r"^\[build-processing\] start (\S+)")
_STEP_DONE = re.compile(r"^\[build-processing\] completed (\S+)")
_COMPANIES = re.compile(r"^\[enrich-companies\] fetched (\d+)/(\d+) company profiles\s*$")
_COMPANY_FETCH = re.compile(r"^\[enrich-companies\] fetching (\d+) company profiles at ([\d.]+) rpm")
# Seconds each phase takes, measured on 378 (Arthur) and 1,071 (Patrick) people, 2026-10-29/30.
# The company fetch is misses / rpm; cache merging happens after the index is ready.
PHASE_SECONDS = {"estimate": 60, "steps": 180, "duckdb": 30, "persist": 30}
PHASES = ("estimate", "pipeline", "duckdb", "persist")


def seconds_left(phase: str, *, company_seconds: float = 0.0, steps_done: int = 0) -> float:
    """The time to the end of the build from `phase`: what is left of this phase plus every phase
    after it. One number for the row that only falls."""
    cost = {"estimate": PHASE_SECONDS["estimate"],
            "pipeline": company_seconds + PHASE_SECONDS["steps"] * (len(STEPS) - steps_done) / len(STEPS),
            "duckdb": PHASE_SECONDS["duckdb"], "persist": PHASE_SECONDS["persist"]}
    return sum(cost[name] for name in PHASES[PHASES.index(phase):])


def progress_line(line: str, steps_done: int,
                  company_rpm: float = DEFAULT_COMPANY_MAX_RPM) -> tuple[str, int, int, float] | None:
    """What a pipeline log line says: (code, done, total, company_seconds), or None. A step's start
    is `step.<name>` with the steps done so far; the company fetch, the long one, is `companies`
    with its own count and the seconds its misses still need at the paced rpm (zero rpm: pacing
    is off). The laptop turns the code into words (status_prose.py)."""
    if match := _STEP_START.match(line):
        return f"step.{match.group(1)}", steps_done, len(STEPS), 0.0
    if match := _COMPANY_FETCH.match(line):
        done, total = 0, int(match.group(1))
        company_rpm = float(match.group(2))
    elif match := _COMPANIES.match(line):
        done, total = int(match.group(1)), int(match.group(2))
    else:
        return None
    company_seconds = (total - done) / company_rpm * 60 if company_rpm else 0.0
    return "companies", done, total, company_seconds


PIPELINE = REPO / "packs/indexing/primitives/build_processing_pipeline/build_processing_pipeline.py"
DUCKDB_SHIM = REPO / "scripts/build-local-duckdb-shim.py"
BENCH = REPO / "packs/indexing/modal/bench_wrapper.py"

# cache-relative path -> key fields (first non-empty wins) used for union merge
CACHE_KEYS = {
    "artifacts/roles_with_dense_text.jsonl": ("title_hash",),
    "artifacts/roles_with_embeddings.parquet": ("title_hash",),
    "artifacts/companies_corpus_v3.jsonl": ("company_urn", "company_name"),
    "artifacts/company_embeddings_v3.parquet": ("company_urn", "company_name"),
    "artifacts/career_syntheses.jsonl": ("person_id", "id", "hash"),
    "artifacts/summary_embeddings.parquet": ("person_id",),
    "artifacts/person_tech_skills.jsonl": ("person_id",),
    "seeds/founder_enrichment.jsonl": ("position_id",),
    "seeds/inferred_ages.jsonl": ("person_id",),
}
# work-output path that feeds each cache file after a run
WORK_TO_CACHE = {
    "roles/roles_with_dense_text.jsonl": "artifacts/roles_with_dense_text.jsonl",
    "roles/roles_with_embeddings.parquet": "artifacts/roles_with_embeddings.parquet",
    "company/companies_corpus_v3.jsonl": "artifacts/companies_corpus_v3.jsonl",
    "company/company_embeddings_v3.parquet": "artifacts/company_embeddings_v3.parquet",
    "summaries/career_syntheses.jsonl": "artifacts/career_syntheses.jsonl",
    "unified/summary_embeddings.parquet": "artifacts/summary_embeddings.parquet",
    "unified/person_tech_skills.jsonl": "artifacts/person_tech_skills.jsonl",
    "unified/roles/founder_enrichment.jsonl": "seeds/founder_enrichment.jsonl",
    "unified/inferred_ages.jsonl": "seeds/inferred_ages.jsonl",
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--people-csv", required=True)
    ap.add_argument("--cache-root", required=True)
    ap.add_argument("--run-vol", required=True)
    ap.add_argument("--operator-id", required=True)
    ap.add_argument("--compute-threads", type=int, default=16)
    ap.add_argument("--persist-artifacts", action="store_true")
    ap.add_argument("--no-refresh-cache", action="store_true")
    ap.add_argument("--no-refresh-profiles", action="store_true",
                    help="skip refreshing stale (>max-age) LinkedIn profiles from the shared cache/gateway before indexing")
    ap.add_argument("--profile-cache-max-age-days", type=float, default=DEFAULT_PROFILE_CACHE_MAX_AGE_DAYS,
                    help="max age in days for cached LinkedIn profiles before re-checking proxy.powerset.dev")
    ap.add_argument("--enrich", action="store_true",
                    help="allow paid OpenAI calls for cache misses (requires OPENAI_API_KEY in the sandbox)")
    ap.add_argument("--no-skip-unresolved-companies", action="store_true",
                    help="opt out of the default: by default we skip LLM enrichment for companies with no LinkedIn slug that also miss the corpus (freetext employer strings, no handle to enrich)")
    ap.add_argument("--max-usd", type=float, default=25.0,
                    help="abort before the paid run if the dry-run estimate exceeds this")
    args = ap.parse_args()

    cache_root = Path(args.cache_root)
    run_vol = Path(args.run_vol)
    work = Path("/tmp/run/search-index")
    # Shared RapidAPI company-details cache: read by company enrichment as LLM
    # context for new companies (teammates seed it with
    # `modal volume put <vol> .powerpacks/rapidapi-company-cache cache/rapidapi-company-cache`).
    os.environ.setdefault("POWERPACKS_RAPIDAPI_COMPANY_CACHE", str(cache_root / "rapidapi-company-cache"))
    # Measured (jake-150 run): flex-tier gpt-5.1/5.2 calls are queued
    # server-side for minutes regardless of client concurrency — 487 role
    # calls took 20 min at 256-way. Onboarding is interactive, so pay
    # standard tier (~2x tokens, seconds per call); flex stays the library
    # default for non-urgent bulk jobs. The 300s timeout covers the standard
    # tail; a 256-way sweep showed the sandbox handles that concurrency fine.
    os.environ.setdefault("POWERPACKS_OPENAI_SERVICE_TIER", "default")
    os.environ.setdefault("POWERPACKS_OPENAI_CONCURRENCY", "256")
    os.environ.setdefault("POWERPACKS_OPENAI_TIMEOUT_SECONDS", "300")
    os.environ.setdefault("POWERPACKS_ROLE_BATCH_SIZE", "40")
    # The duckdb shim defaults to a 2GB memory_limit; DuckDB also misdetects the
    # container's RAM, so a full-network build OOMs at ~1.8GB. The indexing
    # sandbox has 16GB, so lift the limit (leaving headroom for python + OS).
    os.environ.setdefault("POWERPACKS_DUCKDB_MEMORY_LIMIT", "12GB")
    os.environ.setdefault("POWERPACKS_DUCKDB_THREADS", str(max(1, args.compute_threads)))
    os.environ.setdefault("POWERPACKS_CACHE_THREADS", "8")
    people_csv_path = Path(args.people_csv)
    input_fp = index_fingerprint(people_csv_path) if people_csv_path.is_file() else ""
    status = {"status": "running", "phase": "seed", "started_at": now_iso()}
    if input_fp:
        status["input_fingerprint"] = input_fp
    write_status(run_vol, status | {"code": "seed", "left_seconds": seconds_left("estimate")})

    (work / "unified/roles").mkdir(parents=True, exist_ok=True)
    effective_people_csv = str(people_csv_path)
    if (
        not args.no_refresh_profiles
        and args.profile_cache_max_age_days > 0
        and people_csv_path.is_file()
        and os.environ.get("POWERSET_API_KEY")
    ):
        refreshed_csv = work / "people.refreshed.csv"
        refresh_stats = refresh_people_csv_profiles(
            people_csv_path,
            refreshed_csv,
            cache_root / "profile_cache_v2",
            max_age_days=args.profile_cache_max_age_days,
        )
        print(f"[run-in-sandbox] profile refresh: {json.dumps(refresh_stats)}", flush=True)
        (run_vol / "profile-refresh-stats.json").write_text(json.dumps(refresh_stats, indent=2))
        if refreshed_csv.is_file():
            effective_people_csv = str(refreshed_csv)

    seed_map = {
        "seeds/founder_enrichment.jsonl": "unified/roles/founder_enrichment.jsonl",
        "seeds/inferred_ages.jsonl": "unified/inferred_ages.jsonl",
    }
    for rel_src, rel_dest in seed_map.items():
        src = cache_root / rel_src
        if src.exists():
            shutil.copyfile(src, work / rel_dest)

    artifacts = cache_root / "artifacts"
    pipeline_cmd = [
        sys.executable, str(BENCH), str(run_vol / "bench-pipeline.json"),
        sys.executable, str(PIPELINE), "run",
        "--input", effective_people_csv,
        "--output-dir", str(work),
        "--default-operator-id", args.operator_id,
        "--role-input-classifications", str(artifacts / "roles_with_dense_text.jsonl"),
        "--role-input-embeddings", str(artifacts / "roles_with_embeddings.parquet"),
        "--company-input-classifications", str(artifacts / "companies_corpus_v3.jsonl"),
        "--company-input-embeddings", str(artifacts / "company_embeddings_v3.parquet"),
        "--career-syntheses-input", str(artifacts / "career_syntheses.jsonl"),
        "--summary-input-embeddings", str(artifacts / "summary_embeddings.parquet"),
        "--person-tech-skills-input", str(artifacts / "person_tech_skills.jsonl"),
    ]
    if not args.no_skip_unresolved_companies:
        # Default: skip freetext companies (no LinkedIn slug, miss the corpus) —
        # there is no handle to enrich them. Applies to both the dry-run estimate
        # (pipeline_cmd[3:] + --dry-run) and the paid run, so the estimate matches
        # what the build does.
        pipeline_cmd.append("--skip-unresolved-companies")
    if args.enrich and args.max_usd <= 0:
        # Uncapped internal mode: skip the dry-run estimate pass entirely (it
        # costs a full extra read of the cache artifacts). The paid run still
        # only pays for cache misses; covered rows replay free.
        pipeline_cmd += [
            "--allow-paid-role-provider",
            "--allow-paid-embeddings",
            "--allow-paid-company-provider",
        ]
    elif args.enrich:
        # Estimate gate: dry-run the same command, persist the estimate, and
        # refuse to spend past --max-usd. The paid run itself still only pays
        # for cache misses; covered rows replay free.
        write_status(run_vol, status | {"phase": "estimate", "code": "estimate", "left_seconds": seconds_left("estimate")})
        dry = subprocess.run(pipeline_cmd[3:] + ["--dry-run"], capture_output=True, text=True)
        estimated_usd = None
        try:
            estimate = json.loads((dry.stdout or "").strip().splitlines()[-1])
            estimated_usd = float(estimate.get("estimated_cost_usd") or 0.0)
            (run_vol / "estimate.json").write_text(json.dumps(estimate, indent=2))
        except (json.JSONDecodeError, IndexError, ValueError):
            pass
        if estimated_usd is None:
            write_status(run_vol, status | {"status": "failed", "code": "failed", "phase": "estimate", "error": "could not parse dry-run estimate", "finished_at": now_iso()})
            print(dry.stdout[-2000:] if dry.stdout else dry.stderr[-2000:], flush=True)
            return 2
        print(f"[run-in-sandbox] enrich estimate: ${estimated_usd:.2f} (cap ${args.max_usd:.2f})", flush=True)
        if estimated_usd > args.max_usd:
            write_status(run_vol, status | {"status": "failed", "code": "failed", "phase": "estimate", "estimated_usd": estimated_usd, "max_usd": args.max_usd, "error": "estimate exceeds --max-usd cap", "finished_at": now_iso()})
            return 2
        pipeline_cmd += [
            "--allow-paid-role-provider",
            "--allow-paid-embeddings",
            "--allow-paid-company-provider",
        ]

    try:
        write_status(run_vol, status | {"phase": "pipeline", "code": "pipeline",
                                       "left_seconds": seconds_left("pipeline")})
        pipeline = subprocess.Popen(pipeline_cmd, stderr=subprocess.PIPE, text=True)
        steps_done = 0
        company_rpm = DEFAULT_COMPANY_MAX_RPM
        company_done = company_total = 0
        assert pipeline.stderr is not None
        for line in pipeline.stderr:
            sys.stderr.write(line)
            if _STEP_DONE.match(line):
                steps_done += 1
            if match := _COMPANY_FETCH.match(line):
                company_done, company_total = 0, int(match.group(1))
                company_rpm = float(match.group(2))
            if match := _COMPANIES.match(line):
                company_done, company_total = int(match.group(1)), int(match.group(2))
            if company_done < company_total and _STEP_START.match(line):
                continue
            if progress := progress_line(line, steps_done, company_rpm):
                code, done, total, company_seconds = progress
                left = seconds_left("pipeline", company_seconds=company_seconds, steps_done=steps_done)
                write_status(run_vol, status | {"phase": "pipeline", "code": code, "done": done,
                                               "total": total, "left_seconds": left})
        pipeline_code = pipeline.wait()
        if pipeline_code != 0:
            write_status(run_vol, status | {"status": "failed", "code": "failed", "phase": "pipeline", "exit_code": pipeline_code, "error": f"the search build stopped (exit {pipeline_code})", "finished_at": now_iso()})
            return pipeline_code

        write_status(run_vol, status | {"phase": "duckdb", "code": "duckdb", "left_seconds": seconds_left("duckdb")})
        # Feed the same people.csv that fed the processing pipeline as the
        # person-profiles source so the shim also builds local_person_profiles
        # (the denormalized contacts table the /contacts UI reads). It is loaded
        # through the same flatten_people path as --input, so no reshaping is
        # needed; LinkedIn-only rows simply carry sparse email/phone.
        duckdb_code = subprocess.run([
            sys.executable, str(BENCH), str(run_vol / "bench-duckdb.json"),
            sys.executable, str(DUCKDB_SHIM),
            "--records-dir", str(work),
            "--output-dir", str(work),
            "--operator-id", args.operator_id,
            "--person-profiles-csv", effective_people_csv,
            "--force",
        ]).returncode
        if duckdb_code != 0:
            write_status(run_vol, status | {"status": "failed", "code": "failed", "phase": "duckdb", "exit_code": duckdb_code, "error": f"the search build stopped (exit {duckdb_code})", "finished_at": now_iso()})
            return duckdb_code

        write_status(run_vol, status | {"phase": "persist", "code": "persist", "left_seconds": seconds_left("persist")})
        keep = ["ledger.json", "manifest.json", "stats", "local-search.duckdb"]
        persisted_artifacts: dict[str, dict[str, int | str]] = {}
        for name in keep:
            src = work / name
            if not src.exists():
                continue
            dest = run_vol / name
            if src.is_dir():
                shutil.copytree(src, dest, dirs_exist_ok=True)
            else:
                persisted_artifacts[name] = copy_atomic_with_digest(src, dest)
        if args.persist_artifacts and (work / "records").exists():
            shutil.copytree(work / "records", run_vol / "records", dirs_exist_ok=True)
        sync_volume(run_vol)

        completed_payload = status | {
            "status": "completed",
            "phase": "done",
            "code": "done",
            "artifacts": persisted_artifacts,
            "finished_at": now_iso(),
        }
        if os.environ.get(APP_COMMIT_BARRIER_ENV) == "1":
            write_status(run_vol, completed_payload, filename=READY_STATUS_NAME)
        else:
            write_status(run_vol, completed_payload)
        print("[run-in-sandbox] completed", flush=True)
        return 0
    finally:
        # Save paid enrichment even when a late pipeline stage, DuckDB, or
        # persistence fails. If enrich_roles_checkpointed wrote chunk files before
        # failing, consolidate them so paid classifications merge into the shared
        # artifact cache instead of being lost.
        if not args.no_refresh_cache:
            roles_dst = work / "roles/roles_with_dense_text.jsonl"
            roles_chunks_dir = work / "roles/chunks"
            if (not roles_dst.exists() or roles_dst.stat().st_size == 0) and roles_chunks_dir.is_dir():
                chunk_files = sorted(roles_chunks_dir.glob("roles.*.jsonl"))
                if chunk_files:
                    roles_dst.parent.mkdir(parents=True, exist_ok=True)
                    with roles_dst.open("wb") as out_handle:
                        for chunk_file in chunk_files:
                            out_handle.write(chunk_file.read_bytes())
                    print(f"[run-in-sandbox] rescued {len(chunk_files)} role chunk(s) into {roles_dst.name}", flush=True)
            for rel_src, rel_cache in WORK_TO_CACHE.items():
                src = work / rel_src
                if not src.exists() or src.stat().st_size == 0:
                    continue
                try:
                    new_count, kept_count = merge_cache_file(
                        src,
                        cache_root / rel_cache,
                        CACHE_KEYS[rel_cache],
                    )
                    print(f"[run-in-sandbox] cache {rel_cache}: {new_count} from run + {kept_count} preserved", flush=True)
                except Exception as exc:
                    print(f"[run-in-sandbox] cache {rel_cache}: skipped ({exc})", flush=True)


if __name__ == "__main__":
    sys.exit(main())
