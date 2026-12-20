"""Local people transforms for the indexing pipeline.

The functions in this module are intentionally local and deterministic: they
read already-ingested Powerpacks people rows and derive the position-level
people namespace records, Postgres person contract records, and hydrated profile
artifacts without LLM or network calls.

The people-row column list and its normalizers come from
`packs.ingestion.schemas.people_schema` — the one home. `PEOPLE_CSV_COLUMNS` is a
local alias of `PEOPLE_SCHEMA_COLUMNS`, never a second declaration.

Changelog:
  2026-11-06: `index_fingerprint` (the people file less its interaction columns) decides whether the
    index is rebuilt on Modal; `interaction_rows` gives the columns a refresh writes into the local
    index instead.
  2026-07-24 (one people schema): the `except Exception` "copied primitive
    bundle" fallback that redefined PEOPLE_CSV_COLUMNS/extract_public_identifier/
    normalize_linkedin_url/normalize_people_row/parse_jsonish was deleted for a
    plain import. It was unreachable — `packs.ingestion.schemas.company_identity`
    is imported unguarded above it, so a tree where `packs.*` is missing raises
    before the guarded import — and it had drifted: its slug helpers did not
    percent-decode and its column list predated `superseded_person_ids`.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from packs.indexing.lib.artifacts import _phrase_tokens as _stemmed_phrase_tokens
from packs.indexing.lib.company_canonical import build_local_company_map, canonical_company_key
from packs.indexing.lib.contracts import contract_attribute_names, load_search_contract
from packs.indexing.lib.io import write_csv as _write_csv, write_jsonl as _write_jsonl
from packs.ingestion.schemas.company_identity import clean_company_id, extract_company_public_identifier
from packs.shared.csv_io import CsvIO

from packs.search.core.location import normalize_location_fields

try:  # pragma: no cover - exercised by direct script execution paths
    from .identity import canonical_person_key, position_uuid, stable_company_id, stable_person_id_from_key
except ImportError:  # pragma: no cover
    from identity import canonical_person_key, position_uuid, stable_company_id, stable_person_id_from_key  # type: ignore

from packs.ingestion.schemas.people_schema import (
    PEOPLE_SCHEMA_COLUMNS as PEOPLE_CSV_COLUMNS,
    extract_public_identifier,
    normalize_linkedin_url,
    normalize_people_row,
    parse_interaction_counts,
    parse_jsonish,
)


# Both column lists are derived from the canonical search contracts so the
# contract JSONs stay the single source of truth for record schemas.
CONTRACT_PERSON_COLUMNS = contract_attribute_names(load_search_contract("postgres/persons.table.json"))

PEOPLE_NAMESPACE_COLUMNS = contract_attribute_names(load_search_contract("turbopuffer/people.namespace.json"))

_ZERO_EPOCH = 0
_DATE_RE = re.compile(r"^(\d{4})(?:[-/](\d{1,2}))?(?:[-/](\d{1,2}))?")
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _string(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _first(row: dict[str, Any], fields: Iterable[str]) -> str:
    for field in fields:
        value = _string(row.get(field))
        if value:
            return value
    return ""


def _int_or_zero(value: Any) -> int:
    if value in (None, ""):
        return 0
    try:
        return int(float(str(value).replace(",", "").strip()))
    except (TypeError, ValueError):
        return 0


def _json_list(value: Any) -> list[Any]:
    parsed = parse_jsonish(value, [])
    return parsed if isinstance(parsed, list) else []


def _json_object(value: Any) -> dict[str, Any]:
    parsed = parse_jsonish(value, {})
    return parsed if isinstance(parsed, dict) else {}


def _interaction_summary(person: dict[str, Any]) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for channel, raw in _json_object(person.get("interaction_counts")).items():
        value = _int_or_zero(raw)
        if value > 0:
            counts[str(channel).strip().lower()] = value
    return {
        "interaction_counts": counts,
        "total_interactions": sum(counts.values()),
        "last_interaction": _string(person.get("last_interaction")),
    }


def _social_counts(person: dict[str, Any]) -> dict[str, int]:
    rapid = person.get("rapidapi_response") if isinstance(person.get("rapidapi_response"), dict) else {}
    twitter = person.get("twitter_response") if isinstance(person.get("twitter_response"), dict) else {}
    return {
        "x_twitter_followers": _int_or_zero(
            person.get("x_twitter_followers")
            or person.get("twitter_followers")
            or twitter.get("followers")
            or twitter.get("followers_count")
        ),
        "linkedin_followers": _int_or_zero(
            person.get("linkedin_followers")
            or rapid.get("follower_count")
            or rapid.get("followerCount")
            or rapid.get("followers")
        ),
        "linkedin_connections": _int_or_zero(
            person.get("linkedin_connections")
            or rapid.get("connection_count")
            or rapid.get("connectionCount")
            or rapid.get("connections")
        ),
        "ig_followers": _int_or_zero(
            person.get("ig_followers")
            or person.get("instagram_followers")
            or rapid.get("instagram_followers")
        ),
    }


def _date_parts(value: Any) -> tuple[int, int, int] | None:
    if isinstance(value, dict):
        year = value.get("year") or value.get("start_year") or value.get("end_year")
        if not year:
            return None
        try:
            return int(year), int(value.get("month") or 1), int(value.get("day") or 1)
        except (TypeError, ValueError):
            return None
    text = _string(value)
    if not text or text.lower() in {"present", "current", "now"}:
        return None
    match = _DATE_RE.match(text)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2) or 1), int(match.group(3) or 1)


def _date_text(value: Any) -> str | None:
    parts = _date_parts(value)
    if not parts:
        return None
    year, month, day = parts
    if month == 1 and day == 1:
        return f"{year:04d}"
    if day == 1:
        return f"{year:04d}-{month:02d}"
    return f"{year:04d}-{month:02d}-{day:02d}"


def epoch_seconds(value: Any, *, current_as_zero: bool = False) -> int:
    """Return UTC epoch seconds for date-like values.

    Current/open-ended end dates are encoded as 0 to match the checked-in
    TurboPuffer tenure-overlap contract.
    """

    if current_as_zero and (value in (None, "") or _string(value).lower() in {"present", "current", "now"}):
        return _ZERO_EPOCH
    parts = _date_parts(value)
    if not parts:
        return _ZERO_EPOCH
    year, month, day = parts
    try:
        return int(datetime(year, month, day, tzinfo=timezone.utc).timestamp())
    except ValueError:
        return _ZERO_EPOCH




def parse_date(value: Any) -> datetime | None:
    parts = _date_parts(value)
    if not parts:
        return None
    try:
        return datetime(parts[0], parts[1], parts[2], tzinfo=timezone.utc)
    except ValueError:
        return None


def date_to_epoch_seconds(value: Any) -> int | None:
    parsed = parse_date(value)
    return int(parsed.timestamp()) if parsed else None


def calculate_duration_years(start: Any, end: Any, is_current: bool = False) -> float | None:
    start_dt = parse_date(start)
    if not start_dt:
        return None
    end_dt = datetime.now(timezone.utc) if is_current else parse_date(end)
    if not end_dt or end_dt < start_dt:
        return None
    return round((end_dt - start_dt).days / 365.25, 1)


def iter_positions(person_row: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in _json_list(person_row.get("work_experiences")) if isinstance(item, dict)]


def iter_education(person_row: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in _json_list(person_row.get("education")) if isinstance(item, dict)]


def local_operator_ids(person_row: dict[str, Any], default_operator_id: str | None = None) -> list[str]:
    parsed = parse_jsonish(person_row.get("allowed_operator_ids") or person_row.get("operator_ids"), None)
    if isinstance(parsed, list):
        ids = [_string(v) for v in parsed if _string(v)]
    elif parsed:
        ids = [part.strip() for part in str(parsed).split(",") if part.strip()]
    else:
        ids = []
    if not ids:
        ids = [default_operator_id or "local:user"]
    return list(dict.fromkeys(ids))

def _exp_start(exp: dict[str, Any]) -> Any:
    return exp.get("starts_at") or exp.get("start_date") or exp.get("startDate") or exp.get("start") or exp.get("from") or exp.get("start_year")


def _exp_end(exp: dict[str, Any]) -> Any:
    return exp.get("ends_at") or exp.get("end_date") or exp.get("endDate") or exp.get("end") or exp.get("to") or exp.get("end_year")


def _is_current(exp: dict[str, Any]) -> bool:
    for field in ("is_current_position", "is_current", "current"):
        value = exp.get(field)
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in {"true", "1", "yes", "y"}:
            return True
        if isinstance(value, str) and value.strip().lower() in {"false", "0", "no", "n"}:
            return False
    return _exp_end(exp) in (None, "") or _string(_exp_end(exp)).lower() in {"present", "current", "now"}


def _title(exp: dict[str, Any]) -> str:
    return _first(exp, ("title", "position_title", "position", "role"))


def _company_name(exp: dict[str, Any]) -> str:
    value = _first(exp, ("company_name", "company", "organization", "employer"))
    if value and not value.startswith("{"):
        return value
    for key in ("company", "organization", "employer"):
        nested = exp.get(key)
        if isinstance(nested, dict):
            nested_name = _first(nested, ("name", "company_name", "companyName"))
            if nested_name:
                return nested_name
    return ""


def _company_key(exp: dict[str, Any], local_map: dict[str, str] | None = None) -> str:
    return canonical_company_key(exp, local_map=local_map)


def _role_track(title: str) -> str:
    t = title.lower()
    if any(word in t for word in ["engineer", "developer", "architect", "cto", "technology", "technical", "scientist", "data", "ai", "ml"]):
        return "engineering"
    if "product" in t or t in {"cpo"}:
        return "product"
    if any(word in t for word in ["sales", "revenue", "account executive", "cro", "business development"]):
        return "sales"
    if any(word in t for word in ["marketing", "growth", "demand gen", "brand", "cmo"]):
        return "marketing"
    if any(word in t for word in ["finance", "cfo", "accounting", "controller"]):
        return "finance"
    if any(word in t for word in ["operations", "operator", "coo", "chief of staff", "general manager"]):
        return "operations"
    if any(word in t for word in ["investor", "partner", "venture", "principal"]):
        return "investing"
    if any(word in t for word in ["founder", "co-founder", "cofounder", "ceo", "chief executive"]):
        return "founder"
    return ""


def _seniority_band(title: str) -> str:
    t = title.lower()
    if re.search(r"\b(co-?founder|cofounder|founder|owner)\b", t):
        return "owner"
    if re.search(r"\b(ceo|cto|cfo|coo|cpo|cro|cmo|chief|president)\b", t):
        return "c_suite"
    if re.search(r"\b(svp|evp|vp|vice president)\b", t):
        return "vice_president"
    if "director" in t or "head of" in t:
        return "director"
    if "manager" in t or "lead" in t:
        return "manager"
    if "senior" in t or "staff" in t or "principal" in t:
        return "senior_ic"
    if t:
        return "ic"
    return ""


def _role_ids(title: str) -> list[str]:
    t = title.lower()
    role_ids: list[str] = []
    shortcuts = [
        ("founder", r"\b(co-?founder|cofounder|founder|founding)\b"),
        ("chief_executive_officer", r"\b(ceo|chief executive officer)\b"),
        ("chief_technology_officer", r"\b(cto|chief technology officer)\b"),
        ("chief_information_security_officer", r"\b(ciso|chief information security officer)\b"),
        ("chief_financial_officer", r"\b(cfo|chief financial officer)\b"),
        ("chief_operating_officer", r"\b(coo|chief operating officer)\b"),
        ("chief_product_officer", r"\b(cpo|chief product officer)\b"),
        ("chief_revenue_officer", r"\b(cro|chief revenue officer)\b"),
        ("chief_marketing_officer", r"\b(cmo|chief marketing officer)\b"),
    ]
    for role_id, pattern in shortcuts:
        if re.search(pattern, t):
            role_ids.append(role_id)
    track = _role_track(title)
    if track and track not in {"founder", "investing"}:
        role_ids.append(track)
    return list(dict.fromkeys(role_ids))


def _tokens(*values: Any) -> list[str]:
    tokens = [token for value in values for token in _TOKEN_RE.findall(_string(value).lower())]
    bigrams = [f"{tokens[idx]} {tokens[idx + 1]}" for idx in range(len(tokens) - 1)]
    return list(dict.fromkeys([*tokens, *bigrams]))


def _ngrams(text: str, size: int = 3) -> list[str]:
    # Match Aleph upload char_wb tokenization for ngram_range=(3,5).
    del size  # retained for backwards-compatible call sites
    result: list[str] = []
    for word in _string(text).lower().split():
        padded = f" {word} "
        for n in range(3, 6):
            for idx in range(0, len(padded) - n + 1):
                result.append(padded[idx : idx + n])
    return list(dict.fromkeys(result))


def _canonical_company_url(exp: dict[str, Any], company_key: str) -> str:
    url = _first(exp, ("company_linkedin_url", "linkedin_url", "company_url"))
    if url and not url.rstrip("/").lower().endswith("linkedin.com/company/0"):
        return url
    if company_key.startswith("linkedin_company:"):
        slug = clean_company_id(company_key.split(":", 1)[1].strip())
        if slug:
            return f"https://www.linkedin.com/company/{slug}"
    elif company_key.startswith("rapidapi:"):
        li_id = clean_company_id(company_key.split(":", 1)[1].strip())
        if li_id.isdigit():
            return f"https://www.linkedin.com/company/{li_id}"
    return ""


def _position_to_profile(exp: dict[str, Any], index: int, local_map: dict[str, str] | None = None) -> dict[str, Any]:
    title = _title(exp)
    start = _exp_start(exp)
    end = _exp_end(exp)
    company_name = _company_name(exp)
    company_key = _company_key(exp, local_map=local_map)
    company_id = stable_company_id(company_key) if company_key else ""
    profile = {
        "id": _string(exp.get("id") or exp.get("position_id") or exp.get("urn")) or f"position-{index}",
        "position_title": title or None,
        "title": title,
        "description": _first(exp, ("description", "summary")) or None,
        "dense_text": " ".join(part for part in [title, company_name, _first(exp, ("description", "summary"))] if part) or None,
        "seniority_band": _seniority_band(title) or None,
        "role_track": _role_track(title) or None,
        "company_name": company_name or None,
        "company_id": company_id or None,
        "company_domain": _first(exp, ("company_domain", "domain", "website_domain")) or None,
        "company_linkedin_url": _canonical_company_url(exp, company_key) or None,
        "company_logo_url": _first(exp, ("company_logo_url", "companyLogo")) or None,
        "company_description": _first(exp, ("company_description",)) or None,
        "company_sector_types": exp.get("company_sector_types") or [],
        "company_entity_types": exp.get("company_entity_types") or [],
        "company_headcount": exp.get("company_headcount") or None,
        "company_funding_total": exp.get("company_funding_total") or None,
        "company_stage": exp.get("company_stage") or None,
        "investor_names": exp.get("investor_names") or [],
        "start_date": _date_text(start),
        "end_date": None if _is_current(exp) else _date_text(end),
        "is_current": _is_current(exp),
    }
    return profile


def _education_to_profile(item: Any) -> dict[str, Any]:
    if not isinstance(item, dict):
        return {}
    starts_at = item.get("starts_at") if isinstance(item.get("starts_at"), dict) else {}
    ends_at = item.get("ends_at") if isinstance(item.get("ends_at"), dict) else {}
    start = item.get("start") if isinstance(item.get("start"), dict) else {}
    end = item.get("end") if isinstance(item.get("end"), dict) else {}
    return {
        "school_name": _first(item, ("school_name", "schoolName", "school", "name")) or None,
        "degree": _first(item, ("degree", "degree_name", "degreeName")) or None,
        "field_of_study": _first(item, ("field_of_study", "fieldOfStudy", "field", "major")) or None,
        "start_year": item.get("start_year") or starts_at.get("year") or start.get("year") or None,
        "end_year": item.get("end_year") or ends_at.get("year") or end.get("year") or None,
    }


# The people columns new messages change. They reach the index only in local_person_profiles
# (interaction_counts, total_interactions, last_interaction), so a refresh writes them there
# instead of rebuilding the index on Modal.
INTERACTION_COLUMNS = ("interaction_counts", "last_interaction")


def index_fingerprint(people_csv: Path) -> str:
    """The sha256 of a people file without its interaction columns: the index on Modal is rebuilt
    only when this changes."""
    digest = hashlib.sha256()
    with people_csv.open(newline="", encoding="utf-8") as handle:
        rows = csv.reader(handle)
        header = next(rows, [])
        kept = [index for index, name in enumerate(header) if name not in INTERACTION_COLUMNS]
        for row in [header, *rows]:
            digest.update(json.dumps([row[index] for index in kept if index < len(row)]).encode("utf-8"))
    return digest.hexdigest()


def interaction_rows(people_csv: Path) -> list[tuple[str, str, int, str]]:
    """(person id, interaction_counts JSON, total_interactions, last_interaction) per person, keyed
    and parsed as the index build does (flatten_people, parse_interaction_counts)."""
    rows = []
    for person in flatten_people(people_csv):
        counts = parse_interaction_counts((person.get("raw") or {}).get("interaction_counts"))
        rows.append((str(person.get("id") or ""), json.dumps(counts, sort_keys=True), sum(counts.values()),
                     str((person.get("raw") or {}).get("last_interaction") or "")))
    return rows


def flatten_people(rows: Iterable[dict[str, Any]] | str | Path) -> list[dict[str, Any]]:
    """Normalize Powerpacks people.csv rows into deterministic local profiles."""

    if isinstance(rows, (str, Path)):
        with Path(rows).open(newline="", encoding="utf-8") as handle:
            raw_rows = list(CsvIO.dict_reader(handle))
    else:
        raw_rows = list(rows)

    flattened: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in raw_rows:
        row = normalize_people_row(raw)
        location = normalize_location_fields(
            city=row.get("city", ""),
            state=row.get("state", ""),
            country=row.get("country", ""),
            location_raw=row.get("location_raw", ""),
            metro_areas=raw.get("metro_areas") or raw.get("metro_area") or "",
            macro_region=raw.get("macro_region") or "",
        )
        public_id = row.get("public_identifier") or extract_public_identifier(row.get("linkedin_url", ""))
        linkedin_url = normalize_linkedin_url(row.get("linkedin_url", ""))
        full_name = row.get("full_name") or " ".join(part for part in [row.get("first_name"), row.get("last_name")] if part).strip()
        person_id = stable_person_id_from_key(canonical_person_key(row))
        if person_id in seen:
            continue
        seen.add(person_id)
        work_experiences = [item for item in _json_list(row.get("work_experiences")) if isinstance(item, dict)]
        education = [item for item in _json_list(row.get("education")) if isinstance(item, dict)]
        flattened.append({
            "id": person_id,
            "person_id": person_id,
            "public_identifier": public_id,
            "linkedin_url": linkedin_url,
            "public_profile_url": linkedin_url,
            "provider_entity_urn": row.get("entity_urn", ""),
            "first_name": row.get("first_name", ""),
            "last_name": row.get("last_name", ""),
            "full_name": full_name,
            "headline": row.get("headline", ""),
            "summary": row.get("summary", ""),
            "city": location["city"],
            "state": location["state"],
            "country": location["country"],
            "location_raw": location["location_raw"],
            "macro_region": location["macro_region"],
            "metro_areas": location["metro_areas"],
            "profile_picture_url": row.get("profile_picture_url", ""),
            "work_experiences": work_experiences,
            "education": education,
            "current_title": row.get("current_title", ""),
            "current_company": row.get("current_company", ""),
            "twitter_handle": row.get("twitter_handle", ""),
            "x_twitter_handle": row.get("twitter_handle", ""),
            "source_channels": row.get("source_channels", ""),
            "source_artifacts": row.get("source_artifacts", ""),
            "interaction_counts": row.get("interaction_counts", ""),
            "last_interaction": row.get("last_interaction", ""),
            "allowed_operator_ids": local_operator_ids(raw, None) if (raw.get("allowed_operator_ids") or raw.get("operator_ids")) else [],
            "raw": {
                **{key: row.get(key, "") for key in PEOPLE_CSV_COLUMNS},
                "macro_region": location["macro_region"],
                "metro_areas": json.dumps(location["metro_areas"]),
                "allowed_operator_ids": raw.get("allowed_operator_ids", ""),
                "operator_ids": raw.get("operator_ids", ""),
            },
            "rapidapi_response": _json_object(row.get("rapidapi_response")),
            "twitter_response": _json_object(row.get("twitter_response")),
        })
    return flattened


def _years_of_experience(experiences: list[dict[str, Any]]) -> float:
    intervals: list[tuple[date, date]] = []
    today = date.today()
    for exp in experiences:
        parts = _date_parts(_exp_start(exp))
        if not parts:
            continue
        start = date(parts[0], parts[1], parts[2])
        end_parts = None if _is_current(exp) else _date_parts(_exp_end(exp))
        end = date(end_parts[0], end_parts[1], end_parts[2]) if end_parts else today
        if end >= start:
            intervals.append((start, min(end, today)))
    if not intervals:
        return 0.0
    intervals.sort()
    merged: list[tuple[date, date]] = []
    for start, end in intervals:
        if not merged or start > merged[-1][1]:
            merged.append((start, end))
        elif end > merged[-1][1]:
            merged[-1] = (merged[-1][0], end)
    return round(sum((end - start).days for start, end in merged) / 365.25, 1)


def build_roles(people: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build position-level records for the TurboPuffer people namespace."""

    people_list = list(people)
    local_map = build_local_company_map(people_list)
    records: list[dict[str, Any]] = []
    for person in people_list:
        experiences = person.get("work_experiences") or []
        total_years = _years_of_experience([exp for exp in experiences if isinstance(exp, dict)])
        social = _social_counts(person)
        for idx, exp in enumerate(exp for exp in experiences if isinstance(exp, dict)):
            title = _title(exp)
            company_key = _company_key(exp, local_map=local_map)
            company_id = stable_company_id(company_key) if company_key else ""
            company_name = _company_name(exp)
            description = _first(exp, ("description", "summary"))
            dense_text = " ".join(part for part in [title, company_name, description] if part)
            word_tokens = _tokens(title, company_name, description, person.get("headline"))
            position_id = position_uuid(person["id"], _string(exp.get("id") or exp.get("position_id") or exp.get("urn")) or idx)
            row = {
                "id": position_id,
                "base_id": person["id"],
                "person_id": person["id"],
                "position_id": position_id,
                "title_hash": _string(exp.get("title_hash") or person.get("title_hash")),
                "raw_title": title,
                "role_type_category": "",
                "position_title": title,
                "description": description,
                "dense_text": dense_text,
                "word_tokens": word_tokens,
                "char_tokens": _ngrams(title, 3),
                "d2q_tokens": word_tokens,
                "phrase_tokens": list(dict.fromkeys([
                    *_stemmed_phrase_tokens(title),
                    *_stemmed_phrase_tokens(company_name),
                ])),
                "city": person.get("city", ""),
                "state": person.get("state", ""),
                "country": person.get("country", ""),
                "macro_region": person.get("macro_region", ""),
                "metro_areas": person.get("metro_areas") or [],
                "seniority_band": _seniority_band(title),
                "company_id": company_id,
                "is_current": _is_current(exp),
                "total_years_experience": total_years,
                "tenure_years": calculate_duration_years(_exp_start(exp), _exp_end(exp), _is_current(exp)) or 0.0,
                "start_date_epoch": epoch_seconds(_exp_start(exp)),
                "end_date_epoch": epoch_seconds(_exp_end(exp), current_as_zero=True),
                "role_track": _role_track(title),
                "allowed_operator_ids": [],
                "role_ids": _role_ids(title),
                "inferred_birth_year": _int_or_zero(person.get("inferred_birth_year")),
                "company_domain": _first(exp, ("company_domain", "domain", "website_domain")),
                "company_linkedin_url": _canonical_company_url(exp, company_key),
                "company_description": _first(exp, ("company_description",)),
                "company_sector_types": exp.get("company_sector_types") or [],
                "company_entity_types": exp.get("company_entity_types") or [],
                "company_headcount": _int_or_zero(exp.get("company_headcount")),
                "company_funding_total": _int_or_zero(exp.get("company_funding_total")),
                "company_stage": _first(exp, ("company_stage", "stage")),
                "investor_names": exp.get("investor_names") or [],
                "x_twitter_followers": social["x_twitter_followers"],
                "linkedin_followers": social["linkedin_followers"],
                "linkedin_connections": social["linkedin_connections"],
                "ig_followers": social["ig_followers"],
            }
            records.append(row)
    return records


