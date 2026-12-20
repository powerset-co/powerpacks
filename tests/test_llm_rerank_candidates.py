"""Tests for `llm_rerank_candidates`.

Spins up a localhost stdlib HTTP server that mimics the OpenAI chat
completion endpoint, drives the primitive against it with high
concurrency, and validates:

  - all input items get a result
  - results preserve input order
  - the asyncio.Semaphore actually caps in-flight requests at the
    configured concurrency (the mock server tracks `max_in_flight`)
  - retries on 429 work
  - parse error path is graceful

No real network. No OpenAI credits spent. Safe in CI.
"""

from __future__ import annotations

import json
import hashlib
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest import mock

from packs.shared import models
from packs.search.primitives.llm_rerank_candidates import llm_rerank_candidates as reranker
from packs.shared.csv_io import CsvIO


ROOT = Path(__file__).resolve().parents[1]
RERANK_PY = (
    ROOT
    / "packs"
    / "search"
    / "primitives"
    / "llm_rerank_candidates"
    / "llm_rerank_candidates.py"
)
PERSIST_PY = (
    ROOT
    / "packs"
    / "search"
    / "primitives"
    / "persist_search_results"
    / "results_io.py"
)


# ---------------------------------------------------------------------------
# Mock OpenAI server (stdlib only)
# ---------------------------------------------------------------------------


def _make_mock_handler(state: dict[str, Any]):
    """Factory: returns a BaseHTTPRequestHandler that records concurrency."""

    class MockOpenAI(BaseHTTPRequestHandler):
        # Silence default access-log noise.
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
            return

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode()
            try:
                body = json.loads(raw)
            except json.JSONDecodeError:
                self.send_response(400)
                self.end_headers()
                return

            # Track concurrency via the shared state dict.
            with state["lock"]:
                state["in_flight"] += 1
                state["max_in_flight"] = max(state["max_in_flight"], state["in_flight"])
                state["calls"] += 1
                # Optional: error injection.
                inject_429 = state["inject_429_until"] > 0
                if inject_429:
                    state["inject_429_until"] -= 1
            try:
                if inject_429:
                    self.send_response(429)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"error":{"message":"rate limited"}}')
                    return

                # Simulate model latency so concurrency actually matters.
                time.sleep(state["latency_sec"])

                # Echo a deterministic verdict that depends on the
                # CANDIDATE JSON section of the prompt (not query/traits)
                # so tests can isolate per-item scoring.
                user_prompt = body["messages"][1]["content"]
                candidate_section = ""
                for marker in ("People to evaluate:", "Candidate (XML):", "Candidate (JSON):"):
                    idx = user_prompt.find(marker)
                    if idx >= 0:
                        candidate_section = user_prompt[idx + len(marker) :]
                        break
                # Score = 0.9 if "openai" in candidate, else 0.4
                score = 0.9 if "openai" in candidate_section.lower() else 0.4
                verdict = "include" if score >= 0.5 else "exclude"
                reason = "mock verdict"

                response = {
                    "id": "chatcmpl-mock",
                    "object": "chat.completion",
                    "created": int(time.time()),
                    "model": body.get("model", "mock"),
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": json.dumps(
                                    {"score": score, "verdict": verdict, "reason": reason}
                                ),
                            },
                            "finish_reason": "stop",
                        }
                    ],
                }
                payload = json.dumps(response).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            finally:
                with state["lock"]:
                    state["in_flight"] -= 1

    return MockOpenAI


class _MockServer:
    """Context-manager wrapping the mock OpenAI server."""

    def __init__(self, *, latency_sec: float = 0.05, inject_429_until: int = 0):
        self.state: dict[str, Any] = {
            "lock": threading.Lock(),
            "in_flight": 0,
            "max_in_flight": 0,
            "calls": 0,
            "latency_sec": latency_sec,
            "inject_429_until": inject_429_until,
        }
        # ThreadingHTTPServer is critical: each request handled in its own
        # thread so we actually observe concurrency.
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), _make_mock_handler(self.state)
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> "_MockServer":
        self.thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    @property
    def url(self) -> str:
        host, port = self.server.server_address
        return f"http://{host}:{port}"


# ---------------------------------------------------------------------------
# Primitive driver — invoke as subprocess (matches the real CLI usage)
# ---------------------------------------------------------------------------


