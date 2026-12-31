from __future__ import annotations

import fcntl
import hashlib
import importlib.util
import io
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from packs.ingestion.primitives.common.jsonio import write_json
from packs.shared.csv_io import CsvIO


ROOT = Path(__file__).resolve().parents[1]
PRIMITIVE = ROOT / "packs/ingestion/primitives/discover/messages/whatsapp_wacli.py"

# The wacli BINARY CLIENT is a package of single-concern modules; each name is
# patched on the module that DEFINES it (`binary` install/`wacli --json`,
# `store_db` SQLite reads, `auth`/`pairing`/`qr` linking, `sync` one sync pass,
# `backfill` + `depth`/`depth_results` history depth, `runtime` process/errors,
# `util` pure helpers, `paths` artifact locations). `mod` is only the CLI entry
# (argparse + status snapshot + main), and `extract` is the EXTRACTOR that
# composes the package (Contact + store→CSV parse/write + WhatsAppExtractor.run
# + the run/export CLI). Both the client and the extractor call across modules
# through the module object, so a patch at the definition is the one that lands.
import importlib as _importlib  # noqa: E402

mod = _importlib.import_module(
    "packs.ingestion.primitives.discover.messages.whatsapp_wacli"
)
extract = _importlib.import_module(
    "packs.ingestion.primitives.discover.messages.extract_whatsapp"
)
_WACLI = "packs.ingestion.primitives.discover.messages.wacli."
auth = _importlib.import_module(_WACLI + "auth")
backfill = _importlib.import_module(_WACLI + "backfill")
binary = _importlib.import_module(_WACLI + "binary")
depth = _importlib.import_module(_WACLI + "depth")
depth_db = _importlib.import_module(_WACLI + "depth_db")
depth_results = _importlib.import_module(_WACLI + "depth_results")
message_db = _importlib.import_module(_WACLI + "message_db")
pairing = _importlib.import_module(_WACLI + "pairing")
paths = _importlib.import_module(_WACLI + "paths")
payloads = _importlib.import_module(_WACLI + "payloads")
qr = _importlib.import_module(_WACLI + "qr")
runtime = _importlib.import_module(_WACLI + "runtime")
store_db = _importlib.import_module(_WACLI + "store_db")
sync = _importlib.import_module(_WACLI + "sync")
util = _importlib.import_module(_WACLI + "util")


def create_wacli_db(store: Path) -> None:
    store.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(store / "wacli.db")
    try:
        conn.executescript(
            """
            CREATE TABLE chats (
                jid TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                name TEXT,
                last_message_ts INTEGER,
                archived INTEGER NOT NULL DEFAULT 0,
                pinned INTEGER NOT NULL DEFAULT 0,
                muted_until INTEGER NOT NULL DEFAULT 0,
                unread INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE contacts (
                jid TEXT PRIMARY KEY,
                phone TEXT,
                push_name TEXT,
                full_name TEXT,
                first_name TEXT,
                business_name TEXT,
                system_name TEXT,
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE groups (
                jid TEXT PRIMARY KEY,
                name TEXT,
                owner_jid TEXT,
                created_ts INTEGER,
                is_parent INTEGER NOT NULL DEFAULT 0,
                linked_parent_jid TEXT,
                left_at INTEGER,
                updated_at INTEGER NOT NULL
            );
            CREATE TABLE group_participants (
                group_jid TEXT NOT NULL,
                user_jid TEXT NOT NULL,
                role TEXT,
                updated_at INTEGER NOT NULL,
                PRIMARY KEY (group_jid, user_jid)
            );
            CREATE TABLE messages (
                rowid INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_jid TEXT NOT NULL,
                chat_name TEXT,
                msg_id TEXT NOT NULL,
                sender_jid TEXT,
                sender_name TEXT,
                ts INTEGER NOT NULL,
                from_me INTEGER NOT NULL,
                text TEXT,
                display_text TEXT,
                revoked INTEGER NOT NULL DEFAULT 0,
                deleted_for_me INTEGER NOT NULL DEFAULT 0,
                UNIQUE(chat_jid, msg_id)
            );
            """
        )
        conn.executemany(
            "INSERT INTO contacts (jid, phone, push_name, full_name, first_name, business_name, system_name, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("14155550101@s.whatsapp.net", "+14155550101", "Jane", "Jane Doe", "", "", "", 1),
                ("14155550202@s.whatsapp.net", "+14155550202", "Bob", "", "", "", "", 1),
                ("14155550303@s.whatsapp.net", "+14155550303", "Charlie", "", "", "", "", 1),
                ("14155550404@s.whatsapp.net", "+14155550404", "Left Group", "", "", "", "", 1),
            ],
        )
        conn.executemany(
            "INSERT INTO chats (jid, kind, name, last_message_ts) VALUES (?, ?, ?, ?)",
            [
                ("14155550101@s.whatsapp.net", "dm", "Jane Chat", 1735689600),
                ("987654321@g.us", "group", "Founders", 1735689700),
                ("111222333@g.us", "group", "Old Group", 1735689800),
            ],
        )
        conn.executemany(
            "INSERT INTO groups (jid, name, owner_jid, created_ts, is_parent, linked_parent_jid, left_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("987654321@g.us", "Founders", "", 1, 0, None, None, 1),
                ("111222333@g.us", "Old Group", "", 1, 0, None, 1735689900, 1),
            ],
        )
        conn.executemany(
            "INSERT INTO group_participants (group_jid, user_jid, role, updated_at) VALUES (?, ?, ?, ?)",
            [
                ("987654321@g.us", "14155550202@s.whatsapp.net", "participant", 1),
                ("987654321@g.us", "14155550303@s.whatsapp.net", "participant", 1),
                ("111222333@g.us", "14155550404@s.whatsapp.net", "participant", 1),
            ],
        )
        conn.executemany(
            "INSERT INTO messages (chat_jid, chat_name, msg_id, sender_jid, sender_name, ts, from_me, text, display_text) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    "14155550101@s.whatsapp.net",
                    "Jane Chat",
                    "m1",
                    "14155550101@s.whatsapp.net",
                    "Jane",
                    1735689600,
                    0,
                    "SECRET BODY ONE",
                    "SECRET BODY ONE",
                ),
                (
                    "14155550101@s.whatsapp.net",
                    "Jane Chat",
                    "m2",
                    "14155550101@s.whatsapp.net",
                    "Jane",
                    1735689700,
                    1,
                    "SECRET BODY TWO",
                    "SECRET BODY TWO",
                ),
            ],
        )
        conn.commit()
    finally:
        conn.close()


