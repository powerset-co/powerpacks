#!/usr/bin/env python3
"""Extract WhatsApp contact metadata through the openclaw/wacli client.

Flow: install -> authenticate -> sync -> deepen recent shallow history
-> read local SQLite metadata -> CSV/JSONL and manifest.
The export subcommand reads an existing store without syncing. SQLite queries
never select message body columns. Status and re-link commands live in
whatsapp_wacli.py.

CLI output defaults to wacli.contacts.*; the discovery channel explicitly uses
whatsapp.contacts.*. Name fallbacks require an explicit --name-fallback-csv.
Conflicting saved names leave the contact unnamed; the manifest retains the
phone and original names for review.

Changelog:
  2026-09-23 (typed rows): the `contacts` and `messages` SQLite rows are parsed
    into the frozen `ContactRow`/`MessageStats` at the read, so `phone_for_jid`,
    `name_for_jid`, `names_by_phone`, and the export loop use accessors instead of
    `.get(...)` chains over raw row dicts. `best_contact_name` became
    `ContactRow.best_name`. Exported rows and manifest values unchanged.
  2026-12-07 (left groups): a group the owner left is skipped in the participants
    cache too, not only in the live participants, so it adds no members or counts.
  2026-12-07 (group counts): `credit_group_messages` adds each member's own messages
    in kept groups to their count. Group-only members had a blank count, so the
    import's 1-message floor dropped them however much they wrote. Group-only
    members are credited only at GROUP_ONLY_MIN_MESSAGES or more.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Repo-root bootstrap so `packs.*` imports work in module AND script mode
# (script-mode never imports the package __init__, so this must be in-file).
_REPO_ROOT = Path(__file__).resolve().parents[5]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from packs.ingestion.primitives.common.jsonio import (  # noqa: E402
    emit,
    now_iso,
    write_json,
    write_jsonl as write_jsonl_rows,
)
from packs.ingestion.primitives.discover.common import write_csv_rows  # noqa: E402
from packs.ingestion.primitives.common.names import source_names_can_match  # noqa: E402
from packs.ingestion.primitives.imports.messages.util import GROUP_ONLY_MIN_MESSAGES  # noqa: E402
from packs.ingestion.schemas.message_contacts import CSV_HEADERS, GROUP_SEPARATOR  # noqa: E402
from packs.shared.csv_io import CsvIO  # noqa: E402
from packs.ingestion.primitives.discover.messages.wacli import (  # noqa: E402
    auth,
    binary,
    depth,
    depth_db,
    pairing,
    runtime,
    store_db,
    sync,
)
from packs.ingestion.primitives.discover.messages.wacli.auth import (  # noqa: E402
    DEFAULT_AUTH_TIMEOUT,
    DEFAULT_IDLE_EXIT,
)
from packs.ingestion.primitives.discover.messages.wacli.paths import (  # noqa: E402
    DEFAULT_OUT_DIR,
    DEFAULT_STORE,
)
from packs.ingestion.primitives.discover.messages.wacli.payloads import DoctorResult  # noqa: E402
from packs.ingestion.primitives.discover.messages.wacli.runtime import PrimitiveBlocked  # noqa: E402
from packs.ingestion.primitives.discover.messages.wacli.sync import (  # noqa: E402
    DEFAULT_MAX_MESSAGES,
    DEFAULT_SYNC_TIMEOUT,
)
from packs.ingestion.primitives.discover.messages.wacli.util import (  # noqa: E402
    canonicalize_phone,
    clean_name,
    jid_to_phone,
)


DEFAULT_MAX_GROUP_PARTICIPANTS = int(os.environ.get("POWERPACKS_WACLI_MAX_GROUP_PARTICIPANTS", "30"))
DEFAULT_OUTPUT_CSV = DEFAULT_OUT_DIR / "wacli.contacts.csv"
DEFAULT_OUTPUT_JSONL = DEFAULT_OUT_DIR / "wacli.contacts.jsonl"
DEFAULT_MANIFEST = DEFAULT_OUTPUT_CSV.with_suffix(DEFAULT_OUTPUT_CSV.suffix + ".manifest.json")
DEFAULT_PROGRESS_JSONL = DEFAULT_MANIFEST.with_suffix(DEFAULT_MANIFEST.suffix + ".progress.jsonl")


@dataclass
class Contact:
    phone: str
    name: str = ""
    source: str = "whatsapp"
    is_in_group_chats: bool = False
    group_names: set[str] = field(default_factory=set)
    message_count: int | None = None
    last_message: str | None = None


@dataclass(frozen=True)
class ContactRow:
    """One `contacts` table row, parsed once at the read.

    These rows are inside wacli's own SQLite store, so the columns are what wacli
    happens to have written; the parsing (and its tolerances) lives here rather
    than in the three callers that only ever want a phone or the best name."""

    phone: str = ""
    push_name: str = ""
    full_name: str = ""
    first_name: str = ""
    business_name: str = ""
    system_name: str = ""

    def names(self) -> tuple[str, ...]:
        return tuple(name for candidate in (
            self.full_name, self.system_name, self.push_name, self.business_name, self.first_name,
        ) if (name := clean_name(candidate)))

    def best_name(self) -> str:
        """wacli's saved name for this contact, best column first."""
        names = self.names()
        return names[0] if names else ""


