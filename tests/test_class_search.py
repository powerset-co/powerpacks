"""class_search: collect resumes by slice, profiles skip failures, rank merges scores, days never repeat a person."""
from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from packs.ingestion.primitives.discover.linkedin import linkedin_session as ls
from packs.search.primitives.class_search import class_search as cs


def people(start, n):
    return [{"name": f"P{i}", "headline": "Student", "location": "SF", "url": f"https://www.linkedin.com/in/p{i}"}
            for i in range(start, start + n)]


class FakeAlumni:
    """A slice of `total` people; answers each page like linkedin_session.alumni."""

    def __init__(self, total):
        self.total, self.calls = total, []

    def __call__(self, pages):
        self.calls.append(pages)
        out = [{**p, "count": self.total, "people": people(p["start"], max(0, min(ls.ALUMNI_PAGE, self.total - p["start"])))}
               for p in pages]
        return {"status": "completed", "pages": out, "not_run": 0, "requests_today": len(pages), "day_cap": ls.DAY_CAP}


class ClassSearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / "stanford-2025"
        self.folder.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_alumni_request_filters_school_year_and_slice(self):
        request = ls.alumni_request(1792, 2025, start=20, function="8", geo="90000084")
        self.assertIn("flagshipSearchIntent:ORGANIZATIONS_PEOPLE_ALUMNI", request["url"])
        for part in ("educationEndYear:List(2025)", "schoolFilter:List(1792)", "currentFunction:List(8)",
                     "geoUrn:List(90000084)", "start=20", f"count={ls.ALUMNI_PAGE}"):
            self.assertIn(part, request["url"])

    def test_collect_resumes_where_the_last_run_stopped(self):
        browse = FakeAlumni(total=25)
        slices = [{"school_id": 1792, "year": 2025, "function": None, "geo": None}]
        first = cs.collect(self.folder, slices, max_pages=2, browse=browse)
        self.assertEqual((first["new_people"], first["slices_unfinished"]), (20, 1))
        second = cs.collect(self.folder, slices, max_pages=5, browse=browse)
        self.assertEqual([p["start"] for p in browse.calls[1]], [20])
        self.assertEqual((second["new_people"], second["people"], second["slices_unfinished"]), (5, 25, 0))
        third = cs.collect(self.folder, slices, max_pages=5, browse=browse)
        self.assertEqual((third["pages_read"], len(browse.calls)), (0, 2))

    def test_collect_round_robins_slices_and_dedupes(self):
        browse = FakeAlumni(total=30)
        slices = [{"school_id": 1, "year": 2025, "function": "8", "geo": None},
                  {"school_id": 1, "year": 2025, "function": "24", "geo": None}]
        result = cs.collect(self.folder, slices, max_pages=4, browse=browse)
        self.assertEqual([(p["function"], p["start"]) for p in browse.calls[0]], [("8", 0), ("24", 0), ("8", 10), ("24", 10)])
        self.assertEqual(result["people"], 20)  # both slices return the same people here

    def test_a_failed_page_is_asked_again(self):
        slices = [{"school_id": 1, "year": 2025, "function": None, "geo": None}]
        cs.collect(self.folder, slices, 1, browse=lambda pages: {"status": "completed", "pages": [{**pages[0], "error": "HTTP 500"}]})
        browse = FakeAlumni(total=5)
        cs.collect(self.folder, slices, 1, browse=browse)
        self.assertEqual(browse.calls[0][0]["start"], 0)

    def test_profiles_keep_successes_and_retry_failures(self):
        cs.append_jsonl(self.folder / "people.jsonl", [{**p, "year": 2025} for p in people(0, 2)])
        answers = {"p0": {"normalized_profile": {"success": True, "full_name": "P Zero", "experiences": [], "education": []}},
                   "p1": {"normalized_profile": {"success": False}}}
        result = cs.profiles(self.folder, fetch=lambda slug, url: answers[slug])
        self.assertEqual((result["new_profiles"], result["failed"]), (1, 1))
        again = cs.profiles(self.folder, fetch=lambda slug, url: answers[slug])
        self.assertEqual((again["new_profiles"], again["failed"], again["profiles"]), (0, 1, 1))

    def test_rank_then_days_never_repeat(self):
        (self.folder / "brief.md").write_text("infra or security engineers for an early startup\n- cloud or platform infra\n- security\n")
        rows = [{"url": p["url"], "year": 2025, "profile": {"full_name": p["name"], "headline": "x"}} for p in people(0, 30)]
        cs.append_jsonl(self.folder / "profiles.jsonl", rows)

        def rerank(in_path, out_path):
            items = cs.read_jsonl(in_path)
            out_path.write_text("".join(json.dumps({"id": it["id"], "score": 1 - i / 100, "reason": "r"}) + "\n" for i, it in enumerate(items)))

        def post(path, body):
            return {"results": [{"score": 7.0} for _ in body["linkedin_urls"]]}

        result = cs.rank(self.folder, rerank=rerank, post=post)
        self.assertEqual((result["ranked"], result["with_talent_index"]), (30, 30))
        one = cs.day(self.folder, 20, "2026-12-04")
        two = cs.day(self.folder, 20, "2026-12-05")
        self.assertTrue(one["file"].endswith("2026-12-04_stanford-2025_day1.csv"))
        self.assertEqual((one["people"], two["people"], two["day"], two["left"]), (20, 10, 2, 0))
        with open(one["file"], newline="") as a, open(two["file"], newline="") as b:
            first, second = {r["linkedin_url"] for r in csv.DictReader(a)}, {r["linkedin_url"] for r in csv.DictReader(b)}
        self.assertFalse(first & second)
        self.assertEqual(cs.day(self.folder, 20, "2026-12-06")["status"], "empty")


if __name__ == "__main__":
    unittest.main()
