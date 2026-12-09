"""Unit & local-mock integration tests for Climb C1 shared core + local search parity."""
from __future__ import annotations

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
            "inferred_age": 31,
            "years_of_experience": 9.5,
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
        compact = compact_xml_for_filter(xml)
        self.assertIn("<title>Staff Software Engineer (current, matched)</title>", compact)
        self.assertIn("<company_investors>Sequoia Capital</company_investors>", compact)


class LocalParityMockTests(unittest.TestCase):
    def test_filter_trait_lines_reads_expand_traits(self) -> None:
        state = {
            "query": "backend engineers in sf",
            "steps": [
                {
                    "id": "expand_search_request",
                    "output": {
                        "traits": [
                            {"value": "Backend software engineer", "temporal": "current", "meaning": "role"},
                            {"value": "San Francisco Bay Area", "temporal": "current", "meaning": "location"},
                        ],
                        "role_search_filters": {"cities": ["San Francisco"]},
                    },
                }
            ],
        }
        rendered = lfc.trait_lines(state)
        self.assertIn("Backend software engineer", rendered)
        self.assertIn("San Francisco Bay Area", rendered)

    def test_rerank_build_user_prompt_renders_xml_for_hydrated_profiles(self) -> None:
        item = lrc.RerankItem(
            position=0,
            payload={
                "person_id": "p1",
                "name": "Ada",
                "positions": [{"position_title": "Backend Engineer", "company_name": "Google", "is_current": True}],
            },
        )
        prompt = lrc.build_user_prompt(
            "backend engineers",
            [{"value": "Backend engineer", "temporal": "current", "meaning": "role"}],
            item,
        )
        self.assertIn("Candidate (XML):", prompt)
        self.assertIn("<recency_weight>1.00</recency_weight>", prompt)

    def test_decisions_filter_and_rerank_with_top_k_explain(self) -> None:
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
                    strong = "Google" in prof
                    probs = (
                        [{"value": "1", "probability": 0.0}, {"value": "2", "probability": 0.0},
                         {"value": "3", "probability": 0.1}, {"value": "4", "probability": 0.4},
                         {"value": "5", "probability": 0.5}]
                        if strong
                        else [{"value": "1", "probability": 0.5}, {"value": "2", "probability": 0.4},
                              {"value": "3", "probability": 0.1}, {"value": "4", "probability": 0.0},
                              {"value": "5", "probability": 0.0}]
                    )
                    answers: list[dict[str, Any]] = [
                        {"name": "fit", "type": "choice", "choice": "5" if strong else "1", "probabilities": probs}
                    ]
                    for q in body.get("questions", [])[1:]:
                        answers.append({"name": q["name"], "type": "predicate", "probability": 0.92 if strong else 0.12})
                    payload = json.dumps({
                        "answers": answers,
                        "usage": {"input_tokens": 1800, "input_tokens_details": {"cached_tokens": 1500}},
                    }).encode()
                else:
                    with stats["lock"]:
                        stats["chat_calls"] += 1
                    content = {
                        "score": 0.95,
                        "verdict": "include",
                        "overall_reasoning": "Strong Google backend distributed systems background.",
                        "trait_scores": {
                            "Backend engineer": {"score": 0.95, "reason": "Staff Backend Engineer at Google"}
                        },
                    }
                    payload = json.dumps({
                        "id": "chatcmpl-explain",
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
                        "person_id": "p_good",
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
                    "task_id": "c1-local-test",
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
                            "output": {"profile_ids": ["p_good", "p_weak"], "profiles_path": str(profiles_path)},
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
                self.assertEqual(f_out["passed_candidate_ids"], ["p_good"])
                self.assertEqual(f_out["filtered_candidate_ids"], ["p_weak"])

                # 2. Layer 2 + Layer 3 Decisions rerank (--explain-top-k 1)
                r_proc = subprocess.run(
                    [
                        sys.executable, str(RERANK_PY),
                        "--state", str(state_path),
                        "--mode", "decisions",
                        "--explain-top-k", "1",
                        "--api-base", url,
                        "--api-key", "fake",
                        "--write-state",
                    ],
                    cwd=str(ROOT), capture_output=True, text=True, timeout=30,
                )
                self.assertEqual(r_proc.returncode, 0, r_proc.stderr)
                r_out = json.loads(r_proc.stdout)
                self.assertEqual(r_out["rerank_mode"], "decisions")
                self.assertEqual(r_out["model"], models.SEARCH_DECISIONS)
                self.assertEqual(r_out["ranked_candidate_ids"], ["p_good"])
                self.assertEqual(stats["chat_calls"], 1)  # Explain ran ONLY on top-1!
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
