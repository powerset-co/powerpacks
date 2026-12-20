"""Tests for packs/indexing/primitives/sync_cloud: what the app sends the cloud, and when."""

from __future__ import annotations

import csv
import gzip
import importlib.util
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import duckdb

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from packs.indexing.lib.artifact_io import iter_artifact_rows
from packs.indexing.lib.identity import position_uuid, stable_person_id
from packs.indexing.primitives.sync_cloud import sync_cloud
from packs.ingestion.schemas.people_schema import PEOPLE_SCHEMA_COLUMNS
from packs.ingestion.primitives.deep_context_v2.db.store import STORE_RELATIVE_PATH

P1 = stable_person_id(public_identifier="ada-l")
P2 = stable_person_id(public_identifier="bob-k")
EXPERIENCES = [{"title": "CTO", "company_name": "Acme"}, "not a dict", {"title": "Engineer", "company_name": "Beta"}]


def build_root(tmp: Path, *, headline: str = "Builder", warmth: float = 2.4) -> Path:
    index = tmp / sync_cloud.INDEX_RELATIVE
    index.parent.mkdir(parents=True)
    con = duckdb.connect(str(index))
    con.execute("""CREATE TABLE local_person_profiles (person_id VARCHAR, public_identifier VARCHAR, full_name VARCHAR,
        headline VARCHAR, linkedin_url VARCHAR, work_experiences VARCHAR, source_channels VARCHAR,
        interaction_counts VARCHAR, last_interaction VARCHAR, primary_email VARCHAR, primary_phone VARCHAR,
        hydrated_context VARCHAR)""")
    con.execute("CREATE TABLE local_people_positions (id VARCHAR, base_id VARCHAR, person_id VARCHAR, "
                "position_title VARCHAR, company_id VARCHAR, vector FLOAT[])")
    con.execute("CREATE TABLE local_summaries (id VARCHAR, base_id VARCHAR, person_id VARCHAR, summary VARCHAR, vector FLOAT[])")
    con.execute("CREATE TABLE local_people_education (id VARCHAR, base_id VARCHAR, person_id VARCHAR, "
                "canonical_education_id VARCHAR, school_name VARCHAR)")
    con.execute("CREATE TABLE local_companies (id VARCHAR, company_name VARCHAR, vector FLOAT[])")
    con.execute("CREATE TABLE local_education (id VARCHAR, school_name VARCHAR)")
    con.execute("INSERT INTO local_person_profiles VALUES (?, 'ada-l', 'Ada L', ?, 'https://www.linkedin.com/in/ada-l', ?, "
                "'linkedin_csv,gmail_msgvault', '{\"gmail\": 7}', '2026-11-01', 'Ada@X.com', '', NULL)",
                [P1, headline, json.dumps(EXPERIENCES)])
    con.execute("INSERT INTO local_person_profiles VALUES (?, 'bob-k', 'Bob K', 'Other', '', '[]', 'linkedin_csv', "
                "'{}', '', '', '', NULL)", [P2])
    con.execute("INSERT INTO local_person_profiles VALUES ('no-slug', '', 'No Slug', '', '', '[]', 'imessage', '{}', '', '', '+1', NULL)")
    for idx, exp in ((0, EXPERIENCES[0]), (1, EXPERIENCES[2])):
        con.execute("INSERT INTO local_people_positions VALUES (?, ?, ?, ?, 'co-1', [0.1, 0.2])",
                    [position_uuid(P1, idx), P1, P1, exp["title"]])
    con.execute("INSERT INTO local_summaries VALUES (?, ?, ?, 'about ada', [0.3, 0.4])", [P1, P1, P1])
    con.execute("INSERT INTO local_people_education VALUES ('edu-1', ?, ?, 'school-1', 'State U')", [P1, P1])
    con.execute("INSERT INTO local_companies VALUES ('co-1', 'Acme', [1.0, 0.0])")
    con.execute("INSERT INTO local_education VALUES ('school-1', 'State U')")
    con.close()
    store = tmp / ".powerpacks" / STORE_RELATIVE_PATH
    store.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(store) as conn:
        conn.execute("CREATE TABLE families (public_identifier TEXT, warmth REAL)")
        conn.execute("INSERT INTO families VALUES ('ada-l', ?), ('bob-k', NULL)", (warmth,))
    return tmp


