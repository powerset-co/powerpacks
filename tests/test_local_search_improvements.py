"""Tests for Phase 1 & 2 local DuckDB search improvements and prior ordering."""
from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for rel in ("", "packs/search/primitives/local", "packs/search/primitives/shared", "packs/search/primitives/lib"):
    p = str(ROOT / rel) if rel else str(ROOT)
    if p not in sys.path:
        sys.path.insert(0, p)

import duckdb  # noqa: E402
import local_search_backend  # noqa: E402
from local_duckdb_store import LocalDuckDBSearchStore  # noqa: E402
from packs.indexing.lib.people import build_roles  # noqa: E402


class LocalSearchImprovementsTests(unittest.TestCase):
    def _make_db(self, tmp: Path) -> Path:
        db_path = tmp / "test-local.duckdb"
        conn = duckdb.connect(str(db_path))
        conn.execute("""
            CREATE TABLE local_people_positions (
                id VARCHAR, base_id VARCHAR, person_id VARCHAR, position_id VARCHAR,
                position_title VARCHAR, city VARCHAR, state VARCHAR, country VARCHAR,
                seniority_band VARCHAR, is_current BOOLEAN, total_years_experience DOUBLE,
                company_id VARCHAR, company_funding_total DOUBLE, company_headcount BIGINT,
                company_stage VARCHAR, company_domain VARCHAR,
                phrase_tokens VARCHAR[], word_tokens VARCHAR[], vector FLOAT[]
            )
        """)
        conn.execute("""
            CREATE TABLE local_person_profiles (
                id VARCHAR, person_id VARCHAR, base_id VARCHAR, full_name VARCHAR,
                city VARCHAR, state VARCHAR, country VARCHAR,
                linkedin_url VARCHAR, public_profile_url VARCHAR, summary VARCHAR,
                total_interactions BIGINT, last_interaction VARCHAR, source_channels VARCHAR[],
                linkedin_followers BIGINT, linkedin_connections BIGINT, x_twitter_followers BIGINT
            )
        """)
        conn.execute("""
            CREATE TABLE local_person_taste (
                linkedin_url VARCHAR, scoring_mode VARCHAR, score DOUBLE
            )
        """)
        conn.execute("""
            CREATE TABLE local_summaries (
                id VARCHAR, person_id VARCHAR, base_id VARCHAR,
                summary VARCHAR, summary_tokens VARCHAR[], word_tokens VARCHAR[],
                tech_skills VARCHAR[], vector FLOAT[]
            )
        """)
        # Legacy unstemmed phrase_tokens + multi-position person with low UUID vs high-taste person with high UUID
        conn.execute("""
            INSERT INTO local_people_positions VALUES
            ('aaa-0', 'aaa', 'aaa', 'aaa-0', 'Director of Engineering, Games Platform', 'San Francisco', 'CA', 'US', 'director', true, 10.0, 'c1', 1000000.0, 20, 'seed', 'low.com',
             ['director of engineering, games platform', 'netflix'], ['director', 'engineering', 'games', 'platform'], [1.0, 0.0, 0.0]),
            ('aaa-1', 'aaa', 'aaa', 'aaa-1', 'Software Engineer', 'San Francisco', 'CA', 'US', 'mid', false, 10.0, 'c1', 1000000.0, 20, 'seed', 'low.com',
             ['software engineer'], ['software', 'engineer'], [0.5, 0.5, 0.0]),
            ('zzz-0', 'zzz', 'zzz', 'zzz-0', 'VP of Engineering', 'San Francisco', 'CA', 'US', 'vice-president', true, 14.0, 'c2', 500000000.0, 5000, 'public', 'top.com',
             ['vp of engin', 'vp', 'engin'], ['vp', 'engineering'], [0.0, 1.0, 0.0])
        """)
        conn.execute("""
            INSERT INTO local_person_profiles VALUES
            ('aaa', 'aaa', 'aaa', 'Low Taste', 'San Francisco', 'CA', 'US', 'https://linkedin.com/in/low', 'https://linkedin.com/in/low', 'Builds games', 0, NULL, ['linkedin'], 100, 100, 0),
            ('zzz', 'zzz', 'zzz', 'High Taste', 'San Francisco', 'CA', 'US', 'https://linkedin.com/in/top', 'https://linkedin.com/in/top', 'Led infra and speaks Mandarin fluently', 120, '2026-12-01T00:00:00Z', ['gmail', 'imessage', 'linkedin'], 25000, 500, 10000),
            ('student-0pos', 'student-0pos', 'student-0pos', 'Stanford Student', 'Palo Alto', 'CA', 'US', 'https://linkedin.com/in/student', 'https://linkedin.com/in/student', 'CS PhD student', 5, '2026-11-15T00:00:00Z', ['gmail'], 500, 300, 0)
        """)
        conn.execute("""
            INSERT INTO local_person_taste VALUES
            ('https://linkedin.com/in/low', 'employee', 3.0),
            ('https://linkedin.com/in/top', 'employee', 9.2)
        """)
        conn.execute("""
            INSERT INTO local_summaries VALUES
            ('aaa', 'aaa', 'aaa', 'Builds games', ['builds', 'games'], ['builds', 'games'], ['c++'], [1.0, 0.0, 0.0]),
            ('zzz', 'zzz', 'zzz', 'Led infra and speaks Mandarin fluently', ['led', 'infra', 'speaks', 'mandarin', 'fluently'], ['led', 'infra', 'speaks', 'mandarin'], ['rust'], [0.0, 1.0, 0.0])
        """)
        conn.close()
        return db_path

    def test_legacy_unstemmed_phrase_tokens_match_stemmed_query(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = self._make_db(Path(td))
            store = LocalDuckDBSearchStore(str(db_path))
            rows = asyncio.run(store.hybrid_role_rows(
                {"bm25_queries": ["director of engineering"]},
                ("country", "Eq", "US"),
                top_k=5,
                include_attributes=["base_id", "position_title"],
            ))
            self.assertTrue(rows)
            self.assertEqual(rows[0]["person_id"], "aaa")

    def test_filter_only_orders_by_prior_at_person_grain(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = self._make_db(Path(td))
            store = LocalDuckDBSearchStore(str(db_path))
            # Even though 'aaa' sorts before 'zzz' by UUID and has 2 positions,
            # 'zzz' has Taste 9.2 + 120 interactions so must rank #1 at person grain.
            rows = store.filter_only_people_rows(("country", "Eq", "US"), ["base_id", "position_title"], max_results=10)
            self.assertEqual([r["base_id"] for r in rows], ["zzz", "aaa"])
            self.assertGreater(rows[0]["prior_score"], rows[1]["prior_score"])

    def test_zero_position_student_shortcut_keeps_student(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = self._make_db(Path(td))
            prev = local_search_backend.explicit_local_backend_path()
            local_search_backend.configure_local_backend(db_path)
            try:
                rows = asyncio.run(local_search_backend.hybrid_role_rows(
                    {"base_candidate_ids": ["student-0pos", "aaa"]},
                    ("base_id", "In", ["student-0pos", "aaa"]),
                    top_k=10,
                    include_attributes=["base_id"],
                ))
            finally:
                local_search_backend.configure_local_backend(prev)
            self.assertEqual({r["person_id"] for r in rows}, {"student-0pos", "aaa"})

    def test_summary_search_sql_handles_non_role_bio_query(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = self._make_db(Path(td))
            store = LocalDuckDBSearchStore(str(db_path))
            rows = store.summary_search_rows(
                {"query": "speaks Mandarin", "query_embedding": [0.0, 1.0, 0.0]},
                ("country", "Eq", "US"),
                top_k=5,
                include_attributes=["base_id"],
            )
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["person_id"], "zzz")

    def test_legacy_single_word_title_auto_stems(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = self._make_db(Path(td))
            conn = duckdb.connect(str(db_path))
            conn.execute("""
                INSERT INTO local_people_positions VALUES
                ('single-0', 'single', 'single', 'single-0', 'Engineer', 'San Francisco', 'CA', 'US', 'mid', true, 5.0, 'c1', 1000000.0, 20, 'seed', 'stripe.com',
                 ['engineer', 'stripe'], ['engineer'], [0.0, 0.0, 1.0])
            """)
            conn.execute("""
                INSERT INTO local_person_profiles VALUES
                ('single', 'single', 'single', 'Single Word', 'San Francisco', 'CA', 'US', 'https://linkedin.com/in/single', 'https://linkedin.com/in/single', 'Engineer at Stripe', 2, '2026-11-01T00:00:00Z', ['linkedin'], 200, 150, 0)
            """)
            conn.close()
            store = LocalDuckDBSearchStore(str(db_path))
            rows = asyncio.run(store.hybrid_role_rows(
                {"bm25_queries": ["engineers"]},
                ("country", "Eq", "US"),
                top_k=5,
                include_attributes=["base_id", "position_title"],
            ))
            self.assertTrue(any(r["person_id"] == "single" for r in rows))

    def test_local_shortcut_not_taken_when_extra_filters_exist(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = self._make_db(Path(td))
            prev = local_search_backend.explicit_local_backend_path()
            local_search_backend.configure_local_backend(db_path)
            try:
                # student-0pos has no row in local_people_positions; adding a country filter
                # on top of base_candidate_ids must evaluate the country filter rather than
                # blindly returning all base_candidate_ids.
                rows = asyncio.run(local_search_backend.hybrid_role_rows(
                    {"base_candidate_ids": ["student-0pos", "aaa", "zzz"]},
                    ("And", [("base_id", "In", ["student-0pos", "aaa", "zzz"]), ("country", "Eq", "UK")]),
                    top_k=10,
                    include_attributes=["base_id"],
                ))
            finally:
                local_search_backend.configure_local_backend(prev)
            self.assertEqual(rows, [])

    def test_execute_role_search_filter_only_keeps_prior_order_with_raw_query(self):
        from types import SimpleNamespace
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "execute_role_search_under_test",
            ROOT / "packs/search/primitives/execute_role_search/execute_role_search.py",
        )
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as td:
            db_path = self._make_db(Path(td))
            prev = mod.local_search_backend.explicit_local_backend_path()
            mod.local_search_backend.configure_local_backend(db_path)
            try:
                out = asyncio.run(mod.run(SimpleNamespace(
                    state=None,
                    payload_json='{"query": "Builds games", "countries": ["US"]}',
                    env_file=None,
                    top_k=10,
                    limit=10,
                    write_state=False,
                    write_artifact=False,
                    extra_candidates_json=None,
                )))
            finally:
                mod.local_search_backend.configure_local_backend(prev)
            # Even though 'aaa' matches "Builds games" in summaries, filter-only must NOT run
            # summary search or RRF and must keep high-prior 'zzz' ranked #1.
            self.assertEqual(out["verticals"]["summary"]["row_count"], 0)
            self.assertEqual(out["candidate_ids"], ["zzz", "aaa"])

    def test_indexing_emits_stemmed_phrase_tokens(self):
        person = {
            "id": "p-1",
            "full_name": "Jane Doe",
            "work_experiences": [
                {"title": "Director of Engineering, Games Platform", "company_name": "Netflix", "is_current": True}
            ],
        }
        rows = build_roles([person])
        self.assertEqual(len(rows), 1)
        self.assertIn("director of engin", rows[0]["phrase_tokens"])
        self.assertIn("netflix", rows[0]["phrase_tokens"])


if __name__ == "__main__":
    unittest.main()
