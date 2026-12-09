"""Unit tests for Climb C2 shared JD scoring core, Flex 429 fallback, and cache-aware Decisions logging."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import httpx

from packs.ingestion.primitives.deep_context_v2 import decisions
from packs.search.core.jd_scoring import (
    JD_DECISIONS_V2_QUESTIONS,
    JD_DECISIONS_V2_RUBRIC,
    blend_jd_screen_and_domain,
    bounded_jd_profile_evidence,
    build_clef_jd_screen_request,
    build_jd_screen_request,
    parse_clef_jd_screen_response,
    parse_jd_screen_answers,
    truncate_company_description,
)
from packs.search.primitives.shared.openai_client import create_chat_completion_resilient

AS_OF = "2026-12-09"
JD = "Staff Backend Engineer: design and operate distributed storage systems in Go or Rust."


class JdScoringCoreTests(unittest.TestCase):
    def test_truncate_company_description_caps_to_two_sentences_and_800_chars(self) -> None:
        text = "First sentence. Second sentence! Third sentence should be dropped."
        self.assertEqual(truncate_company_description(text), "First sentence. Second sentence!")
        long_text = " ".join(["word"] * 300)
        clipped = truncate_company_description(long_text, max_chars=120)
        self.assertLessEqual(len(clipped), 120)
        self.assertFalse(clipped.endswith(" "))

    def test_bounded_jd_profile_evidence_caps_positions_strips_investors_and_keeps_only_kept_employers(self) -> None:
        positions = [
            {
                "title": f"Role {i}",
                "company": f"Co{i}",
                "start": f"{1970 + i}-01",
                "end": None if i == 59 else f"{1971 + i}-01",
                "is_current": i == 59,
                "company_description": "A. B. C.",
                "investors": ["MegaVC"],
                "funding_date": "2025-01-01",
            }
            for i in range(60)
        ]
        ev = bounded_jd_profile_evidence(
            {"headline": "Staff SWE", "title": "Staff SWE", "company": "Co59", "positions": positions},
            AS_OF,
            max_positions=10,
        )
        self.assertNotIn("title", ev)
        self.assertNotIn("company", ev)
        self.assertEqual(len(ev["positions"]), 10)
        self.assertEqual(ev["positions"][-1]["title"], "Role 59")
        self.assertEqual(len(ev["companies"]), 10)
        for co in ev["companies"]:
            self.assertNotIn("investors", co)
            self.assertEqual(co["company_description"], "A. B.")

    def test_build_jd_screen_request_embeds_rubric_before_explicit_cache_breakpoint(self) -> None:
        req = build_jd_screen_request(
            jd=JD,
            profile={"headline": "Backend Eng", "positions": [{"title": "SWE", "company": "Acme"}]},
            as_of=AS_OF,
            model="test-screen-model",
        )
        self.assertEqual(req["model"], "test-screen-model")
        self.assertEqual(req["prompt_cache_options"], {"mode": "explicit"})
        prefix, suffix = req["input"][0]["content"]
        self.assertEqual(prefix["prompt_cache_breakpoint"], {"mode": "explicit"})
        self.assertNotIn("prompt_cache_breakpoint", suffix)
        self.assertIn(JD_DECISIONS_V2_RUBRIC[:100], prefix["text"])
        self.assertIn(JD, prefix["text"])
        self.assertEqual(req["questions"], JD_DECISIONS_V2_QUESTIONS)
        self.assertEqual(len(req["questions"]), 6)

    def test_parse_jd_screen_answers_computes_p3_expected_rating_and_predicates(self) -> None:
        answers = [
            {
                "type": "choice",
                "name": "capability",
                "choice": "4",
                "probabilities": [
                    {"value": "1", "probability": 0.05},
                    {"value": "2", "probability": 0.15},
                    {"value": "3", "probability": 0.30},
                    {"value": "4", "probability": 0.40},
                    {"value": "5", "probability": 0.10},
                ],
            },
            {"type": "predicate", "name": "core_work_match", "probability": 0.85},
            {"type": "predicate", "name": "essential_specialty", "probability": 0.72},
        ]
        parsed = parse_jd_screen_answers(answers, threshold=0.20)
        self.assertAlmostEqual(parsed["score"], 0.80, places=4)
        self.assertAlmostEqual(parsed["expected_rating"], 3.35, places=4)
        self.assertTrue(parsed["passed"])
        self.assertEqual(parsed["predicates"], {"core_work_match": 0.85, "essential_specialty": 0.72})

        refused = parse_jd_screen_answers([{"type": "refusal", "name": "capability"}])
        self.assertEqual((refused["score"], refused["passed"]), (0.0, False))

    def test_clef_request_bypasses_state_cap_and_parses_dict_probabilities(self) -> None:
        req = build_clef_jd_screen_request(
            jd=JD,
            profile={"headline": "Systems Eng", "positions": [{"title": "SWE", "company": "Acme"}]},
            as_of=AS_OF,
        )
        # Short placeholder state bypasses Cloudflare's 2,048-token hosted state cutoff.
        self.assertLess(len(req["state"]), 120)
        self.assertIn("evidence", req["questions"]["capability"]["instructions"])
        self.assertEqual(req["questions"]["capability"]["instructions"]["evidence"]["job"], JD)

        parsed = parse_clef_jd_screen_response(
            {
                "result": {
                    "answers": {
                        "capability": {"probabilities": {"0": 0.10, "1": 0.20, "2": 0.40, "3": 0.25, "4": 0.05}},
                        "core_work_match": {"noul": 0.82},
                        "worth_introducing": {"noul": 0.71},
                    }
                }
            },
            threshold=0.25,
        )
        self.assertAlmostEqual(parsed["score"], 0.70, places=4)
        self.assertAlmostEqual(parsed["expected_rating"], 2.95, places=4)
        self.assertTrue(parsed["passed"])
        self.assertEqual(parsed["predicates"]["core_work_match"], 0.82)

    def test_blend_jd_screen_and_domain_combines_continuous_scores(self) -> None:
        blended = blend_jd_screen_and_domain(screen_expected_rating=3.4, domain_score=3, domain_fit_0_100=65)
        # domain_cont = 1 + 4 * 0.65 = 3.6; 50/50 = 3.5 -> rounds to 4 or 3 (banker's rounding 3.5 -> 4)
        self.assertAlmostEqual(blended["blended_score"], 3.5, places=4)
        self.assertIn(blended["blended_rating_1_to_5"], (3, 4))

        unscorable = blend_jd_screen_and_domain(screen_expected_rating=3.4, domain_score=None, domain_fit_0_100=None)
        self.assertEqual(unscorable, {"blended_score": None, "blended_rating_1_to_5": None})


class ResilientFlexAndDecisionsCostTests(unittest.TestCase):
    def test_flex_429_falls_back_once_to_default_tier(self) -> None:
        seen: list[dict] = []

        class _Flex429(Exception):
            status_code = 429

        async def fake_create(**kwargs):
            seen.append(dict(kwargs))
            if kwargs.get("service_tier") == "flex":
                raise _Flex429("Error code: 429 - Flex does not have sufficient resources available")
            return SimpleNamespace(ok=True)

        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create)))
        resp = asyncio.run(create_chat_completion_resilient(client, model="gpt-6-luna", service_tier="flex"))
        self.assertTrue(resp.ok)
        self.assertEqual([c["service_tier"] for c in seen], ["flex", "default"])

    def test_decisions_log_usage_applies_cached_and_write_rates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "usage.jsonl"
            with mock.patch.dict(os.environ, {"POWERPACKS_USAGE_LOG": str(log_path)}):
                decisions._log_usage(
                    {"model": "gpt-6-luna"},
                    {
                        "usage": {
                            "input_tokens": 2000,
                            "input_tokens_details": {"cached_tokens": 1500, "cache_write_tokens": 0},
                        }
                    },
                    "luna_screen",
                    120,
                )
            row = json.loads(log_path.read_text(encoding="utf-8").strip())
            # 500 uncached * $0.10/1M + 1500 cached * $0.01/1M = $0.000065
            self.assertAlmostEqual(row["cost_usd"], 0.000065, places=9)
            self.assertEqual(row["cached_tokens"], 1500)


if __name__ == "__main__":
    unittest.main()
