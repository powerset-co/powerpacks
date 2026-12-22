"""Process imported message sources: deep context, enrichment, Modal indexing and validation.

Changelog:
  2026-11-06: the index is rebuilt on Modal only when the people changed apart from their message
    counts; new counts alone are written into the local index (write_interactions).
  2026-10-29: LinkedIn setup moves to linkedin_setup.py; this run processes message imports.
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import tempfile
import time
import traceback
from contextlib import chdir, closing, redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Callable

import duckdb

from packs.indexing.lib.drop_people import duckdb_write_lock
from packs.indexing.lib.people import index_fingerprint, interaction_rows
from packs.indexing.primitives.validate_search_index.validate_search_index import validate as validate_search_index
from packs.ingestion.primitives.common.jsonio import read_json
from packs.ingestion.primitives.deep_context_v2.db.store import open_store, store_path
from packs.ingestion.primitives.deep_context_v2.node import Manifest, Node
from packs.ingestion.primitives.deep_context_v2.openai import load_env
from packs.ingestion.primitives.deep_context_v2.owner import build_owner
from packs.ingestion.primitives.deep_context_v2.run import archive_v1, index_command, realize, stages
from packs.ingestion.primitives.discover.linkedin.connections import CONNECTIONS_CSV, SCRAPE_RECORD
from packs.powerset.primitives.install.status import InstallStatus
from packs.powerset.primitives.install.status_prose import PROSE, STAGE_EVENTS
from packs.powerset.primitives.install.steps import InstallState, InstallStep
from packs.powerset.primitives.install.controller import LINKEDIN_PEOPLE
from packs.powerset.primitives.install.workflow import _parser as source_parser

_LINKEDIN_PEOPLE = LINKEDIN_PEOPLE
_DATA_ROOT = ".powerpacks"
_MODAL = ["uv", "run", "--project", ".", "python", "packs/indexing/modal/linkedin_modal_pipeline.py"]
# Skipped steps the finished setup still lists for the user to fix.
_FOLLOW_UP_STEPS = (InstallStep.CREDENTIALS.value, InstallStep.ENRICH.value)
_COUNT_SECONDS = 2.0



def write_interactions(duckdb_path: Path, people: Path) -> dict:
    """Write each person's message counts from `people` into the local index's profiles, the one table
    that holds them, on a uniquely named copy under the shared DuckDB write lock."""
    rows = interaction_rows(people)
    with duckdb_write_lock(duckdb_path):
        fd, tmp_name = tempfile.mkstemp(prefix=f".{duckdb_path.name}.", suffix=".tmp", dir=str(duckdb_path.parent))
        os.close(fd)
        working = Path(tmp_name)
        try:
            shutil.copyfile(duckdb_path, working)
            with closing(duckdb.connect(str(working))) as conn:
                conn.execute("CREATE TEMP TABLE counts (id VARCHAR, interaction_counts JSON, total_interactions BIGINT, "
                             "last_interaction VARCHAR)")
                conn.executemany("INSERT INTO counts VALUES (?, ?, ?, ?)", rows)
                updated = conn.execute(
                    "UPDATE local_person_profiles AS p SET interaction_counts = c.interaction_counts, "
                    "total_interactions = c.total_interactions, last_interaction = c.last_interaction "
                    "FROM counts AS c WHERE p.id = c.id").fetchone()[0]
            working.replace(duckdb_path)
        except Exception:
            working.unlink(missing_ok=True)
            raise
    return {"status": "completed", "people": len(rows), "updated": updated}

class _Stopped(Exception):
    pass


def _manifest_payload(manifest: Manifest) -> dict:
    """A v2 stage manifest as the payload `_run` reads: its status, counts and error."""
    return {"status": manifest.status, **manifest.counts, "error": manifest.error}


class ProcessingOnboarding:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.status = InstallStatus(self.root)
        previous = self.status.read()
        self.retry = previous["retry_command"]
        self.saved, _ = source_parser(add_help=False).parse_known_args(shlex.split(self.retry)[1:])
        self.account_email = previous.get("account_email") or ""
        self.step = InstallStep.DEEP_CONTEXT
        self.data_root = self.root / _DATA_ROOT
        self.index = self.data_root / "search-index"
        # What this run deferred, with why, for the agent to report once search is ready.
        self.left_to_fix: list[dict] = []

    def _write(self, event: str, *, action: dict | None = None, details: dict | None = None, **values) -> dict:
        """Write `event`; only a running step is owned by this process."""
        running = PROSE[event].state is InstallState.RUNNING
        record = self.status.write(event, step=self.step, pid=os.getpid() if running else 0, retry_command=self.retry,
                                   action=action, details=details, **values)
        self.step = InstallStep(record["step"])
        return record

    def _run(self, name: str, operation: Callable[[], dict], event: str) -> dict:
        """Run `operation` under `event`, its output in the install log; a failed result stops the run."""
        self._write(event)
        self.status.directory.mkdir(parents=True, exist_ok=True)
        with self.status.log_path.open("a", encoding="utf-8") as log:
            log.write(f"[install] {name}\n")
            log.flush()
            with redirect_stdout(log), redirect_stderr(log):
                payload = operation()
            log.write(json.dumps(payload, default=str) + "\n")
        if payload.get("status") in {"failed", "not_ready", "fail", "missing"}:
            self._write("step.failed", action={"command": name}, details=payload)
            raise _Stopped(payload.get("error") or payload.get("summary") or name)
        return payload

    def _stage(self, name: str, node: Node) -> None:
        """One v2 stage under its page events: its estimate (when it prices its work), then its run
        with its counts on the page as they come in."""
        estimating, running = STAGE_EVENTS[name]
        node.on_progress = self._counter(name)
        if estimating:
            self._run(f"{name} estimate", node.estimate, estimating)
        self._run(name, lambda: _manifest_payload(node.run()), running)

    def _counter(self, name: str) -> Callable[[str, int, int], None]:
        """The stage's progress callback: its phase's count event, written at most every _COUNT_SECONDS
        and when the phase is done."""
        written_at = 0.0
        started_at: dict[str, float] = {}
        prefix = STAGE_EVENTS[name][1].split(".")[0]

        def count(phase: str, done: int, total: int) -> None:
            nonlocal written_at
            event = f"{prefix}.{name}.{phase}"
            if not total or event not in PROSE:
                return
            now = time.monotonic()
            started = started_at.setdefault(phase, now)
            if done < total and now - written_at < _COUNT_SECONDS:
                return
            written_at = now
            details: dict[str, int | float] = {"done": done, "total": total}
            if done:
                details["left_seconds"] = (now - started) / done * (total - done)
            self._write(event, done=done, total=total, details=details)

        return count

    def _modal(self, command: list[str], env: dict[str, str] | None = None) -> dict:
        """A Modal command, its output into the install log."""
        result = subprocess.run(command, cwd=self.root, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        print(result.stdout)
        return {"status": "failed" if result.returncode else "completed", "returncode": result.returncode}

    def _linkedin(self) -> None:
        """Import scraped connections on Modal when newer than their import."""
        connections, imported = self.root / CONNECTIONS_CSV, self.root / _LINKEDIN_PEOPLE
        if connections.is_file() and (not imported.is_file()
                                      or imported.stat().st_mtime_ns < connections.stat().st_mtime_ns):
            command = [*_MODAL, "import-linkedin", "--csv", str(CONNECTIONS_CSV), "--dest", _LINKEDIN_PEOPLE]
            self._run(shlex.join(command), lambda: self._modal(command), "discover.linkedin")

    def _owner(self) -> None:
        """The owner profile, once: the LinkedIn scrape records the signed-in profile, else setup's saved
        profile link (`--linkedin-url`); the mailbox is the email."""
        if (self.data_root / "deep-context" / "owner.json").is_file():
            return
        linkedin_url = ((read_json(self.root / SCRAPE_RECORD, {}) or {}).get("owner_url", "")
                        or self.saved.linkedin_url)
        email = next(iter(self.saved.gmail_email), "") or self.account_email
        if not (linkedin_url and email):
            command = f"bin/deep-context-v2 owner --linkedin-url <your LinkedIn URL> --email {email or '<your email>'}"
            self._write("discover.owner_needed", action={"command": command})
            raise _Stopped
        self._run("owner", lambda: build_owner(self.data_root, linkedin_url, [email]), "discover.owner")

    def _deferred(self, event: str, error: BaseException) -> None:
        """An optional step that failed is skipped; search is built without it and the next run tries again."""
        with self.status.log_path.open("a", encoding="utf-8") as log:
            log.write(f"[install] {event}: {type(error).__name__}: {error}\n")
        reason = {"event": event, "error_type": type(error).__name__, "error": str(error)}
        self.left_to_fix.append(reason)
        self._write(event, details=reason)

    def _enrich(self, build: Callable[[], Node]) -> None:
        """Run enrichment; LinkedIn matches the judges left wait for the user on the review page."""
        self.step = InstallStep.ENRICH
        node = build()
        try:
            self._stage("enrich", node)
        except _Stopped:
            raise
        except (Exception, SystemExit) as error:
            self._deferred("enrich.deferred", error)
            return
        self._write("enrich.done")

    def _index(self) -> None:
        self.step = InstallStep.INDEX
        result = self._run("realize", lambda: {"status": "completed", "people_csv": str(realize(self.data_root))},
                           "index.preparing")
        self._build_index(Path(result["people_csv"]))

    def _build_index(self, people: Path) -> None:
        """The Modal index of `people` unless the index on disk was built from the same people apart
        from their message counts (the fingerprint the download wrote beside it): then those counts
        are written into it here. If a reused local index fails to update or fails validation, drop
        its fingerprint and self-heal with one fresh Modal rebuild in the same run."""
        fingerprint = index_fingerprint(people)
        built = self.index / "people.sha256"
        duckdb_path = self.index / "local-search.duckdb"
        reused = (
            (self.index / "manifest.json").is_file()
            and duckdb_path.is_file()
            and built.is_file()
            and built.read_text(encoding="utf-8").strip() == fingerprint
        )

        def _rebuild_on_modal() -> None:
            command = index_command(self.data_root, people)
            self._run(shlex.join(command), lambda: self._modal(command), "index.building")

        if not reused:
            _rebuild_on_modal()
        else:
            try:
                self._run("index-interactions", lambda: write_interactions(duckdb_path, people), "index.preparing")
            except (duckdb.Error, OSError):
                # Corrupt or unreadable local DuckDB on the fast path: drop fingerprint and rebuild now.
                built.unlink(missing_ok=True)
                reused = False
                _rebuild_on_modal()
        self._write("index.done")

        def _validate() -> dict:
            result = validate_search_index(duckdb_path, people)
            if result.get("status") in {"failed", "not_ready", "fail", "missing"}:
                # Never keep a fingerprint that claims an invalid index matches `people.csv`:
                # otherwise the next refresh skips Modal rebuild and fails validation forever.
                built.unlink(missing_ok=True)
            return result

        if reused:
            self._write("validate.checking")
            initial = validate_search_index(duckdb_path, people)
            if initial.get("status") in {"failed", "not_ready", "fail", "missing"}:
                # Stale/broken reused index: invalidate fingerprint and self-heal with one Modal rebuild.
                built.unlink(missing_ok=True)
                _rebuild_on_modal()
                self._write("index.done")
                validation = self._run("validate-search-index", _validate, "validate.checking")
            else:
                validation = self._run("validate-search-index", lambda: initial, "validate.checking")
        else:
            validation = self._run("validate-search-index", _validate, "validate.checking")
        self._write("validate.done", people=validation["total_people"])
        # Search is ready; whatever was deferred is listed with what it needs. The page offers
        # the matches the judges left, counted live by the review queue.
        steps = self.status.read()["steps"]
        deferred = [steps[name]["message"] for name in _FOLLOW_UP_STEPS
                    if steps.get(name, {}).get("status") == InstallState.SKIPPED.value]
        self._write("search.ready", people=validation["total_people"], follow_ups=" ".join(deferred),
                    details={"validation": validation, "left_to_fix": self.left_to_fix})

    def run(self) -> dict:
        """The import run over the connected sources: owner, deep context, enrichment, the index."""
        return self._guarded(self._messages)

    def _messages(self) -> None:
        self._linkedin()
        archive_v1(self.data_root)
        with closing(open_store(store_path(self.data_root))) as conn:
            self._owner()
            *discover, (_, enrich) = stages(conn, self.data_root)
            for name, build in discover:
                self._stage(name, build())
            self._write("discover.done")
            self._enrich(enrich)
        self._index()

    def _guarded(self, work: Callable[[], None]) -> dict:
        """`work` under the project root; a stop leaves its record, anything else fails the step."""
        with chdir(self.root):
            load_env()
            try:
                work()
            except _Stopped:
                pass
            except (Exception, SystemExit) as error:
                # Primitives stop with SystemExit and a message (e.g. a missing key).
                self.status.directory.mkdir(parents=True, exist_ok=True)
                with self.status.log_path.open("a", encoding="utf-8") as log:
                    traceback.print_exc(file=log)
                self._write("step.failed", details={"error_type": type(error).__name__, "error": str(error)})
            return self.status.read()
