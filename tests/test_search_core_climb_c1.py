"""Unit & local-mock integration tests for Climb C1 shared core + local search parity."""
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from packs.search.core.decisions_rerank import (
    MAX_PREDICATE_TRAITS,
    build_filter_decision_request,
    build_filter_prefix,
    build_rerank_decision_request,
    build_rerank_prefix,
    compact_xml_for_filter,
    parse_filter_decision,
    parse_rerank_decision,
    quantize_trait_score_safe,
    render_profile_xml,
)
from packs.search.core.role_exclusion import (
    filter_candidates_layer0,
    infer_target_family,
    normalize_role_track,
    should_exclude_candidate,
)
from packs.search.primitives.llm_filter_candidates import llm_filter_candidates as lfc
from packs.search.primitives.llm_rerank_candidates import llm_rerank_candidates as lrc
from packs.search.primitives.search_network_pipeline import search_network_pipeline as snp
from packs.search.primitives.shared.openai_client import make_async_openai_client
from packs.shared import models

ROOT = Path(__file__).resolve().parents[1]
FILTER_PY = ROOT / "packs/search/primitives/llm_filter_candidates/llm_filter_candidates.py"
RERANK_PY = ROOT / "packs/search/primitives/llm_rerank_candidates/llm_rerank_candidates.py"


class RoleExclusionTests(unittest.TestCase):
    def test_normalize_role_track_handles_mixed_case_and_variants(self) -> None:
        self.assertEqual(normalize_role_track("Engineering"), "engineering")
        self.assertEqual(normalize_role_track("engineering_ic"), "engineering")
        self.assertEqual(normalize_role_track("Human Resources"), "recruiting_hr")
        self.assertEqual(normalize_role_track("people_hr"), "recruiting_hr")
        self.assertEqual(normalize_role_track("Business Dev"), "sales_gtm")
        self.assertEqual(normalize_role_track("Investing"), "investing")
        self.assertEqual(normalize_role_track("governance"), "governance")
        self.assertIsNone(normalize_role_track(None))
        self.assertIsNone(normalize_role_track(""))

    def test_infer_target_family_respects_negations_and_hybrids(self) -> None:
        self.assertEqual(infer_target_family("backend software engineers in sf"), "engineering")
        self.assertEqual(infer_target_family("technical recruiters at startups"), "recruiting_hr")
        self.assertIsNone(infer_target_family("sales engineers in nyc"))
        self.assertIsNone(infer_target_family("product engineers at stripe"))
        self.assertIsNone(infer_target_family("software engineers or product managers"))
        # Structured role_function MUST NOT override multi-role or negated queries!
        self.assertIsNone(infer_target_family("software engineers or product managers", role_function="engineer"))
        self.assertIsNone(infer_target_family("people who are not engineers"))
        self.assertIsNone(infer_target_family("people who are not engineers", role_function="engineer"))
        # Negation clauses must NEVER trigger the negated role family
        self.assertIsNone(infer_target_family("NYC startup operators and not an engineer"))
        self.assertEqual(
            infer_target_family("Staff backend engineers. Exclude current founders and managers."),
            "engineering",
        )
        # Multi-role with '/', ',', '&', or 'or' (including technical recruiters + engineers) MUST bypass Layer 0
        self.assertIsNone(infer_target_family("software engineers / product managers"))
        self.assertIsNone(infer_target_family("software engineers, product managers"))
        self.assertIsNone(infer_target_family("software engineers & designers"))
        self.assertIsNone(infer_target_family("technical recruiters or software engineers"))
        # Company/audience mentions with multiple role words MUST NOT pick the wrong family and drop real matches
        self.assertIsNone(infer_target_family("software engineers at HR tech companies"))
        self.assertIsNone(infer_target_family("engineers at founder-led startups"))
        self.assertIsNone(infer_target_family("salespeople who sell to developers"))
        # Query-vs-role_function disagreement MUST bypass Layer 0 rather than drop query matches
        self.assertIsNone(infer_target_family("product designers in sf", role_function="engineer"))
        self.assertIsNone(infer_target_family("technical recruiters", role_function="engineer"))
        self.assertEqual(infer_target_family("technical recruiters", role_function="recruiting_hr"), "recruiting_hr")

    def test_zero_false_drop_invariants(self) -> None:
        # 1. Ex-Twitter SWE who is currently a VC investor (4th position is SWE) -> KEPT when not current-only
        vc_ex_swe = [
            {"position_title": "Seed Investor", "role_track": "investing", "is_current": True},
            {"position_title": "Board Observer", "role_track": "governance", "is_current": True},
            {"position_title": "Advisor", "role_track": "governance", "is_current": True},
            {"position_title": "Software Engineer", "role_track": "Engineering", "is_current": False},
        ]
        drop_all, _ = should_exclude_candidate(vc_ex_swe, "engineering", is_current_only=False)
        self.assertFalse(drop_all)
        drop_cur, _ = should_exclude_candidate(vc_ex_swe, "engineering", is_current_only=True)
        self.assertTrue(drop_cur)

        # 2. Founder & CEO with noisy 'Marketing' role_track -> Zone 2 KEPT for engineering
        noisy_founder = [
            {"position_title": "Seed Investor", "role_track": "investing", "is_current": True},
            {"position_title": "Founder & CEO", "role_track": "Marketing", "is_current": True},
        ]
        drop_founder, _ = should_exclude_candidate(noisy_founder, "engineering", is_current_only=False)
        self.assertFalse(drop_founder)

        # 3. Software Engineer Intern -> rescued by 'engineer' rescue keyword
        swe_intern = [{"position_title": "Software Engineer Intern", "role_track": "Engineering", "is_current": False}]
        drop_intern, _ = should_exclude_candidate(swe_intern, "engineering", is_current_only=False)
        self.assertFalse(drop_intern)

        # 4. Pure career recruiter -> SWATTED for engineering
        pure_recruiter = [
            {"position_title": "Senior Technical Recruiter", "role_track": "Human Resources", "is_current": True},
            {"position_title": "Recruiting Coordinator", "role_track": "people_hr", "is_current": False},
        ]
        drop_rec, reason = should_exclude_candidate(pure_recruiter, "engineering", is_current_only=False)
        self.assertTrue(drop_rec)
        self.assertIn("layer0_excluded", reason)

        # 5. Pure career AE / PM -> SWATTED for engineering
        pure_pm = [
            {"position_title": "Senior Product Manager", "role_track": "Product", "is_current": True},
            {"position_title": "Account Executive", "role_track": "Sales", "is_current": False},
        ]
        drop_pm, _ = should_exclude_candidate(pure_pm, "engineering", is_current_only=False)
        self.assertTrue(drop_pm)

    def test_filter_candidates_layer0_respects_min_pool_size(self) -> None:
        profiles = {
            f"p{i}": {"positions": [{"position_title": "Account Executive", "role_track": "Sales", "is_current": True}]}
            for i in range(60)
        }
        # Below min_pool_size -> skipped
        kept_small, excl_small, _ = filter_candidates_layer0(
            list(profiles.keys())[:20], profiles, query="software engineers", min_pool_size=50
        )
        self.assertEqual(len(kept_small), 20)
        self.assertEqual(excl_small, {})

        # Above min_pool_size -> swatted
        kept_big, excl_big, fam = filter_candidates_layer0(
            list(profiles.keys()), profiles, query="software engineers", min_pool_size=50
        )
        self.assertEqual(fam, "engineering")
        self.assertEqual(len(kept_big), 0)
        self.assertEqual(len(excl_big), 60)


