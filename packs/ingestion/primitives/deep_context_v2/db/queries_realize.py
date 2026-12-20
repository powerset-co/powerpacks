"""Reads for block 09 Realize, and its one write: the families table.

Created: 2026-10-07
Changelog:
  2026-10-23: `replace_families`: realize writes one row per family beside people.csv.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

from packs.ingestion.primitives.deep_context_v2.db.queries import _batches
from packs.ingestion.primitives.deep_context_v2.db.schema import IdentifierKind, Worth
from packs.ingestion.schemas.people_schema import parse_interaction_counts


@dataclass(frozen=True)
class Member:
    """One candidate of a family, with the importer's message counts and source artifacts."""

    parent_id: str
    candidate_id: str
    display_name: str
    interaction_counts: dict[str, int]  # channel -> messages, as the importer counted them
    last_interaction: str               # ISO-8601 UTC
    source_artifacts: tuple[str, ...] = ()


def _parse_source_artifacts(raw: object) -> tuple[str, ...]:
    if not raw:
        return ()
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return ()
        if text.startswith("["):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    return tuple(str(item).strip() for item in parsed if str(item or "").strip())
            except ValueError:
                pass
        return (text,)
    if isinstance(raw, (list, tuple)):
        return tuple(str(item).strip() for item in raw if str(item or "").strip())
    return ()


@dataclass(frozen=True)
class Identifier:
    kind: IdentifierKind
    display_value: str


def members_of_talked_to_parents(conn: sqlite3.Connection) -> list[Member]:
    """Members of visible families with message facts or an imported LinkedIn source.
    Ordered by parent, then candidate, so a family's members are adjacent."""
    members: list[Member] = []
    for row in conn.execute(
        "SELECT cp.parent_id, c.candidate_id, c.display_name, "
        "json_extract(c.import_json, '$.interaction_counts') AS counts, "
        "COALESCE(json_extract(c.import_json, '$.last_interaction'), '') AS last_interaction, "
        "json_extract(c.import_json, '$.source_artifacts') AS source_artifacts "
        "FROM current_parent cp JOIN candidates c USING (candidate_id) "
        "WHERE c.is_owner = 0 AND cp.parent_id IN "
        "(SELECT p.parent_id FROM current_parent p JOIN facts f USING (candidate_id) "
        "UNION SELECT p.parent_id FROM current_parent p JOIN candidate_sources s USING (candidate_id) WHERE s.source = 'linkedin') "
        "AND cp.parent_id NOT IN (SELECT parent_id FROM deleted_parents) "
        "ORDER BY cp.parent_id, c.candidate_id"
    ):
        # The importer stores the people.csv cell as written: JSON, or blank for a person with no
        # counted interactions (people_schema is the cell's contract).
        counts: dict[str, int] = parse_interaction_counts(row["counts"])
        artifacts: tuple[str, ...] = _parse_source_artifacts(row["source_artifacts"])
        members.append(Member(row["parent_id"], row["candidate_id"], row["display_name"], counts,
                              row["last_interaction"], artifacts))
    return members


def identifiers_by_candidate(conn: sqlite3.Connection) -> dict[str, list[Identifier]]:
    """candidate_id -> its emails and phones as they were written, in a stable order."""
    identifiers: dict[str, list[Identifier]] = {}
    for row in conn.execute(
        "SELECT candidate_id, kind, display_value FROM candidate_identifiers ORDER BY candidate_id, kind, normalized_value"
    ):
        identifiers.setdefault(row["candidate_id"], []).append(Identifier(IdentifierKind(row["kind"]), row["display_value"]))
    return identifiers


def channels_by_candidate(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """candidate_id -> the message channels it came from."""
    channels: dict[str, list[str]] = {}
    for row in conn.execute("SELECT candidate_id, source FROM candidate_sources ORDER BY candidate_id, source"):
        channels.setdefault(row["candidate_id"], []).append(row["source"])
    return channels


def profile_keys(conn: sqlite3.Connection) -> dict[str, str]:
    """The profile confirmed by the pipeline or the human, from the canonical view."""
    return {row["parent_id"]: row["profile_key"] for row in conn.execute(
        "SELECT parent_id, profile_key FROM current_profile WHERE profile_key IS NOT NULL")}


def worth_by_parent(conn: sqlite3.Connection) -> dict[str, Worth]:
    """parent_id -> its current worth. An undecided parent is absent."""
    worth: dict[str, Worth] = {}
    for row in conn.execute("SELECT parent_id, worth FROM current_worth"):
        worth[row["parent_id"]] = Worth(row["worth"])
    return worth


# One families row, in column order.
FamilyRow = tuple[str, str, str, str, str, str, str, str, str, str, str, str]
FAMILY_COLUMNS = ("parent_id", "public_identifier", "linkedin_url", "name", "headline", "title", "company",
                  "location", "profile_picture_url", "source_channels", "interaction_counts", "last_interaction")


def replace_families(conn: sqlite3.Connection, rows: list[FamilyRow]) -> None:
    """The families table, replaced whole: every family the owner has talked to, as realize built it."""
    conn.execute("DELETE FROM families")
    for batch in _batches(rows, 500):
        conn.executemany(
            f"INSERT INTO families ({', '.join(FAMILY_COLUMNS)}) VALUES ({', '.join('?' * len(FAMILY_COLUMNS))})",
            batch)
