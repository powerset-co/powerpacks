"""Deterministic offline company canonicalization for Powerpacks indexing.

Single source of truth shared by ``packs.indexing.lib.people`` (position
``company_id``) and ``packs.indexing.lib.artifacts`` (``companies`` corpus ``id``)
so positions and company docs ALWAYS share the exact same canonical UUID.

Combines two deterministic, zero-network layers:
1. Checked-in public non-PII mapping file:
   ``packs/indexing/data/company/company_canonical.jsonl``
   (rebrands, alternate slugs, LinkedIn numeric IDs, root domains, unambiguous
   aliases, and optional ``parent_key`` for subsidiaries).
2. Local cross-row unification (``build_local_company_map``):
   within a local index build, unifies ``rapidapi:{id}`` and unambiguous
   ``name:{norm_name}`` entries with their observed LinkedIn provider key
   (using the same ``len(providers) == 1`` safety invariant as
   ``school_parents.py`` so two distinct companies sharing a name never merge).
"""
from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from packs.indexing.lib.identity import company_uuid
from packs.ingestion.schemas.company_identity import (
    extract_company_public_identifier,
    extract_rapidapi_company_id,
    resolve_company_identity,
)
from packs.ingestion.schemas.people_schema import parse_jsonish

MAPPING_PATH = Path(__file__).resolve().parents[1] / "data/company/company_canonical.jsonl"

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_SUBDOMAIN_PREFIXES = ("www.", "jobs.", "careers.", "news.", "about.", "blog.", "investor.", "investors.", "ir.")

# Generic placeholder employer names that must NEVER be unified by name alone.
_GENERIC_COMPANY_NAMES = frozenset({
    "self employed",
    "self-employed",
    "freelance",
    "freelancer",
    "independent",
    "independent consultant",
    "consultant",
    "consulting",
    "stealth",
    "stealth startup",
    "stealth mode",
    "stealth mode startup",
    "confidential",
    "private",
    "entrepreneur",
    "founder",
    "advisor",
    "angel investor",
    "investor",
    "student",
    "retired",
    "unemployed",
    "n a",
    "na",
    "none",
    "unknown",
})


# Common single-word English nouns/names that must NEVER trigger name-only canonical
# unification (they only match when a LinkedIn ID, slug, or domain is present).
_AMBIGUOUS_NAME_ONLY_ALIASES = frozenset({
    "x",
    "block",
    "square",
    "scale",
    "ramp",
    "harvey",
    "cursor",
    "linear",
    "benchmark",
    "barclays",
    "alphabet",
    "meta",
    "snap",
    "apple",
    "oracle",
    "notion",
    "figma",
    "stripe",
    "plaid",
})


def _clean(value: Any) -> str:
    return "" if value is None else str(value).strip()


def normalize_company_name(name: Any) -> str:
    """Fold case, diacritics, and punctuation while preserving all Unicode letters (Latin + CJK/Cyrillic/etc.)."""
    text = _clean(name)
    if not text:
        return ""
    # Strip combining diacritics (e.g. "Café" -> "cafe") without stripping non-Latin letters (e.g. "百度 AI" -> "百度 ai").
    decomposed = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    folded = re.sub(r"[^\w]+", " ", decomposed.lower()).replace("_", " ")
    return " ".join(folded.split())


def normalize_company_slug(slug: Any) -> str:
    """Lowercase LinkedIn company slug and strip stray trailing punctuation (e.g. 'whatsapp.')."""
    text = _clean(slug).lower().strip("/")
    return text.rstrip(".")


def normalize_company_domain(domain: Any) -> str:
    """Extract normalized root/host domain, stripping scheme, path, and common noisy prefixes."""
    text = _clean(domain).lower()
    if not text:
        return ""
    text = re.sub(r"^https?://", "", text)
    text = text.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0].strip().rstrip(".")
    for prefix in _SUBDOMAIN_PREFIXES:
        if text.startswith(prefix) and text.count(".") >= 2:
            text = text[len(prefix):]
    return text


def _json_list(value: Any) -> list[Any]:
    parsed = parse_jsonish(value, value)
    return parsed if isinstance(parsed, list) else []