class DecisionsRerankCoreTests(unittest.TestCase):
    def test_explicit_cache_prefix_exceeds_1024_tokens_and_request_shape(self) -> None:
        prefix = build_rerank_prefix("software engineers", ["Software engineer"])
        # Roughly >1,400 tokens (~7,000+ chars); guarantees >1,024 OpenAI prompt cache minimum
        self.assertGreater(len(prefix), 5500)

        req = build_filter_decision_request(
            model=models.SEARCH_DECISIONS,
            shared_prefix=build_filter_prefix("backend engineers", ["Backend engineer"]),
            profile_text="<person><name>Ada</name></person>",
        )
        self.assertEqual(req["model"], models.SEARCH_DECISIONS)
        self.assertEqual(req["prompt_cache_options"], {"mode": "explicit"})
        self.assertEqual(req["input"][0]["content"][0]["prompt_cache_breakpoint"], {"mode": "explicit"})
        self.assertEqual(len(req["questions"]), 1)

        traits = [f"Trait {i}" for i in range(15)]
        r_req = build_rerank_decision_request(
            model=models.SEARCH_DECISIONS,
            shared_prefix=prefix,
            profile_xml="<person><name>Ada</name></person>",
            traits=traits,
        )
        # 1 ordinal + capped MAX_PREDICATE_TRAITS predicates
        self.assertEqual(len(r_req["questions"]), 1 + MAX_PREDICATE_TRAITS)
        self.assertEqual(r_req["questions"][0]["type"], "choice")
        self.assertEqual(r_req["questions"][1]["type"], "predicate")

    def test_parse_filter_and_rerank_decisions_math_and_refusal(self) -> None:
        # Filter refusal -> fail-open (p_pass=1.0)
        f_ref = parse_filter_decision({"answers": [{"name": "fit", "type": "refusal"}]})
        self.assertTrue(f_ref.refused)
        self.assertEqual(f_ref.p_pass, 1.0)

        # Rerank blend_70_30 exact math
        resp = {
            "answers": [
                {
                    "name": "fit",
                    "type": "choice",
                    "choice": "4",
                    "probabilities": [
                        {"value": "1", "probability": 0.0},
                        {"value": "2", "probability": 0.0},
                        {"value": "3", "probability": 0.2},
                        {"value": "4", "probability": 0.6},
                        {"value": "5", "probability": 0.2},
                    ],
                },
                {"name": "t_0", "type": "predicate", "probability": 0.9},
                {"name": "t_1", "type": "predicate", "probability": 0.7},
            ]
        }
        # exp_ord = 4.0 -> norm_ord = 0.75; mean_trait = 0.80 -> 0.70*0.75 + 0.30*0.80 = 0.765
        dec = parse_rerank_decision(resp, ["Backend engineer", "Distributed systems"])
        self.assertFalse(dec.refused)
        self.assertAlmostEqual(dec.expected_ordinal, 4.0, places=4)
        self.assertAlmostEqual(dec.norm_ordinal, 0.75, places=4)
        self.assertAlmostEqual(dec.final_score, 0.765, places=4)
        self.assertAlmostEqual(dec.trait_scores["Backend engineer"]["score"], 0.9, places=4)
        self.assertAlmostEqual(dec.trait_scores["Distributed systems"]["score"], 0.7, places=4)

    def test_quantize_trait_score_safe_prevents_bad_trait_cliff(self) -> None:
        self.assertEqual(quantize_trait_score_safe(0.0), 0.0)
        self.assertEqual(quantize_trait_score_safe(-0.1), 0.0)
        # Positive micro-scores MUST NOT collapse to 0.00 (even through parse_rerank_decision)!
        self.assertEqual(quantize_trait_score_safe(0.001), 0.05)
        self.assertEqual(quantize_trait_score_safe(0.024), 0.05)
        self.assertEqual(quantize_trait_score_safe(0.05), 0.05)
        self.assertEqual(quantize_trait_score_safe(0.52), 0.5)
        self.assertEqual(quantize_trait_score_safe(0.98), 1.0)

        tiny_resp = {
            "answers": [
                {
                    "name": "fit",
                    "type": "choice",
                    "choice": "1",
                    "probabilities": [
                        {"value": "1", "probability": 0.99},
                        {"value": "2", "probability": 0.01},
                        {"value": "3", "probability": 0.0},
                        {"value": "4", "probability": 0.0},
                        {"value": "5", "probability": 0.0},
                    ],
                },
                {"name": "t_0", "type": "predicate", "probability": 0.00001},
            ]
        }
        tiny_dec = parse_rerank_decision(tiny_resp, ["Distributed systems"])
        self.assertGreater(tiny_dec.trait_scores["Distributed systems"]["score"], 0.0)
        self.assertEqual(quantize_trait_score_safe(tiny_dec.trait_scores["Distributed systems"]["score"]), 0.05)

    def test_render_profile_xml_and_compact_xml(self) -> None:
        profile = {
            "person_id": "p1",
            "name": "Ada Lovelace",
            "location": "San Francisco, CA",
            "headline": "Staff Backend Engineer at Stripe",
            "summary": "Organizes climate policy meetups and distributed systems reading groups.",
            "inferred_age": 31,
            "years_of_experience": 9.5,
            "x_twitter_handle": "@adalovelace",
            "x_twitter_followers": 50000,
            "linkedin_followers": 12000,
            "total_interactions": 14,
            "matched_position_indexes": [0],
            "positions": [
                {
                    "position_title": "Staff Software Engineer",
                    "company_name": "Stripe",
                    "is_current": True,
                    "start_date": "2022-01-01",
                    "role_track": "engineering",
                    "investor_names": ["Sequoia Capital"],
                    "dense_text": "Architected high-throughput distributed payments ledgers.",
                }
            ],
            "education": [{"school_name": "Stanford University", "degree": "BS", "field_of_study": "CS", "end_year": 2016}],
        }
        xml = render_profile_xml(profile)
        self.assertIn("<recency_weight>1.00</recency_weight>", xml)
        self.assertIn("<company_investors>Sequoia Capital</company_investors>", xml)
        self.assertIn("<inferred_age>31</inferred_age>", xml)
        self.assertIn("<years_of_experience>9.5</years_of_experience>", xml)
        self.assertIn("<x_twitter_followers>50,000</x_twitter_followers>", xml)
        self.assertIn("<linkedin_followers>12,000</linkedin_followers>", xml)
        self.assertIn("<messages>14</messages>", xml)
        compact = compact_xml_for_filter(xml)
        self.assertIn("<today>", compact)
        self.assertIn("<summary>Organizes climate policy meetups", compact)
        self.assertIn("<x_twitter_followers>50,000</x_twitter_followers>", compact)
        self.assertIn("<title>Staff Software Engineer (current, matched)</title>", compact)
        self.assertIn("<company_investors>Sequoia Capital</company_investors>", compact)


