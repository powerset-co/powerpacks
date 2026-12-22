"""Shared LLM-driven Founder & C-suite shortcut routing for Cloud and Local search.

Single source of truth imported by both `network-search-api` and `powerpacks`.
Shortcuts are decided purely from the structured Phase-1 LLM `role_ids` — never
from raw-query regex or fuzzy n-gram overrides.
"""

from __future__ import annotations

from typing import Any, Sequence

FOUNDER_ROLE_ALIASES: frozenset[str] = frozenset({"founder", "cofounder", "co-founder"})

CSUITE_EXPANSION: dict[str, dict[str, Any]] = {
    "ceo": {
        "display": "Chief Executive Officer",
        "role_id": "chief_executive_officer",
        "bm25": ["CEO", "Chief Executive Officer", "president", "managing director"],
    },
    "cto": {
        "display": "Chief Technology Officer",
        "role_id": "chief_technology_officer",
        "bm25": ["CTO", "Chief Technology Officer", "SVP Engineering"],
    },
    "cfo": {
        "display": "Chief Financial Officer",
        "role_id": "chief_financial_officer",
        "bm25": ["CFO", "Chief Financial Officer", "head of finance"],
    },
    "cmo": {
        "display": "Chief Marketing Officer",
        "role_id": "chief_marketing_officer",
        "bm25": ["CMO", "Chief Marketing Officer", "VP Marketing"],
    },
    "coo": {
        "display": "Chief Operating Officer",
        "role_id": "chief_operating_officer",
        "bm25": ["COO", "Chief Operating Officer", "head of operations"],
    },
    "cpo": {
        "display": "Chief Product Officer",
        "role_id": "chief_product_officer",
        "bm25": ["CPO", "Chief Product Officer", "VP Product"],
    },
    "cro": {
        "display": "Chief Revenue Officer",
        "role_id": "chief_revenue_officer",
        "bm25": ["CRO", "Chief Revenue Officer", "head of revenue"],
    },
    "ciso": {
        "display": "Chief Information Security Officer",
        "role_id": "chief_information_security_officer",
        "bm25": ["CISO", "Chief Information Security Officer"],
    },
}

CSUITE_BY_ROLE_ID: dict[str, dict[str, Any]] = {
    str(spec["role_id"]): spec for spec in CSUITE_EXPANSION.values()
}
CSUITE_ROLE_IDS: frozenset[str] = frozenset(CSUITE_BY_ROLE_ID)


def _dedupe_preserve_order(items: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def resolve_role_shortcut(
    role_ids: Sequence[str] | None,
) -> tuple[bool, list[dict[str, Any]]]:
    """Decide founder / C-suite shortcut purely from structured Phase-1 LLM `role_ids`.

    Returns:
        `(is_founder, csuite_expansions)`:
        - Founder shortcut: `"founder"` is present AND every returned role_id is
          either `"founder"` or a C-suite role_id.
        - C-suite shortcut: non-empty `role_ids` AND every returned role_id is a
          C-suite role_id (so mixed leadership queries like "engineering leadership"
          with `[software_engineer, engineering_manager, chief_technology_officer]`
          stay on normal Phase-2 clustering instead of collapsing to CTO-only).
        - Otherwise: `(False, [])` -> normal non-shortcut clustering.
    """
    normalized_ids = _dedupe_preserve_order([
        "founder" if cleaned in FOUNDER_ROLE_ALIASES else cleaned
        for raw in (role_ids or [])
        if (cleaned := str(raw or "").strip().lower())
    ])
    if not normalized_ids:
        return False, []

    csuite_expansions = [
        CSUITE_BY_ROLE_ID[rid]
        for rid in normalized_ids
        if rid in CSUITE_BY_ROLE_ID
    ]

    if "founder" in normalized_ids and all(
        rid == "founder" or rid in CSUITE_ROLE_IDS for rid in normalized_ids
    ):
        return True, csuite_expansions

    if all(rid in CSUITE_ROLE_IDS for rid in normalized_ids):
        return False, csuite_expansions

    return False, []


ROLE_FUNCTION_MAP: dict[str, str] = {
    "founder": "founder",
    "executive": "founder",
    "engineer": "engineer",
    "software_engineer": "engineer",
    "backend_engineer": "engineer",
    "frontend_engineer": "engineer",
    "fullstack_engineer": "engineer",
    "mobile_engineer": "engineer",
    "embedded_engineer": "engineer",
    "devops_engineer": "engineer",
    "sre": "engineer",
    "platform_engineer": "engineer",
    "infrastructure_engineer": "engineer",
    "security_engineer": "engineer",
    "data_scientist": "data_ml",
    "ml_engineer": "data_ml",
    "data_engineer": "data_ml",
    "data_analyst": "data_ml",
    "ai_researcher": "data_ml",
    "product_manager": "product",
    "product_designer": "product",
    "ux_designer": "product",
    "marketing_manager": "marketing",
    "growth_marketer": "marketing",
    "content_marketer": "marketing",
    "sales_representative": "sales",
    "account_executive": "sales",
    "sales_manager": "sales",
}


def derive_role_function(
    role_ids: Sequence[str] | None,
    departments: Sequence[str] | None = None,
) -> str | None:
    """Derive canonical `role_function` from structured `role_ids` and `departments`.

    Returns `"founder"` only when `resolve_role_shortcut(role_ids)` accepts the
    founder shortcut (pure founder or founder + C-suite). Mixed queries that
    combine `"founder"` with non-founder/non-C-suite roles (e.g.
    `["founder", "software_engineer"]`) return `None` so downstream stages keep
    regex title matching active and avoid applying single-function anti-patterns.
    """
    normalized = _dedupe_preserve_order([
        str(raw or "").strip().lower()
        for raw in (role_ids or [])
        if str(raw or "").strip()
    ])
    if not normalized:
        return None
    is_founder, _ = resolve_role_shortcut(normalized)
    if is_founder:
        return "founder"
    if any(rid in FOUNDER_ROLE_ALIASES for rid in normalized):
        return None
    for rid in normalized:
        if rid in ROLE_FUNCTION_MAP:
            return ROLE_FUNCTION_MAP[rid]
    if departments:
        dept = str(departments[0] or "").strip().lower()
        if dept and dept != "general":
            return dept
    return None
