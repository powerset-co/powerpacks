from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from packs.search.primitives.deep_search import person_attribution as attribution


class PersonAttributionTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.run_dir = Path(temporary.name)
        self.results_path = self.run_dir / "results.json"
        self.rows_path = self.run_dir / "rows.jsonl"
        self.rows_path.write_text(json.dumps({"person_id": "p1"}) + "\n" +
                                  json.dumps({"person_id": "p2"}) + "\n")
        self.results = {
            "retrieval": {"backend": "powerset", "set_id": "reviewed-set"},
            "iterations": [{"shortlist_grades": [{"person": "p1", "score": .91}],
                            "arm": {"artifacts": {"jsonl": str(self.rows_path)}}}],
        }
        self.results_path.write_text(json.dumps(self.results))
        self.hydrator = attribution.HydratePersonAttribution(self.run_dir)

    def test_hydration_asks_the_api_for_the_exact_saved_set(self) -> None:
        response = {"p1": {
            "person_id": "p1", "total_interactions": 12,
            "sources": [{"channel": "gmail", "total_interactions": 10, "operator_count": 1},
                        {"channel": "imessage", "total_interactions": 2, "operator_count": 1}],
            "operators": [{"operator_id": "op1", "operator_name": "Jordan Bravo",
                           "channels": ["gmail", "imessage"], "gmail_interactions": 10}],
        }}
        with mock.patch.object(attribution.powerset_api, "person_attribution", return_value=response) as fetch:
            output = self.hydrator.run()
        self.assertEqual(output, {"status": "hydrated", "people": 2, "fetched": 2, "with_sources": 1})
        fetch.assert_called_once_with(None, "reviewed-set", ["p1", "p2"])
        saved = json.loads(self.results_path.read_text())
        network = saved.pop("person_attribution")
        self.assertEqual(network["p1"], response["p1"])
        self.assertEqual(network["p2"]["total_interactions"], 0)
        self.assertEqual(saved, self.results)
        with mock.patch.object(attribution.powerset_api, "person_attribution") as fetch:
            self.assertEqual(self.hydrator.run()["status"], "cached")
            fetch.assert_not_called()

    def test_database_failure_preserves_results_without_caching_zero_counts(self) -> None:
        before = self.results_path.read_bytes()
        with mock.patch.object(attribution.powerset_api, 'person_attribution', side_effect=RuntimeError("offline")):
            self.assertEqual(self.hydrator.run()["status"], "failed")
        self.assertEqual(self.results_path.read_bytes(), before)

    def test_refresh_replaces_saved_attribution_without_touching_scores(self) -> None:
        self.results['person_attribution'] = {'p1': {'person_id': 'p1', 'sources': [],
                                                  'operators': [], 'total_interactions': 0}}
        self.results_path.write_text(json.dumps(self.results))
        response = {'p1': {'person_id': 'p1', 'sources': [], 'operators': [], 'total_interactions': 9}}
        with mock.patch.object(attribution.powerset_api, 'person_attribution', return_value=response) as fetch:
            self.hydrator.run(refresh=True)
        self.assertEqual(fetch.call_args.args[2], ['p1', 'p2'])
        saved = json.loads(self.results_path.read_text())
        self.assertEqual(saved['person_attribution']['p1'], response['p1'])
        self.assertEqual(saved['iterations'], self.results['iterations'])

    def test_hydrates_people_only_present_in_combined_summary(self) -> None:
        self.results['summary'] = {'groups': {'qualified': [{'person': 'p3'}]}}
        self.results_path.write_text(json.dumps(self.results))
        with mock.patch.object(attribution.powerset_api, 'person_attribution', return_value={}) as fetch:
            self.hydrator.run()
        self.assertEqual(fetch.call_args.args[2], ['p1', 'p2', 'p3'])

    def test_local_backend_uses_saved_counts_and_one_owner_without_remote_calls(self) -> None:
        import duckdb
        db = self.run_dir / "search-index" / "local-search.duckdb"
        db.parent.mkdir()
        owner = self.run_dir / "deep-context" / "owner.json"
        owner.parent.mkdir()
        owner.write_text(json.dumps({"name": "Jordan Bravo"}))
        with duckdb.connect(str(db)) as conn:
            conn.execute("CREATE TABLE local_person_profiles(person_id VARCHAR, source_channels VARCHAR[], interaction_counts JSON, total_interactions BIGINT)")
            conn.execute("INSERT INTO local_person_profiles VALUES (?, ?, ?, ?)",
                         ["p1", ["gmail_msgvault", "imessage", "linkedin_csv"], '{"gmail":10,"imessage":2}', 12])
            conn.execute("INSERT INTO local_person_profiles VALUES ('p2', [], NULL, NULL)")
        db.with_name("manifest.json").write_text(json.dumps({"operator_id": "owner-1"}))
        self.results["retrieval"] = {"backend": "local", "db_path": str(db)}
        self.results_path.write_text(json.dumps(self.results))
        with mock.patch.object(attribution.powerset_api, "person_attribution") as scope:
            self.assertEqual(self.hydrator.run()["status"], "hydrated")
            scope.assert_not_called()
        saved = json.loads(self.results_path.read_text())["person_attribution"]
        self.assertEqual(set(saved), {"p1", "p2"})
        person = saved["p1"]
        self.assertEqual(person["total_interactions"], 12)
        self.assertEqual(person["sources"], [
            {"channel": "gmail", "total_interactions": 10, "operator_count": 1},
            {"channel": "imessage", "total_interactions": 2, "operator_count": 1},
            {"channel": "linkedin", "total_interactions": 0, "operator_count": 1},
        ])
        self.assertEqual(person["operators"], [{
            "operator_id": "owner-1", "operator_name": "Jordan Bravo", "channels": ["gmail", "imessage", "linkedin"],
            "gmail_interactions": 10, "message_interactions": 2, "gmail_account_details": [], "warmth": None,
        }])
        self.assertEqual(saved["p2"]["sources"], [])
        self.assertEqual(saved["p2"]["operators"][0]["operator_name"], "Jordan Bravo")
        self.assertEqual(set(attribution.local_network_attribution(db, ["p1"])), {"p1"})

    def test_local_backend_reads_warmth_from_deep_context_sqlite(self) -> None:
        import duckdb
        import sqlite3

        db = self.run_dir / "search-index" / "local-search.duckdb"
        db.parent.mkdir()
        deep_dir = self.run_dir / "deep-context"
        deep_dir.mkdir()
        (deep_dir / "owner.json").write_text(json.dumps({"name": "Jordan Bravo"}))
        with sqlite3.connect(str(deep_dir / "deep-context-v2.sqlite")) as sconn:
            sconn.execute("CREATE TABLE families (public_identifier TEXT, warmth REAL)")
            sconn.execute("INSERT INTO families VALUES ('ada-lovelace', 2.8456), ('no-warmth', NULL)")
        with duckdb.connect(str(db)) as conn:
            conn.execute(
                "CREATE TABLE local_person_profiles("
                "person_id VARCHAR, public_identifier VARCHAR, source_channels VARCHAR[], "
                "interaction_counts JSON, total_interactions BIGINT)"
            )
            conn.execute(
                "INSERT INTO local_person_profiles VALUES (?, ?, ?, ?, ?)",
                ["p1", "Ada-Lovelace", ["gmail_msgvault"], '{"gmail":7}', 7],
            )
            conn.execute(
                "INSERT INTO local_person_profiles VALUES (?, ?, ?, ?, ?)",
                ["p2", "no-warmth", [], None, 0],
            )
        db.with_name("manifest.json").write_text(json.dumps({"operator_id": "owner-1"}))
        out = attribution.local_network_attribution(db, ["p1", "p2"])
        self.assertEqual(out["p1"]["warmth"], 2.846)
        self.assertEqual(out["p1"]["operators"][0]["warmth"], 2.846)
        self.assertIsNone(out["p2"]["warmth"])
        self.assertIsNone(out["p2"]["operators"][0]["warmth"])

    def test_local_backend_resolves_per_mailbox_gmail_accounts_without_rebuild(self) -> None:
        import csv
        import duckdb
        import sqlite3

        db = self.run_dir / "search-index" / "local-search.duckdb"
        db.parent.mkdir()
        deep_dir = self.run_dir / "deep-context"
        deep_dir.mkdir()
        (deep_dir / "owner.json").write_text(json.dumps({"name": "Jordan Bravo"}))

        gmail_root = self.run_dir / "network-import" / "discover" / "gmail"
        work_dir = gmail_root / "jordan-work.example"
        personal_dir = gmail_root / "jordan-personal.example"
        work_dir.mkdir(parents=True)
        personal_dir.mkdir(parents=True)
        (gmail_root / "manifest.json").write_text(json.dumps({
            "children": [
                {"account_email": "jordan@work.example", "artifact_dir": str(work_dir)},
                {"account_email": "jordan@personal.example", "artifact_dir": str(personal_dir)},
            ]
        }))
        with (work_dir / "gmail_contacts_aggregated.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=["email", "total_messages"])
            writer.writeheader()
            writer.writerow({"email": "both@contact.example", "total_messages": "12"})
            writer.writerow({"email": "csvonly@contact.example", "total_messages": "5"})
        with (personal_dir / "gmail_contacts_aggregated.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=["email", "total_messages"])
            writer.writeheader()
            writer.writerow({"email": "onlypersonal@contact.example", "total_messages": "1"})
            writer.writerow({"email": "both@contact.example", "total_messages": "3"})

        # Seed deep-context-v2.sqlite for legacy DuckDB rows that predate source_artifacts in DuckDB:
        # - p2 (morgan-two) has both mailbox artifacts recorded in candidates.import_json
        # - p5 (taylor-five) has a legacy single-dir import whose bundle email_headers prove personal mailbox
        with sqlite3.connect(str(deep_dir / "deep-context-v2.sqlite")) as sconn:
            sconn.execute("CREATE TABLE candidates (candidate_id TEXT, import_json TEXT)")
            sconn.execute("CREATE TABLE candidate_sources (candidate_id TEXT, source TEXT)")
            sconn.execute("CREATE TABLE current_parent (candidate_id TEXT, parent_id TEXT)")
            sconn.execute("CREATE TABLE families (parent_id TEXT, public_identifier TEXT, warmth REAL)")
            sconn.execute("CREATE TABLE bundles (candidate_id TEXT, payload_json TEXT)")
            sconn.execute(
                "INSERT INTO candidates VALUES (?, ?)",
                [
                    "cand-2",
                    json.dumps({
                        "primary_email": "both@contact.example",
                        "source_artifacts": [
                            str(work_dir / "people.csv"),
                            str(personal_dir / "people.csv"),
                        ],
                    }),
                ],
            )
            sconn.execute("INSERT INTO candidate_sources VALUES ('cand-2', 'gmail_msgvault')")
            sconn.execute("INSERT INTO current_parent VALUES ('cand-2', 'fam-2')")
            sconn.execute("INSERT INTO families VALUES ('fam-2', 'morgan-two', 1.5)")

            sconn.execute(
                "INSERT INTO candidates VALUES (?, ?)",
                [
                    "cand-5",
                    json.dumps({
                        "primary_email": "legacy@contact.example",
                        "source_artifacts": [str(gmail_root / "people.csv")],
                    }),
                ],
            )
            sconn.execute("INSERT INTO candidate_sources VALUES ('cand-5', 'gmail_msgvault')")
            sconn.execute("INSERT INTO current_parent VALUES ('cand-5', 'fam-5')")
            sconn.execute("INSERT INTO families VALUES ('fam-5', 'taylor-five', 0.9)")
            sconn.execute(
                "INSERT INTO bundles VALUES (?, ?)",
                [
                    "cand-5",
                    json.dumps({
                        "messages": [{
                            "channel": "gmail",
                            "email_headers": {
                                "sender": "Taylor Five <legacy@contact.example>",
                                "to": ["Jordan Bravo <jordan@personal.example>"],
                                "cc": [],
                                "bcc": [],
                                "account_emails": ["jordan@work.example", "jordan@personal.example"],
                            },
                        }]
                    }),
                ],
            )
            # cand-6: Astra counterexample — 101 aggregate Gmail interactions, bounded bundle sampled only 1 message.
            sconn.execute(
                "INSERT INTO candidates VALUES (?, ?)",
                [
                    "cand-6",
                    json.dumps({
                        "primary_email": "sampled@contact.example",
                        "source_artifacts": [str(gmail_root / "people.csv")],
                    }),
                ],
            )
            sconn.execute("INSERT INTO candidate_sources VALUES ('cand-6', 'gmail_msgvault')")
            sconn.execute("INSERT INTO current_parent VALUES ('cand-6', 'fam-6')")
            sconn.execute("INSERT INTO families VALUES ('fam-6', 'sam-six', 1.8)")
            sconn.execute(
                "INSERT INTO bundles VALUES (?, ?)",
                [
                    "cand-6",
                    json.dumps({
                        "messages": [{
                            "channel": "gmail",
                            "email_headers": {
                                "sender": "Sam Six <sampled@contact.example>",
                                "to": ["Jordan Bravo <jordan@personal.example>"],
                                "cc": [],
                                "bcc": [],
                                "account_emails": ["jordan@work.example", "jordan@personal.example"],
                            },
                        }]
                    }),
                ],
            )

            # cand-7a + cand-7b: mixed provenance (artifact on work mailbox + legacy bundle on personal mailbox).
            sconn.execute(
                "INSERT INTO candidates VALUES (?, ?)",
                [
                    "cand-7a",
                    json.dumps({
                        "primary_email": "mixed@contact.example",
                        "source_artifacts": [str(work_dir / "people.csv")],
                    }),
                ],
            )
            sconn.execute("INSERT INTO candidate_sources VALUES ('cand-7a', 'gmail_msgvault')")
            sconn.execute("INSERT INTO current_parent VALUES ('cand-7a', 'fam-7')")
            sconn.execute(
                "INSERT INTO candidates VALUES (?, ?)",
                [
                    "cand-7b",
                    json.dumps({
                        "primary_email": "mixed-alt@contact.example",
                        "source_artifacts": [str(gmail_root / "people.csv")],
                    }),
                ],
            )
            sconn.execute("INSERT INTO candidate_sources VALUES ('cand-7b', 'gmail_msgvault')")
            sconn.execute("INSERT INTO current_parent VALUES ('cand-7b', 'fam-7')")
            sconn.execute("INSERT INTO families VALUES ('fam-7', 'devon-seven', 2.0)")
            sconn.execute(
                "INSERT INTO bundles VALUES (?, ?)",
                [
                    "cand-7b",
                    json.dumps({
                        "messages": [{
                            "channel": "gmail",
                            "email_headers": {
                                "sender": "Devon Seven <mixed-alt@contact.example>",
                                "to": ["Jordan Bravo <jordan@personal.example>"],
                                "cc": [],
                                "bcc": [],
                                "account_emails": ["jordan@work.example", "jordan@personal.example"],
                            },
                        }]
                    }),
                ],
            )

        with duckdb.connect(str(db)) as conn:
            conn.execute(
                "CREATE TABLE local_person_profiles("
                "person_id VARCHAR, public_identifier VARCHAR, primary_email VARCHAR, all_emails VARCHAR[], "
                "source_channels VARCHAR[], source_artifacts VARCHAR[], interaction_counts JSON, total_interactions BIGINT)"
            )
            # p1: canonical source_artifacts right in DuckDB
            conn.execute(
                "INSERT INTO local_person_profiles VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ["p1", "casey-one", "onlypersonal@contact.example", ["onlypersonal@contact.example"],
                 ["gmail_msgvault"], [str(personal_dir / "people.csv")], '{"gmail":0}', 0],
            )
            # p2: empty source_artifacts in DuckDB, proven via deep-context-v2.sqlite import_json
            conn.execute(
                "INSERT INTO local_person_profiles VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ["p2", "morgan-two", "both@contact.example", ["both@contact.example"],
                 ["gmail_msgvault", "linkedin"], [], '{"gmail":15}', 15],
            )
            # p3: LinkedIn only -> []
            conn.execute(
                "INSERT INTO local_person_profiles VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ["p3", "alex-three", "", [], ["linkedin"], [], "{}", 0],
            )
            # p4: appears only in CSV without pipeline provenance -> MUST stay [] (no CSV-discovery fallback)
            conn.execute(
                "INSERT INTO local_person_profiles VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ["p4", "riley-four", "csvonly@contact.example", ["csvonly@contact.example"],
                 ["gmail_msgvault"], [], '{"gmail":5}', 5],
            )
            # p5: legacy single-dir import where 1/1 Gmail interactions is observed in bundle -> exhaustive
            conn.execute(
                "INSERT INTO local_person_profiles VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ["p5", "taylor-five", "legacy@contact.example", ["legacy@contact.example"],
                 ["gmail_msgvault"], [], '{"gmail":1}', 1],
            )
            # p6: legacy single-dir import where 101 total interactions > 1 sampled bundle message -> NOT exhaustive
            conn.execute(
                "INSERT INTO local_person_profiles VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ["p6", "sam-six", "sampled@contact.example", ["sampled@contact.example"],
                 ["gmail_msgvault"], [], '{"gmail":101}', 101],
            )
            # p7: mixed provenance (work artifact + merged candidate personal bundle) -> MUST NOT claim exclusive work:101
            conn.execute(
                "INSERT INTO local_person_profiles VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ["p7", "devon-seven", "mixed@contact.example", ["mixed@contact.example", "mixed-alt@contact.example"],
                 ["gmail_msgvault"], [str(work_dir / "people.csv")], '{"gmail":101}', 101],
            )
        db.with_name("manifest.json").write_text(json.dumps({"operator_id": "owner-1"}))

        out = attribution.local_network_attribution(db, ["p1", "p2", "p3", "p4", "p5", "p6", "p7"])
        self.assertEqual(
            list(out["p1"]["operators"][0]["gmail_account_details"]),
            [{"email": "jordan@personal.example", "interactions": 1}],
        )
        self.assertEqual(
            list(out["p2"]["operators"][0]["gmail_account_details"]),
            [
                {"email": "jordan@work.example", "interactions": 12},
                {"email": "jordan@personal.example", "interactions": 3},
            ],
        )
        self.assertEqual(list(out["p3"]["operators"][0]["gmail_account_details"]), [])
        self.assertEqual(list(out["p4"]["operators"][0]["gmail_account_details"]), [])
        self.assertEqual(
            list(out["p5"]["operators"][0]["gmail_account_details"]),
            [{"email": "jordan@personal.example", "interactions": 1}],
        )
        # Bounded bundle sample MUST NOT claim all 101 aggregate interactions belong to jordan@personal.example.
        self.assertEqual(
            list(out["p6"]["operators"][0]["gmail_account_details"]),
            [{"email": "jordan@personal.example", "interactions": 0}],
        )
        # Mixed provenance combines work artifact + personal bundle evidence and never assigns 101 to work.
        self.assertEqual(
            list(out["p7"]["operators"][0]["gmail_account_details"]),
            [
                {"email": "jordan@personal.example", "interactions": 0},
                {"email": "jordan@work.example", "interactions": 0},
            ],
        )

    def test_overlapping_bundle_candidates_do_not_double_count_messages(self) -> None:
        from packs.indexing.lib.gmail_accounts import GmailAccountIndex, _CandidateBundle

        # Three candidates a, b, c each with 1 observed message on personal@ (3 total),
        # with overlapping lookup sets {a, b} (slug) and {b, c} (email) -> MUST sum to 3, NOT 4.
        idx = GmailAccountIndex(
            dir_to_mailbox={"work": "jordan@work.example", "personal": "jordan@personal.example"},
            candidate_bundles={
                "a": _CandidateBundle(mailbox_counts={"jordan@personal.example": 1}, owner_mailbox_count=2),
                "b": _CandidateBundle(mailbox_counts={"jordan@personal.example": 1}, owner_mailbox_count=2),
                "c": _CandidateBundle(mailbox_counts={"jordan@personal.example": 1}, owner_mailbox_count=2),
            },
            slug_to_bundle_cids={"overlap-person": {"a", "b"}},
            contact_email_to_bundle_cids={"overlap@contact.example": {"b", "c"}},
        )
        # 4 aggregate interactions > 3 distinct observed messages -> NOT exhaustive.
        self.assertIsNone(
            idx.exclusive_mailbox_for_person(
                public_identifier="overlap-person",
                primary_email="overlap@contact.example",
                fallback_interactions=4,
            )
        )
        self.assertEqual(
            idx.mailboxes_for_person(
                public_identifier="overlap-person",
                primary_email="overlap@contact.example",
                fallback_interactions=4,
            ),
            [("jordan@personal.example", 0)],
        )
        # 3 aggregate interactions == 3 distinct observed messages -> exhaustive.
        self.assertEqual(
            idx.exclusive_mailbox_for_person(
                public_identifier="overlap-person",
                primary_email="overlap@contact.example",
                fallback_interactions=3,
            ),
            "jordan@personal.example",
        )

    def test_incremental_pond_requests_only_uncached_people(self) -> None:
        self.results["person_attribution"] = {"p1": {"person_id": "p1", "sources": [],
                                                    "operators": [], "total_interactions": 0}}
        self.results_path.write_text(json.dumps(self.results))
        with mock.patch.object(attribution.powerset_api, 'person_attribution', return_value={}) as fetch:
            self.assertEqual(self.hydrator.run()["fetched"], 1)
        self.assertEqual(fetch.call_args.args[2], ["p2"])


if __name__ == "__main__":
    unittest.main()
