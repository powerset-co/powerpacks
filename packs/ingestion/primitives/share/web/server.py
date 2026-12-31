"""The People page's data routes: people, worth, tags and the logbook.

POST /api/people/worth records human worth for every member of the selected families.
POST /api/people/relationship records a human relationship choice, preserved by refresh.
POST /api/people/name {parent_id, name} records the human's name for the person, preserved by refresh.
POST /api/people/tags writes the human's boolean labels, preserving their notes.
Both return the updated People rows under `rows`.
POST /api/people/delete {ids} hides each family for good (deleted_parents; no row is removed) and takes its person out of
search (the local index now, the cloud on the sync it starts); returns `deleted`, the count.
GET `/api/people/logbook` reads build status; POST builds the selected parents' local raw archive.
GET `/api/people/logbook/entries`, `/entry?slug=` and `/conversation?slug=&path=` read it.
GET `/api/people/page?offset=&limit=&tab=&q=&sort=&dir=&filter.<facet>=&show=` is the page's list: one slice in the
view's order, how many match, the tab totals and relationship counts; `ids=1` answers every matching id instead.
GET `/api/people/rows` is every row at once, for the agent acting on a set.

Changelog:
  2026-12-03: GET /api/people/page reads the logbook catalog only when the Logbook filter is held.
  2026-11-16: the local sets routes are gone (networks upload to the cloud; sets are the Powerset API's).
  2026-11-12: the share upload routes are gone (sharing was dropped).
  2026-11-03: GET /api/people/page: the list as a SELECT over the families table, one slice at a time.
  2026-10-19: delete hides the family instead of removing its rows; an import or a rerun keeps it hidden.
  2026-10-16: POST /api/people/delete.
  2026-10-07: v2 store; a decision writes every member of the family.
  2026-09-26: created.
  2026-09-26: serves the React build from web/dist; legacy page and vendor/ removed.
  2026-09-26: the page and its assets moved to packs/shared/web/app.py.
"""

from __future__ import annotations

import gzip
import json
import sqlite3
import sys
import threading
import urllib.parse
from contextlib import nullcontext
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any, Callable

from packs.ingestion.primitives.common.jsonio import now_iso
from packs.ingestion.primitives.deep_context_v2.db import queries_review, queries_share
from packs.ingestion.primitives.deep_context_v2.db.queries_share import TagRow
from packs.ingestion.primitives.privacy.suppressions import SuppressionKind, list_suppressions
from packs.ingestion.primitives.share.questions import CHOICE_QUESTIONS
from packs.ingestion.primitives.share.store import TAG_VOCABULARY, TagStore, join_tags
from packs.ingestion.primitives.logbook.logbook_common import LOGBOOK_ROOT
from packs.ingestion.primitives.share.web.logbook import PeopleLogbook
from packs.ingestion.primitives.share.web.signals import PeopleSignals
from packs.ingestion.primitives.share.web.logbook_archive import (
    LogbookArchive, conversation_payload, entries_payload, entry_payload,
)
from packs.ingestion.primitives.share.web.model import PeopleQuery, SharePeople, SharePerson, page_payload, people_payload
from packs.shared.web.app import AppRoutes

API_PREFIX = "/api/people/"
# The hosts this machine answers on: a same-origin request must name one of them.
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
MAX_TAGS_REQUEST_BYTES = 4 * 1024 * 1024
GZIP_MIN_BYTES = 8 * 1024

TagChanges = dict[str, frozenset[str]]


def parse_tag_request(body: bytes) -> TagChanges:
    """The one write the UI makes: the tags each selected parent should hold."""
    try:
        request = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f"invalid JSON body: {exc}") from exc
    people = request.get("people") if isinstance(request, dict) else None
    if not isinstance(people, list) or not people:
        raise ValueError("people must be a non-empty list of {parent_id, tags}")
    changes: TagChanges = {}
    for entry in people:
        if not isinstance(entry, dict) or not isinstance(entry.get("parent_id"), str) \
                or not isinstance(entry.get("tags"), list) \
                or not all(isinstance(tag, str) for tag in entry["tags"]):
            raise ValueError("each entry needs a parent_id and a list of tags")
        bad = sorted(set(entry["tags"]) - TAG_VOCABULARY)
        if bad:
            raise ValueError(f"unknown tags: {', '.join(bad)}")
        changes[entry["parent_id"]] = frozenset(entry["tags"])
    return changes