def _extract_raw_signals(exp_or_company: dict[str, Any]) -> dict[str, str]:
    """Extract normalized LinkedIn ID, slug, domain, and name signals from any experience/company dict."""
    identity = resolve_company_identity(exp_or_company)

    rapidapi_id = _clean(identity.get("rapidapi_company_id"))
    if not rapidapi_id:
        for field in ("rapidapi_company_id", "li_company_id", "company_id", "companyId"):
            val = _clean(exp_or_company.get(field))
            if val and not val.lower().startswith("urn:harmonic:"):
                rapidapi_id = val
                break
    if not rapidapi_id:
        rapidapi_id = extract_rapidapi_company_id(exp_or_company)
    raw_slug = _clean(identity.get("company_public_identifier"))
    if not raw_slug:
        for field in ("company_public_identifier", "public_identifier", "linkedin_slug"):
            raw_slug = _clean(exp_or_company.get(field))
            if raw_slug:
                break
    if not raw_slug:
        for field in ("company_linkedin_url", "linkedin_url", "company_url", "companyURL", "companyUrl"):
            raw_slug = extract_company_public_identifier(_clean(exp_or_company.get(field)))
            if raw_slug:
                break

    slug = normalize_company_slug(raw_slug)
    # LinkedIn numeric company URLs (e.g. /company/1441) carry the numeric LinkedIn company ID,
    # not a text slug. Promote pure-digit slugs to rapidapi_id so they unify with company_id="1441".
    if slug.isdigit():
        if not rapidapi_id:
            rapidapi_id = slug
        slug = ""

    domain = ""
    for field in ("website_domain", "company_domain", "domain"):
        domain = normalize_company_domain(exp_or_company.get(field))
        if domain:
            break

    name = _clean(identity.get("company_name"))
    if not name:
        for field in ("company_name", "company", "organization", "name", "current_company"):
            val = exp_or_company.get(field)
            if isinstance(val, dict):
                for sub in ("name", "company_name", "companyName"):
                    name = _clean(val.get(sub))
                    if name:
                        break
            else:
                name = _clean(val)
            if name:
                break

    existing_key = _clean(exp_or_company.get("company_key"))
    if existing_key.lower().startswith("linkedin_company:"):
        ek_slug = normalize_company_slug(existing_key.split(":", 1)[1])
        if ek_slug.isdigit():
            if not rapidapi_id:
                rapidapi_id = ek_slug
        elif ek_slug and not slug:
            slug = ek_slug
    elif existing_key.lower().startswith("rapidapi:"):
        ek_id = _clean(existing_key.split(":", 1)[1])
        if ek_id and not rapidapi_id:
            rapidapi_id = ek_id
    # RapidAPI reports "0" for a company with no LinkedIn page; it is no id at all,
    # so those companies fall back to their names instead of sharing one key.
    if rapidapi_id in {"0", "None", "null"}:
        rapidapi_id = ""

    return {
        "rapidapi_id": rapidapi_id,
        "slug": slug,
        "domain": domain,
        "name": name,
        "norm_name": normalize_company_name(name),
    }


def read_rows(path: Path = MAPPING_PATH) -> list[dict[str, Any]]:
    path = Path(path)
    if not path.exists():
        return []
    rows = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                rows.append(json.loads(line))
    return rows


@lru_cache(maxsize=1)
def _indexes() -> dict[str, Any]:
    by_key: dict[str, dict[str, Any]] = {}
    by_li_id: dict[str, dict[str, Any]] = {}
    by_slug: dict[str, dict[str, Any]] = {}
    by_domain: dict[str, dict[str, Any]] = {}
    by_name_candidates: dict[str, list[dict[str, Any]]] = {}

    for row in read_rows():
        ckey = _clean(row.get("canonical_key")).lower()
        if not ckey:
            continue
        by_key[ckey] = row
        for li_id in row.get("li_company_ids") or []:
            clean_id = _clean(li_id)
            if clean_id:
                by_li_id[clean_id] = row
        for slug in row.get("slugs") or []:
            clean_slug = normalize_company_slug(slug)
            if clean_slug:
                by_slug[clean_slug] = row
        for domain in row.get("domains") or []:
            clean_dom = normalize_company_domain(domain)
            if clean_dom:
                by_domain[clean_dom] = row
        for alias in [row.get("canonical_name"), *(row.get("aliases") or [])]:
            norm = normalize_company_name(alias)
            if norm and norm not in _GENERIC_COMPANY_NAMES and norm not in _AMBIGUOUS_NAME_ONLY_ALIASES:
                by_name_candidates.setdefault(norm, []).append(row)

    # Only index exact normalized names that unambiguously map to a single canonical company.
    by_name = {
        norm: entries[0]
        for norm, entries in by_name_candidates.items()
        if len({e["canonical_key"] for e in entries}) == 1
    }
    return {
        "by_key": by_key,
        "by_li_id": by_li_id,
        "by_slug": by_slug,
        "by_domain": by_domain,
        "by_name": by_name,
    }


def clear_cache() -> None:
    _indexes.cache_clear()


def lookup_canonical_row(exp_or_company: dict[str, Any]) -> dict[str, Any] | None:
    """Return the checked-in canonical company record if matched deterministically."""
    if not isinstance(exp_or_company, dict):
        return None
    sig = _extract_raw_signals(exp_or_company)
    idx = _indexes()

    if sig["rapidapi_id"] and sig["rapidapi_id"] in idx["by_li_id"]:
        return idx["by_li_id"][sig["rapidapi_id"]]
    if sig["slug"] and sig["slug"] in idx["by_slug"]:
        return idx["by_slug"][sig["slug"]]
    if sig["domain"] and sig["domain"] in idx["by_domain"]:
        return idx["by_domain"][sig["domain"]]
    # Name-only lookup only fires when the record has no conflicting LinkedIn ID or slug,
    # OR when no provider key matched above and only name is present.
    if not sig["rapidapi_id"] and not sig["slug"] and sig["norm_name"] in idx["by_name"]:
        return idx["by_name"][sig["norm_name"]]
    return None


