"""Filters as hard traits: written from a template, shown met on every result, never LLM-scored."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from packs.search.primitives.cloud_search import cloud_search
from packs.search.primitives.persist_search_results import results_io
from packs.search.primitives.shared.hard_traits import hard_traits, soft_traits, with_hard_traits

FILTERS = {
    "metro_areas": ["San Francisco Bay Area"],
    "age_max": 35,
    "education_names": ["Stanford University"],
    "x_followers_min": 10000,
    "company_names": ["Stripe"],
    "is_current_company": True,
    "sector_types": ["fintech", "ai_ml"],
    "funding_stage_min": "seed",
    "funding_stage_max": "series_b",
    "seniority_bands": ["senior"],
    "bm25_queries": ["software engineer"],
    "semantic_query": "Engineers who build payment systems",
}


class HardTraitTests(unittest.TestCase):
    def test_each_filter_group_is_one_hard_trait_written_from_a_template(self) -> None:
        traits = {trait["value"]: trait for trait in hard_traits(FILTERS)}
        self.assertEqual(list(traits), [
            "Based in San Francisco Bay Area",
            "Age 35 or under",
            "Works at Stripe",
            "Works at a fintech or AI/ML company",
            "Company at seed to series B stage",
            "Went to Stanford University",
            "More than 10k X followers",
        ])
        self.assertTrue(all(trait["hard"] is True for trait in traits.values()))
        self.assertEqual(traits["Based in San Francisco Bay Area"]["keys"], ["metro_areas"])
        # The company's currentness rides on its trait, so the run derives it as before.
        self.assertEqual(traits["Works at Stripe"]["temporal"], "current")
        self.assertEqual([t["value"] for t in hard_traits({"sector_types": ["ai_ml"], "degree_levels": ["MBA"]})],
                         ["Has worked at an AI/ML company", "Has an MBA degree"])

    def test_seniority_role_keywords_and_the_role_query_make_no_trait(self) -> None:
        self.assertEqual(hard_traits({"seniority_bands": ["senior"], "bm25_queries": ["engineer"],
                                      "semantic_query": "x", "role_ids": ["software_engineer"]}), [])

    def test_soft_union_and_staged_sectors_make_no_hard_trait(self) -> None:
        for strategy in ("soft_union", "staged"):
            with self.subTest(strategy=strategy):
                self.assertEqual(
                    hard_traits({"sector_types": ["manufacturing_tech"], "company_sector_strategy": strategy}),
                    [],
                )
        self.assertEqual(
            [t["value"] for t in hard_traits({"sector_types": ["manufacturing_tech"], "company_sector_strategy": "hard_filter"})],
            ["Has worked at a manufacturing tech company"],
        )

    def test_soft_traits_are_never_dropped_and_hard_traits_are_rebuilt(self) -> None:
        payload = {"role_search_filters": FILTERS, "traits": [
            {"value": "Software engineer", "temporal": "current", "meaning": "role"},
            {"value": "Attended Stanford", "temporal": "all", "meaning": "education"},
            {"value": "Old text", "temporal": "all", "meaning": "location", "hard": True, "keys": ["cities"]},
        ]}
        traits = with_hard_traits(payload)["traits"]
        self.assertEqual([trait["value"] for trait in soft_traits(traits)],
                         ["Software engineer", "Attended Stanford"])
        self.assertNotIn("Old text", [trait["value"] for trait in traits])

    def test_multi_company_and_bundled_education_soft_traits_stay_intact_for_scoring(self) -> None:
        multi = with_hard_traits({
            "role_search_filters": {"company_names": ["Google", "Stripe"]},
            "traits": [
                {"value": "Has worked at Google", "temporal": "all", "meaning": "company"},
                {"value": "Has worked at Stripe", "temporal": "all", "meaning": "company"},
            ],
        })
        self.assertEqual([t["value"] for t in soft_traits(multi["traits"])],
                         ["Has worked at Google", "Has worked at Stripe"])
        bundled = with_hard_traits({
            "role_search_filters": {"education_names": ["Stanford University"], "fields_of_study": ["Computer Science"]},
            "traits": [{"value": "Computer Science degree from Stanford", "temporal": "all", "meaning": "education"}],
        })
        self.assertEqual([t["value"] for t in soft_traits(bundled["traits"])],
                         ["Computer Science degree from Stanford"])

    def test_a_soft_trait_no_filter_covers_stays(self) -> None:
        payload = {"role_search_filters": {"company_semantic_queries": ["sells to banks"]}, "traits": [
            {"value": "Works at a company selling to banks", "temporal": "current", "meaning": "company"}]}
        self.assertEqual(with_hard_traits(payload)["traits"], payload["traits"])

    def test_the_api_ranker_gets_only_soft_traits(self) -> None:
        payload = with_hard_traits({"role_search_filters": {"cities": ["Austin"]}, "traits": [
            {"value": "Engineer", "temporal": "current", "meaning": "role"}]})
        request = cloud_search.api_request(None, payload, query="q", set_id="s1", limit=0)
        self.assertEqual(request["traits"], [{"value": "Engineer", "temporal": "current", "meaning": "role"}])
        self.assertEqual(request["cities"], ["Austin"])

    def test_every_result_shows_each_hard_trait_met_in_the_persons_words(self) -> None:
        payload = with_hard_traits({"role_search_filters": {"metro_areas": ["Austin Metro"], "age_max": 35},
                                    "traits": [{"value": "Engineer", "temporal": "current", "meaning": "role"}]})
        with tempfile.TemporaryDirectory() as tmp:
            profiles = Path(tmp) / "profiles.jsonl"
            profiles.write_text(json.dumps({"person_id": "p1", "name": "Avery", "location": "Austin, Texas",
                                            "inferred_age": 31}) + "\n")
            ranking = Path(tmp) / "query_results.csv"
            ranking.write_text("person_id,final_score,trait_scores\n"
                               'p1,0.9,"{""Engineer"": {""score"": 0.9, ""reason"": ""Builds APIs.""}}"\n')
            rows = results_io.result_rows({"steps": [
                {"id": "expand_search_request", "output": payload},
                {"id": "hydrate_people", "output": {"profiles_path": str(profiles)}},
                {"id": "llm_rerank_candidates", "output": {"ranked_candidate_ids": ["p1"],
                                                           "artifacts": {"query_results_csv": str(ranking)}}},
            ]})
        scores = json.loads(rows[0]["trait_scores"])
        self.assertEqual(scores["Engineer"]["score"], 0.9)
        self.assertEqual(scores["Based in Austin Metro"],
                         {"score": 1.0, "confidence": 1.0, "reason": "Lives in Austin, Texas.",
                          "meaning": "location", "hard": True})
        self.assertEqual(scores["Age 35 or under"]["reason"], "About 31 years old.")

    def test_with_hard_scores_preserves_llm_scores_without_overwriting(self) -> None:
        hard = hard_traits({"company_names": ["Stripe"], "is_current_company": True})
        existing = json.dumps({"Works at Stripe": {"score": 0.95, "reason": "Staff Engineer at Stripe.", "meaning": "company"}})
        merged = json.loads(results_io.with_hard_scores(existing, hard, {}))
        self.assertEqual(merged["Works at Stripe"]["score"], 0.95)
        self.assertEqual(merged["Works at Stripe"]["reason"], "Staff Engineer at Stripe.")
        self.assertNotIn("hard", merged["Works at Stripe"])

    def test_person_location_qualifier_vs_or_formatting(self) -> None:
        for filters, label, keys in (
            ({"states": ["California"]}, "Based in California", ["states"]),
            ({"states": ["Georgia"], "countries": ["United States"]}, "Based in Georgia, United States", ["states", "countries"]),
            ({"states": ["Victoria"], "countries": ["Australia"]}, "Based in Victoria, Australia", ["states", "countries"]),
            ({"cities": ["Portland", "Seattle"], "countries": ["United States"]}, "Based in Portland or Seattle, United States", ["cities", "countries"]),
            ({"cities": ["London"], "countries": ["United Kingdom"]}, "Based in London, United Kingdom", ["cities", "countries"]),
            ({"cities": ["London"], "countries": ["France"]}, "Based in London or France", ["cities", "countries"]),
            ({"states": ["California"], "countries": ["Canada"]}, "Based in California or Canada", ["states", "countries"]),
            ({"states": ["Georgia"], "countries": ["United States", "Canada"]}, "Based in Georgia, United States or Canada", ["states", "countries"]),
            ({"cities": ["Miami"], "macro_regions": ["LATAM"]}, "Based in Miami or LATAM", ["cities", "macro_regions"]),
            ({"metro_areas": ["San Francisco Bay Area"], "countries": ["United Kingdom"]}, "Based in San Francisco Bay Area or United Kingdom", ["metro_areas", "countries"]),
            ({"company_states": ["California"], "company_countries": ["United States"]}, "Company based in California or United States", ["company_states", "company_countries"]),
        ):
            with self.subTest(filters=filters):
                self.assertEqual([(t["value"], t["keys"]) for t in hard_traits(filters)], [(label, keys)])


class HardTraitPipelineTests(unittest.TestCase):
    """The pipeline module loads the judges (tiktoken), so these run where its encodings are."""

    @classmethod
    def setUpClass(cls) -> None:
        from packs.search.primitives.llm_rerank_candidates import llm_rerank_candidates
        from packs.search.primitives.search_network_pipeline import search_network_pipeline
        cls.pipeline = search_network_pipeline
        cls.rerank = llm_rerank_candidates

    def test_a_search_whose_traits_are_all_hard_skips_the_judge(self) -> None:
        args = SimpleNamespace(jd_file=None)
        hard_only = with_hard_traits({"role_search_filters": {"cities": ["Austin"]}, "traits": []})
        self.assertFalse(self.pipeline.needs_judge(args, hard_only))
        mixed = {**hard_only, "traits": [{"value": "Engineer", "temporal": "all", "meaning": "role"},
                                         *hard_only["traits"]]}
        self.assertTrue(self.pipeline.needs_judge(args, mixed))
        # A search saved before traits existed still runs its judge.
        self.assertTrue(self.pipeline.needs_judge(args, {"traits": []}))

    def test_pure_filter_expand_without_soft_traits_is_accepted_when_hard_traits_exist(self) -> None:
        out = {"intent_type": "role_search", "role_search_filters": {"cities": ["San Francisco"]}, "traits": []}
        payload = self.pipeline.payload_from_expand_output(out)
        self.assertEqual(payload["role_search_filters"], {"cities": ["San Francisco"]})
        with self.assertRaises(self.pipeline.Failed):
            self.pipeline.payload_from_expand_output({"intent_type": "role_search", "role_search_filters": {}, "traits": []})

    def test_the_local_judge_scores_only_soft_traits(self) -> None:
        payload = with_hard_traits({"role_search_filters": {"cities": ["Austin"]}, "traits": [
            {"value": "Engineer", "temporal": "current", "meaning": "role"}]})
        traits = self.rerank.state_traits({"steps": [{"id": "expand_search_request", "output": payload}]})
        self.assertEqual(traits, [{"value": "Engineer", "temporal": "current", "meaning": "role"}])

    def test_climb_c1_decisions_filter_ignores_hard_traits(self) -> None:
        from packs.search.core.decisions_rerank import build_filter_prefix, normalize_trait_specs
        from packs.search.primitives.llm_filter_candidates import llm_filter_candidates

        payload = with_hard_traits({
            "role_search_filters": {"cities": ["Austin"], "age_max": 35, "company_names": ["Stripe"]},
            "traits": [
                {"value": "Industrial automation experience", "temporal": "all", "meaning": "experience"},
                {"value": "Lives in Austin", "temporal": "current", "meaning": "location"},
            ],
        })
        state = {"query": "engineers with industrial automation experience in Austin at Stripe under 35",
                 "steps": [{"id": "expand_search_request", "output": payload}]}
        self.assertEqual(
            llm_filter_candidates.state_traits_list(state),
            [
                {"value": "Industrial automation experience", "temporal": "all", "meaning": "experience"},
                {"value": "Lives in Austin", "temporal": "current", "meaning": "location"},
            ],
        )
        self.assertEqual(
            normalize_trait_specs(payload["traits"]),
            [
                {"value": "Industrial automation experience", "temporal": "all", "meaning": "experience"},
                {"value": "Lives in Austin", "temporal": "current", "meaning": "location"},
            ],
        )
        prefix = build_filter_prefix(query=state["query"], traits=payload["traits"])
        self.assertIn("Industrial automation experience", prefix)
        self.assertIn("Lives in Austin", prefix)
        self.assertNotIn("Based in Austin", prefix)
        self.assertNotIn("Age 35 or under", prefix)
        self.assertNotIn("Has worked at Stripe", prefix)

    def test_a_card_edit_rewrites_the_hard_traits_from_the_edited_filters(self) -> None:
        payload = with_hard_traits({"role_search_filters": {"cities": ["Austin"], "age_max": 35}, "traits": [
            {"value": "Engineer", "temporal": "current", "meaning": "role"}]})
        with tempfile.TemporaryDirectory() as tmp:
            edited = self.pipeline.apply_card_edits(payload, {"filters": {"age_max": None, "cities": ["Boston"]}},
                                                    Path(tmp))
        self.assertEqual([trait["value"] for trait in edited["traits"]], ["Engineer", "Based in Boston"])


if __name__ == "__main__":
    unittest.main()