class ImportWhatsAppWacliTests(unittest.TestCase):
    def test_default_max_messages_is_unlimited(self) -> None:
        self.assertEqual(sync.DEFAULT_MAX_MESSAGES, 0)
        self.assertEqual(auth.DEFAULT_IDLE_EXIT, "30s")
        self.assertEqual(sync.effective_max_messages(0, 25000), 0)
        self.assertEqual(sync.effective_max_messages(10000, 25000), 26000)

    def test_resolve_effective_max(self) -> None:
        # No cap by default, on an empty store or a populated one: a cap counts
        # group chatter and drops the messages that arrive after it.
        self.assertEqual(sync.DEFAULT_INCREMENTAL_BUDGET, 0)
        self.assertEqual(sync.resolve_effective_max(0, 0), 0)
        self.assertEqual(sync.resolve_effective_max(0, 25000), 0)

        # An explicit positive low-level cap still wins.
        self.assertEqual(sync.resolve_effective_max(10000, 25000), 26000)
        self.assertEqual(sync.resolve_effective_max(10000, 0), 10000)

    def test_sync_that_reaches_its_cap_moves_on(self) -> None:
        capped = runtime.CommandResult(returncode=1, stdout="Synced 2050 messages... Stopping sync.",
                                       stderr="storage limit reached: message is 20355, limit is 20355", json={})
        with mock.patch.object(runtime, "run_command", return_value=capped):
            summary = sync.run_sync(Path("/tmp/wacli"), timeout=60, idle_exit="30s", max_messages=20355)
        self.assertTrue(summary["capped"])
        failed = runtime.CommandResult(returncode=1, stdout="", stderr="connection lost", json={})
        with mock.patch.object(runtime, "run_command", return_value=failed), \
             self.assertRaises(runtime.PrimitiveFailed):
            sync.run_sync(Path("/tmp/wacli"), timeout=60, idle_exit="30s", max_messages=20355)

    def test_cold_bootstrap_default_allows_three_hours(self) -> None:
        self.assertEqual(auth.DEFAULT_AUTH_TIMEOUT, 10800)
        self.assertEqual(sync.DEFAULT_SYNC_TIMEOUT, 10800)

    def test_history_depth_defaults_are_paced(self) -> None:
        self.assertEqual(depth_results.DEFAULT_HISTORY_DEPTH_NO_GROWTH_LIMIT, 1)
        self.assertEqual(backfill.DEFAULT_HISTORY_DEPTH_BATCH_SIZE, 10)
        self.assertEqual(backfill.DEFAULT_HISTORY_DEPTH_MAX_IN_FLIGHT, 10)
        self.assertEqual(backfill.DEFAULT_HISTORY_DEPTH_RESPONSE_WAIT, "10s")
        self.assertEqual(backfill.DEFAULT_HISTORY_DEPTH_BATCH_DELAY, "10s")
        self.assertEqual(backfill.DEFAULT_HISTORY_DEPTH_TIMEOUT_BACKOFF, "1m")

    def test_auth_status_carries_linked_jid_for_self_exclusion(self) -> None:
        linked_jid = "15550009999@s.whatsapp.net"
        with mock.patch.object(
            binary,
            "wacli_json",
            return_value={
                "success": True,
                "data": {
                    "authenticated": True,
                    "linked_jid": linked_jid,
                },
            },
        ):
            status = auth.auth_status(Path("/tmp/wacli-store"))

        self.assertIsInstance(status, payloads.AuthStatus)
        self.assertTrue(status.authenticated)
        self.assertEqual(status.linked_jid, linked_jid)
        self.assertEqual(status.as_payload(), {
            "authenticated": True, "raw_success": True, "error": None,
        })
        self.assertEqual(status.as_payload(include_linked_jid=True), {
            "authenticated": True, "raw_success": True, "error": None,
            "linked_jid": linked_jid,
        })

    def test_auth_status_serializes_only_available_qr_artifacts(self) -> None:
        for html_exists, png_exists in ((False, False), (True, False), (False, True), (True, True)):
            with self.subTest(html=html_exists, png=png_exists), tempfile.TemporaryDirectory() as td:
                root = Path(td)
                html, png = root / "qr.html", root / "qr.png"
                expected = {"authenticated": False, "raw_success": False, "error": "unlinked"}
                if html_exists:
                    html.write_text("synthetic QR page")
                    expected["qr_page"] = str(html)
                if png_exists:
                    png.write_bytes(b"synthetic QR image")
                    expected["qr_png"] = str(png)
                    expected["qr_updated_at"] = datetime.fromtimestamp(
                        png.stat().st_mtime, timezone.utc,
                    ).replace(microsecond=0).isoformat().replace("+00:00", "Z")
                with mock.patch.object(auth, "DEFAULT_QR_HTML", html), \
                     mock.patch.object(auth, "DEFAULT_QR_PNG", png), \
                     mock.patch.object(binary, "wacli_json", return_value={
                         "success": False, "error": "unlinked", "data": {"authenticated": False},
                     }):
                    status = auth.auth_status(root)
                self.assertEqual(status.as_payload(), expected)
                self.assertEqual(list(status.as_payload()), list(expected))

    def test_auth_report_keeps_linking_and_qr_output(self) -> None:
        for authenticated_before in (False, True):
            with self.subTest(authenticated_before=authenticated_before), tempfile.TemporaryDirectory() as td:
                store = Path(td)
                before = payloads.AuthStatus(authenticated=authenticated_before, raw_success=True, error=None, linked_jid="")
                after = payloads.AuthStatus(authenticated=True, raw_success=True, error=None, linked_jid="15550100@s.whatsapp.net")
                doctor = {"success": True, "data": {"connected": False}}
                with mock.patch.object(binary, "ensure_wacli_installed", return_value={}), \
                     mock.patch.object(binary, "wacli_json", return_value=doctor), \
                     mock.patch.object(auth, "auth_status", side_effect=[before, after]), \
                     mock.patch.object(auth, "run_auth", return_value=auth.AuthRunResult(
                         command="wacli auth", qr_page="page", qr_png="image",
                         connected_event=False,
                     )) as run_auth, \
                     mock.patch.object(pairing, "write_pairing_marker") as write_marker, \
                     mock.patch.object(pairing, "pairing_full_sync_status", return_value=pairing.PairingStatus(
                         state="full_sync", can_deepen=False, paired_wacli_version=binary.WACLI_PINNED_VERSION,
                     )):
                    result = auth.auth_report(store, open_qr_page=False)
                self.assertEqual(result["status"], "linked")
                self.assertEqual(result["doctor"], doctor)
                self.assertEqual(result["auth"]["authenticated_before"], authenticated_before)
                self.assertTrue(result["auth"]["authenticated_after"])
                self.assertEqual(result["qr_page"], "" if authenticated_before else "page")
                self.assertEqual(result["qr_png"], "" if authenticated_before else "image")
                self.assertEqual(run_auth.call_count, int(not authenticated_before))
                self.assertEqual(write_marker.call_count, int(not authenticated_before))

    def test_extractor_failure_serializes_auth_status(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            status = payloads.AuthStatus(authenticated=False, raw_success=False, error="unlinked", linked_jid="", qr_page="page")
            with mock.patch.object(binary, "ensure_wacli_installed", side_effect=RuntimeError("synthetic failure")), \
                 mock.patch.object(auth, "auth_status", return_value=status):
                result = extract.WhatsAppExtractor(store=root / "store").run(
                    output_csv=root / "contacts.csv", output_jsonl=root / "contacts.jsonl",
                    manifest=root / "manifest.json", progress_jsonl=None, max_messages=0,
                )
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["auth_after_failure"], {
                "authenticated": False, "raw_success": False, "error": "unlinked", "qr_page": "page",
            })
            self.assertEqual(json.loads((root / "manifest.json").read_text()), result)

    def test_history_depth_cutoff_is_three_calendar_years(self) -> None:
        leap_day = datetime(2024, 2, 29, 12, tzinfo=timezone.utc)
        cutoff = datetime.fromtimestamp(
            util.history_depth_cutoff_ts(leap_day),
            timezone.utc,
        )
        self.assertEqual(cutoff, datetime(2021, 2, 28, 12, tzinfo=timezone.utc))

    def test_qr_payloads_are_redacted_from_diagnostics(self) -> None:
        text = 'before\n2@secret-whatsapp-pairing-payload\n{"event":"qr_code","data":{"code":"2@secret"}}\nafter'
        self.assertEqual(
            qr.redact_qr_payloads(text),
            f"before\n{qr.QR_REDACTION}\n{qr.QR_REDACTION}\nafter",
        )

    def test_qr_page_draws_the_payload_as_a_png_with_nothing_installed(self) -> None:
        with tempfile.TemporaryDirectory() as td, mock.patch("shutil.which", return_value=None):
            png, page = Path(td) / "whatsapp-qr.png", Path(td) / "whatsapp-qr.html"
            qr.update_qr_page("https://wa.me/settings/linked_devices#2@synthetic", png, page, open_page=False)
            self.assertEqual(png.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
            self.assertIn('<img src="whatsapp-qr.png"', page.read_text())

    def run_fake_auth(self, lines: list[str], *, exits: int | None = None, **options):
        """Run `run_auth` against a wacli that writes `lines` to its log, then keeps
        running (the history download) or exits with `exits`."""
        class FakeProc:
            def __init__(self, cmd, *, stdout, **kwargs) -> None:
                self.cmd, self.kwargs = cmd, kwargs
                stdout.write("".join(f"{line}\n" for line in lines))
                stdout.flush()
                self.returncode = exits
                self.killed = False

            def poll(self):
                return self.returncode

            def kill(self) -> None:
                self.killed = True
                self.returncode = -9

            def wait(self) -> int:
                return self.returncode

        procs: list[FakeProc] = []
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(auth, "DEFAULT_AUTH_LOG", Path(td) / "wacli-auth.log"), \
                mock.patch.object(auth.subprocess, "Popen",
                                  side_effect=lambda cmd, **kw: procs.append(FakeProc(cmd, **kw)) or procs[-1]), \
                mock.patch.object(qr, "update_qr_page") as update_qr_page:
            result = auth.run_auth(Path("/tmp/wacli-store"), timeout=1, idle_exit="30s", **options)
        return result, procs[0], update_qr_page

    def test_auth_returns_at_the_scan_and_leaves_the_history_download_running(self) -> None:
        result, proc, update_qr_page = self.run_fake_auth(["2@qr-payload", '{"event":"connected","ts":1}'])

        self.assertTrue(result.connected_event)
        self.assertFalse(proc.killed)
        self.assertIsNone(proc.poll())  # still downloading
        self.assertTrue(proc.kwargs["start_new_session"])
        self.assertIn("--idle-exit", result.command)
        update_qr_page.assert_called()

    def test_auth_can_render_qr_without_opening_browser(self) -> None:
        _, _, update_qr_page = self.run_fake_auth(["2@qr-payload", '{"event":"connected","ts":1}'],
                                                   open_qr_page=False)

        self.assertFalse(update_qr_page.call_args.kwargs["open_page"])

    def test_a_phone_number_from_the_page_relinks_by_phone_and_keeps_the_code_out_of_the_record(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            request, code = Path(td) / "wacli-phone.txt", Path(td) / "wacli-pair-code.txt"
            outputs = [["2@qr-payload"], ['{"event":"pair_code","data":{"code":"ABCD-EFGH","phone":"14155550100"},"ts":1}',
                                         '{"event":"connected","ts":2}']]

            class FakeProc:
                def __init__(self, cmd, *, stdout, **kwargs) -> None:
                    self.cmd, self.returncode, self.terminated = cmd, None, False
                    stdout.write("".join(f"{line}\n" for line in outputs[len(procs)]))
                    stdout.flush()
                    if not procs:
                        request.write_text("14155550100")  # the page asks while the QR waits

                def poll(self):
                    return self.returncode

                def terminate(self) -> None:
                    self.terminated, self.returncode = True, -15

                def wait(self) -> int:
                    return self.returncode

            procs: list[FakeProc] = []
            with mock.patch.object(auth, "DEFAULT_AUTH_LOG", Path(td) / "wacli-auth.log"), \
                    mock.patch.object(auth, "DEFAULT_PHONE_REQUEST", request), \
                    mock.patch.object(auth, "DEFAULT_PAIR_CODE", code), \
                    mock.patch.object(auth, "DEFAULT_QR_PNG", Path(td) / "qr.png"), \
                    mock.patch.object(auth, "DEFAULT_QR_HTML", Path(td) / "qr.html"), \
                    mock.patch.object(auth.subprocess, "Popen",
                                      side_effect=lambda cmd, **kw: procs.append(FakeProc(cmd, **kw)) or procs[-1]), \
                    mock.patch.object(qr, "update_qr_page"):
                result = auth.run_auth(Path("/tmp/wacli-store"), timeout=5, idle_exit="30s", open_qr_page=False)

            self.assertTrue(result.connected_event)
            self.assertTrue(procs[0].terminated)
            self.assertIn("--qr-format", procs[0].cmd)
            self.assertEqual(procs[1].cmd[procs[1].cmd.index("--phone") + 1], "14155550100")
            self.assertEqual(code.read_text(), "ABCD-EFGH")
            self.assertFalse(request.exists())

    def test_auth_that_ends_before_a_scan_offers_the_phone_number(self) -> None:
        with self.assertRaises(runtime.PrimitiveBlocked) as ctx:
            self.run_fake_auth(["2@qr-payload"], exits=1)

        # Nothing said why and no number came before the deadline: the stop still points to the phone.
        self.assertIn("phone number", ctx.exception.payload["message"])

    def fake_link(self, td: str, outputs: list[list[str]], *, exits: list[int | None], on_start=None):
        """run_auth over fake wacli runs: run i prints outputs[i] and exits with exits[i] (None: waits)."""
        files = {name: Path(td) / f"{name}.txt" for name in ("phone", "code", "failed")}

        class FakeProc:
            def __init__(self, cmd, *, stdout, **kwargs) -> None:
                self.cmd, self.terminated = cmd, False
                self.returncode = exits[len(procs)]
                stdout.write("".join(f"{line}\n" for line in outputs[len(procs)]))
                stdout.flush()
                if on_start:
                    on_start(len(procs), files)

            def poll(self):
                return self.returncode

            def terminate(self) -> None:
                self.terminated, self.returncode = True, -15

            def kill(self) -> None:
                self.returncode = -9

            def wait(self) -> int:
                return self.returncode

        procs: list[FakeProc] = []
        with mock.patch.object(auth, "DEFAULT_AUTH_LOG", Path(td) / "wacli-auth.log"), \
                mock.patch.object(auth, "DEFAULT_PHONE_REQUEST", files["phone"]), \
                mock.patch.object(auth, "DEFAULT_PAIR_CODE", files["code"]), \
                mock.patch.object(auth, "DEFAULT_QR_FAILED", files["failed"]), \
                mock.patch.object(auth, "DEFAULT_QR_PNG", Path(td) / "qr.png"), \
                mock.patch.object(auth, "DEFAULT_QR_HTML", Path(td) / "qr.html"), \
                mock.patch.object(auth.subprocess, "Popen",
                                  side_effect=lambda cmd, **kw: procs.append(FakeProc(cmd, **kw)) or procs[-1]), \
                mock.patch.object(qr, "update_qr_page"):
            try:
                return auth.run_auth(Path("/tmp/wacli-store"), timeout=5, idle_exit="30s", open_qr_page=False), procs, files
            except runtime.PrimitiveBlocked as blocked:
                return blocked, procs, files

    def test_a_refused_scan_waits_for_a_phone_number_instead_of_ending(self) -> None:
        notes: list[str] = []

        def on_start(index: int, files: dict[str, Path]) -> None:
            if index == 0:
                # The page reads the reason, then sends a number while the link waits.
                threading.Timer(0.3, lambda: (notes.append(files["failed"].read_text()),
                                              files["phone"].write_text("14155550100"))).start()

        with tempfile.TemporaryDirectory() as td:
            result, procs, files = self.fake_link(
                td, [["2@qr-payload", "Error: WhatsApp requires passkey verification, which wacli cannot safely complete yet"],
                     ['{"event":"connected","ts":2}']], exits=[1, None], on_start=on_start)

            self.assertTrue(result.connected_event)
            self.assertIn("passkey verification", notes[0])
            self.assertIn("phone number", notes[0])
            self.assertEqual(procs[1].cmd[procs[1].cmd.index("--phone") + 1], "14155550100")
            self.assertFalse(files["failed"].exists())

    def test_wacli_refusal_wording_maps_to_the_phone_fallback(self) -> None:
        from packs.ingestion.primitives.discover.messages.wacli.util import qr_link_failure
        for line in ('{"event":"error","data":{"message":"WhatsApp requires passkey confirmation, which wacli '
                     'cannot safely complete yet; preserve any existing authenticated store"}}',
                     'unsupported QR pairing state "err-new"; update wacli and try again',
                     "unexpected QR pairing state; run `wacli auth` again",
                     "QR scanned, but multi-device is not enabled on the phone",
                     "QR pairing failed: context canceled"):
            self.assertIn("phone number", qr_link_failure(line) or "", line)
        self.assertIsNone(qr_link_failure("websocket closed"))
        self.assertIn("phone number", qr_link_failure("QR code timed out; run `wacli auth` again") or "")

    def test_a_qr_run_that_ends_unlinked_offers_the_phone_number_until_the_deadline(self) -> None:
        notes: list[str] = []
        real_wait = auth.wait_for_phone

        def on_start(index: int, files: dict[str, Path]) -> None:
            # The reason the page reads, captured as the run starts waiting for a number.
            auth_wait.side_effect = lambda *args: (notes.append(files["failed"].read_text()), real_wait(*args))[1]

        with tempfile.TemporaryDirectory() as td, mock.patch.object(auth, "time") as clock, \
                mock.patch.object(auth, "wait_for_phone") as auth_wait:
            clock.sleep = lambda seconds: time.sleep(0.001)
            ticks = iter(range(10_000))
            clock.time = lambda: next(ticks) * 0.05  # the 5 s deadline passes after ~100 polls
            blocked, procs, _ = self.fake_link(
                td, [["2@qr-payload", "QR code timed out; run `wacli auth` again to get a new code"]],
                exits=[1], on_start=on_start)
        self.assertIsInstance(blocked, runtime.PrimitiveBlocked)
        self.assertEqual(len(procs), 1)
        self.assertEqual(notes, ["The QR code didn't link. Link with your phone number instead."])
        self.assertIn("phone number", blocked.payload["message"])
        self.assertNotIn("command timed out", blocked.payload.get("detail", ""))

    def test_waiting_for_history_holds_until_wacli_releases_the_store(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = Path(td)
            holder = (store / "LOCK").open("a")
            fcntl.flock(holder, fcntl.LOCK_EX)
            done = threading.Event()
            counts: list[int] = []
            with mock.patch.object(auth, "HISTORY_COUNT_SECONDS", 0.05):
                waiter = threading.Thread(target=lambda: (auth.wait_for_history(store, on_count=counts.append),
                                                          done.set()))
                waiter.start()
                self.assertFalse(done.wait(0.3))
                fcntl.flock(holder, fcntl.LOCK_UN)
                holder.close()
                self.assertTrue(done.wait(2))
                waiter.join()
            self.assertTrue(counts)  # the download's message count was followed while it ran

    def test_export_reads_metadata_without_message_bodies(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            store = tmp / "wacli"
            create_wacli_db(store)
            contacts, diagnostics = extract.export_contacts_from_store(store, name_fallback_csv=None)
            csv_path = tmp / "contacts.csv"
            jsonl_path = tmp / "contacts.jsonl"

            self.assertEqual(extract.write_csv(csv_path, contacts), 3)
            self.assertEqual(extract.write_jsonl(jsonl_path, contacts), 3)
            self.assertFalse(diagnostics["queries_read_message_body_columns"])
            self.assertEqual(diagnostics["left_groups_skipped"], 1)

            with csv_path.open(encoding="utf-8") as handle:
                rows = list(CsvIO.dict_reader(handle))
            by_phone = {row["phone"]: row for row in rows}
            self.assertEqual(by_phone["+14155550101"]["message_count"], "2")
            self.assertEqual(by_phone["+14155550101"]["whatsapp_message_count"], "2")
            self.assertEqual(by_phone["+14155550202"]["is_in_group_chats"], "true")
            self.assertEqual(by_phone["+14155550202"]["group_names"], "Founders")
            self.assertEqual(by_phone["+14155550303"]["group_names"], "Founders")
            self.assertNotIn("+14155550404", by_phone)

            exported_text = csv_path.read_text(encoding="utf-8") + jsonl_path.read_text(encoding="utf-8")
            self.assertNotIn("SECRET BODY", exported_text)

    def test_group_members_are_credited_with_their_own_group_messages(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "wacli"
            create_wacli_db(store)
            conn = sqlite3.connect(store / "wacli.db")
            rows = []
            for jid, group, count, from_me in (
                ("14155550202@s.whatsapp.net", "987654321@g.us", 12, 0),  # group-only, past the floor
                ("14155550303@s.whatsapp.net", "987654321@g.us", 3, 0),   # group-only, below it
                ("14155550101@s.whatsapp.net", "987654321@g.us", 2, 0),   # has a direct chat too
                ("14155550101@s.whatsapp.net", "987654321@g.us", 5, 1),   # the owner's own, never counted
                ("14155550404@s.whatsapp.net", "111222333@g.us", 20, 0),  # a group the owner left
            ):
                rows += [(group, f"{jid}-{from_me}-{i}", jid, 1735690000 + i, from_me) for i in range(count)]
            conn.executemany("INSERT INTO messages (chat_jid, msg_id, sender_jid, ts, from_me) VALUES (?, ?, ?, ?, ?)", rows)
            conn.commit()
            conn.close()

            contacts, _ = extract.export_contacts_from_store(store, name_fallback_csv=None)

            self.assertEqual(contacts["+14155550202"].message_count, 12)
            self.assertEqual(contacts["+14155550202"].last_message, extract.epoch_to_iso(1735690011))
            self.assertIsNone(contacts["+14155550303"].message_count)
            self.assertEqual(contacts["+14155550101"].message_count, 4)
            self.assertNotIn("+14155550404", contacts)

    def test_store_db_is_canonical_for_extractor_metadata_reads(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "wacli"
            create_wacli_db(store)
            session = sqlite3.connect(store / "session.db")
            try:
                session.execute("CREATE TABLE whatsmeow_lid_map (lid TEXT, pn TEXT)")
                session.execute(
                    "INSERT INTO whatsmeow_lid_map (lid, pn) VALUES (?, ?)",
                    ("90001", "14155550101@s.whatsapp.net"),
                )
                session.commit()
            finally:
                session.close()

            conn = store_db.open_wacli_db(store)
            try:
                # store_db owns the read of wacli's own schema; the extractor
                # only types those rows, so every store_db column must reach
                # the typed row unchanged.
                for jid, raw in store_db.contacts_by_jid(conn).items():
                    contact = extract.load_contacts_by_jid(conn)[jid]
                    self.assertEqual(
                        (contact.phone, contact.push_name, contact.full_name,
                         contact.first_name, contact.business_name, contact.system_name),
                        tuple(
                            str(raw.get(field) or "")
                            for field in ("phone", "push_name", "full_name", "first_name",
                                          "business_name", "system_name")
                        ),
                    )
                for jid, raw in store_db.message_stats(conn).items():
                    stat = extract.load_message_stats(conn)[jid]
                    self.assertEqual(
                        (stat.message_count, stat.last_message),
                        (int(raw["message_count"] or 0), raw["last_message"] or None),
                    )
                self.assertEqual(
                    extract.group_participant_counts(conn),
                    store_db.group_participant_counts(conn),
                )
                with self.assertRaises(sqlite3.OperationalError):
                    conn.execute("DELETE FROM contacts")
            finally:
                conn.close()

            expected_lids = {
                "90001": "14155550101@s.whatsapp.net",
                "90001@lid": "14155550101@s.whatsapp.net",
            }
            self.assertEqual(extract.load_lid_map(store), expected_lids)
            self.assertEqual(store_db.load_lid_map(store), expected_lids)

    def test_store_db_phone_forms_keep_us_country_code(self) -> None:
        self.assertEqual(
            store_db.whatsapp_phone_digit_forms("+1 (415) 555-0101"),
            ("14155550101", "4155550101"),
        )
        self.assertEqual(
            store_db.whatsapp_phone_digit_forms("415-555-0101"),
            ("4155550101", "14155550101"),
        )
        self.assertEqual(
            store_db.whatsapp_dm_jids(("+14155550101", "+442071838750")),
            (
                "14155550101@s.whatsapp.net",
                "4155550101@s.whatsapp.net",
                "14155550101@lid",
                "442071838750@s.whatsapp.net",
                "442071838750@lid",
            ),
        )

    def test_export_supports_sparse_wacli_metadata_schema(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "wacli"
            store.mkdir()
            conn = sqlite3.connect(store / "wacli.db")
            try:
                conn.executescript(
                    """
                    CREATE TABLE contacts (jid TEXT PRIMARY KEY, phone TEXT);
                    CREATE TABLE chats (jid TEXT PRIMARY KEY);
                    CREATE TABLE messages (chat_jid TEXT NOT NULL);
                    INSERT INTO contacts VALUES ('14155550101@s.whatsapp.net', '+14155550101');
                    INSERT INTO chats VALUES ('14155550101@s.whatsapp.net');
                    INSERT INTO messages VALUES ('14155550101@s.whatsapp.net');
                    """
                )
                conn.commit()
            finally:
                conn.close()

            contacts, diagnostics = extract.export_contacts_from_store(store)

            self.assertEqual(list(contacts), ["+14155550101"])
            self.assertEqual(contacts["+14155550101"].message_count, 1)
            self.assertIsNone(contacts["+14155550101"].last_message)
            self.assertEqual(diagnostics["direct_chats"], 1)

    def test_export_command_writes_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            store = tmp / "wacli"
            create_wacli_db(store)
            output_csv = tmp / "contacts.csv"
            output_jsonl = tmp / "contacts.jsonl"
            manifest = tmp / "manifest.json"

            stdout = io.StringIO()
            # The `export` command body is inlined in `extract.main`; drive it via
            # the CLI (empty --name-fallback-csv -> no fallback). `wacli_version`
            # is looked up in the extractor module, so patch it there.
            with mock.patch.object(binary, "wacli_version", return_value={"path": "/tmp/wacli", "version": "wacli test"}), \
                    redirect_stdout(stdout):
                rc = extract.main([
                    "export",
                    "--store", str(store),
                    "--output-csv", str(output_csv),
                    "--output-jsonl", str(output_jsonl),
                    "--manifest", str(manifest),
                    "--max-group-participants", "30",
                    "--name-fallback-csv", "",
                ])
            self.assertEqual(rc, 0)
            payload = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "completed")
            self.assertEqual(payload["counts"]["contacts"], 3)
            self.assertFalse(payload["privacy"]["export_reads_message_bodies"])

    def test_a_left_group_in_the_participant_cache_adds_no_members_or_counts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "wacli"
            create_wacli_db(store)  # 111222333@g.us is a group the owner left
            write_json(sync.group_participants_cache_path(store), {"version": 1, "groups": {
                "111222333@g.us": {"jid": "111222333@g.us", "name": "Old Group", "participant_count": 1,
                                   "participants": [{"phone": "+14155557777", "name": "Old Member"}]},
            }})
            conn = sqlite3.connect(store / "wacli.db")
            conn.executemany("INSERT INTO messages (chat_jid, msg_id, sender_jid, ts, from_me) VALUES (?, ?, ?, ?, 0)",
                             [("111222333@g.us", f"old-{i}", "14155557777@s.whatsapp.net", 1735690000 + i) for i in range(15)])
            conn.commit()
            conn.close()

            contacts, _ = extract.export_contacts_from_store(store, name_fallback_csv=None)
            self.assertNotIn("+14155557777", contacts)
            kept, _ = extract.export_contacts_from_store(store, include_left_groups=True, name_fallback_csv=None)
            self.assertEqual(kept["+14155557777"].message_count, 15)

    def test_export_uses_live_group_participant_cache(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            store = tmp / "wacli"
            create_wacli_db(store)
            cache_path = sync.group_participants_cache_path(store)
            write_json(cache_path, {
                "version": 1,
                "groups": {
                    "cached-group@g.us": {
                        "jid": "cached-group@g.us",
                        "name": "Cached Group",
                        "participant_count": 2,
                        "participants": [
                            {"phone": "+14155558888", "name": "Cached One"},
                            {"phone": "+14155559999", "name": "Cached Two"},
                        ],
                    },
                },
            })

            contacts, diagnostics = extract.export_contacts_from_store(store, name_fallback_csv=None)
            self.assertEqual(diagnostics["group_participant_cache_groups"], 1)
            self.assertEqual(diagnostics["group_participant_cache_rows"], 2)
            self.assertIn("+14155558888", contacts)
            self.assertIn("+14155559999", contacts)
            self.assertEqual(contacts["+14155558888"].group_names, {"Cached Group"})

    def test_refresh_group_info_asks_only_for_groups_the_cache_lacks(self) -> None:
        # 578 groups took 13 minutes on Jake's daily refresh, one wacli process each.
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "wacli"
            create_wacli_db(store)
            conn = sqlite3.connect(store / "wacli.db")
            conn.executemany("INSERT INTO chats (jid, kind) VALUES (?, ?)",
                             [("cached-group@g.us", "group"), ("new-group@g.us", "group")])
            conn.commit()
            conn.close()
            cached = {"jid": "cached-group@g.us", "name": "Cached Group", "participant_count": 1,
                      "participants": [{"phone": "+14155558888", "name": "Cached One"}]}
            write_json(sync.group_participants_cache_path(store), {"version": 1, "groups": {"cached-group@g.us": cached}})
            asked: list[str] = []

            def fake_run(cmd, **_kwargs):
                jid = cmd[cmd.index("--jid") + 1]
                asked.append(jid)
                return runtime.CommandResult(returncode=0, stdout="", stderr="", json={"data": {
                    "JID": jid, "Name": "New Group",
                    "Participants": [{"JID": "14155559999@s.whatsapp.net", "DisplayName": "New One"}],
                }})

            with mock.patch.object(binary, "wacli_bin", return_value="/tmp/wacli"), \
                    mock.patch.object(runtime, "run_command", side_effect=fake_run):
                summary = sync.refresh_group_info(store, timeout=5, min_interval=0)

            # create_wacli_db seeds two groups of its own; the cached one is never asked for.
            self.assertEqual(sorted(asked), ["111222333@g.us", "987654321@g.us", "new-group@g.us"])
            self.assertEqual((summary["group_chats"], summary["reused"], summary["refreshed"], summary["cached_groups"]), (4, 1, 3, 4))
            groups = json.loads(sync.group_participants_cache_path(store).read_text(encoding="utf-8"))["groups"]
            self.assertEqual(groups["cached-group@g.us"], cached)
            self.assertEqual(groups["new-group@g.us"]["participants"], [{"phone": "+14155559999", "name": "New One"}])

    def test_export_fills_missing_names_from_contacts_csv_by_phone(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            store = tmp / "wacli"
            create_wacli_db(store)
            cache_path = sync.group_participants_cache_path(store)
            write_json(cache_path, {
                "version": 1,
                "groups": {
                    "cached-group@g.us": {
                        "jid": "cached-group@g.us",
                        "name": "Cached Group",
                        "participant_count": 1,
                        "participants": [
                            {"phone": "+14155557777", "name": ""},
                        ],
                    },
                },
            })
            fallback = tmp / "contacts.csv"
            fallback.write_text("phone,name\n+14155557777,Fallback Name\n", encoding="utf-8")

            contacts, diagnostics = extract.export_contacts_from_store(store, name_fallback_csv=fallback)

            self.assertEqual(diagnostics["name_fallback_rows"], 1)
            self.assertEqual(contacts["+14155557777"].name, "Fallback Name")

    def test_wacli_device_env_defaults_to_macos_desktop_identity(self) -> None:
        # Only DESKTOP makes WhatsApp render the OS label; specific device enums
        # (e.g. CATALINA) get overridden with WhatsApp's own fixed device name.
        with mock.patch.object(pairing, "DEFAULT_DEVICE_PLATFORM", "DESKTOP"), \
             mock.patch.object(pairing, "DEFAULT_DEVICE_LABEL", "Mac OS"), \
             mock.patch.dict(pairing.os.environ):
            pairing.os.environ.pop("WACLI_DEVICE_PLATFORM", None)
            pairing.os.environ.pop("WACLI_DEVICE_LABEL", None)
            env = pairing.wacli_device_env()
        self.assertEqual(env["WACLI_DEVICE_PLATFORM"], "DESKTOP")
        self.assertEqual(env["WACLI_DEVICE_LABEL"], "Mac OS")

    def test_wacli_device_env_respects_preset_environment(self) -> None:
        with mock.patch.dict(pairing.os.environ, {
            "WACLI_DEVICE_PLATFORM": "DESKTOP",
            "WACLI_DEVICE_LABEL": "my custom label",
            "WACLI_DEVICE_FULL_SYNC_DAYS": "1000",
        }):
            env = pairing.wacli_device_env()
        self.assertEqual(env["WACLI_DEVICE_PLATFORM"], "DESKTOP")
        self.assertEqual(env["WACLI_DEVICE_LABEL"], "my custom label")
        self.assertEqual(env["WACLI_DEVICE_FULL_SYNC_DAYS"], "1000")

    def test_wacli_device_env_defaults_include_full_sync(self) -> None:
        with mock.patch.dict(pairing.os.environ):
            for key in ("WACLI_DEVICE_PLATFORM", "WACLI_DEVICE_LABEL", "WACLI_DEVICE_FULL_SYNC_DAYS"):
                pairing.os.environ.pop(key, None)
            env = pairing.wacli_device_env()
        self.assertEqual(env["WACLI_DEVICE_FULL_SYNC_DAYS"], "3650")

    def test_wa_qr_payload_handles_bare_and_wa_me_url_forms(self) -> None:
        # wacli <=0.11 bare ref
        self.assertEqual(qr.wa_qr_payload("2@abc,def,ghi"), "2@abc,def,ghi")
        # wacli 0.13 wa.me URL form — must encode the WHOLE url, not just the 2@ tail
        url = "https://wa.me/settings/linked_devices#2@abc,def,ghi"
        self.assertEqual(qr.wa_qr_payload(url), url)
        self.assertEqual(qr.wa_qr_payload(f"  {url}  "), url)
        # non-QR text
        self.assertIsNone(qr.wa_qr_payload("just a log line"))
        self.assertIsNone(qr.wa_qr_payload('{"event":"connected"}'))

    def test_wa_me_url_qr_is_redacted(self) -> None:
        url = "https://wa.me/settings/linked_devices#2@secret-ref,keys"
        self.assertEqual(qr.redact_qr_payloads(f"pre\n{url}\npost"),
                         f"pre\n{qr.QR_REDACTION}\npost")

    def test_pinned_release_points_at_powerset_fork(self) -> None:
        self.assertEqual(binary.WACLI_REPO, "powerset-co/wacli")
        self.assertEqual(binary.WACLI_PINNED_VERSION, "v0.15.2-fullsync")
        self.assertIn("powerset-co/wacli/releases/download", binary.WACLI_RELEASE_BASE)

    def test_every_asset_of_the_pinned_version_has_a_sha256_pin(self) -> None:
        pins = binary.WACLI_ASSET_SHA256[binary.WACLI_PINNED_VERSION]
        self.assertEqual(
            sorted(pins),
            ["wacli-darwin-amd64", "wacli-darwin-arm64",
             "wacli-linux-amd64", "wacli-linux-arm64"],
        )
        for asset, value in pins.items():
            with self.subTest(asset=asset):
                self.assertRegex(value, r"^[0-9a-f]{64}$")

    def test_wacli_asset_name_and_download_url_by_platform(self) -> None:
        with mock.patch.object(binary.platform, "system", return_value="Darwin"), \
             mock.patch.object(binary.platform, "machine", return_value="arm64"):
            self.assertEqual(binary.wacli_asset_name(), "wacli-darwin-arm64")
        with mock.patch.object(binary.platform, "system", return_value="Linux"), \
             mock.patch.object(binary.platform, "machine", return_value="x86_64"):
            self.assertEqual(binary.wacli_asset_name(), "wacli-linux-amd64")
            url = binary.wacli_download_url()
            self.assertTrue(url.endswith(f"/{binary.WACLI_PINNED_VERSION}/wacli-linux-amd64"))
        # unsupported platform -> no asset / url
        with mock.patch.object(binary.platform, "system", return_value="Windows"), \
             mock.patch.object(binary.platform, "machine", return_value="AMD64"):
            self.assertIsNone(binary.wacli_asset_name())
            self.assertIsNone(binary.wacli_download_url())

    def test_wacli_bin_prefers_pinned_over_path(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pinned = Path(td) / "wacli"
            pinned.write_text("#!/bin/sh\n")
            pinned.chmod(0o755)
            with mock.patch.object(binary, "WACLI_PINNED_BIN", pinned), \
                 mock.patch.object(binary.shutil, "which", return_value="/opt/homebrew/bin/wacli"):
                self.assertEqual(binary.wacli_bin(), str(pinned))
            # falls back to PATH when the pinned binary is absent
            with mock.patch.object(binary, "WACLI_PINNED_BIN", Path(td) / "absent"), \
                 mock.patch.object(binary.shutil, "which", return_value="/opt/homebrew/bin/wacli"):
                self.assertEqual(binary.wacli_bin(), "/opt/homebrew/bin/wacli")

    def _fake_install(self, td: Path):
        """Context helpers pinning the fork binary + stamp into a temp dir."""
        binp = td / "wacli"
        binp.write_text("#!/bin/sh\n")
        binp.chmod(0o755)
        stamp = td / ".wacli-version"
        return binp, stamp

    def test_wacli_pinned_current_requires_matching_stamp(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            binp, stamp = self._fake_install(td)
            with mock.patch.object(binary, "WACLI_PINNED_BIN", binp), \
                 mock.patch.object(binary, "WACLI_VERSION_STAMP", stamp), \
                 mock.patch.object(binary, "WACLI_PINNED_VERSION", "v0.13.0-fullsync"):
                # binary present but no stamp -> not current
                self.assertFalse(binary.wacli_pinned_current())
                # stamp matches -> current
                stamp.write_text("v0.13.0-fullsync\n")
                self.assertTrue(binary.wacli_pinned_current())
                # a bumped pin makes the old stamp stale
                with mock.patch.object(binary, "WACLI_PINNED_VERSION", "v0.14.0-fullsync"):
                    self.assertFalse(binary.wacli_pinned_current())

    def test_ensure_wacli_with_no_install_never_downloads(self) -> None:
        # status/logout are report-only surfaces: install=False must never pull
        # the ~33MB release asset (it used to — the flag was a documented no-op,
        # so a bare `status` on a fresh machine downloaded the binary).
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            binp, stamp = self._fake_install(td)
            stamp.write_text("v0.13.0-fullsync\n")  # installed = old pin (stale)
            with mock.patch.object(binary, "WACLI_PINNED_BIN", binp), \
                 mock.patch.object(binary, "WACLI_VERSION_STAMP", stamp), \
                 mock.patch.object(binary, "WACLI_BIN_DIR", td), \
                 mock.patch.object(binary, "WACLI_PINNED_VERSION", "v0.14.0-fullsync"), \
                 mock.patch.object(binary, "download_file") as download, \
                 mock.patch.object(binary, "wacli_version", return_value={"path": str(binp), "version": "0.13.0", "pinned": True}):
                # A stale-pin binary is reported as-is, not refreshed.
                out = binary.ensure_wacli_installed(install=False)
                self.assertEqual(out["version"], "0.13.0")
                self.assertEqual(stamp.read_text().strip(), "v0.13.0-fullsync")
                # A missing binary is reported as blocked, not fetched.
                with mock.patch.object(binary, "WACLI_PINNED_BIN", td / "absent"), \
                     mock.patch.object(binary.shutil, "which", return_value=None):
                    with self.assertRaises(runtime.PrimitiveBlocked) as ctx:
                        binary.ensure_wacli_installed(install=False)
            download.assert_not_called()
            self.assertIn("wacli is not installed", ctx.exception.payload["message"])

    def test_ensure_wacli_blocks_on_unsupported_platform(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            binp, stamp = self._fake_install(td)  # stale / no matching stamp
            with mock.patch.object(binary, "WACLI_PINNED_BIN", binp), \
                 mock.patch.object(binary, "WACLI_VERSION_STAMP", stamp), \
                 mock.patch.object(binary, "WACLI_PINNED_VERSION", "v0.14.0-fullsync"), \
                 mock.patch.object(binary.platform, "system", return_value="Windows"), \
                 mock.patch.object(binary.platform, "machine", return_value="AMD64"):
                with self.assertRaises(runtime.PrimitiveBlocked) as ctx:
                    binary.ensure_wacli_installed(install=True)
            self.assertIn("No prebuilt wacli", ctx.exception.payload["message"])

    def test_ensure_wacli_downloads_on_pin_bump_verifies_and_restamps(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            binp, stamp = self._fake_install(td)
            stamp.write_text("v0.13.0-fullsync\n")  # stale
            got = {}

            def fake_download(url, dest, *, timeout=120):
                got["url"] = url
                Path(dest).write_text("#!/bin/sh\n")

            pins = {"v0.14.0-fullsync": {
                "wacli-linux-amd64": hashlib.sha256(b"#!/bin/sh\n").hexdigest(),
            }}
            with mock.patch.object(binary, "WACLI_PINNED_BIN", binp), \
                 mock.patch.object(binary, "WACLI_VERSION_STAMP", stamp), \
                 mock.patch.object(binary, "WACLI_BIN_DIR", td), \
                 mock.patch.object(binary, "WACLI_PINNED_VERSION", "v0.14.0-fullsync"), \
                 mock.patch.object(binary, "WACLI_ASSET_SHA256", pins), \
                 mock.patch.object(binary.platform, "system", return_value="Linux"), \
                 mock.patch.object(binary.platform, "machine", return_value="x86_64"), \
                 mock.patch.object(binary, "download_file", side_effect=fake_download), \
                 mock.patch.object(binary, "wacli_version", return_value={"path": str(binp), "version": "0.14.0", "pinned": True}):
                out = binary.ensure_wacli_installed(install=True)
            self.assertTrue(got["url"].endswith("/v0.14.0-fullsync/wacli-linux-amd64"))
            self.assertEqual(stamp.read_text().strip(), "v0.14.0-fullsync")
            self.assertEqual(out["version"], "0.14.0")

    def test_a_checksum_mismatch_deletes_the_download_and_blocks(self) -> None:
        # The integrity gate sits between download and trust: a corrupted or
        # tampered asset is deleted before it can be chmod +x'd or run, the
        # stamp is not written, and the failure names both hashes.
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            binp = td / "wacli"
            stamp = td / ".wacli-version"
            pins = {"v0.14.0-fullsync": {
                "wacli-darwin-arm64": hashlib.sha256(b"the release asset").hexdigest(),
            }}
            with mock.patch.object(binary, "WACLI_PINNED_BIN", binp), \
                 mock.patch.object(binary, "WACLI_VERSION_STAMP", stamp), \
                 mock.patch.object(binary, "WACLI_BIN_DIR", td), \
                 mock.patch.object(binary, "WACLI_PINNED_VERSION", "v0.14.0-fullsync"), \
                 mock.patch.object(binary, "WACLI_ASSET_SHA256", pins), \
                 mock.patch.object(binary.platform, "system", return_value="Darwin"), \
                 mock.patch.object(binary.platform, "machine", return_value="arm64"), \
                 mock.patch.object(binary, "download_file",
                                   side_effect=lambda url, dest, *, timeout=120: Path(dest).write_bytes(b"tampered")), \
                 mock.patch.object(binary, "wacli_version") as version:
                with self.assertRaises(runtime.PrimitiveBlocked) as ctx:
                    binary.ensure_wacli_installed(install=True)
            version.assert_not_called()  # never ran the untrusted file
            self.assertFalse(binp.exists())  # deleted on mismatch
            self.assertFalse(stamp.exists())  # not stamped -> next run retries
            message = ctx.exception.payload["message"]
            self.assertIn("failed sha256 verification", message)
            self.assertIn(hashlib.sha256(b"tampered").hexdigest(), message)

    def test_ensure_wacli_command_reports_action_and_version(self) -> None:
        # already current -> action "current"
        buf = io.StringIO()
        with mock.patch.object(mod.sys, "argv", ["whatsapp_wacli.py", "ensure-wacli"]), \
             mock.patch.object(binary, "wacli_pinned_current", return_value=True), \
             mock.patch.object(binary, "ensure_wacli_installed",
                               return_value={"path": "/x/wacli", "version": "wacli 0.13.0", "pinned": True}), \
             redirect_stdout(buf):
            rc = mod.main()
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["command"], "ensure-wacli")
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["action"], "current")
        self.assertEqual(payload["pinned_version"], binary.WACLI_PINNED_VERSION)
        self.assertNotIn("store", payload)  # ensure-wacli never touches a store
        # was stale/missing -> action "downloaded"
        buf = io.StringIO()
        with mock.patch.object(mod.sys, "argv", ["whatsapp_wacli.py", "ensure-wacli"]), \
             mock.patch.object(binary, "wacli_pinned_current", return_value=False), \
             mock.patch.object(binary, "ensure_wacli_installed",
                               return_value={"path": "/x/wacli", "version": "wacli 0.13.0", "pinned": True}), \
             redirect_stdout(buf):
            mod.main()
        self.assertEqual(json.loads(buf.getvalue())["action"], "downloaded")

    def test_cli_maps_blocked_and_failed_to_exit_codes(self) -> None:
        blocked = runtime.PrimitiveBlocked({"status": "blocked_user_action", "message": "no prebuilt"})
        buf = io.StringIO()
        with mock.patch.object(mod.sys, "argv", ["whatsapp_wacli.py", "ensure-wacli"]), \
             mock.patch.object(binary, "wacli_pinned_current", side_effect=blocked), \
             redirect_stdout(buf):
            rc = mod.main()
        self.assertEqual(rc, 20)
        self.assertEqual(json.loads(buf.getvalue())["status"], "blocked_user_action")

        buf = io.StringIO()
        with mock.patch.object(mod.sys, "argv", ["whatsapp_wacli.py", "ensure-wacli"]), \
             mock.patch.object(binary, "wacli_pinned_current", side_effect=RuntimeError("boom")), \
             redirect_stdout(buf):
            rc = mod.main()
        self.assertEqual(rc, 1)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["status"], "failed")
        self.assertEqual(payload["error"], "RuntimeError: boom")

    def test_status_exit_reflects_payload_status_not_pairing(self) -> None:
        # A healthy install that simply is not paired yet says "ok" in the
        # payload and must exit 0 (the pairing state is IN the payload); it used
        # to exit 1, making "installed, needs QR" look like a failure.
        with tempfile.TemporaryDirectory() as td:
            store = Path(td)
            buf = io.StringIO()
            with mock.patch.object(mod.sys, "argv", ["whatsapp_wacli.py", "status", "--store", str(store)]), \
                 mock.patch.object(binary, "ensure_wacli_installed", return_value={"pinned": True}), \
                 mock.patch.object(auth, "auth_status", return_value=payloads.AuthStatus(authenticated=False, raw_success=None, error=None, linked_jid="")), \
                 mock.patch.object(binary, "wacli_json", return_value={}), \
                 redirect_stdout(buf):
                rc = mod.main()
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["status"], "ok")
            self.assertFalse(payload["auth"]["authenticated"])

    def test_status_on_a_machine_without_wacli_reports_blocked_never_downloads(self) -> None:
        blocked = runtime.PrimitiveBlocked({"status": "blocked_user_action", "message": "wacli is not installed"})
        with tempfile.TemporaryDirectory() as td:
            store = Path(td)
            buf = io.StringIO()
            with mock.patch.object(mod.sys, "argv", ["whatsapp_wacli.py", "status", "--store", str(store)]), \
                 mock.patch.object(binary, "ensure_wacli_installed", side_effect=blocked) as ensure, \
                 mock.patch.object(binary, "download_file") as download, \
                 redirect_stdout(buf):
                rc = mod.main()
            ensure.assert_called_once_with(install=False)
            download.assert_not_called()
            self.assertEqual(rc, 20)
            self.assertEqual(json.loads(buf.getvalue())["status"], "blocked_user_action")

    def test_pairing_full_sync_status_detects_pre_full_sync_session(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = Path(td)
            # not authenticated
            self.assertEqual(pairing.pairing_full_sync_status(store, authenticated=False).state,
                             "not_authenticated")
            # authenticated but no marker -> paired the old way, can deepen
            pre = pairing.pairing_full_sync_status(store, authenticated=True)
            self.assertEqual(pre.state, "pre_full_sync")
            self.assertTrue(pre.can_deepen)
            self.assertIn("Re-link", pre.hint)
            # after our flow stamps the pairing -> full_sync, no re-link needed
            pairing.write_pairing_marker(store)
            full = pairing.pairing_full_sync_status(store, authenticated=True)
            self.assertEqual(full.state, "full_sync")
            self.assertFalse(full.can_deepen)
            self.assertEqual(full.paired_wacli_version, binary.WACLI_PINNED_VERSION)

    def test_pairing_marker_is_written_with_full_sync_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = Path(td)
            pairing.write_pairing_marker(store)
            marker = json.loads((store / pairing.PAIRING_MARKER_NAME).read_text())
            self.assertIs(marker["full_sync"], True)
            self.assertEqual(marker["wacli_version"], binary.WACLI_PINNED_VERSION)
            self.assertEqual(marker["full_sync_days"], pairing.DEFAULT_FULL_SYNC_DAYS)

    def test_read_pairing_marker_tolerates_corrupt_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = Path(td)
            (store / pairing.PAIRING_MARKER_NAME).write_text("{not json")
            self.assertIsNone(pairing.read_pairing_marker(store))

    def test_logout_is_noop_when_not_authenticated_but_clears_marker(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = Path(td)
            pairing.write_pairing_marker(store)  # a stale marker should still be cleared
            buf = io.StringIO()
            with mock.patch.object(mod.sys, "argv", ["whatsapp_wacli.py", "logout", "--store", str(store)]), \
                 mock.patch.object(binary, "ensure_wacli_installed", return_value={"pinned": True}), \
                 mock.patch.object(auth, "auth_status", return_value=payloads.AuthStatus(authenticated=False, raw_success=None, error=None, linked_jid="")), \
                 mock.patch.object(binary, "wacli_json") as wacli_json, \
                 redirect_stdout(buf):
                rc = mod.main()
            self.assertEqual(rc, 0)
            wacli_json.assert_not_called()  # nothing to invalidate
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["command"], "logout")
            self.assertEqual(payload["status"], "ok")
            self.assertFalse(payload["authenticated_before"])
            self.assertTrue(payload["marker_removed"])
            self.assertFalse((store / pairing.PAIRING_MARKER_NAME).exists())

    def test_logout_invalidates_session_when_authenticated(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = Path(td)
            buf = io.StringIO()
            with mock.patch.object(mod.sys, "argv", ["whatsapp_wacli.py", "logout", "--store", str(store)]), \
                 mock.patch.object(binary, "ensure_wacli_installed", return_value={"pinned": True}), \
                 mock.patch.object(auth, "auth_status",
                                   side_effect=[payloads.AuthStatus(authenticated=True, raw_success=None, error=None, linked_jid=""),
                                                payloads.AuthStatus(authenticated=False, raw_success=None, error=None, linked_jid="")]), \
                 mock.patch.object(binary, "wacli_json", return_value={"success": True}) as wacli_json, \
                 redirect_stdout(buf):
                rc = mod.main()
            self.assertEqual(rc, 0)
            wacli_json.assert_called_once_with(store, ["auth", "logout"], timeout=60)
            payload = json.loads(buf.getvalue())
            self.assertTrue(payload["authenticated_before"])
            self.assertFalse(payload["authenticated_after"])

    def test_ensure_wacli_does_not_stamp_on_download_failure(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            binp, stamp = self._fake_install(td)  # no matching stamp -> needs install
            def boom(url, dest, *, timeout=120):
                raise OSError("network down")
            with mock.patch.object(binary, "WACLI_PINNED_BIN", binp), \
                 mock.patch.object(binary, "WACLI_VERSION_STAMP", stamp), \
                 mock.patch.object(binary, "WACLI_BIN_DIR", td), \
                 mock.patch.object(binary, "WACLI_PINNED_VERSION", "v0.14.0-fullsync"), \
                 mock.patch.object(binary.platform, "system", return_value="Darwin"), \
                 mock.patch.object(binary.platform, "machine", return_value="arm64"), \
                 mock.patch.object(binary, "download_file", side_effect=boom):
                with self.assertRaises(runtime.PrimitiveBlocked) as ctx:
                    binary.ensure_wacli_installed(install=True)
            self.assertIn("Failed to download", ctx.exception.payload["message"])
            self.assertFalse(stamp.exists())  # not stamped -> next run retries

    def test_history_depth_targets_use_actual_timestamps_and_changed_states(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "wacli"
            create_wacli_db(store)
            conn = sqlite3.connect(store / "wacli.db")
            try:
                recent_ts = 1768000000
                conn.executemany(
                    "INSERT INTO chats (jid, kind, name, last_message_ts) VALUES (?, ?, ?, ?)",
                    [
                        ("15550001111@s.whatsapp.net", "dm", "Recent", 1),
                        ("15550002222@s.whatsapp.net", "dm", "Stale", recent_ts),
                        ("15550003333@g.us", "group", "Group", recent_ts),
                    ],
                )
                conn.executemany(
                    "INSERT INTO messages "
                    "(chat_jid, chat_name, msg_id, sender_jid, sender_name, ts, from_me, text, display_text) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        (
                            "15550001111@s.whatsapp.net",
                            "Recent",
                            "recent-message",
                            "15550001111@s.whatsapp.net",
                            "Recent",
                            recent_ts,
                            0,
                            "PRIVATE RECENT BODY",
                            "PRIVATE RECENT BODY",
                        ),
                        (
                            "15550002222@s.whatsapp.net",
                            "Stale",
                            "stale-message",
                            "15550002222@s.whatsapp.net",
                            "Stale",
                            1700000000,
                            0,
                            "PRIVATE STALE BODY",
                            "PRIVATE STALE BODY",
                        ),
                        (
                            "15550003333@g.us",
                            "Group",
                            "group-message",
                            "15550003333@g.us",
                            "Group",
                            recent_ts,
                            0,
                            "PRIVATE GROUP BODY",
                            "PRIVATE GROUP BODY",
                        ),
                    ],
                )
                conn.commit()
            finally:
                conn.close()

            targets = depth_db.history_depth_targets(
                store,
                active_since_ts=1767225600,
                max_count=20,
                bootstrap=True,
            )
            self.assertEqual([target.chat_jid for target in targets], ["15550001111@s.whatsapp.net"])

            unchanged = depth_db.history_depth_targets(
                store,
                active_since_ts=1767225600,
                max_count=20,
                before_states={
                    "15550001111@s.whatsapp.net": (1, recent_ts),
                    "15550002222@s.whatsapp.net": (1, 1700000000),
                    "15550003333@g.us": (1, recent_ts),
                },
            )
            self.assertEqual(unchanged, [])

            changed = depth_db.history_depth_targets(
                store,
                active_since_ts=1767225600,
                max_count=20,
                before_states={"15550001111@s.whatsapp.net": (0, 0)},
            )
            self.assertEqual([target.chat_jid for target in changed], ["15550001111@s.whatsapp.net"])
            self.assertEqual(changed[0].current_latest_ts, recent_ts)
            self.assertTrue(changed[0].state_changed)

            resumed = depth_db.history_depth_targets(
                store,
                active_since_ts=1767225600,
                max_count=20,
                before_states={"15550001111@s.whatsapp.net": (1, recent_ts)},
                resume_refs={util.history_chat_ref("15550001111@s.whatsapp.net")},
            )
            self.assertEqual([target.chat_jid for target in resumed], ["15550001111@s.whatsapp.net"])
            self.assertFalse(resumed[0].state_changed)

            self.assertEqual(
                depth_db.history_depth_targets(
                    store,
                    active_since_ts=1767225600,
                    max_count=20,
                    bootstrap=True,
                    exclude_jids={"15550001111@s.whatsapp.net"},
                ),
                [],
            )

            states = depth_db.history_depth_chat_states(store)
            self.assertEqual(states["15550001111@s.whatsapp.net"], (1, recent_ts))

    def test_history_backfill_attempt_uses_throttled_ten_request_command(self) -> None:
        target = payloads.HistoryDepthTarget(
            chat_jid="15550001111@s.whatsapp.net",
            chat_ref=util.history_chat_ref("15550001111@s.whatsapp.net"),
            kind="dm",
            current_count=1,
        )
        captured: dict[str, object] = {}

        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            captured["kwargs"] = kwargs
            return runtime.CommandResult(
                returncode=0,
                stdout="",
                stderr="",
                json={
                    "data": {
                        "chats": [{
                            "chat": target.chat_jid,
                            "requests_sent": 4,
                            "responses_seen": 4,
                            "messages_received": 5,
                            "end_type": "COMPLETE_AND_NO_MORE_MESSAGE_REMAIN_ON_PRIMARY",
                            "error": "",
                        }],
                    },
                },
            )

        with mock.patch.object(
                depth_db,
                "history_depth_counts",
                side_effect=[(1, 10, 1768000000), (6, 18, 1768000000)],
            ), \
                mock.patch.object(
                    depth_db,
                    "history_depth_total_count",
                    side_effect=[10, 18],
                ), \
                mock.patch.object(binary, "wacli_bin", return_value="/tmp/wacli"), \
                mock.patch.object(runtime, "run_command", side_effect=fake_run):
            attempt = backfill.run_history_backfill_attempt(
                Path("/tmp/store"),
                target,
                request_delay="10s",
                timeout=900,
            )

        cmd = captured["cmd"]
        self.assertEqual(cmd[cmd.index("--requests") + 1], "10")
        self.assertEqual(cmd[cmd.index("--count") + 1], "500")
        self.assertEqual(cmd[cmd.index("--request-delay") + 1], "10s")
        self.assertIn("backfill-batch", cmd)
        self.assertEqual(cmd[cmd.index("--batch-size") + 1], "1")
        self.assertEqual(cmd[cmd.index("--max-inflight") + 1], "1")
        self.assertEqual(attempt.target_added, 5)
        self.assertEqual(attempt.unrelated_added, 3)
        self.assertEqual(attempt.requests_sent, 4)
        self.assertEqual(attempt.messages_received, 5)
        self.assertEqual(attempt.after_latest_ts, 1768000000)
        self.assertEqual(captured["kwargs"]["timeout"], 900)

    def test_history_backfill_success_without_protocol_response_is_retryable(self) -> None:
        target = payloads.HistoryDepthTarget(
            chat_jid="15550001111@s.whatsapp.net",
            chat_ref=util.history_chat_ref("15550001111@s.whatsapp.net"),
            kind="dm",
            current_count=1,
        )
        with mock.patch.object(
                depth_db,
                "history_depth_counts",
                side_effect=[(1, 10, 1768000000), (1, 10, 1768000000)],
            ), mock.patch.object(
                binary,
                "wacli_bin",
                return_value="/tmp/wacli",
            ), mock.patch.object(
                runtime,
                "run_command",
                return_value=runtime.CommandResult(returncode=0, stdout="", stderr="", json={
                    "data": {
                        "chats": [{
                            "chat": target.chat_jid,
                            "requests_sent": 1,
                            "responses_seen": 0,
                            "messages_received": 0,
                            "error": "timed out waiting for on-demand history sync response",
                        }],
                    },
                }),
            ), mock.patch.object(
                depth_db,
                "history_depth_total_count",
                return_value=10,
            ):
            attempt = backfill.run_history_backfill_attempt(
                Path("/tmp/store"),
                target,
            )

        self.assertEqual(attempt.error_category, "timeout")
        self.assertTrue(attempt.retryable)

    def test_history_backfill_batch_normalizes_mixed_per_chat_results(self) -> None:
        targets = [
            payloads.HistoryDepthTarget(
                f"1555000{suffix}@s.whatsapp.net",
                util.history_chat_ref(f"1555000{suffix}@s.whatsapp.net"),
                "dm",
                1,
                1768000000,
            )
            for suffix in ("1111", "2222", "3333")
        ]
        captured: dict[str, object] = {}

        def fake_run(cmd, **kwargs):
            captured["cmd"] = cmd
            captured["kwargs"] = kwargs
            return runtime.CommandResult(
                returncode=0,
                stdout="",
                stderr="",
                json={
                    "data": {
                        "chats": [
                            {
                                "chat": targets[1].chat_jid,
                                "requests_sent": 2,
                                "responses_seen": 0,
                                "messages_received": 0,
                                "error": "timed out waiting for on-demand history sync response",
                            },
                            {
                                "chat": targets[0].chat_jid,
                                "requests_sent": 1,
                                "responses_seen": 1,
                                "messages_received": 2,
                                "end_type": "COMPLETE_AND_NO_MORE_MESSAGE_REMAIN_ON_PRIMARY",
                                "error": "",
                            },
                        ],
                    },
                },
            )

        with mock.patch.object(
                depth_db,
                "history_depth_counts",
                side_effect=[
                    (1, 10, 1768000000),
                    (1, 10, 1768000000),
                    (1, 10, 1768000000),
                    (3, 13, 1768000000),
                    (1, 13, 1768000000),
                    (1, 13, 1768000000),
                ],
            ), mock.patch.object(
                depth_db,
                "history_depth_total_count",
                side_effect=[10, 13],
            ), mock.patch.object(
                binary,
                "wacli_bin",
                return_value="/tmp/wacli",
            ), mock.patch.object(
                runtime,
                "run_command",
                side_effect=fake_run,
            ):
            attempts, unrelated = backfill.run_history_backfill_batch_attempt(
                Path("/tmp/store"),
                targets,
                timeout=123,
            )

        cmd = captured["cmd"]
        self.assertEqual(cmd.count("--chat"), 3)
        self.assertEqual(cmd[cmd.index("--batch-size") + 1], "10")
        self.assertEqual(cmd[cmd.index("--max-inflight") + 1], "10")
        self.assertEqual(cmd[cmd.index("--timeout-backoff") + 1], "1m")
        self.assertEqual(captured["kwargs"]["timeout"], 123)
        self.assertEqual(attempts[targets[0].chat_ref].target_added, 2)
        self.assertEqual(
            attempts[targets[0].chat_ref].end_type,
            "COMPLETE_AND_NO_MORE_MESSAGE_REMAIN_ON_PRIMARY",
        )
        self.assertEqual(attempts[targets[1].chat_ref].error_category, "timeout")
        self.assertTrue(attempts[targets[1].chat_ref].retryable)
        self.assertEqual(attempts[targets[2].chat_ref].error_category, "missing_result")
        self.assertTrue(attempts[targets[2].chat_ref].retryable)
        self.assertEqual(unrelated, 1)

    def test_history_depth_zero_response_idle_exit_stays_pending(self) -> None:
        jid = "15550001111@s.whatsapp.net"
        target = payloads.HistoryDepthTarget(
            jid,
            util.history_chat_ref(jid),
            "dm",
            1,
        )
        no_response = payloads.HistoryDepthAttempt(
            0, 1, 0, 0, 0, 1, "timeout", True
        )
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(depth_db, "history_depth_targets", return_value=[target]), \
                mock.patch.object(
                    backfill,
                    "run_history_backfill_attempt",
                    return_value=no_response,
                ) as run_attempt:
            out_dir = Path(td) / "history-depth"
            summary = depth.run_history_depth_stage(
                Path(td) / "wacli",
                out_dir=out_dir,
                active_since_ts=1767225600,
            )
            row = depth_results.read_history_depth_results(
                out_dir / "results.csv"
            )[target.chat_ref]

        run_attempt.assert_called_once()
        self.assertEqual(summary["status"], "partial")
        self.assertEqual(row.outcome, "pending")
        self.assertEqual(row.no_growth_attempts, 0)
        self.assertEqual(row.transient_failures, 1)

    def test_history_depth_received_duplicates_are_not_server_zero(self) -> None:
        jid = "15550001111@s.whatsapp.net"
        target = payloads.HistoryDepthTarget(
            jid,
            util.history_chat_ref(jid),
            "dm",
            1,
        )
        duplicates = payloads.HistoryDepthAttempt(
            0, 1, 1, 0, 0, 1, "none", False, messages_received=3
        )
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(depth_db, "history_depth_targets", return_value=[target]), \
                mock.patch.object(
                    backfill,
                    "run_history_backfill_attempt",
                    return_value=duplicates,
                ):
            out_dir = Path(td) / "history-depth"
            summary = depth.run_history_depth_stage(
                Path(td) / "wacli",
                out_dir=out_dir,
                active_since_ts=1767225600,
            )
            row = depth_results.read_history_depth_results(
                out_dir / "results.csv"
            )[target.chat_ref]

        self.assertEqual(summary["status"], "partial")
        self.assertEqual(row.outcome, "pending")
        self.assertEqual(row.no_growth_attempts, 0)

    def test_history_depth_includes_legacy_unknown_direct_chat(self) -> None:
        jid = "15550001111@s.whatsapp.net"
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "wacli"
            create_wacli_db(store)
            conn = sqlite3.connect(store / "wacli.db")
            try:
                conn.execute(
                    "INSERT INTO chats (jid, kind, name, last_message_ts) VALUES (?, ?, ?, ?)",
                    (jid, "unknown", "Legacy Direct", 1768000000),
                )
                conn.execute(
                    "INSERT INTO messages "
                    "(chat_jid, chat_name, msg_id, sender_jid, sender_name, ts, from_me, text, display_text) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        jid,
                        "Legacy Direct",
                        "legacy-message",
                        jid,
                        "Legacy",
                        1768000000,
                        0,
                        "PRIVATE BODY",
                        "PRIVATE BODY",
                    ),
                )
                conn.commit()
            finally:
                conn.close()

            targets = depth_db.history_depth_targets(
                store,
                active_since_ts=1767225600,
                bootstrap=True,
            )

        self.assertEqual([target.chat_jid for target in targets], [jid])

    def test_history_depth_clean_zero_is_terminal_and_private(self) -> None:
        jid = "15550001111@s.whatsapp.net"
        target = payloads.HistoryDepthTarget(
            chat_jid=jid,
            chat_ref=util.history_chat_ref(jid),
            kind="dm",
            current_count=1,
        )
        zero = payloads.HistoryDepthAttempt(
            returncode=0,
            requests_sent=1,
            responses_seen=1,
            target_added=0,
            unrelated_added=0,
            after_count=1,
            error_category="none",
            retryable=False,
        )
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(depth_db, "history_depth_targets", return_value=[target]), \
                mock.patch.object(backfill, "run_history_backfill_attempt", return_value=zero) as run_attempt, \
                mock.patch.object(depth.time, "sleep") as sleep:
            out_dir = Path(td) / "history-depth"
            summary = depth.run_history_depth_stage(
                Path(td) / "wacli",
                out_dir=out_dir,
                active_since_ts=1767225600,
            )
            artifact_text = "\n".join(
                path.read_text(encoding="utf-8")
                for path in out_dir.iterdir()
                if path.is_file()
            )
            rows = depth_results.read_history_depth_results(out_dir / "results.csv")

        run_attempt.assert_called_once()
        sleep.assert_not_called()
        self.assertEqual(summary["status"], "completed")
        self.assertEqual(summary["counts"]["server_zero"], 1)
        self.assertEqual(rows[target.chat_ref].outcome, "server_zero")
        self.assertEqual(rows[target.chat_ref].no_growth_attempts, 1)
        self.assertNotIn(jid, artifact_text)
        self.assertNotIn("15550001111", artifact_text)

    def test_history_depth_zero_with_more_remaining_stays_pending(self) -> None:
        jid = "15550001111@s.whatsapp.net"
        target = payloads.HistoryDepthTarget(
            chat_jid=jid,
            chat_ref=util.history_chat_ref(jid),
            kind="dm",
            current_count=1,
        )
        zero_with_more = payloads.HistoryDepthAttempt(
            returncode=0,
            requests_sent=1,
            responses_seen=1,
            target_added=0,
            unrelated_added=0,
            after_count=1,
            error_category="none",
            retryable=False,
            messages_received=0,
            end_type="COMPLETE_ON_DEMAND_SYNC_BUT_MORE_MSG_REMAIN_ON_PRIMARY",
        )
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(depth_db, "history_depth_targets", return_value=[target]), \
                mock.patch.object(
                    backfill,
                    "run_history_backfill_attempt",
                    return_value=zero_with_more,
                ):
            out_dir = Path(td) / "history-depth"
            summary = depth.run_history_depth_stage(
                Path(td) / "wacli",
                out_dir=out_dir,
                active_since_ts=1767225600,
            )
            row = depth_results.read_history_depth_results(
                out_dir / "results.csv"
            )[target.chat_ref]

        self.assertEqual(summary["status"], "partial")
        self.assertEqual(row.outcome, "pending")
        self.assertEqual(row.no_growth_attempts, 0)

    def test_history_depth_pre_request_failure_does_not_consume_no_growth(self) -> None:
        jid = "15550001111@s.whatsapp.net"
        target = payloads.HistoryDepthTarget(jid, util.history_chat_ref(jid), "dm", 1)
        connection = payloads.HistoryDepthAttempt(
            1, 0, 0, 0, 0, 1, "connection", True
        )
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(depth_db, "history_depth_targets", return_value=[target]), \
                mock.patch.object(
                    backfill,
                    "run_history_backfill_attempt",
                    return_value=connection,
                ) as run_attempt, \
                mock.patch.object(depth.time, "sleep") as sleep:
            out_dir = Path(td) / "history-depth"
            depth.run_history_depth_stage(
                Path(td) / "wacli",
                out_dir=out_dir,
                active_since_ts=1767225600,
            )
            row = depth_results.read_history_depth_results(out_dir / "results.csv")[target.chat_ref]

        run_attempt.assert_called_once()
        self.assertEqual(row.no_growth_attempts, 0)
        self.assertEqual(row.transient_failures, 1)
        self.assertEqual(row.outcome, "pending")
        sleep.assert_not_called()

    def test_history_depth_timeout_with_partial_growth_defers_chat(self) -> None:
        jid = "15550001111@s.whatsapp.net"
        target = payloads.HistoryDepthTarget(jid, util.history_chat_ref(jid), "dm", 1)
        grew = payloads.HistoryDepthAttempt(
            124, 1, 0, 3, 2, 4, "timeout", True
        )
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(depth_db, "history_depth_targets", return_value=[target]), \
                mock.patch.object(
                    backfill,
                    "run_history_backfill_attempt",
                    return_value=grew,
                ) as run_attempt, \
                mock.patch.object(depth.time, "sleep") as sleep:
            out_dir = Path(td) / "history-depth"
            summary = depth.run_history_depth_stage(
                Path(td) / "wacli",
                out_dir=out_dir,
                active_since_ts=1767225600,
            )
            row = depth_results.read_history_depth_results(out_dir / "results.csv")[target.chat_ref]

        run_attempt.assert_called_once()
        sleep.assert_not_called()
        self.assertEqual(summary["status"], "partial")
        self.assertEqual(summary["counts"]["target_rows_added"], 3)
        self.assertEqual(summary["counts"]["unrelated_rows_added"], 2)
        self.assertEqual(row.transient_failures, 1)
        self.assertEqual(row.outcome, "pending")

    def test_history_depth_uses_one_native_batch_without_python_pauses(self) -> None:
        targets = [
            payloads.HistoryDepthTarget(
                f"1555000{suffix}@s.whatsapp.net",
                util.history_chat_ref(f"1555000{suffix}@s.whatsapp.net"),
                "dm",
                1,
            )
            for suffix in ("1111", "2222", "3333")
        ]
        timeout = payloads.HistoryDepthAttempt(
            124, 1, 0, 0, 0, 1, "timeout", True
        )
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(depth_db, "history_depth_targets", return_value=targets), \
                mock.patch.object(
                    backfill,
                    "run_history_backfill_batch_attempt",
                    return_value=(
                        {target.chat_ref: timeout for target in targets},
                        2,
                    ),
                ) as run_batch, \
                mock.patch.object(runtime, "emit_status") as emit_status, \
                mock.patch.object(depth.time, "sleep") as sleep:
            out_dir = Path(td) / "history-depth"
            summary = depth.run_history_depth_stage(
                Path(td) / "wacli",
                out_dir=out_dir,
                active_since_ts=1767225600,
                batch_size=10,
            )
            events = [
                json.loads(line)
                for line in (out_dir / "progress.jsonl").read_text(
                    encoding="utf-8"
                ).splitlines()
            ]

        run_batch.assert_called_once()
        self.assertEqual(run_batch.call_args.args[1], targets)
        sleep.assert_not_called()
        emit_status.assert_not_called()
        self.assertEqual(summary["status"], "partial")
        self.assertEqual(summary["policy"]["batch_size"], 10)
        self.assertEqual(summary["policy"]["max_in_flight"], 10)
        self.assertEqual(summary["policy"]["batch_delay"], "10s")
        self.assertTrue(summary["policy"]["native_batch_command"])
        self.assertTrue(summary["policy"]["one_command_per_run"])
        self.assertEqual(summary["counts"]["unrelated_rows_added"], 2)
        started = [
            event
            for event in events
            if event["event"] == "history_depth_batch_started"
        ]
        self.assertEqual(len(started), 1)
        self.assertEqual(started[0]["targets"], 3)

    def test_history_depth_native_batch_excludes_completed_resume_rows(self) -> None:
        targets = [
            payloads.HistoryDepthTarget(
                f"1555000{suffix}@s.whatsapp.net",
                util.history_chat_ref(f"1555000{suffix}@s.whatsapp.net"),
                "dm",
                1,
                1768000000,
            )
            for suffix in ("1111", "2222", "3333")
        ]
        timeout = payloads.HistoryDepthAttempt(
            124, 1, 0, 0, 0, 1, "timeout", True
        )
        zero = payloads.HistoryDepthAttempt(
            0, 1, 1, 0, 0, 1, "none", False
        )
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "history-depth"
            depth_results.write_history_depth_results(out_dir / "results.csv", {
                targets[1].chat_ref: depth_results.HistoryDepthRow.from_record({
                    "chat_ref": targets[1].chat_ref,
                    "kind": "dm",
                    "initial_count": 1,
                    "current_count": 1,
                    "current_latest_ts": 1768000000,
                    "target_rows_added": 0,
                    "unrelated_rows_added": 0,
                    "attempts": 1,
                    "requests_sent": 1,
                    "responses_seen": 1,
                    "transient_failures": 0,
                    "no_growth_attempts": 1,
                    "outcome": "server_zero",
                    "error_category": "none",
                    "updated_at": "2026-01-01T00:00:00Z",
                }),
            })
            current_states = {
                target.chat_jid: (target.current_count, target.current_latest_ts)
                for target in targets
            }
            with mock.patch.object(
                    depth_db,
                    "history_depth_chat_states",
                    return_value=current_states,
                ), mock.patch.object(
                    depth_db,
                    "history_depth_targets",
                    return_value=targets,
                ), mock.patch.object(
                    backfill,
                    "run_history_backfill_batch_attempt",
                    return_value=({
                        targets[0].chat_ref: timeout,
                        targets[2].chat_ref: zero,
                    }, 0),
                ) as run_batch, mock.patch.object(
                    runtime,
                    "emit_status",
                ), mock.patch.object(
                    depth.time,
                    "sleep",
                ) as sleep:
                depth.run_history_depth_stage(
                    Path(td) / "wacli",
                    out_dir=out_dir,
                    active_since_ts=1767225600,
                    batch_size=10,
                )
            events = [
                json.loads(line)
                for line in (out_dir / "progress.jsonl").read_text(
                    encoding="utf-8"
                ).splitlines()
            ]

        run_batch.assert_called_once()
        attempted_targets = run_batch.call_args.args[1]
        self.assertEqual(
            [target.chat_ref for target in attempted_targets],
            [targets[0].chat_ref, targets[2].chat_ref],
        )
        sleep.assert_not_called()
        started = [
            event
            for event in events
            if event["event"] == "history_depth_batch_started"
        ]
        self.assertEqual(len(started), 1)
        self.assertEqual(started[0]["targets"], 2)

    def test_history_depth_timeout_growth_past_shallow_threshold_is_recovered(self) -> None:
        jid = "15550001111@s.whatsapp.net"
        target = payloads.HistoryDepthTarget(jid, util.history_chat_ref(jid), "dm", 1)
        grew = payloads.HistoryDepthAttempt(
            124, 1, 0, 23, 0, 24, "timeout", True
        )
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(depth_db, "history_depth_targets", return_value=[target]), \
                mock.patch.object(backfill, "run_history_backfill_attempt", return_value=grew) as run_attempt:
            out_dir = Path(td) / "history-depth"
            summary = depth.run_history_depth_stage(
                Path(td) / "wacli",
                out_dir=out_dir,
                active_since_ts=1767225600,
            )
            row = depth_results.read_history_depth_results(out_dir / "results.csv")[target.chat_ref]

        run_attempt.assert_called_once()
        self.assertEqual(summary["status"], "completed")
        self.assertEqual(row.outcome, "completed_threshold")

    def test_history_depth_seeds_all_targets_before_budget_check(self) -> None:
        targets = [
            payloads.HistoryDepthTarget(
                f"1555000{suffix}@s.whatsapp.net",
                util.history_chat_ref(f"1555000{suffix}@s.whatsapp.net"),
                "dm",
                1,
            )
            for suffix in ("1111", "2222")
        ]
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(depth_db, "history_depth_targets", return_value=targets), \
                mock.patch.object(depth_db, "history_depth_total_count", return_value=2), \
                mock.patch.object(depth.time, "monotonic", side_effect=[0, 2]), \
                mock.patch.object(backfill, "run_history_backfill_attempt") as run_attempt:
            out_dir = Path(td) / "history-depth"
            summary = depth.run_history_depth_stage(
                Path(td) / "wacli",
                out_dir=out_dir,
                active_since_ts=1767225600,
                time_budget_seconds=1,
            )
            rows = depth_results.read_history_depth_results(out_dir / "results.csv")

        run_attempt.assert_not_called()
        self.assertEqual(set(rows), {target.chat_ref for target in targets})
        self.assertTrue(all(row.outcome == "pending" for row in rows.values()))
        self.assertEqual(summary["status"], "partial")

    def test_history_depth_recovers_pre_sync_count_drift_from_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "history-depth"
            out_dir.mkdir(parents=True)
            depth_results.write_history_depth_results(out_dir / "results.csv", {})
            (out_dir / "manifest.json").write_text(
                json.dumps({
                    "policy": {"version": depth_results.HISTORY_DEPTH_POLICY_VERSION},
                    "counts": {"source_total_messages": 10},
                    "source": {
                        "dm_state_sha256": util.history_depth_state_digest({}),
                    },
                }),
                encoding="utf-8",
            )
            with mock.patch.object(depth_db, "history_depth_targets", return_value=[]) as targets, \
                    mock.patch.object(depth_db, "history_depth_total_count", return_value=12):
                summary = depth.run_history_depth_stage(
                    Path(td) / "wacli",
                    out_dir=out_dir,
                    active_since_ts=1767225600,
                    before_total_messages=12,
                )

        self.assertTrue(targets.call_args.kwargs["bootstrap"])
        self.assertTrue(summary["policy"]["recovered_pre_sync_changes"])

    def test_history_depth_recovers_pre_sync_timestamp_drift_from_manifest(self) -> None:
        jid = "15550001111@s.whatsapp.net"
        old_states = {jid: (1, 1768000000)}
        new_states = {jid: (1, 1769000000)}
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "history-depth"
            out_dir.mkdir(parents=True)
            depth_results.write_history_depth_results(out_dir / "results.csv", {})
            (out_dir / "manifest.json").write_text(
                json.dumps({
                    "policy": {"version": depth_results.HISTORY_DEPTH_POLICY_VERSION},
                    "counts": {"source_total_messages": 10},
                    "source": {
                        "dm_state_sha256": util.history_depth_state_digest(old_states),
                    },
                }),
                encoding="utf-8",
            )
            with mock.patch.object(
                    depth_db,
                    "history_depth_chat_states",
                    return_value=new_states,
                ), mock.patch.object(
                    depth_db,
                    "history_depth_total_count",
                    return_value=10,
                ), mock.patch.object(
                    depth_db,
                    "history_depth_targets",
                    return_value=[],
                ) as targets:
                summary = depth.run_history_depth_stage(
                    Path(td) / "wacli",
                    out_dir=out_dir,
                    active_since_ts=1767225600,
                    before_states=new_states,
                    before_total_messages=10,
                )

        self.assertTrue(targets.call_args.kwargs["bootstrap"])
        self.assertTrue(summary["policy"]["recovered_pre_sync_changes"])

    def test_history_depth_keeps_pre_target_watermark_for_catch_up(self) -> None:
        jid = "15550001111@s.whatsapp.net"
        target = payloads.HistoryDepthTarget(jid, util.history_chat_ref(jid), "dm", 1)
        grew = payloads.HistoryDepthAttempt(
            0, 1, 1, 20, 3, 21, "none", False
        )
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(depth_db, "history_depth_targets", return_value=[target]), \
                mock.patch.object(depth_db, "history_depth_total_count", return_value=10), \
                mock.patch.object(backfill, "run_history_backfill_attempt", return_value=grew):
            summary = depth.run_history_depth_stage(
                Path(td) / "wacli",
                out_dir=Path(td) / "history-depth",
                active_since_ts=1767225600,
                before_total_messages=10,
            )

        self.assertEqual(summary["counts"]["source_total_messages"], 10)
        self.assertEqual(summary["counts"]["unrelated_rows_added"], 3)

    def test_history_depth_reconciles_pending_target_above_threshold(self) -> None:
        jid = "15550001111@s.whatsapp.net"
        chat_ref = util.history_chat_ref(jid)
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "history-depth"
            depth_results.write_history_depth_results(out_dir / "results.csv", {
                chat_ref: depth_results.HistoryDepthRow.from_record({
                    "chat_ref": chat_ref,
                    "kind": "dm",
                    "initial_count": 1,
                    "current_count": 1,
                    "target_rows_added": 0,
                    "unrelated_rows_added": 0,
                    "attempts": 0,
                    "requests_sent": 0,
                    "responses_seen": 0,
                    "transient_failures": 0,
                    "no_growth_attempts": 0,
                    "outcome": "pending",
                    "error_category": "none",
                    "updated_at": "2026-01-01T00:00:00Z",
                }),
            })
            with mock.patch.object(
                    depth_db,
                    "history_depth_chat_states",
                    return_value={jid: (21, 1768000000)},
                ), mock.patch.object(
                    depth_db,
                    "history_depth_total_count",
                    return_value=21,
                ), mock.patch.object(
                    depth_db,
                    "history_depth_targets",
                    return_value=[],
                ):
                depth.run_history_depth_stage(
                    Path(td) / "wacli",
                    out_dir=out_dir,
                    active_since_ts=1767225600,
                )
            row = depth_results.read_history_depth_results(out_dir / "results.csv")[chat_ref]

        self.assertEqual(row.current_count, 21)
        self.assertEqual(row.outcome, "completed_threshold")

    def test_history_depth_zero_targets_writes_complete_artifact_contract(self) -> None:
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(depth_db, "history_depth_targets", return_value=[]):
            out_dir = Path(td) / "history-depth"
            summary = depth.run_history_depth_stage(
                Path(td) / "wacli",
                out_dir=out_dir,
                active_since_ts=1767225600,
            )
            events = [
                json.loads(line)
                for line in (out_dir / "progress.jsonl").read_text(encoding="utf-8").splitlines()
            ]

            self.assertTrue((out_dir / "results.csv").is_file())
            self.assertTrue((out_dir / "manifest.json").is_file())

        self.assertEqual(summary["status"], "completed")
        self.assertEqual(
            [event["event"] for event in events],
            ["history_depth_started", "history_depth_completed"],
        )
        self.assertEqual(events[-1]["eligible"], 0)

    def test_history_depth_resume_skips_unchanged_terminal_target(self) -> None:
        jid = "15550001111@s.whatsapp.net"
        target = payloads.HistoryDepthTarget(jid, util.history_chat_ref(jid), "dm", 1)
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "history-depth"
            depth_results.write_history_depth_results(out_dir / "results.csv", {
                target.chat_ref: depth_results.HistoryDepthRow.from_record({
                    "chat_ref": target.chat_ref,
                    "kind": "dm",
                    "initial_count": 1,
                    "current_count": 1,
                    "target_rows_added": 0,
                    "unrelated_rows_added": 0,
                    "attempts": 2,
                    "requests_sent": 2,
                    "responses_seen": 2,
                    "transient_failures": 0,
                    "no_growth_attempts": 2,
                    "outcome": "server_zero",
                    "error_category": "none",
                    "updated_at": "2026-01-01T00:00:00Z",
                }),
            })
            with mock.patch.object(depth_db, "history_depth_targets", return_value=[target]), \
                    mock.patch.object(backfill, "run_history_backfill_attempt") as run_attempt:
                summary = depth.run_history_depth_stage(
                    Path(td) / "wacli",
                    out_dir=out_dir,
                    active_since_ts=1767225600,
                )

        run_attempt.assert_not_called()
        self.assertEqual(summary["status"], "completed")

    def test_history_depth_timestamp_change_reactivates_terminal_target(self) -> None:
        jid = "15550001111@s.whatsapp.net"
        target = payloads.HistoryDepthTarget(
            jid,
            util.history_chat_ref(jid),
            "dm",
            1,
            state_changed=True,
        )
        zero = payloads.HistoryDepthAttempt(
            0, 1, 1, 0, 0, 1, "none", False
        )
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "history-depth"
            depth_results.write_history_depth_results(out_dir / "results.csv", {
                target.chat_ref: depth_results.HistoryDepthRow.from_record({
                    "chat_ref": target.chat_ref,
                    "kind": "dm",
                    "initial_count": 1,
                    "current_count": 1,
                    "target_rows_added": 0,
                    "unrelated_rows_added": 0,
                    "attempts": 2,
                    "requests_sent": 2,
                    "responses_seen": 2,
                    "transient_failures": 0,
                    "no_growth_attempts": 2,
                    "outcome": "server_zero",
                    "error_category": "none",
                    "updated_at": "2026-01-01T00:00:00Z",
                }),
            })
            with mock.patch.object(
                    depth_db,
                    "history_depth_targets",
                    return_value=[target],
                ), mock.patch.object(
                    backfill,
                    "run_history_backfill_attempt",
                    return_value=zero,
                ) as run_attempt:
                summary = depth.run_history_depth_stage(
                    Path(td) / "wacli",
                    out_dir=out_dir,
                    active_since_ts=1767225600,
                    no_growth_limit=1,
                )

        run_attempt.assert_called_once()
        self.assertEqual(summary["status"], "completed")

    def test_history_depth_digest_recovery_reopens_exact_timestamp_drift(self) -> None:
        jid = "15550001111@s.whatsapp.net"
        old_ts = 1768000000
        new_ts = 1769000000
        target = payloads.HistoryDepthTarget(
            jid,
            util.history_chat_ref(jid),
            "dm",
            1,
            current_latest_ts=new_ts,
            state_changed=False,
        )
        zero = payloads.HistoryDepthAttempt(
            0, 1, 1, 0, 0, 1, "none", False, after_latest_ts=new_ts
        )
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "history-depth"
            out_dir.mkdir(parents=True)
            depth_results.write_history_depth_results(out_dir / "results.csv", {
                target.chat_ref: depth_results.HistoryDepthRow.from_record({
                    "chat_ref": target.chat_ref,
                    "kind": "dm",
                    "initial_count": 1,
                    "current_count": 1,
                    "current_latest_ts": old_ts,
                    "target_rows_added": 0,
                    "unrelated_rows_added": 0,
                    "attempts": 2,
                    "requests_sent": 2,
                    "responses_seen": 2,
                    "transient_failures": 0,
                    "no_growth_attempts": 2,
                    "outcome": "server_zero",
                    "error_category": "none",
                    "updated_at": "2026-01-01T00:00:00Z",
                }),
            })
            (out_dir / "manifest.json").write_text(
                json.dumps({
                    "policy": {"version": depth_results.HISTORY_DEPTH_POLICY_VERSION},
                    "counts": {"source_total_messages": 1},
                    "source": {
                        "dm_state_sha256": util.history_depth_state_digest(
                            {jid: (1, old_ts)}
                        ),
                    },
                }),
                encoding="utf-8",
            )
            current_states = {jid: (1, new_ts)}
            with mock.patch.object(
                    depth_db,
                    "history_depth_chat_states",
                    return_value=current_states,
                ), mock.patch.object(
                    depth_db,
                    "history_depth_total_count",
                    return_value=1,
                ), mock.patch.object(
                    depth_db,
                    "history_depth_targets",
                    return_value=[target],
                ) as targets, mock.patch.object(
                    backfill,
                    "run_history_backfill_attempt",
                    return_value=zero,
                ) as run_attempt:
                depth.run_history_depth_stage(
                    Path(td) / "wacli",
                    out_dir=out_dir,
                    active_since_ts=1767225600,
                    before_states=current_states,
                    before_total_messages=1,
                    no_growth_limit=1,
                )

        self.assertTrue(targets.call_args.kwargs["bootstrap"])
        run_attempt.assert_called_once()

    def test_history_depth_preserves_completed_recovered_row(self) -> None:
        jid = "15550001111@s.whatsapp.net"
        target = payloads.HistoryDepthTarget(jid, util.history_chat_ref(jid), "dm", 6)
        zero = payloads.HistoryDepthAttempt(
            0, 1, 1, 0, 0, 6, "none", False
        )
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "history-depth"
            depth_results.write_history_depth_results(out_dir / "results.csv", {
                target.chat_ref: depth_results.HistoryDepthRow.from_record({
                    "chat_ref": target.chat_ref,
                    "kind": "dm",
                    "initial_count": 1,
                    "current_count": 6,
                    "target_rows_added": 5,
                    "unrelated_rows_added": 0,
                    "attempts": 1,
                    "requests_sent": 1,
                    "responses_seen": 1,
                    "transient_failures": 0,
                    "no_growth_attempts": 0,
                    "outcome": "recovered",
                    "error_category": "none",
                    "updated_at": "2026-01-01T00:00:00Z",
                }),
            })
            with mock.patch.object(
                    depth_db,
                    "history_depth_targets",
                    return_value=[target],
                ), mock.patch.object(
                    backfill,
                    "run_history_backfill_attempt",
                    return_value=zero,
                ) as run_attempt:
                depth.run_history_depth_stage(
                    Path(td) / "wacli",
                    out_dir=out_dir,
                    active_since_ts=1767225600,
                    no_growth_limit=1,
                )

        run_attempt.assert_not_called()

    def test_history_backfill_error_classification(self) -> None:
        cases = [
            (124, "", 1, ("timeout", True)),
            (1, "lookup web.whatsapp.com: no such host", 0, ("connection", True)),
            (1, "database is locked", 0, ("store_lock", True)),
            (1, "not authenticated", 0, ("unauthenticated", False)),
            (1, "forbidden: no access", 1, ("access_limited", False)),
            (1, "unexpected failure", 1, ("request_error", False)),
            (1, "unexpected failure", 0, ("command_error", False)),
        ]
        for returncode, stderr, requests_sent, expected in cases:
            with self.subTest(stderr=stderr, requests_sent=requests_sent):
                self.assertEqual(
                    backfill.classify_history_backfill_error(
                        returncode=returncode,
                        stderr=stderr,
                        requests_sent=requests_sent,
                    ),
                    expected,
                )

    def test_run_command_normalizes_fast_path_timeout(self) -> None:
        expired = runtime.subprocess.TimeoutExpired(
            cmd=["wacli"],
            timeout=1,
            output="partial output",
            stderr="partial error",
        )
        with mock.patch.object(runtime.subprocess, "run", side_effect=expired):
            result = runtime.run_command(["wacli"], timeout=1)
        self.assertEqual(result.returncode, 124)
        self.assertEqual(result.stdout, "partial output")
        self.assertIn("command timed out after 1s", result.stderr)

    def test_cmd_run_chooses_sync_and_depth_from_store_state(self) -> None:
        diagnostics = {
            "contacts_with_message_count": 0,
            "contacts_in_groups": 0,
        }
        doctor_jid = "15550100@s.whatsapp.net"
        auth_jid = "15550101@s.whatsapp.net"
        for existing_messages, expected_strategy, requested_max, authenticated_before, fresh_jid, excluded in (
            (0, "cold_full", 100, True, auth_jid, doctor_jid),
            (10, "incremental", 0, True, auth_jid, doctor_jid),
            (0, "cold_full", 100, False, auth_jid, auth_jid),
            (0, "cold_full", 100, False, "", doctor_jid),
        ):
            with self.subTest(existing_messages=existing_messages, authenticated_before=authenticated_before, fresh_jid=fresh_jid), tempfile.TemporaryDirectory() as td:
                tmp = Path(td)
                args = type("Args", (), {
                    "store": tmp / "wacli",
                    "output_csv": tmp / "contacts.csv",
                    "output_jsonl": tmp / "contacts.jsonl",
                    "manifest": tmp / "contacts.manifest.json",
                    "progress_jsonl": tmp / "progress.jsonl",
                    "name_fallback_csv": None,
                    "no_install": False,
                    "auth_timeout": 60,
                    "idle_exit": "5s",
                    "no_open_qr_page": True,
                    "max_messages": requested_max,
                    "sync_timeout": 60,
                    "group_info_timeout": 60,
                    "group_info_interval": 0,
                    "include_left_groups": False,
                    "max_group_participants": 30,
                })()
                # `WhatsAppExtractor.run` calls the client through its
                # modules, so each client dependency is patched where it is
                # DEFINED; only `export_contacts_from_store` lives on `extract`.
                with mock.patch.object(
                    binary,
                    "ensure_wacli_installed",
                    return_value={"path": "/tmp/wacli", "version": "test"},
                ), mock.patch.object(
                    binary,
                    "wacli_json",
                    return_value={"data": {"linked_jid": doctor_jid}},
                ), mock.patch.object(
                    auth,
                    "auth_status",
                    side_effect=[
                        payloads.AuthStatus(authenticated=authenticated_before, raw_success=True, error=None, linked_jid=auth_jid),
                        payloads.AuthStatus(authenticated=True, raw_success=True, error=None, linked_jid=fresh_jid),
                    ],
                ), mock.patch.object(
                    auth,
                    "run_auth",
                    return_value=auth.AuthRunResult(
                        command="wacli auth", qr_page="", qr_png="",
                        connected_event=False,
                    ),
                ) as run_auth_mock, mock.patch.object(
                    pairing,
                    "pairing_full_sync_status",
                    return_value=pairing.PairingStatus(state="full_sync", can_deepen=False),
                ), mock.patch.object(
                    sync,
                    "store_stats",
                    side_effect=[
                        {"data": {"messages": existing_messages}},
                        {"data": {"messages": existing_messages}},
                    ],
                ), mock.patch.object(
                    depth_db,
                    "history_depth_chat_states",
                    return_value={"15550001111@s.whatsapp.net": (1, 1768000000)},
                ), mock.patch.object(
                    depth_db,
                    "history_depth_total_count",
                    side_effect=[existing_messages, existing_messages],
                ), mock.patch.object(
                    sync,
                    "run_sync",
                    return_value={"returncode": 0},
                ) as run_sync_mock, mock.patch.object(
                    depth,
                    "run_history_depth_stage",
                    return_value={"status": "completed", "counts": {}},
                ) as depth_mock, mock.patch.object(
                    sync,
                    "refresh_group_info",
                    return_value={"status": "ok"},
                ), mock.patch.object(
                    sync,
                    "refresh_contacts",
                    return_value={"status": "ok"},
                ), mock.patch.object(
                    extract,
                    "export_contacts_from_store",
                    return_value=({}, diagnostics),
                ), redirect_stdout(io.StringIO()):
                    # The `run` command body is inlined in `extract.main`; call the
                    # extractor directly and map status -> exit code the same way.
                    payload = extract.WhatsAppExtractor(store=args.store).run(
                        output_csv=args.output_csv,
                        output_jsonl=args.output_jsonl,
                        manifest=args.manifest,
                        progress_jsonl=args.progress_jsonl,
                        max_messages=args.max_messages,
                        max_group_participants=args.max_group_participants,
                        sync_timeout=args.sync_timeout,
                        name_fallback_csv=args.name_fallback_csv,
                        idle_exit=args.idle_exit,
                        auth_timeout=args.auth_timeout,
                        group_info_timeout=args.group_info_timeout,
                        group_info_interval=args.group_info_interval,
                        include_left_groups=args.include_left_groups,
                        no_install=args.no_install,
                        no_open_qr_page=args.no_open_qr_page,
                    )
                    rc = extract.run_exit_code(payload)

                self.assertEqual(rc, 0)
                if existing_messages == 0:
                    # The first import deepens shallow chats once.
                    depth_mock.assert_called_once()
                    self.assertTrue(depth_mock.call_args.kwargs["cold_start"])
                    self.assertEqual(
                        depth_mock.call_args.kwargs["before_states"],
                        {"15550001111@s.whatsapp.net": (1, 1768000000)},
                    )
                    self.assertEqual(depth_mock.call_args.kwargs["before_total_messages"], 0)
                    self.assertEqual(depth_mock.call_args.kwargs["exclude_jids"], {excluded})
                    self.assertEqual(payload["history_depth"]["status"], "completed")
                else:
                    # A refresh is the incremental sync alone: no paced deepening.
                    depth_mock.assert_not_called()
                    self.assertEqual(payload["history_depth"]["status"], "skipped")
                self.assertEqual(run_auth_mock.call_count, int(not authenticated_before))
                self.assertEqual(payload["doctor"], {"data": {"linked_jid": doctor_jid}})
                # Uncapped by default, cold or incremental.
                self.assertEqual(run_sync_mock.call_args.kwargs["max_messages"], 0)
                payload = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
                self.assertEqual(payload["sync"]["strategy"], expected_strategy)

    def test_strip_jid_device_and_group_matching_with_device_suffixes(self) -> None:
        self.assertEqual(message_db._strip_jid_device("14155550101:12@s.whatsapp.net"), "14155550101@s.whatsapp.net")
        self.assertEqual(message_db._strip_jid_device("90001:4@lid"), "90001@lid")
        self.assertEqual(message_db._strip_jid_device("14155550101@s.whatsapp.net"), "14155550101@s.whatsapp.net")
        self.assertEqual(message_db._strip_jid_device(""), "")
        self.assertEqual(message_db._strip_jid_device(None), "")

        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "wacli"
            create_wacli_db(store)
            with sqlite3.connect(store / "wacli.db") as conn:
                conn.execute("INSERT INTO chats (jid, kind, name) VALUES ('777@g.us', 'group', 'Silent LID')")
                conn.execute("INSERT INTO groups (jid, name, owner_jid, created_ts, is_parent, updated_at) "
                             "VALUES ('777@g.us', 'Silent LID', '', 1, 0, 1)")
                conn.execute("INSERT INTO group_participants (group_jid, user_jid, role, updated_at) "
                             "VALUES ('777@g.us', '90001:7@lid', 'participant', 1)")
                conn.execute(
                    "INSERT INTO messages (chat_jid, chat_name, msg_id, sender_jid, sender_name, ts, from_me, text) "
                    "VALUES ('987654321@g.us', 'Founders', 'g-dev-1', '14155550101:21@s.whatsapp.net', 'Jane', 1735690000, 0, 'hello')"
                )
            conn = store_db.open_wacli_db(store)
            try:
                resolved = message_db.resolve_whatsapp_groups(
                    conn, (), ["14155550101@s.whatsapp.net", "90001:3@lid"],
                )
                by_jid = {row["jid"]: row["title"] for row in resolved}
                self.assertEqual(by_jid, {"987654321@g.us": "Founders", "777@g.us": "Silent LID"})

                groups = message_db.WhatsAppGroups(conn)
                self.assertEqual(
                    groups.groups_for(["14155550101:9@s.whatsapp.net", "90001@lid"]),
                    {"987654321@g.us": "Founders", "777@g.us": "Silent LID"},
                )
            finally:
                conn.close()

    def test_query_whatsapp_messages_chat_jids_dedupes_and_excludes_groups(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = Path(td) / "wacli"
            create_wacli_db(store)
            with sqlite3.connect(store / "wacli.db") as conn:
                conn.executemany(
                    "INSERT INTO messages (chat_jid, chat_name, msg_id, sender_jid, sender_name, ts, from_me, text) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        ("90001@lid", "Jane", "m-mid", "90001@lid", "Jane", 1735689650, 0, "middle via lid"),
                        ("90001@lid", "Jane", "m2", "90001@lid", "Jane", 1735689700, 1, "SECRET BODY TWO"),
                        ("987654321@g.us", "Founders", "g1", "14155550101@s.whatsapp.net", "Jane", 1735689660, 0, "group msg"),
                    ],
                )
            conn = store_db.open_wacli_db(store)
            try:
                rows = message_db.query_whatsapp_messages(
                    conn,
                    chat_jids=["14155550101:2@s.whatsapp.net", "90001@lid", "987654321@g.us"],
                )
                self.assertEqual([row["msg_id"] for row in rows], ["m1", "m-mid", "m2"])
                # Duplicate m2 retains the higher rowid so incremental sync won't re-emit it.
                max_rid = max(int(row["rid"]) for row in rows)
                self.assertEqual(
                    message_db.query_whatsapp_messages(
                        conn,
                        chat_jids=["14155550101@s.whatsapp.net", "90001@lid"],
                        since_rowid=max_rid,
                    ),
                    [],
                )
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
