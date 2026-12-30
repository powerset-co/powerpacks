"""Single-source-of-truth deterministic location normalization and query resolution.

Shared across Powerpacks (local DuckDB ingest + local search) and
network-search-api (cloud ingest + cloud search) via ``powerpacks-search-core``.

Stdlib-only by invariant: no third-party dependencies, no geocoding, no LLM
calls, and no network lookups. All canonical data lives alongside this module
in ``packs/search/core/data/location/`` and is loaded through
``importlib.resources`` identically in checkouts and installed wheels.
"""

from __future__ import annotations

import csv
import gzip
import importlib.resources as pkg_resources
import io
import json
import re
import unicodedata
from typing import Any

_DATA_PACKAGE = "packs.search.core.data.location"
_MAPPING_FILENAME = "location_normalization_map.json"
_GEO_MAP_FILENAME = "geo_city_to_metro.json.gz"
_COUNTRY_CSV_FILENAME = "country_macro_region.csv"

US_STATE_ABBREV_TO_FULL: dict[str, str] = {
    "AL": "Alabama",
    "AK": "Alaska",
    "AZ": "Arizona",
    "AR": "Arkansas",
    "CA": "California",
    "CO": "Colorado",
    "CT": "Connecticut",
    "DE": "Delaware",
    "FL": "Florida",
    "GA": "Georgia",
    "HI": "Hawaii",
    "ID": "Idaho",
    "IL": "Illinois",
    "IN": "Indiana",
    "IA": "Iowa",
    "KS": "Kansas",
    "KY": "Kentucky",
    "LA": "Louisiana",
    "ME": "Maine",
    "MD": "Maryland",
    "MA": "Massachusetts",
    "MI": "Michigan",
    "MN": "Minnesota",
    "MS": "Mississippi",
    "MO": "Missouri",
    "MT": "Montana",
    "NE": "Nebraska",
    "NV": "Nevada",
    "NH": "New Hampshire",
    "NJ": "New Jersey",
    "NM": "New Mexico",
    "NY": "New York",
    "NC": "North Carolina",
    "ND": "North Dakota",
    "OH": "Ohio",
    "OK": "Oklahoma",
    "OR": "Oregon",
    "PA": "Pennsylvania",
    "RI": "Rhode Island",
    "SC": "South Carolina",
    "SD": "South Dakota",
    "TN": "Tennessee",
    "TX": "Texas",
    "UT": "Utah",
    "VT": "Vermont",
    "VA": "Virginia",
    "WA": "Washington",
    "WV": "West Virginia",
    "WI": "Wisconsin",
    "WY": "Wyoming",
    "DC": "District of Columbia",
    "PR": "Puerto Rico",
    "VI": "Virgin Islands",
    "GU": "Guam",
    "AS": "American Samoa",
    "MP": "Northern Mariana Islands",
}

CANADA_PROVINCE_ABBREV_TO_FULL: dict[str, str] = {
    "AB": "Alberta",
    "BC": "British Columbia",
    "MB": "Manitoba",
    "NB": "New Brunswick",
    "NL": "Newfoundland and Labrador",
    "NS": "Nova Scotia",
    "NT": "Northwest Territories",
    "NU": "Nunavut",
    "ON": "Ontario",
    "PE": "Prince Edward Island",
    "QC": "Quebec",
    "SK": "Saskatchewan",
    "YT": "Yukon",
}

AUSTRALIA_STATE_ABBREV_TO_FULL: dict[str, str] = {
    "NSW": "New South Wales",
    "VIC": "Victoria",
    "QLD": "Queensland",
    "WA": "Western Australia",
    "SA": "South Australia",
    "TAS": "Tasmania",
    "ACT": "Australian Capital Territory",
    "NT": "Northern Territory",
}

STATE_MAPS_BY_COUNTRY: dict[str, dict[str, str]] = {
    "United States": US_STATE_ABBREV_TO_FULL,
    "Canada": CANADA_PROVINCE_ABBREV_TO_FULL,
    "Australia": AUSTRALIA_STATE_ABBREV_TO_FULL,
}

# Dynamically computed cross-country abbreviation collisions (e.g. WA, NT).
AMBIGUOUS_STATE_ABBREVS: frozenset[str] = frozenset(
    (set(US_STATE_ABBREV_TO_FULL) & set(CANADA_PROVINCE_ABBREV_TO_FULL))
    | (set(US_STATE_ABBREV_TO_FULL) & set(AUSTRALIA_STATE_ABBREV_TO_FULL))
    | (set(CANADA_PROVINCE_ABBREV_TO_FULL) & set(AUSTRALIA_STATE_ABBREV_TO_FULL))
)

_UNAMBIGUOUS_STATE_ABBREVS: dict[str, str] = {
    abbrev: full
    for table in STATE_MAPS_BY_COUNTRY.values()
    for abbrev, full in table.items()
    if abbrev not in AMBIGUOUS_STATE_ABBREVS
}

_KNOWN_FULL_STATES_BY_FOLDED: dict[str, str] = {}

METRO_PATTERN = re.compile(r"(?:metropolitan|metro|greater |bay area| area$)", re.IGNORECASE)
_DIRTY_STATE_METRO_RE = re.compile(r"\s+(?:metropolitan\s+area|metro\s+area|area)$", re.IGNORECASE)
_STATE_TRAILING_ZIP_RE = re.compile(r"\s+\d{5}(?:-\d{4})?$")
_STATE_PAREN_ABBREV_RE = re.compile(r"\s*\([A-Za-z]{2,3}\)\s*$")
_LLM_PROSE_JUNK_RE = re.compile(
    r"(?:\bcandidate\s+(?:cities|locations|profiles)\b|\bmost\s+likely\s*:|\bnot\s+uniquely\s+determined\b|\bambiguous\s+candidates\s*:|\blinkedin\b)",
    re.IGNORECASE,
)

_US_STATE_TYPOS: dict[str, str] = {
    "californa": "California",
    "califorina": "California",
    "califonia": "California",
    "massachusets": "Massachusetts",
    "massachusettes": "Massachusetts",
    "pennsylvannia": "Pennsylvania",
    "pennsylania": "Pennsylvania",
    "conecticut": "Connecticut",
    "conneticut": "Connecticut",
    "illinios": "Illinois",
    "illnois": "Illinois",
    "flordia": "Florida",
    "washinton": "Washington",
    "virgina": "Virginia",
    "new jersy": "New Jersey",
    "michagan": "Michigan",
}