def _hydrated_context(person: dict[str, Any], local_map: dict[str, str] | None = None) -> dict[str, Any]:
    positions = [_position_to_profile(exp, idx, local_map=local_map) for idx, exp in enumerate(person.get("work_experiences") or []) if isinstance(exp, dict)]
    education = [edu for edu in (_education_to_profile(item) for item in person.get("education") or []) if edu]
    location = person.get("location_raw") or ", ".join(part for part in [person.get("city"), person.get("state"), person.get("country")] if part) or None
    rapid = person.get("rapidapi_response") or {}
    social = _social_counts(person)
    interactions = _interaction_summary(person)
    return {
        "person_id": person.get("id", ""),
        "name": person.get("full_name", ""),
        "location": location,
        "headline": person.get("headline") or None,
        "summary": person.get("summary") or None,
        "positions": positions,
        "education": education,
        # Skill names: the Powerset API reads a list of strings; LinkedIn returns {"name": ...} rows.
        "tech_skills": [str(name) for name in (skill.get("name") if isinstance(skill, dict) else skill for skill in rapid.get("skills") or []) if name],
        "linkedin_url": person.get("linkedin_url") or None,
        "profile_picture_url": person.get("profile_picture_url") or None,
        "x_twitter_handle": person.get("x_twitter_handle") or None,
        "x_twitter_followers": social["x_twitter_followers"],
        "linkedin_followers": social["linkedin_followers"],
        "linkedin_connections": social["linkedin_connections"],
        "instagram_handle": rapid.get("instagram_handle") or None,
        "instagram_followers": social["ig_followers"],
        "years_of_experience": _years_of_experience([exp for exp in person.get("work_experiences") or [] if isinstance(exp, dict)]),
        "interaction_counts": interactions["interaction_counts"],
        "total_interactions": interactions["total_interactions"],
        "last_interaction": interactions["last_interaction"] or None,
        "matched_position_indexes": [],
        "trait_scores": {},
        "vertical_sources": [value for value in str(person.get("source_channels") or "").split(",") if value],
    }


