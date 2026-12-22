"""Durable local privacy & suppression ledger (.powerpacks/privacy/suppressions.sqlite).

Lives outside deep-context-v2.sqlite and is explicitly preserved by `clean-slate`, so
deleted and skipped people survive store resets, rebuilds, new channels, and slug renames.

Each suppression entry stores:
- kind: 'delete' (hard permanent suppression across ingest/collect/enrich/index/cloud)
        or 'skip' (reversible exclusion from enrich/index/cloud, visible in People's Skip tab)
- display metadata (name, headline, company, location, avatar_url) so `Show deleted people`
  works cleanly even after `clean-slate` scrubs deep-context-v2.sqlite
- every known identity key: parent_id (current + historical), candidate_id,
  linkedin_member_id, linkedin_slug (current + historical), email, phone, and cloud/local person_id
- cloud outbox status ('pending' | 'acked' | 'not_applicable') for reliable real-time cloud removal
"""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Literal

from packs.indexing.lib.identity import stable_person_id, stable_person_id_from_key
from packs.ingestion.primitives.common.contact_fields import normalize_email, normalize_phone
from packs.ingestion.schemas.people_schema import extract_public_identifier

PRIVACY_DIR_RELATIVE = Path("privacy")
SUPPRESSIONS_RELATIVE_PATH = PRIVACY_DIR_RELATIVE / "suppressions.sqlite"
SCHEMA_VERSION = 1

SuppressionKind = Literal["delete", "skip"]
CloudAction = Literal["suppress", "unsuppress"]
CloudStatus = Literal["pending", "acked", "not_applicable"]
KeyKind = Literal[
    "parent_id",
    "candidate_id",
    "linkedin_member_id",
    "linkedin_slug",
    "email",
    "phone",
    "cloud_person_id",
]
ALL_KEY_KINDS: tuple[KeyKind, ...] = (
    "parent_id",
    "candidate_id",
    "linkedin_member_id",
    "linkedin_slug",
    "email",
    "phone",
    "cloud_person_id",
)

