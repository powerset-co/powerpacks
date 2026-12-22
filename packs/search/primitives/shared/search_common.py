"""Backend-neutral search helpers shared by local DuckDB and TurboPuffer pipelines."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import search_result_merge
from powerpacks_contracts import TURBOPUFFER_FILTER_OPERATORS

from packs.search.core.location import (
    city_state_country_aliases,
    expand_city_variants,
    expand_metro_variants,
    expand_regions,
    metro_suburb_fallbacks,
)


K_RRF = 60
TOKEN_RE = re.compile(r"[a-z0-9]+")
ARRAY_FILTER_FIELDS = {"metro_areas", "allowed_operator_ids", "role_ids"}
LOCATION_FIELDS = ["city", "state", "country", "macro_region", "metro_areas"]
BASE_ID_BATCH_SIZE = int(os.getenv("POWERPACKS_SEARCH_BASE_ID_BATCH_SIZE", "500"))
BASE_ID_BATCH_MIN = int(os.getenv("POWERPACKS_SEARCH_BASE_ID_BATCH_MIN", "501"))
BASE_ID_BATCH_CONCURRENCY = int(os.getenv("POWERPACKS_SEARCH_BASE_ID_BATCH_CONCURRENCY", "8"))
SEARCH_ONLY = "SEARCH_ONLY"
COMPANY_INTERSECTION = "COMPANY_INTERSECTION"
COMPANY_UNION = "COMPANY_UNION"
ADJACENCY_LIMIT = int(os.getenv("POWERPACKS_COMPANY_ADJACENCY_LIMIT", "1000"))
ADJACENCY_EXCLUDE_SENIORITY = ["entry", "trainee"]
ROLE_ADJACENCY_MAP_PATH = Path(__file__).resolve().parents[2] / "data" / "roles" / "role_adjacency.opus.json"
_ROLE_ADJACENCY_MAP: dict[str, list[str]] | None = None
ADJACENCY_QUERIES: dict[tuple[str | None, str | None], list[str]] = {
    ("engineer", "leader"): [
        "CTO", "Chief Technology Officer", "VP of Engineering", "VP Engineering",
        "Vice President of Engineering", "Director of Engineering", "Engineering Director",
        "Head of Engineering", "Engineering Manager", "Senior Engineering Manager",
        "Chief Architect", "Principal Architect",
    ],
    ("engineer", "ic"): [
        "Staff Engineer", "Staff Software Engineer", "Principal Engineer", "Principal Software Engineer",
        "Distinguished Engineer", "Technical Lead", "Data Scientist", "Research Scientist",
        "Machine Learning Engineer", "ML Engineer", "Engineering Manager",
    ],
    ("engineer", None): [
        "CTO", "Chief Technology Officer", "VP of Engineering", "VP Engineering",
        "Director of Engineering", "Engineering Director", "Head of Engineering",
        "Data Scientist", "Research Scientist", "Machine Learning Engineer", "Staff Engineer",
        "Principal Engineer", "Technical Lead", "Staff Software Engineer", "Engineering Manager",
    ],
    ("data_ml", "leader"): [
        "Chief Data Officer", "CDO", "CTO", "Chief Technology Officer", "VP of Data",
        "VP of Data Science", "VP Data", "VP of Analytics", "Director of Data Science",
        "Director of Analytics", "Director of Machine Learning", "Head of Data Science",
        "Head of Data", "Head of AI",
    ],
    ("data_ml", "ic"): [
        "Staff Data Scientist", "Principal Data Scientist", "Research Scientist", "Applied Scientist",
        "Machine Learning Engineer", "ML Engineer", "Senior Data Engineer", "Platform Engineer",
        "Software Engineer", "Data Engineer",
    ],
    ("data_ml", None): [
        "CTO", "Chief Data Officer", "VP of Data Science", "VP Data", "Director of Data Science",
        "Head of Data Science", "Head of Data", "Head of AI", "Data Engineer", "ML Engineer",
        "Machine Learning Engineer", "Research Scientist", "Applied Scientist",
    ],
    ("product", "leader"): [
        "CPO", "Chief Product Officer", "VP of Product", "VP Product", "Vice President of Product",
        "Director of Product", "Product Director", "Head of Product", "General Manager",
        "CTO", "Chief Technology Officer",
    ],
    ("product", "ic"): [
        "Senior Product Manager", "Staff Product Manager", "Technical Program Manager",
        "Program Manager", "Product Designer", "UX Lead", "Engineering Manager", "Product Analyst",
    ],
    ("product", None): [
        "CPO", "Chief Product Officer", "VP of Product", "VP Product", "Director of Product",
        "Product Director", "Head of Product", "Engineering Manager", "Technical Program Manager",
        "Program Manager", "UX Lead", "Design Director", "Head of Design", "Product Designer",
    ],
    ("founder", None): [
        "CTO", "Chief Technology Officer", "VP of Engineering", "VP Engineering",
        "Director of Engineering", "Head of Product", "Head of Growth", "Chief of Staff", "COO",
    ],
    ("marketing", "leader"): [
        "CMO", "Chief Marketing Officer", "VP of Marketing", "VP Marketing",
        "Director of Marketing", "Head of Marketing", "VP of Growth", "Head of Growth",
        "Chief Revenue Officer", "CRO",
    ],
    ("marketing", "ic"): [
        "Senior Marketing Manager", "Growth Lead", "Demand Generation Manager", "Content Lead",
        "Brand Manager", "Product Marketing Manager", "Marketing Analyst",
    ],
    ("marketing", None): [
        "CMO", "Chief Marketing Officer", "VP of Marketing", "VP Marketing", "Director of Marketing",
        "Head of Marketing", "Growth Lead", "Demand Generation Manager", "Content Lead", "Brand Manager",
    ],
    ("sales", "leader"): [
        "CRO", "Chief Revenue Officer", "VP of Sales", "VP Sales", "Vice President of Sales",
        "Director of Sales", "Head of Sales", "VP of Business Development", "Head of Business Development",
    ],
    ("sales", None): [
        "CRO", "Chief Revenue Officer", "VP of Sales", "VP Sales", "Director of Sales",
        "Head of Sales", "Account Executive", "Sales Manager",
    ],
    ("leader", None): [
        "CTO", "CEO", "COO", "CPO", "CFO", "Chief Executive Officer",
        "Chief Technology Officer", "Chief Operating Officer", "Chief Product Officer",
        "Founder", "Co-Founder", "Cofounder", "VP of Engineering", "VP Engineering",
        "VP of Product", "VP Product", "Director of Engineering", "Engineering Director",
        "Director of Product", "General Manager", "Chief of Staff",
    ],
    (None, "leader"): [
        "CTO", "CEO", "COO", "CPO", "CFO", "Chief Executive Officer",
        "Chief Technology Officer", "Founder", "Co-Founder", "VP of Engineering",
        "VP Engineering", "VP of Product", "VP Product", "Director of Engineering",
        "Engineering Director", "Director of Product", "General Manager", "Chief of Staff",
    ],
    (None, "ic"): [
        "Staff Engineer", "Staff Software Engineer", "Principal Engineer", "Data Scientist",
        "Research Scientist", "Senior Product Manager", "Technical Lead", "Engineering Manager",
    ],
    (None, None): [
        "CTO", "CEO", "Chief Technology Officer", "Chief Executive Officer", "VP of Engineering",
        "VP Engineering", "Director of Engineering", "Data Scientist", "Research Scientist",
        "Staff Engineer", "Principal Engineer", "Product Manager", "Engineering Manager",
    ],
}

NON_OPERATIONAL_PATTERN = re.compile(
    r"\binvestor\b|\bboard\b|\badvisor\b|\badvisory\b|\bventure partner\b|"
    r"\blimited partner\b|\bgeneral partner\b|^mentor$|^volunteer\b",
    re.IGNORECASE,
)
RESCUE_OPERATIONAL_PATTERN = re.compile(
    r"\bfounder\b|\bco-?founder\b|\bcofounder\b|\bceo\b|\bcto\b|\bcoo\b|\bcpo\b|\bcfo\b|"
    r"\bchief\b|\bpresident\b|\bhead of\b|\bdirector of\b|\bvp of\b|\bvice president\b|"
    r"\bengineer\b|\bscientist\b|\bdeveloper\b|\bmanager\b",
    re.IGNORECASE,
)

def load_env_file(path: Path | None) -> None:
    if not path or not path.exists():
        return
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def ensure_snowballstemmer() -> None:
    try:
        __import__("snowballstemmer")
        return
    except ModuleNotFoundError:
        raise RuntimeError("Missing required package: snowballstemmer. Run bin/setup-python.")


def stemmer() -> Any:
    ensure_snowballstemmer()
    import snowballstemmer

    return snowballstemmer.stemmer("english")


def phrase_query_tokenize(text: str) -> list[str]:
    stems = [stemmer().stemWord(token) for token in TOKEN_RE.findall(text.lower())]
    return [" ".join(stems)] if stems else []


def word_tokenize(text: str) -> list[str]:
    tokens = TOKEN_RE.findall(text.lower())
    result = list(tokens)
    for idx in range(len(tokens) - 1):
        result.append(f"{tokens[idx]} {tokens[idx + 1]}")
    return result


def bm25_queries_per_field(queries: list[str]) -> dict[str, list[str]]:
    phrase_tokens: list[str] = []
    word_tokens: list[str] = []
    for query in queries:
        phrase_tokens.extend(phrase_query_tokenize(query))
        word_tokens.extend(word_tokenize(query))
    result: dict[str, list[str]] = {}
    if phrase_tokens:
        result["phrase_tokens"] = list(dict.fromkeys(phrase_tokens))
    if word_tokens:
        result["word_tokens"] = list(dict.fromkeys(word_tokens))
    return result


def _trait_value(trait: Any, key: str) -> str:
    if isinstance(trait, dict):
        return str(trait.get(key) or "").strip().lower()
    return str(getattr(trait, key, "") or "").strip().lower()


def _temporal_from_traits(traits: list[Any], meaning: str) -> bool | None:
    matching = [trait for trait in traits if _trait_value(trait, "meaning") == meaning]
    if not matching:
        return None
    non_all = {_trait_value(trait, "temporal") for trait in matching if _trait_value(trait, "temporal") != "all"}
    if non_all == {"current"}:
        return True
    if non_all == {"past"}:
        return False
    return None


def _single_trait_temporal(traits: list[Any]) -> bool | None:
    if len(traits) != 1:
        return None
    temporal = _trait_value(traits[0], "temporal")
    if temporal == "current":
        return True
    if temporal == "past":
        return False
    return None


def _derive_role_current_from_traits(traits: list[Any]) -> bool | None:
    single = _single_trait_temporal(traits)
    if single is not None:
        return single
    role_temporal = _temporal_from_traits(traits, "role")
    if role_temporal is not None:
        return role_temporal
    company_temporal = _temporal_from_traits(traits, "company")
    role_and_company = [trait for trait in traits if _trait_value(trait, "meaning") in {"role", "company"}]
    if company_temporal is not None and len(role_and_company) == len([trait for trait in traits if _trait_value(trait, "meaning") == "company"]):
        return company_temporal
    return None


def _derive_company_current_from_traits(traits: list[Any]) -> bool | None:
    single = _single_trait_temporal(traits)
    if single is not None:
        return single
    company_temporal = _temporal_from_traits(traits, "company")
    if company_temporal is not None:
        return company_temporal
    # If any non-role trait (e.g. "Industrial automation experience: all") is all-time,
    # do NOT copy a current role trait onto is_current_company — past companies must stay eligible.
    if any(
        _trait_value(trait, "meaning") not in {"role", "location"}
        and _trait_value(trait, "temporal") == "all"
        for trait in traits
    ):
        return None
    role_temporal = _temporal_from_traits(traits, "role")
    role_and_company = [trait for trait in traits if _trait_value(trait, "meaning") in {"role", "company"}]
    if role_temporal is not None and len(role_and_company) == len([trait for trait in traits if _trait_value(trait, "meaning") == "role"]):
        return role_temporal
    return None


def apply_trait_currentness(filters: dict[str, Any], traits: Any) -> dict[str, Any]:
    """Derive is_current_role / is_current_company from trait temporals.

    Trait temporals are the extractor's source of truth for currentness: when
    traits exist they replace any extractor-emitted is_current_* flags (the
    same semantics role_payload_from_state has always applied on the state
    path). Returns a new dict; *filters* is not mutated.
    """
    out = dict(filters)
    if not isinstance(traits, list) or not traits:
        return out
    out.pop("is_current_role", None)
    out.pop("is_current_company", None)
    role_current = _derive_role_current_from_traits(traits)
    company_current = _derive_company_current_from_traits(traits)
    if role_current is not None:
        out["is_current_role"] = role_current
    if company_current is not None:
        out["is_current_company"] = company_current
    return out


def row_attrs(row: Any, include_attributes: list[str]) -> dict[str, Any]:
    attrs: dict[str, Any] = {"id": str(row.id)}
    extra = getattr(row, "model_extra", {}) or {}
    for key in include_attributes:
        if key in extra:
            attrs[key] = extra[key]
        else:
            attrs[key] = getattr(row, key, None)
    return attrs


def validate_filter_tuple(value: Any) -> None:
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError(f"invalid TurboPuffer filter tuple: {value!r}")
    if value[0] in {"And", "Or"}:
        if not isinstance(value[1], list):
            raise ValueError(f"{value[0]} filter must contain a list of clauses")
        for clause in value[1]:
            validate_filter_tuple(clause)
        return
    if len(value) < 3:
        raise ValueError(f"invalid TurboPuffer filter tuple: {value!r}")
    field, op = str(value[0]), str(value[1])
    allowed_ops = TURBOPUFFER_FILTER_OPERATORS.get(field)
    if not allowed_ops:
        raise ValueError(f"unsupported TurboPuffer filter field: {field}")
    if op not in allowed_ops:
        raise ValueError(f"unsupported operator {op!r} for field {field!r}; allowed={allowed_ops}")


def filter_expression_to_tuple(expr: dict[str, Any] | None) -> tuple | None:
    if not expr:
        return None
    op = expr.get("op")
    if op in {"And", "Or"}:
        clauses = [filter_expression_to_tuple(clause) for clause in expr.get("clauses", [])]
        clauses = [clause for clause in clauses if clause is not None]
        if not clauses:
            return None
        result = clauses[0] if len(clauses) == 1 else (op, clauses)
        validate_filter_tuple(result)
        return result
    field = expr.get("field")
    operator = expr.get("op")
    result = (field, operator, expr.get("value"))
    validate_filter_tuple(result)
    return result


def comparison(field: str, op: str, value: Any) -> tuple:
    result = (field, op, value)
    validate_filter_tuple(result)
    return result


def detects_founder_shortcut(payload: dict[str, Any]) -> bool:
    # Role intent is owned by query extraction: network-search-api takes
    # role_ids only from LLM extraction and never re-detects roles from
    # keyword text, so a free-text fallback here can misread corpus-derived
    # keywords (e.g. a clustered "Founder & CEO (...)" title) as operator
    # intent. Canonical role_ids are the only founder signal.
    role_ids = {str(value).lower() for value in payload.get("role_ids") or []}
    return bool(role_ids & {"founder", "cofounder", "co-founder"})


def shortcut_role_id_filter(payload: dict[str, Any]) -> list[str]:
    # Deployed network-search-api expand rarely emits role_ids, so prod's hard
    # role_ids filter effectively only ever carries founder/c-suite shortcut
    # roles. Precise role_ids from role_agent_v2-style extraction stay in the
    # payload for shortcut detection and title clustering, but only shortcut
    # roles become a hard retrieval filter. The company-union adjacency stage
    # deliberately filters by adjacent role_ids and opts back in via
    # role_ids_hard_filter.
    role_ids = payload.get("role_ids") or []
    if payload.get("role_ids_hard_filter"):
        return list(role_ids)
    shortcut_ids = {"founder", "cofounder", "co-founder"}
    # C-suite roles only gate retrieval when compilation marked the user's
    # explicitly requested role; extraction freely adds
    # c-suite role_ids to leaders-style queries where a hard gate is wrong.
    csuite_id = str(payload.get("csuite_shortcut_role_id") or "").lower()
    if csuite_id:
        shortcut_ids.add(csuite_id)
    return [rid for rid in role_ids if str(rid).lower() in shortcut_ids]


def location_filter_from_payload(payload: dict[str, Any], mapping: list[tuple[str, str, str]]) -> tuple | None:
    clauses: list[tuple] = []
    populated_families: set[str] = set()
    countries = payload.get("countries") or payload.get("company_countries") or []
    single_country = countries[0] if isinstance(countries, list) and len(countries) == 1 else ""

    # Pre-expand region aliases (e.g. LATAM -> 21 countries, EMEA -> 4 macro_regions)
    # so they merge cleanly into the country clause for both person & company filters.
    extra_countries: list[str] = []
    expanded_macros_by_key: dict[str, list[str]] = {}
    for payload_key, field, _op in mapping:
        if field == "macro_region" and payload.get(payload_key):
            macros, alias_countries, _ = expand_regions(list(payload[payload_key]))
            expanded_macros_by_key[payload_key] = macros
            for c in alias_countries:
                if c not in extra_countries:
                    extra_countries.append(c)

    for payload_key, field, op in mapping:
        explicit_values = list(payload.get(payload_key) or [])
        raw_values = explicit_values
        if field == "macro_region" and payload_key in expanded_macros_by_key:
            raw_values = expanded_macros_by_key[payload_key]
            if explicit_values:
                populated_families.add(payload_key)
        elif field == "country":
            combined = list(dict.fromkeys([*explicit_values, *extra_countries])) if extra_countries else explicit_values
            raw_values = list(dict.fromkeys(
                alias
                for v in combined
                for alias in (city_state_country_aliases(v) or [v])
            ))
        if not raw_values:
            continue
        expanded = raw_values
        if field in ("metro_areas", "metro_area"):
            expanded = list(dict.fromkeys(
                variant for v in raw_values for variant in expand_metro_variants(v)
            ))
            metro_group: list[tuple] = [comparison(field, op, expanded)]
            for v in raw_values:
                for fb in metro_suburb_fallbacks(v):
                    fb_parts: list[tuple] = []
                    if fb.get("cities"):
                        fb_parts.append(comparison("city", "In", list(fb["cities"])))
                    if fb.get("states"):
                        fb_parts.append(comparison("state", "In", list(fb["states"])))
                    if fb.get("country"):
                        fb_parts.append(comparison("country", "In", [fb["country"]]))
                    if fb_parts:
                        metro_group.append(fb_parts[0] if len(fb_parts) == 1 else ("And", fb_parts))
            clauses.append(metro_group[0] if len(metro_group) == 1 else ("Or", metro_group))
            if explicit_values:
                populated_families.add(payload_key)
            continue
        elif field == "city":
            expanded = list(dict.fromkeys(
                variant for v in raw_values for variant in expand_city_variants(v, country=single_country)
            ))
            city_clause = comparison(field, op, expanded)
            cs_countries = list(dict.fromkeys(
                ca for v in raw_values for ca in city_state_country_aliases(v)
            ))
            if cs_countries:
                clauses.append(("Or", [city_clause, comparison("country", "In", cs_countries)]))
            else:
                clauses.append(city_clause)
            if explicit_values:
                populated_families.add(payload_key)
            continue
        clauses.append(comparison(field, op, expanded))
        if explicit_values:
            populated_families.add(payload_key)
    if not clauses:
        return None
    if len(clauses) == 1:
        return clauses[0]
    # Exact city/state scopes need a country qualifier to disambiguate names
    # such as London or Victoria.  That qualifier narrows the place; it is not
    # another office alternative.  Keep the generic cross-family OR behavior
    # for other shapes (for example city OR metro), and keep an explicit
    # location_filter_mode=all as the override for intentionally conjunctive
    # non-canonical payloads.
    exact_place_families = {
        frozenset({"cities", "countries"}),
        frozenset({"states", "countries"}),
    }
    mode = (
        "And"
        if payload.get("location_filter_mode") == "all"
        or frozenset(populated_families) in exact_place_families
        else "Or"
    )
    return (mode, clauses)


def filters_from_role_payload(payload: dict[str, Any]) -> tuple | None:
    hard = filter_expression_to_tuple(payload.get("hard_filters"))
    if hard is not None:
        return hard

    filters: list[tuple] = []
    location_filter = location_filter_from_payload(payload, [
        ("cities", "city", "In"),
        ("states", "state", "In"),
        ("countries", "country", "In"),
        ("macro_regions", "macro_region", "In"),
        ("metro_areas", "metro_areas", "ContainsAny"),
    ])
    if location_filter is not None:
        filters.append(location_filter)

    if payload.get("seniority_bands"):
        filters.append(comparison("seniority_band", "In", payload["seniority_bands"]))
    if payload.get("company_ids") and company_filter_applies_to_role_search(payload):
        filters.append(comparison("company_id", "In", payload["company_ids"]))
    current_value = None
    if payload.get("company_ids") and payload.get("is_current_company") is not None:
        current_value = payload.get("is_current_company")
    elif is_filter_only_payload(payload) and payload.get("is_current_company") is not None:
        current_value = payload.get("is_current_company")
    elif payload.get("is_current_role") is not None:
        current_value = payload.get("is_current_role")
    if current_value is not None:
        filters.append(comparison("is_current", "Eq", bool(current_value)))
    if payload.get("years_experience_min") is not None:
        filters.append(comparison("total_years_experience", "Gte", payload["years_experience_min"]))
    if payload.get("years_experience_max") is not None:
        filters.append(comparison("total_years_experience", "Lte", payload["years_experience_max"]))
    if payload.get("role_tracks"):
        filters.append(comparison("role_track", "In", payload["role_tracks"]))
    shortcut_role_ids = shortcut_role_id_filter(payload)
    if shortcut_role_ids:
        filters.append(comparison("role_ids", "ContainsAny", shortcut_role_ids))
    if payload.get("base_candidate_ids"):
        filters.append(comparison("base_id", "In", payload["base_candidate_ids"]))
    if payload.get("position_before_date"):
        filters.append(comparison("start_date_epoch", "Lte", epoch_for_date(payload["position_before_date"], end_of_period=True)))
    if payload.get("position_after_date"):
        start_epoch = epoch_for_date(payload["position_after_date"])
        filters.append(("Or", [
            comparison("end_date_epoch", "Gte", start_epoch),
            comparison("end_date_epoch", "Eq", 0),
        ]))
    if payload.get("age_min") is not None:
        # age_min means born on/before this year.
        filters.append(comparison("inferred_birth_year", "Lte", _birth_year_for_age(int(payload["age_min"]))))
    if payload.get("age_max") is not None:
        # age_max means born on/after this year.
        filters.append(comparison("inferred_birth_year", "Gte", _birth_year_for_age(int(payload["age_max"]))))
    for payload_key, field, op in [
        ("x_followers_min", "x_twitter_followers", "Gte"),
        ("x_followers_max", "x_twitter_followers", "Lte"),
        ("li_followers_min", "linkedin_followers", "Gte"),
        ("li_followers_max", "linkedin_followers", "Lte"),
        ("li_connections_min", "linkedin_connections", "Gte"),
        ("li_connections_max", "linkedin_connections", "Lte"),
        ("ig_followers_min", "ig_followers", "Gte"),
        ("ig_followers_max", "ig_followers", "Lte"),
    ]:
        if payload.get(payload_key) is not None:
            filters.append(comparison(field, op, payload[payload_key]))
    # The local index counts the owner's own interactions with each person.
    for payload_key, op in (("operator_interaction_min", "Gte"), ("operator_interaction_max", "Lte")):
        if payload.get(payload_key) is not None:
            filters.append(comparison("total_interactions", op, payload[payload_key]))

    if not filters:
        return None
    result = filters[0] if len(filters) == 1 else ("And", filters)
    validate_filter_tuple(result)
    return result


def summarize_filter(value: Any, *, max_list_values: int = 20) -> Any:
    if isinstance(value, tuple):
        return [summarize_filter(item, max_list_values=max_list_values) for item in value]
    if isinstance(value, list):
        if len(value) > max_list_values and all(isinstance(item, str) for item in value):
            return {
                "count": len(value),
                "sample": value[:max_list_values],
                "truncated": True,
            }
        return [summarize_filter(item, max_list_values=max_list_values) for item in value]
    return value


def _birth_year_for_age(age: int) -> int:
    from datetime import date

    return date.today().year - age


def epoch_for_date(value: Any, *, end_of_period: bool = False) -> int:
    text = str(value).strip()
    if not text:
        raise ValueError("empty date value")
    if re.fullmatch(r"\d{4}", text):
        suffix = "-12-31T23:59:59+00:00" if end_of_period else "-01-01T00:00:00+00:00"
        dt = datetime.fromisoformat(text + suffix)
    else:
        normalized = text.replace("Z", "+00:00")
        if "T" not in normalized:
            normalized += "T23:59:59+00:00" if end_of_period else "T00:00:00+00:00"
        dt = datetime.fromisoformat(normalized)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def latest_step_output(state: dict[str, Any], step_id: str) -> dict[str, Any]:
    for step in reversed(state.get("steps", [])):
        if step.get("id") == step_id:
            return step.get("output", {}) or {}
    return {}


def role_payload_from_state(state: dict[str, Any]) -> dict[str, Any]:
    expansion = latest_step_output(state, "expand_search_request")
    payload = expansion.get("role_search_filters") if isinstance(expansion, dict) else None
    if not isinstance(payload, dict):
        raise RuntimeError("state does not contain expand_search_request.output.role_search_filters")
    traits = expansion.get("traits") if isinstance(expansion, dict) else []
    payload = apply_trait_currentness(payload, traits)

    resolved_companies = latest_step_output(state, "resolve_companies")
    if isinstance(resolved_companies, dict) and resolved_companies.get("company_ids"):
        payload["company_ids"] = list(dict.fromkeys(str(cid) for cid in resolved_companies["company_ids"] if cid))

    resolved_education = latest_step_output(state, "resolve_education")
    if isinstance(resolved_education, dict) and resolved_education.get("education_ids"):
        payload["education_ids"] = list(dict.fromkeys(str(eid) for eid in resolved_education["education_ids"] if eid))
        if resolved_education.get("education_families"):
            payload["education_families"] = resolved_education["education_families"]

    prefilters = latest_step_output(state, "apply_prefilters")
    if (
        isinstance(prefilters, dict)
        and prefilters.get("base_candidate_ids") is not None
        and prefilters.get("role_prefilter_ran", True)
    ):
        payload["base_candidate_ids"] = list(dict.fromkeys(str(pid) for pid in prefilters["base_candidate_ids"] if pid))

    payload.setdefault("search_mode", search_mode_for_payload(payload))
    return payload


def has_company_constraint(payload: dict[str, Any]) -> bool:
    return any(payload.get(key) for key in [
        "company_ids",
        "company_names",
        "current_company_names",
        "company_semantic_queries",
        "sector_types",
        "entity_types",
        "technology_types",
        "company_locations",
        "company_cities",
        "company_states",
        "company_countries",
        "company_metro_areas",
        "company_macro_regions",
        "funding_stage",
        "funding_stages",
        "funding_stage_min",
        "funding_stage_max",
        "funding_amount_min",
        "funding_amount_max",
        "headcount_min",
        "headcount_max",
        "employee_count_min",
        "employee_count_max",
        "valuation_min",
        "valuation_max",
        "founded_year_min",
        "founded_year_max",
        "last_funding_before",
        "last_funding_after",
        "yc_batches",
        "accelerators",
        "stages",
        "company_stages",
        "stage",
        "investors",
        "investor_names",
    ])


def has_role_constraint(payload: dict[str, Any]) -> bool:
    semantic_query = str(payload.get("semantic_query") or "").strip()
    return bool(
        len(semantic_query) >= 80
        or payload.get("role_tracks")
        or payload.get("role_ids")
        or payload.get("bm25_queries")
        or payload.get("role_core_patterns")
        or payload.get("role_adjacent_patterns")
        or payload.get("adjacent_role_ids")
        or payload.get("adjacent_departments")
        or payload.get("company_adjacency_queries")
        or payload.get("seniority_bands")
        or payload.get("years_experience_min") is not None
        or payload.get("years_experience_max") is not None
    )


def has_company_domain_intent(payload: dict[str, Any]) -> bool:
    return bool(
        payload.get("has_domain_intent")
        or (payload.get("company_semantic_queries") and payload.get("sector_types"))
    )


def is_founder_payload(payload: dict[str, Any]) -> bool:
    return detects_founder_shortcut(payload)


def search_mode_for_payload(payload: dict[str, Any]) -> str:
    explicit = str(payload.get("search_mode") or "").strip().upper()
    if explicit in {SEARCH_ONLY, COMPANY_INTERSECTION, COMPANY_UNION}:
        return explicit
    if not has_company_constraint(payload):
        return SEARCH_ONLY
    if not has_role_constraint(payload):
        return COMPANY_INTERSECTION if has_hard_company_filters(payload) else COMPANY_UNION
    has_soft_company = bool(
        payload.get("company_semantic_queries")
        or payload.get("sector_types")
        or payload.get("entity_types")
        or payload.get("technology_types")
    )
    has_named_company = bool(
        payload.get("company_names")
        or payload.get("current_company_names")
        or (
            payload.get("company_ids")
            and not has_soft_company
            and not has_company_domain_intent(payload)
            and not has_hard_company_filters(payload)
        )
    )
    has_numeric_company = any(
        payload.get(k) is not None
        for k in (
            "funding_amount_min",
            "funding_amount_max",
            "headcount_min",
            "headcount_max",
            "employee_count_min",
            "employee_count_max",
            "valuation_min",
            "valuation_max",
            "founded_year_min",
            "founded_year_max",
            "last_funding_before",
            "last_funding_after",
        )
    )
    if has_named_company or has_hard_company_filters(payload) or has_numeric_company:
        return COMPANY_INTERSECTION
    if has_company_domain_intent(payload) or has_soft_company:
        return COMPANY_UNION
    if is_filter_only_payload(payload):
        # Pure company + hard-filter queries (e.g. "who worked at Meta after 2020")
        # should intersect directly, not union with an empty semantic search.
        return COMPANY_INTERSECTION
    return COMPANY_INTERSECTION


HARD_COMPANY_FILTER_KEYS = (
    "funding_stage",
    "funding_stages",
    "stages",
    "company_stages",
    "stage",
    "funding_stage_min",
    "funding_stage_max",
    "investors",
    "investor_names",
    "yc_batches",
    "accelerators",
    "company_locations",
    "company_cities",
    "company_states",
    "company_countries",
    "company_metro_areas",
    "company_macro_regions",
)


def has_hard_company_filters(payload: dict[str, Any]) -> bool:
    # Mirrors cloud CompanyFilterClassification.has_hard_filters_check.
    return any(payload.get(key) for key in HARD_COMPANY_FILTER_KEYS)


def company_filter_applies_to_role_search(payload: dict[str, Any]) -> bool:
    # Cloud (pipeline/verticals.py) restricts role search to resolved
    # companies in intersection mode, and in union mode too when hard company
    # filters (funding stage, investors, YC batch, company location) exist.
    return search_mode_for_payload(payload) != COMPANY_UNION or has_hard_company_filters(payload)


def seniority_intent(payload: dict[str, Any]) -> str | None:
    # Accept both hyphen (canonical index/prod) and underscore (legacy) spellings.
    bands = {str(value).lower().replace("-", "_") for value in payload.get("seniority_bands") or []}
    if bands & {"manager", "director", "vice_president", "c_suite"}:
        return "leader"
    if bands & {"entry", "junior", "mid", "senior", "staff", "principal"}:
        return "ic"
    return None


ADJACENCY_FAMILIES = {"founder", "engineer", "data_ml", "product", "marketing", "sales", "leader"}


def adjacency_family_for_payload(payload: dict[str, Any]) -> str | None:
    # Cloud keys union-mode adjacency on role_function; expand only emits
    # role_ids for the founder/C-suite shortcuts.
    role_function = str(payload.get("role_function") or "").strip().lower()
    if role_function in ADJACENCY_FAMILIES:
        return role_function
    role_ids = {str(value).lower() for value in payload.get("role_ids") or []}
    if role_ids & {"founder", "cofounder", "co-founder"}:
        return "founder"
    if role_ids & {"software_engineer", "backend_engineer", "frontend_engineer", "full_stack_engineer", "engineering_manager", "chief_technology_officer"}:
        return "engineer"
    if role_ids & {"data_scientist", "ml_engineer", "machine_learning_engineer", "data_science_manager"}:
        return "data_ml"
    if role_ids & {"product_manager", "chief_product_officer"}:
        return "product"
    if role_ids & {"marketing_manager", "chief_marketing_officer", "growth_marketer"}:
        return "marketing"
    if role_ids & {"sales_manager", "account_executive", "chief_revenue_officer"}:
        return "sales"
    if role_ids & {"chief_executive_officer", "president", "director", "vice_president", "head_of"}:
        return "leader"
    tracks = {str(value).lower() for value in payload.get("role_tracks") or []}
    if "engineering" in tracks:
        return "engineer"
    if "data" in tracks:
        return "data_ml"
    if "product" in tracks:
        return "product"
    if "marketing" in tracks:
        return "marketing"
    if "sales" in tracks or "business_dev" in tracks:
        return "sales"
    return None


def get_adjacency_queries(adjacency_family: str | None, intent: str | None) -> list[str]:
    for key in [(adjacency_family, intent), (adjacency_family, None), (None, intent), (None, None)]:
        queries = ADJACENCY_QUERIES.get(key)
        if queries:
            return list(queries)
    return []


def load_role_adjacency_map(path: Path = ROLE_ADJACENCY_MAP_PATH) -> dict[str, list[str]]:
    global _ROLE_ADJACENCY_MAP
    if _ROLE_ADJACENCY_MAP is not None:
        return _ROLE_ADJACENCY_MAP
    if not path.exists():
        _ROLE_ADJACENCY_MAP = {}
        return _ROLE_ADJACENCY_MAP
    try:
        data = json.loads(path.read_text())
    except Exception:
        _ROLE_ADJACENCY_MAP = {}
        return _ROLE_ADJACENCY_MAP
    if isinstance(data, dict):
        data.pop("_metadata", None)
        _ROLE_ADJACENCY_MAP = {
            str(key): [str(value) for value in values if value]
            for key, values in data.items()
            if isinstance(values, list)
        }
    else:
        _ROLE_ADJACENCY_MAP = {}
    return _ROLE_ADJACENCY_MAP


def adjacent_role_ids_for(role_ids: list[str]) -> list[str]:
    adjacency = load_role_adjacency_map()
    base = {str(value) for value in role_ids if value}
    out: set[str] = set()
    for role_id in base:
        out.update(value for value in adjacency.get(role_id, []) if value not in base)
    return sorted(out)


def effective_adjacent_role_ids(payload: dict[str, Any]) -> list[str]:
    explicit = [str(value) for value in payload.get("adjacent_role_ids") or [] if value]
    if explicit:
        return list(dict.fromkeys(explicit))
    role_ids = [str(value) for value in payload.get("role_ids") or [] if value]
    return adjacent_role_ids_for(role_ids) if role_ids else []


def merge_adjacency_queries(llm_queries: list[str], static_queries: list[str]) -> tuple[list[str], str]:
    if not llm_queries:
        return list(static_queries), "static_map"
    seen: set[str] = set()
    merged: list[str] = []
    for query in [*llm_queries, *static_queries]:
        key = str(query).strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        merged.append(str(query).strip())
    return merged, "llm+static"


def is_non_operational_title(title: str) -> bool:
    text = str(title or "").strip().lower()
    if not text or not NON_OPERATIONAL_PATTERN.search(text):
        return False
    return not bool(RESCUE_OPERATIONAL_PATTERN.search(text))


def extract_base_ids(rows: list[dict[str, Any]]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for row in rows:
        raw_id = row.get("person_id") or row.get("base_id") or row.get("id")
        if not raw_id:
            continue
        person_id = search_result_merge.base_person_id(str(raw_id))
        if person_id in seen:
            continue
        seen.add(person_id)
        result.append(person_id)
    return result


def reciprocal_rank_fusion(result_lists: list[list[Any]], weights: list[float]) -> list[tuple[str, float]]:
    scores: dict[str, float] = {}
    for rows, weight in zip(result_lists, weights):
        for rank, row in enumerate(rows, start=1):
            scores[str(row.id)] = scores.get(str(row.id), 0.0) + weight / (K_RRF + rank)
    return sorted(scores.items(), key=lambda item: item[1], reverse=True)


def chunks(values: list[Any], size: int) -> list[list[Any]]:
    return [values[index:index + size] for index in range(0, len(values), max(1, size))]


def should_batch_base_ids(payload: dict[str, Any]) -> bool:
    ids = payload.get("base_candidate_ids") or []
    return len(ids) >= BASE_ID_BATCH_MIN


def _strip_field_filter(expr: Any, field: str) -> Any:
    if expr is None:
        return None
    if isinstance(expr, tuple):
        expr = list(expr)
    if not isinstance(expr, list) or not expr:
        return expr
    if expr[0] in {"And", "Or"}:
        clauses = [_strip_field_filter(clause, field) for clause in (expr[1] or [])]
        clauses = [clause for clause in clauses if clause is not None]
        if not clauses:
            return None
        return clauses[0] if len(clauses) == 1 else (expr[0], clauses)
    if len(expr) >= 3 and expr[0] == field:
        return None
    return tuple(expr)


def strip_base_candidate_filter(expr: Any) -> Any:
    """Remove base_id filters from a TurboPuffer filter tuple.

    Batched retrieval injects a per-batch base_id filter. This removes the large
    original base_id clause so each query only carries one small batch filter.
    """
    return _strip_field_filter(expr, "base_id")


def strip_is_current_filter(expr: Any) -> Any:
    """Remove position-currentness clauses from a filter tuple.

    network-search-api's summary vertical is person-level (bio text), not
    position-level: its eligibility prefilter is built with is_current=None so
    a past position can qualify a person whose current role does not match
    (e.g. a co-founder with prior software-engineering positions). Mirror that
    contract for the local summary vertical.
    """
    return _strip_field_filter(expr, "is_current")


def and_filters(*clauses: Any) -> tuple | None:
    kept = [clause for clause in clauses if clause is not None]
    if not kept:
        return None
    return kept[0] if len(kept) == 1 else ("And", kept)


def merge_ranked_rows(row_batches: list[list[dict[str, Any]]]) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    for batch_index, rows in enumerate(row_batches):
        for rank, row in enumerate(rows, start=1):
            doc_id = str(row.get("position_id") or row.get("id") or "")
            if not doc_id:
                continue
            existing = by_id.get(doc_id)
            score = float(row.get("score") or 0.0)
            if existing is None or score > float(existing.get("score") or 0.0):
                merged = dict(row)
                merged["batch_index"] = batch_index
                merged["batch_rank"] = rank
                by_id[doc_id] = merged
    return sorted(by_id.values(), key=lambda row: float(row.get("score") or 0.0), reverse=True)


def is_filter_only_payload(payload: dict[str, Any]) -> bool:
    semantic_query = str(payload.get("semantic_query") or "").strip()
    bm25_queries = [str(query).strip() for query in payload.get("bm25_queries") or [] if str(query).strip()]
    return not semantic_query and not bm25_queries and payload.get("query_embedding") is None
