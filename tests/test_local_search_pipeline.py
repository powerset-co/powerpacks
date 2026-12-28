from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from unittest import mock
from pathlib import Path

from packs.shared.csv_io import CsvIO


ROOT = Path(__file__).resolve().parents[1]
PIPELINE = ROOT / "packs/search/primitives/search_network_pipeline/search_network_pipeline.py"
PERSON_STANFORD = "00000000-0000-0000-0000-000000000001"
PERSON_OTHER = "00000000-0000-0000-0000-000000000002"
PERSON_ADJACENT = "00000000-0000-0000-0000-000000000003"
PERSON_SUMMARY = "00000000-0000-0000-0000-000000000004"
PERSON_SIGNAL = "00000000-0000-0000-0000-000000000005"
PERSON_ENTRY_ADJACENT = "00000000-0000-0000-0000-000000000006"
PERSON_GROWTH_ADJACENT = "00000000-0000-0000-0000-000000000007"
PERSON_FOUNDER = "00000000-0000-0000-0000-000000000008"
OPERATOR_ID = "20000000-0000-0000-0000-000000000001"
STANFORD_ID = "linkedin:school:stanford-university"


_no_title_pick_credentials = mock.patch.dict(os.environ, {"OPENAI_API_KEY": ""})


def setUpModule():
    _no_title_pick_credentials.start()


def tearDownModule():
    _no_title_pick_credentials.stop()


def load_pipeline_module():
    spec = importlib.util.spec_from_file_location("search_network_pipeline_test", PIPELINE)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def store_profiles(conn) -> None:
    """As the index build leaves it: a profile row for everyone with positions, each storing the
    person's full profile (what local hydration reads)."""
    spec = importlib.util.spec_from_file_location("build_local_duckdb_shim_pipeline_test", ROOT / "scripts/build-local-duckdb-shim.py")
    shim = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(shim)
    position_columns = {row[0] for row in conn.execute("DESCRIBE local_people_positions").fetchall()}
    person_columns = "".join(f'any_value("{column}") AS "{column}", ' for column in shim.POSITION_PERSON_DUPLICATE_COLUMNS
                             if column in position_columns)
    conn.execute(f"""CREATE TABLE IF NOT EXISTS local_person_profiles AS
                     SELECT person_id AS id, person_id, person_id AS base_id, {person_columns}CAST(NULL AS JSON) AS hydrated_context
                     FROM local_people_positions GROUP BY person_id""")
    shim.store_hydrated_profiles(conn)


def write_local_search_db(path: Path) -> None:
    try:
        import duckdb  # type: ignore
    except ModuleNotFoundError as exc:
        raise unittest.SkipTest("duckdb is required for local search pipeline tests") from exc

    conn = duckdb.connect(str(path))
    conn.execute(
        """
        CREATE TABLE local_people_positions (
          id VARCHAR,
          base_id VARCHAR,
          person_id VARCHAR,
          position_id VARCHAR,
          position_title VARCHAR,
          city VARCHAR,
          state VARCHAR,
          country VARCHAR,
          metro_areas VARCHAR[],
          role_track VARCHAR,
          seniority_band VARCHAR,
          role_ids VARCHAR[],
          is_current BOOLEAN,
          company_id VARCHAR,
          company_name VARCHAR,
          allowed_operator_ids VARCHAR[],
          phrase_tokens VARCHAR[],
          word_tokens VARCHAR[],
          vector DOUBLE[],
          start_date_epoch BIGINT,
          end_date_epoch BIGINT,
          total_years_experience DOUBLE
        )
        """
    )
    conn.executemany(
        "INSERT INTO local_people_positions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                f"{PERSON_STANFORD}-1",
                PERSON_STANFORD,
                PERSON_STANFORD,
                f"{PERSON_STANFORD}-1",
                "Senior Software Engineer",
                "San Francisco",
                "California",
                "United States",
                ["San Francisco Bay Area"],
                "engineering",
                "senior",
                ["software_engineer"],
                True,
                "linkedin:company:one",
                "Company One",
                [OPERATOR_ID],
                ["softwar engin"],
                ["software", "engineer", "software engineer"],
                [1.0, 0.0, 0.0],
                1577836800,
                0,
                8.0,
            ),
            (
                f"{PERSON_OTHER}-1",
                PERSON_OTHER,
                PERSON_OTHER,
                f"{PERSON_OTHER}-1",
                "Software Engineer",
                "New York",
                "New York",
                "United States",
                ["New York City Metropolitan Area"],
                "engineering",
                "mid",
                ["product_manager"],
                True,
                "linkedin:company:two",
                "Company Two",
                [OPERATOR_ID],
                ["softwar engin"],
                ["software", "engineer", "software engineer"],
                [0.9, 0.1, 0.0],
                1577836800,
                0,
                5.0,
            ),
            (
                f"{PERSON_ADJACENT}-1",
                PERSON_ADJACENT,
                PERSON_ADJACENT,
                f"{PERSON_ADJACENT}-1",
                "Backend Engineer",
                "San Francisco",
                "California",
                "United States",
                ["San Francisco Bay Area"],
                "engineering",
                "mid",
                ["backend_engineer"],
                True,
                "linkedin:company:one",
                "Company One",
                [OPERATOR_ID],
                ["backend engin"],
                ["backend", "engineer", "backend engineer"],
                [0.8, 0.2, 0.0],
                1577836800,
                0,
                6.0,
            ),
            (
                f"{PERSON_SUMMARY}-1",
                PERSON_SUMMARY,
                PERSON_SUMMARY,
                f"{PERSON_SUMMARY}-1",
                "Platform Operations",
                "Austin",
                "Texas",
                "United States",
                ["Austin Metropolitan Area"],
                "engineering",
                "senior",
                ["software_engineer"],
                True,
                "linkedin:company:two",
                "Company Two",
                [OPERATOR_ID],
                ["platform oper"],
                ["platform", "operations", "platform operations"],
                [0.1, 0.9, 0.0],
                1577836800,
                0,
                7.0,
            ),
            (
                f"{PERSON_SIGNAL}-1",
                PERSON_SIGNAL,
                PERSON_SIGNAL,
                f"{PERSON_SIGNAL}-1",
                "Customer Success Specialist",
                "Denver",
                "Colorado",
                "United States",
                ["Denver Metropolitan Area"],
                "engineering",
                "mid",
                ["software_engineer"],
                True,
                "linkedin:company:signals",
                "Signals Company",
                [OPERATOR_ID],
                ["custom success specialist"],
                ["customer", "success", "specialist", "customer success"],
                [0.2, 0.8, 0.0],
                1577836800,
                0,
                4.0,
            ),
            (
                f"{PERSON_ENTRY_ADJACENT}-1",
                PERSON_ENTRY_ADJACENT,
                PERSON_ENTRY_ADJACENT,
                f"{PERSON_ENTRY_ADJACENT}-1",
                "Growth Lead",
                "San Francisco",
                "California",
                "United States",
                ["San Francisco Bay Area"],
                "marketing",
                "entry",
                ["marketing_manager"],
                True,
                "linkedin:company:one",
                "Company One",
                [OPERATOR_ID],
                [],
                ["growth", "lead", "growth lead"],
                [0.3, 0.7, 0.0],
                1577836800,
                0,
                1.0,
            ),
            (
                f"{PERSON_GROWTH_ADJACENT}-1",
                PERSON_GROWTH_ADJACENT,
                PERSON_GROWTH_ADJACENT,
                f"{PERSON_GROWTH_ADJACENT}-1",
                "Growth Lead",
                "San Francisco",
                "California",
                "United States",
                ["San Francisco Bay Area"],
                "marketing",
                "senior",
                ["marketing_manager"],
                True,
                "linkedin:company:one",
                "Company One",
                [OPERATOR_ID],
                [],
                ["growth", "lead", "growth lead"],
                [0.4, 0.6, 0.0],
                1577836800,
                0,
                6.0,
            ),
            (
                f"{PERSON_FOUNDER}-1",
                PERSON_FOUNDER,
                PERSON_FOUNDER,
                f"{PERSON_FOUNDER}-1",
                "Founder",
                "Palo Alto",
                "California",
                "United States",
                ["San Francisco Bay Area"],
                "general",
                "c_suite",
                ["founder"],
                True,
                "linkedin:company:founder",
                "Founder Co",
                [OPERATOR_ID],
                ["founder"],
                ["founder"],
                [0.5, 0.5, 0.0],
                1577836800,
                0,
                12.0,
            ),
        ],
    )
    for ddl in [
        "ALTER TABLE local_people_positions ADD COLUMN x_twitter_followers BIGINT",
        "ALTER TABLE local_people_positions ADD COLUMN linkedin_followers BIGINT",
        "ALTER TABLE local_people_positions ADD COLUMN linkedin_connections BIGINT",
        "ALTER TABLE local_people_positions ADD COLUMN ig_followers BIGINT",
    ]:
        conn.execute(ddl)
    conn.execute(
        """
        UPDATE local_people_positions
        SET x_twitter_followers = CASE WHEN base_id = ? THEN 1000 ELSE 100 END,
            linkedin_followers = CASE WHEN base_id = ? THEN 5000 ELSE 500 END,
            linkedin_connections = CASE WHEN base_id = ? THEN 3000 ELSE 400 END,
            ig_followers = CASE WHEN base_id = ? THEN 100 ELSE 10 END
        """,
        [PERSON_STANFORD, PERSON_STANFORD, PERSON_STANFORD, PERSON_STANFORD],
    )
    conn.execute(
        """
        CREATE TABLE local_people_education (
          id VARCHAR,
          base_id VARCHAR,
          person_id VARCHAR,
          canonical_education_id VARCHAR,
          school_name VARCHAR,
          degree VARCHAR,
          degree_normalized VARCHAR,
          field_of_study VARCHAR,
          start_year BIGINT,
          end_year BIGINT,
          graduation_year BIGINT,
          allowed_operator_ids VARCHAR[]
        )
        """
    )
    conn.executemany(
        "INSERT INTO local_people_education VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                f"{PERSON_STANFORD}-edu",
                PERSON_STANFORD,
                PERSON_STANFORD,
                STANFORD_ID,
                "Stanford University",
                "BS",
                "Bachelors",
                "Computer Science",
                2010,
                2014,
                2014,
                [OPERATOR_ID],
            ),
            (
                f"{PERSON_OTHER}-edu",
                PERSON_OTHER,
                PERSON_OTHER,
                "linkedin:school:berkeley",
                "University of California, Berkeley",
                "BS",
                "Bachelors",
                "Computer Science",
                2010,
                2014,
                2014,
                [OPERATOR_ID],
            ),
        ],
    )
    conn.execute(
        """
        CREATE TABLE local_education (
          id VARCHAR,
          canonical_education_id VARCHAR,
          school_name VARCHAR,
          display_value VARCHAR,
          person_count BIGINT
        )
        """
    )
    conn.execute(
        "INSERT INTO local_education VALUES (?, ?, ?, ?, ?)",
        [STANFORD_ID, STANFORD_ID, "Stanford University", "Stanford University", 1],
    )
    conn.execute(
        """
        CREATE TABLE local_summaries (
          id VARCHAR,
          base_id VARCHAR,
          person_id VARCHAR,
          summary VARCHAR,
          tech_skills VARCHAR[],
          allowed_operator_ids VARCHAR[]
        )
        """
    )
    conn.executemany(
        "INSERT INTO local_summaries VALUES (?, ?, ?, ?, ?, ?)",
        [
            (PERSON_STANFORD, PERSON_STANFORD, PERSON_STANFORD, "Builds production software systems.", ["Python"], [OPERATOR_ID]),
            (PERSON_OTHER, PERSON_OTHER, PERSON_OTHER, "Builds backend services.", ["Go"], [OPERATOR_ID]),
            (PERSON_ADJACENT, PERSON_ADJACENT, PERSON_ADJACENT, "Builds backend systems at Company One.", ["Python"], [OPERATOR_ID]),
            (PERSON_SUMMARY, PERSON_SUMMARY, PERSON_SUMMARY, "Database architect for distributed storage systems.", ["Postgres"], [OPERATOR_ID]),
            (PERSON_SIGNAL, PERSON_SIGNAL, PERSON_SIGNAL, "Database architect signal operator.", ["SQL"], [OPERATOR_ID]),
            (PERSON_ENTRY_ADJACENT, PERSON_ENTRY_ADJACENT, PERSON_ENTRY_ADJACENT, "Entry level growth support.", ["Marketing"], [OPERATOR_ID]),
            (PERSON_GROWTH_ADJACENT, PERSON_GROWTH_ADJACENT, PERSON_GROWTH_ADJACENT, "Senior growth lead at Company One.", ["Marketing"], [OPERATOR_ID]),
            (PERSON_FOUNDER, PERSON_FOUNDER, PERSON_FOUNDER, "Founded Founder Co.", ["Leadership"], [OPERATOR_ID]),
        ],
    )
    conn.execute(
        """
        CREATE TABLE local_company_signals (
          id VARCHAR,
          company_id VARCHAR,
          company_urn VARCHAR,
          signals_text VARCHAR,
          summary VARCHAR,
          doc2query_text VARCHAR,
          word_tokens VARCHAR[],
          signal_tokens VARCHAR[],
          vector DOUBLE[],
          allowed_operator_ids VARCHAR[]
        )
        """
    )
    conn.executemany(
        "INSERT INTO local_company_signals VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                "signal-one",
                "linkedin:company:signals",
                "linkedin:company:signals",
                "Database architect platform signal",
                "Company hires database architects.",
                "database architect distributed systems",
                ["database", "architect", "database architect", "platform"],
                ["database", "architect", "platform"],
                [0.0, 1.0, 0.0],
                [OPERATOR_ID],
            )
        ],
    )
    store_profiles(conn)
    conn.close()


