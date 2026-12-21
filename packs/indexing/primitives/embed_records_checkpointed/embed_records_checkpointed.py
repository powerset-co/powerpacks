#!/usr/bin/env python3
"""Checkpointed OpenAI embedding stage for local indexing.

This primitive has no fake/mock provider. It either:
- performs a dry-run estimate without writing embeddings,
- replays explicitly supplied real embeddings via --input-embeddings, or
- calls OpenAI when --provider openai and --allow-paid are both set.
"""
from __future__ import annotations

import argparse
import array
import asyncio
import hashlib
import json
import math
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402
from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI  # noqa: E402
from packs.indexing.lib.artifact_io import (  # noqa: E402
    iter_artifact_rows,
    merge_parquet_chunks,
    write_parquet_rows,
)
from packs.indexing.lib.io import read_json, read_jsonl, write_json  # noqa: E402
from packs.shared import models  # noqa: E402
from packs.shared.endpoints import openai_base_url  # noqa: E402
from packs.indexing.lib.openai_usage_tiers import env_or_profile_int  # noqa: E402

DEFAULT_DIMENSION = 1536
DEFAULT_COST_PER_1K_TOKENS = 0.00002
DEFAULT_OPENAI_TIMEOUT_SECONDS = 60
DEFAULT_OPENAI_CONCURRENCY = 256
CHECKPOINT_ARTIFACT_FORMAT = "parquet-v1"


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def add_timing(state: dict[str, Any], name: str, seconds: float) -> None:
    timings = state.setdefault("timings", {})
    timings[name] = round(float(timings.get(name, 0.0) or 0.0) + seconds, 3)


def emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True))


def clean(value: Any) -> str:
    return "" if value is None else str(value).strip()


def estimate_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4)


def iter_jsonl(path: Path) -> Iterable[dict[str, Any]]:
    """Stream newline-delimited JSON objects without materializing the file."""
    if not path.exists():
        return
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                yield json.loads(line)


def load_input_embeddings_with_text(
    path: str | None,
    id_field: str,
    embedding_field: str,
    *,
    expected_dimension: int | None = None,
    needed_keys: set[str],
    text_field: str | None = None,
) -> dict[str, tuple[array.array, str | None]]:
    if not path:
        return {}
    input_path = Path(path)
    if not input_path.exists():
        raise SystemExit(f"missing input embeddings: {input_path}")
    if input_path.suffix.lower() != ".parquet":
        raise SystemExit(f"input embeddings must use a .parquet path: {input_path}")
    select_cols = [id_field, embedding_field]
    has_text_col = False
    if text_field:
        import duckdb  # type: ignore

        con = duckdb.connect(":memory:")
        try:
            cols = {str(r[0]) for r in con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [str(input_path)]).fetchall()}
        finally:
            con.close()
        if text_field in cols:
            select_cols.append(text_field)
            has_text_col = True
    out: dict[str, tuple[array.array, str | None]] = {}
    for row in iter_artifact_rows(input_path, select_cols, key_field=id_field, needed_keys=needed_keys):
        rid = clean(row.get(id_field))
        embedding = row.get(embedding_field)
        if rid and isinstance(embedding, list):
            if expected_dimension and len(embedding) != expected_dimension:
                raise SystemExit(
                    f"input embedding dimension mismatch for id={rid}: "
                    f"{len(embedding)} != {expected_dimension}"
                )
            try:
                values = [float(value) for value in embedding]
            except (TypeError, ValueError) as exc:
                raise SystemExit(f"input embedding contains a non-numeric value for id={rid}") from exc
            if not all(math.isfinite(value) for value in values):
                raise SystemExit(f"input embedding contains a non-finite value for id={rid}")
            cached_text = clean(row.get(text_field)) if has_text_col and text_field else None
            out[rid] = (array.array("f", values), cached_text)
    return out


def load_input_embeddings(
    path: str | None,
    id_field: str,
    embedding_field: str,
    *,
    expected_dimension: int | None = None,
    needed_keys: set[str],
) -> dict[str, array.array]:
    loaded = load_input_embeddings_with_text(
        path,
        id_field,
        embedding_field,
        expected_dimension=expected_dimension,
        needed_keys=needed_keys,
    )
    return {rid: vec for rid, (vec, _text) in loaded.items()}


def text_for_record(record: dict[str, Any], fields: list[str]) -> str:
    parts: list[str] = []
    for field in fields:
        value = record.get(field)
        if isinstance(value, list):
            parts.extend(clean(v) for v in value if clean(v))
        elif isinstance(value, dict):
            parts.append(json.dumps(value, sort_keys=True))
        elif clean(value):
            parts.append(clean(value))
    return "\n".join(parts)


