"""Scoped WhatsApp body, direct-chat, and group queries over ``wacli.db``.

Only Deep Context and logbook use this body-access surface. Discovery metadata
stays in ``store_db`` and history-depth selection stays in ``depth_db``.

Changelog:
  2026-09-30: the direct-chat count, existing direct chats and group membership take
  the person's member jids (phone jids plus mapped ``@lid`` ids) instead of phones,
  and membership also reads ``group_participants``. Logbook and collection call them.
"""

from __future__ import annotations

import re
import sqlite3
from typing import Iterable

from packs.ingestion.primitives.discover.messages.wacli import store_db

_JID_DEVICE_RE = re.compile(r":\d+@")


def _strip_jid_device(jid: str | None) -> str:
    """Strip any ``:<device>`` suffix from a WhatsApp JID (e.g. ``123:4@lid`` -> ``123@lid``)."""
    value = str(jid or "").strip()
    return _JID_DEVICE_RE.sub("@", value) if value else ""


def _normalized_jids(jids: Iterable[str]) -> tuple[str, ...]:
    """Deduplicate JIDs while preserving order and including stripped-device forms."""
    out: list[str] = []
    for raw in jids:
        value = str(raw or "").strip()
        if not value:
            continue
        stripped = _strip_jid_device(value)
        for candidate in (stripped, value):
            if candidate and candidate not in out:
                out.append(candidate)
    return tuple(out)


def _dedupe_message_rows(rows: list[sqlite3.Row]) -> list[sqlite3.Row]:
    """Collapse copies of the same message mirrored across direct chat JIDs (e.g. phone + ``@lid``).

    Keeps the copy with body text (and highest rowid on ties) so incremental watermarks advance
    past every copy. Rows without a ``msg_id`` are never collapsed.
    """
    by_msg_id: dict[str, sqlite3.Row] = {}
    unnamed: list[sqlite3.Row] = []
    for row in rows:
        msg_id = str(row["msg_id"] or "").strip()
        if not msg_id:
            unnamed.append(row)
            continue
        existing = by_msg_id.get(msg_id)
        if existing is None:
            by_msg_id[msg_id] = row
            continue
        row_has_text = bool(whatsapp_message_text(row))
        existing_has_text = bool(whatsapp_message_text(existing))
        if (row_has_text, int(row["rid"])) > (existing_has_text, int(existing["rid"])):
            by_msg_id[msg_id] = row
    return [*by_msg_id.values(), *unnamed]


def _message_projection(conn: sqlite3.Connection) -> str | None:
    columns = store_db.table_columns(conn, "messages")
    body_columns = {"text", "display_text", "media_caption", "media_type"}
    if "chat_jid" not in columns or not columns.intersection(body_columns):
        return None
    primary_text = "text" if "text" in columns else "display_text"
    aliases = {
        "msg_id": ("msg_id", "NULL"),
        "sender_name": ("sender_name", "NULL"),
        "ts": ("ts" if "ts" in columns else "timestamp", "NULL"),
        "from_me": ("from_me" if "from_me" in columns else "is_from_me", "0"),
        "primary_text": (primary_text, "NULL"),
        **{column: (column, "NULL") for column in body_columns},
    }
    selected = ["rowid AS rid"]
    for alias, (source, default) in aliases.items():
        selected.append(f"{source if source in columns else default} AS {alias}")
    return ", ".join(selected)


def whatsapp_message_text(row: sqlite3.Row, *, include_media: bool = True) -> str:
    """Choose the logbook fallback body, or Deep Context's primary text column.

    Deep Context historically selects one schema-level body column (``text``
    when present, otherwise ``display_text``) and drops rows where that value is
    empty. Logbook deliberately falls through display text, captions, and media
    placeholders. Keep those two established message universes distinct.
    """
    if not include_media:
        return str(row["primary_text"] or "").strip()
    columns = ("text", "display_text", "media_caption")
    for column in columns:
        value = str(row[column] or "").strip()
        if value:
            return value
    media_type = str(row["media_type"] or "").strip() if include_media else ""
    return f"[{media_type}]" if media_type else ""


def _timestamp_key(value: object) -> tuple[int, float, str]:
    if value is None:
        return (0, 0.0, "")
    try:
        return (1, float(value), "")
    except (TypeError, ValueError):
        return (2, 0.0, str(value))