def parse_worth_request(body: bytes) -> tuple[tuple[str, ...], str]:
    """Validate the parent ids and the human's yes/no choice at the HTTP boundary."""
    try:
        request = json.loads(body)
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f"invalid JSON body: {exc}") from exc
    ids = request.get("ids") if isinstance(request, dict) else None
    if not isinstance(ids, list) or not ids or not all(isinstance(value, str) for value in ids):
        raise ValueError("ids must be a non-empty list of parent ids")
    worth = request.get("worth")
    if worth not in ("yes", "no"):
        raise ValueError("worth must be yes or no")
    return tuple(dict.fromkeys(ids)), worth


def parse_relationship_request(body: bytes) -> tuple[str, str]:
    """Validate the human's relationship choice at the HTTP boundary."""
    try:
        request = json.loads(body)
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f"invalid JSON body: {exc}") from exc
    parent_id = request.get("parent_id") if isinstance(request, dict) else None
    if not isinstance(parent_id, str) or not parent_id:
        raise ValueError("parent_id must be a person on the People page")
    kind = request.get("relationship_kind")
    if not isinstance(kind, str) or kind not in CHOICE_QUESTIONS["relationship_kind"][1]:
        raise ValueError("unknown relationship_kind")
    return parent_id, kind


def parse_delete_request(body: bytes) -> tuple[str, ...]:
    """The parent ids to delete or restore, validated for shape at the HTTP boundary."""
    try:
        request = json.loads(body)
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f"invalid JSON body: {exc}") from exc
    ids = request.get("ids") if isinstance(request, dict) else None
    if not isinstance(ids, list) or not ids or not all(isinstance(value, str) and value.strip() for value in ids):
        raise ValueError("ids must be a non-empty list of ids")
    return tuple(dict.fromkeys(value.strip() for value in ids))


def parse_suppress_request(body: bytes) -> dict[str, Any]:
    """Validate a single-person suppress request (from Set People drawer for own-network contacts)."""
    try:
        request = json.loads(body)
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f"invalid JSON body: {exc}") from exc
    if not isinstance(request, dict):
        raise ValueError("body must be a JSON object")
    action = request.get("action")
    if action not in ("delete", "skip"):
        raise ValueError("action must be delete or skip")
    person_id = str(request.get("person_id") or "").strip()
    public_identifier = str(request.get("public_identifier") or "").strip()
    parent_id = str(request.get("parent_id") or "").strip()
    emails_raw = request.get("emails") or []
    phones_raw = request.get("phones") or []
    if not isinstance(emails_raw, list) or not all(isinstance(e, str) for e in emails_raw):
        raise ValueError("emails must be a list of strings")
    if not isinstance(phones_raw, list) or not all(isinstance(p, str) for p in phones_raw):
        raise ValueError("phones must be a list of strings")
    emails = tuple(dict.fromkeys(e.strip() for e in emails_raw if e.strip()))
    phones = tuple(dict.fromkeys(p.strip() for p in phones_raw if p.strip()))
    if not (person_id or public_identifier or parent_id or emails or phones):
        raise ValueError("at least one person identifier is required")
    return {
        "action": action,
        "person_id": person_id,
        "public_identifier": public_identifier,
        "parent_id": parent_id,
        "name": str(request.get("name") or "").strip(),
        "headline": str(request.get("headline") or "").strip(),
        "company": str(request.get("company") or "").strip(),
        "location": str(request.get("location") or "").strip(),
        "avatar_url": str(request.get("avatar_url") or "").strip(),
        "emails": emails,
        "phones": phones,
    }


def _members(conn: sqlite3.Connection) -> dict[str, list[str]]:
    members: dict[str, list[str]] = {}
    for row in conn.execute("SELECT parent_id, candidate_id FROM current_parent"):
        members.setdefault(row["parent_id"], []).append(row["candidate_id"])
    return members




def decide_tags(conn: sqlite3.Connection, people: SharePeople, changes: TagChanges) -> None:
    """Write tags to every member of each selected family."""
    held = TagStore(conn).load()
    members = _members(conn)
    updated_at = now_iso()
    tag_rows: list[TagRow] = []
    for parent_id, tags in changes.items():
        prior = held.get(parent_id)
        for candidate_id in members.get(parent_id, ()):
            tag_rows.append((candidate_id, join_tags(tags), prior.note if prior else "", updated_at))
    queries_share.write_tags(conn, tag_rows)


