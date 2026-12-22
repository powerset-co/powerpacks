"""Browse and search people across a Powerset set or local index, with unified person profile hydration."""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from packs.ingestion.schemas.people_schema import row_public_identifier
from packs.powerset.primitives.pull_runtime_keys import pull_runtime_keys as auth
from packs.shared.web.search_scope import LOCAL_INDEX

_FUNDING_STAGE_BY_INT: dict[int, str] = {
    1: "PRE_SEED",
    2: "SEED",
    3: "SERIES_A",
    4: "SERIES_B",
    5: "SERIES_C",
    6: "SERIES_D",
    7: "SERIES_E",
    8: "SERIES_F",
    9: "SERIES_G",
    10: "SERIES_H",
    11: "SERIES_I",
    50: "LATE_STAGE",
    90: "IPO",
    91: "PUBLIC",
    99: "EXITED",
}


def _get(root: Path, path: str, *, timeout: int = 30) -> Any:
    env_file = root / ".env"
    token = auth.bearer_token(env_file)
    base = auth.api_base(env_file).rstrip("/")
    req = urllib.request.Request(
        base + path,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.load(response)


def _opt_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _opt_pos_int(value: Any) -> int | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _opt_pos_float(value: Any) -> float | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _decode_stage(value: Any) -> str | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return _FUNDING_STAGE_BY_INT.get(int(value))
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        return _FUNDING_STAGE_BY_INT.get(int(text))
    upper = text.upper()
    if upper == "VENTURE_UNKNOWN":
        return None
    return text


def _epoch_to_date(value: Any) -> str | None:
    if value in (None, "") or isinstance(value, bool):
        return None
    try:
        epoch = int(value)
    except (TypeError, ValueError):
        return None
    if epoch <= 0:
        return None
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime("%Y-%m-%d")


def _parse_json_obj(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            pass
    return {}


def _parse_json_list(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
            if isinstance(parsed, list):
                return [item for item in parsed if isinstance(item, dict)]
        except ValueError:
            pass
    return []


def extract_linkedin_slug(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    return row_public_identifier({"linkedin_url": raw, "public_identifier": raw})


def _table_columns(conn: Any, table: str) -> list[str]:
    exists = conn.execute(
        "SELECT count(*) FROM information_schema.tables "
        "WHERE table_schema = 'main' AND table_name = ?",
        [table],
    ).fetchone()
    if not exists or not exists[0]:
        return []
    return [str(col[1]) for col in conn.execute(f"PRAGMA table_info({table})").fetchall()]


def _enrich_positions_from_companies(conn: Any, positions: list[dict[str, Any]]) -> None:
    """Backfill missing company logos and metadata via one read-only inline UNNEST SELECT."""
    available = set(_table_columns(conn, "local_companies"))
    if "id" not in available:
        return
    ids = sorted({str(pos["company_id"]) for pos in positions if pos.get("company_id")})
    if not ids:
        return
    want = [
        col
        for col in ("logo_url", "headcount", "funding_total", "stage", "funding_stage", "website_domain", "linkedin_url")
        if col in available
    ]
    if not want:
        return
    select_sql = ", ".join(["cast(c.id as varchar)", *(f"c.{col}" for col in want)])
    records: dict[str, dict[str, Any]] = {}
    for row in conn.execute(
        f"SELECT {select_sql} FROM local_companies c WHERE cast(c.id as varchar) IN (SELECT unnest(?))",
        [ids],
    ).fetchall():
        records[str(row[0])] = {want[idx]: row[idx + 1] for idx in range(len(want))}

    for pos in positions:
        co = records.get(str(pos.get("company_id") or ""))
        if not co:
            continue
        if not _opt_str(pos.get("company_logo_url")):
            logo = _opt_str(co.get("logo_url"))
            if logo:
                pos["company_logo_url"] = logo
        if _opt_pos_int(pos.get("company_headcount")) is None:
            headcount = _opt_pos_int(co.get("headcount"))
            if headcount is not None:
                pos["company_headcount"] = headcount
        if _opt_pos_float(pos.get("company_funding_total")) is None:
            funding = _opt_pos_float(co.get("funding_total"))
            if funding is not None:
                pos["company_funding_total"] = funding
        if not _decode_stage(pos.get("company_stage")):
            stage = _decode_stage(co.get("stage")) or _decode_stage(co.get("funding_stage"))
            if stage:
                pos["company_stage"] = stage
        if not _opt_str(pos.get("company_domain")):
            domain = _opt_str(co.get("website_domain"))
            if domain:
                pos["company_domain"] = domain
        if not _opt_str(pos.get("company_linkedin_url")):
            li_url = _opt_str(co.get("linkedin_url"))
            if li_url:
                pos["company_linkedin_url"] = li_url


def _normalize_position(raw: dict[str, Any]) -> dict[str, Any]:
    title = _opt_str(raw.get("position_title") or raw.get("title"))
    company = _opt_str(raw.get("company_name") or raw.get("company"))
    start_date = _opt_str(raw.get("start_date")) or _epoch_to_date(raw.get("start_date_epoch"))
    end_date = _opt_str(raw.get("end_date")) or _epoch_to_date(raw.get("end_date_epoch"))
    is_current = bool(raw.get("is_current"))
    return {
        "title": title,
        "position_title": title,
        "company_name": company,
        "company": company,
        "company_id": _opt_str(raw.get("company_id")),
        "company_logo_url": _opt_str(raw.get("company_logo_url") or raw.get("logo_url")),
        "company_linkedin_url": _opt_str(raw.get("company_linkedin_url")),
        "company_domain": _opt_str(raw.get("company_domain")),
        "company_headcount": _opt_pos_int(raw.get("company_headcount")),
        "company_stage": _decode_stage(raw.get("company_stage")),
        "company_funding_total": _opt_pos_float(raw.get("company_funding_total")),
        "is_current": is_current,
        "start_date": start_date,
        "end_date": None if is_current else end_date,
        "location": _opt_str(raw.get("location")),
        "description": _opt_str(raw.get("description")),
    }


def _normalize_education(raw: dict[str, Any]) -> dict[str, Any]:
    school = _opt_str(raw.get("school_name") or raw.get("school"))
    return {
        "school_name": school,
        "school": school,
        "degree": _opt_str(raw.get("degree") or raw.get("degree_normalized")),
        "field_of_study": _opt_str(raw.get("field_of_study")),
        "start_year": _opt_pos_int(raw.get("start_year")),
        "end_year": _opt_pos_int(raw.get("end_year") or raw.get("graduation_year")),
        "start_date": _opt_str(raw.get("start_date")),
        "end_date": _opt_str(raw.get("end_date")),
    }


def _fallback_positions(conn: Any, person_id: str) -> list[dict[str, Any]]:
    available = set(_table_columns(conn, "local_people_positions"))
    if not available or "person_id" not in available:
        return []
    cols = [
        col
        for col in (
            "position_title", "company_name", "company_id", "company_logo_url",
            "company_linkedin_url", "company_domain", "company_headcount",
            "company_stage", "company_funding_total", "is_current",
            "start_date", "end_date", "start_date_epoch", "end_date_epoch",
            "location", "description",
        )
        if col in available
    ]
    if not cols:
        return []
    rows = conn.execute(
        f"SELECT {', '.join(cols)} FROM local_people_positions WHERE cast(person_id as varchar) = ?",
        [person_id],
    ).fetchall()
    return [{cols[idx]: row[idx] for idx in range(len(cols))} for row in rows]


def _fallback_education(conn: Any, person_id: str) -> list[dict[str, Any]]:
    available = set(_table_columns(conn, "local_people_education"))
    if not available or "person_id" not in available:
        return []
    cols = [
        col
        for col in ("school_name", "degree", "degree_normalized", "field_of_study", "start_year", "end_year")
        if col in available
    ]
    if not cols:
        return []
    rows = conn.execute(
        f"SELECT {', '.join(cols)} FROM local_people_education WHERE cast(person_id as varchar) = ?",
        [person_id],
    ).fetchall()
    return [{cols[idx]: row[idx] for idx in range(len(cols))} for row in rows]


def local_person_detail(
    db_path: Path,
    *,
    person_id: str = "",
    public_identifier: str = "",
) -> dict[str, Any] | None:
    """Read one person's full hydrated profile from local-search.duckdb (strictly read-only)."""
    pid = person_id.strip()
    slug = extract_linkedin_slug(public_identifier)
    if not pid and not slug:
        return None
    if not db_path.is_file():
        return None

    from packs.ingestion.primitives.privacy.suppressions import load_suppression_index

    data_root = db_path.parent.parent if db_path.parent.name == "search-index" else db_path.parent
    sup_idx = load_suppression_index(data_root, kinds=("delete", "skip"))
    if sup_idx and sup_idx.match(person_id=pid, slug=slug):
        return None

    import duckdb

    with duckdb.connect(str(db_path), read_only=True) as conn:
        table = ""
        cols: list[str] = []
        for candidate in ("local_person_profiles", "local_people_profiles"):
            cols = _table_columns(conn, candidate)
            if cols:
                table = candidate
                break
        if not table:
            return None

        col_set = set(cols)
        select_cols = [
            col
            for col in (
                "person_id", "base_id", "id", "full_name", "headline", "summary",
                "city", "state", "country", "location_raw", "public_profile_url",
                "linkedin_url", "public_identifier", "profile_picture_url",
                "hydrated_context", "work_experiences", "education",
            )
            if col in col_set
        ]
        if not select_cols:
            return None

        row = None
        if pid:
            id_col = "person_id" if "person_id" in col_set else "base_id" if "base_id" in col_set else "id"
            row = conn.execute(
                f"SELECT {', '.join(select_cols)} FROM {table} WHERE cast({id_col} as varchar) = ? LIMIT 1",
                [pid],
            ).fetchone()
        if row is None and slug and "public_identifier" in col_set:
            row = conn.execute(
                f"SELECT {', '.join(select_cols)} FROM {table} WHERE lower(public_identifier) = ? LIMIT 1",
                [slug],
            ).fetchone()
        if row is None:
            return None

        profile = {select_cols[idx]: row[idx] for idx in range(len(select_cols))}
        resolved_id = str(profile.get("person_id") or profile.get("base_id") or profile.get("id") or pid)
        hc = _parse_json_obj(profile.get("hydrated_context"))

        raw_positions = _parse_json_list(hc.get("positions"))
        if not raw_positions:
            raw_positions = _fallback_positions(conn, resolved_id)
        if not raw_positions:
            raw_positions = _parse_json_list(profile.get("work_experiences"))
        positions = [_normalize_position(pos) for pos in raw_positions]
        _enrich_positions_from_companies(conn, positions)
        positions.sort(key=lambda pos: (bool(pos.get("is_current")), str(pos.get("start_date") or "")), reverse=True)

        raw_education = _parse_json_list(hc.get("education"))
        if not raw_education:
            raw_education = _fallback_education(conn, resolved_id)
        if not raw_education:
            raw_education = _parse_json_list(profile.get("education"))
        education = [_normalize_education(edu) for edu in raw_education if _opt_str(edu.get("school_name") or edu.get("school"))]

    location = _opt_str(hc.get("location") or profile.get("location_raw"))
    if not location:
        location = ", ".join(
            part for part in (_opt_str(profile.get("city")), _opt_str(profile.get("state")), _opt_str(profile.get("country")))
            if part
        ) or None
    name = _opt_str(hc.get("name") or profile.get("full_name")) or ""
    headline = _opt_str(hc.get("headline") or profile.get("headline"))
    summary = _opt_str(hc.get("summary") or profile.get("summary"))
    linkedin_url = _opt_str(
        hc.get("linkedin_url") or profile.get("public_profile_url") or profile.get("linkedin_url")
    )
    pub_id = _opt_str(profile.get("public_identifier")) or (extract_linkedin_slug(linkedin_url) if linkedin_url else None)
    if not linkedin_url and pub_id and not pub_id.startswith("synth-"):
        linkedin_url = f"https://www.linkedin.com/in/{pub_id}"
    avatar = _opt_str(profile.get("profile_picture_url") or hc.get("profile_picture_url"))

    return {
        "id": resolved_id,
        "full_name": name,
        "headline": headline,
        "location_raw": location,
        "summary": summary,
        "public_profile_url": linkedin_url,
        "public_identifier": pub_id,
        "profile_picture_url": avatar,
        "hydrated_context": {
            "person_id": resolved_id,
            "name": name,
            "headline": headline,
            "location": location,
            "summary": summary,
            "linkedin_url": linkedin_url,
            "profile_picture_url": avatar,
            "positions": positions,
            "education": education,
        },
    }


def _parse_string_list(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, (list, tuple, set)):
        return [str(item).strip() for item in raw if str(item or "").strip()]
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = None
            if isinstance(parsed, list):
                return [str(item).strip() for item in parsed if str(item or "").strip()]
        return [part.strip() for part in text.replace(";", ",").split(",") if part.strip()]
    return []


def _local_profile_emails(db_path: Path, person_id: str) -> list[str]:
    """Read normalized contact emails for one local DuckDB profile (fallback when slug is absent)."""
    if not person_id or not db_path.is_file():
        return []
    import duckdb

    emails: list[str] = []
    with duckdb.connect(str(db_path), read_only=True) as conn:
        table = ""
        cols: list[str] = []
        for candidate in ("local_person_profiles", "local_people_profiles"):
            cols = _table_columns(conn, candidate)
            if cols:
                table = candidate
                break
        if not table:
            return []
        col_set = set(cols)
        email_cols = [c for c in ("primary_email", "all_emails") if c in col_set]
        if not email_cols:
            return []
        id_col = "person_id" if "person_id" in col_set else "base_id" if "base_id" in col_set else "id"
        row = conn.execute(
            f"SELECT {', '.join(email_cols)} FROM {table} WHERE cast({id_col} as varchar) = ? LIMIT 1",
            [person_id],
        ).fetchone()
        if row is None:
            return []
        for idx, col in enumerate(email_cols):
            val = row[idx]
            if col == "primary_email":
                text = _opt_str(val)
                if text and "@" in text and text.lower() not in emails:
                    emails.append(text.lower())
            else:
                for item in _parse_string_list(val):
                    if "@" in item and item.lower() not in emails:
                        emails.append(item.lower())
    return emails


def _attach_local_context(
    root: Path,
    detail: dict[str, Any],
    *,
    person_id: str = "",
    public_identifier: str = "",
    local_db: Path | None = None,
) -> dict[str, Any]:
    """Attach this Mac's local Deep Context (timeline, relationship, facts, topics) when present."""
    from packs.ingestion.primitives.share.web.model import local_relationship_context

    slug = extract_linkedin_slug(
        detail.get("public_identifier")
        or detail.get("public_profile_url")
        or public_identifier
    )
    lookup_emails: list[str] = []
    raw_email = _opt_str(detail.get("email"))
    if raw_email and "@" in raw_email:
        lookup_emails.append(raw_email.lower())
    if not slug and local_db is not None:
        for email in _local_profile_emails(local_db, str(detail.get("id") or person_id)):
            if email not in lookup_emails:
                lookup_emails.append(email)

    local_ctx = local_relationship_context(
        root / ".powerpacks",
        parent_id=person_id,
        public_identifier=slug,
        emails=lookup_emails,
    )
    if local_ctx is not None:
        detail["local_context"] = local_ctx
    return detail


def list_people(
    root: Path,
    set_id: str,
    *,
    search: str = "",
    page: int = 0,
    page_size: int = 50,
) -> dict[str, Any]:
    """Paginated people list across all members of a Powerset set."""
    sid = set_id.strip()
    if not sid:
        raise ValueError("set_id is required")
    params: dict[str, str | int] = {
        "page": max(0, int(page)),
        "page_size": max(1, min(200, int(page_size))),
    }
    if search.strip():
        params["search"] = search.strip()
    qs = urllib.parse.urlencode(params)
    return _get(root, f"/v2/set-contacts/{urllib.parse.quote(sid)}?{qs}")


def person_detail(
    root: Path,
    person_id: str = "",
    *,
    scope: str = "",
    public_identifier: str = "",
) -> dict[str, Any]:
    """Full profile (with current + past work history) for one person from local index or Powerset API."""
    if scope.strip().lower() == "local":
        pid = person_id.strip()
        slug = extract_linkedin_slug(public_identifier)
        if not pid and not slug:
            raise ValueError("person_id or public_identifier is required")
        db_path = root / LOCAL_INDEX
        if not db_path.is_file():
            raise FileNotFoundError("No local index on this Mac")
        detail = local_person_detail(db_path, person_id=pid, public_identifier=slug)
        if detail is None:
            raise KeyError(f"No local profile for {pid or slug}")
        return _attach_local_context(root, detail, person_id=pid, public_identifier=slug, local_db=db_path)

    pid = person_id.strip()
    if not pid:
        raise ValueError("person_id is required")
    return _get(root, f"/v2/contacts/person/{urllib.parse.quote(pid)}")
