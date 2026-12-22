"""Semantic user activity log for the local Powerpacks app.

Records high-signal UI actions (page views, searches, drawer opens, link opens, mutations, errors)
in `.powerpacks/desktop/activity.jsonl` — never raw mouse coordinates or message contents. The file
is capped and atomically compacted in place, and packed as a gzip+base64 `Artifact` for both manual
feedback (`packs/shared/web/feedback.py`) and automatic error reports (`install/report.py`).

Standard library only, like the persistent server: works before the project's venv exists.

Created: 2026-12-21
"""
from __future__ import annotations

import base64
import gzip
import json
import os
import re
import threading
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from packs.powerset.primitives.send_feedback.send_feedback import Artifact

ACTIVITY_FILE = Path(".powerpacks/desktop/activity.jsonl")
MAX_ENTRIES = 400
COMPACT_AT = 500
MAX_BATCH_EVENTS = 100
RECENT_INLINE = 20
MAX_FIELD_CHARS = 300
MAX_DETAIL_KEYS = 16
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_SAFE_REPORT_DETAIL_KEYS = frozenset({"action", "count", "drawer", "kind", "run_id", "scope", "status", "tab"})
_LOCK = threading.Lock()

Scalar = str | int | float | bool | None


class ActivityKind(str, Enum):
    """Closed vocabulary of semantic user actions."""

    PAGE_VIEW = "page_view"
    SEARCH = "search"
    DRAWER_OPEN = "drawer_open"
    DRAWER_CLOSE = "drawer_close"
    TAB_SWITCH = "tab_switch"
    LINK_OPEN = "link_open"
    ACTION = "action"
    ERROR = "error"


@dataclass(frozen=True)
class ActivityEvent:
    """One semantic user action, parsed and bounded at the HTTP boundary."""

    at: str
    kind: ActivityKind
    page: str
    target: str = ""
    detail: dict[str, Scalar] = field(default_factory=dict)

    def to_record(self) -> dict[str, Any]:
        record: dict[str, Any] = {"at": self.at, "kind": self.kind.value, "page": self.page}
        if self.target:
            record["target"] = self.target
        if self.detail:
            record["detail"] = dict(self.detail)
        return record


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clip(value: object) -> str:
    return str(value or "").strip()[:MAX_FIELD_CHARS]


def _sanitize_detail(raw: object) -> dict[str, Scalar]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("activity event detail must be an object")
    clean: dict[str, Scalar] = {}
    for key, value in list(raw.items())[:MAX_DETAIL_KEYS]:
        name = _clip(key)
        if not name:
            continue
        if value is None or isinstance(value, (bool, int, float)):
            clean[name] = value
        elif isinstance(value, str):
            text = value.strip()[:MAX_FIELD_CHARS]
            if text:
                clean[name] = text
    return clean


def parse_event(raw: object) -> ActivityEvent:
    """Validate and bound one activity event object."""
    if not isinstance(raw, dict):
        raise ValueError("activity event must be an object")
    raw_kind = _clip(raw.get("kind"))
    try:
        kind = ActivityKind(raw_kind)
    except ValueError:
        raise ValueError(f"unknown activity kind: {raw_kind!r}") from None
    page = _clip(raw.get("page"))
    if not page:
        raise ValueError("activity event requires a page")
    at = _clip(raw.get("at")) or _now_iso()
    target = _clip(raw.get("target"))
    detail = _sanitize_detail(raw.get("detail"))
    return ActivityEvent(at=at, kind=kind, page=page, target=target, detail=detail)


def parse_events(raw: object) -> list[ActivityEvent]:
    """Validate a list of activity events."""
    if not isinstance(raw, list):
        raise ValueError("activity events must be a list")
    if len(raw) > MAX_BATCH_EVENTS:
        raise ValueError(f"at most {MAX_BATCH_EVENTS} activity events per request")
    return [parse_event(item) for item in raw]


