"""Build the raw Logbook for people selected on the People page, one build at a time.

Flow: POST `/api/people/logbook` resolves the selected parents
(`logbook_people.people_for_parents`) and starts one thread running
`build_logbook` over the local stores; GET `/api/people/logbook` reads the status
and never builds. The status lives in this process only: a restart is idle; the
saved archive is read from disk by logbook_archive.py. Nothing here uploads or shares
the archive.

Changelog:
  2026-09-30: the zip download is gone; the People page reads the saved archive.
  2026-09-30: created.
"""

from __future__ import annotations

import fcntl
import sys
import threading
import traceback
import urllib.parse
from collections.abc import Sequence
from contextlib import closing
from enum import StrEnum
from pathlib import Path
from typing import Any

import sqlite3
from packs.ingestion.primitives.common.person import Person
from packs.ingestion.primitives.discover.gmail.msgvault.sync import sync_msgvault_account
from packs.ingestion.primitives.discover.gmail.util import resolve_discovery_inputs
from packs.ingestion.primitives.discover.messages.wacli.auth import auth_status
from packs.ingestion.primitives.discover.messages.wacli.sync import run_sync
from packs.ingestion.primitives.logbook.logbook_common import LOGBOOK_ROOT
from packs.ingestion.primitives.logbook.logbook_export import LogbookBuild, build_logbook, default_paths
from packs.ingestion.primitives.logbook.logbook_people import people_for_parents
from packs.ingestion.primitives.refresh.refresh_sources import SYNC_LOCK
from packs.ingestion.primitives.setup.automations.accounts import check_account
from packs.ingestion.primitives.setup.automations.msgvault_home import removed_mailboxes

BUILD_ACTIVE = "A logbook is already being built. Wait for it to finish."
WACLI_IDLE_EXIT = "10s"
WACLI_SYNC_TIMEOUT = 60


class LogbookState(StrEnum):
    IDLE = "idle"
    BUILDING = "building"
    COMPLETED = "completed"
    FAILED = "failed"


class PeopleLogbook:
    def __init__(self, conn: sqlite3.Connection, *, root: Path = LOGBOOK_ROOT, stores: dict[str, Path] | None = None) -> None:
        self.conn = conn
        self.root = root
        self.stores = stores or default_paths()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._people: tuple[str, ...] = ()
        self._build: LogbookBuild | None = None
        self._error: str | None = None

    def _state(self) -> LogbookState:
        if self._thread is not None and self._thread.is_alive():
            return LogbookState.BUILDING
        if self._error is not None:
            return LogbookState.FAILED
        return LogbookState.COMPLETED if self._build is not None else LogbookState.IDLE

    def status(self) -> dict[str, Any]:
        with self._lock:
            state = self._state()
            return {
                "status": state.value,
                "people": list(self._people),
                "result": self._build.to_payload() if self._build is not None and state is LogbookState.COMPLETED else None,
                "error": self._error if state is LogbookState.FAILED else None,
            }

    def start(self, parent_ids: Sequence[str]) -> dict[str, Any]:
        """Start one build for the selected parents; an unknown parent raises ``LookupError``,
        a build already running raises ``RuntimeError``."""
        people = people_for_parents(self.conn, parent_ids)
        with self._lock:
            if self._state() is LogbookState.BUILDING:
                raise RuntimeError(BUILD_ACTIVE)
            self._people = tuple(person.person_id for person in people)
            self._build = None
            self._error = None
            self._thread = threading.Thread(target=self._run, args=(people,), daemon=True)
            self._thread.start()
        return self.status()

    def _sync_whatsapp(self, wacli_db: Path) -> None:
        store = wacli_db.parent
        try:
            if not auth_status(store).authenticated:
                return
            run_sync(store, timeout=WACLI_SYNC_TIMEOUT, idle_exit=WACLI_IDLE_EXIT, max_messages=0)
        except Exception as exc:  # noqa: BLE001 - best-effort sync must not abort local build
            print(f"[logbook] whatsapp live sync failed: {exc}", file=sys.stderr)

    def _sync_gmail(self, gmail_db: Path) -> None:
        gmail_home = gmail_db.parent
        try:
            uri = f"file:{urllib.parse.quote(str(gmail_db), safe='/')}?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=5)) as con:
                has_sources = con.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'sources'"
                ).fetchone()
                if not has_sources:
                    return
                rows = con.execute(
                    "SELECT identifier FROM sources WHERE lower(source_type) = 'gmail' ORDER BY identifier"
                ).fetchall()
            removed = removed_mailboxes(gmail_home)
            emails = [
                email
                for (raw,) in rows
                if (email := str(raw or "").strip()) and email.lower() not in removed
            ]
            if not emails:
                return
            config = resolve_discovery_inputs(account_emails=emails, msgvault_db=str(gmail_db))
        except Exception as exc:  # noqa: BLE001 - best-effort sync must not abort local build
            print(f"[logbook] gmail live sync setup failed: {exc}", file=sys.stderr)
            return
        for email in emails:
            try:
                verdict = check_account(gmail_home, email, stored=True)
                if verdict.status != "healthy":
                    continue
                result = sync_msgvault_account(email, config.msgvault_db, config.sync_query)
                if result.get("status") == "failed":
                    print(
                        f"[logbook] gmail live sync failed for {email}: {result.get('error') or 'unknown error'}",
                        file=sys.stderr,
                    )
            except Exception as exc:  # noqa: BLE001 - best-effort sync must not abort local build
                print(f"[logbook] gmail live sync failed for {email}: {exc}", file=sys.stderr)

    def _sync_live_stores(self) -> None:
        """Best-effort lightweight wacli and msgvault sync under SYNC_LOCK before reading stores."""
        wacli_db = self.stores.get("whatsapp")
        gmail_db = self.stores.get("gmail")
        has_whatsapp = wacli_db is not None and wacli_db.is_file()
        has_gmail = gmail_db is not None and gmail_db.is_file()
        if not (has_whatsapp or has_gmail):
            return
        try:
            SYNC_LOCK.parent.mkdir(parents=True, exist_ok=True)
            with SYNC_LOCK.open("w") as handle:
                fcntl.flock(handle, fcntl.LOCK_EX)
                try:
                    if has_whatsapp and wacli_db is not None:
                        self._sync_whatsapp(wacli_db)
                    if has_gmail and gmail_db is not None:
                        self._sync_gmail(gmail_db)
                finally:
                    fcntl.flock(handle, fcntl.LOCK_UN)
        except Exception as exc:  # noqa: BLE001 - best-effort sync must not abort local build
            print(f"[logbook] live store sync failed: {exc}", file=sys.stderr)

    def _run(self, people: list[Person]) -> None:
        try:
            self._sync_live_stores()
            build = build_logbook(people, paths=self.stores, root=self.root)
        except BaseException as exc:
            # The msgvault store exits (SystemExit) on a bad database; a thread would end silently.
            if isinstance(exc, KeyboardInterrupt):
                raise
            traceback.print_exc(file=sys.stderr)
            with self._lock:
                self._error = str(exc) or type(exc).__name__
            return
        with self._lock:
            self._build = build
