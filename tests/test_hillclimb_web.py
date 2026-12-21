"""Tests for the Arthur-only /hillclimb SPA path and /api/powerset/hillclimb-token endpoint."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from packs.shared.web import account, app as web_app, hillclimb, server


class HillclimbWebRouteTests(unittest.TestCase):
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

    def _get(self, path: str, headers: dict[str, str] | None = None) -> tuple[int, dict]:
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            headers=headers or {},
        )
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_hillclimb_spa_route_is_registered(self) -> None:
        self.assertIn("/hillclimb", web_app.PAGE_PATHS)

    def test_signed_out_and_non_arthur_get_403(self) -> None:
        with patch.object(account, "read", return_value={"signed_in": False, "email": None}):
            code, _ = self._get("/api/powerset/hillclimb-token")
        self.assertEqual(code, 403)

        with patch.object(account, "read", return_value={"signed_in": True, "email": "teammate@powerset.co"}):
            code, _ = self._get("/api/powerset/hillclimb-token")
        self.assertEqual(code, 403)

    def test_cross_origin_and_cross_site_headers_rejected_with_403(self) -> None:
        with patch.object(account, "read", return_value={"signed_in": True, "email": "arthur@powerset.co"}), \
                patch.object(hillclimb, "bearer_token", return_value="tok"):
            code1, _ = self._get(
                "/api/powerset/hillclimb-token",
                headers={"Origin": "https://evil.example.com"},
            )
            code2, _ = self._get(
                "/api/powerset/hillclimb-token",
                headers={"Sec-Fetch-Site": "cross-site"},
            )
        self.assertEqual(code1, 403)
        self.assertEqual(code2, 403)

    def test_remote_peer_rejected_even_with_localhost_host_header(self) -> None:
        handler_cls = server.persistent_handler(self.root)
        handler = handler_cls.__new__(handler_cls)
        handler.command = "GET"
        handler.path = "/api/powerset/hillclimb-token"
        handler.client_address = ("203.0.113.42", 54321)
        handler.connection = object()  # type: ignore[assignment]
        handler.headers = {"Host": "localhost:8765"}  # type: ignore[assignment]
        captured: list[tuple[dict, int]] = []
        handler._json = lambda payload, status=200: captured.append((payload, int(status)))  # type: ignore[method-assign]
        with patch.object(account, "read", return_value={"signed_in": True, "email": "arthur@powerset.co"}), \
                patch.object(hillclimb, "bearer_token", return_value="tok"):
            handler.do_GET()
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0][1], 403)
        self.assertIn("loopback peer", str(captured[0][0].get("error", "")))

    def test_arthur_receives_token_on_same_origin_loopback(self) -> None:
        with patch.object(account, "read", return_value={"signed_in": True, "email": "Arthur@Powerset.co"}), \
                patch.object(hillclimb, "bearer_token", return_value="fake-auth0-jwt") as mocked:
            code, payload = self._get(
                "/api/powerset/hillclimb-token",
                headers={
                    "Origin": f"http://127.0.0.1:{self.port}",
                    "Sec-Fetch-Site": "same-origin",
                },
            )
        self.assertEqual(code, 200)
        self.assertEqual(payload, {"access_token": "fake-auth0-jwt", "email": "Arthur@Powerset.co"})
        mocked.assert_called_once_with(self.root / ".env")


if __name__ == "__main__":
    unittest.main()
