"""Canonical location filters and readable query labels.

Delegates all folding, alias resolution, state expansion, metro vocabulary, and
region/continent lists to the single source of truth in
``packs.search.core.location``.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packs.search.core.location import (  # noqa: E402
    CANONICAL_MACRO_REGIONS,
    STATE_MAPS_BY_COUNTRY,
    continent_countries,
    fold_location,
    get_macro_region,
    latin_america_countries,
    metro_vocabulary,
    normalize_country,
    resolve_city_alias,
    unambiguous_metro_areas_for_city,
)

LOCATION_FILTER_FIELDS = ("cities", "states", "countries", "metro_areas", "macro_regions")
METRO_VOCABULARY = metro_vocabulary()
CONTINENT_COUNTRIES = continent_countries()
LATIN_AMERICA_COUNTRIES = latin_america_countries()


def _clean_filters(raw_filters: Any) -> dict[str, list[str]]:
    if not isinstance(raw_filters, dict):
        raise ValueError("location_filters must be an object")
    unknown = sorted(set(raw_filters) - set(LOCATION_FILTER_FIELDS))
    if unknown:
        raise ValueError(f"location_filters has unsupported fields: {unknown}")
    filters: dict[str, list[str]] = {}
    for field in LOCATION_FILTER_FIELDS:
        values = raw_filters.get(field, [])
        if not isinstance(values, list) or any(not isinstance(value, str) or not value.strip() for value in values):
            raise ValueError(f"location_filters.{field} must be a list of non-empty strings")
        if values:
            filters[field] = list(dict.fromkeys(value.strip() for value in values))
    return filters


def _state_candidates(value: str) -> list[tuple[str, str]]:
    upper = value.upper()
    normalized = fold_location(value)
    candidates: list[tuple[str, str]] = []
    for country, mapping in STATE_MAPS_BY_COUNTRY.items():
        for abbreviation, canonical in mapping.items():
            if upper == abbreviation or normalized == fold_location(canonical):
                pair = (country, canonical)
                if pair not in candidates:
                    candidates.append(pair)
    return candidates


def _canonical_state(value: str, countries: list[str]) -> str:
    candidates = _state_candidates(value)
    if len(countries) == 1:
        country = countries[0]
        for candidate_country, canonical in candidates:
            if candidate_country == country:
                return canonical
        if candidates and country in STATE_MAPS_BY_COUNTRY:
            raise ValueError(f"state {value!r} is not valid for country {country!r}")
        return value.strip()
    if len(candidates) == 1:
        return candidates[0][1]
    if len(candidates) > 1:
        raise ValueError(f"ambiguous state abbreviation {value!r}; add one country qualifier")
    return value.strip()


def _canonical_filter_value(field: str, value: str, *, countries: list[str] | None = None) -> str:
    if field == "macro_regions":
        canonical = CANONICAL_MACRO_REGIONS.get(fold_location(value))
    elif field == "countries":
        country = normalize_country(value)
        canonical = country if get_macro_region(country) else None
    elif field == "cities":
        country = countries[0] if countries and len(countries) == 1 else ""
        canonical = resolve_city_alias(value, country=country)
    elif field == "states":
        canonical = _canonical_state(value, countries or [])
    elif field == "metro_areas":
        canonical = metro_vocabulary().get(fold_location(value))
    else:
        canonical = None
    if not canonical:
        raise ValueError(f"unsupported {field} location value: {value!r}")
    return canonical


def canonicalize_location_filters(raw_filters: Any) -> dict[str, list[str]]:
    """Normalize aliases into the exact vocabulary stored by search backends."""
    cleaned = _clean_filters(raw_filters)
    countries = list(dict.fromkeys(
        _canonical_filter_value("countries", value)
        for value in cleaned.get("countries", [])
    ))
    return {
        field: list(dict.fromkeys(
            _canonical_filter_value(field, value, countries=countries) for value in values
        ))
        for field, values in cleaned.items()
    }


def prefer_metro_area_filters(raw_filters: Any) -> dict[str, list[str]]:
    """Prefer canonical metro-only retrieval for wholly unambiguous city scopes.

    The conversion is all-or-nothing: every city must resolve to exactly one
    indexed metro under the supplied country. Otherwise the canonical exact
    city scope is returned unchanged. This prevents mixed city/metro OR
    broadening and makes the helper idempotent for already-canonical metros.
    """
    canonical = canonicalize_location_filters(raw_filters)
    cities = canonical.get("cities")
    if not cities:
        return canonical
    if set(canonical) not in ({"cities"}, {"cities", "countries"}):
        return canonical
    countries = canonical.get("countries", [])
    if len(countries) > 1:
        return canonical
    country = countries[0] if countries else ""
    metros: list[str] = []
    for city in cities:
        mapped = unambiguous_metro_areas_for_city(city, country=country)
        if len(mapped) != 1:
            return canonical
        if mapped[0] not in metros:
            metros.append(mapped[0])
    return {"metro_areas": metros}


def canonical_location_label(filters: dict[str, list[str]]) -> str:
    """Build a compact label from location filters."""
    if set(filters) == {"countries"}:
        countries = set(filters["countries"])
        if countries == LATIN_AMERICA_COUNTRIES:
            return "Latin America"
        for continent in ("Africa", "Oceania"):
            if countries == set(CONTINENT_COUNTRIES[continent]):
                return continent
        return " or ".join(filters["countries"])
    if set(filters) == {"macro_regions"}:
        if set(filters["macro_regions"]) == {"Western Europe", "Eurasia"}:
            return "Europe"
        return " or ".join(filters["macro_regions"])
    if set(filters) == {"metro_areas"}:
        return " or ".join(filters["metro_areas"])
    if set(filters) in ({"cities", "countries"}, {"states", "countries"}):
        field = "cities" if "cities" in filters else "states"
        return f"{' or '.join(filters[field])}, {filters['countries'][0]}"
    return " and ".join(
        f"{' or '.join(values)} ({field})" for field, values in filters.items()
    )


def query_location_label(raw_filters: Any) -> str:
    if not raw_filters:
        return ""
    return canonical_location_label(prefer_metro_area_filters(raw_filters))