def run_rerank(
    *,
    items: list[dict[str, Any]],
    query: str,
    traits: list[str],
    api_base: str,
    concurrency: int,
    extra_args: list[str] | None = None,
) -> tuple[int, list[dict[str, Any]], str]:
    """Run the CLI and return (exit_code, results, stderr)."""
    in_jsonl = "\n".join(json.dumps(d) for d in items)
    cmd = [
        sys.executable,
        str(RERANK_PY),
        "--in",
        "-",
        "--out",
        "-",
        "--query",
        query,
        "--api-base",
        api_base,
        "--api-key",
        "fake-key-mock",
        "--concurrency",
        str(concurrency),
        "--timeout",
        "10",
    ]
    for t in traits:
        cmd += ["--traits", t]
    if extra_args:
        cmd += extra_args
    proc = subprocess.run(
        cmd,
        input=in_jsonl,
        capture_output=True,
        text=True,
        cwd=str(ROOT),
        timeout=60,
    )
    results: list[dict[str, Any]] = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if line:
            results.append(json.loads(line))
    return proc.returncode, results, proc.stderr


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class FanOutConcurrencyTests(unittest.TestCase):
    def test_200_items_concurrency_50_all_succeed_and_semaphore_caps_in_flight(self) -> None:
        items = [
            {"id": f"p{i}", "name": f"Person {i}", "headline": "AI engineer at OpenAI"}
            for i in range(200)
        ]
        # 0.5s keeps all 50 slots busy long enough to observe the steady-state
        # peak. At 0.1s a two-core runner samples the ramp-up instead and
        # reports a lower peak.
        with _MockServer(latency_sec=0.5) as mock:
            rc, results, stderr = run_rerank(
                items=items,
                query="ai or software engineer at open ai",
                traits=["ai or software engineer", "at openai"],
                api_base=mock.url,
                concurrency=50,
            )
            self.assertEqual(rc, 0, f"non-zero exit. stderr:\n{stderr}")
            self.assertEqual(len(results), 200, f"expected 200 results, got {len(results)}")
            # All succeeded.
            self.assertEqual(sum(1 for r in results if r.get("error") is None), 200)
            # Order preserved.
            self.assertEqual([r["id"] for r in results[:5]], ["p0", "p1", "p2", "p3", "p4"])
            # Semaphore cap honored. Allow tiny slack (1) because peak is
            # measured under threading; in practice we should see exactly N.
            self.assertLessEqual(
                mock.state["max_in_flight"],
                50,
                f"semaphore breached: peak in-flight = {mock.state['max_in_flight']}",
            )
            # Concurrency was actually exercised: peak should be near the cap
            # (otherwise the test isn't proving anything).
            self.assertGreaterEqual(
                mock.state["max_in_flight"],
                25,
                f"too little parallelism observed: peak = {mock.state['max_in_flight']}",
            )
            # All inputs hit the server.
            self.assertEqual(mock.state["calls"], 200)

    def test_low_concurrency_caps_in_flight_at_5(self) -> None:
        items = [{"id": f"q{i}", "headline": "AI engineer at OpenAI"} for i in range(30)]
        with _MockServer(latency_sec=0.04) as mock:
            rc, results, stderr = run_rerank(
                items=items,
                query="x",
                traits=["t"],
                api_base=mock.url,
                concurrency=5,
            )
            self.assertEqual(rc, 0, stderr)
            self.assertEqual(len(results), 30)
            self.assertLessEqual(mock.state["max_in_flight"], 5)


class FanOutVerdictShapeTests(unittest.TestCase):
    def test_score_and_verdict_extracted_from_mock_response(self) -> None:
        items = [
            {"id": "p_match", "headline": "AI engineer at OpenAI"},      # mock returns 0.9 / include
            {"id": "p_other", "headline": "Pastry chef at a bakery"},    # mock returns 0.4 / exclude
        ]
        with _MockServer(latency_sec=0) as mock:
            rc, results, stderr = run_rerank(
                items=items,
                query="ai engineers",
                traits=["openai"],
                api_base=mock.url,
                concurrency=2,
            )
            self.assertEqual(rc, 0, stderr)
            by_id = {r["id"]: r for r in results}
            self.assertEqual(by_id["p_match"]["verdict"], "include")
            self.assertGreaterEqual(by_id["p_match"]["score"], 0.8)
            self.assertEqual(by_id["p_other"]["verdict"], "exclude")
            self.assertLess(by_id["p_other"]["score"], 0.5)
            # Each result has model + elapsed_ms set.
            for r in results:
                self.assertIn("model", r)
                self.assertIn("elapsed_ms", r)
                self.assertIsNone(r["error"])


