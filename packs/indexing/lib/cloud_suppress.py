"""Fast, serialized, retryable cloud suppression outbox client.

Calls POST /v2/network-sync/suppress and POST /v2/network-sync/unsuppress for any
authenticated Powerset account (not restricted to @powerset.co), draining pending
rows from `.powerpacks/privacy/suppressions.sqlite` under an inter-process lock.
"""
from __future__ import annotations

import fcntl
import gzip
import json
import logging
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Literal

from packs.ingestion.primitives.privacy.suppressions import (
    PRIVACY_DIR_RELATIVE,
    SuppressionRecord,
    backfill_from_deleted_parents,
    mark_cloud_status,
    pending_cloud_records,
)

logger = logging.getLogger(__name__)

LOCK_RELATIVE = PRIVACY_DIR_RELATIVE / ".cloud-suppress.lock"
DEFAULT_TIMEOUT_SECONDS = 15.0
OUTBOX_TIMEOUT_SECONDS = 30.0
BATCH_ITEMS = 25
ALERT_AFTER_CONSECUTIVE_FAILURES = 2
ALERT_COOLDOWN_SECONDS = 3600.0
_STORE_RELATIVE = Path("deep-context/deep-context-v2.sqlite")

SyncOutcome = Literal["synced", "queued", "local_only"]


@dataclass(frozen=True)
class DrainResult:
    outcome: SyncOutcome
    synced: int = 0
    pending: int = 0
    error: str = ""


@contextmanager
def _suppress_lock(data_root: Path) -> Iterator[None]:
    lock_path = data_root / LOCK_RELATIVE
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _is_signed_in(root: Path) -> bool:
    try:
        from packs.shared.web import account
        return bool(account.read(root).get("signed_in"))
    except Exception:
        return False


def _cloud_auth(root: Path) -> tuple[str, str]:
    """Return (api_base, bearer_token) for a signed-in Powerset account; raises on transient auth errors."""
    from packs.powerset.primitives.pull_runtime_keys import pull_runtime_keys

    env_file = root / ".env"
    base = pull_runtime_keys.api_base(env_file).rstrip("/")
    token = pull_runtime_keys.bearer_token(env_file)
    if not base or not token:
        raise RuntimeError("Powerset API credentials unavailable")
    return base, token