def build_people_records(people: Iterable[dict[str, Any]], roles: Iterable[dict[str, Any]] | None = None, default_operator_id: str | None = None) -> list[dict[str, Any]]:
    """Build one TurboPuffer people namespace record per actual position."""

    if roles is None:
        records = build_roles(people)
    else:
        records = list(roles)
    for record in records:
        record["allowed_operator_ids"] = record.get("allowed_operator_ids") or [default_operator_id or "local:user"]
    return records


def build_profile_contract_records(people: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build legacy hydrated person contract records for compatibility."""

    people_list = list(people)
    local_map = build_local_company_map(people_list)
    records: list[dict[str, Any]] = []
    for person in people_list:
        context = _hydrated_context(person, local_map=local_map)
        record = {
            "id": person.get("id", ""),
            "public_identifier": person.get("public_identifier", ""),
            "public_profile_url": person.get("public_profile_url") or person.get("linkedin_url", ""),
            "provider_entity_urn": person.get("provider_entity_urn", ""),
            "full_name": person.get("full_name", ""),
            "headline": person.get("headline", ""),
            "summary": person.get("summary", ""),
            "profile_picture_url": person.get("profile_picture_url", ""),
            "location_raw": person.get("location_raw", ""),
            "city": person.get("city", ""),
            "state": person.get("state", ""),
            "country": person.get("country", ""),
            "hydrated_context": context,
            "x_twitter_handle": person.get("x_twitter_handle", ""),
            "x_twitter_followers": context.get("x_twitter_followers", 0),
            "linkedin_followers": context.get("linkedin_followers", 0),
            "linkedin_connections": context.get("linkedin_connections", 0),
            "ig_handle": context.get("instagram_handle") or "",
            "ig_followers": context.get("instagram_followers", 0),
            "inferred_birth_year": _int_or_zero(person.get("inferred_birth_year")),
            "interaction_counts": context.get("interaction_counts") or {},
            "total_interactions": context.get("total_interactions", 0),
            "last_interaction": context.get("last_interaction") or "",
        }
        records.append(record)
    return records


def build_unified_profiles(people: Iterable[dict[str, Any]], roles: Iterable[dict[str, Any]] | None = None, companies: Iterable[dict[str, Any]] | None = None, age_lookup: dict[str, int] | None = None) -> list[dict[str, Any]]:
    """Build hydrated profile artifacts from local person rows.

    ``age_lookup`` maps person_id -> inferred birth year (the ``inferred_ages``
    pipeline artifact). Retrieval filters ages on the role-row copies of
    ``inferred_birth_year``; the profile artifact must expose the same value or
    an enforced age filter is indistinguishable from an unsupported one.
    """

    people_list = list(people)
    local_map = build_local_company_map(people_list)
    profiles: list[dict[str, Any]] = []
    for person in people_list:
        context = _hydrated_context(person, local_map=local_map)
        birth_year = _int_or_zero(person.get("inferred_birth_year")) or int((age_lookup or {}).get(str(person.get("id") or ""), 0))
        profiles.append({
            "id": context["person_id"],
            "base_id": context["person_id"],
            "person_id": context["person_id"],
            "name": context["name"],
            "location": context["location"],
            "headline": context["headline"],
            "summary": context["summary"],
            "positions": context["positions"],
            "education": context["education"],
            "tech_skills": context["tech_skills"],
            "linkedin_url": context["linkedin_url"],
            "profile_picture_url": context["profile_picture_url"],
            "linkedin_followers": context["linkedin_followers"],
            "linkedin_connections": context["linkedin_connections"],
            "x_twitter_handle": context["x_twitter_handle"],
            "x_twitter_followers": context["x_twitter_followers"],
            "instagram_handle": context["instagram_handle"],
            "instagram_followers": context["instagram_followers"],
            "inferred_birth_year": birth_year or None,
            "inferred_age": (date.today().year - birth_year) if birth_year else None,
            "years_of_experience": context["years_of_experience"],
            "total_interactions": context["total_interactions"] or None,
            "interaction_counts": context["interaction_counts"],
            "last_interaction": context["last_interaction"],
            "base_score": 0.0,
            "matched_position_indexes": [],
            "trait_scores": {},
            "vertical_sources": context["vertical_sources"],
        })
    return profiles


def write_jsonl(path: str | Path, rows: Iterable[dict[str, Any]]) -> None:
    _write_jsonl(path, rows)


def write_csv(path: str | Path, rows: Iterable[dict[str, Any]], columns: list[str] | None = None) -> None:
    rows = list(rows)
    if columns is None:
        columns = list(rows[0].keys()) if rows else []
    serialized = [
        {key: json.dumps(value, sort_keys=True) if isinstance(value, (dict, list)) else value for key, value in row.items()}
        for row in rows
    ]
    _write_csv(path, columns, serialized)
