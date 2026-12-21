#!/usr/bin/env python3
"""Checkpointed company enrichment stage producing Aleph companies_corpus_v3.

Provider modes:
- artifact: replay precomputed real Aleph-shaped companies_corpus_v3 records from
  a local JSONL artifact, keyed by normalized company_name, preserving the local
  company_urn.
- openai/llm: explicit paid provider; blocked unless --allow-paid is set,
  uses the OpenAI SDK with checkpointing when approved.

Use --dry-run to validate/count/estimate without writing fake enriched outputs
or making provider calls.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402
from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI  # noqa: E402
from packs.shared import models  # noqa: E402
from packs.indexing.lib.io import iter_jsonl, read_json, read_jsonl, write_json  # noqa: E402
from packs.shared.endpoints import openai_base_url  # noqa: E402
from packs.indexing.lib.openai_usage_tiers import env_or_profile_int  # noqa: E402

from packs.indexing.lib.llm_config import (  # noqa: E402
    DEFAULT_OPENAI_TIMEOUT_SECONDS,
    DEFAULT_OPENAI_CONCURRENCY, CHAT_MODEL_PRICES_PER_1K_USD, api_call_kwargs,
    openai_price_multiplier,
)
from packs.indexing.lib.openai_stream import StopStreaming, drain_pool  # noqa: E402
from packs.indexing.lib.company_canonical import (  # noqa: E402
    _GENERIC_COMPANY_NAMES as CANONICAL_GENERIC_COMPANY_NAMES,
    normalize_company_name,
)
from packs.indexing.lib.company_curated_canon import lookup_curated_canon  # noqa: E402
from packs.indexing.primitives.enrich_companies_checkpointed import rapidapi_company  # noqa: E402
from packs.shared.linkedin_api import LinkedInApiConfig  # noqa: E402

DEFAULT_CHECKPOINT_EVERY = 1000
WORD_RE = re.compile(r"[a-z0-9]+")
ALEPH_COMPANY_FIELDS = [
    "company_urn",
    "company_name",
    "original_name",
    "name_aliases",
    "description",
    "city",
    "state",
    "country",
    "metro_area",
    "macro_region",
    "headcount",
    "founded_year",
    "linkedin_url",
    "logo_url",
    "website_domain",
    "funding_total",
    "funding_stage",
    "last_funding_at",
    "valuation",
    "investor_urns",
    "stage",
    "accelerators",
    "yc_batches",
    "customer_type",
    "ownership_status",
    "company_type",
    "entity_types",
    "sector_types",
    "technology_types",
    "word_text",
    "char_text",
    "d2q_text",
    "doc2query",
    "semantic_text",
    "confidence_score",
    "signals_semantic_text",
    "signals_doc2query",
]
CLASSIFICATION_FIELDS = {
    "entity_types",
    "sector_types",
    "word_text",
    "d2q_text",
    "doc2query",
    "semantic_text",
    "confidence_score",
    "customer_type",
    "company_type",
    "ownership_status",
    "technology_types",
    "stage",
    "funding_stage",
    "accelerators",
    "yc_batches",
    "signals_semantic_text",
    "signals_doc2query",
}
FACTUAL_BACKFILL_FIELDS = {
    "description",
    "website_domain",
    "headcount",
    "founded_year",
    "funding_total",
    "valuation",
    "last_funding_at",
    "investor_urns",
    "city",
    "state",
    "country",
    "metro_area",
    "macro_region",
    "logo_url",
}
GENERIC_COMPANY_NAMES = CANONICAL_GENERIC_COMPANY_NAMES | frozenset({
    "freelance (self employed)",
    "multiple companies",
    "n/a",
    "personal",
    "self",
    "something new",
    "startups",
    "stealth ai startup",
    "stealth company",
    "various",
    "various companies",
    "various startups",
})
DISQUALIFYING_VBS_OWNERSHIP_STATUSES = frozenset({"PUBLIC", "ACQUIRED_OR_MERGED"})
DISQUALIFYING_VBS_FUNDING_STAGES = frozenset({"EXITED"})
MUTUALLY_EXCLUSIVE_VBS_ENTITY_TYPES = frozenset({
    "government_public_sector",
    "sovereign_wealth_fund",
    "foundation_endowment",
    "nonprofit",
    "vc_firm",
    "pe_firm",
    "family_office",
})
GENERIC_WEBSITE_DOMAINS = frozenset({
    "angel.co",
    "angellist.com",
    "facebook.com",
    "github.com",
    "gmail.com",
    "harmonic.ai",
    "hotmail.com",
    "instagram.com",
    "linkedin.com",
    "medium.com",
    "notion.so",
    "squarespace.com",
    "substack.com",
    "twitter.com",
    "wellfound.com",
    "wixsite.com",
    "wordpress.com",
    "x.com",
    "yahoo.com",
    "youtube.com",
})

# Canonical taxonomy IDs — aligned with prod combined_enrichment.py.
# The SYSTEM_PROMPT below carries the full descriptions; these sets are used
# only for normalisation / validation bookkeeping.
OBSERVED_ENTITY_TYPES = {
    "venture_backed_startup",
    "nonprofit",
    "government_public_sector",
    "vc_firm",
    "club_association",
    "bank",
    "insurance_carrier",
    "pe_firm",
    "foundation_endowment",
    "family_office",
    "sovereign_wealth_fund",
}
OBSERVED_SECTOR_TYPES = {
    "3d_printing", "aerospace", "agriculture_tech", "ai_ml", "ar_vr",
    "bio_synbio", "climate_energy_tech", "commerce_tech", "construction_tech",
    "creator_tools", "crypto", "cybersecurity", "data", "dating",
    "deep_tech", "defense_tech", "devops", "diagnostics", "edtech",
    "fintech", "gaming_gambling_tech", "govtech", "hardware", "health_tech",
    "hr_tech", "infra_devtools", "insurtech", "iot", "legal_tech",
    "manufacturing_tech", "marketplaces", "marketing_tech", "material_science",
    "medical_devices", "mortgagetech", "networking_hardware",
    "nonprofit_philanthropy_tech", "oil_gas_tech", "oncology",
    "physical_compute", "real_estate_tech", "restaurant_hospitality_tech",
    "robotics_drones", "saas", "sales_tech", "semiconductors",
    "social_networking", "sports_wellness_tech", "supply_chain_logistics",
    "telco", "therapies", "transportation_mobility", "travel_tech",
}
OBSERVED_CUSTOMER_TYPES = {"Business (B2B)", "Consumer (B2C)", "Government (B2G)"}
OBSERVED_FUNDING_STAGES = {
    "PRE_SEED", "SEED", "SERIES_A", "SERIES_B", "SERIES_C", "SERIES_D", "SERIES_E",
    "SERIES_F", "SERIES_G", "SERIES_H", "SERIES_I", "VENTURE_UNKNOWN", "EXITED",
    "OUT_OF_BUSINESS", "STEALTH",
}
OBSERVED_COMPANY_TYPES = {"STARTUP", "UNKNOWN", "SCHOOL"}
OBSERVED_OWNERSHIP_STATUSES = {
    "PRIVATE", "ACQUIRED_OR_MERGED", "PUBLIC", "ACTIVE", "OUT_OF_BUSINESS", "INACTIVE",
    "IPO_REGISTRATION", "MANAGING",
}
REQUIRED_PROVIDER_OUTPUT_FIELDS = {
    "entity_types",
    "sector_types",
    "confidence_score",
    "doc2query",
    "semantic_text",
}

# Structured output schema for company enrichment.
COMPANY_RESPONSE_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "company_classification",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "entity_types": {
                    "type": "array",
                    "items": {"type": "string", "enum": sorted(OBSERVED_ENTITY_TYPES)},
                },
                "sector_types": {
                    "type": "array",
                    "items": {"type": "string", "enum": sorted(OBSERVED_SECTOR_TYPES)},
                },
                "confidence_score": {"type": "number"},
                "semantic_text": {"type": "string"},
                "doc2query": {"type": "array", "items": {"type": "string"}},
                "signals_semantic_text": {"type": "string"},
                "signals_doc2query": {"type": "array", "items": {"type": "string"}},
            },
            "required": [
                "entity_types", "sector_types", "confidence_score",
                "semantic_text", "doc2query",
                "signals_semantic_text", "signals_doc2query",
            ],
            "additionalProperties": False,
        },
    },
}


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def add_timing(state: dict[str, Any], name: str, seconds: float) -> None:
    timings = state.setdefault("timings", {})
    timings[name] = round(float(timings.get(name, 0.0) or 0.0) + seconds, 3)


def emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True))


def clean(value: Any) -> str:
    return "" if value is None else str(value).strip()


def norm_name(value: Any) -> str:
    return re.sub(r"\s+", " ", clean(value).lower()).strip()


def company_slug(row: dict[str, Any], rapidapi_context: dict[str, Any] | None = None) -> str:
    """LinkedIn company slug — the stable cross-source reuse key. ``company_urn``
    cannot be used to join: the corpus carries the Harmonic urn while locally we
    mint a UUIDv5 from the slug, so they never match. The slug is identical on
    both sides (people.csv carries company_public_identifier; corpus rows carry
    linkedin_url), so it survives company-name drift ('Google' vs 'Google LLC')."""
    pid = clean(row.get("company_public_identifier"))
    if pid:
        return pid.lower()
    key = clean(row.get("company_key"))
    if key.lower().startswith("linkedin_company:"):
        return key.split(":", 1)[1].lower()
    match = re.search(r"/company/([^/?#]+)", clean(row.get("linkedin_url")), re.IGNORECASE)
    if match:
        return match.group(1).strip().rstrip("/").lower()
    if rapidapi_context:
        uname = clean(rapidapi_context.get("universal_name"))
        if uname:
            return uname.lower()
    return ""


def normalize_website_domain(value: Any) -> str:
    """Reduce a website URL to a bare domain, e.g. 'https://www.acme.com/about' -> 'acme.com'."""
    text = clean(value).lower()
    if not text:
        return ""
    text = re.sub(r"^[a-z][a-z0-9+.-]*://", "", text)
    text = re.split(r"[/?#]", text, maxsplit=1)[0]
    text = text.split("@")[-1].split(":", 1)[0]
    if text.startswith("www."):
        text = text[len("www."):]
    return text


def company_domain(row: dict[str, Any], rapidapi_context: dict[str, Any] | None = None) -> str:
    """Normalized non-generic website domain from the row or RapidAPI context."""
    for raw in (row.get("website_domain"), (rapidapi_context or {}).get("website")):
        dom = normalize_website_domain(raw)
        if dom and dom not in GENERIC_WEBSITE_DOMAINS:
            return dom
    return ""


_EMPLOYEE_BIO_PREFIX_RE = re.compile(
    r"^(?:I |My |As a |I'm |I’m |I was |I have |Worked at |Currently )"
)


def is_generic_company_name(name: Any) -> bool:
    folded = normalize_company_name(name)
    raw = norm_name(name)
    return bool((folded and folded in GENERIC_COMPANY_NAMES) or (raw and raw in GENERIC_COMPANY_NAMES))


def looks_like_employee_bio(text: Any) -> bool:
    s = clean(text)
    return bool(s and _EMPLOYEE_BIO_PREFIX_RE.match(s))


def is_unusable_artifact_row(row: dict[str, Any]) -> bool:
    """Reject cached corpus rows that should NEVER be replayed into fresh builds:
    - 'Insufficient information to classify' refusals (should re-fetch RapidAPI & classify)
    - Generic employment placeholders (Self-Employed, Freelance, Stealth Startup, etc.)
    - Empty/blank shell rows carrying neither a company name nor tags/description
    """
    if not isinstance(row, dict):
        return True
    if is_generic_company_name(row.get("company_name")):
        return True
    sem = clean(row.get("semantic_text")).lower()
    if "insufficient information to classify" in sem or sem.startswith("insufficient information"):
        return True
    if (
        not clean(row.get("company_name"))
        and not clean(row.get("description"))
        and not listify(row.get("entity_types"))
        and not listify(row.get("sector_types"))
    ):
        return True
    return False


def neutral_generic_company(shaped: dict[str, Any]) -> dict[str, Any]:
    """Emit a clean, untagged company row for generic employment-status placeholders
    without hitting RapidAPI, the past corpus, or OpenAI."""
    name = clean(shaped.get("company_name"))
    clean_row = dict(shaped)
    clean_row.update({
        "description": "",
        "city": "",
        "state": "",
        "country": "",
        "metro_area": "",
        "macro_region": "",
        "headcount": None,
        "founded_year": None,
        "logo_url": "",
        "website_domain": "",
        "funding_total": None,
        "funding_stage": "VENTURE_UNKNOWN",
        "valuation": None,
        "last_funding_at": None,
        "investor_urns": [],
        "stage": "",
        "accelerators": [],
        "yc_batches": [],
        "customer_type": "",
        "ownership_status": "",
        "company_type": "",
        "entity_types": [],
        "sector_types": [],
        "technology_types": [],
        "word_text": "",
        "char_text": name,
        "doc2query": [],
        "d2q_text": "",
        "semantic_text": name,
        "confidence_score": 0.0,
        "signals_semantic_text": "",
        "signals_doc2query": [],
    })
    return shape_company(clean_row)


def artifact_index_keys(row: dict[str, Any]) -> list[str]:
    """Keys under which a precomputed corpus artifact row can be indexed."""
    if is_unusable_artifact_row(row):
        return []
    keys: list[str] = []
    slug = company_slug(row)
    if slug:
        keys.append(f"slug:{slug}")
    name = norm_name(row.get("company_name"))
    dom = company_domain(row)
    if dom and name and not is_generic_company_name(name):
        keys.append(f"domain_name:{dom}|{name}")
    if name and not is_generic_company_name(name):
        keys.append(f"name:{name}")
    return keys


def company_lookup_keys(row: dict[str, Any], rapidapi_context: dict[str, Any] | None = None) -> list[str]:
    """Reuse-match keys for looking up an input company row, strongest first.

    1. LinkedIn slug (``slug:<slug>``).
    2. Exact non-generic ``(website_domain, normalized company_name)`` pair — handles
       LinkedIn slug renames (e.g. ``orbithq`` vs ``orbitbank`` on ``orbit.example``)
       without falsely collapsing subsidiaries or distinct companies sharing a domain.
    3. Bare normalized name (``name:<name>``) ONLY when the input row has NO LinkedIn
       slug and is not a generic placeholder name. Rows with a LinkedIn slug never fall
       back to bare name matching, preventing cross-company poisoning (e.g. ``orbithq``
       hitting ``orbit-fund``).
    """
    if is_generic_company_name(row.get("company_name")):
        return []
    keys: list[str] = []
    slug = company_slug(row, rapidapi_context)
    if slug:
        keys.append(f"slug:{slug}")
    name = norm_name(row.get("company_name"))
    dom = company_domain(row, rapidapi_context)
    if dom and name and not is_generic_company_name(name):
        keys.append(f"domain_name:{dom}|{name}")
    if not slug and name and not is_generic_company_name(name):
        keys.append(f"name:{name}")
    return keys


def company_index_keys(row: dict[str, Any], rapidapi_context: dict[str, Any] | None = None) -> list[str]:
    """Backwards-compatible alias for input lookup keys."""
    return company_lookup_keys(row, rapidapi_context)


def _domains_conflict(input_dom: str, hit_row: dict[str, Any]) -> bool:
    if not input_dom:
        return False
    hit_dom = company_domain(hit_row)
    return bool(hit_dom and hit_dom != input_dom)


def lookup_artifact_row(
    artifact: dict[str, dict[str, Any]],
    row: dict[str, Any],
    rapidapi_context: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Find a compatible precomputed artifact row by slug, (domain, name), or slug-less name."""
    input_dom = company_domain(row, rapidapi_context)
    for key in company_lookup_keys(row, rapidapi_context):
        hit = artifact.get(key)
        if hit and not _domains_conflict(input_dom, hit):
            return hit
    return None


