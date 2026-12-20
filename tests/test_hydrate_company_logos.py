import tempfile
import unittest
from pathlib import Path

import duckdb

from packs.search.primitives.hydrate_people.hydrate_people import (
    attach_company_logos,
    attach_company_metadata,
    fetch_local_person_batch,
    local_position,
)
from packs.search.primitives.lib.powerpacks_contracts import assert_columns_in_contract, normalize_hydrated_context


class AttachCompanyLogosTest(unittest.TestCase):
    def test_copies_logo_from_local_companies_by_company_id(self):
        conn = duckdb.connect(":memory:")
        conn.execute("create table local_companies(id varchar, company_name varchar, logo_url varchar)")
        conn.execute("insert into local_companies values ('c1', 'Roblox', 'https://x/roblox.png'), ('c2', 'Blank', '')")
        rows = [
            {"person_id": "p1", "company_id": "c1", "company_name": "Roblox"},
            {"person_id": "p1", "company_id": "c2", "company_name": "Blank"},
            {"person_id": "p1", "company_name": "No id"},
        ]
        attach_company_logos(conn, rows)
        self.assertEqual([row.get("company_logo_url") for row in rows], ["https://x/roblox.png", None, None])
        self.assertEqual(local_position(rows[0])["company_logo_url"], "https://x/roblox.png")

    def test_no_companies_table_leaves_rows_alone(self):
        conn = duckdb.connect(":memory:")
        rows = [{"person_id": "p1", "company_id": "c1"}]
        attach_company_logos(conn, rows)
        self.assertNotIn("company_logo_url", rows[0])

    def test_attaches_all_company_metadata_on_read_only_connection(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "local-search.duckdb"
            with duckdb.connect(str(db_path)) as conn:
                conn.execute(
                    """
                    CREATE TABLE local_companies (
                        id VARCHAR,
                        company_name VARCHAR,
                        logo_url VARCHAR,
                        website_domain VARCHAR,
                        linkedin_url VARCHAR,
                        description VARCHAR,
                        headcount BIGINT,
                        stage VARCHAR,
                        funding_stage VARCHAR,
                        funding_total DOUBLE,
                        sector_types VARCHAR[],
                        entity_types VARCHAR[]
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO local_companies VALUES (
                        'c1', 'Acme AI', 'https://x/acme.png', 'acme.ai',
                        'https://linkedin.com/company/acme', 'Builds widgets',
                        120, '', 'Series B', 45000000, ['ai'], ['startup']
                    )
                    """
                )
            with duckdb.connect(str(db_path), read_only=True) as ro_conn:
                rows = [{
                    "person_id": "p1",
                    "company_id": "c1",
                    "company_name": "",
                    "company_headcount": 0,
                    "company_funding_total": 0,
                    "company_sector_types": [],
                    "company_entity_types": [],
                }]
                attach_company_metadata(ro_conn, rows)
            self.assertEqual(rows[0]["company_logo_url"], "https://x/acme.png")
            self.assertEqual(rows[0]["company_name"], "Acme AI")
            self.assertEqual(rows[0]["company_domain"], "acme.ai")
            self.assertEqual(rows[0]["company_linkedin_url"], "https://linkedin.com/company/acme")
            self.assertEqual(rows[0]["company_description"], "Builds widgets")
            self.assertEqual(rows[0]["company_headcount"], 120)
            self.assertEqual(rows[0]["company_stage"], "Series B")
            self.assertEqual(rows[0]["company_funding_total"], 45000000)
            self.assertEqual(rows[0]["company_sector_types"], ["ai"])
            self.assertEqual(rows[0]["company_entity_types"], ["startup"])

    def test_fetch_local_person_batch_backfills_existing_duckdb_company_metadata(self):
        import json

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "local-search.duckdb"
            stale_context = {
                "person_id": "p1",
                "name": "Ada Lovelace",
                "headline": "",
                "summary": "",
                "positions": [{
                    "id": "legacy-pos-id",
                    "position_id": "pos-1",
                    "title": "VP Engineering",
                    "position_title": "VP Engineering",
                    "company": "Acme AI",
                    "company_name": "Acme AI",
                    "company_id": "c1",
                    "company_domain": "",
                    "company_headcount": 0,
                    "company_logo_url": "",
                    "city": "SF",
                    "state": "CA",
                    "country": "US",
                    "location": "SF, CA, US",
                    "tenure_years": 2.5,
                    "is_current": True,
                }],
                "education": [{
                    "id": "edu-1",
                    "school_name": "Stanford",
                    "degree": "BS",
                    "degree_normalized": "bachelors",
                    "field_of_study": "CS",
                    "start_year": 2010,
                    "end_year": 2014,
                    "graduation_year": 2014,
                    "canonical_education_id": "canon-1",
                }],
            }
            with duckdb.connect(str(db_path)) as conn:
                conn.execute(
                    """
                    CREATE TABLE local_person_profiles (
                        person_id VARCHAR, full_name VARCHAR, hydrated_context JSON,
                        linkedin_followers BIGINT, linkedin_connections BIGINT,
                        x_twitter_handle VARCHAR, ig_handle VARCHAR, ig_followers BIGINT,
                        total_interactions BIGINT
                    )
                    """
                )
                conn.execute(
                    "INSERT INTO local_person_profiles VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    ["p1", "Ada Lovelace", json.dumps(stale_context), 1500, 900, "", "ada_ig", 300, 5],
                )
                conn.execute(
                    """
                    CREATE TABLE local_companies (
                        id VARCHAR, company_name VARCHAR, logo_url VARCHAR,
                        website_domain VARCHAR, description VARCHAR, headcount BIGINT,
                        linkedin_url VARCHAR, stage VARCHAR, funding_total DOUBLE,
                        sector_types VARCHAR[], entity_types VARCHAR[]
                    )
                    """
                )
                conn.execute(
                    """
                    INSERT INTO local_companies VALUES (
                        'c1', 'Acme AI', 'https://x/acme.png', 'acme.ai',
                        'Builds widgets', 250, 'https://linkedin.com/company/acme',
                        'Series A', 12000000, ['ai'], ['startup']
                    )
                    """
                )
            raw_rows = fetch_local_person_batch(str(db_path), ["p1"])
            self.assertEqual(len(raw_rows), 1)
            normalized = normalize_hydrated_context(raw_rows[0])
            self.assertIsNone(normalized["headline"])
            self.assertIsNone(normalized["summary"])
            self.assertIsNone(normalized["x_twitter_handle"])
            self.assertEqual(normalized["linkedin_followers"], 1500)
            self.assertEqual(normalized["linkedin_connections"], 900)
            self.assertEqual(normalized["instagram_handle"], "ada_ig")
            self.assertEqual(normalized["instagram_followers"], 300)
            pos = normalized["positions"][0]
            self.assertEqual(pos["company_domain"], "acme.ai")
            self.assertEqual(pos["company_headcount"], 250)
            self.assertEqual(pos["company_logo_url"], "https://x/acme.png")
            self.assertEqual(pos["company_description"], "Builds widgets")
            self.assertEqual(pos["company_funding_total"], 12000000)
            for legacy in ("id", "title", "company", "city", "state", "country", "location", "tenure_years"):
                self.assertNotIn(legacy, pos)
            self.assertEqual(pos["position_id"], "pos-1")
            self.assertEqual(
                set(normalized["education"][0].keys()),
                {"school_name", "degree", "field_of_study", "start_year", "end_year"},
            )

    def test_attach_company_metadata_decodes_integer_funding_stage_codes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "local-search.duckdb"
            with duckdb.connect(str(db_path)) as conn:
                conn.execute("CREATE TABLE local_companies (id VARCHAR, stage VARCHAR, funding_stage INTEGER)")
                conn.execute(
                    "INSERT INTO local_companies VALUES ('c-a', '', 3), ('c-b', NULL, 4), ('c-u', '', 0)"
                )
            with duckdb.connect(str(db_path), read_only=True) as ro_conn:
                rows = [
                    {"company_id": "c-a", "company_stage": ""},
                    {"company_id": "c-b", "company_stage": None},
                    {"company_id": "c-u", "company_stage": None},
                ]
                attach_company_metadata(ro_conn, rows)
            self.assertEqual(rows[0]["company_stage"], "SERIES_A")
            self.assertEqual(rows[1]["company_stage"], "SERIES_B")
            self.assertIsNone(rows[2]["company_stage"])

    def test_incremental_company_only_update_refreshes_backfilled_positions_without_clobbering_explicit(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "build_local_duckdb_shim",
            Path(__file__).resolve().parents[1] / "scripts" / "build-local-duckdb-shim.py",
        )
        assert spec and spec.loader
        shim = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(shim)

        with tempfile.TemporaryDirectory() as tmpdir:
            run_dir = Path(tmpdir)
            records = run_dir / "records"
            records.mkdir(parents=True, exist_ok=True)
            pos_path = records / "people.records.parquet"
            co_path = records / "companies.records.parquet"
            with duckdb.connect(str(run_dir / "local-search.duckdb")) as con:
                con.execute(
                    """
                    CREATE TABLE _src_pos AS
                    SELECT 'pos-1' AS id, 'p1' AS person_id, 'c1' AS company_id, 0::BIGINT AS company_headcount
                    UNION ALL
                    SELECT 'pos-2' AS id, 'p2' AS person_id, 'c1' AS company_id, 99::BIGINT AS company_headcount
                    """
                )
                con.execute(f"COPY _src_pos TO '{pos_path}' (FORMAT PARQUET)")
                con.execute("DROP TABLE _src_pos")
                con.execute("CREATE TABLE local_companies (id VARCHAR, company_name VARCHAR, headcount BIGINT)")
                con.execute("INSERT INTO local_companies VALUES ('c1', 'Example Co', 10)")
                con.execute("CREATE TABLE local_people_positions AS SELECT * FROM read_parquet(?)", [str(pos_path)])

                shim.postprocess_cross_tables(con)
                first = dict(con.execute("SELECT id, company_headcount FROM local_people_positions").fetchall())
                self.assertEqual(first, {"pos-1": 10, "pos-2": 99})

                # Company-only update changes headcount 10 -> 20 while position parquet is unchanged.
                con.execute("UPDATE local_companies SET headcount = 20 WHERE id = 'c1'")
                reloaded = shim.reload_positions_for_companies(con, pos_path, ["c1"], "op-1")
                self.assertEqual(reloaded, 2)
                shim.postprocess_cross_tables(con)
                second = dict(con.execute("SELECT id, company_headcount FROM local_people_positions").fetchall())
                self.assertEqual(second, {"pos-1": 20, "pos-2": 99})


class CompanyLogoContractTest(unittest.TestCase):
    def test_remote_logo_query_columns_are_in_the_companies_contract(self):
        assert_columns_in_contract("companies", ["id", "logo_url"])


if __name__ == "__main__":
    unittest.main()
