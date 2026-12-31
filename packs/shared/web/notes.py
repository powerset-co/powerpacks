"""Local-first entity notes service for people and companies.

All notes are stored first in local SQLite at `.powerpacks/notes/entity-notes.sqlite`
(auto-migrating any legacy `.powerpacks/notes/entity-notes.json` records on first open).

- Local-only notes (`scope == "local"` or `local_only=True`) never leave this Mac.
- Set-visible notes (`scope != "local"` and not `local_only`) write to local SQLite
  immediately with a client-generated UUID and mirror best-effort to the Powerset
  cloud relay (`/v2/sets/{set_id}/notes`) so teammates in the same set see each
  other's shared notes, edits, and deletes.
- If the cloud relay is unreachable, not yet deployed, or the user is signed out,
  local reads and writes still succeed immediately and pending mutations flush
  automatically on the next online fetch.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import threading
import urllib.error
import urllib.parse
import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from packs.shared import powerset_api
from packs.shared.web import account

LOCAL_NOTES_DB_PATH = Path(".powerpacks/notes/entity-notes.sqlite")
LEGACY_NOTES_JSON_PATH = Path(".powerpacks/notes/entity-notes.json")
LOCAL_NOTES_PATH = LOCAL_NOTES_DB_PATH

ENTITY_TYPES = frozenset({"person", "company"})
MAX_NOTE_BODY_LENGTH = 10_000
MAX_IDENTIFIER_LENGTH = 500
CLOUD_RELAY_TIMEOUT_SECONDS = 6
_REMOTE_LIST_LIMIT = 200
_LOCAL_STORE_LOCK = threading.RLock()

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS entity_notes (
    id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    body TEXT NOT NULL,
    local_only INTEGER NOT NULL DEFAULT 1,
    set_id TEXT,
    author_id TEXT,
    author_name TEXT,
    author_email TEXT,
    can_edit INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deleted_at TEXT,
    sync_state TEXT NOT NULL DEFAULT 'local',
    sync_error TEXT,
    synced_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_entity_notes_entity
    ON entity_notes (entity_type, entity_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_entity_notes_sync
    ON entity_notes (set_id, sync_state);
CREATE TABLE IF NOT EXISTS entity_notes_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS entity_notes_pending_deletes (
    set_id TEXT NOT NULL,
    note_id TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    sync_error TEXT,
    PRIMARY KEY (set_id, note_id)
);
"""


