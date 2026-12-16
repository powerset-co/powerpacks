"""Read the user's LinkedIn connections in Chrome into `discover/linkedin/Connections.csv`.

Flow: open the saved Chrome profile headless on LinkedIn's connections page (a
logs in there once; the profile keeps the session) -> scroll the newest-first
list -> put the new connections on top of the existing rows -> write the CSV in
LinkedIn's export columns, which the Modal `import-linkedin` step reads.

One run makes at most LOADS_PER_RUN scroll requests, 10 people each, with a
random pause between them. A run stops once KNOWN_OVERLAP already-known
connections have loaded. `connections.json` beside the CSV records LinkedIn's own
"N connections" count, how far the run got (connections read, the load it stopped
at), whether the whole list has been read, and the signed-in user's own profile
URL. A read that ends under STALL_SHARE of the count stalled (LinkedIn stopped
sending cards): it stops there to keep the account safe, asks LinkedIn for its
data export, and says so; the next run imports that export once LinkedIn has it
ready, and reads the list again until then. A read whose tab crashed partway (a list of
thousands can take it down) keeps the people it read and is a stall the same way. Any other read that reaches the end of the list is the whole
list; how far it got against the count is recorded. Until the list is read, each
run goes LOADS_PER_RUN further down than the last. A CSV with no record is a
LinkedIn export (or an earlier setup's copy of one); the next run tops it up from
the newest end. The CSV is rewritten only when there are new people, so the Modal
import reruns only then.

Changelog:
  2026-11-25: an export's rows are parsed from its text, not split into lines first: a position
      with a line break inside its quotes kept its words but lost the break ("Head of GrowthAdvisor"),
      and a U+2028 inside one split the row.
  2026-11-13: the browser reads LinkedIn's paged API (connections_browser.js); every page is written
      to the CSV as it lands and connections.json records how far down it got (`offset`), so a run
      that dies keeps what it read and the next run goes on from there. A stall is judged on all
      the rows held, since a resumed run reads only the rest.
  2026-11-13: a read whose browser tab crashed keeps what it read and is a stall (asks for the
      export); it used to fail and lose the whole read, and every retry crashed at the same place.
  2026-11-13: pictures are fetched with a User-Agent; LinkedIn's CDN answers Python's default one
      with 403, so no picture was ever saved.
  2026-10-24: the scroll run saves one picture of the connections page (PAGE_SHOT) for the setup screen,
      and each connection's picture (PICTURES) while LinkedIn's link still works.
  2026-10-05: the read reports its count as it scrolls and returns an `outcome`
      instead of a message; the install page words it (install/status_prose.py).
  2026-10-05: a stalled read asks LinkedIn for its data export (the larger
      archive, which has Connections.csv); the next run imports it when ready.
  2026-10-05: a read that ends under STALL_SHARE of LinkedIn's "N connections"
      count is a stall, not the whole list; it used to be saved as complete and
      LinkedIn was never read again. Other reads record how far they got.
  2026-10-03: created. Replaces waiting on LinkedIn's emailed export.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import tempfile
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from packs.ingestion.primitives.common.jsonio import emit, now_iso, read_json, write_json
from packs.ingestion.primitives.setup.automations.oauth_browser import ensure_chromium
from packs.ingestion.schemas.people_schema import extract_public_identifier
from packs.ingestion.primitives.setup.automations.shell import (
    command_error,
    parse_json_fragment,
    run_streaming_command,
)
from packs.shared.csv_io import CsvIO

CONNECTIONS_CSV = Path(".powerpacks/network-import/discover/linkedin/Connections.csv")
SCRAPE_RECORD = CONNECTIONS_CSV.with_name("connections.json")
# One picture of the connections page, taken as the read starts; the setup screen shows it.
PAGE_SHOT = CONNECTIONS_CSV.with_name("connections-page.png")
# Each connection's own picture, `<public identifier>.jpg`, saved as the read finds it: LinkedIn's
# picture links expire within weeks, so the file is what the app shows later.
PICTURES = CONNECTIONS_CSV.with_name("pictures")
PICTURE_SECONDS = 10
PICTURE_WORKERS = 8
# LinkedIn's picture CDN refuses urllib's default User-Agent (`Python-urllib/3.x`) with 403.
PICTURE_USER_AGENT = "Powerpacks"
BROWSER_PROFILE = Path("~/.powerpacks/browser-profiles/linkedin")
BROWSER_SCRIPT = Path(__file__).with_name("connections_browser.js")
EXPORT_COLUMNS = ["First Name", "Last Name", "URL", "Email Address", "Company", "Position", "Connected On"]
PROFILE_URL = "https://www.linkedin.com/in/{slug}"
LOGIN_TIMEOUT_SECONDS = 900
# A load takes 0.5-1.5 s plus page time; a deep backfill run needs room for all of them.
SECONDS_PER_LOAD = 3
LOADS_PER_RUN = 300
KNOWN_OVERLAP = 25
# How far before the last backfill's end the next API read starts.
BACKFILL_OVERLAP = 40
# A read that ends with less than this share of LinkedIn's count stalled: one run
# got 10 of 298 when LinkedIn stopped sending cards. A full read can still end a
# little short, since the count includes people the list never shows (two reads a
# day apart both ended at the same 294 of 298).
STALL_SHARE = 0.05
# Opening LinkedIn's export page, and the archive download once it is ready.
EXPORT_SECONDS = 180


def _export_rows(text: str) -> list[dict[str, str]]:
    """Rows of a connections export; LinkedIn's own file opens with a Notes preamble. The rows are
    parsed from the text itself, so a quoted field keeps its line breaks."""
    header = re.search(r"^First Name,", text, re.MULTILINE)
    if header is None:
        raise ValueError("no 'First Name,' header row in the connections export")
    return list(CsvIO.dict_reader(io.StringIO(text[header.start():], newline="")))


def read_export(path: Path) -> list[dict[str, str]]:
    return _export_rows(path.read_text(encoding="utf-8-sig")) if path.is_file() else []


def _archive_connections(path: Path) -> list[dict[str, str]] | None:
    """Connections.csv from LinkedIn's data archive; None when this archive part has none."""
    with zipfile.ZipFile(path) as archive:
        name = next((name for name in archive.namelist() if name.endswith("Connections.csv")), None)
        return _export_rows(archive.read(name).decode("utf-8-sig")) if name else None