_NON_CITY_COUNTRIES_FOLDED: frozenset[str] = frozenset({
    "united states",
    "united states of america",
    "usa",
    "united kingdom",
    "uk",
    "canada",
    "india",
    "australia",
    "france",
    "germany",
    "china",
    "brazil",
    "mexico",
    "spain",
    "italy",
    "japan",
    "south korea",
    "netherlands",
    "switzerland",
    "sweden",
    "israel",
    "ireland",
    "united arab emirates",
})

_US_STATE_NOT_PROMOTED_FROM_CITY: frozenset[str] = frozenset({
    "new york",
    "washington",
    "district of columbia",
    "puerto rico",
})

_UNAMBIGUOUS_US_CITY_STATE_PAIRS: frozenset[tuple[str, str]] = frozenset({
    ("new york", "new york"),
    ("brooklyn", "new york"),
    ("manhattan", "new york"),
    ("queens", "new york"),
    ("bronx", "new york"),
    ("san francisco", "california"),
    ("los angeles", "california"),
    ("palo alto", "california"),
    ("menlo park", "california"),
    ("mountain view", "california"),
    ("san jose", "california"),
    ("san diego", "california"),
    ("chicago", "illinois"),
    ("boston", "massachusetts"),
    ("seattle", "washington"),
    ("austin", "texas"),
    ("dallas", "texas"),
    ("houston", "texas"),
    ("miami", "florida"),
    ("atlanta", "georgia"),
    ("denver", "colorado"),
    ("philadelphia", "pennsylvania"),
})

COUNTRY_ALIASES: dict[str, str] = {
    "us": "United States",
    "usa": "United States",
    "united states of america": "United States",
    "uk": "United Kingdom",
    "czech republic": "Czechia",
    "hong kong sar": "Hong Kong",
    "hong kong sar china": "Hong Kong",
    "hong kong special administrative region": "Hong Kong",
    "macao sar": "Macao",
    "macau sar": "Macao",
    "macau": "Macao",
    "turkiye": "Turkey",
    "uae": "United Arab Emirates",
}

CANONICAL_MACRO_REGIONS: dict[str, str] = {
    "apac": "APAC",
    "americas": "Americas",
    "eurasia": "Eurasia",
    "middle east": "Middle East",
    "south asia": "South Asia",
    "sub saharan africa": "Sub-Saharan Africa",
    "western europe": "Western Europe",
}

CITY_STATES: frozenset[str] = frozenset({
    "Singapore",
    "Hong Kong",
    "Hong Kong SAR",
    "Macau",
    "Macao",
    "Monaco",
    "Vatican City",
    "Vatican",
})

_CITY_STATE_COUNTRY_ALIASES: dict[str, tuple[str, ...]] = {
    "hong kong": ("Hong Kong", "Hong Kong SAR"),
    "hong kong sar": ("Hong Kong", "Hong Kong SAR"),
    "singapore": ("Singapore",),
    "macau": ("Macao", "Macau", "Macao SAR"),
    "macao": ("Macao", "Macau", "Macao SAR"),
    "monaco": ("Monaco",),
    "vatican city": ("Vatican City", "Holy See"),
}

_BOSTON_FALLBACK_CITIES: tuple[str, ...] = (
    "Boston", "Cambridge", "Somerville", "Newton", "Waltham", "Brookline",
    "Wellesley", "Lexington", "Sudbury", "Needham", "Watertown", "Quincy",
    "Burlington", "Bedford", "Concord", "Acton", "Framingham", "Natick",
    "Woburn", "Andover", "Medford", "Malden", "Arlington", "Belmont",
    "Winchester", "Wayland", "Weston", "Lincoln", "Dedham", "Milton",
    "Hingham", "Chestnut Hill", "Charlestown", "Allston", "Brighton",
    "Salem", "Beverly", "Lowell", "Peabody", "Danvers", "Wakefield",
    "Stoneham", "Melrose", "Reading", "North Reading", "Wilmington",
    "Billerica", "Chelmsford", "Marlborough", "Southborough", "Westborough",
    "Hopkinton", "Ashland", "Holliston", "Sherborn", "Dover", "Medfield",
    "Norwood", "Canton", "Sharon", "Stoughton", "Randolph", "Braintree",
    "Weymouth", "Cohasset", "Scituate", "Marshfield", "Duxbury", "Hanover",
    "Norwell", "Rockland", "Abington", "Brockton", "Gloucester", "Marblehead",
    "Swampscott", "Lynn", "Revere", "Chelsea", "Everett", "Winthrop", "Westford",
)

_SF_BAY_AREA_FALLBACK_CITIES: tuple[str, ...] = (
    "San Francisco", "South San Francisco", "Burlingame", "Montara", "Portola Valley",
    "Millbrae", "San Bruno", "Pacifica", "Half Moon Bay", "Hillsborough", "San Mateo",
    "Foster City", "Belmont", "San Carlos", "Redwood City", "Woodside", "Atherton",
    "Menlo Park", "Palo Alto", "East Palo Alto", "Stanford", "Daly City", "Colma",
    "Brisbane", "El Granada", "Moss Beach", "Los Altos", "Los Altos Hills",
    "Mountain View", "Sunnyvale", "Cupertino", "Santa Clara", "San Jose", "Campbell",
    "Los Gatos", "Monte Sereno", "Saratoga", "Milpitas", "Morgan Hill", "Fremont",
    "Newark", "Union City", "Hayward", "Castro Valley", "San Leandro", "San Lorenzo",
    "Oakland", "Berkeley", "Emeryville", "Alameda", "Piedmont", "Albany", "El Cerrito",
    "Richmond", "San Pablo", "Pinole", "Hercules", "Orinda", "Lafayette", "Moraga",
    "Walnut Creek", "Pleasant Hill", "Concord", "Clayton", "Martinez", "Danville",
    "Alamo", "San Ramon", "Dublin", "Pleasanton", "Livermore", "Sausalito",
    "Mill Valley", "Tiburon", "Belvedere", "Corte Madera", "Larkspur", "Kentfield",
    "Greenbrae", "Ross", "San Anselmo", "Fairfax", "San Rafael", "Novato",
    "Benicia", "Vallejo", "Napa", "Petaluma", "Santa Rosa",
)

