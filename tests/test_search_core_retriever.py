"""Unit tests for the shared retrieval orchestrator in packs/search/core/retriever.py."""
from __future__ import annotations

import asyncio
import unittest
from typing import Any, Dict, List

from packs.search.core.retriever import (
    FilterOnlyOutput,
    RetrievalPlan,
    VerticalOutput,
    active_verticals_for_plan,
    cap_scored_results,
    effective_summary_query,
    fuse_vertical_rows,
    resolve_prior_mode,
    run_filter_only_fallback,
    run_retrieval,
    run_verticals,
)


class FakeDriver:
    def __init__(
        self,
        *,
        verticals: Dict[str, VerticalOutput] | None = None,
        filter_only: FilterOnlyOutput | None = None,
        allowed_ids: set[str] | None = None,
        priors: Dict[str, float] | None = None,
    ) -> None:
        self.verticals = verticals or {}
        self.filter_only = filter_only or FilterOnlyOutput()
        self.allowed_ids = allowed_ids
        self.priors = priors or {}
        self.called_verticals: List[str] = []
        self.scope_calls: List[List[str]] = []
        self.filter_only_calls: int = 0
        self.prior_calls: List[tuple[List[str], str]] = []

    async def search_vertical(self, vertical: str, plan: RetrievalPlan) -> VerticalOutput:
        self.called_verticals.append(vertical)
        return self.verticals.get(vertical, VerticalOutput(vertical=vertical))

    async def filter_only_people(self, plan: RetrievalPlan) -> FilterOnlyOutput:
        self.filter_only_calls += 1
        return self.filter_only

    async def scope_person_ids(self, person_ids: List[str], plan: RetrievalPlan) -> List[str]:
        self.scope_calls.append(list(person_ids))
        if self.allowed_ids is None:
            return list(person_ids)
        return [pid for pid in person_ids if pid in self.allowed_ids]

    async def fetch_priors(self, person_ids: List[str], prior_mode: str) -> Dict[str, float]:
        self.prior_calls.append((list(person_ids), prior_mode))
        return {pid: self.priors[pid] for pid in person_ids if pid in self.priors}


