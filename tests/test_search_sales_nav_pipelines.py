import importlib.util
import inspect
import json
import shlex
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from packs.shared import models

ROOT = Path(__file__).resolve().parents[1]

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod

search = load("search_network_pipeline", "packs/search/primitives/search_network_pipeline/search_network_pipeline.py")
sales = load("sales_nav_pipeline", "packs/sales-nav/primitives/sales_nav_pipeline/sales_nav_pipeline.py")

class SearchNetworkPipelineTests(unittest.TestCase):
    def test_search_approval_id_stable(self):
        p = {"state": "s.json", "model": "x", "mode": "filter_rerank"}
        self.assertEqual(search.approval_id("llm", p), search.approval_id("llm", dict(reversed(list(p.items())))))

    def test_parse_multiple_jsons(self):
        self.assertEqual(search.parse_jsons('{"a":1}\n{"b":2}')[-1]["b"], 2)

    def test_orchestrator_runs_prefilters_before_role_search(self):
        src = inspect.getsource(search.run_pipeline)
        self.assertIn('"apply_prefilters"', src)
        self.assertLess(src.index('"apply_prefilters"'), src.index('"execute_role_search"'))

    def test_search_block_contract_persists_current_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            lp = Path(tmp) / "pipeline.json"
            ledger = search.load_ledger(lp)
            payload = {"state": "state.json", "model": "x", "mode": "filter_rerank"}
            with self.assertRaises(search.Blocked):
                search.block(lp, ledger, SimpleNamespace(), "llm", "llm_filter_rerank", payload, "Run LLM?")
            saved = search.read_json(lp)

        block = saved["current_block"]
        self.assertEqual(block["status"], "blocked_approval")
        self.assertEqual(block["approval_type"], "llm")
        self.assertIn("approval_id", block)
        self.assertEqual(block["ledger"], str(lp))
        self.assertIn("continue_command", block)

    def test_search_block_continuation_keeps_evaluation_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lp = root / "pipeline.json"
            filter_prompt = root / "filter.txt"
            rerank_prompt = root / "rerank.txt"
            filter_prompt.write_text("filter prompt", encoding="utf-8")
            rerank_prompt.write_text("rerank prompt", encoding="utf-8")
            args = SimpleNamespace(
                evaluation_query="canonical approved plan",
                evaluation_traits_json=json.dumps([{"value": "distributed systems"}]),
                filter_system_file=str(filter_prompt),
                rerank_system_file=str(rerank_prompt),
            )
            ledger = search.load_ledger(lp)
            payload = {"state": "state.json", "model": "x", "mode": "filter_rerank"}
            with self.assertRaises(search.Blocked):
                search.block(lp, ledger, args, "llm", "llm_filter_rerank", payload, "Run LLM?")
            command = search.read_json(lp)["current_block"]["continue_command"]

        continuation = shlex.split(command.split(" && ", 1)[1])
        self.assertEqual(continuation[continuation.index("--evaluation-query") + 1],
                         "canonical approved plan")
        self.assertEqual(json.loads(continuation[continuation.index("--evaluation-traits-json") + 1]),
                         [{"value": "distributed systems"}])
        self.assertEqual(continuation[continuation.index("--filter-system-file") + 1],
                         str(filter_prompt.resolve()))
        self.assertEqual(continuation[continuation.index("--rerank-system-file") + 1],
                         str(rerank_prompt.resolve()))

    def test_search_status_reports_current_block_and_step_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            lp = Path(tmp) / "pipeline.json"
            search.write_json(lp, {
                "current_block": {"status": "blocked_approval", "approval_id": "llm_abc"},
                "steps": {
                    "init_state": {"status": "completed"},
                    "llm_filter_rerank": {"status": "blocked_approval"},
                },
            })
            args = SimpleNamespace(ledger=str(lp), state=None)
            rc = search.cmd_status(args)

        self.assertEqual(rc, 0)

    def test_query_payload_resumes_existing_ledger_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lp = root / "pipeline.json"
            old_state = root / "old-state.json"
            payload_path = root / "expand_search_request.json"
            search.write_json(payload_path, {"role_search_filters": {"title_keywords": ["engineer"]}})
            ledger = search.load_ledger(lp)
            ledger["state"] = str(old_state)
            search.save(lp, ledger)
            args = SimpleNamespace(
                state=None,
                query="software engineers",
                payload_json=str(payload_path),
                env_file=".env",
                timeout=30,
            )

            with mock.patch.object(search, "run") as run:
                state = search.init_state(args, lp, search.load_ledger(lp))
                run.assert_not_called()

            saved = search.read_json(lp)
            self.assertEqual(state, old_state)
            self.assertEqual(saved["state"], str(old_state))

    def test_rerank_concurrency_default_comes_from_module_default(self):
        parser = search.argparse.ArgumentParser()
        search.add_run(parser)
        args = parser.parse_args([])

        self.assertEqual(search.DEFAULT_RERANK_CONCURRENCY, args.rerank_concurrency)

    def test_filter_parallel_defaults_come_from_module_defaults(self):
        parser = search.argparse.ArgumentParser()
        search.add_run(parser)
        args = parser.parse_args([])

        self.assertEqual(search.DEFAULT_FILTER_BATCH_SIZE, args.filter_batch_size)
        self.assertEqual(search.DEFAULT_FILTER_CONCURRENCY, args.filter_concurrency)
        self.assertEqual("gpt-5.6-luna", args.filter_model)
        self.assertEqual("none", args.filter_reasoning_effort)
        self.assertEqual("gpt-5.6-luna", args.model)
        self.assertEqual("medium", args.reasoning_effort)

    def test_llm_approval_message_sets_time_expectation(self):
        src = inspect.getsource(search.run_pipeline)

        self.assertIn("usually takes 2-3 minutes", src)

    def test_orchestrator_passes_model_to_reranker(self):
        src = inspect.getsource(search.run_pipeline)

        self.assertIn('"--model",args.model', src)
        self.assertIn('"--model",args.filter_model', src)
        self.assertIn('"--reasoning-effort",args.filter_reasoning_effort', src)
        self.assertIn('"--concurrency",str(args.filter_concurrency)', src)
        self.assertLess(src.index('"llm_filter_candidates"'), src.index('"llm_rerank_candidates"'))

    def test_prepare_helpers_strip_expand_metadata_and_build_execute_preview(self):
        expand = {
            "primitive": "expand_search_request",
            "status": "completed",
            "normalized_query": "software engineers in sf",
            "intent_type": "role_search",
            "traits": [{"value": "Software engineer", "meaning": "role", "temporal": "current"}],
            "role_search_filters": {
                "semantic_query": "Experienced software engineers who build production systems, own backend or full-stack implementation, and show evidence of technical execution in product or infrastructure teams.",
                "bm25_queries": ["software engineer"],
                "metro_areas": ["San Francisco Bay Area"],
            },
        }

        payload = search.payload_from_expand_output(expand)
        self.assertNotIn("primitive", payload)
        self.assertNotIn("status", payload)

        preview = search.compact_preview(payload, Path("payload.json"), [])
        self.assertEqual(preview["payload_json"], "payload.json")
        self.assertIn("semantic_query", preview["role_title_intent"])
        self.assertEqual(preview["filters"]["metro_areas"], ["San Francisco Bay Area"])

    def test_compact_previews_carry_payload_traits(self):
        traits = [
            {"meaning": "role", "temporal": "current", "value": "VP of Finance"},
            {"meaning": "industry", "temporal": "past", "value": "Healthcare"},
        ]
        for payload in [{"traits": traits}, {}, {"traits": []}, {"traits": None}]:
            with self.subTest(payload=payload):
                preview = search.compact_preview(payload, Path("payload.json"), [])
                self.assertEqual(preview["traits"], payload.get("traits") or [])
                with mock.patch.object(search, "local_pool_estimate", return_value={}):
                    local_preview = search.compact_preview_local(
                        payload, Path("payload.json"), Path("db.duckdb"), []
                    )
                self.assertEqual(local_preview["traits"], payload.get("traits") or [])

    def test_compact_previews_hide_current_filters_only_with_traits(self):
        filters = {"is_current_role": True, "is_current_company": False, "countries": ["US"]}
        for traits in [[{"meaning": "role", "temporal": "current", "value": "Engineer"}], [], None]:
            payload = {"role_search_filters": filters, "traits": traits}
            with self.subTest(traits=traits):
                preview = search.compact_preview(payload, Path("payload.json"), [])
                with mock.patch.object(search, "local_pool_estimate", return_value={}):
                    local_preview = search.compact_preview_local(
                        payload, Path("payload.json"), Path("db.duckdb"), []
                    )
                expected = {"countries": ["US"]} if traits else filters
                self.assertEqual(preview["filters"], expected)
                self.assertEqual(local_preview["filters"], expected)

    def test_cmd_prepare_invokes_expand_and_emits_execute_command_without_openai(self):
        expand = {
            "primitive": "expand_search_request",
            "status": "completed",
            "normalized_query": "software engineers in sf",
            "intent_type": "role_search",
            "traits": [{"value": "Software engineer", "meaning": "role", "temporal": "current"}],
            "source_type": "query",
            "vertical": "people_by_role",
            "role_search_filters": {
                "semantic_query": "Experienced software engineers who build production systems, own backend or full-stack implementation, and show evidence of technical execution in product or infrastructure teams.",
                "bm25_queries": ["software engineer"],
                "metro_areas": ["San Francisco Bay Area"],
            },
            "notes": [],
        }
        emitted = []
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(search, "run", return_value={"returncode": 0, "json": expand}) as run_mock, \
             mock.patch.object(search.cloud_search.powerset_api, "call", return_value={}), \
             mock.patch.object(search.cloud_search.powerset_api, "personal_set_id", return_value="personal"), \
             mock.patch.object(search, "emit", side_effect=emitted.append):
            args = SimpleNamespace(
                query="software engineers in sf",
                output_dir=tmp,
                env_file=".env",
                timeout=60,
                model=None,
                expand_model=models.SEARCH_EXPAND,
                expand_reasoning_effort=models.SEARCH_EXPAND_EFFORT,
            )

            rc = search.cmd_prepare(args)

            self.assertEqual(rc, 0)
            run_mock.assert_called_once()
            self.assertTrue((Path(tmp) / "expand_search_request.json").exists())
            self.assertTrue((Path(tmp) / "expand_search_request.full.json").exists())

        self.assertEqual(len(emitted), 1)
        out = emitted[0]
        self.assertEqual(out["status"], "preview_ready")
        self.assertEqual(out["quality_issues"], [])
        self.assertIn("execute_command", out)
        self.assertIn("--execute-approved", out["execute_command"])
        self.assertIn("pipeline.ledger.json", out["execute_command"])

    def test_cmd_prepare_company_only_emits_preview_and_execute_command(self):
        expand = {
            "primitive": "expand_search_request",
            "status": "completed",
            "normalized_query": "people who work at OpenAI",
            "intent_type": "role_search",
            "traits": [{"value": "Works at OpenAI", "meaning": "company", "temporal": "current"}],
            "source_type": "query",
            "vertical": "people_by_role",
            "role_search_filters": {
                "company_names": ["OpenAI"],
                "is_current_company": True,
                "has_domain_intent": False,
            },
            "notes": [],
        }
        emitted = []
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(search, "run", return_value={"returncode": 0, "json": expand}), \
             mock.patch.object(search.cloud_search.powerset_api, "call", return_value={
                 "company_ids": [{"id": "example-company", "display_value": "OpenAI"}]}), \
             mock.patch.object(search.cloud_search.powerset_api, "personal_set_id", return_value="personal"), \
             mock.patch.object(search, "emit", side_effect=emitted.append):
            args = SimpleNamespace(
                query="people who work at OpenAI",
                output_dir=tmp,
                env_file=".env",
                timeout=60,
                model=None,
                expand_model=models.SEARCH_EXPAND,
                expand_reasoning_effort=models.SEARCH_EXPAND_EFFORT,
            )

            rc = search.cmd_prepare(args)

        self.assertEqual(rc, 0)
        out = emitted[0]
        self.assertEqual(out["status"], "preview_ready")
        self.assertEqual(out["quality_issues"], [])
        self.assertEqual(out["preview"]["filters"]["company_names"], ["OpenAI"])
        self.assertIn("--execute-approved", out["execute_command"])

    def test_cli_parser_exposes_prepare_and_existing_commands(self):
        parser = search.build_parser()

        prepare = parser.parse_args(["prepare", "--query", "software engineers in sf"])
        run = parser.parse_args(["run"])
        status = parser.parse_args(["status", "--ledger", "x.json"])
        approve = parser.parse_args(["approve", "llm", "--confirm"])

        self.assertIs(prepare.func, search.cmd_prepare)
        self.assertIs(run.func, search.cmd_run)
        self.assertIs(status.func, search.cmd_status)
        self.assertIs(approve.func, search.cmd_approve)

