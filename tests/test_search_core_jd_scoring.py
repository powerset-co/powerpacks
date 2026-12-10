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

import tiktoken

from packs.ingestion.primitives.deep_context_v2 import decisions
from packs.search.core.jd_scoring import (
    JD_DECISIONS_V2_QUESTIONS,
    JD_DECISIONS_V2_RUBRIC,
    blend_jd_screen_and_domain,
    bounded_jd_profile_evidence,
    build_jd_screen_request,
    parse_jd_screen_answers,
    truncate_company_description,
)
from packs.search.primitives.deep_search import team_similarity
from packs.search.primitives.shared.openai_client import (
    _is_flex_capacity_error,
    create_chat_completion_resilient,
)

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
        # Even a short one-line JD must exceed OpenAI's 1,024-token prompt cache minimum.
        enc = tiktoken.get_encoding("o200k_base")
        self.assertGreaterEqual(len(enc.encode(prefix["text"])), 1024)
        self.assertEqual(req["questions"], JD_DECISIONS_V2_QUESTIONS)
        self.assertEqual(len(req["questions"]), 6)

    def test_bounded_jd_profile_evidence_preserves_top_level_role_when_positions_empty(self) -> None:
        ev = bounded_jd_profile_evidence(
            {"title": "Embedded Engineer", "company": "Acme", "positions": []},
            AS_OF,
        )
        self.assertEqual(ev["title"], "Embedded Engineer")
        self.assertEqual(ev["company"], "Acme")
        self.assertEqual(ev["positions"], [])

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

    def test_blend_jd_screen_and_domain_respects_prompt_bands_clamping_and_half_up(self) -> None:
        # Two below-3 assessments (CE=2.4, domain=2, fit=45) must NEVER promote to 3.
        below_three = blend_jd_screen_and_domain(screen_expected_rating=2.4, domain_score=2, domain_fit_0_100=45)
        self.assertLess(below_three["blended_score"], 2.5)
        self.assertEqual(below_three["blended_rating_1_to_5"], 2)

        # Prompt band 4 upper edge (fit=92) stays in band 4 (<4.5) rather than jumping to 5.
        band_four_hi = blend_jd_screen_and_domain(screen_expected_rating=None, domain_score=4, domain_fit_0_100=92)
        self.assertLess(band_four_hi["blended_score"], 4.5)
        self.assertEqual(band_four_hi["blended_rating_1_to_5"], 4)

        # Out-of-range domain_score is clamped to [1, 5] even without CE or fit.
        clamped = blend_jd_screen_and_domain(screen_expected_rating=None, domain_score=20, domain_fit_0_100=None)
        self.assertEqual(clamped, {"blended_score": 5.0, "blended_rating_1_to_5": 5})

        # Deterministic half-up rounding: both 3.5 -> 4 and 4.5 -> 5.
        self.assertEqual(
            blend_jd_screen_and_domain(screen_expected_rating=3.0, domain_score=4)["blended_rating_1_to_5"], 4
        )
        self.assertEqual(
            blend_jd_screen_and_domain(screen_expected_rating=4.0, domain_score=5)["blended_rating_1_to_5"], 5
        )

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

    def test_flex_429_tpm_rate_limit_does_not_fall_back_to_standard(self) -> None:
        class _Tpm429(Exception):
            status_code = 429

        err = _Tpm429("Rate limit reached for flex requests: tokens per minute exceeded")
        self.assertFalse(_is_flex_capacity_error(err))

    def test_embedding_batches_respect_aggregate_token_limit(self) -> None:
        long_text = "word " * 8000  # ~8,000 cl100k_base tokens each
        items = [(f"d{i}", long_text) for i in range(40)]
        batches = team_similarity._iter_embedding_batches(items)
        self.assertGreater(len(batches), 1)
        self.assertEqual(sum(len(b) for b in batches), 40)
        for batch in batches:
            total_tokens = sum(len(team_similarity.ENCODING.encode(text)) for _, text in batch)
            self.assertLessEqual(total_tokens, team_similarity.MAX_EMBED_BATCH_TOKENS)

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
