"""msgvault sync for Gmail discovery: last-sync inference and account sync.

Changelog:
  2026-12-14 (indexed sync queries): infer_msgvault_sync_after checks sources.last_sync_at,
    then completed sync_runs via idx_sync_runs_source, then one strictly indexed message
    timestamp lookup (idx_messages_source_sent_at / idx_messages_live_sent_at /
    idx_messages_sent_at) with zero unindexed full-table MAX() fallback; _SyncWatcher._processed
    matches sources.identifier case-insensitively and orders via idx_sync_runs_source.
  2026-11-16 (count): the page's "N of M messages" gets its total from Gmail itself
    (`gmail_token.count_messages` over the same window and query) before the sync starts. The
    bundled msgvault syncs through its daemon and never prints a total, so the log line the
    count used to read no longer exists.
  2026-09-23 (typed rows): added `MsgvaultSyncPayload` — the ONE parse of a
    msgvault sync summary (the JSON a `msgvault sync-full` run prints, or the dict
    `sync_msgvault_account` returns) — and `MsgvaultSyncMarker` for
    `infer_msgvault_sync_after`, which now returns the typed marker instead of a
    dict (still empty/no-marker on a first run). `sync_msgvault_account` reads the
    reauthorization branch off a local flag instead of re-reading its own result
    dict, and keeps returning its dict payload (its CLI/tests index it).
  2026-09-23 (simplification audit): named the epoch-ms cutoff
    (`_EPOCH_MILLISECONDS_THRESHOLD`) and DELETED the four helpers with no
    callers — `normalize_label_names`, `gmail_sync_query`, `gmail_sync_after`,
    `gmail_excluded_labels` — plus their `gmail/__init__.py` re-exports (no
    module imports that package `__init__`). `gmail_excluded_labels` also
    re-stated `DEFAULT_EXCLUDED_MSGVAULT_LABELS` inline; the canonical
    `normalize_label_names` in `msgvault/util.py` is untouched.
  2026-07-23 (audit): moved from `gmail/sync.py` into the `gmail/msgvault/`
    package (it is msgvault lifecycle — sync-full + resume inference — so it
    belongs beside store/util). Bootstrap depth +1; imports unchanged.
  2026-07-23 (audit):
    - Split out of the former single-file gmail.py.
"""

from __future__ import annotations

from datetime import datetime, timezone
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any
import json
import shlex
import shutil
import sqlite3
import subprocess
from collections.abc import Callable
from contextlib import closing
import threading
import urllib.parse
import sys


# Repo-root bootstrap so `packs.*` imports work in module AND script mode.
_REPO_ROOT = Path(__file__).resolve().parents[6]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from packs.ingestion.primitives.common.paths import DEFAULT_MSGVAULT_DB  # noqa: E402
from packs.ingestion.primitives.common.proc import emit_progress, run_cmd  # noqa: E402
from packs.ingestion.primitives.setup.automations.gmail_token import count_messages  # noqa: E402
from packs.ingestion.primitives.setup.automations.msgvault_home import grant_gmail_drafts, pace_gmail_sync  # noqa: E402
from packs.ingestion.primitives.setup.automations.msgvault_mcp import register_msgvault_mcp  # noqa: E402


MSGVAULT_REAUTH_ERROR_MARKERS = (
    "expired or revoked",
    "cannot re-authorize",
    "invalid_grant",
    "missing token",
    "token is missing",
)
# Epoch values above this are milliseconds, not seconds (10^10 s is year 2286).
_EPOCH_MILLISECONDS_THRESHOLD = 10_000_000_000


@dataclass(frozen=True)
class MsgvaultSyncMarker:
    """The resume marker for one account's incremental sync. Empty strings mean no
    usable marker, so the caller runs a FULL sync (correct on a first run)."""

    sync_after: str = ""
    source: str = ""


@dataclass(frozen=True)
class MsgvaultSyncPayload:
    """One msgvault sync summary as typed values, parsed once — the dict
    `sync_msgvault_account` returns AND the JSON a `msgvault sync-full` run prints.
    `raw` is the original dict for callers that persist it verbatim (the gmail
    stage manifest's `children` entry, a failed payload)."""

    status: str = ""
    messages_added: Any = ""
    raw: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_payload(cls, payload: Any) -> "MsgvaultSyncPayload":
        raw = payload if isinstance(payload, dict) else {}
        return cls(
            status=str(raw.get("status") or ""),
            messages_added=raw.get("messages_added", ""),
            raw=dict(raw),
        )


