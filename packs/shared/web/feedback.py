"""A note for the Powerset team, filed as one `POST /v2/feedback` row through send_feedback AND
recorded locally in `.powerpacks/desktop/feedback.jsonl` so both remote agents (querying Postgres
`user_feedback`) and local agents (Codex / Remote Assist reading `.powerpacks/desktop/`) have
complete, structured context to act on it.

Handles the unified bottom-right Feedback dialog (`{"comment", "page", "context", "activity",
"client"}`) as well as legacy `{"comment", "person"}` and `{"comment", "page"}` payloads. Whoever
is signed in to Powerset sends it (`account.py`).

Standard library only at import time, like the server's persistent handler: it answers before the
project's Python environment exists. Search-run hydration lazily imports `results_web` when a
saved search run is in focus.

Created: 2026-10-13

Changelog:
- 2026-12-21: durable local `.powerpacks/desktop/feedback.jsonl` log, active set_id and cloud
  person_id UUID promotion, client/OS environment metadata, and scrubbed `server.log` tail
  attachment when recent errors occurred.
- 2026-12-21: unified context routing (person, directory_person, search_run, search_candidate,
  review_card, company, chat, logbook, page) and gzipped activity trail attachment.
- 2026-10-14: a note without a person is about the app (category `app`), with its page.
"""
from __future__ import annotations

import base64
import gzip
import json
import os
import platform
import re
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from http import HTTPStatus
from pathlib import Path
from typing import Any

from packs.powerset.primitives.send_feedback.send_feedback import (
    DEFAULT_FEEDBACK_TYPE,
    Artifact,
    FeedbackRequest,
    SendFeedback,
    default_set_id,
)
from packs.shared.web import account, activity

# The notes field's limit (web/src/components/shared/NotesField.tsx).
MAX_COMMENT = 4000
SCHEMA_VERSION = 1
RELEASE_MANIFEST = Path(".release-please-manifest.json")
DEEP_SEARCH_DIR = Path(".powerpacks/deep-search")
DEEP_CONTEXT_STORE = Path(".powerpacks/deep-context/deep-context-v2.sqlite")
FEEDBACK_LOG_FILE = Path(".powerpacks/desktop/feedback.jsonl")
MAX_FEEDBACK_LOG_ENTRIES = 200
SERVER_LOG_FILE = Path(".powerpacks/install/server.log")
SERVER_LOG_TAIL_LINES = 80
_SAFE_RUN_ID = re.compile(r"^[A-Za-z0-9._-]+$")
_LOG_LOCK = threading.Lock()


@dataclass(frozen=True)
class _Classified:
    feedback_type: str
    category: str
    field_value: str
    metadata: dict[str, Any]


def _valid_uuid(value: object) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        uuid.UUID(raw)
    except ValueError:
        return ""
    return raw


def _active_set_id(root: Path, context: dict[str, Any]) -> str:
    """Resolve the active Powerset set UUID from UI focus context, else `.env` default."""
    for candidate in (
        context.get("set_id"),
        (context.get("directory_person") or {}).get("scope") if isinstance(context.get("directory_person"), dict) else "",
        (context.get("company") or {}).get("scope") if isinstance(context.get("company"), dict) else "",
        (context.get("chat") or {}).get("scope") if isinstance(context.get("chat"), dict) else "",
    ):
        found = _valid_uuid(candidate)
        if found:
            return found
    return default_set_id(account.config(root))


def _cloud_person_id(context: dict[str, Any]) -> str:
    """Return a PROD person UUID only when the open entity came from a cloud Powerset set.
    Local slugs or local ids must never land in `user_feedback.person_id`."""
    if str(context.get("kind") or "") != "directory_person":
        return ""
    person = context.get("directory_person")
    if not isinstance(person, dict):
        return ""
    if not _valid_uuid(person.get("scope")):
        return ""
    return _valid_uuid(person.get("person_id"))


def _has_recent_error(recent_actions: list[dict[str, Any]], context: dict[str, Any]) -> bool:
    if any(row.get("kind") == activity.ActivityKind.ERROR.value for row in recent_actions):
        return True
    chat = context.get("chat")
    return isinstance(chat, dict) and bool(str(chat.get("last_error") or "").strip())


def _server_log_artifact(root: Path) -> Artifact | None:
    """Attach the scrubbed tail of `server.log` when a recent error happened."""
    path = root / SERVER_LOG_FILE
    if not path.is_file():
        return None
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-SERVER_LOG_TAIL_LINES:]
    text = activity.scrub_text("\n".join(lines)).strip()
    if not text:
        return None
    raw = text.encode("utf-8")
    return Artifact(
        name="server.log",
        source_path=str(SERVER_LOG_FILE),
        raw_bytes=len(raw),
        data=base64.b64encode(gzip.compress(raw, 9)).decode("ascii"),
    )


