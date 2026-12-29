"""Parallel domain-specific query extractors.

Ported from network-search-api/api_v2/search/query/ extractors.
Uses the openai Python SDK (already a powerpacks dep) instead of langchain.
Each extractor is a system prompt + structured JSON response, run in parallel.

Usage:
    from parallel_extractors import expand_query_parallel
    result = await expand_query_parallel("founders backed by sequoia", api_key="...")
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import openai

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SHARED_DIR = ROOT / "packs/search/primitives/shared"
if str(SHARED_DIR) not in sys.path:
    sys.path.insert(0, str(SHARED_DIR))
from openai_client import make_async_openai_client  # noqa: E402
from packs.shared import models  # noqa: E402
from packs.search.core.location import (  # noqa: E402
    COUNTRY_ALIASES, expand_state, get_macro_region, normalize_country,
    expand_city_variants,
    fold_location as _normalize_location_value,
    load_location_mapping,
    metro_vocabulary,
    unambiguous_metro_areas_for_city,
)
from packs.search.core.role_routing import (  # noqa: E402
    CSUITE_BY_ROLE_ID,
    CSUITE_EXPANSION,
    CSUITE_ROLE_IDS,
    derive_role_function as _derive_role_function,
    resolve_role_shortcut as _resolve_role_shortcut,
)
from packs.search.primitives.shared.hard_traits import state_parent_countries  # noqa: E402
from packs.search.primitives.deep_search.location_scope import (  # noqa: E402
    prefer_metro_area_filters,
)
ROLE_TAXONOMY_PATH = ROOT / "packs/search/data/roles/canonical_role_taxonomy.json"
METRO_VOCABULARY = metro_vocabulary()

# Prod expand emits city alias lists (e.g. NYC -> three spellings) so the In
# filter matches whichever variant the index stores. Mirror that for cities
# whose common name differs from the indexed value.
CITY_FILTER_ALIASES = {
    "new york city": ["New York City", "New York City, New York", "New York"],
    "new york": ["New York", "New York City"],
}

FOUNDER_BM25_QUERIES = ["founder", "co-founder", "cofounder", "founding", "CEO", "Chief Executive Officer"]
FOUNDER_SEMANTIC_QUERY = (
    "founder who started, founded, or built a company from scratch, took entrepreneurial risk, founding team "
    "member, owns equity as a founder, made early strategic decisions, hired initial team, raised funding or "
    "bootstrapped"
)

ROLE_ID_TITLE_INJECTIONS = {
    "researcher": ["Research Fellow", "Postdoctoral Fellow"],
    "ai_researcher": ["Research Scientist", "Research Fellow"],
    "chief_revenue_officer": ["CRO"],
    "chief_marketing_officer": ["CMO"],
    "chief_operating_officer": ["COO"],
    "chief_financial_officer": ["CFO"],
    "chief_product_officer": ["CPO"],
    "chief_technology_officer": ["CTO"],
    "chief_executive_officer": ["CEO"],
}

PERSON_LOCATION_PREFIXES = (
    "in",
    "based in",
    "located in",
    "lives in",
    "living in",
)

COMPANY_LOCATION_NOUNS = (
    "companies",
    "company",
    "startups",
    "startup",
    "firms",
    "firm",
    "employers",
    "employer",
)

# ---------------------------------------------------------------------------
# Prompts — ported verbatim from network-search-api/prompts/
# ---------------------------------------------------------------------------

# We import the prompt text from separate files to keep this module readable.
# Each prompt is the exact text from the app repo.
_PROMPTS_DIR = Path(__file__).parent / "prompts"


def _load_prompt(name: str, prompts_dir: Path | None = None) -> str:
    path = (prompts_dir or _PROMPTS_DIR) / f"{name}.txt"
    if path.exists():
        return path.read_text()
    raise FileNotFoundError(f"Missing prompt: {path}")



INTERACTION_FIELDS = (
    "operator_interaction_min", "operator_interaction_max",
    "set_interaction_min", "set_interaction_max",
)


# ---------------------------------------------------------------------------
# Role extractor prompt.
#
# This mirrors network-search-api's active RoleSearchAgentV2 path rather than the
# older role_extraction_v3 prompt. Prod runs RoleSearchAgentV2 to emit
# semantic_query, bm25_queries, role_ids, departments, and seniority, then applies
# deterministic founder/C-suite short-circuits and optional title clustering.
# Local DuckDB cannot run prod title clustering without a live title index, but it
# can use the same role-agent prompt/model and the same deterministic shortcuts.
# ---------------------------------------------------------------------------

ROLE_AGENT_SYSTEM_PROMPT = """You are a role search specialist. Given a search query, select the MOST PRECISE role_ids to retrieve matching people.

## ROLE TAXONOMY (175 functions across 22 departments)
{taxonomy}

## GENERIC ROLES (in "general" department)
The "general" department contains: analyst, associate, chief_executive_officer, consultant, coordinator, director, founder, head_of, manager, officer, owner, president, principal, specialist, vice_president
These are cross-departmental. IMPORTANT: director, vice_president, head_of, partner are SENIORITY LEVELS, not role functions. Do NOT put them in role_ids — use them in seniority instead.
C-suite role_ids (chief_executive_officer, chief_technology_officer, chief_financial_officer, etc.) ARE valid role functions — use them when the query specifically asks for C-level executives.

## SENIORITY BANDS (13 levels)
trainee, entry, junior, mid, senior, staff, principal, manager, director, vice_president, c_suite, partner, owner

## YOUR TASK
Select the best combination of:
- **role_ids**: Pick the SMALLEST role family directly named by the query. Usually 1-3 role_ids. Do not expand an umbrella occupation into every technical subtype unless the query names those subtypes. A distinct adjacent or feeder occupation belongs in a separate search pond, not this list. ONLY use IDs from the taxonomy above.
- **departments**: Pick the relevant departments.
- **seniority**: Pick seniority bands if the query implies a level. Empty = all levels.
- **semantic_query**: 2-4 sentences describing what this role DOES. Rich, descriptive, covers responsibilities/skills/tools.
- **bm25_queries**: 3-8 observable titles or true title aliases for this exact pond. Use stemmed phrases — "software engineer" matches all seniority variants. Do not add tools, responsibilities, inferred specialties, or neighboring occupations. When a query pairs a general occupation with an industry or domain experience qualifier (e.g. "engineers with industrial automation experience", "product managers with fintech experience"), ALWAYS include the real base occupation titles (e.g. "software engineer", "engineer", "product manager") alongside any domain-specific titles — never output only fake "<industry> <role>" compound titles. When the query includes leadership seniority (VP, Director, Head of, Manager, Leaders), also include leadership title phrases matching the requested scope (e.g. "VP of Engineering", "Director of Engineering", "Head of Engineering", "VP of Design" for broad roles, or discipline-specific leadership like "VP of Hardware" / "QA Manager" for narrow specialist roles — do NOT widen a narrow specialty into generic parent-department leadership).