def canonical_row_by_key(canonical_key: str) -> dict[str, Any] | None:
    return _indexes()["by_key"].get(_clean(canonical_key).lower())


def canonical_company_key(
    exp_or_company: dict[str, Any],
    local_map: dict[str, str] | None = None,
) -> str:
    """Return the single canonical company key for an experience or company dict.

    Precedence:
    1. Checked-in ``company_canonical.jsonl`` match (by li_company_id, slug, domain, or unambiguous name)
    2. Local cross-row unification map (if supplied)
    3. Deterministic key: ``linkedin_company:{slug}`` -> ``rapidapi:{id}`` -> ``name:{norm_name}``
    """
    if not isinstance(exp_or_company, dict):
        return ""
    matched = lookup_canonical_row(exp_or_company)
    if matched:
        return matched["canonical_key"]

    sig = _extract_raw_signals(exp_or_company)
    if sig["slug"]:
        raw_key = f"linkedin_company:{sig['slug']}"
    elif sig["rapidapi_id"]:
        raw_key = f"rapidapi:{sig['rapidapi_id']}"
    elif sig["norm_name"]:
        raw_key = f"name:{sig['norm_name']}"
    else:
        return ""

    if local_map:
        if sig["rapidapi_id"] and f"rapidapi:{sig['rapidapi_id']}" in local_map:
            return local_map[f"rapidapi:{sig['rapidapi_id']}"]
        if raw_key in local_map:
            return local_map[raw_key]
    return raw_key


def canonical_company_uuid(
    exp_or_company: dict[str, Any],
    local_map: dict[str, str] | None = None,
) -> str:
    key = canonical_company_key(exp_or_company, local_map=local_map)
    return company_uuid(key) if key else ""


def canonical_parent_uuid(canonical_key: str) -> str | None:
    row = canonical_row_by_key(canonical_key)
    if not row:
        return None
    parent_key = _clean(row.get("parent_key")).lower()
    if not parent_key or parent_key == _clean(canonical_key).lower():
        return None
    return company_uuid(parent_key)


def build_local_company_map(people_rows: Iterable[dict[str, Any]]) -> dict[str, str]:
    """Build a deterministic within-batch unification map from observed work experiences.

    Safely unifies:
    - ``rapidapi:{id}`` -> ``linkedin_company:{slug}`` when a numeric LinkedIn company ID
      co-occurs with a single LinkedIn slug in the batch.
    - ``name:{norm_name}`` -> provider key when a non-generic company name co-occurs with
      exactly ONE distinct provider key in the batch (same safety rule as ``school_parents.py``).
    """
    rapid_to_slugs: dict[str, set[str]] = {}
    name_to_providers: dict[str, set[str]] = {}

    for row in people_rows or []:
        if not isinstance(row, dict):
            continue
        for exp in _json_list(row.get("work_experiences")):
            if not isinstance(exp, dict):
                continue
            matched = lookup_canonical_row(exp)
            sig = _extract_raw_signals(exp)
            if matched:
                provider = matched["canonical_key"]
                if sig["rapidapi_id"]:
                    rapid_to_slugs.setdefault(f"rapidapi:{sig['rapidapi_id']}", set()).add(provider)
                if sig["norm_name"] and sig["norm_name"] not in _GENERIC_COMPANY_NAMES:
                    name_to_providers.setdefault(sig["norm_name"], set()).add(provider)
                continue

            if sig["slug"] and sig["rapidapi_id"]:
                rapid_to_slugs.setdefault(f"rapidapi:{sig['rapidapi_id']}", set()).add(f"linkedin_company:{sig['slug']}")

            provider = f"linkedin_company:{sig['slug']}" if sig["slug"] else (f"rapidapi:{sig['rapidapi_id']}" if sig["rapidapi_id"] else "")
            if provider and sig["norm_name"] and sig["norm_name"] not in _GENERIC_COMPANY_NAMES:
                name_to_providers.setdefault(sig["norm_name"], set()).add(provider)

    local_map: dict[str, str] = {}
    for rapid_key, targets in rapid_to_slugs.items():
        if len(targets) == 1:
            local_map[rapid_key] = next(iter(targets))

    for norm_name, providers in name_to_providers.items():
        resolved = {local_map.get(p, p) for p in providers}
        if len(resolved) == 1:
            local_map[f"name:{norm_name}"] = next(iter(resolved))

    return local_map