class LocalNotesStoreError(RuntimeError):
    """Raised when the local notes SQLite DB or legacy JSON file cannot be read or parsed."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _root_dir(root: Path | None) -> Path:
    return (root or Path.cwd()).resolve()


def _db_path(root: Path | None) -> Path:
    return _root_dir(root) / LOCAL_NOTES_DB_PATH


def _legacy_json_path(root: Path | None) -> Path:
    return _root_dir(root) / LEGACY_NOTES_JSON_PATH


def _env_path(root: Path | None) -> Path:
    return _root_dir(root) / ".env"


def _require_entity_type(entity_type: object) -> str:
    if not isinstance(entity_type, str):
        raise ValueError("entity_type must be 'person' or 'company'.")
    value = entity_type.strip().lower()
    if value not in ENTITY_TYPES:
        raise ValueError("entity_type must be 'person' or 'company'.")
    return value


def _require_identifier(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} is required.")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{name} is required.")
    if len(cleaned) > MAX_IDENTIFIER_LENGTH:
        raise ValueError(f"{name} is too long.")
    return cleaned


def _require_body(body: object) -> str:
    if not isinstance(body, str):
        raise ValueError("Note body is required.")
    cleaned = body.strip()
    if not cleaned:
        raise ValueError("Note body cannot be empty.")
    if len(cleaned) > MAX_NOTE_BODY_LENGTH:
        raise ValueError(f"Note body cannot exceed {MAX_NOTE_BODY_LENGTH} characters.")
    return cleaned


def _parse_local_only(value: object) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    raise ValueError("local_only must be a boolean.")


def _optional_str(value: object) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


def _local_author(root: Path) -> tuple[str | None, str | None, str | None]:
    try:
        info = account.read(root)
        email = _optional_str(info.get("email"))
        name = _optional_str(info.get("name")) or email
        subject = _optional_str(powerset_api.signed_in_subject(account.credentials_path(root)))
        return subject, name, email
    except Exception:
        return None, None, None


def _current_subject(root: Path) -> str | None:
    try:
        return _optional_str(powerset_api.signed_in_subject(account.credentials_path(root)))
    except Exception:
        return None


def _read_legacy_json_records(path: Path) -> list[dict[str, Any]]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        if path.is_symlink():
            raise LocalNotesStoreError(f"Legacy local notes store ({path.name}) is a broken symlink.")
        return []
    except (OSError, UnicodeDecodeError) as error:
        raise LocalNotesStoreError(f"Could not read legacy local notes store ({path.name}): {error}") from error

    try:
        raw = json.loads(text)
    except json.JSONDecodeError as error:
        raise LocalNotesStoreError(f"Legacy local notes store ({path.name}) contains invalid JSON: {error}") from error

    if isinstance(raw, list):
        rows = raw
    elif isinstance(raw, dict) and isinstance(raw.get("notes"), list):
        rows = raw["notes"]
    else:
        raise LocalNotesStoreError(f"Legacy local notes store ({path.name}) has an invalid format.")

    records: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict) or not _optional_str(row.get("id")):
            raise LocalNotesStoreError(f"Legacy local notes store ({path.name}) contains an invalid note entry.")
        created_at = str(row.get("created_at") or "")
        updated_at = str(row.get("updated_at") or created_at)
        records.append(
            {
                "id": str(row.get("id") or ""),
                "entity_type": str(row.get("entity_type") or ""),
                "entity_id": str(row.get("entity_id") or ""),
                "body": str(row.get("body") or ""),
                "local_only": 1,
                "set_id": None,
                "author_id": _optional_str(row.get("author_id")),
                "author_name": _optional_str(row.get("author_name")),
                "author_email": _optional_str(row.get("author_email")),
                "can_edit": 1,
                "created_at": created_at,
                "updated_at": updated_at,
                "deleted_at": None,
                "sync_state": "local",
                "sync_error": None,
                "synced_at": None,
            }
        )
    return records


def _row_to_note(row: sqlite3.Row) -> dict[str, Any]:
    local_only = bool(row["local_only"])
    set_id = None if local_only else _optional_str(row["set_id"])
    return {
        "id": str(row["id"]),
        "entity_type": str(row["entity_type"]),
        "entity_id": str(row["entity_id"]),
        "body": str(row["body"]),
        "visibility": "local" if local_only else "set",
        "local_only": local_only,
        "scope": "local" if local_only else (set_id or "local"),
        "set_id": set_id,
        "author_id": _optional_str(row["author_id"]),
        "author_name": _optional_str(row["author_name"]),
        "author_email": _optional_str(row["author_email"]),
        "can_edit": bool(row["can_edit"]),
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or row["created_at"] or ""),
        "sync_state": str(row["sync_state"] or ("local" if local_only else "synced")),
        "sync_error": _optional_str(row["sync_error"]),
    }


def _normalize_remote_note(
    raw: dict[str, Any],
    *,
    set_id: str,
    entity_type: str | None = None,
    entity_id: str | None = None,
    fallback_id: str | None = None,
    fallback_body: str | None = None,
    current_subject: str | None = None,
) -> dict[str, Any]:
    note_id = _optional_str(raw.get("id")) or _optional_str(raw.get("note_id")) or (fallback_id or "")
    raw_body = raw.get("body")
    if raw_body is None:
        raw_body = raw.get("content")
    if raw_body is None:
        raw_body = raw.get("text")
    body = str(raw_body) if raw_body is not None else (fallback_body or "")
    author_id = (
        _optional_str(raw.get("author_id"))
        or _optional_str(raw.get("created_by"))
        or _optional_str(raw.get("operator_id"))
        or _optional_str(raw.get("user_id"))
    )
    author_email = _optional_str(raw.get("author_email"))
    author_name = (
        _optional_str(raw.get("author_name"))
        or _optional_str(raw.get("operator_name"))
        or author_email
    )
    if isinstance(raw.get("can_edit"), bool):
        can_edit = raw["can_edit"]
    elif isinstance(raw.get("is_author"), bool):
        can_edit = raw["is_author"]
    elif current_subject and author_id:
        can_edit = author_id == current_subject
    else:
        can_edit = True
    created_at = str(raw.get("created_at") or "")
    updated_at = str(raw.get("updated_at") or created_at)
    resolved_set_id = _optional_str(raw.get("set_id")) or set_id
    return {
        "id": note_id,
        "entity_type": _optional_str(raw.get("entity_type")) or (entity_type or ""),
        "entity_id": _optional_str(raw.get("entity_id")) or (entity_id or ""),
        "body": body,
        "visibility": "set",
        "local_only": False,
        "scope": resolved_set_id,
        "set_id": resolved_set_id,
        "author_id": author_id,
        "author_name": author_name,
        "author_email": author_email,
        "can_edit": can_edit,
        "created_at": created_at,
        "updated_at": updated_at,
        "sync_state": "synced",
        "sync_error": None,
    }


def _extract_remote_rows(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("notes", "items", "data"):
            rows = payload.get(key)
            if isinstance(rows, list):
                return [row for row in rows if isinstance(row, dict)]
    return []


def _extract_deleted_ids(payload: Any) -> set[str]:
    if not isinstance(payload, dict):
        return set()
    raw = payload.get("deleted_ids")
    if not isinstance(raw, list):
        return set()
    return {str(item).strip() for item in raw if isinstance(item, str) and item.strip()}


def _extract_remote_note(payload: Any) -> dict[str, Any]:
    if isinstance(payload, dict):
        nested = payload.get("note")
        if isinstance(nested, dict):
            return nested
        return payload
    return {}


def _sort_notes(notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        notes,
        key=lambda item: (
            str(item.get("created_at") or ""),
            str(item.get("updated_at") or ""),
            str(item.get("id") or ""),
        ),
        reverse=True,
    )


def _insert_or_replace_row(conn: sqlite3.Connection, row: dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO entity_notes (
            id, entity_type, entity_id, body, local_only, set_id,
            author_id, author_name, author_email, can_edit,
            created_at, updated_at, deleted_at, sync_state, sync_error, synced_at
        ) VALUES (
            :id, :entity_type, :entity_id, :body, :local_only, :set_id,
            :author_id, :author_name, :author_email, :can_edit,
            :created_at, :updated_at, :deleted_at, :sync_state, :sync_error, :synced_at
        )
        """,
        row,
    )


