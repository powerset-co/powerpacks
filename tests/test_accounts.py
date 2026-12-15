"""Accounts page health and the scheduled refresh's run status."""

import json
import io
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from unittest.mock import Mock
from urllib.parse import urlparse

from packs.ingestion.primitives.accounts import accounts
from packs.ingestion.primitives.setup.automations.chrome_profiles import CHROME_EPOCH_SECONDS
from packs.ingestion.primitives.accounts.accounts import _GmailRow, _gmail_health
from packs.ingestion.primitives.accounts import api as api_module
from packs.ingestion.primitives.accounts.api import AccountsApi, Job
from packs.ingestion.primitives.refresh.refresh_sources import SourceResult, _run_status
from packs.ingestion.primitives.refresh.tasks import PROMPT, _claude_task_start, _strip_codex_citations


def _row(*, synced_days_ago: float, last_run: str = "completed") -> _GmailRow:
    synced = (datetime.now(timezone.utc) - timedelta(days=synced_days_ago)).isoformat()
    return _GmailRow("casey@example.com", 10, synced, synced, last_run, None)


class GmailHealthTest(unittest.TestCase):
    def test_expired_sign_in_needs_action_even_after_a_recent_sync(self):
        self.assertEqual(_gmail_health(_row(synced_days_ago=0), "reauthorization_required")[0], "error")

    def test_healthy_sign_in_without_a_recent_sync_is_a_warning(self):
        self.assertEqual(_gmail_health(_row(synced_days_ago=5), "healthy")[0], "warning")

    def test_failed_last_sync_with_a_good_sign_in_offers_sync_not_reconnect(self):
        self.assertEqual(_gmail_health(_row(synced_days_ago=0, last_run="failed"), "healthy")[0], "warning")

    def test_recent_sync_with_healthy_sign_in_is_ok(self):
        self.assertEqual(_gmail_health(_row(synced_days_ago=0), "healthy")[0], "ok")


class RefreshStatusTest(unittest.TestCase):
    def test_a_not_connected_source_is_still_a_clean_run(self):
        results = [SourceResult("gmail", "refreshed", "Synced."), SourceResult("whatsapp", "not_connected", "")]
        self.assertEqual(_run_status(results), "ok")

    def test_a_source_that_needs_the_user_is_surfaced(self):
        results = [SourceResult("gmail", "refreshed", "Synced."), SourceResult("gmail", "needs_you", "Expired.")]
        self.assertEqual(_run_status(results), "needs_you")

    def test_a_failure_outranks_needs_you(self):
        results = [SourceResult("gmail", "needs_you", ""), SourceResult("imessage", "failed", "")]
        self.assertEqual(_run_status(results), "failed")


class TaskHistoryTest(unittest.TestCase):
    def test_claude_session_is_a_run_only_when_its_first_prompt_carries_the_task_marker(self):
        with tempfile.TemporaryDirectory() as directory:
            ours, other = Path(directory, "ours.jsonl"), Path(directory, "other.jsonl")
            ours.write_text(json.dumps({"type": "user", "timestamp": "2026-09-28T13:00:00Z",
                                        "message": {"content": PROMPT}}) + "\n")
            other.write_text(json.dumps({"type": "user", "timestamp": "2026-09-28T13:00:00Z",
                                         "message": {"content": "find people at Example Co"}}) + "\n")
            self.assertEqual(_claude_task_start(ours), "2026-09-28T13:00:00Z")
            self.assertIsNone(_claude_task_start(other))

    def test_codex_report_drops_memory_citations(self):
        text = "Refresh completed.\n\n<oai-mem-citation>\nMEMORY.md:1-2\n</oai-mem-citation>"
        self.assertEqual(_strip_codex_citations(text), "Refresh completed.")