def _message_content_key(row: sqlite3.Row) -> tuple[object, ...]:
    """Return timestamp plus direction, sender, and every available body field."""
    return (
        _timestamp_key(row["ts"]),
        (
            int(row["from_me"] or 0),
            str(row["sender_name"] or ""),
            tuple(
                str(row[column] or "")
                for column in ("primary_text", "text", "display_text", "media_caption", "media_type")
            ),
        ),
    )


def query_whatsapp_messages(
    conn: sqlite3.Connection,
    *,
    phones: Iterable[str] = (),
    chat_jid: str = "",
    chat_jids: Iterable[str] = (),
    since_rowid: int = 0,
    limit: int | None = None,
    newest_first: bool = False,
) -> list[sqlite3.Row]:
    """Stream normalized rows for one person's DMs or one selected group."""
    projection = _message_projection(conn)
    if projection is None:
        return []
    multi_direct = False
    if chat_jid:
        scope, params = "chat_jid = ?", (chat_jid, int(since_rowid))
    else:
        jids = tuple(
            jid
            for jid in _normalized_jids((*chat_jids, *store_db.whatsapp_dm_jids(tuple(phones))))
            if not jid.endswith("@g.us")
        )
        if not jids:
            return []
        multi_direct = True
        scope = f"chat_jid IN ({','.join('?' for _ in jids)}) AND chat_jid NOT LIKE '%@g.us'"
        params = (*jids, int(since_rowid))
    rows = conn.execute(
        f"SELECT {projection} FROM messages WHERE {scope} AND rowid > ?",
        params,
    ).fetchall()
    if multi_direct and len(rows) > 1:
        rows = _dedupe_message_rows(rows)
    # Timestamp + semantic payload survives re-syncs and VACUUM; ROWID does not.
    rows.sort(key=_message_content_key, reverse=newest_first)
    return rows[:limit] if limit is not None else rows


def count_whatsapp_direct_messages(conn: sqlite3.Connection, member_jids: Iterable[str]) -> int:
    """Count direct-message rows in the chats of the supplied member jids."""
    if "chat_jid" not in store_db.table_columns(conn, "messages"):
        return 0
    jids = _normalized_jids(member_jids)
    if not jids:
        return 0
    placeholders = ",".join("?" for _ in jids)
    row = conn.execute(
        f"SELECT COUNT(*) FROM messages WHERE chat_jid IN ({placeholders}) AND chat_jid NOT LIKE '%@g.us'",
        jids,
    ).fetchone()
    return int(row[0] or 0)


def resolve_whatsapp_groups(
    conn: sqlite3.Connection,
    names: Iterable[str],
    member_jids: Iterable[str] = (),
) -> list[dict[str, str]]:
    """Resolve named groups plus groups where a supplied member jid has spoken or is a
    listed participant (silent members appear only in ``group_participants``)."""
    wanted = {re.sub(r"\s+", " ", name.strip().casefold()) for name in names if name.strip()}
    titles: dict[str, str] = {}
    for row in [*store_db.chat_rows(conn), *store_db.group_rows(conn)]:
        jid, title = str(row["jid"] or ""), str(row["name"] or "")
        if jid.endswith("@g.us") and title and title != jid:
            titles[jid] = title
    found = {jid: title for jid, title in titles.items() if re.sub(r"\s+", " ", title.strip().casefold()) in wanted}
    message_columns = store_db.table_columns(conn, "messages")
    members = frozenset(_strip_jid_device(jid) for jid in member_jids if _strip_jid_device(jid))
    if "chat_jid" in message_columns:
        chat_name = "chat_name" if "chat_name" in message_columns else "NULL AS chat_name"
        sender = "sender_jid" if "sender_jid" in message_columns else "NULL AS sender_jid"
        rows = conn.execute(
            f"SELECT DISTINCT chat_jid, {chat_name}, {sender} FROM messages WHERE chat_jid LIKE '%@g.us'",
        )
        for row in rows:
            jid = str(row["chat_jid"] or "")
            title = titles.get(jid) or str(row["chat_name"] or jid)
            named = re.sub(r"\s+", " ", title.strip().casefold()) in wanted
            if jid and (named or _strip_jid_device(row["sender_jid"]) in members):
                found.setdefault(jid, title)
    for row in store_db.group_participant_rows(conn):
        jid = str(row["group_jid"] or "")
        if jid and _strip_jid_device(row["user_jid"]) in members:
            found.setdefault(jid, titles.get(jid) or jid)
    return [{"jid": jid, "title": title} for jid, title in found.items()]


