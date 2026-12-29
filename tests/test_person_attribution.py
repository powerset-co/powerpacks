from __future__ import annotations

import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from packs.search.primitives.deep_search import person_attribution as attribution
from packs.shared import powerset_api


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

        # Seed deep-context-v2.sqlite for DuckDB indexes that predate realize preserving source_artifacts:
        # - p2 (morgan-two) has both mailbox artifacts recorded in candidates.import_json
        with sqlite3.connect(str(deep_dir / "deep-context-v2.sqlite")) as sconn:
            sconn.execute("CREATE TABLE candidates (candidate_id TEXT, import_json TEXT)")
            sconn.execute("CREATE TABLE candidate_sources (candidate_id TEXT, source TEXT)")
            sconn.execute("CREATE TABLE current_parent (candidate_id TEXT, parent_id TEXT)")
            sconn.execute("CREATE TABLE families (parent_id TEXT, public_identifier TEXT, warmth REAL)")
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
            # p4: appears only in CSV without pipeline source_artifacts -> MUST stay [] (zero fallback)
            conn.execute(
                "INSERT INTO local_person_profiles VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                ["p4", "riley-four", "csvonly@contact.example", ["csvonly@contact.example"],
                 ["gmail_msgvault"], [], '{"gmail":5}', 5],
            )
        db.with_name("manifest.json").write_text(json.dumps({"operator_id": "owner-1"}))

        out = attribution.local_network_attribution(db, ["p1", "p2", "p3", "p4"])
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

    def test_incremental_pond_requests_only_uncached_people(self) -> None:
        self.results["person_attribution"] = {"p1": {"person_id": "p1", "sources": [],
                                                    "operators": [], "total_interactions": 0}}
        self.results_path.write_text(json.dumps(self.results))
        with mock.patch.object(attribution.powerset_api, 'person_attribution', return_value={}) as fetch:
            self.assertEqual(self.hydrator.run()["fetched"], 1)
        self.assertEqual(fetch.call_args.args[2], ["p2"])

    def test_in_memory_hydration_updates_results_without_writing_disk(self) -> None:
        before = self.results_path.read_bytes()
        in_memory = dict(self.results, person_attribution_error="stale error")
        response = {"p1": {"person_id": "p1", "sources": [], "operators": [], "total_interactions": 4, "warmth": 2.9}}
        hydrator = attribution.HydratePersonAttribution(self.run_dir, results=in_memory)
        with mock.patch.object(attribution.powerset_api, "person_attribution", return_value=response):
            output = hydrator.run()
        self.assertEqual(output["status"], "hydrated")
        self.assertEqual(in_memory["person_attribution"]["p1"]["warmth"], 2.9)
        self.assertNotIn("person_attribution_error", in_memory)
        self.assertEqual(self.results_path.read_bytes(), before)


def _http_error(code: int, message: str = "boom") -> urllib.error.HTTPError:
    return urllib.error.HTTPError(
        "https://api.powerset.example/v2/sets/s1/person-attribution",
        code, message, hdrs={}, fp=io.BytesIO(b""),
    )


class PowersetApiPersonAttributionTests(unittest.TestCase):
    def test_retries_transient_errors_and_succeeds(self) -> None:
        calls = 0

        def flaky(_env, _path, body, **_kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise urllib.error.URLError("temporary reset")
            if calls == 2:
                raise _http_error(503, "Service Unavailable")
            return [{"person_id": pid, "warmth": 3.2} for pid in body["person_ids"]]

        with (mock.patch.object(powerset_api, "call", side_effect=flaky),
              mock.patch.object(powerset_api.time, "sleep") as sleep_mock):
            out = powerset_api.person_attribution(None, "set-1", ["p1", "p2"])

        self.assertEqual(calls, 3)
        self.assertEqual(sleep_mock.call_count, 2)
        self.assertEqual(set(out), {"p1", "p2"})
        self.assertEqual(out["p1"]["warmth"], 3.2)

    def test_preserves_succeeded_chunks_on_partial_chunk_failure(self) -> None:
        def fail_second_chunk(_env, _path, body, **_kwargs):
            ids = body["person_ids"]
            if "p3" in ids:
                raise urllib.error.URLError("gateway drop")
            return [{"person_id": pid, "warmth": 2.5} for pid in ids]

        stderr = io.StringIO()
        with (mock.patch.object(powerset_api, "call", side_effect=fail_second_chunk),
              mock.patch.object(powerset_api.time, "sleep"),
              mock.patch("sys.stderr", stderr)):
            out = powerset_api.person_attribution(None, "set-1", ["p1", "p2", "p3", "p4"], chunk_size=2)

        self.assertEqual(set(out), {"p1", "p2"})
        self.assertIn("skipped 2/4 people", stderr.getvalue())

    def test_bisects_failing_batch_to_isolate_single_bad_person(self) -> None:
        for code in (500, 422):
            with self.subTest(status=code):
                def poison_p3(_env, _path, body, **_kwargs):
                    ids = body["person_ids"]
                    if "p3" in ids:
                        raise _http_error(code, "bad row")
                    return [{"person_id": pid, "warmth": 4.1} for pid in ids]

                stderr = io.StringIO()
                with (mock.patch.object(powerset_api, "call", side_effect=poison_p3),
                      mock.patch.object(powerset_api.time, "sleep"),
                      mock.patch("sys.stderr", stderr)):
                    out = powerset_api.person_attribution(
                        None, "set-1", ["p0", "p1", "p2", "p3", "p4", "p5"],
                    )

                self.assertEqual(set(out), {"p0", "p1", "p2", "p4", "p5"})
                self.assertNotIn("p3", out)
                self.assertIn("skipped 1/6 people", stderr.getvalue())

    def test_raises_on_total_outage_and_trips_bisect_circuit_breaker(self) -> None:
        calls = 0

        def always_500(_env, _path, _body, **_kwargs):
            nonlocal calls
            calls += 1
            raise _http_error(500, "outage")

        ids = [f"p{i}" for i in range(20)]
        with (mock.patch.object(powerset_api, "call", side_effect=always_500),
              mock.patch.object(powerset_api.time, "sleep")):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                powerset_api.person_attribution(None, "set-1", ids, tries=2)

        self.assertEqual(ctx.exception.code, 500)
        # 2 retries on parent chunk + capped at 4 zero-success bisect probes = 6 calls (not 39).
        self.assertEqual(calls, 6)

    def test_raises_immediately_on_auth_error_without_retry_or_bisect(self) -> None:
        calls = 0

        def forbidden(_env, _path, _body, **_kwargs):
            nonlocal calls
            calls += 1
            raise _http_error(403, "Forbidden")

        with (mock.patch.object(powerset_api, "call", side_effect=forbidden),
              mock.patch.object(powerset_api.time, "sleep") as sleep_mock):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                powerset_api.person_attribution(None, "set-1", ["p1", "p2", "p3"])

        self.assertEqual(ctx.exception.code, 403)
        self.assertEqual(calls, 1)
        sleep_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