@dataclass(frozen=True)
class MessageStats:
    """One chat's aggregate over the `messages` table — count and last timestamp.
    Body/column-carrying rows never reach here; `load_message_stats` selects
    aggregates only."""

    message_count: int
    last_message: str | None


def epoch_to_iso(value: Any) -> str | None:
    return store_db.whatsapp_epoch_to_iso(value)


def serialize_groups(groups: set[str]) -> str:
    cleaned = sorted({clean_name(group) for group in groups if clean_name(group)}, key=str.casefold)
    return GROUP_SEPARATOR.join(cleaned)


def add_contact(contacts: dict[str, Contact], incoming: Contact) -> None:
    phone = canonicalize_phone(incoming.phone)
    if not phone:
        return
    existing = contacts.get(phone)
    if not existing:
        incoming.phone = phone
        contacts[phone] = incoming
        return
    if not existing.name and incoming.name:
        existing.name = incoming.name
    existing.is_in_group_chats = existing.is_in_group_chats or incoming.is_in_group_chats
    existing.group_names.update(incoming.group_names)
    if incoming.message_count is not None:
        existing.message_count = incoming.message_count
    if incoming.last_message and (not existing.last_message or incoming.last_message > existing.last_message):
        existing.last_message = incoming.last_message


def credit_group_messages(
    contacts: dict[str, Contact],
    sender_stats: list[dict[str, Any]],
    *,
    kept_group_jids: set[str],
    phone_of: Any,
) -> None:
    """Add each group member's own messages in kept groups to their count.

    Without this a member seen only in groups had no count, and the import floor
    dropped them at "fewer than 1 message" however much they wrote. A member with
    no direct chat is credited only at GROUP_ONLY_MIN_MESSAGES or more, so the
    import's group-only noise floor still holds (a WhatsApp count reads as
    relationship evidence there)."""
    group_counts: dict[str, tuple[int, str | None]] = {}
    for row in sender_stats:
        if row["group_jid"] not in kept_group_jids:
            continue
        phone = canonicalize_phone(phone_of(row["sender_jid"]))
        if not phone or phone not in contacts:
            continue
        count, last = group_counts.get(phone, (0, None))
        latest = max(filter(None, (last, row["last_message"])), default=None)
        group_counts[phone] = (count + row["message_count"], latest)
    for phone, (count, last) in group_counts.items():
        contact = contacts[phone]
        if contact.message_count is None and count < GROUP_ONLY_MIN_MESSAGES:
            continue
        contact.message_count = (contact.message_count or 0) + count
        if last and (not contact.last_message or last > contact.last_message):
            contact.last_message = last


def load_lid_map(store: Path) -> dict[str, str]:
    return store_db.load_lid_map(store)


def phone_for_jid(jid: str, contacts_by_jid: dict[str, ContactRow], lid_map: dict[str, str]) -> str:
    contact = contacts_by_jid.get(jid)
    mapped_jid = lid_map.get(jid) or ""
    mapped_contact = contacts_by_jid.get(mapped_jid)
    return (
        canonicalize_phone(contact.phone if contact else "")
        or canonicalize_phone(mapped_contact.phone if mapped_contact else "")
        or jid_to_phone(mapped_jid)
        or jid_to_phone(jid)
        or ""
    )


def name_for_jid(jid: str, contacts_by_jid: dict[str, ContactRow], lid_map: dict[str, str]) -> str:
    contact = contacts_by_jid.get(jid)
    mapped_contact = contacts_by_jid.get(lid_map.get(jid) or "")
    return (contact.best_name() if contact else "") or (mapped_contact.best_name() if mapped_contact else "")