def existing_whatsapp_direct_jids(conn: sqlite3.Connection, member_jids: Iterable[str]) -> list[str]:
    """Return the member jids that have a direct chat in the message store."""
    if "chat_jid" not in store_db.table_columns(conn, "messages"):
        return []
    jids = _normalized_jids(member_jids)
    if not jids:
        return []
    placeholders = ",".join("?" for _ in jids)
    rows = conn.execute(
        f"SELECT DISTINCT chat_jid FROM messages WHERE chat_jid IN ({placeholders})",
        jids,
    )
    return [str(row["chat_jid"]) for row in rows]


class WhatsAppGroups:
    """The store's groups and who is in each, read once for a whole run. Resolving them per person
    (resolve_whatsapp_groups) scanned every group message once for every person."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.projection = _message_projection(conn)
        self.counts = store_db.group_participant_counts(conn)
        self.titles: dict[str, str] = {}
        for row in [*store_db.chat_rows(conn), *store_db.group_rows(conn)]:
            jid, title = str(row["jid"] or ""), str(row["name"] or "")
            if jid.endswith("@g.us") and title and title != jid:
                self.titles[jid] = title
        # sender jid -> (store order, group jid, title) per distinct group row it spoke in
        self.spoke_in: dict[str, list[tuple[int, str, str]]] = {}
        if "chat_jid" in store_db.table_columns(conn, "messages"):
            message_columns = store_db.table_columns(conn, "messages")
            chat_name = "chat_name" if "chat_name" in message_columns else "NULL AS chat_name"
            sender = "sender_jid" if "sender_jid" in message_columns else "NULL AS sender_jid"
            rows = conn.execute(f"SELECT DISTINCT chat_jid, {chat_name}, {sender} FROM messages WHERE chat_jid LIKE '%@g.us'")
            for order, row in enumerate(rows):
                jid = str(row["chat_jid"] or "")
                sender_jid = _strip_jid_device(row["sender_jid"])
                if jid and sender_jid:
                    title = self.titles.get(jid) or str(row["chat_name"] or jid)
                    self.spoke_in.setdefault(sender_jid, []).append((order, jid, title))
        # user jid -> groups it is a listed participant of, in store order
        self.listed_in: dict[str, list[str]] = {}
        for row in store_db.group_participant_rows(conn):
            jid = str(row["group_jid"] or "")
            user_jid = _strip_jid_device(row["user_jid"])
            if jid and user_jid:
                self.listed_in.setdefault(user_jid, []).append(jid)

    def groups_for(self, member_jids: Iterable[str]) -> dict[str, str]:
        """Group jid -> title for the groups a member jid spoke in or is listed in; the same set and
        titles resolve_whatsapp_groups(conn, (), member_jids) returns."""
        normalized_members = list(dict.fromkeys(
            normalized for member in member_jids if (normalized := _strip_jid_device(member))
        ))
        spoken: dict[str, tuple[int, str]] = {}
        for member in normalized_members:
            for order, jid, title in self.spoke_in.get(member, ()):
                if jid not in spoken or order < spoken[jid][0]:
                    spoken[jid] = (order, title)
        found = {jid: title for jid, (_order, title) in spoken.items()}
        for member in normalized_members:
            for jid in self.listed_in.get(member, ()):
                found.setdefault(jid, self.titles.get(jid) or jid)
        return found


def query_whatsapp_small_group_messages(
    conn: sqlite3.Connection,
    member_jids: Iterable[str],
    *,
    max_group_size: int,
    limit: int,
    groups: WhatsAppGroups | None = None,
) -> list[sqlite3.Row]:
    """Newest rows across the member's groups with a known, bounded participant roster. `groups` is
    the store's group index when the caller reads it once for many people."""
    groups = groups or WhatsAppGroups(conn)
    if groups.projection is None:
        return []
    rows: list[sqlite3.Row] = []
    for jid, title in groups.groups_for(member_jids).items():
        size = groups.counts.get(jid)
        if size is None or size > max_group_size:
            continue
        rows.extend(conn.execute(
            f"SELECT {groups.projection}, sender_jid, ? AS group_name FROM messages WHERE chat_jid = ?",
            (title, jid),
        ).fetchall())
    rows.sort(key=lambda row: (_message_content_key(row), row["group_name"], row["sender_jid"] or ""), reverse=True)
    return rows[:limit]
