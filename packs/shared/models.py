"""Every model Powerpacks calls and the reasoning effort it is asked for, by job.

This is the one place a model name is written. Code imports it from here and gives it no local name; a command's
`--model` / `--reasoning-effort` flag still changes it for one run. Nothing here is read from the
environment or `.env`.

Standard library only: script-style primitives import it before the project's packages.

Created: 2026-11-21
"""
from __future__ import annotations

import re

# Models that take reasoning_effort and refuse a custom temperature: gpt-5 and later, o1/o3/o4.
_REASONING = re.compile(r"(gpt-([5-9]|[1-9]\d)|o[134])")


def takes_reasoning_effort(model: str) -> bool:
    return bool(_REASONING.match(str(model or "").lower().split("/")[-1]))

# ── A query becomes a search (search_network_pipeline prepare) ─────────────────────────────────
# One model for every extractor, title selection and the place review.
SEARCH_EXPAND = "gpt-5.6-luna"
SEARCH_EXPAND_EFFORT = "medium"
# Each extractor's own model, used only when expand_search_request runs with no --model.
SEARCH_EXTRACTORS = {
    "temporal": "gpt-4.1",
    "company": "gpt-5.4",
    "location": "gpt-4.1",
    "education": "gpt-4.1",
    "seniority": "gpt-4.1",
    "social": "gpt-4.1",
    "role": "gpt-4.1",
    "trait_generation": "gpt-4.1",
    "company_adjacency": "gpt-5.4",
    "interaction": "gpt-4.1-nano",
}

# ── The found people are screened and ranked (search_network_pipeline run, local and JD) ───────
SEARCH_FILTER = "gpt-5.6-luna"
SEARCH_FILTER_EFFORT = "none"
SEARCH_RERANK = "gpt-6-luna"
SEARCH_RERANK_EFFORT = "low"
# Fast regular-search Layer 1 Decisions API screening (gpt-6-luna /decisions).
SEARCH_DECISIONS = "gpt-6-luna"
# Refining a finished search by a criterion (search_network_pipeline rerank).
SEARCH_REFINE = "gpt-5.1"
# The Luna pass on the Decisions API that decides who a job-description search's judges read
# (llm_rerank_candidates/luna_screen.py). Part of each saved answer's key.
SEARCH_JD_SCREEN = "gpt-6-luna"

# ── Companies and embeddings ───────────────────────────────────────────────────────────────────
# Scores companies against an industry description on the local index (ce_rerank).
COMPANY_SCORE = "gpt-4.1-nano"
# Keeps the companies that match an industry on the local index, on the Decisions API
# (local_resolve_companies); the cloud does the same with its own copy.
SEARCH_COMPANY_FILTER = "gpt-6-luna"
EMBEDDING = "text-embedding-3-small"

# ── Job-description (deep) search ──────────────────────────────────────────────────────────────
JD_CLEAN = "gpt-5.6-sol"                # clean_job_description
JD_CLEAN_EFFORT = "high"
JD_DECOMPOSE = "gpt-4o"                 # decompose_jd
JD_QUERY = "gpt-5.6-luna"               # the first pond's query (deep_search_loop)
JD_QUERY_EFFORT = "medium"
JD_PATTERN_DEFAULTS = "gpt-5.6-terra"   # proposed payload edits before a pond runs (search_harness)
JD_PATTERN_DEFAULTS_EFFORT = "medium"
JD_CAPABILITY = "gpt-5.6-luna"          # the capability judge (llm_rerank_candidates/terra.py)
JD_CAPABILITY_EFFORT = "low"
JD_DOMAIN = "gpt-6-luna"                # calibrated domain judge v2 (Climb C2; 22x cheaper, higher holdout F1/AUC/MAE)
JD_DOMAIN_EFFORT = "low"
JD_OPPORTUNITY = "gpt-5.6-luna"         # the opportunity judge (candidate_judges)
JD_OPPORTUNITY_EFFORT = "low"
JD_OPPORTUNITY_REVIEW = "gpt-5.6-terra" # independent opportunity cap=2 review (candidate_judges)
JD_OPPORTUNITY_REVIEW_EFFORT = "medium"
JD_PIN = "gpt-6.1-sol"                  # introduce / review / not supported (pin_confidence; 0 Flex 429s vs gpt-6-sol)
JD_PIN_EFFORT = "low"
JD_DECIDE = "gpt-5.6-luna"              # stop or search another pond (search_harness decide)
JD_DECIDE_EFFORT = "medium"

# ── Sales Navigator ────────────────────────────────────────────────────────────────────────────
SALES_NAV_SCORE = "gpt-4o-mini"

# ── The search index build (cloud) ─────────────────────────────────────────────────────────────
# Each of these keys a paid cache: changing one classifies every person or company again.
# The build still honors POWERPACKS_ROLE_OPENAI_MODEL, POWERPACKS_COMPANY_OPENAI_MODEL and
# POWERPACKS_OPENAI_EMBEDDING_MODEL when the cloud run sets them.
INDEX_ROLE = "gpt-5.1"                  # gpt-5.2 picks wrong values from the 180-role list
INDEX_COMPANY = "gpt-5.1"               # company enrichment inside the build
INDEX_COMPANY_ALONE = "gpt-5.2"         # enrich_companies_checkpointed run by itself
INDEX_AGES = "gpt-5.1"                  # infer_ages
INDEX_CEO_FOUNDERS = "gpt-5.1"          # detect_ceo_founders
INDEX_CAREER_SYNTHESIS = "gpt-6-luna"   # holistic career synthesis for person summary index
INDEX_CAREER_SYNTHESIS_EFFORT = "none"

# ── Deep Context ───────────────────────────────────────────────────────────────────────────────
DEEP_CONTEXT_SYNTHESIS = "gpt-6-luna"   # facts from message bundles; as good as gpt-5.2 here, far cheaper
DEEP_CONTEXT_IDENTITY = "gpt-6-luna"
DEEP_CONTEXT_DECISIONS = "gpt-6-luna"   # worth and labels on the Decisions API
DEEP_CONTEXT_DEDUPE = "gpt-6.1-sol"     # are these two people the same person
DEEP_CONTEXT_LINKEDIN = "gpt-6.1-sol"   # is this LinkedIn profile this person (sol_identity)
INBOX_MINE_CLASSIFY = "gpt-6-luna"      # msgvault-mine Stage-2 org/thread classification
INBOX_MINE_EFFORT = "low"

# ── Imports and scheduled tasks ────────────────────────────────────────────────────────────────
TWITTER_EXPERTS = "gpt-4o-mini"         # the Twitter import's expert evaluation
SCHEDULED_TASK_CLAUDE = "claude-opus-5-5"
