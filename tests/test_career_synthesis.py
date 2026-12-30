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


if __name__ == "__main__":
    unittest.main()