class SalesNavPipelineTests(unittest.TestCase):
    def test_sales_backend_is_cloud_with_a_set_and_local_without(self):
        self.assertEqual(sales.backend_of({"artifacts": {}}), "local")
        self.assertEqual(sales.backend_of({"artifacts": {"set_id": ""}}), "local")
        self.assertEqual(sales.backend_of({"artifacts": {"set_id": "set-123"}}), "cloud")

    def test_sales_resolve_scope_is_the_argument_never_the_environment(self):
        args = SimpleNamespace(set_id=None, company=["Stripe"], title=[])
        with mock.patch.dict("os.environ", {"POWERPACKS_DEFAULT_SET_ID": "stale-set"}), \
             mock.patch.object(sales, "cloud_call", return_value={}) as cloud, \
             mock.patch.object(sales, "local_resolve", return_value={}) as local, \
             mock.patch.object(sales, "emit"):
            sales.cmd_resolve(args)
            cloud.assert_not_called()
            local.assert_called_once()
            sales.cmd_resolve(SimpleNamespace(set_id="set-123", company=["Stripe"], title=[]))
            self.assertEqual(cloud.call_args.args[1]["set_id"], "set-123")

    def test_sales_local_search_maps_args_and_answers_in_the_api_shape(self):
        lead = {"first_name": "Ada", "last_name": "L", "title": "CTO", "company_name": "Stripe", "location": "SF",
                "member_id": 74438553, "profile_id": "ACwAAA", "degree": 2, "total_mutual_count": 3,
                "mutual_member_ids": [1, 2, 3], "mutual_intro_text": "You both know Sam", "profile_picture_url": None}
        with mock.patch.object(sales.li, "sales_nav_searches", return_value=[{"total": 430, "leads": [lead], "requests_today": 7, "day_cap": 100}]) as searches, \
             mock.patch.object(sales, "local_title_ids", return_value=[{"id": 8, "text": "Chief Technology Officer"}]):
            out, = sales.local_searches([{"company_ids": [2135371], "company_names": {"2135371": "Stripe"}, "title": "CTO",
                                          "seniority_ids": ["310"], "past_company_ids": [1], "count": 25, "start_offset": 0}])
        namespace = searches.call_args.args[0][0]
        self.assertEqual((namespace.company_id, namespace.company_name, namespace.title_id, namespace.title_name, namespace.seniority),
                         ([2135371], ["Stripe"], [8], ["Chief Technology Officer"], ["310"]))
        row = out["leads"][0]
        self.assertEqual((row["name"], row["company"], row["mutual_count"], row["mutual_member_ids"], row["intro_text"]),
                         ("Ada L", "Stripe", 3, [1, 2, 3], "You both know Sam"))
        self.assertEqual((out["total_count"], out["has_more"], out["next_start_offset"], out["unsupported_filters"], out["backend"]),
                         (430, True, 1, ["past_company_ids"], "local"))

    def test_sales_search_plan_appends_new_ids_to_an_existing_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lp = root / "pipeline.json"
            ledger = sales.load(lp)
            ledger["artifacts"].update({"set_id": "set-1", "conversation_id": "conv-1"})
            state = root / "state.json"
            sales.write_json(state, {"counts": {"leads": 0}})
            plan_a = root / "a.json"
            plan_a.write_text(json.dumps({"queries": [{"id": "company_only", "args": {"company_ids": [1]}}]}))
            args = SimpleNamespace(search_plan_json=str(plan_a), search_args_json=None, set_id=None, conversation_id=None, count=25)
            first = sales.search_plan(args, lp, ledger, state)
            plan_b = root / "b.json"
            plan_b.write_text(json.dumps({"queries": [{"id": "company_only", "args": {"company_ids": [1]}},
                                                      {"id": "cxo", "args": {"company_ids": [1], "seniority_ids": ["310", "320"]}}]}))
            args.search_plan_json = str(plan_b)
            second = sales.search_plan(args, lp, ledger, state)
            again = sales.search_plan(SimpleNamespace(search_plan_json=None, search_args_json=None, set_id=None, conversation_id=None, count=25), lp, ledger, state)
        self.assertEqual([item["id"] for item in first], ["company_only"])
        self.assertEqual([item["id"] for item in second], ["company_only", "cxo"])
        self.assertEqual(again, second)
        self.assertEqual(second[1]["args"]["set_id"], "set-1")

    def test_sales_run_searches_calls_the_backend_once_and_records_a_summary_per_query(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lp = root / "pipeline.json"
            ledger = sales.load(lp)
            ledger["artifacts"].update({"set_id": "set-1", "conversation_id": "conv-1"})
            state = root / "state.json"
            sales.write_json(state, {"counts": {"leads": 0}})
            plan = root / "plan.json"
            plan.write_text(json.dumps({"queries": [
                {"id": "pool", "label": "company only", "args": {"company_ids": [2135371], "company_names": {"2135371": "Stripe"}}},
                {"id": "cxo", "label": "executives", "args": {"company_ids": [2135371], "seniority_ids": ["310"]}},
            ]}))
            args = SimpleNamespace(search_plan_json=str(plan), search_args_json=None, set_id=None, conversation_id=None, count=25)
            leads = [{"name": "Ada L", "title": "CTO", "company": "Stripe", "mutual_count": 2, "member_id": 1}]
            answers = [{"leads": leads, "total_count": 180, "max_total_count": 180, "has_more": True, "next_start_offset": 50},
                       {"leads": [], "total_count": 0, "max_total_count": 0, "has_more": False, "next_start_offset": None,
                        "refinement_hint": "try keywords"}]
            with mock.patch.object(sales, "cloud_searches", return_value=answers) as cloud, \
                 mock.patch.object(sales, "ingest_page", side_effect=[{"leads_ingested": 1, "lead_count": 1}, {"leads_ingested": 0, "lead_count": 1}]):
                sales.run_searches(args, lp, ledger, state)
            saved = sales.read_json(lp)
            pages = sorted(path.name for path in (root / "pages").iterdir())
        self.assertEqual(cloud.call_count, 1)
        self.assertEqual([a["set_id"] for a in cloud.call_args.args[0]], ["set-1", "set-1"])
        self.assertEqual(pages, ["sales-nav-search-000.response.json", "sales-nav-search-001.response.json"])
        summaries = sales.search_summaries(saved)
        self.assertEqual([s["label"] for s in summaries], ["company only", "executives"])
        self.assertEqual(summaries[0]["filters_description"], "company=Stripe")
        self.assertEqual((summaries[0]["total_count"], summaries[0]["new_leads"], summaries[0]["lead_summaries"][0]["name"]), (180, 1, "Ada L"))
        self.assertEqual((summaries[1]["filters_description"], summaries[1]["refinement_hint"]), ("company=2135371; seniority=CXO", "try keywords"))

    def test_sales_sweep_pages_until_there_is_no_more(self):
        calls = []
        def search(args):
            calls.append(args)
            start = int(args.get("start_offset") or 0)
            return {"leads": [], "max_total_count": 120, "has_more": start + 50 < 120, "next_start_offset": start + 50 if start + 50 < 120 else None}
        pages = sales.sweep_pages({"company_ids": [1], "any_degree": True}, search)
        self.assertEqual([c.get("start_offset", 0) for c in calls], [0, 50, 100])
        self.assertEqual(len(pages), 3)

    def test_sales_sweep_over_the_cap_splits_by_time_in_role(self):
        calls = []
        def search(args):
            calls.append(args)
            total = 300 if args.get("years_in_position") == "2" else (40 if args.get("years_in_position") else 1800)
            start = int(args.get("start_offset") or 0)
            more = start + 50 < total
            return {"leads": [], "max_total_count": total, "has_more": more, "next_start_offset": start + 50 if more else None}
        pages = sales.sweep_pages({"company_ids": [1]}, search)
        self.assertEqual(calls[0].get("years_in_position"), None)
        self.assertEqual(sorted({c["years_in_position"] for c in calls[1:]}), ["1", "2", "3", "4", "5"])
        self.assertEqual(len([c for c in calls if c.get("years_in_position") == "2"]), 6)
        self.assertEqual(len(pages), len(calls) - 1)  # the over-cap probe is not a page

    def test_sales_cloud_search_refuses_an_api_that_ignores_a_new_filter(self):
        old_api = {"leads": [], "filters_used": {"company_ids": [1]}}
        new_api = {"leads": [], "filters_used": {"company_ids": [1], "years_in_position": "2", "any_degree": True, "school_ids": [1792]}}
        with mock.patch.object(sales, "cloud_call", return_value=old_api):
            with self.assertRaisesRegex(RuntimeError, "years_in_position, any_degree, school_ids"):
                sales.cloud_search({"company_ids": [1], "years_in_position": "2", "any_degree": True, "school_ids": [1792]})
            self.assertEqual(sales.cloud_search({"company_ids": [1]}), old_api)
        with mock.patch.object(sales, "cloud_call", return_value=new_api):
            self.assertEqual(sales.cloud_search({"company_ids": [1], "years_in_position": "2", "any_degree": True, "school_ids": [1792]}), new_api)

    def test_sales_resolve_schools_cloud_and_local_rejection(self):
        cloud_answer = {"resolved_companies": {}, "resolved_titles": {}, "resolved_schools": {"Stanford": [{"school_id": 1792, "name": "Stanford University"}]}}
        with mock.patch.object(sales, "cloud_call", return_value=cloud_answer) as cloud, mock.patch.object(sales, "emit"):
            rc = sales.cmd_resolve(SimpleNamespace(set_id="set-1", company=None, title=None, school=["Stanford"]))
        self.assertEqual(rc, 0)
        cloud.assert_called_once_with("/resolve", {"set_id": "set-1", "companies": None, "titles": None, "schools": ["Stanford"]})
        with mock.patch.object(sales, "emit") as emitted:
            rc_local = sales.cmd_resolve(SimpleNamespace(set_id="", company=None, title=None, school=["Stanford"]))
        self.assertEqual(rc_local, 1)
        self.assertIn("needs a Powerset set", emitted.call_args.args[0]["error"])
        self.assertEqual(sales.filters_description({"company_ids": [1], "company_names": {"1": "Modal"}, "school_ids": [1792], "school_names": {"1792": "Stanford"}}),
                         "company=Modal; school=Stanford")

    def test_sales_run_searches_sweeps_a_marked_query_and_says_when_it_is_capped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lp = root / "pipeline.json"
            ledger = sales.load(lp)
            ledger["artifacts"].update({"set_id": "set-1", "conversation_id": "conv-1"})
            state = root / "state.json"
            sales.write_json(state, {"counts": {"leads": 0}})
            plan = root / "plan.json"
            plan.write_text(json.dumps({"queries": [{"id": "roster", "label": "everyone in the role", "sweep": True,
                                                     "args": {"company_ids": [1], "any_degree": True, "years_in_position": "2"}}]}))
            args = SimpleNamespace(search_plan_json=str(plan), search_args_json=None, set_id=None, conversation_id=None, count=25)
            answers = [{"leads": [{"name": "A B", "member_id": 1}], "max_total_count": 1200, "has_more": True, "next_start_offset": 50},
                       {"leads": [{"name": "C D", "member_id": 2}], "max_total_count": 1200, "has_more": False, "next_start_offset": None}]
            with mock.patch.object(sales, "cloud_search", side_effect=answers), \
                 mock.patch.object(sales, "ingest_page", side_effect=[{"lead_count": 1}, {"lead_count": 2}]):
                sales.run_searches(args, lp, ledger, state)
            summary, = sales.search_summaries(sales.read_json(lp))
            pages = sorted(path.name for path in (root / "pages").iterdir())
        self.assertEqual(pages, ["sales-nav-search-000-000.response.json", "sales-nav-search-000-001.response.json"])
        self.assertEqual((summary["sweep"], summary["pages"], summary["new_leads"], summary["capped"]), (True, 2, 2, True))
        self.assertEqual(summary["filters_description"], "company=1; time_in_role=1-2 years; any degree")

    def test_sales_sweep_without_a_set_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lp = root / "pipeline.json"
            ledger = sales.load(lp)
            state = root / "state.json"
            sales.write_json(state, {"counts": {"leads": 0}})
            plan = root / "plan.json"
            plan.write_text(json.dumps({"queries": [{"id": "roster", "sweep": True, "args": {"company_ids": [1]}}]}))
            args = SimpleNamespace(search_plan_json=str(plan), search_args_json=None, set_id=None, conversation_id=None, count=25)
            with self.assertRaisesRegex(RuntimeError, "needs a Powerset set"):
                sales.run_searches(args, lp, ledger, state)

    def test_sales_enrich_over_one_hundred_goes_in_batches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lp = root / "pipeline.json"
            ledger = sales.load(lp)
            ledger["artifacts"].update({"set_id": "set-1", "conversation_id": "conv-1"})
            state = root / "state.json"
            sales.write_json(state, {})
            args = SimpleNamespace(skip_enrich=False, enrich_limit=250)
            with mock.patch.object(sales, "member_ids_for_enrichment", return_value=list(range(1, 251))), \
                 mock.patch.object(sales, "cloud_call", side_effect=lambda route, body: {"enriched": len(body["member_ids"])}) as cloud:
                sales.enrich_profiles(args, lp, ledger, state)
        self.assertEqual([len(call.args[1]["member_ids"]) for call in cloud.call_args_list], [100, 100, 50])
        self.assertEqual(ledger["steps"]["enrich_profiles"]["summary"]["enriched"], 250)

    def test_sales_infer_ages_asks_once_then_runs_the_index_age_model_on_enriched_leads(self):
        leads = [
            {"member_id": "7", "experiences": [{"title": "Controller", "company_name": "Acme", "start_year": 2024, "is_current": True}],
             "education": [{"degree": "BS", "school": "State", "end_year": 2015}]},
            {"member_id": "8", "experiences": [], "education": []},                      # not enriched: nothing to infer from
            {"member_id": "9", "experiences": [{"title": "CFO"}], "inferred_birth_year": 1980},  # already has one
        ]
        people = sales.age_inference_people(leads)
        self.assertEqual([p["id"] for p in people], ["7"])
        self.assertEqual(people[0]["work_experiences"][0], {"title": "Controller", "company_name": "Acme", "start_date": 2024, "end_date": None, "is_current": True})
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lp = root / "pipeline.json"
            ledger = sales.load(lp)
            state = root / "state.json"
            sales.write_json(state, {})
            args = SimpleNamespace(infer_ages=False, confirm_llm=False, timeout=60)
            def fake_run(cmd, timeout=300):
                Path(cmd[cmd.index("--output") + 1]).write_text(json.dumps({"person_id": "7", "birth_year": 1993}) + "\n")
                return {"returncode": 0, "json": {"status": "completed"}, "stdout": "", "stderr": ""}
            with mock.patch.object(sales, "load_leads", return_value=leads), mock.patch.object(sales, "emit"), \
                 mock.patch.object(sales, "run", side_effect=fake_run) as ran, \
                 mock.patch.object(sales, "require", side_effect=lambda result, step: result["json"]), \
                 mock.patch.object(sales, "ingest_page") as ingest, mock.patch.object(sales, "export_state") as export:
                self.assertIsNone(sales.infer_ages_if_requested(args, lp, ledger, state))  # not asked for
                args.infer_ages = True
                self.assertEqual(sales.infer_ages_if_requested(args, lp, ledger, state), 20)  # blocked for approval
                ran.assert_not_called()
                args.confirm_llm = True
                self.assertIsNone(sales.infer_ages_if_requested(args, lp, ledger, state))
            page = sales.read_json(root / "pages" / "infer-ages.response.json")
        self.assertEqual(page, {"leads": [{"member_id": 7, "inferred_birth_year": 1993}]})
        self.assertIn("infer_ages.py", ran.call_args.args[0][1])
        ingest.assert_called_once()
        export.assert_called_once()
        self.assertEqual(ledger["steps"]["infer_ages"]["summary"]["inferred"], 1)

    def test_sales_local_run_skips_enrich_and_member_urls_with_a_reason(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lp = root / "pipeline.json"
            ledger = sales.load(lp)
            state = root / "state.json"
            sales.write_json(state, {})
            args = SimpleNamespace(skip_enrich=False, enrich_limit=10, skip_mutual_url_resolution=False, mutual_url_limit=10, resolve_mutuals_external=False)
            with mock.patch.object(sales, "cloud_call") as cloud:
                sales.enrich_profiles(args, lp, ledger, state)
                sales.resolve_mutual_urls(args, lp, ledger, state)
        cloud.assert_not_called()
        self.assertIn("local session", ledger["steps"]["enrich_profiles"]["summary"]["reason"])
        self.assertIn("local session", ledger["steps"]["resolve_mutual_urls"]["summary"]["reason"])

    def test_sales_ledger_path_uses_state_when_present(self):
        args = SimpleNamespace(ledger=None, state="/tmp/run/state.json", run_id=None, query=None)
        self.assertEqual(str(sales.ledger_path(args)), "/tmp/run/state.json.pipeline.json")

    def test_sales_approve_current_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            lp = Path(tmp) / "pipeline.json"
            sales.write_json(lp, {"current_block": {"approval_id": "llm_abc", "payload": {}}, "approvals": {}, "steps": {}})
            args = SimpleNamespace(ledger=str(lp), state=None, run_id=None, query=None, kind="llm", approval_id=None, confirm=True)
            rc = sales.cmd_approve(args)
            saved = sales.read_json(lp)
        self.assertEqual(rc, 0)
        self.assertTrue(saved["approvals"]["llm_abc"]["confirmed"])

    def test_sales_plan_normalization_supports_multi_query_and_strips_metadata(self):
        raw = {
            "score_criteria": "investment team",
            "queries": [
                {"id": "finance", "args": {"company_ids": [123], "company_names": {"123": "Acme"}, "function_ids": ["10"]}},
                {"id": "past_company", "label": "past company", "past_company_ids": [123], "past_company_names": {"123": "Acme"}},
                {"id": "keyword_last", "label": "keyword", "args": {"keywords": "Acme"}},
            ],
        }
        plan, criteria = sales.normalize_search_plan(raw, set_id="set-123", conversation_id="conv-123", default_count=25)
        self.assertEqual(criteria, "investment team")
        self.assertEqual(len(plan), 3)
        self.assertEqual(plan[0]["args"]["function_ids"], ["10"])
        self.assertEqual(plan[0]["args"]["company_names"], {"123": "Acme"})
        self.assertEqual(plan[1]["args"]["past_company_ids"], [123])
        self.assertEqual(plan[1]["args"]["past_company_names"], {"123": "Acme"})
        self.assertEqual(plan[2]["args"]["keywords"], "Acme")
        self.assertEqual(plan[0]["args"]["set_id"], "set-123")
        self.assertEqual(plan[0]["args"]["conversation_id"], "conv-123")
        self.assertNotIn("persist_artifact", plan[0]["args"])
        self.assertNotIn("label", plan[1]["args"])

    def test_sales_member_ids_for_enrichment_skips_enriched_and_orders_by_mutuals(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            leads = root / "leads.jsonl"
            rows = [
                {"member_id": "1", "artifact_id": "art-a", "mutual_count": 1, "enriched": False},
                {"member_id": "2", "artifact_id": "art-a", "mutual_count": 5, "enriched": False},
                {"member_id": "3", "artifact_id": "art-b", "mutual_count": 9, "enriched": False},
                {"member_id": "4", "artifact_id": "art-a", "mutual_count": 10, "enriched": True},
            ]
            leads.write_text("".join(json.dumps(row) + "\n" for row in rows))
            state = root / "state.json"
            sales.write_json(state, {"files": {"leads_jsonl": str(leads)}})
            self.assertEqual(sales.member_ids_for_enrichment(state, limit=10), [3, 2, 1])
            self.assertEqual(sales.member_ids_for_enrichment(state, limit=2), [3, 2])

    def test_sales_mutual_attribution_uses_repo_env_without_cli_arg(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ledger_path = root / "pipeline.json"
            state = root / "state.json"
            sales.write_json(ledger_path, {"artifacts": {"set_id": "set-123"}})
            sales.write_json(state, {"set_id": "set-123"})
            args = SimpleNamespace(
                force=False,
                discover_mutuals=False,
                discover_stagger=None,
                discover_max_leads=None,
            )
            with mock.patch.object(
                sales,
                "run",
                return_value={"returncode": 0, "json": {"status": "completed"}},
            ) as run_mock:
                sales.enrich_mutual_attribution_step(args, ledger_path, sales.load(ledger_path), state)

        cmd = run_mock.call_args.args[0]
        self.assertIn("--env-file", cmd)
        self.assertEqual(cmd[cmd.index("--env-file") + 1], str(sales.ROOT / ".env"))

if __name__ == "__main__":
    unittest.main()