def parse_msgvault_sync_date(value: Any) -> str:
    """Normalize a msgvault date to YYYY-MM-DD ("" when unparseable).

    The value is NOT strictly typed at this boundary: msgvault stores/emits
    dates as ISO strings, epoch seconds, or epoch milliseconds depending on
    build and table (sources.last_sync_at vs messages.internal_date), so this
    accepts all three and never raises."""
    if value in (None, ""):
        return ""
    text = str(value).strip()
    if not text:
        return ""
    if len(text) >= 10 and text[:10].count("-") == 2:
        return text[:10]
    try:
        numeric = float(text)
    except ValueError:
        numeric = None
    if numeric is not None:
        if numeric > _EPOCH_MILLISECONDS_THRESHOLD:
            numeric = numeric / 1000
        try:
            return datetime.fromtimestamp(numeric, tz=timezone.utc).date().isoformat()
        except (OSError, OverflowError, ValueError):
            return ""
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return ""


def sqlite_table_columns(con: sqlite3.Connection, table: str) -> set[str]:
    try:
        return {str(row[1]) for row in con.execute(f"PRAGMA table_info({table})").fetchall()}
    except sqlite3.Error:
        return set()


def _sqlite_indexes(con: sqlite3.Connection, table: str) -> set[str]:
    try:
        rows = con.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = ?", (table,)
        ).fetchall()
        return {str(row[0]) for row in rows if row and row[0]}
    except sqlite3.Error:
        return set()


def infer_msgvault_sync_after(db: str, email: str) -> MsgvaultSyncMarker:
    """Best local marker for an incremental sync using indexed lookups only.

    PER ACCOUNT, in preference order:
      (1) sources.last_sync_at (PK/unique lookup);
      (2) latest completed sync_runs row via idx_sync_runs_source(source_id, started_at DESC);
      (3) one indexed latest-message seek via idx_messages_source_sent_at (covering O(log N)),
          idx_messages_live_sent_at, or idx_messages_sent_at.
    Never falls back to unindexed full-table MAX() scans. An empty marker means no usable
    marker — the caller runs a FULL sync (correct on a first run or an unreadable store).
    Read-only, 1s timeout, never raises."""
    path = Path(db or DEFAULT_MSGVAULT_DB).expanduser()
    if not email or not path.exists():
        return MsgvaultSyncMarker()
    uri = f"file:{urllib.parse.quote(str(path), safe='/')}?mode=ro"
    try:
        con = sqlite3.connect(uri, uri=True, timeout=1)
    except sqlite3.Error:
        return MsgvaultSyncMarker()
    try:
        source_cols = sqlite_table_columns(con, "sources")
        if not {"id", "source_type", "identifier"}.issubset(source_cols):
            return MsgvaultSyncMarker()
        select_cols = ["id"]
        if "last_sync_at" in source_cols:
            select_cols.append("last_sync_at")
        source = con.execute(
            f"SELECT {', '.join(select_cols)} FROM sources WHERE lower(source_type) = 'gmail' AND lower(identifier) = lower(?) ORDER BY id DESC LIMIT 1",
            (email,),
        ).fetchone()
        if not source:
            return MsgvaultSyncMarker()
        source_id = source[0]
        if "last_sync_at" in source_cols:
            source_date = parse_msgvault_sync_date(source[1])
            if source_date:
                return MsgvaultSyncMarker(sync_after=source_date, source="msgvault.sources.last_sync_at")

        sync_run_cols = sqlite_table_columns(con, "sync_runs")
        if {"source_id", "status", "started_at"}.issubset(sync_run_cols):
            ts_expr = "COALESCE(completed_at, started_at)" if "completed_at" in sync_run_cols else "started_at"
            run = con.execute(
                f"SELECT {ts_expr} FROM sync_runs WHERE source_id = ? AND status = 'completed' "
                "ORDER BY started_at DESC LIMIT 1",
                (source_id,),
            ).fetchone()
            run_date = parse_msgvault_sync_date(run[0] if run else "")
            if run_date:
                return MsgvaultSyncMarker(sync_after=run_date, source="msgvault.sync_runs.completed_at")

        message_cols = sqlite_table_columns(con, "messages")
        if "source_id" not in message_cols:
            return MsgvaultSyncMarker()
        indexes = _sqlite_indexes(con, "messages")
        if "idx_messages_source_sent_at" in indexes and "sent_at" in message_cols:
            row = con.execute(
                "SELECT sent_at FROM messages WHERE source_id = ? AND sent_at IS NOT NULL "
                "ORDER BY sent_at DESC LIMIT 1",
                (source_id,),
            ).fetchone()
            date = parse_msgvault_sync_date(row[0] if row else "")
            if date:
                return MsgvaultSyncMarker(sync_after=date, source="msgvault.messages.sent_at")
        if (
            "idx_messages_live_sent_at" in indexes
            and {"sent_at", "received_at", "internal_date", "deleted_at", "deleted_from_source_at"}.issubset(message_cols)
        ):
            row = con.execute(
                "SELECT COALESCE(sent_at, received_at, internal_date) FROM messages "
                "WHERE +source_id = ? AND deleted_at IS NULL AND deleted_from_source_at IS NULL "
                "ORDER BY COALESCE(sent_at, received_at, internal_date) DESC, id DESC LIMIT 1",
                (source_id,),
            ).fetchone()
            date = parse_msgvault_sync_date(row[0] if row else "")
            if date:
                return MsgvaultSyncMarker(sync_after=date, source="msgvault.messages.sent_at")
        if "idx_messages_sent_at" in indexes and "sent_at" in message_cols:
            row = con.execute(
                "SELECT sent_at FROM messages WHERE +source_id = ? AND sent_at IS NOT NULL "
                "ORDER BY sent_at DESC LIMIT 1",
                (source_id,),
            ).fetchone()
            date = parse_msgvault_sync_date(row[0] if row else "")
            if date:
                return MsgvaultSyncMarker(sync_after=date, source="msgvault.messages.sent_at")
        return MsgvaultSyncMarker()
    except sqlite3.Error:
        return MsgvaultSyncMarker()
    finally:
        con.close()