class FakeCloud:
    """The diff endpoint's contract: stored hashes in, upsert/remove out; apply stores hashes."""

    def __init__(self):
        self.stored: dict[str, str] = {}
        self.applied: list[dict] = []

    def __call__(self, path, data):
        body = json.loads(gzip.decompress(data))
        if path.endswith("/diff"):
            sent = body["hashes"]
            return {"upsert": sorted(p for p, h in sent.items() if self.stored.get(p) != h),
                    "remove": sorted(set(self.stored) - set(sent))}
        self.applied.append(body)
        for person in body["people"]:
            self.stored[person["person_id"]] = person["hash"]
        for pid in body["removed"]:
            self.stored.pop(pid, None)
        return {"upserted": len(body["people"]), "removed": len(body["removed"])}


class SyncCloudTest(unittest.TestCase):
    def test_first_sync_sends_people_with_slugs_their_docs_and_entities(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_root(Path(tmp))
            cloud = FakeCloud()
            result = sync_cloud.sync(root, cloud, log=lambda _: None)
            self.assertEqual((result["people"], result["upsert"], result["remove"]), (2, 2, 0))
            body = cloud.applied[0]
            ada = next(p for p in body["people"] if p["person_id"] == P1)
            self.assertEqual(ada["warmth"], 2.4)
            self.assertEqual(ada["profile"]["headline"], "Builder")
            self.assertEqual(sorted(s["source_channel"] for s in ada["sources"]), ["gmail", "linkedin"])
            self.assertEqual(ada["emails"], [{"primary_email": "ada@x.com", "display_name": "Ada L", "total_messages": 7}])
            # Positions carry their index among the profile's experiences, as build_roles counts them.
            self.assertEqual(sorted(d["ordinal"] for d in ada["docs"]["people"]), [0, 1])
            self.assertEqual([d["id"] for d in ada["docs"]["summaries"]], [P1])
            self.assertEqual(len(ada["docs"]["people_education"]), 1)
            self.assertEqual([c["id"] for c in body["companies"]], ["co-1"])
            self.assertEqual([s["id"] for s in body["schools"]], ["school-1"])

    def test_no_change_is_one_diff_and_no_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_root(Path(tmp))
            cloud = FakeCloud()
            sync_cloud.sync(root, cloud, log=lambda _: None)
            cloud.applied.clear()
            result = sync_cloud.sync(root, cloud, log=lambda _: None)
            self.assertEqual((result["upsert"], result["remove"], cloud.applied), (0, 0, []))

    def test_edits_and_warmth_resend_only_that_person_and_removals_are_sent(self):
        with tempfile.TemporaryDirectory() as tmp:
            cloud = FakeCloud()
            sync_cloud.sync(build_root(Path(tmp) / "a"), cloud, log=lambda _: None)
            cloud.applied.clear()
            root = build_root(Path(tmp) / "b", warmth=3.1)
            con = duckdb.connect(str(root / sync_cloud.INDEX_RELATIVE))
            con.execute("DELETE FROM local_person_profiles WHERE person_id = ?", [P2])
            con.close()
            result = sync_cloud.sync(root, cloud, log=lambda _: None)
            self.assertEqual((result["upsert"], result["remove"]), (1, 1))
            self.assertEqual([p["person_id"] for p in cloud.applied[0]["people"]], [P1])
            self.assertEqual(cloud.applied[0]["removed"], [P2])

    def test_a_changed_vector_resends_the_person(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_root(Path(tmp))
            cloud = FakeCloud()
            sync_cloud.sync(root, cloud, log=lambda _: None)
            cloud.applied.clear()
            con = duckdb.connect(str(root / sync_cloud.INDEX_RELATIVE))
            con.execute("UPDATE local_summaries SET vector = [0.3, 0.41]")
            con.close()
            result = sync_cloud.sync(root, cloud, log=lambda _: None)
            self.assertEqual((result["upsert"], [p["person_id"] for p in cloud.applied[0]["people"]]), (1, [P1]))

    def test_a_synced_profile_reads_back_with_title_dates_and_current(self):
        """people.csv -> the index's profile -> the sync payload -> the fields the Powerset API's
        hydrate reads (PersonContext.from_dict in network-search-api
        api_v2/models/rerank/person_context.py). The index used to store the raw experience rows
        (title, starts_at, is_current_position), which the API read back with no title, no dates
        and nobody current."""
        spec = importlib.util.spec_from_file_location("build_local_duckdb_shim_sync", REPO / "scripts/build-local-duckdb-shim.py")
        shim = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(shim)
        row = {column: "" for column in PEOPLE_SCHEMA_COLUMNS} | {
            "id": P1, "full_name": "Ada L", "public_identifier": "ada-l", "linkedin_url": "https://www.linkedin.com/in/ada-l",
            "work_experiences": json.dumps([
                {"title": "Software Engineer", "company_name": "Acme", "company_linkedin_url": "https://www.linkedin.com/company/acme",
                 "starts_at": {"year": 2026, "month": 5, "day": 0}, "ends_at": None, "is_current_position": True},
                {"title": "Intern", "company_name": "Beta", "starts_at": {"year": 2019, "month": 6, "day": 0},
                 "ends_at": {"year": 2019, "month": 9, "day": 0}, "is_current_position": False}]),
            "rapidapi_response": json.dumps({"skills": [{"name": "SaaS", "endorsementsCount": 40}, {"name": "Python"}]}),
            "education": json.dumps([{"schoolName": "State U", "degree": "Master's degree", "fieldOfStudy": "Computer Science",
                                      "starts_at": {"year": 2010, "month": 0, "day": 0}, "ends_at": {"year": 2012, "month": 0, "day": 0}}]),
        }
        with tempfile.TemporaryDirectory() as tmp:
            people_csv = Path(tmp) / "people.csv"
            with people_csv.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=PEOPLE_SCHEMA_COLUMNS)
                writer.writeheader()
                writer.writerow(row)
            stored = next(iter_artifact_rows(shim.materialize_person_profiles_from_csv(people_csv, Path(tmp) / "records", "local:user")))["hydrated_context"]
            root = build_root(Path(tmp) / "install")
            con = duckdb.connect(str(root / sync_cloud.INDEX_RELATIVE))
            con.execute("UPDATE local_person_profiles SET hydrated_context = ? WHERE person_id = ?",
                        [stored if isinstance(stored, str) else json.dumps(stored), P1])
            con.close()
            cloud = FakeCloud()
            sync_cloud.sync(root, cloud, log=lambda _: None)
        sent = json.loads(next(p for p in cloud.applied[0]["people"] if p["person_id"] == P1)["profile"]["hydrated_context"])
        # Exactly the keys the API takes from a stored position and a stored education row.
        positions = [{key: position.get(key) for key in ("position_title", "company_name", "company_linkedin_url",
                                                         "start_date", "end_date", "is_current")}
                     for position in sent["positions"]]
        self.assertEqual(positions, [
            {"position_title": "Software Engineer", "company_name": "Acme", "company_linkedin_url": "https://www.linkedin.com/company/acme",
             "start_date": "2026-05", "end_date": None, "is_current": True},
            {"position_title": "Intern", "company_name": "Beta", "company_linkedin_url": None,
             "start_date": "2019-06", "end_date": "2019-09", "is_current": False}])
        self.assertEqual([{key: school.get(key) for key in ("school_name", "degree", "field_of_study", "start_year", "end_year")}
                          for school in sent["education"]],
                         [{"school_name": "State U", "degree": "Master's degree", "field_of_study": "Computer Science",
                           "start_year": 2010, "end_year": 2012}])
        self.assertEqual(sent["tech_skills"], ["SaaS", "Python"])  # names, the list of strings the API joins

    def test_cli_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_root(Path(tmp))
            with mock.patch.object(sync_cloud, "http_api", return_value=FakeCloud()), \
                    mock.patch("sys.stdout"), mock.patch("sys.stderr"):
                self.assertEqual(sync_cloud.main(["--root", str(root), "--dry-run"]), 0)

    def test_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            cloud = FakeCloud()
            result = sync_cloud.sync(build_root(Path(tmp)), cloud, dry_run=True, log=lambda _: None)
            self.assertEqual((result["upsert"], cloud.applied), (2, []))

    def test_batches_send_each_company_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_root(Path(tmp))
            cloud = FakeCloud()
            with mock.patch.object(sync_cloud, "BATCH_PEOPLE", 1):
                sync_cloud.sync(root, cloud, log=lambda _: None)
            self.assertEqual(sum(len(b["companies"]) for b in cloud.applied), 1)


    def test_vectors_travel_as_base64_float32(self):
        import array
        import base64

        with tempfile.TemporaryDirectory() as tmp:
            cloud = FakeCloud()
            sync_cloud.sync(build_root(Path(tmp)), cloud, log=lambda _: None)
            ada = next(p for p in cloud.applied[0]["people"] if p["person_id"] == P1)
            vector = array.array("f", base64.b64decode(ada["docs"]["summaries"][0]["vector"])).tolist()
            self.assertEqual([round(v, 3) for v in vector], [0.3, 0.4])
            self.assertNotIn("hydrated_context", ada["profile"])  # the fixture has none

    def test_oversized_batches_are_halved_until_they_fit(self):
        with tempfile.TemporaryDirectory() as tmp:
            cloud = FakeCloud()
            with mock.patch.object(sync_cloud, "MAX_BATCH_GZ", 1):
                result = sync_cloud.sync(build_root(Path(tmp)), cloud, log=lambda _: None)
            self.assertEqual([len(b["people"]) for b in cloud.applied], [1, 1])
            self.assertEqual(result["batches"], 2)
            self.assertEqual(sum(len(b["companies"]) for b in cloud.applied), 1)

    def test_real_index_column_types(self):
        """Indexes in the wild: UUID company ids beside blank VARCHAR position company_ids, list source_channels."""
        with tempfile.TemporaryDirectory() as tmp:
            root = build_root(Path(tmp))
            con = duckdb.connect(str(root / sync_cloud.INDEX_RELATIVE))
            company = "00000000-0000-0000-0000-0000000000c1"
            con.execute("DROP TABLE local_companies")
            con.execute("CREATE TABLE local_companies (id UUID, company_name VARCHAR, vector FLOAT[])")
            con.execute("INSERT INTO local_companies VALUES (?, 'Acme', [1.0, 0.0])", [company])
            con.execute("UPDATE local_people_positions SET company_id = ? WHERE position_title = 'CTO'", [company])
            con.execute("UPDATE local_people_positions SET company_id = '' WHERE position_title = 'Engineer'")
            con.execute("UPDATE local_person_profiles SET source_channels = 'gmail_msgvault,linkedin' WHERE person_id = ?", [P1])
            con.execute("ALTER TABLE local_person_profiles ALTER source_channels TYPE VARCHAR[] "
                        "USING string_split(source_channels, ',')")
            con.close()
            cloud = FakeCloud()
            sync_cloud.sync(root, cloud, log=lambda _: None)
            body = cloud.applied[0]
            ada = next(p for p in body["people"] if p["person_id"] == P1)
            self.assertEqual(sorted(s["source_channel"] for s in ada["sources"]), ["gmail", "linkedin"])
            self.assertEqual([c["id"] for c in body["companies"]], [company])

    def test_transient_failures_are_retried_and_client_errors_are_not(self):
        import urllib.error

        calls = []

        def flaky(path, data):
            calls.append(path)
            if len(calls) == 1:
                raise urllib.error.URLError("reset")
            return {"ok": 1}

        with mock.patch.object(sync_cloud.time, "sleep"):
            self.assertEqual(sync_cloud.call_with_retry(flaky, "/x", b"", lambda _: None), {"ok": 1})

            def bad(path, data):
                raise urllib.error.HTTPError(path, 400, "bad", {}, None)

            with self.assertRaises(urllib.error.HTTPError):
                sync_cloud.call_with_retry(bad, "/x", b"", lambda _: None)

    def test_http_413_halves_batch_and_preserves_removals(self):
        import urllib.error
        from packs.ingestion.primitives.refresh import daily

        self.assertEqual(sync_cloud.BATCH_PEOPLE, 100)
        self.assertGreaterEqual(daily.CLOUD_SYNC_TIMEOUT_SECONDS, 3 * 60 * 60)

        with tempfile.TemporaryDirectory() as tmp:
            cloud = FakeCloud()
            orig_call = cloud.__call__
            rejected = []

            def api(path, data):
                if path == "/v2/network-sync/apply":
                    body = json.loads(gzip.decompress(data))
                    if len(body["people"]) > 1:
                        rejected.append(len(body["people"]))
                        raise urllib.error.HTTPError(path, 413, "too large", {}, None)
                return orig_call(path, data)

            result = sync_cloud.sync(build_root(Path(tmp)), api, log=lambda _: None)
            self.assertEqual(rejected, [2])
            self.assertEqual([len(b["people"]) for b in cloud.applied], [1, 1])
            self.assertEqual(result["batches"], 2)

    def test_sync_emits_gmail_source_account_and_updates_fingerprint(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = build_root(Path(tmp))
            con = duckdb.connect(str(root / sync_cloud.INDEX_RELATIVE))
            con.execute("ALTER TABLE local_person_profiles ADD COLUMN source_artifacts VARCHAR")
            con.execute("UPDATE local_person_profiles SET primary_email = 'casey@example.com' WHERE person_id = ?", [P1])
            con.close()
            cloud = FakeCloud()
            sync_cloud.sync(root, cloud, log=lambda _: None)
            cloud.applied.clear()

            gmail_root = root / ".powerpacks" / "network-import" / "discover" / "gmail"
            personal_dir = gmail_root / "owner-personal.example"
            work_dir = gmail_root / "owner-work.example"
            personal_dir.mkdir(parents=True)
            work_dir.mkdir(parents=True)
            (gmail_root / "manifest.json").write_text(json.dumps({
                "children": [
                    {"account_email": "owner@personal.example", "artifact_dir": str(personal_dir)},
                    {"account_email": "owner@work.example", "artifact_dir": str(work_dir)},
                ]
            }))
            with (personal_dir / "gmail_contacts_aggregated.csv").open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=["email", "total_messages"])
                writer.writeheader()
                writer.writerow({"email": "casey@example.com", "total_messages": "7"})

            # CSV-only without canonical pipeline provenance MUST NOT invent source_account.
            result0 = sync_cloud.sync(root, cloud, log=lambda _: None)
            self.assertEqual((result0["upsert"], result0["remove"]), (0, 0))

            # Single canonically proven mailbox via source_artifacts -> emits source_account and upserts.
            con = duckdb.connect(str(root / sync_cloud.INDEX_RELATIVE))
            con.execute(
                "UPDATE local_person_profiles SET source_artifacts = ? WHERE person_id = ?",
                [json.dumps([str(personal_dir / "people.csv")]), P1],
            )
            con.close()
            result = sync_cloud.sync(root, cloud, log=lambda _: None)
            self.assertEqual((result["upsert"], result["remove"]), (1, 0))
            person = cloud.applied[0]["people"][0]
            self.assertEqual(person["person_id"], P1)
            by_channel = {s["source_channel"]: s for s in person["sources"]}
            self.assertEqual(by_channel["gmail"].get("source_account"), "owner@personal.example")
            self.assertNotIn("source_account", by_channel["linkedin"])

            # Proven across two mailboxes -> omits single source_account (no false attribution of
            # combined count to one mailbox), AND fingerprint still changes whenever secondary count changes.
            cloud.applied.clear()
            con = duckdb.connect(str(root / sync_cloud.INDEX_RELATIVE))
            con.execute(
                "UPDATE local_person_profiles SET source_artifacts = ? WHERE person_id = ?",
                [json.dumps([str(personal_dir / "people.csv"), str(work_dir / "people.csv")]), P1],
            )
            con.close()
            with (work_dir / "gmail_contacts_aggregated.csv").open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=["email", "total_messages"])
                writer.writeheader()
                writer.writerow({"email": "casey@example.com", "total_messages": "3"})
            result2 = sync_cloud.sync(root, cloud, log=lambda _: None)
            self.assertEqual(result2["upsert"], 1)
            by_channel2 = {s["source_channel"]: s for s in cloud.applied[0]["people"][0]["sources"]}
            self.assertNotIn("source_account", by_channel2["gmail"])

            cloud.applied.clear()
            with (work_dir / "gmail_contacts_aggregated.csv").open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=["email", "total_messages"])
                writer.writeheader()
                writer.writerow({"email": "casey@example.com", "total_messages": "9"})
            result3 = sync_cloud.sync(root, cloud, log=lambda _: None)
            self.assertEqual(result3["upsert"], 1)

    def test_sync_does_not_drop_interactions_on_partial_contact_email_split(self):
        import sqlite3

        with tempfile.TemporaryDirectory() as tmp:
            root = build_root(Path(tmp))
            gmail_root = root / ".powerpacks" / "network-import" / "discover" / "gmail"
            personal_dir = gmail_root / "owner-personal.example"
            work_dir = gmail_root / "owner-work.example"
            personal_dir.mkdir(parents=True)
            work_dir.mkdir(parents=True)
            (gmail_root / "manifest.json").write_text(json.dumps({
                "children": [
                    {"account_email": "owner@personal.example", "artifact_dir": str(personal_dir)},
                    {"account_email": "owner@work.example", "artifact_dir": str(work_dir)},
                ]
            }))
            with (personal_dir / "gmail_contacts_aggregated.csv").open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=["email", "total_messages"])
                writer.writeheader()
                writer.writerow({"email": "art1@example.com", "total_messages": "15"})
            with (work_dir / "gmail_contacts_aggregated.csv").open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=["email", "total_messages"])
                writer.writeheader()
                writer.writerow({"email": "art2@example.com", "total_messages": "15"})

            deep_dir = root / ".powerpacks" / "deep-context"
            deep_dir.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(str(deep_dir / "deep-context-v2.sqlite")) as sconn:
                sconn.execute("CREATE TABLE candidates (candidate_id TEXT, import_json TEXT)")
                sconn.execute("CREATE TABLE candidate_sources (candidate_id TEXT, source TEXT)")
                sconn.execute(
                    "INSERT INTO candidates VALUES (?, ?)",
                    ["cand-art1", json.dumps({"primary_email": "art1@example.com", "source_artifacts": [str(personal_dir / "people.csv")]})],
                )
                sconn.execute("INSERT INTO candidate_sources VALUES ('cand-art1', 'gmail_msgvault')")
                sconn.execute(
                    "INSERT INTO candidates VALUES (?, ?)",
                    ["cand-art2", json.dumps({"primary_email": "art2@example.com", "source_artifacts": [str(work_dir / "people.csv")]})],
                )
                sconn.execute("INSERT INTO candidate_sources VALUES ('cand-art2', 'gmail_msgvault')")

            con = duckdb.connect(str(root / sync_cloud.INDEX_RELATIVE))
            con.execute("ALTER TABLE local_person_profiles ADD COLUMN all_emails VARCHAR")
            con.execute(
                "UPDATE local_person_profiles SET primary_email = 'art1@example.com', "
                "all_emails = ?, interaction_counts = '{\"gmail\": 100}' WHERE person_id = ?",
                [json.dumps(["art1@example.com", "art2@example.com", "legacy@example.com"]), P1],
            )
            con.close()

            cloud = FakeCloud()
            sync_cloud.sync(root, cloud, log=lambda _: None)
            person = next(p for p in cloud.applied[0]["people"] if p["person_id"] == P1)
            gmail_sources = [s for s in person["sources"] if s["source_channel"] == "gmail"]
            self.assertEqual(len(gmail_sources), 1)
            self.assertEqual(gmail_sources[0]["total_interactions"], 100)
            self.assertNotIn("source_account", gmail_sources[0])

            # Single resolved mailbox + unresolved legacy Gmail candidate in the same family
            # MUST leave source_account unset rather than claiming all 100 aggregate interactions.
            cloud.applied.clear()
            with sqlite3.connect(str(deep_dir / "deep-context-v2.sqlite")) as sconn:
                sconn.execute("DELETE FROM candidates WHERE candidate_id = 'cand-art2'")
                sconn.execute("DELETE FROM candidate_sources WHERE candidate_id = 'cand-art2'")
                sconn.execute(
                    "INSERT INTO candidates VALUES (?, ?)",
                    ["cand-legacy", json.dumps({"primary_email": "legacy@example.com"})],
                )
                sconn.execute("INSERT INTO candidate_sources VALUES ('cand-legacy', 'gmail_msgvault')")
            con = duckdb.connect(str(root / sync_cloud.INDEX_RELATIVE))
            con.execute(
                "UPDATE local_person_profiles SET primary_email = 'art1@example.com', "
                "all_emails = ?, interaction_counts = '{\"gmail\": 100}' WHERE person_id = ?",
                [json.dumps(["art1@example.com", "legacy@example.com"]), P1],
            )
            con.close()
            sync_cloud.sync(root, cloud, log=lambda _: None)
            person2 = next(p for p in cloud.applied[0]["people"] if p["person_id"] == P1)
            gmail_sources2 = [s for s in person2["sources"] if s["source_channel"] == "gmail"]
            self.assertEqual(len(gmail_sources2), 1)
            self.assertEqual(gmail_sources2[0]["total_interactions"], 100)
            self.assertNotIn("source_account", gmail_sources2[0])

    def test_sync_excludes_deleted_and_human_skipped_slugs(self):
        from packs.ingestion.primitives.deep_context_v2.db import queries, queries_dedupe
        from packs.ingestion.primitives.deep_context_v2.db.store import open_store

        with tempfile.TemporaryDirectory() as tmp:
            root = build_root(Path(tmp))
            store_path = root / ".powerpacks" / STORE_RELATIVE_PATH
            store_path.unlink()
            conn = open_store(store_path)
            now = "2026-12-20T00:00:00Z"
            queries.upsert_candidates(
                conn,
                [
                    ("candidate:linkedin:1", "Ada L", 0, json.dumps({"linkedin_url": "https://www.linkedin.com/in/ada-l"}), now),
                    ("candidate:linkedin:2", "Bob K", 0, json.dumps({"linkedin_url": "https://www.linkedin.com/in/bob-k"}), now),
                ],
            )
            queries_dedupe.append_parent_rows(
                conn,
                [
                    ("candidate:linkedin:1", "li:1", "singleton", None, now),
                    ("candidate:linkedin:2", "li:2", "singleton", None, now),
                ],
            )
            # Ada is soft-deleted via deleted_parents; Bob has a legacy human Skip (even while still in families).
            conn.execute("INSERT INTO deleted_parents (parent_id, deleted_at) VALUES ('li:1', ?)", (now,))
            conn.execute(
                "INSERT INTO worth (candidate_id, worth, decided_by, reason, input_fingerprint, created_at) "
                "VALUES ('candidate:linkedin:2', 'no', 'human', 'human', NULL, ?)",
                (now,),
            )
            conn.execute(
                "INSERT INTO families (parent_id, public_identifier, linkedin_url, name, headline, title, company, "
                "location, profile_picture_url, source_channels, interaction_counts, last_interaction) "
                "VALUES ('li:2', 'bob-k', 'https://www.linkedin.com/in/bob-k', 'Bob K', '', '', '', '', '', 'linkedin', '{}', '')"
            )
            conn.commit()
            conn.close()

            cloud = FakeCloud()
            cloud.stored = {P1: "old-hash-1", P2: "old-hash-2"}
            result = sync_cloud.sync(root, cloud, log=lambda _: None)
            self.assertEqual((result["people"], result["upsert"], result["remove"]), (0, 0, 2))
            self.assertEqual(sorted(cloud.applied[0]["removed"]), sorted([P1, P2]))
            self.assertEqual(cloud.stored, {})


if __name__ == "__main__":
    unittest.main()
