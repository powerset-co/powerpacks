#!/usr/bin/env python3
"""Resumable orchestrator for the search-network primitive pipeline, both backends.

One orchestrator, one `--backend {powerset,local}` switch:
- `powerset` (default): the Powerset API searches, filters and ranks a set and stores the
  results (cloud_search.py); this run hydrates and lists them. Only a job-description run is
  screened on this Mac. No Postgres or TurboPuffer.
- `local`: the same mechanical primitives against the local DuckDB index. Scope is the
  DuckDB file itself — no set_id, operator resolution, Postgres, or TurboPuffer. Children
  that search it take the index as `--local-db` (local/local_search_backend);
  company/education resolution dispatches to the local/ resolve primitives.

This runner can prepare the parallel `expand_search_request` payload, then run
the mechanical retrieval, hydration, LLM filter/rerank, and persistence steps.
For manual runs it needs either an existing task `--state` or a `--query` plus
`--payload-json` containing the `expand_search_request` shape.

Changelog:
    2026-11-18: Remove dead preparation checks and share title groups and role-title injections.
    2026-11-13: a refine killed mid-judge no longer holds its run "running": the card carries the
        refine's pid, and a gone pid reads as failed so the next refine (or a retry) runs.
    2026-11-10: `rerank --sql` is the second tool: a hard criterion is DuckDB SQL over the rows showing
        (candidates, positions, education, trait_scores), free; the judge stays for qualitative ones.
    2026-11-09: `rerank --criteria` scores the rows showing with the cloud refine
        prompt and saves a step; `--use <step>` goes back to an earlier step.
    2026-11-06: the Luna screen (Decisions API) replaces Jev as the default JD judge and,
        like Jev, reads every hydrated row without `llm_filter_candidates`.
    2026-09-25: JD runs judged by Jev skip `llm_filter_candidates`; Jev reads every
        hydrated row. The Luna filter still precedes `--capability-judge terra`.
    2026-09-13: Local title expansion matches complete extracted role phrases,
        not individual words from the whole search query.
"""
from __future__ import annotations

import argparse, asyncio, hashlib, json, os, re, shlex, subprocess, sys, threading, time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
PRIMITIVES_DIR = ROOT / "packs/search/primitives"
LIB_DIR = PRIMITIVES_DIR / "lib"
SHARED_DIR = PRIMITIVES_DIR / "shared"
LOCAL_DIR = PRIMITIVES_DIR / "local"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(SHARED_DIR))
if str(LIB_DIR) not in sys.path:
    sys.path.insert(0, str(LIB_DIR))
from seniority_bands import parse_pinned_seniority_bands, pin_payload_seniority_bands, pin_payload_semantic_query  # noqa: E402
from search_common import adjacent_role_ids_for, apply_trait_currentness, load_env_file  # noqa: E402
from powerpacks_contracts import normalize_hydrated_context  # noqa: E402
from packs.shared import models, powerset_api  # noqa: E402
from packs.search.primitives.cloud_search import cloud_search  # noqa: E402
from packs.search.primitives.hydrate_people.hydrate_people import fetch_local_person_batch, write_jsonl  # noqa: E402
from packs.search.primitives.expand_search_request.parallel_extractors import (  # noqa: E402
    apply_leadership_role_keywords,
    injected_role_titles,
    role_core_patterns_from_bm25,
)
from packs.search.primitives.expand_search_request import place_review, title_selection  # noqa: E402
from packs.search.primitives.llm_rerank_candidates import capability_contract  # noqa: E402
from packs.search.primitives.deep_search.results_web.model import record_quick_search  # noqa: E402
from packs.search.primitives.search_feedback.search_feedback import log_edit  # noqa: E402
from packs.search.primitives.search_network_pipeline.refine import rerank  # noqa: E402
from packs.search.primitives.shared.hard_traits import hard_traits, soft_traits, with_hard_traits  # noqa: E402
DEFAULT_FILTER_BATCH_SIZE = int(os.environ.get("POWERPACKS_LLM_FILTER_BATCH_SIZE", "2"))
DEFAULT_FILTER_CONCURRENCY = int(os.environ.get("POWERPACKS_LLM_FILTER_CONCURRENCY", os.environ.get("SEARCH_V2_LLM_FILTER_MAX_CONCURRENT", "1000")))
DEFAULT_RERANK_CONCURRENCY = int(os.environ.get("LLM_RERANK_CONCURRENCY", os.environ.get("SEARCH_V2_RERANK_MAX_CONCURRENT", "400")))
PAYLOAD_KEYS = {
    "intent_type", "person_name", "source_type", "normalized_query", "vertical",
    "role_search_filters", "traits", "has_domain_intent", "notes",
    "api_filters",  # a set search keeps resolved records to map the card's names back to ids
}
LOCAL_PAYLOAD_KEYS = PAYLOAD_KEYS - {"api_filters"}
DEFAULT_LOCAL_DB = ".powerpacks/search-index/local-search.duckdb"
DEFAULT_TOP_K = {"powerset": 10000, "local": 5000}
REMOTE_SCOPE_KEYS = {"set_id", "operator_ids", "allowed_operator_ids", "searcher_operator_id"}
# The local index holds no investors and knows no set: a local run drops these with a note.
UNSUPPORTED_LOCAL_FILTERS = {"investor_names", "set_interaction_min", "set_interaction_max"}
COMPANY_RESOLVE_FILTER_KEYS = {
    "company_names", "company_ids", "current_company_names", "company_semantic_queries",
    "sector_types", "entity_types", "technology_types", "customer_types", "customer_type",
    "company_cities", "company_states", "company_countries", "company_metro_areas",
    "company_macro_regions", "funding_stage_min", "funding_stage_max", "funding_amount_min",
    "funding_amount_max", "headcount_min", "headcount_max", "valuation_min", "valuation_max",
    "founded_year_min", "founded_year_max", "last_funding_after", "last_funding_before",
    "yc_batches", "accelerators", "stages", "company_stages", "stage",
}
PREVIEW_FILTER_KEYS = [
    "company_names", "company_ids", "company_semantic_queries", "education_names", "education_ids",
    "metro_areas", "cities", "states", "countries", "macro_regions", "seniority_bands",
    "years_experience_min", "years_experience_max", "age_min", "age_max",
    "position_after_date", "position_before_date",
    "is_current_role", "is_current_company", "tech_skills",
    "sector_types", "company_sector_strategy", "entity_types", "technology_types", "customer_types", "customer_type",
    "company_cities", "company_states", "company_countries", "company_metro_areas", "company_macro_regions",
    "funding_stage_min", "funding_stage_max", "funding_amount_min", "funding_amount_max",
    "headcount_min", "headcount_max", "valuation_min", "valuation_max", "founded_year_min",
    "founded_year_max", "last_funding_after", "last_funding_before", "yc_batches", "accelerators",
    "stages", "company_stages", "stage", "x_followers_min", "x_followers_max",
    "li_followers_min", "li_followers_max", "li_connections_min", "li_connections_max",
    "ig_followers_min", "ig_followers_max",
    "fields_of_study", "degree_levels", "graduation_year_min", "graduation_year_max",
    "role_tracks", "investor_names",
    "operator_interaction_min", "operator_interaction_max",
    "set_interaction_min", "set_interaction_max",
]
BROAD_POOL_RATIO = 0.6

class Blocked(Exception):
    def __init__(self, payload: dict[str, Any], code: int = 20):
        self.payload, self.code = payload, code
        super().__init__(payload.get("message", "blocked"))

class Failed(Exception): pass

def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

def emit(x: Any) -> None: print(json.dumps(x, indent=2, sort_keys=True))
def read_json(p: Path, default=None):
    if not p.exists(): return default
    try: return json.loads(p.read_text())
    except Exception: return default

def write_json(p: Path, x: Any) -> None:
    p.parent.mkdir(parents=True, exist_ok=True); p.write_text(json.dumps(x, indent=2, sort_keys=True)+"\n")

def parse_jsons(s: str) -> list[Any]:
    out=[]; dec=json.JSONDecoder(); i=0
    while i < len(s):
        while i < len(s) and s[i].isspace(): i += 1
        if i >= len(s): break
        try: obj,end=dec.raw_decode(s,i); out.append(obj); i=end
        except json.JSONDecodeError:
            j=s.find("{", i+1)
            if j < 0: break
            i=j
    return out

def _run_env(*, env_file: str = ".env", skip_env_files: bool = False, extra_env: dict[str, str] | None = None) -> dict[str, str]:
    env=dict(os.environ)
    if extra_env: env.update(extra_env)
    if not skip_env_files:
        for f in [ROOT/env_file, (ROOT/"../network-search-api/.env").resolve()]:
            if f.exists():
                for line in f.read_text(errors="ignore").splitlines():
                    if not line.strip() or line.lstrip().startswith("#") or "=" not in line: continue
                    k,v=line.split("=",1)
                    if k not in env and v.strip(): env[k]=v.strip().strip('"').strip("'")
    return env

