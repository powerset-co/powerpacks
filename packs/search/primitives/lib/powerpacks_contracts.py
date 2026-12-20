"""Checked-in Powerpacks data contracts.

These constants are intentionally local and explicit so primitives do not need
to introspect Postgres or TurboPuffer schemas on every run.
"""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any


POSTGRES_TABLES = {
    "persons": {
        "primary_key": "id",
        "required_columns": [
            "id",
            "public_identifier",
            "public_profile_url",
            "provider_entity_urn",
            "full_name",
            "headline",
            "summary",
            "profile_picture_url",
            "location_raw",
            "city",
            "state",
            "country",
            "hydrated_context",
            "x_twitter_handle",
            "x_twitter_followers",
            "linkedin_followers",
            "linkedin_connections",
            "ig_handle",
            "ig_followers",
            "inferred_birth_year",
        ],
    },
    "companies": {
        "primary_key": "id",
        "required_columns": [
            "id",
            "name",
            "harmonic_urn",
            "domain",
            "website_domain",
            "linkedin_url",
            "description",
            "headcount",
            "funding_total",
            "funding_stage",
            "entity_types",
            "sector_types",
            "founded_year",
            "location",
            "li_company_id",
            "logo_url",
        ],
    },
    "person_source_summary": {
        "required_columns": ["person_id", "operator_id", "total_interactions"],
        "optional": True,
    },
    "sets": {
        "primary_key": "id",
        "required_columns": ["id", "name", "created_by", "is_active", "is_personal"],
    },
    "set_members": {
        "primary_key": "id",
        "required_columns": ["id", "set_id", "user_id", "role", "joined_at"],
    },
    "users": {
        "primary_key": "id",
        "required_columns": ["id", "user_id", "email", "name"],
    },
}


TURBOPUFFER_NAMESPACES = {
    "people": "aleph_people_v1",
    "schools": "aleph_education_v1",
    "education": "aleph_people_education_v1",
    "summaries": "aleph_summaries_v1",
    "companies": "aleph_companies_v1",
    "investors": "aleph_investors_v1",
}


TURBOPUFFER_PEOPLE_ATTRIBUTES = [
    "id",
    "base_id",
    "position_title",
    "description",
    "dense_text",
    "word_tokens",
    "char_tokens",
    "d2q_tokens",
    "phrase_tokens",
    "city",
    "state",
    "country",
    "macro_region",
    "metro_areas",
    "seniority_band",
    "company_id",
    "company_domain",
    "company_linkedin_url",
    "company_description",
    "company_sector_types",
    "company_entity_types",
    "company_headcount",
    "company_funding_total",
    "company_stage",
    "investor_names",
    "is_current",
    "total_years_experience",
    "start_date_epoch",
    "end_date_epoch",
    "role_track",
    "allowed_operator_ids",
    "role_ids",
    "inferred_birth_year",
    "x_twitter_followers",
    "linkedin_followers",
    "linkedin_connections",
    "ig_followers",
]


TURBOPUFFER_FILTER_OPERATORS = {
    "id": ["In", "Eq", "Gt"],
    "city": ["In"],
    "state": ["In"],
    "country": ["In"],
    "macro_region": ["In"],
    "metro_areas": ["ContainsAny"],
    "seniority_band": ["In", "NotIn"],
    "company_id": ["In"],
    "is_current": ["Eq"],
    "total_years_experience": ["Gte", "Lte"],
    "start_date_epoch": ["Lte"],
    "end_date_epoch": ["Gte", "Eq"],
    "role_track": ["In"],
    "allowed_operator_ids": ["ContainsAny"],
    "role_ids": ["ContainsAny"],
    "base_id": ["In"],
    "inferred_birth_year": ["Gte", "Lte"],
    "x_twitter_followers": ["Gte", "Lte"],
    "linkedin_followers": ["Gte", "Lte"],
    "linkedin_connections": ["Gte", "Lte"],
    "ig_followers": ["Gte", "Lte"],
    # The owner's interaction count per person; a column of the local index only.
    "total_interactions": ["Gte", "Lte"],
    # Education prefilter namespace.
    "person_id": ["In"],
    "canonical_education_id": ["In"],
    "education_id": ["In"],
    "school_name": ["ContainsAllTokens", "Eq"],
    "degree_normalized": ["In"],
    "field_of_study": ["ContainsAllTokens"],
    "graduation_year": ["Gte", "Lte"],
    # Summary prefilter namespace.
    "tech_skills": ["ContainsAny"],
    # Company namespace.
    "company_name": ["Eq", "In"],
    "website_domain": ["Eq"],
    "funding_stage": ["Eq", "Gt", "Gte", "Lte", "In"],
    "funding_total": ["Gt", "Gte", "Lte"],
    "headcount": ["Gt", "Gte", "Lte"],
    "founded_year": ["Gt", "Gte", "Lte"],
    "last_funding_at": ["Gte", "Lte"],
    "valuation": ["Gt", "Gte", "Lte"],
    "entity_types": ["ContainsAny"],
    "sector_types": ["ContainsAny"],
    "technology_types": ["ContainsAny"],
    "customer_type": ["ContainsAny"],
    "investor_urns": ["ContainsAny"],
    "accelerators": ["ContainsAny"],
    "yc_batches": ["ContainsAny"],
    "stage": ["Eq", "In"],
    "company_city": ["In"],
    "company_state": ["In"],
    "company_country": ["In"],
    "company_metro_area": ["In"],
    "company_macro_region": ["In"],
    "metro_area": ["In"],
    # Investor resolver namespace.
    "investor_name": ["Eq"],
    "investor_name_tokens": ["ContainsAllTokens"],
    "investor_type": ["Eq", "In"],
}


def repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def contracts_dir() -> Path:
    return repo_root() / "contracts"


def contract_path(relative_path: str) -> Path:
    path = contracts_dir() / relative_path
    if not path.exists():
        raise FileNotFoundError(f"missing Powerpacks contract: {relative_path}")
    return path


def load_contract(relative_path: str) -> dict[str, Any]:
    return json.loads(contract_path(relative_path).read_text())


def postgres_table_contract(table_name: str) -> dict[str, Any]:
    return load_contract(f"postgres/{table_name}.table.json")


def postgres_required_columns(table_name: str) -> list[str]:
    contract = postgres_table_contract(table_name)
    return [str(column["name"]) for column in contract.get("columns", []) if column.get("required")]


def assert_columns_in_contract(table_name: str, columns: list[str]) -> None:
    allowed = set(postgres_required_columns(table_name))
    missing = [column for column in columns if column not in allowed]
    if missing:
        raise RuntimeError(f"{table_name} columns are not declared in Powerpacks contract: {missing}")


def validate_hydrated_profile(profile: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for field in ["person_id", "name", "positions", "education"]:
        if field not in profile:
            errors.append(f"missing required hydrated profile field: {field}")
    if "positions" in profile and not isinstance(profile.get("positions"), list):
        errors.append("hydrated profile positions must be a list")
    if "education" in profile and not isinstance(profile.get("education"), list):
        errors.append("hydrated profile education must be a list")
    if profile.get("person_id") is not None and not isinstance(profile.get("person_id"), str):
        errors.append("hydrated profile person_id must be a string")
    return errors


def parse_date(value: Any) -> date | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        pass
    try:
        return date(int(text[:4]), 1, 1)
    except (ValueError, TypeError):
        return None


def compute_years_of_experience(positions: list[dict[str, Any]]) -> float | None:
    intervals: list[tuple[date, date]] = []
    today = date.today()
    for pos in positions:
        start = parse_date(pos.get("start_date"))
        if not start:
            continue
        end = parse_date(pos.get("end_date")) or today
        if end < start:
            continue
        intervals.append((start, min(end, today)))
    if not intervals:
        return None

    intervals.sort()
    merged: list[tuple[date, date]] = []
    for start, end in intervals:
        if not merged or start > merged[-1][1]:
            merged.append((start, end))
        elif end > merged[-1][1]:
            merged[-1] = (merged[-1][0], end)
    days = sum((end - start).days for start, end in merged)
    return round(days / 365.25, 1)


def _opt_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _opt_int(value: Any) -> int | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        parsed = int(float(value))
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _opt_pos_number(value: Any) -> int | float | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if parsed <= 0:
        return None
    return int(parsed) if parsed.is_integer() else parsed


def _str_list(value: Any) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
            value = parsed if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            return []
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item) for item in value if item is not None and str(item) != ""]


