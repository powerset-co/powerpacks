"""Local company, education, location, and summary artifact builders."""

from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any

import snowballstemmer

from packs.ingestion.schemas.company_identity import clean_company_id, resolve_company_identity
from packs.ingestion.schemas.people_schema import parse_jsonish
from packs.indexing.lib.identity import (
    canonical_person_key,
    company_uuid,
    education_edge_uuid,
    person_uuid,
    school_uuid,
    stable_location_id_from_key,
    summary_uuid,
)
from packs.indexing.lib.company_canonical import (
    build_local_company_map,
    canonical_company_key as _canonical_company_key,
    canonical_parent_uuid,
    canonical_row_by_key,
)
from packs.indexing.lib.school_parents import parent_row


def _clean(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _key_text(value: Any) -> str:
    return re.sub(r"\s+", " ", _clean(value).lower()).strip()


def _json_list(value: Any) -> list[Any]:
    parsed = parse_jsonish(value, value)
    return parsed if isinstance(parsed, list) else []


def _word_tokenize(text: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+", (text or "").lower())
    return tokens + [f"{tokens[idx]} {tokens[idx + 1]}" for idx in range(len(tokens) - 1)]


_STEMMER = snowballstemmer.stemmer("english")


def _phrase_tokens(text: str) -> list[str]:
    # Match persisted summary records: deduped stemmed 1- to 4-grams.
    stems = _STEMMER.stemWords(re.findall(r"[a-z0-9]+", (text or "").lower()))
    grams = [" ".join(stems[idx : idx + size]) for size in range(1, 5) for idx in range(len(stems) - size + 1)]
    return list(dict.fromkeys(grams))


def _first(mapping: dict[str, Any], *fields: str) -> str:
    for field in fields:
        value = _clean(mapping.get(field))
        if value:
            return value
    return ""


def _first_list_value(value: Any) -> str:
    values = _json_list(value)
    if values:
        return _clean(values[0])
    if isinstance(value, list) and value:
        return _clean(value[0])
    return ""


def _int_or_none(value: Any) -> int | None:
    if value in (None, ""):
        return None
    if isinstance(value, dict):
        value = value.get("year") or value.get("start_year") or value.get("end_year")
    try:
        return int(value)
    except (TypeError, ValueError):
        match = re.search(r"\b(19\d{2}|20\d{2})\b", str(value))
        return int(match.group(1)) if match else None


def _number_or_none(value: Any) -> float | None:
    if value in (None, "", []):
        return None
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _year(mapping: dict[str, Any], *fields: str) -> int | None:
    for field in fields:
        year = _int_or_none(mapping.get(field))
        if year is not None:
            return year
    return None


def stable_person_uuid(row: dict[str, Any]) -> str:
    """Return the deterministic Powerpacks UUIDv5 for a person row.

    Imported rows may carry legacy IDs (including valid non-v5 UUIDs). The local
    indexing pipeline should not preserve those as primary IDs; it always derives
    person IDs from the canonical person key so artifact builders stay consistent
    with ``flatten_people()`` and the stable UUIDv5 contract.
    """

    return person_uuid(canonical_person_key(row))


def company_canonical_key(data: dict[str, Any], local_map: dict[str, str] | None = None) -> str:
    return _canonical_company_key(data, local_map=local_map)


def stable_company_uuid(data: dict[str, Any], local_map: dict[str, str] | None = None) -> str:
    return company_uuid(company_canonical_key(data, local_map=local_map))


def school_canonical_key(data: dict[str, Any]) -> str:
    for field in ("school_id", "school_urn", "entity_urn", "linkedin_school_id"):
        value = _clean(data.get(field))
        if value and not value.lower().startswith("urn:harmonic:"):
            return f"provider:{value}"
    name = _key_text(data.get("school_name") or data.get("school") or data.get("name"))
    return f"name:{name}"


def stable_school_uuid(data: dict[str, Any]) -> str:
    return school_uuid(school_canonical_key(data))


def stable_education_edge_uuid(person_id: str, school_id: str, degree: str = "", field_of_study: str = "", start_year: Any = "", end_year: Any = "") -> str:
    key = "|".join(_clean(v) for v in (degree, field_of_study, start_year, end_year))
    return education_edge_uuid(person_id, school_id, key)


def stable_location_uuid(location: dict[str, Any]) -> str:
    key = "|".join(_key_text(location.get(k)) for k in ("city", "state", "country", "location_raw"))
    return stable_location_id_from_key(key)


def stable_summary_uuid(person_id: str) -> str:
    return summary_uuid(person_id)


def _company_from_experience(exp: dict[str, Any], local_map: dict[str, str] | None = None) -> dict[str, Any]:
    identity = resolve_company_identity(exp)
    canonical_key = company_canonical_key(exp, local_map=local_map)
    canonical_row = canonical_row_by_key(canonical_key)
    raw_name = identity.get("company_name") or _first(exp, "company_name", "company", "organization", "name")
    name = (canonical_row.get("canonical_name") if canonical_row else "") or raw_name
    description = _first(exp, "company_description")
    semantic_text = " ".join(part for part in [name, description, _first(exp, "industry", "sector")] if part)
    company_urn = company_uuid(canonical_key)
    aliases: list[str] = []
    for alias in [name, raw_name, *((canonical_row.get("aliases") or []) if canonical_row else [])]:
        clean_alias = _clean(alias)
        if clean_alias and clean_alias not in aliases:
            aliases.append(clean_alias)
    entity_sector = _first(exp, "industry", "sector", "entity_sector_text")
    stage = _first(exp, "stage", "company_stage")
    customer_type = _first(exp, "customer_type", "customer_types")
    doc2query = []
    if name:
        doc2query.append(f"{name} company")
    if entity_sector:
        doc2query.append(f"{entity_sector} company")
    canonical_slug = canonical_key.split(":", 1)[1] if canonical_key.startswith("linkedin_company:") else ""
    linkedin_url = (
        identity.get("company_linkedin_url")
        or _first(exp, "company_linkedin_url", "linkedin_url")
        or (f"https://www.linkedin.com/company/{canonical_slug}" if canonical_slug else "")
    )
    parent_id = canonical_parent_uuid(canonical_key)
    record = {
        "id": company_urn,
        "company_urn": company_urn,
        "company_name": name,
        "original_name": raw_name or name,
        "name_aliases": aliases,
        "name_aliases_text": " ".join(aliases),
        "semantic_text": semantic_text,
        "entity_sector_text": entity_sector,
        "word_text": entity_sector,
        "char_text": " ".join(aliases),
        "d2q_text": " ".join(doc2query),
        "doc2query": doc2query,
        "website_domain": _first(exp, "website_domain", "domain") or (((canonical_row.get("domains") or [""])[0]) if canonical_row else ""),
        "linkedin_url": linkedin_url,
        "logo_url": _first(exp, "logo_url", "company_logo_url"),
        "description": description,
        "city": _first(exp, "city"),
        "state": _first(exp, "state"),
        "country": _first(exp, "country"),
        "metro_area": _first(exp, "metro_area"),
        "macro_region": _first(exp, "macro_region"),
        "headcount": _number_or_none(exp.get("headcount") or exp.get("company_headcount")),
        "founded_year": _int_or_none(exp.get("founded_year") or exp.get("company_founded_year")),
        "funding_total": _number_or_none(exp.get("funding_total") or exp.get("company_funding_total")),
        "funding_stage": _first(exp, "funding_stage", "company_funding_stage") or "VENTURE_UNKNOWN",
        "stage": stage,
        "last_funding_at": _first(exp, "last_funding_at", "company_last_funding_at"),
        "valuation": _number_or_none(exp.get("valuation") or exp.get("company_valuation")),
        "entity_types": exp.get("entity_types") or exp.get("company_entity_types") or [],
        "sector_types": exp.get("sector_types") or exp.get("company_sector_types") or [],
        "technology_types": exp.get("technology_types") or exp.get("company_technology_types") or [],
        "customer_type": customer_type,
        "investor_urns": exp.get("investor_urns") or exp.get("company_investor_urns") or [],
        "accelerators": exp.get("accelerators") or [],
        "yc_batches": exp.get("yc_batches") or [],
        "ownership_status": _first(exp, "ownership_status"),
        "company_type": _first(exp, "company_type"),
        "confidence_score": _number_or_none(exp.get("confidence_score")) or 0.0,
        "allowed_operator_ids": [],
        "rapidapi_company_id": identity.get("rapidapi_company_id") or clean_company_id(exp.get("rapidapi_company_id")) or (((canonical_row.get("li_company_ids") or [""])[0]) if canonical_row else ""),
        "company_public_identifier": canonical_slug or identity.get("company_public_identifier", ""),
        "company_key": canonical_key,
        "canonical_key": canonical_key,
    }
    if parent_id:
        record["parent_company_id"] = parent_id
    return record


def build_company_corpus(people_rows: list[dict[str, Any]], default_operator_id: str | None = None) -> list[dict[str, Any]]:
    local_map = build_local_company_map(people_rows or [])
    by_id: dict[str, dict[str, Any]] = {}
    counts: Counter[str] = Counter()
    for row in people_rows or []:
        for exp in _json_list(row.get("work_experiences")):
            if not isinstance(exp, dict):
                continue
            company = _company_from_experience(exp, local_map=local_map)
            company["allowed_operator_ids"] = _allowed_operator_ids(row, default_operator_id)
            if not company["company_name"] and not (company["rapidapi_company_id"] or company["linkedin_url"]):
                continue
            cid = company["id"]
            counts[cid] += 1
            existing = by_id.setdefault(cid, company)
            if existing is not company:
                # Merge aliases observed across unified records (e.g. Facebook + Meta)
                merged_aliases = list(dict.fromkeys([*(existing.get("name_aliases") or []), *(company.get("name_aliases") or [])]))
                existing["name_aliases"] = merged_aliases
                existing["name_aliases_text"] = " ".join(merged_aliases)
                existing["char_text"] = " ".join(merged_aliases)
                existing["allowed_operator_ids"] = list(
                    dict.fromkeys([*(existing.get("allowed_operator_ids") or []), *(company.get("allowed_operator_ids") or [])])
                )
                for key, value in company.items():
                    if value not in (None, "", []) and existing.get(key) in (None, "", []):
                        existing[key] = value
    return [{**by_id[cid], "person_count": counts[cid]} for cid in sorted(by_id)]


def _allowed_operator_ids(row: dict[str, Any], default_operator_id: str | None = None) -> list[str]:
    parsed = parse_jsonish(row.get("allowed_operator_ids") or row.get("operator_ids"), None)
    if isinstance(parsed, list):
        return [_clean(v) for v in parsed if _clean(v)]
    text = _clean(parsed or "")
    ids = [part.strip() for part in text.split(",") if part.strip()]
    return ids or [default_operator_id or "local:user"]


def _school_name(edu: dict[str, Any]) -> str:
    school = edu.get("school")
    if isinstance(school, dict):
        return _first(school, "name", "school_name")
    return _first(edu, "school_name", "school", "name")


def _degree_normalized(degree: str) -> str:
    compact = re.sub(r"[^a-z]", "", degree.lower())
    if compact in {"bs", "bsc", "ba", "bachelors", "bachelorofscience"}:
        return "Bachelor"
    if compact == "mba":
        return "MBA"
    if compact in {"ms", "msc", "ma", "masters", "masterofscience"}:
        return "Master"
    if compact in {"phd", "doctorate"}:
        return "PhD"
    return degree.strip().title() if degree else ""


def _education_record(row: dict[str, Any], edu: dict[str, Any], default_operator_id: str | None = None) -> dict[str, Any] | None:
    school_name = _school_name(edu)
    if not school_name:
        return None
    person_uuid = stable_person_uuid(row)
    school_payload = {**edu, "school_name": school_name}
    school_uuid = stable_school_uuid(school_payload)
    parent = parent_row(school_uuid, school_name, school_canonical_key(school_payload))
    degree = _first(edu, "degree", "degree_name")
    field = _first(edu, "field_of_study", "fieldOfStudy", "field", "major")
    start_year = _year(edu, "start_year", "starts_at", "start_date")
    end_year = _year(edu, "end_year", "ends_at", "end_date")
    graduation_year = _year(edu, "graduation_year", "graduated_at") or end_year
    return {
        "id": stable_education_edge_uuid(person_uuid, school_uuid, degree, field, start_year or "", end_year or ""),
        "person_id": person_uuid,
        "base_id": person_uuid,
        "education_id": school_uuid,
        "canonical_education_id": parent["id"] if parent else school_uuid,
        "school_name": school_name,
        "degree": degree,
        "degree_normalized": _degree_normalized(degree),
        "field_of_study": field,
        "start_year": start_year,
        "end_year": end_year,
        "graduation_year": graduation_year,
        "allowed_operator_ids": _allowed_operator_ids(row, default_operator_id),
        "school_canonical_key": school_canonical_key(school_payload),
    }


def build_education_corpus(people_rows: list[dict[str, Any]], default_operator_id: str | None = None) -> dict[str, list[dict[str, Any]]]:
    education_by_id: dict[str, dict[str, Any]] = {}
    schools: dict[str, dict[str, Any]] = {}
    school_people: dict[str, set[str]] = {}
    for row in people_rows or []:
        for edu in _json_list(row.get("education")):
            if not isinstance(edu, dict):
                continue
            rec = _education_record(row, edu, default_operator_id)
            if not rec:
                continue
            education_by_id[rec["id"]] = rec
            sid = rec["canonical_education_id"]
            parent = parent_row(rec["education_id"], rec["school_name"], rec["school_canonical_key"])
            school_name, canonical_key = (parent["school_name"], parent["key"]) if parent else (rec["school_name"], rec["school_canonical_key"])
            schools.setdefault(sid, {"id": sid, "school_name": school_name, "person_count": 0, "canonical_key": canonical_key})
            school_people.setdefault(sid, set()).add(rec["person_id"])
    for sid, people in school_people.items():
        schools[sid]["person_count"] = len(people)
    return {"education": [education_by_id[k] for k in sorted(education_by_id)], "schools": [schools[k] for k in sorted(schools)]}


def build_location_corpus(people_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    people: dict[str, set[str]] = {}
    for row in people_rows or []:
        loc = {
            "city": _first(row, "city"),
            "state": _first(row, "state"),
            "country": _first(row, "country"),
            "location_raw": _first(row, "location_raw", "location"),
            "metro_area": _first(row, "metro_area") or _first_list_value(row.get("metro_areas")),
            "macro_region": _first(row, "macro_region"),
        }
        if not any(loc.values()):
            continue
        lid = stable_location_uuid(loc)
        by_id.setdefault(lid, {"id": lid, **loc, "person_count": 0})
        people.setdefault(lid, set()).add(stable_person_uuid(row))
    for lid, person_ids in people.items():
        by_id[lid]["person_count"] = len(person_ids)
    return [by_id[k] for k in sorted(by_id)]


def _summary_text(row: dict[str, Any]) -> str:
    parts = [_first(row, "full_name"), _first(row, "headline"), _first(row, "summary")]
    experiences: list[str] = []
    for exp in _json_list(row.get("work_experiences"))[:3]:
        if isinstance(exp, dict):
            title = _first(exp, "title", "position", "role")
            company = _first(exp, "company_name", "company", "organization")
            if title or company:
                experiences.append(" at ".join(p for p in [title, company] if p))
    if experiences:
        parts.append("Experience: " + "; ".join(experiences))
    schools = [_school_name(edu) for edu in _json_list(row.get("education"))[:2] if isinstance(edu, dict) and _school_name(edu)]
    if schools:
        parts.append("Education: " + "; ".join(schools))
    return "\n".join(part for part in parts if part).strip()


def _tech_skills(row: dict[str, Any], text: str) -> list[str]:
    parsed = parse_jsonish(row.get("tech_skills"), None)
    if isinstance(parsed, list):
        return [_clean(v) for v in parsed if _clean(v)]
    skills: list[str] = []
    labels = {"python": "Python", "javascript": "JavaScript", "typescript": "TypeScript", "react": "React", "ai": "AI", "ml": "ML", "machine learning": "Machine Learning", "infrastructure": "Infrastructure", "security": "Security"}
    lowered = text.lower()
    for needle, label in labels.items():
        if re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", lowered) and label not in skills:
            skills.append(label)
    return skills


def build_summary_records(
    people_rows: list[dict[str, Any]],
    default_operator_id: str | None = None,
    *,
    synthesized_summaries: dict[str, str] | None = None,
    career_synthesis_version: str = "v3_synth_v3",
) -> dict[str, list[dict[str, Any]]]:
    internal: list[dict[str, Any]] = []
    summaries: list[dict[str, Any]] = []
    synth_map = synthesized_summaries or {}
    for row in people_rows or []:
        pid = _first(row, "base_id", "person_id", "id") or stable_person_uuid(row)
        raw_text = _summary_text(row)
        synth_text = str(synth_map.get(pid) or "").strip()
        text = synth_text or raw_text
        internal.append({
            "id": stable_summary_uuid(pid),
            "person_id": pid,
            "base_id": pid,
            "text": text,
            "career_synthesis_version": career_synthesis_version if synth_text else "",
        })
        word_tokens = _word_tokenize(text)
        summaries.append({
            "id": pid,
            "person_id": pid,
            "base_id": pid,
            "summary": text,
            "summary_tokens": list(word_tokens),
            "word_tokens": word_tokens,
            "phrase_tokens": _phrase_tokens(text),
            "tech_skills": _tech_skills(row, text),
            "allowed_operator_ids": _allowed_operator_ids(row, default_operator_id),
        })
    return {"internal_text": sorted(internal, key=lambda r: r["id"]), "summaries": sorted(summaries, key=lambda r: r["id"])}


def jsonl_dumps(rows: list[dict[str, Any]]) -> str:
    return "".join(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n" for row in rows)