class LocalParityMockTests(unittest.TestCase):
    def test_filter_state_traits_list_and_chat_trait_lines(self) -> None:
        state_with_filters = {
            "query": "backend engineers in sf",
            "steps": [
                {
                    "id": "expand_search_request",
                    "output": {
                        "traits": [
                            {"value": "Backend software engineer", "temporal": "current", "meaning": "role"},
                            {"value": "San Francisco Bay Area", "temporal": "current", "meaning": "location"},
                        ],
                        "role_search_filters": {"role_semantic_query": "backend engineer", "cities": ["San Francisco"]},
                    },
                }
            ],
        }
        # Decisions path reads structured expand.traits
        structured = lfc.state_traits_list(state_with_filters)
        self.assertEqual([t["value"] for t in structured], ["Backend software engineer", "San Francisco Bay Area"])
        # Legacy chat trait_lines preserves role_semantic_query when filters exist, falls back to expand.traits otherwise
        self.assertIn("Role search: backend engineer", lfc.trait_lines(state_with_filters))
        state_traits_only = {
            "query": "backend engineers",
            "steps": [{"id": "expand_search_request", "output": {"traits": [{"value": "Backend engineer"}]}}],
        }
        self.assertIn("Backend engineer", lfc.trait_lines(state_traits_only))

    def test_rerank_build_user_prompt_defaults_json_and_supports_xml_recency(self) -> None:
        item = lrc.RerankItem(
            position=0,
            payload={
                "person_id": "p1",
                "name": "Ada",
                "positions": [
                    {
                        "position_title": "Backend Engineer",
                        "company_name": "Google",
                        "start_date": "2010-01-01",
                        "end_date": "2012-01-01",
                        "is_current": False,
                    }
                ],
            },
        )
        # Default chat mode stays JSON (zero unbenchmarked drift)
        default_prompt = lrc.build_user_prompt(
            "backend engineers",
            [{"value": "Backend engineer", "temporal": "all", "meaning": "role"}],
            item,
        )
        self.assertIn("Candidate (JSON):", default_prompt)
        # Explicit XML format (used by Layer 3 explain) respects disable_recency_penalty
        xml_recency_on = lrc.build_user_prompt(
            "backend engineers",
            [{"value": "Backend engineer", "temporal": "all", "meaning": "role"}],
            item,
            profile_format="xml",
            disable_recency_penalty=False,
        )
        xml_recency_off = lrc.build_user_prompt(
            "backend engineers",
            [{"value": "Backend engineer", "temporal": "all", "meaning": "role"}],
            item,
            profile_format="xml",
            disable_recency_penalty=True,
        )
        self.assertIn('Search query: "backend engineers"', xml_recency_on)
        self.assertIn("People to evaluate:", xml_recency_on)
        self.assertIn("<recency_weight>0.20</recency_weight>", xml_recency_on)
        self.assertIn("<recency_weight>1.00</recency_weight>", xml_recency_off)

    def test_c2_jd_isolation_and_pipeline_mode_wiring(self) -> None:
        jd_state = {"query": "engineers", "jd_file": "/tmp/jd.txt", "steps": []}
        self.assertTrue(lfc.is_jd_state(jd_state))
        args = argparse.Namespace(mode="auto", model=models.SEARCH_FILTER, system_file=None)
        self.assertEqual(lfc.resolve_filter_mode(args, jd_state), "chat")
        self.assertEqual(lfc.resolve_filter_mode(args, {"query": "engineers", "steps": []}), "decisions")

        # Pipeline wiring: regular local filter -> decisions; JD filter -> chat; custom filter prompt -> chat.
        reg_args = argparse.Namespace(
            jd_file=None,
            filter_system_file=None,
            filter_model=models.SEARCH_FILTER,
        )
        jd_args = argparse.Namespace(
            jd_file="/tmp/jd.txt",
            filter_system_file=None,
            filter_model=models.SEARCH_FILTER,
        )
        custom_prompt_args = argparse.Namespace(
            jd_file=None,
            filter_system_file="/tmp/custom.txt",
            filter_model=models.SEARCH_FILTER,
        )
        self.assertEqual(snp._filter_mode_args(reg_args), ["--mode", "decisions"])
        self.assertEqual(snp._filter_mode_args(jd_args), ["--mode", "chat"])
        self.assertEqual(snp._filter_mode_args(custom_prompt_args), ["--mode", "chat"])

        # Layer 2 rerank mode: jd for --jd-file, chat (generative gpt-6-luna) for regular search even when model==SEARCH_DECISIONS.
        self.assertEqual(lrc.resolve_rerank_mode(argparse.Namespace(jd_file="/tmp/jd.txt")), "jd")
        self.assertEqual(lrc.resolve_rerank_mode(argparse.Namespace(jd_file=None, model=models.SEARCH_RERANK)), "chat")

    def test_http2_client_constructs_and_empty_candidates_short_circuit(self) -> None:
        async def _check() -> None:
            client = make_async_openai_client("synthetic-key", timeout=5, max_retries=0, http2=True, max_connections=16)
            try:
                self.assertIsNotNone(client)
            finally:
                await client.close()

            args = argparse.Namespace(api_key=None, api_base=None, timeout=5, model=models.SEARCH_DECISIONS, on_error="pass_all")
            rows, scores, usage = await lfc.score_decisions(
                candidate_ids=[],
                profiles={},
                compact_profiles=False,
                query="engineers",
                traits=[],
                shared_prefix="prefix",
                args=args,
                worker_count=1,
            )
            self.assertEqual((rows, scores, usage["errors"]), ([], {}, 0))

        asyncio.run(_check())

    def test_decisions_filter_fail_open_loses_max_keep_to_real_passes(self) -> None:
        class MockPartialError(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode())
                prof = body["input"][0]["content"][1]["text"]
                if "ErrPerson" in prof:
                    self.send_response(500)
                    self.end_headers()
                    return
                payload = json.dumps({
                    "answers": [
                        {
                            "name": "fit",
                            "type": "choice",
                            "choice": "4",
                            "probabilities": [
                                {"value": "1", "probability": 0.0}, {"value": "2", "probability": 0.1},
                                {"value": "3", "probability": 0.2}, {"value": "4", "probability": 0.5},
                                {"value": "5", "probability": 0.2},
                            ],
                        }
                    ],
                    "usage": {"input_tokens": 1800, "input_tokens_details": {"cached_tokens": 1500}},
                }).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        server = ThreadingHTTPServer(("127.0.0.1", 0), MockPartialError)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            with tempfile.TemporaryDirectory() as td:
                profiles_path = Path(td) / "profiles.jsonl"
                profiles = [
                    {"person_id": "p_err", "name": "ErrPerson", "positions": [{"position_title": "Engineer"}], "education": []},
                    {"person_id": "p_real", "name": "RealPerson", "positions": [{"position_title": "Engineer"}], "education": []},
                ]
                profiles_path.write_text("\n".join(json.dumps(p) for p in profiles) + "\n")
                state = {
                    "task_id": "c1-max-keep-test",
                    "query": "software engineers",
                    "steps": [
                        {"id": "hydrate_people", "output": {"profile_ids": ["p_err", "p_real"], "profiles_path": str(profiles_path)}},
                    ],
                }
                state_path = Path(td) / "state.json"
                state_path.write_text(json.dumps(state))
                proc = subprocess.run(
                    [
                        sys.executable, str(FILTER_PY),
                        "--state", str(state_path),
                        "--mode", "decisions",
                        "--max-keep", "1",
                        "--api-base", url,
                        "--api-key", "fake",
                        "--write-state",
                    ],
                    cwd=str(ROOT), capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(proc.returncode, 0, proc.stderr)
                out = json.loads(proc.stdout)
                # Real scored pass (score=0.9) MUST beat fail-open error (score=1.0, is_fallback=True)!
                self.assertEqual(out["passed_candidate_ids"], ["p_real"])
                self.assertEqual(out["filtered_candidate_ids"], ["p_err"])
                # Overflow row gets score=0.0 so it never counts as "good", and passed_filter_scores excludes fallbacks!
                self.assertEqual(out["filtered_results"]["p_err"]["score"], 0.0)
                self.assertIn("p_real", out["passed_filter_scores"])
                self.assertNotIn("p_err", out["passed_filter_scores"])
                self.assertAlmostEqual(out["passed_filter_scores"]["p_real"], 0.7, places=2)
                # Saved system prompt artifact must be the actual Decisions prefix, not chat SYSTEM_PROMPT
                saved_prompt = Path(out["artifacts"]["system_prompt"]).read_text(encoding="utf-8")
                self.assertIn("REGULAR SEARCH EVALUATION POLICY", saved_prompt)
        finally:
            server.shutdown()
            server.server_close()

    def test_decisions_filter_and_generative_gpt6_luna_rerank_with_tiebreak(self) -> None:
        stats: dict[str, Any] = {"decisions_calls": 0, "chat_calls": 0, "lock": threading.Lock()}

        class MockDecisionsAndChat(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode())
                if self.path.endswith("/decisions"):
                    with stats["lock"]:
                        stats["decisions_calls"] += 1
                    prof = body["input"][0]["content"][1]["text"]
                    if "Ada" in prof:
                        # Strongest Layer 1 ordinal (E=4.6 -> norm=0.90)
                        probs = [
                            {"value": "1", "probability": 0.0}, {"value": "2", "probability": 0.0},
                            {"value": "3", "probability": 0.0}, {"value": "4", "probability": 0.4},
                            {"value": "5", "probability": 0.6},
                        ]
                        choice = "5"
                    elif "Cara" in prof:
                        # Moderate Layer 1 ordinal (E=3.4 -> norm=0.60), still passes filter
                        probs = [
                            {"value": "1", "probability": 0.0}, {"value": "2", "probability": 0.1},
                            {"value": "3", "probability": 0.4}, {"value": "4", "probability": 0.5},
                            {"value": "5", "probability": 0.0},
                        ]
                        choice = "4"
                    else:
                        probs = [
                            {"value": "1", "probability": 0.5}, {"value": "2", "probability": 0.4},
                            {"value": "3", "probability": 0.1}, {"value": "4", "probability": 0.0},
                            {"value": "5", "probability": 0.0},
                        ]
                        choice = "1"
                    payload = json.dumps({
                        "answers": [{"name": "fit", "type": "choice", "choice": choice, "probabilities": probs}],
                        "usage": {"input_tokens": 1800, "input_tokens_details": {"cached_tokens": 1500}},
                    }).encode()
                else:
                    with stats["lock"]:
                        stats["chat_calls"] += 1
                    msg = body["messages"][1]["content"]
                    # Both Ada and Cara land in the exact same 90% (0.90) display band,
                    # with Cara getting slightly higher raw hundredths (0.92 vs 0.89),
                    # proving Layer 1 ordinal (Ada 0.90 > Cara 0.60) breaks ties inside the 90% band!
                    is_ada = "Ada" in msg
                    content = {
                        "score": 0.89 if is_ada else 0.92,
                        "verdict": "include",
                        "overall_reasoning": "Strong Google backend distributed systems background.",
                        "trait_scores": {
                            "Backend engineer": {"score": 0.89 if is_ada else 0.92, "reason": "Staff Backend Engineer at Google"}
                        },
                    }
                    payload = json.dumps({
                        "id": "chatcmpl-rerank",
                        "object": "chat.completion",
                        "created": 0,
                        "model": body.get("model", "mock"),
                        "choices": [{"index": 0, "message": {"role": "assistant", "content": json.dumps(content)}, "finish_reason": "stop"}],
                    }).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        server = ThreadingHTTPServer(("127.0.0.1", 0), MockDecisionsAndChat)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}"
            with tempfile.TemporaryDirectory() as td:
                profiles_path = Path(td) / "profiles.jsonl"
                profiles = [
                    {
                        "person_id": "p_cara",
                        "name": "Cara",
                        "positions": [{"position_title": "Backend Engineer", "company_name": "Google", "is_current": True}],
                        "education": [],
                    },
                    {
                        "person_id": "p_ada",
                        "name": "Ada",
                        "positions": [{"position_title": "Staff Backend Engineer", "company_name": "Google", "is_current": True}],
                        "education": [],
                    },
                    {
                        "person_id": "p_weak",
                        "name": "Bob",
                        "positions": [{"position_title": "Office Manager", "company_name": "Acme", "is_current": True}],
                        "education": [],
                    },
                ]
                profiles_path.write_text("\n".join(json.dumps(p) for p in profiles) + "\n")
                state = {
                    "task_id": "opt2-local-test",
                    "query": "backend engineers at google",
                    "steps": [
                        {
                            "id": "expand_search_request",
                            "output": {
                                "traits": [{"value": "Backend engineer", "temporal": "current", "meaning": "role"}],
                                "role_search_filters": {"is_current_role": True},
                            },
                        },
                        {
                            "id": "hydrate_people",
                            "output": {"profile_ids": ["p_cara", "p_ada", "p_weak"], "profiles_path": str(profiles_path)},
                        },
                    ],
                }
                state_path = Path(td) / "state.json"
                state_path.write_text(json.dumps(state))

                # 1. Layer 1 Decisions filter
                f_proc = subprocess.run(
                    [
                        sys.executable, str(FILTER_PY),
                        "--state", str(state_path),
                        "--mode", "decisions",
                        "--api-base", url,
                        "--api-key", "fake",
                        "--write-state",
                    ],
                    cwd=str(ROOT), capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(f_proc.returncode, 0, f_proc.stderr)
                f_out = json.loads(f_proc.stdout)
                self.assertEqual(f_out["filter_mode"], "decisions")
                self.assertEqual(f_out["model"], models.SEARCH_DECISIONS)
                self.assertEqual(set(f_out["passed_candidate_ids"]), {"p_ada", "p_cara"})
                self.assertEqual(f_out["filtered_candidate_ids"], ["p_weak"])
                self.assertGreater(f_out["passed_filter_scores"]["p_ada"], f_out["passed_filter_scores"]["p_cara"])

                # 2. Layer 2 generative gpt-6-luna low rerank (single pass, shared tie-break, 5% quantization)
                r_proc = subprocess.run(
                    [
                        sys.executable, str(RERANK_PY),
                        "--state", str(state_path),
                        "--api-base", url,
                        "--api-key", "fake",
                        "--write-state",
                    ],
                    cwd=str(ROOT), capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(r_proc.returncode, 0, r_proc.stderr)
                r_out = json.loads(r_proc.stdout)
                self.assertEqual(r_out["rerank_mode"], "chat")
                self.assertEqual(r_out["model"], models.SEARCH_RERANK)
                self.assertEqual(r_out["reasoning_effort"], models.SEARCH_RERANK_EFFORT)
                # Both quantized to 0.90; Layer 1 ordinal puts p_ada (#0) ahead of p_cara (#1)!
                self.assertEqual(r_out["ranked_candidate_ids"], ["p_ada", "p_cara"])
                self.assertEqual(r_out["errors"], 0)
                self.assertEqual(stats["chat_calls"], 2)
                saved_r_prompt = Path(r_out["artifacts"]["system_prompt"]).read_text(encoding="utf-8")
                self.assertIn("EXPLANATION QUALITY RULES", saved_r_prompt)
                self.assertIn('"final_score"', saved_r_prompt)
                self.assertIn('"trait_name"', saved_r_prompt)
        finally:
            server.shutdown()
            server.server_close()

    def test_rerank_core_tiebreak_and_score_normalization(self) -> None:
        from packs.search.core.decisions_rerank import DEFAULT_FILTER_MAX_KEEP
        from packs.search.core.rerank_core import (
            build_bulk_scoring_human_prompt,
            normalize_rerank_score,
            sort_rerank_items,
        )

        self.assertEqual(DEFAULT_FILTER_MAX_KEEP, 800)
        # Scores slightly above 1.0 (e.g. unclipped 0.95 + 0.10 = 1.05) MUST clamp to 1.0, not / 100!
        self.assertEqual(normalize_rerank_score(1.01), 1.0)
        self.assertEqual(normalize_rerank_score(1.05), 1.0)
        self.assertEqual(normalize_rerank_score(1.10), 1.0)
        self.assertEqual(normalize_rerank_score(1.50), 1.0)
        self.assertEqual(normalize_rerank_score(1.99), 1.0)
        # Percentage-scale scores [2, 100] rescale by / 100; > 100 clamps to 1.0
        self.assertEqual(normalize_rerank_score(5.0), 0.05)
        self.assertEqual(normalize_rerank_score(85.0), 0.85)
        self.assertEqual(normalize_rerank_score(95.0), 0.95)
        self.assertEqual(normalize_rerank_score(100.0), 1.0)
        self.assertEqual(normalize_rerank_score(101.0), 1.0)
        self.assertEqual(normalize_rerank_score(0.87), 0.87)
        self.assertEqual(normalize_rerank_score(float("nan"), default=0.5), 0.5)
        self.assertEqual(normalize_rerank_score(-2.0), 0.0)

        msg = build_bulk_scoring_human_prompt(
            '1. "SWE" (scope: current, type: role)',
            "<person id='p1'/>",
            query="software engineers in SF",
        )
        self.assertIn('Search query: "software engineers in SF"', msg)
        self.assertLess(msg.index('Search query:'), msg.index("<person id='p1'/>"))

        # Tie-break order: 5% quantized DESC -> Layer 1 ordinal DESC -> raw DESC -> original DESC -> person_id ASC
        items = [
            {"id": "p_z", "score": 0.92, "orig": 0.9},   # 0.90 band, missing L1 (-1.0)
            {"id": "p_b", "score": 0.89, "orig": 0.2},   # 0.90 band, L1=0.80
            {"id": "p_a", "score": 0.88, "orig": 0.1},   # 0.90 band, L1=0.80 -> loses to p_b on raw 0.89 > 0.88
            {"id": "p_top", "score": 0.93, "orig": 0.1}, # 0.95 band -> always #1 regardless of L1!
            {"id": "p_c", "score": 0.90, "orig": 0.5},   # 0.90 band, L1=0.95 -> #1 inside 0.90 band!
            {"id": "p_y", "score": 0.92, "orig": 0.9},   # 0.90 band, missing L1, exact tie w/ p_z -> p_y < p_z ASC!
        ]
        ordered = sort_rerank_items(
            items,
            get_final_score=lambda x: x["score"],
            get_person_id=lambda x: x["id"],
            get_original_score=lambda x: x["orig"],
            layer1_scores={"p_b": 0.80, "p_a": 0.80, "p_c": 0.95},
        )
        self.assertEqual([x["id"] for x in ordered], ["p_top", "p_c", "p_b", "p_a", "p_y", "p_z"])

    def test_rerank_http500_retry_retry_after_fallback_and_warmup_cache_key(self) -> None:
        import asyncio
        import httpx
        from unittest.mock import AsyncMock, patch
        from openai import InternalServerError

        ok_resp = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {"final_score": 0.89, "overall_reasoning": "Strong backend fit."}
                        )
                    }
                }
            ]
        }
        err_500 = InternalServerError(
            "temporary",
            response=httpx.Response(
                500,
                headers={"Retry-After": "0.01"},
                request=httpx.Request("POST", "https://example.invalid/v1/chat/completions"),
            ),
            body=None,
        )

        async def _run() -> None:
            # 1. Transient HTTP 500 retries (honoring Retry-After) and succeeds on attempt 2.
            sleeps: list[float] = []

            async def _fake_sleep(delay: float) -> None:
                sleeps.append(delay)

            with (
                patch.object(lrc, "call_chat_completion", new=AsyncMock(side_effect=[err_500, ok_resp])) as call_mock,
                patch.object(lrc.asyncio, "sleep", side_effect=_fake_sleep),
            ):
                res = await lrc.rerank_one(
                    lrc.RerankItem(0, {"id": "p1"}),
                    query="engineer",
                    traits=[],
                    client=AsyncMock(),
                    model="gpt-6-luna",
                    reasoning_effort="low",
                    system_prompt=lrc.SYSTEM_PROMPT,
                    semaphore=asyncio.Semaphore(1),
                    max_retries=3,
                    include_prompt=False,
                )
            self.assertIsNone(res.error)
            self.assertEqual(res.score, 0.89)
            self.assertEqual(call_mock.await_count, 2)
            self.assertEqual(sleeps, [0.01])

            # 2. Exhausted HTTP 500 falls back to neutral 0.5 (not silent zero) with visible error.
            with (
                patch.object(lrc, "call_chat_completion", new=AsyncMock(side_effect=err_500)),
                patch.object(lrc.asyncio, "sleep", new=AsyncMock()),
            ):
                failed = await lrc.rerank_one(
                    lrc.RerankItem(0, {"id": "p_err"}),
                    query="engineer",
                    traits=[],
                    client=AsyncMock(),
                    model="gpt-6-luna",
                    reasoning_effort="low",
                    system_prompt=lrc.SYSTEM_PROMPT,
                    semaphore=asyncio.Semaphore(1),
                    max_retries=1,
                    include_prompt=False,
                )
            self.assertIsNotNone(failed.error)
            self.assertEqual(failed.score, 0.5)
            self.assertIn("Error during scoring:", failed.reason)

            # 3. Pools > 10 warm up candidate 0 serially before fanout and forward one prompt_cache_key.
            events: list[tuple[str, str, str | None]] = []

            async def _fake_call(client, model, system_prompt, user_prompt, reasoning_effort, *, prompt_cache_key=None):
                pid = "unknown"
                for line in user_prompt.splitlines():
                    if '"id":' in line:
                        pid = line.split('"id":')[1].strip().strip('", ')
                        break
                events.append(("start", pid, prompt_cache_key))
                await asyncio.sleep(0)
                events.append(("end", pid, prompt_cache_key))
                return ok_resp

            fake_client = AsyncMock()
            items = [lrc.RerankItem(i, {"id": f"p{i}"}) for i in range(12)]
            with (
                patch.object(lrc, "make_async_openai_client", return_value=fake_client),
                patch.object(lrc, "call_chat_completion", side_effect=_fake_call),
            ):
                out = await lrc.rerank_all(
                    items,
                    query="backend engineers",
                    traits=[{"value": "Backend engineer", "temporal": "all", "meaning": "role"}],
                    api_base=None,
                    api_key="fake",
                    model="gpt-6-luna",
                    reasoning_effort="low",
                    system_prompt=lrc.SYSTEM_PROMPT,
                    concurrency=6,
                    timeout=5,
                    max_retries=1,
                    include_prompt=False,
                )
            self.assertEqual(len(out), 12)
            self.assertEqual(events[0][:2], ("start", "p0"))
            self.assertEqual(events[1][:2], ("end", "p0"))
            keys = {ev[2] for ev in events}
            self.assertEqual(len(keys), 1)
            only_key = next(iter(keys))
            self.assertTrue(only_key and only_key.startswith("rerank_"))
            fake_client.close.assert_awaited_once()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
