"""Activity log persistence, compaction, scrubbing, and unified /api/feedback routing."""
from __future__ import annotations

import base64
import gzip
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http import HTTPStatus
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from packs.powerset.primitives.install import report
from packs.shared.web import activity, feedback
from packs.shared.web.server import persistent_handler


class ActivityStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())

    def test_append_dedupes_recent_and_compacts_past_cap(self) -> None:
        events = [
            activity.ActivityEvent(
                at=f"2026-12-21T00:{i // 60:02d}:{i % 60:02d}Z",
                kind=activity.ActivityKind.PAGE_VIEW,
                page=f"/people?i={i}",
                target="People",
            )
            for i in range(activity.COMPACT_AT + 15)
        ]
        # Append in batches of 100, including a duplicate of the last entry in batch 1.
        for start in range(0, len(events), 100):
            activity.append(self.root, events[start : start + 100])
        # Repeating the latest event is deduplicated.
        self.assertEqual(activity.append(self.root, [events[-1]]), 0)

        rows = activity.read(self.root)
        self.assertEqual(len(rows), activity.MAX_ENTRIES)
        self.assertEqual(rows[-1]["page"], f"/people?i={activity.COMPACT_AT + 14}")
        self.assertEqual(rows[0]["page"], f"/people?i={activity.COMPACT_AT + 15 - activity.MAX_ENTRIES}")

    def test_pack_artifact_gzips_and_scrubs_pii_for_error_reports(self) -> None:
        home = str(Path.home())
        activity.append(
            self.root,
            [
                activity.ActivityEvent(
                    at="2026-12-21T10:00:00Z",
                    kind=activity.ActivityKind.DRAWER_OPEN,
                    page="/people?person=p1&q=Jordan",
                    target="Jordan Bravo",
                    detail={
                        "drawer": "person",
                        "person_id": "p1",
                        "scope": "local",
                        "email": "casey@example.com",
                        "action": f"opened from {home}/file",
                    },
                )
            ],
        )
        raw_artifact, recent = activity.pack_artifact(self.root)
        assert raw_artifact is not None
        self.assertEqual(raw_artifact.name, "activity.jsonl")
        self.assertEqual(len(recent), 1)
        self.assertEqual(recent[0]["target"], "Jordan Bravo")

        scrubbed_artifact, scrubbed_recent = activity.pack_artifact(self.root, scrub_pii=True)
        assert scrubbed_artifact is not None
        decoded = gzip.decompress(base64.b64decode(scrubbed_artifact.data)).decode("utf-8")
        self.assertNotIn("Jordan Bravo", decoded)
        self.assertNotIn("casey@example.com", decoded)
        self.assertNotIn(home, decoded)
        self.assertEqual(scrubbed_recent[0]["page"], "/people")
        self.assertEqual(scrubbed_recent[0]["detail"], {"drawer": "person", "scope": "local", "action": "opened from ~/file"})

    def test_parse_batch_rejects_unknown_kind_and_non_object(self) -> None:
        with self.assertRaises(ValueError):
            activity.parse_batch(b'{"events":[{"kind":"mouse_move","page":"/people"}]}')
        with self.assertRaises(ValueError):
            activity.parse_batch(b'{"events":[{"kind":"page_view","page":""}]}')
        with self.assertRaises(ValueError):
            activity.parse_batch(b"[]")


class UnifiedFeedbackRouteTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        (self.root / ".release-please-manifest.json").write_text('{".": "3.85.0"}')
        self.credentials = self.root / "credentials.json"
        patch.dict("os.environ", {"POWERPACKS_CREDENTIALS_PATH": str(self.credentials)}).start()
        self.addCleanup(patch.stopall)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), persistent_handler(self.root))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def _post(self, path: str, payload: dict) -> tuple[int, dict]:
        request = urllib.request.Request(
            self.base + path,
            method="POST",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as error:
            return error.code, json.loads(error.read())

    def test_activity_route_and_unified_feedback_attach_gzipped_trail(self) -> None:
        status, reply = self._post(
            "/api/activity",
            {
                "events": [
                    {"at": "2026-12-21T10:00:00Z", "kind": "page_view", "page": "/companies", "target": "Companies"},
                    {
                        "at": "2026-12-21T10:00:04Z",
                        "kind": "drawer_open",
                        "page": "/companies",
                        "target": "Jordan Bravo",
                        "detail": {"drawer": "directory_person", "scope": "local"},
                    },
                ]
            },
        )
        self.assertEqual((status, reply), (HTTPStatus.OK, {"ok": True, "count": 2}))

        sender = patch.object(feedback, "SendFeedback").start()
        sender.return_value.run.return_value = {"status": "submitted", "feedback_id": "fb-42"}
        status, reply = self._post(
            "/api/feedback",
            {
                "comment": "Wrong company shown in drawer",
                "page": "/companies",
                "context": {
                    "kind": "directory_person",
                    "page": "/companies",
                    "url": "/companies",
                    "label": "Jordan Bravo",
                    "directory_person": {
                        "scope": "local",
                        "person_id": "p1",
                        "name": "Jordan Bravo",
                        "linkedin_url": "https://www.linkedin.com/in/jordan-bravo",
                    },
                },
                "activity": [
                    {
                        "at": "2026-12-21T10:00:07Z",
                        "kind": "link_open",
                        "page": "/companies",
                        "target": "https://www.linkedin.com/in/jordan-bravo",
                    }
                ],
            },
        )
        self.assertEqual((status, reply["feedback_id"]), (HTTPStatus.OK, "fb-42"))
        request = sender.call_args.args[0]
        self.assertEqual((request.category, request.feedback_type), ("person", "data_inconsistency"))
        self.assertEqual(request.field_value, "https://www.linkedin.com/in/jordan-bravo")
        self.assertEqual(request.metadata["source"], "powerpacks-directory")
        self.assertEqual(len(request.metadata["recent_actions"]), 3)
        self.assertEqual(len(request.artifacts), 1)
        self.assertEqual(request.artifacts[0].name, "activity.jsonl")
        decompressed = gzip.decompress(base64.b64decode(request.artifacts[0].data)).decode("utf-8").splitlines()
        self.assertEqual(len(decompressed), 3)

    def test_unified_feedback_routes_review_card_and_search_fallback(self) -> None:
        sender = patch.object(feedback, "SendFeedback").start()
        sender.return_value.run.return_value = {"status": "submitted", "feedback_id": "fb-review"}
        status, _ = self._post(
            "/api/feedback",
            {
                "comment": "Wrong profile candidate",
                "page": "/",
                "context": {
                    "kind": "review_card",
                    "page": "/",
                    "label": "Jordan Bravo",
                    "review": {
                        "parent_slug": "jordan-bravo",
                        "candidate_key": "pub-1",
                        "person_name": "Jordan Bravo",
                        "pending_linkedin_urls": ["https://www.linkedin.com/in/jordan-bravo"],
                    },
                },
            },
        )
        self.assertEqual(status, HTTPStatus.OK)
        request = sender.call_args.args[0]
        self.assertEqual(request.category, "linkedin")
        self.assertEqual(request.metadata["parent_slug"], "jordan-bravo")

        status, _ = self._post(
            "/api/feedback",
            {
                "comment": "Off-target candidate",
                "page": "/searches/run?run_id=missing-run",
                "context": {
                    "kind": "search_candidate",
                    "page": "/searches/run",
                    "run_id": "missing-run",
                    "person_id": "cand-1",
                    "linkedin_url": "https://www.linkedin.com/in/jordan-bravo",
                },
            },
        )
        self.assertEqual(status, HTTPStatus.OK)
        request = sender.call_args.args[0]
        self.assertEqual((request.category, request.feedback_type), ("search", "bad_rerank"))
        self.assertEqual(request.field_value, "https://www.linkedin.com/in/jordan-bravo")

    def test_error_report_includes_scrubbed_activity_artifact(self) -> None:
        activity.append(
            self.root,
            [
                activity.ActivityEvent(
                    at="2026-12-21T10:00:00Z",
                    kind=activity.ActivityKind.DRAWER_OPEN,
                    page="/people?person=p1",
                    target="Jordan Bravo",
                    detail={"drawer": "person", "scope": "local"},
                )
            ],
        )
        sender = patch.object(report, "SendFeedback").start()
        sender.return_value.run.return_value = {"status": "submitted"}
        report.report(self.root, "Boom", "Traceback")
        request = sender.call_args.args[0]
        names = [a.name for a in request.artifacts]
        self.assertIn("activity.jsonl", names)
        trail = next(a for a in request.artifacts if a.name == "activity.jsonl")
        decoded = gzip.decompress(base64.b64decode(trail.data)).decode("utf-8")
        self.assertNotIn("Jordan Bravo", decoded)
        self.assertIn('"drawer":"person"', decoded)

    def test_feedback_persists_locally_promotes_cloud_uuids_and_attaches_server_log_on_error(self) -> None:
        set_uuid = "0b6f8f3e-8f3e-4e6f-9a2b-1c2d3e4f5a6b"
        person_uuid = "11111111-2222-4333-8444-555555555555"
        log_path = self.root / feedback.SERVER_LOG_FILE
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(f"INFO boot\nERROR upstream 502 for casey@example.com at {Path.home()}/x\n")

        sender = patch.object(feedback, "SendFeedback").start()
        sender.return_value.run.return_value = {"status": "submitted", "feedback_id": "fb-cloud-1"}
        status, reply = self._post(
            "/api/feedback",
            {
                "comment": "Profile failed to load",
                "page": "/people",
                "client": {"surface": "desktop", "viewport": "1440x900"},
                "context": {
                    "kind": "directory_person",
                    "page": "/people",
                    "url": "/people",
                    "label": "Jordan Bravo",
                    "directory_person": {
                        "scope": set_uuid,
                        "person_id": person_uuid,
                        "name": "Jordan Bravo",
                        "linkedin_url": "https://www.linkedin.com/in/jordan-bravo",
                    },
                },
                "activity": [
                    {
                        "at": "2026-12-21T10:00:08Z",
                        "kind": "error",
                        "page": "/people",
                        "target": "Upstream 502",
                        "detail": {"source": "api", "status": 502, "endpoint": "/api/set-people/person"},
                    }
                ],
            },
        )
        self.assertEqual((status, reply["feedback_id"]), (HTTPStatus.OK, "fb-cloud-1"))
        request = sender.call_args.args[0]
        self.assertEqual((request.set_id, request.person_id), (set_uuid, person_uuid))
        self.assertEqual(request.metadata["schema_version"], feedback.SCHEMA_VERSION)
        self.assertEqual(request.metadata["environment"]["surface"], "desktop")
        self.assertEqual(request.metadata["environment"]["viewport"], "1440x900")
        artifact_names = [a.name for a in request.artifacts]
        self.assertEqual(artifact_names, ["activity.jsonl", "server.log"])
        server_log = gzip.decompress(base64.b64decode(request.artifacts[1].data)).decode("utf-8")
        self.assertIn("ERROR upstream 502", server_log)
        self.assertNotIn("casey@example.com", server_log)
        self.assertNotIn(str(Path.home()), server_log)

        # Durable local feedback log is written for local Codex / Remote Assist agents.
        local_rows = [
            json.loads(line)
            for line in (self.root / feedback.FEEDBACK_LOG_FILE).read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual(len(local_rows), 1)
        self.assertEqual(local_rows[0]["feedback_id"], "fb-cloud-1")
        self.assertEqual(local_rows[0]["set_id"], set_uuid)
        self.assertEqual(local_rows[0]["person_id"], person_uuid)
        self.assertEqual(local_rows[0]["artifacts"], ["activity.jsonl", "server.log"])

        # Local directory_person (scope="local") must NEVER populate FeedbackRequest.person_id.
        status, _ = self._post(
            "/api/feedback",
            {
                "comment": "Local slug test",
                "page": "/companies",
                "context": {
                    "kind": "directory_person",
                    "page": "/companies",
                    "url": "/companies",
                    "label": "Jordan Bravo",
                    "directory_person": {
                        "scope": "local",
                        "person_id": person_uuid,
                        "name": "Jordan Bravo",
                    },
                },
            },
        )
        self.assertEqual(status, HTTPStatus.OK)
        self.assertEqual(sender.call_args.args[0].person_id, "")


if __name__ == "__main__":
    unittest.main()
