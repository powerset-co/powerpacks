"""Tests for set people proxy, local company people_query filtering, and all-time experience temporal rules."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT / "packs/search/primitives/shared", ROOT / "packs/search/primitives/lib"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from packs.search.primitives.shared.search_common import apply_trait_currentness  # noqa: E402
from packs.shared.web import companies, set_people  # noqa: E402


class TemporalAndPeopleSearchTests(unittest.TestCase):
    def test_all_time_experience_trait_does_not_force_is_current_company(self) -> None:
        filters = apply_trait_currentness(
            {"sector_types": ["manufacturing_tech"]},
            [
                {"value": "Engineer", "temporal": "current", "meaning": "role"},
                {"value": "Industrial automation experience", "temporal": "all", "meaning": "experience"},
            ],
        )
        self.assertIs(filters.get("is_current_role"), True)
        self.assertNotIn("is_current_company", filters)

    def test_role_only_current_trait_does_not_cross_copy_onto_company(self) -> None:
        # Role and company temporal flags are strictly independent — a role trait
        # never cross-copies onto is_current_company.
        filters = apply_trait_currentness(
            {"company_names": ["Stripe"]},
            [{"value": "Software engineer", "temporal": "current", "meaning": "role"}],
        )
        self.assertIs(filters.get("is_current_role"), True)
        self.assertNotIn("is_current_company", filters)

        # Explicit company temporal sets is_current_company without cross-copying onto role.
        company_cur = apply_trait_currentness(
            {"company_names": ["Stripe"]},
            [{"value": "Works at Stripe", "temporal": "current", "meaning": "company"}],
        )
        self.assertNotIn("is_current_role", company_cur)
        self.assertIs(company_cur.get("is_current_company"), True)

    def test_local_company_people_query_filters_current_and_past_before_paging(self) -> None:
        class FakeStore:
            def filter_only_rows_for_namespace(self, namespace, filters, attrs):
                if namespace == "companies":
                    return [{"id": "c1", "company_name": "Thumbtack", "people_count": 3}]
                if namespace == "people":
                    return [
                        {"company_id": "c1", "person_id": "p1", "position_title": "Engineer", "is_current": True, "start_date_epoch": 1700000000, "tenure_years": 2.0},
                        {"company_id": "c1", "person_id": "p2", "position_title": "Designer", "is_current": True, "start_date_epoch": 1700000000, "tenure_years": 1.0},
                        {"company_id": "c1", "person_id": "p3", "position_title": "CTO", "is_current": False, "start_date_epoch": 1500000000, "end_date_epoch": 1600000000, "tenure_years": 4.2},
                    ]
                if namespace == "profiles":
                    return [
                        {"person_id": "p1", "full_name": "Vijay Raghavan"},
                        {"person_id": "p2", "full_name": "Alex Mercer"},
                        {"person_id": "p3", "full_name": "Raghavendra Prabhu"},
                    ]
                return []

        req = companies._SearchRequest(
            scope="local",
            id="c1",
            include_people=True,
            position_type="all",
            people_limit=2,
            people_offset=0,
            people_query="rag",
        )
        out = companies._search_local(req, FakeStore())
        company = out["companies"][0]
        self.assertEqual(company["people_count"], 2)
        self.assertEqual([p["id"] for p in company["people"]], ["p1", "p3"])
        self.assertEqual([p["is_current"] for p in company["people"]], [True, False])

    def test_set_people_proxies_list_and_person_detail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(set_people, "_get", return_value={"totalCount": 1, "leads": []}) as mock_get:
                set_people.list_people(root, "set-1", search="raghavendra", page=1, page_size=25)
                mock_get.assert_called_once_with(root, "/v2/set-contacts/set-1?page=1&page_size=25&search=raghavendra")
            with patch.object(set_people, "_get", return_value={"id": "p1"}) as mock_get:
                set_people.person_detail(root, "p1")
                mock_get.assert_called_once_with(root, "/v2/contacts/person/p1")

    def test_local_person_detail_reads_duckdb_by_id_or_slug_and_enriches_company_metadata(self) -> None:
        import json
        import duckdb

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / ".powerpacks" / "search-index" / "local-search.duckdb"
            db_path.parent.mkdir(parents=True, exist_ok=True)
            with duckdb.connect(str(db_path)) as conn:
                conn.execute(
                    """
                    CREATE TABLE local_companies (
                        id VARCHAR,
                        company_name VARCHAR,
                        logo_url VARCHAR,
                        headcount BIGINT,
                        funding_total DOUBLE,
                        funding_stage INTEGER,
                        website_domain VARCHAR,
                        linkedin_url VARCHAR
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO local_companies VALUES
                    ('c-acme', 'Example Health', 'https://cdn.example/health.png', 900, 125000000.0, 6, 'health.example', 'https://linkedin.com/company/example-health'),
                    ('c-bot', 'Example Robotics', 'https://cdn.example/robotics.png', 250, 0.0, 0, '', '')
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE local_person_profiles (
                        person_id VARCHAR,
                        full_name VARCHAR,
                        headline VARCHAR,
                        summary VARCHAR,
                        location_raw VARCHAR,
                        public_identifier VARCHAR,
                        linkedin_url VARCHAR,
                        profile_picture_url VARCHAR,
                        hydrated_context VARCHAR
                    )
                    """
                )
                hc = {
                    "person_id": "p-morgan",
                    "name": "Morgan Example",
                    "headline": "VP of Engineering at Example Health",
                    "location": "Springfield, CA",
                    "summary": "Engineering leader.",
                    "positions": [
                        {
                            "title": "CTO",
                            "company_name": "Example Robotics",
                            "company_id": "c-bot",
                            "is_current": False,
                            "start_date": "2020-12-01",
                            "end_date": "2023-06-01",
                        },
                        {
                            "position_title": "VP of Engineering",
                            "company_name": "Example Health",
                            "company_id": "c-acme",
                            "is_current": True,
                            "start_date": "2026-03-01",
                            "company_headcount": 0,
                        },
                    ],
                    "education": [
                        {
                            "school_name": "State University",
                            "degree": "MS",
                            "field_of_study": "Computer Science",
                            "start_year": 2001,
                            "end_year": 2002,
                        }
                    ],
                }
                conn.execute(
                    "INSERT INTO local_person_profiles VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        "p-morgan",
                        "Morgan Example",
                        "VP of Engineering at Example Health",
                        "Engineering leader.",
                        "Springfield, CA",
                        "morgan-example",
                        "https://www.linkedin.com/in/morgan-example/",
                        None,
                        json.dumps(hc),
                    ],
                )

            by_id = set_people.person_detail(root, "p-morgan", scope="local")
            positions = by_id["hydrated_context"]["positions"]
            # Current role sorts first and receives decoded company metadata from local_companies.
            self.assertEqual(positions[0]["title"], "VP of Engineering")
            self.assertEqual(positions[0]["company_logo_url"], "https://cdn.example/health.png")
            self.assertEqual(positions[0]["company_headcount"], 900)
            self.assertEqual(positions[0]["company_funding_total"], 125000000.0)
            self.assertEqual(positions[0]["company_stage"], "SERIES_D")
            self.assertEqual(positions[0]["company_domain"], "health.example")
            # Funding stage 0 (VENTURE_UNKNOWN) does not leak as "0".
            self.assertIsNone(positions[1]["company_stage"])
            self.assertIsNone(positions[1]["company_funding_total"])

            by_slug = set_people.person_detail(root, "", scope="local", public_identifier="MORGAN-EXAMPLE")
            self.assertEqual(by_slug["id"], "p-morgan")
            self.assertEqual(by_slug["hydrated_context"]["education"][0]["school_name"], "State University")
            self.assertEqual(set_people.extract_linkedin_slug("jordan-%c3%a9xample"), "jordan-éxample")

            with self.assertRaises(KeyError):
                set_people.person_detail(root, "missing-person", scope="local")

    def test_person_detail_attaches_local_relationship_timeline_for_local_scope_only(self) -> None:
        import json
        import duckdb
        from packs.ingestion.primitives.deep_context_v2.db.store import open_store, store_path
        from packs.ingestion.primitives.deep_context_v2.synthesize.facts import (
            EmployerFact,
            NotableEvent,
            OwnedIdentifiers,
            SharedContextFact,
            SynthesizedFacts,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_root = root / ".powerpacks"
            db_path = data_root / "search-index" / "local-search.duckdb"
            db_path.parent.mkdir(parents=True, exist_ok=True)
            with duckdb.connect(str(db_path)) as conn:
                conn.execute(
                    "CREATE TABLE local_person_profiles ("
                    "person_id VARCHAR, full_name VARCHAR, headline VARCHAR, summary VARCHAR, "
                    "location_raw VARCHAR, public_identifier VARCHAR, linkedin_url VARCHAR, "
                    "profile_picture_url VARCHAR, hydrated_context VARCHAR)"
                )
                conn.execute(
                    "INSERT INTO local_person_profiles VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        "p-morgan",
                        "Morgan Example",
                        "VP Engineering at Example Health",
                        "Builder.",
                        "Springfield, CA",
                        "morgan-example",
                        "https://www.linkedin.com/in/morgan-example",
                        None,
                        json.dumps({"person_id": "p-morgan", "name": "Morgan Example", "positions": [], "education": []}),
                    ],
                )

            with open_store(store_path(data_root)) as sconn:
                # Seed a deleted duplicate family with the same slug AND a live family so we prove
                # deleted rows never shadow live families.
                sconn.execute(
                    "INSERT INTO families (parent_id, public_identifier, linkedin_url, name, headline, title, "
                    "company, location, profile_picture_url, source_channels, interaction_counts, last_interaction) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        "li:000-deleted", "morgan-example", "https://www.linkedin.com/in/morgan-example",
                        "Morgan Example", "", "", "", "Springfield, CA", "", "gmail_msgvault", '{"gmail":1}', "",
                    ],
                )
                sconn.execute("INSERT INTO deleted_parents VALUES ('li:000-deleted', '2026-10-01T00:00:00Z')")

                sconn.execute(
                    "INSERT INTO families (parent_id, public_identifier, linkedin_url, name, headline, title, "
                    "company, location, profile_picture_url, source_channels, interaction_counts, last_interaction) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        "li:42", "morgan-example", "https://www.linkedin.com/in/morgan-example",
                        "Morgan Example", "VP Engineering", "VP Engineering", "Example Health",
                        "Springfield, CA", "", "gmail_msgvault,linkedin", '{"gmail":8}', "2026-11-01T00:00:00Z",
                    ],
                )
                sconn.execute(
                    "INSERT INTO candidates (candidate_id, display_name, is_owner, import_json, imported_at) "
                    "VALUES ('cand:1', 'Morgan Example', 0, '{}', '2026-10-01T00:00:00Z')"
                )
                sconn.execute(
                    "INSERT INTO candidate_parent (candidate_id, parent_id, reason, created_at) "
                    "VALUES ('cand:1', 'li:42', 'singleton', '2026-10-01T00:00:00Z')"
                )
                sconn.execute(
                    "INSERT INTO candidate_identifiers (candidate_id, kind, normalized_value, display_value) "
                    "VALUES ('cand:1', 'email', 'morgan@example.com', 'morgan@example.com')"
                )
                sample_facts = SynthesizedFacts(
                    canonical_name="Morgan Example",
                    aliases=(),
                    employers=(EmployerFact("Example Robotics", "CTO", "past"),),
                    title="VP Engineering",
                    school="State University",
                    field_of_study="Computer Science",
                    location="Springfield, CA",
                    relationship_to_owner="Former engineering colleague from Example Robotics.",
                    relationship_category="colleague",
                    topics=("robotics", "engineering leadership"),
                    notable_events=(NotableEvent("2026-09-15", "Caught up over coffee about robotics hiring."),),
                    identifiers=(),
                    owned_identifiers=OwnedIdentifiers(("morgan@example.com",), (), ()),
                    shared_context=(SharedContextFact("Example Robotics", "Worked on warehouse autonomy together.", "direct"),),
                    confidence=0.9,
                    is_owner=False,
                )
                sconn.execute(
                    "INSERT INTO facts (candidate_id, facts_json, input_fingerprint, model, reasoning_effort, synthesized_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    ["cand:1", json.dumps(sample_facts.to_payload()), "h1", "mock", "low", "2026-10-01T00:00:00Z"],
                )
                sconn.execute(
                    "INSERT INTO person_labels (candidate_id, public_identifier, full_name, worth, flag, "
                    "labels_json, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [
                        "cand:1", "morgan-example", "Morgan Example", "yes", "",
                        json.dumps({"relationship_kind": "acquaintance", "warmth": 2.65}),
                        "2026-10-01T00:00:00Z",
                    ],
                )
                sconn.execute(
                    "INSERT INTO person_tags (candidate_id, tags, relationship_kind, name, name_updated_at, note, updated_at) "
                    "VALUES ('cand:1', 'advisor|robotics', 'colleague', NULL, '', 'Great robotics reference', '2026-10-01T00:00:00Z')"
                )
                sconn.commit()

            # 1) Local scope attaches full local_context (human relationship choice wins over machine label)
            local_out = set_people.person_detail(root, "p-morgan", scope="local")
            ctx = local_out["local_context"]
            self.assertEqual(ctx["parent_id"], "li:42")
            self.assertEqual(ctx["relationship_kind"], "colleague")
            self.assertEqual(ctx["relationship_kind_source"], "human")
            self.assertEqual(ctx["warmth"], 2.65)
            self.assertIn("Former engineering colleague", ctx["relationship_to_owner"])
            self.assertEqual(ctx["events"], [{"date": "2026-09-15", "summary": "Caught up over coffee about robotics hiring."}])
            self.assertEqual(ctx["topics"], ["robotics", "engineering leadership"])
            self.assertEqual(ctx["tags"], ["advisor", "robotics"])
            self.assertEqual(ctx["note"], "Great robotics reference")
            self.assertEqual(ctx["emails"], ["morgan@example.com"])

            # 2) Cloud scope NEVER attaches local_context even when slug matches this Mac's local network
            cloud_profile = {
                "id": "cloud-uuid-1",
                "full_name": "Morgan Example",
                "public_identifier": "morgan-example",
                "hydrated_context": {"positions": [], "education": []},
            }
            with patch.object(set_people, "_get", return_value=dict(cloud_profile)):
                cloud_out = set_people.person_detail(root, "cloud-uuid-1", scope="set-123")
            self.assertNotIn("local_context", cloud_out)

            # 3) Cloud person NOT in local network also omits local_context
            stranger_profile = {
                "id": "cloud-uuid-2",
                "full_name": "Taylor Outsider",
                "public_identifier": "taylor-outsider",
                "hydrated_context": {"positions": [], "education": []},
            }
            with patch.object(set_people, "_get", return_value=dict(stranger_profile)):
                stranger_out = set_people.person_detail(root, "cloud-uuid-2", scope="set-123")
            self.assertNotIn("local_context", stranger_out)

            # 4) Email-only local profile without LinkedIn slug resolves via JSON-array all_emails fallback
            with duckdb.connect(str(db_path)) as conn:
                conn.execute("ALTER TABLE local_person_profiles ADD COLUMN primary_email VARCHAR")
                conn.execute("ALTER TABLE local_person_profiles ADD COLUMN all_emails VARCHAR")
                conn.execute(
                    "INSERT INTO local_person_profiles VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        "p-email-only",
                        "Morgan Example",
                        "",
                        "",
                        "",
                        "",
                        "",
                        None,
                        json.dumps({"person_id": "p-email-only", "name": "Morgan Example", "positions": [], "education": []}),
                        "",
                        json.dumps(["alt@example.com", "morgan@example.com"]),
                    ],
                )
            email_only_out = set_people.person_detail(root, "p-email-only", scope="local")
            self.assertEqual(email_only_out["local_context"]["parent_id"], "li:42")


if __name__ == "__main__":
    unittest.main()