@contextlib.contextmanager
def _open_db(base_root: Path) -> Iterator[sqlite3.Connection]:
    db_path = _db_path(base_root)
    legacy_path = _legacy_json_path(base_root)

    if db_path.is_symlink() and not db_path.exists():
        raise LocalNotesStoreError(f"Local notes store ({db_path.name}) is a broken symlink.")

    # Validate legacy JSON before creating a fresh DB file so corrupt JSON leaves disk untouched.
    preloaded_legacy: list[dict[str, Any]] | None = None
    if not db_path.exists() and (legacy_path.exists() or legacy_path.is_symlink()):
        preloaded_legacy = _read_legacy_json_records(legacy_path)

    conn: sqlite3.Connection | None = None
    try:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(_SCHEMA_SQL)

        migrated = conn.execute(
            "SELECT value FROM entity_notes_meta WHERE key = 'legacy_json_migrated'"
        ).fetchone()
        if migrated is None and (preloaded_legacy is not None or legacy_path.exists() or legacy_path.is_symlink()):
            legacy_rows = preloaded_legacy if preloaded_legacy is not None else _read_legacy_json_records(legacy_path)
            with conn:
                for row in legacy_rows:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO entity_notes (
                            id, entity_type, entity_id, body, local_only, set_id,
                            author_id, author_name, author_email, can_edit,
                            created_at, updated_at, deleted_at, sync_state, sync_error, synced_at
                        ) VALUES (
                            :id, :entity_type, :entity_id, :body, :local_only, :set_id,
                            :author_id, :author_name, :author_email, :can_edit,
                            :created_at, :updated_at, :deleted_at, :sync_state, :sync_error, :synced_at
                        )
                        """,
                        row,
                    )
                conn.execute(
                    "INSERT OR REPLACE INTO entity_notes_meta (key, value) VALUES ('legacy_json_migrated', ?)",
                    (_now_iso(),),
                )
    except LocalNotesStoreError:
        if conn is not None:
            conn.close()
        raise
    except (sqlite3.Error, OSError) as error:
        if conn is not None:
            conn.close()
        raise LocalNotesStoreError(f"Could not open local notes store ({db_path.name}): {error}") from error

    try:
        yield conn
    finally:
        conn.close()


def _relay_error_message(error: BaseException) -> str:
    if isinstance(error, SystemExit):
        return "Sign in to Powerset to sync workspace notes."
    if isinstance(error, urllib.error.HTTPError):
        if error.code == 401:
            return "Sign in to Powerset to sync workspace notes."
        if error.code == 404:
            return "Cloud notes relay unavailable (HTTP 404)."
        return f"Cloud notes relay error (HTTP {error.code})."
    return "Cloud notes relay unreachable; saved locally."


def _is_soft_relay_failure(error: BaseException) -> bool:
    """Return True for offline/auth/undeployed/transient errors that should fall back to local SQLite."""
    if isinstance(error, (OSError, SystemExit, FileNotFoundError)):
        return True
    if isinstance(error, urllib.error.HTTPError):
        return error.code in {401, 404, 408, 429} or error.code >= 500
    return False


def _mirror_upsert(base_root: Path, row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    set_id = str(row["set_id"])
    remote_path = f"/v2/sets/{powerset_api.quote(set_id)}/notes"
    payload = powerset_api.call(
        _env_path(base_root),
        remote_path,
        {
            "id": str(row["id"]),
            "entity_type": str(row["entity_type"]),
            "entity_id": str(row["entity_id"]),
            "body": str(row["body"]),
            "visibility": "set",
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        },
        method="POST",
        timeout=CLOUD_RELAY_TIMEOUT_SECONDS,
    )
    return _normalize_remote_note(
        _extract_remote_note(payload),
        set_id=set_id,
        entity_type=str(row["entity_type"]),
        entity_id=str(row["entity_id"]),
        fallback_id=str(row["id"]),
        fallback_body=str(row["body"]),
        current_subject=_current_subject(base_root),
    )


def _mirror_patch(base_root: Path, *, set_id: str, note_id: str, body: str, updated_at: str) -> dict[str, Any]:
    remote_path = f"/v2/sets/{powerset_api.quote(set_id)}/notes/{powerset_api.quote(note_id)}"
    payload = powerset_api.call(
        _env_path(base_root),
        remote_path,
        {"body": body, "updated_at": updated_at},
        method="PATCH",
        timeout=CLOUD_RELAY_TIMEOUT_SECONDS,
    )
    return _normalize_remote_note(
        _extract_remote_note(payload),
        set_id=set_id,
        fallback_id=note_id,
        fallback_body=body,
        current_subject=_current_subject(base_root),
    )


def _mirror_delete(base_root: Path, *, set_id: str, note_id: str) -> None:
    remote_path = f"/v2/sets/{powerset_api.quote(set_id)}/notes/{powerset_api.quote(note_id)}"
    powerset_api.call(
        _env_path(base_root),
        remote_path,
        method="DELETE",
        timeout=CLOUD_RELAY_TIMEOUT_SECONDS,
    )


def _flush_pending_mutations(
    base_root: Path,
    *,
    set_id: str,
    entity_type: str,
    entity_id: str,
) -> tuple[bool, str | None]:
    """Best-effort push of pending local set-note mutations to the cloud relay."""
    with _LOCAL_STORE_LOCK, _open_db(base_root) as conn:
        pending_rows = [
            dict(row)
            for row in conn.execute(
                """
                SELECT * FROM entity_notes
                WHERE set_id = ? AND entity_type = ? AND entity_id = ?
                  AND local_only = 0
                  AND sync_state IN ('pending_upsert', 'pending_delete')
                ORDER BY updated_at ASC
                """,
                (set_id, entity_type, entity_id),
            ).fetchall()
        ]
        pending_demote_deletes = [
            dict(row)
            for row in conn.execute(
                """
                SELECT * FROM entity_notes_pending_deletes
                WHERE set_id = ? AND entity_type = ? AND entity_id = ?
                ORDER BY created_at ASC
                """,
                (set_id, entity_type, entity_id),
            ).fetchall()
        ]

    for row in pending_demote_deletes:
        note_id = str(row["note_id"])
        try:
            _mirror_delete(base_root, set_id=set_id, note_id=note_id)
            with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
                conn.execute(
                    "DELETE FROM entity_notes_pending_deletes WHERE set_id = ? AND note_id = ?",
                    (set_id, note_id),
                )
        except BaseException as exc:
            if isinstance(exc, urllib.error.HTTPError) and exc.code == 403:
                raise
            if _is_soft_relay_failure(exc):
                reason = _relay_error_message(exc)
                with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
                    conn.execute(
                        "UPDATE entity_notes_pending_deletes SET sync_error = ? WHERE set_id = ? AND note_id = ?",
                        (reason, set_id, note_id),
                    )
                return True, reason
            raise

    for row in pending_rows:
        note_id = str(row["id"])
        state = str(row["sync_state"])
        try:
            if state == "pending_delete":
                _mirror_delete(base_root, set_id=set_id, note_id=note_id)
                with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
                    conn.execute(
                        "DELETE FROM entity_notes WHERE id = ? AND sync_state = 'pending_delete'",
                        (note_id,),
                    )
            else:
                synced = _mirror_upsert(base_root, row)
                now = _now_iso()
                with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
                    conn.execute(
                        """
                        UPDATE entity_notes
                        SET body = ?,
                            author_id = COALESCE(?, author_id),
                            author_name = COALESCE(?, author_name),
                            author_email = COALESCE(?, author_email),
                            can_edit = ?,
                            created_at = CASE WHEN ? != '' THEN ? ELSE created_at END,
                            updated_at = CASE WHEN ? != '' THEN ? ELSE updated_at END,
                            sync_state = 'synced',
                            sync_error = NULL,
                            synced_at = ?
                        WHERE id = ? AND sync_state = 'pending_upsert' AND updated_at = ?
                        """,
                        (
                            synced["body"],
                            synced["author_id"],
                            synced["author_name"],
                            synced["author_email"],
                            1 if synced["can_edit"] else 0,
                            synced["created_at"],
                            synced["created_at"],
                            synced["updated_at"],
                            synced["updated_at"],
                            now,
                            note_id,
                            row["updated_at"],
                        ),
                    )
        except BaseException as exc:
            if isinstance(exc, urllib.error.HTTPError) and exc.code == 403:
                raise
            if _is_soft_relay_failure(exc):
                reason = _relay_error_message(exc)
                with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
                    conn.execute(
                        "UPDATE entity_notes SET sync_error = ? WHERE id = ?",
                        (reason, note_id),
                    )
                return True, reason
            raise

    return False, None


def _pull_remote_notes(
    base_root: Path,
    *,
    set_id: str,
    entity_type: str,
    entity_id: str,
) -> tuple[bool, str | None]:
    """Best-effort pull of shared set notes and delete tombstones into local SQLite."""
    query = urllib.parse.urlencode(
        {
            "entity_type": entity_type,
            "entity_id": entity_id,
            "include_deleted": "true",
        }
    )
    remote_path = f"/v2/sets/{powerset_api.quote(set_id)}/notes?{query}"
    try:
        payload = powerset_api.call(_env_path(base_root), remote_path, timeout=CLOUD_RELAY_TIMEOUT_SECONDS)
    except BaseException as exc:
        if isinstance(exc, urllib.error.HTTPError) and exc.code == 403:
            raise
        if _is_soft_relay_failure(exc):
            return True, _relay_error_message(exc)
        raise

    subject = _current_subject(base_root)
    remote_notes = [
        _normalize_remote_note(
            raw,
            set_id=set_id,
            entity_type=entity_type,
            entity_id=entity_id,
            current_subject=subject,
        )
        for raw in _extract_remote_rows(payload)
    ]
    deleted_ids = _extract_deleted_ids(payload)
    remote_ids = {note["id"] for note in remote_notes if note["id"]}
    now = _now_iso()

    with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
        for deleted_id in deleted_ids:
            conn.execute(
                """
                DELETE FROM entity_notes
                WHERE id = ? AND set_id = ? AND local_only = 0 AND sync_state = 'synced'
                """,
                (deleted_id, set_id),
            )

        pending_demote_ids = {
            str(r["note_id"])
            for r in conn.execute(
                "SELECT note_id FROM entity_notes_pending_deletes WHERE set_id = ?",
                (set_id,),
            ).fetchall()
        }

        for note in remote_notes:
            if not note["id"] or note["id"] in pending_demote_ids:
                continue
            existing = conn.execute(
                "SELECT local_only, sync_state FROM entity_notes WHERE id = ?",
                (note["id"],),
            ).fetchone()
            if existing is not None and (
                bool(existing["local_only"]) or existing["sync_state"] in {"pending_upsert", "pending_delete"}
            ):
                continue
            _insert_or_replace_row(
                conn,
                {
                    "id": note["id"],
                    "entity_type": note["entity_type"] or entity_type,
                    "entity_id": note["entity_id"] or entity_id,
                    "body": note["body"],
                    "local_only": 0,
                    "set_id": set_id,
                    "author_id": note["author_id"],
                    "author_name": note["author_name"],
                    "author_email": note["author_email"],
                    "can_edit": 1 if note["can_edit"] else 0,
                    "created_at": note["created_at"],
                    "updated_at": note["updated_at"],
                    "deleted_at": None,
                    "sync_state": "synced",
                    "sync_error": None,
                    "synced_at": now,
                },
            )

        # If the server returned the full active set for this entity (not truncated),
        # prune previously synced rows that no longer exist remotely.
        if len(remote_notes) < _REMOTE_LIST_LIMIT:
            cached_synced = conn.execute(
                """
                SELECT id FROM entity_notes
                WHERE set_id = ? AND entity_type = ? AND entity_id = ?
                  AND local_only = 0 AND sync_state = 'synced'
                """,
                (set_id, entity_type, entity_id),
            ).fetchall()
            for cached in cached_synced:
                if str(cached["id"]) not in remote_ids:
                    conn.execute("DELETE FROM entity_notes WHERE id = ?", (cached["id"],))

    return False, None


def list_notes(
    entity_type: str,
    entity_id: str,
    scope: str = "local",
    *,
    root: Path | None = None,
) -> dict[str, Any]:
    """List notes for an entity from local SQLite, syncing set-visible notes best-effort."""
    clean_type = _require_entity_type(entity_type)
    clean_id = _require_identifier(entity_id, "entity_id")
    clean_scope = _require_identifier(scope, "scope")
    base_root = _root_dir(root)

    # Ensure DB/migration validation runs before any network call.
    with _LOCAL_STORE_LOCK, _open_db(base_root):
        pass

    if clean_scope == "local":
        with _LOCAL_STORE_LOCK, _open_db(base_root) as conn:
            rows = conn.execute(
                """
                SELECT * FROM entity_notes
                WHERE entity_type = ? AND entity_id = ?
                  AND local_only = 1 AND deleted_at IS NULL
                """,
                (clean_type, clean_id),
            ).fetchall()
        return {
            "notes": _sort_notes([_row_to_note(row) for row in rows]),
            "entity_type": clean_type,
            "entity_id": clean_id,
            "scope": "local",
            "sync_status": "local",
            "sync_error": None,
            "pending_sync_count": 0,
        }

    relay_offline, sync_error = _flush_pending_mutations(
        base_root,
        set_id=clean_scope,
        entity_type=clean_type,
        entity_id=clean_id,
    )
    if not relay_offline:
        relay_offline, sync_error = _pull_remote_notes(
            base_root,
            set_id=clean_scope,
            entity_type=clean_type,
            entity_id=clean_id,
        )

    with _LOCAL_STORE_LOCK, _open_db(base_root) as conn:
        rows = conn.execute(
            """
            SELECT * FROM entity_notes
            WHERE entity_type = ? AND entity_id = ?
              AND deleted_at IS NULL
              AND (local_only = 1 OR set_id = ?)
            """,
            (clean_type, clean_id, clean_scope),
        ).fetchall()
        pending_count_row = conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM entity_notes
            WHERE entity_type = ? AND entity_id = ? AND set_id = ?
              AND local_only = 0
              AND sync_state IN ('pending_upsert', 'pending_delete')
            """,
            (clean_type, clean_id, clean_scope),
        ).fetchone()
        pending_demote_row = conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM entity_notes_pending_deletes
            WHERE entity_type = ? AND entity_id = ? AND set_id = ?
            """,
            (clean_type, clean_id, clean_scope),
        ).fetchone()

    pending_sync_count = (int(pending_count_row["cnt"]) if pending_count_row is not None else 0) + (
        int(pending_demote_row["cnt"]) if pending_demote_row is not None else 0
    )
    if relay_offline:
        sync_status = "offline"
    elif pending_sync_count > 0:
        sync_status = "pending"
    else:
        sync_status = "synced"

    return {
        "notes": _sort_notes([_row_to_note(row) for row in rows]),
        "entity_type": clean_type,
        "entity_id": clean_id,
        "scope": clean_scope,
        "sync_status": sync_status,
        "sync_error": sync_error,
        "pending_sync_count": pending_sync_count,
    }


def create_note(
    entity_type: str,
    entity_id: str,
    body: str,
    scope: str = "local",
    *,
    local_only: bool | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Create a note in local SQLite first, then mirror set-visible notes to the cloud relay."""
    clean_type = _require_entity_type(entity_type)
    clean_id = _require_identifier(entity_id, "entity_id")
    clean_body = _require_body(body)
    clean_scope = _require_identifier(scope, "scope")
    parsed_local_only = _parse_local_only(local_only)
    base_root = _root_dir(root)

    is_local = clean_scope == "local" or bool(parsed_local_only)
    author_id, author_name, author_email = _local_author(base_root)
    now = _now_iso()
    note_id = f"local:{uuid.uuid4()}" if is_local else str(uuid.uuid4())
    row = {
        "id": note_id,
        "entity_type": clean_type,
        "entity_id": clean_id,
        "body": clean_body,
        "local_only": 1 if is_local else 0,
        "set_id": None if is_local else clean_scope,
        "author_id": author_id,
        "author_name": author_name,
        "author_email": author_email,
        "can_edit": 1,
        "created_at": now,
        "updated_at": now,
        "deleted_at": None,
        "sync_state": "local" if is_local else "pending_upsert",
        "sync_error": None,
        "synced_at": None,
    }

    with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
        _insert_or_replace_row(conn, row)
        saved_row = conn.execute("SELECT * FROM entity_notes WHERE id = ?", (note_id,)).fetchone()
        saved_note = _row_to_note(saved_row)

    if is_local:
        return {"note": saved_note}

    try:
        synced = _mirror_upsert(base_root, row)
    except BaseException as exc:
        if isinstance(exc, urllib.error.HTTPError) and exc.code == 403:
            with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
                conn.execute("DELETE FROM entity_notes WHERE id = ?", (note_id,))
            raise
        if _is_soft_relay_failure(exc):
            reason = _relay_error_message(exc)
            with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
                conn.execute(
                    "UPDATE entity_notes SET sync_error = ? WHERE id = ?",
                    (reason, note_id),
                )
                pending_row = conn.execute("SELECT * FROM entity_notes WHERE id = ?", (note_id,)).fetchone()
            return {"note": _row_to_note(pending_row)}
        raise

    synced_at = _now_iso()
    with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
        conn.execute(
            """
            UPDATE entity_notes
            SET body = ?,
                author_id = COALESCE(?, author_id),
                author_name = COALESCE(?, author_name),
                author_email = COALESCE(?, author_email),
                can_edit = ?,
                created_at = CASE WHEN ? != '' THEN ? ELSE created_at END,
                updated_at = CASE WHEN ? != '' THEN ? ELSE updated_at END,
                sync_state = 'synced',
                sync_error = NULL,
                synced_at = ?
            WHERE id = ?
            """,
            (
                synced["body"],
                synced["author_id"],
                synced["author_name"],
                synced["author_email"],
                1 if synced["can_edit"] else 0,
                synced["created_at"],
                synced["created_at"],
                synced["updated_at"],
                synced["updated_at"],
                synced_at,
                note_id,
            ),
        )
        final_row = conn.execute("SELECT * FROM entity_notes WHERE id = ?", (note_id,)).fetchone()
    return {"note": _row_to_note(final_row)}


