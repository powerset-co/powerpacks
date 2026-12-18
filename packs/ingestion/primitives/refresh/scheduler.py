#!/usr/bin/env python3
"""Multi-task scheduler with custom cadences, inbox mining, logbook refresh, and agent prompts.

Persists custom recurring tasks and their execution history in `.powerpacks/tasks/tasks.sqlite`
(SQLite WAL mode). Integrates cleanly with the native Network Refresh (`daily.py`):

  - `tick(root)` is called every minute from `daily.scheduler(root)`.
  - `trigger_after_refresh(root)` chains enabled `run_after_refresh` tasks after Network Refresh.
  - Collision avoidance defers `mine_inbox` and `logbook_refresh` while Network Refresh or
    `onboard.lock` is busy, enforces a per-task mutex, and serializes heavy custom tasks
    (`MAX_CONCURRENT_CUSTOM = 1`).
  - Each run executes in a detached child process (`start_new_session=True`), records metrics
    and `.powerpacks/`-relative artifact links compatible with `/api/artifact/preview`, and
    supports safe process-group cancellation (`stop_task`).
"""
from __future__ import annotations

import argparse
import calendar
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import threading
import traceback
import uuid
from contextlib import closing
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from packs.ingestion.primitives.common.proc import alive
from packs.ingestion.primitives.refresh import daily
from packs.shared.web.artifacts import BLOCKED_FILENAME_FRAGMENTS, BLOCKED_PATH_PARTS

_REPO_ROOT = Path(__file__).resolve().parents[4]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

TaskKind = Literal["mine_inbox", "logbook_refresh", "agent_prompt"]
TaskFrequency = Literal["interval", "daily", "weekdays", "weekly", "monthly"]
TaskTrigger = Literal["scheduled", "manual", "chained"]
TaskRunStatus = Literal["running", "ok", "needs_you", "failed", "cancelled"]
MinePreset = Literal["lps", "angels-founders", "recruiting", "job-hunting", "custom"]

TASK_KINDS: tuple[TaskKind, ...] = ("mine_inbox", "logbook_refresh", "agent_prompt")
TASK_FREQUENCIES: tuple[TaskFrequency, ...] = ("interval", "daily", "weekdays", "weekly", "monthly")
MINE_PRESETS: tuple[MinePreset, ...] = ("lps", "angels-founders", "recruiting", "job-hunting", "custom")
SHORT_WEEKDAYS: tuple[str, ...] = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

DIRECTORY = Path(".powerpacks/tasks")
DATABASE = DIRECTORY / "tasks.sqlite"
EXPORTS_ROOT = Path(".powerpacks/exports/scheduled")
CODEX_HOME = Path(".powerpacks/desktop/codex")

CATCH_UP_WINDOW = timedelta(hours=6)
MAX_CONCURRENT_CUSTOM = 1
MAX_RUNS = 80
MAX_LOG_LINES = 400
MINE_TIMEOUT_SECONDS = 3 * 60 * 60
AGENT_TIMEOUT_SECONDS = 60 * 60
LOGBOOK_TIMEOUT_SECONDS = 30 * 60