def names_by_phone(contacts_by_jid: dict[str, ContactRow], lid_map: dict[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for jid, contact in contacts_by_jid.items():
        phone = phone_for_jid(jid, contacts_by_jid, lid_map)
        name = contact.best_name()
        if phone and name and phone not in out:
            out[phone] = name
    return out


def load_name_fallbacks(path: Path | None) -> dict[str, str]:
    if path is None or not path.exists():
        return {}
    out: dict[str, str] = {}
    with path.open(newline="", encoding="utf-8") as handle:
        for row in CsvIO.dict_reader(handle):
            phone = canonicalize_phone(row.get("phone"))
            name = clean_name(
                row.get("name")
                or row.get("display_name")
                or row.get("full_name")
                or row.get("contact_name")
            )
            if phone and name and phone not in out:
                out[phone] = name
    return out


@dataclass(frozen=True)
class CachedParticipant:
    """One usable member of a cached group: a canonical phone plus wacli's saved
    name for them (which may be empty — the export falls back to the contact
    store)."""

    phone: str
    name: str


@dataclass(frozen=True)
class CachedGroup:
    """One well-formed group in the participants cache.

    `row_count` is the RAW number of entries the cache holds for this group,
    including the malformed and phone-less ones `participants()` drops — the
    `group_participant_cache_rows` diagnostic measures cache size, not usable
    rows, and the two are not the same number.

    Members are canonicalized ON DEMAND, not at the read: a group over
    `--max-group-participants` is skipped whole, and that is exactly where a
    large cache keeps most of its rows. Normalizing them first would be work
    thrown away, over the entries most likely to be malformed."""

    jid: str
    name: str
    participant_count: int
    row_count: int
    raw_participants: tuple[Any, ...] = ()

    def participants(self) -> tuple[CachedParticipant, ...]:
        """The usable members: entries that are objects with a canonical phone."""
        usable: list[CachedParticipant] = []
        for participant in self.raw_participants:
            if not isinstance(participant, dict):
                continue
            phone = canonicalize_phone(participant.get("phone"))
            if not phone:
                continue
            usable.append(CachedParticipant(phone=phone, name=clean_name(participant.get("name"))))
        return tuple(usable)


@dataclass(frozen=True)
class GroupParticipantCache:
    """`wacli.group-participants.json`, parsed once at the read.

    This file is written by a previous run and is arbitrary JSON on disk, so
    every level of it is untrusted: the payload, the `groups` map, each group,
    each participant. Validating it here means the export loop below reads typed
    fields instead of re-guarding `isinstance(..., dict)` at four nesting levels
    while it is also doing the actual work. The one deliberate exception is a
    group's member list: it is validated by `CachedGroup.participants()` when
    the group is actually kept (see that method).

    `jids` holds EVERY key, including the ones too malformed to become a
    `CachedGroup`. That is deliberate and load-bearing: a cached jid suppresses
    the live `group_participants` rows for that group, and a malformed cache
    entry has always suppressed them too."""

    jids: tuple[str, ...] = ()
    groups: tuple[CachedGroup, ...] = ()

    @property
    def rows(self) -> int:
        """Total cached participant entries across the well-formed groups."""
        return sum(group.row_count for group in self.groups)


def read_group_participants_cache(store: Path) -> GroupParticipantCache:
    """Parse the group-participants sidecar; an absent, unreadable, or
    wrong-shaped file is an empty cache, never an error."""
    path = sync.group_participants_cache_path(store)
    if not path.exists():
        return GroupParticipantCache()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return GroupParticipantCache()
    if not isinstance(payload, dict) or not isinstance(payload.get("groups"), dict):
        return GroupParticipantCache()
    raw_groups: dict[str, Any] = payload["groups"]
    groups: list[CachedGroup] = []
    for jid, group in raw_groups.items():
        if not isinstance(group, dict):
            continue
        raw_participants = tuple(group.get("participants") or [])
        groups.append(CachedGroup(
            jid=str(jid),
            name=clean_name(group.get("name")),
            participant_count=int(group.get("participant_count") or len(raw_participants)),
            row_count=len(raw_participants),
            raw_participants=raw_participants,
        ))
    return GroupParticipantCache(jids=tuple(str(jid) for jid in raw_groups), groups=tuple(groups))


def load_contacts_by_jid(conn: sqlite3.Connection) -> dict[str, ContactRow]:
    """The `contacts` table keyed by jid, each row parsed into a `ContactRow`.

    `store_db` owns the read: wacli's schema is whatever wacli wrote, so the
    tolerance for absent columns lives there and this only types the rows.
    """
    return {
        jid: ContactRow(
            phone=str(row.get("phone") or ""),
            push_name=str(row.get("push_name") or ""),
            full_name=str(row.get("full_name") or ""),
            first_name=str(row.get("first_name") or ""),
            business_name=str(row.get("business_name") or ""),
            system_name=str(row.get("system_name") or ""),
        )
        for jid, row in store_db.contacts_by_jid(conn).items()
    }


def load_message_stats(conn: sqlite3.Connection) -> dict[str, MessageStats]:
    """One chat's aggregate over the `messages` table, typed at the read."""
    return {
        jid: MessageStats(
            message_count=int(row.get("message_count") or 0),
            last_message=row.get("last_message") or None,
        )
        for jid, row in store_db.message_stats(conn).items()
    }


def group_participant_counts(conn: Any) -> dict[str, int]:
    return store_db.group_participant_counts(conn)


def export_contacts_from_store(
    store: Path,
    *,
    include_left_groups: bool = False,
    max_group_participants: int = DEFAULT_MAX_GROUP_PARTICIPANTS,
    # No default name source: wacli's own contact store is the name authority, and
    # the merged contacts.csv this stage FEEDS used to be the default (the graph's
    # WhatsApp cycle). A caller with a name source passes it explicitly.
    name_fallback_csv: Path | None = None,
) -> tuple[dict[str, Contact], dict[str, Any]]:
    conn = store_db.open_wacli_db(store)
    try:
        contacts_by_jid = load_contacts_by_jid(conn)
        lid_map = load_lid_map(store)
        source_names: dict[str, list[str]] = {}
        for jid, contact in contacts_by_jid.items():
            phone = phone_for_jid(jid, contacts_by_jid, lid_map)
            if phone:
                source_names.setdefault(phone, []).extend(contact.names())
        contact_names_by_phone = names_by_phone(contacts_by_jid, lid_map)
        name_fallbacks_by_phone = load_name_fallbacks(name_fallback_csv)
        for phone, name in name_fallbacks_by_phone.items():
            contact_names_by_phone.setdefault(phone, name)
            source_names.setdefault(phone, []).append(name)
        message_stats = load_message_stats(conn)
        participant_counts = group_participant_counts(conn)
        participant_cache = read_group_participants_cache(store)
        cached_group_jids = set(participant_cache.jids)
        contacts: dict[str, Contact] = {}
        group_names: dict[str, str] = {}
        active_group_jids: set[str] = set()
        skipped_large_group_jids: set[str] = set()
        diagnostics: dict[str, Any] = {
            "direct_chats": 0,
            "group_chats": 0,
            "groups_seen": 0,
            "left_groups_skipped": 0,
            "group_participants": 0,
            "group_participants_skipped_large": 0,
            "group_participants_skipped_large_members": 0,
            "group_participant_cache_groups": len(cached_group_jids),
            "group_participant_cache_rows": participant_cache.rows,
            "message_stats_chats": len(message_stats),
            "lid_map_rows": len(lid_map),
            "name_fallback_rows": len(name_fallbacks_by_phone),
            "queries_read_message_body_columns": False,
        }

        group_rows = store_db.group_rows(conn)
        left_group_jids = set() if include_left_groups else {
            str(row["jid"] or "") for row in group_rows if row["left_at"]}
        for group in participant_cache.groups:
            if group.jid in left_group_jids:
                continue
            if max_group_participants > 0 and group.participant_count > max_group_participants:
                skipped_large_group_jids.add(group.jid)
                diagnostics["group_participants_skipped_large"] += 1
                diagnostics["group_participants_skipped_large_members"] += group.participant_count
                continue
            group_name = group.name or group.jid
            group_names[group.jid] = group_name
            active_group_jids.add(group.jid)
            for participant in group.participants():
                diagnostics["group_participants"] += 1
                if participant.name:
                    source_names.setdefault(participant.phone, []).append(participant.name)
                add_contact(contacts, Contact(
                    phone=participant.phone,
                    name=participant.name or contact_names_by_phone.get(participant.phone, ""),
                    is_in_group_chats=True,
                    group_names={group_name},
                ))

        for row in group_rows:
            jid = str(row["jid"] or "")
            if not jid:
                continue
            diagnostics["groups_seen"] += 1
            group_names[jid] = clean_name(row["name"]) or jid
            left_at = row["left_at"]
            if left_at and not include_left_groups:
                diagnostics["left_groups_skipped"] += 1
                continue
            active_group_jids.add(jid)

        for row in store_db.chat_rows(conn):
            jid = str(row["jid"] or "")
            kind = str(row["kind"] or "unknown")
            name = clean_name(row["name"])
            if kind == "group" or "@g.us" in jid:
                diagnostics["group_chats"] += 1
                group_names.setdefault(jid, name or jid)
                if include_left_groups or jid in active_group_jids:
                    active_group_jids.add(jid)
                continue

            phone = phone_for_jid(jid, contacts_by_jid, lid_map)
            if not phone:
                continue
            diagnostics["direct_chats"] += 1
            if name:
                source_names.setdefault(phone, []).append(name)
            contact_row = contacts_by_jid.get(jid)
            stats = message_stats.get(jid)
            last_message = (stats.last_message if stats else None) or epoch_to_iso(row["last_message_ts"])
            add_contact(contacts, Contact(
                phone=phone,
                name=name or (contact_row.best_name() if contact_row else "") or contact_names_by_phone.get(phone, ""),
                message_count=stats.message_count if stats else None,
                last_message=last_message,
            ))

        for row in store_db.group_participant_rows(conn):
            group_jid = str(row["group_jid"] or "")
            if group_jid in cached_group_jids:
                continue
            if group_jid not in active_group_jids:
                continue
            participant_count = participant_counts.get(group_jid, 0)
            if max_group_participants > 0 and participant_count > max_group_participants:
                if group_jid not in skipped_large_group_jids:
                    skipped_large_group_jids.add(group_jid)
                    diagnostics["group_participants_skipped_large"] += 1
                    diagnostics["group_participants_skipped_large_members"] += participant_count
                continue
            user_jid = str(row["user_jid"] or "")
            phone = phone_for_jid(user_jid, contacts_by_jid, lid_map)
            if not phone:
                continue
            diagnostics["group_participants"] += 1
            group_name = group_names.get(group_jid) or group_jid
            add_contact(contacts, Contact(
                phone=phone,
                name=name_for_jid(user_jid, contacts_by_jid, lid_map) or contact_names_by_phone.get(phone, ""),
                is_in_group_chats=True,
                group_names={group_name},
            ))

        credit_group_messages(
            contacts, store_db.group_sender_stats(conn),
            kept_group_jids=active_group_jids - skipped_large_group_jids,
            phone_of=lambda jid: phone_for_jid(jid, contacts_by_jid, lid_map),
        )

        conflicting_names = []
        for phone, contact in contacts.items():
            names = tuple(dict.fromkeys(source_names.get(phone, ())))
            if len(names) > 1 and not source_names_can_match(names):
                contact.name = ""
                conflicting_names.append({"phone": phone, "names": list(names)})
        diagnostics.update({
            "contacts_exported": len(contacts),
            "contacts_with_message_count": sum(1 for item in contacts.values() if item.message_count is not None),
            "contacts_in_groups": sum(1 for item in contacts.values() if item.is_in_group_chats),
            "contacts_with_conflicting_names": len(conflicting_names),
            "conflicting_names": conflicting_names,
        })
        return contacts, diagnostics
    finally:
        conn.close()


def sorted_contacts(contacts: dict[str, Contact]) -> list[Contact]:
    return sorted(
        contacts.values(),
        key=lambda item: ((item.message_count or 0), item.last_message or "", item.phone),
        reverse=True,
    )


def contact_to_csv_row(contact: Contact) -> dict[str, str]:
    """One contact as a `CSV_HEADERS`-keyed row. WhatsApp owns only the
    `whatsapp_*` per-channel cells; the imessage and match columns stay empty for
    the import stage to fill."""
    message_count = "" if contact.message_count is None else str(contact.message_count)
    last_message = contact.last_message or ""
    return {
        "phone": contact.phone,
        "name": contact.name,
        "source": contact.source,
        "is_in_group_chats": "true" if contact.is_in_group_chats else "false",
        "group_names": serialize_groups(contact.group_names),
        "message_count": message_count,
        "imessage_message_count": "",
        "whatsapp_message_count": message_count,
        "last_message": last_message,
        "imessage_last_message": "",
        "whatsapp_last_message": last_message,
    }


def contact_to_json(contact: Contact) -> dict[str, Any]:
    """Source metadata with typed JSON values."""
    return {
        "phone": contact.phone,
        "name": contact.name,
        "sources": [contact.source],
        "is_in_group_chats": contact.is_in_group_chats,
        "group_names": sorted(contact.group_names, key=str.casefold),
        "message_count": contact.message_count,
        "imessage_message_count": None,
        "whatsapp_message_count": contact.message_count,
        "last_message": contact.last_message,
        "imessage_last_message": None,
        "whatsapp_last_message": contact.last_message,
    }


def write_csv(path: Path, contacts: dict[str, Contact]) -> int:
    """Write the message-contact CSV through the discover-stage writer, so an
    unchanged rerun leaves the file (and its mtime) alone. Returns the row count."""
    rows = sorted_contacts(contacts)
    write_csv_rows(path, CSV_HEADERS, [contact_to_csv_row(contact) for contact in rows])
    return len(rows)


def write_jsonl(path: Path | None, contacts: dict[str, Contact]) -> int:
    """Write the message-contact JSONL through the shared newline-delimited
    writer, returning the row count. A `None` path means the caller opted out."""
    if path is None:
        return 0
    return write_jsonl_rows(path, (contact_to_json(contact) for contact in sorted_contacts(contacts)))


def completed_payload(
    *,
    store: Path,
    output_csv: Path,
    output_jsonl: Path | None,
    manifest: Path,
    progress_jsonl: Path | None,
    wacli_info: dict[str, Any],
    doctor: dict[str, Any],
    stats: dict[str, Any],
    refresh: dict[str, Any],
    group_info: dict[str, Any],
    diagnostics: dict[str, Any],
    csv_rows: int,
    jsonl_rows: int,
    elapsed_ms: int,
    pairing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "primitive": "messages/extract_whatsapp",
        "status": "completed",
        "message": f"Imported {csv_rows} WhatsApp contacts.",
        "completed_at": now_iso(),
        "elapsed_ms": elapsed_ms,
        "store": str(store),
        "pairing": pairing or {},
        "artifacts": {
            "csv": str(output_csv),
            "jsonl": str(output_jsonl) if output_jsonl else None,
            "manifest": str(manifest),
            "progress_jsonl": str(progress_jsonl) if progress_jsonl else None,
        },
        "wacli": wacli_info,
        "doctor": doctor,
        "refresh_contacts": refresh,
        "group_info_refresh": group_info,
        "store_stats": stats,
        "counts": {
            "csv_rows": csv_rows,
            "jsonl_rows": jsonl_rows,
            "contacts": csv_rows,
            "with_message_count": diagnostics["contacts_with_message_count"],
            "in_group_chats": diagnostics["contacts_in_groups"],
        },
        "diagnostics": diagnostics,
        "privacy": {
            "export_reads_message_bodies": False,
            "export_reads_columns": "contacts, chats, groups, group_participants, and aggregate message metadata only",
        },
    }


@dataclass(frozen=True)
class WhatsAppExtractResult:
    """`WhatsAppExtractor.run`'s payload, parsed once at the caller's boundary.

    `run` returns a manifest-shaped dict (it is also written to disk verbatim),
    so its caller — the WhatsApp channel — would otherwise re-derive the same
    four values out of nested `.get()` chains and an `isinstance` guard on
    `pairing` every time it branched. Parsing here means the channel reads typed
    fields and spends its own code on the DECISION (which state deserves the
    re-link nudge), not on unwrapping.

    `raw` is the verbatim payload: the blocked/failed channel payloads embed the
    whole extractor dict as their `detail`, so the original has to survive."""

    status: str
    message: str
    qr_page: str
    pairing_state: str
    pairing_hint: str
    raw: dict[str, Any]

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> WhatsAppExtractResult:
        raw_pairing = payload.get("pairing")
        raw_pairing = raw_pairing if isinstance(raw_pairing, dict) else {}
        return cls(
            status=str(payload.get("status") or ""),
            message=str(payload.get("message") or ""),
            qr_page=str(payload.get("qr_page") or ""),
            pairing_state=str(raw_pairing.get("state") or ""),
            pairing_hint=str(raw_pairing.get("hint") or ""),
            raw=payload,
        )


class WhatsAppExtractor:
    """WhatsApp discovery extractor: install the pinned wacli, authenticate, sync
    once, deepen recent history, and export local metadata. Composes the wacli GO
    BINARY client (still invoked as a subprocess — external tool) but is itself
    called in-process by the WhatsApp channel. ``run`` does all the work and
    returns the completed/blocked/failed payload (with ``status``); it writes the
    manifest and progress artifacts but does not print to stdout — the CLI wrapper
    emits."""

    def __init__(self, *, store: str | Path = DEFAULT_STORE) -> None:
        self.store = Path(store)

    def run(
        self,
        *,
        output_csv: str | Path,
        output_jsonl: str | Path | None,
        manifest: str | Path,
        progress_jsonl: str | Path | None,
        max_messages: int,
        max_group_participants: int = DEFAULT_MAX_GROUP_PARTICIPANTS,
        sync_timeout: int = DEFAULT_SYNC_TIMEOUT,
        name_fallback_csv: str | Path | None = None,
        idle_exit: str = DEFAULT_IDLE_EXIT,
        auth_timeout: int = DEFAULT_AUTH_TIMEOUT,
        group_info_timeout: int = 60,
        group_info_interval: float = 0.2,
        include_left_groups: bool = False,
        no_install: bool = False,
        no_open_qr_page: bool = False,
    ) -> dict[str, Any]:
        """Install/auth/sync/deepen/export in one pass. Returns the payload:
        ``status: completed`` on success (with counts + pairing), ``status:
        blocked_user_action`` when a QR scan / install step is needed, or
        ``status: failed`` on any error. Writes the manifest + progress artifacts."""
        started = time.time()
        store = self.store
        output_csv = Path(output_csv)
        output_jsonl = Path(output_jsonl) if output_jsonl else None
        manifest = Path(manifest)
        progress_jsonl = Path(progress_jsonl) if progress_jsonl else None
        name_fallback_csv = Path(name_fallback_csv) if name_fallback_csv else None
        store.mkdir(parents=True, exist_ok=True)
        runtime.write_progress(progress_jsonl, {"event": "started", "store": str(store)})

        try:
            wacli_info = binary.ensure_wacli_installed(install=not no_install)
            runtime.write_progress(progress_jsonl, {"event": "wacli_ready", "wacli": wacli_info})
            existing_messages_at_start = depth_db.history_depth_total_count(store)
            doctor = DoctorResult.from_payload(binary.wacli_json(store, ["doctor"], timeout=60))
            linked_jid = doctor.linked_jid
            status = auth.auth_status(store)
            authenticated_before = status.authenticated
            auth_summary: dict[str, Any] = {"authenticated_before": authenticated_before}
            if not authenticated_before:
                auth_summary.update(auth.run_auth(
                    store,
                    timeout=auth_timeout,
                    idle_exit=idle_exit,
                    open_qr_page=not no_open_qr_page,
                ).to_payload())
                runtime.emit_status("WhatsApp is linked. Downloading your message history; this can take 30 minutes to a few hours.")
                auth.wait_for_history(store)
                status = auth.auth_status(store)
                linked_jid = status.linked_jid or doctor.linked_jid
                if not status.authenticated:
                    raise PrimitiveBlocked({
                        "status": "blocked_user_action",
                        "message": "WhatsApp needs a QR scan. Scan it, then rerun $import-messages.",
                        "store": str(store),
                    })
            auth_summary["authenticated_after"] = status.authenticated
            if not authenticated_before and status.authenticated:
                pairing.write_pairing_marker(store)  # we just paired with full sync
            pairing_state = pairing.pairing_full_sync_status(store, authenticated=status.authenticated)
            if pairing_state.pre_full_sync:
                runtime.emit_status(pairing_state.hint or "")
            runtime.write_progress(progress_jsonl, {"event": "authenticated", "auth": auth_summary, "pairing": pairing_state.to_payload()})

            cold_start = existing_messages_at_start == 0
            before_states = depth_db.history_depth_chat_states(store)
            before_total_messages = depth_db.history_depth_total_count(store)
            effective_max_messages_value = (
                0
                if cold_start
                else sync.resolve_effective_max(max_messages, before_total_messages)
            )
            sync_summary = sync.run_sync(
                store,
                timeout=sync_timeout,
                idle_exit=idle_exit,
                max_messages=effective_max_messages_value,
            )
            sync_summary["strategy"] = "cold_full" if cold_start else "incremental"
            sync_summary["incremental"] = not cold_start
            sync_summary["requested_max_messages"] = max_messages
            sync_summary["existing_messages_at_start"] = existing_messages_at_start
            sync_summary["existing_messages_before_sync"] = before_total_messages
            runtime.write_progress(progress_jsonl, {"event": "synced", "sync": sync_summary})
            # Deepening shallow chats is paced by WhatsApp (ten requests a chat, ten
            # seconds apart, up to 1h45m) and only matters once: on the first import.
            # A daily refresh is the incremental sync alone.
            if cold_start:
                runtime.emit_status("Deepening recent shallow WhatsApp conversations in paced batches.")
                history_depth = depth.run_history_depth_stage(
                    store,
                    out_dir=manifest.parent / "history-depth",
                    before_states=before_states,
                    before_total_messages=before_total_messages,
                    cold_start=True,
                    exclude_jids={linked_jid} if linked_jid else set(),
                )
            else:
                history_depth = {"status": "skipped", "reason": "incremental sync", "counts": {}}
            runtime.write_progress(
                progress_jsonl,
                {
                    "event": "history_depth_completed",
                    "status": history_depth["status"],
                    "counts": history_depth["counts"],
                },
            )
            group_info = sync.refresh_group_info(
                store,
                timeout=group_info_timeout,
                min_interval=group_info_interval,
            )
            runtime.write_progress(progress_jsonl, {"event": "group_info_refreshed", "group_info_refresh": group_info})
            refresh = sync.refresh_contacts(store)
            stats = sync.store_stats(store)
            contacts, diagnostics = export_contacts_from_store(
                store,
                include_left_groups=include_left_groups,
                max_group_participants=max_group_participants,
                name_fallback_csv=name_fallback_csv,
            )
            csv_rows = write_csv(output_csv, contacts)
            jsonl_rows = write_jsonl(output_jsonl, contacts)
            elapsed_ms = int((time.time() - started) * 1000)
            runtime.emit_status("WhatsApp sync finished.")
            payload = completed_payload(
                store=store,
                output_csv=output_csv,
                output_jsonl=output_jsonl,
                manifest=manifest,
                progress_jsonl=progress_jsonl,
                wacli_info=wacli_info,
                doctor=doctor.raw,
                stats=stats,
                refresh=refresh,
                group_info=group_info,
                diagnostics=diagnostics,
                csv_rows=csv_rows,
                jsonl_rows=jsonl_rows,
                elapsed_ms=elapsed_ms,
                pairing=pairing_state.to_payload(),
            )
            payload["command"] = "run"
            payload["auth"] = auth_summary
            payload["sync"] = sync_summary
            payload["history_depth"] = history_depth
            write_json(manifest, payload)
            runtime.write_progress(progress_jsonl, {"event": "completed", "counts": payload["counts"]})
            return payload
        except PrimitiveBlocked as exc:
            payload = {
                "primitive": "messages/extract_whatsapp",
                "command": "run",
                **exc.payload,
                "store": str(store),
                "artifacts": {"manifest": str(manifest), "progress_jsonl": str(progress_jsonl) if progress_jsonl else None},
            }
            write_json(manifest, payload)
            runtime.write_progress(progress_jsonl, {"event": "blocked", "message": payload.get("message")})
            return payload
        except Exception as exc:
            try:
                status_after_failure = auth.auth_status(store).as_payload()
            except Exception as status_exc:
                status_after_failure = {"error": f"{type(status_exc).__name__}: {status_exc}"}
            payload = {
                "primitive": "messages/extract_whatsapp",
                "command": "run",
                "status": "failed",
                "error": f"{type(exc).__name__}: {exc}",
                "store": str(store),
                "auth_after_failure": status_after_failure,
                "artifacts": {"manifest": str(manifest), "progress_jsonl": str(progress_jsonl) if progress_jsonl else None},
            }
            write_json(manifest, payload)
            runtime.write_progress(progress_jsonl, {"event": "failed", "error": payload["error"]})
            return payload


def run_exit_code(payload: dict[str, Any]) -> int:
    """Map a ``run`` payload status to the CLI exit code (0 completed, 20 blocked,
    1 failed)."""
    status = payload["status"]
    if status == "completed":
        return 0
    if status == "blocked_user_action":
        return 20
    return 1


def add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--store", default=str(DEFAULT_STORE), help="wacli store directory")


def add_output_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--output-csv", default=str(DEFAULT_OUTPUT_CSV))
    parser.add_argument("--output-jsonl", default=str(DEFAULT_OUTPUT_JSONL))
    parser.add_argument("--manifest", default=str(DEFAULT_MANIFEST))
    parser.add_argument("--include-left-groups", action="store_true", help="include groups wacli marks as left")
    parser.add_argument("--max-group-participants", type=int, default=DEFAULT_MAX_GROUP_PARTICIPANTS,
                        help="Export participants only for groups at or below this size; set <=0 to disable the cap")
    parser.add_argument("--name-fallback-csv", default="",
                        help="Optional contacts CSV used only to fill names wacli did not supply; "
                             "off by default (the merged contacts.csv this stage feeds is not a name source)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Extract WhatsApp contact metadata through openclaw/wacli")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="install wacli if needed, authenticate, sync once, deepen recent history, and export metadata")
    add_common_args(run)
    add_output_args(run)
    run.add_argument("--progress-jsonl", default=str(DEFAULT_PROGRESS_JSONL))
    run.add_argument("--max-messages", type=int, default=DEFAULT_MAX_MESSAGES)
    run.add_argument("--idle-exit", default=DEFAULT_IDLE_EXIT)
    run.add_argument("--auth-timeout", type=int, default=DEFAULT_AUTH_TIMEOUT)
    run.add_argument("--sync-timeout", type=int, default=DEFAULT_SYNC_TIMEOUT)
    run.add_argument("--group-info-timeout", type=int, default=60)
    run.add_argument("--group-info-interval", type=float, default=0.2)
    run.add_argument("--no-install", action="store_true", help="never download the pinned wacli binary; use the installed one, or block if none is present")
    run.add_argument("--no-open-qr-page", action="store_true", help="render QR artifacts without opening the local browser page")

    export = sub.add_parser("export", help="export metadata from an existing wacli store without syncing")
    add_common_args(export)
    add_output_args(export)

    args = parser.parse_args(argv)

    if args.command == "run":
        # Construct the extractor, run the full install/auth/sync/deepen/export
        # pass, emit the payload, and map its status to the exit code.
        payload = WhatsAppExtractor(store=args.store).run(
            output_csv=args.output_csv,
            output_jsonl=args.output_jsonl,
            manifest=args.manifest,
            progress_jsonl=args.progress_jsonl,
            max_messages=args.max_messages,
            max_group_participants=args.max_group_participants,
            sync_timeout=args.sync_timeout,
            name_fallback_csv=args.name_fallback_csv,
            idle_exit=args.idle_exit,
            auth_timeout=args.auth_timeout,
            group_info_timeout=args.group_info_timeout,
            group_info_interval=args.group_info_interval,
            include_left_groups=args.include_left_groups,
            no_install=args.no_install,
            no_open_qr_page=args.no_open_qr_page,
        )
        emit(payload)
        return run_exit_code(payload)

    # args.command == "export": export metadata from an existing wacli store
    # without syncing (no extractor method). completed -> 0, any error -> 1.
    started = time.time()
    store = Path(args.store)
    output_csv = Path(args.output_csv)
    output_jsonl = Path(args.output_jsonl) if args.output_jsonl else None
    manifest = Path(args.manifest)
    name_fallback_csv = Path(args.name_fallback_csv) if args.name_fallback_csv else None
    try:
        contacts, diagnostics = export_contacts_from_store(
            store,
            include_left_groups=args.include_left_groups,
            max_group_participants=args.max_group_participants,
            name_fallback_csv=name_fallback_csv,
        )
        csv_rows = write_csv(output_csv, contacts)
        jsonl_rows = write_jsonl(output_jsonl, contacts)
        payload = completed_payload(
            store=store,
            output_csv=output_csv,
            output_jsonl=output_jsonl,
            manifest=manifest,
            progress_jsonl=None,
            wacli_info=binary.wacli_version(),
            doctor={},
            stats={},
            refresh={},
            group_info={},
            diagnostics=diagnostics,
            csv_rows=csv_rows,
            jsonl_rows=jsonl_rows,
            elapsed_ms=int((time.time() - started) * 1000),
        )
        payload["command"] = "export"
        write_json(manifest, payload)
        emit(payload)
        return 0
    except Exception as exc:
        payload = {
            "primitive": "messages/extract_whatsapp",
            "command": "export",
            "status": "failed",
            "error": f"{type(exc).__name__}: {exc}",
            "store": str(store),
        }
        write_json(manifest, payload)
        emit(payload)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