def update_note(
    note_id: str,
    body: str | None = None,
    scope: str = "local",
    *,
    local_only: bool | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Update a note's body and/or visibility in local SQLite first, then mirror best-effort."""
    clean_note_id = _require_identifier(note_id, "id")
    clean_body = _require_body(body) if body is not None else None
    clean_scope = _require_identifier(scope, "scope")
    parsed_local_only = _parse_local_only(local_only)
    base_root = _root_dir(root)

    with _LOCAL_STORE_LOCK, _open_db(base_root) as conn:
        existing_row = conn.execute(
            "SELECT * FROM entity_notes WHERE id = ? AND deleted_at IS NULL",
            (clean_note_id,),
        ).fetchone()
        existing = dict(existing_row) if existing_row is not None else None

    if existing is None:
        if clean_body is None:
            raise ValueError("Note body is required.")
        if clean_scope == "local" or parsed_local_only is True:
            raise KeyError(f"Note not found: {clean_note_id}")
        now = _now_iso()
        synced = _mirror_patch(
            base_root,
            set_id=clean_scope,
            note_id=clean_note_id,
            body=clean_body,
            updated_at=now,
        )
        with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
            _insert_or_replace_row(
                conn,
                {
                    "id": synced["id"],
                    "entity_type": synced["entity_type"],
                    "entity_id": synced["entity_id"],
                    "body": synced["body"],
                    "local_only": 0,
                    "set_id": clean_scope,
                    "author_id": synced["author_id"],
                    "author_name": synced["author_name"],
                    "author_email": synced["author_email"],
                    "can_edit": 1 if synced["can_edit"] else 0,
                    "created_at": synced["created_at"],
                    "updated_at": synced["updated_at"],
                    "deleted_at": None,
                    "sync_state": "synced",
                    "sync_error": None,
                    "synced_at": now,
                },
            )
        return {"note": synced}

    was_local = bool(existing["local_only"])
    if clean_scope == "local" and not was_local:
        raise KeyError(f"Note not found: {clean_note_id}")
    if not was_local and clean_scope != "local" and existing["set_id"] and existing["set_id"] != clean_scope:
        raise KeyError(f"Note not found: {clean_note_id}")
    if not bool(existing["can_edit"]):
        raise PermissionError("Only the note author or workspace admin can edit this note.")

    next_body = clean_body if clean_body is not None else str(existing["body"])
    want_local = True if clean_scope == "local" else (was_local if parsed_local_only is None else parsed_local_only)
    now = _now_iso()

    # Case 1: Stay local-only (never touches cloud).
    if was_local and want_local:
        with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
            conn.execute(
                "UPDATE entity_notes SET body = ?, updated_at = ? WHERE id = ?",
                (next_body, now, clean_note_id),
            )
            updated_row = conn.execute("SELECT * FROM entity_notes WHERE id = ?", (clean_note_id,)).fetchone()
        return {"note": _row_to_note(updated_row)}

    # Case 2: Demote Workspace -> Local only (keep locally, delete cloud mirror if previously synced).
    if not was_local and want_local:
        old_set_id = str(existing["set_id"] or clean_scope)
        with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
            conn.execute(
                """
                UPDATE entity_notes
                SET body = ?, local_only = 1, set_id = NULL, updated_at = ?,
                    sync_state = 'local', sync_error = NULL, synced_at = NULL
                WHERE id = ?
                """,
                (next_body, now, clean_note_id),
            )
            local_row = conn.execute("SELECT * FROM entity_notes WHERE id = ?", (clean_note_id,)).fetchone()

        if existing.get("synced_at"):
            try:
                _mirror_delete(base_root, set_id=old_set_id, note_id=clean_note_id)
            except BaseException as exc:
                if isinstance(exc, urllib.error.HTTPError) and exc.code == 403:
                    with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
                        _insert_or_replace_row(conn, existing)
                    raise
                if _is_soft_relay_failure(exc):
                    reason = _relay_error_message(exc)
                    with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO entity_notes_pending_deletes (
                                set_id, note_id, entity_type, entity_id, created_at, sync_error
                            ) VALUES (?, ?, ?, ?, ?, ?)
                            """,
                            (
                                old_set_id,
                                clean_note_id,
                                str(existing["entity_type"]),
                                str(existing["entity_id"]),
                                now,
                                reason,
                            ),
                        )
                else:
                    raise
        return {"note": _row_to_note(local_row)}

    # Case 3 (Promote Local -> Workspace) or Case 4 (Stay Workspace):
    target_set_id = clean_scope if was_local else str(existing["set_id"] or clean_scope)
    with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
        conn.execute(
            "DELETE FROM entity_notes_pending_deletes WHERE set_id = ? AND note_id = ?",
            (target_set_id, clean_note_id),
        )
        conn.execute(
            """
            UPDATE entity_notes
            SET body = ?, local_only = 0, set_id = ?, updated_at = ?,
                sync_state = 'pending_upsert', sync_error = NULL
            WHERE id = ?
            """,
            (next_body, target_set_id, now, clean_note_id),
        )
        updated_local_row = dict(
            conn.execute("SELECT * FROM entity_notes WHERE id = ?", (clean_note_id,)).fetchone()
        )

    try:
        if was_local or not existing.get("synced_at"):
            synced = _mirror_upsert(base_root, updated_local_row)
        else:
            synced = _mirror_patch(
                base_root,
                set_id=target_set_id,
                note_id=clean_note_id,
                body=next_body,
                updated_at=now,
            )
    except BaseException as exc:
        if isinstance(exc, urllib.error.HTTPError) and exc.code == 403:
            with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
                _insert_or_replace_row(conn, existing)
            raise
        if _is_soft_relay_failure(exc):
            reason = _relay_error_message(exc)
            with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
                conn.execute(
                    "UPDATE entity_notes SET sync_error = ? WHERE id = ?",
                    (reason, clean_note_id),
                )
                pending_row = conn.execute("SELECT * FROM entity_notes WHERE id = ?", (clean_note_id,)).fetchone()
            return {"note": _row_to_note(pending_row)}
        raise

    synced_at = _now_iso()
    with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
        conn.execute(
            """
            UPDATE entity_notes
            SET body = ?,
                author_id = COALESCE(?, author_id),
                author_name = COALESCE(?, author_name),
                author_email = COALESCE(?, author_email),
                can_edit = ?,
                updated_at = CASE WHEN ? != '' THEN ? ELSE updated_at END,
                sync_state = 'synced',
                sync_error = NULL,
                synced_at = ?
            WHERE id = ?
            """,
            (
                synced["body"],
                synced["author_id"],
                synced["author_name"],
                synced["author_email"],
                1 if synced["can_edit"] else 0,
                synced["updated_at"],
                synced["updated_at"],
                synced_at,
                clean_note_id,
            ),
        )
        final_row = conn.execute("SELECT * FROM entity_notes WHERE id = ?", (clean_note_id,)).fetchone()
    return {"note": _row_to_note(final_row)}


def delete_note(
    note_id: str,
    scope: str = "local",
    *,
    local_only: bool | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Delete a note locally first, then mirror set-visible tombstones best-effort."""
    clean_note_id = _require_identifier(note_id, "id")
    clean_scope = _require_identifier(scope, "scope")
    parsed_local_only = _parse_local_only(local_only)
    base_root = _root_dir(root)

    with _LOCAL_STORE_LOCK, _open_db(base_root) as conn:
        existing_row = conn.execute(
            "SELECT * FROM entity_notes WHERE id = ? AND deleted_at IS NULL",
            (clean_note_id,),
        ).fetchone()
        existing = dict(existing_row) if existing_row is not None else None

    if existing is None:
        if clean_scope == "local" or parsed_local_only is True:
            raise KeyError(f"Note not found: {clean_note_id}")
        _mirror_delete(base_root, set_id=clean_scope, note_id=clean_note_id)
        return {"ok": True, "deleted": True, "id": clean_note_id}

    is_local = bool(existing["local_only"])
    if clean_scope == "local" and not is_local:
        raise KeyError(f"Note not found: {clean_note_id}")
    if not is_local and clean_scope != "local" and existing["set_id"] and existing["set_id"] != clean_scope:
        raise KeyError(f"Note not found: {clean_note_id}")
    if not bool(existing["can_edit"]):
        raise PermissionError("Only the note author or workspace admin can delete this note.")

    # Local-only notes and never-synced set notes can be removed immediately without calling cloud.
    if is_local or not existing.get("synced_at"):
        with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
            conn.execute("DELETE FROM entity_notes WHERE id = ?", (clean_note_id,))
        return {"ok": True, "deleted": True, "id": clean_note_id}

    target_set_id = str(existing["set_id"] or clean_scope)
    now = _now_iso()
    with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
        conn.execute(
            """
            UPDATE entity_notes
            SET deleted_at = ?, updated_at = ?, sync_state = 'pending_delete', sync_error = NULL
            WHERE id = ?
            """,
            (now, now, clean_note_id),
        )

    try:
        _mirror_delete(base_root, set_id=target_set_id, note_id=clean_note_id)
    except BaseException as exc:
        if isinstance(exc, urllib.error.HTTPError) and exc.code == 403:
            with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
                _insert_or_replace_row(conn, existing)
            raise
        if _is_soft_relay_failure(exc):
            reason = _relay_error_message(exc)
            with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
                conn.execute(
                    "UPDATE entity_notes SET sync_error = ? WHERE id = ?",
                    (reason, clean_note_id),
                )
            return {"ok": True, "deleted": True, "id": clean_note_id, "sync_state": "pending_delete"}
        raise

    with _LOCAL_STORE_LOCK, _open_db(base_root) as conn, conn:
        conn.execute("DELETE FROM entity_notes WHERE id = ?", (clean_note_id,))
    return {"ok": True, "deleted": True, "id": clean_note_id, "sync_state": "synced"}