_LA_FALLBACK_CITIES: tuple[str, ...] = (
    "Los Angeles", "Culver City", "Culver City, California", "Santa Monica",
    "Beverly Hills", "West Hollywood", "Pasadena", "South Pasadena", "Burbank",
    "Glendale", "Long Beach", "El Segundo", "Manhattan Beach", "Hermosa Beach",
    "Redondo Beach", "Torrance", "Venice", "Marina del Rey", "Playa Vista",
    "Playa del Rey", "Brentwood", "Century City", "Westwood", "Sherman Oaks",
    "Studio City", "Encino", "Tarzana", "Woodland Hills", "Calabasas", "Malibu",
    "Inglewood", "Hawthorne", "North Hollywood", "Van Nuys", "Chatsworth",
    "Northridge", "Alhambra", "Arcadia", "Monrovia", "Claremont", "Pomona",
    "Whittier", "Downey", "Carson", "Palos Verdes Estates", "Rancho Palos Verdes",
    "Rolling Hills", "Rolling Hills Estates", "Westlake Village", "Agoura Hills",
    "Thousand Oaks", "Santa Clarita", "Valencia", "La Canada Flintridge",
    "San Gabriel", "San Marino", "Sierra Madre", "Irvine", "Newport Beach",
    "Costa Mesa", "Anaheim", "Huntington Beach", "Laguna Beach", "Orange",
    "Fullerton", "Tustin", "Santa Ana", "Aliso Viejo", "Mission Viejo",
    "Lake Forest", "San Clemente", "Dana Point", "Laguna Niguel", "Yorba Linda",
    "Brea", "Fountain Valley", "Garden Grove", "Westminster", "Seal Beach",
    "Cypress", "Los Alamitos",
)

_MIAMI_FALLBACK_CITIES: tuple[str, ...] = (
    "Miami", "Miami Beach", "Coral Gables", "Fort Lauderdale", "Boca Raton",
    "Hollywood", "Aventura", "Doral", "Hialeah", "Key Biscayne", "Sunny Isles Beach",
    "Hallandale Beach", "Pembroke Pines", "Miramar", "Plantation", "Weston",
    "Sunrise", "Delray Beach", "West Palm Beach", "Palm Beach", "Palm Beach Gardens",
    "Pompano Beach", "Deerfield Beach", "Miami Lakes", "Pinecrest", "South Miami",
    "North Miami", "North Miami Beach", "Bay Harbor Islands", "Bal Harbour",
    "Surfside", "Coconut Grove", "Brickell", "Homestead", "Cutler Bay",
    "Palmetto Bay", "Davie", "Cooper City", "Coral Springs", "Parkland", "Margate",
    "Tamarac", "Coconut Creek", "Oakland Park", "Wilton Manors", "Boynton Beach",
    "Wellington", "Jupiter", "Lake Worth", "Miami Gardens", "Miami Shores",
)

_LATIN_TRANSLIT = str.maketrans({
    "ø": "o",
    "ł": "l",
    "ß": "ss",
    "æ": "ae",
    "œ": "oe",
    "đ": "d",
    "ð": "d",
    "þ": "th",
    "ı": "i",
    "\u2018": "'",
    "\u2019": "'",
    "\u02bc": "'",
})

_mapping_cache: dict[str, Any] | None = None
_country_cache: dict[str, tuple[str, str]] | None = None
_continent_cache: dict[str, list[str]] | None = None
_city_metro_cache: (
    tuple[
        dict[tuple[str, str, str], list[str]],
        dict[str, list[tuple[str, str, list[str]]]],
    ]
    | None
) = None
_exonym_cache: (
    tuple[
        dict[tuple[str, str], str],
        dict[str, list[tuple[str, str, tuple[str, ...]]]],
    ]
    | None
) = None
_metro_vocab_cache: dict[str, str] | None = None
_geo_map_cache: dict[str, Any] | None = None
_geo_non_metro_cache: tuple[frozenset[str], frozenset[str]] | None = None
_US_FULL_STATES_FOLDED: frozenset[str] = frozenset()


def _clean(value: Any) -> str:
    return "" if value is None else str(value).strip()


def fold_location(value: Any) -> str:
    """Single canonical fold key used across ingest and query resolution.

    Handles NFKD accent stripping, non-decomposing Latin characters (ø/ł/ß/æ/œ),
    en/em/minus dashes, abbreviation dots (D.C. / St.), hyphen/slash word
    separators (tri-state == tri state, Dallas–Fort Worth == Dallas Fort Worth),
    and St <-> Saint equivalence.
    """
    text = _clean(value)
    if not text:
        return ""
    text = "".join(
        c for c in unicodedata.normalize("NFKD", text.lower())
        if not unicodedata.combining(c)
    )
    text = text.translate(_LATIN_TRANSLIT)
    text = text.replace("\u2013", "-").replace("\u2014", "-").replace("\u2212", "-")
    text = text.replace(".", "")
    text = re.sub(r"[-/,]+", " ", text)
    text = re.sub(r"\bst\b", "saint", text)
    return " ".join(text.split())


for _table in STATE_MAPS_BY_COUNTRY.values():
    for _full in _table.values():
        _KNOWN_FULL_STATES_BY_FOLDED[fold_location(_full)] = _full
_US_FULL_STATES_FOLDED = frozenset(fold_location(_full) for _full in US_STATE_ABBREV_TO_FULL.values())


def clear_location_caches() -> None:
    """Reset in-memory caches (primarily for isolated unit tests)."""
    global _mapping_cache, _country_cache, _continent_cache
    global _city_metro_cache, _exonym_cache, _metro_vocab_cache, _non_metro_cache
    global _geo_map_cache, _geo_non_metro_cache
    _mapping_cache = None
    _country_cache = None
    _continent_cache = None
    _city_metro_cache = None
    _exonym_cache = None
    _metro_vocab_cache = None
    _non_metro_cache = None
    _geo_map_cache = None
    _geo_non_metro_cache = None


def read_location_data_text(filename: str) -> str:
    """Read a packaged location data file via importlib.resources."""
    resource = pkg_resources.files(_DATA_PACKAGE).joinpath(filename)
    return resource.read_text(encoding="utf-8")


def _load_geo_city_map() -> dict[str, Any]:
    """Lazily load canonical GeoNames + US Census CBSA lookup (stdlib gzip+json)."""
    global _geo_map_cache
    if _geo_map_cache is not None:
        return _geo_map_cache
    resource = pkg_resources.files(_DATA_PACKAGE).joinpath(_GEO_MAP_FILENAME)
    raw_bytes = gzip.decompress(resource.read_bytes())
    _geo_map_cache = json.loads(raw_bytes.decode("utf-8"))
    return _geo_map_cache