class StateModeQueryResultsCsvTests(unittest.TestCase):
    def test_retry_uses_new_filter_frontier_instead_of_prior_rerank(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("llm_rerank_retry_frontier", RERANK_PY)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["llm_rerank_retry_frontier"] = mod
        spec.loader.exec_module(mod)  # type: ignore[union-attr]
        state = {"steps": [
            {"id": "llm_filter_candidates", "output": {"passed_candidate_ids": ["old"]}},
            {"id": "llm_rerank_candidates", "output": {"ranked_candidate_ids": ["old"]}},
            {"id": "llm_filter_candidates", "output": {"passed_candidate_ids": ["new"]}},
        ]}

        self.assertEqual(mod.state_frontier_ids(state), ["new"])

    def test_rehydrated_frontier_outranks_a_prior_rerank(self) -> None:
        # A --force rerun re-hydrates after an earlier rerank; with no filter step on
        # the Luna screen path, the fresh hydrate output is the newest frontier.
        state = {"steps": [
            {"id": "execute_role_search", "output": {"candidate_ids": ["a", "b", "c"]}},
            {"id": "hydrate_people", "output": {"profile_ids": ["a", "b"]}},
            {"id": "llm_rerank_candidates", "output": {"ranked_candidate_ids": ["a", "b"]}},
            {"id": "hydrate_people", "output": {"profile_ids": ["a", "b", "c"]}},
        ]}
        self.assertEqual(reranker.state_frontier_ids(state), ["a", "b", "c"])

    def test_completed_empty_filter_writes_empty_artifacts_without_api_key(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            profiles_path = root / "hydrate_people" / "profiles.jsonl"
            profiles_path.parent.mkdir(parents=True)
            # Include a hydrated/retrieved profile to prove an explicit empty
            # filter frontier cannot fall back and resurrect earlier candidates.
            profiles_path.write_text(json.dumps({"person_id": "rejected-person"}) + "\n")
            state = {
                "task_id": "search-network-empty",
                "query": "synthetic backend engineer query",
                "steps": [
                    {
                        "id": "execute_role_search",
                        "status": "completed",
                        "output": {"candidate_ids": ["rejected-person"]},
                    },
                    {
                        "id": "hydrate_people",
                        "status": "completed",
                        "output": {
                            "hydrated": 1,
                            "profile_ids": ["rejected-person"],
                            "profiles_path": str(profiles_path),
                        },
                    },
                    {
                        "id": "llm_filter_candidates",
                        "status": "completed",
                        "output": {
                            "candidate_count": 1,
                            "passed_candidate_ids": [],
                            "passed_count": 0,
                            "filtered_count": 1,
                        },
                    },
                ],
            }
            state_path = root / "state.json"
            state_path.write_text(json.dumps(state))
            env = dict(os.environ)
            env.pop("OPENAI_API_KEY", None)
            proc = subprocess.run(
                [
                    sys.executable,
                    str(RERANK_PY),
                    "--state",
                    str(state_path),
                    "--write-state",
                ],
                capture_output=True,
                text=True,
                cwd=str(ROOT),
                env=env,
                timeout=30,
            )

            self.assertEqual(proc.returncode, 0, proc.stderr)
            output = json.loads(proc.stdout)
            self.assertEqual(output["ranked_count"], 0)
            self.assertEqual(output["ranked_candidate_ids"], [])
            self.assertEqual(output["token_usage_estimate"]["request_count"], 0)
            self.assertIn("rerank: items=0", proc.stderr)
            csv_path = Path(output["artifacts"]["query_results_csv"])
            with csv_path.open(newline="") as handle:
                self.assertEqual(list(CsvIO.dict_reader(handle)), [])
            updated = json.loads(state_path.read_text())
            rerank = updated["steps"][-1]
            self.assertEqual(rerank["id"], "llm_rerank_candidates")
            self.assertEqual(rerank["status"], "completed")
            self.assertEqual(rerank["output"]["ranked_count"], 0)

            persist = subprocess.run(
                [sys.executable, str(PERSIST_PY), "export", "--state", str(state_path)],
                capture_output=True,
                text=True,
                cwd=str(ROOT),
                timeout=30,
            )
            self.assertEqual(persist.returncode, 0, persist.stderr)
            manifest = json.loads(persist.stdout)
            self.assertEqual(manifest["row_count"], 0)
            self.assertEqual(Path(manifest["jsonl"]).read_text(), "")
            with Path(manifest["csv"]).open(newline="") as handle:
                self.assertEqual(list(CsvIO.dict_reader(handle)), [])

    def test_empty_input_without_completed_filter_remains_an_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            state_path = Path(td) / "state.json"
            state_path.write_text(json.dumps({"task_id": "malformed-empty", "query": "x", "steps": []}))
            proc = subprocess.run(
                [sys.executable, str(RERANK_PY), "--state", str(state_path), "--write-state"],
                capture_output=True,
                text=True,
                cwd=str(ROOT),
                timeout=30,
            )

        self.assertEqual(proc.returncode, 2)
        self.assertIn("error: no input items", proc.stderr)

    def test_state_mode_writes_query_results_csv_schema_artifact(self) -> None:
        profile = {
            "person_id": "p1",
            "name": "Ada",
            "headline": "AI Engineer at OpenAI",
            "base_score": 0.42,
            "matched_position_indexes": [0],
            "vertical_sources": ["role"],
            "positions": [
                {
                    "position_title": "AI Engineer",
                    "company_name": "OpenAI",
                    "is_current": True,
                },
                {
                    "position_title": "Intern",
                    "company_name": "OtherCo",
                    "is_current": False,
                },
            ],
        }
        compact_profile = dict(profile)
        compact_profile["headline"] = "Engineer at OtherCo"
        compact_profile["positions"] = [
            {
                "position_title": "Engineer",
                "company_name": "OtherCo",
                "is_current": True,
            }
        ]
        with tempfile.TemporaryDirectory() as td, _MockServer(latency_sec=0) as mock:
            profiles_path = Path(td) / "hydrate_people" / "profiles.jsonl"
            llm_profiles_path = Path(td) / "hydrate_people" / "llm_profiles.jsonl"
            profiles_path.parent.mkdir(parents=True)
            profiles_path.write_text(json.dumps(profile) + "\n")
            llm_profiles_path.write_text(json.dumps(compact_profile) + "\n")
            state = {
                "task_id": "search-network-test",
                "conversation_id": "conv-test",
                "query": "ai engineer at openai",
                "steps": [
                    {
                        "id": "hydrate_people",
                        "output": {
                            "profile_ids": ["p1"],
                            "profiles_path": str(profiles_path),
                            "llm_profiles_path": str(llm_profiles_path),
                        },
                    }
                ],
            }
            state_path = Path(td) / "state.json"
            state_path.write_text(json.dumps(state))
            system_file = Path(td) / "reviewed-rerank-system.txt"
            system_file.write_text("reviewed rerank system prompt", encoding="utf-8")
            cmd = [
                sys.executable,
                str(RERANK_PY),
                "--state",
                str(state_path),
                "--api-base",
                mock.url,
                "--api-key",
                "fake",
                "--traits",
                "ai engineer",
                "--evaluation-query",
                "canonical applied AI role",
                "--evaluation-traits-json",
                json.dumps([{"value": "ships applied AI systems", "tier": "core"}]),
                "--system-file",
                str(system_file),
                "--write-state",
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(ROOT), timeout=30)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            output = json.loads(proc.stdout)
            artifacts = output["artifacts"]
            self.assertEqual(set(artifacts), {"query_results_csv", "system_prompt"})
            prompt_path = Path(artifacts["system_prompt"])
            self.assertTrue(prompt_path.exists())
            self.assertEqual(
                prompt_path.read_text(encoding="utf-8"),
                system_file.read_text(encoding="utf-8"),
            )
            self.assertEqual(
                hashlib.sha256(prompt_path.read_bytes()).hexdigest(),
                output["system_prompt_sha256"],
            )
            self.assertEqual(output["retrieval_query"], "ai engineer at openai")
            self.assertEqual(output["evaluation_query"], "canonical applied AI role")
            self.assertEqual(output["evaluation_traits"][0]["value"], "ships applied AI systems")
            token_usage = output["token_usage_estimate"]
            self.assertEqual(token_usage["estimator"], "tiktoken_chat_prompt")
            self.assertEqual(token_usage["request_count"], 1)
            self.assertGreater(token_usage["prompt_tokens_total"], 0)
            self.assertGreater(token_usage["prompt_tokens_per_minute"], 0)
            with Path(artifacts["query_results_csv"]).open(newline="") as handle:
                rows = list(CsvIO.dict_reader(handle))
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(
                set(row),
                {
                    "conversation_id",
                    "query",
                    "person_id",
                    "result_index",
                    "matched_position_indexes",
                    "final_score",
                    "trait_scores",
                    "overall_reasoning",
                    "pre_rerank_score",
                    "tags",
                    "vertical_sources",
                    "created_at",
                },
            )
            self.assertEqual(row["conversation_id"], "conv-test")
            self.assertEqual(row["query"], "ai engineer at openai")
            self.assertEqual(row["person_id"], "p1")
            self.assertEqual(row["result_index"], "0")
            self.assertEqual(float(row["final_score"]), 0.9)
            self.assertEqual(json.loads(row["matched_position_indexes"]), [0])
            self.assertEqual(float(row["pre_rerank_score"]), 0.42)
            self.assertEqual(json.loads(row["vertical_sources"]), ["role"])
            trait_scores = json.loads(row["trait_scores"])
            self.assertIn("ships applied AI systems", trait_scores)
            self.assertIn("score", trait_scores["ships applied AI systems"])
            self.assertIn("reason", trait_scores["ships applied AI systems"])
            updated = json.loads(state_path.read_text())
            self.assertEqual(updated["steps"][-1]["id"], "llm_rerank_candidates")
            self.assertIn("token_usage_estimate", updated["steps"][-1]["output"])


class FanOutRetryTests(unittest.TestCase):
    def test_retries_on_429_then_succeeds(self) -> None:
        # 5 items, server returns 429 for the first 5 calls then succeeds.
        items = [{"id": f"r{i}", "headline": "AI engineer at OpenAI"} for i in range(5)]
        with _MockServer(latency_sec=0, inject_429_until=5) as mock:
            rc, results, stderr = run_rerank(
                items=items,
                query="x",
                traits=["t"],
                api_base=mock.url,
                concurrency=5,
                extra_args=["--max-retries", "3"],
            )
            self.assertEqual(rc, 0, stderr)
            self.assertEqual(len(results), 5)
            # All eventually succeeded because 429s exhausted, then 200s.
            self.assertEqual(sum(1 for r in results if r.get("error") is None), 5)
            # We made more total calls than items because of retries.
            self.assertGreater(mock.state["calls"], 5)


class DryRunTests(unittest.TestCase):
    def test_dry_run_does_not_hit_the_server(self) -> None:
        items = [{"id": "p1", "headline": "AI engineer at OpenAI"}]
        with _MockServer(latency_sec=0) as mock:
            cmd = [
                sys.executable,
                str(RERANK_PY),
                "--in",
                "-",
                "--query",
                "x",
                "--traits",
                "t",
                "--dry-run",
                "--api-base",
                mock.url,
                "--api-key",
                "fake",
            ]
            proc = subprocess.run(
                cmd,
                input=json.dumps(items[0]) + "\n",
                capture_output=True,
                text=True,
                cwd=str(ROOT),
                timeout=20,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(mock.state["calls"], 0, "dry-run should not call the server")
            self.assertIn("dry-run", proc.stderr)
            self.assertIn("p1", proc.stderr)


class PromptContractTests(unittest.TestCase):
    def test_defaults_use_gpt6_luna_low(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("llm_rerank_candidates_defaults", RERANK_PY)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["llm_rerank_candidates_defaults"] = mod
        spec.loader.exec_module(mod)  # type: ignore[union-attr]

        self.assertEqual(models.SEARCH_RERANK, "gpt-6-luna")
        self.assertEqual(models.SEARCH_RERANK_EFFORT, "low")

    def test_prompt_calibrates_inference_without_domain_examples(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("llm_rerank_candidates_calibration", RERANK_PY)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["llm_rerank_candidates_calibration"] = mod
        spec.loader.exec_module(mod)  # type: ignore[union-attr]

        prompt = mod.SYSTEM_PROMPT
        self.assertIn("Treat scores as ranking confidence", prompt)
        self.assertIn("0.60-0.89", prompt)
        self.assertIn("never invent or recall private metrics from memory", prompt)
        self.assertIn("NEVER call a `(past)` role \"current\"", prompt)
        self.assertIn("NEVER mention internal rules, scoring caps, rubrics", prompt)
        for domain_example in ("venture capital", "check size", "a16z"):
            self.assertNotIn(domain_example, prompt.lower())

    def test_prompt_penalizes_over_senior_ic_query_matches(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("llm_rerank_candidates_prompt", RERANK_PY)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["llm_rerank_candidates_prompt"] = mod
        spec.loader.exec_module(mod)  # type: ignore[union-attr]

        prompt = mod.SYSTEM_PROMPT
        self.assertIn("treat it as the target hiring band", prompt)
        self.assertIn("junior, mid, senior, staff, principal", prompt)
        self.assertIn("do NOT give high scores to CTOs, VPs, Founders, Directors", prompt)
        self.assertIn("score 0.05-0.30", prompt)
        self.assertIn("Staff/Principal are distinct from \"Senior\"", prompt)
        self.assertIn("When neither the query nor `Active seniority filter` specifies seniority", prompt)
        self.assertIn("evaluate role traits", prompt)
        self.assertIn("NO recency bias and NO `<recency_weight>` cap", prompt)
        # Regression check: no contradictory unscoped recency requirement in Layer 2 or Layer 1 prompts.
        self.assertNotIn("unambiguous, current/recent standout fits", prompt)
        self.assertIn("(2) recency (for `(scope: current)` traits only", prompt)
        from packs.search.core.decisions_rerank import ORDINAL_CHOICES, RUBRIC_V2_POLICY
        self.assertNotIn("with strong recency,", RUBRIC_V2_POLICY)
        self.assertNotIn("strong recency", ORDINAL_CHOICES[-1]["description"])

    def test_shared_search_core_temporal_recency_and_seniority_helpers(self) -> None:
        from packs.search.core.decisions_rerank import (
            build_filter_prefix,
            format_seniority_bands_line,
            should_disable_recency_penalty,
            should_prune_profile_to_current,
        )
        from packs.search.core.rerank_core import build_bulk_scoring_human_prompt

        current_role = {"value": "Engineer", "temporal": "current", "meaning": "role"}
        current_co = {"value": "Works at Acme", "temporal": "current", "meaning": "company"}
        all_exp = {"value": "Industrial automation experience", "temporal": "all", "meaning": "experience"}
        past_exp = {"value": "Former CTO", "temporal": "past", "meaning": "role"}

        self.assertTrue(should_prune_profile_to_current(True, [current_role, current_co]))
        self.assertFalse(should_prune_profile_to_current(True, [current_role, all_exp]))
        self.assertFalse(should_prune_profile_to_current(True, [current_role, past_exp]))
        self.assertFalse(should_prune_profile_to_current(False, [current_role]))

        self.assertFalse(should_disable_recency_penalty([current_role, current_co], is_current_role=True))
        self.assertTrue(should_disable_recency_penalty([current_role, all_exp], is_current_role=True))
        self.assertTrue(should_disable_recency_penalty([current_role, past_exp], is_current_role=True))
        self.assertTrue(should_disable_recency_penalty([current_role], is_current_role=False))
        self.assertTrue(should_disable_recency_penalty([current_role], is_current_role=True, position_before_date="2023-01-01"))

        self.assertEqual(format_seniority_bands_line(None), "")
        self.assertEqual(format_seniority_bands_line([]), "")
        self.assertEqual(
            format_seniority_bands_line(["vice-president", "director"]),
            "Active seniority filter: vice-president, director",
        )

        filter_prefix = build_filter_prefix(
            "engineers with industrial automation experience",
            [current_role, all_exp],
            seniority_bands=["vice-president"],
        )
        self.assertIn("Active seniority filter: vice-president", filter_prefix)

        bulk_prompt = build_bulk_scoring_human_prompt(
            '1. "Engineer" (scope: current, type: role)',
            "<person id='p1'/>",
            query="engineers with industrial automation experience",
            seniority_bands=["vice-president"],
        )
        self.assertIn("Active seniority filter: vice-president", bulk_prompt)
        self.assertLess(bulk_prompt.index("Active seniority filter:"), bulk_prompt.index("People to evaluate:"))

        bulk_no_sen = build_bulk_scoring_human_prompt(
            '1. "Engineer"',
            "<person id='p1'/>",
            query="engineers",
        )
        self.assertNotIn("Active seniority filter:", bulk_no_sen)

    def test_local_rerank_prompt_includes_active_seniority_filter(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("llm_rerank_candidates_seniority", RERANK_PY)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["llm_rerank_candidates_seniority"] = mod
        spec.loader.exec_module(mod)  # type: ignore[union-attr]

        item = mod.RerankItem(
            position=0,
            payload={
                "person_id": "p1",
                "name": "Jordan Bravo",
                "positions": [{"position_title": "VP of Engineering", "company_name": "Acme", "is_current": True}],
            },
        )
        prompt_with = mod.build_user_prompt(
            "engineers with industrial automation experience",
            [{"value": "Engineer", "temporal": "current", "meaning": "role"}],
            item,
            profile_format="auto",
            seniority_bands=["vice-president"],
        )
        self.assertIn("Active seniority filter: vice-president", prompt_with)

        prompt_without = mod.build_user_prompt(
            "engineers",
            [{"value": "Engineer", "temporal": "current", "meaning": "role"}],
            item,
            profile_format="auto",
        )
        self.assertNotIn("Active seniority filter:", prompt_without)

    def test_prompt_requires_displayable_overall_and_per_trait_reasoning(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("llm_rerank_candidates_output", RERANK_PY)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["llm_rerank_candidates_output"] = mod
        spec.loader.exec_module(mod)  # type: ignore[union-attr]

        contract = mod.SYSTEM_PROMPT.split("=== REQUIRED JSON OUTPUT ===", 1)[1]
        self.assertIn('"overall_reasoning"', contract)
        self.assertIn('"trait_scores"', contract)
        self.assertIn('"reason"', contract)
        self.assertIn('"confidence"', contract)
        self.assertIn("Every trait entry must have its own reason", contract)
        self.assertIn("Do not reveal hidden chain-of-thought", contract)


class OpenAIRequestParamTests(unittest.IsolatedAsyncioTestCase):
    async def test_gpt5_models_omit_temperature(self) -> None:
        import importlib.util
        import types

        spec = importlib.util.spec_from_file_location("llm_rerank_candidates_params", RERANK_PY)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["llm_rerank_candidates_params"] = mod
        spec.loader.exec_module(mod)  # type: ignore[union-attr]

        captured = {}

        class _Completions:
            async def create(self, **kwargs):
                captured.update(kwargs)
                message = types.SimpleNamespace(content='{"score":0.5,"verdict":"include","reason":"ok"}')
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        class _Chat:
            completions = _Completions()

        class _Client:
            chat = _Chat()

        await mod.call_chat_completion(_Client(), "gpt-5.1", "system", "user", "low")
        self.assertNotIn("temperature", captured)
        self.assertEqual(captured.get("reasoning_effort"), "low")

    async def test_non_reasoning_models_use_temperature_zero(self) -> None:
        import importlib.util
        import types

        spec = importlib.util.spec_from_file_location("llm_rerank_candidates_params2", RERANK_PY)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["llm_rerank_candidates_params2"] = mod
        spec.loader.exec_module(mod)  # type: ignore[union-attr]

        captured = {}

        class _Completions:
            async def create(self, **kwargs):
                captured.update(kwargs)
                message = types.SimpleNamespace(content='{"score":0.5,"verdict":"include","reason":"ok"}')
                choice = types.SimpleNamespace(message=message)
                return types.SimpleNamespace(choices=[choice])

        class _Chat:
            completions = _Completions()

        class _Client:
            chat = _Chat()

        await mod.call_chat_completion(_Client(), "gpt-4.1-mini", "system", "user", None)
        self.assertEqual(captured.get("temperature"), 0)
        self.assertNotIn("reasoning_effort", captured)


class ParseNetworkPromptShapeTests(unittest.TestCase):
    def test_parse_uses_average_trait_scores_when_score_missing(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("llm_rerank_candidates_parse", RERANK_PY)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["llm_rerank_candidates_parse"] = mod
        spec.loader.exec_module(mod)  # type: ignore[union-attr]

        raw = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps({
                            "trait_scores": {"Financial analyst": 0.8, "FP&A": 0.6},
                            "reason": "Current FP&A analyst",
                        })
                    }
                }
            ]
        }
        score, verdict, reason, confidence, trait_scores = mod.parse_verdict(
            raw,
            [{"value": "Financial analyst"}, {"value": "FP&A"}],
        )
        self.assertAlmostEqual(score, 0.7)
        self.assertEqual(verdict, "include")
        self.assertEqual(reason, "Current FP&A analyst")
        self.assertEqual(trait_scores["Financial analyst"]["score"], 0.8)
        self.assertEqual(
            trait_scores["Financial analyst"]["reason"],
            "Current FP&A analyst",
        )

    def test_parse_accepts_list_trait_scores(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("llm_rerank_candidates_parse2", RERANK_PY)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["llm_rerank_candidates_parse2"] = mod
        spec.loader.exec_module(mod)  # type: ignore[union-attr]

        raw = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps({
                            "trait_scores": [
                                {"trait": "Financial analyst", "score": 0.5},
                                {"trait": "FP&A", "score": 0.3},
                            ]
                        })
                    }
                }
            ]
        }
        score, verdict, _reason, _confidence, trait_scores = mod.parse_verdict(
            raw,
            [{"value": "Financial analyst"}, {"value": "FP&A"}],
        )
        self.assertAlmostEqual(score, 0.4)
        self.assertEqual(verdict, "exclude")
        self.assertEqual(trait_scores["FP&A"]["score"], 0.3)

    def test_parse_preserves_distinct_per_trait_reasons_and_confidence(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("llm_rerank_candidates_parse3", RERANK_PY)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["llm_rerank_candidates_parse3"] = mod
        spec.loader.exec_module(mod)  # type: ignore[union-attr]

        raw = {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "final_score": 0.82,
                        "overall_reasoning": "Strong backend fit; leadership is less explicit.",
                        "confidence": 0.88,
                        "trait_scores": [
                            {
                                "trait": "Distributed systems",
                                "score": 0.94,
                                "reason": "Built the current streaming platform.",
                                "confidence": 0.96,
                            },
                            {
                                "trait": "Technical leadership",
                                "score": 0.68,
                                "evidence": ["Mentored two engineers", "No cross-team scope stated"],
                                "confidence": 0.71,
                            },
                        ],
                    })
                }
            }]
        }
        score, verdict, reason, confidence, trait_scores = mod.parse_verdict(
            raw,
            [{"value": "Distributed systems"}, {"value": "Technical leadership"}],
        )

        self.assertEqual(score, 0.82)
        self.assertEqual(verdict, "include")
        self.assertEqual(reason, "Strong backend fit; leadership is less explicit.")
        self.assertEqual(confidence, 0.88)
        self.assertEqual(
            trait_scores["Distributed systems"],
            {
                "score": 0.94,
                "reason": "Built the current streaming platform.",
                "confidence": 0.96,
            },
        )
        self.assertEqual(
            trait_scores["Technical leadership"]["reason"],
            "Mentored two engineers; No cross-team scope stated",
        )
        self.assertEqual(trait_scores["Technical leadership"]["confidence"], 0.71)

    def test_build_query_rows_preserves_structured_and_legacy_trait_scores(self) -> None:
        import importlib.util

        spec = importlib.util.spec_from_file_location("llm_rerank_candidates_rows", RERANK_PY)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["llm_rerank_candidates_rows"] = mod
        spec.loader.exec_module(mod)  # type: ignore[union-attr]

        structured = mod.RerankResult(
            id="p1",
            score=0.91,
            verdict="include",
            reason="Strong overall fit.",
            confidence=0.9,
            model="mock",
            elapsed_ms=1,
            input={},
            trait_scores={
                "Distributed systems": {
                    "score": 0.96,
                    "reason": "Owns a current streaming platform.",
                    "confidence": 0.94,
                }
            },
        )
        legacy = mod.RerankResult(
            id="p2",
            score=0.7,
            verdict="include",
            reason="Legacy overall reason.",
            confidence=0.6,
            model="mock",
            elapsed_ms=1,
            input={},
            trait_scores={"Distributed systems": 0.75},
        )

        rows = mod.build_query_result_rows(
            [legacy, structured],
            state={"conversation_id": "conv"},
            query="backend engineer",
            created_at="2026-08-17T00:00:00Z",
        )

        self.assertEqual(
            rows[0]["trait_scores"]["Distributed systems"]["reason"],
            "Owns a current streaming platform.",
        )
        self.assertEqual(
            rows[0]["trait_scores"]["Distributed systems"]["confidence"],
            0.94,
        )
        self.assertEqual(
            rows[1]["trait_scores"]["Distributed systems"],
            {
                "score": 0.75,
                "reason": "Legacy overall reason.",
                "confidence": 0.6,
            },
        )