def decide_worth(
    conn: sqlite3.Connection,
    people: SharePeople,
    ids: tuple[str, ...],
    worth: str,
) -> tuple[tuple[str, ...], bool, bool]:
    """Record the human's worth for every member; Skip ('no') is reversible (stays in `families`
    for People's Skip tab while dropping from local DuckDB and Powerset cloud).

    Returns `(affected_ids, needs_scrub, needs_cloud_unsuppress)`.
    """
    members = _members(conn)
    deleted = queries_share.deleted_parents(conn)
    existing = tuple(parent_id for parent_id in ids if members.get(parent_id) and parent_id not in deleted)
    if not existing:
        return (), False, False
    now = now_iso()
    with conn:
        for parent_id in existing:
            for candidate_id in members[parent_id]:
                queries_review.insert_worth(conn, candidate_id, worth, "human", now)
    if worth == "no":
        people.skip_local(existing)
        return existing, True, False
    deactivated = people.unskip_local(existing)
    return existing, False, deactivated > 0


def parse_name_request(body: bytes) -> tuple[str, str]:
    """Validate the human's name for a person at the HTTP boundary."""
    try:
        request = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid JSON body") from exc
    if not isinstance(request, dict):
        raise ValueError("body must be an object")
    parent_id = request.get("parent_id")
    if not isinstance(parent_id, str) or not parent_id:
        raise ValueError("parent_id must be a non-empty string")
    name = request.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("name must be a non-empty string")
    return parent_id, " ".join(name.split())


def decide_name(conn: sqlite3.Connection, parent_id: str, name: str) -> None:
    """Write the human's name to each member and the page's row; facts and labels never change."""
    queries_share.write_name(conn, parent_id, tuple(_members(conn).get(parent_id, ())), name, now_iso())


def decide_relationship(conn: sqlite3.Connection, people: SharePeople, parent_id: str, kind: str) -> None:
    """Write the human's choice to each member; machine label refreshes never touch it."""
    prior = TagStore(conn).load().get(parent_id)
    now = now_iso()
    with conn:
        conn.executemany(
            "INSERT INTO person_tags (candidate_id, tags, note, updated_at, relationship_kind) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT (candidate_id) DO UPDATE SET "
            "relationship_kind = excluded.relationship_kind, note = excluded.note, updated_at = excluded.updated_at",
            [(candidate_id, join_tags(prior.tags) if prior else "", prior.note if prior else "", now, kind)
             for candidate_id in _members(conn).get(parent_id, ())])