def _geo_non_metro_sets() -> tuple[frozenset[str], frozenset[str]]:
    """Return (exact_non_metro_keys, city_country_non_metro_keys) from geo_city_to_metro.json.gz."""
    global _geo_non_metro_cache
    if _geo_non_metro_cache is not None:
        return _geo_non_metro_cache
    non_metro = _load_geo_city_map().get("non_metro") or []
    exact_set: set[str] = set()
    by_country_set: set[str] = set()
    for item in non_metro:
        if not item:
            continue
        exact_set.add(item)
        parts = item.split("|")
        if len(parts) == 3 and parts[0] and parts[2]:
            by_country_set.add(f"{parts[0]}|{parts[2]}")
    _geo_non_metro_cache = (frozenset(exact_set), frozenset(by_country_set))
    return _geo_non_metro_cache


def load_location_mapping() -> dict[str, Any]:
    """Load the canonical location_normalization_map.json with folded lookup keys."""
    global _mapping_cache
    if _mapping_cache is not None:
        return _mapping_cache

    raw = json.loads(read_location_data_text(_MAPPING_FILENAME))
    normalized: dict[str, Any] = {}
    for section, value in raw.items():
        if isinstance(value, dict) and section in (
            "city_overrides",
            "metro_to_city",
            "city_to_metro",
            "location_raw_overrides",
            "city_aliases",
            "metro_aliases",
        ):
            merged: dict[str, Any] = {}
            for k, v in value.items():
                if "|" in k:
                    nk = "|".join(fold_location(part) for part in k.split("|"))
                else:
                    nk = fold_location(k)
                merged[nk] = v
            normalized[section] = merged
        else:
            normalized[section] = value
    _mapping_cache = normalized
    return _mapping_cache


def _load_country_tables() -> tuple[dict[str, tuple[str, str]], dict[str, list[str]]]:
    global _country_cache, _continent_cache
    if _country_cache is not None and _continent_cache is not None:
        return _country_cache, _continent_cache

    country_map: dict[str, tuple[str, str]] = {}
    by_continent: dict[str, list[str]] = {}
    csv_text = read_location_data_text(_COUNTRY_CSV_FILENAME)
    for row in csv.DictReader(io.StringIO(csv_text)):
        country = _clean(row.get("country_name"))
        macro = _clean(row.get("macro_region"))
        continent = _clean(row.get("continent"))
        if not country:
            continue
        canonical = COUNTRY_ALIASES.get(fold_location(country), country)
        for token in (country, row.get("iso2"), row.get("iso3")):
            key = fold_location(token)
            if key:
                country_map[key] = (canonical, macro)
        if continent:
            bucket = by_continent.setdefault(continent, [])
            if canonical not in bucket:
                bucket.append(canonical)
    for alias, canonical in COUNTRY_ALIASES.items():
        canonical_row = country_map.get(fold_location(canonical))
        if canonical_row:
            country_map[fold_location(alias)] = canonical_row

    _country_cache = country_map
    _continent_cache = by_continent
    return _country_cache, _continent_cache


def normalize_country(country: Any) -> str:
    value = _clean(country)
    if not value:
        return ""
    country_map, _ = _load_country_tables()
    return country_map.get(fold_location(value), (value, ""))[0]


def get_macro_region(country: Any) -> str:
    value = _clean(country)
    if not value:
        return ""
    country_map, _ = _load_country_tables()
    return country_map.get(fold_location(value), ("", ""))[1]


def continent_countries() -> dict[str, list[str]]:
    _, by_continent = _load_country_tables()
    return {k: list(v) for k, v in by_continent.items()}


def latin_america_countries() -> frozenset[str]:
    groups = (load_location_mapping().get("region_aliases") or {}).get("country_groups") or {}
    return frozenset(groups.get("LATAM") or [])


def expand_region_alias(region: Any) -> tuple[list[str], list[str]]:
    """Expand a region/macro-region alias deterministically to (macro_regions, countries).

    Recognizes canonical macro-regions, region_aliases.macro_regions (EMEA,
    Europe, Africa, Asia), region_aliases.country_groups (LATAM, Latin America),
    and continents derived from country_macro_region.csv.
    """
    text = _clean(region)
    if not text:
        return [], []
    folded = fold_location(text)
    if folded in CANONICAL_MACRO_REGIONS:
        return [CANONICAL_MACRO_REGIONS[folded]], []

    region_aliases = load_location_mapping().get("region_aliases") or {}
    for alias, targets in (region_aliases.get("macro_regions") or {}).items():
        if fold_location(alias) == folded:
            return list(targets), []
    for alias, countries in (region_aliases.get("country_groups") or {}).items():
        if fold_location(alias) == folded:
            return [], list(countries)

    _, by_continent = _load_country_tables()
    for continent, countries in by_continent.items():
        if fold_location(continent) == folded:
            return [], list(countries)

    return [text], []


def expand_regions(regions: list[str]) -> tuple[list[str], list[str], set[str]]:
    """Expand a list of region names to (macro_regions, countries, alias_expanded_values)."""
    macro_regions: list[str] = []
    countries: list[str] = []
    expanded: set[str] = set()
    seen_macros: set[str] = set()
    seen_countries: set[str] = set()

    for region in regions or []:
        macros, ctrs = expand_region_alias(region)
        is_alias = bool(ctrs) or (
            len(macros) > 1 or (len(macros) == 1 and fold_location(macros[0]) != fold_location(region))
        )
        for m in macros:
            if m not in seen_macros:
                seen_macros.add(m)
                macro_regions.append(m)
            if is_alias:
                expanded.add(m)
        for c in ctrs:
            if c not in seen_countries:
                seen_countries.add(c)
                countries.append(c)
            expanded.add(c)
    return macro_regions, countries, expanded