if __name__ == "__main__":
    unittest.main()


class RerankEstimateTests(unittest.TestCase):
    def test_estimate_scales_by_async_waves(self):
        import importlib.util
        import sys
        spec = importlib.util.spec_from_file_location("llm_rerank_candidates_est", RERANK_PY)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["llm_rerank_candidates_est"] = mod
        spec.loader.exec_module(mod)  # type: ignore[union-attr]

        self.assertEqual(mod.estimate_rerank_seconds(0, 200), 0)
        self.assertEqual(mod.estimate_rerank_seconds(100, 200), 30)
        self.assertEqual(mod.estimate_rerank_seconds(1400, 200), 210)
        self.assertIn("small runs", mod.rerank_status_note(30))
        self.assertIn("2-3 minutes", mod.rerank_status_note(180))

    def test_dry_run_prints_estimate_and_concurrency(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "candidates.jsonl"
            path.write_text('{"id":"p1","title":"Engineer"}\n')
            proc = subprocess.run(
                [
                    sys.executable,
                    str(RERANK_PY),
                    "--in",
                    str(path),
                    "--query",
                    "engineers",
                    "--dry-run",
                    "--concurrency",
                    "25",
                ],
                text=True,
                capture_output=True,
                timeout=10,
            )

        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("rerank: dry-run items=1 concurrency=25 estimated=30s", proc.stderr)
