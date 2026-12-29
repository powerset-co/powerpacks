"""Entity notes service for people and companies.

Local-only notes are stored atomically in `.powerpacks/notes/entity-notes.json`.
Set-visible notes (`scope != "local"` and not `local_only`) proxy to the Powerset API
at `/v2/sets/{set_id}/notes` via `packs.shared.powerset_api.call`. Listing notes in a
set scope merges set-visible notes from the API with any local-only notes for the same
entity on this Mac.
"""

from __future__ import annotations

import json
import threading
import urllib.parse
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from packs.ingestion.primitives.common.jsonio import write_json
from packs.shared import powerset_api
from packs.shared.web import account

LOCAL_NOTES_PATH = Path(".powerpacks/notes/entity-notes.json")
ENTITY_TYPES = frozenset({"person", "company"})
MAX_NOTE_BODY_LENGTH = 10_000
MAX_IDENTIFIER_LENGTH = 500
_LOCAL_STORE_VERSION = 1
_LOCAL_STORE_LOCK = threading.Lock()


class LocalNotesStoreError(RuntimeError):
    """Raised when an existing local notes file cannot be read or parsed."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _root_dir(root: Path | None) -> Path:
    return (root or Path.cwd()).resolve()


def _store_path(root: Path | None) -> Path:
    return _root_dir(root) / LOCAL_NOTES_PATH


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


def _normalize_local_note(raw: dict[str, Any]) -> dict[str, Any]:
    created_at = str(raw.get("created_at") or "")
    updated_at = str(raw.get("updated_at") or created_at)
    return {
        "id": str(raw.get("id") or ""),
        "entity_type": str(raw.get("entity_type") or ""),
        "entity_id": str(raw.get("entity_id") or ""),
        "body": str(raw.get("body") or ""),
        "visibility": "local",
        "local_only": True,
        "scope": "local",
        "set_id": None,
        "author_id": _optional_str(raw.get("author_id")),
        "author_name": _optional_str(raw.get("author_name")),
        "author_email": _optional_str(raw.get("author_email")),
        "can_edit": True,
        "created_at": created_at,
        "updated_at": updated_at,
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


def _extract_remote_note(payload: Any) -> dict[str, Any]:
    if isinstance(payload, dict):
        nested = payload.get("note")
        if isinstance(nested, dict):
            return nested
        return payload
    return {}


def _read_local_records(path: Path) -> list[dict[str, Any]]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        if path.is_symlink():
            raise LocalNotesStoreError(f"Local notes store ({path.name}) is a broken symlink.")
        return []
    except (OSError, UnicodeDecodeError) as error:
        raise LocalNotesStoreError(f"Could not read local notes store ({path.name}): {error}") from error

    try:
        raw = json.loads(text)
    except json.JSONDecodeError as error:
        raise LocalNotesStoreError(f"Local notes store ({path.name}) contains invalid JSON: {error}") from error

    if isinstance(raw, list):
        rows = raw
    elif isinstance(raw, dict) and isinstance(raw.get("notes"), list):
        rows = raw["notes"]
    else:
        raise LocalNotesStoreError(f"Local notes store ({path.name}) has an invalid format.")

    records: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict) or not _optional_str(row.get("id")):
            raise LocalNotesStoreError(f"Local notes store ({path.name}) contains an invalid note entry.")
        records.append(_normalize_local_note(row))
    return records


def _write_local_records(path: Path, records: list[dict[str, Any]]) -> None:
    write_json(path, {"version": _LOCAL_STORE_VERSION, "notes": records})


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


def list_notes(
    entity_type: str,
    entity_id: str,
    scope: str = "local",
    *,
    root: Path | None = None,
) -> dict[str, Any]:
    """List notes for an entity. In set scope, merges set-visible API notes with local-only notes."""
    clean_type = _require_entity_type(entity_type)
    clean_id = _require_identifier(entity_id, "entity_id")
    clean_scope = _require_identifier(scope, "scope")
    base_root = _root_dir(root)
    store_path = _store_path(base_root)

    with _LOCAL_STORE_LOCK:
        local_notes = [
            note
            for note in _read_local_records(store_path)
            if note["entity_type"] == clean_type and note["entity_id"] == clean_id
        ]

    if clean_scope == "local":
        return {
            "notes": _sort_notes(local_notes),
            "entity_type": clean_type,
            "entity_id": clean_id,
            "scope": "local",
        }

    query = urllib.parse.urlencode({"entity_type": clean_type, "entity_id": clean_id})
    remote_path = f"/v2/sets/{powerset_api.quote(clean_scope)}/notes?{query}"
    payload = powerset_api.call(_env_path(base_root), remote_path, timeout=30)
    subject = _current_subject(base_root)
    remote_notes = [
        _normalize_remote_note(
            row,
            set_id=clean_scope,
            entity_type=clean_type,
            entity_id=clean_id,
            current_subject=subject,
        )
        for row in _extract_remote_rows(payload)
    ]

    merged: list[dict[str, Any]] = []
    seen: set[tuple[bool, str]] = set()
    for note in [*remote_notes, *local_notes]:
        key = (bool(note["local_only"]), str(note["id"]))
        if key in seen:
            continue
        seen.add(key)
        merged.append(note)

    return {
        "notes": _sort_notes(merged),
        "entity_type": clean_type,
        "entity_id": clean_id,
        "scope": clean_scope,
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
    """Create a note. Set-visible by default in set scope unless `local_only=True`."""
    clean_type = _require_entity_type(entity_type)
    clean_id = _require_identifier(entity_id, "entity_id")
    clean_body = _require_body(body)
    clean_scope = _require_identifier(scope, "scope")
    parsed_local_only = _parse_local_only(local_only)
    base_root = _root_dir(root)

    if clean_scope != "local" and not bool(parsed_local_only):
        remote_path = f"/v2/sets/{powerset_api.quote(clean_scope)}/notes"
        payload = powerset_api.call(
            _env_path(base_root),
            remote_path,
            {
                "entity_type": clean_type,
                "entity_id": clean_id,
                "body": clean_body,
                "visibility": "set",
            },
            method="POST",
            timeout=30,
        )
        note = _normalize_remote_note(
            _extract_remote_note(payload),
            set_id=clean_scope,
            entity_type=clean_type,
            entity_id=clean_id,
            fallback_body=clean_body,
            current_subject=_current_subject(base_root),
        )
        return {"note": note}

    store_path = _store_path(base_root)
    author_id, author_name, author_email = _local_author(base_root)
    now = _now_iso()
    record = _normalize_local_note(
        {
            "id": f"local:{uuid.uuid4()}",
            "entity_type": clean_type,
            "entity_id": clean_id,
            "body": clean_body,
            "author_id": author_id,
            "author_name": author_name,
            "author_email": author_email,
            "created_at": now,
            "updated_at": now,
        }
    )
    with _LOCAL_STORE_LOCK:
        records = _read_local_records(store_path)
        records.append(record)
        _write_local_records(store_path, records)
    return {"note": record}


def update_note(
    note_id: str,
    body: str,
    scope: str = "local",
    *,
    local_only: bool | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Update an existing local-only or set-visible note's body."""
    clean_note_id = _require_identifier(note_id, "id")
    clean_body = _require_body(body)
    clean_scope = _require_identifier(scope, "scope")
    parsed_local_only = _parse_local_only(local_only)
    base_root = _root_dir(root)
    store_path = _store_path(base_root)

    if clean_scope == "local" or parsed_local_only is True or parsed_local_only is None:
        with _LOCAL_STORE_LOCK:
            records = _read_local_records(store_path)
            for idx, existing in enumerate(records):
                if existing["id"] == clean_note_id:
                    updated = {**existing, "body": clean_body, "updated_at": _now_iso()}
                    records[idx] = updated
                    _write_local_records(store_path, records)
                    return {"note": updated}
        if clean_scope == "local" or parsed_local_only is True:
            raise KeyError(f"Note not found: {clean_note_id}")

    remote_path = f"/v2/sets/{powerset_api.quote(clean_scope)}/notes/{powerset_api.quote(clean_note_id)}"
    payload = powerset_api.call(
        _env_path(base_root),
        remote_path,
        {"body": clean_body},
        method="PATCH",
        timeout=30,
    )
    note = _normalize_remote_note(
        _extract_remote_note(payload),
        set_id=clean_scope,
        fallback_id=clean_note_id,
        fallback_body=clean_body,
        current_subject=_current_subject(base_root),
    )
    return {"note": note}


