"""Shared trait temporal scoping for Cloud and Local search retrieval.

Single source of truth imported by both `network-search-api` and `powerpacks`
so Cloud and Local execute the exact same temporal derivation rules.

Design principles (strictly independent — zero cross-copying):
- `derive_is_current_role` reads ONLY `meaning == "role"` traits.
- `derive_is_current_company` reads ONLY company-side traits
  (`meaning == "company"`, falling back to `meaning in ("experience", "investor")`
  when no `"company"` trait exists) and defaults to `None` (all history)
  whenever no company-side trait explicitly restricts to `"current"` or `"past"`.
- Non-work traits (`location`, `education`, `general`) never constrain position
  `is_current` filters in retrieval; reranking enforces each trait's scope on the
  full profile.
"""

from __future__ import annotations

from typing import Any, Sequence

COMPANY_EXPERIENCE_MEANINGS = frozenset({"experience", "investor"})


def _trait_field(trait: Any, key: str) -> str:
    if isinstance(trait, dict):
        raw = trait.get(key)
    elif isinstance(trait, str):
        raw = None
    else:
        raw = getattr(trait, key, None)
    return str(raw or "").strip().lower()


def _temporal_for_meanings(
    traits: Sequence[Any],
    meanings: frozenset[str],
) -> tuple[bool, bool | None]:
    """Return `(has_matching, is_current)` for traits in `meanings`.

    Returns `(True, True)` iff all matching traits are `"current"`,
    `(True, False)` iff all matching traits are `"past"`, and
    `(True, None)` when any matching trait is `"all"` or temporals are mixed.
    """
    matching = [t for t in traits if _trait_field(t, "meaning") in meanings]
    if not matching:
        return False, None
    temporals = {_trait_field(t, "temporal") or "all" for t in matching}
    if temporals == {"current"}:
        return True, True
    if temporals == {"past"}:
        return True, False
    return True, None


def derive_is_current_role(
    traits: Sequence[Any] | None,
    explicit_override: bool | None = None,
) -> bool | None:
    """Derive `is_current` filter for role-vertical retrieval from `role` traits only."""
    if explicit_override is not None:
        return bool(explicit_override)
    if not traits:
        return None
    _, value = _temporal_for_meanings(traits, frozenset({"role"}))
    return value


def derive_is_current_company(
    traits: Sequence[Any] | None,
    explicit_override: bool | None = None,
) -> bool | None:
    """Derive `is_current` filter for company retrieval from company/experience/investor traits.

    Explicit `meaning == "company"` traits take precedence over `experience` /
    `investor` traits (e.g. "engineers currently at Google with robotics
    experience" keeps `is_current_company=True` from Google). Never copies
    `role`, `location`, `education`, or `general` traits onto company retrieval.
    """
    if explicit_override is not None:
        return bool(explicit_override)
    if not traits:
        return None
    has_company, company_value = _temporal_for_meanings(traits, frozenset({"company"}))
    if has_company:
        return company_value
    _, exp_value = _temporal_for_meanings(traits, COMPANY_EXPERIENCE_MEANINGS)
    return exp_value