@lru_cache(maxsize=1)
def msgvault_sync_supports_no_attachments() -> bool:
    """True only if this msgvault build exposes --no-attachments on sync-full.
    Older builds (e.g. v0.14.1) only expose it on the import-* commands, so we
    must not pass it to sync-full or the command errors out."""
    if not shutil.which("msgvault"):
        return False
    try:
        help_text = subprocess.run(
            ["msgvault", "sync-full", "--help"], capture_output=True, text=True, timeout=15
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return "--no-attachments" in help_text


def msgvault_reauthorization_required(payload: dict[str, Any], stderr: str) -> bool:
    error_text = "\n".join((stderr, json.dumps(payload, default=str))).lower()
    return any(marker in error_text for marker in MSGVAULT_REAUTH_ERROR_MARKERS)


def msgvault_reauthorize_command(email: str) -> str:
    return (
        "uv run --project . python "
        "packs/ingestion/primitives/setup/msgvault_setup.py "
        f"add-account --email {shlex.quote(email)} --force-auth"
    )


class _SyncWatcher:
    """How far msgvault's sync has got, for a count on the page: `total` is Gmail's count of the
    window (gmail_token.count_messages); the messages done so far is the run row msgvault keeps
    in its own database (sync_runs.messages_processed), read every few seconds."""

    def __init__(self, db: str, email: str, total: int, on_progress: Callable[[int, int], None]) -> None:
        self.db = db
        self.email = email
        self.on_progress = on_progress
        self.total = total
        self.done = -1
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._poll, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)

    def _poll(self) -> None:
        while not self._stop.wait(_PROGRESS_SECONDS):
            done = self._processed()
            if done is None or done == self.done:
                continue
            self.done = done
            self.on_progress(min(done, self.total), self.total)

    def _processed(self) -> int | None:
        try:
            with closing(sqlite3.connect(f"file:{Path(self.db).expanduser()}?mode=ro", uri=True, timeout=1)) as con:
                source = con.execute(
                    "SELECT id FROM sources WHERE lower(identifier) = lower(?) ORDER BY id DESC LIMIT 1",
                    (self.email,),
                ).fetchone()
                if not source:
                    return None
                run_cols = sqlite_table_columns(con, "sync_runs")
                order = "started_at DESC, id DESC" if "started_at" in run_cols else "id DESC"
                row = con.execute(
                    f"SELECT messages_processed FROM sync_runs WHERE source_id = ? ORDER BY {order} LIMIT 1",
                    (source[0],),
                ).fetchone()
        except sqlite3.Error:
            return None
        return int(row[0]) if row and row[0] is not None else None