class AccountsJobsTest(unittest.TestCase):
    def test_gmail_follows_what_msgvault_says_it_holds(self):
        # msgvault owns its database: with no accounts in it (an old command-line install's file,
        # or none at all) nothing is probed and the database is never opened.
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "msgvault.db"
            with sqlite3.connect(db) as conn:
                conn.execute("CREATE TABLE messages (id INTEGER)")
            with patch.object(accounts, "DEFAULT_MSGVAULT_DB", db), \
                 patch.object(accounts, "stored_mailboxes", return_value=()), \
                 patch.object(accounts, "check_account") as probe:
                self.assertEqual(accounts.gmail_signins(), {})
                self.assertEqual(accounts._gmail_accounts(None)[0].health, "off")
            probe.assert_not_called()

    def test_both_routes_share_one_gmail_check_until_it_is_out_of_date(self):
        # Each msgvault command opens its whole database: on a large mailbox a check takes
        # seconds, so polls reuse it until a job ends, a sign-in writes a token, or it ages out.
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "tokens").mkdir()
            api = AccountsApi()
            with patch.object(accounts, "MSGVAULT_HOME", home), \
                 patch.object(accounts, "DEFAULT_MSGVAULT_DB", home / "msgvault.db"), \
                 patch.object(accounts, "stored_mailboxes", return_value=("casey@example.com",)) as held, \
                 patch.object(accounts, "check_account", return_value=SimpleNamespace(status="reauthorization_required")) as probe, \
                 patch("packs.ingestion.primitives.accounts.api.read_accounts", return_value=[]), \
                 patch("packs.ingestion.primitives.accounts.api.read_settings", return_value=SimpleNamespace(enabled=False)), \
                 patch.object(accounts, "_linkedin_session", return_value=False), \
                 patch.object(accounts, "_messages_readable", return_value=False) as messages, \
                 patch.object(accounts, "_whatsapp_linked", return_value=False):
                def get(path):
                    handler = Mock(wfile=io.BytesIO())
                    self.assertTrue(api.get(handler, urlparse(path)))
                    return json.loads(handler.wfile.getvalue())

                get("/accounts/api/accounts")
                get("/accounts/api/accounts")
                self.assertEqual(get("/accounts/api/signed-in")["mailboxes"], ["casey@example.com"])
                # The mailbox list is one read-only read per request; Google is asked once.
                self.assertEqual((held.call_count, probe.call_count), (3, 1))
                # The Full Disk Access poll asks for iMessage alone: msgvault is never run.
                self.assertEqual(get("/accounts/api/signed-in?sources=imessage"),
                                 {"linkedin": False, "gmail": False, "imessage": False, "whatsapp": False,
                                  "mailboxes": [], "healthy_mailboxes": []})
                self.assertEqual((held.call_count, probe.call_count, messages.call_count), (3, 1, 2))
                # A sign-in writes the mailbox's token.
                probe.return_value = SimpleNamespace(status="healthy")
                (home / "tokens" / "casey@example.com.json").write_text("{}")
                self.assertTrue(get("/accounts/api/signed-in")["gmail"])
                self.assertEqual(probe.call_count, 2)
                get("/accounts/api/accounts")
                self.assertEqual(probe.call_count, 2)
                # A running job keeps the check; a finished one drops it.
                api.jobs["whatsapp"] = Job("running", "Syncing…")
                get("/accounts/api/accounts")
                self.assertEqual(probe.call_count, 2)
                api._sync("whatsapp", lambda: [])
                held.return_value = ("casey@example.com", "jordan@example.com")
                get("/accounts/api/accounts")
                self.assertEqual(set(api._signins), {"casey@example.com", "jordan@example.com"})
                self.assertEqual(probe.call_count, 4)
                # Google can expire a grant without msgvault writing a file.
                api._checked -= api_module.SIGNIN_TTL_SECONDS + 1
                get("/accounts/api/signed-in")
                self.assertEqual(probe.call_count, 6)
                # Add a mailbox (setup's run, not a job here) writes its token first and msgvault
                # names the mailbox only after its first sync: it shows on the next read, no reload.
                (home / "tokens" / "sam@example.com.json").write_text("{}")
                get("/accounts/api/accounts")
                self.assertEqual(set(api._signins), {"casey@example.com", "jordan@example.com"})
                held.return_value = ("casey@example.com", "jordan@example.com", "sam@example.com")
                self.assertEqual(get("/accounts/api/signed-in")["mailboxes"],
                                 ["casey@example.com", "jordan@example.com", "sam@example.com"])

    def test_accounts_lists_the_mailboxes_its_check_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "msgvault.db"
            with closing(sqlite3.connect(db)) as conn:
                conn.executescript("""
                    CREATE TABLE sources (id INTEGER, source_type TEXT, identifier TEXT, last_sync_at TEXT);
                    CREATE TABLE messages (source_id INTEGER, sent_at TEXT);
                    CREATE TABLE sync_runs (source_id INTEGER, status TEXT, error_message TEXT, started_at TEXT);
                    INSERT INTO sources VALUES (1, 'gmail', 'casey@example.com', NULL);
                """)
                conn.commit()
            with patch.object(accounts, "DEFAULT_MSGVAULT_DB", db), \
                 patch.object(accounts, "stored_mailboxes") as held:
                [gmail] = accounts._gmail_accounts({"casey@example.com": "healthy"})
            held.assert_not_called()
            self.assertEqual(gmail.name, "casey@example.com")

    def test_a_finished_reconnect_rechecks_sign_ins_while_another_sync_still_runs(self):
        api = AccountsApi()
        api.jobs["whatsapp"] = Job("running", "Syncing…")
        api._signins = {"casey@example.com": "reauthorization_required"}
        api._sync("casey@example.com", lambda: [])
        self.assertIsNone(api._signins)

    def test_sync_surfaces_needs_you_as_failed_instead_of_synced_just_now(self):
        api = AccountsApi()
        api._sync("imessage", lambda: [SourceResult("imessage", "needs_you", "Full Disk Access is off.")])
        self.assertEqual(api.jobs["imessage"], Job("failed", "Full Disk Access is off."))

    def test_reconnect_surfaces_actual_failure_message(self):
        api = AccountsApi()
        with patch.object(api_module, "add_account",
                          return_value={"status": "needs_user_action", "message": "Unexpected OAuth redirect_uri."}):
            api._reconnect("casey@example.com")
        self.assertEqual(api.jobs["casey@example.com"], Job("failed", "Unexpected OAuth redirect_uri."))

    def test_reconnect_finishes_after_signin_without_blocking_on_sync(self):
        api = AccountsApi()
        api._signins = {"casey@example.com": "reauthorization_required"}
        api._accounts_cache = [{"source": "gmail", "name": "casey@example.com"}]
        with patch.object(api_module, "add_account", return_value={"status": "ok"}), \
             patch.object(api_module, "sync_gmail") as sync_mock:
            api._reconnect("casey@example.com")
        sync_mock.assert_not_called()
        self.assertIsNone(api._signins)
        self.assertIsNone(api._accounts_cache)
        self.assertEqual(api.jobs["casey@example.com"].state, "done")

    def test_concurrent_gmail_reconnect_returns_conflict_and_caches_accounts_while_busy(self):
        api = AccountsApi()
        api.jobs["first@example.com"] = Job("running", "Finish signing in to Google in your browser…")
        body = b"email=second%40example.com"
        handler = Mock(headers={"Content-Length": str(len(body))}, rfile=io.BytesIO(body), wfile=io.BytesIO())
        self.assertTrue(api.post(handler, urlparse("/accounts/api/reconnect")))
        self.assertEqual(handler.send_response.call_args[0][0], 409)
        self.assertIn("other Gmail mailbox", json.loads(handler.wfile.getvalue())["error"])

        api._accounts_cache = [{"source": "gmail", "name": "first@example.com"}]
        with patch("packs.ingestion.primitives.accounts.api.read_accounts") as read:
            get_handler = Mock(wfile=io.BytesIO())
            self.assertTrue(api.get(get_handler, urlparse("/accounts/api/accounts")))
        read.assert_not_called()
        self.assertEqual(json.loads(get_handler.wfile.getvalue())["accounts"][0]["name"], "first@example.com")

    def test_whatsapp_logout_endpoint_calls_wacli_logout_and_handles_failure(self):
        from packs.ingestion.primitives.discover.messages.wacli.runtime import PrimitiveFailed

        api = AccountsApi()
        api.jobs["whatsapp"] = Job("failed", "old")

        def post_logout():
            handler = Mock(headers={"Content-Length": "0"}, rfile=io.BytesIO(b""), wfile=io.BytesIO())
            self.assertTrue(api.post(handler, urlparse("/accounts/api/whatsapp-logout")))
            return handler.send_response.call_args[0][0], json.loads(handler.wfile.getvalue())

        with patch.object(api_module.wacli_auth, "logout_report", return_value={"status": "ok"}) as logout:
            status, payload = post_logout()
        logout.assert_called_once_with(api_module.DEFAULT_STORE)
        self.assertEqual((status, payload), (200, {"status": "logged_out"}))
        self.assertNotIn("whatsapp", api.jobs)

        with patch.object(api_module.wacli_auth, "logout_report", side_effect=PrimitiveFailed("wacli missing")):
            status, payload = post_logout()
        self.assertEqual((status, payload), (500, {"error": "wacli missing"}))