class LocalSearchPipelineTests(unittest.TestCase):
    def test_run_never_chooses_titles_or_loads_title_credentials(self) -> None:
        mod = load_pipeline_module()
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(os.environ):
            root = Path(directory)
            db = root / "local.duckdb"
            write_local_search_db(db)
            env_file = root / "run.env"
            env_file.write_text("TITLE_PICK_TEST_ENV=from-run-env\n")
            payload_path = root / "payload.json"
            command = [
                "run", "--backend", "local", "--db", str(db), "--search-only",
                "--query", "software engineers", "--payload-json", str(payload_path),
                "--env-file", str(env_file),
            ]

            for prepared in (False, True):
                with self.subTest(prepared=prepared):
                    args = mod.build_parser().parse_args([*command, "--ledger", str(root / f"ledger-{prepared}.json")])
                    filters = {"role_ids": ["software_engineer"], "bm25_queries": ["Software Engineer"]}
                    if prepared:
                        filters["local_title_clustering_status"] = {"status": "completed"}
                    payload_path.write_text(json.dumps({"role_search_filters": filters}))
                    with mock.patch.object(mod.title_selection, "pick_title_clusters",
                                           return_value=mod.title_selection.TitleSelection([], ["Software Engineer"])) as pick, \
                            mock.patch.object(mod, "init_state_local", side_effect=RuntimeError("stop before retrieval")):
                        with self.assertRaisesRegex(RuntimeError, "stop before retrieval"):
                            mod.run_pipeline_local(args)
                    pick.assert_not_called()
                    self.assertNotIn("TITLE_PICK_TEST_ENV", os.environ)

    def test_prepare_leaves_keywords_and_patterns_unchanged_without_title_groups(self) -> None:
        mod = load_pipeline_module()
        keywords = ["Head of Sales", "Senior Product Manager", "sales director"]
        patterns = [{"regex": r"\b(sales|product\ manager|sales\ director)\b",
                     "examples": ["Sales", "Product Manager", "sales director"]}]
        expansion = {"status": "completed", "traits": ["sales and product leaders"], "role_search_filters": {
            "bm25_queries": keywords, "role_core_patterns": patterns,
        }}
        for backend in ("local", "powerset"):
            with self.subTest(backend=backend), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                command = ["prepare", "--query", "sales and product leaders", "--backend", backend,
                           "--output-dir", directory]
                if backend == "local":
                    db = root / "local.duckdb"
                    write_local_search_db(db)
                    command += ["--db", str(db)]
                else:
                    command += ["--set-id", "s1"]
                args = mod.build_parser().parse_args(command)
                with mock.patch.object(mod, "run", return_value={"returncode": 0, "json": expansion}), \
                        mock.patch.object(mod.cloud_search.powerset_api, "call", return_value={}) as api, \
                        mock.patch.object(mod, "_local_title_clusters", return_value=([], [])), \
                        mock.patch.object(mod, "emit"), mock.patch.dict(os.environ):
                    self.assertEqual(mod.cmd_prepare(args), 0)
                    payload = json.loads((root / "expand_search_request.json").read_text())
                    expected = keywords
                    self.assertEqual(payload["role_search_filters"]["bm25_queries"], expected)
                    self.assertEqual(payload["role_search_filters"]["role_core_patterns"], patterns)
                    if backend == "local":
                        api.assert_not_called()
                    else:
                        request = mod.cloud_search.api_request(None, payload, query=args.query, set_id="s1", limit=0)
                        self.assertEqual(request["role_bm25_queries"], expected)

    def test_local_run_does_not_restore_a_removed_keyword_from_pattern_examples(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db = root / "local.duckdb"
            write_local_search_db(db)
            payload = root / "payload.json"
            payload.write_text(json.dumps({"role_search_filters": {
                "bm25_queries": ["Senior Backend Engineer", "backend engineer"],
                "role_core_patterns": [{"regex": "backend engineer", "examples": ["Backend Engineer"]}],
                "local_title_clustering_status": {"status": "completed"},
            }}))
            edits = root / "edits.json"
            keywords = ["Senior Backend Engineer"]
            edits.write_text(json.dumps({"filters": {"bm25_queries": keywords}}))
            proc = subprocess.run([
                sys.executable, str(PIPELINE), "run", "--backend", "local", "--search-only",
                "--db", str(db), "--ledger", str(root / "ledger.json"),
                "--query", "backend engineers", "--payload-json", str(payload),
                "--edits-json", str(edits), "--limit", "1",
            ], cwd=ROOT, capture_output=True, text=True, timeout=60,
                env={**os.environ, "POWERPACKS_FAKE_EMBEDDINGS": "1", "OPENAI_API_KEY": ""})
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            state = json.loads(Path(json.loads(proc.stdout)["state"]).read_text())
            filters = next(step for step in state["steps"] if step["id"] == "expand_search_request")["output"]["role_search_filters"]
            self.assertEqual(filters["bm25_queries"], keywords)

    def test_removed_keyword_stays_removed_beside_the_older_alias(self) -> None:
        # The card's edit writes bm25_queries; the alias from the expand step must not merge it back.
        mod = load_pipeline_module()
        payload = {
            "original_query": "software engineers in sf",
            "filters": {
                "bm25_queries": ["software engineer"],
                "role_bm25_queries": ["software engineer", "backend engineer"],
            },
        }
        filters = mod.normalize_query_expansion_payload(payload)["role_search_filters"]
        self.assertEqual(filters["bm25_queries"], ["software engineer"])

    def test_normalize_query_expansion_payload_accepts_prod_role_schema(self) -> None:
        mod = load_pipeline_module()
        payload = {
            "original_query": "software engineers in sf that went to stanford",
            "traits": [{"value": "Software engineer", "temporal": "current", "meaning": "role"}],
            "filters": {
                "role_semantic_query": "Software engineers building production services and distributed systems.",
                "role_bm25_queries": ["software engineer", "backend engineer"],
                "role_core_patterns": [
                    {"regex": "software\\s+engineer", "examples": ["Software Engineer", "Backend Engineer"]}
                ],
                "education_ids": [{"id": STANFORD_ID, "display_value": "Stanford University"}],
                "metro_areas": [{"id": "San Francisco Bay Area", "display_value": "San Francisco Bay Area"}],
                "seniority_bands": [{"id": "senior", "display_value": "Senior"}],
            },
        }

        normalized = mod.normalize_query_expansion_payload(payload)
        filters = normalized["role_search_filters"]

        self.assertEqual(normalized["intent_type"], "role_search")
        self.assertEqual(normalized["normalized_query"], payload["original_query"])
        self.assertEqual(filters["semantic_query"], payload["filters"]["role_semantic_query"])
        self.assertEqual(filters["role_semantic_query"], payload["filters"]["role_semantic_query"])
        self.assertEqual(filters["education_names"], ["Stanford University"])
        self.assertEqual(filters["education_ids"], [STANFORD_ID])
        self.assertEqual(filters["metro_areas"], ["San Francisco Bay Area"])
        self.assertEqual(filters["seniority_bands"], ["senior"])
        self.assertEqual(
            filters["bm25_queries"],
            ["software engineer", "backend engineer"],
        )
        self.assertEqual(normalized["traits"], payload["traits"])
        self.assertTrue(filters["is_current_role"])

    def test_normalize_query_expansion_payload_derives_currentness_from_traits(self) -> None:
        # Regression: a temporal=current role trait must become
        # is_current_role=true at the prepare boundary, otherwise past
        # senior/staff positions admit people who have since moved on.
        mod = load_pipeline_module()
        payload = {
            "original_query": "senior or staff backend infrastructure engineers",
            "traits": [
                {
                    "meaning": "role",
                    "temporal": "current",
                    "value": "Senior or staff backend infrastructure engineer",
                }
            ],
            "role_search_filters": {
                "semantic_query": "Senior backend infrastructure engineers.",
                "bm25_queries": ["backend engineer"],
                "seniority_bands": ["senior", "staff"],
            },
        }

        filters = mod.normalize_query_expansion_payload(payload)["role_search_filters"]
        self.assertTrue(filters["is_current_role"])
        self.assertEqual(filters["seniority_bands"], ["senior", "staff"])

        past = mod.normalize_query_expansion_payload(
            {
                "original_query": "ex-Stripe engineers",
                "traits": [{"meaning": "company", "temporal": "past", "value": "Stripe"}],
                "role_search_filters": {"bm25_queries": ["engineer"], "company_names": ["Stripe"]},
            }
        )["role_search_filters"]
        self.assertFalse(past["is_current_company"])

        untouched = mod.normalize_query_expansion_payload(
            {
                "original_query": "backend engineers",
                "role_search_filters": {"bm25_queries": ["backend engineer"]},
            }
        )["role_search_filters"]
        self.assertNotIn("is_current_role", untouched)
        self.assertNotIn("is_current_company", untouched)

    def test_prod_shaped_role_expansion_reaches_local_duckdb_retrieval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_raw:
            tmp = Path(tmp_raw)
            db = tmp / "local-search.duckdb"
            payload_path = tmp / "prod-expand.json"
            ledger = tmp / "ledger.json"
            write_local_search_db(db)
            payload = {
                "original_query": "software engineers",
                "filters": {
                    "role_bm25_queries": ["software engineer"],
                    "role_ids": [{"id": "software_engineer", "display_value": "Software Engineer"}],
                    "role_core_patterns": [{"regex": "software\\s+engineer", "examples": ["Software Engineer"]}],
                },
            }
            payload_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

            proc = subprocess.run(
                [
                    sys.executable,
                    str(PIPELINE),
                    "run",
                    "--backend",
                    "local",
                    "--search-only",
                    "--db",
                    str(db),
                    "--ledger",
                    str(ledger),
                    "--query",
                    "software engineers",
                    "--payload-json",
                    str(payload_path),
                    "--limit",
                    "0",
                    "--top-k",
                    "50",
                    "--timeout",
                    "30",
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                timeout=60,
                env={**os.environ, "OPENAI_API_KEY": ""},
            )

            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            out = json.loads(proc.stdout)
            # Non-shortcut role_ids no longer hard-gate retrieval (deployed
            # network-search-api parity), so the bm25/semantic frontier is
            # wider than the single tagged software engineer.
            self.assertGreaterEqual(out["summary"]["returned_people"], 1)
            state = json.loads(Path(out["state"]).read_text())
            expand = next(step for step in state["steps"] if step["id"] == "expand_search_request")
            filters = expand["output"]["role_search_filters"]
            self.assertEqual(filters["role_ids"], ["software_engineer"])
            self.assertIn("software engineer", filters["bm25_queries"])
            self.assertEqual(filters["bm25_queries"], ["software engineer"])
            self.assertEqual(len(filters["role_core_patterns"]), 1)
            retrieval = next(step for step in state["steps"] if step["id"] == "execute_role_search")
            candidate = retrieval["output"]["candidates"][0]
            self.assertIn("hybrid", candidate["vertical_sources"])
            self.assertTrue(candidate["has_core_regex"])
            self.assertEqual(candidate["bucket"], "good")
            with Path(out["artifacts"]["csv"]).open(newline="") as handle:
                rows = list(CsvIO.dict_reader(handle))
            self.assertIn(PERSON_STANFORD, [row["person_id"] for row in rows])

    def test_company_union_uses_static_adjacent_role_ids_against_duckdb(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_raw:
            tmp = Path(tmp_raw)
            db = tmp / "local-search.duckdb"
            payload_path = tmp / "prod-expand-company-union.json"
            ledger = tmp / "ledger.json"
            write_local_search_db(db)
            payload = {
                "original_query": "software engineers at AI companies",
                "filters": {
                    "has_domain_intent": True,
                    "company_ids": [{"id": "linkedin:company:one", "display_value": "Company One"}],
                    "role_bm25_queries": ["software engineer"],
                    "role_ids": [{"id": "software_engineer", "display_value": "Software Engineer"}],
                },
            }
            payload_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

            proc = subprocess.run(
                [
                    sys.executable,
                    str(PIPELINE),
                    "run",
                    "--backend",
                    "local",
                    "--search-only",
                    "--db",
                    str(db),
                    "--ledger",
                    str(ledger),
                    "--query",
                    "software engineers at AI companies",
                    "--payload-json",
                    str(payload_path),
                    "--limit",
                    "0",
                    "--top-k",
                    "50",
                    "--timeout",
                    "30",
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                timeout=60,
                env={**os.environ, "OPENAI_API_KEY": ""},
            )

            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            out = json.loads(proc.stdout)
            self.assertEqual(out["summary"]["search_mode"], "COMPANY_UNION")
            self.assertEqual(out["summary"]["company_union_candidates"], 1)
            self.assertEqual(out["summary"]["company_union_added"], 1)
            state = json.loads(Path(out["state"]).read_text())
            prefilters = next(step for step in state["steps"] if step["id"] == "apply_prefilters")
            self.assertEqual(prefilters["output"]["stages"][0]["adjacency_method"], "role_id")
            self.assertEqual(prefilters["output"]["company_union_candidate_ids"], [PERSON_ADJACENT])

            with Path(out["artifacts"]["csv"]).open(newline="") as handle:
                rows = list(CsvIO.dict_reader(handle))
            person_ids = [row["person_id"] for row in rows]
            # Base retrieval is no longer hard-gated by non-shortcut role_ids;
            # assert the adjacency union still contributes the adjacent person.
            self.assertIn(PERSON_STANFORD, person_ids)
            self.assertIn(PERSON_ADJACENT, person_ids)

    def test_execute_runs_summary_and_company_signal_pools_with_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_raw:
            tmp = Path(tmp_raw)
            db = tmp / "local-search.duckdb"
            payload_path = tmp / "prod-expand-verticals.json"
            ledger = tmp / "ledger.json"
            write_local_search_db(db)
            payload = {
                "original_query": "software engineer database architects",
                "filters": {
                    "role_bm25_queries": ["software engineer", "database architect"],
                    "role_ids": [{"id": "software_engineer", "display_value": "Software Engineer"}],
                    "role_core_patterns": [{"regex": "software\\s+engineer", "examples": ["Software Engineer"]}],
                },
            }
            payload_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

            proc = subprocess.run(
                [
                    sys.executable,
                    str(PIPELINE),
                    "run",
                    "--backend",
                    "local",
                    "--search-only",
                    "--db",
                    str(db),
                    "--ledger",
                    str(ledger),
                    "--query",
                    "software engineer database architects",
                    "--payload-json",
                    str(payload_path),
                    "--limit",
                    "0",
                    "--top-k",
                    "50",
                    "--timeout",
                    "30",
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                timeout=60,
                env={**os.environ, "OPENAI_API_KEY": ""},
            )

            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            out = json.loads(proc.stdout)
            state = json.loads(Path(out["state"]).read_text())
            retrieval = next(step for step in state["steps"] if step["id"] == "execute_role_search")["output"]
            self.assertEqual(retrieval["verticals"]["role"]["status"], "completed")
            self.assertGreaterEqual(retrieval["verticals"]["role"]["row_count"], 1)
            self.assertEqual(retrieval["verticals"]["summary"]["status"], "completed")
            self.assertGreaterEqual(retrieval["verticals"]["summary"]["row_count"], 1)
            self.assertEqual(retrieval["verticals"]["company_signal"]["status"], "completed")
            self.assertGreaterEqual(retrieval["verticals"]["company_signal"]["row_count"], 1)
            self.assertGreaterEqual(retrieval["vertical_source_counts"].get("hybrid", 0), 1)
            self.assertGreaterEqual(retrieval["vertical_source_counts"].get("summary", 0), 1)
            self.assertGreaterEqual(retrieval["vertical_source_counts"].get("company_signal", 0), 1)

            by_person = {candidate["person_id"]: candidate for candidate in retrieval["candidates"]}
            self.assertIn("hybrid", by_person[PERSON_STANFORD]["vertical_sources"])
            self.assertIn("summary", by_person[PERSON_STANFORD]["vertical_sources"])
            self.assertTrue(by_person[PERSON_STANFORD]["has_core_regex"])
            self.assertIn("summary", by_person[PERSON_SUMMARY]["vertical_sources"])
            self.assertIsNone(by_person[PERSON_SUMMARY]["position_id"])
            self.assertEqual(by_person[PERSON_SUMMARY]["matched_position_ids"], [])
            self.assertIn("summary", by_person[PERSON_SIGNAL]["vertical_sources"])
            self.assertIn("company_signal", by_person[PERSON_SIGNAL]["vertical_sources"])
            self.assertIsNotNone(by_person[PERSON_SIGNAL]["position_id"])
            self.assertTrue(by_person[PERSON_SIGNAL]["matched_position_ids"])

    def test_company_signal_pool_uses_vector_when_semantic_payload_has_embedding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_raw:
            tmp = Path(tmp_raw)
            db = tmp / "local-search.duckdb"
            payload_path = tmp / "prod-expand-company-signal-vector.json"
            ledger = tmp / "ledger.json"
            write_local_search_db(db)
            payload = {
                "original_query": "platform companies hiring database architects",
                "filters": {
                    "role_semantic_query": "People at companies with database architecture and platform engineering signals.",
                    "query_embedding": [0.0, 1.0, 0.0],
                    "role_ids": [{"id": "software_engineer", "display_value": "Software Engineer"}],
                },
            }
            payload_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

            proc = subprocess.run(
                [
                    sys.executable,
                    str(PIPELINE),
                    "run",
                    "--backend",
                    "local",
                    "--search-only",
                    "--db",
                    str(db),
                    "--ledger",
                    str(ledger),
                    "--query",
                    "platform companies hiring database architects",
                    "--payload-json",
                    str(payload_path),
                    "--limit",
                    "0",
                    "--top-k",
                    "50",
                    "--timeout",
                    "30",
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                timeout=60,
                env={**os.environ, "POWERPACKS_FAKE_EMBEDDINGS": "1", "OPENAI_API_KEY": ""},
            )

            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            out = json.loads(proc.stdout)
            state = json.loads(Path(out["state"]).read_text())
            retrieval = next(step for step in state["steps"] if step["id"] == "execute_role_search")["output"]
            self.assertEqual(retrieval["verticals"]["company_signal"]["status"], "completed")
            self.assertGreaterEqual(retrieval["verticals"]["company_signal"]["row_count"], 1)
            by_person = {candidate["person_id"]: candidate for candidate in retrieval["candidates"]}
            self.assertIn("company_signal", by_person[PERSON_SIGNAL]["vertical_sources"])

    def test_founder_payload_skips_regex_pattern_flags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_raw:
            tmp = Path(tmp_raw)
            db = tmp / "local-search.duckdb"
            payload_path = tmp / "prod-expand-founder.json"
            ledger = tmp / "ledger.json"
            write_local_search_db(db)
            payload = {
                "original_query": "founders",
                "filters": {
                    "role_function": "founder",
                    "role_bm25_queries": ["founder"],
                    "role_ids": [{"id": "founder", "display_value": "Founder"}],
                    "role_core_patterns": [{"regex": "founder", "examples": ["Founder"]}],
                },
            }
            payload_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

            proc = subprocess.run(
                [
                    sys.executable,
                    str(PIPELINE),
                    "run",
                    "--backend",
                    "local",
                    "--search-only",
                    "--db",
                    str(db),
                    "--ledger",
                    str(ledger),
                    "--query",
                    "founders",
                    "--payload-json",
                    str(payload_path),
                    "--limit",
                    "0",
                    "--top-k",
                    "50",
                    "--timeout",
                    "30",
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                timeout=60,
                env={**os.environ, "POWERPACKS_FAKE_EMBEDDINGS": "1", "OPENAI_API_KEY": ""},
            )

            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            out = json.loads(proc.stdout)
            state = json.loads(Path(out["state"]).read_text())
            retrieval = next(step for step in state["steps"] if step["id"] == "execute_role_search")["output"]
            candidate = next(candidate for candidate in retrieval["candidates"] if candidate["person_id"] == PERSON_FOUNDER)
            self.assertIn("hybrid", candidate["vertical_sources"])
            self.assertNotIn("has_core_regex", candidate)
            self.assertNotIn("bucket", candidate)

    def test_summary_vertical_recovers_person_whose_role_match_is_past_position(self) -> None:
        # Parity regression: prod's summary vertical builds its eligibility
        # prefilter with is_current=None (person-level bio search), so a
        # current co-founder whose only engineering positions are PAST still
        # qualifies when the query asks for current software engineers. Local
        # must not forward the role vertical's is_current clause to the
        # summary vertical.
        person_past_eng = "00000000-0000-0000-0000-000000000009"
        with tempfile.TemporaryDirectory() as tmp_raw:
            tmp = Path(tmp_raw)
            db = tmp / "local-search.duckdb"
            payload_path = tmp / "payload.json"
            ledger = tmp / "ledger.json"
            write_local_search_db(db)
            import duckdb  # type: ignore

            conn = duckdb.connect(str(db))
            conn.execute(
                "INSERT INTO local_people_positions (id, base_id, person_id, position_id, position_title, city, state, country, metro_areas, role_track, seniority_band, role_ids, is_current, company_id, company_name, allowed_operator_ids, phrase_tokens, word_tokens, vector, start_date_epoch, end_date_epoch, total_years_experience) VALUES "
                "(?, ?, ?, ?, 'Co-Founder', 'San Francisco', 'California', 'United States', ['San Francisco Bay Area'], 'general', 'owner', ['founder'], TRUE, 'linkedin:company:newco', 'NewCo', ?, ['founder'], ['founder'], [0.5, 0.5, 0.0], 1672531200, 0, 10.0), "
                "(?, ?, ?, ?, 'Software Engineer', 'San Francisco', 'California', 'United States', ['San Francisco Bay Area'], 'engineering', 'mid', ['software_engineer'], FALSE, 'linkedin:company:one', 'Company One', ?, ['softwar engin'], ['software', 'engineer', 'software engineer'], [0.9, 0.0, 0.1], 1577836800, 1672531199, 10.0)",
                [
                    f"{person_past_eng}-1", person_past_eng, person_past_eng, f"{person_past_eng}-1", [OPERATOR_ID],
                    f"{person_past_eng}-2", person_past_eng, person_past_eng, f"{person_past_eng}-2", [OPERATOR_ID],
                ],
            )
            conn.execute(
                "INSERT INTO local_summaries VALUES (?, ?, ?, 'Co-founder who previously built production software systems as a software engineer.', ['Python'], ?)",
                [person_past_eng, person_past_eng, person_past_eng, [OPERATOR_ID]],
            )
            conn.close()

            payload = {
                "intent_type": "role_search",
                "normalized_query": "software engineers in SF",
                "vertical": "people",
                "role_search_filters": {
                    "bm25_queries": ["software engineer"],
                    "role_tracks": ["engineering"],
                    "metro_areas": ["San Francisco Bay Area"],
                },
                "traits": [
                    {"value": "Software engineer", "temporal": "current", "meaning": "role"},
                ],
            }
            payload_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

            proc = subprocess.run(
                [
                    sys.executable,
                    str(PIPELINE),
                    "run",
                    "--backend",
                    "local",
                    "--search-only",
                    "--db",
                    str(db),
                    "--ledger",
                    str(ledger),
                    "--query",
                    "software engineers in sf",
                    "--payload-json",
                    str(payload_path),
                    "--limit",
                    "0",
                    "--top-k",
                    "50",
                    "--timeout",
                    "30",
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                timeout=60,
                env={**os.environ, "OPENAI_API_KEY": ""},
            )

            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            out = json.loads(proc.stdout)
            state = json.loads(Path(out["state"]).read_text())
            retrieval = next(step for step in state["steps"] if step["id"] == "execute_role_search")["output"]
            # The role vertical keeps is_current=true so the past engineering
            # position cannot create a fake current-role hit.
            self.assertIn(["is_current", "Eq", True], json.loads(json.dumps(retrieval["applied_filter"]))[1])
            by_person = {candidate["person_id"]: candidate for candidate in retrieval["candidates"]}
            self.assertIn(person_past_eng, by_person, f"summary vertical should recover {person_past_eng}")
            self.assertEqual(by_person[person_past_eng]["vertical_sources"], ["summary"])
            self.assertIsNone(by_person[person_past_eng]["position_id"])
            # Current-position engineer still arrives through the role vertical.
            self.assertIn("hybrid", by_person[PERSON_STANFORD]["vertical_sources"])

    def test_company_union_bm25_adjacency_uses_word_fallback_and_exclusions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_raw:
            tmp = Path(tmp_raw)
            db = tmp / "local-search.duckdb"
            payload_path = tmp / "prod-expand-bm25-company-union.json"
            ledger = tmp / "ledger.json"
            write_local_search_db(db)
            payload = {
                "original_query": "growth leaders at AI companies",
                "filters": {
                    "has_domain_intent": True,
                    "company_ids": [{"id": "linkedin:company:one", "display_value": "Company One"}],
                    "role_bm25_queries": ["growth leader"],
                    "company_adjacency_queries": ["Growth Lead", "growth lead"],
                },
            }
            payload_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

            proc = subprocess.run(
                [
                    sys.executable,
                    str(PIPELINE),
                    "run",
                    "--backend",
                    "local",
                    "--search-only",
                    "--db",
                    str(db),
                    "--ledger",
                    str(ledger),
                    "--query",
                    "growth leaders at AI companies",
                    "--payload-json",
                    str(payload_path),
                    "--limit",
                    "0",
                    "--top-k",
                    "50",
                    "--timeout",
                    "30",
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                timeout=60,
                env={**os.environ, "OPENAI_API_KEY": ""},
            )

            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            out = json.loads(proc.stdout)
            self.assertEqual(out["summary"]["search_mode"], "COMPANY_UNION")
            state = json.loads(Path(out["state"]).read_text())
            prefilters = next(step for step in state["steps"] if step["id"] == "apply_prefilters")["output"]
            stage = prefilters["stages"][0]
            self.assertEqual(stage["adjacency_method"], "bm25")
            self.assertEqual(stage["adjacency_query_source"], "llm+static")
            self.assertEqual(stage["adjacency_queries"][:1], ["Growth Lead"])
            self.assertIn(PERSON_GROWTH_ADJACENT, prefilters["company_union_candidate_ids"])
            self.assertNotIn(PERSON_ENTRY_ADJACENT, prefilters["company_union_candidate_ids"])
            growth_candidate = next(
                candidate
                for candidate in prefilters["company_union_candidates"]
                if candidate["person_id"] == PERSON_GROWTH_ADJACENT
            )
            self.assertIn(0, growth_candidate["adjacency_query_indexes"])
            self.assertEqual(growth_candidate["retrieval_mode"], "company_adjacency_bm25")
            retrieval = next(step for step in state["steps"] if step["id"] == "execute_role_search")["output"]
            by_person = {candidate["person_id"]: candidate for candidate in retrieval["candidates"]}
            self.assertIn("company_filter", by_person[PERSON_GROWTH_ADJACENT]["vertical_sources"])

    def test_run_uses_duckdb_scope_without_set_resolution_or_postgres(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_raw:
            tmp = Path(tmp_raw)
            db = tmp / "local-search.duckdb"
            payload_path = tmp / "payload.json"
            ledger = tmp / "ledger.json"
            write_local_search_db(db)
            payload = {
                "intent_type": "role_search",
                "source_type": "unit_test",
                "normalized_query": "software engineers in sf that went to stanford",
                "vertical": "people",
                "role_search_filters": {
                    "set_id": "wrong-set",
                    "operator_ids": ["wrong-operator"],
                    "allowed_operator_ids": ["wrong-operator"],
                    "education_names": ["Stanford University"],
                    "metro_areas": ["San Francisco Bay Area"],
                    "role_tracks": ["engineering"],
                    "is_current_role": True,
                    "li_followers_min": 1000,
                },
            }
            payload_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            # The card's edit rides in through --edits-json: applied to the payload, logged beside it.
            edits_path = tmp / "card-edits.json"
            edits_path.write_text(json.dumps({"filters": {"li_followers_max": 100000}}), encoding="utf-8")

            env = dict(os.environ)
            env.update({
                "OPENAI_API_KEY": "",
                "POWERPACKS_DEFAULT_SET_ID": "wrong-default-set",
                "POWERSET_DEFAULT_SET_ID": "wrong-default-set",
                "DATABASE_URL": "postgresql://should-not-be-used",
                "TURBOPUFFER_API_KEY": "should-not-be-used",
            })
            proc = subprocess.run(
                [
                    sys.executable,
                    str(PIPELINE),
                    "run",
                    "--backend",
                    "local",
                    "--search-only",
                    "--db",
                    str(db),
                    "--ledger",
                    str(ledger),
                    "--query",
                    "software engineers in sf that went to stanford",
                    "--payload-json",
                    str(payload_path),
                    "--edits-json",
                    str(edits_path),
                    "--limit",
                    "0",
                    "--top-k",
                    "50",
                    "--timeout",
                    "30",
                ],
                cwd=ROOT,
                env=env,
                text=True,
                capture_output=True,
                timeout=60,
            )

            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            out = json.loads(proc.stdout)
            self.assertEqual(out["status"], "completed")
            self.assertEqual(out["mode"], "local_duckdb")
            self.assertEqual(out["summary"]["returned_people"], 1)
            self.assertEqual(out["summary"]["hydrated"], 1)
            self.assertEqual(out["summary"]["rows"], 1)
            self.assertEqual(set(out["ignored_remote_scope_keys"]), {"allowed_operator_ids", "operator_ids", "set_id"})

            state = json.loads(Path(out["state"]).read_text())
            step_ids = [step["id"] for step in state["steps"]]
            self.assertNotIn("resolve_set_operators", step_ids)
            expand = next(step for step in state["steps"] if step["id"] == "expand_search_request")
            filters = expand["output"]["role_search_filters"]
            self.assertEqual(filters["li_followers_max"], 100000)
            self.assertEqual(json.loads(payload_path.read_text())["role_search_filters"]["li_followers_max"], 100000)
            edit_rows = [json.loads(line) for line in (tmp / "user-edits.jsonl").read_text().splitlines()]
            self.assertEqual([(row["kind"], row["note"], row["after"]) for row in edit_rows],
                             [("filter_edit", "li_followers_max", "100000")])
            # There is no concept of a set/operator locally: the scope keys are
            # stripped from the executable payload outright (reported via
            # ignored_remote_scope_keys above), not carried along and ignored.
            self.assertNotIn("set_id", filters)
            self.assertNotIn("operator_ids", filters)
            self.assertNotIn("allowed_operator_ids", filters)
            self.assertNotIn("wrong-operator", json.dumps(state))

            hydrate = next(step for step in state["steps"] if step["id"] == "hydrate_people")
            self.assertEqual(hydrate["output"]["source"]["backend"], "duckdb")
            self.assertEqual(hydrate["output"]["source"]["type"], "local_duckdb")
            retrieval = next(step for step in state["steps"] if step["id"] == "execute_role_search")
            # Without extracted role phrases, retrieval respects the hard filters
            # without inventing BM25 hints from unrelated words in the query.
            self.assertIn("filter_only", retrieval["output"]["candidates"][0]["vertical_sources"])

            ledger_doc = json.loads(ledger.read_text())
            resolved_db = str(db.resolve())
            self.assertEqual(ledger_doc["duckdb"], resolved_db)
            # Local run children are the CANONICAL primitives (no local_duckdb
            # shim layer); the DuckDB binding travels via the child env, never
            # via .env merging (--env-file /dev/null).
            expected_child_paths = {
                "resolve_education": "packs/search/primitives/local/local_resolve_education.py",
                "apply_prefilters": "packs/search/primitives/apply_prefilters/apply_prefilters.py",
                "execute_role_search": "packs/search/primitives/execute_role_search/execute_role_search.py",
                "hydrate_people": "packs/search/primitives/hydrate_people/hydrate_people.py",
            }
            for step, child_path in expected_child_paths.items():
                command = ledger_doc["steps"][step]["command"]
                self.assertIn(child_path, command)
                self.assertIn("--env-file /dev/null", command)
            self.assertIn(f"--local-db {resolved_db}", ledger_doc["steps"]["hydrate_people"]["command"])
            self.assertNotIn("packs/search/primitives/local_duckdb/", json.dumps(ledger_doc))
            self.assertNotIn("POWERPACKS_LOCAL_SEARCH_DB", json.dumps(ledger_doc))

            with Path(out["artifacts"]["csv"]).open(newline="") as handle:
                rows = list(CsvIO.dict_reader(handle))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["person_id"], PERSON_STANFORD)
            self.assertEqual(rows[0]["hydrated"], "True")


class LocalRunKeywordsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "local-search.duckdb"
        write_local_search_db(self.db)
        import duckdb

        self.mod = load_pipeline_module()
        self.mod.configure_local_backend_mode(self.db)
        import local_search_backend
        from search_common import phrase_query_tokenize, word_tokenize

        self.addCleanup(local_search_backend.configure_local_backend, None)
        conn = duckdb.connect(str(self.db))
        conn.executemany(
            "UPDATE local_people_positions SET position_title = ?, phrase_tokens = ?, word_tokens = ? WHERE person_id = ?",
            [
                (title, phrase_query_tokenize(title), word_tokenize(title), person_id)
                for title, person_id in [
                    ("General Partner", PERSON_STANFORD),
                    ("Venture Partner", PERSON_OTHER),
                    ("General Manager", PERSON_ADJACENT),
                    ("Senior Software Engineer", PERSON_SUMMARY),
                    ("Investment Manager", PERSON_SIGNAL),
                ]
            ],
        )
        store_profiles(conn)
        conn.close()

    def test_investor_cli_keeps_prepared_keywords_and_honors_limit_one(self):
        tmp = Path(self.tmp.name)
        query = "general partners at any seniority who can lead our software company's Series B with a $20M check"
        payload_path = tmp / "payload.json"
        payload_path.write_text(json.dumps({
            "normalized_query": query,
            "role_search_filters": {
                "bm25_queries": ["general partner", "venture partner"],
                "role_ids": ["general_partner", "venture_partner"],
            },
        }), encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(PIPELINE), "run", "--backend", "local", "--search-only",
             "--db", str(self.db), "--ledger", str(tmp / "ledger.json"),
             "--query", query, "--payload-json", str(payload_path), "--limit", "1"],
            cwd=ROOT, text=True, capture_output=True, timeout=60,
            env={**os.environ, "POWERPACKS_FAKE_EMBEDDINGS": "1", "OPENAI_API_KEY": ""},
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        output = json.loads(result.stdout)
        self.assertEqual(output["status"], "completed")
        self.assertEqual(output["summary"]["returned_people"], 1)
        self.assertEqual(output["summary"]["hydrated"], 1)
        state = json.loads(Path(output["state"]).read_text())
        filters = next(step for step in state["steps"] if step["id"] == "expand_search_request")["output"]["role_search_filters"]
        self.assertEqual(filters["bm25_queries"], ["general partner", "venture partner"])
        self.assertNotIn("seniority_bands", filters)
        self.assertNotIn("funding_amount_min", filters)
        with Path(output["artifacts"]["csv"]).open(newline="") as handle:
            self.assertEqual(len(list(CsvIO.dict_reader(handle))), 1)


class SearchTitleTests(unittest.TestCase):
    def test_title_keeps_five_words_and_fits(self):
        module = load_pipeline_module()
        self.assertEqual(module.clamp_title("  Open-source   LLM builders "), "Open-source LLM builders")
        self.assertEqual(module.clamp_title("People who build with or operate open-source LLMs heavily"),
                         "People who build with or")
        long = module.clamp_title("Supercalifragilisticexpialidocious " * 3)
        self.assertEqual(len(long), module.TITLE_CHARS)
        self.assertTrue(long.endswith("…"))


class NarrowPoolPreviewTests(unittest.TestCase):
    def test_suspiciously_narrow_pool_is_flagged(self):
        module = load_pipeline_module()
        payload = {"normalized_query": "product managers in nyc",
                   "role_search_filters": {"seniority_bands": ["manager"], "cities": ["New York"]}}
        with mock.patch.object(module, "local_pool_estimate",
                               return_value={"status": "completed", "matched_people": 1, "total_people": 500}):
            preview = module.compact_preview_local(payload, Path("payload.json"), Path("db.duckdb"), [])
        self.assertTrue(any("suspiciously narrow" in note for note in preview["runtime_notes"]), preview["runtime_notes"])

    def test_healthy_pool_not_flagged(self):
        module = load_pipeline_module()
        payload = {"normalized_query": "engineers", "role_search_filters": {"cities": ["New York"]}}
        with mock.patch.object(module, "local_pool_estimate",
                               return_value={"status": "completed", "matched_people": 150, "total_people": 500}):
            preview = module.compact_preview_local(payload, Path("payload.json"), Path("db.duckdb"), [])
        self.assertFalse(any("suspiciously narrow" in note for note in preview["runtime_notes"]), preview["runtime_notes"])


class PreviewFilterKeysTests(unittest.TestCase):
    """The card edits every filter the person can set, so the preview must carry them."""

    EDITABLE = {
        "fields_of_study": ["Mathematics"], "degree_levels": ["PhD"],
        "graduation_year_min": 2010, "graduation_year_max": 2020,
        "role_tracks": ["engineering"], "investor_names": ["Sequoia"],
        "operator_interaction_min": 2, "operator_interaction_max": 9,
        "set_interaction_min": 1, "set_interaction_max": 5,
    }

    def test_local_preview_carries_the_education_role_and_interaction_keys(self):
        module = load_pipeline_module()
        payload = {"normalized_query": "scientists", "role_search_filters": {"cities": ["Boston"], **self.EDITABLE}}
        with mock.patch.object(module, "local_pool_estimate",
                               return_value={"status": "completed", "matched_people": 20, "total_people": 500}):
            preview = module.compact_preview_local(payload, Path("payload.json"), Path("db.duckdb"), [])
        for key, value in self.EDITABLE.items():
            with self.subTest(key=key):
                self.assertEqual(preview["filters"][key], value)

    def test_preview_filters_are_the_present_keys_without_the_toggles_beside_traits(self):
        module = load_pipeline_module()
        payload = {
            "role_search_filters": {"cities": ["Boston"], "is_current_role": True, "seniority_bands": [],
                                    "semantic_query": "people who ship", "role_core_patterns": [{"regex": "x"}]},
            "traits": [{"value": "Engineer", "temporal": "current", "meaning": "role"}],
        }
        self.assertEqual(module.preview_filters(payload), {"cities": ["Boston"]})
        payload["traits"] = []
        self.assertEqual(module.preview_filters(payload), {"cities": ["Boston"], "is_current_role": True})

    def test_local_payload_drops_investors_and_set_interactions_with_a_note(self):
        """Unsupported filters are dropped; owner interactions and company adjacency stay local."""
        module = load_pipeline_module()
        payload = {"role_search_filters": {
            "cities": ["Boston"], "investor_names": ["Example Capital"], "set_interaction_min": 2,
            "operator_interaction_min": 5, "operator_interaction_max": 20, "set_id": "remote-set",
            "set_interaction_max": 100, "company_adjacency_queries": ["CTO"],
        }}
        out, ignored = module.prepare_local_payload(payload)
        self.assertEqual(ignored, ["set_id", "investor_names", "set_interaction_max", "set_interaction_min"])
        self.assertEqual(out["role_search_filters"], {
            "cities": ["Boston"], "operator_interaction_min": 5, "operator_interaction_max": 20,
            "company_adjacency_queries": ["CTO"],
        })
        self.assertIn("the local index has no investors or set interactions; ignored: "
                      "investor_names, set_interaction_max, set_interaction_min",
                      out["notes"])

    def test_card_edits_apply_to_the_payload_and_log_each_one(self):
        """The card's JSON edits the prepared payload in code: null removes a key, the older alias
        goes with it, the keywords rebuild the patterns, traits are replaced; every edit
        lands in user-edits.jsonl."""
        module = load_pipeline_module()
        with tempfile.TemporaryDirectory() as directory:
            run_dir = Path(directory)
            payload = {
                "traits": [{"value": "Engineer", "temporal": "current", "meaning": "role"}],
                "role_search_filters": {
                    "cities": ["Boston"], "seniority_bands": ["senior", "staff"],
                    "bm25_queries": ["backend engineer", "platform engineer"],
                    "role_bm25_queries": ["backend engineer", "platform engineer"],
                    "role_core_patterns": [{"regex": "backend", "examples": ["backend engineer"]},
                                           {"regex": "platform", "examples": ["platform engineer"]}],
                },
            }
            edits = {
                "filters": {"seniority_bands": None, "bm25_queries": ["backend engineer"],
                            "cities": ["Boston", "Austin"]},
                "traits": [{"value": "Engineer", "temporal": "past", "meaning": "role"}],
            }
            out = module.apply_card_edits(payload, edits, run_dir)
            self.assertEqual(out["role_search_filters"], {
                "cities": ["Boston", "Austin"], "bm25_queries": ["backend engineer"],
                "is_current_role": False,
                "role_core_patterns": [{"regex": r"\b(backend\ engineer)\b", "examples": ["backend engineer"]}],
            })
            self.assertEqual(out["traits"][0]["temporal"], "past")
            self.assertEqual(payload["role_search_filters"]["seniority_bands"], ["senior", "staff"])
            rows = [json.loads(line) for line in (run_dir / "user-edits.jsonl").read_text().splitlines()]
            self.assertEqual([(row["kind"], row["note"]) for row in rows], [
                ("filter_edit", "seniority_bands"), ("filter_edit", "bm25_queries"),
                ("filter_edit", "cities"), ("query_edit", "traits"),
            ])
            self.assertEqual((rows[0]["before"], rows[0]["after"]), ('["senior", "staff"]', "null"))

    def test_prepare_and_run_take_the_card_edits(self):
        parser = load_pipeline_module().build_parser()
        self.assertEqual(parser.parse_args(["run", "--edits-json", "e.json"]).edits_json, "e.json")
        self.assertEqual(parser.parse_args(["prepare", "--query", "q", "--edits-json", "e.json"]).edits_json, "e.json")

    def test_quick_run_records_the_latest_expansion(self):
        """A state can hold several expand steps (an edited expansion appended); the run executes
        the latest, so that is the one the saved run shows."""
        module = load_pipeline_module()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module.ROOT = root
            module.QUICK_SEARCH_ROOT = root / ".powerpacks/search"
            module.DEEP_SEARCH_ROOT = root / ".powerpacks/deep-search"
            run = root / ".powerpacks/search/recruiters"
            run.mkdir(parents=True)
            artifacts = root / ".powerpacks/runs/artifacts/recruiters"
            artifacts.mkdir(parents=True)
            (artifacts / "rows.jsonl").write_text(json.dumps({"person_id": "p1", "name": "A"}) + "\n")
            (artifacts / "profiles.jsonl").write_text("")
            state = root / ".powerpacks/runs/recruiters.json"
            expansion = lambda city: {"id": "expand_search_request", "output": {
                "role_search_filters": {"metro_areas": [city], "bm25_queries": ["recruiter"], "semantic_query": "x"},
                "traits": [{"value": "Recruiter", "temporal": "current", "meaning": "role"}]}}
            state.write_text(json.dumps({"query": "recruiters", "steps": [expansion("Boston"), expansion("Austin")]}))
            ledger = run / "pipeline.ledger.json"
            ledger.write_text(json.dumps({
                "created_at": "2026-10-16T00:00:00Z", "steps": {},
                "artifacts": {"jsonl": ".powerpacks/runs/artifacts/recruiters/rows.jsonl",
                              "profiles_path": ".powerpacks/runs/artifacts/recruiters/profiles.jsonl"}}))
            module.record_quick_run({"ledger": str(ledger), "state": ".powerpacks/runs/recruiters.json",
                                     "status": "completed"})
            saved = json.loads((root / ".powerpacks/deep-search/recruiters/results.json").read_text())
        pond = saved["summary"]["pond_chain"][0]
        self.assertEqual(pond["filters"], {"metro_areas": ["Austin"], "bm25_queries": ["recruiter"]})
        self.assertEqual(pond["traits"], [{"value": "Recruiter", "temporal": "current", "meaning": "role"}])
        self.assertEqual(pond["result_count"], 1)

    def test_quick_run_on_a_set_records_who_knows_each_person(self):
        """A run on a Powerset set saves the set's attribution per person, the lookup the deep runs
        make; a local run reads its own index."""
        module = load_pipeline_module()
        known = {"p1": {"person_id": "p1", "total_interactions": 3,
                        "sources": [{"channel": "gmail", "total_interactions": 3, "operator_count": 1}],
                        "operators": [{"operator_id": "op1", "operator_name": "Owner", "channels": ["gmail"]}]}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module.ROOT = root
            module.QUICK_SEARCH_ROOT = root / ".powerpacks/search"
            module.DEEP_SEARCH_ROOT = root / ".powerpacks/deep-search"
            artifacts = root / ".powerpacks/runs/artifacts/founders"
            artifacts.mkdir(parents=True)
            (artifacts / "rows.jsonl").write_text(json.dumps({"person_id": "p1", "name": "A"}) + "\n")
            (artifacts / "profiles.jsonl").write_text("")
            state = root / ".powerpacks/runs/founders.json"
            state.write_text(json.dumps({"query": "founders", "steps": [
                {"id": "expand_search_request", "output": {"role_search_filters": {}}},
                {"id": "execute_role_search", "output": {"set_id": "s1"}},
                {"id": "hydrate_people", "output": {"person_attribution": known}},
            ]}))
            for slug, mode, expected in (("founders", None, known), ("founders-local", "local_duckdb", known)):
                run = root / ".powerpacks/search" / slug
                run.mkdir(parents=True)
                ledger = run / "pipeline.ledger.json"
                ledger.write_text(json.dumps({
                    "created_at": "2026-10-16T00:00:00Z", "steps": {}, **({"mode": mode, "duckdb": "local.duckdb"} if mode else {}),
                    "artifacts": {"jsonl": ".powerpacks/runs/artifacts/founders/rows.jsonl",
                                  "profiles_path": ".powerpacks/runs/artifacts/founders/profiles.jsonl"}}))
                with mock.patch.object(module.powerset_api, "person_attribution", return_value=known) as fetch, \
                        mock.patch("packs.search.primitives.deep_search.person_attribution.local_network_attribution", return_value=known) as local_fetch:
                    module.record_quick_run({"ledger": str(ledger), "state": ".powerpacks/runs/founders.json",
                                             "status": "completed", "env_file": ".env"})
                saved = json.loads((root / ".powerpacks/deep-search" / slug / "results.json").read_text())
                with self.subTest(slug=slug):
                    self.assertEqual(saved.get("person_attribution"), expected)
                    if mode:
                        fetch.assert_not_called()
                        local_fetch.assert_called_once_with(Path("local.duckdb"), ["p1"])
                    else:
                        fetch.assert_not_called()
                        local_fetch.assert_not_called()

    def test_a_failed_hydration_attribution_lookup_is_recorded_in_the_run(self):
        """The chat drops the pipeline's stderr, so a failed attribution lookup must land in results.json."""
        module = load_pipeline_module()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            module.ROOT = root
            module.QUICK_SEARCH_ROOT = root / ".powerpacks/search"
            module.DEEP_SEARCH_ROOT = root / ".powerpacks/deep-search"
            artifacts = root / ".powerpacks/runs/artifacts/founders"
            artifacts.mkdir(parents=True)
            (artifacts / "rows.jsonl").write_text(json.dumps({"person_id": "p1", "name": "A"}) + "\n")
            (artifacts / "profiles.jsonl").write_text("")
            state = root / ".powerpacks/runs/founders.json"
            state.write_text(json.dumps({"query": "founders", "steps": [
                {"id": "expand_search_request", "output": {"role_search_filters": {}}},
                {"id": "execute_role_search", "output": {"set_id": "s1"}},
                {"id": "hydrate_people", "output": {"person_attribution_error": "RuntimeError: unavailable"}},
            ]}))
            run = root / ".powerpacks/search/founders"
            run.mkdir(parents=True)
            ledger = run / "pipeline.ledger.json"
            ledger.write_text(json.dumps({
                "created_at": "2026-10-16T00:00:00Z", "steps": {},
                "artifacts": {"jsonl": ".powerpacks/runs/artifacts/founders/rows.jsonl",
                              "profiles_path": ".powerpacks/runs/artifacts/founders/profiles.jsonl"}}))
            with mock.patch.object(module.powerset_api, "person_attribution") as fetch:
                module.record_quick_run({"ledger": str(ledger), "state": ".powerpacks/runs/founders.json",
                                         "status": "completed", "env_file": ".env"})
                fetch.assert_not_called()
            saved = json.loads((root / ".powerpacks/deep-search/founders/results.json").read_text())
            self.assertNotIn("person_attribution", saved)
            self.assertEqual(saved["person_attribution_error"], "RuntimeError: unavailable")

    def test_powerset_preview_carries_the_same_keys(self):
        module = load_pipeline_module()
        payload = {"normalized_query": "scientists", "role_search_filters": {"cities": ["Boston"], **self.EDITABLE}}
        preview = module.compact_preview(payload, Path("payload.json"), [])
        for key, value in self.EDITABLE.items():
            with self.subTest(key=key):
                self.assertEqual(preview["filters"][key], value)


class AgeFilterPreviewTests(unittest.TestCase):
    def test_age_constraint_visible_with_boundary_note(self):
        module = load_pipeline_module()
        payload = {"normalized_query": "founders under 30",
                   "role_search_filters": {"cities": ["San Francisco"], "age_max": 29}}
        with mock.patch.object(module, "local_pool_estimate",
                               return_value={"status": "completed", "matched_people": 20, "total_people": 500}):
            preview = module.compact_preview_local(payload, Path("payload.json"), Path("db.duckdb"), [])
        self.assertEqual(preview["filters"]["age_max"], 29)
        boundary = datetime.now().year - 29
        self.assertTrue(any(f"inferred_birth_year >= {boundary}" in note for note in preview["runtime_notes"]),
                        preview["runtime_notes"])

    def test_age_min_boundary_note(self):
        module = load_pipeline_module()
        payload = {"normalized_query": "executives over 50", "role_search_filters": {"age_min": 50}}
        with mock.patch.object(module, "local_pool_estimate",
                               return_value={"status": "completed", "matched_people": 20, "total_people": 500}):
            preview = module.compact_preview_local(payload, Path("payload.json"), Path("db.duckdb"), [])
        self.assertEqual(preview["filters"]["age_min"], 50)
        boundary = datetime.now().year - 50
        self.assertTrue(any(f"inferred_birth_year <= {boundary}" in note for note in preview["runtime_notes"]),
                        preview["runtime_notes"])

    def test_no_age_note_without_age_filters(self):
        module = load_pipeline_module()
        payload = {"normalized_query": "engineers", "role_search_filters": {"cities": ["New York"]}}
        with mock.patch.object(module, "local_pool_estimate",
                               return_value={"status": "completed", "matched_people": 150, "total_people": 500}):
            preview = module.compact_preview_local(payload, Path("payload.json"), Path("db.duckdb"), [])
        self.assertFalse(any("inferred_birth_year" in note for note in preview["runtime_notes"]), preview["runtime_notes"])



class ScopeIsAnArgumentTests(unittest.TestCase):
    """The scope is only ever an argument: the environment and .env never pick the backend or the set."""

    def parse(self, env: dict[str, str], *flags: str) -> tuple[str, str, str | None]:
        from packs.search.primitives.search_network_pipeline import search_network_pipeline as pipeline

        with mock.patch.dict(os.environ, env, clear=False):
            args = pipeline.build_parser().parse_args(["run", "--query", "q", *flags])
        return args.backend, args.db, args.set_id

    def test_nothing_in_the_environment_changes_the_default(self) -> None:
        stale = {"POWERPACKS_LOCAL_SEARCH_DB": "/idx/local-search.duckdb", "POWERPACKS_DEFAULT_SET_ID": "abc"}
        self.assertEqual(self.parse(stale), ("powerset", pipeline_default_db(), None))
        self.assertEqual(self.parse({}), ("powerset", pipeline_default_db(), None))

    def test_the_flags_carry_the_scope(self) -> None:
        self.assertEqual(self.parse({}, "--set-id", "abc")[::2], ("powerset", "abc"))
        self.assertEqual(self.parse({}, "--backend", "local", "--db", "/other.duckdb"), ("local", "/other.duckdb", None))

    def test_prepare_pins_the_set_into_the_payload(self) -> None:
        from packs.search.primitives.search_network_pipeline import search_network_pipeline as pipeline

        payload = pipeline.pin_payload_set_id({"normalized_query": "q", "role_search_filters": {"cities": ["SF"]}}, "abc")
        self.assertEqual(payload["role_search_filters"], {"cities": ["SF"], "set_id": "abc"})
        self.assertEqual(pipeline.compact_preview(payload, Path("/p.json"), [])["set_scope"], "abc")


class PrepareFastPatchTests(unittest.TestCase):
    def _seed_preview(self, out_dir: Path, *, set_id: str | None = None) -> None:
        filters = {"bm25_queries": ["social media manager"], "local_title_clustering_status": {"status": "completed"},
                   "role_core_patterns": [{"regex": r"\bsocial\ media\ manager\b", "examples": ["Social Media Manager"]}],
                   **({"set_id": set_id} if set_id else {})}
        payload = {"intent_type": "role_search", "normalized_query": "social media manager",
                   "traits": [{"value": "Social media manager", "temporal": "current", "meaning": "role"}],
                   "role_search_filters": filters,
                   **({"api_filters": {"company_ids": [{"id": "c1", "display_value": "Acme"}]}} if set_id else {})}
        (out_dir / "expand_search_request.json").write_text(json.dumps(payload))
        (out_dir / "expand_search_request.full.json").write_text(json.dumps(
            {"status": "completed", "query": "social media manager", "prompt_bundle": {"bundle_sha256": "abc123"}}))

    def test_prepare_local_fast_patches_filters_without_llm_re_expand(self) -> None:
        mod = load_pipeline_module()
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(os.environ):
            root, db, out_dir = Path(directory), Path(directory) / "local.duckdb", Path(directory) / "preview"
            write_local_search_db(db); out_dir.mkdir(); self._seed_preview(out_dir)
            edits = root / "card-edits.json"
            edits.write_text(json.dumps({"filters": {"metro_areas": ["San Francisco Bay Area"], "investor_names": ["Sequoia"]}}))
            args = mod.build_parser().parse_args(["prepare", "--backend", "local", "--db", str(db),
                "--query", "social media manager", "--output-dir", str(out_dir), "--edits-json", str(edits)])
            emitted: list[dict] = []
            with mock.patch.object(mod, "_expand_query") as exp, mock.patch.object(mod, "_local_title_clusters") as lc, \
                    mock.patch.object(mod, "_apply_title_clusters") as tc, mock.patch.object(mod, "emit", side_effect=emitted.append):
                self.assertEqual(mod.cmd_prepare(args), 0)
            exp.assert_not_called(); lc.assert_not_called(); tc.assert_not_called()
            self.assertEqual((emitted[0]["status"], emitted[0]["ignored_remote_scope_keys"],
                              emitted[0]["preview"]["filters"]["metro_areas"]),
                             ("preview_ready", ["investor_names"], ["San Francisco Bay Area"]))
            pool = emitted[0]["preview"]["pool_estimate"]
            self.assertEqual(pool["status"], "completed")
            self.assertTrue(0 < pool["matched_people"] < pool["total_people"])
            saved = json.loads((out_dir / "expand_search_request.json").read_text())
            self.assertEqual(saved["role_search_filters"]["metro_areas"], ["San Francisco Bay Area"])
            self.assertNotIn("investor_names", saved["role_search_filters"])
            self.assertEqual(saved["role_search_filters"]["bm25_queries"], ["social media manager"])
            self.assertEqual([t["value"] for t in saved["traits"]], ["Social media manager", "Based in San Francisco Bay Area"])

    def test_prepare_powerset_fast_patches_and_guards_fallback(self) -> None:
        mod = load_pipeline_module()
        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(os.environ):
            root, out_dir, edits = Path(directory), Path(directory) / "preview", Path(directory) / "card-edits.json"
            out_dir.mkdir(); self._seed_preview(out_dir, set_id="s1")
            base = ["prepare", "--backend", "powerset", "--set-id", "s1", "--output-dir", str(out_dir), "--edits-json", str(edits)]
            edits.write_text(json.dumps({"filters": {"states": ["California"]}}))
            ok_args = mod.build_parser().parse_args([*base, "--query", "social media manager"])
            emitted: list[dict] = []
            with mock.patch.object(mod, "_expand_query") as exp, mock.patch.object(mod.cloud_search, "resolve") as res, \
                    mock.patch.object(mod, "_drop_unintended_places") as drop, mock.patch.object(mod, "_apply_title_clusters") as tc, \
                    mock.patch.object(mod, "emit", side_effect=emitted.append):
                self.assertEqual(mod.cmd_prepare(ok_args), 0)
            exp.assert_not_called(); res.assert_not_called(); drop.assert_not_called(); tc.assert_not_called()
            self.assertEqual((emitted[0]["status"], emitted[0]["preview"]["filters"]["states"]), ("preview_ready", ["California"]))
            self.assertIn("--set-id s1", emitted[0]["execute_command"])
            saved = json.loads((out_dir / "expand_search_request.json").read_text())
            self.assertEqual(saved["api_filters"], {"company_ids": [{"id": "c1", "display_value": "Acme"}]})
            self.assertEqual([t["value"] for t in saved["traits"]], ["Social media manager", "Based in California"])
            self.assertTrue(mod._can_fast_patch_prepare(ok_args, out_dir))
            self.assertFalse(mod._can_fast_patch_prepare(mod.build_parser().parse_args([*base, "--query", "social media manager in California"]), out_dir))
            for bad in ({"filters": {"states": ["California"]}, "traits": [{"value": "TikTok", "temporal": "all", "meaning": "skill"}]},
                        {"filters": {"states": ["California"]}, "traits": []},
                        {"filters": {"states": ["California"]}, "query": "growth marketers"}, {"filters": {}}):
                edits.write_text(json.dumps(bad)); self.assertFalse(mod._can_fast_patch_prepare(ok_args, out_dir))
            edits.write_text(json.dumps({"filters": {"states": ["California"]}, "traits": [{"value": "TikTok", "temporal": "all", "meaning": "skill"}]}))
            expanded = {"status": "completed", "traits": [{"value": "TikTok", "temporal": "all", "meaning": "skill"}],
                        "role_search_filters": {"bm25_queries": ["social media manager"]}}
            with mock.patch.object(mod, "_expand_query", return_value=(expanded, out_dir / "expand-prompts")) as exp, \
                    mock.patch.object(mod.cloud_search, "resolve", side_effect=lambda _env, p, _sid: (p, [], [])), \
                    mock.patch.object(mod, "_drop_unintended_places", side_effect=lambda p, **_: p), \
                    mock.patch.object(mod, "_apply_title_clusters", side_effect=lambda p, *_, **__: p), mock.patch.object(mod, "emit"):
                self.assertEqual(mod.cmd_prepare(ok_args), 0)
            exp.assert_called_once()
            edits.write_text(json.dumps({"filters": {"states": ["California"]}}))
            (out_dir / "pipeline.ledger.json").write_text("{}"); self.assertFalse(mod._can_fast_patch_prepare(ok_args, out_dir))
            (out_dir / "pipeline.ledger.json").unlink(); (out_dir / "expand_search_request.full.json").unlink()
            self.assertFalse(mod._can_fast_patch_prepare(ok_args, out_dir))


def pipeline_default_db() -> str:
    from packs.search.primitives.search_network_pipeline import search_network_pipeline as pipeline

    return pipeline.DEFAULT_LOCAL_DB


if __name__ == "__main__":
    unittest.main()

