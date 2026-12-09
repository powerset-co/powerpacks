"""Pure-Python company search helpers shared by Powerpacks local search and cloud search.

Stdlib-only: no database drivers, SQL, cloud stores, or tenant/ACL logic.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

# Seniority sort priority (lower = more senior)
SENIORITY_ORDER: Dict[str, int] = {
    "founder": 1,
    "c_suite": 2,
    "c-suite": 2,
    "vp": 3,
    "vice-president": 3,
    "partner": 3,
    "owner": 3,
    "director": 4,
    "senior": 5,
    "manager": 6,
}

_DAYS_PER_YEAR = Decimal("365.25")
_TENTH = Decimal("0.1")


def escape_like(value: str) -> str:
    """Escape SQL LIKE metacharacters (\\, %, _) for use with ESCAPE '\\'."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def normalize_domain_query(query: str) -> str:
    """Normalize a user query or URL/domain string into a lowercase bare domain."""
    s = (query or "").strip().lower()
    for prefix in ("https://", "http://"):
        if s.startswith(prefix):
            s = s[len(prefix):]
            break
    if s.startswith("www."):
        s = s[4:]
    if "/" in s:
        s = s.split("/", 1)[0]
    return s.strip()


def normalize_text(value: Optional[str]) -> str:
    """Collapse whitespace and lowercase for tolerant deterministic sorting."""
    if not value:
        return ""
    return " ".join(str(value).lower().split())


def company_match_tier(
    company_name: Optional[str],
    website_domain: Optional[str],
    query_lower: str,
    domain_query: str,
) -> int:
    """Rank lexical match quality (lower is better):
      0: exact company_name or exact website_domain / root domain label
      1: prefix match on company_name or single-token prefix on website_domain
      2: word-boundary match inside company_name
      3: substring / alias match
    """
    name_lower = (company_name or "").strip().lower()
    domain_lower = normalize_domain_query(website_domain or "")

    if (query_lower and name_lower == query_lower) or (
        domain_query
        and domain_lower
        and (domain_lower == domain_query or domain_lower.split(".")[0] == domain_query)
    ):
        return 0

    if (query_lower and name_lower.startswith(query_lower)) or (
        domain_query
        and domain_lower
        and " " not in domain_query
        and domain_lower.startswith(domain_query)
    ):
        return 1

    if query_lower and name_lower and re.search(r"(?:^|\W)" + re.escape(query_lower), name_lower):
        return 2

    return 3


def sort_company_name_candidates(
    candidates: List[Dict[str, Any]],
    *,
    query_lower: str,
    domain_query: str,
    eff_sort: str,
    eff_dir: str,
) -> List[Dict[str, Any]]:
    """Deterministically sort name-search candidates keeping lexical match tier ascending."""
    is_desc = eff_dir == "desc"
    keyed = []
    for row in candidates:
        cid = str(row["id"])
        raw_hc = row.get("headcount")
        hc = float(raw_hc) if raw_hc is not None and raw_hc > 0 else 0.0
        name_lower = (row.get("name") or "").strip().lower()
        tier = company_match_tier(row.get("name"), row.get("website_domain"), query_lower, domain_query)
        cnt = int(row.get("people_count") or 0)
        keyed.append((row, tier, cnt, hc, name_lower, cid))

    if eff_sort == "people":
        keyed.sort(key=lambda x: (x[1], -x[2] if is_desc else x[2], -x[3], x[4] == "", x[4], x[5]))
    elif eff_sort == "headcount":
        keyed.sort(key=lambda x: (x[1], x[3] <= 0, -x[3] if is_desc else x[3], -x[2], x[4] == "", x[4], x[5]))
    else:  # name: multi-pass stable sort keeps tier ascending & empty names last
        keyed.sort(key=lambda x: (-x[2], -x[3], x[5]))
        keyed.sort(key=lambda x: x[4], reverse=is_desc)
        keyed.sort(key=lambda x: (x[1], x[4] == ""))

    return [x[0] for x in keyed]


def _round_tenure_tenths(raw: Decimal) -> Optional[float]:
    """Exact decimal ROUND_HALF_UP to 1 decimal place (matches Postgres ROUND(numeric, 1))."""
    rounded = float(raw.quantize(_TENTH, rounding=ROUND_HALF_UP))
    return rounded if rounded else None


def _raw_position_tenure_decimal(
    start_date: Optional[date],
    end_date: Optional[date],
    is_current: bool,
    stored_tenure: Optional[float] = None,
    *,
    as_of_date: Optional[date] = None,
) -> Optional[Decimal]:
    """Raw (unrounded) positive tenure in years as exact Decimal."""
    if start_date is None:
        if stored_tenure is not None and stored_tenure > 0:
            return Decimal(str(stored_tenure))
        return None

    eff_end = (as_of_date or datetime.now(timezone.utc).date()) if is_current else end_date
    if eff_end is None or eff_end < start_date:
        return None

    days = (eff_end - start_date).days
    if days <= 0:
        return None
    return Decimal(days) / _DAYS_PER_YEAR