def _environment(release: str, raw_client: object) -> dict[str, Any]:
    env: dict[str, Any] = {"powerpacks_version": release}
    macos = platform.mac_ver()[0]
    if macos:
        env["macos"] = macos
    if isinstance(raw_client, dict):
        surface = str(raw_client.get("surface") or "").strip()[:32]
        viewport = str(raw_client.get("viewport") or "").strip()[:32]
        if surface:
            env["surface"] = surface
        if viewport:
            env["viewport"] = viewport
    return env


def _append_feedback_log(root: Path, record: dict[str, Any]) -> None:
    """Persist one feedback record locally for Codex / Remote Assist agents."""
    path = root / FEEDBACK_LOG_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
    with _LOG_LOCK:
        existing = (
            [row for row in path.read_text(encoding="utf-8", errors="replace").splitlines() if row.strip()]
            if path.is_file()
            else []
        )
        combined = existing + [line]
        if len(combined) > MAX_FEEDBACK_LOG_ENTRIES:
            tmp = path.with_suffix(f".jsonl.tmp.{os.getpid()}.{threading.get_ident()}")
            tmp.write_text("".join(f"{row}\n" for row in combined[-MAX_FEEDBACK_LOG_ENTRIES:]), encoding="utf-8")
            os.replace(tmp, path)
        else:
            with path.open("a", encoding="utf-8") as handle:
                handle.write(f"{line}\n")


def _hydrate_search(root: Path, comment: str, run_id: str, person_id: str) -> _Classified | None:
    """Hydrate full search/candidate metadata from `.powerpacks/deep-search/<run_id>` when available."""
    if not run_id or not _SAFE_RUN_ID.match(run_id):
        return None
    try:
        from packs.search.primitives.deep_search.results_web.feedback_payload import build_feedback_payload
        from packs.search.primitives.deep_search.results_web.model import load_search
    except ImportError:
        return None
    search = load_search(root / DEEP_SEARCH_DIR, run_id)
    if search is None:
        return None
    candidate = search.candidate(person_id) if person_id else None
    payload = build_feedback_payload(search, comment, candidate)
    return _Classified(
        feedback_type=str(payload["feedback_type"]),
        category=str(payload["category"]),
        field_value=str(payload.get("field_value") or ""),
        metadata=dict(payload.get("metadata") or {}),
    )


def _classify(root: Path, comment: str, note: dict[str, Any]) -> _Classified:
    """Map the note and active focus context onto the Powerset `/v2/feedback` contract."""
    if "person" in note:
        return _Classified(
            feedback_type=DEFAULT_FEEDBACK_TYPE,
            category="person",
            field_value="",
            metadata={"source": "powerpacks-people", "person": note["person"]},
        )

    raw_context = note.get("context")
    context = raw_context if isinstance(raw_context, dict) else {}
    page = str(note.get("page") or context.get("url") or context.get("page") or "")
    kind = str(context.get("kind") or "").strip()

    if kind in ("search_candidate", "search_run"):
        run_id = str(context.get("run_id") or "").strip()
        person_id = str(context.get("person_id") or "").strip() if kind == "search_candidate" else ""
        run_dir = str(DEEP_SEARCH_DIR / run_id) if run_id and _SAFE_RUN_ID.match(run_id) else ""
        hydrated = _hydrate_search(root, comment, run_id, person_id)
        if hydrated is not None:
            meta: dict[str, Any] = {**hydrated.metadata, "page": page, "context": context}
            if run_dir:
                meta["run_dir"] = run_dir
            return _Classified(hydrated.feedback_type, hydrated.category, hydrated.field_value, meta)
        linkedin_url = str(context.get("linkedin_url") or "").strip()
        meta = {
            "source": "powerpacks-deep-search-results",
            "action": "candidate" if person_id else "search",
            "page": page,
            "context": context,
        }
        if run_id:
            meta["run_id"] = run_id
        if run_dir:
            meta["run_dir"] = run_dir
        if person_id:
            meta["person_id"] = person_id
        return _Classified(
            feedback_type="bad_rerank" if person_id else "bad_search",
            category="search",
            field_value=linkedin_url or run_id,
            metadata=meta,
        )

    if kind == "person":
        person = context.get("person") if isinstance(context.get("person"), dict) else {}
        return _Classified(
            feedback_type=DEFAULT_FEEDBACK_TYPE,
            category="person",
            field_value=str(person.get("linkedin_url") or person.get("public_identifier") or ""),
            metadata={
                "source": "powerpacks-people",
                "page": page,
                "person": person,
                "local_store": str(DEEP_CONTEXT_STORE),
                "context": context,
            },
        )

    if kind == "directory_person":
        person = context.get("directory_person") if isinstance(context.get("directory_person"), dict) else {}
        return _Classified(
            feedback_type=DEFAULT_FEEDBACK_TYPE,
            category="person",
            field_value=str(person.get("linkedin_url") or person.get("public_identifier") or ""),
            metadata={"source": "powerpacks-directory", "page": page, "person": person, "context": context},
        )

    if kind == "review_card":
        review = context.get("review") if isinstance(context.get("review"), dict) else {}
        return _Classified(
            feedback_type=DEFAULT_FEEDBACK_TYPE,
            category="linkedin",
            field_value="",
            metadata={
                "source": "powerpacks-directory",
                "action": "general",
                "page": page,
                "local_store": str(DEEP_CONTEXT_STORE),
                **review,
                "context": context,
            },
        )

    metadata: dict[str, Any] = {"source": "powerpacks-app", "page": page}
    if context:
        metadata["context"] = context
    return _Classified(
        feedback_type=DEFAULT_FEEDBACK_TYPE,
        category="app",
        field_value="",
        metadata=metadata,
    )


