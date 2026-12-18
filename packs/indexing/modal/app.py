"""The index runs as a deployed Modal app, started by the Powerset API (network-search-api,
api_v2/routes/powerpacks_modal.py) so the laptop holds no Modal token for them.

Two functions, each running the same entrypoint the laptop's sandboxes run today, in its own
container over the team volume:

  import_linkedin(operator_id, source_user)  connections.csv -> enriched people.csv (run_linkedin.py)
  index_people(operator_id, max_usd)         people.csv -> local-search.duckdb + manifest (run_indexing.py)

Volume layout is unchanged: /data/operators/<operator-id>/input/{connections,people}.csv and
/data/operators/<operator-id>/runs/<label>/status.json, which the API reads back for the laptop.
The volume is committed every few seconds while the entrypoint runs, so each phase is visible.

Deploy: `uv run modal deploy packs/indexing/modal/app.py` (the deployed code is what runs, not the
laptop's checkout).

Created: 2026-10-26
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import modal

from packs.indexing.modal.linkedin_modal_pipeline import APP_NAME, CACHE_ROOT, VOLUME_NAME, build_image, powerset_api_secret
from packs.indexing.modal.sandbox_common import APP_COMMIT_BARRIER_ENV, READY_STATUS_NAME, write_status

IMPORT_LABEL = "linkedin-import"
INDEX_LABEL = "index"
TIMEOUT = 7200

app = modal.App(APP_NAME)
volume = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)
image = build_image()


def _commit_with_retry(attempts: int = 3, delay: float = 2.0) -> bool:
    """Commit mounted volume changes; retry transient RPC errors instead of crashing the run."""
    for attempt in range(attempts):
        try:
            volume.commit()
            return True
        except Exception as exc:  # noqa: BLE001 - transient Modal RPC errors should not kill a live run
            print(f"[modal-app] volume.commit failed (attempt {attempt + 1}/{attempts}): {exc}", flush=True)
            if attempt + 1 < attempts:
                time.sleep(delay * (attempt + 1))
    return False


def _promote_ready_status(run_vol: Path) -> None:
    """Phase 2 of the commit barrier: only expose completed status.json after artifacts committed."""
    ready = run_vol / READY_STATUS_NAME
    if ready.is_file():
        ready.replace(run_vol / "status.json")
        _commit_with_retry()


def _read_status_safe(run_vol: Path) -> dict:
    try:
        parsed = json.loads((run_vol / "status.json").read_text())
        return parsed if isinstance(parsed, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _run(label: str, operator_id: str, command: list[str]) -> None:
    """The entrypoint as a subprocess, the volume committed every few seconds so the API can follow
    status.json; a non-zero exit without a reported failure is recorded as failed.

    Uses a two-phase commit barrier (APP_COMMIT_BARRIER_ENV=1) so large persisted artifacts like
    local-search.duckdb are durably committed on the volume BEFORE status.json flips to completed.
    """
    run_vol = Path(f"/data/operators/{operator_id}/runs/{label}")
    (run_vol / READY_STATUS_NAME).unlink(missing_ok=True)
    write_status(run_vol, {"status": "running", "phase": "queued", "code": "queued"})
    _commit_with_retry()
    env = {**os.environ, APP_COMMIT_BARRIER_ENV: "1"}
    process = subprocess.Popen(command, env=env)
    while process.poll() is None:
        time.sleep(5)
        if _commit_with_retry():
            _promote_ready_status(run_vol)
    if process.returncode != 0 and _read_status_safe(run_vol).get("status") != "failed":
        (run_vol / READY_STATUS_NAME).unlink(missing_ok=True)
        write_status(run_vol, {"status": "failed", "code": "failed",
                               "error": f"the Modal run exited with code {process.returncode}"})
    if _commit_with_retry():
        _promote_ready_status(run_vol)


@app.function(image=image, volumes={"/data": volume}, secrets=[powerset_api_secret()], cpu=2, memory=4096, timeout=TIMEOUT)
def import_linkedin(operator_id: str, source_user: str = "linkedin") -> None:
    root = f"/data/operators/{operator_id}"
    _run(IMPORT_LABEL, operator_id, [
        "python", "/repo/packs/indexing/modal/run_linkedin.py",
        "--connections-csv", f"{root}/input/connections.csv",
        "--people-out", f"{root}/input/people.csv",
        "--cache-root", CACHE_ROOT,
        "--run-vol", f"{root}/runs/{IMPORT_LABEL}",
        "--operator-id", operator_id,
        "--source-user", source_user,
    ])


@app.function(image=image, volumes={"/data": volume},
              secrets=[modal.Secret.from_name("powerset-openai"), powerset_api_secret()],
              cpu=16, memory=16384, timeout=TIMEOUT)
def index_people(operator_id: str, max_usd: float) -> None:
    root = f"/data/operators/{operator_id}"
    _run(INDEX_LABEL, operator_id, [
        "python", "/repo/packs/indexing/modal/run_indexing.py",
        "--people-csv", f"{root}/input/people.csv",
        "--cache-root", CACHE_ROOT,
        "--run-vol", f"{root}/runs/{INDEX_LABEL}",
        "--operator-id", operator_id,
        "--compute-threads", "16",
        "--enrich", "--max-usd", str(max_usd),
    ])


_SYNTHETIC_OPERATOR_PREFIXES = ("00000000-", "22222222-")


@app.function(
    image=image,
    volumes={"/data": volume},
    secrets=[modal.Secret.from_name("powerset-openai"), powerset_api_secret()],
    schedule=modal.Cron("0 10 1 * *"),
    cpu=2,
    memory=2048,
    timeout=TIMEOUT,
)
def monthly_refresh_operators(max_usd_per_operator: float = 50.0) -> dict[str, str]:
    """Monthly (1st of month, 10:00 UTC) stale-profile refresh + index rebuild across operators.

    Runs sequentially so the first operator hydrates `/data/cache/profile_cache_v2` and
    `/data/cache/artifacts` and overlapping teammates reuse them for free.
    """
    ops_root = Path("/data/operators")
    results: dict[str, str] = {}
    if not ops_root.is_dir():
        return results
    for op_dir in sorted(ops_root.iterdir()):
        op_id = op_dir.name
        if not op_dir.is_dir() or op_id.startswith(_SYNTHETIC_OPERATOR_PREFIXES):
            continue
        if not (op_dir / "input/people.csv").is_file():
            continue
        try:
            index_people.remote(op_id, max_usd_per_operator)
            results[op_id] = "ok"
        except Exception as exc:  # noqa: BLE001 - continue remaining operators if one fails
            print(f"[monthly-refresh] operator {op_id} failed: {exc}", flush=True)
            results[op_id] = f"error: {exc}"
    return results