def expand_state(state: Any, country: Any = "") -> str:
    """Country-scoped state/province expansion.

    - Cleans dirty LinkedIn suffixes like 'Oregon Metropolitan Area' -> 'Oregon'.
    - When country is United States / Canada / Australia, expands ONLY against
      that country's abbreviation table.
    - When country is any other known country (e.g. Brazil, India), never expands
      2-letter codes (preventing BR SC/PA/MA/AL or IN GA collisions with US states).
    - When country is empty, expands ONLY abbreviations unambiguous across US/CA/AU
      (leaving WA and NT untouched).
    """
    text = _clean(state)
    if not text:
        return ""

    stripped = _DIRTY_STATE_METRO_RE.sub("", text).strip()
    if stripped != text:
        known = _KNOWN_FULL_STATES_BY_FOLDED.get(fold_location(stripped))
        if known:
            text = known

    # Clean trailing ZIP codes ("CA 94107" -> "CA") and parenthetical codes ("California (CA)" -> "California")
    no_zip = _STATE_TRAILING_ZIP_RE.sub("", text).strip()
    if no_zip and no_zip != text:
        text = no_zip
    no_paren = _STATE_PAREN_ABBREV_RE.sub("", text).strip()
    if no_paren and no_paren != text:
        known = _KNOWN_FULL_STATES_BY_FOLDED.get(fold_location(no_paren))
        if known:
            text = known

    norm_country = normalize_country(country)
    if norm_country in ("", "United States"):
        typo_fix = _US_STATE_TYPOS.get(fold_location(text))
        if typo_fix:
            text = typo_fix

    upper = text.upper()
    if norm_country:
        table = STATE_MAPS_BY_COUNTRY.get(norm_country)
        if not table:
            return text
        return table.get(upper, text)

    if upper in AMBIGUOUS_STATE_ABBREVS:
        return text
    return _UNAMBIGUOUS_STATE_ABBREVS.get(upper, text)


def _as_list(value: Any) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, (list, tuple)):
        return [_clean(item) for item in value if _clean(item)]
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [_clean(item) for item in parsed if _clean(item)]
        except json.JSONDecodeError:
            pass
        return [text]
    return [_clean(value)]


def _append_unique(values: list[str], value: str) -> None:
    value = _clean(value)
    if not value:
        return
    folded = fold_location(value)
    if all(fold_location(item) != folded for item in values):
        values.append(value)


def _apply_fix(fix: dict[str, Any], city: str, state: str, country: str) -> tuple[str, str, str]:
    city = _clean(fix.get("city")) or city
    state = _clean(fix.get("state")) or state
    country = normalize_country(fix.get("country")) or country
    return city, state, country


def _city_metro_index() -> tuple[
    dict[tuple[str, str, str], list[str]],
    dict[str, list[tuple[str, str, list[str]]]],
]:
    global _city_metro_cache
    if _city_metro_cache is not None:
        return _city_metro_cache

    exact: dict[tuple[str, str, str], list[str]] = {}
    by_city: dict[str, list[tuple[str, str, list[str]]]] = {}
    for key, metros in (load_location_mapping().get("city_to_metro") or {}).items():
        parts = [part.strip() for part in str(key).split("|")]
        if len(parts) != 3:
            continue
        city_key, state_key, country_key = (fold_location(part) for part in parts)
        metro_list = _as_list(metros)
        if not city_key or not metro_list:
            continue
        exact[(city_key, state_key, country_key)] = metro_list
        by_city.setdefault(city_key, []).append((state_key, country_key, metro_list))
    _city_metro_cache = (exact, by_city)
    return _city_metro_cache


def _exonym_index() -> tuple[
    dict[tuple[str, str], str],
    dict[str, list[tuple[str, str, tuple[str, ...]]]],
]:
    global _exonym_cache
    if _exonym_cache is not None:
        return _exonym_cache

    by_pair: dict[tuple[str, str], str] = {}
    by_token: dict[str, list[tuple[str, str, tuple[str, ...]]]] = {}
    for entry in load_location_mapping().get("exonyms") or []:
        canonical = _clean(entry.get("canonical"))
        country_key = fold_location(normalize_country(entry.get("country")))
        aliases = [_clean(a) for a in (entry.get("aliases") or []) if _clean(a)]
        if not canonical or not aliases:
            continue
        all_forms = tuple(dict.fromkeys([canonical, *aliases]))
        for form in all_forms:
            fk = fold_location(form)
            by_pair[(fk, country_key)] = canonical
            by_token.setdefault(fk, []).append((country_key, canonical, all_forms))
    _exonym_cache = (by_pair, by_token)
    return _exonym_cache


def resolve_city_alias(city: Any, *, country: Any = "") -> str:
    """Resolve shorthand city aliases and country-scoped exonyms to canonical city name."""
    text = _clean(city)
    if not text:
        return ""
    city_key = fold_location(text)
    mapping = load_location_mapping()
    shorthand = (mapping.get("city_aliases") or {}).get(city_key)
    if shorthand:
        return shorthand

    by_pair, by_token = _exonym_index()
    country_key = fold_location(normalize_country(country))
    if country_key:
        hit = by_pair.get((city_key, country_key))
        return hit if hit else text

    entries = by_token.get(city_key) or []
    canonicals = {c for _, c, _ in entries}
    if len(canonicals) == 1:
        return next(iter(canonicals))
    return text


def expand_city_variants(city: Any, *, country: Any = "") -> list[str]:
    """Return canonical city + exact-cased exonym/spelling variants for query matching.

    Deduplicates by exact string (never folded) so accent/punctuation variants
    like 'Zürich' + 'Zurich' or 'New York City' + 'New York' are preserved for
    exact ``In`` filters while short acronyms ('SF', 'NYC') resolve cleanly.
    """
    text = _clean(city)
    if not text:
        return []
    canonical = resolve_city_alias(text, country=country)
    city_key = fold_location(canonical)
    country_key = fold_location(normalize_country(country))
    _, by_token = _exonym_index()
    entries = by_token.get(city_key) or []
    if country_key:
        entries = [e for e in entries if e[0] == country_key]

    variants: list[str] = [canonical]
    seen = {canonical}
    for _, _, forms in entries:
        for form in forms:
            cleaned = _clean(form)
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                variants.append(cleaned)
    # Preserve exact caller spelling (e.g. 'New York City', 'Montréal', 'St. Louis')
    # unless it is a short shorthand acronym ('SF', 'NYC', 'LA', 'DC').
    if text not in seen and len(text) > 4:
        seen.add(text)
        variants.append(text)
    return variants


def resolve_metro_alias(value: Any) -> str:
    """Resolve a metro alias / legacy metro spelling to its canonical metro name.

    Returns empty string if ``value`` is not a recognized metro alias or canonical metro.
    """
    key = fold_location(value)
    if not key:
        return ""
    vocab = metro_vocabulary()
    return vocab.get(key, "")


def expand_metro_variants(metro: Any) -> list[str]:
    """Return canonical metro + legacy indexed spellings + exact caller spelling.

    Reads ``legacy_metro_spellings`` from the single canonical map so existing
    un-reindexed rows in cloud TurboPuffer and local DuckDB match immediately
    while new ingests write canonical names only. Preserves exact non-lowercase
    caller spellings (e.g. ``San Juan metropolitan area``, ``Zürich Metropolitan Area``,
    ``Greater Boston``) so legacy rows carrying that exact string are never dropped.
    """
    text = _clean(metro)
    if not text:
        return []
    canonical = resolve_metro_alias(text) or text
    variants: list[str] = [canonical]
    seen = {canonical}
    legacy_map = load_location_mapping().get("legacy_metro_spellings") or {}
    for variant in legacy_map.get(canonical) or []:
        cleaned = _clean(variant)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            variants.append(cleaned)
    if text not in seen and text != text.lower():
        seen.add(text)
        variants.append(text)
    return variants