class ShareRoutes:
    """The People page's data GET and POST routes, mountable in any stdlib handler."""

    def __init__(self, conn: sqlite3.Connection, people: SharePeople,
                 load: Callable[[], tuple[SharePerson, ...]], *,
                 logbook_root: Path = LOGBOOK_ROOT, logbook_stores: dict[str, Path] | None = None,
                 data_root: Path | None = None,
                 env_file: Path = Path(".env"), store_lock: threading.Lock | None = None) -> None:
        self.conn = conn
        self.people = people
        self.load = load
        self._store_lock = store_lock
        resolved_data_root = data_root if data_root is not None else getattr(people, "data_root", None)
        self.logbook = PeopleLogbook(
            conn,
            root=logbook_root,
            stores=logbook_stores,
            data_root=resolved_data_root,
        )
        self.signals = PeopleSignals(Path(conn.execute("PRAGMA database_list").fetchone()[2]), people.data_root)
        self.archive = LogbookArchive(conn, logbook_root, gmail_store=self.logbook.stores["gmail"])

    def _lock(self):
        return self._store_lock if self._store_lock is not None else nullcontext()

    def get(self, handler: BaseHTTPRequestHandler, parsed: urllib.parse.ParseResult) -> bool:
        query = urllib.parse.parse_qs(parsed.query)
        if parsed.path == f"{API_PREFIX}suppressed":
            kind_raw = (query.get("kind") or [""])[0].strip().lower()
            if kind_raw not in ("", "delete", "skip"):
                self._send_json(handler, {"error": "kind must be delete or skip"}, status=HTTPStatus.BAD_REQUEST)
                return True
            kind: SuppressionKind | None = (
                "delete" if kind_raw == "delete" else "skip" if kind_raw == "skip" else None
            )
            records = list_suppressions(self.people.data_root, kind=kind, active_only=True)
            self._send_json(handler, {"suppressions": [rec.to_dict() for rec in records]})
            return True
        if parsed.path == f"{API_PREFIX}rows":
            with self._lock():
                payload = people_payload(self.load())
            self._send_json(handler, payload)
        elif parsed.path == f"{API_PREFIX}page":
            view = PeopleQuery.parse(query)
            with self._lock():
                # The catalog (~55 ms on 6k people) only when the Logbook filter is held: typing in a search
                # asks for a page on every pause.
                logbooks = frozenset(entry.parent_id for entry in self.archive.entries() if entry.parent_id) \
                    if any(key == "logbook" for key, _ in view.filters) else frozenset()
                payload = page_payload(self.people.page(view, logbooks))
            self._send_json(handler, payload)
        elif parsed.path == f"{API_PREFIX}logbook":
            with self._lock():
                payload = self.logbook.status()
            self._send_json(handler, payload)
        elif parsed.path == f"{API_PREFIX}signals":
            with self._lock():
                payload = self.signals.status()
            self._send_json(handler, payload)
        elif parsed.path == f"{API_PREFIX}logbook/entries":
            with self._lock():
                payload = entries_payload(self.archive.entries())
            self._send_json(handler, payload)
        elif parsed.path in {f"{API_PREFIX}logbook/entry", f"{API_PREFIX}logbook/conversation"}:
            with self._lock():
                self._send_saved(handler, parsed.path, query)
        elif parsed.path == f"{API_PREFIX}person":
            with self._lock():
                detail = self.people.detail((query.get("id") or [""])[0])
            if detail is None:
                self._send_json(handler, {"error": "person not found"}, status=HTTPStatus.NOT_FOUND)
            else:
                self._send_json(handler, asdict(detail))
        else:
            return False
        return True

    def post(self, handler: BaseHTTPRequestHandler, parsed: urllib.parse.ParseResult) -> bool:
        if parsed.path not in {f"{API_PREFIX}relationship", f"{API_PREFIX}name", f"{API_PREFIX}worth",
                               f"{API_PREFIX}tags", f"{API_PREFIX}delete", f"{API_PREFIX}unsuppress",
                               f"{API_PREFIX}suppress", f"{API_PREFIX}logbook",
                               f"{API_PREFIX}signals", f"{API_PREFIX}signals/check"}:
            return False
        origin = (handler.headers.get("Origin") or "").strip()
        host = (handler.headers.get("Host") or "").strip()
        scheme = "https" if getattr(handler.connection, "cipher", None) else "http"
        hostname = (urllib.parse.urlsplit(f"//{host}").hostname or "").lower()
        # The page's own origin only: same scheme, host and port, and that host is this machine.
        if origin and (origin != f"{scheme}://{host}" or hostname not in LOCAL_HOSTS):
            self._send(handler, b"cross-origin request rejected", "text/plain", status=HTTPStatus.FORBIDDEN)
            return True
        if parsed.path == f"{API_PREFIX}logbook":
            with self._lock():
                self._start_logbook(handler)
            return True
        if parsed.path in {f"{API_PREFIX}signals", f"{API_PREFIX}signals/check"}:
            with self._lock():
                self._refresh_signals(handler, check=parsed.path.endswith("/check"))
            return True
        length = int(handler.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_TAGS_REQUEST_BYTES:
            status = HTTPStatus.REQUEST_ENTITY_TOO_LARGE if length > 0 else HTTPStatus.BAD_REQUEST
            self._send_json(handler, {"error": "request body must be 1 byte to 4 MiB"}, status=status)
            return True
        body = handler.rfile.read(length)
        if parsed.path == f"{API_PREFIX}delete":
            self._delete(handler, body)
            return True
        if parsed.path == f"{API_PREFIX}unsuppress":
            self._unsuppress(handler, body)
            return True
        if parsed.path == f"{API_PREFIX}suppress":
            self._suppress(handler, body)
            return True
        ids: tuple[str, ...]
        try:
            if parsed.path == f"{API_PREFIX}relationship":
                parent_id, kind = parse_relationship_request(body)
                ids = (parent_id,)
            elif parsed.path == f"{API_PREFIX}name":
                parent_id, name = parse_name_request(body)
                ids = (parent_id,)
            elif parsed.path == f"{API_PREFIX}worth":
                ids, worth = parse_worth_request(body)
            else:
                changes = parse_tag_request(body)
                ids = tuple(changes)
        except ValueError as exc:
            self._send_json(handler, {"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return True
        needs_scrub = False
        needs_cloud_unsuppress = False
        try:
            with self._lock():
                if parsed.path == f"{API_PREFIX}relationship":
                    decide_relationship(self.conn, self.people, parent_id, kind)
                elif parsed.path == f"{API_PREFIX}name":
                    decide_name(self.conn, parent_id, name)
                elif parsed.path == f"{API_PREFIX}worth":
                    _decided, needs_scrub, needs_cloud_unsuppress = decide_worth(self.conn, self.people, ids, worth)
                else:
                    decide_tags(self.conn, self.people, changes)
                rows = [asdict(row) for row in self.people.load(ids)]
        except ValueError as exc:
            self._send_json(handler, {"error": str(exc)}, status=HTTPStatus.CONFLICT)
            return True
        # DuckDB rewrite & Powerset cloud suppression run OUTSIDE store_lock.
        response: dict[str, Any] = {"rows": rows}
        if needs_scrub:
            response["cloud_sync"] = self.people.scrub_and_sync_cloud()
        elif needs_cloud_unsuppress:
            response["cloud_sync"] = self.people.sync_cloud_suppressions()
        self._send_json(handler, response)
        return True

    def _delete(self, handler: BaseHTTPRequestHandler, body: bytes) -> None:
        try:
            ids = parse_delete_request(body)
        except ValueError as exc:
            self._send_json(handler, {"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return
        with self._lock():
            deleted = self.people.delete_local(ids)
        outcome = self.people.scrub_and_sync_cloud()
        self._send_json(handler, {"deleted": deleted, "cloud_sync": outcome})

    def _unsuppress(self, handler: BaseHTTPRequestHandler, body: bytes) -> None:
        try:
            ids = parse_delete_request(body)
        except ValueError as exc:
            self._send_json(handler, {"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return
        with self._lock():
            restored = self.people.restore_local(ids)
        outcome = self.people.sync_cloud_suppressions() if restored else "local_only"
        self._send_json(handler, {"restored": restored, "cloud_sync": outcome})

    def _suppress(self, handler: BaseHTTPRequestHandler, body: bytes) -> None:
        try:
            req = parse_suppress_request(body)
        except ValueError as exc:
            self._send_json(handler, {"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return
        with self._lock():
            matched_parent_id, wrote = self.people.suppress_directory_person(
                req["action"],
                person_id=req["person_id"],
                public_identifier=req["public_identifier"],
                parent_id=req["parent_id"],
                name=req["name"],
                headline=req["headline"],
                company=req["company"],
                location=req["location"],
                avatar_url=req["avatar_url"],
                emails=req["emails"],
                phones=req["phones"],
            )
        outcome = self.people.scrub_and_sync_cloud() if wrote else "local_only"
        self._send_json(
            handler,
            {
                "action": req["action"],
                "matched_parent_id": matched_parent_id or None,
                "suppressed": wrote,
                "cloud_sync": outcome,
            },
        )

    def _refresh_signals(self, handler: BaseHTTPRequestHandler, *, check: bool) -> None:
        length = int(handler.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_TAGS_REQUEST_BYTES:
            self._send_json(handler, {"error": "request body must be 1 byte to 4 MiB"}, status=HTTPStatus.BAD_REQUEST)
            return
        try:
            form = json.loads(handler.rfile.read(length))
            people = form.get("people") if isinstance(form, dict) else None
            # No one selected: refresh whoever needs it. A selection is asked again as well.
            if not isinstance(people, list) or not all(isinstance(value, str) for value in people):
                raise ValueError("people must be a list of parent ids")
            ids = tuple(sorted(set(people)))
            if check:
                payload = self.signals.check(ids)
            else:
                checked = form.get("checked")
                payload = self.signals.start(ids, checked if isinstance(checked, str) else None)
        except ValueError as error:
            self._send_json(handler, {"error": str(error)}, status=HTTPStatus.CONFLICT)
        else:
            self._send_json(handler, payload)

    def _start_logbook(self, handler: BaseHTTPRequestHandler) -> None:
        """Build the logbook for `{"people": [parent_id, ...]}`, the page's selection."""
        length = int(handler.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_TAGS_REQUEST_BYTES:
            self._send_json(handler, {"error": "request body must be 1 byte to 4 MiB"}, status=HTTPStatus.BAD_REQUEST)
            return
        try:
            request = json.loads(handler.rfile.read(length))
        except json.JSONDecodeError:
            request = None
        people = request.get("people") if isinstance(request, dict) else None
        if not isinstance(people, list) or not people or not all(isinstance(value, str) for value in people):
            self._send_json(handler, {"error": "people must be a non-empty list of parent ids"},
                            status=HTTPStatus.BAD_REQUEST)
            return
        try:
            status = self.logbook.start(people)
        except LookupError as exc:
            self._send_json(handler, {"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
        except RuntimeError as exc:
            self._send_json(handler, {"error": str(exc)}, status=HTTPStatus.CONFLICT)
        else:
            self._send_json(handler, status)

    def _send_saved(self, handler: BaseHTTPRequestHandler, path: str, query: dict[str, list[str]]) -> None:
        """One saved entry, or one of its conversations; the slug and path only key the manifest."""
        slug = (query.get("slug") or [""])[0]
        try:
            if path == f"{API_PREFIX}logbook/entry":
                payload = entry_payload(self.archive.entry(slug))
            else:
                payload = conversation_payload(*self.archive.conversation(slug, (query.get("path") or [""])[0]))
        except LookupError as exc:
            self._send_json(handler, {"error": str(exc)}, status=HTTPStatus.NOT_FOUND)
        else:
            self._send_json(handler, payload)

    @staticmethod
    def _send(handler: BaseHTTPRequestHandler, body: bytes, content_type: str = "text/html; charset=utf-8",
              status: int = HTTPStatus.OK, *, cache: str = "no-store") -> None:
        encoding = ""
        if len(body) >= GZIP_MIN_BYTES and "gzip" in (handler.headers.get("Accept-Encoding") or ""):
            body, encoding = gzip.compress(body, 6), "gzip"
        handler.send_response(status)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Cache-Control", cache)
        handler.send_header("X-Content-Type-Options", "nosniff")
        if encoding:
            handler.send_header("Content-Encoding", encoding)
        handler.end_headers()
        handler.wfile.write(body)

    def _send_json(self, handler: BaseHTTPRequestHandler, payload: dict[str, Any],
                   status: int = HTTPStatus.OK) -> None:
        self._send(handler, json.dumps(payload, separators=(",", ":")).encode("utf-8"),
                   "application/json; charset=utf-8", status=status)


def share_routes(conn: sqlite3.Connection, data_root: Path, *, logbook_root: Path | None = None,
                 logbook_stores: dict[str, Path] | None = None,
                 store_lock: threading.Lock | None = None) -> ShareRoutes:
    """The routes over one store, rows re-read whenever the store changes."""
    people = SharePeople(conn, data_root)
    def load() -> tuple[SharePerson, ...]:
        return people.load()

    return ShareRoutes(conn, people, load, logbook_root=logbook_root or data_root / "logbook",
                       logbook_stores=logbook_stores, data_root=data_root,
                       env_file=data_root.parent / ".env",
                       store_lock=store_lock)


def make_handler(routes: ShareRoutes) -> type[BaseHTTPRequestHandler]:
    """A handler that serves only the People page and its routes (tests)."""
    app = AppRoutes()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/healthz":
                routes._send_json(self, {"primitive": "people_web", "ok": True, "people": len(routes.load())})
            elif parsed.path == "/":
                self.send_response(HTTPStatus.FOUND)
                self.send_header("Location", "/people")
                self.end_headers()
            elif not (app.get(self, parsed) or routes.get(self, parsed)):
                routes._send(self, b"not found", "text/plain", status=HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802
            if not routes.post(self, urllib.parse.urlparse(self.path)):
                routes._send(self, b"not found", "text/plain", status=HTTPStatus.NOT_FOUND)

        def log_message(self, fmt: str, *args: Any) -> None:
            print(f"{self.address_string()} - {fmt % args}", file=sys.stderr)

    return Handler