_DDL = """
CREATE TABLE IF NOT EXISTS meta (
  key TEXT NOT NULL PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS suppressions (
  suppression_id TEXT NOT NULL PRIMARY KEY,
  kind TEXT NOT NULL CHECK (kind IN ('delete', 'skip')),
  display_label TEXT NOT NULL DEFAULT '',
  headline TEXT NOT NULL DEFAULT '',
  company TEXT NOT NULL DEFAULT '',
  location TEXT NOT NULL DEFAULT '',
  avatar_url TEXT NOT NULL DEFAULT '',
  reason TEXT NOT NULL DEFAULT '',
  active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  cloud_action TEXT NOT NULL DEFAULT 'suppress' CHECK (cloud_action IN ('suppress', 'unsuppress')),
  cloud_status TEXT NOT NULL DEFAULT 'pending' CHECK (cloud_status IN ('pending', 'acked', 'not_applicable')),
  cloud_synced_at TEXT,
  cloud_error TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS suppression_keys (
  suppression_id TEXT NOT NULL REFERENCES suppressions(suppression_id) ON DELETE CASCADE,
  key_kind TEXT NOT NULL CHECK (key_kind IN (
    'parent_id', 'candidate_id', 'linkedin_member_id', 'linkedin_slug', 'email', 'phone', 'cloud_person_id'
  )),
  key_value TEXT NOT NULL,
  PRIMARY KEY (suppression_id, key_kind, key_value)
);

CREATE INDEX IF NOT EXISTS idx_suppression_keys_lookup
  ON suppression_keys (key_kind, key_value);
CREATE INDEX IF NOT EXISTS idx_suppressions_active_kind
  ON suppressions (active, kind);
CREATE INDEX IF NOT EXISTS idx_suppressions_cloud_status
  ON suppressions (cloud_status);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def suppressions_path(data_root: Path) -> Path:
    return data_root / SUPPRESSIONS_RELATIVE_PATH


def open_suppressions(data_root: Path, *, read_only: bool = False) -> sqlite3.Connection:
    path = suppressions_path(data_root)
    if read_only:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    has_meta = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'").fetchone()
    if has_meta is None:
        conn.executescript(_DDL)
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
        conn.commit()
    return conn


def normalize_slug(value: object) -> str:
    raw = str(value or "").strip()
    if not raw or raw.startswith("synthetic:"):
        return ""
    slug = extract_public_identifier(raw)
    if not slug:
        slug = raw.strip().strip("/").lower()
        if " " in slug or "/" in slug or "@" in slug:
            return ""
    return slug.strip().lower()


def normalize_email_key(value: object) -> str:
    raw = str(value or "").strip()
    if not raw or "@" not in raw:
        return ""
    return normalize_email(raw)


def normalize_phone_key(value: object) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    norm = normalize_phone(raw)
    digits = re.sub(r"\D+", "", norm or raw)
    if not digits:
        return ""
    return f"+{digits}" if (norm or raw).startswith("+") else digits


def phone_variants(value: object) -> tuple[str, ...]:
    norm = normalize_phone_key(value)
    if not norm:
        return ()
    bare = norm.lstrip("+")
    return (norm, bare) if norm != bare else (norm,)


def normalize_member_id(value: object) -> str:
    raw = str(value or "").strip()
    if not raw or raw.startswith("synthetic:"):
        return ""
    if raw.startswith("li:"):
        raw = raw[3:]
    elif raw.startswith("candidate:linkedin:"):
        raw = raw[len("candidate:linkedin:") :]
    return raw.strip()


def _parse_str_list(raw: object) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, (list, tuple, set)):
        return [str(v).strip() for v in raw if str(v or "").strip()]
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        if text.startswith("["):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    return [str(v).strip() for v in parsed if str(v or "").strip()]
            except ValueError:
                pass
        return [part.strip() for part in text.replace(";", ",").split(",") if part.strip()]
    return []


@dataclass(frozen=True)
class PersonIdentitySnapshot:
    """All durable identifiers and display metadata captured for a suppressed person."""

    parent_id: str = ""
    display_label: str = ""
    headline: str = ""
    company: str = ""
    location: str = ""
    avatar_url: str = ""
    parent_ids: tuple[str, ...] = ()
    candidate_ids: tuple[str, ...] = ()
    linkedin_member_ids: tuple[str, ...] = ()
    linkedin_slugs: tuple[str, ...] = ()
    emails: tuple[str, ...] = ()
    phones: tuple[str, ...] = ()
    cloud_person_ids: tuple[str, ...] = ()

    def key_pairs(self) -> list[tuple[KeyKind, str]]:
        pairs: set[tuple[KeyKind, str]] = set()
        for pid in (self.parent_id, *self.parent_ids):
            val = str(pid or "").strip()
            if val:
                pairs.add(("parent_id", val))
                if val.startswith("li:"):
                    mid = normalize_member_id(val)
                    if mid:
                        pairs.add(("linkedin_member_id", mid))
                # Include deterministic local DuckDB non-LinkedIn person_id.
                pairs.add(("cloud_person_id", stable_person_id_from_key(f"id:{val}").lower()))
        for cid in self.candidate_ids:
            val = str(cid or "").strip()
            if val:
                pairs.add(("candidate_id", val))
                if val.startswith("candidate:linkedin:"):
                    mid = normalize_member_id(val)
                    if mid:
                        pairs.add(("linkedin_member_id", mid))
                elif val.startswith("candidate:email:"):
                    em = normalize_email_key(val[len("candidate:email:") :])
                    if em:
                        pairs.add(("email", em))
                elif val.startswith("candidate:phone:"):
                    for ph in phone_variants(val[len("candidate:phone:") :]):
                        pairs.add(("phone", ph))
        for mid in self.linkedin_member_ids:
            val = normalize_member_id(mid)
            if val:
                pairs.add(("linkedin_member_id", val))
                pairs.add(("parent_id", f"li:{val}"))
                pairs.add(("candidate_id", f"candidate:linkedin:{val}"))
        for slug in self.linkedin_slugs:
            val = normalize_slug(slug)
            if val:
                pairs.add(("linkedin_slug", val))
                pairs.add(("cloud_person_id", stable_person_id(public_identifier=val).lower()))
        for email in self.emails:
            val = normalize_email_key(email)
            if val:
                pairs.add(("email", val))
                pairs.add(("candidate_id", f"candidate:email:{val}"))
        for phone in self.phones:
            for ph in phone_variants(phone):
                pairs.add(("phone", ph))
        for cpid in self.cloud_person_ids:
            val = str(cpid or "").strip().lower()
            if val:
                pairs.add(("cloud_person_id", val))
        return sorted(pairs)


@dataclass(frozen=True)
class SuppressionRecord:
    suppression_id: str
    kind: SuppressionKind
    display_label: str
    headline: str
    company: str
    location: str
    avatar_url: str
    reason: str
    active: bool
    created_at: str
    updated_at: str
    cloud_action: CloudAction
    cloud_status: CloudStatus
    cloud_synced_at: str | None
    cloud_error: str
    keys: dict[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def primary_parent_id(self) -> str:
        pids = self.keys.get("parent_id", ())
        for pid in pids:
            if pid.startswith("li:"):
                return pid
        return pids[0] if pids else f"sup:{self.suppression_id}"

    @property
    def primary_slug(self) -> str:
        slugs = self.keys.get("linkedin_slug", ())
        return slugs[0] if slugs else ""

    def to_cloud_item(self) -> dict[str, Any]:
        person_ids = [v for v in self.keys.get("cloud_person_id", ()) if _is_uuid(v)]
        return {
            "person_ids": person_ids,
            "public_identifiers": list(self.keys.get("linkedin_slug", ())),
            "emails": list(self.keys.get("email", ())),
            "phones": list(self.keys.get("phone", ())),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "suppression_id": self.suppression_id,
            "kind": self.kind,
            "parent_id": self.primary_parent_id,
            "public_identifier": self.primary_slug,
            "display_label": self.display_label,
            "headline": self.headline,
            "company": self.company,
            "location": self.location,
            "avatar_url": self.avatar_url,
            "reason": self.reason,
            "active": self.active,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "cloud_action": self.cloud_action,
            "cloud_status": self.cloud_status,
            "cloud_synced_at": self.cloud_synced_at,
            "cloud_error": self.cloud_error,
            "keys": {k: list(v) for k, v in self.keys.items()},
        }


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
        return True
    except (ValueError, TypeError, AttributeError):
        return False


class SuppressionIndex:
    """Fast in-memory lookup over active suppression keys."""

    def __init__(self, key_to_suppression: dict[tuple[str, str], str]) -> None:
        self._map = key_to_suppression
        self.parent_ids: frozenset[str] = frozenset(v for k, v in key_to_suppression if k == "parent_id")
        self.candidate_ids: frozenset[str] = frozenset(v for k, v in key_to_suppression if k == "candidate_id")
        self.member_ids: frozenset[str] = frozenset(v for k, v in key_to_suppression if k == "linkedin_member_id")
        self.slugs: frozenset[str] = frozenset(v for k, v in key_to_suppression if k == "linkedin_slug")
        self.emails: frozenset[str] = frozenset(v for k, v in key_to_suppression if k == "email")
        self.phones: frozenset[str] = frozenset(v for k, v in key_to_suppression if k == "phone")
        self.person_ids: frozenset[str] = frozenset(v for k, v in key_to_suppression if k == "cloud_person_id")

    def __bool__(self) -> bool:
        return bool(self._map)

    def match(
        self,
        *,
        parent_id: str = "",
        candidate_id: str = "",
        member_id: str = "",
        slug: str = "",
        slugs: Iterable[str] = (),
        emails: Iterable[str] = (),
        phones: Iterable[str] = (),
        person_id: str = "",
    ) -> str | None:
        if not self._map:
            return None
        if parent_id:
            hit = self._map.get(("parent_id", parent_id.strip()))
            if hit:
                return hit
        if candidate_id:
            hit = self._map.get(("candidate_id", candidate_id.strip()))
            if hit:
                return hit
        if member_id:
            hit = self._map.get(("linkedin_member_id", normalize_member_id(member_id)))
            if hit:
                return hit
        if person_id:
            hit = self._map.get(("cloud_person_id", person_id.strip().lower()))
            if hit:
                return hit
        for raw_slug in (slug, *slugs):
            norm = normalize_slug(raw_slug)
            if norm:
                hit = self._map.get(("linkedin_slug", norm))
                if hit:
                    return hit
        for raw_email in emails:
            norm = normalize_email_key(raw_email)
            if norm:
                hit = self._map.get(("email", norm))
                if hit:
                    return hit
        for raw_phone in phones:
            for ph in phone_variants(raw_phone):
                hit = self._map.get(("phone", ph))
                if hit:
                    return hit
        return None


EMPTY_INDEX = SuppressionIndex({})


def load_suppression_index(
    data_root: Path,
    *,
    kinds: tuple[SuppressionKind, ...] = ("delete",),
) -> SuppressionIndex:
    path = suppressions_path(data_root)
    if not path.is_file() or not kinds:
        return EMPTY_INDEX
    marks = ",".join("?" * len(kinds))
    try:
        with closing(open_suppressions(data_root, read_only=True)) as conn:
            rows = conn.execute(
                f"SELECT k.key_kind, k.key_value, k.suppression_id "
                f"FROM suppression_keys k JOIN suppressions s USING (suppression_id) "
                f"WHERE s.active = 1 AND s.kind IN ({marks})",
                kinds,
            ).fetchall()
    except sqlite3.Error:
        return EMPTY_INDEX
    if not rows:
        return EMPTY_INDEX
    return SuppressionIndex({(str(r[0]), str(r[1])): str(r[2]) for r in rows})


def snapshot_from_store(dc_conn: sqlite3.Connection, parent_id: str) -> PersonIdentitySnapshot:
    """Capture every current & historical identifier and display label for `parent_id` in deep-context-v2.sqlite."""
    pid = str(parent_id or "").strip()
    if not pid:
        return PersonIdentitySnapshot()
    tables = {
        str(r[0])
        for r in dc_conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')").fetchall()
    }

    parent_ids: set[str] = {pid}
    candidate_ids: set[str] = set()
    member_ids: set[str] = set()
    slugs: set[str] = set()
    emails: set[str] = set()
    phones: set[str] = set()
    display_label = ""
    headline = ""
    company = ""
    location = ""
    avatar_url = ""

    if pid.startswith("li:"):
        mid = normalize_member_id(pid)
        if mid:
            member_ids.add(mid)
            candidate_ids.add(f"candidate:linkedin:{mid}")

    if "families" in tables:
        fam = dc_conn.execute(
            "SELECT name, headline, title, company, location, profile_picture_url, public_identifier, linkedin_url "
            "FROM families WHERE parent_id = ?",
            (pid,),
        ).fetchone()
        if fam is not None:
            display_label = str(fam["name"] or "").strip()
            headline = str(fam["headline"] or fam["title"] or "").strip()
            company = str(fam["company"] or "").strip()
            location = str(fam["location"] or "").strip()
            avatar_url = str(fam["profile_picture_url"] or "").strip()
            for raw_s in (fam["public_identifier"], fam["linkedin_url"]):
                s = normalize_slug(raw_s)
                if s:
                    slugs.add(s)

    if "current_parent" in tables:
        for row in dc_conn.execute("SELECT candidate_id FROM current_parent WHERE parent_id = ?", (pid,)):
            candidate_ids.add(str(row["candidate_id"]))
    if "candidate_parent" in tables:
        for row in dc_conn.execute("SELECT DISTINCT candidate_id FROM candidate_parent WHERE parent_id = ?", (pid,)):
            candidate_ids.add(str(row["candidate_id"]))
        if candidate_ids:
            marks = ",".join("?" * len(candidate_ids))
            for row in dc_conn.execute(
                f"SELECT DISTINCT parent_id FROM candidate_parent WHERE candidate_id IN ({marks})",
                tuple(sorted(candidate_ids)),
            ):
                parent_ids.add(str(row["parent_id"]))

    if "current_profile" in tables and parent_ids:
        marks = ",".join("?" * len(parent_ids))
        for row in dc_conn.execute(
            f"SELECT profile_key FROM current_profile WHERE parent_id IN ({marks}) AND profile_key IS NOT NULL",
            tuple(sorted(parent_ids)),
        ):
            s = normalize_slug(row["profile_key"])
            if s:
                slugs.add(s)

    sorted_cids = tuple(sorted(candidate_ids))
    if sorted_cids:
        marks = ",".join("?" * len(sorted_cids))
        if "candidates" in tables:
            for row in dc_conn.execute(
                f"SELECT candidate_id, display_name, import_json FROM candidates WHERE candidate_id IN ({marks})",
                sorted_cids,
            ):
                if not display_label and row["display_name"]:
                    display_label = str(row["display_name"]).strip()
                raw_json = row["import_json"]
                if raw_json:
                    try:
                        imp = json.loads(raw_json)
                    except ValueError:
                        imp = {}
                    if isinstance(imp, dict):
                        for raw_s in (imp.get("public_identifier"), imp.get("linkedin_url")):
                            s = normalize_slug(raw_s)
                            if s:
                                slugs.add(s)
                        for raw_e in [imp.get("primary_email"), *_parse_str_list(imp.get("all_emails"))]:
                            em = normalize_email_key(raw_e)
                            if em:
                                emails.add(em)
                        for raw_p in [imp.get("primary_phone"), *_parse_str_list(imp.get("all_phones"))]:
                            ph = normalize_phone_key(raw_p)
                            if ph:
                                phones.add(ph)
                        if not headline and imp.get("current_title"):
                            headline = str(imp.get("current_title") or "").strip()
                        if not company and imp.get("current_company"):
                            company = str(imp.get("current_company") or "").strip()
                        if not avatar_url and imp.get("profile_picture_url"):
                            avatar_url = str(imp.get("profile_picture_url") or "").strip()
                        if not display_label and imp.get("full_name"):
                            display_label = str(imp.get("full_name") or "").strip()
        if "candidate_identifiers" in tables:
            for row in dc_conn.execute(
                f"SELECT kind, normalized_value, display_value FROM candidate_identifiers WHERE candidate_id IN ({marks})",
                sorted_cids,
            ):
                if row["kind"] == "email":
                    for raw_e in (row["normalized_value"], row["display_value"]):
                        em = normalize_email_key(raw_e)
                        if em:
                            emails.add(em)
                elif row["kind"] == "phone":
                    for raw_p in (row["normalized_value"], row["display_value"]):
                        ph = normalize_phone_key(raw_p)
                        if ph:
                            phones.add(ph)
        if "current_linkedins" in tables:
            for row in dc_conn.execute(
                f"SELECT linkedin_url, member_id FROM current_linkedins "
                f"WHERE candidate_id IN ({marks}) AND verdict = 'confirmed'",
                sorted_cids,
            ):
                s = normalize_slug(row["linkedin_url"])
                if s:
                    slugs.add(s)
                mid = normalize_member_id(row["member_id"])
                if mid:
                    member_ids.add(mid)
        elif "candidate_linkedins" in tables:
            for row in dc_conn.execute(
                f"SELECT linkedin_url, member_id FROM candidate_linkedins "
                f"WHERE candidate_id IN ({marks}) AND verdict = 'confirmed'",
                sorted_cids,
            ):
                s = normalize_slug(row["linkedin_url"])
                if s:
                    slugs.add(s)
                mid = normalize_member_id(row["member_id"])
                if mid:
                    member_ids.add(mid)
        if "person_tags" in tables:
            row = dc_conn.execute(
                f"SELECT name FROM person_tags WHERE candidate_id IN ({marks}) AND name IS NOT NULL "
                f"ORDER BY name_updated_at DESC LIMIT 1",
                sorted_cids,
            ).fetchone()
            if row is not None and row["name"]:
                display_label = str(row["name"]).strip()
        if "facts" in tables and not (display_label and company and location):
            for row in dc_conn.execute(
                f"SELECT facts_json FROM facts WHERE candidate_id IN ({marks}) ORDER BY synthesized_at DESC",
                sorted_cids,
            ):
                try:
                    f = json.loads(row["facts_json"])
                except ValueError:
                    continue
                if not isinstance(f, dict):
                    continue
                if not display_label and f.get("canonical_name"):
                    display_label = str(f["canonical_name"]).strip()
                if not location and f.get("location"):
                    location = str(f["location"]).strip()
                if not headline and f.get("title"):
                    headline = str(f["title"]).strip()
                if not company and isinstance(f.get("employers"), list) and f["employers"]:
                    first_emp = f["employers"][0]
                    if isinstance(first_emp, dict) and first_emp.get("name"):
                        company = str(first_emp["name"]).strip()

    return PersonIdentitySnapshot(
        parent_id=pid,
        display_label=display_label or (next(iter(sorted(slugs)), "") or next(iter(sorted(emails)), "") or pid),
        headline=headline,
        company=company,
        location=location,
        avatar_url=avatar_url,
        parent_ids=tuple(sorted(parent_ids)),
        candidate_ids=sorted_cids,
        linkedin_member_ids=tuple(sorted(member_ids)),
        linkedin_slugs=tuple(sorted(slugs)),
        emails=tuple(sorted(emails)),
        phones=tuple(sorted(phones)),
    )


def _find_matching_suppression_ids(conn: sqlite3.Connection, key_pairs: list[tuple[KeyKind, str]]) -> list[str]:
    if not key_pairs:
        return []
    matched: set[str] = set()
    for kind, val in key_pairs:
        for row in conn.execute(
            "SELECT suppression_id FROM suppression_keys WHERE key_kind = ? AND key_value = ?",
            (kind, val),
        ):
            matched.add(str(row[0]))
    return sorted(matched)


def record_suppressions(
    data_root: Path,
    snapshots: Iterable[PersonIdentitySnapshot],
    *,
    kind: SuppressionKind = "delete",
    reason: str = "",
    cloud_status: CloudStatus = "pending",
) -> list[str]:
    """Upsert suppression records and union all identity keys; returns affected suppression_ids."""
    now = now_iso()
    written: list[str] = []
    with closing(open_suppressions(data_root)) as conn:
        with conn:
            for snap in snapshots:
                pairs = snap.key_pairs()
                if not pairs:
                    continue
                existing = _find_matching_suppression_ids(conn, pairs)
                if existing:
                    sup_id = existing[0]
                    row = conn.execute(
                        "SELECT kind, display_label, headline, company, location, avatar_url, reason "
                        "FROM suppressions WHERE suppression_id = ?",
                        (sup_id,),
                    ).fetchone()
                    # Never downgrade an active 'delete' to 'skip'.
                    next_kind: SuppressionKind = (
                        "delete" if (kind == "delete" or (row and row["kind"] == "delete")) else "skip"
                    )
                    conn.execute(
                        """
                        UPDATE suppressions SET
                            kind = ?,
                            display_label = CASE WHEN ? != '' THEN ? ELSE display_label END,
                            headline = CASE WHEN ? != '' THEN ? ELSE headline END,
                            company = CASE WHEN ? != '' THEN ? ELSE company END,
                            location = CASE WHEN ? != '' THEN ? ELSE location END,
                            avatar_url = CASE WHEN ? != '' THEN ? ELSE avatar_url END,
                            reason = CASE WHEN ? != '' THEN ? ELSE reason END,
                            active = 1,
                            updated_at = ?,
                            cloud_action = 'suppress',
                            cloud_status = ?,
                            cloud_error = ''
                        WHERE suppression_id = ?
                        """,
                        (
                            next_kind,
                            snap.display_label, snap.display_label,
                            snap.headline, snap.headline,
                            snap.company, snap.company,
                            snap.location, snap.location,
                            snap.avatar_url, snap.avatar_url,
                            reason, reason,
                            now,
                            cloud_status,
                            sup_id,
                        ),
                    )
                    # Merge any duplicate older suppression rows into sup_id.
                    for other_id in existing[1:]:
                        conn.execute(
                            "INSERT OR IGNORE INTO suppression_keys (suppression_id, key_kind, key_value) "
                            "SELECT ?, key_kind, key_value FROM suppression_keys WHERE suppression_id = ?",
                            (sup_id, other_id),
                        )
                        conn.execute("DELETE FROM suppressions WHERE suppression_id = ?", (other_id,))
                else:
                    sup_id = uuid.uuid4().hex
                    conn.execute(
                        """
                        INSERT INTO suppressions (
                            suppression_id, kind, display_label, headline, company, location, avatar_url,
                            reason, active, created_at, updated_at, cloud_action, cloud_status, cloud_error
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, 'suppress', ?, '')
                        """,
                        (
                            sup_id,
                            kind,
                            snap.display_label,
                            snap.headline,
                            snap.company,
                            snap.location,
                            snap.avatar_url,
                            reason,
                            now,
                            now,
                            cloud_status,
                        ),
                    )
                conn.executemany(
                    "INSERT OR IGNORE INTO suppression_keys (suppression_id, key_kind, key_value) VALUES (?, ?, ?)",
                    [(sup_id, kk, kv) for kk, kv in pairs],
                )
                written.append(sup_id)
    return written


def add_alias_keys(data_root: Path, suppression_id: str, pairs: Iterable[tuple[KeyKind, str]]) -> None:
    """Attach newly observed alias identifiers onto an existing suppression record."""
    clean = [(kk, kv) for kk, kv in pairs if kk in ALL_KEY_KINDS and kv]
    if not clean or not suppressions_path(data_root).is_file():
        return
    with closing(open_suppressions(data_root)) as conn:
        with conn:
            conn.executemany(
                "INSERT OR IGNORE INTO suppression_keys (suppression_id, key_kind, key_value) VALUES (?, ?, ?)",
                [(suppression_id, kk, kv) for kk, kv in clean],
            )
            conn.execute(
                "UPDATE suppressions SET updated_at = ?, cloud_status = 'pending' WHERE suppression_id = ? AND active = 1",
                (now_iso(), suppression_id),
            )


def _hydrate_records(conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> list[SuppressionRecord]:
    if not rows:
        return []
    ids = [str(r["suppression_id"]) for r in rows]
    marks = ",".join("?" * len(ids))
    keys_by_id: dict[str, dict[str, list[str]]] = {sid: {} for sid in ids}
    for kr in conn.execute(
        f"SELECT suppression_id, key_kind, key_value FROM suppression_keys "
        f"WHERE suppression_id IN ({marks}) ORDER BY key_kind, key_value",
        ids,
    ):
        keys_by_id[str(kr["suppression_id"])].setdefault(str(kr["key_kind"]), []).append(str(kr["key_value"]))
    out: list[SuppressionRecord] = []
    for r in rows:
        sid = str(r["suppression_id"])
        out.append(
            SuppressionRecord(
                suppression_id=sid,
                kind=r["kind"],
                display_label=str(r["display_label"] or ""),
                headline=str(r["headline"] or ""),
                company=str(r["company"] or ""),
                location=str(r["location"] or ""),
                avatar_url=str(r["avatar_url"] or ""),
                reason=str(r["reason"] or ""),
                active=bool(r["active"]),
                created_at=str(r["created_at"]),
                updated_at=str(r["updated_at"]),
                cloud_action=r["cloud_action"],
                cloud_status=r["cloud_status"],
                cloud_synced_at=r["cloud_synced_at"],
                cloud_error=str(r["cloud_error"] or ""),
                keys={k: tuple(v) for k, v in keys_by_id[sid].items()},
            )
        )
    return out


def list_suppressions(
    data_root: Path,
    *,
    kind: SuppressionKind | None = None,
    active_only: bool = True,
) -> list[SuppressionRecord]:
    if not suppressions_path(data_root).is_file():
        return []
    clauses: list[str] = []
    params: list[Any] = []
    if active_only:
        clauses.append("active = 1")
    if kind is not None:
        clauses.append("kind = ?")
        params.append(kind)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    with closing(open_suppressions(data_root, read_only=True)) as conn:
        rows = conn.execute(f"SELECT * FROM suppressions {where} ORDER BY updated_at DESC, suppression_id", params).fetchall()
        return _hydrate_records(conn, rows)


def deactivate_suppressions(
    data_root: Path,
    *,
    suppression_ids: Iterable[str] = (),
    parent_ids: Iterable[str] = (),
    snapshots: Iterable[PersonIdentitySnapshot] = (),
    allowed_kinds: tuple[SuppressionKind, ...] = ("skip",),
) -> list[SuppressionRecord]:
    """Deactivate matching suppressions (e.g. Skip -> Keep or Delete -> Restore) and queue cloud unsuppress."""
    if not suppressions_path(data_root).is_file() or not allowed_kinds:
        return []
    target_ids: set[str] = set()
    now = now_iso()
    with closing(open_suppressions(data_root)) as conn:
        for sid in suppression_ids:
            raw = str(sid or "").strip()
            if raw.startswith("sup:"):
                raw = raw[4:]
            if raw:
                target_ids.add(raw)
        key_pairs: list[tuple[KeyKind, str]] = []
        for pid in parent_ids:
            raw_pid = str(pid or "").strip()
            if raw_pid.startswith("sup:"):
                target_ids.add(raw_pid[4:])
            elif raw_pid:
                key_pairs.append(("parent_id", raw_pid))
        for snap in snapshots:
            key_pairs.extend(snap.key_pairs())
        target_ids.update(_find_matching_suppression_ids(conn, key_pairs))
        if not target_ids:
            return []
        marks_id = ",".join("?" * len(target_ids))
        marks_kind = ",".join("?" * len(allowed_kinds))
        rows = conn.execute(
            f"SELECT * FROM suppressions WHERE suppression_id IN ({marks_id}) "
            f"AND active = 1 AND kind IN ({marks_kind})",
            (*sorted(target_ids), *allowed_kinds),
        ).fetchall()
        if not rows:
            return []
        matched_ids = [str(r["suppression_id"]) for r in rows]
        with conn:
            conn.executemany(
                "UPDATE suppressions SET active = 0, updated_at = ?, cloud_action = 'unsuppress', "
                "cloud_status = 'pending', cloud_error = '' WHERE suppression_id = ?",
                [(now, sid) for sid in matched_ids],
            )
        updated_rows = conn.execute(
            f"SELECT * FROM suppressions WHERE suppression_id IN ({','.join('?' * len(matched_ids))})",
            matched_ids,
        ).fetchall()
        return _hydrate_records(conn, updated_rows)


def pending_cloud_records(data_root: Path) -> list[SuppressionRecord]:
    if not suppressions_path(data_root).is_file():
        return []
    with closing(open_suppressions(data_root, read_only=True)) as conn:
        rows = conn.execute(
            "SELECT * FROM suppressions WHERE cloud_status = 'pending' ORDER BY updated_at ASC, suppression_id"
        ).fetchall()
        return _hydrate_records(conn, rows)


def mark_cloud_status(
    data_root: Path,
    suppression_ids: Iterable[str],
    status: CloudStatus,
    *,
    error: str = "",
) -> None:
    ids = sorted({str(s) for s in suppression_ids if s})
    if not ids or not suppressions_path(data_root).is_file():
        return
    now = now_iso()
    synced_at = now if status == "acked" else None
    with closing(open_suppressions(data_root)) as conn:
        with conn:
            conn.executemany(
                "UPDATE suppressions SET cloud_status = ?, cloud_synced_at = COALESCE(?, cloud_synced_at), "
                "cloud_error = ? WHERE suppression_id = ?",
                [(status, synced_at, error[:500], sid) for sid in ids],
            )


def backfill_from_deleted_parents(dc_conn: sqlite3.Connection, data_root: Path) -> int:
    """Idempotently copy any existing deleted_parents rows into the durable suppression ledger."""
    has_deleted = dc_conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'deleted_parents'"
    ).fetchone()
    if has_deleted is None:
        return 0
    deleted = [
        str(row["parent_id"])
        for row in dc_conn.execute("SELECT parent_id FROM deleted_parents ORDER BY parent_id").fetchall()
        if row["parent_id"]
    ]
    if not deleted:
        return 0
    existing = load_suppression_index(data_root, kinds=("delete",))
    missing = [pid for pid in deleted if pid not in existing.parent_ids]
    if not missing:
        return 0
    snapshots = [snapshot_from_store(dc_conn, pid) for pid in missing]
    count = len(record_suppressions(data_root, snapshots, kind="delete", reason="backfill:deleted_parents"))
    if count:
        try:
            from packs.indexing.lib.cloud_suppress import wake_outbox_worker

            wake_outbox_worker()
        except Exception:  # noqa: BLE001
            pass
    return count
