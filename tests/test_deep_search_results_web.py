"""Static deep-search results viewer: artifact joins, rendering, and feedback."""

from __future__ import annotations

import csv
import gzip
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
from dataclasses import asdict, replace
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from packs.search.primitives.deep_search.results_web import RESULTS_JS
from packs.search.primitives.deep_search.results_web.feedback import build_feedback_request, record_fit_label
from packs.search.primitives.deep_search.results_web.model import (
    CandidateJudgment,
    Trait,
    load_search,
    load_searches,
    record_quick_search,
)
from packs.search.primitives.deep_search.results_web.rendering import render_page, render_search_body
from packs.search.primitives.deep_search.results_web.server import make_handler


class ResultsWebTest(unittest.TestCase):
    def test_set_rows_keep_original_position_indexes_without_summary_or_education(self):
        from packs.search.primitives.deep_search.results_web.model import load_bad
        from packs.search.primitives.persist_search_results.results_io import compact_positions

        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / ".powerpacks/deep-search"
            artifacts = self._pond_artifacts(base, "light", score=.8, title="Staff Engineer", company="Example Labs", query="engineers")["arm"]["artifacts"]
            profiles_path = base / artifacts["profiles_path"]
            with gzip.open(profiles_path, "rt") as handle:
                profiles = [json.loads(line) for line in handle]
            for profile in profiles:
                profile["positions"] = [
                    {"position_index": 0, "position_title": "Engineer", "company_name": "Example Labs", "is_current": False,
                     "start_date": "2024-01-01", "end_date": "2025-01-01"},
                    {"position_index": 7, "position_title": "Founder", "company_name": "Example Startup", "is_current": False,
                     "start_date": "2017-01-01", "end_date": "2020-01-01"}]
            with gzip.open(profiles_path, "wt") as handle:
                handle.writelines(json.dumps(profile) + "\n" for profile in profiles)
            rows_path = base / artifacts["jsonl"]
            rows = [dict(json.loads(line), matched_position_indexes=[7]) for line in rows_path.read_text().splitlines()]
            rows_path.write_text("".join(json.dumps(row) + "\n" for row in rows))
            record_quick_search(root, "light", query="engineers", filters={}, traits=[], created_at="2026-11-21",
                                jsonl=artifacts["jsonl"], profiles_path=artifacts["profiles_path"], status="completed",
                                bad_results=artifacts)
            ledger = root.parent / "search/light/pipeline.ledger.json"
            ledger.parent.mkdir(parents=True)
            ledger.write_text("{}")
            search = load_search(root, "light")
            candidate = search.ponds[0].candidates[0]
            self.assertEqual(candidate.summary, "")
            self.assertEqual(candidate.education, ())
            self.assertEqual(candidate.matched_positions, (7,))
            self.assertEqual([position.position_index for position in candidate.positions], [0, 7])
            self.assertEqual(candidate.positions[1].title, "Founder")
            self.assertIn("Founder<b class='matched-chip'>Matched</b>", render_search_body(search))
            self.assertEqual(load_bad(root, "light")[0].education, ())
            self.assertEqual(compact_positions(profiles[0]), ("Engineer", "Example Labs"))
            ledger.write_text(json.dumps({"mode": "local_duckdb"}))
            local = load_search(root, "light").ponds[0].candidates[0]
            self.assertTrue(local.summary)
            self.assertTrue(local.education)

    def test_work_history_only_uses_original_description(self):
        from packs.search.primitives.deep_search.results_web.model import _positions
        rows = _positions([
            {"description": "Original description", "dense_text": "Generated description"},
            {"description": "", "dense_text": "Generated description"},
            {"dense_text": "Generated description"},
        ])
        self.assertEqual([row.description for row in rows], ["Original description", "", ""])

    PERSON = "0b6f8f3e-8f3e-4e6f-9a2b-1c2d3e4f5a6b"
    UNGRADED = "1c7a9a4f-9a4f-4b7c-8d3e-2f3a4b5c6d7e"
    SECOND = "2d8b0b5a-0b5a-4c8d-9e4f-3a4b5c6d7e8f"

    def _pond_artifacts(self, base: Path, name: str, *, score: float,
                        title: str, company: str, query: str) -> dict[str, object]:
        artifact_dir = base / "artifacts" / name
        artifact_dir.mkdir(parents=True)
        results_path = artifact_dir / "results.jsonl"
        results_path.write_text(json.dumps({
            "person_id": self.PERSON,
            "name": "Jordan Bravo",
            "linkedin_url": "https://linkedin.com/in/jordan-bravo",
            "current_titles": title,
            "current_companies": company,
            "location": "Oakland, California",
            "final_score": str(score),
            "overall_reasoning": f"Jordan is a direct match for the {name} brief.",
            "source_channel": "gmail",
            "source_operator": "Alex Operator",
            "vertical_sources": ["role", "location"],
            "matched_position_indexes": [0],
            "trait_scores": json.dumps({
                "Works across teams": {
                    "score": 0.61,
                    "confidence": 0.73,
                    "reason": f"Jordan collaborated on the {name} system.",
                },
                "Builds reliable distributed systems": {
                    "score": score,
                    "confidence": 0.91,
                    "reason": f"Jordan shipped the {name} system.",
                },
            }),
        }) + "\n" + json.dumps({
            "person_id": self.UNGRADED,
            "name": "Casey Delta",
            "current_titles": "Platform Engineer",
            "current_companies": "Delta Works",
            "location": "Reno, Nevada",
            "final_score": "0.45",
            "overall_reasoning": "Casey has adjacent platform evidence only.",
            "vertical_sources": ["role"],
            "matched_position_indexes": [0],
            "trait_scores": json.dumps({
                "Builds reliable distributed systems": {
                    "score": 0.45, "confidence": 0.5,
                    "reason": "Casey maintains internal platform services.",
                },
            }),
        }) + "\n" + json.dumps({
            "person_id": self.SECOND,
            "name": "Morgan Echo",
            "current_titles": "Backend Engineer",
            "current_companies": "Echo Systems",
            "location": "Sacramento, California",
            "final_score": "0.52",
            "overall_reasoning": "Morgan has direct storage-engine evidence.",
            "vertical_sources": ["role"],
            "matched_position_indexes": [0],
            "trait_scores": json.dumps({
                "Builds reliable distributed systems": {
                    "score": 0.52, "confidence": 0.6,
                    "reason": "Morgan maintains a storage engine.",
                },
            }),
        }) + "\n", encoding="utf-8")
        profiles_path = artifact_dir / "profiles.jsonl.gz"
        with gzip.open(profiles_path, "wt", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "person_id": self.PERSON,
                "profile_picture_url": f"https://example.com/{name}.jpg",
                "summary": "Jordan Bravo leads reliability work on large distributed systems.",
                "headline": "Reliability at scale",
                "location": "Oakland, California, United States",
                "positions": [
                    {"position_title": "Senior Software Engineer",
                     "company_name": "Bravo Systems",
                     "company_domain": "bravo.example.com",
                     "company_logo_url": "https://example.com/bravo-logo.png",
                     "company_headcount": 120, "company_stage": "SERIES_B",
                     "company_funding_total": 45000000, "is_current": True,
                     "start_date": "2023-01-01T00:00:00Z", "end_date": None,
                     "description": f"Leads the {name} reliability platform.",
                     "dense_text": "Generated semantic description must not be displayed."},
                    {"position_title": "Software Engineer",
                     "company_name": "Example Labs", "is_current": False,
                     "start_date": "2020-02-01T00:00:00Z",
                     "end_date": "2022-12-01T00:00:00Z",
                     "description": "Built data pipelines."},
                ],
                "education": [
                    {"school_name": "Oakland State", "degree": "BS",
                     "field_of_study": "Computer Science",
                     "start_year": 2014, "end_year": 2018},
                ],
            }) + "\n")
            handle.write(json.dumps({
                "person_id": self.UNGRADED,
                "name": "Casey Delta",
                "summary": "Casey Delta runs internal platform tooling.",
            }) + "\n")
            handle.write(json.dumps({
                "person_id": self.SECOND,
                "name": "Morgan Echo",
                "summary": "Morgan Echo builds storage engines.",
            }) + "\n")
        return {
            "pond_n": 1,
            "query": query,
            "pool_stats": {"score_histogram": {
                "0.9+": 1, "0.8-0.9": 2, "0.7-0.8": 3,
                "0.6-0.7": 4, "below 0.6": 5,
            }},
            "arm": {"artifacts": {
                "jsonl": str(results_path),
                "profiles_path": str(profiles_path),
            }},
        }

    def _fixture(self, directory: str, *, jd_fit: bool = True, cross_encoder: bool = False) -> Path:
        """Two graded people (Jordan, Morgan) and one ungraded (Casey); jd_fit=False
        reproduces a run saved before rows carried JD trait statuses."""
        base = Path(directory)
        root = base / ".powerpacks" / "deep-search"
        current = root / "jordan-role"
        prior = root / "jordan-role-prior"
        current.mkdir(parents=True)
        prior.mkdir(parents=True)
        current.joinpath("jd.txt").write_text(
            "Acme needs a senior backend engineer.\nBuild reliable systems.", encoding="utf-8")
        current_iteration = self._pond_artifacts(
            base, "current", score=0.72, title="Software Engineer",
            company="Example Labs", query="Software Engineer in Oakland")
        prior_iteration = self._pond_artifacts(
            base, "prior", score=0.88, title="Senior Software Engineer",
            company="Bravo Systems", query="Distributed systems engineer")
        if cross_encoder:
            for iteration, scores in ((current_iteration, [0, 6.25, -2.5]),
                                      (prior_iteration, [1.25, None, -3])):
                path = Path(iteration["arm"]["artifacts"]["jsonl"])
                rows = [json.loads(line) for line in path.read_text().splitlines()]
                for row, score in zip(rows, scores):
                    row.update(cross_encoder_score=score, cross_encoder_model="synthetic-ce",
                               cross_encoder_status="ok")
                path.write_text("\n".join(map(json.dumps, rows)) + "\n")
        prior.joinpath("results.json").write_text(json.dumps({
            "iterations": [prior_iteration],
        }), encoding="utf-8")
        candidate = {
            "person": self.PERSON,
            "move_likelihood": {"label": "plausible", "why": "Still builds systems at a small startup; a staff IC move fits that scope."},
            "name": "Jordan Bravo",
            "linkedin_url": "https://linkedin.com/in/jordan-bravo",
            "rerank_score": 0.88,
            "fit_experts": {
                "role_fit": {
                    "label": "strong-fit",
                    "why": "Senior IC scope and systems work match the role.",
                },
                "company_taste": {
                    "label": "strong",
                    "why": "Bravo Systems hires strong reliability engineers.",
                },
                "craft_and_potential": {
                    "label": "strong",
                    "why": "Jordan repeatedly shipped high-quality reliability systems.",
                },
                "move_feasibility": {
                    "label": "plausible",
                    "why": "The role and compensation make a move plausible now.",
                },
            },
            "why": "Jordan has direct distributed systems evidence.",
            "found_by": [
                {"run": "jordan-role", "pond": 1,
                 "query": "Software Engineer in Oakland"},
                {"run": "jordan-role-prior", "pond": 1,
                 "query": "Distributed systems engineer"},
            ],
        }
        second = {
            "person": self.SECOND,
            "name": "Morgan Echo",
            "rerank_score": 0.52,
            "fit_experts": {
                "role_fit": {"label": "adjacent-fit",
                             "why": "Storage work is adjacent to the role."},
            },
            "why": "Morgan covers the JD traits but ranks low in the pond.",
            "found_by": [
                {"run": "jordan-role", "pond": 1,
                 "query": "Software Engineer in Oakland"},
            ],
        }
        summary = {
            "total_cost_usd": 0.42,
            "pond_chain": [
                {"run": "jordan-role", "pond_n": 1,
                 "query": "Software Engineer in Oakland",
                 "diagnosis": "wrong_specialty", "move": "add_adjacent_pond",
                 "result_count": 50, "cost_usd": 0.1},
                {"run": "jordan-role-prior", "pond_n": 1,
                 "query": "Distributed systems engineer",
                 "diagnosis": None, "move": "stop", "below_threshold": True,
                 "result_count": 20, "cost_usd": 0.2},
            ],
            "groups": {
                "send_worthy": [candidate], "chat_worthy": [second],
                "wrong_timing_relationship": [], "passed": [],
            },
        }
        if jd_fit:
            candidate["jd_fit"] = {"coverage": 0.6, "traits": [
                {"trait": "Builds reliable distributed systems", "status": "doing_now",
                 "evidence": "Led the reliability platform at Bravo Systems."},
                {"trait": "Postgres internals", "status": "thin",
                 "evidence": "No database internals work on record."},
            ]}
            second["jd_fit"] = {"coverage": 0.95, "traits": [
                {"trait": "Builds reliable distributed systems", "status": "doing_now",
                 "evidence": "Maintains a storage engine at Echo Systems."},
            ]}
            summary["jd_fit_order"] = [
                {"person": self.SECOND, "name": "Morgan Echo", "group": "chat_worthy",
                 "coverage": 0.95, "rerank_score": 0.52},
                {"person": self.PERSON, "name": "Jordan Bravo", "group": "send_worthy",
                 "coverage": 0.6, "rerank_score": 0.88},
            ]
        current.joinpath("results.json").write_text(json.dumps({
            "title": "Senior Backend Engineer",
            "company": "Acme",
            "created_at": "2026-08-24T10:00:00Z",
            "iterations": [current_iteration],
            "summary": summary,
        }), encoding="utf-8")
        # A non-search result artifact in the same root is ignored.
        corpus = root / "jd-memory-corpus"
        corpus.mkdir()
        corpus.joinpath("results.json").write_text("[]", encoding="utf-8")
        return root

    def test_loads_summary_and_joins_best_pond_traits_and_avatar(self):
        with tempfile.TemporaryDirectory() as directory:
            searches = load_searches(self._fixture(directory))
        self.assertEqual(len(searches), 1)
        search = searches[0]
        self.assertEqual([pond.result_count for pond in search.ponds], [50, 20])
        self.assertEqual([pond.reviewed_count for pond in search.ponds], [2, 1])
        self.assertEqual([pond.below_threshold for pond in search.ponds], [False, True])
        # Deep-search ponds record no filters; the page shows their chain.
        self.assertEqual([(pond.filters, pond.traits) for pond in search.ponds], [({}, ()), ({}, ())])
        candidate = search.groups[0].candidates[0]
        self.assertEqual(candidate.title, "Senior Software Engineer")
        self.assertEqual(candidate.company, "Bravo Systems")
        self.assertEqual(candidate.location, "Oakland, California")
        self.assertEqual(candidate.avatar_url, "https://example.com/prior.jpg")
        self.assertEqual(candidate.found_run, "jordan-role-prior")
        self.assertEqual(set(asdict(candidate.ponds[0])), {"run_id", "pond_n", "query"})
        rows = {pond.run_id: next(row for row in pond.candidates if row.person_id == candidate.person_id)
                for pond in search.ponds}
        self.assertEqual(rows["jordan-role-prior"].traits[0].name, "Works across teams")
        self.assertEqual(rows["jordan-role"].final_score, 0.72)
        # The page badges the avatar with the current company's logo and shows the headline.
        self.assertEqual(rows["jordan-role"].positions[0].logo_url, "https://example.com/bravo-logo.png")
        self.assertEqual(rows["jordan-role"].positions[1].logo_url, "")
        self.assertEqual(rows["jordan-role"].headline, "Reliability at scale")
        self.assertEqual(rows["jordan-role-prior"].final_score, 0.88)

    def test_quick_search_records_the_filters_and_traits_it_ran_with(self):
        filters = {"seniority_bands": ["mid", "senior"], "metro_areas": ["Austin Metropolitan Area"],
                   "bm25_queries": ["technical recruiter"]}
        traits = [{"value": "Technical recruiter", "temporal": "current", "meaning": "role"}]
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / ".powerpacks" / "deep-search"
            root.mkdir(parents=True)
            artifacts = self._pond_artifacts(
                base, "quick", score=0.78, title="Technical Recruiter", company="Example Labs",
                query="technical recruiters in Austin")["arm"]["artifacts"]
            record_quick_search(root, "recruiters-austin", query="technical recruiters in Austin",
                                title="Austin recruiters", filters=filters, traits=traits, created_at="2026-10-16T00:00:00Z",
                                jsonl=artifacts["jsonl"], profiles_path=artifacts["profiles_path"],
                                status="completed")
            search = load_search(root, "recruiters-austin")
        assert search is not None
        self.assertEqual(search.title, "Austin recruiters")
        pond = search.ponds[0]
        self.assertEqual(pond.query, "technical recruiters in Austin")
        self.assertEqual(pond.filters, filters)
        self.assertEqual(pond.traits, (Trait(value="Technical recruiter", temporal="current", meaning="role"),))
        self.assertEqual(json.loads(json.dumps(asdict(pond)))["traits"], [{**traits[0], "hard": False, "keys": []}])

    def test_powerset_ranked_search_lists_its_first_people_and_loads_the_bad_ones_apart(self):
        from packs.search.primitives.deep_search.results_web.model import load_bad

        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / ".powerpacks" / "deep-search"
            root.mkdir(parents=True)
            artifacts = self._pond_artifacts(base, "quick", score=0.78, title="Technical Recruiter", company="Example Labs",
                                             query="recruiters")["arm"]["artifacts"]
            turned_down = self._pond_artifacts(base, "bad", score=0.1, title="Account Executive", company="Example Labs",
                                               query="recruiters")["arm"]["artifacts"]
            rows, error = base / turned_down["jsonl"], base / "error.txt"
            waiting = rows.with_name("waiting.jsonl")
            rows.rename(waiting)
            run = dict(query="recruiters", filters={}, traits=[], created_at="2026-11-17T00:00:00Z",
                       jsonl=artifacts["jsonl"], profiles_path=artifacts["profiles_path"])
            record_quick_search(root, "recruiters", **run, status="running", partial=True)
            first = load_search(root, "recruiters")
            record_quick_search(root, "recruiters", **run, status="completed",
                                bad_results={**turned_down, "error": str(error), "count": 1})
            done = load_search(root, "recruiters")
            still_downloading = load_bad(root, "recruiters")
            waiting.rename(rows)
            people = load_bad(root, "recruiters")
            # A failure is reported until a later try's rows are in; a download that died says so.
            rows.rename(waiting)
            pid = base / "pid"
            record_quick_search(root, "recruiters", **run, status="completed",
                                bad_results={**turned_down, "error": str(error), "pid": str(pid), "count": 1})
            pid.write_text(str(os.getpid()))
            running = load_bad(root, "recruiters")
            with patch("packs.search.primitives.deep_search.results_web.model.os.kill", side_effect=ProcessLookupError):
                died = load_bad(root, "recruiters")
            error.write_text("RuntimeError: downloaded 10 of the 501 bad results")
            failed = load_bad(root, "recruiters")
            waiting.rename(rows)
            retried = load_bad(root, "recruiters")
        assert first is not None and done is not None and isinstance(people, tuple)
        self.assertEqual((first.partial, first.bad_count), (True, 0))
        self.assertEqual((done.partial, done.bad_count), (False, 1))
        self.assertIsNone(still_downloading)
        self.assertEqual([(row.title, row.company, row.final_score) for row in people][:1], [("Account Executive", "Example Labs", 0.1)])
        self.assertEqual(failed, "RuntimeError: downloaded 10 of the 501 bad results")
        self.assertEqual((running, died, isinstance(retried, tuple)), (None, "the download stopped", True))

    def test_page_has_one_candidate_and_trait_reasoning_table(self):
        with tempfile.TemporaryDirectory() as directory:
            search = load_searches(self._fixture(directory, cross_encoder=True))[0]
            page = render_page((search,))
            detail = render_search_body(search)
        self.assertIn("data-search-body='jordan-role'", page)
        for expected in (
            "Jordan Bravo", "Senior Software Engineer", "Bravo Systems",
            "Oakland, California", "88%", "Builds reliable distributed systems",
            "Jordan shipped the prior system.", "Overall score and reasoning",
            "results-table", "trait-indicator", "1</strong> annotated", "50 retrieved",
            "https://linkedin.com/in/jordan-bravo", "linkedin-icon", "data-feedback-person",
        ):
            self.assertIn(expected, detail)
        self.assertNotIn("score-histogram", detail)
        self.assertNotIn("candidate-card", detail)
        self.assertNotIn("trait-strip", detail)
        self.assertEqual(detail.count("class='results-table'"), 1)
        self.assertNotIn("data-pond-tab", detail)
        self.assertNotIn("role='tab'", detail)
        self.assertNotIn("data-view-tab", detail)
        self.assertNotIn("JD Ranking", detail)
        self.assertNotIn("group-band", detail)
        self.assertNotIn("group-toggle", detail)
        self.assertNotIn("result-group", detail)
        self.assertNotIn(">Passed<", detail)
        self.assertNotIn("confidence", detail)
        self.assertIn("Overall score filter", detail)
        person_cell = detail.split("<td class='candidate-person-cell'>", 1)[1].split("</td>", 1)[0]
        indicator_cell = detail.split("<td class='candidate-indicators'>", 1)[1].split("</td>", 1)[0]
        self.assertNotIn("data-feedback-person", person_cell)
        self.assertIn("data-feedback-person", indicator_cell)
        self.assertNotIn("candidate-fit-reason", detail)
        self.assertIn("Search chain", detail)
        self.assertIn("<summary>Job description</summary>", page)
        self.assertIn("M20.5 2h-17A1.5", detail)
        self.assertIn("Acme needs a senior backend engineer.", page)
        self.assertNotIn("<b>1</b><small>results</small>", page)

    def test_main_results_show_traits_without_judge_badges(self):
        with tempfile.TemporaryDirectory() as directory:
            search = load_searches(self._fixture(directory))[0]
            detail = render_search_body(search)

        indicator_cell = detail.split("<td class='candidate-indicators'>", 1)[1].split("</td>", 1)[0]
        self.assertNotIn("class='badge'", indicator_cell)
        self.assertIn("trait-indicators", indicator_cell)
        self.assertNotIn("Role fit", indicator_cell)
        self.assertNotIn("Company taste", indicator_cell)
        self.assertNotIn("Craft/potential", indicator_cell)
        self.assertNotIn("candidate-badges", detail)

    def test_beta_shows_overall_integer_and_only_the_limiting_judge_reason(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory, cross_encoder=True)
            path = root / "jordan-role" / "results.json"
            payload = json.loads(path.read_text())
            judgment = {"status": "ok", "model": "gpt-5.6-terra", "overall_score": 3,
                        "domain": {"score": 5, "why": "Direct systems ownership <strong>evidence</strong>"},
                        "opportunity": {"cap": 3, "why": "Scope reduction worth checking",
                                        "company_context": "Small team versus larger organization"}}
            for rows in payload["summary"]["groups"].values():
                for row in rows:
                    row["candidate_judgment"] = judgment
            path.write_text(json.dumps(payload))
            search = load_searches(root)[0]
            detail = render_search_body(search)
            metadata = build_feedback_request(search, "review", search.candidate(self.PERSON), {}).metadata
        beta = detail
        self.assertNotIn("candidate-badges", detail)
        self.assertNotIn("CE score <b>", detail)
        self.assertNotIn("Qualifications ·", detail)
        self.assertNotIn("Opportunity cap ·", detail)
        self.assertIn("'>3/5</b>", beta)
        self.assertNotIn("'>3.0/5</b>", beta)
        self.assertNotIn("Direct systems ownership", beta)
        self.assertIn("Scope reduction worth checking", beta)
        self.assertIn("%", beta)  # Original traits remain in profile details.
        self.assertEqual(metadata["candidate_judgment"]["overall_score"], 3)
        groups = tuple(replace(group, candidates=tuple(
            replace(candidate, candidate_judgment=replace(
                candidate.candidate_judgment, domain_score=3, opportunity_cap=5))
            for candidate in group.candidates)) for group in search.groups)
        beta = render_search_body(replace(search, groups=groups, candidates=tuple(
            candidate for group in groups for candidate in group.candidates)))
        self.assertIn("Direct systems ownership &lt;strong&gt;evidence&lt;/strong&gt;", beta)
        self.assertNotIn("Scope reduction worth checking", beta)

    def test_beta_sorts_overall_then_ce_with_unjudged_last(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory, cross_encoder=True)
            path = root / "jordan-role" / "results.json"
            payload = json.loads(path.read_text())
            for rows in payload["summary"]["groups"].values():
                for row in rows:
                    row["candidate_judgment"] = {
                        "status": "ok", "model": "gpt-5.6-terra", "overall_score": 4,
                        "domain": {"score": 4, "why": "Qualified"},
                        "opportunity": {"cap": 5, "why": "Fits"}}
            path.write_text(json.dumps(payload))
            search = load_searches(root)[0]
            beta = render_search_body(search)

            self.assertIn("data-results-toolbar", beta)
            self.assertIn("data-export-csv", beta)
            self.assertIn("data-pond-panel", beta)
            for score in range(1, 6):
                self.assertIn(f"data-score-filter='{score}'", beta)
            self.assertIn("data-person-overall='4'", beta)
            self.assertLess(beta.index("Jordan Bravo"), beta.index("Morgan Echo"))
            self.assertLess(beta.index("Morgan Echo"), beta.index("Casey Delta"))
            groups = tuple(replace(group, candidates=tuple(
                replace(candidate, candidate_judgment=replace(candidate.candidate_judgment, overall_score=5))
                if candidate.person_id == self.SECOND else candidate
                for candidate in group.candidates)) for group in search.groups)
            beta = render_search_body(replace(search, groups=groups, candidates=tuple(
                candidate for group in groups for candidate in group.candidates)))
            self.assertLess(beta.index("Morgan Echo"), beta.index("Jordan Bravo"))

    def test_summary_dedup_does_not_drop_saved_person_judgment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory, cross_encoder=True)
            path = root / "jordan-role" / "results.json"
            payload = json.loads(path.read_text())
            payload["summary"]["groups"] = {}
            payload["iterations"][0]["shortlist_grades"] = [{
                "person": self.PERSON, "name": "Jordan Bravo",
                "candidate_judgment": {
                    "status": "ok", "model": "test", "overall_score": 4,
                    "domain": {"score": 4, "why": "Qualified"},
                    "opportunity": {"cap": 5, "why": "Fits"}}}]
            path.write_text(json.dumps(payload))
            self.assertEqual(load_searches(root)[0].candidate(self.PERSON)
                             .candidate_judgment.overall_score, 4)

    def test_beta_does_not_substitute_ce_or_trait_scores_for_missing_judgment(self):
        with tempfile.TemporaryDirectory() as directory:
            search = load_searches(self._fixture(directory, cross_encoder=True))[0]
            detail = render_search_body(search)

        beta = detail
        self.assertNotIn("class='cross-encoder-score'", detail)
        self.assertNotIn("jd-fit-list", detail)
        self.assertNotIn("No database internals work on record.", detail)
        indicator_cell = beta.split("Jordan Bravo", 1)[1].split(
            "<td class='candidate-indicators'>", 1)[1].split("</td>", 1)[0]
        self.assertIn("Not judged", indicator_cell)
        self.assertNotIn("CE score <b>", indicator_cell)
        self.assertIn("Jordan shipped the prior system.", indicator_cell)
        self.assertIn("aria-label='Score Jordan Bravo'", indicator_cell)
        self.assertEqual(indicator_cell.count("class='badge'"), 0)
        self.assertIn("Overall score and reasoning", beta)
        script = RESULTS_JS.read_text(encoding="utf-8")
        self.assertIn('human_judgment: JSON.stringify(humanJudgment)', script)
        self.assertIn('humanJudgment = personId ? { score:', script)

    def test_legacy_expert_badges_are_not_used_as_move_judgments(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory)
            path = root / "jordan-role" / "results.json"
            payload = json.loads(path.read_text())
            for rows in payload["summary"]["groups"].values():
                for row in rows:
                    row.pop("move_likelihood", None)
            path.write_text(json.dumps(payload))
            before = path.read_bytes()
            search = load_searches(root)[0]
            self.assertIsNone(search.candidate(self.PERSON).move_likelihood)
            self.assertNotIn("class='badge'", render_search_body(search))
            self.assertEqual(path.read_bytes(), before)

    def test_feedback_preserves_zero_ce_margin_and_move_reason(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory, cross_encoder=True)
            search = load_searches(root)[0]
            candidate = search.candidate(self.PERSON)
            search = replace(search, ponds=tuple(
                replace(pond, candidates=tuple(replace(row, cross_encoder_score=0) for row in pond.candidates))
                for pond in search.ponds))
            request = build_feedback_request(search, "Reviewed", candidate, environ={},
                                             human_judgment={"score": 3, "scale": 5})
            self.assertEqual(request.metadata["cross_encoder_score"], 0)
            self.assertEqual(request.metadata["final_score"], 0.88)
            self.assertEqual(request.metadata["traits"][0]["name"], "Works across teams")
            path = record_fit_label(root / "jordan-role", request)
            saved = json.loads(path.read_text().splitlines()[-1])
            self.assertEqual(saved["human"]["score"], 3)
            self.assertEqual(saved["model"]["cross_encoder_score"], 0)
            self.assertEqual(saved["model"]["move_likelihood"]["label"], "plausible")

    def test_older_runs_without_jd_fit_render_without_the_beta_list(self):
        with tempfile.TemporaryDirectory() as directory:
            search = load_searches(self._fixture(directory, jd_fit=False))[0]
            detail = render_search_body(search)

        self.assertFalse(hasattr(search.groups[0].candidates[0], "jd_fit"))
        self.assertNotIn("jd-fit-list", detail)
        self.assertNotIn("jd-fit-chip", detail)
        indicator_cell = detail.split("<td class='candidate-indicators'>", 1)[1].split("</td>", 1)[0]
        self.assertEqual(indicator_cell.count("class='badge'"), 0)
        self.assertNotIn("data-view-tab='jd-fit'", detail)
        self.assertNotIn("data-view-panel='jd-fit'", detail)

    def test_unjudged_results_can_be_scored_and_restore_the_saved_label(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory, jd_fit=False)
            path = root / "jordan-role" / "results.json"
            payload = json.loads(path.read_text())
            payload["summary"]["groups"] = {}
            path.write_text(json.dumps(payload))
            search = load_searches(root)[0]
            candidate = search.candidate(self.UNGRADED)
            self.assertIsNotNone(candidate)
            detail = render_search_body(search)
            self.assertIn("aria-label='Score Casey Delta'", detail)
            self.assertNotIn("candidate-badges", detail)
            request = build_feedback_request(
                search, "Strong platform experience", candidate, environ={},
                human_judgment={"score": 4, "scale": 5})
            record_fit_label(root / search.run_id, request)
            restored = load_searches(root)[0].candidate(self.UNGRADED)
            self.assertEqual(restored.human_score, 4)
            self.assertEqual(restored.human_note, "Strong platform experience")
            self.assertIn("data-feedback-score='4'", render_search_body(load_searches(root)[0]))

    def test_human_scores_validate_the_taste_scale(self):
        with tempfile.TemporaryDirectory() as directory:
            search = load_searches(self._fixture(directory))[0]
        for score in (0, 6, 7, 8, 9, 10, 11, 4.5, True, "4"):
            with self.subTest(score=score), self.assertRaises(ValueError):
                build_feedback_request(search, "", search.candidate(self.PERSON),
                                       human_judgment={"score": score, "scale": 5})

    def test_old_local_labels_and_pending_requests_convert_once(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory)
            path = root / "jordan-role" / "fit-labels.jsonl"
            original = json.dumps({"person_id": self.PERSON,
                                   "human": {"score": 8, "note": "Keep this comment"}})
            path.write_text(original + "\n")
            search = load_searches(root)[0]
            self.assertEqual(search.candidate(self.PERSON).human_score, 4)
            self.assertIn("Your score: 4/5", render_search_body(search))
            self.assertEqual(path.read_text(), original + "\n")
            request = build_feedback_request(search, "Old browser", search.candidate(self.PERSON),
                                             human_judgment={"score": 4})
            self.assertEqual(request.metadata["human_judgment"],
                             {"score": 2, "scale": 5, "note": "Old browser"})

    def test_browser_five_choices_save_and_restore_with_rubric(self):
        try:
            from playwright.sync_api import sync_playwright, expect
        except ImportError:
            self.skipTest("Playwright is not installed")
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory, jd_fit=False)
            sent = []
            server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(
                root, lambda: load_searches(root), lambda request: sent.append(request) or {"status": "submitted"}))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as p:
                    browser = p.chromium.launch(channel="chrome", headless=True)
                    page = browser.new_page(viewport={"width": 1280, "height": 800}, reduced_motion="reduce")
                    page.goto(f"http://127.0.0.1:{server.server_address[1]}/")
                    page.get_by_role("button", name="Score Casey Delta", exact=True).click()
                    expect(page.locator(".score-grid input")).to_have_count(5)
                    expect(page.locator(".score-grid input:disabled")).to_have_count(0)
                    expect(page.locator(".score-rubric dt")).to_have_text(["1", "2", "3", "4", "5"])
                    info = page.get_by_role("button", name="Score rubric", exact=True)
                    tooltip = page.get_by_role("dialog").get_by_role("tooltip", include_hidden=True)
                    expect(tooltip).to_be_hidden()
                    info.hover()
                    expect(tooltip).to_be_visible()
                    expect(page.get_by_text("Strong yes — Particularly compelling", exact=True)).to_be_visible()
                    page.locator(".feedback-context").hover()
                    expect(tooltip).to_be_hidden()
                    info.focus()
                    expect(tooltip).to_be_visible()
                    page.keyboard.press("Escape")
                    expect(tooltip).to_be_hidden()
                    expect(page.get_by_role("dialog")).to_be_visible()
                    page.locator(".score-grid label").last.click()
                    expect(page.locator('input[name="score"][value="5"]')).to_be_checked()
                    page.get_by_role("textbox").fill("Relevant experience")
                    page.screenshot(path="/tmp/powerpacks-five-point-desktop.png")
                    page.get_by_role("button", name="Save", exact=True).click()
                    expect(page.get_by_role("button", name="Score Casey Delta", exact=True)).to_have_text("Your score: 5/5")
                    page.wait_for_function("localStorage.getItem('powerpacks:pending-feedback:v1') === '[]'")
                    page.reload()
                    page.get_by_role("button", name="Score Casey Delta", exact=True).click()
                    expect(page.locator('input[name="score"][value="5"]')).to_be_checked()
                    expect(page.get_by_role("textbox")).to_have_value("Relevant experience")
                    page.set_viewport_size({"width": 375, "height": 812})
                    info.click()
                    expect(tooltip).to_be_visible()
                    tooltip_box = tooltip.bounding_box()
                    self.assertGreaterEqual(tooltip_box["x"], 0)
                    self.assertLessEqual(tooltip_box["x"] + tooltip_box["width"], 375)
                    page.keyboard.press("Escape")
                    expect(page.locator(".feedback-send")).to_be_visible()
                    page.wait_for_function("""() => {
                        const dialog = document.querySelector('.feedback-dialog');
                        const rect = dialog.getBoundingClientRect();
                        return rect.x >= 0 && rect.right <= 375 && dialog.scrollWidth <= dialog.clientWidth;
                    }""")
                    page.screenshot(path="/tmp/powerpacks-five-point-mobile.png")
                    page.evaluate("""values => localStorage.setItem('powerpacks:pending-feedback:v1', JSON.stringify([values]))""",
                                  {"run_id": "jordan-role", "person_id": self.UNGRADED,
                                   "comment": "Queued by old page", "human_judgment": json.dumps({"score": 7})})
                    page.reload()
                    expect(page.get_by_role("button", name="Score Casey Delta", exact=True)).to_have_text("Your score: 3/5")
                    page.wait_for_function("localStorage.getItem('powerpacks:pending-feedback:v1') === '[]'")
                    page.reload()
                    expect(page.get_by_role("button", name="Score Casey Delta", exact=True)).to_have_text("Your score: 3/5")
                    browser.close()
                self.assertEqual(sent[0].metadata["human_judgment"],
                                 {"score": 5, "scale": 5, "note": "Relevant experience"})
                self.assertEqual(sent[-1].metadata["human_judgment"],
                                 {"score": 3, "scale": 5, "note": "Queued by old page"})
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_beta_panel_orders_all_ce_candidates_and_deduplicates_by_highest_score(self):
        with tempfile.TemporaryDirectory() as directory:
            search = load_searches(self._fixture(directory, cross_encoder=True))[0]
            detail = render_search_body(search)

        self.assertEqual(search.ponds[0].candidates[0].cross_encoder_score, 0)
        self.assertIsNone(search.ponds[1].candidates[1].cross_encoder_score)
        self.assertNotIn("data-view-tab", detail)
        beta = detail
        self.assertLess(beta.index("Casey Delta"), beta.index("Jordan Bravo"))
        self.assertLess(beta.index("Morgan Echo"), beta.index("Casey Delta"))
        self.assertEqual(beta.count("class='candidate-person-cell'"), 3)
        self.assertNotIn("CE score <b>", beta)
        self.assertIn("Not judged", beta)
        self.assertIn("data-person-score='4.109", beta)
        self.assertIn("Senior Software Engineer", beta)  # winning CE pond, not first pond
        self.assertIn("data-results-toolbar", beta)
        self.assertNotIn("[data-view-tab]", RESULTS_JS.read_text(encoding="utf-8"))

    def test_beta_preserves_native_ratings_and_compares_normalized_saved_qwen_scores(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory, cross_encoder=True)
            path = Path(directory) / "artifacts" / "current" / "results.jsonl"
            rows = [json.loads(line) for line in path.read_text().splitlines()]
            for row, score in zip(rows, [3.1, 3.5, 2.25]):
                row.update(cross_encoder_score=score, cross_encoder_score_1_to_5=score,
                           cross_encoder_model="gemma")
            path.write_text("\n".join(map(json.dumps, rows)) + "\n")
            search = load_searches(root)[0]
            beta = render_search_body(search)
            server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(root, lambda: [search]))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{server.server_address[1]}/api/search?run_id=jordan-role", timeout=5,
                ) as response:
                    self.assertIn("Not judged", response.read().decode("utf-8"))
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
        self.assertEqual(search.ponds[0].candidates[0].cross_encoder_score_1_to_5, 3.1)
        self.assertNotIn("CE score <b>", beta)
        self.assertLess(beta.index("Jordan Bravo"), beta.index("Casey Delta"))
        self.assertIn("Senior Software Engineer", beta)

    def test_qualification_scores_render_pass_status_and_sort_by_native_score(self):
        threshold = 0.29855554570561965
        scores = {
            "current": [(0.31, True), (0.15, False), (0.55, True)],
            "prior": [(0.85, True), (0.25, False), (0.45, True)],
        }
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory, cross_encoder=True)
            for artifact, values in scores.items():
                path = Path(directory) / "artifacts" / artifact / "results.jsonl"
                rows = [json.loads(line) for line in path.read_text().splitlines()]
                for row, (score, passed) in zip(rows, values):
                    row.update(
                        cross_encoder_score=score,
                        cross_encoder_score_1_to_5=4.9,
                        cross_encoder_score_type="qualification_score",
                        cross_encoder_threshold=threshold,
                        cross_encoder_passed=passed,
                    )
                path.write_text("\n".join(map(json.dumps, rows)) + "\n")

            search = load_searches(root)[0]
            beta = render_search_body(search)
            judgment = CandidateJudgment(
                4, 5, 4, "Strong matching work", "Opportunity fits", "", "test", "ok")
            rated = replace(search, candidates=tuple(
                replace(candidate, candidate_judgment=judgment)
                if candidate.person_id == self.PERSON else candidate
                for candidate in search.candidates))
            rated_beta = render_search_body(rated)

        row = search.ponds[0].candidates[0]
        self.assertEqual(row.cross_encoder_score, 0.31)
        self.assertIsNone(row.cross_encoder_score_1_to_5)
        self.assertEqual(row.cross_encoder_score_type, "qualification_score")
        self.assertEqual(row.cross_encoder_threshold, threshold)
        self.assertIs(row.cross_encoder_passed, True)
        self.assertLess(beta.index("Jordan Bravo"), beta.index("Morgan Echo"))
        self.assertLess(beta.index("Morgan Echo"), beta.index("Casey Delta"))
        self.assertIn("Senior Software Engineer", beta)
        # The screen probability never renders; a person shows the judges' overall or the screen outcome.
        self.assertNotIn("Qualification score", beta)
        self.assertNotIn("0.310", beta)
        self.assertIn("Did not pass screen", beta)
        self.assertIn("Not judged", beta)
        self.assertIn("data-person-score='0.85'", beta)
        self.assertNotIn("Qualification score", rated_beta)
        self.assertIn("4/5", rated_beta)
        self.assertIn("data-person-overall='4'", rated_beta)
        self.assertIn("data-score-filter='4'", rated_beta)
        self.assertLess(rated_beta.index("Jordan Bravo"), rated_beta.index("Morgan Echo"))

    def test_legacy_jd_fit_scores_do_not_become_ce_scores(self):
        with tempfile.TemporaryDirectory() as directory:
            search = load_searches(self._fixture(directory))[0]
            self.assertFalse(hasattr(search.candidate(self.PERSON), "jd_fit"))
            self.assertNotIn("data-view-tab='jd-fit'", render_search_body(search))

    def test_mixed_qualification_and_rating_rows_are_not_compared_or_deduped_across_scales(self):
        with tempfile.TemporaryDirectory() as directory:
            search = load_searches(self._fixture(directory, cross_encoder=True))[0]
        current, prior = search.ponds
        current = replace(current, candidates=tuple(replace(
            row, cross_encoder_score=.85, cross_encoder_score_1_to_5=None,
            cross_encoder_score_type="qualification_score", cross_encoder_passed=True,
            cross_encoder_threshold=.29855554570561965) for row in current.candidates))
        html = render_search_body(replace(search, ponds=(current, prior)))
        self.assertIn("Qualification scores", html)
        self.assertIn("Rating-based scores", html)
        self.assertEqual(html.count("data-person-name='Jordan Bravo'"), 2)
        self.assertIn("data-person-score='0.85'", html)

    def test_zero_score_is_included_missing_score_is_not_and_ce_selects_its_pond(self):
        with tempfile.TemporaryDirectory() as directory:
            search = load_searches(self._fixture(directory, cross_encoder=True))[0]
        current, prior = search.ponds
        # The higher LLM-score pond has no CE score for Jordan or Casey.
        prior = replace(prior, candidates=tuple(
            replace(row, cross_encoder_score=None) if row.person_id == self.PERSON else row
            for row in prior.candidates))
        current = replace(current, candidates=tuple(
            replace(row, cross_encoder_score=None) if row.person_id == self.UNGRADED else row
            for row in current.candidates))
        detail = render_search_body(replace(search, ponds=(current, prior)))
        beta = detail
        self.assertIn("Not judged", beta)
        self.assertIn("Leads the current reliability platform.", beta)
        self.assertNotIn("Jordan shipped the prior system.", beta)
        self.assertNotIn("Casey Delta", beta)
        self.assertLess(beta.index("Morgan Echo"), beta.index("Jordan Bravo"))

    def test_ce_below_three_displays_integer_screen_score(self):
        from packs.search.primitives.deep_search.results_web.rendering import _overall_score
        with tempfile.TemporaryDirectory() as directory:
            row = load_searches(self._fixture(directory, cross_encoder=True))[0].ponds[0].candidates[0]
        for ce, expected in [(1.0, 1), (1.99, 1), (2.0, 2), (2.99, 2), (3.0, None)]:
            with self.subTest(ce=ce):
                self.assertEqual(_overall_score(replace(row, cross_encoder_score_1_to_5=ce), None), expected)

    def test_unavailable_ce_does_not_fall_back_to_jd_trait_order(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory)
            for path in (Path(directory) / "artifacts").glob("*/results.jsonl"):
                rows = [json.loads(line) for line in path.read_text().splitlines()]
                for row in rows:
                    row.update(cross_encoder_status="failed", cross_encoder_score=None)
                path.write_text("\n".join(map(json.dumps, rows)) + "\n")
            detail = render_search_body(load_searches(root)[0])
        beta = detail
        self.assertIn("CE scores are unavailable", beta)
        self.assertNotIn("candidate-row", beta)
        self.assertNotIn("Jordan Bravo", detail)

    def test_browser_ce_tab_order_and_five_point_review(self):
        try:
            from playwright.sync_api import sync_playwright, expect
        except ImportError:
            self.skipTest("Playwright is not installed")
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory, jd_fit=False, cross_encoder=True)
            server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(
                root, lambda: load_searches(root), lambda request: {"status": "submitted"}))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as p:
                    browser = p.chromium.launch(channel="chrome", headless=True)
                    page = browser.new_page(viewport={"width": 1440, "height": 900})
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.goto(f"http://127.0.0.1:{server.server_address[1]}/")
                    expect(page.locator("[data-view-tab]")).to_have_count(0)
                    beta = page.locator(".groups-section")
                    expect(beta).to_be_visible()
                    expect(beta.locator(".candidate-name")).to_have_text(
                        ["Morgan Echo", "Casey Delta", "Jordan Bravo"])
                    expect(beta.locator(".cross-encoder-score")).to_have_count(0)
                    expect(beta.locator(".no-traits")).to_have_text(["Not judged"] * 2)
                    expect(beta.locator(".candidate-indicators > .trait-indicators .trait-score-badge")).to_have_text(["1/5"])
                    beta.get_by_role("button", name="Score Casey Delta", exact=True).click()
                    expect(page.locator(".score-grid input")).to_have_count(5)
                    page.locator(".score-grid label").nth(3).click()
                    page.get_by_role("button", name="Save", exact=True).click()
                    expect(beta.get_by_role("button", name="Score Casey Delta", exact=True)).to_have_text("Your score: 4/5")
                    page.wait_for_function("localStorage.getItem('powerpacks:pending-feedback:v1') === '[]'")
                    page.reload()
                    expect(beta.get_by_role("button", name="Score Casey Delta", exact=True)).to_have_text("Your score: 4/5")
                    expect(beta.locator(".candidate-name")).to_have_text(
                        ["Morgan Echo", "Casey Delta", "Jordan Bravo"])
                    page.screenshot(path="/tmp/powerpacks-ce-beta-view.png")
                    expect(beta).to_be_visible()
                    self.assertEqual(errors, [])
                    browser.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_browser_main_results_have_traits_without_judge_badges(self):
        try:
            from playwright.sync_api import sync_playwright, expect
        except ImportError:
            self.skipTest("Playwright is not installed")
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory, cross_encoder=True)
            server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(
                root, lambda: load_searches(root), lambda request: {"status": "submitted"}))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as p:
                    browser = p.chromium.launch(channel="chrome", headless=True)
                    page = browser.new_page(viewport={"width": 1440, "height": 900},
                                            reduced_motion="reduce")
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.goto(f"http://127.0.0.1:{server.server_address[1]}/")
                    expect(page.locator(".badge")).to_have_count(0)
                    row = page.locator(".candidate-row").filter(has_text="Jordan Bravo")
                    details = row.locator(".person-details")
                    expect(details).to_be_hidden()
                    row.locator(".details-trigger").click()
                    expect(details).to_be_visible()
                    trait = details.locator(".trait-score-badge").first
                    expect(trait).to_contain_text("%")
                    page.set_viewport_size({"width": 375, "height": 812})
                    expect(trait).to_be_visible()
                    page.set_viewport_size({"width": 900, "height": 375})
                    expect(trait).to_be_visible()
                    self.assertEqual(errors, [])
                    browser.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_tag_saves_wait_for_older_requests_and_capture_each_edit(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node is not installed")
        script = RESULTS_JS.read_text().split("function writeTagged(", 1)[1].split(
            "\nfunction normalizeTag", 1)[0]
        program = """
            import assert from 'node:assert/strict';
            const pending = [], saved = [];
            const hostedFeedback = false;
            function announce(message) { throw new Error(message); }
            function post(path, values) {
              return new Promise(resolve => pending.push(() => {
                saved.push(JSON.parse(values.tagged)); resolve({ok:true});
              }));
            }
        """ + "function writeTagged(" + script + """
            const body = {dataset:{searchBody:'example'}};
            const data = {tags:['First'], assignments:{person:['First']}};
            const first = writeTagged(body, data);
            data.tags.push('Second'); data.assignments.person.push('Second');
            const second = writeTagged(body, data);
            await Promise.resolve();
            assert.equal(pending.length, 1, 'newer save started before older save finished');
            pending.shift()();
            await first; await Promise.resolve();
            assert.deepEqual(saved[0].tags, ['First']);
            assert.equal(pending.length, 1);
            pending.shift()(); await second;
            assert.deepEqual(saved[1].assignments.person, ['First','Second']);
        """
        result = subprocess.run([node, "--input-type=module", "-e", program],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_server_tags_round_trip_large_state_and_preserve_files_on_invalid_input(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory)
            server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(
                root, lambda: load_searches(root)))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_address[1]}"

            def save(tagged, run_id="jordan-role"):
                data = urllib.parse.urlencode({"run_id": run_id, "tagged": json.dumps(tagged)}).encode()
                return urllib.request.urlopen(base + "/tags", data=data, timeout=5)

            try:
                with urllib.request.urlopen(base + "/tags?run_id=jordan-role") as response:
                    self.assertEqual(json.load(response), {"tagged": None})
                tags = [f"Backend | Infra {i:04d}" for i in range(2000)]
                tagged = {"tags": tags, "assignments": {self.PERSON: tags}}
                self.assertGreater(len(json.dumps(tagged)), 32_768)
                with save(tagged) as response:
                    self.assertEqual(json.load(response), {"ok": True})
                with urllib.request.urlopen(base + "/tags?run_id=jordan-role") as response:
                    self.assertEqual(json.load(response), {"tagged": tagged})
                path = root / "jordan-role" / "tags.json"
                saved = path.read_bytes()
                for invalid, status in [
                    ({"tags": "wrong", "assignments": {}}, 400),
                    ({"tags": [], "assignments": {self.PERSON: ["undeclared"]}}, 400),
                    ({"tags": tags, "assignments": {"unknown-person": tags}}, 404),
                ]:
                    with self.subTest(invalid=invalid), self.assertRaises(urllib.error.HTTPError) as error:
                        save(invalid)
                    self.assertEqual(error.exception.code, status)
                    self.assertEqual(path.read_bytes(), saved)
                with self.assertRaises(urllib.error.HTTPError) as error:
                    save(tagged, run_id="../unknown")
                self.assertEqual(error.exception.code, 404)
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(urllib.request.Request(
                        base + "/tags", data=b"x",
                        headers={"Content-Length": str(1024 * 1024 + 1)}))
                self.assertEqual(error.exception.code, 413)
                path.write_text("{broken json", encoding="utf-8")
                with self.assertRaises(urllib.error.HTTPError) as error:
                    save(tagged)
                self.assertEqual(error.exception.code, 500)
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(base + "/tags?run_id=jordan-role")
                self.assertEqual(error.exception.code, 500)
                self.assertEqual(path.read_text(), "{broken json")
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_browser_tags_survive_a_fresh_browser_and_keep_searches_separate(self):
        try:
            from playwright.sync_api import sync_playwright, expect
        except ImportError:
            self.skipTest("Playwright is not installed")
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory)
            searches = load_searches(root)
            searches += (replace(searches[0], run_id="other-role"),)
            server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(
                root, lambda: searches))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as p:
                    browser = p.chromium.launch(channel="chrome", headless=True)
                    first = browser.new_context()
                    page = first.new_page()
                    base = f"http://127.0.0.1:{server.server_address[1]}"
                    page.goto(base)
                    current = page.locator('[data-search-body="jordan-role"]')
                    current.get_by_role("button", name="Add tag to Jordan Bravo", exact=True).first.click()
                    page.get_by_role("textbox", name="Add tag", exact=True).fill("Backend | Infra")
                    with page.expect_response(lambda response: response.url.endswith("/tags")
                                              and response.request.method == "POST"):
                        page.get_by_role("textbox", name="Add tag", exact=True).press("Enter")
                    expect(current.locator("[data-person-tags]").first).to_have_text("Backend | Infra")
                    fresh = browser.new_context()
                    other = fresh.new_page()
                    other.goto(base)
                    expect(other.locator('[data-search-body="jordan-role"] [data-person-tags]').first
                           ).to_have_text("Backend | Infra")
                    expect(other.locator('[data-search-body="other-role"] [data-person-tags]').first
                           ).to_have_text("")
                    saved = json.loads((root / "jordan-role" / "tags.json").read_text())
                    self.assertEqual(saved["assignments"][self.PERSON], ["Backend | Infra"])
                    current = other.locator('[data-search-body="jordan-role"]')
                    current.get_by_role("button", name="Tagged (1)", exact=True).first.click()
                    with other.expect_download() as download:
                        current.get_by_role("button", name="CSV", exact=True).first.click()
                    with open(download.value.path(), newline="") as handle:
                        exported = list(csv.DictReader(handle))
                    self.assertNotIn("Labels", exported[0])
                    self.assertTrue(download.value.suggested_filename.startswith("backend-infra_"))
                    current.get_by_role("button", name="Clear all", exact=True).first.click()
                    with other.expect_response(lambda response: response.url.endswith("/tags")
                                               and response.request.method == "POST"):
                        current.get_by_role("button", name="Confirm", exact=True).first.click()
                    page.evaluate("([id]) => localStorage.setItem('powerset_tagged_jordan-role',"
                                  "JSON.stringify({tags:['Stale'],assignments:{[id]:['Stale']}}))",
                                  [self.PERSON])
                    page.reload()
                    expect(page.locator('[data-search-body="jordan-role"] [data-person-tags]').first
                           ).to_have_text("")
                    self.assertEqual(json.loads((root / "jordan-role" / "tags.json").read_text()),
                                     {"tags": [], "assignments": {}})
                    page.evaluate("([id]) => localStorage.setItem('powerset_tagged_other-role',"
                                  "JSON.stringify({tags:['Imported'],assignments:{[id]:['Imported']}}))",
                                  [self.PERSON])
                    page.reload()
                    expect(page.locator('[data-search-body="other-role"] [data-person-tags]').first
                           ).to_have_text("Imported")
                    self.assertEqual(json.loads((root / "other-role" / "tags.json").read_text())[
                        "assignments"][self.PERSON], ["Imported"])
                    browser.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_tags_persist_per_search_and_export_tagged_results(self):
        with tempfile.TemporaryDirectory() as directory:
            search = load_searches(self._fixture(directory))[0]
            detail = render_search_body(search)

        self.assertIn("data-tag-person='" + self.PERSON + "'", detail)
        self.assertIn("aria-label='Add tag to Jordan Bravo'", detail)
        self.assertIn("data-results-toolbar", detail)
        self.assertIn("data-result-filter='tagged'", detail)
        self.assertIn("data-tag-filters", detail)
        self.assertIn("data-copy-results", detail)
        self.assertIn("data-export-csv", detail)
        self.assertIn("data-person-name='Jordan Bravo'", detail)
        self.assertIn("data-person-linkedin='https://linkedin.com/in/jordan-bravo'", detail)
        self.assertIn("data-person-source='gmail'", detail)
        self.assertIn("data-person-network='Alex Operator'", detail)
        script = RESULTS_JS.read_text(encoding="utf-8")
        self.assertIn("powerset_tagged_", script)
        self.assertIn("powerset_pinned_", script)
        self.assertIn('const PIN_TAG = "Pinned"', script)
        self.assertIn('const TAG_NAME_MAX = 40', script)
        self.assertIn('"Name", "Title", "Company", "Location", "Network",', script)
        self.assertIn("data-pin-person='" + self.PERSON + "'", detail)
        self.assertNotIn("data-result-filter='pinned'", detail)

    def test_browser_overall_filters_export_all_matching_rows_and_tags(self):
        try:
            from playwright.sync_api import sync_playwright, expect
        except ImportError:
            self.skipTest("Playwright is not installed")
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory, cross_encoder=True)
            search = load_searches(root)[0]
            rows, candidates = [], []
            for index in range(125):
                score = index % 5 + 1
                person_id = f"score-person-{index}"
                rows.append(replace(search.ponds[0].candidates[0], person_id=person_id,
                                    name=f"Person {index}", cross_encoder_score=3,
                                    cross_encoder_score_1_to_5=3))
                candidates.append(replace(search.candidates[0], person_id=person_id,
                    candidate_judgment=CandidateJudgment(
                        score, 5, score, f"Qualification {index}", "Opportunity fits", "", "test", "ok")))
            search = replace(search, ponds=(replace(search.ponds[0], candidates=tuple(rows)),),
                             candidates=tuple(candidates))
            server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(root, lambda: (search,)))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as p:
                    browser = p.chromium.launch(channel="chrome", headless=True)
                    page = browser.new_page()
                    page.goto(f"http://127.0.0.1:{server.server_address[1]}")
                    export = page.get_by_role("button", name="CSV", exact=True)
                    expect(export).to_be_visible()
                    with page.expect_download() as download:
                        export.click()
                    with open(download.value.path(), newline="") as handle:
                        self.assertEqual(len(list(csv.DictReader(handle))), 125)
                    page.get_by_role("button", name="Overall score 4", exact=True).click()
                    page.get_by_role("button", name="Overall score 5", exact=True).click()
                    expect(page.locator("[data-result-count]")).to_have_text("50 results")
                    self.assertLess(page.locator(".candidate-row").count(), 50)
                    with page.expect_download() as download:
                        export.click()
                    with open(download.value.path(), newline="") as handle:
                        exported = list(csv.DictReader(handle))
                    self.assertEqual(len(exported), 50)
                    self.assertEqual({row["Overall Score"] for row in exported}, {"4", "5"})
                    self.assertIn("Qualification 123", {row["Reasoning"] for row in exported})
                    self.assertEqual(list(exported[0]), [
                        "Name", "Title", "Company", "Location", "Network",
                        "Overall Score", "Reasoning"])
                    self.assertTrue(all(row["Name"].startswith('=HYPERLINK("https://linkedin.com/')
                                        for row in exported))
                    # The table mounts only rows near its scroll position; Person 3 (score 4)
                    # sorts after the 25 fives, so scroll to it as a reader would.
                    tag_person = page.get_by_role("button", name="Add tag to Person 3", exact=True)
                    viewport = page.locator(".results-viewport")
                    for _ in range(50):
                        if tag_person.count():
                            break
                        viewport.evaluate("viewport => viewport.scrollBy(0, viewport.clientHeight / 2)")
                        page.wait_for_timeout(50)
                    tag_person.click()
                    page.get_by_role("textbox", name="Add tag", exact=True).fill("Pinned")
                    page.get_by_role("textbox", name="Add tag", exact=True).press("Enter")
                    page.keyboard.press("Escape")
                    page.get_by_role("button", name="Tagged (1)", exact=True).click()
                    expect(page.locator(".candidate-row:visible")).to_have_count(1)
                    with page.expect_download() as download:
                        export.click()
                    with open(download.value.path(), newline="") as handle:
                        self.assertNotIn("Labels", list(csv.DictReader(handle))[0])
                    self.assertTrue(download.value.suggested_filename.startswith("pinned_"))
                    page.get_by_role("button", name="Overall score 4", exact=True).click()
                    expect(page.locator(".candidate-row:visible")).to_have_count(0)
                    expect(export).to_be_disabled()
                    page.get_by_role("button", name="All scores", exact=True).click()
                    expect(page.locator(".candidate-row:visible")).to_have_count(1)
                    browser.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_browser_export_uses_human_scores_without_moving_displayed_rows(self):
        try:
            from playwright.sync_api import sync_playwright, expect
        except ImportError:
            self.skipTest("Playwright is not installed")
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory, cross_encoder=True)
            search = load_searches(root)[0]
            original = search.ponds[0].candidates
            rows = tuple(replace(row, cross_encoder_score=3, cross_encoder_score_1_to_5=3)
                         for row in original)
            candidates = tuple(replace(search.candidate(row.person_id),
                human_score={self.PERSON: 2, self.UNGRADED: 4, self.SECOND: None}[row.person_id],
                candidate_judgment=CandidateJudgment(
                    score, 5, score, "Relevant work", "Fits", "", "test", "ok"))
                for row in rows for score in [3 if row.person_id == self.UNGRADED else 4])
            search = replace(search, ponds=(replace(search.ponds[0], candidates=rows),),
                             candidates=candidates)
            server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(
                root, lambda: (search,), lambda request: {"status": "submitted"}))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as p:
                    browser = p.chromium.launch(channel="chrome", headless=True)
                    page = browser.new_page()
                    page.goto(f"http://127.0.0.1:{server.server_address[1]}")
                    page.get_by_role("button", name="Overall score 4", exact=True).click()
                    page.get_by_role("button", name="Overall score 5", exact=True).click()
                    displayed = page.locator(".candidate-row:visible")
                    expect(displayed).to_have_count(2)
                    order = displayed.evaluate_all("rows => rows.map(r => r.dataset.personId)")
                    self.assertIn(self.PERSON, order)  # Model 4 stays visible despite human 2.
                    self.assertNotIn(self.UNGRADED, order)  # Model 3 stays in its original group.
                    with page.expect_download() as download:
                        page.get_by_role("button", name="CSV", exact=True).click()
                    with open(download.value.path(), newline="") as handle:
                        exported = list(csv.DictReader(handle))
                    self.assertEqual(len(exported), 2)
                    self.assertEqual({r["Overall Score"] for r in exported}, {"4"})
                    self.assertTrue(any("Casey Delta" in r["Name"] for r in exported))
                    self.assertFalse(any("Jordan Bravo" in r["Name"] for r in exported))
                    page.get_by_role("button", name="Score Morgan Echo", exact=True).click()
                    page.locator('.score-grid input[value="3"]').check()
                    page.locator('.feedback-dialog button[type="submit"]').click()
                    expect(page.get_by_role("button", name="Score Morgan Echo", exact=True)
                           ).to_have_text("Your score: 3/5")
                    self.assertEqual(displayed.evaluate_all("rows => rows.map(r => r.dataset.personId)"), order)
                    with page.expect_download() as download:
                        page.get_by_role("button", name="CSV", exact=True).click()
                    with open(download.value.path(), newline="") as handle:
                        exported = list(csv.DictReader(handle))
                    self.assertEqual(len(exported), 1)
                    self.assertIn("Casey Delta", exported[0]["Name"])
                    self.assertEqual(exported[0]["Overall Score"], "4")
                    browser.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_rows_sort_by_score_and_unannotated_rows_have_no_model_badges(self):
        with tempfile.TemporaryDirectory() as directory:
            search = load_searches(self._fixture(directory))[0]
            detail = render_search_body(search)

        # Ungraded Casey (0.45) renders after graded Jordan (0.72), label-free.
        self.assertLess(detail.index("Jordan Bravo"), detail.index("Casey Delta"))
        casey_cell = detail.split("Casey Delta", 1)[1].split(
            "<td class='candidate-indicators'>", 1)[1].split("</td>", 1)[0]
        self.assertNotIn("candidate-badges", casey_cell)
        self.assertIn("aria-label='Score Casey Delta'", casey_cell)
        self.assertIn("person-details", casey_cell)           # details still open

        # An ungraded row outscoring every graded row renders first.
        source = search.ponds[0].candidates[0]
        top = replace(source, person_id="person-top", name="Robin Topscore",
                      final_score=0.99)
        ponds = (replace(search.ponds[0], candidates=(top, *search.ponds[0].candidates)),)
        reordered = render_search_body(replace(search, ponds=ponds))
        self.assertLess(reordered.index("Robin Topscore"), reordered.index("Jordan Bravo"))

    def test_viewer_renders_every_reranked_row_with_lazy_batches(self):
        with tempfile.TemporaryDirectory() as directory:
            search = load_searches(self._fixture(directory))[0]
            source = search.ponds[0].candidates[0]
            rows = tuple(replace(
                source, person_id=f"person-{index}", name=f"Person {index:03d}")
                for index in range(120))
            ponds = (replace(search.ponds[0], candidates=rows),)
            detail = render_search_body(replace(search, ponds=ponds))

        main = detail.split("data-view-panel='jd-fit'", 1)[0]
        self.assertIn("Person 119", main)
        self.assertEqual(main.count("class='candidate-person-cell'"), 120)
        self.assertEqual(main.count("hidden data-lazy"), 20)   # rows past the first 100
        self.assertEqual(main.count("lazy-sentinel"), 1)

    def test_viewer_marks_the_adaptive_below_threshold_set(self):
        with tempfile.TemporaryDirectory() as directory:
            search = load_searches(self._fixture(directory))[0]
            pond = replace(search.ponds[0], reviewed_count=12, below_threshold=True)
            detail = render_search_body(replace(search, ponds=(pond,)))

        self.assertIn("<strong>12</strong> annotated <span>·</span> 50 retrieved", detail)
        self.assertNotIn("scored ≥", detail)

        empty = render_search_body(replace(search, ponds=(replace(
            search.ponds[0], reviewed_count=0, candidates=()),)))
        self.assertIn("<strong>0</strong> results <span>·</span> 50 retrieved", empty)
        self.assertIn("nothing cleared the review threshold", empty)

    def test_run_dir_query_scopes_the_page_to_one_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory)
            search = load_searches(root)[0]
            searches = (search, replace(search, run_id="other-role", title="Other Role"))
            server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(root, lambda: searches))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_address[1]}"
                with urllib.request.urlopen(base + "/", timeout=5) as response:
                    index = response.read().decode("utf-8")
                query = urllib.parse.urlencode({"run_dir": "/tmp/jordan-role"})
                with urllib.request.urlopen(base + "/?" + query, timeout=5) as response:
                    scoped = response.read().decode("utf-8")
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
        self.assertIn("Other Role", index)
        self.assertNotIn("Other Role", scoped)
        self.assertIn("Senior Backend Engineer", scoped)
        self.assertEqual(scoped.count("class='search-card'"), 1)
        self.assertNotIn("search-chevron", scoped)
        self.assertIn("data-search-body='jordan-role'", scoped)
        self.assertIn("Search results", scoped)
        self.assertNotIn("Saved results", scoped)
        self.assertNotIn("Deep search", scoped)

    def test_details_panel_renders_profile_and_matched_positions(self):
        with tempfile.TemporaryDirectory() as directory:
            search = load_searches(self._fixture(directory))[0]
            detail = render_search_body(search)

        indicator_cell = detail.split("<td class='candidate-indicators'>", 1)[1].split("</td>", 1)[0]
        self.assertIn("details-trigger", indicator_cell)
        self.assertIn("<div class='person-details' hidden>", indicator_cell)
        actions = indicator_cell.split("<span class='person-actions'>", 1)[1].split("</span>", 1)[0]
        self.assertIn("data-feedback-run", actions)
        self.assertIn("score-trigger", actions)
        self.assertIn("Score</button>", actions)
        self.assertIn("data-feedback-person", actions)
        self.assertNotIn("Why they match", indicator_cell)
        self.assertNotIn("Pin confidence", indicator_cell)
        self.assertIn("<button type='button' class='details-close' aria-label='Close profile details'>", indicator_cell)
        self.assertIn("<strong class='details-name'>Jordan Bravo</strong>", indicator_cell)
        self.assertIn("Jordan is a direct match for the current brief.", detail)
        self.assertIn(">Role</b>", indicator_cell)          # sources chips
        self.assertIn("Oakland, California, United States", indicator_cell)
        self.assertIn("Jordan Bravo leads reliability work", indicator_cell)
        self.assertIn("matched: [0]", indicator_cell)
        self.assertIn("Senior Software Engineer<b class='matched-chip'>Matched</b>", indicator_cell)
        self.assertIn("#0<b class='current-chip'>Current</b>", indicator_cell)
        self.assertIn("href='https://bravo.example.com'", indicator_cell)
        self.assertIn("120 people · SERIES_B · $45M raised", indicator_cell)
        self.assertIn("Jan 2023 – Present", indicator_cell)
        self.assertIn("Feb 2020 – Dec 2022", indicator_cell)
        self.assertIn("Oakland State", indicator_cell)
        self.assertIn("BS in Computer Science", indicator_cell)
        self.assertIn("2014 – 2018", indicator_cell)

    def test_feedback_request_carries_the_full_local_search_context(self):
        with tempfile.TemporaryDirectory() as directory:
            search = load_searches(self._fixture(directory))[0]
        candidate = search.groups[0].candidates[0]
        body = build_feedback_request(
            search, "Score should be lower", candidate, environ={},
            human_judgment={"score": 4, "scale": 5}).body()
        self.assertEqual(body["metadata"], {
            "source": "powerpacks-deep-search-results",
            "action": "candidate",
            "run_id": "jordan-role",
            "queries": ["Software Engineer in Oakland", "Distributed systems engineer"],
            "jd": "Acme needs a senior backend engineer.\nBuild reliable systems.",
            "title": "Senior Backend Engineer",
            "company": "Acme",
            "person_id": self.PERSON,
            "person_name": "Jordan Bravo",
            "linkedin_url": "https://linkedin.com/in/jordan-bravo",
            "group": "send_worthy",
            "group_label": "Matched",
            "why": "Jordan has direct distributed systems evidence.",
            "found_query": "Distributed systems engineer",
            "found_run": "jordan-role-prior",
            "found_pond": 1,
            "move_likelihood": {"label": "plausible", "why": "Still builds systems at a small startup; a staff IC move fits that scope."},
            "human_judgment": {"score": 4, "scale": 5, "note": "Score should be lower"},
            "person_title": "Senior Software Engineer",
            "person_company": "Bravo Systems",
            "person_location": "Oakland, California",
            "reasoning": "Jordan is a direct match for the prior brief.",
            "final_score": 0.88,
            "traits": [
                {"name": "Works across teams", "score": 0.61, "confidence": 0.73,
                 "reason": "Jordan collaborated on the prior system."},
                {"name": "Builds reliable distributed systems", "score": 0.88,
                 "confidence": 0.91, "reason": "Jordan shipped the prior system."},
            ],
        })

        search_body = build_feedback_request(search, "Bad pond", environ={}).body()
        self.assertEqual(body["feedback_type"], "taste_score")
        self.assertEqual(search_body["feedback_type"], "bad_search")
        self.assertEqual(search_body["metadata"], {
            "source": "powerpacks-deep-search-results",
            "action": "search",
            "run_id": "jordan-role",
            "queries": ["Software Engineer in Oakland", "Distributed systems engineer"],
            "jd": "Acme needs a senior backend engineer.\nBuild reliable systems.",
            "title": "Senior Backend Engineer",
            "company": "Acme",
        })

    def test_search_feedback_is_also_saved_locally(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory)
            search = load_searches(root)[0]
            request = build_feedback_request(search, "Broaden the query", environ={})
            path = record_fit_label(root / search.run_id, request)
            row = json.loads(path.read_text())
            self.assertEqual(row["comment"], "Broaden the query")
            self.assertEqual(row["human"], {})
            self.assertEqual(row["person_id"], "")
            self.assertEqual(len(load_searches(root)[0].candidates), 3)

    def test_server_renders_and_posts_resolved_candidate_feedback(self):
        sent = []

        def sender(request):
            sent.append(request)
            return {"status": "submitted", "feedback_id": "feedback-1"}

        with tempfile.TemporaryDirectory() as directory:
            searches = load_searches(self._fixture(directory))
            root = Path(directory) / ".powerpacks" / "deep-search"
            server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(root, lambda: searches, sender))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_address[1]}"
                with urllib.request.urlopen(base + "/", timeout=5) as response:
                    self.assertIn("Search results", response.read().decode("utf-8"))
                with urllib.request.urlopen(
                        base + "/api/search?run_id=jordan-role", timeout=5) as response:
                    self.assertIn("Jordan Bravo", response.read().decode("utf-8"))
                body = urllib.parse.urlencode({
                    "run_id": "jordan-role",
                    "person_id": self.PERSON,
                    "comment": "Score should be lower",
                    "human_judgment": json.dumps({"score": 4, "scale": 5}),
                }).encode("utf-8")
                request = urllib.request.Request(
                    base + "/feedback", data=body, method="POST",
                    headers={"Origin": base,
                             "Content-Type": "application/x-www-form-urlencoded"})
                with urllib.request.urlopen(request, timeout=5) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                labels = [json.loads(line) for line in (
                    root / "jordan-role" / "fit-labels.jsonl").read_text(
                        encoding="utf-8").splitlines()]
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
        self.assertEqual(payload["status"], "submitted")
        self.assertEqual(sent[0].metadata["person_name"], "Jordan Bravo")
        self.assertEqual(sent[0].metadata["human_judgment"]["score"], 4)
        self.assertEqual(labels[0]["human"]["score"], 4)
        self.assertEqual(labels[0]["model"]["move_likelihood"]["label"], "plausible")

    def test_score_is_saved_before_api_submission_and_survives_api_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory, jd_fit=False)
            path = root / "jordan-role" / "fit-labels.jsonl"
            sent = []

            def sender(request):
                sent.append(request)
                saved = json.loads(path.read_text().splitlines()[-1])
                self.assertEqual(saved["human"], {"score": 4, "scale": 5, "note": ""})
                raise OSError("API unavailable")

            server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(
                root, lambda: load_searches(root), sender))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                body = urllib.parse.urlencode({
                    "run_id": "jordan-role", "person_id": self.UNGRADED,
                    "human_judgment": json.dumps({"score": 4, "scale": 5}),
                }).encode()
                request = urllib.request.Request(
                    f"http://127.0.0.1:{server.server_address[1]}/feedback",
                    data=body, method="POST")
                with urllib.request.urlopen(request, timeout=5) as response:
                    self.assertEqual(json.load(response)["status"], "saved_locally")
                restored = load_searches(root)[0].candidate(self.UNGRADED)
                self.assertEqual((restored.human_score, restored.human_note), (4, ""))
                self.assertEqual(len(sent), 1)
                self.assertEqual(sent[0].metadata["person_name"], "Casey Delta")
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_expired_auth_keeps_score_and_retry_submits_after_login(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._fixture(directory, jd_fit=False)
            sent = []
            signed_in = False

            def login(argv):
                nonlocal signed_in
                self.assertEqual(argv[0], "login")
                signed_in = True
                return 0

            def sender(request):
                sent.append(request)
                return {"status": "submitted" if signed_in else "needs_auth"}

            server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(
                root, lambda: load_searches(root), sender))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{server.server_address[1]}"
                body = urllib.parse.urlencode({
                    "run_id": "jordan-role", "person_id": self.UNGRADED,
                    "comment": "Strong platform experience",
                    "human_judgment": json.dumps({"score": 4, "scale": 5}),
                }).encode()
                with urllib.request.urlopen(base + "/feedback", data=body) as response:
                    payload = json.load(response)
                self.assertEqual(payload["api"]["status"], "needs_auth")
                restored = load_searches(root)[0].candidate(self.UNGRADED)
                self.assertEqual((restored.human_score, restored.human_note),
                                 (4, "Strong platform experience"))
                with patch("packs.powerset.primitives.auth.auth.main", side_effect=login):
                    with urllib.request.urlopen(base + "/auth/login", data=b"") as response:
                        self.assertEqual(json.load(response)["status"], "authenticated")
                with urllib.request.urlopen(base + "/feedback", data=body) as response:
                    self.assertEqual(json.load(response)["status"], "submitted")
                self.assertEqual(sent[0].body(), sent[1].body())
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_login_failure_is_visible_and_cross_origin_login_is_rejected(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Path("."), lambda: ()))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/auth/login"
            with patch("packs.powerset.primitives.auth.auth.main", return_value=1) as login:
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(url, data=b"")
                self.assertEqual(error.exception.code, 401)
                self.assertIn("Sign-in did not complete", json.load(error.exception)["error"])
                request = urllib.request.Request(url, data=b"", headers={"Origin": "https://example.com"})
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(request)
                self.assertEqual(error.exception.code, 403)
                self.assertEqual(login.call_count, 1)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_app_login_failure_after_showing_url_is_not_authenticated(self):
        def login(argv, on_authorize_url=None):
            on_authorize_url("https://synthetic.invalid/authorize")
            return 1

        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Path("."), lambda: ()))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}/auth/login"
            with patch("packs.powerset.primitives.auth.auth.main", side_effect=login):
                with urllib.request.urlopen(base + "/start", data=b"") as response:
                    self.assertEqual(json.load(response)["url"], "https://synthetic.invalid/authorize")
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(base + "/finish", data=b"")
                self.assertEqual(error.exception.code, 401)
                self.assertIn("Sign-in did not complete", json.load(error.exception)["error"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

    def test_app_login_hands_the_page_its_url_and_finishes_at_the_callback(self):
        """The desktop app shows the sign-in page itself: start answers the URL once the login
        listens, a second start joins the same login, and finish waits for its outcome."""
        callback = threading.Event()

        def login(argv, on_authorize_url=None):
            self.assertEqual(argv[0], "login")
            on_authorize_url("https://auth.example/authorize?state=abc")
            self.assertTrue(callback.wait(timeout=5))
            return 0

        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Path("."), lambda: ()))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}/auth/login"
            with patch("packs.powerset.primitives.auth.auth.main", side_effect=login) as main:
                with urllib.request.urlopen(base + "/start", data=b"") as response:
                    started = json.load(response)
                self.assertEqual(started, {"status": "sign_in", "url": "https://auth.example/authorize?state=abc"})
                with urllib.request.urlopen(base + "/start", data=b"") as response:
                    self.assertEqual(json.load(response)["url"], started["url"])
                self.assertEqual(main.call_count, 1)
                outcome: list[dict] = []
                waiter = threading.Thread(
                    target=lambda: outcome.append(json.load(urllib.request.urlopen(base + "/finish", data=b""))))
                waiter.start()
                self.assertTrue(waiter.is_alive())
                callback.set()
                waiter.join(timeout=5)
                self.assertEqual(outcome, [{"ok": True, "status": "authenticated"}])
            with patch("packs.powerset.primitives.auth.auth.main", side_effect=SystemExit("no config")):
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(base + "/start", data=b"")
                self.assertEqual(error.exception.code, 401)
                self.assertIn("Couldn't start the sign-in", json.load(error.exception)["error"])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