class SharedRetrieverTests(unittest.TestCase):
    def test_effective_summary_query_never_fires_on_hard_filters(self) -> None:
        # Filter-only query with raw_query populated must NOT trigger summary search
        plan = RetrievalPlan(
            raw_query="people who went to Stanford",
            has_any_filter=True,
            allow_bare_query_summary=True,
        )
        self.assertEqual(effective_summary_query(plan), "")
        self.assertEqual(active_verticals_for_plan(plan), [])

        # Bare unindexed query ("male") defaults to off -> empty verticals, $0 LLM spend
        bare_default = RetrievalPlan(raw_query="male", has_any_filter=False)
        self.assertEqual(effective_summary_query(bare_default), "")
        self.assertEqual(active_verticals_for_plan(bare_default), [])

        # Explicit opt-in bare summary query when no hard filters
        bare_optin = RetrievalPlan(
            raw_query="speaks Mandarin",
            has_any_filter=False,
            allow_bare_query_summary=True,
        )
        self.assertEqual(effective_summary_query(bare_optin), "speaks Mandarin")
        self.assertEqual(active_verticals_for_plan(bare_optin), ["summary"])

    def test_bare_unindexed_query_returns_empty_cleanly(self) -> None:
        driver = FakeDriver()
        plan = RetrievalPlan(raw_query="male", has_any_filter=False)
        res = asyncio.run(run_retrieval(plan, driver))
        self.assertEqual(res.mode, "empty")
        self.assertEqual(res.person_ids, [])
        self.assertEqual(driver.called_verticals, [])
        self.assertEqual(driver.filter_only_calls, 0)

    def test_shortcut_enforces_operator_scope_and_prior_order(self) -> None:
        driver = FakeDriver(
            allowed_ids={"in_low", "in_high", "student_0pos"},
            priors={"in_low": 0.2, "in_high": 0.9, "student_0pos": 0.6, "out_of_net": 0.99},
        )
        plan = RetrievalPlan(
            raw_query="people with 10k followers",
            base_candidate_ids=["out_of_net", "in_low", "student_0pos", "in_high"],
            has_any_filter=True,
            has_extra_filters=False,
            prior_mode="balanced",
        )
        res = asyncio.run(run_retrieval(plan, driver))
        self.assertEqual(res.mode, "filter_only")
        self.assertTrue(res.filter_only_run and res.filter_only_run.shortcut_used)
        self.assertEqual(driver.called_verticals, [])
        self.assertEqual(driver.filter_only_calls, 0)
        self.assertEqual(len(driver.scope_calls), 1)
        # Out-of-network ID excluded; remaining ordered by prior_score DESC
        self.assertEqual(res.person_ids, ["in_high", "student_0pos", "in_low"])
        self.assertEqual([r["person_id"] for r in res.rows], ["in_high", "student_0pos", "in_low"])

    def test_extra_filters_disable_shortcut_and_use_filter_only_people(self) -> None:
        driver = FakeDriver(
            filter_only=FilterOnlyOutput(
                person_ids=["p_low", "p_high"],
                rows=[
                    {"id": "p_low-0", "person_id": "p_low", "base_id": "p_low"},
                    {"id": "p_high-0", "person_id": "p_high", "base_id": "p_high"},
                ],
            ),
            priors={"p_low": 0.1, "p_high": 0.85},
        )
        plan = RetrievalPlan(
            base_candidate_ids=["p_low", "p_high", "p_filtered_out"],
            has_any_filter=True,
            has_extra_filters=True,
            prior_mode=resolve_prior_mode(role_function="founder"),
        )
        res = asyncio.run(run_filter_only_fallback(plan, driver))
        self.assertFalse(res.shortcut_used)
        self.assertEqual(driver.filter_only_calls, 1)
        self.assertEqual(driver.scope_calls, [])
        self.assertEqual(res.person_ids, ["p_high", "p_low"])
        self.assertEqual(driver.prior_calls[0][1], "founder")

    def test_fuse_vertical_rows_picks_best_scoring_position_per_person(self) -> None:
        rows, fused_scores, was_fused = fuse_vertical_rows(
            {
                "role": [
                    {"id": "p1-0", "person_id": "p1", "score": 0.10, "position_title": "Intern"},
                    {"id": "p1-1", "person_id": "p1", "score": 0.95, "position_title": "Staff SWE"},
                ],
                "summary": [
                    {"id": "p1", "person_id": "p1", "score": 0.80, "retrieval_mode": "summary"},
                ],
            }
        )
        self.assertTrue(was_fused)
        self.assertIn("p1", fused_scores)
        # Highest original-score position (p1-1, 0.95) must sort BEFORE lower-id p1-0 (0.10)
        self.assertEqual(rows[0]["id"], "p1-1")

    def test_cap_scored_results_trims_scores_and_buckets_globally(self) -> None:
        scores = {"a": 0.9, "b": 0.8, "c": 0.7, "d": 0.6}
        buckets = {"good": ["a", "c"], "maybe": ["b", "d"], "hail_mary": []}
        kept_scores, kept_buckets = cap_scored_results(scores, buckets, limit=2)
        self.assertEqual(list(kept_scores.keys()), ["a", "b"])
        self.assertEqual(kept_buckets["good"], ["a"])
        self.assertEqual(kept_buckets["maybe"], ["b"])

    def test_precomputed_embedding_only_activates_verticals(self) -> None:
        plan = RetrievalPlan(has_query_embedding=True, enable_role=True, enable_summary=True)
        self.assertEqual(active_verticals_for_plan(plan), ["role", "summary"])

    def test_fail_open_priors_preserves_order_and_unit_score(self) -> None:
        driver = FakeDriver(
            filter_only=FilterOnlyOutput(person_ids=["z", "a"]),
            priors={},
        )
        plan = RetrievalPlan(has_any_filter=True, has_extra_filters=True)
        res = asyncio.run(run_filter_only_fallback(plan, driver))
        self.assertFalse(res.prior_applied)
        self.assertEqual(res.person_ids, ["z", "a"])
        self.assertEqual(res.person_scores, {"z": 1.0, "a": 1.0})

    def test_run_verticals_fuses_scores_across_multiple_verticals(self) -> None:
        driver = FakeDriver(
            verticals={
                "role": VerticalOutput(vertical="role", scores={"p1": 0.03, "p2": 0.02}),
                "summary": VerticalOutput(vertical="summary", scores={"p2": 0.015, "p3": 0.01}),
            }
        )
        plan = RetrievalPlan(
            role_semantic_query="staff engineer",
            enable_role=True,
            enable_summary=True,
        )
        res = asyncio.run(run_verticals(plan, driver))
        self.assertTrue(res.fused)
        self.assertGreater(res.person_scores["p2"], res.person_scores["p3"])


if __name__ == "__main__":
    unittest.main()
