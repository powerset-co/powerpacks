"""Unit tests for Big Tickets #1-#4 systemic recall fixes (local search + shared core)."""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from packs.search.core import location as loc
from packs.search.primitives.expand_search_request import parallel_extractors as pe

ROOT = Path(__file__).resolve().parents[1]
PROMPTS_DIR = ROOT / "packs/search/primitives/expand_search_request/prompts"
LIB_DIR = ROOT / "packs/search/primitives/lib"
SHARED_DIR = ROOT / "packs/search/primitives/shared"
for _p in (LIB_DIR, SHARED_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import search_common  # type: ignore[import-not-found]  # noqa: E402


class TestRecallBigTickets(unittest.TestCase):
    # ------------------------------------------------------------------
    # Big Ticket #1 — Seniority prompt alignment
    # ------------------------------------------------------------------
    def test_seniority_prompt_aligns_founders_vc_partners_leads_and_partner_titles(self) -> None:
        prompt = (PROMPTS_DIR / "seniority.txt").read_text(encoding="utf-8")
        self.assertNotIn('- "founders" → ["owner"]', prompt)
        self.assertIn('"founders" / "co-founders" → []', prompt)
        self.assertIn('["partner", "c-suite", "owner"]', prompt)
        self.assertIn('["staff", "senior", "manager"]', prompt)
        self.assertIn('"Partner Sales"', prompt)
        # Negative guard: legitimate narrow senior filter stays strict
        self.assertIn('- "senior engineers" → ["senior"]', prompt)

    # ------------------------------------------------------------------
    # Big Ticket #2 — Investor stage/portfolio/client leaks + domain intent
    # ------------------------------------------------------------------
    def test_merge_clears_stage_and_sectors_for_investor_entities(self) -> None:
        merged = pe._merge(
            role={},
            company={
                "entity_types": ["vc_firm"],
                "sector_types": ["ai_ml"],
                "funding_stage_min": None,
                "funding_stage_max": "seed",
            },
            location={},
            education={},
            temporal={},
            seniority={},
            social={},
            query="early-stage venture capital investor in AI",
        )
        self.assertEqual(merged.get("entity_types"), ["vc_firm"])
        self.assertNotIn("sector_types", merged)
        self.assertNotIn("funding_stage_min", merged)
        self.assertNotIn("funding_stage_max", merged)

    def test_merge_preserves_stage_for_startups_and_drops_redundant_startup_with_investors(self) -> None:
        startup = pe._merge(
            role={},
            company={
                "entity_types": ["venture_backed_startup"],
                "sector_types": ["fintech"],
                "funding_stage_min": "series_b",
                "funding_stage_max": "series_b",
            },
            location={},
            education={},
            temporal={},
            seniority={},
            social={},
            query="engineers at Series B fintech startups",
        )
        self.assertEqual(startup.get("funding_stage_min"), "series_b")
        self.assertEqual(startup.get("funding_stage_max"), "series_b")
        self.assertEqual(startup.get("sector_types"), ["fintech"])

        backed = pe._merge(
            role={},
            company={
                "investors": ["Sequoia Capital"],
                "entity_types": ["venture_backed_startup"],
            },
            location={},
            education={},
            temporal={},
            seniority={},
            social={},
            query="founders at Sequoia-backed startups",
        )
        self.assertEqual(backed.get("investor_names"), ["Sequoia Capital"])
        self.assertNotIn("entity_types", backed)

    def test_expand_query_parallel_deterministically_enables_domain_intent_for_soft_company_signals(self) -> None:
        async def _run(company_out: dict, traits_out: dict) -> dict:
            outputs = {
                "role": {"semantic_query": "Developer experience engineer", "bm25_queries": ["Developer Experience"]},
                "company": company_out,
                "location": {},
                "education": {},
                "temporal": {},
                "seniority": {"seniority_bands": []},
                "social": {},
                "trait_generation": traits_out,
                "company_adjacency": {},
                "interaction": {},
            }

            async def _fake_extract(_client, name, *_args, **_kwargs):
                return outputs[name]

            async def _fake_traits(_client, _query, **_kwargs):
                return outputs["trait_generation"]

            with (
                patch.object(pe, "make_async_openai_client", return_value=object()),
                patch.object(pe, "_extract", new=AsyncMock(side_effect=_fake_extract)),
                patch.object(pe, "generate_pond_traits", new=AsyncMock(side_effect=_fake_traits)),
            ):
                return await pe.expand_query_parallel("test query", api_key="test-key")

        # Soft industry company semantic query without named companies -> has_domain_intent=True
        soft = asyncio.run(_run(
            {"company_semantic_queries": ["consumer technology apps"]},
            {"traits": [{"value": "Developer experience engineer", "temporal": "current", "meaning": "role"}], "has_domain_intent": False},
        ))
        self.assertTrue(soft["has_domain_intent"])
        self.assertTrue(soft["role_search_filters"]["has_domain_intent"])

        # Explicit named company -> stays False when traits says False
        named = asyncio.run(_run(
            {"company_names": ["Stripe"], "sector_types": ["fintech"]},
            {"traits": [{"value": "Engineer at Stripe", "temporal": "current", "meaning": "role"}], "has_domain_intent": False},
        ))
        self.assertFalse(named["has_domain_intent"])
        self.assertFalse(named["role_search_filters"]["has_domain_intent"])

        # Explicit investor -> stays False when traits says False
        inv = asyncio.run(_run(
            {"investors": ["Sequoia Capital"], "sector_types": ["fintech"]},
            {"traits": [{"value": "Founder", "temporal": "current", "meaning": "role"}], "has_domain_intent": False},
        ))
        self.assertFalse(inv["has_domain_intent"])

    def test_company_and_location_prompts_exclude_portfolio_and_exited_founder(self) -> None:
        company_prompt = (PROMPTS_DIR / "company.txt").read_text(encoding="utf-8")
        location_prompt = (PROMPTS_DIR / "location.txt").read_text(encoding="utf-8")
        self.assertIn("exited founder", company_prompt)
        self.assertIn("advising venture capital and private equity funds", company_prompt)
        self.assertIn("NOT portfolio or client locations", location_prompt)

    # ------------------------------------------------------------------
    # Big Ticket #3 — Location & metro search-time expansion
    # ------------------------------------------------------------------
    def test_location_suburb_fallbacks_exonyms_and_metro_in_city(self) -> None:
        # Suburb fallbacks for Bay Area, LA, and Miami
        sf_fb = loc.metro_suburb_fallbacks("San Francisco Bay Area")
        self.assertEqual(len(sf_fb), 1)
        self.assertTrue({"South San Francisco", "Burlingame", "Montara", "Portola Valley"}.issubset(set(sf_fb[0]["cities"])))
        self.assertEqual(sf_fb[0]["states"], ["California", "CA"])

        la_fb = loc.metro_suburb_fallbacks("Los Angeles Metropolitan Area")
        self.assertTrue({"Culver City", "Culver City, California"}.issubset(set(la_fb[0]["cities"])))
        self.assertEqual(la_fb[0]["states"], ["California", "CA"])

        mia_fb = loc.metro_suburb_fallbacks("Miami Metropolitan Area")
        self.assertTrue({"Miami Beach", "Coral Gables", "Boca Raton"}.issubset(set(mia_fb[0]["cities"])))
        self.assertEqual(mia_fb[0]["states"], ["Florida", "FL"])

        # Country-scoped exonyms for London, Delhi, Abu Dhabi, Barcelona, Jakarta
        self.assertTrue({"London", "Greater London", "Greater London, England"}.issubset(set(loc.expand_city_variants("London"))))
        self.assertEqual(loc.expand_city_variants("London", country="Canada"), ["London"])
        self.assertTrue({"Delhi", "New Delhi", "West Delhi", "Delhi NCR"}.issubset(set(loc.expand_city_variants("Delhi"))))
        self.assertTrue({"Abu Dhabi", "Abu Dhabi Emirate"}.issubset(set(loc.expand_city_variants("Abu Dhabi"))))
        self.assertTrue({"Barcelona", "Greater Barcelona Metropolitan Area"}.issubset(set(loc.expand_city_variants("Barcelona"))))
        self.assertTrue({"Jakarta", "Jakarta Metropolitan Area"}.issubset(set(loc.expand_city_variants("Jakarta"))))

        # Local DuckDB filter OR-matches literal metro strings in `city`
        det = search_common.filters_from_role_payload({"metro_areas": ["Detroit Metropolitan Area"]})
        self.assertIsNotNone(det)
        assert det is not None
        self.assertEqual(det[0], "Or")
        self.assertIn(("metro_areas", "ContainsAny", ["Detroit Metropolitan Area"]), det[1])
        self.assertIn(("city", "In", ["Detroit Metropolitan Area"]), det[1])

    # ------------------------------------------------------------------
    # Big Ticket #4 — Education broad majors & MBA fix
    # ------------------------------------------------------------------
    def test_education_prompt_fixes_mba_and_restricts_to_broad_majors(self) -> None:
        prompt = (PROMPTS_DIR / "education.txt").read_text(encoding="utf-8")
        self.assertNotIn('→ fields_of_study: ["Business Administration", "MBA"]', prompt)
        self.assertIn("BROAD DEGREE-GRANTING MAJORS ONLY", prompt)
        self.assertIn("Natural Language Processing", prompt)
        self.assertIn("Pre-Medicine", prompt)


if __name__ == "__main__":
    unittest.main()
