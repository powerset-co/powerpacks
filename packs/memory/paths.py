"""Storage paths and fast O(1) read-only source probes for Powerpacks Memory v2.

Storage is isolated to ``.powerpacks/memory/memory_v2.sqlite`` and
``.powerpacks/memory/status_v2.json`` so it never collides with legacy
``memory.sqlite`` / ``job.json`` or agent files like ``set_ids.json``.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MEMORY_DB_NAME = "memory_v2.sqlite"
MEMORY_STATUS_NAME = "status_v2.json"

_PROBE_CACHE_TTL_SECONDS = 5.0
_probe_cache: dict[tuple[str, ...], tuple[float, dict[str, Any]]] = {}


@dataclass(frozen=True)
class SourcePaths:
    """Resolved locations of local data sources read (never written) by Memory."""

    deep_context_db: Path
    msgvault_db: Path
    wacli_db: Path
    imessage_db: Path
    logbook_dir: Path


def memory_dir(root: Path) -> Path:
    return root / ".powerpacks" / "memory"


def db_path(root: Path) -> Path:
    return memory_dir(root) / MEMORY_DB_NAME


def status_path(root: Path) -> Path:
    return memory_dir(root) / MEMORY_STATUS_NAME


def discover_sources(root: Path) -> SourcePaths:
    """Discover local Powerpacks and macOS message stores without creating anything."""
    msgvault_home = Path(os.environ.get("MSGVAULT_HOME", str(Path.home() / ".msgvault")))
    imessage_default = Path.home() / "Library" / "Messages" / "chat.db"
    imessage_env = os.environ.get("POWERPACKS_IMESSAGE_DB")
    return SourcePaths(
        deep_context_db=root / ".powerpacks" / "deep-context" / "deep-context-v2.sqlite",
        msgvault_db=msgvault_home / "msgvault.db",
        wacli_db=root / ".powerpacks" / "messages" / "wacli" / "wacli.db",
        imessage_db=Path(imessage_env) if imessage_env else imessage_default,
        logbook_dir=root / ".powerpacks" / "logbook",
    )


def open_readonly_sqlite(path: Path, *, immutable: bool = False) -> sqlite3.Connection:
    """Open an existing SQLite DB strictly read-only without creating files."""
    suffix = "&immutable=1" if immutable else ""
    conn = sqlite3.connect(f"file:{path}?mode=ro{suffix}", uri=True, timeout=2.0)
    conn.row_factory = sqlite3.Row
    conn.text_factory = lambda raw: raw.decode("utf-8", errors="replace")
    conn.execute("PRAGMA query_only = ON")
    return conn


def _table_count(conn: sqlite3.Connection, table: str) -> int:
    try:
        row = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
        return int(row[0]) if row else 0
    except sqlite3.Error:
        return 0


def _probe_deep_context(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {
        "available": False,
        "path": str(path),
        "people": 0,
        "facts": 0,
        "labels": 0,
        "error": None,
    }
    if not path.is_file():
        return info
    try:
        conn = open_readonly_sqlite(path)
        try:
            deleted = _table_count(conn, "deleted_parents")
            families = _table_count(conn, "families")
            info["people"] = max(0, families - deleted)
            info["facts"] = _table_count(conn, "facts")
            info["labels"] = _table_count(conn, "person_labels")
            info["available"] = True
        finally:
            conn.close()
    except (sqlite3.Error, OSError) as exc:
        info["error"] = str(exc)
    return info


def _probe_gmail(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {
        "available": False,
        "path": str(path),
        "messages": 0,
        "conversations": 0,
        "error": None,
    }
    if not path.is_file():
        return info
    try:
        conn = open_readonly_sqlite(path)
        try:
            info["messages"] = _table_count(conn, "messages")
            info["conversations"] = _table_count(conn, "conversations")
            info["available"] = True
        finally:
            conn.close()
    except (sqlite3.Error, OSError) as exc:
        info["error"] = str(exc)
    return info


def _probe_whatsapp(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {
        "available": False,
        "path": str(path),
        "messages": 0,
        "chats": 0,
        "error": None,
    }
    if not path.is_file():
        return info
    try:
        conn = open_readonly_sqlite(path)
        try:
            info["messages"] = _table_count(conn, "messages")
            info["chats"] = _table_count(conn, "chats")
            info["available"] = True
        finally:
            conn.close()
    except (sqlite3.Error, OSError) as exc:
        info["error"] = str(exc)
    return info


def _probe_imessage(path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {
        "available": False,
        "exists": path.exists(),
        "permission_needed": False,
        "path": str(path),
        "messages": 0,
        "chats": 0,
        "error": None,
    }
    if not path.exists():
        return info
    try:
        conn = open_readonly_sqlite(path, immutable=True)
        try:
            info["messages"] = _table_count(conn, "message")
            info["chats"] = _table_count(conn, "chat")
            info["available"] = True
        finally:
            conn.close()
    except (PermissionError, sqlite3.Error, OSError) as exc:
        msg = str(exc).lower()
        if isinstance(exc, PermissionError) or "unable to open" in msg or "authorization" in msg or "operation not permitted" in msg:
            info["permission_needed"] = True
        info["error"] = str(exc)
    return info


def _probe_logbook(logbook_dir: Path) -> dict[str, Any]:
    info: dict[str, Any] = {
        "available": False,
        "path": str(logbook_dir),
        "entries": 0,
    }
    if not logbook_dir.is_dir():
        return info
    manifest = logbook_dir / "manifest.json"
    if manifest.is_file():
        try:
            raw = json.loads(manifest.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                entries = raw.get("entries")
                if isinstance(entries, dict):
                    info["entries"] = len(entries)
                elif isinstance(entries, list):
                    info["entries"] = len(entries)
                else:
                    info["entries"] = sum(1 for v in raw.values() if isinstance(v, dict))
                info["available"] = True
                return info
        except (OSError, ValueError):
            pass
    try:
        dirs = sum(1 for item in logbook_dir.iterdir() if item.is_dir())
        info["entries"] = dirs
        info["available"] = dirs > 0
    except OSError:
        pass
    return info


def estimate_build_seconds(sources: dict[str, Any]) -> int:
    """Rough local build time estimate in seconds (zero LLM calls)."""
    people = int(sources["deep_context"].get("people", 0))
    gmail_msgs = int(sources["gmail"].get("messages", 0))
    wa_msgs = int(sources["whatsapp"].get("messages", 0))
    im_msgs = int(sources["imessage"].get("messages", 0))
    # Empirically: ~8k people/sec + ~35k emails/sec + ~50k chat msgs/sec on Apple Silicon.
    secs = (people / 6000.0) + (gmail_msgs / 30000.0) + ((wa_msgs + im_msgs) / 40000.0)
    return max(1, int(round(secs)))


def probe_sources(paths: SourcePaths, *, use_cache: bool = True) -> dict[str, Any]:
    """Fast O(1) read-only probe across all local sources (<50ms)."""
    cache_key = (
        str(paths.deep_context_db),
        str(paths.msgvault_db),
        str(paths.wacli_db),
        str(paths.imessage_db),
        str(paths.logbook_dir),
    )
    now = time.monotonic()
    if use_cache:
        cached = _probe_cache.get(cache_key)
        if cached is not None and (now - cached[0]) < _PROBE_CACHE_TTL_SECONDS:
            return cached[1]

    sources: dict[str, Any] = {
        "deep_context": _probe_deep_context(paths.deep_context_db),
        "gmail": _probe_gmail(paths.msgvault_db),
        "whatsapp": _probe_whatsapp(paths.wacli_db),
        "imessage": _probe_imessage(paths.imessage_db),
        "logbook": _probe_logbook(paths.logbook_dir),
    }
    sources["estimated_seconds"] = estimate_build_seconds(sources)
    if use_cache:
        _probe_cache[cache_key] = (now, sources)
    return sources


def clear_probe_cache() -> None:
    _probe_cache.clear()