def city_state_country_aliases(city: Any) -> list[str]:
    """Return country-field variants when a city query names a city-state (e.g. Hong Kong -> ['Hong Kong', 'Hong Kong SAR']).

    LinkedIn profiles in city-states often populate ``country`` ('Hong Kong SAR', 'Singapore')
    while leaving ``city`` blank. Callers OR these country values with the city filter so
    city-state queries match immediately without reindexing.
    """
    folded = fold_location(city)
    if not folded:
        return []
    aliases = _CITY_STATE_COUNTRY_ALIASES.get(folded)
    return list(aliases) if aliases else []


def metro_suburb_fallbacks(metro: Any) -> list[dict[str, Any]]:
    """Return targeted state-scoped fallback clauses for un-reindexed legacy rows in known sparse metros.

    Each returned dict has optional ``states`` (list[str]), ``cities`` (list[str]), and ``country`` (str)
    so callers can emit safe conjunctive fallbacks like ``(city IN boston_suburbs AND state IN ['Massachusetts', 'MA'])``
    without cross-state homonym collisions.
    """
    canonical = resolve_metro_alias(metro) or _clean(metro)
    if canonical == "Boston Metropolitan Area":
        return [{"cities": list(_BOSTON_FALLBACK_CITIES), "states": ["Massachusetts", "MA"]}]
    if canonical == "San Francisco Bay Area":
        return [{"cities": list(_SF_BAY_AREA_FALLBACK_CITIES), "states": ["California", "CA"]}]
    if canonical == "Los Angeles Metropolitan Area":
        return [{"cities": list(_LA_FALLBACK_CITIES), "states": ["California", "CA"]}]
    if canonical == "Miami Metropolitan Area":
        return [{"cities": list(_MIAMI_FALLBACK_CITIES), "states": ["Florida", "FL"]}]
    if canonical == "Manila Metropolitan Area":
        return [{"states": ["National Capital Region", "Metro Manila", "Manila"], "country": "Philippines"}]
    return []


def is_core_metro_city(city: Any, metro: Any, *, country: Any = "") -> bool:
    """Return True when ``city`` is a namesake core city of ``metro`` (not a suburb).

    Examples: ``San Francisco`` / ``SF`` -> ``San Francisco Bay Area`` (True),
    ``New York City`` / ``NYC`` -> ``New York Metropolitan Area`` (True),
    ``Washington, D.C.`` -> ``Washington D.C. Metropolitan Area`` (True),
    ``Palo Alto`` -> ``San Francisco Bay Area`` (False).
    """
    resolved_city = resolve_city_alias(city, country=country)
    city_folded = fold_location(resolved_city)
    metro_folded = fold_location(metro)
    if not city_folded or not metro_folded:
        return False
    base = city_folded[:-5].strip() if city_folded.endswith(" city") else city_folded
    candidates = {city_folded, base} if base else {city_folded}
    return any(re.search(rf"\b{re.escape(tok)}\b", metro_folded) for tok in candidates)


def _resolve_metro(value: str) -> tuple[dict[str, Any], str] | None:
    folded = fold_location(value)
    if not folded:
        return None
    mapping = load_location_mapping()
    metro_map = mapping.get("metro_to_city") or {}
    fix = metro_map.get(folded)
    if isinstance(fix, dict) and _clean(fix.get("metro")):
        return fix, _clean(fix["metro"])
    # Comma-delimited LinkedIn metro strings like 'London Area, United Kingdom' or
    # 'Greater Oxford Area, United Kingdom' match the leading metro segment only —
    # never arbitrary prefix words like 'Waco Area Chamber'.
    if "," in value:
        head_folded = fold_location(value.split(",", 1)[0])
        if head_folded:
            fix = metro_map.get(head_folded)
            if isinstance(fix, dict) and _clean(fix.get("metro")):
                return fix, _clean(fix["metro"])
    # Also recognize canonical metro names or metro_aliases directly (including metros
    # that only appear as targets in city_to_metro, such as 'Detroit Metropolitan Area').
    alias_target = (mapping.get("metro_aliases") or {}).get(folded) or metro_vocabulary().get(folded)
    if alias_target:
        return {}, alias_target
    if "," in value:
        head_folded = fold_location(value.split(",", 1)[0])
        if head_folded:
            alias_target = (mapping.get("metro_aliases") or {}).get(head_folded) or metro_vocabulary().get(head_folded)
            if alias_target:
                return {}, alias_target
    return None


def _city_lookup_variants(city_key: str) -> list[str]:
    """Return city_key plus clean 'city of X' / 'X city' stripped variants."""
    variants = [city_key]
    if city_key.startswith("city of ") and len(city_key) > 8:
        trimmed = city_key[8:].strip()
        if trimmed:
            variants.append(trimmed)
    if city_key.endswith(" city") and len(city_key) > 5:
        trimmed = city_key[:-5].strip()
        if trimmed:
            variants.append(trimmed)
    return variants


def _geo_metros_for_city(city_key: str, state_key: str, country_key: str) -> list[str]:
    """Deterministic GeoNames + US Census CBSA lookup (fallback after curated city_to_metro)."""
    if not city_key or not country_key:
        return []
    geo = _load_geo_city_map()
    metros: list[str] = geo.get("metros") or []
    exact: dict[str, int] = geo.get("exact") or {}
    by_country: dict[str, int] = geo.get("by_country") or {}

    variants = _city_lookup_variants(city_key)
    if state_key:
        for cand in variants:
            idx = exact.get(f"{cand}|{state_key}|{country_key}")
            if idx is not None:
                return [metros[idx]]

    # For US with a valid US full state name, NEVER fall back across states
    # (prevents Portland, Maine -> Portland OR or Pasadena, Texas -> Los Angeles).
    if country_key == "united states" and state_key in _US_FULL_STATES_FOLDED:
        return []

    for cand in variants:
        if _is_ambiguous_city(cand, country_key):
            continue
        idx = by_country.get(f"{cand}|{country_key}")
        if idx is not None:
            return [metros[idx]]
    return []