_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    frequency TEXT NOT NULL DEFAULT 'weekly',
    interval_hours INTEGER NOT NULL DEFAULT 24,
    time TEXT NOT NULL DEFAULT '09:00',
    weekdays_json TEXT NOT NULL DEFAULT '[0]',
    day INTEGER NOT NULL DEFAULT 1,
    run_after_refresh INTEGER NOT NULL DEFAULT 0,
    config_json TEXT NOT NULL DEFAULT '{}',
    enabled_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    chain_pending INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS task_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    task_kind TEXT NOT NULL,
    trigger TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL DEFAULT '',
    pid INTEGER NOT NULL DEFAULT 0,
    summary TEXT NOT NULL DEFAULT '',
    metrics_json TEXT NOT NULL DEFAULT '{}',
    artifacts_json TEXT NOT NULL DEFAULT '[]',
    error TEXT NOT NULL DEFAULT '',
    log_path TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_task_runs_task_id ON task_runs (task_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_task_runs_status ON task_runs (status, id DESC);
"""

TASK_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "id": "mine-lps",
        "kind": "mine_inbox",
        "name": "Scan emails for LPs",
        "description": (
            "Mine institutional LPs, family offices, endowments, fund-of-funds, and fundraising "
            "decisions into a 4-tab Excel workbook, CSV, and audit report."
        ),
        "frequency": "weekly",
        "interval_hours": 24,
        "time": "10:00",
        "weekdays": [0],
        "day": 1,
        "run_after_refresh": True,
        "config": {
            "preset": "lps",
            "out_slug": "scheduled-lps",
            "max_groups": 1200,
            "min_score": 15,
            "owner_only": False,
        },
    },
    {
        "id": "mine-angels-founders",
        "kind": "mine_inbox",
        "name": "Scan emails for Angels & Founders",
        "description": (
            "Track startup founders pitching, investor updates, SAFEs, co-investors, and check/pass history."
        ),
        "frequency": "weekly",
        "interval_hours": 24,
        "time": "10:00",
        "weekdays": [0],
        "day": 1,
        "run_after_refresh": False,
        "config": {
            "preset": "angels-founders",
            "out_slug": "scheduled-angels-founders",
            "max_groups": 1200,
            "min_score": 15,
            "owner_only": False,
        },
    },
    {
        "id": "mine-recruiting",
        "kind": "mine_inbox",
        "name": "Scan emails for Recruiting",
        "description": (
            "Audit sourced candidates, referrals, interview feedback, offers, and external recruiters."
        ),
        "frequency": "weekly",
        "interval_hours": 24,
        "time": "09:00",
        "weekdays": [0, 3],
        "day": 1,
        "run_after_refresh": False,
        "config": {
            "preset": "recruiting",
            "out_slug": "scheduled-recruiting",
            "max_groups": 1200,
            "min_score": 15,
            "owner_only": False,
        },
    },
    {
        "id": "mine-job-hunting",
        "kind": "mine_inbox",
        "name": "Scan emails for Job Hunting",
        "description": (
            "Track inbound roles, hiring managers, recruiters, interviews, and compensation threads."
        ),
        "frequency": "weekly",
        "interval_hours": 24,
        "time": "09:00",
        "weekdays": [0],
        "day": 1,
        "run_after_refresh": False,
        "config": {
            "preset": "job-hunting",
            "out_slug": "scheduled-job-hunting",
            "max_groups": 1200,
            "min_score": 15,
            "owner_only": False,
        },
    },
    {
        "id": "mine-custom",
        "kind": "mine_inbox",
        "name": "Custom Inbox Mining",
        "description": (
            "Mine Gmail for any custom topic, alumni group, customer segment, or domain using FTS5 queries."
        ),
        "frequency": "weekly",
        "interval_hours": 24,
        "time": "10:00",
        "weekdays": [0],
        "day": 1,
        "run_after_refresh": False,
        "config": {
            "preset": "custom",
            "topic": "",
            "queries": [],
            "out_slug": "scheduled-custom",
            "max_groups": 600,
            "min_score": 15,
            "owner_only": False,
        },
    },
    {
        "id": "logbook-refresh",
        "kind": "logbook_refresh",
        "name": "Refresh Logbooks",
        "description": (
            "Append new Gmail, iMessage, and WhatsApp messages to your saved Logbooks locally at $0 cost."
        ),
        "frequency": "daily",
        "interval_hours": 24,
        "time": "08:00",
        "weekdays": [0],
        "day": 1,
        "run_after_refresh": False,
        "config": {},
    },
    {
        "id": "agent-prompt",
        "kind": "agent_prompt",
        "name": "Custom Agent Prompt",
        "description": (
            "Run a recurring Powerpacks agent prompt locally and save its Markdown report as an artifact."
        ),
        "frequency": "weekly",
        "interval_hours": 24,
        "time": "09:00",
        "weekdays": [0],
        "day": 1,
        "run_after_refresh": False,
        "config": {
            "prompt": "",
        },
    },
)


# ---------------------------------------------------------------- records


@dataclass(frozen=True)
class TaskArtifact:
    label: str
    path: str
    kind: str  # "table" | "markdown" | "json" | "text"


@dataclass(frozen=True)
class ScheduledTask:
    id: str
    kind: TaskKind
    name: str
    description: str = ""
    enabled: bool = True
    frequency: TaskFrequency = "weekly"
    interval_hours: int = 24
    time: str = "09:00"
    weekdays: tuple[int, ...] = (0,)
    day: int = 1
    run_after_refresh: bool = False
    config: dict[str, Any] = field(default_factory=dict)
    enabled_at: str = ""
    created_at: str = ""
    updated_at: str = ""


@dataclass(frozen=True)
class TaskRun:
    id: int
    task_id: str
    task_kind: TaskKind
    trigger: TaskTrigger
    status: TaskRunStatus
    started_at: str
    finished_at: str = ""
    pid: int = 0
    summary: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)
    artifacts: list[TaskArtifact] = field(default_factory=list)
    error: str = ""
    log_path: str = ""


def now() -> datetime:
    return daily.now()


def _iso(moment: datetime) -> str:
    return moment.astimezone().isoformat(timespec="seconds")


def _parse(stamp: str) -> datetime | None:
    try:
        return datetime.fromisoformat(stamp).astimezone() if stamp else None
    except ValueError:
        return None


def _clock(time_str: str) -> str:
    hour, minute = (int(part) for part in time_str.split(":"))
    return f"{hour % 12 or 12}:{minute:02d} {'AM' if hour < 12 else 'PM'}"


def sanitize_slug(raw: str, fallback: str = "scheduled-task") -> str:
    """Make a filesystem-safe slug that never trips artifacts.py blocked filename checks."""
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", (raw or "").strip().lower()).strip("-_")
    if not cleaned:
        cleaned = fallback
    lowered = cleaned.lower()
    for blocked in (*BLOCKED_FILENAME_FRAGMENTS, *BLOCKED_PATH_PARTS):
        token = blocked.lstrip(".")
        if token and token in lowered:
            cleaned = re.sub(re.escape(token), "item", cleaned, flags=re.IGNORECASE)
            lowered = cleaned.lower()
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-_")
    return (cleaned or fallback)[:64]


def _normalize_weekdays(raw: Any) -> tuple[int, ...]:
    if raw is None:
        return (0,)
    if not isinstance(raw, (list, tuple)):
        raise ValueError("Weekdays must be a list of integers from 0 (Monday) to 6 (Sunday).")
    cleaned: list[int] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, int):
            try:
                item = int(item)
            except (TypeError, ValueError) as exc:
                raise ValueError("Each weekday must be an integer from 0 (Monday) to 6 (Sunday).") from exc
        if not 0 <= item <= 6:
            raise ValueError("Each weekday must be between 0 (Monday) and 6 (Sunday).")
        if item not in cleaned:
            cleaned.append(item)
    if not cleaned:
        raise ValueError("Select at least one day of the week.")
    return tuple(sorted(cleaned))


def _normalize_config(kind: TaskKind, raw: Any, *, name: str = "") -> dict[str, Any]:
    cfg = dict(raw) if isinstance(raw, dict) else {}
    if kind == "mine_inbox":
        preset = str(cfg.get("preset") or "lps").strip()
        if preset not in MINE_PRESETS:
            raise ValueError(f"Unknown inbox mining preset: {preset!r}.")
        topic = str(cfg.get("topic") or "").strip()
        raw_queries = cfg.get("queries")
        queries: list[str] = []
        if isinstance(raw_queries, str):
            queries = [line.strip() for line in raw_queries.splitlines() if line.strip()]
        elif isinstance(raw_queries, list):
            queries = [str(item).strip() for item in raw_queries if str(item).strip()]
        domains_regex = str(cfg.get("domains_regex") or "").strip()
        if preset == "custom" and not (topic or queries or domains_regex):
            raise ValueError("Custom inbox mining requires a topic, at least one FTS5 query, or a domain regex.")
        after = str(cfg.get("after") or "").strip()
        if after and _DATE_RE.fullmatch(after) is None:
            raise ValueError("After date must be YYYY-MM-DD.")
        before = str(cfg.get("before") or "").strip()
        if before and _DATE_RE.fullmatch(before) is None:
            raise ValueError("Before date must be YYYY-MM-DD.")
        try:
            max_groups = int(cfg.get("max_groups", 1200))
        except (TypeError, ValueError) as exc:
            raise ValueError("Max groups must be an integer.") from exc
        if not 1 <= max_groups <= 5000:
            raise ValueError("Max groups must be between 1 and 5000.")
        try:
            min_score = int(cfg.get("min_score", 15))
        except (TypeError, ValueError) as exc:
            raise ValueError("Min score must be an integer.") from exc
        if not 0 <= min_score <= 1000:
            raise ValueError("Min score must be between 0 and 1000.")
        owner_only = bool(cfg.get("owner_only", False))
        default_slug = f"scheduled-{preset}" if preset != "custom" else sanitize_slug(name or topic, "scheduled-custom")
        out_slug = sanitize_slug(str(cfg.get("out_slug") or default_slug), default_slug)
        normalized: dict[str, Any] = {
            "preset": preset,
            "out_slug": out_slug,
            "max_groups": max_groups,
            "min_score": min_score,
            "owner_only": owner_only,
        }
        if topic:
            normalized["topic"] = topic
        if queries:
            normalized["queries"] = queries
        if domains_regex:
            normalized["domains_regex"] = domains_regex
        if after:
            normalized["after"] = after
        if before:
            normalized["before"] = before
        return normalized
    if kind == "agent_prompt":
        prompt = str(cfg.get("prompt") or "").strip()
        if not prompt:
            raise ValueError("Agent prompt cannot be empty.")
        return {"prompt": prompt}
    return {}


def _validate_task_fields(
    *,
    kind: Any,
    name: Any,
    description: Any,
    enabled: Any,
    frequency: Any,
    interval_hours: Any,
    time_str: Any,
    weekdays: Any,
    day: Any,
    run_after_refresh: Any,
    config: Any,
) -> dict[str, Any]:
    if kind not in TASK_KINDS:
        raise ValueError(f"Task kind must be one of: {', '.join(TASK_KINDS)}.")
    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("Task name is required.")
    if len(clean_name) > 120:
        raise ValueError("Task name must be 120 characters or fewer.")
    clean_desc = str(description or "").strip()[:500]
    if frequency not in TASK_FREQUENCIES:
        raise ValueError(f"Frequency must be one of: {', '.join(TASK_FREQUENCIES)}.")
    try:
        clean_interval = int(interval_hours)
    except (TypeError, ValueError) as exc:
        raise ValueError("Interval hours must be an integer between 1 and 168.") from exc
    if not 1 <= clean_interval <= 168:
        raise ValueError("Interval hours must be between 1 and 168.")
    clean_time = str(time_str or "09:00").strip()
    if _TIME_RE.fullmatch(clean_time) is None:
        raise ValueError("Time must be HH:MM in 24-hour time.")
    clean_weekdays = _normalize_weekdays(weekdays)
    try:
        clean_day = int(day)
    except (TypeError, ValueError) as exc:
        raise ValueError("Day of the month must be between 1 and 31.") from exc
    if not 1 <= clean_day <= 31:
        raise ValueError("Day of the month must be between 1 and 31.")
    clean_config = _normalize_config(kind, config, name=clean_name)
    return {
        "kind": kind,
        "name": clean_name,
        "description": clean_desc,
        "enabled": bool(enabled),
        "frequency": frequency,
        "interval_hours": clean_interval,
        "time": clean_time,
        "weekdays": clean_weekdays,
        "day": clean_day,
        "run_after_refresh": bool(run_after_refresh),
        "config": clean_config,
    }


# ---------------------------------------------------------------- cadence math


def _slot_on(date: datetime, task: ScheduledTask) -> datetime | None:
    """Return the scheduled moment on `date`'s calendar day, or None if skipped."""
    if task.frequency == "weekdays" and date.weekday() > 4:
        return None
    if task.frequency == "weekly" and date.weekday() not in task.weekdays:
        return None
    if task.frequency == "monthly":
        last_day = calendar.monthrange(date.year, date.month)[1]
        if date.day != min(task.day, last_day):
            return None
    hour, minute = (int(part) for part in task.time.split(":"))
    return date.replace(hour=hour, minute=minute, second=0, microsecond=0)


def _next_calendar_slot(moment: datetime, task: ScheduledTask) -> datetime | None:
    for ahead in range(63):
        slot = _slot_on(moment + timedelta(days=ahead), task)
        if slot is not None and slot > moment:
            return slot
    return None


def _latest_calendar_slot(moment: datetime, task: ScheduledTask) -> datetime | None:
    for back in range(35):
        slot = _slot_on(moment - timedelta(days=back), task)
        if slot is not None and slot <= moment:
            return slot
    return None


def due(moment: datetime, task: ScheduledTask, last_started: datetime | None) -> bool:
    """Whether `task` should start a scheduled run at `moment`."""
    if not task.enabled:
        return False
    enabled_at = _parse(task.enabled_at)
    if task.frequency == "interval":
        anchors = [stamp for stamp in (last_started, enabled_at) if stamp is not None]
        if not anchors:
            return True
        target = max(anchors) + timedelta(hours=task.interval_hours)
        return moment >= target

    slot = _latest_calendar_slot(moment, task)
    if slot is None:
        return False
    since = [stamp for stamp in (last_started, enabled_at) if stamp is not None]
    if since and max(since) >= slot:
        return False
    upcoming = _next_calendar_slot(moment, task)
    return upcoming is None or upcoming - moment >= CATCH_UP_WINDOW


def next_run_at(moment: datetime, task: ScheduledTask, last_started: datetime | None) -> datetime | None:
    """Return the next scheduled run time for `task`, or None if disabled."""
    if not task.enabled:
        return None
    if task.frequency == "interval":
        anchors = [stamp for stamp in (last_started, _parse(task.enabled_at)) if stamp is not None]
        if not anchors:
            return moment
        target = max(anchors) + timedelta(hours=task.interval_hours)
        return moment if moment >= target else target

    if due(moment, task, last_started):
        return moment
    return _next_calendar_slot(moment, task)


def schedule_summary(task: ScheduledTask) -> str:
    """Human-readable cadence summary, e.g. 'Mon, Thu at 9:00 AM + after refresh'."""
    if task.frequency == "interval":
        base = "Every hour" if task.interval_hours == 1 else f"Every {task.interval_hours} hours"
    elif task.frequency == "daily":
        base = f"Daily at {_clock(task.time)}"
    elif task.frequency == "weekdays":
        base = f"Weekdays at {_clock(task.time)}"
    elif task.frequency == "weekly":
        days = ", ".join(SHORT_WEEKDAYS[d] for d in sorted(task.weekdays))
        base = f"{days} at {_clock(task.time)}"
    else:
        base = f"Monthly on the {daily.ordinal(task.day)} at {_clock(task.time)}"
    return f"{base} + after refresh" if task.run_after_refresh else base


# ---------------------------------------------------------------- sqlite store


def _connect(root: Path) -> sqlite3.Connection:
    path = root / DATABASE
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    # Forward-compatible migration if an existing DB predates chain_pending
    cols = {row[1] for row in conn.execute("PRAGMA table_info(tasks)")}
    if "chain_pending" not in cols:
        conn.execute("ALTER TABLE tasks ADD COLUMN chain_pending INTEGER NOT NULL DEFAULT 0")
    return conn


def _decode_task(row: sqlite3.Row) -> ScheduledTask:
    raw_days = json.loads(row["weekdays_json"] or "[0]")
    weekdays = tuple(sorted({int(d) for d in raw_days if 0 <= int(d) <= 6})) or (0,)
    raw_cfg = json.loads(row["config_json"] or "{}")
    return ScheduledTask(
        id=str(row["id"]),
        kind=row["kind"],
        name=str(row["name"]),
        description=str(row["description"] or ""),
        enabled=bool(row["enabled"]),
        frequency=row["frequency"],
        interval_hours=int(row["interval_hours"]),
        time=str(row["time"]),
        weekdays=weekdays,
        day=int(row["day"]),
        run_after_refresh=bool(row["run_after_refresh"]),
        config=raw_cfg if isinstance(raw_cfg, dict) else {},
        enabled_at=str(row["enabled_at"] or ""),
        created_at=str(row["created_at"] or ""),
        updated_at=str(row["updated_at"] or ""),
    )


def _decode_run(row: sqlite3.Row) -> TaskRun:
    raw_metrics = json.loads(row["metrics_json"] or "{}")
    raw_artifacts = json.loads(row["artifacts_json"] or "[]")
    artifacts = [
        TaskArtifact(
            label=str(item.get("label") or Path(str(item.get("path") or "")).name),
            path=str(item.get("path") or ""),
            kind=str(item.get("kind") or "text"),
        )
        for item in raw_artifacts
        if isinstance(item, dict) and item.get("path")
    ]
    return TaskRun(
        id=int(row["id"]),
        task_id=str(row["task_id"]),
        task_kind=row["task_kind"],
        trigger=row["trigger"],
        status=row["status"],
        started_at=str(row["started_at"] or ""),
        finished_at=str(row["finished_at"] or ""),
        pid=int(row["pid"] or 0),
        summary=str(row["summary"] or ""),
        metrics=raw_metrics if isinstance(raw_metrics, dict) else {},
        artifacts=artifacts,
        error=str(row["error"] or ""),
        log_path=str(row["log_path"] or ""),
    )


def list_tasks(root: Path) -> list[ScheduledTask]:
    with closing(_connect(root)) as conn:
        rows = conn.execute("SELECT * FROM tasks ORDER BY created_at ASC, id ASC").fetchall()
    return [_decode_task(row) for row in rows]


def get_task(root: Path, task_id: str) -> ScheduledTask | None:
    with closing(_connect(root)) as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return _decode_task(row) if row else None


def create_task(root: Path, payload: dict[str, Any]) -> ScheduledTask:
    fields = _validate_task_fields(
        kind=payload.get("kind"),
        name=payload.get("name"),
        description=payload.get("description", ""),
        enabled=payload.get("enabled", True),
        frequency=payload.get("frequency", "weekly"),
        interval_hours=payload.get("interval_hours", 24),
        time_str=payload.get("time", "09:00"),
        weekdays=payload.get("weekdays", [0]),
        day=payload.get("day", 1),
        run_after_refresh=payload.get("run_after_refresh", False),
        config=payload.get("config", {}),
    )
    stamp = _iso(now())
    enabled_at = stamp if fields["enabled"] else ""
    slug = sanitize_slug(fields["name"], "task")[:28]
    task_id = f"{slug}-{uuid.uuid4().hex[:8]}"
    with closing(_connect(root)) as conn, conn:
        conn.execute(
            """
            INSERT INTO tasks (
                id, kind, name, description, enabled, frequency, interval_hours,
                time, weekdays_json, day, run_after_refresh, config_json,
                enabled_at, created_at, updated_at, chain_pending
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                task_id,
                fields["kind"],
                fields["name"],
                fields["description"],
                int(fields["enabled"]),
                fields["frequency"],
                fields["interval_hours"],
                fields["time"],
                json.dumps(list(fields["weekdays"])),
                fields["day"],
                int(fields["run_after_refresh"]),
                json.dumps(fields["config"]),
                enabled_at,
                stamp,
                stamp,
            ),
        )
    task = get_task(root, task_id)
    assert task is not None
    return task


def update_task(root: Path, task_id: str, payload: dict[str, Any]) -> ScheduledTask:
    existing = get_task(root, task_id)
    if existing is None:
        raise KeyError(f"Task not found: {task_id}")
    merged = _validate_task_fields(
        kind=payload.get("kind", existing.kind),
        name=payload.get("name", existing.name),
        description=payload.get("description", existing.description),
        enabled=payload.get("enabled", existing.enabled),
        frequency=payload.get("frequency", existing.frequency),
        interval_hours=payload.get("interval_hours", existing.interval_hours),
        time_str=payload.get("time", existing.time),
        weekdays=payload.get("weekdays", list(existing.weekdays)),
        day=payload.get("day", existing.day),
        run_after_refresh=payload.get("run_after_refresh", existing.run_after_refresh),
        config=payload.get("config", existing.config),
    )
    moved = (
        merged["frequency"],
        merged["interval_hours"],
        merged["weekdays"],
        merged["day"],
    ) != (
        existing.frequency,
        existing.interval_hours,
        existing.weekdays,
        existing.day,
    )
    stamp = _iso(now())
    keep_enabled_at = existing.enabled and merged["enabled"] and bool(existing.enabled_at) and not moved
    enabled_at = existing.enabled_at if keep_enabled_at else (stamp if merged["enabled"] else "")
    with closing(_connect(root)) as conn, conn:
        conn.execute(
            """
            UPDATE tasks SET
                kind = ?, name = ?, description = ?, enabled = ?,
                frequency = ?, interval_hours = ?, time = ?, weekdays_json = ?,
                day = ?, run_after_refresh = ?, config_json = ?,
                enabled_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                merged["kind"],
                merged["name"],
                merged["description"],
                int(merged["enabled"]),
                merged["frequency"],
                merged["interval_hours"],
                merged["time"],
                json.dumps(list(merged["weekdays"])),
                merged["day"],
                int(merged["run_after_refresh"]),
                json.dumps(merged["config"]),
                enabled_at,
                stamp,
                task_id,
            ),
        )
    updated = get_task(root, task_id)
    assert updated is not None
    return updated