def run(cmd: list[str], *, env_file: str = ".env", timeout: int = 600, stream_stderr: bool = False, skip_env_files: bool = False, extra_env: dict[str, str] | None = None) -> dict[str, Any]:
    env = _run_env(env_file=env_file, skip_env_files=skip_env_files, extra_env=extra_env)
    t=time.monotonic()
    if not stream_stderr:
        p=subprocess.run(cmd, cwd=ROOT, env=env, text=True, capture_output=True, timeout=timeout)
        stdout, stderr, returncode = p.stdout, p.stderr, p.returncode
    else:
        p=subprocess.Popen(cmd, cwd=ROOT, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stdout_parts: list[str]=[]; stderr_parts: list[str]=[]
        def drain(pipe, parts: list[str], *, echo: bool=False) -> None:
            if pipe is None: return
            for line in pipe:
                parts.append(line)
                if echo:
                    sys.stderr.write(line); sys.stderr.flush()
        out_thread=threading.Thread(target=drain,args=(p.stdout,stdout_parts),daemon=True)
        err_thread=threading.Thread(target=drain,args=(p.stderr,stderr_parts),kwargs={"echo":True},daemon=True)
        out_thread.start(); err_thread.start()
        try:
            returncode=p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            p.kill(); returncode=p.wait(); stderr_parts.append(f"\nprocess timed out after {timeout}s\n")
        out_thread.join(timeout=2); err_thread.join(timeout=2)
        stdout, stderr = "".join(stdout_parts), "".join(stderr_parts)
    js=parse_jsons(stdout or "")
    return {"cmd":cmd,"returncode":returncode,"stdout":stdout,"stderr":stderr,"elapsed_seconds":round(time.monotonic()-t,3),"json_objects":js,"json":js[-1] if js else None}

def require_ok(res: dict[str, Any], step: str) -> dict[str, Any]:
    if res["returncode"] != 0:
        raise Failed(f"{step} failed rc={res['returncode']}: {((res.get('stderr') or res.get('stdout') or '').strip())[-1200:]}")
    return res.get("json") or {}

def ledger_path_for(state: Path|None, explicit: Path|None) -> Path:
    if explicit: return explicit
    if state: return Path(str(state)+".pipeline.json")
    return ROOT/".powerpacks/runs/search-network-pipeline.json"

def load_ledger(p: Path) -> dict[str, Any]:
    x=read_json(p,{}) or {}; x.setdefault("created_at", now()); x.setdefault("steps",{}); x.setdefault("approvals",{}); x.setdefault("artifacts",{}); return x

def save(p: Path, l: dict[str, Any]) -> None: l["updated_at"]=now(); write_json(p,l)
def done(l: dict[str, Any], step: str) -> bool: return l.get("steps",{}).get(step,{}).get("status")=="completed"
def mark(p: Path, l: dict[str, Any], step: str, status: str, **kw) -> None:
    r=l.setdefault("steps",{}).setdefault(step,{"id":step}); r.update(status=status, **kw)
    if status in {"completed","skipped","failed","blocked_approval","blocked_user_action"}: r["finished_at"]=now()
    save(p,l)

def approval_id(kind: str, payload: dict[str, Any]) -> str:
    return kind+"_"+hashlib.sha1(json.dumps(payload,sort_keys=True).encode()).hexdigest()[:12]

def is_approved(l: dict[str, Any], aid: str) -> bool: return bool(l.get("approvals",{}).get(aid,{}).get("confirmed"))

def bind_execution_payload(args, lp: Path, l: dict[str, Any]) -> None:
    """Snapshot and hash the exact payload bytes before any execution step reads them."""
    if not getattr(args,"payload_json",None):
        return
    source=Path(args.payload_json).expanduser().resolve()
    raw=source.read_bytes()
    parsed=json.loads(raw)
    if not isinstance(parsed,dict):
        raise Failed("--payload-json must contain one JSON object")
    digest=hashlib.sha256(raw).hexdigest()
    bound=l.get("execution_payload")
    if isinstance(bound,dict) and bound.get("sha256") not in (None,digest):
        raise Failed("--payload-json differs from the payload already bound to this ledger; use a new ledger")
    snapshot=lp.parent/f"{lp.stem}.executed-payload.{digest[:12]}.json"
    snapshot.parent.mkdir(parents=True,exist_ok=True)
    if not snapshot.exists():
        snapshot.write_bytes(raw)
    l["execution_payload"]={"source":str(source),"snapshot":str(snapshot),"sha256":digest}
    l.setdefault("artifacts",{})["execution_payload_json"]=str(snapshot)
    save(lp,l)
    args.payload_json=str(snapshot)

def normalized_evaluation_traits_arg(value: str|None) -> str|None:
    """Validate evaluation traits before retrieval and return stable inline JSON for children."""
    if not value:
        return None
    source=value
    if value.startswith("@"):
        source=Path(value[1:]).expanduser().resolve().read_text(encoding="utf-8")
    else:
        candidate=Path(value).expanduser()
        try:
            if candidate.is_file():
                source=candidate.resolve().read_text(encoding="utf-8")
        except OSError:
            pass
    parsed=json.loads(source)
    if not isinstance(parsed,(list,dict)):
        raise Failed("--evaluation-traits-json must decode to a list or object")
    return json.dumps(parsed,separators=(",",":"),sort_keys=True)

def evaluation_child_args(args) -> list[str]:
    out: list[str]=[]
    if getattr(args,"evaluation_query",None):
        out += ["--evaluation-query",args.evaluation_query]
    traits=normalized_evaluation_traits_arg(getattr(args,"evaluation_traits_json",None))
    if traits:
        out += ["--evaluation-traits-json",traits]
    return out

def reviewed_file(value: str|None, label: str) -> str|None:
    if not value:
        return None
    path=Path(value).expanduser().resolve()
    if not path.is_file():
        raise Failed(f"{label} is not a readable file: {path}")
    if not path.read_text(encoding="utf-8").strip():
        raise Failed(f"{label} must not be empty: {path}")
    return str(path)

def reviewed_dir(value: str|None, label: str) -> str|None:
    if not value:
        return None
    path=Path(value).expanduser().resolve()
    if not path.is_dir():
        raise Failed(f"{label} is not a readable directory: {path}")
    return str(path)

TITLE_WORDS, TITLE_CHARS = 5, 48

def clamp_title(text: str) -> str:
    """The search's name in the side nav and headers: the agent's 3-5 words, cut to fit if it wrote more."""
    title=" ".join(text.split()[:TITLE_WORDS])
    return title if len(title)<=TITLE_CHARS else title[:TITLE_CHARS-1].rstrip()+"…"

def execution_contract_suffix(args) -> str:
    parts: list[str]=cross_encoder_child_args(args)
    if getattr(args,"title",""):
        parts += ["--title",clamp_title(args.title)]
    if getattr(args,"evaluation_query",None):
        parts += ["--evaluation-query",args.evaluation_query]
    traits=normalized_evaluation_traits_arg(getattr(args,"evaluation_traits_json",None))
    if traits:
        parts += ["--evaluation-traits-json",traits]
    filter_prompt=reviewed_file(getattr(args,"filter_system_file",None),"filter system prompt")
    if filter_prompt:
        parts += ["--filter-system-file",filter_prompt]
    rerank_prompt=reviewed_file(getattr(args,"rerank_system_file",None),"rerank system prompt")
    if rerank_prompt:
        parts += ["--rerank-system-file",rerank_prompt]
    return "".join(f" {shlex.quote(str(part))}" for part in parts)

def cross_encoder_child_args(args) -> list[str]:
    jd_file = reviewed_file(getattr(args, "jd_file", None), "reranking JD")
    if jd_file:
        parts = ["--jd-file", jd_file, "--job-title", args.job_title,
                 "--job-company", args.job_company]
        if getattr(args, "capability_judge", "terra") == "luna":
            parts += ["--capability-judge", "luna"]
        cleaner_output_dir = getattr(args, "jd_cleaner_output_dir", None)
        if cleaner_output_dir:
            parts += ["--jd-cleaner-output-dir", cleaner_output_dir]
        return parts
    return []

def uv_python_command(args, subcommand: str, lp: Path, extra: str = "") -> str:
    env_file=getattr(args,"env_file",".env") or ".env"
    base=(
        f"uv run --env-file {shlex.quote(env_file)} --project . python "
        f"packs/search/primitives/search_network_pipeline/search_network_pipeline.py {subcommand} "
        f"--ledger {shlex.quote(str(lp))}"
    )
    return base + (" " + extra if extra else "")

def payload_from_expand_output(out: dict[str, Any], *, backend: str = "powerset") -> dict[str, Any]:
    keys = LOCAL_PAYLOAD_KEYS if backend == "local" else PAYLOAD_KEYS
    payload = {k:v for k,v in out.items() if k in keys}
    if (
        payload.get("intent_type", "role_search") == "role_search"
        and not payload.get("traits")
        and not hard_traits(payload_filters(payload))
    ):
        raise Failed("expand_search_request returned a role search without traits; prepare requires traits")
    return payload

def payload_quality_issues_local(payload: dict[str, Any]) -> list[str]:
    filters = payload_filters(payload)
    semantic_query = filters.get("semantic_query")
    bm25 = [item for item in (filters.get("bm25_queries") or []) if isinstance(item, str) and item.strip()]
    has_role_intent = bool(semantic_query or bm25 or filters.get("role_ids") or filters.get("role_names") or filters.get("titles") or filters.get("role_tracks"))
    issues: list[str] = []
    if has_role_intent and bm25 and (not isinstance(semantic_query, str) or len(semantic_query.strip()) < 80):
        issues.append("role/profile intent will run BM25/filter-only unless semantic_query has at least 80 characters")
    return issues

def preview_filters(payload: dict[str, Any]) -> dict[str, Any]:
    """The filters a prepared search shows: the preview keys the payload carries. The current-only
    toggles are the traits' temporal when the search has traits, so they stay out then."""
    filters = payload_filters(payload)
    return {key: filters[key] for key in PREVIEW_FILTER_KEYS
            if is_present(filters.get(key))
            and not (payload.get("traits") and key in ("is_current_role", "is_current_company"))}

def compact_preview(payload: dict[str, Any], payload_json: Path, quality_issues: list[str]) -> dict[str, Any]:
    f=payload_filters(payload)
    filters=preview_filters(payload)
    role={}
    for k in ["semantic_query","bm25_queries","role_ids"]:
        v=f.get(k)
        if v not in (None, [], ""):
            role[k]=v
    return {
        **({"person_name": payload["person_name"]} if payload.get("intent_type") == "person_lookup" else {}),
        "normalized_query": payload.get("normalized_query"),
        "payload_json": str(payload_json),
        "set_scope": f.get("set_id") or "personal set",
        "role_title_intent": role or None,
        "filters": filters,
        "traits": payload.get("traits") or [],
        "runtime_blockers": quality_issues,
    }

def prepare_output_dir(query: str, explicit: str|None) -> Path:
    rid = hashlib.sha1(f"{query}:{time.time_ns()}:{os.urandom(4).hex()}".encode()).hexdigest()[:8]
    if explicit:
        p = Path(explicit)
        resolved = p if p.is_absolute() else ROOT / p
        if (resolved / "pipeline.ledger.json").exists():
            return resolved.parent / f"{resolved.name}-{rid}"
        return resolved
    slug = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-")[:60] or "query"
    return ROOT / ".powerpacks/search" / f"{rid}-{slug}"

def block(lp: Path, l: dict[str, Any], args, kind: str, step: str, payload: dict[str, Any], msg: str):
    aid=approval_id(kind,payload)
    approve=uv_python_command(args,"approve",lp,f"{kind} --approval-id {aid} --confirm")
    cont=uv_python_command(args,"continue",lp)+execution_contract_suffix(args)
    b={"primitive":"search_network_pipeline","status":"blocked_approval","approval_type":kind,"approval_id":aid,"message":msg,"payload":payload,"ledger":str(lp),"continue_command":f"{approve} && {cont}"}
    l["current_block"]=b; mark(lp,l,step,"blocked_approval",summary=compact_summary(b)); raise Blocked(b)

LARGE_LIST_KEYS={"candidate_ids","candidates","company_union_candidate_ids","company_union_candidates","base_candidate_ids","profile_ids","rows","people"}
ARTIFACT_KEYS={"state","retrieval_artifact","profiles_path","llm_profiles_path","csv","jsonl","manifest","artifact_dir","query_results_csv","raw_rerank_results_jsonl","scores_jsonl","filtered_jsonl","batch_prompts_jsonl","system_prompt","execution_payload_json"}
COUNT_KEYS={"resolved_count","hard_semantic_count","base_candidate_count","company_union_candidate_count","returned_people","hydrated","requested","row_count","frontier_count","hydrated_count","position_rows_count","unique_people_count","candidate_count","scored_count","passed_count","filtered_count","ranked_count"}
MODE_KEYS={"search_mode","retrieval_mode","prefilter_short_circuit","base_id_batch_count","base_id_batch_size","company_union_added","limit","top_k","profiles_compressed"}

def compact_summary(value: Any) -> Any:
    if isinstance(value, list):
        return {"count":len(value)} if len(value)>20 else [compact_summary(v) for v in value]
    if not isinstance(value, dict):
        return value
    out: dict[str, Any]={}
    for k,v in value.items():
        if k in LARGE_LIST_KEYS:
            out[k+"_count" if not k.endswith("_count") else k]=len(v) if isinstance(v,list) else 0
        elif k in ARTIFACT_KEYS or k in COUNT_KEYS or k in MODE_KEYS or k in {"primitive","status","approval_type","approval_id","message","ledger","continue_command","error","namespace","query","task_id","created_at","source"}:
            out[k]=compact_summary(v)
        elif k=="artifacts" and isinstance(v,dict):
            out[k]={ak:av for ak,av in v.items() if isinstance(av,(str,int,float,bool))}
        elif k=="cross_encoder" and isinstance(v,dict):
            out[k]={key:v[key] for key in ("status", "model", "revision", "usage", "requests", "cached_batches", "error") if key in v}
        elif k.endswith("_count") or k.endswith("_path"):
            out[k]=v
    return out

def collect_artifacts(summary: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any]={}
    for k in ARTIFACT_KEYS:
        v=summary.get(k)
        if isinstance(v,str) and v:
            out[k]=v
    artifacts=summary.get("artifacts")
    if isinstance(artifacts,dict):
        for k,v in artifacts.items():
            if isinstance(v,str) and v:
                out[k]=v
    return out

def pipeline_summary(l: dict[str, Any]) -> dict[str, Any]:
    steps=l.get("steps",{}) or {}
    def s(step: str) -> dict[str, Any]:
        return (steps.get(step,{}) or {}).get("summary",{}) or {}
    resolved=s("resolve_companies")
    pre=s("apply_prefilters")
    retrieval=s("person_lookup") or s("execute_role_search")
    retrieval=s("download_results") or retrieval
    hydrate=s("hydrate_results") or s("hydrate_people")
    llm_filter=s("llm_filter_candidates")
    rerank=s("llm_rerank_candidates")
    persist=s("persist_search_results")
    return {k:v for k,v in {
        "resolved_companies": resolved.get("resolved_count"),
        "search_mode": retrieval.get("search_mode") or pre.get("search_mode"),
        "retrieval_mode": retrieval.get("retrieval_mode"),
        "base_candidates": pre.get("base_candidate_count"),
        "company_union_candidates": pre.get("company_union_candidate_count") or retrieval.get("company_union_candidate_count"),
        "company_union_added": retrieval.get("company_union_added"),
        "returned_people": retrieval.get("returned_people"),
        "hydrated": hydrate.get("hydrated"),
        "llm_scored": llm_filter.get("scored_count"),
        "llm_passed": llm_filter.get("passed_count"),
        "llm_filtered": llm_filter.get("filtered_count"),
        "ranked": rerank.get("ranked_count"),
        "cross_encoder": rerank.get("cross_encoder"),
        "rows": persist.get("row_count"),
    }.items() if v is not None}

def state_has_step(state: Path, step: str) -> bool:
    s=read_json(state,{}) or {}; return any(x.get("id")==step for x in s.get("steps",[]))

def pinned_bands_from_args(args) -> list[str]:
    raw=getattr(args,"seniority_bands",None)
    if not raw: return []
    try: return parse_pinned_seniority_bands(raw)
    except ValueError as e: raise Failed(str(e)) from e

# ---------------------------------------------------------------------------
# Local-backend payload shaping (moved from the retired local_search_pipeline)
# ---------------------------------------------------------------------------

def is_present(value: Any) -> bool:
    return value not in (None, "", [], {})

def needs_judge(args, payload: dict[str, Any]) -> bool:
    """False when every trait is hard: the filters decided them all, so no LLM scores anyone."""
    traits = payload.get("traits") or []
    return bool(getattr(args, "jd_file", None)) or not traits or bool(soft_traits(traits))

def payload_filters(payload: dict[str, Any]) -> dict[str, Any]:
    filters = payload.get("role_search_filters")
    return dict(filters) if isinstance(filters, dict) else {}

def pin_payload_set_id(payload: dict[str, Any], set_id: str) -> dict[str, Any]:
    """The set the search is scoped to, where the preview, the pool estimate and
    resolve_set_operators all read it."""
    out = json.loads(json.dumps(payload))
    filters = payload_filters(out)
    filters["set_id"] = set_id
    out["role_search_filters"] = filters
    return with_hard_traits(out)

# The card's edits, one JSON file: {"filters": {key: value | null}, "traits": [{value, temporal, meaning}]}.
# The pipeline applies them and logs each one in the run folder's user-edits.jsonl; the agent never edits the payload.
EDIT_ALIASES = {"bm25_queries": "role_bm25_queries", "semantic_query": "role_semantic_query"}

def read_edits(args) -> dict[str, Any]:
    path = getattr(args, "edits_json", None)
    if not path:
        return {}
    edits = read_json(Path(path))
    if not isinstance(edits, dict):
        raise Failed("--edits-json must hold one JSON object")
    return edits

def _with_leadership_role_keywords(payload: dict[str, Any]) -> dict[str, Any]:
    """Apply leadership BM25/pattern alignment to a payload and persist the updated filters."""
    out = dict(payload)
    filters = payload_filters(out)
    apply_leadership_role_keywords(filters, rebuild_patterns=True)
    out["role_search_filters"] = filters
    return out


def apply_card_edits(payload: dict[str, Any], edits: dict[str, Any], run_dir: Path) -> dict[str, Any]:
    """Apply the card's filters (null removes a key) and traits to a prepared payload, logging each edit."""
    out = json.loads(json.dumps(payload))
    filters = payload_filters(out)
    edited_filters = edits.get("filters") or {}
    for key, value in edited_filters.items():
        before = filters.get(key)
        if value is None:
            filters.pop(key, None)
        else:
            filters[key] = value
        # The run would restore a cleared value from the older alias.
        filters.pop(EDIT_ALIASES.get(key, ""), None)
        if key == "bm25_queries":
            filters["role_core_patterns"] = role_core_patterns_from_bm25(value or [])
        log_edit(run_dir, kind="filter_edit", note=key, before=json.dumps(before), after=json.dumps(value))
    if "seniority_bands" in edited_filters and "bm25_queries" not in edited_filters:
        apply_leadership_role_keywords(filters, rebuild_patterns=True)
    if "traits" in edits:
        log_edit(run_dir, kind="query_edit", note="traits",
                 before=json.dumps(out.get("traits")), after=json.dumps(edits["traits"]))
        out["traits"] = edits["traits"]
        filters = apply_trait_currentness(filters, out.get("traits"))
    out["role_search_filters"] = filters
    return with_hard_traits(out)

def apply_prepare_edits(args, payload: dict[str, Any], payload_json: Path, out_dir: Path) -> dict[str, Any]:
    """A prepare over a run dir that already holds a payload is a query change: log it. The card's
    filter edits ride along; the traits are the expander's, shaped by the restated query."""
    previous = read_json(payload_json)
    if isinstance(previous, dict):
        before, after = previous.get("normalized_query"), payload.get("normalized_query")
        if before != after:
            log_edit(out_dir, kind="query_edit", note="query", before=str(before or ""), after=str(after or ""))
    edits = read_edits(args)
    if edits.get("filters"):
        payload = apply_card_edits(payload, {"filters": edits["filters"]}, out_dir)
    return payload

def _entity_values(values: Any, *, prefer_display: bool = False) -> list[str]:
    out: list[str] = []
    for value in values or []:
        if isinstance(value, dict):
            raw = (
                value.get("display_value") or value.get("value") or value.get("name") or value.get("id")
                if prefer_display
                else value.get("id") or value.get("display_value") or value.get("value") or value.get("name")
            )
        else:
            raw = value
        if raw not in (None, ""):
            out.append(str(raw))
    return list(dict.fromkeys(out))

def normalize_query_expansion_payload(payload: dict[str, Any], *, query: str | None = None) -> dict[str, Any]:
    """Normalize expansion aliases and entity objects into card filters for either backend."""
    if not isinstance(payload, dict) or payload.get("intent_type") == "person_lookup":
        return payload
    source_filters = payload.get("role_search_filters")
    if isinstance(source_filters, dict):
        normalized = dict(source_filters)
    elif isinstance(payload.get("filters"), dict):
        normalized = dict(payload["filters"])
    else:
        return payload

    if "role_semantic_query" in normalized and "semantic_query" not in normalized:
        normalized["semantic_query"] = normalized.get("role_semantic_query")
    if "bm25_queries" not in normalized:
        normalized["bm25_queries"] = normalized.get("role_bm25_queries") or []

    id_entity_keys = {
        "company_ids", "cities", "states", "countries", "metro_areas", "macro_regions",
        "company_cities", "company_states", "company_countries", "company_metro_areas",
        "company_macro_regions", "seniority_bands", "role_ids", "degree_levels", "fields_of_study",
        "sector_types", "entity_types", "technology_types", "customer_types", "yc_batches",
    }
    for key in id_entity_keys:
        if isinstance(normalized.get(key), list) and normalized[key] and isinstance(normalized[key][0], dict):
            normalized[key] = _entity_values(normalized[key])
    if isinstance(normalized.get("education_ids"), list) and normalized["education_ids"] and isinstance(normalized["education_ids"][0], dict):
        normalized.setdefault("education_names", _entity_values(normalized["education_ids"], prefer_display=True))
        normalized["education_ids"] = _entity_values(normalized["education_ids"])

    normalized = {key: value for key, value in normalized.items() if is_present(value)}
    # Trait temporals are the extractor's currentness contract; honor them at
    # this boundary the same way role_payload_from_state does on the state path
    # (e.g. a temporal=current role trait must become is_current_role=true so
    # past senior/staff positions don't admit people who have since moved on).
    normalized = apply_trait_currentness(normalized, payload.get("traits"))
    out = dict(payload)
    out["role_search_filters"] = normalized
    if not isinstance(out.get("has_domain_intent"), bool):
        out["has_domain_intent"] = bool(normalized.get("has_domain_intent", True))
    out.setdefault("intent_type", "role_search")
    out.setdefault("source_type", payload.get("source_type") or ("prod_expand_query" if "filters" in payload else "query"))
    out.setdefault("normalized_query", payload.get("normalized_query") or payload.get("original_query") or query)
    out.setdefault("vertical", payload.get("vertical") or "people")
    return out

def prepare_local_payload(payload: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    sanitized = json.loads(json.dumps(payload))
    filters = payload_filters(sanitized)
    ignored_scope_keys = sorted(
        {
            key
            for key in REMOTE_SCOPE_KEYS
            if key in sanitized or key in filters
        }
    )

    # There is no concept of a set/operator locally — scope is the DuckDB
    # file itself. Remove the keys outright rather than relying on every
    # downstream consumer to ignore them.
    for key in REMOTE_SCOPE_KEYS:
        sanitized.pop(key, None)
        filters.pop(key, None)

    unsupported = sorted(key for key in UNSUPPORTED_LOCAL_FILTERS if is_present(filters.get(key)))
    for key in UNSUPPORTED_LOCAL_FILTERS:
        filters.pop(key, None)

    sanitized["role_search_filters"] = filters
    notes = sanitized.get("notes")
    if not isinstance(notes, list):
        notes = []
    if ignored_scope_keys:
        notes.append(f"local backend ignores remote scope keys: {', '.join(ignored_scope_keys)}")
    if unsupported:
        notes.append(f"the local index has no investors or set interactions; ignored: {', '.join(unsupported)}")
    notes.append("Local search scope is the DuckDB file; no set_id/operator resolution is used.")
    sanitized["notes"] = notes
    return sanitized, ignored_scope_keys + unsupported

def _with_local_title_clustering_status(payload: dict[str, Any], status: dict[str, Any]) -> dict[str, Any]:
    out = json.loads(json.dumps(payload))
    filters = payload_filters(out)
    filters["local_title_clustering_status"] = status
    out["role_search_filters"] = filters
    return with_hard_traits(out)

def _title_pick_skip_reason(filters: dict[str, Any]) -> str | None:
    founder = "founder" in (filters.get("role_ids") or [])
    if founder or filters.get("csuite_shortcut_role_id"):
        return "skipped_shortcut"
    if not any(filters.get(key) for key in ("role_ids", "role_agent_ids", "bm25_queries", "role_core_patterns")):
        return "skipped_no_role"
    return None


def _local_title_clusters(payload: dict[str, Any], db_path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Read direct and adjacent role-scoped title groups from the local index."""
    filters = payload_filters(payload)
    if _title_pick_skip_reason(filters):
        return [], []
    for _path in [LIB_DIR, SHARED_DIR, LOCAL_DIR]:
        if str(_path) not in sys.path:
            sys.path.insert(0, str(_path))
    # Lazy by design: the import firewall requires this module to import
    # cleanly with DuckDB/local modules absent (remote-only installs).
    from local_duckdb_store import LocalDuckDBSearchStore  # type: ignore
    from search_common import filters_from_role_payload  # type: ignore

    role_ids = filters.get("role_agent_ids") or filters.get("role_ids") or []
    adjacent_ids = adjacent_role_ids_for(role_ids)
    widened_ids = list(dict.fromkeys([*role_ids, *adjacent_ids]))
    store = LocalDuckDBSearchStore(str(db_path))
    try:
        title_filters = filters_from_role_payload(filters)
        clusters = store.title_clusters_for_filters(title_filters, role_ids=widened_ids, max_titles=10000)
        adjacent_clusters = (store.title_clusters_for_filters(title_filters, role_ids=adjacent_ids, max_titles=10000)
                             if adjacent_ids else [])
    finally:
        store.conn.close()
    return clusters, adjacent_clusters


def _drop_unintended_places(payload: dict[str, Any], *, model: str | None = None,
                            reasoning_effort: str | None = None) -> dict[str, Any]:
    """Resolve returns every place its lookup matched ("York" for "New York"); keep the ones meant."""
    filters = payload_filters(payload)
    places = [name for key in place_review.PLACE_KEYS for name in filters.get(key) or []]
    if len(places) < 2:  # one result cannot be a near-match of another
        return payload
    previous_stage = os.environ.get("POWERPACKS_USAGE_STAGE")
    os.environ["POWERPACKS_USAGE_STAGE"] = "expand"
    try:
        removed = asyncio.run(place_review.unintended_places(
            str(payload.get("normalized_query") or ""), places, model=model, reasoning_effort=reasoning_effort))
    finally:
        if previous_stage is None:
            os.environ.pop("POWERPACKS_USAGE_STAGE", None)
        else:
            os.environ["POWERPACKS_USAGE_STAGE"] = previous_stage
    if not removed:
        return payload
    filters, api_filters = dict(filters), dict(payload.get("api_filters") or {})
    for key in place_review.PLACE_KEYS:
        kept = [name for name in filters.pop(key, None) or [] if name not in removed]
        if kept:
            filters[key] = kept
        api_filters[key] = [item for item in api_filters.get(key) or [] if cloud_search._label(item) not in removed]
    return {**payload, "role_search_filters": filters, "api_filters": api_filters,
            "notes": [*(payload.get("notes") or []), f"places dropped as not meant: {', '.join(sorted(removed))}"]}


def _apply_title_clusters(
    payload: dict[str, Any], clusters: list[dict[str, Any]], *,
    adjacent_clusters: list[dict[str, Any]] | None = None, model: str | None = None,
    reasoning_effort: str | None = None,
) -> dict[str, Any]:
    """Pick direct and adjacent titles, keeping the role agent's keywords first."""
    filters = payload_filters(payload)
    skip_reason = _title_pick_skip_reason(filters)
    if skip_reason or not (clusters or adjacent_clusters):
        return _with_local_title_clustering_status(payload, {"status": skip_reason or "completed"})

    adjacent_shown = (adjacent_clusters or [])[:title_selection.MAX_TITLE_GROUPS]

    async def pick(groups, **kwargs):
        if groups:
            return await title_selection.pick_title_clusters(
                str(payload.get("normalized_query") or ""), groups,
                model=model, reasoning_effort=reasoning_effort, **kwargs,
            )

    async def pick_both():
        return await asyncio.gather(
            pick(clusters), pick(adjacent_shown, system_prompt=title_selection.ADJACENT_TITLE_SELECTION_PROMPT),
        )

    # Both calls share the stage until both finish; neither can restore it early.
    previous_stage = os.environ.get("POWERPACKS_USAGE_STAGE")
    os.environ["POWERPACKS_USAGE_STAGE"] = "expand"
    try:
        direct, adjacent = asyncio.run(pick_both())
    finally:
        if previous_stage is None:
            os.environ.pop("POWERPACKS_USAGE_STAGE", None)
        else:
            os.environ["POWERPACKS_USAGE_STAGE"] = previous_stage

    adjacent_patterns = []
    if adjacent is not None:
        for group in adjacent_shown:
            if group["stem"] not in adjacent.selected:
                continue
            display = group["titles"][0]
            adjacent_patterns.append({
                "regex": rf"\b{re.escape(display.lower())}\b",
                "examples": group["titles"][:3],
                "display_value": display,
            })
            if len(adjacent_patterns) == title_selection.MAX_ADJACENT_PATTERNS:
                break

    out = _with_local_title_clustering_status(payload, {"status": "completed"})
    out_filters = payload_filters(out)
    out_filters["role_adjacent_patterns"] = adjacent_patterns
    if direct is not None:
        role_ids = filters.get("role_agent_ids") or filters.get("role_ids") or []
        fixed_titles = injected_role_titles(role_ids)
        fixed_keys = {title.casefold() for title in fixed_titles}
        unique_keywords = {}
        for title in [*(filters.get("bm25_queries") or []), *direct.keywords]:
            if title.casefold() in fixed_keys:
                continue
            unique_keywords.setdefault(title.casefold(), title)
        for title in fixed_titles:
            unique_keywords.setdefault(title.casefold(), title)
        keywords = list(unique_keywords.values())
        out_filters["bm25_queries"] = keywords
        out_filters["role_core_patterns"] = role_core_patterns_from_bm25(keywords)
        apply_leadership_role_keywords(out_filters, rebuild_patterns=True)
    out["role_search_filters"] = out_filters
    return out

def configure_local_backend_mode(db_path: Path) -> None:
    """Point this process's local search at the index, for the in-process payload transforms
    (pool estimate, title clustering)."""
    for _path in [LIB_DIR, SHARED_DIR, LOCAL_DIR]:
        if str(_path) not in sys.path:
            sys.path.insert(0, str(_path))
    import local_search_backend  # type: ignore

    local_search_backend.configure_local_backend(db_path)

def local_pool_estimate(payload: dict[str, Any], db_path: Path) -> dict[str, Any]:
    """Count the people the run sends into filtering, before LLM spend.

    A company-only search sends the company's people. With a role search, the run filters the
    role search on the company only when filters_from_role_payload does (not in union mode), so
    the count does the same.
    """
    if not db_path.exists():
        return {"status": "skipped_no_db"}
    try:
        configure_local_backend_mode(db_path)
        from local_duckdb_store import LocalDuckDBSearchStore  # type: ignore
        from local_resolve_companies import company_rows_for_names  # type: ignore
        import local_search_backend  # type: ignore
        from search_common import filters_from_role_payload, has_role_constraint  # type: ignore

        role_filters = payload_filters(payload)
        if role_filters.get("company_names") and not role_filters.get("company_ids"):
            rows = asyncio.run(company_rows_for_names(
                role_filters["company_names"], None, top_k=20,
            ))
            role_filters["company_ids"] = [str(row["id"]) for row in rows if row.get("id")]
        count_filter = filters_from_role_payload(role_filters)
        if "company_ids" in role_filters and not has_role_constraint(role_filters):
            company_filter = ("company_id", "In", role_filters["company_ids"])
            count_filter = ("And", [count_filter, company_filter]) if count_filter else company_filter
        store = LocalDuckDBSearchStore(str(db_path), read_only=True)
        try:
            counts = store.filtered_people_count(count_filter)
        finally:
            store.conn.close()
        return {"status": "completed", **counts}
    except Exception as exc:
        return {"status": "error", "error": str(exc)[:200]}

def age_filter_notes(filters: dict[str, Any]) -> list[str]:
    """Surface the exact predicate an age constraint runs as. Ages are filtered
    on LLM-inferred birth years, and the year boundary is conservative: someone
    born late in the boundary year may sit one year outside the requested age."""
    notes = []
    year = datetime.now().year
    for key, cmp in [("age_min", "<="), ("age_max", ">=")]:
        if filters.get(key) is not None:
            boundary = year - int(filters[key])
            notes.append(f"{key} {filters[key]} filters on LLM-inferred birth year: inferred_birth_year {cmp} {boundary} (approximate)")
    return notes

def compact_preview_local(payload: dict[str, Any], payload_json: Path, db_path: Path, removed_scope_keys: list[str]) -> dict[str, Any]:
    if payload.get("intent_type") == "person_lookup":
        return {**compact_preview(payload, payload_json, []), "duckdb": str(db_path), "scope": "local_duckdb"}
    filters = payload_filters(payload)
    visible_filters = preview_filters(payload)
    role = {key: filters.get(key) for key in ["semantic_query", "bm25_queries", "role_ids", "role_tracks"] if is_present(filters.get(key))}
    runtime_notes = payload_quality_issues_local(payload) + age_filter_notes(filters)
    pool = local_pool_estimate(payload, db_path)
    matched = pool.get("matched_people")
    total = pool.get("total_people")
    if matched is not None and total:
        if matched == 0:
            runtime_notes.append("hard filters match 0 people in the local index; modify the search or expect the zero-result SQL fallback")
        elif matched / total > BROAD_POOL_RATIO:
            runtime_notes.append(
                f"broad search: hard filters match {matched} of {total} people in the local index; "
                "consider narrowing or an agentic SQL prefilter before running LLM stages over most of the index"
            )
        elif matched <= max(3, total // 100):
            runtime_notes.append(
                f"suspiciously narrow pool: hard filters match only {matched} of {total} people; "
                "check the extracted hard filters before executing — a seniority band inferred from a role noun "
                "(e.g. 'product managers' -> seniority_bands: [manager]) is a common cause; recommend modify"
            )
    return {
        "normalized_query": payload.get("normalized_query"),
        "payload_json": str(payload_json),
        "duckdb": str(db_path),
        "scope": "local_duckdb",
        "ignored_remote_scope_keys": removed_scope_keys,
        "role_title_intent": role or None,
        "filters": visible_filters,
        "traits": payload.get("traits") or [],
        "pool_estimate": pool,
        "runtime_notes": runtime_notes,
    }

def local_db_path(args) -> Path:
    return Path(getattr(args, "db", None) or DEFAULT_LOCAL_DB).expanduser().resolve()

def local_run_kwargs(args, db_path: Path) -> dict[str, Any]:
    """Child processes of a local run never load .env: the index needs no credentials, and the
    children that search it take the index as `--local-db`."""
    return {"env_file": "/dev/null", "skip_env_files": True}

def init_state(args, lp: Path, l: dict[str, Any]) -> Path:
    pinned_bands=pinned_bands_from_args(args)
    if args.state or l.get("state"):
        if pinned_bands:
            raise Failed("--seniority-bands only applies when the run starts from --query plus --payload-json; an existing --state already recorded its expand_search_request filters")
        if args.state:
            state=Path(args.state); l["state"]=str(state); save(lp,l); return state
        return Path(l["state"])
    if not args.query or not args.payload_json:
        b={"primitive":"search_network_pipeline","status":"blocked_user_action","message":"Need --state, or --query plus --payload-json from expand_search_request.","ledger":str(lp)}
        l["current_block"]=b; mark(lp,l,"init_state","blocked_user_action",summary=b); raise Blocked(b,21)
    cmd=[sys.executable,str(ROOT/"packs/search/primitives/task_state/task_state.py"),"init","--query",args.query]
    res=run(cmd, env_file=args.env_file, timeout=args.timeout); out=require_ok(res,"task_state init")
    state=Path(out["state"]); l["state"]=str(state); l.setdefault("artifacts",{})["state"]=str(state)
    mark(lp,l,"init_state","completed",summary=compact_summary(out),command=" ".join(cmd))
    payload=read_json(Path(args.payload_json))
    expand_output = payload if isinstance(payload, dict) and "role_search_filters" in payload else {"role_search_filters": payload}
    if pinned_bands:
        expand_output=_with_leadership_role_keywords(pin_payload_seniority_bands(expand_output, pinned_bands))
    if getattr(args, "jd_file", None):
        expand_output = {**expand_output, "is_jd_search": True, "jd_file": str(args.jd_file)}
    cmd=[sys.executable,str(ROOT/"packs/search/primitives/task_state/task_state.py"),"record-step","--state",str(state),"--step-id","expand_search_request","--status","completed","--output-json",json.dumps(expand_output)]
    out=require_ok(run(cmd, env_file=args.env_file, timeout=args.timeout),"record expand_search_request")
    mark(lp,l,"record_expand_search_request","completed",summary=compact_summary(out),command=" ".join(cmd))
    save(lp,l); return state

def init_state_local(args, lp: Path, l: dict[str, Any], payload: dict[str, Any], run_kwargs: dict[str, Any]) -> Path:
    if args.state:
        state=Path(args.state); l["state"]=str(state); save(lp,l); return state
    if l.get("state"):
        return Path(str(l["state"]))
    if not args.query:
        raise Failed("Need --state or --query")
    cmd=[sys.executable,str(ROOT/"packs/search/primitives/task_state/task_state.py"),"init","--query",args.query]
    out=require_ok(run(cmd, timeout=args.timeout, **run_kwargs),"task_state init")
    state=Path(out["state"]); l["state"]=str(state); l.setdefault("artifacts",{})["state"]=str(state)
    mark(lp,l,"init_state","completed",summary=compact_summary(out),command=" ".join(shlex.quote(x) for x in cmd))
    state_payload = {**payload, "is_jd_search": True, "jd_file": str(args.jd_file)} if getattr(args, "jd_file", None) else payload
    cmd=[sys.executable,str(ROOT/"packs/search/primitives/task_state/task_state.py"),"record-step","--state",str(state),"--step-id","expand_search_request","--status","completed","--output-json",json.dumps(state_payload)]
    out=require_ok(run(cmd, timeout=args.timeout, **run_kwargs),"record expand_search_request")
    mark(lp,l,"record_expand_search_request","completed",summary=compact_summary(out),command=" ".join(shlex.quote(x) for x in cmd))
    save(lp,l); return state

def latest_step(state: Path, step_id: str) -> dict[str, Any]:
    data = read_json(state, {}) or {}
    for step in reversed(data.get("steps", [])):
        if step.get("id") == step_id:
            return step.get("output") or {}
    return {}


def _filter_mode_args(args) -> list[str]:
    """Select Layer 1 Decisions screening for regular local searches while isolating Track C2 JD runs."""
    if getattr(args, "jd_file", None):
        return ["--mode", "chat"]
    if getattr(args, "filter_system_file", None):
        return ["--mode", "chat"]
    if getattr(args, "filter_model", models.SEARCH_FILTER) not in (models.SEARCH_FILTER, models.SEARCH_DECISIONS):
        return ["--mode", "chat"]
    return ["--mode", "decisions"]


def _capability_judge_changed(args, state: Path) -> bool:
    if not getattr(args, "jd_file", None) or args.search_only:
        return False
    saved = latest_step(state, "llm_rerank_candidates")
    if not saved:
        return False
    requested = capability_contract.request_sha256(
        jd=Path(args.jd_file).read_text(encoding="utf-8"), title=args.job_title,
        company_name=args.job_company, evaluation_query=args.evaluation_query or "",
        judge=args.capability_judge)
    return saved.get("capability_request_sha256") != requested

def maybe_payload_filters(state: Path) -> dict[str, Any]:
    s=read_json(state,{}) or {}
    for step in reversed(s.get("steps",[])):
        if step.get("id")=="expand_search_request":
            return ((step.get("output") or {}).get("role_search_filters") or {})
    return {}

def _screened_by_luna(args) -> bool:
    """The Luna screen reads every hydrated row itself; the LLM filter runs only ahead of the Terra path."""
    return bool(getattr(args, "jd_file", None)) and getattr(args, "capability_judge", None) == "luna"

def _llm_approval_payload(args, state: Path) -> dict[str, Any]:
    use_screen = _screened_by_luna(args)
    payload = {
        "state": str(state),
        "model": (models.SEARCH_JD_SCREEN if use_screen else models.JD_CAPABILITY) if getattr(args, "jd_file", None) else args.model,
        "filter_model": args.filter_model,
        "filter_batch_size": args.filter_batch_size,
        "filter_concurrency": args.filter_concurrency,
        "rerank_concurrency": args.rerank_concurrency,
        "reasoning_effort": ("none" if use_screen else models.JD_CAPABILITY_EFFORT) if getattr(args, "jd_file", None) else args.reasoning_effort,
        "filter_reasoning_effort": args.filter_reasoning_effort,
        "evaluation_query": getattr(args, "evaluation_query", None),
        "evaluation_traits_json": normalized_evaluation_traits_arg(getattr(args, "evaluation_traits_json", None)),
        "filter_system_file": getattr(args, "filter_system_file", None),
        "rerank_system_file": getattr(args, "rerank_system_file", None),
    }
    if getattr(args, "jd_file", None):
        payload["capability_judge"] = getattr(args, "capability_judge", "terra")
        payload["jd_file"] = args.jd_file
        payload["job_title"] = args.job_title
        payload["job_company"] = args.job_company
        payload["jd_cleaner_model"] = models.JD_CLEAN
        payload["jd_cleaner_reasoning_effort"] = models.JD_CLEAN_EFFORT
        payload["jd_cleaner_output_dir"] = getattr(args, "jd_cleaner_output_dir", None)
    return payload

def _run_person_lookup(args, lp: Path, ledger: dict[str, Any], state: Path,
                       payload: dict[str, Any], db_path: Path | None = None) -> dict[str, Any]:
    name = payload["person_name"]
    if not done(ledger, "person_lookup") or args.force:
        started = time.monotonic()
        if db_path is not None:
            import duckdb  # Lazy so remote-only installs can import without DuckDB.

            words = name.lower().split()
            where = " AND ".join("contains(lower(full_name), ?)" for _ in words)
            with duckdb.connect(str(db_path), read_only=True) as conn:
                ids = [row[0] for row in conn.execute(
                    f"SELECT person_id FROM local_person_profiles WHERE {where}", words,
                ).fetchall()]
            profiles = [normalize_hydrated_context(row) for row in fetch_local_person_batch(str(db_path), ids)] if ids else []
        else:
            set_id = args.set_id or payload_filters(payload).get("set_id") or powerset_api.personal_set_id(Path(args.env_file))
            profiles = cloud_search.lookup_person(Path(args.env_file), set_id, name)
        profiles.sort(key=lambda profile: profile["name"].casefold())
        profiles_path = (state.parent / "artifacts" / read_json(state)["task_id"] / "profiles.jsonl.gz").resolve()
        write_jsonl(profiles_path, profiles)
        output = {"person_name": name, "returned_people": len(profiles)}
        elapsed_ms = int((time.monotonic() - started) * 1000)
        cloud_search.record(state, "person_lookup", output, elapsed_ms)
        hydration = {"hydrated": len(profiles), "profile_ids": [profile["person_id"] for profile in profiles],
                     "profiles_path": str(profiles_path)}
        cloud_search.record(state, "hydrate_people", hydration, elapsed_ms)
        ledger.setdefault("artifacts", {}).update(collect_artifacts(hydration))
        mark(lp, ledger, "hydrate_people", "completed", summary=compact_summary(hydration))
        mark(lp, ledger, "person_lookup", "completed", summary=output)

    if not done(ledger, "persist_search_results") or args.force:
        cmd = [sys.executable, str(ROOT / "packs/search/primitives/persist_search_results/results_io.py"),
               "export", "--state", str(state)]
        out = require_ok(run(cmd, timeout=args.timeout, env_file="/dev/null", skip_env_files=True), "persist_search_results")
        ledger["artifacts"].update(collect_artifacts(out))
        mark(lp, ledger, "persist_search_results", "completed", summary=compact_summary(out))
    summary = pipeline_summary(ledger)
    return {"primitive": "search_network_pipeline", "status": "completed", "ledger": str(lp), "state": str(state),
            "summary": summary, "artifacts": ledger["artifacts"],
            "message": f"Found {summary['returned_people']} people named {name}." if summary["returned_people"] else f"No people found named {name}."}


def run_pipeline(args) -> dict[str, Any]:
    lp=ledger_path_for(Path(args.state) if args.state else None, Path(args.ledger) if args.ledger else None)
    os.environ.setdefault("POWERPACKS_USAGE_LOG", str(lp.parent/"usage.jsonl"))
    l=load_ledger(lp); l["current_block"]=None
    if getattr(args,"title",""): l["title"]=clamp_title(args.title)
    save(lp,l)
    normalized_evaluation_traits_arg(getattr(args,"evaluation_traits_json",None))
    args.filter_system_file=reviewed_file(getattr(args,"filter_system_file",None),"filter system prompt")
    args.rerank_system_file=reviewed_file(getattr(args,"rerank_system_file",None),"rerank system prompt")
    bind_execution_payload(args,lp,l)
    state=init_state(args,lp,l)
    payload = latest_step(state, "expand_search_request")
    if payload.get("intent_type") == "person_lookup":
        return _run_person_lookup(args, lp, l, state, payload)
    judge_changed = _capability_judge_changed(args, state)
    # The API filters, ranks and stores a set search; only a job-description run is screened here.
    # A search whose traits are all hard has nothing to judge: its filters already decided.
    judged = needs_judge(args, payload)
    api_ranks = not args.jd_file and not args.search_only and judged
    steps=[
        ("execute_role_search",[sys.executable,str(ROOT/"packs/search/primitives/cloud_search/cloud_search.py"),"--state",str(state),"--env-file",args.env_file,"--write-state","--limit",str(args.limit),
                                *(["--set-id",args.set_id] if getattr(args,"set_id",None) else []), *(["--rerank"] if api_ranks else [])]),
        ("hydrate_people",[sys.executable,str(ROOT/"packs/search/primitives/hydrate_people/hydrate_people.py"),"--state",str(state),"--env-file",args.env_file,"--write-state"]),
    ]
    def run_step(step: str, cmd: list[str]) -> None:
        if done(l,step) and not args.force: return
        mark(lp,l,step,"running",command=" ".join(shlex.quote(x) for x in cmd))
        out=require_ok(run(cmd, env_file=args.env_file, timeout=args.timeout, extra_env={"POWERPACKS_USAGE_STAGE":step}),step)
        l.setdefault("artifacts",{}).update(collect_artifacts(out))
        mark(lp,l,step,"completed",summary=compact_summary(out),command=" ".join(shlex.quote(x) for x in cmd))
    for step,cmd in steps:
        run_step(step,cmd)
    if api_ranks:
        # The best 500 are in: the page lists them now, and all the good ones replace them when
        # they are in. Each half is its own step, so a run stopped anywhere picks up where it was
        # and never searches twice.
        if not done(l,"download_results") or args.force:
            _export_first(args, lp, l, state)
        run_step("download_results",[*steps[0][1],"--rerank-rest"])
        run_step("hydrate_results",steps[1][1])
    if not args.search_only and not api_ranks and judged:
        payload = _llm_approval_payload(args, state)
        aid=approval_id("llm",payload)
        if not is_approved(l,aid) and not args.confirm_llm and not args.execute_approved:
            block(
                lp,
                l,
                args,
                "llm",
                "llm_filter_rerank",
                payload,
                "Run LLM filter + rerank for this search? This may spend OpenAI credits and usually takes 2-3 minutes.",
            )
        eval_args=evaluation_child_args(args)
        filter_prompt_args=(["--system-file",args.filter_system_file]
                            if getattr(args,"filter_system_file",None) else [])
        rerank_prompt_args=(["--system-file",args.rerank_system_file]
                            if getattr(args,"rerank_system_file",None) else [])
        rerank_prompt_args += cross_encoder_child_args(args)
        llm_steps=[]
        if not _screened_by_luna(args):
            llm_steps.append(("llm_filter_candidates",[sys.executable,str(ROOT/"packs/search/primitives/llm_filter_candidates/llm_filter_candidates.py"),"--state",str(state),"--profile-scope","auto","--batch-size",str(args.filter_batch_size),"--concurrency",str(args.filter_concurrency),"--model",args.filter_model,"--reasoning-effort",args.filter_reasoning_effort,*_filter_mode_args(args),*eval_args,*filter_prompt_args,"--write-state"]))
        llm_steps.append(("llm_rerank_candidates",[sys.executable,str(ROOT/"packs/search/primitives/llm_rerank_candidates/llm_rerank_candidates.py"),"--state",str(state),"--concurrency",str(args.rerank_concurrency),"--model",args.model,"--reasoning-effort",args.reasoning_effort,*eval_args,*rerank_prompt_args,"--write-state"]))
        for step,cmd in llm_steps:
            replace_judge = judge_changed and step == "llm_rerank_candidates"
            if done(l,step) and not (args.force or getattr(args,"force_llm",False) or replace_judge):
                continue
            mark(lp,l,step,"running",command=" ".join(shlex.quote(x) for x in cmd))
            out=require_ok(run(cmd, env_file=args.env_file, timeout=args.llm_timeout, stream_stderr=True, extra_env={"POWERPACKS_USAGE_STAGE":step}),step)
            l.setdefault("artifacts",{}).update(collect_artifacts(out))
            mark(lp,l,step,"completed",summary=compact_summary(out),command=" ".join(shlex.quote(x) for x in cmd))
            if step == "llm_filter_candidates" and not args.jd_file:
                _export_screened(args, lp, l, state, env_file=args.env_file)
            if step == "llm_rerank_candidates" and not args.jd_file:
                print(f"search: {out['ranked_count']} ranked", file=sys.stderr, flush=True)
    if not done(l,"persist_search_results") or args.force or getattr(args,"force_llm",False) or judge_changed:
        cmd=[sys.executable,str(ROOT/"packs/search/primitives/persist_search_results/results_io.py"),"export","--state",str(state)]
        mark(lp,l,"persist_search_results","running",command=" ".join(cmd)); out=require_ok(run(cmd, env_file=args.env_file, timeout=args.timeout),"persist_search_results"); l.setdefault("artifacts",{}).update(collect_artifacts(out)); mark(lp,l,"persist_search_results","completed",summary=compact_summary(out),command=" ".join(cmd))
    l["current_block"]=None; save(lp,l)
    return {"primitive":"search_network_pipeline","status":"completed","ledger":str(lp),"state":str(state),"summary":pipeline_summary(l),"artifacts":l.get("artifacts",{})}

def run_pipeline_local(args) -> dict[str, Any]:
    db_path=local_db_path(args)
    if not db_path.exists():
        raise Failed(f"local DuckDB does not exist: {db_path}")
    configure_local_backend_mode(db_path)
    run_kwargs=local_run_kwargs(args, db_path)
    pinned_bands=pinned_bands_from_args(args)
    if pinned_bands and args.state and not args.payload_json:
        raise Failed("--seniority-bands only applies when the run starts from --payload-json; an existing --state already recorded its expand_search_request filters")

    lp=ledger_path_for(Path(args.state) if args.state else None, Path(args.ledger) if args.ledger else None)
    os.environ.setdefault("POWERPACKS_USAGE_LOG", str(lp.parent/"usage.jsonl"))
    l=load_ledger(lp)
    l["mode"]="local_duckdb"; l["duckdb"]=str(db_path); l["current_block"]=None
    if getattr(args,"title",""): l["title"]=clamp_title(args.title)
    save(lp,l)
    normalized_evaluation_traits_arg(getattr(args,"evaluation_traits_json",None))
    args.filter_system_file=reviewed_file(getattr(args,"filter_system_file",None),"filter system prompt")
    args.rerank_system_file=reviewed_file(getattr(args,"rerank_system_file",None),"rerank system prompt")
    bind_execution_payload(args,lp,l)

    if args.payload_json:
        payload=read_json(Path(args.payload_json))
    elif args.state:
        payload=latest_step(Path(args.state),"expand_search_request")
    else:
        payload={}
    if not isinstance(payload,dict) or not payload:
        raise Failed("Need --payload-json, or --state with an expand_search_request step")
    payload=normalize_query_expansion_payload(payload, query=args.query)
    if pinned_bands:
        payload=_with_leadership_role_keywords(pin_payload_seniority_bands(payload, pinned_bands))
    payload, ignored_scope_keys=prepare_local_payload(payload)
    if args.payload_json:
        sanitized_path=lp.parent/f"{lp.stem}.local-payload.json"
        write_json(sanitized_path,payload)
        l.setdefault("artifacts",{})["payload_json"]=str(sanitized_path)
        l["ignored_remote_scope_keys"]=ignored_scope_keys
        save(lp,l)

    state=init_state_local(args,lp,l,payload,run_kwargs)
    if payload.get("intent_type") == "person_lookup":
        return {**_run_person_lookup(args, lp, l, state, payload, db_path), "mode": "local_duckdb", "duckdb": str(db_path)}
    judge_changed = _capability_judge_changed(args, state)
    filters=payload_filters(payload)
    top_k=args.top_k if args.top_k is not None else DEFAULT_TOP_K["local"]

    steps: list[tuple[str, list[str]]]=[]
    if any(is_present(filters.get(key)) for key in COMPANY_RESOLVE_FILTER_KEYS):
        steps.append(("resolve_companies",[sys.executable,str(LOCAL_DIR/"local_resolve_companies.py"),"--state",str(state),"--env-file","/dev/null","--write-state","--local-db",str(db_path)]))
    if filters.get("education_names"):
        steps.append(("resolve_education",[sys.executable,str(LOCAL_DIR/"local_resolve_education.py"),"--state",str(state),"--env-file","/dev/null","--write-state","--local-db",str(db_path)]))
    steps += [
        ("apply_prefilters",[sys.executable,str(ROOT/"packs/search/primitives/apply_prefilters/apply_prefilters.py"),"--state",str(state),"--env-file","/dev/null","--write-state","--local-db",str(db_path)]),
        ("execute_role_search",[
            sys.executable,str(ROOT/"packs/search/primitives/execute_role_search/execute_role_search.py"),
            "--state",str(state),"--env-file","/dev/null","--write-state","--local-db",str(db_path),
            "--limit",str(args.limit),"--top-k",str(top_k),
            *(["--extra-candidates-json",str(Path(args.extra_candidates_json).expanduser().resolve())] if getattr(args,"extra_candidates_json",None) else []),
        ]),
        ("hydrate_people",[sys.executable,str(ROOT/"packs/search/primitives/hydrate_people/hydrate_people.py"),"--state",str(state),"--env-file","/dev/null","--write-state","--local-db",str(db_path)]),
    ]
    for step,cmd in steps:
        if done(l,step) and not args.force: continue
        mark(lp,l,step,"running",command=" ".join(shlex.quote(x) for x in cmd))
        out=require_ok(run(cmd, timeout=args.timeout, **run_kwargs, extra_env={"POWERPACKS_USAGE_STAGE":step}),step)
        l.setdefault("artifacts",{}).update(collect_artifacts(out))
        mark(lp,l,step,"completed",summary=compact_summary(out),command=" ".join(shlex.quote(x) for x in cmd))

    # LLM filter/rerank are backend-agnostic: they read hydrated profiles from
    # task state and call OpenAI only (the data path stays fully local). Skip
    # them when retrieval came back empty or when the caller asked search-only.
    hydrated_count=int((l.get("steps",{}).get("hydrate_people",{}) or {}).get("summary",{}).get("hydrated") or 0)
    if not args.search_only and hydrated_count > 0 and needs_judge(args, payload):
        eval_args=evaluation_child_args(args)
        filter_prompt_args=(["--system-file",args.filter_system_file]
                            if getattr(args,"filter_system_file",None) else [])
        rerank_prompt_args=(["--system-file",args.rerank_system_file]
                            if getattr(args,"rerank_system_file",None) else [])
        rerank_prompt_args += cross_encoder_child_args(args)
        llm_steps=[]
        if not _screened_by_luna(args):
            llm_steps.append(("llm_filter_candidates",[sys.executable,str(ROOT/"packs/search/primitives/llm_filter_candidates/llm_filter_candidates.py"),"--state",str(state),"--profile-scope","auto","--model",args.filter_model,"--reasoning-effort",args.filter_reasoning_effort,*_filter_mode_args(args),*eval_args,*filter_prompt_args,"--write-state"]))
        llm_steps.append(("llm_rerank_candidates",[sys.executable,str(ROOT/"packs/search/primitives/llm_rerank_candidates/llm_rerank_candidates.py"),"--state",str(state),"--model",args.model,"--reasoning-effort",args.reasoning_effort,*eval_args,*rerank_prompt_args,"--write-state"]))
        for step,cmd in llm_steps:
            replace_judge = judge_changed and step == "llm_rerank_candidates"
            if not (done(l,step) and not (args.force or getattr(args,"force_llm",False) or replace_judge)):
                mark(lp,l,step,"running",command=" ".join(shlex.quote(x) for x in cmd))
                # LLM children read hydrated profiles from the state and call OpenAI only, so they
                # load .env (OPENAI_API_KEY) and never touch the index.
                out=require_ok(run(cmd, env_file=args.env_file, timeout=args.llm_timeout, stream_stderr=True, extra_env={"POWERPACKS_USAGE_STAGE":step}),step)
                l.setdefault("artifacts",{}).update(collect_artifacts(out))
                mark(lp,l,step,"completed",summary=compact_summary(out),command=" ".join(shlex.quote(x) for x in cmd))
                if step == "llm_filter_candidates" and not args.jd_file:
                    _export_screened(args, lp, l, state, **run_kwargs)
                if step == "llm_rerank_candidates" and not args.jd_file:
                    print(f"search: {out['ranked_count']} ranked", file=sys.stderr, flush=True)
            if step=="llm_filter_candidates":
                passed=int((l.get("steps",{}).get(step,{}) or {}).get("summary",{}).get("passed_count") or 0)
                if passed==0:
                    break

    if not done(l,"persist_search_results") or args.force or getattr(args,"force_llm",False) or judge_changed:
        cmd=[sys.executable,str(ROOT/"packs/search/primitives/persist_search_results/results_io.py"),"export","--state",str(state)]
        mark(lp,l,"persist_search_results","running",command=" ".join(cmd))
        out=require_ok(run(cmd, timeout=args.timeout, **run_kwargs),"persist_search_results")
        l.setdefault("artifacts",{}).update(collect_artifacts(out))
        mark(lp,l,"persist_search_results","completed",summary=compact_summary(out),command=" ".join(cmd))

    l["current_block"]=None; save(lp,l)
    return {
        "primitive":"search_network_pipeline",
        "status":"completed",
        "mode":"local_duckdb",
        "duckdb":str(db_path),
        "ledger":str(lp),
        "state":str(state),
        "ignored_remote_scope_keys":ignored_scope_keys,
        "summary":pipeline_summary(l),
        "artifacts":l.get("artifacts",{}),
    }

def _validate_capability_input(args) -> None:
    """A JD run is screened by Luna unless told otherwise; a run without a JD has no capability judge."""
    if getattr(args, "capability_judge", None) == "luna" and not getattr(args, "jd_file", None):
        raise Failed("--capability-judge luna requires --jd-file")
    if getattr(args, "jd_file", None) and getattr(args, "capability_judge", None) is None:
        args.capability_judge = capability_contract.DEFAULT_JUDGE


QUICK_SEARCH_ROOT = ROOT/".powerpacks/search"
DEEP_SEARCH_ROOT = ROOT/".powerpacks/deep-search"

def record_quick_run(result: dict[str, Any]) -> None:
    """A quick search (its ledger under .powerpacks/search/<slug>) also lands in the results
    viewer as a one-pond run, with the filters and traits it ran with (the latest expand step
    in its state, the payload as executed, edits included); deep-search ponds keep their
    ledgers under deep-search/."""
    lp=Path(result["ledger"]).resolve()
    if lp.parent.parent!=QUICK_SEARCH_ROOT.resolve():
        return
    l=load_ledger(lp); artifacts=l["artifacts"]
    state=ROOT/result["state"]
    expanded=latest_step(state,"expand_search_request")
    filters=preview_filters(expanded)
    role=payload_filters(expanded)
    filters.update({key: role[key] for key in ("bm25_queries","role_ids","role_tracks") if is_present(role.get(key))})
    attribution, attribution_error = quick_run_attribution(l, state, artifacts["jsonl"])
    searched = latest_step(state, "execute_role_search")
    record_quick_search(DEEP_SEARCH_ROOT, lp.parent.name, query=read_json(state)["query"], title=l.get("title"), filters=filters,
                        traits=expanded.get("traits") or [], created_at=l["created_at"],
                        jsonl=artifacts["jsonl"], profiles_path=artifacts["profiles_path"], status=result["status"],
                        person_attribution=attribution, person_attribution_error=attribution_error,
                        bad_results=searched.get("bad_results"),
                        partial=bool(searched.get("partial")) and result["status"]=="running")

def quick_run_attribution(ledger: dict[str, Any], state: Path, jsonl: str) -> tuple[dict[str, Any], str | None]:
    """Local attribution comes from the index; set attribution was fetched during hydration."""
    if ledger.get("mode")=="local_duckdb":
        from packs.search.primitives.deep_search.person_attribution import local_network_attribution
        people=sorted({json.loads(line)["person_id"] for line in (ROOT/jsonl).read_text().splitlines() if line.strip()})
        return local_network_attribution(Path(ledger["duckdb"]), people), None
    hydration = latest_step(state, "hydrate_people")
    return hydration.get("person_attribution") or {}, hydration.get("person_attribution_error")

def _export_screened(args, lp: Path, ledger: dict[str, Any], state: Path, **run_kwargs) -> None:
    if done(ledger, "llm_rerank_candidates") or ledger["artifacts"].get("query_results_csv"):
        return
    cmd = [sys.executable, str(ROOT / "packs/search/primitives/persist_search_results/results_io.py"),
           "export", "--state", str(state)]
    out = require_ok(run(cmd, timeout=args.timeout, **run_kwargs), "persist_search_results")
    ledger["artifacts"].update(collect_artifacts(out))
    save(lp, ledger)
    record_quick_run({"ledger": str(lp), "state": str(state), "status": "running"})
    print(f"search: {out['row_count']} screened, not ranked yet; results page already lists them",
          file=sys.stderr, flush=True)

def _export_first(args, lp: Path, ledger: dict[str, Any], state: Path) -> None:
    """List a Powerset-ranked search's first people on the results page while the rest download."""
    cmd = [sys.executable, str(ROOT / "packs/search/primitives/persist_search_results/results_io.py"),
           "export", "--state", str(state)]
    out = require_ok(run(cmd, env_file=args.env_file, timeout=args.timeout), "persist_search_results")
    ledger.setdefault("artifacts", {}).update(collect_artifacts(out))
    save(lp, ledger)
    record_quick_run({"ledger": str(lp), "state": str(state), "status": "running"})
    print(f"search: the first {out['row_count']} are on the results page; downloading the rest", file=sys.stderr, flush=True)

def cmd_run(args):
    try:
        _validate_capability_input(args)
        edits=read_edits(args)
        if edits:
            if not args.payload_json:
                raise Failed("--edits-json edits the prepared --payload-json; pass both")
            payload_json=Path(args.payload_json)
            prepared=read_json(payload_json)
            if not isinstance(prepared,dict):
                raise Failed(f"--payload-json is not a prepared payload: {payload_json}")
            write_json(payload_json, apply_card_edits(prepared, edits, payload_json.parent))
        result=run_pipeline_local(args) if getattr(args,"backend","powerset")=="local" else run_pipeline(args)
        record_quick_run(result)
        emit(result); return 0
    except Blocked as e: emit(e.payload); return e.code
    except (Exception, SystemExit) as e:  # a signed-out bearer_token() raises SystemExit
        lp = ledger_path_for(Path(args.state) if args.state else None, Path(args.ledger) if args.ledger else None)
        ledger = load_ledger(lp)
        if ledger["artifacts"].get("jsonl"):
            record_quick_run({"ledger": str(lp), "state": ledger["state"], "status": "failed"})
        emit({"primitive":"search_network_pipeline","status":"failed","error":str(e)}); return 1

def _expand_query(args: argparse.Namespace, out_dir: Path) -> tuple[dict[str, Any], Path]:
    prompt_snapshot=out_dir/"expand-prompts"
    cmd=[sys.executable,str(ROOT/"packs/search/primitives/expand_search_request/expand_search_request.py"),
         "--query",args.query,"--env-file",args.env_file,"--timeout",str(args.timeout),
         "--model",args.expand_model,"--reasoning-effort",args.expand_reasoning_effort,
         "--snapshot-prompts-dir",str(prompt_snapshot)]
    prompts_dir=reviewed_dir(getattr(args,"expand_prompts_dir",None),"expand prompt bundle")
    if prompts_dir:
        cmd += ["--prompts-dir",prompts_dir]
    return require_ok(run(cmd, env_file=args.env_file, timeout=args.timeout+30,
                          extra_env={"POWERPACKS_USAGE_STAGE":"expand"}),"expand_search_request"), prompt_snapshot

def _norm_query(value: Any) -> str:
    return " ".join(str(value or "").split()).casefold()


def _can_fast_patch_prepare(args: argparse.Namespace, out_dir: Path, edits: dict[str, Any] | None = None) -> bool:
    """Return True when --edits-json only updates structured filters on an unexecuted preview dir."""
    if getattr(args, "expand_prompts_dir", None) or (out_dir / "pipeline.ledger.json").exists():
        return False
    payload_json, expand_json = out_dir / "expand_search_request.json", out_dir / "expand_search_request.full.json"
    if not payload_json.is_file() or not expand_json.is_file():
        return False
    edits = read_edits(args) if edits is None else edits
    if not isinstance(edits, dict) or not edits or any(k not in ("filters", "query", "traits") for k in edits):
        return False
    if edits.get("traits") is not None or not isinstance(edits.get("filters"), dict) or not edits["filters"]:
        return False
    existing, existing_expand = read_json(payload_json), read_json(expand_json)
    if not isinstance(existing, dict) or not isinstance(existing_expand, dict) or existing.get("intent_type") == "person_lookup":
        return False
    existing_set_id, requested_set_id = payload_filters(existing).get("set_id"), getattr(args, "set_id", None)
    if requested_set_id and existing_set_id and requested_set_id != existing_set_id:
        return False
    existing_queries = {
        _norm_query(q)
        for q in (existing.get("normalized_query"), existing_expand.get("query"), existing_expand.get("normalized_query"))
        if isinstance(q, str) and q.strip()
    }
    if not existing_queries or _norm_query(getattr(args, "query", None)) not in existing_queries:
        return False
    return edits.get("query") is None or _norm_query(edits["query"]) in existing_queries


def _emit_fast_patched_prepare(
    args: argparse.Namespace, out_dir: Path, payload_json: Path, expand_json: Path, ledger: Path,
    *, set_id: str | None = None, db_path: Path | None = None,
) -> int:
    pinned_bands, edits, payload = pinned_bands_from_args(args), read_edits(args), read_json(payload_json)
    if getattr(args, "preserve_query_semantic", False):
        payload = pin_payload_semantic_query(payload, args.query)
    if pinned_bands:
        payload = _with_leadership_role_keywords(pin_payload_seniority_bands(payload, pinned_bands))
    if db_path is not None:
        payload = apply_card_edits(payload, {"filters": edits["filters"]}, out_dir)
        payload, removed_scope_keys = prepare_local_payload(payload)
        payload = with_hard_traits(payload)
        write_json(payload_json, payload)
        expand = read_json(expand_json) or {}
        extra = (f"--backend local --db {shlex.quote(str(db_path))} "
                 f"--query {shlex.quote(args.query)} --payload-json {shlex.quote(str(payload_json))} --execute-approved")
    else:
        set_id = set_id or payload_filters(payload).get("set_id")
        if set_id:
            payload = pin_payload_set_id(payload, set_id)
        payload = with_hard_traits(apply_card_edits(payload, {"filters": edits["filters"]}, out_dir))
        write_json(payload_json, payload)
        extra = f"--query {shlex.quote(args.query)} --payload-json {shlex.quote(str(payload_json))} --execute-approved"
        if set_id:
            extra += f" --set-id {shlex.quote(set_id)}"
    extra += execution_contract_suffix(args)
    if getattr(args, "limit", 0):
        extra += f" --limit {int(args.limit)}"
    if pinned_bands:
        extra += f" --seniority-bands {shlex.quote(','.join(pinned_bands))}"
    if db_path is not None:
        emit({"primitive": "search_network_pipeline", "status": "preview_ready", "mode": "local_duckdb",
              "query": args.query, "duckdb": str(db_path), "payload_json": str(payload_json),
              "expand_json": str(expand_json), "expand_prompt_bundle": str(out_dir / "expand-prompts"),
              "expand_prompt_bundle_sha256": (expand.get("prompt_bundle") or {}).get("bundle_sha256"),
              "ledger": str(ledger), "ignored_remote_scope_keys": removed_scope_keys,
              "preview": compact_preview_local(payload, payload_json, db_path, removed_scope_keys),
              "execute_command": uv_python_command(args, "run", ledger, extra)})
    else:
        emit({"primitive": "search_network_pipeline", "status": "preview_ready",
              "message": "Say: Search prepared. Execute or modify?", "query": args.query,
              "payload_json": str(payload_json), "expand_json": str(expand_json), "ledger": str(ledger),
              "quality_issues": [], "preview": compact_preview(payload, payload_json, []),
              "execute_command": uv_python_command(args, "run", ledger, extra)})
    return 0


def cmd_prepare(args):
    """Run extraction and emit a compact preview without requiring repo inspection."""
    try:
        _validate_capability_input(args)
        if getattr(args,"backend","powerset")=="local":
            return cmd_prepare_local(args)
        out_dir=prepare_output_dir(args.query,args.output_dir)
        os.environ.setdefault("POWERPACKS_USAGE_LOG", str(out_dir/"usage.jsonl"))
        payload_json=out_dir/"expand_search_request.json"
        expand_json=out_dir/"expand_search_request.full.json"
        ledger=out_dir/"pipeline.ledger.json"
        set_id=getattr(args,"set_id",None)
        if _can_fast_patch_prepare(args, out_dir):
            return _emit_fast_patched_prepare(args, out_dir, payload_json, expand_json, ledger, set_id=set_id)
        expand,_=_expand_query(args,out_dir)
        payload=normalize_query_expansion_payload(payload_from_expand_output(expand), query=args.query)
        clusters = []
        adjacent_clusters = []
        if payload.get("intent_type") != "person_lookup":
            set_id=set_id or payload_filters(payload).get("set_id") or powerset_api.personal_set_id(Path(args.env_file))
            payload, clusters, adjacent_clusters=cloud_search.resolve(Path(args.env_file), payload, set_id)
        if getattr(args,"preserve_query_semantic",False):
            payload=pin_payload_semantic_query(payload,args.query)
        pinned_bands=pinned_bands_from_args(args)
        if pinned_bands:
            payload=_with_leadership_role_keywords(pin_payload_seniority_bands(payload,pinned_bands))
        if set_id:
            payload=pin_payload_set_id(payload,set_id)
        if payload.get("intent_type") != "person_lookup":
            load_env_file(ROOT / args.env_file)
            payload=_drop_unintended_places(payload, model=args.expand_model, reasoning_effort=args.expand_reasoning_effort)
            payload=_apply_title_clusters(payload,[group for group in clusters if group["titles"]],
                                          adjacent_clusters=[group for group in adjacent_clusters if group["titles"]],
                                          model=args.expand_model, reasoning_effort=args.expand_reasoning_effort)
        payload=with_hard_traits(apply_prepare_edits(args,payload,payload_json,out_dir))
        write_json(expand_json,expand); write_json(payload_json,payload)
        extra=f"--query {shlex.quote(args.query)} --payload-json {shlex.quote(str(payload_json))} --execute-approved"
        if set_id: extra += f" --set-id {shlex.quote(set_id)}"
        extra+=execution_contract_suffix(args)
        if getattr(args,"limit",0): extra += f" --limit {int(args.limit)}"
        if pinned_bands: extra += f" --seniority-bands {shlex.quote(','.join(pinned_bands))}"
        emit({
            "primitive":"search_network_pipeline",
            "status":"preview_ready",
            "message":"Say: Search prepared. Execute or modify?",
            "query":args.query,
            "payload_json":str(payload_json),
            "expand_json":str(expand_json),
            "ledger":str(ledger),
            "quality_issues":[],
            "preview":compact_preview(payload,payload_json,[]),
            "execute_command":uv_python_command(args,"run",ledger,extra),
        })
        return 0
    except (Exception, SystemExit) as e:  # a signed-out bearer_token() raises SystemExit
        emit({"primitive":"search_network_pipeline","status":"failed","error":str(e)}); return 1

def cmd_prepare_local(args):
    try:
        db_path=local_db_path(args)
        if not db_path.exists():
            raise Failed(f"local DuckDB does not exist: {db_path}")
        configure_local_backend_mode(db_path)
        out_dir=prepare_output_dir(args.query,args.output_dir)
        os.environ.setdefault("POWERPACKS_USAGE_LOG", str(out_dir/"usage.jsonl"))
        payload_json=out_dir/"expand_search_request.json"
        expand_json=out_dir/"expand_search_request.full.json"
        ledger=out_dir/"pipeline.ledger.json"
        if _can_fast_patch_prepare(args, out_dir):
            return _emit_fast_patched_prepare(args, out_dir, payload_json, expand_json, ledger, db_path=db_path)
        expand,prompt_snapshot=_expand_query(args,out_dir)
        payload=normalize_query_expansion_payload(payload_from_expand_output(expand, backend="local"), query=args.query)
        if getattr(args,"preserve_query_semantic",False):
            payload=pin_payload_semantic_query(payload,args.query)
        pinned_bands=pinned_bands_from_args(args)
        if pinned_bands:
            payload=_with_leadership_role_keywords(pin_payload_seniority_bands(payload,pinned_bands))
        payload, removed_scope_keys=prepare_local_payload(payload)
        if payload.get("intent_type") != "person_lookup":
            clusters, adjacent_clusters=_local_title_clusters(payload, db_path)
            load_env_file(ROOT / args.env_file)
            payload=_apply_title_clusters(payload, clusters, adjacent_clusters=adjacent_clusters,
                                          model=args.expand_model, reasoning_effort=args.expand_reasoning_effort)
        payload=with_hard_traits(apply_prepare_edits(args,payload,payload_json,out_dir))
        write_json(expand_json,expand); write_json(payload_json,payload)
        extra=(
            f"--backend local --db {shlex.quote(str(db_path))} "
            f"--query {shlex.quote(args.query)} --payload-json {shlex.quote(str(payload_json))} --execute-approved"
        )
        extra+=execution_contract_suffix(args)
        if getattr(args,"limit",0): extra += f" --limit {int(args.limit)}"
        if pinned_bands: extra += f" --seniority-bands {shlex.quote(','.join(pinned_bands))}"
        emit({
            "primitive":"search_network_pipeline",
            "status":"preview_ready",
            "mode":"local_duckdb",
            "query":args.query,
            "duckdb":str(db_path),
            "payload_json":str(payload_json),
            "expand_json":str(expand_json),
            "expand_prompt_bundle":str(prompt_snapshot),
            "expand_prompt_bundle_sha256":(expand.get("prompt_bundle") or {}).get("bundle_sha256"),
            "ledger":str(ledger),
            "ignored_remote_scope_keys":removed_scope_keys,
            "preview":compact_preview_local(payload,payload_json,db_path,removed_scope_keys),
            "execute_command":uv_python_command(args,"run",ledger,extra),
        })
        return 0
    except Exception as e:
        emit({"primitive":"search_network_pipeline","status":"failed","error":str(e)}); return 1

def cmd_status(args):
    lp=ledger_path_for(Path(args.state) if args.state else None, Path(args.ledger) if args.ledger else None); l=load_ledger(lp)
    emit({"primitive":"search_network_pipeline","status":"ok","ledger":str(lp),"state":l.get("state"),"mode":l.get("mode"),"current_block":l.get("current_block"),"artifacts":l.get("artifacts",{}),"summary":pipeline_summary(l),"step_counts":{s:sum(1 for r in l.get('steps',{}).values() if r.get('status')==s) for s in sorted({r.get('status') for r in l.get('steps',{}).values()})}}); return 0

def _error_message(error: BaseException) -> str:
    if isinstance(error, SystemExit):
        code = error.code
        if isinstance(code, str) and code.strip():
            return code.strip()
        if isinstance(code, int):
            return f"Process exited with code {code}"
        return "Process exited unexpectedly"
    text = str(error).strip()
    return text or type(error).__name__


def cmd_rerank(args):
    try:
        emit(rerank(Path(args.run_dir), criteria=args.criteria, use=args.use, model=args.model,
                    env=_run_env(env_file=args.env_file), env_file=ROOT / args.env_file, sql=args.sql))
        return 0
    except (Exception, SystemExit) as error:  # a signed-out bearer_token() raises SystemExit
        emit({"primitive": "search_network_pipeline", "status": "failed", "error": _error_message(error)})
        return 1

def cmd_approve(args):
    if not args.confirm: emit({"status":"blocked","error":"pass --confirm"}); return 2
    lp=ledger_path_for(Path(args.state) if args.state else None, Path(args.ledger) if args.ledger else None); l=load_ledger(lp); cur=l.get("current_block") or {}; aid=args.approval_id or cur.get("approval_id")
    if not aid: emit({"status":"failed","error":"no approval_id"}); return 1
    l.setdefault("approvals",{})[aid]={"confirmed":True,"type":args.kind,"approved_at":now(),"payload":cur.get("payload",{})}; l["current_block"]=None; save(lp,l); emit({"primitive":"search_network_pipeline","status":"ok","approval_id":aid}); return 0

def add_backend(p):
    # The scope is an argument. The chat's instructions name its set or its local index and the
    # agent passes it here; nothing is read from the environment or .env for it.
    p.add_argument("--backend",choices=("powerset","local"),default="powerset",help="powerset = the Powerset API (POST /v2/search/resolve + /execute) for a set; local = the local DuckDB index (scope is the DB file; no set/operator resolution)")
    p.add_argument("--db",default=DEFAULT_LOCAL_DB,help="Local DuckDB path (used only with --backend local); unstated: "+DEFAULT_LOCAL_DB)
    p.add_argument("--set-id",default=None,help="Powerset set to search (used only with --backend powerset); unstated: the signed-in user's personal set")

def add_run(p):
    add_backend(p)
    p.add_argument("--jd-file", help="JD: replace trait reranking with capability scoring")
    p.add_argument("--capability-judge", choices=("terra", "luna"))
    p.add_argument("--job-title", default="")
    p.add_argument("--job-company", default="")
    p.add_argument("--jd-cleaner-output-dir")
    p.add_argument("--ledger")
    p.add_argument("--state")
    p.add_argument("--query", help="Retrieval strategy query recorded in task state")
    p.add_argument("--title", default="", help="The search's 3-5 word name; longer is cut to fit")
    p.add_argument("--payload-json", help="Exact reviewed expansion payload; the only payload execution input")
    p.add_argument("--edits-json", help="The card's edits as one JSON file ({\"filters\": {key: value|null}, \"traits\": [...]}): applied to --payload-json before the run and logged in its folder's user-edits.jsonl")
    p.add_argument("--evaluation-query", help="Canonical plan/JD brief used only by filter/rerank")
    p.add_argument("--evaluation-traits-json", help="Canonical evaluation traits as JSON, @file, or JSON file path")
    p.add_argument("--filter-system-file", help="Reviewed filter system prompt")
    p.add_argument("--rerank-system-file", help="Reviewed rerank system prompt")
    p.add_argument("--env-file",default=".env")
    p.add_argument("--seniority-bands",help="Comma-separated canonical seniority bands (e.g. senior,staff) pinned as a hard retrieval filter; REPLACES any expansion-derived role_search_filters.seniority_bands")
    p.add_argument("--limit",type=int,default=0,help="Max unique people to keep locally after retrieval; 0 means keep full retrieved frontier")
    p.add_argument("--top-k",type=int,default=None,help="Retrieval top_k; defaults to 10000 (powerset) or 5000 (local)")
    p.add_argument("--extra-candidates-json",help="JSON file with agentic SQL vertical people (search-sql skill output); unioned into retrieval so they go through the same hydration and LLM filter/rerank as every other candidate (local backend only)")
    p.add_argument("--search-only",action="store_true",help="Skip LLM filter/rerank after retrieval + hydration")
    p.add_argument("--execute-approved",action="store_true",help="User already approved the search preview; run retrieval, hydration, LLM filter/rerank, and persistence without a second gate")
    p.add_argument("--confirm-llm",action="store_true",help="Backward-compatible alias for approving the LLM filter/rerank stage")
    p.add_argument("--model",default=models.SEARCH_RERANK)
    p.add_argument("--reasoning-effort",default=models.SEARCH_RERANK_EFFORT,help="LLM rerank reasoning effort; default is low")
    p.add_argument("--filter-model",default=models.SEARCH_FILTER)
    p.add_argument("--filter-reasoning-effort",default=models.SEARCH_FILTER_EFFORT,help="LLM filter reasoning effort; default is none")
    p.add_argument("--filter-batch-size",type=int,default=DEFAULT_FILTER_BATCH_SIZE,help="LLM filter candidates per request; default is 2")
    p.add_argument("--filter-concurrency",type=int,default=DEFAULT_FILTER_CONCURRENCY,help="LLM filter batch fanout; mirrors SEARCH_V2_LLM_FILTER_MAX_CONCURRENT")
    p.add_argument("--rerank-concurrency",type=int,default=DEFAULT_RERANK_CONCURRENCY,help="LLM rerank fanout; mirrors SEARCH_V2_RERANK_MAX_CONCURRENT")
    p.add_argument("--timeout",type=int,default=600)
    p.add_argument("--llm-timeout",type=int,default=3600)
    p.add_argument("--force",action="store_true")
    p.add_argument("--force-llm",action="store_true",
                   help="Rerun completed filter/rerank and persistence while reusing completed retrieval")

def build_parser() -> argparse.ArgumentParser:
    ap=argparse.ArgumentParser(); sub=ap.add_subparsers(dest="cmd",required=True)
    p=sub.add_parser("prepare")
    add_backend(p)
    p.add_argument("--jd-file", help="JD for capability scoring")
    p.add_argument("--capability-judge", choices=("terra", "luna"))
    p.add_argument("--job-title", default="")
    p.add_argument("--job-company", default="")
    p.add_argument("--jd-cleaner-output-dir")
    p.add_argument("--query",required=True)
    p.add_argument("--title", default="", help="The search's 3-5 word name, e.g. \"Open-source LLM builders\"; longer is cut to fit. Unstated: the query")
    p.add_argument("--env-file",default=".env")
    p.add_argument("--output-dir")
    p.add_argument("--edits-json",help="The card's edits as one JSON file: its filters are applied to the prepared payload and logged in the output dir's user-edits.jsonl (the traits come from the query)")
    p.add_argument("--expand-prompts-dir",help="Reviewed complete query-expansion prompt bundle")
    p.add_argument("--expand-model",default=models.SEARCH_EXPAND)
    p.add_argument("--expand-reasoning-effort",default=models.SEARCH_EXPAND_EFFORT)
    p.add_argument("--evaluation-query",help="Canonical plan/JD brief threaded only to filter/rerank")
    p.add_argument("--evaluation-traits-json",help="Canonical evaluation traits as JSON, @file, or JSON file path")
    p.add_argument("--filter-system-file",help="Reviewed filter system prompt")
    p.add_argument("--rerank-system-file",help="Reviewed rerank system prompt")
    p.add_argument("--timeout",type=int,default=60)
    p.add_argument("--limit",type=int,default=0,help="Cap unique people kept after retrieval; threaded into the emitted execute_command")
    p.add_argument("--seniority-bands",help="Comma-separated canonical seniority bands pinned as a hard retrieval filter; applied to the prepared payload and threaded into the emitted execute_command")
    p.add_argument("--preserve-query-semantic",action="store_true",help="Use the raw --query verbatim as role_search_filters.semantic_query instead of the LLM-rewritten prose; keeps expansion's bm25 + structured filters. Higher recall (the vector stays specific per probe) — recommended for recall/ground-truth sourcing and wide-search probes.")
    p.set_defaults(func=cmd_prepare)
    r=sub.add_parser("run"); add_run(r); r.set_defaults(func=cmd_run)
    c=sub.add_parser("continue"); add_run(c); c.set_defaults(func=cmd_run)
    r=sub.add_parser("rerank")
    r.add_argument("--run-dir", required=True)
    action=r.add_mutually_exclusive_group(required=True)
    action.add_argument("--criteria", help="The step's name, a short noun phrase for the people kept ('people under 40'); without --sql also the judge's criterion")
    action.add_argument("--use")
    r.add_argument("--sql", help="A hard criterion as DuckDB SQL over the rows showing (tables candidates, positions, education, trait_scores; return person_id): keeps the rows it returns, in its order, free; --criteria is then the step's name")
    r.add_argument("--model", default=models.SEARCH_REFINE)
    r.add_argument("--env-file", default=".env")
    r.set_defaults(func=cmd_rerank)
    s=sub.add_parser("status"); s.add_argument("--ledger"); s.add_argument("--state"); s.set_defaults(func=cmd_status)
    a=sub.add_parser("approve"); a.add_argument("kind",choices=["llm"]); a.add_argument("--ledger"); a.add_argument("--state"); a.add_argument("--approval-id"); a.add_argument("--confirm",action="store_true"); a.set_defaults(func=cmd_approve)
    return ap

def main():
    ap=build_parser()
    args=ap.parse_args(); raise SystemExit(args.func(args))
if __name__ == "__main__": main()
