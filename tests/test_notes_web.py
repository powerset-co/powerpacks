"""Regression tests for entity notes storage, Powerset API routing, and AppRoutes /api/notes endpoints."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
import urllib.error
import urllib.parse
from http import HTTPStatus
from pathlib import Path
from unittest.mock import MagicMock, patch

from packs.shared.web import notes
from packs.shared.web.app import AppRoutes


def _call_route(path: str, body: object | None = None, *, raw_body: bytes | None = None) -> tuple[HTTPStatus, dict]:
    handler = MagicMock()
    if raw_body is not None:
        payload = raw_body
    elif body is not None:
        payload = json.dumps(body).encode("utf-8")
    else:
        payload = b""
    handler.rfile = io.BytesIO(payload)
    handler.headers = {"Content-Length": str(len(payload))}
    route = AppRoutes().get if (body is None and raw_body is None) else AppRoutes().post
    handled = route(handler, urllib.parse.urlparse(path))
    if not handled:
        raise AssertionError(f"Route did not handle {path}")
    raw = handler.wfile.write.call_args.args[0]
    status = handler.send_response.call_args.args[0]
    return status, json.loads(raw)


def _http_error(code: int, body: bytes, url: str = "https://api.powerset.dev/v2/sets/s1/notes") -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, code, f"HTTP {code}", {}, io.BytesIO(body))


class LocalNotesServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)
        patch("packs.shared.web.notes._local_author", return_value=("auth0|me", "Arthur", "arthur@powerset.co")).start()
        self.addCleanup(patch.stopall)

    def test_local_scope_crud_persists_atomically_without_calling_powerset_api(self) -> None:
        with patch("packs.shared.powerset_api.call", side_effect=AssertionError("must not call cloud API")) as api_call:
            created = notes.create_note("company", "stripe", "  Strong warm intro via Jane  ", scope="local", root=self.root)
            note = created["note"]
            self.assertTrue(note["id"].startswith("local:"))
            self.assertEqual(note["entity_type"], "company")
            self.assertEqual(note["entity_id"], "stripe")
            self.assertEqual(note["body"], "Strong warm intro via Jane")
            self.assertEqual(note["visibility"], "local")
            self.assertTrue(note["local_only"])
            self.assertEqual(note["scope"], "local")
            self.assertIsNone(note["set_id"])
            self.assertEqual(note["author_name"], "Arthur")
            self.assertTrue(note["can_edit"])

            store_path = self.root / notes.LOCAL_NOTES_PATH
            self.assertTrue(store_path.is_file())
            stored = json.loads(store_path.read_text(encoding="utf-8"))
            self.assertEqual(stored["version"], 1)
            self.assertEqual(len(stored["notes"]), 1)
            self.assertEqual(stored["notes"][0]["id"], note["id"])
            tmp_files = [p for p in store_path.parent.iterdir() if p.name.endswith(".tmp")]
            self.assertEqual(tmp_files, [])

            # Entity isolation: only matching (entity_type, entity_id) returns the note.
            listed = notes.list_notes("company", "stripe", scope="local", root=self.root)
            self.assertEqual([row["id"] for row in listed["notes"]], [note["id"]])
            self.assertEqual(notes.list_notes("company", "other", scope="local", root=self.root)["notes"], [])
            self.assertEqual(notes.list_notes("person", "stripe", scope="local", root=self.root)["notes"], [])

            updated = notes.update_note(note["id"], "Updated intro context", scope="local", root=self.root)["note"]
            self.assertEqual(updated["body"], "Updated intro context")
            self.assertGreaterEqual(updated["updated_at"], note["created_at"])

            deleted = notes.delete_note(note["id"], scope="local", root=self.root)
            self.assertEqual(deleted, {"ok": True, "deleted": True, "id": note["id"]})
            self.assertEqual(notes.list_notes("company", "stripe", scope="local", root=self.root)["notes"], [])

            with self.assertRaises(KeyError):
                notes.update_note(note["id"], "Ghost edit", scope="local", root=self.root)
            with self.assertRaises(KeyError):
                notes.delete_note(note["id"], scope="local", root=self.root)

            self.assertEqual(api_call.call_count, 0)

    def test_local_scope_forces_local_storage_even_when_local_only_is_false(self) -> None:
        with patch("packs.shared.powerset_api.call", side_effect=AssertionError("must not call cloud API")) as api_call:
            created = notes.create_note(
                "person",
                "person-1",
                "Met at YC demo day",
                scope="local",
                local_only=False,
                root=self.root,
            )
            self.assertEqual(api_call.call_count, 0)
            self.assertTrue(created["note"]["local_only"])
            self.assertEqual(created["note"]["visibility"], "local")
            self.assertEqual(len(notes.list_notes("person", "person-1", scope="local", root=self.root)["notes"]), 1)

    def test_validation_rejects_invalid_inputs(self) -> None:
        with self.assertRaises(ValueError):
            notes.create_note("org", "c1", "hello", scope="local", root=self.root)
        with self.assertRaises(ValueError):
            notes.create_note("company", "   ", "hello", scope="local", root=self.root)
        with self.assertRaises(ValueError):
            notes.create_note("company", "c1", "   ", scope="local", root=self.root)
        with self.assertRaises(ValueError):
            notes.create_note("company", "c1", "x" * (notes.MAX_NOTE_BODY_LENGTH + 1), scope="local", root=self.root)
        with self.assertRaises(ValueError):
            notes.create_note("company", "c1", "hello", scope="set-1", local_only="yes", root=self.root)  # type: ignore[arg-type]

    def test_malformed_or_invalid_local_store_fails_loudly_and_preserves_file(self) -> None:
        store_path = self.root / notes.LOCAL_NOTES_PATH
        store_path.parent.mkdir(parents=True, exist_ok=True)
        for bad_contents in (
            '{"version": 1, "notes": [truncated',
            '{"version": 1, "notes": "not-a-list"}',
            '{"version": 1, "notes": [{"body": "missing-id"}]}',
        ):
            with self.subTest(bad_contents=bad_contents):
                store_path.write_text(bad_contents, encoding="utf-8")
                with self.assertRaises(notes.LocalNotesStoreError):
                    notes.list_notes("company", "stripe", scope="local", root=self.root)
                with self.assertRaises(notes.LocalNotesStoreError):
                    notes.create_note("company", "stripe", "New note", scope="local", root=self.root)
                with self.assertRaises(notes.LocalNotesStoreError):
                    notes.update_note("local:1", "Edited", scope="local", root=self.root)
                with self.assertRaises(notes.LocalNotesStoreError):
                    notes.delete_note("local:1", scope="local", root=self.root)
                self.assertEqual(store_path.read_text(encoding="utf-8"), bad_contents)

    def test_unreadable_local_store_fails_loudly_and_preserves_file(self) -> None:
        store_path = self.root / notes.LOCAL_NOTES_PATH
        store_path.parent.mkdir(parents=True, exist_ok=True)
        original = json.dumps({"version": 1, "notes": [{"id": "local:keep", "entity_type": "company", "entity_id": "stripe", "body": "Keep me"}]})
        store_path.write_text(original, encoding="utf-8")

        with patch.object(Path, "read_text", side_effect=PermissionError("permission denied")):
            with self.assertRaises(notes.LocalNotesStoreError):
                notes.list_notes("company", "stripe", scope="local", root=self.root)
            with self.assertRaises(notes.LocalNotesStoreError):
                notes.create_note("company", "stripe", "Must not overwrite", scope="local", root=self.root)

        self.assertEqual(store_path.read_text(encoding="utf-8"), original)


class SetNotesServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)
        patch("packs.shared.web.notes._local_author", return_value=("auth0|me", "Arthur", "arthur@powerset.co")).start()
        patch("packs.shared.web.notes._current_subject", return_value="auth0|me").start()
        self.addCleanup(patch.stopall)

    def test_set_scope_defaults_to_set_visible_and_proxies_create_to_powerset_api(self) -> None:
        remote_reply = {
            "note": {
                "id": "note-remote-1",
                "entity_type": "company",
                "entity_id": "stripe",
                "body": "Shared team diligence",
                "author_id": "auth0|me",
                "author_name": "Arthur",
                "created_at": "2026-12-29T12:00:00Z",
                "updated_at": "2026-12-29T12:00:00Z",
            }
        }
        with patch("packs.shared.powerset_api.call", return_value=remote_reply) as api_call:
            result = notes.create_note("company", "stripe", "Shared team diligence", scope="set-123", root=self.root)

        api_call.assert_called_once_with(
            self.root.resolve() / ".env",
            "/v2/sets/set-123/notes",
            {
                "entity_type": "company",
                "entity_id": "stripe",
                "body": "Shared team diligence",
                "visibility": "set",
            },
            method="POST",
            timeout=30,
        )
        note = result["note"]
        self.assertEqual(note["id"], "note-remote-1")
        self.assertEqual(note["visibility"], "set")
        self.assertFalse(note["local_only"])
        self.assertEqual(note["scope"], "set-123")
        self.assertEqual(note["set_id"], "set-123")
        self.assertTrue(note["can_edit"])
        self.assertFalse((self.root / notes.LOCAL_NOTES_PATH).exists())

    def test_set_scope_with_local_only_true_skips_powerset_api(self) -> None:
        with patch("packs.shared.powerset_api.call", side_effect=AssertionError("must not call cloud API")) as api_call:
            result = notes.create_note(
                "company",
                "stripe",
                "Private comp note",
                scope="set-123",
                local_only=True,
                root=self.root,
            )

        self.assertEqual(api_call.call_count, 0)
        self.assertTrue(result["note"]["local_only"])
        self.assertEqual(result["note"]["visibility"], "local")
        self.assertTrue((self.root / notes.LOCAL_NOTES_PATH).is_file())

    def test_list_notes_in_set_scope_merges_remote_and_local_newest_first(self) -> None:
        with patch("packs.shared.web.notes._now_iso", return_value="2026-12-29T10:00:00Z"):
            local_created = notes.create_note(
                "company",
                "stripe",
                "Local scratchpad",
                scope="set-123",
                local_only=True,
                root=self.root,
            )["note"]

        remote_payload = {
            "notes": [
                {
                    "id": "remote-old",
                    "entity_type": "company",
                    "entity_id": "stripe",
                    "body": "Earlier teammate note",
                    "author_id": "auth0|teammate",
                    "author_name": "Jake",
                    "created_at": "2026-12-29T09:00:00Z",
                    "updated_at": "2026-12-29T09:00:00Z",
                },
                {
                    "id": "remote-new",
                    "entity_type": "company",
                    "entity_id": "stripe",
                    "body": "Latest set note",
                    "author_id": "auth0|me",
                    "author_name": "Arthur",
                    "created_at": "2026-12-29T11:00:00Z",
                    "updated_at": "2026-12-29T11:00:00Z",
                },
            ]
        }
        with patch("packs.shared.powerset_api.call", return_value=remote_payload) as api_call:
            listed = notes.list_notes("company", "stripe", scope="set-123", root=self.root)

        api_call.assert_called_once_with(
            self.root.resolve() / ".env",
            "/v2/sets/set-123/notes?entity_type=company&entity_id=stripe",
            timeout=30,
        )
        rows = listed["notes"]
        self.assertEqual([row["id"] for row in rows], ["remote-new", local_created["id"], "remote-old"])
        self.assertEqual([row["visibility"] for row in rows], ["set", "local", "set"])
        self.assertEqual([row["can_edit"] for row in rows], [True, True, False])

    def test_update_and_delete_route_between_remote_and_local_in_set_scope(self) -> None:
        local_note = notes.create_note(
            "person",
            "p-42",
            "Local initial",
            scope="set-123",
            local_only=True,
            root=self.root,
        )["note"]

        # Updating and deleting a local note in set scope never calls Powerset API.
        with patch("packs.shared.powerset_api.call", side_effect=AssertionError("must not call cloud API")) as api_call:
            updated_local = notes.update_note(local_note["id"], "Local revised", scope="set-123", local_only=True, root=self.root)["note"]
            self.assertEqual(updated_local["body"], "Local revised")
            # Even with local_only omitted, an existing local id resolves locally.
            deleted_local = notes.delete_note(local_note["id"], scope="set-123", root=self.root)
            self.assertTrue(deleted_local["deleted"])
            self.assertEqual(api_call.call_count, 0)

        # Remote update uses PATCH and URL-quotes set_id and note_id.
        with patch(
            "packs.shared.powerset_api.call",
            return_value={"id": "n/1", "body": "Edited remote", "created_at": "2026-12-29T10:00:00Z", "updated_at": "2026-12-29T11:00:00Z"},
        ) as api_call:
            updated_remote = notes.update_note("n/1", "Edited remote", scope="set/a", local_only=False, root=self.root)["note"]
        api_call.assert_called_once_with(
            self.root.resolve() / ".env",
            "/v2/sets/set%2Fa/notes/n%2F1",
            {"body": "Edited remote"},
            method="PATCH",
            timeout=30,
        )
        self.assertEqual(updated_remote["body"], "Edited remote")
        self.assertFalse(updated_remote["local_only"])

        # Remote delete uses DELETE.
        with patch("packs.shared.powerset_api.call", return_value={}) as api_call:
            deleted_remote = notes.delete_note("n/1", scope="set/a", local_only=False, root=self.root)
        api_call.assert_called_once_with(
            self.root.resolve() / ".env",
            "/v2/sets/set%2Fa/notes/n%2F1",
            method="DELETE",
            timeout=30,
        )
        self.assertEqual(deleted_remote, {"ok": True, "deleted": True, "id": "n/1"})


class AppRoutesNotesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.prev_cwd = os.getcwd()
        os.chdir(self.tempdir.name)
        self.addCleanup(os.chdir, self.prev_cwd)
        patch("packs.shared.web.notes._local_author", return_value=("auth0|me", "Arthur", "arthur@powerset.co")).start()
        self.addCleanup(patch.stopall)

    def test_http_crud_roundtrip_via_app_routes(self) -> None:
        status, created = _call_route(
            "/api/notes",
            {"entity_type": "person", "entity_id": "p-1", "body": "Initial note", "scope": "local"},
        )
        self.assertEqual(status, HTTPStatus.OK)
        note_id = created["note"]["id"]

        status, listed = _call_route("/api/notes?entity_type=person&entity_id=p-1&scope=local")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual([n["body"] for n in listed["notes"]], ["Initial note"])

        status, updated = _call_route(
            "/api/notes/update",
            {"note_id": note_id, "body": "Edited note", "scope": "local", "local_only": True},
        )
        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual(updated["note"]["body"], "Edited note")

        status, deleted = _call_route(
            "/api/notes/delete",
            {"id": note_id, "scope": "local", "local_only": True},
        )
        self.assertEqual(status, HTTPStatus.OK)
        self.assertTrue(deleted["ok"])

        status, after = _call_route("/api/notes?entity_type=person&entity_id=p-1&scope=local")
        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual(after["notes"], [])

    def test_http_error_status_mapping(self) -> None:
        # 400 Bad Request on invalid JSON or validation failure
        status, body = _call_route("/api/notes", raw_body=b"{not-json")
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)
        self.assertIn("error", body)

        status, body = _call_route("/api/notes?entity_type=invalid&entity_id=p-1&scope=local")
        self.assertEqual(status, HTTPStatus.BAD_REQUEST)
        self.assertIn("entity_type", body["error"])

        # 404 Not Found on missing local note
        status, body = _call_route("/api/notes/delete", {"id": "local:missing", "scope": "local"})
        self.assertEqual(status, HTTPStatus.NOT_FOUND)
        self.assertIn("Note not found", body["error"])

        # 401 Unauthorized when signed out (SystemExit)
        with patch("packs.shared.powerset_api.call", side_effect=SystemExit(1)):
            status, body = _call_route("/api/notes?entity_type=company&entity_id=c-1&scope=set-1")
        self.assertEqual(status, HTTPStatus.UNAUTHORIZED)
        self.assertIn("Sign in", body["error"])

        # 502 Bad Gateway when Powerset API is unreachable (OSError)
        with patch("packs.shared.powerset_api.call", side_effect=OSError("connection refused")):
            status, body = _call_route("/api/notes?entity_type=company&entity_id=c-1&scope=set-1")
        self.assertEqual(status, HTTPStatus.BAD_GATEWAY)
        self.assertEqual(body, {"error": "Could not reach Powerset."})

        # 409 Conflict on FileNotFoundError
        with patch("packs.shared.web.notes.list_notes", side_effect=FileNotFoundError("Missing store")):
            status, body = _call_route("/api/notes?entity_type=company&entity_id=c-1&scope=local")
        self.assertEqual(status, HTTPStatus.CONFLICT)
        self.assertEqual(body, {"error": "Missing store"})

        # Upstream HTTPError preserves status code and normalizes FastAPI `detail` to `error`
        with patch("packs.shared.powerset_api.call", side_effect=_http_error(403, b'{"detail":"Not a member of this set"}')):
            status, body = _call_route(
                "/api/notes",
                {"entity_type": "company", "entity_id": "c-1", "body": "Hi", "scope": "set-1", "local_only": False},
            )
        self.assertEqual(status, HTTPStatus.FORBIDDEN)
        self.assertEqual(body, {"error": "Not a member of this set"})

        # 500 Internal Server Error when an existing local notes file is malformed, leaving disk untouched
        store_path = Path.cwd() / notes.LOCAL_NOTES_PATH
        store_path.parent.mkdir(parents=True, exist_ok=True)
        store_path.write_text("{corrupt-json", encoding="utf-8")
        status, body = _call_route(
            "/api/notes",
            {"entity_type": "company", "entity_id": "c-1", "body": "Do not clobber", "scope": "local"},
        )
        self.assertEqual(status, HTTPStatus.INTERNAL_SERVER_ERROR)
        self.assertIn("invalid JSON", body["error"])
        self.assertEqual(store_path.read_text(encoding="utf-8"), "{corrupt-json")


if __name__ == "__main__":
    unittest.main()