def delete_task(root: Path, task_id: str) -> bool:
    existing = get_task(root, task_id)
    if existing is None:
        return False
    # Cancel any active run before removing the task definition.
    stop_task(root, task_id)
    with closing(_connect(root)) as conn, conn:
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    return True


def list_runs(root: Path, *, task_id: str | None = None, limit: int = MAX_RUNS) -> list[TaskRun]:
    with closing(_connect(root)) as conn:
        if task_id:
            rows = conn.execute(
                "SELECT * FROM task_runs WHERE task_id = ? ORDER BY id DESC LIMIT ?",
                (task_id, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM task_runs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
    return [_decode_run(row) for row in rows]


def get_run(root: Path, run_id: int) -> TaskRun | None:
    with closing(_connect(root)) as conn:
        row = conn.execute("SELECT * FROM task_runs WHERE id = ?", (run_id,)).fetchone()
    return _decode_run(row) if row else None


def _insert_run(root: Path, task: ScheduledTask, trigger: TaskTrigger) -> int:
    with closing(_connect(root)) as conn, conn:
        cursor = conn.execute(
            """
            INSERT INTO task_runs (task_id, task_kind, trigger, status, started_at)
            VALUES (?, ?, ?, 'running', ?)
            """,
            (task.id, task.kind, trigger, _iso(now())),
        )
        return int(cursor.lastrowid or 0)


def _update_run(root: Path, run_id: int, *, only_if_running: bool = False, **values: Any) -> None:
    encoded: dict[str, Any] = {}
    for key, value in values.items():
        if key == "metrics":
            encoded["metrics_json"] = json.dumps(value)
        elif key == "artifacts":
            encoded["artifacts_json"] = json.dumps(
                [asdict(item) if isinstance(item, TaskArtifact) else item for item in value]
            )
        else:
            encoded[key] = value
    if not encoded:
        return
    assignments = ", ".join(f"{key} = ?" for key in encoded)
    sql = f"UPDATE task_runs SET {assignments} WHERE id = ?"
    params: list[Any] = [*encoded.values(), run_id]
    if only_if_running:
        sql += " AND status = 'running'"
    with closing(_connect(root)) as conn, conn:
        conn.execute(sql, params)


def last_started_for(root: Path, task_id: str) -> datetime | None:
    runs = list_runs(root, task_id=task_id, limit=1)
    return _parse(runs[0].started_at) if runs else None


# ---------------------------------------------------------------- concurrency & lifecycle


def reconcile(root: Path) -> None:
    """Close any task run whose detached process is no longer alive."""
    if not (root / DATABASE).exists():
        return
    with closing(_connect(root)) as conn:
        rows = conn.execute("SELECT * FROM task_runs WHERE status = 'running'").fetchall()
    for row in rows:
        run = _decode_run(row)
        if not alive(run.pid):
            started = _parse(run.started_at)
            if run.pid == 0 and started and now() - started < timedelta(minutes=2):
                continue
            _update_run(
                root,
                run.id,
                only_if_running=True,
                status="failed",
                finished_at=_iso(now()),
                summary="Stopped before finishing",
                error="The task stopped before it finished (the app closed or restarted).",
            )


def running_runs(root: Path) -> list[TaskRun]:
    reconcile(root)
    if not (root / DATABASE).exists():
        return []
    with closing(_connect(root)) as conn:
        rows = conn.execute("SELECT * FROM task_runs WHERE status = 'running' ORDER BY id DESC").fetchall()
    return [_decode_run(row) for row in rows]


def _needs_refresh_exclusion(kind: TaskKind) -> bool:
    return kind in ("mine_inbox", "logbook_refresh")


def _refresh_busy(root: Path) -> bool:
    return daily.running(root) is not None or daily.setup_busy(root)


def start_task(root: Path, task_id: str, trigger: TaskTrigger = "manual") -> TaskRun:
    """Start one custom task in a detached subprocess, enforcing safety & concurrency locks."""
    task = get_task(root, task_id)
    if task is None:
        raise KeyError(f"Task not found: {task_id}")
    active = running_runs(root)
    for run in active:
        if run.task_id == task_id:
            return run
    if len(active) >= MAX_CONCURRENT_CUSTOM:
        raise RuntimeError("Another scheduled task is currently running. Wait for it to finish or stop it first.")
    if _needs_refresh_exclusion(task.kind) and _refresh_busy(root):
        raise RuntimeError("Network Refresh or an import is currently running. Try again once it finishes.")

    run_id = _insert_run(root, task, trigger)
    log_dir = root / DIRECTORY / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"run-{run_id}.log"
    rel_log = log_path.relative_to(root).as_posix()
    env = {**os.environ, "POWERPACKS_DESKTOP": "1"}
    with log_path.open("ab") as out:
        child = subprocess.Popen(
            [
                daily.project_python(root),
                "-m",
                "packs.ingestion.primitives.refresh.scheduler",
                "run",
                "--run-id",
                str(run_id),
                "--root",
                str(root),
            ],
            cwd=root,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=out,
            start_new_session=True,
        )
    _update_run(root, run_id, pid=child.pid, log_path=rel_log)
    threading.Thread(target=child.wait, daemon=True).start()
    created = get_run(root, run_id)
    assert created is not None
    return created


def stop_task(root: Path, task_id: str) -> TaskRun | None:
    """Cancel a running custom task via process-group SIGTERM."""
    active = [run for run in running_runs(root) if run.task_id == task_id]
    if not active:
        return None
    run = active[0]
    if run.pid > 0 and run.pid != os.getpid():
        try:
            pgid = os.getpgid(run.pid)
            if pgid != os.getpgrp():
                os.killpg(pgid, signal.SIGTERM)
            else:
                os.kill(run.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except PermissionError:
            try:
                os.kill(run.pid, signal.SIGTERM)
            except OSError:
                pass
        except OSError:
            pass
    _update_run(
        root,
        run.id,
        status="cancelled",
        finished_at=_iso(now()),
        summary="Stopped by user",
        error="",
    )
    return get_run(root, run.id)


def _clear_chain_pending(root: Path, task_id: str) -> None:
    with closing(_connect(root)) as conn, conn:
        conn.execute("UPDATE tasks SET chain_pending = 0 WHERE id = ?", (task_id,))


def _next_chained_task(root: Path) -> ScheduledTask | None:
    if not (root / DATABASE).exists():
        return None
    with closing(_connect(root)) as conn:
        row = conn.execute(
            "SELECT * FROM tasks WHERE enabled = 1 AND run_after_refresh = 1 AND chain_pending = 1 "
            "ORDER BY created_at ASC, id ASC LIMIT 1"
        ).fetchone()
    return _decode_task(row) if row else None


def trigger_after_refresh(root: Path) -> list[TaskRun]:
    """Queue all enabled `run_after_refresh` tasks and start the first eligible one."""
    if not (root / DATABASE).exists():
        return []
    with closing(_connect(root)) as conn, conn:
        rows = conn.execute(
            "SELECT id FROM tasks WHERE enabled = 1 AND run_after_refresh = 1 ORDER BY created_at ASC, id ASC"
        ).fetchall()
        if not rows:
            return []
        conn.execute(
            "UPDATE tasks SET chain_pending = 1 WHERE enabled = 1 AND run_after_refresh = 1"
        )
    started = _drain_pending_chain(root)
    return [started] if started else []


def _drain_pending_chain(root: Path) -> TaskRun | None:
    if len(running_runs(root)) >= MAX_CONCURRENT_CUSTOM:
        return None
    candidate = _next_chained_task(root)
    if candidate is None:
        return None
    if _needs_refresh_exclusion(candidate.kind) and _refresh_busy(root):
        return None
    _clear_chain_pending(root, candidate.id)
    try:
        return start_task(root, candidate.id, trigger="chained")
    except (RuntimeError, KeyError):
        return None


def tick(root: Path) -> list[TaskRun]:
    """Called every minute from `daily.scheduler(root)`. Never raises."""
    if not (root / DATABASE).exists():
        return []
    active = running_runs(root)
    if len(active) >= MAX_CONCURRENT_CUSTOM:
        return []
    # Prioritize any queued post-refresh chained task first.
    chained = _drain_pending_chain(root)
    if chained is not None:
        return [chained]

    moment = now()
    for task in list_tasks(root):
        if not task.enabled:
            continue
        if _needs_refresh_exclusion(task.kind) and _refresh_busy(root):
            continue
        if due(moment, task, last_started_for(root, task.id)):
            try:
                run = start_task(root, task.id, trigger="scheduled")
                return [run]
            except (RuntimeError, KeyError):
                continue
    return []


# ---------------------------------------------------------------- artifact discovery & estimation


def discover_artifacts(root: Path, out_dir: Path) -> list[TaskArtifact]:
    """Discover safe `.xlsx`, `.csv`, and `.md` artifacts under `out_dir` as `.powerpacks/...` paths."""
    if not out_dir.is_dir():
        return []
    root_resolved = root.resolve()
    pp_root = (root_resolved / ".powerpacks").resolve()
    artifacts: list[TaskArtifact] = []
    # Ordered for best user presentation: workbook -> main csv -> decisions csv -> markdown report
    priority = {".xlsx": 0, ".csv": 1, ".md": 2, ".markdown": 2}
    candidates = [
        path
        for path in out_dir.iterdir()
        if path.is_file() and path.suffix.lower() in priority
    ]
    candidates.sort(key=lambda p: (priority[p.suffix.lower()], p.name.lower()))
    for path in candidates:
        resolved = path.resolve()
        try:
            rel_pp = resolved.relative_to(pp_root)
        except ValueError:
            continue
        if {part.lower() for part in rel_pp.parts} & BLOCKED_PATH_PARTS:
            continue
        name_lower = resolved.name.lower()
        if any(frag in name_lower for frag in BLOCKED_FILENAME_FRAGMENTS):
            continue
        ext = resolved.suffix.lower()
        rel_path = ".powerpacks/" + rel_pp.as_posix()
        if ext == ".xlsx":
            label = "Workbook (.xlsx)"
            kind = "table"
        elif ext == ".csv":
            label = "Decisions (.csv)" if "decisions" in name_lower else "Table (.csv)"
            kind = "table"
        else:
            label = "Audit Report (.md)" if "audit" in name_lower else "Report (.md)"
            kind = "markdown"
        artifacts.append(TaskArtifact(label=label, path=rel_path, kind=kind))
    return artifacts


def estimate_mine_inbox(root: Path, config: dict[str, Any]) -> dict[str, Any]:
    """Read-only, zero-LLM-cost dry-run estimate for a `mine_inbox` configuration."""
    from packs.ingestion.primitives.discover.gmail.msgvault import mine

    del root  # msgvault db is resolved via mine.resolve_db_path()
    try:
        normalized = _normalize_config("mine_inbox", config)
    except ValueError as exc:
        return {
            "ok": False,
            "archive_exists": False,
            "discover_summary": {},
            "selected_groups_for_classify": 0,
            "estimated_usd_approx": 0.0,
            "error": str(exc),
        }

    db_path = mine.resolve_db_path()
    if not db_path.exists():
        return {
            "ok": False,
            "archive_exists": False,
            "discover_summary": {},
            "selected_groups_for_classify": 0,
            "estimated_usd_approx": 0.0,
            "error": "Local Gmail archive (msgvault.db) not found. Sync Gmail on Accounts first.",
        }

    try:
        disc = mine.run_discover(
            db_path=db_path,
            preset_name=normalized["preset"],
            extra_queries=normalized.get("queries") or [],
            domains_regex=normalized.get("domains_regex"),
            after=normalized.get("after"),
            before=normalized.get("before"),
        )
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "archive_exists": True,
            "discover_summary": {},
            "selected_groups_for_classify": 0,
            "estimated_usd_approx": 0.0,
            "error": f"Discovery failed: {exc}",
        }

    summary = disc.get("summary") or {}
    query_errors = summary.get("query_errors") or []
    if query_errors:
        return {
            "ok": False,
            "archive_exists": True,
            "discover_summary": summary,
            "selected_groups_for_classify": 0,
            "estimated_usd_approx": 0.0,
            "error": f"FTS5 query error: {query_errors[0]}",
        }

    min_score = int(normalized.get("min_score", 15))
    max_groups = int(normalized.get("max_groups", 1200))
    owner_only = bool(normalized.get("owner_only", False))
    selected = [
        group
        for group in disc.get("groups", [])
        if group.get("score", 0) >= min_score and (not owner_only or group.get("owner_engaged"))
    ][:max_groups]
    est_in = len(selected) * 1650
    est_out = len(selected) * 320
    est_usd = round((est_in / 1_000_000) * 0.25 + (est_out / 1_000_000) * 1.50, 3)
    return {
        "ok": True,
        "archive_exists": True,
        "discover_summary": summary,
        "selected_groups_for_classify": len(selected),
        "estimated_usd_approx": est_usd,
    }


def read_run_log(root: Path, run_id: int, max_lines: int = MAX_LOG_LINES) -> dict[str, Any] | None:
    run = get_run(root, run_id)
    if run is None:
        return None
    if not run.log_path:
        return {"run_id": run_id, "path": "", "lines": [], "truncated": False}
    candidate = Path(run.log_path)
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        resolved = candidate.resolve()
        resolved.relative_to((root / ".powerpacks").resolve())
    except (OSError, ValueError):
        return {"run_id": run_id, "path": run.log_path, "lines": [], "truncated": False}
    if not resolved.is_file():
        return {"run_id": run_id, "path": run.log_path, "lines": [], "truncated": False}
    text = resolved.read_text(encoding="utf-8", errors="replace")
    all_lines = text.splitlines()
    truncated = len(all_lines) > max_lines
    return {
        "run_id": run_id,
        "path": run.log_path,
        "lines": all_lines[-max_lines:],
        "truncated": truncated,
    }


# ---------------------------------------------------------------- executors (child)


def _read_mine_meta(out_dir: Path, slug: str) -> dict[str, Any]:
    candidates = [out_dir / f"{slug}_meta.json", out_dir / "_meta.json"]
    candidates.extend(sorted(out_dir.glob("*_meta.json")))
    for path in candidates:
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except (OSError, json.JSONDecodeError):
                continue
    return {}


def _parse_trailing_json(stdout: str) -> dict[str, Any]:
    text = stdout.strip()
    if not text:
        return {}
    start = text.rfind("\n{")
    chunk = text[start + 1 :] if start != -1 else text
    try:
        parsed = json.loads(chunk)
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


def _execute_mine_inbox(root: Path, task: ScheduledTask, run_id: int) -> tuple[TaskRunStatus, str, dict[str, Any], list[TaskArtifact], str]:
    cfg = task.config
    preset = str(cfg.get("preset") or "lps")
    slug = sanitize_slug(str(cfg.get("out_slug") or f"scheduled-{preset}"), f"scheduled-{preset}")
    out_dir = root / EXPORTS_ROOT / slug / f"run-{run_id}"
    out_dir.mkdir(parents=True, exist_ok=True)

    command = [
        daily.project_python(root),
        "-m",
        "packs.ingestion.primitives.discover.gmail.msgvault.mine",
        "run",
        "--preset",
        preset,
        "--out-dir",
        str(out_dir),
        "--slug",
        slug,
        "--allow-partial",
    ]
    if cfg.get("topic"):
        command.extend(["--topic", str(cfg["topic"])])
    for query in cfg.get("queries") or []:
        command.extend(["--query", str(query)])
    if cfg.get("domains_regex"):
        command.extend(["--domains-regex", str(cfg["domains_regex"])])
    if cfg.get("after"):
        command.extend(["--after", str(cfg["after"])])
    if cfg.get("before"):
        command.extend(["--before", str(cfg["before"])])
    if cfg.get("owner_only"):
        command.append("--owner-only")
    if cfg.get("max_groups") is not None:
        command.extend(["--max-groups", str(int(cfg["max_groups"]))])
    if cfg.get("min_score") is not None:
        command.extend(["--min-score", str(int(cfg["min_score"]))])

    completed = subprocess.run(
        command,
        cwd=root,
        env={**os.environ, "POWERPACKS_DESKTOP": "1"},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=MINE_TIMEOUT_SECONDS,
        check=False,
    )
    if completed.stdout:
        print(completed.stdout, flush=True)
    if completed.stderr:
        print(completed.stderr, file=sys.stderr, flush=True)

    artifacts = discover_artifacts(root, out_dir)
    meta = _read_mine_meta(out_dir, slug)
    tail = _parse_trailing_json(completed.stdout)
    classify_info = tail.get("classify") if isinstance(tail.get("classify"), dict) else {}
    build_info = tail.get("build") if isinstance(tail.get("build"), dict) else meta

    rows_written = int(build_info.get("verified_rows", meta.get("verified_rows", 0)) or 0)
    orgs_classified = int(
        classify_info.get("classified", classify_info.get("total_groups", rows_written)) or 0
    )
    est_usd = round((orgs_classified * 1650 / 1_000_000) * 0.25 + (orgs_classified * 320 / 1_000_000) * 1.50, 3)
    metrics: dict[str, Any] = {
        "preset": preset,
        "orgs_classified": orgs_classified,
        "rows_written": rows_written,
        "estimated_usd": est_usd,
        "decisions_rows": int(build_info.get("historical_decisions_rows", 0) or 0),
    }

    if completed.returncode != 0:
        err_msg = ""
        if isinstance(tail.get("error"), str) and tail["error"]:
            err_msg = tail["error"]
        else:
            lines = (completed.stderr or completed.stdout).strip().splitlines()
            err_msg = lines[-1] if lines else f"mine.py exited {completed.returncode}"
        return "failed", f"Inbox scan failed ({preset})", metrics, artifacts, err_msg

    failed_calls = int(classify_info.get("failed", 0) or 0)
    summary = f"{rows_written} verified rows ({orgs_classified} groups classified)"
    if failed_calls > 0:
        summary += f" · {failed_calls} groups skipped"
        return "needs_you", summary, metrics, artifacts, ""
    return "ok", summary, metrics, artifacts, ""


def _execute_logbook_refresh(root: Path) -> tuple[TaskRunStatus, str, dict[str, Any], list[TaskArtifact], str]:
    completed = subprocess.run(
        [daily.project_python(root), "-m", daily.LOGBOOK_REFRESH, "--root", str(root)],
        cwd=root,
        env={**os.environ, "POWERPACKS_DESKTOP": "1"},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=LOGBOOK_TIMEOUT_SECONDS,
        check=False,
    )
    if completed.stdout:
        print(completed.stdout, flush=True)
    if completed.stderr:
        print(completed.stderr, file=sys.stderr, flush=True)
    if completed.returncode != 0:
        lines = (completed.stderr or completed.stdout).strip().splitlines()
        err = lines[-1] if lines else f"logbook_refresh exited {completed.returncode}"
        return "failed", "Logbook refresh failed", {}, [], err
    tail_line = next((line.strip() for line in reversed(completed.stdout.splitlines()) if line.strip()), "")
    return "ok", tail_line or "Saved logbooks refreshed locally", {}, [], ""


def _codex_binary() -> str:
    from packs.powerset.primitives.install.controller import permission_app

    app = permission_app() if sys.platform == "darwin" else None
    bundled = Path(app) / "Contents/MacOS/codex" if app else None
    return str(bundled) if bundled and bundled.is_file() else "codex"


def _first_summary_line(markdown: str) -> str:
    for raw in markdown.splitlines():
        line = raw.strip().lstrip("#").strip(" -*")
        if line:
            return line[:160]
    return "Report saved"


def _execute_agent_prompt(root: Path, task: ScheduledTask, run_id: int) -> tuple[TaskRunStatus, str, dict[str, Any], list[TaskArtifact], str]:
    prompt = str(task.config.get("prompt") or "").strip()
    if not prompt:
        return "failed", "Empty agent prompt", {}, [], "Task has no prompt configured."
    slug = sanitize_slug(task.name, "agent-task")
    out_dir = root / EXPORTS_ROOT / slug / f"run-{run_id}"
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / "report.md"
    codex_home = root / CODEX_HOME
    codex_home.mkdir(parents=True, exist_ok=True)

    binary = _codex_binary()
    command = [
        binary,
        "-c",
        "cli_auth_credentials_store=file",
        "-c",
        "sandbox_workspace_write.network_access=true",
        "exec",
        "--skip-git-repo-check",
        "--sandbox",
        "workspace-write",
        "--add-dir",
        str((root / ".powerpacks").resolve()),
        "--add-dir",
        str(Path.home() / ".cache/uv"),
        "--add-dir",
        str(Path.home() / ".msgvault"),
        "--output-last-message",
        str(report_path),
        "-",
    ]
    try:
        completed = subprocess.run(
            command,
            cwd=root,
            env={**os.environ, "CODEX_HOME": str(codex_home), "POWERPACKS_DESKTOP": "1"},
            input=prompt.encode("utf-8"),
            capture_output=True,
            timeout=AGENT_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return "failed", "Agent run failed", {}, [], f"{type(exc).__name__}: {exc}"

    if completed.stdout:
        print(completed.stdout.decode("utf-8", errors="replace"), flush=True)
    if completed.stderr:
        print(completed.stderr.decode("utf-8", errors="replace"), file=sys.stderr, flush=True)

    text = report_path.read_text(encoding="utf-8", errors="replace").strip() if report_path.is_file() else ""
    if completed.returncode != 0 or not text:
        report_path.unlink(missing_ok=True)
        reason = (
            f"codex exited {completed.returncode}"
            if completed.returncode != 0
            else "agent produced an empty report"
        )
        return "failed", "Agent run did not finish", {}, [], reason

    artifacts = discover_artifacts(root, out_dir)
    metrics = {"report_chars": len(text)}
    return "ok", _first_summary_line(text), metrics, artifacts, ""


def run_once(root: Path, run_id: int) -> TaskRun:
    """Execute one `task_runs` row in the child process and record results."""
    run = get_run(root, run_id)
    if run is None:
        raise KeyError(f"Task run not found: {run_id}")
    task = get_task(root, run.task_id)
    if task is None:
        _update_run(
            root,
            run_id,
            only_if_running=True,
            status="failed",
            finished_at=_iso(now()),
            summary="Task deleted before run started",
            error=f"Task {run.task_id} no longer exists.",
        )
        updated = get_run(root, run_id)
        assert updated is not None
        return updated

    _update_run(root, run_id, only_if_running=True, pid=os.getpid())
    try:
        if task.kind == "mine_inbox":
            status, summary, metrics, artifacts, error = _execute_mine_inbox(root, task, run_id)
        elif task.kind == "logbook_refresh":
            status, summary, metrics, artifacts, error = _execute_logbook_refresh(root)
        else:
            status, summary, metrics, artifacts, error = _execute_agent_prompt(root, task, run_id)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        status, summary, metrics, artifacts, error = (
            "failed",
            "Task crashed",
            {},
            [],
            f"{type(exc).__name__}: {exc}",
        )

    _update_run(
        root,
        run_id,
        only_if_running=True,
        status=status,
        finished_at=_iso(now()),
        summary=summary,
        metrics=metrics,
        artifacts=artifacts,
        error=error,
    )
    # If more post-refresh tasks are queued, launch the next one now that this slot is free.
    if run.trigger == "chained":
        try:
            _drain_pending_chain(root)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    finished = get_run(root, run_id)
    assert finished is not None
    return finished


# ---------------------------------------------------------------- serialization & CLI


def serialize_task(root: Path, task: ScheduledTask, *, active_runs: dict[str, TaskRun], latest_runs: dict[str, TaskRun]) -> dict[str, Any]:
    active = active_runs.get(task.id)
    latest = latest_runs.get(task.id)
    last_ts = _parse(latest.started_at) if latest else None
    upcoming = next_run_at(now(), task, last_ts) if active is None else None
    return {
        "id": task.id,
        "kind": task.kind,
        "name": task.name,
        "description": task.description,
        "enabled": task.enabled,
        "frequency": task.frequency,
        "interval_hours": task.interval_hours,
        "time": task.time,
        "weekdays": list(task.weekdays),
        "day": task.day,
        "run_after_refresh": task.run_after_refresh,
        "config": task.config,
        "enabled_at": task.enabled_at,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
        "schedule_summary": schedule_summary(task),
        "next_run_at": upcoming.isoformat(timespec="seconds") if upcoming else None,
        "running_run": serialize_run(active, task.name) if active else None,
        "latest_run": serialize_run(latest, task.name) if latest else None,
    }


def serialize_run(run: TaskRun, task_name: str = "") -> dict[str, Any]:
    return {
        "id": run.id,
        "task_id": run.task_id,
        "task_name": task_name or run.task_id,
        "task_kind": run.task_kind,
        "trigger": run.trigger,
        "status": run.status,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
        "pid": run.pid,
        "summary": run.summary,
        "metrics": run.metrics,
        "artifacts": [asdict(a) for a in run.artifacts],
        "error": run.error,
        "log_path": run.log_path,
    }


def tasks_payload(root: Path) -> dict[str, Any]:
    reconcile(root)
    tasks = list_tasks(root)
    runs = list_runs(root, limit=MAX_RUNS)
    names = {task.id: task.name for task in tasks}
    active_by_task: dict[str, TaskRun] = {}
    latest_by_task: dict[str, TaskRun] = {}
    for run in runs:
        if run.task_id not in latest_by_task:
            latest_by_task[run.task_id] = run
        if run.status == "running" and run.task_id not in active_by_task:
            active_by_task[run.task_id] = run
    return {
        "tasks": [
            serialize_task(root, task, active_runs=active_by_task, latest_runs=latest_by_task)
            for task in tasks
        ],
        "runs": [serialize_run(run, names.get(run.task_id, run.task_id)) for run in runs],
        "templates": [dict(tpl) for tpl in TASK_TEMPLATES],
        "refresh_running": daily.running(root) is not None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Powerpacks multi-task scheduler runner.")
    parser.add_argument("command", choices=("run", "tick", "list"))
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--run-id", type=int, default=0)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    os.chdir(root)
    if args.command == "list":
        print(json.dumps(tasks_payload(root), indent=2))
        return 0
    if args.command == "tick":
        started = tick(root)
        print(json.dumps([serialize_run(run) for run in started], indent=2))
        return 0
    if not args.run_id:
        print("Error: --run-id is required for 'run'", file=sys.stderr)
        return 2
    run = run_once(root, args.run_id)
    return 1 if run.status == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
