"""Tests for Career Synthesis indexing, query-aware summary BM25, and updated vertical fusion weights."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from packs.indexing.lib.artifacts import build_summary_records
from packs.indexing.lib.career_synthesis import (
    clip_clean,
    compact_profile_for_synthesis,
    profile_synthesis_hash,
    synthesize_career_summaries,
)
from packs.search.core.fusion import (
    DEFAULT_VERTICAL_WEIGHTS,
    fuse_vertical_scores,
    summary_bm25_queries,
)


class CareerSynthesisAndFusionTests(unittest.TestCase):
    def test_default_vertical_weights_prioritize_summary_over_role_and_company_signal(self):
        self.assertGreater(DEFAULT_VERTICAL_WEIGHTS["summary"], DEFAULT_VERTICAL_WEIGHTS["role"])
        self.assertGreater(DEFAULT_VERTICAL_WEIGHTS["role"], DEFAULT_VERTICAL_WEIGHTS["company_signal"])
        fused = fuse_vertical_scores({
            "role": {"p_role_only": 1.0, "p_multi": 0.2},
            "summary": {"p_multi": 0.9, "p_sum_only": 0.8},
            "company_signal": {"p_csig_only": 0.95},
        })
        self.assertGreater(fused["p_multi"], fused["p_role_only"])
        self.assertGreater(fused["p_sum_only"], fused["p_role_only"])
        self.assertGreater(fused["p_role_only"], fused["p_csig_only"])

    def test_summary_bm25_queries_prefers_raw_query_and_domain_terms(self):
        qs = summary_bm25_queries(
            "computer vision startup founder with data science background",
            ["computer vision object detection robotics"],
            fallback_role_bm25=["founder", "CEO"],
        )
        self.assertEqual(qs[0], "computer vision startup founder with data science background")
        self.assertEqual(len(qs), 2)
        self.assertIn("object", qs[1])
        self.assertIn("detection", qs[1])
        self.assertNotIn("computer", qs[1])  # deduplicated from raw_query

        fallback = summary_bm25_queries("", fallback_role_bm25=["Software Engineer"])
        self.assertEqual(fallback, ["Software Engineer"])

    def test_clip_clean_never_cuts_mid_word(self):
        text = "Builds industrial automation software for precision manufacturing factories worldwide."
        clipped = clip_clean(text, 35)
        self.assertFalse(clipped.endswith("soft"))
        self.assertTrue(text.startswith(clipped))

    def test_compact_profile_uses_company_lookup_and_no_employer_guard(self):
        prof = {
            "full_name": "Alex Rivera",
            "headline": "VP Operations",
            "positions": [
                {"title": "VP of Operations", "company_name": "Acme Robotics", "is_current": True},
                {"title": "Chief Operating Officer", "company_name": "", "is_current": False},
            ],
            "education": [{"school_name": "MIT", "degree": "Master's", "field_of_study": "Mechanical Engineering"}],
        }
        lookup = {
            "acme robotics": {
                "description": "Builds autonomous warehouse and factory automation robots.",
                "sector_types": ["robotics", "manufacturing_tech"],
            }
        }
        out = compact_profile_for_synthesis(prof, company_lookup=lookup)
        self.assertIn("has_current_position=True", out)
        self.assertIn("autonomous warehouse and factory automation robots", out)
        self.assertIn("(no employer listed)", out)
        self.assertIn("MIT Master's Mechanical Engineering", out)

    def test_synthesize_career_summaries_uses_content_hash_cache(self):
        calls: list[str] = []

        def fake_llm(text: str) -> str:
            calls.append(text)
            return "Alex Rivera is VP of Operations at Acme Robotics, building factory automation robots."

        people = [
            {
                "id": "p-1",
                "full_name": "Alex Rivera",
                "positions": [{"title": "VP of Operations", "company_name": "Acme Robotics", "is_current": True}],
            }
        ]
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "career_syntheses.jsonl"
            syn1, st1 = synthesize_career_summaries(
                people, person_id_fn=lambda r: r["id"], cache_path=cache, llm_fn=fake_llm
            )
            self.assertEqual(st1["generated"], 1)
            self.assertEqual(st1["cache_hits"], 0)
            self.assertEqual(len(calls), 1)
            self.assertIn("factory automation robots", syn1["p-1"])

            # Second run with identical profile hits cache with 0 LLM calls
            syn2, st2 = synthesize_career_summaries(
                people, person_id_fn=lambda r: r["id"], cache_path=cache, llm_fn=fake_llm
            )
            self.assertEqual(st2["generated"], 0)
            self.assertEqual(st2["cache_hits"], 1)
            self.assertEqual(len(calls), 1)
            self.assertEqual(syn2["p-1"], syn1["p-1"])

            # Changing profile invalidates hash and regenerates
            people_updated = [
                {
                    "id": "p-1",
                    "full_name": "Alex Rivera",
                    "positions": [{"title": "CEO", "company_name": "Acme Robotics", "is_current": True}],
                }
            ]
            _, st3 = synthesize_career_summaries(
                people_updated, person_id_fn=lambda r: r["id"], cache_path=cache, llm_fn=fake_llm
            )
            self.assertEqual(st3["generated"], 1)
            self.assertEqual(len(calls), 2)

    def test_build_summary_records_prefers_synthesized_summaries(self):
        people = [{"person_id": "p-1", "full_name": "Alex Rivera", "headline": "Ops", "summary": ""}]
        res = build_summary_records(
            people,
            "op-1",
            synthesized_summaries={"p-1": "Alex Rivera leads factory operations and industrial automation."},
        )
        rec = res["summaries"][0]
        self.assertIn("industrial automation", rec["summary"])
        self.assertIn("industrial", rec["summary_tokens"])
        self.assertEqual(res["internal_text"][0]["text"], rec["summary"])
        self.assertEqual(res["internal_text"][0]["career_synthesis_version"], "v3_synth_v3")

    def test_cloud_seed_hits_cache_by_person_id_and_invalidates_on_newer_role(self):
        calls: list[str] = []

        def fake_llm(text: str) -> str:
            calls.append(text)
            return "Regenerated V3 synthesis after a 2027 role change."

        with tempfile.TemporaryDirectory() as tmp:
            seed = Path(tmp) / "seed_career_syntheses.jsonl"
            seed.write_text(
                '{"person_id": "p-seeded", "id": "p-seeded", "hash": "different-cloud-hash", '
                '"source": "cloud_seed", "max_start_ym": 202612, "prompt_version": "v3_synth_v3", '
                '"summary": "Seeded Cloud V3 synthesis for Jordan Kim."}\n',
                encoding="utf-8",
            )
            cache = Path(tmp) / "run_career_syntheses.jsonl"

            # Same person with role from 2025 -> hits cloud_seed cache despite formatting/hash differences
            same_person = [{
                "id": "p-seeded",
                "full_name": "Jordan Kim",
                "positions": [{"title": "Staff Engineer", "company_name": "Acme", "start_date": "2025-02", "is_current": True}],
            }]
            syn1, st1 = synthesize_career_summaries(
                same_person,
                person_id_fn=lambda r: r["id"],
                cache_path=cache,
                seed_cache_paths=[str(seed)],  # string path must also be accepted cleanly
                llm_fn=fake_llm,
            )
            self.assertEqual(st1["cache_hits"], 1)
            self.assertEqual(st1["generated"], 0)
            self.assertEqual(syn1["p-seeded"], "Seeded Cloud V3 synthesis for Jordan Kim.")
            self.assertEqual(len(calls), 0)

            # New job starting in 2027-01 (> max_start_ym 202612) -> invalidates cloud_seed & regenerates
            promoted_person = [{
                "id": "p-seeded",
                "full_name": "Jordan Kim",
                "positions": [{"title": "VP Engineering", "company_name": "NextCo", "start_date": "2027-01", "is_current": True}],
            }]
            syn2, st2 = synthesize_career_summaries(
                promoted_person,
                person_id_fn=lambda r: r["id"],
                cache_path=cache,
                seed_cache_paths=[seed],
                llm_fn=fake_llm,
            )
            self.assertEqual(st2["cache_hits"], 0)
            self.assertEqual(st2["generated"], 1)
            self.assertIn("2027 role change", syn2["p-seeded"])
            self.assertEqual(len(calls), 1)

    def test_build_processing_pipeline_imports_and_declares_career_syntheses_input(self):
        from packs.indexing.primitives.build_processing_pipeline import build_processing_pipeline as bpp

        parser = bpp.build_parser()
        ns = parser.parse_args([
            "run",
            "--input", "people.csv",
            "--output-dir", "out",
            "--career-syntheses-input", "/tmp/career_syntheses.jsonl",
        ])
        self.assertEqual(ns.career_syntheses_input, "/tmp/career_syntheses.jsonl")
        self.assertIn("build_company_corpus", bpp.STEP_DEPENDENCIES["build_summary_records"])
        self.assertIn("gpt-6-luna", bpp.CHAT_MODEL_PRICES_PER_1K_USD)

    def test_sync_cloud_batch_payload_attaches_career_synthesis_version(self):
        import duckdb
        from packs.indexing.primitives.sync_cloud import sync_cloud

        P1 = "11111111-1111-1111-1111-111111111111"
        con = duckdb.connect(":memory:")
        try:
            con.execute("CREATE TABLE local_person_profiles (person_id VARCHAR, public_identifier VARCHAR, full_name VARCHAR, hydrated_context JSON)")
            con.execute("INSERT INTO local_person_profiles VALUES (?, 'jordan-kim', 'Jordan Kim', '{}')", [P1])
            con.execute("CREATE TABLE local_people_positions (id VARCHAR, base_id VARCHAR, person_id VARCHAR, company_id VARCHAR)")
            con.execute("CREATE TABLE local_people_education (id VARCHAR, base_id VARCHAR, person_id VARCHAR, canonical_education_id VARCHAR)")
            con.execute("CREATE TABLE local_companies (id VARCHAR)")
            con.execute("CREATE TABLE local_education (id VARCHAR)")
            con.execute(
                "CREATE TABLE local_summaries ("
                "id VARCHAR, base_id VARCHAR, person_id VARCHAR, summary VARCHAR, "
                "summary_tokens VARCHAR[], tech_skills VARCHAR[], vector FLOAT[], career_synthesis_version VARCHAR)"
            )
            con.execute(
                "INSERT INTO local_summaries VALUES (?, ?, ?, 'Holistic V3 synthesis.', ['holistic'], ['Python'], [0.1, 0.2], 'v3_synth_v3')",
                [P1, P1, P1],
            )
            people = {P1: {"person_id": P1, "public_identifier": "jordan-kim", "profile": {"full_name": "Jordan Kim"}, "sources": [], "emails": [], "_ordinals": {}}}
            body = sync_cloud.batch_payload(con, people, [P1], {P1: "h1"}, set())
            sum_docs = body["people"][0]["docs"]["summaries"]
            self.assertEqual(len(sum_docs), 1)
            self.assertEqual(sum_docs[0]["career_synthesis_version"], "v3_synth_v3")
        finally:
            con.close()


if __name__ == "__main__":
    unittest.main()