def openai_embeddings(
    texts: list[str],
    *,
    api_key: str,
    base_url: str,
    model: str,
    dimension: int = DEFAULT_DIMENSION,
    timeout: int = 60,
    max_retries: int = 5,
) -> list[list[float]]:
    groups = openai_embedding_batches(
        [texts],
        api_key=api_key,
        base_url=base_url,
        model=model,
        dimension=dimension,
        timeout=timeout,
        concurrency=1,
        max_retries=max_retries,
    )
    return groups[0] if groups else []


async def openai_embeddings_one_async(
    client: AsyncOpenAI,
    texts: list[str],
    *,
    model: str,
    dimension: int,
    semaphore: asyncio.Semaphore,
    max_retries: int = 5,
) -> list[list[float]]:
    if not texts:
        return []
    payload: dict[str, Any] = {"model": model, "input": texts}
    if dimension:
        payload["dimensions"] = dimension
    async with semaphore:
        attempt = 0
        while True:
            try:
                response = await client.embeddings.create(**payload)
                data = sorted(response.data, key=lambda item: int(item.index))
                if len(data) != len(texts):
                    raise RuntimeError("OpenAI embeddings response row count mismatch")
                out: list[list[float]] = []
                for item in data:
                    embedding = list(item.embedding)
                    if dimension and len(embedding) != dimension:
                        raise RuntimeError(f"OpenAI embeddings dimension mismatch: {len(embedding)} != {dimension}")
                    out.append([float(value) for value in embedding])
                return out
            except APIStatusError as exc:
                status = int(getattr(exc, "status_code", 0) or 0)
                if (status in {408, 409, 429} or status >= 500) and attempt < max_retries:
                    await asyncio.sleep(min(30.0, 1.0 * (2**attempt)))
                    attempt += 1
                    continue
                raise RuntimeError(f"OpenAI embeddings request failed: HTTP {status}: {getattr(exc, 'message', str(exc))}") from exc
            except (APIConnectionError, APITimeoutError, TimeoutError, asyncio.TimeoutError) as exc:
                if attempt < max_retries:
                    await asyncio.sleep(min(30.0, 1.0 * (2**attempt)))
                    attempt += 1
                    continue
                raise RuntimeError(f"OpenAI embeddings request failed: network: {exc}") from exc


async def openai_embedding_batches_async(
    text_groups: list[list[str]],
    *,
    api_key: str,
    base_url: str,
    model: str,
    dimension: int,
    timeout: int,
    concurrency: int,
    max_retries: int = 5,
) -> list[list[list[float]]]:
    client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=timeout, max_retries=0)
    semaphore = asyncio.Semaphore(max(1, concurrency))
    try:
        return await asyncio.gather(*[
            openai_embeddings_one_async(client, group, model=model, dimension=dimension, semaphore=semaphore, max_retries=max_retries)
            for group in text_groups
        ])
    finally:
        await client.close()


def openai_embedding_batches(
    text_groups: list[list[str]],
    *,
    api_key: str,
    base_url: str,
    model: str,
    dimension: int = DEFAULT_DIMENSION,
    timeout: int | None = None,
    concurrency: int | None = None,
    max_retries: int = 5,
) -> list[list[list[float]]]:
    return asyncio.run(openai_embedding_batches_async(
        text_groups,
        api_key=api_key,
        base_url=base_url,
        model=model,
        dimension=dimension,
        timeout=timeout or int(os.getenv("POWERPACKS_OPENAI_TIMEOUT_SECONDS", str(DEFAULT_OPENAI_TIMEOUT_SECONDS))),
        concurrency=concurrency or env_or_profile_int("POWERPACKS_OPENAI_EMBEDDING_CONCURRENCY", "embedding_concurrency", fallback=DEFAULT_OPENAI_CONCURRENCY),
        max_retries=max_retries,
    ))


def checkpoint_path(output_dir: Path) -> Path:
    return output_dir / "checkpoint.json"


def chunk_path(output_dir: Path, chunk_index: int) -> Path:
    return output_dir / "chunks" / f"embeddings.{chunk_index:06d}.parquet"