def normalize_hydrated_position(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize a position dict to the canonical hydrated-profile schema."""
    is_current = raw.get("is_current")
    position: dict[str, Any] = {
        "position_title": _opt_str(raw.get("position_title") or raw.get("title") or raw.get("raw_title")),
        "description": _opt_str(raw.get("description")),
        "dense_text": _opt_str(raw.get("dense_text")),
        "seniority_band": _opt_str(raw.get("seniority_band")),
        "role_track": _opt_str(raw.get("role_track")),
        "role_ids": _str_list(raw.get("role_ids")),
        "company_name": _opt_str(raw.get("company_name") or raw.get("company")),
        "company_id": _opt_str(raw.get("company_id")),
        "company_domain": _opt_str(raw.get("company_domain") or raw.get("website_domain")),
        "company_linkedin_url": _opt_str(raw.get("company_linkedin_url")),
        "company_logo_url": _opt_str(raw.get("company_logo_url") or raw.get("logo_url")),
        "company_description": _opt_str(raw.get("company_description")),
        "company_sector_types": _str_list(raw.get("company_sector_types")),
        "company_entity_types": _str_list(raw.get("company_entity_types")),
        "company_headcount": _opt_int(raw.get("company_headcount")),
        "company_funding_total": _opt_pos_number(raw.get("company_funding_total")),
        "company_stage": _opt_str(raw.get("company_stage")),
        "investor_names": _str_list(raw.get("investor_names")),
        "start_date": _opt_str(raw.get("start_date")),
        "end_date": _opt_str(raw.get("end_date")),
        "is_current": bool(is_current) if is_current is not None else None,
    }
    pos_id = _opt_str(raw.get("position_id") or raw.get("id"))
    if pos_id:
        position["position_id"] = pos_id
    if "position_index" in raw and raw["position_index"] is not None:
        position["position_index"] = raw["position_index"]
    return position


def normalize_hydrated_education(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize an education dict to the canonical hydrated-profile schema."""
    return {
        "school_name": _opt_str(raw.get("school_name")),
        "degree": _opt_str(raw.get("degree") or raw.get("degree_normalized")),
        "field_of_study": _opt_str(raw.get("field_of_study")),
        "start_year": _opt_int(raw.get("start_year")),
        "end_year": _opt_int(raw.get("end_year") or raw.get("graduation_year")),
    }


_LEGACY_POSITION_KEYS = frozenset({"id", "title", "company", "city", "state", "country", "location", "tenure_years"})


def _normalize_context_position(raw: dict[str, Any]) -> dict[str, Any]:
    # Preserve sparse cloud light rows (identified by position_index) without bloating them
    # with empty full-profile keys, unless they carry legacy non-canonical keys.
    if (
        "position_index" in raw
        and raw["position_index"] is not None
        and _LEGACY_POSITION_KEYS.isdisjoint(raw)
    ):
        return dict(raw)
    return normalize_hydrated_position(raw)


def normalize_hydrated_context(row: dict[str, Any]) -> dict[str, Any]:
    context = row.get("hydrated_context") or {}
    if not isinstance(context, dict):
        context = {}

    raw_positions = context.get("positions") or []
    if not isinstance(raw_positions, list):
        raw_positions = []
    positions = [_normalize_context_position(p) for p in raw_positions if isinstance(p, dict)]

    raw_education = context.get("education") or []
    if not isinstance(raw_education, list):
        raw_education = []
    education = [normalize_hydrated_education(e) for e in raw_education if isinstance(e, dict)]

    inferred_birth_year = _opt_int(row.get("inferred_birth_year")) or _opt_int(context.get("inferred_birth_year"))
    inferred_age = date.today().year - inferred_birth_year if inferred_birth_year else context.get("inferred_age")

    city_state_country = ", ".join(str(row.get(k)) for k in ["city", "state", "country"] if row.get(k))
    location = _opt_str(context.get("location")) or _opt_str(row.get("location_raw")) or _opt_str(city_state_country)

    total_interactions = row.get("total_interactions")
    if total_interactions is None:
        total_interactions = context.get("total_interactions")

    return {
        "person_id": str(row.get("id") or context.get("person_id") or ""),
        "name": context.get("name") or row.get("full_name") or "",
        "location": location,
        "headline": _opt_str(context.get("headline")) or _opt_str(row.get("headline")),
        "summary": _opt_str(row.get("summary")) or _opt_str(context.get("summary")),
        "positions": positions,
        "education": education,
        "tech_skills": context.get("tech_skills") or [],
        "linkedin_url": _opt_str(context.get("linkedin_url")) or _opt_str(row.get("public_profile_url")),
        "profile_picture_url": _opt_str(context.get("profile_picture_url")) or _opt_str(row.get("profile_picture_url")),
        "linkedin_followers": _opt_int(row.get("linkedin_followers")) or _opt_int(context.get("linkedin_followers")),
        "linkedin_connections": _opt_int(row.get("linkedin_connections")) or _opt_int(context.get("linkedin_connections")),
        "x_twitter_handle": (
            _opt_str(row.get("x_twitter_handle"))
            or _opt_str(row.get("twitter_handle"))
            or _opt_str(context.get("x_twitter_handle"))
        ),
        "x_twitter_followers": _opt_int(row.get("x_twitter_followers")) or _opt_int(context.get("x_twitter_followers")),
        "instagram_handle": (
            _opt_str(row.get("instagram_handle"))
            or _opt_str(row.get("ig_handle"))
            or _opt_str(context.get("instagram_handle"))
        ),
        "instagram_followers": (
            _opt_int(row.get("instagram_followers"))
            or _opt_int(row.get("ig_followers"))
            or _opt_int(context.get("instagram_followers"))
        ),
        "inferred_birth_year": inferred_birth_year,
        "inferred_age": inferred_age,
        "years_of_experience": context.get("years_of_experience") or compute_years_of_experience(positions),
        "total_interactions": total_interactions,
        "base_score": context.get("base_score", 0.0),
        "matched_position_indexes": context.get("matched_position_indexes") or [],
        "trait_scores": context.get("trait_scores") or {},
        "vertical_sources": context.get("vertical_sources") or [],
    }