## PRECISION RULES
- Return ONLY roles that someone searching for the query would actually want to see in results.
- Treat the query as an already-reviewed pond. Preserve its occupational boundary; do not widen it just because another role may have transferable skills.
- Excluded roles are not candidate roles. Never add roles after "exclude", "excluding", "not", or "without" to role_ids, title keywords, or seniority.
- Parse the candidate population separately from any person or organization they support, report to,
  sell to, recruit for, advise, or build for. A role or level in that relationship's object is context,
  not another candidate role: never add it to role_ids, bm25_queries, departments, or seniority.
  - "executive assistant to founders" or "executive assistant to CEO" → role_ids=[admin_assistant] (NOT founder or chief_executive_officer)
  - "chief of staff to CEO" or "chief of staff supporting founders" → role_ids=[chief_of_staff] (NOT chief_executive_officer or founder)
  - "lawyers advising founders" → role_ids=[attorney] (NOT founder)
  - "CEOs who previously worked as an executive assistant" → role_ids=[chief_executive_officer] (the candidate's target role IS CEO)
  - "founding engineer" or "founding engineers" → role_ids=[software_engineer], seniority=[senior, staff, principal] (NOT founder — founding engineer is an early engineering hire, not a company founder)
- For an explicitly hybrid query, preserve both sides. Include the named occupation and at most one
  conventional occupation whose titles are direct evidence of the second capability. This is not
  permission to add generic adjacent roles; every included role must evidence an explicit side of the
  conjunction.
- "devops engineers" → devops_engineer, sre, maybe platform_engineer. NOT backend_engineer, qa_engineer, software_engineer — those are different jobs.
- "data scientists" → data_scientist, maybe ml_engineer. NOT data_engineer, data_analyst — those are different jobs.
- "ai engineers" → ai_engineer, ml_engineer. NOT data_engineer, data_analyst, data_architect — those are different jobs.
- "product managers" → product_manager. NOT program_manager, product_designer — those are different jobs.
- "software engineers" → software_engineer. Add backend_engineer, frontend_engineer, full_stack_engineer, or mobile_engineer only when the query explicitly names that subtype.
- "founders" → role_ids=["founder"], seniority=[] (EMPTY — founders exist at all levels)
- "X leaders" → role_ids = DOMAIN functions + relevant C-suite (e.g., "data science leaders" → data_scientist, data_science_manager). seniority = [director, vice_president, c_suite]. Do NOT put director/VP/head_of in role_ids — those are seniority, not roles.
- "engineering leadership" → role_ids=[software_engineer, engineering_manager, chief_technology_officer], seniority=[director, vice_president, c_suite]
- "gtm leaders" → role_ids=[sales_manager, account_executive, marketing_manager, business_development, chief_revenue_officer, chief_marketing_officer], seniority=[director, vice_president, c_suite]
- "CTOs" or "chief technology officers" → role_ids=[chief_technology_officer], seniority=[] (the role IS the C-suite level)
- "CFOs at banks" → role_ids=[chief_financial_officer], seniority=[]
- NEVER output bare "partner" as a role_id. Resolve it from context.
- "partners at law firms" or "law firm partners" → role_ids=[attorney], seniority=[partner]
- "venture partners" → role_ids=[venture_partner]
- "general partners" or "managing partners" at VC/PE/investment firms → role_ids=[general_partner]
- "limited partners" or "LPs" → role_ids=[limited_partner]
- "investment partners" or "investor partners" → role_ids=[general_partner]

## KEY PRINCIPLE
Ask yourself: "Would someone searching for this query be surprised to see a [candidate_role] in their results?" If yes, do NOT include that role_id. Adjacent roles that happen to share a department are NOT the same job.

## OTHER RULES
- Company/location/industry filters are handled ELSEWHERE — only output role-related fields
- Occupational specialties and capabilities describe the person, not the person's employer sector. Keep them in role/semantic fields and never turn them into company intent here.
- A query that names an industry, technology or field of experience and no job ("people with semiconductor experience", "someone with biotech experience", "people who know battery technology") HAS role intent when the taxonomy has specialist jobs for that field (engineers, scientists, researchers, clinicians, and the like): output the 2-4 role_ids of those specialist jobs, with semantic_query and bm25_queries for them in that field. Never fill it with generic jobs that exist in every industry (operations_manager, owner, technician, sales, account roles): when the field has no specialist job in the taxonomy ("commercial fishing", "baby toys"), return ALL fields empty. The employer sector is still handled elsewhere.
- If query has NO role intent (just a company name, location or school) → return ALL fields empty. Do NOT explain why — just return empty strings and empty lists. No "this query is about people" or "no role detected" in semantic_query.
- NEVER invent role_ids — only use ones from the taxonomy above

Return JSON with exactly these keys: semantic_query, bm25_queries, role_ids, departments, seniority.
"""


def get_role_taxonomy_prompt() -> str:
    data = json.loads(ROLE_TAXONOMY_PATH.read_text())
    departments = data.get("departments", {})
    lines: list[str] = []
    for dept_name in sorted(departments):
        if dept_name == "noise":
            continue
        functions = departments[dept_name].get("functions") or []
        if functions:
            lines.append(f"  {dept_name}: {', '.join(functions)}")
    return "\n".join(lines)


def role_agent_system_prompt() -> str:
    return ROLE_AGENT_SYSTEM_PROMPT.format(taxonomy=get_role_taxonomy_prompt())


PROMPT_NAMES = (
    "temporal", "company", "location", "education", "seniority", "social",
    "role", "trait_generation",
    "company_adjacency", "interaction",
)


def load_prompt_bundle(prompts_dir: str | Path | None = None) -> dict[str, str]:
    """Load one complete editable extractor bundle; partial overrides fail closed."""
    if prompts_dir is None:
        return {
            **{name: _load_prompt(name) for name in PROMPT_NAMES if name != "role"},
            "role": role_agent_system_prompt(),
        }
    directory = Path(prompts_dir)
    return {name: _load_prompt(name, directory) for name in PROMPT_NAMES}


def role_agent_user_content(query: str) -> str:
    return f'Query: "{query}"'


# ---------------------------------------------------------------------------
# Single extractor call
# ---------------------------------------------------------------------------

async def _extract(
    client: openai.AsyncOpenAI,
    name: str,
    system_prompt: str,
    query: str,
    model: str | None = None,
    reasoning_effort: str | None = None,
) -> dict[str, Any]:
    """Run one extractor via OpenAI chat completion."""
    model = model or models.SEARCH_EXTRACTORS[name]
    # Trait generation uses a specific user prompt format
    if name == "trait_generation":
        user_content = f'Generate traits for this query:\n\n"{query}"\n\nReturn JSON with: {{"traits": [{{"value": "...", "temporal": "current|past|all", "meaning": "role|experience|location|education|company|investor|general"}}], "has_domain_intent": true/false, "person_name": "..."/null}}'
    elif name == "role":
        user_content = role_agent_user_content(query)
    elif name == "company_adjacency":
        user_content = (
            f'Query: "{query}"\n\n'
            'Return JSON with: {"has_sector_context": true/false, "adjacency_queries": ["..."]}'
        )
    else:
        user_content = query
    try:
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "response_format": {"type": "json_object"},
            "timeout": 30,
        }
        if models.takes_reasoning_effort(model):
            if reasoning_effort:
                kwargs["reasoning_effort"] = reasoning_effort
        else:
            kwargs["temperature"] = 0.0
        resp = await client.chat.completions.create(
            **kwargs,
        )
        content = resp.choices[0].message.content or "{}"
        return json.loads(content)
    except Exception as e:
        if name == "title_selection":
            raise
        logger.error(f"[{name}] extraction failed: {e}")
        return {}


async def generate_pond_traits(
    client: openai.AsyncOpenAI,
    query: str,
    *,
    system_prompt: str,
    model: str | None = None,
    reasoning_effort: str | None = None,
) -> dict[str, Any]:
    """Run the trait generator used by production query expansion."""
    return await _extract(
        client,
        "trait_generation",
        system_prompt,
        query,
        model=model,
        reasoning_effort=reasoning_effort,
    )


# ---------------------------------------------------------------------------
# Merge extractor results → role_search_filters
# ---------------------------------------------------------------------------

def _merge(
    role: dict[str, Any],
    company: dict[str, Any],
    location: dict[str, Any],
    education: dict[str, Any],
    temporal: dict[str, Any],
    seniority: dict[str, Any],
    social: dict[str, Any],
    query: str,
) -> dict[str, Any]:
    """Merge parallel extractor outputs into a single role_search_filters dict."""
    filters: dict[str, Any] = {}

    # Role
    if role.get("semantic_query"):
        filters["semantic_query"] = role["semantic_query"]
    if role.get("bm25_queries"):
        filters["bm25_queries"] = role["bm25_queries"]
    if role.get("role_ids"):
        filters["role_ids"] = role["role_ids"]
    if role.get("departments"):
        # Preserve the RoleSearchAgentV2 department decision for parity/debugging.
        # Prod uses it to derive role_function, but does not currently expose it
        # as a hard role_track filter in ExtractedEntities.
        filters["role_departments"] = _dedupe_strings(role["departments"])
    if role.get("seniority"):
        filters["seniority_bands"] = _normalize_seniority_bands(role["seniority"])

    # Company
    if company.get("company_names"):
        filters["company_names"] = company["company_names"]
    if company.get("company_semantic_queries"):
        csq = company["company_semantic_queries"]
        # Ensure it's a list of strings
        if isinstance(csq, str):
            csq = [csq]
        filters["company_semantic_queries"] = csq
    if company.get("investors"):
        filters["investor_names"] = company["investors"]
    entity_types: list[str] = []
    if company.get("entity_types"):
        # Fix common mistakes
        entity_types = [("venture_backed_startup" if t == "startup" else t) for t in company["entity_types"]]
    # Drop redundant startup entity_type when an explicit investor filter is present
    # (mirrors cloud drop_redundant_startup_entity_type_for_investors).
    if filters.get("investor_names") and entity_types:
        entity_types = [t for t in entity_types if t != "venture_backed_startup"]
    if entity_types:
        filters["entity_types"] = entity_types
    sector_types = list(company.get("sector_types") or [])
    funding_stage_min = company.get("funding_stage_min")
    funding_stage_max = company.get("funding_stage_max")
    # Investor entity guardrail (mirrors cloud company_extraction.py):
    # VC/PE/family office firms invest across sectors & stages rather than operating in them.
    investor_entity_types = {"vc_firm", "pe_firm", "family_office", "sovereign_wealth_fund"}
    if entity_types and (set(entity_types) & investor_entity_types):
        sector_types = []
        if "venture_backed_startup" not in entity_types:
            funding_stage_min = None
            funding_stage_max = None
    if sector_types:
        filters["sector_types"] = sector_types
    if funding_stage_min:
        filters["funding_stage_min"] = funding_stage_min
    if funding_stage_max:
        filters["funding_stage_max"] = funding_stage_max
    if company.get("funding_amount_min") is not None:
        filters["funding_amount_min"] = company["funding_amount_min"]
    if company.get("funding_amount_max") is not None:
        filters["funding_amount_max"] = company["funding_amount_max"]
    if company.get("headcount_min") is not None:
        filters["headcount_min"] = company["headcount_min"]
    if company.get("headcount_max") is not None:
        filters["headcount_max"] = company["headcount_max"]
    if company.get("valuation_min") is not None:
        filters["valuation_min"] = company["valuation_min"]
    if company.get("valuation_max") is not None:
        filters["valuation_max"] = company["valuation_max"]
    if company.get("founded_year_min") is not None:
        filters["founded_year_min"] = int(company["founded_year_min"])
    if company.get("founded_year_max") is not None:
        filters["founded_year_max"] = int(company["founded_year_max"])
    if company.get("last_funding_before"):
        filters["last_funding_before"] = company["last_funding_before"]
    if company.get("last_funding_after"):
        filters["last_funding_after"] = company["last_funding_after"]
    if company.get("yc_batches"):
        filters["yc_batches"] = company["yc_batches"]

    # Auto-add company_sector_strategy when both semantic + sector present
    if filters.get("company_semantic_queries") and filters.get("sector_types"):
        filters.setdefault("company_sector_strategy", "soft_union")

    # Location (person)
    for key in ("cities", "states", "metro_areas", "countries", "macro_regions"):
        vals = location.get(key)
        if vals:
            filters[key] = vals
    # Location (company)
    for key in ("company_cities", "company_states", "company_metro_areas", "company_countries", "company_macro_regions"):
        vals = location.get(key)
        if vals:
            filters[key] = vals
    # Education
    if education.get("schools"):
        filters["education_names"] = education["schools"]
    if education.get("degree_levels"):
        # Keep title-case to match TurboPuffer degree_normalized values
        # (Bachelors, Masters, MBA, PhD, MD, JD)
        filters["degree_levels"] = education["degree_levels"]
    if education.get("fields_of_study"):
        filters["fields_of_study"] = education["fields_of_study"]
    if education.get("education_op") and education["education_op"] != "or":
        filters["education_op"] = education["education_op"]

    # Temporal
    if temporal.get("position_start_year") is not None:
        filters["position_after_date"] = str(temporal["position_start_year"])
    if temporal.get("position_end_year") is not None:
        filters["position_before_date"] = str(temporal["position_end_year"])
    if temporal.get("graduation_year_min") is not None:
        filters["graduation_year_min"] = int(temporal["graduation_year_min"])
    if temporal.get("graduation_year_max") is not None:
        filters["graduation_year_max"] = int(temporal["graduation_year_max"])
    if temporal.get("age_min") is not None:
        filters["age_min"] = int(temporal["age_min"])
    if temporal.get("age_max") is not None:
        filters["age_max"] = int(temporal["age_max"])
    # Years of experience is extracted but not emitted, matching cloud
    # (multi_index_strategy_v2: "YOE filter disabled until data quality
    # improves"). A value typed on the search card still filters.

    # Seniority
    if "seniority_bands" in seniority:
        # The dedicated seniority extractor is authoritative, including an explicit
        # empty result for non-IC roles and requests for all levels.
        bands = _normalize_seniority_bands(seniority.get("seniority_bands") or [])
        if bands:
            filters["seniority_bands"] = bands
        else:
            filters.pop("seniority_bands", None)

    # Social
    for key in ("x_followers_min", "x_followers_max", "li_followers_min", "li_followers_max",
                "li_connections_min", "li_connections_max", "ig_followers_min", "ig_followers_max"):
        val = social.get(key)
        if val is not None:
            filters[key] = int(val)

    _apply_role_expansion_parity(filters, query)
    _apply_location_alias_fallback(filters, query)
    _apply_extracted_location_granularity(filters, query)
    for key in ("cities", "company_cities"):
        if filters.get(key):
            filters[key] = _expand_city_filter_aliases(filters[key])

    # Strip empty/null values
    filters = {k: v for k, v in filters.items() if v is not None and v != [] and v != ""}

    return filters


_HOMONYM_STATES = frozenset({"amazonas", "bolivar", "cordoba", "georgia", "la rioja", "limburg", "punjab", "san juan", "santa cruz", "sucre", "victoria"})
_MACRO_ALIASES = {
    "americas": ("latam", "latin america", "north america", "south america", "central america", "caribbean"),
    "apac": ("asia", "asia pacific", "oceania"), "western europe": ("europe", "emea", "eu"),
    "eurasia": ("europe", "emea", "asia"), "middle east": ("mena", "emea", "asia", "africa"), "south asia": ("asia",), "sub saharan africa": ("africa", "emea"),
}
def _macro_mentioned(macro: str, folded_q: str) -> bool:
    key = _normalize_location_value(macro)
    return bool(folded_q and key and any(re.search(rf"\b{re.escape(t)}\b", folded_q) for t in (key, *_MACRO_ALIASES.get(key, ()))))

def _state_needs_country(state: str) -> bool:
    folded = _normalize_location_value(state)
    return bool(folded and (folded in _HOMONYM_STATES or (get_macro_region(state) and _normalize_location_value(normalize_country(state)) == folded)))

def _country_mentioned(country: str, query: str) -> bool:
    if not query:
        return False
    folded_q = _normalize_location_value(query)
    if any(re.search(rf"\b{re.escape(tok)}\b", folded_q)
           for alias in (country, *(k for k, v in COUNTRY_ALIASES.items() if v == country))
           if (tok := _normalize_location_value(alias)) and (len(tok) > 2 or tok == "uk")):
        return True
    if country == "United States" and re.search(
        r"(?<![A-Za-z])u\.s\.(?![A-Za-z])|(?:(?:\b(?:or|and|in|the)\s+)|[,/&]\s*)us\b", query, re.IGNORECASE
    ):
        return True
    return any(normalize_country(m.group(0)) == country
               for m in re.finditer(r"(?<![A-Za-z])(?:[A-Z]\.){2,3}(?![A-Za-z])|\b[A-Z]{2,3}\b", query))

def _apply_extracted_location_granularity(filters: dict[str, Any], query: str = "") -> None:
    """Keep person cities with shared core metros; preserve company metro preference."""
    if filters.get("cities"):
        states = filters.get("states") or []
        countries = filters.get("countries") or []
        single_state = states[0] if len(states) == 1 else ""
        single_country = countries[0] if len(countries) == 1 else ""
        for field in ("states", "countries", "macro_regions"):
            filters.pop(field, None)
        for city in filters["cities"]:
            metros = unambiguous_metro_areas_for_city(
                city, state=single_state, country=single_country
            )
            for metro in metros:
                _add_unique(filters, "metro_areas", metro)
    elif filters.get("states"):
        raw_countries = _dedupe_strings([normalize_country(c) for c in (filters.get("countries") or []) if str(c).strip()])
        single_country = raw_countries[0] if len(raw_countries) == 1 else ""
        states = _dedupe_strings([expand_state(s, single_country) for s in (filters.get("states") or []) if str(s).strip()])
        kept_countries = [
            c for c in raw_countries
            if _country_mentioned(c, query) or not any(c in state_parent_countries(s) for s in states)
            or any(c in state_parent_countries(s) and _state_needs_country(s) for s in states)
        ]
        folded_q = _normalize_location_value(query)
        parent_macros = {_normalize_location_value(m) for s in states for c in state_parent_countries(s) if (m := get_macro_region(c))}
        kept_macros = [m for m in (filters.get("macro_regions") or []) if str(m).strip() and (_normalize_location_value(m) not in parent_macros or _macro_mentioned(m, folded_q))]
        for field, values in (("states", states), ("countries", kept_countries), ("macro_regions", kept_macros)):
            if values:
                filters[field] = values
            else:
                filters.pop(field, None)

    company_location = {
        field: filters[f"company_{field}"]
        for field in ("cities", "states", "metro_areas", "countries", "macro_regions")
        if filters.get(f"company_{field}")
    }
    if "cities" not in company_location:
        return
    preferred = prefer_metro_area_filters(company_location)
    if preferred == company_location:
        return
    for field in company_location:
        filters.pop(f"company_{field}")
    for field, values in preferred.items():
        filters[f"company_{field}"] = values


def _dedupe_strings(items: list[Any]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        value = str(item).strip()
        if not value:
            continue
        key = value.lower()
        if key not in seen:
            out.append(value)
            seen.add(key)
    return out


# Index seniority_band values use hyphens for these two bands — must match
# VALID_SENIORITY_BANDS in packs/indexing/primitives/enrich_roles_checkpointed.
_SENIORITY_CANONICAL = {
    "c_suite": "c-suite",
    "vice_president": "vice-president",
}


def _normalize_seniority_bands(items: list[Any]) -> list[str]:
    """Normalize prod/local seniority spellings to the index's canonical band values."""
    collapsed = [
        str(item).strip().lower().replace("-", "_").replace(" ", "_")
        for item in items or []
        if item not in (None, "")
    ]
    return _dedupe_strings([_SENIORITY_CANONICAL.get(item, item) for item in collapsed])


_LEADERSHIP_SENIORITY_BANDS = frozenset({"manager", "director", "vice-president", "c-suite"})

_BAND_EXISTING_TITLE_RES: dict[str, re.Pattern[str]] = {
    "vice-president": re.compile(r"\b(vp|vice\s+president|svp|evp)\b", re.IGNORECASE),
    "director": re.compile(r"\bdirector\b", re.IGNORECASE),
    "manager": re.compile(r"\bmanager\b", re.IGNORECASE),
    "c-suite": re.compile(
        r"\b(chief\s+\w+|cto|cfo|cmo|coo|cro|cpo|ciso|cio|ceo)\b", re.IGNORECASE
    ),
}

# Broad department-primary role_ids whose leadership titles naturally use the department noun
# (e.g. software_engineer -> "VP of Engineering", product_designer -> "VP of Design").
# Single specialist role_ids outside this set (e.g. hardware_engineer, qa_engineer, mobile_engineer,
# accountant) derive discipline-specific leadership titles instead of widening to the parent department.
_BROAD_DEPARTMENT_ROLE_IDS: frozenset[str] = frozenset({
    "researcher", "professor", "educator",
    "business_development", "partnerships", "corporate_development",
    "customer_success_manager", "customer_support",
    "data_scientist", "ml_engineer", "ai_engineer", "data_science_manager",
    "product_designer", "ux_designer", "ui_designer", "creative_director",
    "software_engineer", "engineering_manager", "chief_technology_officer", "technical_lead",
    "financial_analyst", "finance_manager", "chief_financial_officer",
    "physician", "healthcare_administrator",
    "venture_capitalist", "general_partner", "portfolio_manager",
    "attorney", "general_counsel",
    "marketing_manager", "growth_marketer", "chief_marketing_officer",
    "writer", "editor", "producer",
    "operations_manager", "chief_operating_officer",
    "hr_manager", "hr_coordinator",
    "product_manager", "chief_product_officer",
    "real_estate_developer", "real_estate_investor",
    "account_executive", "sales_manager", "sales_rep", "chief_revenue_officer",
    "security_engineer", "security_manager", "security_architect", "security_analyst",
    "strategist", "management_consultant",
})

_SPECIALIST_SUFFIXES: tuple[str, ...] = (
    "_engineer", "_designer", "_analyst", "_developer", "_specialist",
    "_coordinator", "_manager", "_architect", "_rep", "_assistant", "_clerk",
)

# Department -> canonical display function nouns used in real leadership job titles
# (derived from canonical_role_taxonomy.json's non-noise departments).
_DEPARTMENT_LEADERSHIP_NOUNS: dict[str, tuple[str, ...]] = {
    "academic_research": ("Research",),
    "business_dev": ("Business Development", "Partnerships"),
    "customer_success": ("Customer Success", "Customer Support"),
    "data_ml": ("Data Science", "Machine Learning", "AI"),
    "design": ("Design", "Product Design"),
    "engineering": ("Engineering",),
    "finance": ("Finance",),
    "healthcare": ("Clinical", "Medical"),
    "investing": ("Investments", "Investing"),
    "legal": ("Legal",),
    "marketing": ("Marketing", "Growth"),
    "media_content": ("Content", "Editorial"),
    "operations": ("Operations",),
    "people_hr": ("People", "Talent", "Recruiting"),
    "product": ("Product", "Product Management"),
    "real_estate": ("Real Estate",),
    "sales": ("Sales", "Revenue"),
    "security": ("Security", "Information Security"),
    "strategy": ("Strategy",),
}

# Explicit display nouns for specialist role_ids where simple suffix stripping isn't ideal.
_SPECIALIST_LEADERSHIP_NOUNS: dict[str, tuple[str, ...]] = {
    "qa_engineer": ("QA", "Quality Assurance"),
    "devops_engineer": ("DevOps", "Infrastructure"),
    "network_engineer": ("Network Engineering", "Infrastructure"),
    "it_support": ("IT",),
    "solutions_engineer": ("Solutions Engineering",),
    "support_engineer": ("Support Engineering", "Technical Support"),
    "developer_advocate": ("Developer Relations",),
    "accountant": ("Accounting",),
    "auditor": ("Audit",),
    "actuary": ("Actuarial",),
    "underwriter": ("Underwriting",),
    "recruiter": ("Recruiting", "Talent"),
    "data_analyst": ("Analytics", "Data"),
    "data_engineer": ("Data Engineering", "Data"),
    "ux_researcher": ("UX Research", "User Research"),
    "sales_operations": ("Sales Operations", "Revenue Operations"),
    "sales_engineer": ("Sales Engineering", "Solutions Engineering"),
    "enablement": ("Sales Enablement",),
    "marketing_ops": ("Marketing Operations",),
    "product_ops": ("Product Operations",),
    "compliance_analyst": ("Compliance",),
    "compliance_manager": ("Compliance",),
    "supply_chain": ("Supply Chain",),
    "logistics_manager": ("Logistics",),
}


def _specialist_nouns_for_role(role_id: str) -> tuple[str, ...]:
    if role_id in _SPECIALIST_LEADERSHIP_NOUNS:
        return _SPECIALIST_LEADERSHIP_NOUNS[role_id]
    base = role_id
    for suffix in _SPECIALIST_SUFFIXES:
        if base.endswith(suffix) and len(base) > len(suffix):
            stem = base[: -len(suffix)].replace("_", " ").strip().title()
            if suffix == "_engineer":
                return (stem, f"{stem} Engineering")
            if suffix == "_designer":
                return (f"{stem} Design", stem)
            return (stem,)
    label = role_id.replace("_", " ").strip().title()
    return (label,) if label else ()

_EXTRA_DEPARTMENT_CSUITE: dict[str, tuple[str, ...]] = {
    "security": ("Chief Information Security Officer", "CISO"),
}

_ROLE_FUNCTION_TO_DEPARTMENT: dict[str, str] = {
    "engineer": "engineering",
    "engineering": "engineering",
    "data_ml": "data_ml",
    "product": "product",
    "design": "design",
    "marketing": "marketing",
    "sales": "sales",
    "finance": "finance",
    "operations": "operations",
    "people_hr": "people_hr",
    "recruiting": "people_hr",
    "security": "security",
    "legal": "legal",
    "customer_success": "customer_success",
    "business_dev": "business_dev",
    "healthcare": "healthcare",
    "investing": "investing",
    "real_estate": "real_estate",
    "strategy": "strategy",
    "media_content": "media_content",
}

_ROLE_TO_DEPARTMENT_CACHE: dict[str, str] | None = None
_DEPARTMENT_CSUITE_CACHE: dict[str, list[str]] | None = None


def _load_taxonomy_lookups() -> tuple[dict[str, str], dict[str, list[str]]]:
    global _ROLE_TO_DEPARTMENT_CACHE, _DEPARTMENT_CSUITE_CACHE
    if _ROLE_TO_DEPARTMENT_CACHE is not None and _DEPARTMENT_CSUITE_CACHE is not None:
        return _ROLE_TO_DEPARTMENT_CACHE, _DEPARTMENT_CSUITE_CACHE
    role_to_dept: dict[str, str] = {}
    dept_csuite: dict[str, list[str]] = {
        dept: list(titles) for dept, titles in _EXTRA_DEPARTMENT_CSUITE.items()
    }
    data = json.loads(ROLE_TAXONOMY_PATH.read_text())
    csuite_by_role_id = {
        str(spec["role_id"]): list(spec["bm25"])
        for spec in CSUITE_EXPANSION.values()
    }
    for dept, info in (data.get("departments") or {}).items():
        if dept in ("noise", "general"):
            continue
        for fn in info.get("functions") or []:
            role_to_dept[str(fn)] = str(dept)
            if str(fn) in csuite_by_role_id:
                dept_csuite.setdefault(str(dept), []).extend(csuite_by_role_id[str(fn)])
    _ROLE_TO_DEPARTMENT_CACHE = role_to_dept
    _DEPARTMENT_CSUITE_CACHE = {dept: _dedupe_strings(titles) for dept, titles in dept_csuite.items()}
    return role_to_dept, _DEPARTMENT_CSUITE_CACHE


def _bands_missing_leadership_terms(
    active_leader_bands: list[str],
    existing_bm25: list[str],
    *,
    required_nouns: tuple[str, ...] | None = None,
) -> list[str]:
    """Return only leadership bands that are not already represented in existing_bm25.

    When `required_nouns` is set (strict single-specialist role), a band is only considered
    already covered if an existing query contains BOTH the band token AND one of the
    specialist discipline nouns (e.g. "VP of Engineering" does NOT satisfy hardware_engineer).
    """
    missing: list[str] = []
    noun_res = [re.compile(rf"\b{re.escape(n)}\b", re.IGNORECASE) for n in (required_nouns or ()) if n]
    for band in active_leader_bands:
        pat = _BAND_EXISTING_TITLE_RES.get(band)
        if pat:
            covered = any(
                pat.search(str(q)) and (not noun_res or any(nr.search(str(q)) for nr in noun_res))
                for q in existing_bm25
            )
            if covered:
                continue
        missing.append(band)
    return missing


def leadership_title_phrases(
    filters: dict[str, Any],
    *,
    bands_override: list[str] | None = None,
) -> list[str]:
    """Derive canonical leadership title phrases when leadership seniority is active.

    Real VP/Director/Manager titles typically use the function or department noun
    ("VP of Engineering", "Vice President of Engineering", "Director of Design", "VP of QA")
    rather than the IC noun ("Software Engineer", "Product Designer", "QA Engineer").
    Specialist role_ids use their own discipline nouns rather than widening to the whole
    parent department.
    """
    raw_bands = (
        list(bands_override)
        if bands_override is not None
        else [
            str(b.get("id") if isinstance(b, dict) else b).strip().lower().replace("_", "-")
            for b in (filters.get("seniority_bands") or [])
            if b
        ]
    )
    active_leader_bands = [b for b in raw_bands if b in _LEADERSHIP_SENIORITY_BANDS]
    if not active_leader_bands:
        return []
    if str(filters.get("role_function") or "").lower() == "founder":
        return []

    role_to_dept, dept_csuite = _load_taxonomy_lookups()
    role_ids = [
        str(raw_rid.get("id") if isinstance(raw_rid, dict) else raw_rid).strip().lower()
        for raw_rid in [*(filters.get("role_agent_ids") or []), *(filters.get("role_ids") or [])]
        if raw_rid
    ]

    # Decide between specialist discipline nouns vs broad department nouns:
    # - Single specialist role_id not in _BROAD_DEPARTMENT_ROLE_IDS -> preserve specialty
    #   (e.g. hardware_engineer + VP -> "VP of Hardware", NOT generic "VP of Engineering").
    # - Broad department role_id(s), or multi-discipline queries spanning 2+ roles in a
    #   department (e.g. generic "engineers with industrial automation experience" resolving
    #   process/electrical/robotics/systems engineers) -> use department leadership nouns.
    unique_role_ids = list(dict.fromkeys(role_ids))
    broad_depts: list[str] = []
    specialist_groups: list[tuple[str | None, tuple[str, ...]]] = []
    for rid in unique_role_ids:
        dept = role_to_dept.get(rid)
        if rid in _BROAD_DEPARTMENT_ROLE_IDS:
            if dept and dept in _DEPARTMENT_LEADERSHIP_NOUNS and dept not in broad_depts:
                broad_depts.append(dept)
        else:
            nouns = _specialist_nouns_for_role(rid)
            if nouns:
                specialist_groups.append((dept, nouns))

    noun_groups: list[tuple[str | None, tuple[str, ...]]] = []
    if len(unique_role_ids) == 1 and specialist_groups and not broad_depts:
        # Strict single-specialist query: never widen to the whole parent department.
        noun_groups.append((None, specialist_groups[0][1]))
    elif specialist_groups and not broad_depts and len({d for d, _ in specialist_groups if d}) > 1:
        # Cross-department specialists: keep each specialty explicit.
        noun_groups.extend((None, nouns) for _, nouns in specialist_groups[:3])
    else:
        departments: list[str] = list(broad_depts)
        for dept, _ in specialist_groups:
            if dept and dept in _DEPARTMENT_LEADERSHIP_NOUNS and dept not in departments:
                departments.append(dept)
        for raw_dept in filters.get("role_departments") or []:
            dept = str(raw_dept.get("id") if isinstance(raw_dept, dict) else raw_dept).strip().lower()
            if dept in _DEPARTMENT_LEADERSHIP_NOUNS and dept not in departments:
                departments.append(dept)
        if not departments:
            rf = str(filters.get("role_function") or "").strip().lower()
            mapped = _ROLE_FUNCTION_TO_DEPARTMENT.get(rf)
            if mapped and mapped in _DEPARTMENT_LEADERSHIP_NOUNS:
                departments.append(mapped)
        for dept in departments[:3]:
            noun_groups.append((dept, _DEPARTMENT_LEADERSHIP_NOUNS[dept]))

    if not noun_groups:
        return []

    phrases: list[str] = []
    for dept, nouns in noun_groups:
        primary = nouns[0]
        if "vice-president" in active_leader_bands:
            phrases.extend([
                f"VP of {primary}",
                f"Vice President of {primary}",
                f"VP {primary}",
                f"Head of {primary}",
            ])
            for extra in nouns[1:3]:
                phrases.extend([f"VP of {extra}", f"Head of {extra}"])
        if "director" in active_leader_bands:
            phrases.extend([f"Director of {primary}", f"Head of {primary}"])
            for extra in nouns[1:3]:
                phrases.append(f"Director of {extra}")
        if "manager" in active_leader_bands:
            phrases.extend([f"{primary} Manager", f"Head of {primary}"])
            for extra in nouns[1:3]:
                phrases.append(f"{extra} Manager")
        if "c-suite" in active_leader_bands and dept:
            phrases.extend(dept_csuite.get(dept, [])[:4])
    return _dedupe_strings(phrases)


def apply_leadership_role_keywords(filters: dict[str, Any], *, rebuild_patterns: bool = True) -> list[str]:
    """Ensure leadership title phrases are present in bm25_queries and role_core_patterns.

    - Only injects phrases for leadership bands not already represented in bm25_queries.
    - When only leadership seniority bands are active, places leadership phrases ahead of
      base IC phrases so they stay inside the API's BM25 query cap.
    - When both IC and leadership bands are active, keeps up to 3 base IC phrases first so
      neither IC nor leadership titles are starved (even across repeated edits).
    - Preserves all existing role_core_patterns verbatim and appends patterns only for newly
      added phrases so existing cluster/title matches are never lost.
    """
    existing_bm25 = list(filters.get("bm25_queries") or filters.get("role_bm25_queries") or [])
    if not existing_bm25 and not filters.get("role_core_patterns"):
        return []
    raw_bands = [
        str(b.get("id") if isinstance(b, dict) else b).strip().lower().replace("_", "-")
        for b in (filters.get("seniority_bands") or [])
        if b
    ]
    active_leader_bands = [b for b in raw_bands if b in _LEADERSHIP_SENIORITY_BANDS]
    if not active_leader_bands:
        return []

    all_leader_phrases = leadership_title_phrases(filters, bands_override=active_leader_bands)
    if not all_leader_phrases:
        return []

    # For strict single-specialist roles, require existing leadership terms to actually mention
    # that specialty (so generic "VP of Engineering" does not suppress "VP of Hardware").
    role_ids = list(dict.fromkeys(
        str(raw_rid.get("id") if isinstance(raw_rid, dict) else raw_rid).strip().lower()
        for raw_rid in [*(filters.get("role_agent_ids") or []), *(filters.get("role_ids") or [])]
        if raw_rid
    ))
    specialist_required_nouns = (
        _specialist_nouns_for_role(role_ids[0])
        if len(role_ids) == 1 and role_ids[0] not in _BROAD_DEPARTMENT_ROLE_IDS
        else None
    )
    missing_bands = _bands_missing_leadership_terms(
        active_leader_bands,
        existing_bm25,
        required_nouns=specialist_required_nouns,
    )
    phrases_to_add = (
        leadership_title_phrases(filters, bands_override=missing_bands)
        if missing_bands
        else []
    )
    existing_lower = {str(q).strip().lower() for q in existing_bm25}
    added = [phrase for phrase in phrases_to_add if phrase.lower() not in existing_lower]

    leader_set_lower = {p.lower() for p in all_leader_phrases}
    non_leader_existing = [q for q in existing_bm25 if str(q).strip().lower() not in leader_set_lower]
    leader_existing = [q for q in existing_bm25 if str(q).strip().lower() in leader_set_lower]
    leader_ordered = _dedupe_strings([*added, *leader_existing])

    has_non_leader_band = any(b not in _LEADERSHIP_SENIORITY_BANDS for b in raw_bands)
    if has_non_leader_band:
        merged = _dedupe_strings([*non_leader_existing[:3], *leader_ordered, *non_leader_existing[3:]])
    else:
        merged = _dedupe_strings([*leader_ordered, *non_leader_existing])

    if merged != existing_bm25:
        filters["bm25_queries"] = merged
        if "role_bm25_queries" in filters:
            filters["role_bm25_queries"] = merged

    if rebuild_patterns and added:
        existing_patterns = list(filters.get("role_core_patterns") or [])
        if existing_patterns:
            added_patterns = role_core_patterns_from_bm25(added)
            existing_regexes = {str(p.get("regex") or "") for p in existing_patterns if isinstance(p, dict)}
            for pat in added_patterns:
                if pat["regex"] not in existing_regexes:
                    existing_patterns.append(pat)
            filters["role_core_patterns"] = existing_patterns
        else:
            filters["role_core_patterns"] = role_core_patterns_from_bm25(merged)
    return added


def injected_role_titles(role_ids: list[str]) -> list[str]:
    return sorted({title for role_id in role_ids for title in ROLE_ID_TITLE_INJECTIONS.get(role_id, [])})


def role_core_patterns_from_bm25(queries: list[str]) -> list[dict[str, Any]]:
    examples: list[str] = []
    seen: set[str] = set()
    for query in queries:
        phrase = str(query)
        if len(phrase) < 3:
            continue
        key = phrase.lower()
        if key not in seen:
            examples.append(phrase)
            seen.add(key)

    if len(examples) > 1:
        lowered = [phrase.lower() for phrase in examples]
        keep = []
        for idx, phrase in enumerate(examples):
            candidate = lowered[idx]
            covered = any(other != candidate and " " in other and other in candidate for other in lowered)
            if not covered:
                keep.append(phrase)
        examples = keep or examples

    if not examples:
        return []
    escaped = [re.escape(phrase.lower()) for phrase in examples]
    return [{"regex": "\\b(" + "|".join(escaped) + ")\\b", "examples": examples[:15]}]


def _apply_role_expansion_parity(filters: dict[str, Any], query: str) -> None:
    """Apply prod-compatible deterministic role expansion to local query output.

    Drives founder and C-suite shortcuts purely from Phase-1 LLM `role_ids`
    (matching Cloud's `entity_mapper_v2._resolve_role_shortcut` with zero raw-query
    regex overrides), plus canonical BM25 aliases, role function, and regex preview
    patterns.
    """
    role_ids = _dedupe_strings(filters.get("role_ids") or [])
    is_founder, csuite_expansions = _resolve_role_shortcut(role_ids)
    is_csuite = bool(csuite_expansions) and not is_founder

    if is_founder:
        csuite_bm25 = [bm25 for spec in csuite_expansions for bm25 in spec["bm25"]]
        # Cloud: founder role_id plus any C-suite ids named (founder CEOs whose
        # title lacks "founder").
        filters["role_ids"] = _dedupe_strings(["founder", *[spec["role_id"] for spec in csuite_expansions]])
        filters["bm25_queries"] = _dedupe_strings([*(filters.get("bm25_queries") or []), *FOUNDER_BM25_QUERIES, *csuite_bm25])
        if len(str(filters.get("semantic_query") or "")) < 80:
            filters["semantic_query"] = FOUNDER_SEMANTIC_QUERY
        filters["role_function"] = "founder"
        filters.pop("seniority_bands", None)
    elif is_csuite:
        display_values = [spec["display"] for spec in csuite_expansions]
        filters["csuite_shortcut_role_id"] = csuite_expansions[0]["role_id"]
        filters["role_ids"] = _dedupe_strings([spec["role_id"] for spec in csuite_expansions])
        # Cloud replaces the role keywords with the C-suite aliases and pins
        # seniority to c-suite rather than merging with the agent's.
        filters["bm25_queries"] = _dedupe_strings([bm25 for spec in csuite_expansions for bm25 in spec["bm25"]])
        filters["seniority_bands"] = ["c-suite"]
        if len(str(filters.get("semantic_query") or "")) < 80:
            filters["semantic_query"] = (
                f"Executive leader serving as {', '.join(display_values)}, responsible for strategic direction, "
                "organizational leadership, senior decision-making, cross-functional execution, and accountability "
                "for company or department outcomes. Profile evidence should include a current or past C-suite title."
            )
        filters["role_function"] = "leader"

    else:
        # Cloud's V2 extractor emits role_ids only for the founder and C-suite
        # shortcuts; any other ids the role agent picked stay internal (title
        # injections below) and never reach the search as a filter, because
        # they were too narrow. Drop them here so local search matches.
        filters.pop("role_ids", None)
        if role_ids:
            # Not a filter: scopes local title clustering like cloud's agent ids.
            filters["role_agent_ids"] = role_ids
        role_function = _derive_role_function(role_ids, filters.get("role_departments") or [])
        if role_function and not filters.get("role_function"):
            # Cloud picks union-mode adjacency queries by role_function.
            filters["role_function"] = role_function

    agent_and_shortcut_ids = _dedupe_strings([*role_ids, *(filters.get("role_ids") or [])])
    injected_titles = injected_role_titles(agent_and_shortcut_ids)
    if injected_titles:
        filters["bm25_queries"] = _dedupe_strings([*(filters.get("bm25_queries") or []), *injected_titles])

    if filters.get("bm25_queries") and not filters.get("role_core_patterns"):
        seniority_prefixes = re.compile(
            r"^(senior|staff|lead|principal|junior|founding|head of|director of|"
            r"vp of|associate|intern|executive|managing|group)\s+",
            re.IGNORECASE,
        )
        phrases = [re.split(r"[|,]", seniority_prefixes.sub("", title).strip())[0].strip()
                   for title in filters["bm25_queries"]]
        filters["role_core_patterns"] = role_core_patterns_from_bm25(phrases)
    apply_leadership_role_keywords(filters, rebuild_patterns=True)


def _add_unique(filters: dict[str, Any], key: str, value: str) -> None:
    values = list(filters.get(key) or [])
    if value not in values:
        values.append(value)
    filters[key] = values


def _expand_city_filter_aliases(cities: list[Any]) -> list[str]:
    expanded: list[str] = []
    for city in cities:
        name = str(city).strip()
        if not name:
            continue
        aliases = CITY_FILTER_ALIASES.get(name.lower())
        candidates = aliases if aliases else expand_city_variants(name)
        for value in candidates or [name]:
            if value not in expanded:
                expanded.append(value)
    return expanded


def _alias_token_pattern(alias: str) -> str:
    return re.escape(alias).replace(r"\ ", r"\s+")


def _apply_location_alias_fallback(filters: dict[str, Any], query: str) -> None:
    """Deterministically recover common city abbreviations missed by extraction."""
    q = " ".join(query.lower().split())
    company_nouns = "|".join(COMPANY_LOCATION_NOUNS)
    person_prefixes = "|".join(re.escape(prefix).replace(r"\ ", r"\s+") for prefix in PERSON_LOCATION_PREFIXES)
    shared_aliases = load_location_mapping().get("city_aliases") or {}
    fallback_aliases = {
        "sf": shared_aliases.get("sf", "San Francisco"),
        "s.f.": shared_aliases.get("sf", "San Francisco"),
        "nyc": "New York City",
    }
    for alias, city in fallback_aliases.items():
        token = _alias_token_pattern(alias)
        company_prefix = rf"\b{token}\s+(?:{company_nouns})\b"
        company_suffix = rf"\b(?:{company_nouns})\s+(?:in|based\s+in|located\s+in)\s+{token}\b"
        person_suffix = rf"\b(?:{person_prefixes})\s+{token}\b"

        if re.search(company_prefix, q) or re.search(company_suffix, q):
            _add_unique(filters, "company_cities", city)
        elif re.search(person_suffix, q):
            _add_unique(filters, "cities", city)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def expand_query_parallel(
    query: str,
    *,
    api_key: str | None = None,
    api_base: str | None = None,
    model_override: str | None = None,
    reasoning_effort: str | None = None,
    prompts_override: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Run all extractors in parallel and merge results.

    Returns the same shape as the single-prompt expand_search_request:
    {
        "intent_type": "role_search",
        "source_type": "query",
        "normalized_query": "...",
        "vertical": "people_by_role",
        "role_search_filters": { ... },
        "notes": [...],
        "extractor_timings": { ... }
    }
    """
    key = api_key or os.environ.get("OPENAI_API_KEY", "")
    client = make_async_openai_client(key, api_base)

    # Load prompts
    prompts = prompts_override or load_prompt_bundle()

    # Fan out all extractors in parallel
    started = time.monotonic()
    timings: dict[str, float] = {}

    async def timed_extract(name: str) -> dict[str, Any]:
        t0 = time.monotonic()
        if name == "trait_generation":
            result = await generate_pond_traits(
                client,
                query,
                system_prompt=prompts[name],
                model=model_override or models.SEARCH_EXTRACTORS.get(name),
                reasoning_effort=reasoning_effort,
            )
        else:
            result = await _extract(
                client, name, prompts[name], query,
                model=model_override or models.SEARCH_EXTRACTORS.get(name),
                reasoning_effort=reasoning_effort,
            )
        if name == "interaction":
            try:
                result = {key: int(result[key]) for key in INTERACTION_FIELDS if result.get(key) is not None}
            except Exception as e:
                logger.error(f"[{name}] extraction failed: {e}")
                result = {}
        timings[name] = round(time.monotonic() - t0, 3)
        return result

    role, company, location, education, temporal, seniority, social, traits, adjacency, interaction = await asyncio.gather(
        timed_extract("role"),
        timed_extract("company"),
        timed_extract("location"),
        timed_extract("education"),
        timed_extract("temporal"),
        timed_extract("seniority"),
        timed_extract("social"),
        timed_extract("trait_generation"),
        timed_extract("company_adjacency"),
        timed_extract("interaction"),
    )

    total_ms = int((time.monotonic() - started) * 1000)

    if traits.get("person_name"):
        return {
            "intent_type": "person_lookup",
            "person_name": traits["person_name"],
            "source_type": "query",
            "normalized_query": query,
            "vertical": "people",
            "role_search_filters": {},
            "traits": [],
            "has_domain_intent": False,
            "notes": [],
            "extractor_timings": timings,
            "total_ms": total_ms,
        }

    # Merge
    filters = _merge(role, company, location, education, temporal, seniority, social, query)
    if adjacency.get("has_sector_context") and adjacency.get("adjacency_queries"):
        filters["company_adjacency_queries"] = adjacency["adjacency_queries"]
    filters.update(interaction)

    # Extract traits and has_domain_intent from trait generator.
    # Deterministically enable domain intent when soft industry/domain company
    # signals are present without explicit named companies or investor filters,
    # so callers keep company_signal and domain union retrieval enabled.
    generated_traits = traits.get("traits") or []
    has_soft_domain_company = bool(
        (filters.get("company_semantic_queries") or filters.get("sector_types"))
        and not filters.get("company_names")
        and not filters.get("company_ids")
        and not filters.get("investor_names")
        and not filters.get("investors")
    )
    has_domain_intent = bool(traits.get("has_domain_intent", False) or has_soft_domain_company)
    # Keep the flag in the executable filter object for existing search-mode
    # consumers, and at the top level for parity with production /expand.
    filters["has_domain_intent"] = has_domain_intent

    return {
        "intent_type": "role_search",
        "source_type": "query",
        "normalized_query": query,
        "vertical": "people_by_role",
        "role_search_filters": filters,
        "traits": generated_traits,
        "has_domain_intent": has_domain_intent,
        "notes": [],
        "extractor_timings": timings,
        "total_ms": total_ms,
    }