def compute_position_tenure_years(
    start_date: Optional[date],
    end_date: Optional[date],
    is_current: bool,
    stored_tenure: Optional[float] = None,
    *,
    as_of_date: Optional[date] = None,
) -> Optional[float]:
    """Canonical tenure calculation shared across local and cloud company views.

    - Uses UTC calendar today (`datetime.now(timezone.utc).date()`) when `as_of_date` is omitted.
    - If `start_date` is missing, falls back to positive `stored_tenure` rounded to 1 decimal (ROUND_HALF_UP).
    - If `is_current` is True, uses `as_of_date` as effective end date (never stale).
    - If `is_current` is False and `end_date` is missing/invalid, returns None (NOT ongoing).
    - Negative tenure returns None (NOT 0).
    - Zero rounded tenure (0.0) returns None.
    """
    raw = _raw_position_tenure_decimal(
        start_date,
        end_date,
        is_current,
        stored_tenure,
        as_of_date=as_of_date,
    )
    if raw is None:
        return None
    return _round_tenure_tenths(raw)


def people_sort_key(
    person: Dict[str, Any],
    *,
    people_sort: str = "current",
    people_dir: str = "desc",
) -> tuple:
    """Deterministic sort key for collapsed company-people rows."""
    normalized_sort = "current" if people_sort == "status" else people_sort
    norm_name = normalize_text(person.get("name"))
    pid = person.get("id") or ""
    if normalized_sort == "name":
        return (norm_name, pid)
    if normalized_sort == "tenure":
        return (person.get("tenure_years") or 0, norm_name, pid)

    current_first = people_dir != "asc"
    band = (person.get("seniority_band") or "").lower()
    return (
        0 if bool(person.get("is_current")) == current_first else 1,
        SENIORITY_ORDER.get(band, 7),
        -(person.get("tenure_years") or 0),
        norm_name,
        pid,
    )


def _date_to_str(d: Optional[date]) -> Optional[str]:
    return d.isoformat() if isinstance(d, date) else None


def collapse_company_people_positions(
    position_rows: Sequence[Dict[str, Any]],
    *,
    people_limit: int,
    people_offset: int = 0,
    people_sort: str = "current",
    people_dir: str = "desc",
    include_descriptions: bool = True,
    as_of_date: Optional[date] = None,
) -> Tuple[Dict[str, List[Dict[str, Any]]], Dict[str, int]]:
    """Collapse position rows into one deterministically sorted & paginated entry per person per company."""
    groups: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for row in position_rows:
        pid = str(row["person_id"])
        cid = str(row["company_id"])
        groups[(pid, cid)].append(row)

    people_counts: Dict[str, int] = defaultdict(int)
    company_to_people: Dict[str, List[Dict[str, Any]]] = defaultdict(list)

    for (pid, cid), positions in groups.items():
        people_counts[cid] += 1

        # Primary position: current roles first, then most recent start_date, then lowest ordinal.
        positions.sort(
            key=lambda p: (
                0 if bool(p.get("is_current")) else 1,
                -(p["start_date"].toordinal()) if isinstance(p.get("start_date"), date) else 1,
                int(p.get("ordinal") or 0),
            )
        )
        primary = positions[0]

        total_tenure = Decimal("0")
        all_positions: List[Dict[str, Any]] = []
        person_op_ids: set[str] = set()

        for pos in positions:
            raw_yrs = _raw_position_tenure_decimal(
                pos.get("start_date"),
                pos.get("end_date"),
                bool(pos.get("is_current")),
                pos.get("tenure_years_stored"),
                as_of_date=as_of_date,
            )
            yrs = _round_tenure_tenths(raw_yrs) if raw_yrs is not None else None
            if raw_yrs is not None:
                total_tenure += raw_yrs
            for oid in pos.get("operator_ids") or ():
                if oid:
                    person_op_ids.add(str(oid))
            all_positions.append(
                {
                    "position_title": pos.get("position_title"),
                    "seniority_band": pos.get("seniority_band"),
                    "is_current": bool(pos.get("is_current")),
                    "start_date": _date_to_str(pos.get("start_date")),
                    "end_date": _date_to_str(pos.get("end_date")),
                    "years": yrs,
                    "position_description": pos.get("description") if include_descriptions else None,
                }
            )

        rounded_total = _round_tenure_tenths(total_tenure) if total_tenure > 0 else None
        primary_desc = primary.get("description") if include_descriptions else None
        sql_rn = primary.get("_sql_rn")

        company_to_people[cid].append(
            {
                "id": pid,
                "name": primary.get("full_name"),
                "headline": primary.get("headline"),
                "public_identifier": primary.get("public_identifier"),
                "position_title": primary.get("position_title"),
                "seniority_band": primary.get("seniority_band"),
                "is_current": bool(primary.get("is_current")),
                "start_date": _date_to_str(primary.get("start_date")),
                "end_date": _date_to_str(primary.get("end_date")),
                "tenure_years": rounded_total,
                "positions_count": len(positions),
                "all_positions": all_positions,
                "position_description": primary_desc,
                "_operator_ids": person_op_ids,
                "_sql_rn": sql_rn,
            }
        )

    normalized_sort = "current" if people_sort == "status" else people_sort
    reverse = people_dir == "desc"

    for cid in company_to_people:
        if all(p.get("_sql_rn") is not None for p in company_to_people[cid]):
            company_to_people[cid].sort(key=lambda p: int(p["_sql_rn"]))
        else:
            company_to_people[cid].sort(
                key=lambda p: people_sort_key(p, people_sort=normalized_sort, people_dir=people_dir),
                reverse=reverse if normalized_sort in ("name", "tenure") else False,
            )
        for p in company_to_people[cid]:
            p.pop("_sql_rn", None)
        company_to_people[cid] = company_to_people[cid][people_offset:people_offset + people_limit]

    return dict(company_to_people), dict(people_counts)
