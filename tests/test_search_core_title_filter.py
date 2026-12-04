"""packs.search.core.title_filter: the cloud's title filter, shared with local search."""
import asyncio
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from packs.search.core import title_filter  # noqa: E402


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
            (r"\b(ceo|chief executive)\b", None),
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


class PackageBoundaryTests(unittest.TestCase):
    def test_core_imports_only_stdlib_and_itself(self):
        """The cloud installs packs/search/core on its own: it must not reach into powerpacks or a DB client."""
        import ast

        allowed = {"__future__", "re", "typing", "dataclasses", "collections", "math", "json", "asyncio"}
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
