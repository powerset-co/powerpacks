"""End-to-end tests for first-class privacy suppression, Skip vs Delete, clean-slate durability,
outbox retry, Modal download race, DuckDB query-time filter, Logbook exclusion, and web routes.
"""
from __future__ import annotations

import csv
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import duckdb

from packs.indexing.lib.cloud_suppress import DrainResult, drain_pending_suppressions
from packs.indexing.lib.drop_people import INDEX_RELATIVE, drop_suppressed_from_duckdb
from packs.indexing.lib.identity import stable_person_id, stable_person_id_from_key
from packs.indexing.primitives.sync_cloud import sync_cloud
from packs.indexing.primitives.validate_search_index.validate_search_index import validate as validate_search_index
from packs.ingestion.primitives.deep_context_v2.db import queries, queries_review, queries_share
from packs.ingestion.primitives.deep_context_v2.db.schema import ReviewDecision
from packs.ingestion.primitives.deep_context_v2.db.store import open_store
from packs.ingestion.primitives.deep_context_v2.import_load.load import CONNECTIONS_CSV, GMAIL_CSV, MESSAGES_CSV, OWNER_JSON, ImportLoad
from packs.ingestion.primitives.deep_context_v2.realize.realize import Realize
from packs.ingestion.primitives.deep_context_v2.review import commit as review_commit
from packs.ingestion.primitives.deep_context_v2.synthesize.facts import OwnedIdentifiers, SynthesizedFacts
from packs.ingestion.primitives.privacy.suppressions import (
    PersonIdentitySnapshot,
    deactivate_suppressions,
    list_suppressions,
    load_suppression_index,
    pending_cloud_records,
    record_suppressions,
    snapshot_from_store,
    suppressions_path,
)
from packs.ingestion.primitives.setup import clean_slate as clean_slate_mod
from packs.ingestion.primitives.share.web.model import PeopleQuery, SharePeople, local_relationship_context
from packs.ingestion.primitives.share.web.server import ShareRoutes
from packs.search.primitives.local.local_duckdb_store import LocalDuckDBSearchStore
from packs.shared.web.set_people import local_person_detail

NOW = "2026-12-21T10:00:00Z"
LATER = "2026-12-21T11:00:00Z"


def _write_facts(conn, candidate_id: str, name: str) -> None:
    facts = SynthesizedFacts(
        canonical_name=name,
        aliases=(),
        employers=(),
        title="Engineer",
        school="",
        field_of_study="",
        location="San Francisco",
        relationship_to_owner="friend",
        relationship_category="friend",
        topics=(),
        notable_events=(),
        identifiers=(),
        owned_identifiers=OwnedIdentifiers((), (), ()),
        shared_context=(),
        confidence=0.9,
        is_owner=False,
    )
    conn.execute(
        "INSERT INTO facts (candidate_id, facts_json, input_fingerprint, model, reasoning_effort, synthesized_at) "
        "VALUES (?, ?, 'fp', 'm', 'low', ?)",
        (candidate_id, json.dumps(facts.to_payload()), NOW),
    )


