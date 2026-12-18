"""Scheduled tasks' JSON routes: native Network Refresh (`daily.py`) + custom scheduled tasks (`scheduler.py`).

Legacy Network Refresh routes (preserved 100% backward-compatible):
GET  /tasks/api/refresh            settings, next run, the running run and past runs
POST /tasks/api/refresh/settings   enabled=true|false, time=HH:MM, frequency=daily|weekly|monthly,
                                   weekday=0-6 (0 is Monday), day=1-31 (each optional)
POST /tasks/api/refresh/run        start a refresh now (the running one when there is one)

Multi-task scheduler routes (JSON bodies):
GET  /tasks/api/tasks              { tasks, runs, templates, refresh_running }
POST /tasks/api/tasks              create a custom task
POST /tasks/api/tasks/estimate     read-only dry-run estimate for mine_inbox
POST /tasks/api/tasks/<id>         update a custom task
POST /tasks/api/tasks/<id>/delete  delete a custom task
POST /tasks/api/tasks/<id>/run     start a manual run of a custom task
POST /tasks/api/tasks/<id>/stop    cancel a running custom task
GET  /tasks/api/runs/<id>/log      last ~400 lines of a custom task run log
"""

from __future__ import annotations

import json
import re
import urllib.parse
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

from packs.ingestion.primitives.refresh import daily, scheduler

REFRESH_PATH = "/tasks/api/refresh"
SETTINGS_PATH = "/tasks/api/refresh/settings"
RUN_PATH = "/tasks/api/refresh/run"

TASKS_PATH = "/tasks/api/tasks"
ESTIMATE_PATH = "/tasks/api/tasks/estimate"
_TASK_ID_RE = re.compile(r"^/tasks/api/tasks/([A-Za-z0-9_-]+)$")
_TASK_ACTION_RE = re.compile(r"^/tasks/api/tasks/([A-Za-z0-9_-]+)/(delete|run|stop)$")
_RUN_LOG_RE = re.compile(r"^/tasks/api/runs/(\d+)/log$")
_MAX_BODY_BYTES = 256 * 1024


def refresh_payload(root: Path) -> dict[str, Any]:
    settings = daily.read_settings(root)
    current = daily.running(root)
    runs = daily.list_runs(root)
    last = daily._parse(runs[0].started_at) if runs else None
    upcoming = daily.next_run_at(daily.now(), settings, last)
    return {
        "settings": {"enabled": settings.enabled, "time": settings.time, "label": settings.label(),
                     "frequency": settings.frequency, "weekday": settings.weekday, "day": settings.day,
                     "summary": settings.summary()},
        "next_run_at": upcoming.isoformat(timespec="seconds") if upcoming and not current else None,
        "running": asdict(current) if current else None,
        "runs": [asdict(run) for run in runs],
    }