def _export_row(card: dict[str, str]) -> dict[str, str]:
    first, _, last = card["name"].partition(" ")
    return {
        "First Name": first,
        "Last Name": last,
        "URL": PROFILE_URL.format(slug=card["slug"]),
        "Email Address": "",
        "Company": "",
        "Position": card["headline"],
        "Connected On": card["connected_on"],
    }


def picture_path(folder: Path, public_identifier: str) -> Path:
    return folder / f"{public_identifier}.jpg"


def fetch_picture(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": PICTURE_USER_AGENT})
    with urllib.request.urlopen(request, timeout=PICTURE_SECONDS) as response:
        return response.read()


def save_pictures(cards: list[dict[str, str]], folder: Path, fetch: Callable[[str], bytes] = fetch_picture) -> int:
    """Save the picture of every card that has a link and no file yet; how many were saved. A
    picture that cannot be fetched is left for the next read."""
    wanted = {picture_path(folder, extract_public_identifier(PROFILE_URL.format(slug=card["slug"]))): card["picture"]
              for card in cards if card.get("picture")}
    wanted = {path: url for path, url in wanted.items() if not path.is_file()}
    if not wanted:
        return 0
    folder.mkdir(parents=True, exist_ok=True)
    saved = 0
    with ThreadPoolExecutor(max_workers=PICTURE_WORKERS) as pool:
        for path, result in zip(wanted, pool.map(lambda url: _fetched(fetch, url), wanted.values())):
            if result:
                path.write_bytes(result)
                saved += 1
    return saved


def _fetched(fetch: Callable[[str], bytes], url: str) -> bytes | None:
    try:
        return fetch(url)
    except (OSError, ValueError):
        return None


class LinkedInConnections:
    """Scrape new connections and keep the CSV newest-first; login() only signs in."""

    def __init__(self, *, csv_path: Path = CONNECTIONS_CSV, profile_dir: Path = BROWSER_PROFILE,
                 login_timeout_seconds: int = LOGIN_TIMEOUT_SECONDS, allow_login: bool = True) -> None:
        self.csv_path = csv_path
        self.profile_dir = profile_dir.expanduser()
        self.login_timeout_seconds = login_timeout_seconds
        self.allow_login = allow_login
        self.record_path = csv_path.with_name(SCRAPE_RECORD.name)

    def _browser(self, *args: str, timeout: int, on_progress: Callable[[dict], None] | None = None) -> dict[str, Any]:
        deps = ensure_chromium()
        if deps["status"] != "ok":
            return {"status": "failed", "message": deps["message"]}
        no_login = ("--no-login", "1") if not self.allow_login else ()
        result = run_streaming_command(
            ["node", str(BROWSER_SCRIPT), "--profile-dir", str(self.profile_dir),
             "--timeout-seconds", str(self.login_timeout_seconds), *no_login, *args],
            timeout=timeout, env={**os.environ, "NODE_PATH": deps["node_path"]}, on_progress=on_progress)
        return parse_json_fragment(result.stdout) if result.stdout.strip() else {
            "status": "error", "message": command_error(result)}

    def login(self) -> dict[str, Any]:
        """Make sure the saved profile is signed in; a window opens only if it is not."""
        payload = self._browser("--login-only", "1", timeout=self.login_timeout_seconds + 60)
        if payload["status"] == "ok":
            return {"status": "completed"}
        return payload if payload["status"] == "needs_user_action" else {"status": "failed", "message": payload["message"]}

    def _export(self, mode: str) -> dict[str, Any]:
        budget = self.login_timeout_seconds if self.allow_login else 0
        return self._browser("--export", mode, "--export-dir", str(self.csv_path.parent),
                             timeout=budget + EXPORT_SECONDS)

    def _import_archive(self, path: Path, existing: list[dict[str, str]], known: set[str],
                        previous: dict[str, Any]) -> dict[str, Any] | None:
        """After a stalled read, LinkedIn's own export is the whole list."""
        exported = _archive_connections(path)
        if exported is None:
            return None
        added = [row for row in exported if extract_public_identifier(row["URL"]) not in known]
        rows = [*existing, *added]
        if added:
            CsvIO.write_dict_rows(self.csv_path, EXPORT_COLUMNS, rows)
        write_json(self.record_path, {
            **previous, "status": "completed", "complete": True, "connections": len(rows), "added": len(added),
            "stopped": "export", "export": "imported", "updated_at": now_iso()})
        return {"status": "completed", "outcome": "export_imported", "complete": True, "connections": len(rows),
                "added": len(added), "path": str(self.csv_path)}

    @staticmethod
    def _new(card: dict[str, str], known: set[str], added: dict[str, Any]) -> bool:
        return card["slug"] not in added and extract_public_identifier(PROFILE_URL.format(slug=card["slug"])) not in known

    def run(self, *, on_count: Callable[[int, int], None] | None = None) -> dict[str, Any]:
        """Read new connections; `on_count(read, total)` follows the read as it scrolls. `outcome`
        says how it ended: read, partial (LinkedIn shows more), limit, stalled, export_requested,
        or export_imported."""
        existing = read_export(self.csv_path)
        known = {extract_public_identifier(row["URL"]) for row in existing} - {""}
        previous = read_json(self.record_path, {}) or {}
        if previous.get("stopped") == "stalled":
            exported = self._export("fetch")
            if exported["status"] == "needs_user_action":
                return exported
            if exported["status"] == "ok" and exported["export"] == "downloaded":
                imported = self._import_archive(Path(exported["path"]), existing, known, previous)
                if imported:
                    return imported
        backfill = previous.get("complete") is False
        max_loads = previous.get("loads", 0) + LOADS_PER_RUN if backfill else LOADS_PER_RUN
        # The API read picks up where the last backfill ended; a few back, since new people push the list down.
        start = max(0, previous.get("offset", 0) - BACKFILL_OVERLAP) if backfill else 0
        added: dict[str, dict[str, str]] = {}

        def on_progress(progress: dict) -> None:
            # Each page is written as it lands, so a run that dies keeps everything read before it.
            fresh = [card for card in progress.get("cards", []) if self._new(card, known, added)]
            if fresh:
                added.update({card["slug"]: _export_row(card) for card in fresh})
                CsvIO.write_dict_rows(self.csv_path, EXPORT_COLUMNS, [*added.values(), *existing])
            # And how far down it got, so the next run goes on from there (a whole list read before stays whole).
            if "offset" in progress and not previous.get("complete"):
                write_json(self.record_path, {**previous, "complete": False, "offset": progress["offset"], "updated_at": now_iso()})
            if on_count and progress.get("read") is not None:
                on_count(progress["read"], progress.get("total"))
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
            json.dump(sorted(known), handle)
        self.csv_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            budget = self.login_timeout_seconds if self.allow_login else 0
            payload = self._browser(
                "--known-file", handle.name, "--stop-after-known", "0" if backfill else str(KNOWN_OVERLAP),
                "--max-loads", str(max_loads), "--max-requests", str(LOADS_PER_RUN), "--start", str(start),
                "--screenshot", str(self.csv_path.with_name(PAGE_SHOT.name)),
                timeout=budget + max_loads * SECONDS_PER_LOAD, on_progress=on_progress)
        finally:
            os.unlink(handle.name)
        if payload["status"] == "needs_user_action":
            return payload
        if payload["status"] != "ok":
            return {"status": "failed", "message": payload["message"]}

        added.update({card["slug"]: _export_row(card) for card in payload["connections"] if self._new(card, known, added)})
        rows = [*added.values(), *existing]
        if not rows:
            return {"status": "failed", "message": "LinkedIn showed no connections."}
        if added:
            CsvIO.write_dict_rows(self.csv_path, EXPORT_COLUMNS, rows)
        save_pictures(payload["connections"], self.csv_path.with_name(PICTURES.name))
        total, stopped, read = payload["total"], payload["stopped"], len(payload["connections"])
        # The stall rule needs LinkedIn's count; a page that did not show one is read as far as it goes.
        # A tab that crashed partway stalled too: a rerun scrolls from the top and crashes again.
        stalled = stopped == "crashed" or total is not None and stopped == "end" and len(rows) < total * STALL_SHARE
        complete = (previous.get("complete", True) if stopped == "known"
                    else stopped == "end" and not stalled)
        # A stalled read asks LinkedIn for the data export; a later run imports it.
        export = self._export("request").get("export", "") if stalled else previous.get("export", "")
        write_json(self.record_path, {
            "status": "completed", "complete": complete, "total": total, "connections": len(rows),
            "added": len(added), "loads": payload["loads"], "offset": payload.get("offset", 0),
            "stopped": "stalled" if stalled else stopped,
            "export": export,
            "owner_url": PROFILE_URL.format(slug=payload["owner_slug"]) if payload["owner_slug"] else "",
            "updated_at": now_iso()})
        outcome = ("export_requested" if stalled and export in ("requested", "pending") else "stalled" if stalled
                   else "limit" if stopped == "limit" else "partial" if total is not None and len(rows) < total else "read")
        return {
            "status": "completed",
            "outcome": outcome,
            "read": read,
            "total": total,
            "connections": len(rows),
            "added": len(added),
            "complete": complete,
            "path": str(self.csv_path),
        }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--csv", type=Path, default=CONNECTIONS_CSV)
    parser.add_argument("--profile-dir", type=Path, default=BROWSER_PROFILE)
    parser.add_argument("--login-timeout-seconds", type=int, default=LOGIN_TIMEOUT_SECONDS)
    args = parser.parse_args()
    payload = LinkedInConnections(csv_path=args.csv, profile_dir=args.profile_dir,
                                  login_timeout_seconds=args.login_timeout_seconds).run()
    emit(payload)
    return 0 if payload["status"] == "completed" else 10 if payload["status"] == "needs_user_action" else 1


if __name__ == "__main__":
    raise SystemExit(main())