def apply_rapidapi_context(record: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """Backfill RapidAPI company facts onto the output record.

    Only fills fields that are empty/zero on the record; never overwrites
    non-empty existing values.
    """
    if not context:
        return record
    if not clean(record.get("description")) and context.get("description"):
        record["description"] = clean(context["description"])
    if not record.get("headcount") and context.get("headcount"):
        record["headcount"] = context["headcount"]
    if not record.get("founded_year") and context.get("founded_year"):
        record["founded_year"] = context["founded_year"]
    if not clean(record.get("website_domain")) and context.get("website"):
        domain = normalize_website_domain(context["website"])
        if domain:
            record["website_domain"] = domain
    if not clean(record.get("logo_url")) and context.get("logo_url"):
        record["logo_url"] = context["logo_url"]
    if not clean(record.get("city")) and context.get("city"):
        record["city"] = clean(context["city"])
    if not clean(record.get("state")) and context.get("state"):
        record["state"] = clean(context["state"])
    if not clean(record.get("country")) and context.get("country"):
        record["country"] = clean(context["country"])
    return record


def rapidapi_key(row: dict[str, Any]) -> str:
    """How a company's RapidAPI payload is keyed: its RapidAPI company id, else
    ``slug:<LinkedIn slug>``. Empty when the row has neither handle."""
    rid = clean(row.get("rapidapi_company_id"))
    if rid:
        return rid
    slug = company_slug(row)
    return f"slug:{slug}" if slug else ""


def resolve_rapidapi_context(row: dict[str, Any], rapidapi_lookup: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The RapidAPI company context for a company row, by the row's own id or slug."""
    raw_resp = rapidapi_lookup.get(rapidapi_key(row)) if rapidapi_lookup else None
    return rapidapi_company.extract_company_context(raw_resp) if raw_resp else {}


def atomic_write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    count = 0
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
                count += 1
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return count


def listify(value: Any) -> list[Any]:
    if value in (None, ""):
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if text[0:1] == "[":
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    return parsed
            except json.JSONDecodeError:
                pass
        if "," in text:
            return [part.strip() for part in text.split(",") if part.strip()]
        return [text]
    return [value]


def first_present(row: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = row.get(key)
        if value not in (None, "", []):
            return value
    return None


def normalize_confidence(value: Any) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, confidence))


def normalize_customer_type(value: Any) -> str:
    if isinstance(value, list):
        value = " ".join(clean(item) for item in value)
    text = clean(value)
    upper = text.upper()
    if "B2G" in upper or "GOVERNMENT" in upper:
        return "Government (B2G)"
    if "B2C" in upper or "CONSUMER" in upper:
        return "Consumer (B2C)"
    if "B2B" in upper or "BUSINESS" in upper:
        return "Business (B2B)"
    return text if text in OBSERVED_CUSTOMER_TYPES else text


def validate_provider_output(payload: dict[str, Any]) -> None:
    missing = sorted(field for field in REQUIRED_PROVIDER_OUTPUT_FIELDS if field not in payload)
    if missing:
        raise RuntimeError(f"company classification provider output missing required fields: {', '.join(missing)}")


def _dedupe_clean_list(values: Iterable[Any]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in values:
        text = clean(item)
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


def strip_disqualified_vbs(
    entity_types: Iterable[Any],
    *,
    ownership_status: Any = "",
    funding_stage: Any = "",
) -> list[str]:
    cleaned = _dedupe_clean_list(entity_types)
    if "venture_backed_startup" not in cleaned:
        return cleaned
    os_val = clean(ownership_status).upper()
    fs_val = clean(funding_stage).upper()
    if (
        os_val in DISQUALIFYING_VBS_OWNERSHIP_STATUSES
        or fs_val in DISQUALIFYING_VBS_FUNDING_STAGES
        or bool(set(cleaned) & MUTUALLY_EXCLUSIVE_VBS_ENTITY_TYPES)
    ):
        return [tag for tag in cleaned if tag != "venture_backed_startup"]
    return cleaned


def normalize_classification_output(payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize real provider/artifact output while enforcing taxonomy invariants."""

    out = dict(payload)
    for key in ("entity_types", "sector_types", "technology_types", "accelerators", "yc_batches", "doc2query", "signals_doc2query"):
        out[key] = _dedupe_clean_list(listify(out.get(key)))
    out["customer_type"] = normalize_customer_type(out.get("customer_type"))
    out["confidence_score"] = normalize_confidence(out.get("confidence_score"))
    for key in ("word_text", "d2q_text", "semantic_text", "signals_semantic_text", "stage", "company_type", "ownership_status"):
        if key in out:
            out[key] = clean(out.get(key))
    orig_et = list(out.get("entity_types") or [])
    out["entity_types"] = strip_disqualified_vbs(
        orig_et,
        ownership_status=out.get("ownership_status"),
        funding_stage=out.get("funding_stage"),
    )
    if out["entity_types"] != orig_et:
        out["word_text"] = " ".join(
            tag.replace("_", " ") for tag in [*out["entity_types"], *out.get("sector_types", [])] if tag
        )
    return out


def apply_curated_canon(
    record: dict[str, Any],
    rapidapi_context: dict[str, Any] | None = None,
    *,
    source_row: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Overlay checked-in curated company canon tags with highest priority."""
    lookup_input = dict(record)
    if source_row:
        # Source row identity takes precedence over artifact-copied URLs/domains so a
        # matched artifact cannot shadow the input company's own LinkedIn handle.
        slug_keys = ("company_public_identifier", "public_identifier", "linkedin_slug", "company_key", "linkedin_url", "company_linkedin_url")
        if any(clean(source_row.get(k)) for k in slug_keys):
            for k in slug_keys:
                lookup_input.pop(k, None)
            for k in slug_keys:
                if clean(source_row.get(k)):
                    lookup_input[k] = source_row[k]
        if clean(source_row.get("website_domain")):
            lookup_input["website_domain"] = source_row["website_domain"]
    canon = lookup_curated_canon(lookup_input, rapidapi_context=rapidapi_context)
    if not canon:
        return record
    updated = dict(record)
    prev_tags = (list(updated.get("entity_types") or []), list(updated.get("sector_types") or []))
    updated["entity_types"] = list(canon["entity_types"])
    updated["sector_types"] = list(canon["sector_types"])
    if canon.get("ownership_status"):
        updated["ownership_status"] = canon["ownership_status"]
    if prev_tags != (updated["entity_types"], updated["sector_types"]):
        derived_words = " ".join(
            tag.replace("_", " ") for tag in [*updated["entity_types"], *updated["sector_types"]] if tag
        )
        updated["word_text"] = derived_words
    return shape_company(updated)


def shape_company(row: dict[str, Any]) -> dict[str, Any]:
    name = clean(row.get("company_name"))
    description = clean(row.get("description"))
    semantic = clean(row.get("semantic_text")) or " ".join(part for part in [name, description, clean(row.get("entity_sector_text"))] if part)
    word_text = clean(row.get("word_text") or row.get("entity_sector_text"))
    doc2query = listify(row.get("doc2query"))
    shaped = {
        "company_urn": clean(row.get("company_urn") or row.get("id")),
        "company_name": name,
        "original_name": clean(row.get("original_name")) or name,
        "name_aliases": listify(row.get("name_aliases")) or ([name] if name else []),
        "description": description,
        "city": clean(row.get("city")),
        "state": clean(row.get("state")),
        "country": clean(row.get("country")),
        "metro_area": clean(row.get("metro_area")),
        "macro_region": clean(row.get("macro_region")),
        "headcount": row.get("headcount"),
        "founded_year": row.get("founded_year"),
        "linkedin_url": clean(row.get("linkedin_url")),
        "logo_url": clean(row.get("logo_url")),
        "website_domain": clean(row.get("website_domain")),
        "funding_total": row.get("funding_total"),
        "funding_stage": row.get("funding_stage") or "VENTURE_UNKNOWN",
        "last_funding_at": row.get("last_funding_at"),
        "valuation": row.get("valuation"),
        "investor_urns": listify(row.get("investor_urns")),
        "stage": clean(row.get("stage")),
        "accelerators": listify(row.get("accelerators")),
        "yc_batches": listify(row.get("yc_batches")),
        "customer_type": normalize_customer_type(row.get("customer_type")),
        "ownership_status": clean(row.get("ownership_status")),
        "company_type": clean(row.get("company_type")),
        "entity_types": listify(row.get("entity_types")),
        "sector_types": listify(row.get("sector_types")),
        "technology_types": listify(row.get("technology_types")),
        "word_text": word_text,
        "char_text": clean(row.get("char_text")) or " ".join([name, clean(row.get("website_domain"))]).strip(),
        "d2q_text": clean(row.get("d2q_text")) or " ".join(clean(item) for item in doc2query if clean(item)),
        "doc2query": doc2query,
        "semantic_text": semantic,
        "confidence_score": row.get("confidence_score") if row.get("confidence_score") not in (None, "") else 0.0,
        "signals_semantic_text": clean(row.get("signals_semantic_text")),
        "signals_doc2query": listify(row.get("signals_doc2query")),
    }
    shaped = normalize_classification_output(shaped)
    _LIST_FIELDS = {"name_aliases", "investor_urns", "entity_types", "sector_types", "technology_types", "accelerators", "yc_batches", "doc2query", "signals_doc2query"}
    out = {key: shaped.get(key, [] if key in _LIST_FIELDS else "") for key in ALEPH_COMPANY_FIELDS}
    # Carry through rapidapi_company_id for enrichment lookup (not persisted in final output).
    rid = clean(row.get("rapidapi_company_id"))
    if rid:
        out["_rapidapi_company_id"] = rid
    return out


def _artifact_richness(row: dict[str, Any]) -> tuple[int, int, int, int]:
    """Prefer richer, domain-grounded corpus rows when a key appears more than once."""
    return (
        1 if company_domain(row) else 0,
        1 if row.get("funding_total") else 0,
        1 if row.get("headcount") else 0,
        1 if clean(row.get("description")) else 0,
    )


def load_company_artifact(path: str | None, *, needed_keys: set[str]) -> dict[str, dict[str, Any]]:
    if not path:
        return {}
    artifact_path = Path(path)
    if not artifact_path.exists():
        raise SystemExit(f"missing company artifact: {artifact_path}")
    index: dict[str, dict[str, Any]] = {}
    for row in iter_jsonl(artifact_path):
        for key in artifact_index_keys(row):
            if key not in needed_keys:
                continue
            existing = index.get(key)
            if existing is None or _artifact_richness(row) > _artifact_richness(existing):
                index[key] = row
    return index


def merge_enrichment(local: dict[str, Any], enriched: dict[str, Any]) -> dict[str, Any]:
    merged = dict(local)
    enriched_copy = dict(enriched)
    # The combined prompt returns "confidence" not "confidence_score"; normalise.
    if "confidence" in enriched_copy and "confidence_score" not in enriched_copy:
        enriched_copy["confidence_score"] = enriched_copy.pop("confidence")
    # Derive legacy text fields from combined output when absent.
    if enriched_copy.get("doc2query") and not enriched_copy.get("d2q_text"):
        enriched_copy["d2q_text"] = " ".join(clean(q) for q in listify(enriched_copy["doc2query"]) if clean(q))
    if enriched_copy.get("semantic_text") and not enriched_copy.get("word_text"):
        enriched_copy["word_text"] = enriched_copy["semantic_text"]
    provider_payload = {field: local.get(field) for field in REQUIRED_PROVIDER_OUTPUT_FIELDS}
    for ctx_field in ("ownership_status", "funding_stage"):
        if clean(local.get(ctx_field)) and not clean(enriched_copy.get(ctx_field)):
            provider_payload[ctx_field] = local[ctx_field]
    provider_payload.update(enriched_copy)
    validate_provider_output(provider_payload)
    raw_et = _dedupe_clean_list(listify(provider_payload.get("entity_types")))
    normalized = normalize_classification_output(provider_payload)
    vbs_stripped = normalized.get("entity_types") != raw_et
    for key in CLASSIFICATION_FIELDS:
        if key in normalized and normalized.get(key) not in (None, ""):
            merged[key] = normalized[key]
    if vbs_stripped:
        merged["word_text"] = normalized.get("word_text", "")
    # Backfill factual metadata from a matched corpus row when missing locally so
    # historical funding/domain/headcount survive without overwriting fresher local values.
    for key in FACTUAL_BACKFILL_FIELDS:
        if merged.get(key) in (None, "", 0, 0.0, []):
            val = enriched_copy.get(key)
            if key == "description" and looks_like_employee_bio(val):
                continue
            if val not in (None, "", 0, 0.0, []):
                merged[key] = val
    if looks_like_employee_bio(merged.get("description")):
        merged["description"] = ""
    return shape_company(merged)


def apply_artifact(local: dict[str, Any], artifact: dict[str, dict[str, Any]], missing_policy: str) -> dict[str, Any] | None:
    if not artifact:
        raise RuntimeError("company artifact provider requires a non-empty precomputed artifact")
    cached = lookup_artifact_row(artifact, local)
    if cached:
        return apply_curated_canon(merge_enrichment(local, cached), source_row=local)
    if missing_policy == "error":
        raise RuntimeError(f"missing precomputed company artifact for company_name={local.get('company_name')!r}")
    if missing_policy == "skip":
        return None
    raise RuntimeError(f"unsupported artifact missing policy: {missing_policy}")


# ---------------------------------------------------------------------------
# Combined enrichment system prompt — ported from prod combined_enrichment.py.
# Entity types + sector types + search text fields in a single LLM call.
# ---------------------------------------------------------------------------
COMBINED_SYSTEM_PROMPT = """You are a company classifier and search-text generator. Return ONLY JSON.

<rules>
- Tag ALL that apply. Default to [] if unclear.
- Don't tag based on portfolio/investments/subsidiaries.
- Only tag what the company itself builds/operates.
- IMPORTANT: Use EXACT tag IDs from lists below. Never use group names like TECH/BIZ/FINTECH.
</rules>

<entity_types>
venture_backed_startup: VC-funded private co (seed/Series A+), not public/acquired
vc_firm: Primary mandate is minority VC investments
pe_firm: Control transactions, often leveraged
bank: Deposits/lending, includes neobanks
insurance_carrier: Offers insurance coverage
nonprofit: 501c3 or explicitly nonprofit/charity/NGO
government_public_sector: Gov owned/operated (agencies, GSEs, public schools, state universities)
family_office: Manages wealth for families (only if explicitly self-identifies)
sovereign_wealth_fund: State-owned, allocates governmental capital
foundation_endowment: Nonprofit investment entity for long-term mission
club_association: Membership-based org for social/recreational/cultural/professional activities
</entity_types>

<sector_types>
saas: Cloud business software (CRM, HR, finance, collaboration) with web/mobile UI
infra_devtools: Developer tools, APIs, SDKs, databases, backends, low-code builders
devops: CI/CD, deployment, monitoring, observability, incident response
data: Data warehouses, ETL, analytics, BI platforms, data engineering
ai_ml: AI/ML models, LLMs, agents, ML platforms (core product, not just AI features)
cybersecurity: Security tools, IAM, threat detection, compliance
physical_compute: Data centers, colocation, IaaS, GPU cloud
fintech: Payments, lending, banking software, trading platforms, crypto wallets
crypto: Blockchain, DeFi, Web3, L1/L2, exchanges, NFTs
insurtech: Insurance tech (underwriting, claims, digital carriers)
mortgagetech: Mortgage origination, underwriting, servicing software
hardware: Physical devices, electronics, wearables, consumer/enterprise hardware
semiconductors: Chips, processors, memory, fab equipment, EDA
networking_hardware: Routers, switches, fiber, wireless equipment
iot: Connected devices, sensors, smart home/industrial
telco: Telecom carriers, ISPs, mobile operators
deep_tech: Hard science/engineering R&D (physics, materials, quantum)
robotics_drones: Robots, drones, automation systems, autonomy
aerospace: Space, satellites, rockets, aircraft
3d_printing: Additive manufacturing
material_science: Advanced materials, composites, nanomaterials
health_tech: Healthcare software, telehealth, clinical tools, digital therapeutics
therapies: Drug development, therapeutics, gene/cell therapy
diagnostics: Medical testing, imaging, biomarkers
bio_synbio: Synthetic biology, molecular engineering, biomanufacturing
oncology: Cancer detection, treatment, research
medical_devices: Regulated medical equipment, implants, surgical robots
real_estate_tech: PropTech, property management, RE transactions
construction_tech: Construction software, BIM, project management
manufacturing_tech: Factory automation, MES, industrial IoT
supply_chain_logistics: Freight platforms, visibility, warehouse automation
transportation_mobility: Mobility platforms, EVs, autonomous vehicles, fleet mgmt
agriculture_tech: AgTech, precision farming, food production tech
oil_gas_tech: O&G exploration/production software
climate_energy_tech: Clean energy, batteries, grid software, carbon tech
defense_tech: Defense, national security, dual-use military tech
travel_tech: Travel booking, airline ops, trip management
restaurant_hospitality_tech: Restaurant/hotel software, POS, kitchen automation
commerce_tech: E-commerce platforms, checkout, merchant tools
marketplaces: Two-sided platforms matching supply/demand
gaming_gambling_tech: Games, game engines, esports, online gambling
ar_vr: AR/VR/XR hardware and software
sports_wellness_tech: Fitness apps, sports analytics, wellness tech
social_networking: Social networks, messaging, community platforms
dating: Dating/relationship platforms
creator_tools: Content creation, editing, publishing, monetization tools
hr_tech: HR software, recruiting, payroll, HRIS, workforce mgmt
sales_tech: CRM, sales automation, prospecting, revenue ops
marketing_tech: AdTech, marketing automation, attribution, campaigns
legal_tech: Contract mgmt, compliance, e-discovery, AI legal tools
edtech: Learning platforms, online schools, tutoring, training
govtech: Government software, permitting, benefits, public sector
nonprofit_philanthropy_tech: Fundraising, donor mgmt, grantmaking software
</sector_types>

<text_fields>
semantic_text: 2-3 sentence factual description of what the company does, its products, and market. Written for semantic search.
doc2query: 10-15 search queries someone would type to find this company (include company name, products, competitors, use cases).
signals_semantic_text: 2-3 sentences describing the types of people who work there, their skills, and expertise. Written for semantic search on people.
signals_doc2query: 15-20 search queries to find employees at this company (include titles, skills, location, team names).
</text_fields>

<examples>
Ramp → entity:venture_backed_startup sector:saas,fintech
Stripe → entity:venture_backed_startup sector:infra_devtools,fintech,commerce_tech
Anduril → entity:venture_backed_startup sector:hardware,defense_tech,robotics_drones,deep_tech
</examples>

<output>
{
  "entity_types":["venture_backed_startup"],
  "sector_types":["saas","ai_ml"],
  "confidence_score":0.85,
  "semantic_text":"Company builds X for Y market...",
  "doc2query":["query1","query2",...],
  "signals_semantic_text":"People at Company are skilled in...",
  "signals_doc2query":["title at company","skill at company",...]
}
</output>"""


def _build_company_context(local: dict[str, Any], rapidapi_context: dict[str, Any] | None = None) -> str:
    """Build a compact company context string for the user message.

    If *rapidapi_context* is provided (from ``extract_company_context``),
    its richer fields override the sparse local record.
    """
    rc = rapidapi_context or {}
    parts = [f"Company: {clean(local.get('company_name', 'Unknown'))!s}"]
    # Prefer RapidAPI description over position-description junk.
    desc = clean(rc.get("description") or local.get("description"))
    if desc:
        parts.append(f"Description: {desc[:600]}")
    domain = clean(rc.get("website") or local.get("website_domain"))
    if domain:
        parts.append(f"Website: {domain}")
    headcount = rc.get("headcount") or local.get("headcount")
    if headcount:
        parts.append(f"Headcount: {headcount}")
    funding = local.get("funding_total")
    if funding:
        parts.append(f"Funding: ${funding:,.0f}")
    stage = clean(local.get("funding_stage") or local.get("stage"))
    if stage and stage != "VENTURE_UNKNOWN":
        parts.append(f"Stage: {stage}")
    city = clean(rc.get("city") or local.get("city"))
    country = clean(rc.get("country") or local.get("country"))
    state = clean(rc.get("state") or local.get("state"))
    if city or country:
        parts.append(f"Location: {', '.join(p for p in [city, state, country] if p)}")
    founded = rc.get("founded_year") or local.get("founded_year")
    if founded:
        parts.append(f"Founded: {founded}")
    company_type = clean(rc.get("company_type_raw"))
    if company_type:
        parts.append(f"Type: {company_type}")
    industries = rc.get("industries") or []
    if industries:
        parts.append(f"Industries: {', '.join(str(i) for i in industries)}")
    specialties = rc.get("specialties") or []
    if specialties:
        parts.append(f"Specialties: {', '.join(str(s) for s in specialties[:10])}")
    return "\n".join(parts)


def openai_classification_payload(local: dict[str, Any], rapidapi_context: dict[str, Any] | None = None) -> dict[str, Any]:
    model = os.getenv("POWERPACKS_COMPANY_OPENAI_MODEL", models.INDEX_COMPANY_ALONE)
    payload: dict[str, Any] = {
        "model": model,
        "response_format": COMPANY_RESPONSE_SCHEMA,
        "messages": [
            {"role": "system", "content": COMBINED_SYSTEM_PROMPT},
            {"role": "user", "content": f"Classify this company:\n\n{_build_company_context(local, rapidapi_context)}"},
        ],
        **api_call_kwargs(model),
    }
    return payload


def _parse_chat_json(content: str | None, context: str) -> dict[str, Any]:
    raw = (content or "{}").strip()
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise RuntimeError(f"{context} returned non-object JSON")
    return parsed


async def call_openai_company_classifier_async(
    client: AsyncOpenAI,
    local: dict[str, Any],
    *,
    model: str | None,
    semaphore: asyncio.Semaphore,
    max_retries: int = 5,
    rapidapi_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = openai_classification_payload(local, rapidapi_context=rapidapi_context)
    if model:
        payload["model"] = model
    async with semaphore:
        attempt = 0
        while True:
            try:
                response = await client.chat.completions.create(**payload)
                return _parse_chat_json(response.choices[0].message.content, "OpenAI company classifier")
            except APIStatusError as exc:
                status = int(getattr(exc, "status_code", 0) or 0)
                if (status in {408, 409, 429} or status >= 500) and attempt < max_retries:
                    await asyncio.sleep(min(30.0, 1.0 * (2**attempt)))
                    attempt += 1
                    continue
                raise RuntimeError(f"OpenAI company classifier failed: HTTP {status}: {getattr(exc, 'message', str(exc))}") from exc
            except (APIConnectionError, APITimeoutError, TimeoutError, asyncio.TimeoutError) as exc:
                if attempt < max_retries:
                    await asyncio.sleep(min(30.0, 1.0 * (2**attempt)))
                    attempt += 1
                    continue
                raise RuntimeError(f"OpenAI company classifier failed: network: {exc}") from exc
            except json.JSONDecodeError as exc:
                if attempt < max_retries:
                    await asyncio.sleep(min(30.0, 1.0 * (2**attempt)))
                    attempt += 1
                    continue
                raise RuntimeError(f"OpenAI company classifier returned invalid JSON: {exc}") from exc


async def call_openai_company_classifiers_async(
    rows: list[dict[str, Any]],
    *,
    model: str | None,
    api_key: str,
    base_url: str,
    timeout: int,
    concurrency: int,
    max_retries: int = 5,
    rapidapi_contexts: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=timeout, max_retries=0)
    semaphore = asyncio.Semaphore(max(1, concurrency))
    contexts = rapidapi_contexts or [{}] * len(rows)
    try:
        return await asyncio.gather(*[
            call_openai_company_classifier_async(
                client, row, model=model, semaphore=semaphore,
                max_retries=max_retries, rapidapi_context=ctx or None,
            )
            for row, ctx in zip(rows, contexts)
        ])
    finally:
        await client.close()


async def stream_openai_company_classifiers_async(
    rows: list[dict[str, Any]],
    *,
    model: str | None,
    api_key: str,
    base_url: str,
    timeout: int,
    concurrency: int,
    max_retries: int = 5,
    rapidapi_contexts: list[dict[str, Any]] | None = None,
    on_result: Any,
) -> Any | None:
    """Stream (index, enrichment) pairs to on_result as each call completes."""
    client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=timeout, max_retries=0)
    semaphore = asyncio.Semaphore(max(1, concurrency))
    contexts = rapidapi_contexts or [{}] * len(rows)

    async def one(i: int) -> tuple[int, dict[str, Any]]:
        enrichment = await call_openai_company_classifier_async(
            client, rows[i], model=model, semaphore=semaphore,
            max_retries=max_retries, rapidapi_context=contexts[i] or None,
        )
        return i, enrichment

    def handle(pair: tuple[int, dict[str, Any]]) -> None:
        on_result(pair[0], pair[1])

    try:
        return await drain_pool([one(i) for i in range(len(rows))], handle)
    finally:
        await client.close()


def stream_openai_company_classifiers(
    rows: list[dict[str, Any]],
    *,
    model: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    timeout: int | None = None,
    concurrency: int | None = None,
    max_retries: int = 5,
    rapidapi_contexts: list[dict[str, Any]] | None = None,
    on_result: Any,
) -> Any | None:
    api_key = api_key or os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY or --api-key is required for --provider openai; no API call was made")
    if not rows:
        return None
    return asyncio.run(stream_openai_company_classifiers_async(
        rows,
        model=model,
        api_key=api_key,
        base_url=(base_url or openai_base_url()),
        timeout=timeout or int(os.getenv("POWERPACKS_OPENAI_TIMEOUT_SECONDS", str(DEFAULT_OPENAI_TIMEOUT_SECONDS))),
        concurrency=concurrency or env_or_profile_int("POWERPACKS_OPENAI_CONCURRENCY", "openai_concurrency", fallback=DEFAULT_OPENAI_CONCURRENCY),
        max_retries=max_retries,
        rapidapi_contexts=rapidapi_contexts,
        on_result=on_result,
    ))


def call_openai_company_classifiers(
    rows: list[dict[str, Any]],
    *,
    model: str | None = None,
    api_key: str | None = None,
    base_url: str | None = None,
    timeout: int | None = None,
    concurrency: int | None = None,
    max_retries: int = 5,
    rapidapi_contexts: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    api_key = api_key or os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY or --api-key is required for --provider openai; no API call was made")
    if not rows:
        return []
    return asyncio.run(call_openai_company_classifiers_async(
        rows,
        model=model,
        api_key=api_key,
        base_url=(base_url or openai_base_url()),
        timeout=timeout or int(os.getenv("POWERPACKS_OPENAI_TIMEOUT_SECONDS", str(DEFAULT_OPENAI_TIMEOUT_SECONDS))),
        concurrency=concurrency or env_or_profile_int("POWERPACKS_OPENAI_CONCURRENCY", "openai_concurrency", fallback=DEFAULT_OPENAI_CONCURRENCY),
        max_retries=max_retries,
        rapidapi_contexts=rapidapi_contexts,
    ))


def call_openai_company_classifier(local: dict[str, Any], *, model: str | None = None, api_key: str | None = None, base_url: str | None = None) -> dict[str, Any]:
    return call_openai_company_classifiers([local], model=model, api_key=api_key, base_url=base_url, concurrency=1)[0]


def checkpoint_path(output_dir: Path) -> Path:
    return output_dir / "checkpoint.json"


def chunk_path(output_dir: Path, index: int) -> Path:
    return output_dir / "chunks" / f"companies.{index:06d}.jsonl"


def load_state(output_dir: Path, input_path: Path, checkpoint_every: int, provider: str, artifact_path: str | None, force: bool) -> dict[str, Any]:
    if force and output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    cp = checkpoint_path(output_dir)
    if cp.exists():
        return read_json(cp)
    state = {
        "status": "running",
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "input": str(input_path),
        "output_dir": str(output_dir),
        "checkpoint_every": checkpoint_every,
        "provider": provider,
        "artifact_path": artifact_path,
        "input_rows_processed": 0,
        "companies_written": 0,
        "chunks_written": 0,
        "artifact_hits": 0,
        "artifact_misses": 0,
        "paid_calls": 0,
    }
    write_json(cp, state)
    return state


def save_state(output_dir: Path, state: dict[str, Any]) -> None:
    state["updated_at"] = now_iso()
    write_json(checkpoint_path(output_dir), state)


def iter_unprocessed(path: Path, start_index: int) -> Iterable[tuple[int, dict[str, Any]]]:
    for idx, row in enumerate(read_jsonl(path), start=1):
        if idx <= start_index:
            continue
        yield idx, row


def estimate_payload(
    input_path: Path,
    provider: str,
    artifact: dict[str, dict[str, Any]] | None = None,
    model_override: str | None = None,
    rapidapi_lookup: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    rows = list(read_jsonl(input_path))
    artifact = artifact or {}
    rapidapi_lookup = rapidapi_lookup or {}
    model = model_override or os.getenv("POWERPACKS_COMPANY_OPENAI_MODEL", models.INDEX_COMPANY_ALONE)
    missing = [
        clean(row.get("company_name"))
        for row in rows
        if provider == "artifact"
        and not is_generic_company_name(row.get("company_name"))
        and not lookup_artifact_row(artifact, row, resolve_rapidapi_context(row, rapidapi_lookup))
    ]
    estimated_input_tokens = sum(max(1, len(json.dumps(row, ensure_ascii=False)) // 4) for row in rows)
    estimated_output_tokens = len(rows) * 350
    prices = CHAT_MODEL_PRICES_PER_1K_USD.get(model) if provider == "openai" else None
    estimated_cost = 0.0 if provider != "openai" else None
    if prices:
        estimated_cost = round(((estimated_input_tokens / 1000.0) * prices["input"] + (estimated_output_tokens / 1000.0) * prices["output"]) * openai_price_multiplier(), 6)
    return {
        "status": "dry_run",
        "stage": "enrich_companies_checkpointed",
        "provider": provider,
        "model": model,
        "input": str(input_path),
        "companies": len(rows),
        "batches": len(rows),
        "missing_artifact_companies": missing,
        "estimated_input_tokens": estimated_input_tokens,
        "estimated_output_tokens": estimated_output_tokens,
        "estimated_openai_cost_usd": estimated_cost,
        "known_pricing": bool(prices) or provider != "openai",
        "will_call_provider": False,
        "will_write_enriched_artifacts": False,
    }


def finalize(output_dir: Path, output_path: Path, state: dict[str, Any]) -> dict[str, Any]:
    finalize_started = time.perf_counter()
    chunks = sorted((output_dir / "chunks").glob("companies.*.jsonl")) if (output_dir / "chunks").exists() else []
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for chunk in chunks:
        for row in read_jsonl(chunk):
            urn = clean(row.get("company_urn"))
            if urn and urn not in seen:
                seen.add(urn)
                rows.append(row)
    rows.sort(key=lambda row: clean(row.get("company_urn")))
    atomic_write_jsonl(output_path, rows)
    add_timing(state, "finalize_merge_write_seconds", time.perf_counter() - finalize_started)
    state["status"] = "completed"
    state["completed_at"] = now_iso()
    state["companies_written"] = len(rows)
    save_state(output_dir, state)
    manifest = {
        "status": "completed",
        "stage": "enrich_companies_checkpointed",
        "provider": state.get("provider"),
        "provider_equivalence": "precomputed_real_artifact" if state.get("provider") == "artifact" else "openai_real_provider",
        "checkpoint": str(checkpoint_path(output_dir)),
        "output": str(output_path),
        "chunks": [str(path) for path in chunks],
        "counts": {
            "input_rows_processed": state.get("input_rows_processed", 0),
            "companies": len(rows),
            "chunks_written": len(chunks),
            "artifact_hits": state.get("artifact_hits", 0),
            "artifact_misses": state.get("artifact_misses", 0),
            "paid_calls": state.get("paid_calls", 0),
        },
        "timings": state.get("timings", {}),
        "provider_notes": [
            "artifact replays precomputed real Aleph-shaped companies_corpus_v3 fields without spend",
            "openai/llm is an explicit --allow-paid provider path",
        ],
    }
    write_json(output_dir / "manifest.json", manifest)
    return manifest


def run(args: argparse.Namespace) -> dict[str, Any]:
    input_path = Path(args.input)
    output_dir = Path(args.output_dir)
    output_path = Path(args.output)
    provider = "openai" if args.provider == "llm" else str(args.provider)
    # Skip companies with no LinkedIn slug that also miss the artifact: they are
    # freetext employer strings (no slug/url/id) that aren't in the corpus, so
    # there is no handle to look them up and no value in a name-only LLM guess.
    # Real entities typed without a slug (e.g. "Stanford University") still match
    # the corpus by name and are reused, so they are never skipped here.
    skip_unresolved = bool(getattr(args, "skip_unresolved", False))
    if provider not in {"artifact", "openai"}:
        raise SystemExit(f"company provider '{args.provider}' is not supported; no paid API was called")
    if not input_path.exists():
        raise SystemExit(f"missing company input JSONL: {input_path}")
    input_rows = list(read_jsonl(input_path))
    allow_paid = bool(getattr(args, "allow_paid", False))
    artifact_path_arg = getattr(args, "artifact_path", None)

    # Phase 1 (free): read cached RapidAPI company payloads from disk BEFORE
    # artifact lookup so cached slugs/website domains participate in matching.
    rapidapi_lookup: dict[str, dict[str, Any]] = {}  # rapidapi id or "slug:<slug>" → response
    rapidapi_cache_seconds = 0.0
    needs_logo: dict[str, bool] = {}  # rapidapi_key → no input row for it carries a logo
    ids: list[str] = []
    slugs: list[str] = []
    has_linkedin_api_key = bool(LinkedInApiConfig.resolve().api_key)
    if has_linkedin_api_key:
        cache_started = time.perf_counter()
        for row in input_rows:
            if is_generic_company_name(row.get("company_name")):
                continue
            key = rapidapi_key(row)
            if key:
                needs_logo[key] = needs_logo.get(key, True) and not clean(row.get("logo_url"))
        ids = [key for key in needs_logo if not key.startswith("slug:")]
        slugs = [key[len("slug:"):] for key in needs_logo if key.startswith("slug:")]
        rapidapi_lookup.update(rapidapi_company.load_cached_company_details(ids))
        rapidapi_lookup.update({f"slug:{slug}": resp for slug, resp in rapidapi_company.load_cached_company_details_by_slug(slugs).items()})
        rapidapi_cache_seconds = time.perf_counter() - cache_started

    def _needed_artifact_keys(rows_list: list[dict[str, Any]]) -> set[str]:
        keys: set[str] = set()
        for row in rows_list:
            rc = resolve_rapidapi_context(row, rapidapi_lookup)
            keys.update(company_lookup_keys(row, rc))
        return keys

    artifact_started = time.perf_counter()
    artifact = load_company_artifact(
        artifact_path_arg,
        needed_keys=_needed_artifact_keys(input_rows),
    ) if artifact_path_arg else {}
    artifact_seconds = time.perf_counter() - artifact_started
    if getattr(args, "dry_run", False) or getattr(args, "estimate", False):
        return estimate_payload(
            input_path,
            provider,
            artifact,
            getattr(args, "model", None),
            rapidapi_lookup=rapidapi_lookup,
        )
    if provider == "openai" and not artifact_path_arg and not allow_paid:
        raise SystemExit("company provider 'openai' requires --allow-paid; no paid API was called")
    state_provider = "artifact+openai" if artifact_path_arg and allow_paid else provider
    state = load_state(output_dir, input_path, int(args.checkpoint_every), state_provider, artifact_path_arg, bool(args.force))
    if state.get("status") == "completed" and output_path.exists() and not args.force:
        manifest = output_dir / "manifest.json"
        return read_json(manifest) if manifest.exists() else {"status": "completed", "output": str(output_path)}
    add_timing(state, "artifact_load_seconds", artifact_seconds)
    if has_linkedin_api_key:
        add_timing(state, "rapidapi_cache_read_seconds", rapidapi_cache_seconds)
        sys.stderr.write(f"[enrich-companies] loaded {len(rapidapi_lookup)} cached company profiles (free) "
                         f"in {state['timings']['rapidapi_cache_read_seconds']:.0f}s; "
                         f"company artifact read in {artifact_seconds:.0f}s\n")

    batch: list[dict[str, Any]] = []
    paid_pending: list[tuple[int, dict[str, Any], dict[str, Any], dict[str, Any]]] = []
    usage_tier = getattr(args, "openai_usage_tier", None)
    paid_concurrency = int(
        getattr(args, "concurrency", None)
        or env_or_profile_int(
            "POWERPACKS_OPENAI_CONCURRENCY",
            "openai_concurrency",
            tier=usage_tier,
            fallback=DEFAULT_OPENAI_CONCURRENCY,
        )
    )
    paid_timeout = int(os.getenv("POWERPACKS_OPENAI_TIMEOUT_SECONDS", str(DEFAULT_OPENAI_TIMEOUT_SECONDS)))
    chunks_this_run = 0

    # Phase 2 (paid RapidAPI fetch): fetch uncached RapidAPI company profiles for
    # EVERY company that either (a) misses the corpus artifact and is headed to
    # OpenAI classification (regardless of whether people.csv carried a logo!), or
    # (b) still needs a logo. Fetching misses BEFORE OpenAI gives the classifier
    # real descriptions/industries/websites AND lets slug renames match the past
    # corpus cleanly by (website_domain, company_name) without paying OpenAI.
    if has_linkedin_api_key and allow_paid:
        start_idx = int(state.get("input_rows_processed") or 0)
        needs_classification: set[str] = set()
        for idx, row in enumerate(input_rows, start=1):
            if idx <= start_idx:
                continue
            if is_generic_company_name(row.get("company_name")):
                continue
            rkey = rapidapi_key(row)
            if not rkey or rkey in rapidapi_lookup:
                continue
            rc = resolve_rapidapi_context(row, rapidapi_lookup)
            if artifact and lookup_artifact_row(artifact, row, rc):
                continue
            if skip_unresolved and not company_slug(row, rc):
                continue
            needs_classification.add(rkey)

        fetched_any = False
        open_ids = [rid for rid in ids if rid not in rapidapi_lookup and (needs_logo[rid] or rid in needs_classification)]
        if open_ids:
            fetch_started = time.perf_counter()
            fetched = rapidapi_company.fetch_company_details_batch(open_ids)
            add_timing(state, "rapidapi_fetch_seconds", time.perf_counter() - fetch_started)
            ok = sum(1 for v in fetched.values() if not v.get("error") and v.get("success") is not False)
            sys.stderr.write(f"[enrich-companies] finished fetching company profiles: {ok}/{len(open_ids)} successful\n")
            rapidapi_lookup.update(fetched)
            fetched_any = True
        open_slugs = [
            slug for slug in slugs
            if f"slug:{slug}" not in rapidapi_lookup
            and (needs_logo[f"slug:{slug}"] or f"slug:{slug}" in needs_classification)
        ]
        if open_slugs:
            fetch_started = time.perf_counter()
            by_slug = rapidapi_company.fetch_company_details_batch_by_slug(open_slugs)
            add_timing(state, "rapidapi_fetch_seconds", time.perf_counter() - fetch_started)
            ok = sum(1 for v in by_slug.values() if not v.get("error") and v.get("success") is not False)
            sys.stderr.write(f"[enrich-companies] finished fetching company profiles by slug: {ok}/{len(open_slugs)} successful\n")
            rapidapi_lookup.update({f"slug:{slug}": resp for slug, resp in by_slug.items()})
            fetched_any = True
        # If fresh RapidAPI fetches discovered new slugs or website domains for
        # artifact misses, load any newly needed keys from the corpus artifact.
        if fetched_any and artifact_path_arg:
            extra_keys = _needed_artifact_keys(input_rows) - set(artifact.keys())
            if extra_keys:
                reload_started = time.perf_counter()
                artifact.update(load_company_artifact(artifact_path_arg, needed_keys=extra_keys))
                add_timing(state, "artifact_load_seconds", time.perf_counter() - reload_started)

    def flush_output(force: bool = False) -> dict[str, Any] | None:
        nonlocal batch, chunks_this_run
        if not batch or (not force and len(batch) < int(args.checkpoint_every)):
            return None
        chunk_started = time.perf_counter()
        chunk_index = int(state.get("chunks_written") or 0) + 1
        written = atomic_write_jsonl(chunk_path(output_dir, chunk_index), batch)
        state["chunks_written"] = chunk_index
        state["companies_written"] = int(state.get("companies_written") or 0) + written
        add_timing(state, "checkpoint_chunk_write_seconds", time.perf_counter() - chunk_started)
        state_started = time.perf_counter()
        save_state(output_dir, state)
        add_timing(state, "checkpoint_state_write_seconds", time.perf_counter() - state_started)
        save_state(output_dir, state)
        batch = []
        chunks_this_run += 1
        if args.stop_after_chunks and chunks_this_run >= args.stop_after_chunks:
            return {
                "status": "partial",
                "checkpoint": str(checkpoint_path(output_dir)),
                "chunks_written_total": state["chunks_written"],
                "input_rows_processed": state["input_rows_processed"],
                "companies_written": state["companies_written"],
                "timings": state.get("timings", {}),
            }
        return None

    # Paid misses stream through one pool after the scan instead of blocking
    # per-wave gathers; `queued` holds back the persisted resume watermark so
    # a crash mid-pool re-queues misses past the watermark instead of losing
    # them (out-of-order completions past it may re-pay on resume, same
    # exposure as the old per-wave loss).
    queued: set[int] = set()
    last_scan_idx = int(state.get("input_rows_processed") or 0)

    def effective_progress() -> int:
        if queued:
            return min(last_scan_idx, min(queued) - 1)
        return last_scan_idx

    def run_paid_streaming() -> dict[str, Any] | None:
        nonlocal paid_pending
        if not paid_pending:
            return None
        pending = paid_pending
        paid_pending = []
        rows = [shaped for _, shaped, _, _ in pending]
        contexts = [context for _, _, context, _ in pending]
        raw_rows = [raw_row for _, _, _, raw_row in pending]
        source_idxs = [i for i, _, _, _ in pending]

        def on_company_result(pos: int, enrichment: dict[str, Any]) -> None:
            merge_started = time.perf_counter()
            merged_row = apply_rapidapi_context(merge_enrichment(rows[pos], enrichment), contexts[pos])
            batch.append(apply_curated_canon(merged_row, contexts[pos], source_row=raw_rows[pos]))
            add_timing(state, "merge_normalize_seconds", time.perf_counter() - merge_started)
            queued.discard(source_idxs[pos])
            state["paid_calls"] = int(state.get("paid_calls") or 0) + 1
            state["input_rows_processed"] = effective_progress()
            partial = flush_output()
            if partial:
                raise StopStreaming(partial)

        try:
            openai_started = time.perf_counter()
            partial = stream_openai_company_classifiers(
                rows,
                model=getattr(args, "model", None),
                api_key=getattr(args, "api_key", None),
                base_url=getattr(args, "base_url", None),
                timeout=paid_timeout,
                concurrency=paid_concurrency,
                rapidapi_contexts=contexts,
                on_result=on_company_result,
            )
            add_timing(state, "openai_enrichment_seconds", time.perf_counter() - openai_started)
        except RuntimeError as exc:
            raise SystemExit(str(exc)) from exc
        return partial

    local_prepare_started = time.perf_counter()
    for idx, row in enumerate(input_rows, start=1):
        if idx <= int(state.get("input_rows_processed") or 0):
            continue
        shaped = shape_company(row)
        if is_generic_company_name(shaped.get("company_name")):
            batch.append(neutral_generic_company(shaped))
            state["skipped_generic"] = int(state.get("skipped_generic") or 0) + 1
            last_scan_idx = idx
            state["input_rows_processed"] = effective_progress()
            if len(batch) >= int(args.checkpoint_every):
                add_timing(state, "shape_cache_prepare_seconds", time.perf_counter() - local_prepare_started)
                partial = flush_output()
                local_prepare_started = time.perf_counter()
                if partial:
                    return partial
            continue
        rc = resolve_rapidapi_context(row, rapidapi_lookup)
        cached = lookup_artifact_row(artifact, row, rc) if artifact else None
        if cached:
            try:
                merge_started = time.perf_counter()
                shaped = apply_rapidapi_context(shaped, rc)
                shaped = merge_enrichment(shaped, cached)
                shaped = apply_curated_canon(shaped, rc, source_row=row)
                add_timing(state, "merge_normalize_seconds", time.perf_counter() - merge_started)
            except RuntimeError as exc:
                raise SystemExit(str(exc)) from exc
            state["artifact_hits"] = int(state.get("artifact_hits") or 0) + 1
        else:
            if artifact_path_arg:
                state["artifact_misses"] = int(state.get("artifact_misses") or 0) + 1
            if skip_unresolved and not company_slug(row, rc):
                state["skipped_unresolved"] = int(state.get("skipped_unresolved") or 0) + 1
                state["input_rows_processed"] = idx
                continue
            if provider == "artifact" and not allow_paid:
                if args.artifact_missing_policy == "skip":
                    state["input_rows_processed"] = idx
                    continue
                raise SystemExit(f"missing precomputed company artifact for company_name={shaped.get('company_name')!r}")
            if not allow_paid:
                raise SystemExit("company provider 'openai' requires --allow-paid; no paid API was called")
            queued.add(idx)
            paid_pending.append((idx, shaped, rc, row))
            shaped = None
        if shaped is not None:
            batch.append(shaped)
        last_scan_idx = idx
        state["input_rows_processed"] = effective_progress()
        if len(batch) >= int(args.checkpoint_every):
            add_timing(state, "shape_cache_prepare_seconds", time.perf_counter() - local_prepare_started)
            partial = flush_output()
            local_prepare_started = time.perf_counter()
            if partial:
                return partial
    add_timing(state, "shape_cache_prepare_seconds", time.perf_counter() - local_prepare_started)
    partial = run_paid_streaming()
    if partial:
        return partial
    state["input_rows_processed"] = last_scan_idx
    if batch:
        partial = flush_output(force=True)
        if partial:
            return partial
    return finalize(output_dir, output_path, state)


def status(args: argparse.Namespace) -> dict[str, Any]:
    cp = checkpoint_path(Path(args.output_dir))
    return read_json(cp) if cp.exists() else {"status": "missing", "checkpoint": str(cp)}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    run_p = sub.add_parser("run")
    run_p.add_argument("--input", required=True)
    run_p.add_argument("--output", required=True)
    run_p.add_argument("--output-dir", required=True)
    run_p.add_argument("--checkpoint-every", type=int, default=DEFAULT_CHECKPOINT_EVERY)
    run_p.add_argument("--provider", choices=["artifact", "openai", "llm"], default="openai")
    run_p.add_argument("--artifact-path", help="Precomputed real Aleph companies_corpus_v3.jsonl input")
    run_p.add_argument("--artifact-missing-policy", choices=["error", "skip"], default="error")
    run_p.add_argument("--dry-run", action="store_true", help="Validate/count/estimate only; no provider calls and no enriched output writes")
    run_p.add_argument("--estimate", action="store_true", help="Alias for --dry-run")
    run_p.add_argument("--allow-paid", action="store_true")
    run_p.add_argument("--model", default=None)
    run_p.add_argument("--concurrency", type=int, default=None)
    run_p.add_argument("--openai-usage-tier", default=None)
    run_p.add_argument("--api-key")
    run_p.add_argument("--base-url")
    run_p.add_argument("--force", action="store_true")
    run_p.add_argument("--stop-after-chunks", type=int)
    run_p.set_defaults(func=run)
    status_p = sub.add_parser("status")
    status_p.add_argument("--output-dir", required=True)
    status_p.set_defaults(func=status)
    return parser


def main() -> None:
    load_dotenv(ROOT / ".env", override=False)
    args = build_parser().parse_args()
    emit(args.func(args))


if __name__ == "__main__":
    main()