def _read_json_body(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    length = int(handler.headers.get("Content-Length") or 0)
    if length <= 0:
        return {}
    if length > _MAX_BODY_BYTES:
        raise ValueError("Request payload is too large.")
    raw = handler.rfile.read(length).decode("utf-8", errors="replace")
    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON payload: {exc.msg}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("JSON body must be an object.")
    return parsed


class TasksApi:
    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or Path.cwd()).resolve()

    def get(self, handler: BaseHTTPRequestHandler, parsed: urllib.parse.ParseResult) -> bool:
        path = parsed.path
        if path == REFRESH_PATH:
            _send_json(handler, refresh_payload(self.root))
            return True
        if path == TASKS_PATH:
            _send_json(handler, scheduler.tasks_payload(self.root))
            return True
        log_match = _RUN_LOG_RE.match(path)
        if log_match:
            run_id = int(log_match.group(1))
            payload = scheduler.read_run_log(self.root, run_id)
            if payload is None:
                _send_json(handler, {"error": f"Run {run_id} not found."}, HTTPStatus.NOT_FOUND)
            else:
                _send_json(handler, payload)
            return True
        return False

    def post(self, handler: BaseHTTPRequestHandler, parsed: urllib.parse.ParseResult) -> bool:
        path = parsed.path
        if path in (SETTINGS_PATH, RUN_PATH):
            return self._post_refresh(handler, path)
        if path == TASKS_PATH:
            return self._post_create_task(handler)
        if path == ESTIMATE_PATH:
            return self._post_estimate(handler)
        action_match = _TASK_ACTION_RE.match(path)
        if action_match:
            task_id, action = action_match.group(1), action_match.group(2)
            return self._post_task_action(handler, task_id, action)
        id_match = _TASK_ID_RE.match(path)
        if id_match:
            task_id = id_match.group(1)
            return self._post_update_task(handler, task_id)
        return False

    def _post_refresh(self, handler: BaseHTTPRequestHandler, path: str) -> bool:
        length = int(handler.headers.get("Content-Length") or 0)
        fields = {key: values[0] for key, values in urllib.parse.parse_qs(handler.rfile.read(length).decode()).items()}
        try:
            if path == SETTINGS_PATH:
                current = daily.read_settings(self.root)
                enabled = fields.get("enabled", str(current.enabled).lower()) == "true"
                daily.write_settings(self.root, enabled, fields.get("time") or current.time,
                                     fields.get("frequency") or None,  # type: ignore[arg-type]
                                     int(fields["weekday"]) if fields.get("weekday") else None,
                                     int(fields["day"]) if fields.get("day") else None)
            else:
                daily.start(self.root, "manual")
        except (ValueError, RuntimeError) as error:
            _send_json(handler, {"error": str(error)}, HTTPStatus.BAD_REQUEST)
            return True
        except Exception as error:  # noqa: BLE001 - the page shows why
            _send_json(handler, {"error": str(error)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return True
        _send_json(handler, refresh_payload(self.root))
        return True

    def _post_create_task(self, handler: BaseHTTPRequestHandler) -> bool:
        try:
            body = _read_json_body(handler)
            created = scheduler.create_task(self.root, body)
        except ValueError as error:
            _send_json(handler, {"error": str(error)}, HTTPStatus.BAD_REQUEST)
            return True
        except Exception as error:  # noqa: BLE001
            _send_json(handler, {"error": str(error)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return True
        state = scheduler.tasks_payload(self.root)
        task_item = next((t for t in state["tasks"] if t["id"] == created.id), None)
        _send_json(handler, {**state, "task": task_item}, HTTPStatus.CREATED)
        return True

    def _post_update_task(self, handler: BaseHTTPRequestHandler, task_id: str) -> bool:
        try:
            body = _read_json_body(handler)
            updated = scheduler.update_task(self.root, task_id, body)
        except KeyError as error:
            _send_json(handler, {"error": str(error)}, HTTPStatus.NOT_FOUND)
            return True
        except ValueError as error:
            _send_json(handler, {"error": str(error)}, HTTPStatus.BAD_REQUEST)
            return True
        except Exception as error:  # noqa: BLE001
            _send_json(handler, {"error": str(error)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return True
        state = scheduler.tasks_payload(self.root)
        task_item = next((t for t in state["tasks"] if t["id"] == updated.id), None)
        _send_json(handler, {**state, "task": task_item})
        return True

    def _post_task_action(self, handler: BaseHTTPRequestHandler, task_id: str, action: str) -> bool:
        # Drain any body cleanly
        length = int(handler.headers.get("Content-Length") or 0)
        if length > 0:
            handler.rfile.read(min(length, _MAX_BODY_BYTES))
        try:
            if action == "delete":
                if not scheduler.delete_task(self.root, task_id):
                    _send_json(handler, {"error": f"Task not found: {task_id}"}, HTTPStatus.NOT_FOUND)
                    return True
                _send_json(handler, {**scheduler.tasks_payload(self.root), "deleted": task_id})
                return True
            if action == "run":
                run = scheduler.start_task(self.root, task_id, trigger="manual")
                state = scheduler.tasks_payload(self.root)
                task = scheduler.get_task(self.root, task_id)
                _send_json(handler, {**state, "run": scheduler.serialize_run(run, task.name if task else task_id)})
                return True
            if action == "stop":
                task = scheduler.get_task(self.root, task_id)
                if task is None:
                    _send_json(handler, {"error": f"Task not found: {task_id}"}, HTTPStatus.NOT_FOUND)
                    return True
                stopped = scheduler.stop_task(self.root, task_id)
                state = scheduler.tasks_payload(self.root)
                _send_json(
                    handler,
                    {**state, "run": scheduler.serialize_run(stopped, task.name) if stopped else None},
                )
                return True
        except KeyError as error:
            _send_json(handler, {"error": str(error)}, HTTPStatus.NOT_FOUND)
            return True
        except (ValueError, RuntimeError) as error:
            _send_json(handler, {"error": str(error)}, HTTPStatus.BAD_REQUEST)
            return True
        except Exception as error:  # noqa: BLE001
            _send_json(handler, {"error": str(error)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return True
        return False

    def _post_estimate(self, handler: BaseHTTPRequestHandler) -> bool:
        try:
            body = _read_json_body(handler)
            cfg = body.get("config") if isinstance(body.get("config"), dict) else body
            result = scheduler.estimate_mine_inbox(self.root, cfg)
        except ValueError as error:
            _send_json(handler, {"error": str(error)}, HTTPStatus.BAD_REQUEST)
            return True
        except Exception as error:  # noqa: BLE001
            _send_json(handler, {"error": str(error)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return True
        _send_json(handler, result)
        return True


def _send_json(handler: BaseHTTPRequestHandler, payload: object, status: int = HTTPStatus.OK) -> None:
    body = json.dumps(payload).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)
