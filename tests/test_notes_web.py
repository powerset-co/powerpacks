"""Regression tests for local-first SQLite entity notes, cloud mirror/relay, and AppRoutes /api/notes."""

from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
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

    def test_local_scope_crud_persists_to_sqlite_without_calling_powerset_api(self) -> None:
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
            self.assertEqual(note["sync_state"], "local")

            db_path = self.root / notes.LOCAL_NOTES_DB_PATH
            self.assertTrue(db_path.is_file())
            with contextlib.closing(sqlite3.connect(str(db_path))) as conn:
                count = conn.execute("SELECT COUNT(*) FROM entity_notes").fetchone()[0]
                self.assertEqual(count, 1)

            # Entity isolation: only matching (entity_type, entity_id) returns the note.
            listed = notes.list_notes("company", "stripe", scope="local", root=self.root)
            self.assertEqual([row["id"] for row in listed["notes"]], [note["id"]])
            self.assertEqual(listed["sync_status"], "local")
            self.assertEqual(listed["pending_sync_count"], 0)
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

    def test_legacy_json_store_auto_migrates_once_into_sqlite(self) -> None:
        legacy_path = self.root / notes.LEGACY_NOTES_JSON_PATH
        legacy_path.parent.mkdir(parents=True, exist_ok=True)
        legacy_payload = {
            "version": 1,
            "notes": [
                {
                    "id": "local:legacy-1",
                    "entity_type": "company",
                    "entity_id": "stripe",
                    "body": "Legacy note from JSON",
                    "author_id": "auth0|me",
                    "author_name": "Arthur",
                    "created_at": "2026-12-20T09:00:00Z",
                    "updated_at": "2026-12-20T09:00:00Z",
                }
            ],
        }
        legacy_path.write_text(json.dumps(legacy_payload), encoding="utf-8")

        listed = notes.list_notes("company", "stripe", scope="local", root=self.root)
        self.assertEqual([n["id"] for n in listed["notes"]], ["local:legacy-1"])
        self.assertEqual(listed["notes"][0]["body"], "Legacy note from JSON")
        self.assertTrue((self.root / notes.LOCAL_NOTES_DB_PATH).is_file())
        # Legacy JSON file is preserved untouched as a read-only backup.
        self.assertTrue(legacy_path.is_file())

        # Deleting the migrated note in SQLite does not re-import it on subsequent reads.
        notes.delete_note("local:legacy-1", scope="local", root=self.root)
        self.assertEqual(notes.list_notes("company", "stripe", scope="local", root=self.root)["notes"], [])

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

    def test_malformed_legacy_json_fails_loudly_and_leaves_disk_untouched(self) -> None:
        legacy_path = self.root / notes.LEGACY_NOTES_JSON_PATH
        legacy_path.parent.mkdir(parents=True, exist_ok=True)
        for bad_contents in (
            '{"version": 1, "notes": [truncated',
            '{"version": 1, "notes": "not-a-list"}',
            '{"version": 1, "notes": [{"body": "missing-id"}]}',
        ):
            with self.subTest(bad_contents=bad_contents):
                legacy_path.write_text(bad_contents, encoding="utf-8")
                with self.assertRaises(notes.LocalNotesStoreError):
                    notes.list_notes("company", "stripe", scope="local", root=self.root)
                with self.assertRaises(notes.LocalNotesStoreError):
                    notes.create_note("company", "stripe", "New note", scope="local", root=self.root)
                self.assertEqual(legacy_path.read_text(encoding="utf-8"), bad_contents)
                self.assertFalse((self.root / notes.LOCAL_NOTES_DB_PATH).exists())

    def test_corrupt_sqlite_store_fails_loudly_and_preserves_file(self) -> None:
        db_path = self.root / notes.LOCAL_NOTES_DB_PATH
        db_path.parent.mkdir(parents=True, exist_ok=True)
        corrupt = b"not a valid sqlite database file"
        db_path.write_bytes(corrupt)

        with self.assertRaises(notes.LocalNotesStoreError):
            notes.list_notes("company", "stripe", scope="local", root=self.root)
        with self.assertRaises(notes.LocalNotesStoreError):
            notes.create_note("company", "stripe", "Must not overwrite", scope="local", root=self.root)
        self.assertEqual(db_path.read_bytes(), corrupt)


class SetNotesMirrorServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)
        patch("packs.shared.web.notes._local_author", return_value=("auth0|me", "Arthur", "arthur@powerset.co")).start()
        patch("packs.shared.web.notes._current_subject", return_value="auth0|me").start()
        self.addCleanup(patch.stopall)

    def test_set_scope_writes_local_sqlite_first_then_mirrors_to_cloud_relay(self) -> None:
        def fake_call(env_path, path, body=None, method=None, timeout=None):
            self.assertEqual(path, "/v2/sets/set-123/notes")
            self.assertEqual(method, "POST")
            # Local SQLite must already contain the note BEFORE the cloud relay call returns.
            with contextlib.closing(sqlite3.connect(str(self.root / notes.LOCAL_NOTES_DB_PATH))) as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute("SELECT * FROM entity_notes WHERE id = ?", (body["id"],)).fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row["sync_state"], "pending_upsert")
            return {
                "note": {
                    "id": body["id"],
                    "entity_type": "company",
                    "entity_id": "stripe",
                    "body": body["body"],
                    "author_id": "auth0|me",
                    "author_name": "Arthur Chen",
                    "author_email": "arthur@powerset.co",
                    "can_edit": True,
                    "created_at": body["created_at"],
                    "updated_at": body["updated_at"],
                }
            }

        with patch("packs.shared.powerset_api.call", side_effect=fake_call) as api_call:
            result = notes.create_note("company", "stripe", "Shared team diligence", scope="set-123", root=self.root)

        self.assertEqual(api_call.call_count, 1)
        note = result["note"]
        self.assertEqual(note["visibility"], "set")
        self.assertFalse(note["local_only"])
        self.assertEqual(note["scope"], "set-123")
        self.assertEqual(note["set_id"], "set-123")
        self.assertEqual(note["author_name"], "Arthur Chen")
        self.assertEqual(note["sync_state"], "synced")
        self.assertTrue(note["can_edit"])

    def test_set_scope_with_local_only_true_never_calls_cloud_relay(self) -> None:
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
        self.assertEqual(result["note"]["sync_state"], "local")
        self.assertTrue((self.root / notes.LOCAL_NOTES_DB_PATH).is_file())

    def test_offline_and_undeployed_relay_resilience_then_automatic_flush_on_reconnect(self) -> None:
        # 1. Create set note while cloud relay is not deployed (HTTP 404): succeeds locally!
        with patch("packs.shared.powerset_api.call", side_effect=_http_error(404, b'{"detail":"Not Found"}')):
            created = notes.create_note(
                "company",
                "stripe",
                "Written offline before relay deploy",
                scope="set-123",
                root=self.root,
            )["note"]
        self.assertEqual(created["sync_state"], "pending_upsert")
        self.assertIn("404", created["sync_error"] or "")

        # 2. Edit the still-pending note while network is down (OSError): succeeds locally!
        with patch("packs.shared.powerset_api.call", side_effect=OSError("connection refused")):
            edited = notes.update_note(
                created["id"],
                "Edited while offline",
                scope="set-123",
                local_only=False,
                root=self.root,
            )["note"]
        self.assertEqual(edited["body"], "Edited while offline")
        self.assertEqual(edited["sync_state"], "pending_upsert")

        # 3. List while signed out (SystemExit): still returns the local SQLite note!
        with patch("packs.shared.powerset_api.call", side_effect=SystemExit(1)):
            offline_list = notes.list_notes("company", "stripe", scope="set-123", root=self.root)
        self.assertEqual(offline_list["sync_status"], "offline")
        self.assertEqual(offline_list["pending_sync_count"], 1)
        self.assertEqual([n["body"] for n in offline_list["notes"]], ["Edited while offline"])

        # 4. Cloud relay comes back online: list_notes flushes pending_upsert via POST and pulls teammate notes!
        relay_calls: list[tuple[str | None, str, dict | None]] = []

        def online_relay(env_path, path, body=None, method=None, timeout=None):
            relay_calls.append((method, path, body))
            if method == "POST":
                return {
                    "note": {
                        "id": body["id"],
                        "entity_type": body["entity_type"],
                        "entity_id": body["entity_id"],
                        "body": body["body"],
                        "author_id": "auth0|me",
                        "author_name": "Arthur",
                        "can_edit": True,
                        "created_at": body["created_at"],
                        "updated_at": body["updated_at"],
                    }
                }
            # GET pull returns our flushed note + teammate note
            return {
                "notes": [
                    {
                        "id": created["id"],
                        "entity_type": "company",
                        "entity_id": "stripe",
                        "body": "Edited while offline",
                        "author_id": "auth0|me",
                        "author_name": "Arthur",
                        "can_edit": True,
                        "created_at": created["created_at"],
                        "updated_at": edited["updated_at"],
                    },
                    {
                        "id": "teammate-note-1",
                        "entity_type": "company",
                        "entity_id": "stripe",
                        "body": "Jake's diligence note",
                        "author_id": "auth0|jake",
                        "author_name": "Jake",
                        "can_edit": False,
                        "created_at": "2026-12-29T08:00:00Z",
                        "updated_at": "2026-12-29T08:00:00Z",
                    },
                ],
                "deleted_ids": [],
            }

        with patch("packs.shared.powerset_api.call", side_effect=online_relay):
            synced_list = notes.list_notes("company", "stripe", scope="set-123", root=self.root)

        self.assertEqual([c[0] for c in relay_calls], ["POST", None])
        self.assertEqual(synced_list["sync_status"], "synced")
        self.assertEqual(synced_list["pending_sync_count"], 0)
        self.assertEqual([n["id"] for n in synced_list["notes"]], [created["id"], "teammate-note-1"])
        self.assertEqual([n["sync_state"] for n in synced_list["notes"]], ["synced", "synced"])
        self.assertEqual([n["can_edit"] for n in synced_list["notes"]], [True, False])

        # 5. Editing or deleting a teammate's note is rejected locally with PermissionError (no cloud call).
        with patch("packs.shared.powerset_api.call", side_effect=AssertionError("must not call cloud API")):
            with self.assertRaises(PermissionError):
                notes.update_note("teammate-note-1", "Unauthorized edit", scope="set-123", root=self.root)
            with self.assertRaises(PermissionError):
                notes.delete_note("teammate-note-1", scope="set-123", root=self.root)

        # 6. Deleting our synced note while offline hides it locally with pending_delete, then flushes on reconnect.
        with patch("packs.shared.powerset_api.call", side_effect=OSError("offline")):
            deleted = notes.delete_note(created["id"], scope="set-123", root=self.root)
        self.assertEqual(deleted["sync_state"], "pending_delete")

        with patch("packs.shared.powerset_api.call", side_effect=OSError("offline")):
            while_offline = notes.list_notes("company", "stripe", scope="set-123", root=self.root)
        self.assertEqual([n["id"] for n in while_offline["notes"]], ["teammate-note-1"])
        self.assertEqual(while_offline["pending_sync_count"], 1)

        delete_flush_calls: list[tuple[str | None, str]] = []

        def online_after_delete(env_path, path, body=None, method=None, timeout=None):
            delete_flush_calls.append((method, path))
            if method == "DELETE":
                return {"ok": True, "deleted": True, "id": created["id"]}
            # Teammate also deleted their note remotely (returned as tombstone in deleted_ids)
            return {"notes": [], "deleted_ids": [created["id"], "teammate-note-1"]}

        with patch("packs.shared.powerset_api.call", side_effect=online_after_delete):
            final_list = notes.list_notes("company", "stripe", scope="set-123", root=self.root)

        self.assertEqual(delete_flush_calls[0], ("DELETE", f"/v2/sets/set-123/notes/{created['id']}"))
        self.assertEqual(final_list["notes"], [])
        self.assertEqual(final_list["sync_status"], "synced")
        self.assertEqual(final_list["pending_sync_count"], 0)

    def test_deleting_unsynced_set_note_removes_it_locally_without_calling_cloud(self) -> None:
        with patch("packs.shared.powerset_api.call", side_effect=OSError("offline")):
            created = notes.create_note("person", "p-1", "Draft never synced", scope="set-123", root=self.root)["note"]

        with patch("packs.shared.powerset_api.call", side_effect=AssertionError("must not call cloud API")) as api_call:
            res = notes.delete_note(created["id"], scope="set-123", root=self.root)
        self.assertTrue(res["deleted"])
        self.assertEqual(api_call.call_count, 0)

    def test_forbidden_403_from_cloud_rolls_back_local_mutation(self) -> None:
        with patch("packs.shared.powerset_api.call", side_effect=_http_error(403, b'{"detail":"Not a member of this set"}')):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                notes.create_note("company", "stripe", "Blocked note", scope="set-private", root=self.root)
        self.assertEqual(ctx.exception.code, 403)
        # Rolled back so the rejected note does not linger in SQLite.
        with contextlib.closing(sqlite3.connect(str(self.root / notes.LOCAL_NOTES_DB_PATH))) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM entity_notes").fetchone()[0], 0)

    def test_remote_update_and_delete_for_already_synced_note_use_patch_and_delete(self) -> None:
        with patch(
            "packs.shared.powerset_api.call",
            side_effect=lambda env, path, body=None, method=None, timeout=None: {
                "note": {
                    "id": body["id"],
                    "entity_type": "person",
                    "entity_id": "p-42",
                    "body": body["body"],
                    "author_id": "auth0|me",
                    "can_edit": True,
                    "created_at": body["created_at"],
                    "updated_at": body["updated_at"],
                }
            },
        ):
            created = notes.create_note("person", "p-42", "Initial set note", scope="set/a", root=self.root)["note"]

        with patch(
            "packs.shared.powerset_api.call",
            return_value={"note": {"id": created["id"], "body": "Edited set note", "updated_at": "2026-12-30T15:00:00Z"}},
        ) as api_call:
            updated = notes.update_note(created["id"], "Edited set note", scope="set/a", local_only=False, root=self.root)["note"]
        self.assertEqual(api_call.call_args.kwargs["method"], "PATCH")
        self.assertEqual(api_call.call_args.args[1], f"/v2/sets/set%2Fa/notes/{created['id']}")
        self.assertEqual(updated["body"], "Edited set note")
        self.assertEqual(updated["sync_state"], "synced")

        with patch("packs.shared.powerset_api.call", return_value={"ok": True}) as api_call:
            deleted = notes.delete_note(created["id"], scope="set/a", local_only=False, root=self.root)
        self.assertEqual(api_call.call_args.kwargs["method"], "DELETE")
        self.assertEqual(api_call.call_args.args[1], f"/v2/sets/set%2Fa/notes/{created['id']}")
        self.assertTrue(deleted["deleted"])

    def test_toggle_existing_note_between_local_only_and_workspace_including_offline_demote(self) -> None:
        # 1. Create a local-only note while viewing a workspace (never calls cloud).
        with patch("packs.shared.powerset_api.call", side_effect=AssertionError("must not call cloud API")):
            local_note = notes.create_note(
                "person",
                "p-toggle",
                "Private draft",
                scope="ws-1",
                local_only=True,
                root=self.root,
            )["note"]
        self.assertTrue(local_note["local_only"])

        # 2. Promote Local only -> Workspace (syncs to cloud via POST upsert with same ID).
        with patch(
            "packs.shared.powerset_api.call",
            side_effect=lambda env, path, body=None, method=None, timeout=None: {
                "note": {
                    "id": body["id"],
                    "entity_type": "person",
                    "entity_id": "p-toggle",
                    "body": body["body"],
                    "author_id": "auth0|me",
                    "author_name": "Arthur",
                    "can_edit": True,
                    "created_at": body["created_at"],
                    "updated_at": body["updated_at"],
                }
            },
        ) as api_call:
            promoted = notes.update_note(
                local_note["id"],
                "Shared with workspace",
                scope="ws-1",
                local_only=False,
                root=self.root,
            )["note"]
        self.assertEqual(api_call.call_args.kwargs["method"], "POST")
        self.assertEqual(api_call.call_args.args[1], "/v2/sets/ws-1/notes")
        self.assertFalse(promoted["local_only"])
        self.assertEqual(promoted["visibility"], "set")
        self.assertEqual(promoted["set_id"], "ws-1")
        self.assertEqual(promoted["sync_state"], "synced")

        # 3. Demote Workspace -> Local only while OFFLINE (keeps locally, queues cloud delete).
        with patch("packs.shared.powerset_api.call", side_effect=OSError("offline")):
            demoted = notes.update_note(
                local_note["id"],
                scope="ws-1",
                local_only=True,
                root=self.root,
            )["note"]
        self.assertTrue(demoted["local_only"])
        self.assertEqual(demoted["visibility"], "local")
        self.assertEqual(demoted["body"], "Shared with workspace")
        self.assertEqual(demoted["sync_state"], "local")

        # 4. When cloud comes back online, list_notes flushes the queued cloud delete and keeps the local note.
        calls: list[tuple[str | None, str]] = []

        def online_after_demote(env, path, body=None, method=None, timeout=None):
            calls.append((method, path))
            if method == "DELETE":
                return {"ok": True, "deleted": True, "id": local_note["id"]}
            return {"notes": [], "deleted_ids": [local_note["id"]]}

        with patch("packs.shared.powerset_api.call", side_effect=online_after_demote):
            listed = notes.list_notes("person", "p-toggle", scope="ws-1", root=self.root)
        self.assertEqual(calls[0], ("DELETE", f"/v2/sets/ws-1/notes/{urllib.parse.quote(local_note['id'], safe='')}"))
        self.assertEqual(listed["sync_status"], "synced")
        self.assertEqual(listed["pending_sync_count"], 0)
        self.assertEqual(len(listed["notes"]), 1)
        self.assertTrue(listed["notes"][0]["local_only"])

    def test_search_run_set_id_extraction_for_result_drawer(self) -> None:
        from packs.search.primitives.deep_search.results_web.model import run_set_id

        results_root = self.root / ".powerpacks" / "results"
        ws_ledger = self.root / ".powerpacks" / "search" / "ws-run" / "pipeline.ledger.json"
        ws_ledger.parent.mkdir(parents=True, exist_ok=True)
        ws_ledger.write_text(
            json.dumps(
                {
                    "steps": {
                        "execute_role_search": {
                            "command": "python3 cloud_search.py --set-id 2663f70d-2ab7-4371-b871-2cedab5b582f --rerank"
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        local_ledger = self.root / ".powerpacks" / "search" / "local-run" / "pipeline.ledger.json"
        local_ledger.parent.mkdir(parents=True, exist_ok=True)
        local_ledger.write_text(json.dumps({"mode": "local_duckdb", "steps": {}}), encoding="utf-8")

        self.assertEqual(run_set_id(results_root, "ws-run"), "2663f70d-2ab7-4371-b871-2cedab5b582f")
        self.assertIsNone(run_set_id(results_root, "local-run"))
        self.assertIsNone(run_set_id(results_root, "missing-run"))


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

    def test_http_offline_fallback_and_error_status_mapping(self) -> None:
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

        # Offline / signed-out / undeployed cloud relay still succeeds locally (HTTP 200 with sync_status='offline')
        with patch("packs.shared.powerset_api.call", side_effect=OSError("connection refused")):
            status, created = _call_route(
                "/api/notes",
                {"entity_type": "company", "entity_id": "c-1", "body": "Saved offline", "scope": "set-1", "local_only": False},
            )
            self.assertEqual(status, HTTPStatus.OK)
            self.assertEqual(created["note"]["sync_state"], "pending_upsert")

            status, listed = _call_route("/api/notes?entity_type=company&entity_id=c-1&scope=set-1")
            self.assertEqual(status, HTTPStatus.OK)
            self.assertEqual(listed["sync_status"], "offline")
            self.assertEqual([n["body"] for n in listed["notes"]], ["Saved offline"])

        # Local PermissionError maps to 403 Forbidden (never swallowed as 502 OSError)
        with patch("packs.shared.web.notes.update_note", side_effect=PermissionError("Only the note author can edit this note.")):
            status, body = _call_route(
                "/api/notes/update",
                {"id": "n-1", "body": "Nope", "scope": "set-1"},
            )
        self.assertEqual(status, HTTPStatus.FORBIDDEN)
        self.assertEqual(body, {"error": "Only the note author can edit this note."})

        # Upstream 403 HTTPError preserves status code and normalizes FastAPI `detail` to `error`
        with patch("packs.shared.powerset_api.call", side_effect=_http_error(403, b'{"detail":"Not a member of this set"}')):
            status, body = _call_route(
                "/api/notes",
                {"entity_type": "company", "entity_id": "c-1", "body": "Hi", "scope": "set-1", "local_only": False},
            )
        self.assertEqual(status, HTTPStatus.FORBIDDEN)
        self.assertEqual(body, {"error": "Not a member of this set"})

        # 500 Internal Server Error when the SQLite store is corrupt, leaving disk untouched
        db_path = Path.cwd() / notes.LOCAL_NOTES_DB_PATH
        db_path.parent.mkdir(parents=True, exist_ok=True)
        db_path.write_bytes(b"corrupt-sqlite-bytes")
        status, body = _call_route(
            "/api/notes",
            {"entity_type": "company", "entity_id": "c-1", "body": "Do not clobber", "scope": "local"},
        )
        self.assertEqual(status, HTTPStatus.INTERNAL_SERVER_ERROR)
        self.assertIn("local notes store", body["error"].lower())
        self.assertEqual(db_path.read_bytes(), b"corrupt-sqlite-bytes")


if __name__ == "__main__":
    unittest.main()
