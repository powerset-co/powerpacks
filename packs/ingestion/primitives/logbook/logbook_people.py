"""People-page families as Logbook people from the v2 store.

Each selected parent includes every non-owner candidate's email, phone, and
candidate WhatsApp JIDs; worth and share do not narrow the selection. Build and
reader use the same candidate name to derive the family's archive slug.
"""
from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Sequence
from typing import Any

from packs.ingestion.primitives.common.person import Person
from packs.ingestion.primitives.discover.messages.wacli.message_db import _strip_jid_device
from packs.ingestion.primitives.discover.messages.wacli.util import canonicalize_phone

_WHATSAPP_USER_DOMAINS = frozenset({"s.whatsapp.net", "lid", "c.us"})
_IMPORT_JID_KEYS = (
    "whatsapp_jid",
    "whatsapp_jids",
    "jid",
    "jids",
    "chat_jid",
    "primary_phone",
    "all_phones",
    "phone",
    "phones",
)


def _normalize_whatsapp_jid(raw: object) -> str:
    """Return a canonical user WhatsApp JID (``@s.whatsapp.net`` or ``@lid``) if ``raw`` is one."""
    if not isinstance(raw, str):
        return ""
    stripped = _strip_jid_device(raw)
    if "@" not in stripped or any(ch.isspace() for ch in stripped):
        return ""
    user, domain = stripped.rsplit("@", 1)
    domain = domain.lower()
    if not user or domain not in _WHATSAPP_USER_DOMAINS:
        return ""
    if domain == "c.us":
        domain = "s.whatsapp.net"
    return f"{user}@{domain}"


def _iter_import_json_values(raw_json: str | None) -> list[str]:
    if not raw_json:
        return []
    try:
        parsed = json.loads(raw_json)
    except ValueError:
        return []
    if not isinstance(parsed, dict):
        return []
    out: list[str] = []

    def _collect(value: Any) -> None:
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                try:
                    nested = json.loads(text)
                except ValueError:
                    out.append(text)
                else:
                    _collect(nested)
            elif text:
                out.append(text)
        elif isinstance(value, list):
            for item in value:
                _collect(item)

    for key in _IMPORT_JID_KEYS:
        if key in parsed:
            _collect(parsed[key])
    return out


def _parent_names(conn: sqlite3.Connection) -> dict[str, str]:
    names: dict[str, str] = {}
    has_deleted = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'deleted_parents'"
    ).fetchone()
    clause = " AND p.parent_id NOT IN (SELECT parent_id FROM deleted_parents)" if has_deleted else ""
    for row in conn.execute(
        "SELECT p.parent_id, c.display_name FROM current_parent p "
        f"JOIN candidates c USING (candidate_id) WHERE c.is_owner = 0{clause} "
        "ORDER BY p.parent_id, c.candidate_id"
    ):
        names.setdefault(row["parent_id"], row["display_name"])
    return names


def deleted_archive_slugs(conn: sqlite3.Connection) -> set[str]:
    """Archive slugs of deleted families so Logbook reads/refreshes leave deleted people out."""
    has_deleted = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'deleted_parents'"
    ).fetchone()
    if not has_deleted:
        return set()
    names: dict[str, str] = {}
    for row in conn.execute(
        "SELECT p.parent_id, c.display_name FROM current_parent p "
        "JOIN candidates c USING (candidate_id) "
        "WHERE c.is_owner = 0 AND p.parent_id IN (SELECT parent_id FROM deleted_parents) "
        "ORDER BY p.parent_id, c.candidate_id"
    ):
        names.setdefault(row["parent_id"], row["display_name"])
    return {Person(parent_id, name).slug for parent_id, name in names.items()}


def people_for_parents(conn: sqlite3.Connection, parent_ids: Sequence[str]) -> list[Person]:
    """One person per parent in selection order; unknown parent ids raise LookupError."""
    names = _parent_names(conn)
    parent_ids = list(dict.fromkeys(parent_ids))
    unknown = [parent_id for parent_id in parent_ids if parent_id not in names]
    if unknown:
        raise LookupError(f"Not in your network: {', '.join(unknown)}")
    people = []
    for parent_id in parent_ids:
        candidates = conn.execute(
            "SELECT c.candidate_id, c.import_json FROM current_parent p "
            "JOIN candidates c USING (candidate_id) "
            "WHERE p.parent_id = ? AND c.is_owner = 0 ORDER BY c.candidate_id",
            (parent_id,),
        ).fetchall()
        identifiers = conn.execute(
            "SELECT DISTINCT i.candidate_id, i.kind, i.normalized_value, i.display_value "
            "FROM current_parent p "
            "JOIN candidates c USING (candidate_id) JOIN candidate_identifiers i USING (candidate_id) "
            "WHERE p.parent_id = ? AND c.is_owner = 0 "
            "ORDER BY i.kind, i.normalized_value, i.display_value",
            (parent_id,),
        ).fetchall()
        source_rows = conn.execute(
            "SELECT DISTINCT s.candidate_id, s.source FROM current_parent p JOIN candidates c USING (candidate_id) "
            "JOIN candidate_sources s USING (candidate_id) WHERE p.parent_id = ? AND c.is_owner = 0 "
            "ORDER BY s.source, s.candidate_id",
            (parent_id,),
        ).fetchall()
        whatsapp_candidates = {row["candidate_id"] for row in source_rows if row["source"] == "whatsapp"}
        emails: list[str] = []
        phones: list[str] = []
        whatsapp_jids: list[str] = []

        for row in identifiers:
            cid = row["candidate_id"]
            kind = row["kind"]
            norm = row["normalized_value"]
            disp = row["display_value"]
            norm_jid = _normalize_whatsapp_jid(norm)
            disp_jid = _normalize_whatsapp_jid(disp)
            for jid in (norm_jid, disp_jid):
                if jid and jid not in whatsapp_jids:
                    whatsapp_jids.append(jid)
            if kind == "email":
                if norm and not norm_jid and norm not in emails:
                    emails.append(norm)
            elif kind == "phone":
                phone = canonicalize_phone(norm_jid or _strip_jid_device(norm)) or canonicalize_phone(
                    disp_jid or _strip_jid_device(disp)
                )
                if phone:
                    if phone not in phones:
                        phones.append(phone)
                elif cid in whatsapp_candidates:
                    for raw in (norm, disp):
                        if not raw or "@" in raw:
                            continue
                        digits = re.sub(r"\D", "", raw)
                        if digits:
                            lid = f"{digits}@lid"
                            if lid not in whatsapp_jids:
                                whatsapp_jids.append(lid)

        for row in candidates:
            cid = str(row["candidate_id"] or "")
            if cid.startswith("candidate:"):
                parts = cid.split(":", 2)
                if len(parts) == 3:
                    jid = _normalize_whatsapp_jid(parts[2])
                    if jid and jid not in whatsapp_jids:
                        whatsapp_jids.append(jid)
            for value in _iter_import_json_values(row["import_json"]):
                jid = _normalize_whatsapp_jid(value)
                if jid and jid not in whatsapp_jids:
                    whatsapp_jids.append(jid)

        people.append(Person(
            parent_id,
            names[parent_id],
            emails=emails,
            phones=phones,
            source_channels=list(dict.fromkeys(row["source"] for row in source_rows)),
            whatsapp_jids=whatsapp_jids,
        ))
    return people


def parent_slugs(conn: sqlite3.Connection) -> dict[str, str]:
    """Map each family's archive slug to its parent id."""
    return {Person(parent_id, name).slug: parent_id for parent_id, name in _parent_names(conn).items()}
