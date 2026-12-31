"""Quick-run refine contract through the CLI and a local OpenAI HTTP server."""

import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from packs.search.primitives.deep_search.results_web.model import load_catalog, load_search, record_quick_search
from packs.search.primitives.lib.usage_pricing import load_prices, row_cost_usd
from packs.search.primitives.hydrate_people import hydrate_people
from packs.search.primitives.search_network_pipeline.refine import _has_zero_trait_score, rerank
from packs.search.primitives.search_network_pipeline.refine_prompt import candidate_xml, cohort_summary

ROOT = Path(__file__).resolve().parents[1]
PIPELINE = ROOT / "packs/search/primitives/search_network_pipeline/search_network_pipeline.py"


class RefineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name)
        self.run = self.project / ".powerpacks/search/fixture"
        self.run.mkdir(parents=True)
        self.root = self.project / ".powerpacks/deep-search"
        self.ids = [f"00000000-0000-0000-0000-{n:012d}" for n in range(8)]
        self.rows = [dict(person_id=pid, name=f"Jordan Example {n}", final_score=score,
                          trait_scores={"engineer": {"score": 0.8}}, overall_reasoning="original",
                          matched_position_indexes=[0], vertical_sources=["role"], extra="carried over")
                     for n, (pid, score) in enumerate(zip(self.ids, [.9, .6, .35, .7, .8, .7, .29, .9]))]
        self.rows[7]["trait_scores"] = json.dumps({"trait_scores": {"engineer": 0}})
        self.jsonl = self.run / "query_results.jsonl"
        self.jsonl.write_text("".join(json.dumps(row) + "\n" for row in self.rows))
        self.profiles = self.run / "profiles.jsonl"
        self.profiles.write_text("".join(json.dumps(dict(person_id=pid, name=f"Jordan Example {n}", inferred_age=30 + n,
            years_of_experience=n * 2.5, summary="Builds search" if n < 4 else None,
            positions=[dict(position_title="Engineer", company_name="Example Labs", is_current=True, seniority_band="Senior",
                            company_stage="SERIES_B", company_sector_types=["AI_ML"]),
                       dict(position_title="Founder" if n == 7 else "Intern", company_name="Side Co", is_current=n == 7)],
            education=[dict(school_name="Stanford University" if n % 2 else "Example College")],
            trait_scores={"engineer": {"score": 0.8}})) + "\n"
            for n, pid in enumerate(self.ids)))
        self.state = self.run / "task.json"
        self.state.write_text(json.dumps({"steps": [{"id": "hydrate_people", "output": {"profiles_path": str(self.profiles)}}]}))
        (self.run / "pipeline.ledger.json").write_text(json.dumps({"state": str(self.state)}))
        record_quick_search(self.root, "fixture", query="engineers", filters={}, traits=[], created_at="2026-11-09",
                            jsonl=str(self.jsonl.relative_to(self.project)), profiles_path=str(self.profiles), status="completed")
        self.result_path = self.root / "fixture/results.json"
        self.catalog_path = self.root / "catalog.json"
        self.requests = []
        self.fail_id = None
        self.malformed = False
        self.bare = False
        self.fenced = False
        self.usage = True
        self.types = {}
        self.scores = dict(zip(self.ids, [.8, .95, .6, .4, .5, .1, 1, 1]))
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                ids = re.findall(r"<person id='([^']+)'>", body["messages"][0]["content"])
                fixture.requests.append((ids, body, json.loads(fixture.catalog_path.read_text())["fixture"]["status"]))
                if fixture.fail_id in ids:
                    self.send_response(500)
                    self.end_headers()
                    return
                results = [dict(person_id=pid, score=fixture.scores[pid], reasoning="refined") for pid in ids]
                results.append(dict(person_id="unknown", score=1, reasoning="skip"))
                content = json.dumps(results if fixture.bare else {"query_type": fixture.types.get(ids[0], "rerank"), "results": results})
                if fixture.fenced:
                    content = "```json\n" + content + "\n```"
                if fixture.malformed:
                    content = "not JSON"
                response = dict(id="mock", object="chat.completion", created=0, model=body["model"],
                                choices=[dict(index=0, finish_reason="stop", message=dict(role="assistant", content=content))])
                if fixture.usage:
                    response["usage"] = dict(prompt_tokens=100, completion_tokens=10, total_tokens=110)
                data = json.dumps(response).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.env_file = self.run / "test.env"
        self.env_file.write_text(f"OPENAI_API_KEY=test-key\nOPENAI_API_BASE=http://127.0.0.1:{self.server.server_port}\n")
        self.env = dict(os.environ)
        for key in ("OPENAI_API_KEY", "OPENAI_API_BASE", "OPENAI_BASE_URL", "POWERPACKS_USAGE_LOG", "OPENAI_SERVICE_TIER"):
            self.env.pop(key, None)
        # The calls' usage rows go beside the run, never into the checkout's own log.
        self.env["POWERPACKS_USAGE_LOG"] = str(self.run / "usage.jsonl")
        in_process = patch.dict(os.environ, {"POWERPACKS_USAGE_LOG": self.env["POWERPACKS_USAGE_LOG"]})
        in_process.start()
        self.addCleanup(in_process.stop)

    def cli(self, *args, run_dir=None, expected=0):
        proc = subprocess.run([sys.executable, str(PIPELINE), "rerank", "--run-dir", str(run_dir or self.run),
                               "--env-file", str(self.env_file), *args], cwd=ROOT, env=self.env,
                              text=True, capture_output=True, timeout=30)
        self.assertEqual(proc.returncode, expected, proc.stdout + proc.stderr)
        output = json.loads(proc.stdout)
        self.assertEqual(output["status"], "completed" if expected == 0 else "failed")
        return output, proc

    def payload(self):
        return json.loads(self.result_path.read_text())

    def step_rows(self):
        path = self.payload()["iterations"][0]["arm"]["artifacts"]["jsonl"]
        return [json.loads(line) for line in (self.project / path).read_text().splitlines()]

    def snapshot(self):
        return {str(path): path.read_bytes() for path in self.project.rglob("*") if path.is_file()}

    def test_refine_pool_readers_order_cost_and_apostrophe(self):
        criteria = "who has founder's experience"
        command = "uv run --env-file .env --project . python " + str(PIPELINE.relative_to(ROOT)) + " rerank --run-dir " + shlex.quote(str(self.run)) + " --criteria " + shlex.quote(criteria)
        self.assertFalse(any(char in command for char in ";&|$`<>\\"))
        self.assertEqual(shlex.split(command)[-1], criteria)
        output, proc = self.cli("--criteria", criteria)
        payload = self.payload()
        self.assertEqual([s["id"] for s in payload["steps"]], ["s1", "s2"])
        step = payload["steps"][1]
        self.assertEqual((step["parent"], step["criteria"], step["scored"], step["shown"]), ("s1", criteria, 6, 4))
        self.assertEqual(payload["current_step"], "s2")
        self.assertEqual(payload["summary"]["pond_chain"][0]["result_count"], 4)
        self.assertEqual(payload["iterations"][0]["arm"]["artifacts"]["jsonl"], step["jsonl"])
        self.assertEqual(payload["steps"][0]["jsonl"], str(self.jsonl.relative_to(self.project)))
        self.assertFalse(Path(step["jsonl"]).is_absolute())
        self.assertEqual(step["jsonl"], ".powerpacks/search/fixture/query_results.s2.jsonl")
        # The judge only keeps or drops: kept rows keep their trait score and their order.
        self.assertEqual([row["person_id"] for row in self.step_rows()], [self.ids[n] for n in (0, 1, 2, 4)])
        for row in self.step_rows():
            original = next(r for r in self.rows if r["person_id"] == row["person_id"])
            self.assertEqual(row, dict(original, overall_reasoning="refined"))
        self.assertEqual(set(pid for ids, _, _ in self.requests for pid in ids), set(self.ids[:6]))
        self.assertTrue(all(len(ids) == 2 and status == "running" for ids, _, status in self.requests))
        self.assertTrue(all(body["model"] == "gpt-5.1" and body["max_completion_tokens"] == 4096 and body["reasoning_effort"] == "low" for _, body, _ in self.requests))
        expected = 3 * row_cost_usd(dict(model="gpt-5.1", prompt_tokens=100, completion_tokens=10), load_prices())
        self.assertAlmostEqual(step["cost_usd"], expected)
        self.assertEqual(output["step"]["cost_usd"], step["cost_usd"])
        self.assertIn(f'4 kept of 6 for "{criteria}"', proc.stderr)
        self.assertEqual(load_catalog(self.root)[0].candidates, 4)
        search = load_search(self.root, "fixture")
        self.assertEqual(len(search.ponds[0].candidates), 4)
        kept = {row["person_id"] for row in self.step_rows()}
        self.requests.clear()
        self.cli("--criteria", "again")
        self.assertEqual(set(pid for ids, _, _ in self.requests for pid in ids), kept)
        self.assertEqual(self.payload()["steps"][-1]["parent"], "s2")

    def test_filter_majority_and_filter_and_rank(self):
        self.types = {self.ids[0]: "filter", self.ids[2]: "rerank", self.ids[4]: "filter"}
        self.cli("--criteria", "only engineers")
        self.assertEqual(self.payload()["steps"][-1]["query_type"], "filter")
        self.assertEqual([row["final_score"] for row in self.step_rows()], [.9, .6, .35, .8])
        self.cli("--use", "s1")
        self.types = {self.ids[0]: "filter_and_rank", self.ids[2]: "filter_and_rank", self.ids[4]: "filter"}
        self.cli("--criteria", "who has experience")
        self.assertEqual(self.payload()["steps"][-1]["query_type"], "filter_and_rank")
        self.assertEqual([row["final_score"] for row in self.step_rows()], [.9, .6, .35, .8])

    def test_batch_concurrency_is_capped(self):
        lock = threading.Lock()
        active = peak = 0
        handler = self.server.RequestHandlerClass
        original = handler.do_POST

        def counted_post(request):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            try:
                time.sleep(0.2)
                original(request)
            finally:
                with lock:
                    active -= 1

        env = {"OPENAI_API_KEY": "test-key", "OPENAI_API_BASE": f"http://127.0.0.1:{self.server.server_port}"}
        with patch.object(handler, "do_POST", counted_post), patch(
            "packs.search.primitives.search_network_pipeline.refine.MAX_CONCURRENT_BATCHES", 2
        ):
            output = rerank(self.run, criteria="capped", use=None, model="gpt-5.1", env=env)
        self.assertLessEqual(peak, 2)
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(sorted(pid for ids, _, _ in self.requests for pid in ids), self.ids[:6])
        self.assertEqual(output["step"]["scored"], 6)

    def test_use_branch_and_unknown(self):
        self.cli("--criteria", "first")
        s2 = self.payload()["steps"][1]
        s2_bytes = (self.project / s2["jsonl"]).read_bytes()
        count = len(self.requests)
        output, _ = self.cli("--use", "s1")
        self.assertEqual(output["step"]["cost_usd"], 0)
        self.assertEqual(self.payload()["current_step"], "s1")
        self.assertEqual(load_catalog(self.root)[0].candidates, 8)
        self.assertEqual(len(self.requests), count)
        self.cli("--criteria", "branch")
        self.assertEqual(self.payload()["steps"][-1]["parent"], "s1")
        self.assertEqual(self.payload()["steps"][-1]["id"], "s3")
        self.assertEqual((self.project / s2["jsonl"]).read_bytes(), s2_bytes)
        count = len(self.requests)
        self.cli("--use", "s2")
        self.assertEqual(self.payload()["current_step"], "s2")
        self.assertEqual(len(self.requests), count)
        before = self.snapshot()
        self.cli("--use", "missing", expected=1)
        self.cli("--use", "", expected=1)
        self.assertEqual(self.snapshot(), before)

    def test_failed_batch_and_unparseable_leave_previous_step(self):
        self.cli("--criteria", "first")
        before = self.result_path.read_bytes()
        self.fail_id = self.ids[2]
        self.cli("--criteria", "fail", expected=1)
        self.assertEqual(self.result_path.read_bytes(), before)
        self.assertEqual(load_catalog(self.root)[0].status, "failed")
        self.assertFalse((self.run / "query_results.s3.jsonl").exists())
        self.fail_id = None
        self.malformed = True
        self.cli("--criteria", "malformed", expected=1)
        self.assertEqual(self.result_path.read_bytes(), before)
        self.assertEqual(load_catalog(self.root)[0].status, "failed")

    def test_interrupted_scoring_marks_failed_and_allows_use(self):
        before = self.result_path.read_bytes()
        env = {"OPENAI_API_KEY": "test-key", "OPENAI_API_BASE": f"http://127.0.0.1:{self.server.server_port}"}
        for interruption in (KeyboardInterrupt, SystemExit):
            with self.subTest(interruption=interruption.__name__):
                with patch("packs.search.primitives.search_network_pipeline.refine._score_batch", side_effect=interruption):
                    with self.assertRaises(interruption):
                        rerank(self.run, criteria="interrupted", use=None, model="gpt-5.1", env=env)
                self.assertEqual(self.result_path.read_bytes(), before)
                self.assertEqual(load_catalog(self.root)[0].status, "failed")
                self.assertFalse((self.run / "query_results.s2.jsonl").exists())
                self.cli("--use", "s1")
                self.assertEqual(load_catalog(self.root)[0].status, "completed")
        self.assertEqual(self.requests, [])

    def test_killed_refine_reads_failed_and_can_run_again(self):
        # A refine killed mid-judge never reaches its except: the run stays "running" with its pid.
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        catalog = json.loads(self.catalog_path.read_text())
        catalog["fixture"].update(status="running", refine_pid=gone.pid)
        self.catalog_path.write_text(json.dumps(catalog))
        self.assertEqual(load_catalog(self.root)[0].status, "failed")
        self.cli("--criteria", "again")
        self.assertEqual(load_catalog(self.root)[0].status, "completed")
        self.assertNotIn("refine_pid", json.loads(self.catalog_path.read_text())["fixture"])
        # A refine still running holds the run.
        catalog = json.loads(self.catalog_path.read_text())
        catalog["fixture"].update(status="running", refine_pid=os.getpid())
        self.catalog_path.write_text(json.dumps(catalog))
        self.assertEqual(load_catalog(self.root)[0].status, "running")
        self.cli("--criteria", "held", expected=1)

    def test_refusals_leave_files_unchanged(self):
        before = self.snapshot()
        self.cli("--criteria", "test", run_dir=self.root / "fixture", expected=1)
        self.assertEqual(self.snapshot(), before)
        catalog = json.loads(self.catalog_path.read_text())
        catalog["fixture"]["status"] = "running"
        self.catalog_path.write_text(json.dumps(catalog))
        before = self.snapshot()
        self.cli("--criteria", "test", expected=1)
        self.assertEqual(self.snapshot(), before)
        catalog["fixture"]["status"] = "completed"
        self.catalog_path.write_text(json.dumps(catalog))
        self.profiles.write_text("")
        before = self.snapshot()
        self.cli("--criteria", "test", expected=1)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.requests, [])

    def test_old_run_fences_bare_array_override_and_no_usage(self):
        payload = self.payload()
        del payload["steps"], payload["current_step"]
        self.result_path.write_text(json.dumps(payload))
        self.assertEqual(len(load_search(self.root, "fixture").ponds[0].candidates), 8)
        self.fenced = self.bare = True
        self.usage = False
        self.cli("--criteria", "test", "--model", "unpriced-mock")
        self.assertEqual(self.payload()["steps"][0]["jsonl"], str(self.jsonl.relative_to(self.project)))
        self.assertEqual(self.payload()["steps"][1]["query_type"], "rerank")
        self.assertEqual(self.payload()["steps"][1]["cost_usd"], 0)
        self.assertTrue(all(body["max_tokens"] == 4096 and body["temperature"] == .1 for _, body, _ in self.requests))

    def test_empty_pool_and_shared_usage_log(self):
        usage = self.run / "shared-usage.jsonl"
        usage.write_text(json.dumps(dict(model="gpt-5.1", prompt_tokens=1000000)) + "\n")
        self.env["POWERPACKS_USAGE_LOG"] = str(usage)
        self.cli("--criteria", "first")
        expected = 3 * row_cost_usd(dict(model="gpt-5.1", prompt_tokens=100, completion_tokens=10), load_prices())
        self.assertAlmostEqual(self.payload()["steps"][-1]["cost_usd"], expected)
        self.scores = {pid: 0 for pid in self.ids}
        self.cli("--criteria", "nothing")
        self.assertEqual(self.step_rows(), [])
        count = len(self.requests)
        self.cli("--criteria", "empty")
        step = self.payload()["steps"][-1]
        self.assertEqual((step["query_type"], step["scored"], step["shown"], step["cost_usd"]), ("rerank", 0, 0, 0))
        self.assertEqual(len(self.requests), count)

    def test_zero_traits_shapes_and_matched_xml(self):
        for traits in ({"a": 0}, {"a": {"score": 0}}, {"trait_scores": {"a": 0}}, json.dumps({"a": 0})):
            self.assertTrue(_has_zero_trait_score(traits))
        for traits in (None, [], {"a": .3}, {"a": {"score": None}}, {"overall_reasoning": 0}, {"trait_scores": []}):
            self.assertFalse(_has_zero_trait_score(traits))
        profile = dict(person_id="synthetic", name="Jordan Example", base_score=.7, matched_position_indexes=[8],
                       positions=[dict(position_title=f"Engineer {n}", company_name="Example Labs") for n in range(10)])
        xml = candidate_xml(profile)
        self.assertEqual(xml.count("<work>"), 5)
        self.assertIn("Engineer 8 (past, matched)", xml)
        self.assertNotIn("Engineer 4 (past)", xml)
        self.assertEqual(cohort_summary([profile]), 'Total candidates: 1, unique matched titles: 1\n- "Engineer 8" at Example Labs (1 person)')

    def test_set_refine_hydrates_full_profiles_once_and_preserves_rows(self):
        state = json.loads(self.state.read_text())
        state["steps"].append({"id": "execute_role_search", "output": {"set_id": "s1"}})
        self.state.write_text(json.dumps(state))
        full = [json.loads(line) for line in self.profiles.read_text().splitlines()]
        for row in self.rows:
            row["matched_position_indexes"] = [1]
        self.jsonl.write_text("".join(json.dumps(row) + "\n" for row in self.rows))
        light = [dict(profile, positions=[dict(profile["positions"][0], position_index=0)], education=[], summary=None)
                 for profile in full]
        self.profiles.write_text("".join(json.dumps(profile) + "\n" for profile in light))
        responses = {profile["person_id"]: profile for profile in full}
        with patch.object(hydrate_people.powerset_api, "call", return_value={"profiles": responses}) as fetch:
            rerank(self.run, criteria="historical roles and education", use=None, model="unused", env={}, env_file=self.env_file,
                   sql="SELECT p.person_id FROM positions p JOIN education e USING (person_id) "
                       "WHERE p.position_title = 'Intern' AND p.is_matched ORDER BY p.person_id")
            fetch.assert_called_once()
            self.assertEqual(fetch.call_args.args[0], self.env_file)
            self.assertEqual(fetch.call_args.args[1], "/v2/hydrate")
            self.assertEqual(fetch.call_args.args[2], {"person_ids": self.ids})
            self.assertEqual(self.step_rows(), self.rows[:7])
            self.assertTrue(all((self.run / "people" / f"{pid}.json").is_file() for pid in self.ids))
            with patch("packs.search.primitives.search_network_pipeline.refine._judge_step") as judge:
                judge.side_effect = lambda rows, inputs, *args: (rows, "rerank", 0)
                rerank(self.run, criteria="again", use=None, model="unused", env={"OPENAI_API_KEY": "mock"})
                inputs = judge.call_args.args[1]
                self.assertEqual(len(inputs), 7)
                for profile in inputs:
                    self.assertEqual(len(profile["positions"]), 2)
                    self.assertTrue(profile["education"])
                    self.assertEqual(profile["matched_position_indexes"], [1])
                    self.assertEqual(profile["base_score"], self.rows[self.ids.index(profile["person_id"])]["final_score"])
            fetch.assert_called_once()

    def test_set_judge_checks_key_before_hydrating_and_only_fetches_shown_rows(self):
        state = json.loads(self.state.read_text())
        state["steps"].append({"id": "execute_role_search", "output": {"set_id": "s1"}})
        self.state.write_text(json.dumps(state))
        full = {profile["person_id"]: profile for profile in map(json.loads, self.profiles.read_text().splitlines())}
        before = self.snapshot()
        with patch.object(hydrate_people.powerset_api, "call") as fetch:
            with self.assertRaisesRegex(ValueError, "OPENAI_API_KEY is required"):
                rerank(self.run, criteria="test", use=None, model="unused", env={})
            fetch.assert_not_called()
            self.assertEqual(self.snapshot(), before)
        with patch.object(hydrate_people.powerset_api, "call", side_effect=lambda env, path, body:
                          {"profiles": {pid: full[pid] for pid in body["person_ids"]}}) as fetch, \
                patch("packs.search.primitives.search_network_pipeline.refine._judge_step") as judge:
            judge.side_effect = lambda rows, inputs, *args: (rows, "rerank", 0)
            rerank(self.run, criteria="test", use=None, model="unused", env={"OPENAI_API_KEY": "mock"})
            self.assertEqual(fetch.call_args.args[2], {"person_ids": self.ids[:6]})
            self.assertEqual(len(list((self.run / "people").glob("*.json"))), 6)

    def test_sql_filters_sorts_and_fails_without_the_judge(self):
        output, _ = self.cli("--criteria", "under 35", "--sql", "SELECT person_id FROM candidates WHERE inferred_age < 35")
        self.assertEqual(output["step"], {"run_id": "fixture", "id": "s2", "parent": "s1", "criteria": "under 35",
                                          "query_type": "filter", "shown": 5, "scored": 8, "cost_usd": 0})
        self.assertEqual([row["person_id"] for row in self.step_rows()], self.ids[:5])
        self.assertEqual([row["final_score"] for row in self.step_rows()], [.9, .6, .35, .7, .8])
        self.assertEqual(self.payload()["steps"][-1]["sql"], "SELECT person_id FROM candidates WHERE inferred_age < 35")
        self.assertEqual(load_search(self.root, "fixture").steps[-1].sql, "SELECT person_id FROM candidates WHERE inferred_age < 35")
        self.assertEqual(self.requests, [])
        self.cli("--criteria", "stanford first", "--sql",
                 "SELECT c.person_id FROM candidates c LEFT JOIN education e USING (person_id) "
                 "ORDER BY e.school_name ILIKE '%stanford%' DESC, c.base_score DESC")
        self.assertEqual(self.payload()["steps"][-1]["query_type"], "sort")
        self.assertEqual(self.payload()["steps"][-1]["parent"], "s2")
        self.assertEqual([row["person_id"] for row in self.step_rows()],
                         [self.ids[3], self.ids[1], self.ids[0], self.ids[4], self.ids[2]])
        self.cli("--criteria", "senior engineers", "--sql",
                 "SELECT person_id FROM positions WHERE is_current AND seniority_band = 'senior' "
                 "AND person_id IN (SELECT person_id FROM trait_scores WHERE trait_name = 'engineer' AND score >= .5)")
        self.assertEqual(self.payload()["steps"][-1]["shown"], 5)
        self.cli("--use", "s1")
        # The cloud prompt's spellings match: enums are lower-cased, all_current_titles joins every current
        # position, total_years_experience and summary are there, and a `reasoning` column rides on the row.
        self.cli("--criteria", "series B, no founders, 5+ years", "--sql",
                 "SELECT DISTINCT c.person_id, ROUND(c.total_years_experience, 1) || ' years exp' AS reasoning "
                 "FROM candidates c JOIN positions p USING (person_id) WHERE p.company_stage = 'series_b' "
                 "AND list_contains(p.company_sector_types, 'ai_ml') AND c.all_current_titles NOT ILIKE '%founder%' "
                 "AND c.total_years_experience >= 5 AND c.summary IS NOT NULL ORDER BY c.person_id")
        self.assertEqual([(row["person_id"], row["overall_reasoning"]) for row in self.step_rows()],
                         [(self.ids[2], "5.0 years exp"), (self.ids[3], "7.5 years exp")])
        self.assertEqual(self.payload()["steps"][-1]["query_type"], "filter")
        before = self.snapshot()
        for sql in ("SELECT nope FROM candidates", "SELECT count(*) FROM candidates"):
            _, proc = self.cli("--criteria", "broken", "--sql", sql, expected=1)
            self.assertIn("nope" if "nope" in sql else "person_id", json.loads(proc.stdout)["error"])
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.requests, [])

    def test_sql_narrows_fetched_results_by_location_without_llm(self):
        profiles = [json.loads(line) for line in self.profiles.read_text().splitlines()]
        for index, profile in enumerate(profiles):
            profile["location"] = "San Francisco, California" if index % 2 == 0 else "New York, New York"
        self.profiles.write_text("".join(json.dumps(profile) + "\n" for profile in profiles))
        output, _ = self.cli(
            "--criteria", "in California",
            "--sql", "SELECT person_id, location AS reasoning FROM candidates WHERE location ILIKE '%california%'",
        )
        self.assertEqual(output["step"], {"run_id": "fixture", "id": "s2", "parent": "s1", "criteria": "in California",
                                          "query_type": "filter", "shown": 4, "scored": 8, "cost_usd": 0})
        self.assertEqual([(row["person_id"], row["overall_reasoning"]) for row in self.step_rows()],
                         [(self.ids[n], "San Francisco, California") for n in (0, 2, 4, 6)])
        self.assertEqual(self.requests, [])

    def test_workspace_sql_skips_hydrate_for_persisted_fields_and_hydrates_for_missing_fields(self):
        state = json.loads(self.state.read_text())
        state["steps"].append({"id": "execute_role_search", "output": {"set_id": "s1"}})
        self.state.write_text(json.dumps(state))
        full = [json.loads(line) for line in self.profiles.read_text().splitlines()]
        # Reverse ages so sorting youngest-first visibly reorders candidates vs base_score.
        for idx, profile in enumerate(full):
            profile["inferred_age"] = 40 - idx
        light = [
            dict(profile, positions=[dict(profile["positions"][0], position_index=0)], education=[], summary=None)
            for profile in full
        ]
        self.profiles.write_text("".join(json.dumps(profile) + "\n" for profile in light))
        responses = {profile["person_id"]: profile for profile in full}

        with patch.object(hydrate_people.powerset_api, "call", return_value={"profiles": responses}) as fetch:
            output = rerank(
                self.run, criteria="youngest first", use=None, model="unused", env={}, env_file=self.env_file,
                sql="SELECT person_id, inferred_age AS reasoning FROM candidates "
                    "ORDER BY inferred_age ASC NULLS LAST, base_score DESC",
            )
            fetch.assert_not_called()
            self.assertEqual(output["step"]["query_type"], "sort")
            self.assertEqual([row["person_id"] for row in self.step_rows()], list(reversed(self.ids)))
            # Joining candidates + trait_scores also stays local without /v2/hydrate.
            rerank(
                self.run, criteria="strong engineer trait", use=None, model="unused", env={}, env_file=self.env_file,
                sql="SELECT c.person_id FROM candidates c JOIN trait_scores t USING (person_id) "
                    "WHERE t.trait_name = 'engineer' AND t.score >= 0.5 ORDER BY c.person_id",
            )
            fetch.assert_not_called()
            self.assertEqual([row["person_id"] for row in self.step_rows()], self.ids[:7])
            # Columns derived from full positions (all_current_titles) still trigger /v2/hydrate.
            rerank(self.run, criteria=None, use="s1", model="unused", env={})
            rerank(
                self.run, criteria="founders", use=None, model="unused", env={}, env_file=self.env_file,
                sql="SELECT person_id FROM candidates WHERE all_current_titles ILIKE '%founder%'",
            )
            fetch.assert_called_once()
            self.assertEqual([row["person_id"] for row in self.step_rows()], [self.ids[7]])

        # When persisted profiles/rows do not populate inferred_age at all, age SQL hydrates.
        rerank(self.run, criteria=None, use="s1", model="unused", env={})
        for cached in (self.run / "people").glob("*.json"):
            cached.unlink()
        no_age = [dict(profile, inferred_age=None, inferred_birth_year=None) for profile in light]
        self.profiles.write_text("".join(json.dumps(profile) + "\n" for profile in no_age))
        with patch.object(hydrate_people.powerset_api, "call", return_value={"profiles": responses}) as fetch:
            rerank(
                self.run, criteria="youngest hydrated", use=None, model="unused", env={}, env_file=self.env_file,
                sql="SELECT person_id FROM candidates ORDER BY inferred_age ASC NULLS LAST",
            )
            fetch.assert_called_once()
            self.assertEqual([row["person_id"] for row in self.step_rows()], list(reversed(self.ids)))

    def test_workspace_sql_hydrates_on_mixed_age_coverage_so_matching_candidate_is_not_excluded(self):
        state = json.loads(self.state.read_text())
        state["steps"].append({"id": "execute_role_search", "output": {"set_id": "s1"}})
        self.state.write_text(json.dumps(state))
        rows = self.rows[:2]
        self.jsonl.write_text("".join(json.dumps(row) + "\n" for row in rows))
        full = [
            {"person_id": self.ids[0], "name": "Older", "inferred_age": 40, "positions": [], "education": []},
            {"person_id": self.ids[1], "name": "Younger", "inferred_age": 25, "positions": [], "education": []},
        ]
        responses = {profile["person_id"]: profile for profile in full}

        for case, persisted in (
            ("missing_age_field", [full[0], dict(full[1], inferred_age=None)]),
            ("missing_persisted_profile", [full[0]]),
        ):
            with self.subTest(case=case):
                rerank(self.run, criteria=None, use="s1", model="unused", env={})
                for cached in (self.run / "people").glob("*.json"):
                    cached.unlink()
                self.profiles.write_text("".join(json.dumps(profile) + "\n" for profile in persisted))
                with patch.object(hydrate_people.powerset_api, "call", return_value={"profiles": responses}) as fetch:
                    output = rerank(
                        self.run, criteria="under 30", use=None, model="unused", env={}, env_file=self.env_file,
                        sql="SELECT person_id FROM candidates WHERE inferred_age < 30",
                    )
                    fetch.assert_called_once()
                    self.assertEqual(output["step"]["shown"], 1)
                    self.assertEqual([row["person_id"] for row in self.step_rows()], [self.ids[1]])

    def test_workspace_sql_fast_path_falls_back_to_row_when_profile_age_is_blank_or_invalid(self):
        state = json.loads(self.state.read_text())
        state["steps"].append({"id": "execute_role_search", "output": {"set_id": "s1"}})
        self.state.write_text(json.dumps(state))
        rows = [dict(self.rows[0]), dict(self.rows[1], inferred_age=25)]
        self.jsonl.write_text("".join(json.dumps(row) + "\n" for row in rows))
        for raw_profile_age in ("", "   ", "unknown"):
            with self.subTest(raw_profile_age=raw_profile_age):
                rerank(self.run, criteria=None, use="s1", model="unused", env={})
                persisted = [
                    {"person_id": self.ids[0], "name": "Older", "inferred_age": 40, "positions": [], "education": []},
                    {"person_id": self.ids[1], "name": "Younger", "inferred_age": raw_profile_age, "positions": [], "education": []},
                ]
                self.profiles.write_text("".join(json.dumps(profile) + "\n" for profile in persisted))
                with patch.object(hydrate_people.powerset_api, "call") as fetch:
                    output = rerank(
                        self.run, criteria="under 30 via row fallback", use=None, model="unused", env={}, env_file=self.env_file,
                        sql="SELECT person_id FROM candidates WHERE inferred_age < 30",
                    )
                    fetch.assert_not_called()
                    self.assertEqual(output["step"]["shown"], 1)
                    self.assertEqual([row["person_id"] for row in self.step_rows()], [self.ids[1]])

    def test_set_refine_handles_missing_hydrated_and_persisted_profiles_without_keyerror(self):
        state = json.loads(self.state.read_text())
        state["steps"].append({"id": "execute_role_search", "output": {"set_id": "s1"}})
        self.state.write_text(json.dumps(state))
        full = [json.loads(line) for line in self.profiles.read_text().splitlines()]
        for idx, profile in enumerate(full):
            profile["total_interactions"] = idx + 1
        # Omit self.ids[1] from persisted profiles.jsonl while keeping it in query_results.jsonl.
        self.rows[1]["inferred_age"] = 27
        self.rows[1]["location"] = "Austin, TX"
        self.jsonl.write_text("".join(json.dumps(row) + "\n" for row in self.rows))
        self.profiles.write_text("".join(json.dumps(profile) + "\n" for profile in full if profile["person_id"] != self.ids[1]))
        # /v2/hydrate omits both self.ids[0] (in profiles) and self.ids[1] (missing from profiles).
        partial = {profile["person_id"]: profile for profile in full[2:]}
        with patch.object(hydrate_people.powerset_api, "call", return_value={"profiles": partial}) as fetch:
            output = rerank(
                self.run, criteria="all with left join", use=None, model="unused", env={}, env_file=self.env_file,
                sql="SELECT c.person_id FROM candidates c LEFT JOIN positions p USING (person_id) "
                    "GROUP BY c.person_id, c.inferred_age ORDER BY c.inferred_age ASC NULLS LAST",
            )
            fetch.assert_called_once()
            self.assertEqual(output["step"]["shown"], len(self.ids))
            # self.ids[1] came from fallback row (age 27) -> sorted first, followed by ids[0] (30), ids[2..7] (32..37).
            self.assertEqual([row["person_id"] for row in self.step_rows()], [self.ids[1], self.ids[0], *self.ids[2:]])

    def test_table_rows_coerces_dirty_cloud_types_for_duckdb_read_json(self):
        dirty_profiles = [
            {
                "person_id": self.ids[0],
                "name": 12345,
                "location": ["San Francisco", "CA"],
                "inferred_age": "31.0",
                "inferred_birth_year": 1995.0,
                "linkedin_followers": "1,250",
                "total_interactions": "",
                "years_of_experience": "6.5",
                "tech_skills": '["Python", "Rust"]',
                "positions": [{
                    "position_index": "0",
                    "position_title": "Staff Engineer",
                    "company_name": "Acme",
                    "is_current": "true",
                    "seniority_band": "STAFF",
                    "company_headcount": "500",
                    "company_funding_total": "2500000.5",
                    "company_stage": "SERIES_B",
                    "company_sector_types": "AI_ML",
                    "company_entity_types": '["VENTURE_BACKED_STARTUP"]',
                    "investor_names": ["Sequoia", None, ""],
                    "start_date": 2021,
                    "tenure_years": "3.5",
                }],
                "education": [
                    {"school_name": "Stanford University", "start_year": "2014", "end_year": 2018.0, "graduation_year": "Expected 2018"},
                    "ignored-non-dict",
                ],
            },
            {
                "person_id": self.ids[1],
                "name": "Jordan Two",
                "inferred_age": "unknown",
                "inferred_birth_year": 999999999999,
                "linkedin_followers": True,
                "years_of_experience": float("nan"),
                "tech_skills": "Go",
                "positions": [{
                    "position_index": 0,
                    "position_title": "Engineer",
                    "company_name": "Beta",
                    "is_current": "false",
                    "company_headcount": "50-100",
                    "company_funding_total": "$10M",
                    "company_sector_types": [None, ""],
                }],
                "education": [],
            },
        ]
        self.rows = [
            {**self.rows[0], "trait_scores": json.dumps({"engineer": {"score": "0.9"}, "bad_bool": True, "bad_str": "n/a", "overall_reasoning": "skip"})},
            {**self.rows[1], "final_score": "", "trait_scores": json.dumps({"engineer": {"score": 0.4}})},
        ]
        self.jsonl.write_text("".join(json.dumps(row) + "\n" for row in self.rows))
        self.profiles.write_text("".join(json.dumps(profile) + "\n" for profile in dirty_profiles))
        output, _ = self.cli(
            "--criteria", "coerced cloud schema",
            "--sql",
            "SELECT DISTINCT c.person_id FROM candidates c "
            "JOIN positions p USING (person_id) "
            "JOIN education e USING (person_id) "
            "JOIN trait_scores t USING (person_id) "
            "WHERE c.inferred_age = 31 AND c.linkedin_followers = 1250 AND c.total_years_experience = 6.5 "
            "AND list_contains(c.tech_skills, 'Python') AND p.is_current AND p.company_headcount = 500 "
            "AND p.company_stage = 'series_b' AND list_contains(p.company_sector_types, 'ai_ml') "
            "AND list_contains(p.company_entity_types, 'venture_backed_startup') "
            "AND e.end_year = 2018 AND t.trait_name = 'engineer' AND t.score >= 0.85",
        )
        self.assertEqual(output["step"]["shown"], 1)
        self.assertEqual([row["person_id"] for row in self.step_rows()], [self.ids[0]])

    def test_cmd_rerank_catches_system_exit_and_emits_non_empty_error(self):
        from packs.search.primitives.search_network_pipeline import search_network_pipeline as pipeline

        args = pipeline.build_parser().parse_args([
            "rerank", "--run-dir", str(self.run), "--criteria", "youngest first", "--env-file", str(self.env_file),
        ])
        for exc, expected_substring in (
            (SystemExit("signed out"), "signed out"),
            (SystemExit(1), "code 1"),
            (SystemExit(), "exited"),
            (TimeoutError(), "TimeoutError"),
        ):
            with self.subTest(exc=repr(exc)), \
                    patch.object(pipeline, "rerank", side_effect=exc), \
                    patch.object(pipeline, "emit") as emit:
                self.assertEqual(pipeline.cmd_rerank(args), 1)
                payload = emit.call_args.args[0]
                self.assertEqual(payload["primitive"], "search_network_pipeline")
                self.assertEqual(payload["status"], "failed")
                self.assertTrue(payload["error"].strip())
                self.assertIn(expected_substring, payload["error"])


if __name__ == "__main__":
    unittest.main()