def _post_gzip(base: str, token: str, path: str, body: dict[str, Any], *, timeout: float) -> dict[str, Any]:
    encoded = gzip.compress(json.dumps(body, separators=(",", ":")).encode("utf-8"), compresslevel=1)
    request = urllib.request.Request(
        base + path,
        data=encoded,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Content-Encoding": "gzip",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read() or b"{}"
        return json.loads(raw)


def _has_cloud_keys(record: SuppressionRecord) -> bool:
    item = record.to_cloud_item()
    return bool(item["person_ids"] or item["public_identifiers"] or item["emails"] or item["phones"])


def drain_pending_suppressions(
    root: Path,
    *,
    data_root: Path | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    poster: Any = None,
) -> DrainResult:
    """Send all pending suppress/unsuppress records to the Powerset cloud API.

    Returns 'synced' if every pending cloud record was acknowledged, 'local_only' if
    this install is not signed in to Powerset, or 'queued' if a network/server error
    occurred (leaving rows marked pending for automatic retry).
    """
    resolved_data_root = data_root if data_root is not None else (root / ".powerpacks")
    with _suppress_lock(resolved_data_root):
        pending = pending_cloud_records(resolved_data_root)
        if not pending:
            return DrainResult("synced", synced=0, pending=0)

        no_keys = [r.suppression_id for r in pending if not _has_cloud_keys(r)]
        if no_keys:
            mark_cloud_status(resolved_data_root, no_keys, "not_applicable")
        work = [r for r in pending if _has_cloud_keys(r)]
        if not work:
            return DrainResult("synced", synced=0, pending=0)

        if poster is None:
            if not _is_signed_in(root):
                mark_cloud_status(resolved_data_root, [r.suppression_id for r in work], "not_applicable")
                return DrainResult("local_only", synced=0, pending=0)
            try:
                base, token = _cloud_auth(root)
            except BaseException as exc:  # includes SystemExit from expired/offline auth refresh
                err = f"{type(exc).__name__}: {exc}"
                mark_cloud_status(resolved_data_root, [r.suppression_id for r in work], "pending", error=err)
                logger.warning("cloud suppression auth unavailable (%s); queued for retry", err)
                return DrainResult("queued", synced=0, pending=len(work), error=err)
            call = lambda path, body: _post_gzip(base, token, path, body, timeout=timeout)  # noqa: E731
        else:
            call = poster

        synced = 0
        failed_error = ""
        # Group by (cloud_action, kind) so each batch is one fast API call.
        groups: dict[tuple[str, str], list[SuppressionRecord]] = {}
        for rec in work:
            groups.setdefault((rec.cloud_action, rec.kind), []).append(rec)

        for (action, kind), records in groups.items():
            for start in range(0, len(records), BATCH_ITEMS):
                batch = records[start : start + BATCH_ITEMS]
                ids = [r.suppression_id for r in batch]
                items = [r.to_cloud_item() for r in batch]
                try:
                    if action == "suppress":
                        call("/v2/network-sync/suppress", {"action": kind, "items": items})
                    else:
                        call("/v2/network-sync/unsuppress", {"kind": kind, "items": items})
                except urllib.error.HTTPError as exc:
                    err = f"HTTP {exc.code}"
                    mark_cloud_status(resolved_data_root, ids, "pending", error=err)
                    failed_error = failed_error or err
                    logger.warning("cloud %s (%s) failed with %s; queued for retry", action, kind, err)
                except Exception as exc:  # noqa: BLE001
                    err = f"{type(exc).__name__}: {exc}"
                    mark_cloud_status(resolved_data_root, ids, "pending", error=err)
                    failed_error = failed_error or err
                    logger.warning("cloud %s (%s) failed (%s); queued for retry", action, kind, err)
                else:
                    mark_cloud_status(resolved_data_root, ids, "acked")
                    synced += len(ids)

        remaining = len(pending_cloud_records(resolved_data_root))
        if remaining:
            return DrainResult("queued", synced=synced, pending=remaining, error=failed_error)
        return DrainResult("synced", synced=synced, pending=0)


_OUTBOX_WAKE = threading.Event()
_OUTBOX_STARTED_ROOTS: set[Path] = set()
_OUTBOX_GUARD = threading.Lock()


def wake_outbox_worker() -> None:
    _OUTBOX_WAKE.set()


@dataclass
class _OutboxAlertState:
    consecutive_failures: int = 0
    last_alert_at: float | None = None
    backfill_done: bool = False


def _sanitize_error_code(error: str) -> str:
    """Return only an HTTP status or exception class name so alert logs never leak paths or PII."""
    text = (error or "").strip()
    if not text:
        return "unknown"
    head = text.split(":", 1)[0].strip()
    if head.startswith("HTTP ") and len(head) <= 16:
        return head
    token = head.split()[0] if head else "unknown"
    return token[:48] if token.replace("_", "").replace(".", "").isalnum() else "error"


def _startup_backfill(resolved_root: Path) -> bool:
    """Idempotently backfill legacy deleted_parents into suppressions.sqlite using read-only SQLite.

    Returns True once backfill has run cleanly (or no store exists yet), False on transient lock/IO error
    so the outbox loop retries on the next tick.
    """
    data_root = resolved_root / ".powerpacks"
    store_path = data_root / _STORE_RELATIVE
    if not store_path.is_file():
        return True
    try:
        uri = f"{store_path.resolve().as_uri()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=5.0)) as conn:
            conn.row_factory = sqlite3.Row
            backfill_from_deleted_parents(conn, data_root)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("cloud suppression startup backfill failed (%s); will retry", type(exc).__name__)
        return False


def _maybe_log_outbox_error(
    state: _OutboxAlertState,
    *,
    now: float,
    message: str,
    args: tuple[Any, ...],
    exc_info: bool = False,
) -> bool:
    """Emit one ERROR log (captured by install/report.py) subject to strict ALERT_COOLDOWN_SECONDS."""
    if state.last_alert_at is not None and (now - state.last_alert_at) < ALERT_COOLDOWN_SECONDS:
        return False
    state.last_alert_at = now
    logger.error(message, *args, exc_info=exc_info)
    return True


def _outbox_step(
    resolved_root: Path,
    state: _OutboxAlertState,
    *,
    drain: Callable[..., DrainResult] | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> DrainResult | None:
    """Run one background outbox pass and emit a throttled, PII-free ERROR alert if stuck."""
    if not state.backfill_done:
        state.backfill_done = _startup_backfill(resolved_root)
    data_root = resolved_root / ".powerpacks"
    if not pending_cloud_records(data_root):
        state.consecutive_failures = 0
        return None
    if drain is None:
        result = drain_pending_suppressions(resolved_root, timeout=OUTBOX_TIMEOUT_SECONDS)
    else:
        result = drain(resolved_root)
    if result.outcome in ("synced", "local_only"):
        state.consecutive_failures = 0
        return result
    state.consecutive_failures += 1
    if state.consecutive_failures >= ALERT_AFTER_CONSECUTIVE_FAILURES:
        _maybe_log_outbox_error(
            state,
            now=clock(),
            message="Cloud suppression sync failing (%d consecutive attempts, %d pending, reason=%s)",
            args=(state.consecutive_failures, result.pending, _sanitize_error_code(result.error)),
        )
    return result


def start_outbox_worker(root: Path, *, interval_seconds: float = 60.0) -> None:
    """Start one background retry loop per checkout root for queued cloud suppressions."""
    resolved = root.resolve()
    with _OUTBOX_GUARD:
        if resolved in _OUTBOX_STARTED_ROOTS:
            return
        _OUTBOX_STARTED_ROOTS.add(resolved)

    def _loop() -> None:
        state = _OutboxAlertState()
        while True:
            try:
                _outbox_step(resolved, state)
            except Exception as exc:  # noqa: BLE001
                state.consecutive_failures += 1
                _maybe_log_outbox_error(
                    state,
                    now=time.monotonic(),
                    message="Cloud suppression outbox loop failed (%s)",
                    args=(type(exc).__name__,),
                )
            _OUTBOX_WAKE.wait(timeout=interval_seconds)
            _OUTBOX_WAKE.clear()

    threading.Thread(target=_loop, name="cloud-suppression-outbox", daemon=True).start()