def load_state(output_dir: Path, input_path: Path, checkpoint_every: int, provider: str, force: bool, dimension: int) -> dict[str, Any]:
    if force and output_dir.exists():
        import shutil
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    cp = checkpoint_path(output_dir)
    if cp.exists():
        state = read_json(cp)
        if state.get("artifact_format") == CHECKPOINT_ARTIFACT_FORMAT:
            return state
        import shutil
        shutil.rmtree(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
    state = {
        "status": "running",
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "input": str(input_path),
        "output_dir": str(output_dir),
        "checkpoint_every": checkpoint_every,
        "provider": provider,
        "dimension": dimension,
        "artifact_format": CHECKPOINT_ARTIFACT_FORMAT,
        "input_rows_processed": 0,
        "embeddings_written": 0,
        "chunks_written": 0,
        "artifact_hits": 0,
        "artifact_misses": 0,
        "paid_calls": 0,
    }
    write_json(cp, state)
    return state


def save_state(output_dir: Path, state: dict[str, Any]) -> None:
    state["updated_at"] = now_iso()
    write_json(checkpoint_path(output_dir), state)


def iter_unprocessed(input_path: Path, start_index: int) -> Iterable[tuple[int, dict[str, Any]]]:
    for idx, row in enumerate(iter_jsonl(input_path), start=1):
        if idx <= start_index:
            continue
        yield idx, row


def copy_fields(record: dict[str, Any], fields: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for field in str(fields or "").split(","):
        if field and field in record:
            out[field] = record[field]
    return out


def finalize(output_dir: Path, output_path: Path, state: dict[str, Any]) -> dict[str, Any]:
    finalize_started = time.perf_counter()
    chunks = sorted((output_dir / "chunks").glob("embeddings.*.parquet")) if (output_dir / "chunks").exists() else []
    embeddings_written = merge_parquet_chunks(
        chunks,
        output_path,
        id_field="id",
        empty_schema={"id": "VARCHAR", "embedding": "FLOAT[]", "text_hash": "VARCHAR"},
    )
    add_timing(state, "finalize_merge_write_seconds", time.perf_counter() - finalize_started)
    state["status"] = "completed"
    state["completed_at"] = now_iso()
    state["embeddings_written"] = embeddings_written
    save_state(output_dir, state)
    manifest = {
        "status": "completed",
        "stage": "embed_records_checkpointed",
        "provider": state.get("provider"),
        "dimension": state.get("dimension", DEFAULT_DIMENSION),
        "checkpoint": str(checkpoint_path(output_dir)),
        "checkpoint_every": state.get("checkpoint_every"),
        "chunks": [str(path) for path in chunks],
        "output": str(output_path),
        "counts": {
            "input_rows_processed": state.get("input_rows_processed", 0),
            "embeddings": embeddings_written,
            "chunks_written": len(chunks),
            "artifact_hits": state.get("artifact_hits", 0),
            "artifact_misses": state.get("artifact_misses", 0),
            "paid_calls": state.get("paid_calls", 0),
        },
        "timings": state.get("timings", {}),
    }
    write_json(output_dir / "manifest.json", manifest)
    return manifest


def dry_run(args: argparse.Namespace) -> dict[str, Any]:
    input_path = Path(args.input)
    fields = [field for field in str(args.text_fields).split(",") if field]
    rows = 0
    tokens = 0
    for record in read_jsonl(input_path):
        if clean(record.get(args.id_field)):
            rows += 1
            tokens += estimate_tokens(text_for_record(record, fields) or clean(record.get(args.id_field)))
    cost_per_1k = float(getattr(args, "cost_per_1k_tokens", DEFAULT_COST_PER_1K_TOKENS))
    batch_size = int(getattr(args, "api_batch_size", 128) or 128)
    return {
        "status": "dry-run",
        "stage": "embed_records_checkpointed",
        "provider": "openai" if not getattr(args, "input_embeddings", None) else "input-embeddings",
        "rows": rows,
        "estimated_tokens": tokens,
        "estimated_batches": (rows + batch_size - 1) // batch_size,
        "estimated_cost_usd": round(tokens / 1000.0 * cost_per_1k, 6),
        "would_write": [str(Path(args.output_dir) / "checkpoint.json"), str(args.output)],
    }


def run(args: argparse.Namespace) -> dict[str, Any]:
    input_path = Path(args.input)
    output_dir = Path(args.output_dir)
    output_path = Path(args.output)
    if output_path.suffix.lower() != ".parquet":
        raise SystemExit("embedding output must use a .parquet path")
    if not input_path.exists():
        raise SystemExit(f"missing input JSONL: {input_path}")
    if getattr(args, "dry_run", False):
        return dry_run(args)
    if args.provider != "openai":
        raise SystemExit("embedding provider must be 'openai'; no fake/mock/local provider is available")
    fields = [field for field in str(args.text_fields).split(",") if field]
    dimension = int(getattr(args, "dimension", DEFAULT_DIMENSION) or DEFAULT_DIMENSION)
    input_text_field = getattr(args, "input_text_field", None)
    input_embeddings = load_input_embeddings_with_text(
        getattr(args, "input_embeddings", None),
        getattr(args, "input_id_field", None) or args.id_field,
        getattr(args, "input_embedding_field", "embedding"),
        expected_dimension=dimension,
        needed_keys={clean(row.get(args.id_field)) for row in iter_jsonl(input_path) if clean(row.get(args.id_field))},
        text_field=input_text_field,
    )
    usage_tier = getattr(args, "openai_usage_tier", None)
    concurrency = int(
        getattr(args, "concurrency", None)
        or env_or_profile_int(
            "POWERPACKS_OPENAI_EMBEDDING_CONCURRENCY",
            "embedding_concurrency",
            tier=usage_tier,
            fallback=DEFAULT_OPENAI_CONCURRENCY,
        )
    )
    allow_paid = bool(getattr(args, "allow_paid", False))
    if getattr(args, "input_embeddings", None):
        provider = "input-embeddings+openai" if allow_paid else "input-embeddings"
        api_key = getattr(args, "api_key", None) or os.getenv("OPENAI_API_KEY", "")
    else:
        provider = "openai"
        if not allow_paid:
            raise SystemExit("embedding provider 'openai' requires --allow-paid; no paid API was called")
        api_key = getattr(args, "api_key", None) or os.getenv("OPENAI_API_KEY", "")
        if not api_key:
            raise SystemExit("embedding provider 'openai' requires OPENAI_API_KEY or --api-key; no paid API was called")
    state = load_state(output_dir, input_path, int(args.checkpoint_every), provider, bool(args.force), dimension)
    if state.get("status") == "completed" and output_path.exists() and not args.force:
        manifest = output_dir / "manifest.json"
        return read_json(manifest) if manifest.exists() else {"status": "completed", "output": str(output_path)}

    api_batch_size = int(getattr(args, "api_batch_size", 128) or 128)
    base_url = getattr(args, "base_url", None) or openai_base_url()
    model = getattr(args, "model", None) or os.getenv("POWERPACKS_OPENAI_EMBEDDING_MODEL", models.EMBEDDING)
    pending: list[tuple[str, str, dict[str, Any]]] = []
    chunks_this_run = 0

    def flush() -> None:
        nonlocal pending, chunks_this_run
        if not pending:
            return
        flush_started = time.perf_counter()
        outputs: list[dict[str, Any]] = []
        if getattr(args, "input_embeddings", None):
            replay_started = time.perf_counter()
            missing: list[tuple[str, str, dict[str, Any]]] = []
            for rid, text, copied in pending:
                hit = input_embeddings.get(rid)
                current_check_text = clean(copied.get(input_text_field)) if input_text_field else ""
                if hit is not None:
                    embedding, cached_text = hit
                    if cached_text is not None and current_check_text and cached_text != current_check_text:
                        hit = None
                if hit is not None:
                    embedding, _cached_text = hit
                    state["artifact_hits"] = int(state.get("artifact_hits") or 0) + 1
                    outputs.append({"id": rid, "embedding": embedding, "text_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(), **copied})
                else:
                    state["artifact_misses"] = int(state.get("artifact_misses") or 0) + 1
                    missing.append((rid, text, copied))
            add_timing(state, "artifact_replay_seconds", time.perf_counter() - replay_started)
            if missing:
                if not allow_paid:
                    raise SystemExit(f"missing input embedding for id={missing[0][0]}")
                if not api_key:
                    raise SystemExit("embedding provider 'openai' requires OPENAI_API_KEY or --api-key; no paid API was called")
                groups = [missing[start : start + api_batch_size] for start in range(0, len(missing), api_batch_size)]
                api_started = time.perf_counter()
                embedding_groups = openai_embedding_batches(
                    [[item[1] for item in group] for group in groups],
                    api_key=api_key,
                    base_url=base_url,
                    model=model,
                    dimension=dimension,
                    concurrency=concurrency,
                )
                add_timing(state, "openai_embedding_seconds", time.perf_counter() - api_started)
                for group, embeddings in zip(groups, embedding_groups):
                    state["paid_calls"] = int(state.get("paid_calls") or 0) + len(group)
                    for (rid, text, copied), embedding in zip(group, embeddings):
                        outputs.append({"id": rid, "embedding": embedding, "text_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(), **copied})
        else:
            groups = [pending[start : start + api_batch_size] for start in range(0, len(pending), api_batch_size)]
            api_started = time.perf_counter()
            embedding_groups = openai_embedding_batches(
                [[item[1] for item in group] for group in groups],
                api_key=api_key,
                base_url=base_url,
                model=model,
                dimension=dimension,
                concurrency=concurrency,
            )
            add_timing(state, "openai_embedding_seconds", time.perf_counter() - api_started)
            for group, embeddings in zip(groups, embedding_groups):
                state["paid_calls"] = int(state.get("paid_calls") or 0) + len(group)
                for (rid, text, copied), embedding in zip(group, embeddings):
                    outputs.append({"id": rid, "embedding": embedding, "text_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(), **copied})
        chunk_started = time.perf_counter()
        chunk_index = int(state.get("chunks_written") or 0) + 1
        written = write_parquet_rows(
            chunk_path(output_dir, chunk_index),
            outputs,
            float_array_fields=("embedding",),
        )
        state["chunks_written"] = chunk_index
        state["embeddings_written"] = int(state.get("embeddings_written") or 0) + written
        add_timing(state, "checkpoint_chunk_write_seconds", time.perf_counter() - chunk_started)
        add_timing(state, "flush_total_seconds", time.perf_counter() - flush_started)
        state_started = time.perf_counter()
        save_state(output_dir, state)
        add_timing(state, "checkpoint_state_write_seconds", time.perf_counter() - state_started)
        save_state(output_dir, state)
        pending = []
        chunks_this_run += 1

    local_prepare_started = time.perf_counter()
    for idx, record in iter_unprocessed(input_path, int(state.get("input_rows_processed") or 0)):
        rid = clean(record.get(args.id_field))
        if rid:
            text = text_for_record(record, fields) or rid
            pending.append((rid, text, copy_fields(record, str(args.copy_fields or ""))))
        state["input_rows_processed"] = idx
        if len(pending) >= int(args.checkpoint_every):
            add_timing(state, "local_input_prepare_seconds", time.perf_counter() - local_prepare_started)
            flush()
            local_prepare_started = time.perf_counter()
            if args.stop_after_chunks and chunks_this_run >= args.stop_after_chunks:
                return {"status": "partial", "checkpoint": str(checkpoint_path(output_dir)), "chunks_written_total": state["chunks_written"], "input_rows_processed": state["input_rows_processed"], "embeddings_written": state["embeddings_written"], "timings": state.get("timings", {})}
    add_timing(state, "local_input_prepare_seconds", time.perf_counter() - local_prepare_started)
    flush()
    return finalize(output_dir, output_path, state)


def status(args: argparse.Namespace) -> dict[str, Any]:
    cp = checkpoint_path(Path(args.output_dir))
    return read_json(cp) if cp.exists() else {"status": "missing", "checkpoint": str(cp)}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    run_p = sub.add_parser("run")
    run_p.add_argument("--input", required=True)
    run_p.add_argument("--output", required=True)
    run_p.add_argument("--output-dir", required=True)
    run_p.add_argument("--id-field", default="id")
    run_p.add_argument("--text-fields", required=True)
    run_p.add_argument("--copy-fields", default="")
    run_p.add_argument("--checkpoint-every", type=int, default=1000)
    run_p.add_argument("--provider", choices=["openai"], default="openai")
    run_p.add_argument("--api-key")
    run_p.add_argument("--base-url")
    run_p.add_argument("--model", default=None)
    run_p.add_argument("--dimension", type=int, default=DEFAULT_DIMENSION)
    run_p.add_argument("--api-batch-size", type=int, default=128)
    run_p.add_argument("--concurrency", type=int, default=None)
    run_p.add_argument("--openai-usage-tier", default=None)
    run_p.add_argument("--cost-per-1k-tokens", type=float, default=DEFAULT_COST_PER_1K_TOKENS)
    run_p.add_argument("--input-embeddings", help="Precomputed real embedding Parquet; not a provider")
    run_p.add_argument("--input-id-field", default=None)
    run_p.add_argument("--input-embedding-field", default="embedding")
    run_p.add_argument("--allow-paid", action="store_true")
    run_p.add_argument("--dry-run", action="store_true")
    run_p.add_argument("--force", action="store_true")
    run_p.add_argument("--stop-after-chunks", type=int)
    run_p.set_defaults(func=run)
    status_p = sub.add_parser("status")
    status_p.add_argument("--output-dir", required=True)
    status_p.set_defaults(func=status)
    return parser


def main() -> None:
    load_dotenv(ROOT / ".env", override=False)
    args = build_parser().parse_args()
    emit(args.func(args))


if __name__ == "__main__":
    main()
