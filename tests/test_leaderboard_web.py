"""Tests for the @powerset.co-only /api/team/leaderboard route and /leaderboard SPA path."""
from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from packs.shared.web import account, app as web_app, server, team


class LeaderboardWebRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.persistent_handler(self.root))
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)

    def _stop_server(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=2)

    def _get(self, path: str) -> tuple[int, dict]:
        url = f"http://127.0.0.1:{self.port}{path}"
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_leaderboard_spa_route_is_registered(self) -> None:
        self.assertIn("/leaderboard", web_app.PAGE_PATHS)

    def test_non_powerset_user_gets_403(self) -> None:
        with patch.object(account, "read", return_value={"signed_in": True, "email": "casey@example.com"}):
            code, payload = self._get("/api/team/leaderboard")
        self.assertEqual(code, 403)
        self.assertIn("@powerset.co", payload["error"])

    def test_powerset_user_receives_proxied_leaderboard_and_normalized_errors(self) -> None:
        sample = {
            "sources": ["linkedin", "gmail", "whatsapp", "imessage"],
            "entries": [],
            "summary": {
                "total_members": 1,
                "fully_linked_members": 1,
                "avg_sources_linked": 4.0,
                "team_unique_contacts": 42,
                "source_adoption": {"linkedin": 1, "gmail": 1, "whatsapp": 1, "imessage": 1},
            },
            "generated_at": "2026-12-17T20:00:00Z",
        }
        with patch.object(account, "read", return_value={"signed_in": True, "email": "jordan@powerset.co"}), \
                patch.object(team, "leaderboard", return_value=sample) as mocked:
            code, payload = self._get("/api/team/leaderboard")
        self.assertEqual(code, 200)
        self.assertEqual(payload, sample)
        mocked.assert_called_once_with(self.root.resolve())

        http_err = urllib.error.HTTPError(
            "https://api.example/v2/team/leaderboard",
            403,
            "Forbidden",
            {},  # type: ignore[arg-type]
            io.BytesIO(json.dumps({"detail": "Powerset workspace only"}).encode()),
        )
        with patch.object(account, "read", return_value={"signed_in": True, "email": "jordan@powerset.co"}), \
                patch.object(team, "leaderboard", side_effect=http_err):
            code, payload = self._get("/api/team/leaderboard")
        self.assertEqual(code, 403)
        self.assertEqual(payload, {"error": "Powerset workspace only"})

    def test_local_linked_accounts_reads_gmail_whatsapp_and_imessage_handles(self) -> None:
        import sqlite3

        wa_dir = self.root / ".powerpacks/messages/wacli"
        wa_dir.mkdir(parents=True)
        with sqlite3.connect(wa_dir / "session.db") as conn:
            conn.execute("CREATE TABLE whatsmeow_device (jid TEXT)")
            conn.execute("INSERT INTO whatsmeow_device (jid) VALUES ('14155550101:42@s.whatsapp.net')")

        chat_db = self.root / "chat.db"
        with sqlite3.connect(chat_db) as conn:
            conn.execute("CREATE TABLE chat (account_login TEXT)")
            conn.execute("INSERT INTO chat (account_login) VALUES ('E:jordan@gmail.com')")
            conn.execute("INSERT INTO chat (account_login) VALUES ('P:+14155550101')")

        with patch("packs.ingestion.primitives.accounts.accounts.stored_mailboxes",
                   return_value=("Jordan@Powerset.co", "jordan@gmail.com")):
            found = team.local_linked_accounts(self.root, chat_db=chat_db)

        self.assertEqual(found, {
            "gmail": ["jordan@powerset.co", "jordan@gmail.com"],
            "whatsapp": ["+14155550101"],
            "imessage": ["+14155550101"],
        })


if __name__ == "__main__":
    unittest.main()