def delete_note(
    note_id: str,
    scope: str = "local",
    *,
    local_only: bool | None = None,
    root: Path | None = None,
) -> dict[str, Any]:
    """Delete an existing local-only or set-visible note."""
    clean_note_id = _require_identifier(note_id, "id")
    clean_scope = _require_identifier(scope, "scope")
    parsed_local_only = _parse_local_only(local_only)
    base_root = _root_dir(root)
    store_path = _store_path(base_root)

    if clean_scope == "local" or parsed_local_only is True or parsed_local_only is None:
        with _LOCAL_STORE_LOCK:
            records = _read_local_records(store_path)
            remaining = [row for row in records if row["id"] != clean_note_id]
            if len(remaining) != len(records):
                _write_local_records(store_path, remaining)
                return {"ok": True, "deleted": True, "id": clean_note_id}
        if clean_scope == "local" or parsed_local_only is True:
            raise KeyError(f"Note not found: {clean_note_id}")

    remote_path = f"/v2/sets/{powerset_api.quote(clean_scope)}/notes/{powerset_api.quote(clean_note_id)}"
    powerset_api.call(
        _env_path(base_root),
        remote_path,
        method="DELETE",
        timeout=30,
    )
    return {"ok": True, "deleted": True, "id": clean_note_id}