def send(root: Path, body: bytes) -> tuple[dict[str, object], HTTPStatus]:
    """`{"comment", "page", "context?", "activity?", "client?"}` (or legacy `{"comment", "person"}`)
    -> the sender's reply and HTTP status, after recording locally in `.powerpacks/desktop/feedback.jsonl`."""
    note = json.loads(body)
    if not isinstance(note, dict):
        raise ValueError("feedback body must be a JSON object")
    comment = str(note.get("comment") or "").strip()
    if not comment or len(comment) > MAX_COMMENT:
        raise ValueError(f"Write a note of at most {MAX_COMMENT:,} characters.")

    if "activity" in note and note["activity"] is not None:
        activity.append(root, activity.parse_events(note["activity"]))
    trail_artifact, recent_actions = activity.pack_artifact(root)

    release = json.loads((root / RELEASE_MANIFEST).read_text(encoding="utf-8"))["."]
    raw_context = note.get("context")
    context = raw_context if isinstance(raw_context, dict) else {}
    classified = _classify(root, comment, note)
    metadata = dict(classified.metadata)
    metadata["powerpacks_version"] = release
    if context:
        metadata["schema_version"] = SCHEMA_VERSION
        metadata["environment"] = _environment(release, note.get("client"))
    if recent_actions:
        metadata["recent_actions"] = recent_actions

    artifacts_list: list[Artifact] = []
    if trail_artifact is not None:
        artifacts_list.append(trail_artifact)
    if _has_recent_error(recent_actions, context):
        server_log = _server_log_artifact(root)
        if server_log is not None:
            artifacts_list.append(server_log)

    set_id = _active_set_id(root, context)
    person_id = _cloud_person_id(context)
    request = FeedbackRequest(
        comment=comment,
        feedback_type=classified.feedback_type,
        category=classified.category,
        field_value=classified.field_value,
        metadata=metadata,
        artifacts=tuple(artifacts_list),
        set_id=set_id,
        person_id=person_id,
    )
    reply = SendFeedback(request, env_file=root / ".env").run()

    at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    _append_feedback_log(
        root,
        {
            "at": at,
            "schema_version": SCHEMA_VERSION,
            "status": str(reply.get("status") or ""),
            "feedback_id": str(reply.get("feedback_id") or ""),
            "comment": comment,
            "feedback_type": classified.feedback_type,
            "category": classified.category,
            "field_value": classified.field_value,
            "set_id": set_id,
            "person_id": person_id,
            "page": str(metadata.get("page") or ""),
            "context": context,
            "recent_actions": recent_actions,
            "artifacts": [a.name for a in artifacts_list],
            "powerpacks_version": release,
            **({"error": str(reply.get("error"))} if reply.get("status") != "submitted" and reply.get("error") else {}),
        },
    )

    if context:
        activity.append(
            root,
            [
                activity.ActivityEvent(
                    at=at,
                    kind=activity.ActivityKind.ACTION,
                    page=str(metadata.get("page") or "/"),
                    target=str(context.get("label") or classified.category),
                    detail={
                        "action": "feedback_submitted",
                        "category": classified.category,
                        "status": str(reply.get("status") or ""),
                        "feedback_id": str(reply.get("feedback_id") or "") or None,
                    },
                )
            ],
        )

    if reply["status"] == "submitted":
        return reply, HTTPStatus.OK
    if reply["status"] == "needs_auth":
        return {**reply, "error": "Sign in to Powerset again, then send."}, HTTPStatus.UNAUTHORIZED
    return {**reply, "error": "Powerset didn't take the note. Try again."}, HTTPStatus.BAD_GATEWAY