if __name__ == "__main__":
    unittest.main()

    def test_remove_stops_listing_a_mailbox_and_drops_its_job(self):
        api = AccountsApi()
        api.jobs["jordan@example.com"] = Job("failed", "Sign-in didn't finish. Try Reconnect again.")
        body = b"email=jordan%40example.com"
        handler = Mock(wfile=io.BytesIO(), rfile=io.BytesIO(body), headers={"Content-Length": str(len(body))})
        with patch.object(api_module, "set_mailbox_removed") as remove:
            self.assertTrue(api.post(handler, urlparse("/accounts/api/remove")))
        remove.assert_called_once_with(api_module.MSGVAULT_HOME, "jordan@example.com", True)
        self.assertNotIn("jordan@example.com", api.jobs)
        self.assertEqual(json.loads(handler.wfile.getvalue()), {"status": "removed"})


class SignedInTest(unittest.TestCase):
    """accounts.signed_in: each source's sign-in, read where it lives (setup and Connect share it)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.profile = Path(self.tmp.name) / "linkedin"
        patch.object(accounts, "BROWSER_PROFILE", self.profile).start()
        patch.object(accounts, "gmail_signins", return_value={}).start()
        patch.object(accounts.msgvault_home, "load_setup_state",
                     return_value=accounts.msgvault_home.SetupState(email="owner@example.com")).start()
        patch.object(accounts, "_messages_readable", return_value=False).start()
        patch.object(accounts.wacli_auth, "auth_status", side_effect=OSError("wacli not installed")).start()
        self.addCleanup(patch.stopall)

    def cookie(self, *, expires_in_days: float) -> None:
        (self.profile / "Default").mkdir(parents=True)
        expires = int((time.time() + expires_in_days * 86_400 + CHROME_EPOCH_SECONDS) * 1_000_000)
        with closing(sqlite3.connect(self.profile / "Default" / "Cookies")) as conn:
            conn.execute("CREATE TABLE cookies (host_key TEXT, name TEXT, expires_utc INTEGER)")
            conn.execute("INSERT INTO cookies VALUES ('.www.linkedin.com', 'li_at', ?)", (expires,))
            conn.commit()

    def test_nothing_signed_in_on_a_fresh_mac(self):
        self.assertEqual(accounts.signed_in(), accounts.SignedIn(linkedin=False, gmail=False, imessage=False,
                                                                 whatsapp=False, mailboxes=()))

    def test_reading_a_profile_chrome_has_not_written_cookies_to_leaves_it_as_is(self):
        (self.profile / "Default").mkdir(parents=True)
        self.assertFalse(accounts.signed_in().linkedin)
        self.assertFalse((self.profile / "Default" / "Cookies").exists())

    def test_linkedin_is_the_sign_in_browsers_unexpired_session(self):
        self.cookie(expires_in_days=300)
        self.assertTrue(accounts.signed_in().linkedin)

    def test_an_expired_linkedin_session_is_signed_out(self):
        self.cookie(expires_in_days=-1)
        self.assertFalse(accounts.signed_in().linkedin)

    def test_gmail_needs_every_mailbox_signed_in_now_and_puts_the_apps_owner_first(self):
        with patch.object(accounts, "gmail_signins",
                          return_value={"work@example.com": "healthy", "owner@example.com": "healthy"}):
            ready = accounts.signed_in()
        self.assertTrue(ready.gmail)
        self.assertEqual(ready.mailboxes, ("owner@example.com", "work@example.com"))
        with patch.object(accounts, "gmail_signins",
                          return_value={"owner@example.com": "healthy", "work@example.com": "reauthorization_required"}):
            ready = accounts.signed_in()
        # Connect still asks for the expired one; setup syncs the one signed in now.
        self.assertFalse(ready.gmail)
        self.assertEqual(ready.mailboxes, ("owner@example.com", "work@example.com"))
        self.assertEqual(ready.healthy_mailboxes, ("owner@example.com",))

    def test_messages_and_whatsapp_read_macos_and_wacli(self):
        with patch.object(accounts, "_messages_readable", return_value=True), \
             patch.object(accounts.wacli_auth, "auth_status", return_value=SimpleNamespace(authenticated=True)):
            ready = accounts.signed_in()
        self.assertEqual((ready.imessage, ready.whatsapp), (True, True))


class MessagesReadableTest(unittest.TestCase):
    def test_messages_is_read_in_a_fresh_process_each_time(self):
        # macOS answers a process once: a child process per check sees a grant made since.
        with tempfile.TemporaryDirectory() as tmp:
            chat = Path(tmp) / "chat.db"
            with patch.object(accounts, "DEFAULT_CHAT_DB", chat):
                self.assertFalse(accounts._messages_readable())
                with closing(sqlite3.connect(chat)) as conn:
                    conn.execute("CREATE TABLE message (date INTEGER)")
                self.assertTrue(accounts._messages_readable())

    def test_imessage_account_reads_in_a_fresh_child_process_when_server_process_is_denied(self):
        # Clicking "Later" leaves the server process denied by TCC while fresh children can read chat.db.
        with tempfile.TemporaryDirectory() as tmp:
            chat = Path(tmp) / "chat.db"
            manifest = Path(tmp) / "imessage.manifest.json"
            with closing(sqlite3.connect(chat)) as conn:
                conn.execute("CREATE TABLE message (date INTEGER)")
                conn.execute("INSERT INTO message VALUES (700000000000000000)")
                conn.commit()
            with patch.object(accounts, "DEFAULT_CHAT_DB", chat), \
                 patch.object(accounts, "IMESSAGE_MANIFEST", manifest), \
                 patch.object(accounts.sqlite3, "connect", side_effect=sqlite3.OperationalError("denied")):
                account = accounts._imessage_account()
            self.assertEqual(account.health, "off")
            self.assertEqual(account.note, "Not imported yet")
            self.assertEqual(account.messages, 1)
            self.assertIsNotNone(account.latest_message_at)

    def test_gmail_accounts_handles_mixed_case_email(self):
        row = accounts._GmailRow("Casey@Example.com", 10, None, datetime.now(timezone.utc).isoformat(), "completed", None)
        with patch.object(accounts, "_gmail_rows", return_value=[row]), \
             patch.object(accounts, "_gmail_contacts", return_value={"casey@example.com": 7}):
            found = accounts._gmail_accounts({"casey@example.com": "healthy"})
        self.assertEqual(len(found), 1)
        self.assertEqual((found[0].name, found[0].health, found[0].contacts), ("Casey@Example.com", "ok", 7))

    def test_gmail_rows_uses_indexed_count_and_latest_sent_at(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "msgvault.db"
            with closing(sqlite3.connect(db)) as conn:
                conn.executescript("""
                    CREATE TABLE sources (id INTEGER, source_type TEXT, identifier TEXT, last_sync_at TEXT);
                    CREATE TABLE messages (source_id INTEGER, sent_at TEXT);
                    CREATE TABLE sync_runs (source_id INTEGER, status TEXT, error_message TEXT, started_at TEXT);
                    CREATE INDEX idx_messages_source ON messages(source_id);
                    CREATE INDEX idx_messages_sent_at ON messages(sent_at DESC);
                    INSERT INTO sources VALUES (1, 'gmail', 'casey@example.com', '2026-12-10 00:00:00');
                    INSERT INTO sources VALUES (2, 'gmail', 'empty@example.com', NULL);
                    INSERT INTO messages VALUES (1, NULL);
                    INSERT INTO messages VALUES (1, '2026-12-01 10:00:00');
                    INSERT INTO messages VALUES (1, '2026-12-09 15:30:00');
                """)
                conn.commit()
            rows = accounts._gmail_rows(db, ("casey@example.com", "empty@example.com"))
        by_email = {row.email: row for row in rows}
        self.assertEqual(by_email["casey@example.com"].messages, 3)
        self.assertEqual(by_email["casey@example.com"].latest_message_at, "2026-12-09T15:30:00+00:00")
        self.assertEqual(by_email["empty@example.com"].messages, 0)
        self.assertIsNone(by_email["empty@example.com"].latest_message_at)

    def test_gmail_rows_uses_covering_source_sent_at_index_when_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "msgvault.db"
            with closing(sqlite3.connect(db)) as conn:
                conn.executescript("""
                    CREATE TABLE sources (id INTEGER, source_type TEXT, identifier TEXT, last_sync_at TEXT);
                    CREATE TABLE messages (source_id INTEGER, sent_at TEXT);
                    CREATE TABLE sync_runs (source_id INTEGER, status TEXT, error_message TEXT, started_at TEXT);
                    CREATE INDEX idx_messages_source ON messages(source_id);
                    CREATE INDEX idx_messages_source_sent_at ON messages(source_id, sent_at DESC);
                    INSERT INTO sources VALUES (1, 'gmail', 'casey@example.com', '2026-12-10 00:00:00');
                    INSERT INTO messages VALUES (1, '2026-12-01 10:00:00');
                    INSERT INTO messages VALUES (1, '2026-12-09 15:30:00');
                """)
                plan = "\n".join(
                    str(row[3])
                    for row in conn.execute(
                        "EXPLAIN QUERY PLAN SELECT sent_at FROM messages "
                        "WHERE source_id = 1 AND sent_at IS NOT NULL ORDER BY sent_at DESC LIMIT 1"
                    ).fetchall()
                )
                self.assertIn("COVERING INDEX idx_messages_source_sent_at", plan)
                self.assertNotIn("TEMP B-TREE", plan)
            rows = accounts._gmail_rows(db, ("casey@example.com",))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].latest_message_at, "2026-12-09T15:30:00+00:00")

    def test_weekly_schedule_uses_nine_day_staleness_window(self):
        from datetime import timedelta
        from packs.ingestion.primitives.refresh import daily
        four_days_ago = (datetime.now(timezone.utc) - timedelta(days=4)).isoformat()
        with patch.object(daily, "read_settings", return_value=daily.Settings(enabled=True, frequency="weekly")):
            self.assertEqual(accounts._import_health(four_days_ago), ("ok", "Up to date"))
        with patch.object(daily, "read_settings", return_value=daily.Settings(enabled=True, frequency="daily")):
            self.assertEqual(accounts._import_health(four_days_ago), ("warning", "No sync in the last 2 days"))

    def test_whatsapp_account_reports_error_when_live_link_drops(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Path(tmp)
            db = store / "wacli.db"
            with closing(sqlite3.connect(db)) as conn:
                conn.execute("CREATE TABLE messages (ts INTEGER)")
                conn.execute("INSERT INTO messages VALUES (1760000000)")
                conn.commit()
            manifest = store / "whatsapp.contacts.csv.manifest.json"
            manifest.write_text(json.dumps({
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "counts": {"contacts": 12},
                "auth": {"authenticated_after": True},
            }))
            with patch.object(accounts, "DEFAULT_STORE", store), \
                 patch.object(accounts, "WHATSAPP_MANIFEST", manifest), \
                 patch.object(accounts, "_whatsapp_linked", return_value=False):
                account = accounts._whatsapp_account()
            self.assertEqual(account.health, "error")
            self.assertIn("unlinked", account.note.lower())
            self.assertEqual((account.messages, account.contacts), (1, 12))

    def test_linkedin_account_reports_error_when_session_lapses(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv_path = Path(tmp) / "Connections.csv"
            csv_path.write_text(
                "First Name,Last Name,URL,Email Address,Company,Position,Connected On\n"
                "Alex,Rivera,https://www.linkedin.com/in/alex,,Acme,Engineer,01 Jan 2026\n"
            )
            with patch.object(accounts, "LINKEDIN_EXPORT", csv_path), \
                 patch.object(accounts, "_linkedin_session", return_value=False):
                account = accounts._linkedin_account()
            self.assertEqual(account.health, "error")
            self.assertIn("signed out", account.note.lower())
            self.assertEqual(account.contacts, 1)