def _metros_for_city(city: str, state: str, country: str) -> list[str]:
    """Authoritative city -> metro lookup via curated city_to_metro + canonical GeoNames/CBSA map."""
    if not city:
        return []
    city_key = fold_location(city)
    state_key = fold_location(state)
    country_key = fold_location(normalize_country(country))
    exact, by_city = _city_metro_index()
    hit = exact.get((city_key, state_key, country_key))
    if hit:
        return list(hit)

    # Try exact GeoNames/CBSA match before looser curated fallbacks when state+country are both known
    if state_key and country_key:
        geo_hit = _geo_metros_for_city(city_key, state_key, country_key)
        if geo_hit:
            return geo_hit

    entries = by_city.get(city_key, [])
    if entries:
        if state_key and not country_key:
            matches = [entry for entry in entries if entry[0] == state_key]
            if len(matches) == 1:
                return list(matches[0][2])
            return []
        if country_key and not state_key:
            if not _is_ambiguous_city(city_key, country_key):
                matches = [entry for entry in entries if entry[1] == country_key]
                metros = {_clean(m) for _, _, vals in matches for m in vals if _clean(m)}
                if len(metros) == 1:
                    return [next(iter(metros))]
        elif country_key and state_key:
            # Dirty/non-US province fallback on curated entries (never cross valid US states)
            if not (country_key == "united states" and state_key in _US_FULL_STATES_FOLDED):
                if not _is_ambiguous_city(city_key, country_key):
                    matches = [entry for entry in entries if entry[1] == country_key]
                    metros = {_clean(m) for _, _, vals in matches for m in vals if _clean(m)}
                    if len(metros) == 1:
                        return [next(iter(metros))]

    if country_key:
        return _geo_metros_for_city(city_key, state_key, country_key)
    return []


def is_ambiguous_city(city: Any, *, country: Any = "") -> bool:
    """Return True when ``city`` is a homonym under ``country`` (empty = bare city)."""
    return _is_ambiguous_city(
        fold_location(resolve_city_alias(city, country=country)),
        fold_location(normalize_country(country)),
    )


def _is_ambiguous_city(city_key: str, country_key: str) -> bool:
    ambiguous = load_location_mapping().get("ambiguous_cities") or {}
    raw_countries = ambiguous.get(city_key)
    if raw_countries is None:
        return False
    folded_countries = {fold_location(c) for c in raw_countries}
    return country_key in folded_countries


def unambiguous_metro_areas_for_city(
    city: Any,
    *,
    state: Any = "",
    country: Any = "",
) -> list[str]:
    """Return one canonical indexed metro when (city, state, country) is unambiguous.

    Homonym cities listed in ``ambiguous_cities`` (e.g. bare Portland, Portland
    + United States without state, bare Cambridge, bare London, bare San Jose)
    intentionally return ``[]`` so callers keep exact-city filtering instead of
    collapsing homonyms into the wrong metro.
    """
    norm_country = normalize_country(country)
    resolved_city = resolve_city_alias(city, country=norm_country)
    city_key = fold_location(resolved_city)
    if not city_key:
        return []

    state_text = expand_state(_clean(state), norm_country)
    state_key = fold_location(state_text)
    country_key = fold_location(norm_country)

    if not state_key and _is_ambiguous_city(city_key, country_key):
        return []

    _, by_city = _city_metro_index()
    matches = by_city.get(city_key, [])
    if state_key:
        matches = [entry for entry in matches if entry[0] == state_key]
    if country_key:
        matches = [entry for entry in matches if entry[1] == country_key]
    metros = {
        _clean(metro)
        for _, _, values in matches
        for metro in values
        if _clean(metro)
    }
    if len(metros) == 1:
        return [next(iter(metros))]
    if len(metros) > 1:
        return []
    # Fall back to canonical GeoNames/CBSA map when curated city_to_metro has no entry
    if country_key:
        return _geo_metros_for_city(city_key, state_key, country_key)
    return []


def metro_vocabulary() -> dict[str, str]:
    """Map every folded metro alias and canonical metro name to its canonical metro string."""
    global _metro_vocab_cache
    if _metro_vocab_cache is not None:
        return _metro_vocab_cache

    mapping = load_location_mapping()
    vocab: dict[str, str] = {}
    for value in _load_geo_city_map().get("metros") or []:
        cleaned = _clean(value)
        if cleaned:
            vocab[fold_location(cleaned)] = cleaned
    for raw_key, fix in (mapping.get("metro_to_city") or {}).items():
        if not isinstance(fix, dict):
            continue
        canonical = _clean(fix.get("metro"))
        if canonical:
            vocab[fold_location(raw_key)] = canonical
            vocab.setdefault(fold_location(canonical), canonical)
    # city_to_metro canonical outputs are authoritative and must stay idempotent.
    for raw_values in (mapping.get("city_to_metro") or {}).values():
        for value in _as_list(raw_values):
            vocab[fold_location(value)] = value
    for alias_key, canonical in (mapping.get("metro_aliases") or {}).items():
        target = vocab.get(fold_location(canonical), canonical)
        vocab[fold_location(alias_key)] = target
        vocab.setdefault(fold_location(target), target)

    _metro_vocab_cache = vocab
    return _metro_vocab_cache


