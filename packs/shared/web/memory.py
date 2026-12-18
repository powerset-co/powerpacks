"""HTTP routes for Opt-In Local Memory v2.

Dispatched in ``mounted_handler`` BEFORE ``store_lock`` so Memory never blocks
People, Review, or Searches, and never spawns any background work on server boot.
"""

from __future__ import annotations

import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import ParseResult, parse_qs, urlparse

from packs.memory import runner, search
from packs.memory.paths import SourcePaths

MAX_MEMORY_POST_BYTES = 4096

_GET_PATHS = frozenset({
    "/api/memory",
    "/api/memory/search",
    "/api/memory/person",
    "/api/memory/thread",
})
_POST_PATHS = frozenset({
    "/api/memory/build",
    "/api/memory/stop",
})


def _send_json(
    handler: BaseHTTPRequestHandler,
    payload: dict[str, object],
    status: HTTPStatus = HTTPStatus.OK,
) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.end_headers()
    handler.wfile.write(body)


def _parse_bool(raw: str) -> bool:
    return raw.strip().lower() in ("1", "true", "yes", "on")


class MemoryApi:
    """Self-contained HTTP API for ``/api/memory/*``."""

    def __init__(self, root: Path, *, paths: SourcePaths | None = None) -> None:
        self.root = root
        self.paths = paths

    def get(self, handler: BaseHTTPRequestHandler, parsed: ParseResult) -> bool:
        if parsed.path not in _GET_PATHS:
            return False
        query = parse_qs(parsed.query, keep_blank_values=True)
        try:
            if parsed.path == "/api/memory":
                _send_json(handler, runner.get_status(self.root, paths=self.paths))
                return True

            if parsed.path == "/api/memory/search":
                q = query.get("q", [""])[0][:500]
                scope = query.get("scope", ["all"])[0]
                channel = query.get("channel", ["all"])[0]
                include_automated = _parse_bool(query.get("include_automated", ["0"])[0])
                raw_limit = query.get("limit", ["25"])[0]
                try:
                    limit = int(raw_limit)
                except ValueError as exc:
                    raise ValueError("limit must be an integer") from exc
                payload = search.search_memory(
                    self.root,
                    q,
                    scope=scope,
                    channel=channel,
                    include_automated=include_automated,
                    limit=limit,
                )
                _send_json(handler, payload)
                return True

            if parsed.path == "/api/memory/person":
                parent_id = query.get("id", [""])[0].strip()
                if not parent_id:
                    _send_json(handler, {"error": "id is required"}, HTTPStatus.BAD_REQUEST)
                    return True
                detail = search.get_person_detail(self.root, parent_id)
                if detail is None:
                    _send_json(handler, {"error": "Person not found in Memory"}, HTTPStatus.NOT_FOUND)
                    return True
                _send_json(handler, detail)
                return True

            if parsed.path == "/api/memory/thread":
                thread_id = query.get("id", [""])[0].strip()
                if not thread_id:
                    _send_json(handler, {"error": "id is required"}, HTTPStatus.BAD_REQUEST)
                    return True
                raw_limit = query.get("limit", ["50"])[0]
                try:
                    limit = int(raw_limit)
                except ValueError as exc:
                    raise ValueError("limit must be an integer") from exc
                detail = search.get_thread_detail(self.root, thread_id, paths=self.paths, limit=limit)
                if detail is None:
                    _send_json(handler, {"error": "Conversation not found in Memory"}, HTTPStatus.NOT_FOUND)
                    return True
                _send_json(handler, detail)
                return True
        except FileNotFoundError as exc:
            _send_json(handler, {"error": str(exc)}, HTTPStatus.CONFLICT)
            return True
        except (ValueError, OSError) as exc:
            _send_json(handler, {"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return True
        return False

    def post(self, handler: BaseHTTPRequestHandler, parsed: ParseResult) -> bool:
        if parsed.path not in _POST_PATHS:
            return False
        origin = handler.headers.get("Origin")
        host = handler.headers.get("Host")
        if origin and host and urlparse(origin).netloc != host:
            _send_json(handler, {"error": "Use the local Powerpacks page"}, HTTPStatus.FORBIDDEN)
            return True
        try:
            length = int(handler.headers.get("Content-Length", "0") or "0")
            if not 0 <= length <= MAX_MEMORY_POST_BYTES:
                raise ValueError("Invalid request size")
            raw_body = handler.rfile.read(length) if length > 0 else b"{}"
            body = json.loads(raw_body or b"{}")
            if not isinstance(body, dict):
                raise ValueError("Send a JSON object")

            if parsed.path == "/api/memory/build":
                mode = str(body.get("mode", "incremental") or "incremental")
                status = runner.start_build(self.root, mode=mode, paths=self.paths)
                _send_json(handler, status, HTTPStatus.ACCEPTED)
                return True

            if parsed.path == "/api/memory/stop":
                status = runner.stop_build(self.root, paths=self.paths)
                _send_json(handler, status, HTTPStatus.ACCEPTED)
                return True
        except (ValueError, OSError) as exc:
            _send_json(handler, {"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return True
        return False
