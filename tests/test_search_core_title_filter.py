"""packs.search.core: shared search core unit and package-boundary tests."""
import asyncio
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from packs.search.core import (  # noqa: E402
    blend_prior_scores,
    can_shortcut_base_ids,
    compute_person_prior,
    fuse_vertical_scores,
    intersect_candidate_ids,
    title_filter,
)


class FakeBackend:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    async def filter_rows(self, namespace, filters, include_attributes):
        self.calls.append((namespace, filters, include_attributes))
        return self.rows


class GlobTermsTests(unittest.TestCase):
    def test_glob_terms(self):
        cases = [
            (r"\bCEO\b", ["ceo"]),
            (r"\bChief\ Executive\ Officer\b", ["chief executive officer"]),
            (r"\bfintech|\bpayments?|\bbanking", ["banking", "fintech", "payment"]),
            (r"\bchip.design|\bVLSI", ["design", "vlsi"]),
            (r"\bA\.?I\.?\b|\bmachine.learning", None),
            (r"\b(ceo|chief executive)\b", ["ceo", "chief executive"]),
            (r"\b(data\ scientist|ml\ engineer)\b", ["data scientist", "ml engineer"]),
            (r"customer.{0,10}(support|service)", ["customer"]),
            (r"(?:senior\s+)?(backend\s+engineer|systems\s+engineer)", ["engineer"]),
            (r"\bML\b", None),
            (r"\bManaging\ Director\ \(Asia\ Pacific\)", ["managing director"]),
        ]
        for regex, expected in cases:
            with self.subTest(regex=regex):
                self.assertEqual(title_filter.glob_terms(regex), expected)


class FetchTitleMatchesTests(unittest.TestCase):
    def test_filters_by_glob_then_regex(self):
        backend = FakeBackend([
            {"id": "p1-0", "position_title": "Founder & CEO", "base_id": "p1"},
            {"id": "p2-1", "position_title": "Ceolin Trader"},
            {"id": "p3-0", "position_title": None},
        ])
        scope = ("And", [("allowed_operator_ids", "ContainsAny", ["op"]), ("country", "In", ["US"])])
        patterns = [{"regex": r"\bCEO\b", "examples": []}]

        got = asyncio.run(title_filter.fetch_title_matches(backend, "people", scope, patterns, ["base_id"]))
        self.assertEqual(got, {"p1-0": {"id": "p1-0", "position_title": "Founder & CEO", "base_id": "p1"}})
        self.assertEqual(backend.calls[0], (
            "people",
            ("And", scope[1] + [("position_title", "IGlob", "*ceo*")]),
            ["position_title", "base_id"],
        ))

        single = ("allowed_operator_ids", "ContainsAny", ["op"])
        asyncio.run(title_filter.fetch_title_matches(backend, "people", single, patterns))
        self.assertEqual(backend.calls[1][1], ("And", [single, ("position_title", "IGlob", "*ceo*")]))

        asyncio.run(title_filter.fetch_title_matches(backend, "people", None, [{"regex": r"\bfounder|\bCEO\b"}]))
        self.assertEqual(backend.calls[2][1], ("Or", [
            ("position_title", "IGlob", "*ceo*"), ("position_title", "IGlob", "*founder*"),
        ]))

    def test_skips_unfilterable_or_too_broad(self):
        backend = FakeBackend([{"id": f"p{i}-0", "position_title": "CEO"} for i in range(5)])
        run = lambda patterns: asyncio.run(title_filter.fetch_title_matches(backend, "people", None, patterns))  # noqa: E731
        self.assertIsNone(run([{"regex": r"\bML\b"}]))
        self.assertIsNone(run([]))
        old = title_filter.MAX_MATCHES
        title_filter.MAX_MATCHES = 4
        try:
            self.assertIsNone(run([{"regex": r"\bCEO\b"}]))
        finally:
            title_filter.MAX_MATCHES = old


class SharedPrefilterFusionPriorTests(unittest.TestCase):
    def test_intersect_candidate_ids_preserves_order_and_never_overwrites(self):
        self.assertEqual(intersect_candidate_ids(None, ["a", "b", "a", "c"]), ["a", "b", "c"])
        self.assertEqual(intersect_candidate_ids(["c", "a", "b"], ["b", "c", "d"]), ["c", "b"])
        self.assertEqual(intersect_candidate_ids([], ["a", "b"]), [])

    def test_can_shortcut_base_ids(self):
        self.assertTrue(can_shortcut_base_ids(has_base_ids=True, has_position_level_filters=False))
        self.assertFalse(can_shortcut_base_ids(has_base_ids=True, has_position_level_filters=True))
        self.assertFalse(can_shortcut_base_ids(has_base_ids=False, has_position_level_filters=False))

    def test_fuse_vertical_scores_normalizes_incompatible_scales(self):
        # Raw cosine (0.85) must not beat top-ranked role RRF (0.03)
        fused = fuse_vertical_scores({
            "role": {"p_role": 0.035, "p_both": 0.030},
            "company_signal": {"p_sig": 0.90, "p_both": 0.80},
        })
        self.assertGreater(fused["p_both"], fused["p_role"])
        self.assertGreater(fused["p_role"], fused["p_sig"])

    def test_blend_prior_scores_breaks_filter_only_ties(self):
        tied = {"p1": 1.0, "p2": 1.0, "p3": 1.0}
        blended = blend_prior_scores(tied, {"p1": 0.2, "p2": 0.9, "p3": 0.5})
        ordered = sorted(blended, key=lambda pid: blended[pid], reverse=True)
        self.assertEqual(ordered, ["p2", "p3", "p1"])

    def test_compute_person_prior_orders_quality_and_demotes_noise(self):
        high = compute_person_prior(
            employee_taste=8.5,
            warmth=3.5,
            total_interactions=80,
            days_since_last_interaction=10,
            worth="yes",
        )
        mid = compute_person_prior(
            seniority_band="senior",
            company_funding_total=100_000_000,
            years_of_experience=8,
            has_positions=True,
            has_summary=True,
            total_interactions=5,
        )
        noise = compute_person_prior(
            employee_taste=9.0,
            is_automated_sender=0.95,
        )
        self.assertGreater(high["prior_score"], mid["prior_score"])
        self.assertTrue(noise["is_noise"])
        self.assertLess(noise["prior_score"], 0.06)


class PackageBoundaryTests(unittest.TestCase):
    def test_core_imports_only_stdlib_and_itself(self):
        """The cloud installs packs/search/core on its own: it must not reach into powerpacks or a DB client."""
        import ast

        allowed = {
            "__future__", "re", "typing", "dataclasses", "collections", "math",
            "json", "asyncio", "csv", "gzip", "importlib", "io", "unicodedata",
            "datetime", "decimal", "html",
        }
        for path in (ROOT / "packs/search/core").glob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.ImportFrom) and node.level == 0:
                    self.assertIn(node.module.split(".")[0], allowed, f"{path.name}: {node.module}")
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertIn(alias.name.split(".")[0], allowed, f"{path.name}: {alias.name}")

    def test_wheel_lists_every_core_module(self):
        pyproject = (ROOT / "packages/search-core/pyproject.toml").read_text()
        for path in (ROOT / "packs/search/core").glob("*.py"):
            self.assertIn(f'"../../packs/search/core/{path.name}"', pyproject)


if __name__ == "__main__":
    unittest.main()
