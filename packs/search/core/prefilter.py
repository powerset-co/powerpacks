"""Shared pre-filter candidate set helpers for cloud and local search.

Every pre-filter stage (company, education, social, interaction, tech skills)
narrows the same ``base_candidate_ids`` pool. Using ``intersect_candidate_ids``
prevents a later stage from silently overwriting an earlier stage's filter.
"""
from __future__ import annotations

from typing import Iterable, List, Optional, Sequence


def _dedupe_str(values: Iterable[str]) -> List[str]:
    seen: set[str] = set()
    out: List[str] = []
    for raw in values:
        val = str(raw or "").strip()
        if val and val not in seen:
            seen.add(val)
            out.append(val)
    return out


def intersect_candidate_ids(
    existing: Optional[Sequence[str]],
    incoming: Iterable[str],
) -> List[str]:
    """Narrow ``existing`` candidate IDs by ``incoming``, preserving order.

    - When ``existing is None`` (no prior pre-filter ran), returns deduplicated
      ``incoming`` IDs.
    - When ``existing`` is already populated (including empty ``[]``), returns
      only IDs present in both ``existing`` and ``incoming``.
    """
    incoming_list = _dedupe_str(incoming)
    if existing is None:
        return incoming_list
    allowed = set(incoming_list)
    seen: set[str] = set()
    out: List[str] = []
    for raw in existing:
        val = str(raw or "").strip()
        if val and val in allowed and val not in seen:
            seen.add(val)
            out.append(val)
    return out


def can_shortcut_base_ids(
    *,
    has_base_ids: bool,
    has_position_level_filters: bool,
) -> bool:
    """True when filter-only fallback can return ``base_candidate_ids`` directly.

    People with zero work positions (e.g. current students matching an education
    filter) have no rows in the position-level ``people`` index. When every
    active constraint was already enforced via person-level pre-filters
    (education, social, interaction) and there are no position/company/location/
    seniority/date/role filters left to evaluate, querying the position table
    would drop all zero-position people and waste a full scan.
    """
    return bool(has_base_ids and not has_position_level_filters)
