"""Checked-in static curated company taxonomy canon for Powerpacks indexing.

Provides deterministic, zero-network authoritative overrides for high-priority
companies (public mega-caps, acquired subsidiaries, major VC/PE firms, banks,
nonprofits, and verified startups) loaded from
``packs/indexing/data/company/company_curated_canon.jsonl``.

Matching rules (strictly avoiding false-positive homonym collisions):
1. LinkedIn company slug (``slug``) — rejected if both input and canon carry
   non-generic domains that disagree.
2. Exact non-generic ``(website_domain, normalized_company_name)`` pair.
3. Unambiguous exact normalized name ONLY when the input row carries neither a
   LinkedIn slug nor a non-generic website domain (and name is not ambiguous
   or generic).
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from packs.indexing.lib.company_canonical import (
    _AMBIGUOUS_NAME_ONLY_ALIASES,
    _GENERIC_COMPANY_NAMES,
    normalize_company_domain,
    normalize_company_name,
    normalize_company_slug,
)

CANON_PATH = Path(__file__).resolve().parents[1] / "data/company/company_curated_canon.jsonl"

_GENERIC_DOMAINS = frozenset({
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
_SLUG_RE = re.compile(r"/company/([^/?#]+)", re.IGNORECASE)


def _clean(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _dedupe(items: Any) -> list[str]:
    if not isinstance(items, (list, tuple)):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for raw in items:
        s = _clean(raw)
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def _clean_domain(value: Any) -> str:
    dom = normalize_company_domain(value)
    return "" if not dom or dom in _GENERIC_DOMAINS else dom


def _extract_slug(row: dict[str, Any], rapidapi_context: dict[str, Any] | None = None) -> str:
    for field in ("company_public_identifier", "public_identifier", "linkedin_slug"):
        val = normalize_company_slug(row.get(field))
        if val and not val.isdigit():
            return val
    key = _clean(row.get("company_key"))
    if key.lower().startswith("linkedin_company:"):
        val = normalize_company_slug(key.split(":", 1)[1])
        if val and not val.isdigit():
            return val
    for field in ("linkedin_url", "company_linkedin_url"):
        url = _clean(row.get(field))
        if url:
            m = _SLUG_RE.search(url)
            if m:
                val = normalize_company_slug(m.group(1))
                if val and not val.isdigit():
                    return val
    if rapidapi_context:
        uname = normalize_company_slug(rapidapi_context.get("universal_name"))
        if uname and not uname.isdigit():
            return uname
    return ""


def _extract_domain(row: dict[str, Any], rapidapi_context: dict[str, Any] | None = None) -> str:
    for raw in (row.get("website_domain"), (rapidapi_context or {}).get("website")):
        dom = _clean_domain(raw)
        if dom:
            return dom
    return ""


def read_canon_rows(path: Path = CANON_PATH) -> list[dict[str, Any]]:
    path = Path(path)
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


@lru_cache(maxsize=4)
def _canon_index(path_str: str = str(CANON_PATH)) -> dict[str, Any]:
    by_slug: dict[str, dict[str, Any]] = {}
    by_dom_name: dict[tuple[str, str], dict[str, Any]] = {}
    by_name_candidates: dict[str, list[dict[str, Any]]] = {}

    for row in read_canon_rows(Path(path_str)):
        if not isinstance(row, dict):
            continue
        domains = {_clean_domain(d) for d in (row.get("domains") or []) if _clean_domain(d)}
        entry = {
            "canonical_name": _clean(row.get("canonical_name")),
            "domains": domains,
            "slugs": [
                normalize_company_slug(s)
                for s in (row.get("slugs") or [])
                if normalize_company_slug(s) and not normalize_company_slug(s).isdigit()
            ],
            "ownership_status": _clean(row.get("ownership_status")).upper(),
            "entity_types": _dedupe(row.get("entity_types")),
            "sector_types": _dedupe(row.get("sector_types")),
            "source": _clean(row.get("source")) or "curated_canon",
        }
        for s in entry["slugs"]:
            by_slug.setdefault(s, entry)
        names = {
            normalize_company_name(n)
            for n in [row.get("canonical_name"), *(row.get("aliases") or [])]
        }
        names = {n for n in names if n and n not in _GENERIC_COMPANY_NAMES}
        for dom in domains:
            for nm in names:
                by_dom_name.setdefault((dom, nm), entry)
        for nm in names:
            if nm not in _AMBIGUOUS_NAME_ONLY_ALIASES:
                by_name_candidates.setdefault(nm, []).append(entry)

    # Only index exact normalized names that belong to a SINGLE distinct canon row
    # (never collapse homonyms like Flex the fintech startup vs Flex the manufacturer).
    by_name = {
        nm: entries[0]
        for nm, entries in by_name_candidates.items()
        if len(entries) == 1
    }
    return {
        "by_slug": by_slug,
        "by_dom_name": by_dom_name,
        "by_name": by_name,
    }


def clear_cache() -> None:
    _canon_index.cache_clear()


def lookup_curated_canon(
    row: dict[str, Any],
    rapidapi_context: dict[str, Any] | None = None,
    *,
    canon_path: Path | None = None,
) -> dict[str, Any] | None:
    """Return authoritative curated canon entry for *row*, or ``None`` if unmatched."""
    if not isinstance(row, dict):
        return None
    norm_name = normalize_company_name(row.get("company_name") or row.get("name"))
    if norm_name in _GENERIC_COMPANY_NAMES:
        return None
    idx = _canon_index(str(canon_path or CANON_PATH))
    slug = _extract_slug(row, rapidapi_context)
    dom = _extract_domain(row, rapidapi_context)

    if slug and slug in idx["by_slug"]:
        hit = idx["by_slug"][slug]
        if not (dom and hit["domains"] and dom not in hit["domains"]):
            return hit
    if dom and norm_name and (dom, norm_name) in idx["by_dom_name"]:
        return idx["by_dom_name"][(dom, norm_name)]
    if not slug and not dom and norm_name in idx["by_name"]:
        return idx["by_name"][norm_name]
    return None