def parse_batch(body: bytes) -> list[ActivityEvent]:
    """Parse `POST /api/activity` JSON body (`{"events": [...]}`)."""
    try:
        payload = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError(f"invalid JSON: {error}") from None
    if not isinstance(payload, dict) or "events" not in payload:
        raise ValueError("activity payload must be an object with 'events'")
    return parse_events(payload["events"])


def _record_key(record: dict[str, Any]) -> tuple[str, str, str, str]:
    return (
        str(record.get("at") or ""),
        str(record.get("kind") or ""),
        str(record.get("page") or ""),
        str(record.get("target") or ""),
    )


def _read_lines(path: Path) -> list[str]:
    if not path.is_file():
        return []
    return [line for line in path.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]


def _write_atomic(path: Path, lines: Sequence[str]) -> None:
    tmp = path.with_suffix(f".jsonl.tmp.{os.getpid()}.{threading.get_ident()}")
    tmp.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    os.replace(tmp, path)


def append(root: Path, events: Sequence[ActivityEvent]) -> int:
    """Append `events` to `.powerpacks/desktop/activity.jsonl`, compacting when past `COMPACT_AT`."""
    if not events:
        return 0
    path = root / ACTIVITY_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        existing_lines = _read_lines(path)
        tail_keys: set[tuple[str, str, str, str]] = set()
        for raw_line in existing_lines[-RECENT_INLINE:]:
            try:
                parsed = json.loads(raw_line)
                if isinstance(parsed, dict):
                    tail_keys.add(_record_key(parsed))
            except json.JSONDecodeError:
                continue
        added: list[str] = []
        for event in events:
            record = event.to_record()
            key = _record_key(record)
            if key in tail_keys:
                continue
            tail_keys.add(key)
            added.append(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
        if not added:
            return 0
        combined = existing_lines + added
        if len(combined) > COMPACT_AT:
            _write_atomic(path, combined[-MAX_ENTRIES:])
        else:
            with path.open("a", encoding="utf-8") as handle:
                handle.write("".join(f"{line}\n" for line in added))
        return len(added)


def read(root: Path, *, limit: int = MAX_ENTRIES) -> list[dict[str, Any]]:
    """Return up to `limit` newest valid activity records from disk."""
    path = root / ACTIVITY_FILE
    with _LOCK:
        lines = _read_lines(path)[-limit:]
    records: list[dict[str, Any]] = []
    for line in lines:
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            records.append(item)
    return records


def scrub_text(text: str) -> str:
    """Blank home directory paths and email addresses."""
    return _EMAIL.sub("<email>", text.replace(str(Path.home()), "~"))


def _scrub_record(record: dict[str, Any]) -> dict[str, Any]:
    """Strip contact names, URLs, query values, home paths, and emails for auto error reports."""
    page = scrub_text(str(record.get("page") or "").split("?", 1)[0])
    out: dict[str, Any] = {
        "at": str(record.get("at") or ""),
        "kind": str(record.get("kind") or ""),
        "page": page,
    }
    raw_detail = record.get("detail")
    if isinstance(raw_detail, dict):
        safe_detail: dict[str, Any] = {}
        for key, value in raw_detail.items():
            if key not in _SAFE_REPORT_DETAIL_KEYS:
                continue
            safe_detail[key] = scrub_text(value) if isinstance(value, str) else value
        if safe_detail:
            out["detail"] = safe_detail
    return out


def pack_artifact(
    root: Path,
    *,
    scrub_pii: bool = False,
) -> tuple[Artifact | None, list[dict[str, Any]]]:
    """Gzip+base64 the persisted activity trail for `SendFeedback`, plus the last `RECENT_INLINE` rows."""
    records = read(root, limit=MAX_ENTRIES)
    if not records:
        return None, []
    if scrub_pii:
        records = [_scrub_record(row) for row in records]
    raw = "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in records).encode("utf-8")
    packed = base64.b64encode(gzip.compress(raw, 9)).decode("ascii")
    artifact = Artifact(
        name="activity.jsonl",
        source_path=str(ACTIVITY_FILE),
        raw_bytes=len(raw),
        data=packed,
    )
    return artifact, records[-RECENT_INLINE:]