def normalize_location_fields(
    *,
    city: Any = "",
    state: Any = "",
    country: Any = "",
    location_raw: Any = "",
    metro_areas: Any = None,
    macro_region: Any = "",
) -> dict[str, Any]:
    """Normalize a person/company location into canonical search-index fields.

    Single ingest normalizer shared by local Powerpacks DuckDB builds and
    network-search-api cloud ingestion.
    """
    city_text = _clean(city)
    state_text = _clean(state)
    country_text = normalize_country(country)
    raw_text = _clean(location_raw)
    raw_metros = _as_list(metro_areas)
    metros: list[str] = []

    # Drop absurd LLM disambiguation prose accidentally stored in location fields
    if city_text and (len(city_text) > 80 and _LLM_PROSE_JUNK_RE.search(city_text)):
        city_text = ""
    if country_text and (len(country_text) > 60 and _LLM_PROSE_JUNK_RE.search(country_text)):
        country_text = ""

    # Normalize any incoming raw metro_areas strings into canonical metros
    for raw_m in raw_metros:
        resolved = _resolve_metro(raw_m)
        if resolved:
            _append_unique(metros, resolved[1])
        else:
            canonical = resolve_metro_alias(raw_m)
            _append_unique(metros, canonical or raw_m)

    mapping = load_location_mapping()
    raw_folded = fold_location(raw_text)
    raw_fix = (mapping.get("location_raw_overrides") or {}).get(raw_folded)
    if isinstance(raw_fix, dict):
        city_text, state_text, country_text = _apply_fix(raw_fix, city_text, state_text, country_text)
        metro = _resolve_metro(raw_text)
        if metro:
            _append_unique(metros, metro[1])
    else:
        metro = _resolve_metro(raw_text)
        if metro:
            if metro[0]:
                city_text, state_text, country_text = _apply_fix(metro[0], city_text, state_text, country_text)
            _append_unique(metros, metro[1])

    # Expand state before city_overrides so e.g. city="York", state="NY" hits "york|new york"
    country_text = normalize_country(country_text)
    state_expanded_early = expand_state(state_text, country_text)
    override_key = f"{fold_location(city_text)}|{fold_location(state_text)}"
    override = (mapping.get("city_overrides") or {}).get(override_key)
    if not override and state_expanded_early != state_text:
        override = (mapping.get("city_overrides") or {}).get(
            f"{fold_location(city_text)}|{fold_location(state_expanded_early)}"
        )
    if override:
        if isinstance(override, str):
            city_text = override
        elif isinstance(override, dict):
            city_text, state_text, country_text = _apply_fix(override, city_text, state_text, country_text)

    if city_text and METRO_PATTERN.search(city_text):
        metro = _resolve_metro(city_text)
        if metro:
            _append_unique(metros, metro[1])
            if metro[0]:
                city_text, state_text, country_text = _apply_fix(metro[0], city_text, state_text, country_text)

    country_text = normalize_country(country_text)
    state_text = expand_state(state_text, country_text)
    # Strip trailing ", <state>" from dirty LinkedIn city values even when state_text
    # is empty (e.g. city="Culver City, California", state="" -> city="Culver City", state="California").
    if city_text and "," in city_text:
        head, tail = city_text.rsplit(",", 1)
        tail_clean = tail.strip()
        if head.strip() and tail_clean:
            if state_text and fold_location(tail_clean) == fold_location(state_text):
                city_text = head.strip()
            elif not state_text:
                expanded_tail = expand_state(tail_clean, country_text)
                known_state = _KNOWN_FULL_STATES_BY_FOLDED.get(fold_location(expanded_tail))
                if known_state and (not country_text or known_state in (STATE_MAPS_BY_COUNTRY.get(country_text) or {}).values()):
                    city_text = head.strip()
                    state_text = known_state
    # Clear country-as-city junk (both matching country and major countries stored in city slot)
    # while preserving real city-states (Singapore, Hong Kong, Monaco, Macao, Vatican City).
    if city_text:
        city_folded_check = fold_location(city_text)
        city_state_folded = {fold_location(cs) for cs in CITY_STATES}
        if city_folded_check not in city_state_folded:
            if (country_text and city_folded_check == fold_location(country_text)) or (
                city_folded_check in _NON_CITY_COUNTRIES_FOLDED
            ):
                city_text = ""
    # Promote US state stored in city when state is empty (e.g. city="California", state="", country="US")
    if city_text and not state_text and country_text == "United States":
        cf = fold_location(city_text)
        if cf in _US_FULL_STATES_FOLDED and cf not in _US_STATE_NOT_PROMOTED_FROM_CITY:
            state_text = _KNOWN_FULL_STATES_BY_FOLDED.get(cf, city_text)
            city_text = ""
    # Fix contradictory non-US country for unambiguous major US (city, state) pairs
    # (e.g. city="San Francisco", state="California", country="United Kingdom" -> United States)
    if city_text and state_text and country_text and country_text != "United States":
        if (fold_location(city_text), fold_location(state_text)) in _UNAMBIGUOUS_US_CITY_STATE_PAIRS:
            country_text = "United States"
    city_text = resolve_city_alias(city_text, country=country_text)

    # Authoritative city -> metro assignment (curated city_to_metro + GeoNames/CBSA)
    for mapped_metro in _metros_for_city(city_text, state_text, country_text):
        _append_unique(metros, mapped_metro)

    macro_text = _clean(macro_region) or get_macro_region(country_text)
    return {
        "city": city_text,
        "state": state_text,
        "country": country_text,
        "location_raw": raw_text,
        "metro_areas": metros,
        "macro_region": macro_text,
    }


def is_known_non_metro_city(city: Any, state: Any = "", country: Any = "") -> bool:
    """Return True if (city, state, country) is a verified non-metro city (GeoNames or curated)."""
    city_key = fold_location(city)
    if not city_key:
        return True
    norm_country = normalize_country(country)
    state_key = fold_location(expand_state(_clean(state), norm_country))
    country_key = fold_location(norm_country)
    key = f"{city_key}|{state_key}|{country_key}"
    non_metros = load_location_mapping().get("no_metro_cities") or []
    if non_metros and key in _non_metro_set(non_metros):
        return True
    geo_exact, geo_by_country = _geo_non_metro_sets()
    if key in geo_exact:
        return True
    if country_key and not (country_key == "united states" and state_key in _US_FULL_STATES_FOLDED):
        if f"{city_key}|{country_key}" in geo_by_country:
            return True
    return False


_non_metro_cache: frozenset[str] | None = None


def _non_metro_set(raw_list: list[str]) -> frozenset[str]:
    global _non_metro_cache
    if _non_metro_cache is None:
        _non_metro_cache = frozenset(
            "|".join(fold_location(p) for p in str(item).split("|"))
            for item in raw_list
            if item
        )
    return _non_metro_cache


def is_unmapped_city(city: Any, state: Any = "", country: Any = "", metro_areas: Any = None) -> bool:
    """Return True when a non-empty city has no metro_areas AND is not in no_metro_cities."""
    norm = normalize_location_fields(city=city, state=state, country=country, metro_areas=metro_areas)
    if not norm["city"] or norm["metro_areas"]:
        return False
    return not is_known_non_metro_city(norm["city"], norm["state"], norm["country"])


def normalize_city(
    city: str,
    state: str,
    country: str,
    metro_areas: list[str] | None = None,
) -> tuple[str, str, str, list[str]]:
    location = normalize_location_fields(
        city=city, state=state, country=country, metro_areas=metro_areas
    )
    return location["city"], location["state"], location["country"], location["metro_areas"]


def normalize_location_raw(
    city: str,
    state: str,
    country: str,
    location_raw: str,
) -> tuple[str, str, str]:
    location = normalize_location_fields(
        city=city, state=state, country=country, location_raw=location_raw
    )
    return location["city"], location["state"], location["country"]