class PrivacySuppressionTests(unittest.TestCase):
    def setUp(self) -> None:
        signed_in_patch = mock.patch("packs.indexing.lib.cloud_suppress._is_signed_in", return_value=False)
        signed_in_patch.start()
        self.addCleanup(signed_in_patch.stop)

    def test_snapshot_captures_all_historical_keys_and_never_downgrades_delete_to_skip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_root = Path(tmp) / ".powerpacks"
            conn = open_store(data_root / "deep-context" / "deep-context-v2.sqlite")
            try:
                queries.upsert_candidates(
                    conn,
                    [
                        (
                            "candidate:linkedin:999",
                            "Secret Person",
                            0,
                            json.dumps({
                                "full_name": "Secret Person",
                                "public_identifier": "secret-old",
                                "linkedin_url": "https://www.linkedin.com/in/secret-old",
                                "primary_email": "secret@example.com",
                                "current_title": "Founder",
                                "current_company": "Stealth",
                            }),
                            NOW,
                        ),
                        ("candidate:email:secret@example.com", "Secret Person", 0, "{}", NOW),
                    ],
                )
                conn.executemany(
                    "INSERT INTO candidate_parent (candidate_id, parent_id, reason, verdict_ref, created_at) VALUES (?, ?, 'human', NULL, ?)",
                    [
                        ("candidate:email:secret@example.com", "p:old", NOW),
                        ("candidate:email:secret@example.com", "li:999", LATER),
                        ("candidate:linkedin:999", "li:999", NOW),
                    ],
                )
                conn.executemany(
                    "INSERT INTO candidate_identifiers VALUES (?, ?, ?, ?)",
                    [
                        ("candidate:email:secret@example.com", "email", "secret@example.com", "Secret@Example.com"),
                        ("candidate:email:secret@example.com", "phone", "+14155550199", "(415) 555-0199"),
                    ],
                )
                queries_review.insert_linkedin(
                    conn,
                    "candidate:email:secret@example.com",
                    "https://www.linkedin.com/in/secret-new",
                    "999",
                    "research",
                    "confirmed",
                    "fp1",
                    LATER,
                )
                queries_review.insert_linkedin(
                    conn,
                    "candidate:email:secret@example.com",
                    "https://www.linkedin.com/in/wrong-other-person",
                    "111",
                    "research",
                    "wrong_person",
                    "fp2",
                    LATER,
                )
                conn.commit()

                snap = snapshot_from_store(conn, "li:999")
                self.assertEqual(snap.display_label, "Secret Person")
                self.assertIn("li:999", snap.parent_ids)
                self.assertIn("p:old", snap.parent_ids)
                self.assertIn("999", snap.linkedin_member_ids)
                self.assertIn("secret-old", snap.linkedin_slugs)
                self.assertIn("secret-new", snap.linkedin_slugs)
                # Wrong-person URL must NEVER be captured!
                self.assertNotIn("wrong-other-person", snap.linkedin_slugs)
                self.assertIn("secret@example.com", snap.emails)
                self.assertIn("+14155550199", snap.phones)

                record_suppressions(data_root, [snap], kind="delete", reason="people:delete")
                # Attempting to record a 'skip' over an active 'delete' MUST NOT downgrade it.
                record_suppressions(data_root, [snap], kind="skip", reason="people:skip")
                records = list_suppressions(data_root, active_only=True)
                self.assertEqual(len(records), 1)
                self.assertEqual(records[0].kind, "delete")
            finally:
                conn.close()

    def test_clean_slate_preserves_suppressions_and_blocks_reimport_across_channels_and_slug_renames(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp) / "repo"
            data_root = repo_root / ".powerpacks"
            data_root.mkdir(parents=True)
            backup_root = Path(tmp) / "backups"

            # Record a deleted person with email + phone + member_id + old slug.
            record_suppressions(
                data_root,
                [
                    PersonIdentitySnapshot(
                        parent_id="li:555",
                        display_label="Hidden Contact",
                        linkedin_member_ids=("555",),
                        linkedin_slugs=("hidden-old",),
                        emails=("hidden@example.com",),
                        phones=("+14155550101",),
                    )
                ],
                kind="delete",
                reason="people:delete",
            )
            # Create dummy derived state that clean-slate moves away.
            (data_root / "deep-context").mkdir(parents=True)
            (data_root / "deep-context" / "deep-context-v2.sqlite").write_text("old")

            with mock.patch("sys.stdout"), mock.patch("sys.stderr"):
                rc = clean_slate_mod.main(["--root", str(data_root), "--backup-dir", str(backup_root), "--apply"])
            self.assertEqual(rc, 0)
            self.assertTrue(suppressions_path(data_root).is_file())
            self.assertFalse((data_root / "deep-context" / "deep-context-v2.sqlite").exists())

            # Rebuild from scratch with a NEW store and imports trying to resurrect Hidden Contact
            # via Gmail (matching email), Messages (matching phone), AND LinkedIn (renamed slug, same member_id).
            conn = open_store(data_root / "deep-context" / "deep-context-v2.sqlite")
            try:
                (data_root / OWNER_JSON).parent.mkdir(parents=True, exist_ok=True)
                (data_root / OWNER_JSON).write_text("{}")
                (data_root / GMAIL_CSV).parent.mkdir(parents=True, exist_ok=True)
                with (data_root / GMAIL_CSV).open("w", newline="", encoding="utf-8") as fh:
                    writer = csv.DictWriter(fh, fieldnames=["full_name", "source_channels", "primary_email", "all_emails"])
                    writer.writeheader()
                    writer.writerow({
                        "full_name": "Hidden Contact",
                        "source_channels": "gmail_msgvault",
                        "primary_email": "hidden@example.com",
                        "all_emails": json.dumps(["hidden@example.com", "hidden-alias@example.com"]),
                    })
                    writer.writerow({
                        "full_name": "Visible Friend",
                        "source_channels": "gmail_msgvault",
                        "primary_email": "visible@example.com",
                        "all_emails": json.dumps(["visible@example.com"]),
                    })
                (data_root / MESSAGES_CSV).parent.mkdir(parents=True, exist_ok=True)
                (data_root / MESSAGES_CSV).write_text(
                    "full_name,source_channels,primary_phone\n"
                    "Hidden Phone,imessage,+1 (415) 555-0101\n"
                )
                (data_root / CONNECTIONS_CSV).parent.mkdir(parents=True, exist_ok=True)
                with (data_root / CONNECTIONS_CSV).open("w", newline="", encoding="utf-8") as fh:
                    writer = csv.DictWriter(
                        fh,
                        fieldnames=[
                            "id",
                            "full_name",
                            "public_identifier",
                            "linkedin_url",
                            "primary_email",
                            "current_title",
                            "current_company",
                            "rapidapi_response",
                        ],
                    )
                    writer.writeheader()
                    writer.writerow({
                        "id": "555",
                        "full_name": "Hidden Renamed",
                        "public_identifier": "hidden-renamed",
                        "linkedin_url": "https://www.linkedin.com/in/hidden-renamed",
                        "primary_email": "",
                        "current_title": "Founder",
                        "current_company": "Stealth",
                        "rapidapi_response": json.dumps({
                            "member_id": "555",
                            "first_name": "Hidden",
                            "last_name": "Renamed",
                            "headline": "Founder",
                            "experiences": [],
                        }),
                    })
                    writer.writerow({
                        "id": "777",
                        "full_name": "Visible LinkedIn",
                        "public_identifier": "visible-li",
                        "linkedin_url": "https://www.linkedin.com/in/visible-li",
                        "primary_email": "",
                        "current_title": "Engineer",
                        "current_company": "Acme",
                        "rapidapi_response": json.dumps({
                            "member_id": "777",
                            "first_name": "Visible",
                            "last_name": "LinkedIn",
                            "headline": "Engineer",
                            "experiences": [],
                        }),
                    })

                counts = ImportLoad(conn, data_root).execute()
                self.assertGreaterEqual(counts["suppressed_deleted"], 3)

                cids = {r[0] for r in conn.execute("SELECT candidate_id FROM candidates")}
                self.assertIn("candidate:email:visible@example.com", cids)
                self.assertIn("candidate:linkedin:777", cids)
                self.assertNotIn("candidate:email:hidden@example.com", cids)
                self.assertNotIn("candidate:phone:+14155550101", cids)
                self.assertNotIn("candidate:linkedin:555", cids)

                # New alias email & renamed slug were accumulated into the durable suppression record!
                idx = load_suppression_index(data_root, kinds=("delete",))
                self.assertIn("hidden-alias@example.com", idx.emails)
                self.assertIn("hidden-renamed", idx.slugs)
            finally:
                conn.close()

    def test_realize_keeps_human_and_machine_skips_in_families_but_excludes_both_from_people_csv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_root = Path(tmp) / ".powerpacks"
            conn = open_store(data_root / "deep-context" / "deep-context-v2.sqlite")
            try:
                queries.upsert_candidates(
                    conn,
                    [
                        ("c-keep", "Alice Keep", 0, "{}", NOW),
                        ("c-ai-skip", "Newsletter Bot", 0, "{}", NOW),
                        ("c-human-skip", "Bob Skip", 0, "{}", NOW),
                    ],
                )
                conn.executemany(
                    "INSERT INTO candidate_parent (candidate_id, parent_id, reason, verdict_ref, created_at) VALUES (?, ?, 'human', NULL, ?)",
                    [("c-keep", "p:keep", NOW), ("c-ai-skip", "p:ai", NOW), ("c-human-skip", "p:hum", NOW)],
                )
                conn.executemany(
                    "INSERT INTO candidate_sources VALUES (?, 'gmail_msgvault')",
                    [("c-keep",), ("c-ai-skip",), ("c-human-skip",)],
                )
                _write_facts(conn, "c-keep", "Alice Keep")
                _write_facts(conn, "c-ai-skip", "Newsletter Bot")
                _write_facts(conn, "c-human-skip", "Bob Skip")
                conn.executemany(
                    "INSERT INTO worth (candidate_id, worth, decided_by, reason, input_fingerprint, created_at) VALUES (?, ?, ?, ?, 'v1', ?)",
                    [
                        ("c-keep", "yes", "machine", "real person", NOW),
                        ("c-ai-skip", "no", "machine", "newsletter", NOW),
                        ("c-human-skip", "no", "human", "human", NOW),
                    ],
                )
                conn.commit()

                counts = Realize(conn, data_root).execute()
                self.assertEqual(counts["families"], 3)
                self.assertEqual(counts["people_csv_rows"], 1)
                self.assertEqual(counts["worth_no_excluded"], 2)

                # All 3 stay in `families` so People's Skip tab displays both AI and human skips.
                fam_ids = {r[0] for r in conn.execute("SELECT parent_id FROM families")}
                self.assertEqual(fam_ids, {"p:keep", "p:ai", "p:hum"})

                # Only Alice Keep is exported to people.csv (for indexing & cloud sync).
                with (data_root / "network-import" / "merged" / "people.csv").open(encoding="utf-8") as fh:
                    exported = [row["id"] for row in csv.DictReader(fh)]
                self.assertEqual(exported, ["p:keep"])
            finally:
                conn.close()

    def test_check_linkedin_review_skip_records_reversible_skip_without_suppressing_wrong_url(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_root = Path(tmp) / ".powerpacks"
            conn = open_store(data_root / "deep-context" / "deep-context-v2.sqlite")
            try:
                queries.upsert_candidates(conn, [("c1", "Jordan Review", 0, "{}", NOW)])
                conn.execute(
                    "INSERT INTO candidate_parent (candidate_id, parent_id, reason, verdict_ref, created_at) VALUES ('c1', 'p:rev', 'singleton', NULL, ?)",
                    (NOW,),
                )
                conn.execute("INSERT INTO candidate_sources VALUES ('c1', 'gmail_msgvault')")
                conn.execute("INSERT INTO candidate_identifiers VALUES ('c1', 'email', 'jordan@rev.example', 'jordan@rev.example')")
                _write_facts(conn, "c1", "Jordan Review")
                conn.execute(
                    "INSERT INTO worth (candidate_id, worth, decided_by, reason, input_fingerprint, created_at) VALUES ('c1', 'yes', 'machine', 'real', 'v1', ?)",
                    (NOW,),
                )
                conn.execute(
                    "INSERT INTO candidate_linkedins (candidate_id, linkedin_url, member_id, origin, verdict, decided_by, judgment_fingerprint, confidence, reason, created_at) "
                    "VALUES ('c1', 'https://www.linkedin.com/in/wrong-candidate', '888', 'research', 'needs_review', 'machine', 'j1', 0.5, '', ?)",
                    (NOW,),
                )
                conn.execute("INSERT INTO review_queue VALUES ('p:rev', 'detach', '', '', ?)", (NOW,))
                conn.commit()

                applied = review_commit.commit_review(conn, data_root)
                self.assertEqual(applied, 1)

                records = list_suppressions(data_root, kind="skip", active_only=True)
                self.assertEqual(len(records), 1)
                self.assertIn("jordan@rev.example", records[0].keys.get("email", ()))
                # The rejected pending URL was marked wrong_person BEFORE snapshotting, so it is NOT suppressed!
                self.assertNotIn("wrong-candidate", records[0].keys.get("linkedin_slug", ()))
            finally:
                conn.close()

    def test_offline_outbox_retry_and_unsuppress_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            data_root = repo_root / ".powerpacks"
            record_suppressions(
                data_root,
                [
                    PersonIdentitySnapshot(
                        parent_id="li:101",
                        display_label="Offline Delete",
                        linkedin_slugs=("offline-delete",),
                        emails=("off@example.com",),
                    )
                ],
                kind="delete",
                reason="people:delete",
            )

            # 1. Transient server error keeps the record pending and reports 'queued'.
            def failing_poster(path, body):
                raise urllib.error.HTTPError(path, 503, "unavailable", {}, None)

            res1 = drain_pending_suppressions(repo_root, poster=failing_poster)
            self.assertEqual(res1.outcome, "queued")
            self.assertEqual(len(pending_cloud_records(data_root)), 1)

            # 2. Retry succeeds and marks record 'acked'.
            calls: list[tuple[str, dict]] = []

            def ok_poster(path, body):
                calls.append((path, body))
                return {"ok": True}

            res2 = drain_pending_suppressions(repo_root, poster=ok_poster)
            self.assertEqual(res2.outcome, "synced")
            self.assertEqual(len(pending_cloud_records(data_root)), 0)
            self.assertEqual(calls[0][0], "/v2/network-sync/suppress")
            self.assertEqual(calls[0][1]["action"], "delete")
            self.assertEqual(calls[0][1]["items"][0]["public_identifiers"], ["offline-delete"])

            # 3. Deactivating queues 'unsuppress' and sends POST /v2/network-sync/unsuppress.
            deactivate_suppressions(data_root, parent_ids=("li:101",), allowed_kinds=("delete",))
            res3 = drain_pending_suppressions(repo_root, poster=ok_poster)
            self.assertEqual(res3.outcome, "synced")
            self.assertEqual(calls[1][0], "/v2/network-sync/unsuppress")
            self.assertEqual(calls[1][1]["kind"], "delete")

    def test_cloud_suppress_chunks_by_25_and_alerts_on_consecutive_failures(self) -> None:
        from packs.indexing.lib import cloud_suppress

        self.assertEqual(cloud_suppress.BATCH_ITEMS, 25)
        self.assertGreaterEqual(cloud_suppress.DEFAULT_TIMEOUT_SECONDS, 15.0)
        self.assertGreaterEqual(cloud_suppress.OUTBOX_TIMEOUT_SECONDS, 30.0)

        with tempfile.TemporaryDirectory() as tmp:
            repo_root = Path(tmp)
            data_root = repo_root / ".powerpacks"
            snapshots = [
                PersonIdentitySnapshot(
                    parent_id=f"li:{i}",
                    display_label=f"Person {i}",
                    linkedin_slugs=(f"person-{i}",),
                )
                for i in range(60)
            ]
            record_suppressions(data_root, snapshots, kind="delete", reason="backfill:deleted_parents")

            batch_sizes: list[int] = []

            def chunk_poster(path: str, body: dict) -> dict:
                batch_sizes.append(len(body["items"]))
                return {"ok": True}

            res = drain_pending_suppressions(repo_root, poster=chunk_poster)
            self.assertEqual(res.outcome, "synced")
            self.assertEqual(batch_sizes, [25, 25, 10])

            # Queue 1 new failure and verify outbox step logs sanitized ERROR on 2nd consecutive failure
            # and strictly honors cooldown even when error codes alternate.
            record_suppressions(
                data_root,
                [PersonIdentitySnapshot(parent_id="li:stuck", display_label="Stuck", linkedin_slugs=("stuck-slug",))],
                kind="delete",
            )
            state = cloud_suppress._OutboxAlertState(backfill_done=True)
            now = [100.0]
            errors = [
                "TimeoutError: timed out",
                "PermissionError: /Users/synthetic/Jordan Bravo/casey@example.com",
                "HTTP 502",
                "HTTP 500",
                "HTTP 503",
            ]

            def next_failure(_root: Path) -> DrainResult:
                return DrainResult("queued", synced=0, pending=1, error=errors.pop(0))

            with self.assertNoLogs(cloud_suppress.logger, level="ERROR"):
                cloud_suppress._outbox_step(repo_root, state, drain=next_failure, clock=lambda: now[0])
            with self.assertLogs(cloud_suppress.logger, level="ERROR") as logs:
                now[0] += 60.0
                cloud_suppress._outbox_step(repo_root, state, drain=next_failure, clock=lambda: now[0])
            joined = "\n".join(logs.output)
            self.assertIn("2 consecutive attempts", joined)
            self.assertIn("reason=PermissionError", joined)
            # Raw path / name / email from exception text must never be logged in ERROR alerts.
            self.assertNotIn("Jordan Bravo", joined)
            self.assertNotIn("casey@example.com", joined)
            self.assertNotIn("/Users/synthetic", joined)
            # Strict cooldown even on alternating HTTP 502 / HTTP 500 errors.
            with self.assertNoLogs(cloud_suppress.logger, level="ERROR"):
                now[0] += 60.0
                cloud_suppress._outbox_step(repo_root, state, drain=next_failure, clock=lambda: now[0])
                now[0] += 60.0
                cloud_suppress._outbox_step(repo_root, state, drain=next_failure, clock=lambda: now[0])
            # Re-alerts once cooldown expires.
            with self.assertLogs(cloud_suppress.logger, level="ERROR") as logs2:
                now[0] += cloud_suppress.ALERT_COOLDOWN_SECONDS + 1.0
                cloud_suppress._outbox_step(repo_root, state, drain=next_failure, clock=lambda: now[0])
            self.assertIn("reason=HTTP 503", "\n".join(logs2.output))

            # Default drain call forwards OUTBOX_TIMEOUT_SECONDS.
            with mock.patch.object(
                cloud_suppress,
                "drain_pending_suppressions",
                return_value=DrainResult("synced", synced=1),
            ) as drain_mock:
                cloud_suppress._outbox_step(repo_root, state, clock=lambda: now[0])
            drain_mock.assert_called_once_with(repo_root, timeout=cloud_suppress.OUTBOX_TIMEOUT_SECONDS)

    def test_startup_backfill_handles_special_uri_paths_wakes_worker_and_retries_after_lock(self) -> None:
        from packs.indexing.lib import cloud_suppress

        with tempfile.TemporaryDirectory() as tmp:
            # Include '?' and '#' in path to verify URI percent-encoding.
            repo_root = Path(tmp) / "dir?with#chars"
            data_root = repo_root / ".powerpacks"
            store_path = data_root / "deep-context" / "deep-context-v2.sqlite"
            conn = open_store(store_path)
            try:
                queries.upsert_candidates(conn, [("c1", "Jordan Legacy", 0, "{}", NOW)])
                conn.execute(
                    "INSERT INTO candidate_parent (candidate_id, parent_id, reason, verdict_ref, created_at) "
                    "VALUES ('c1', 'p:legacy', 'human', NULL, ?)",
                    (NOW,),
                )
                conn.execute("INSERT INTO candidate_sources VALUES ('c1', 'gmail_msgvault')")
                conn.execute(
                    "INSERT INTO candidate_identifiers VALUES ('c1', 'email', 'legacy@example.com', 'legacy@example.com')"
                )
                _write_facts(conn, "c1", "Jordan Legacy")
                conn.execute("INSERT INTO deleted_parents (parent_id, deleted_at) VALUES ('p:legacy', ?)", (NOW,))
                conn.commit()
            finally:
                conn.close()

            # Remove suppressions.sqlite to simulate upgrading from a version prior to the suppression ledger.
            sup_path = data_root / "privacy" / "suppressions.sqlite"
            if sup_path.exists():
                sup_path.unlink()

            # Transient lock failure returns False so _outbox_step retries on the next tick.
            state = cloud_suppress._OutboxAlertState()
            with mock.patch.object(
                cloud_suppress.sqlite3,
                "connect",
                side_effect=cloud_suppress.sqlite3.OperationalError("locked"),
            ):
                self.assertIsNone(cloud_suppress._outbox_step(repo_root, state))
            self.assertFalse(state.backfill_done)

            # Next tick succeeds, wakes outbox worker, backfills the legacy deletion, and marks backfill_done.
            with mock.patch.object(cloud_suppress, "wake_outbox_worker") as wake_mock:
                res = cloud_suppress._outbox_step(
                    repo_root,
                    state,
                    drain=lambda _r: DrainResult("synced", synced=1),
                )
            self.assertTrue(state.backfill_done)
            self.assertEqual(res, DrainResult("synced", synced=1))
            wake_mock.assert_called_once()
            pending = pending_cloud_records(data_root)
            self.assertEqual(len(pending), 1)
            self.assertIn("legacy@example.com", pending[0].keys.get("email", ()))

    def test_duckdb_query_time_filter_local_person_detail_and_validator_honor_suppressions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_root = Path(tmp) / ".powerpacks"
            db_path = data_root / INDEX_RELATIVE
            db_path.parent.mkdir(parents=True)
            p_hidden = stable_person_id(public_identifier="hidden-slug")
            p_live = stable_person_id(public_identifier="live-slug")

            with duckdb.connect(str(db_path)) as con:
                con.execute(
                    "CREATE TABLE local_person_profiles (id VARCHAR, base_id VARCHAR, person_id VARCHAR, "
                    "public_identifier VARCHAR, full_name VARCHAR, headline VARCHAR, summary VARCHAR, "
                    "primary_email VARCHAR, all_emails VARCHAR, primary_phone VARCHAR, all_phones VARCHAR, "
                    "hydrated_context VARCHAR)"
                )
                con.execute(
                    "CREATE TABLE local_people_positions (id VARCHAR, base_id VARCHAR, person_id VARCHAR, "
                    "public_identifier VARCHAR, position_title VARCHAR, company_name VARCHAR, vector FLOAT[])"
                )
                con.execute(
                    "INSERT INTO local_person_profiles VALUES "
                    "(?, ?, ?, 'hidden-slug', 'Hidden Person', 'CEO', 'Bio', 'h@example.com', '[]', '', '[]', NULL), "
                    "(?, ?, ?, 'live-slug', 'Live Person', 'CTO', 'Bio', 'l@example.com', '[]', '', '[]', NULL)",
                    [p_hidden, p_hidden, p_hidden, p_live, p_live, p_live],
                )
                con.execute(
                    "INSERT INTO local_people_positions VALUES "
                    "('pos-h', ?, ?, 'hidden-slug', 'CEO', 'SecretCo', [1.0, 0.0]), "
                    "('pos-l', ?, ?, 'live-slug', 'CTO', 'LiveCo', [1.0, 0.0])",
                    [p_hidden, p_hidden, p_live, p_live],
                )

            # Record suppression WITHOUT dropping DuckDB rows yet -> query-time filters must STILL hide Hidden Person!
            record_suppressions(
                data_root,
                [PersonIdentitySnapshot(parent_id="li:hidden", display_label="Hidden Person", linkedin_slugs=("hidden-slug",))],
                kind="delete",
            )
            self.assertIsNone(local_person_detail(db_path, public_identifier="hidden-slug"))
            self.assertIsNotNone(local_person_detail(db_path, public_identifier="live-slug"))
            self.assertIsNone(local_relationship_context(data_root, public_identifier="hidden-slug"))

            store = LocalDuckDBSearchStore(db_path=db_path)
            rows = store.query_rows_sql(
                "people",
                "SELECT * FROM filtered LIMIT 10",
                [],
                filters=None,
                include_attributes=["person_id", "public_identifier"],
            )
            self.assertEqual([r["person_id"] for r in rows], [p_live])

            # Drop suppressed rows from DuckDB, then verify validator ignores intentionally suppressed slugs!
            drop_suppressed_from_duckdb(data_root)
            people_csv = data_root / "network-import" / "merged" / "people.csv"
            people_csv.parent.mkdir(parents=True, exist_ok=True)
            people_csv.write_text('public_identifier,work_experiences\nhidden-slug,"[{""title"":""CEO""}]"\nlive-slug,"[{""title"":""CTO""}]"\n')
            report = validate_search_index(db_path, people_csv)
            self.assertEqual(report["people_missing_positions"], 0)

    def test_show_deleted_people_and_unsuppress_and_set_drawer_suppress_routes(self) -> None:
        from test_logbook_people import Handler
        from urllib.parse import urlparse

        with tempfile.TemporaryDirectory() as tmp:
            data_root = Path(tmp) / ".powerpacks"
            conn = open_store(data_root / "deep-context" / "deep-context-v2.sqlite")
            try:
                queries.upsert_candidates(conn, [
                    ("c1", "Jordan Bravo", 0, "{}", NOW),
                    ("c2", "Casey Active", 0, "{}", NOW),
                ])
                conn.execute(
                    "INSERT INTO candidate_parent (candidate_id, parent_id, reason, verdict_ref, created_at) VALUES ('c1', 'p:a', 'human', NULL, ?)",
                    (NOW,),
                )
                conn.execute(
                    "INSERT INTO candidate_parent (candidate_id, parent_id, reason, verdict_ref, created_at) VALUES ('c2', 'p:b', 'human', NULL, ?)",
                    (NOW,),
                )
                conn.execute("INSERT INTO candidate_sources VALUES ('c1', 'gmail_msgvault')")
                conn.execute("INSERT INTO candidate_sources VALUES ('c2', 'gmail_msgvault')")
                conn.execute("INSERT INTO candidate_identifiers VALUES ('c1', 'email', 'jordan@example.com', 'jordan@example.com')")
                conn.execute("INSERT INTO candidate_identifiers VALUES ('c2', 'email', 'casey@example.com', 'casey@example.com')")
                _write_facts(conn, "c1", "Jordan Bravo")
                _write_facts(conn, "c2", "Casey Active")
                conn.commit()
                Realize(conn, data_root).execute()

                people = SharePeople(conn, data_root)
                routes = ShareRoutes(conn, people, people.load)

                def call_get(path: str):
                    h = Handler()
                    self.assertTrue(routes.get(h, urlparse(path)))
                    return h.response_status, json.loads(h.wfile.getvalue())

                def call_post(path: str, payload: dict):
                    h = Handler(body=json.dumps(payload).encode())
                    self.assertTrue(routes.post(h, urlparse(path)))
                    return h.response_status, json.loads(h.wfile.getvalue())

                # Delete p:a (leave p:b active)
                status, body = call_post("/api/people/delete", {"ids": ["p:a"]})
                self.assertEqual(status, 200)
                self.assertEqual(body["deleted"], 1)

                # Default page hides deleted rows (only active p:b appears).
                status, page_default = call_get("/api/people/page?tab=all")
                self.assertEqual((status, page_default["matching"]), (200, 1))
                active_row = dict(zip(page_default["columns"], page_default["rows"][0]))
                self.assertEqual(active_row["parent_id"], "p:b")

                # show=deleted filters to ONLY deleted rows (excludes active p:b), even from non-all tabs/filters!
                status, page_del = call_get("/api/people/page?tab=yes&filter.relationship_kind=friend&show=deleted")
                self.assertEqual((status, page_del["matching"]), (200, 1))
                row = dict(zip(page_del["columns"], page_del["rows"][0]))
                self.assertEqual((row["parent_id"], row["name"], row["deleted"]), ("p:a", "Jordan Bravo", True))

                # ids=1 under show=deleted returns ONLY deleted parent_ids (so Select All restores cleanly).
                status, page_del_ids = call_get("/api/people/page?tab=all&show=deleted&ids=1")
                self.assertEqual((status, page_del_ids["ids"]), (200, ["p:a"]))

                # Live-id fallback under show=deleted preserves ids=1 and pre-pagination matching count.
                status, page_live_id_ids = call_get("/api/people/page?tab=all&show=deleted&id=p:b&ids=1")
                self.assertEqual((status, page_live_id_ids["matching"], page_live_id_ids["ids"]), (200, 1, ["p:b"]))
                status, page_live_id_off = call_get("/api/people/page?tab=all&show=deleted&id=p:b&offset=1")
                self.assertEqual((status, page_live_id_off["matching"], page_live_id_off["rows"]), (200, 1, []))

                # GET /api/people/suppressed lists active suppressions.
                status, sup_list = call_get("/api/people/suppressed?kind=delete")
                self.assertEqual(status, 200)
                self.assertEqual(len(sup_list["suppressions"]), 1)

                # POST /api/people/unsuppress restores p:a back into families!
                status, restored = call_post("/api/people/unsuppress", {"ids": ["p:a"]})
                self.assertEqual((status, restored["restored"]), (200, 1))
                status, page_after = call_get("/api/people/page?tab=all")
                self.assertEqual((status, page_after["matching"]), (200, 2))
                status, page_del_empty = call_get("/api/people/page?tab=all&show=deleted")
                self.assertEqual((status, page_del_empty["matching"]), (200, 0))

                # POST /api/people/suppress handles legacy cloud-only contact (no local family match).
                cloud_uuid = "11111111-2222-3333-4444-555555555555"
                with mock.patch("packs.ingestion.primitives.share.web.model.drain_pending_suppressions",
                                return_value=DrainResult("synced", synced=1)):
                    status, sup_res = call_post(
                        "/api/people/suppress",
                        {
                            "action": "delete",
                            "person_id": cloud_uuid,
                            "public_identifier": "cloud-only-contact",
                            "name": "Cloud Only",
                        },
                    )
                self.assertEqual(status, 200)
                self.assertEqual(
                    sup_res,
                    {"action": "delete", "matched_parent_id": None, "suppressed": True, "cloud_sync": "synced"},
                )
                # Cloud-only deleted contact ALSO appears under show=deleted!
                status, page_cloud_del = call_get("/api/people/page?tab=all&show=deleted&q=cloud")
                self.assertEqual((status, page_cloud_del["matching"]), (200, 1))
                cloud_row = dict(zip(page_cloud_del["columns"], page_cloud_del["rows"][0]))
                self.assertTrue(cloud_row["deleted"])
                self.assertEqual(cloud_row["name"], "Cloud Only")
            finally:
                conn.close()

    def test_logbook_archive_excludes_deleted_people(self) -> None:
        from packs.ingestion.primitives.logbook.logbook_common import MANIFEST_JSON
        from packs.ingestion.primitives.logbook.logbook_people import parent_slugs
        from packs.ingestion.primitives.share.web.logbook_archive import LogbookArchive

        with tempfile.TemporaryDirectory() as tmp:
            data_root = Path(tmp) / ".powerpacks"
            logbook_root = data_root / "logbook"
            logbook_root.mkdir(parents=True)
            conn = open_store(data_root / "deep-context" / "deep-context-v2.sqlite")
            try:
                queries.upsert_candidates(conn, [("c1", "Jordan Bravo", 0, "{}", NOW), ("c2", "Casey Delta", 0, "{}", NOW)])
                conn.executemany(
                    "INSERT INTO candidate_parent (candidate_id, parent_id, reason, verdict_ref, created_at) VALUES (?, ?, 'human', NULL, ?)",
                    [("c1", "p:a", NOW), ("c2", "p:b", NOW)],
                )
                conn.executemany("INSERT INTO candidate_sources VALUES (?, 'gmail_msgvault')", [("c1",), ("c2",)])
                _write_facts(conn, "c1", "Jordan Bravo")
                _write_facts(conn, "c2", "Casey Delta")
                conn.commit()
                Realize(conn, data_root).execute()

                slug_map = parent_slugs(conn)
                rev_slug = {v: k for k, v in slug_map.items()}
                slug_a = rev_slug["p:a"]
                slug_b = rev_slug["p:b"]

                manifest = {
                    "schema_version": 1,
                    "entries": {
                        slug_a: {"name": "Jordan Bravo", "kind": "person", "messages": 1, "containers": {}},
                        slug_b: {"name": "Casey Delta", "kind": "person", "messages": 1, "containers": {}},
                    },
                }
                (logbook_root / MANIFEST_JSON.name).write_text(json.dumps(manifest), encoding="utf-8")

                archive = LogbookArchive(conn, logbook_root, gmail_store=data_root / "msgvault")
                self.assertEqual({e.slug for e in archive.entries()}, {slug_a, slug_b})

                # Suppress p:a as deleted -> LogbookArchive MUST hide p:a even if its manifest entry still exists!
                record_suppressions(
                    data_root,
                    [PersonIdentitySnapshot(parent_id="p:a", display_label="Jordan Bravo")],
                    kind="delete",
                )
                self.assertEqual({e.slug for e in archive.entries()}, {slug_b})
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