_PROGRESS_SECONDS = 5


def sync_msgvault_account(
    email: str,
    db: str,
    query: str,
    *,
    sync_after_override: str = "",
    sync_before: str = "",
    fresh: bool = False,
    limit: int = 0,
    no_attachments: bool = False,
    on_progress: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    # An explicit window (from the onboarding date picker) overrides the
    # resume-inferred --after. With a window we also pass --noresume so the
    # full range is rescanned deterministically; already-stored messages are
    # skipped, so this only downloads what is genuinely new.
    if sync_after_override:
        sync_after = sync_after_override
        sync_after_source = "explicit_window"
    else:
        marker = infer_msgvault_sync_after(db, email)
        sync_after = marker.sync_after
        sync_after_source = marker.source
    no_attachments_applied = bool(no_attachments) and msgvault_sync_supports_no_attachments()
    if not shutil.which("msgvault"):
        return {
            "status": "skipped",
            "reason": "msgvault_command_not_found",
            "account_email": email,
            "sync_after": sync_after,
            "sync_after_source": sync_after_source,
            "query": query,
        }
    cmd = ["msgvault"]
    db_home = Path(db).expanduser().parent
    default_home = Path(DEFAULT_MSGVAULT_DB).expanduser().parent
    if db_home != default_home:
        cmd.extend(["--home", str(db_home)])
    cmd.extend(["sync-full", email])
    if sync_after:
        cmd.extend(["--after", sync_after])
    if sync_before:
        cmd.extend(["--before", sync_before])
    if query:
        cmd.extend(["--query", query])
    if fresh or sync_after_override:
        cmd.append("--noresume")
    if limit and int(limit) > 0:
        cmd.extend(["--limit", str(int(limit))])
    if no_attachments_applied:
        cmd.append("--no-attachments")
    window_label = f" after {sync_after}" if sync_after else ""
    emit_progress(f"Starting Gmail sync for {email}{window_label}.")
    # The window as Gmail search words, the way msgvault itself sends it (syncfull.go).
    window = " ".join(part for part in (f"after:{sync_after}" if sync_after else "",
                                        f"before:{sync_before}" if sync_before else "", query) if part)
    total = count_messages(db_home, email, window) if on_progress else None
    watcher = _SyncWatcher(db, email, total, on_progress) if on_progress and total else None
    # An archive set up by an older app still holds the pace Gmail refuses.
    pace_gmail_sync(db_home)
    # Every Gmail mailbox may hold reply drafts the chat writes (the chat asks before each one).
    grant_gmail_drafts(db_home)
    # The person's own Codex and Claude Code get the archive's tools too.
    register_msgvault_mcp(db_home)
    if watcher:
        watcher.start()
    try:
        code, payload, stderr = run_cmd(cmd)
    finally:
        if watcher:
            watcher.stop()
    sync_output = MsgvaultSyncPayload.from_payload(payload)
    error: Any = (stderr or payload) if code != 0 else ""
    result = {
        "status": "completed" if code == 0 else "failed",
        "account_email": email,
        "code": code,
        "messages_added": sync_output.messages_added,
        "error": error,
        "sync_after": sync_after,
        "sync_after_source": sync_after_source,
        "sync_before": sync_before,
        "query": query,
        "fresh": bool(fresh or sync_after_override),
        "limit": int(limit) if limit else 0,
        "no_attachments_requested": bool(no_attachments),
        "no_attachments_applied": no_attachments_applied,
    }
    reauthorization_required = code != 0 and msgvault_reauthorization_required(payload, stderr)
    if reauthorization_required:
        reauthorize_command = msgvault_reauthorize_command(email)
        result.update({
            "error_code": "gmail_reauthorization_required",
            "error": (
                f"Gmail authorization expired or was revoked for {email}. "
                f"Re-authorize it explicitly before retrying: {reauthorize_command}"
            ),
            "error_detail": error,
            "reauthorize_command": reauthorize_command,
        })
    if code == 0:
        emit_progress(f"Gmail sync completed for {email}.")
    elif reauthorization_required:
        emit_progress(str(result["error"]))
    else:
        emit_progress(f"Gmail sync failed for {email} (exit {code}).")
    return result

