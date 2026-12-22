"""Block 01 Import load: the per-source import CSVs and owner.json into the v2 store.

Gmail rows become email candidates and messages rows become phone candidates, each with its
names, its one identifier and its channels; the id is minted from the identifier (candidate:email:<address>,
candidate:phone:+<digits>). A Gmail candidate's name is the one most often written
for its address in the mail archive's headers (gmail_names.py); the importer's own name column is
blank whenever two header spellings ever disagreed, which lost the name of people with hundreds of
messages. The two files never share an id. Verified LinkedIn rows become source candidates
on their existing li: member-id families, and also fill the `connections` pre-match lookup. Shared mailboxes (role addresses such as
office@ or billing@) are dropped here; every other keep rule ran in the per-source importer.
owner.json fills the `owner` row and flags the operator's own candidates.

Nothing is deleted. A candidate row (with its one written name) upserts on its id; identifiers and
sources insert on their primary keys and are ignored when present. A rebuild is the store moved to
.bkup and a rerun.

Created: 2026-10-06
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

from packs.ingestion.primitives.common.contact_fields import is_role_address, normalize_email, normalize_phone
from packs.ingestion.primitives.common.jsonio import parse_json_object
from packs.ingestion.primitives.common.paths import DEFAULT_MSGVAULT_DB
from packs.ingestion.primitives.deep_context_v2.db import queries
from packs.ingestion.primitives.deep_context_v2.db.queries import ConnectionRow
from packs.ingestion.primitives.deep_context_v2.db.owner import OwnerProfile, load_owner
from packs.ingestion.primitives.deep_context_v2.db.schema import IdentifierKind, SourceChannel
from packs.ingestion.primitives.deep_context_v2.db.queries_dedupe import append_parent_rows, current_parents
from packs.ingestion.primitives.deep_context_v2.db.queries_enrich import insert_linkedin
from packs.ingestion.schemas.linkedin_profile_normalizer import normalize_linkedin_profile
from packs.ingestion.schemas.people_schema import normalize_linkedin_url, extract_public_identifier
from packs.ingestion.primitives.deep_context_v2.db.store import now_iso, open_store, store_path
from packs.ingestion.primitives.deep_context_v2.import_load.gmail_names import header_names
from packs.ingestion.primitives.deep_context_v2.node import Node
from packs.ingestion.primitives.privacy.suppressions import (
    EMPTY_INDEX,
    KeyKind,
    SuppressionIndex,
    add_alias_keys,
    load_suppression_index,
    normalize_email_key,
    normalize_slug,
)
from packs.shared.csv_io import CsvIO

# The importers' outputs, under <data_root>/network-import/import/.
IMPORT_DIR = Path("network-import") / "import"
GMAIL_CSV = IMPORT_DIR / "gmail" / "people.csv"        # one email per row, ids candidate:email:<address>
MESSAGES_CSV = IMPORT_DIR / "messages" / "people.csv"  # one phone per row, ids candidate:phone:+<digits>
CONNECTIONS_CSV = IMPORT_DIR / "linkedin" / "people.csv"
OWNER_JSON = Path("deep-context") / "owner.json"


@dataclass(frozen=True)
class Candidate:
    """One import row, ready to write: the candidate row, its names, its identifier, its channels."""

    candidate_id: str
    display_name: str   # the one written name: the header name for a Gmail candidate, the CSV name for a phone
    is_owner: bool
    import_json: str
    kind: IdentifierKind
    normalized: str
    display: str
    sources: tuple[SourceChannel, ...]


@dataclass(frozen=True)
class GmailImport:
    candidates: list[Candidate]
    shared_mailboxes_dropped: int
    suppressed_deleted: int = 0


def _candidate(row: dict[str, str], kind: IdentifierKind, normalized: str, display: str, owner: OwnerProfile,
               header_name: str = "") -> Candidate:
    """What both passes share: the name, channels, the owner flag, and the row kept whole as evidence."""
    # One written name. A Gmail candidate's is the one its headers wrote most often; a phone
    # candidate's is the CSV name. The CSV's first/last columns are not used: the importer splits
    # "Last, First" names wrongly and a second, broken name would block every pair.
    full_name: str = header_name or row["full_name"].strip()
    # "imessage,whatsapp" when one phone was seen in both apps.
    sources: list[SourceChannel] = []
    for part in row["source_channels"].split(","):
        sources.append(SourceChannel(part.strip()))
    return Candidate(
        # Minted here from the identifier, never taken from the CSV: an older importer wrote other ids.
        candidate_id="candidate:" + kind.value + ":" + normalized,
        display_name=full_name,
        # The operator's own addresses and numbers; those candidates are never collected or synthesized.
        is_owner=normalized in owner.emails or normalized in owner.phones,
        import_json=json.dumps(row, ensure_ascii=False),
        kind=kind,
        normalized=normalized,
        display=display,
        sources=tuple(sources),
    )


def _parse_all_emails(raw: str | None) -> list[str]:
    if not raw:
        return []
    text = raw.strip()
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [normalize_email_key(v) for v in parsed if normalize_email_key(v)]
        except ValueError:
            pass
    return [normalize_email_key(p) for p in text.replace(";", ",").split(",") if normalize_email_key(p)]


def gmail_candidates(
    path: Path,
    owner: OwnerProfile,
    msgvault_db: Path,
    *,
    data_root: Path | None = None,
    suppressions: SuppressionIndex = EMPTY_INDEX,
) -> GmailImport:
    """Email candidates from the Gmail import, named from the archive's headers, and how many shared
    mailboxes were dropped. Candidates matching an active Delete suppression are skipped."""
    names: dict[str, str] = header_names(msgvault_db)
    candidates: list[Candidate] = []
    dropped: int = 0
    suppressed: int = 0
    for row in CsvIO.read_dict_rows(path):
        email: str = row["primary_email"]
        if is_role_address(email):  # office@, billing@, support@: a mailbox, not a person
            dropped += 1
            continue
        normalized: str = normalize_email(email)
        cid = "candidate:" + IdentifierKind.EMAIL.value + ":" + normalized
        all_emails = tuple(dict.fromkeys([normalized, *_parse_all_emails(row.get("all_emails"))]))
        if suppressions:
            hit = suppressions.match(candidate_id=cid, emails=all_emails)
            if hit:
                suppressed += 1
                if data_root is not None:
                    aliases: list[tuple[KeyKind, str]] = [("candidate_id", cid)]
                    aliases.extend(("email", em) for em in all_emails if em)
                    add_alias_keys(data_root, hit, aliases)
                continue
        candidates.append(_candidate(row, IdentifierKind.EMAIL, normalized, email, owner, names.get(normalized, "")))
    return GmailImport(candidates, dropped, suppressed)


def phone_candidates(
    path: Path,
    owner: OwnerProfile,
    *,
    data_root: Path | None = None,
    suppressions: SuppressionIndex = EMPTY_INDEX,
    suppressed_out: list[int] | None = None,
) -> list[Candidate]:
    """Phone candidates from the iMessage and WhatsApp import. Active Delete suppressions are skipped."""
    candidates: list[Candidate] = []
    suppressed = 0
    for row in CsvIO.read_dict_rows(path):
        phone: str = row["primary_phone"]
        normalized = normalize_phone(phone)
        cid = "candidate:" + IdentifierKind.PHONE.value + ":" + normalized
        if suppressions:
            hit = suppressions.match(candidate_id=cid, phones=(normalized, phone))
            if hit:
                suppressed += 1
                if data_root is not None:
                    add_alias_keys(data_root, hit, [("candidate_id", cid), ("phone", normalized)])
                continue
        candidates.append(_candidate(row, IdentifierKind.PHONE, normalized, phone, owner))
    if suppressed_out is not None:
        suppressed_out.append(suppressed)
    return candidates


def write_candidates(conn: sqlite3.Connection, candidates: list[Candidate], now: str) -> None:
    """Three tables from one list: the candidate rows, then their identifiers and sources."""
    candidate_rows: list[queries.CandidateRow] = []
    identifier_rows: list[queries.IdentifierRow] = []
    source_rows: list[queries.SourceRow] = []
    for c in candidates:
        candidate_rows.append((c.candidate_id, c.display_name, int(c.is_owner), c.import_json, now))
        identifier_rows.append((c.candidate_id, c.kind.value, c.normalized, c.display))
        for source in c.sources:
            source_rows.append((c.candidate_id, source.value))
    queries.upsert_candidates(conn, candidate_rows)
    queries.insert_candidate_identifiers(conn, identifier_rows)
    queries.insert_candidate_sources(conn, source_rows)


@dataclass(frozen=True)
class LinkedInImport:
    connections: int
    candidates: int
    missing_member_id: int
    suppressed_deleted: int = 0


def write_connections(
    conn: sqlite3.Connection,
    path: Path,
    now: str,
    *,
    data_root: Path | None = None,
    suppressions: SuppressionIndex = EMPTY_INDEX,
) -> LinkedInImport:
    """Refresh the lookup and atomically import verified source members with their self-profile and parent.
    Missing/failed profile evidence never overwrites a previously verified source. Connections matching an
    active Delete suppression (by member_id, slug, or email) are skipped and any new alias is recorded."""
    rows: list[ConnectionRow] = []
    imported: dict[str, dict[str, str]] = {}
    missing = 0
    suppressed = 0
    for row in CsvIO.read_dict_rows(path):
        url = normalize_linkedin_url(row["linkedin_url"])
        slug = normalize_slug(url)
        email = normalize_email_key(row.get("primary_email"))
        profile = normalize_linkedin_profile(parse_json_object(row.get("rapidapi_response")))
        member_id = str(profile["member_id"] or "").strip()
        if suppressions:
            hit = suppressions.match(
                parent_id=f"li:{member_id}" if member_id else "",
                candidate_id=f"candidate:linkedin:{member_id}" if member_id else "",
                member_id=member_id,
                slug=slug,
                emails=(email,) if email else (),
            )
            if hit:
                suppressed += 1
                if data_root is not None:
                    aliases: list[tuple[KeyKind, str]] = []
                    if slug:
                        aliases.append(("linkedin_slug", slug))
                    if member_id:
                        aliases.append(("linkedin_member_id", member_id))
                        aliases.append(("parent_id", f"li:{member_id}"))
                        aliases.append(("candidate_id", f"candidate:linkedin:{member_id}"))
                    if email:
                        aliases.append(("email", email))
                    if aliases:
                        add_alias_keys(data_root, hit, aliases)
                continue
        rows.append((url, row["full_name"], row["primary_email"] or None,
                     row["current_title"], row["current_company"], now))
        if not profile["success"] or not member_id:
            missing += 1
            continue
        row["linkedin_url"] = url
        row["public_identifier"] = extract_public_identifier(url)
        # The export can carry contact metadata; it is not evidence of messages with the owner.
        row["source_channels"] = SourceChannel.LINKEDIN.value
        row["interaction_counts"] = "{}"
        row["last_interaction"] = ""
        imported[member_id] = row
    parents = current_parents(conn)
    verdicts = queries.confirmed_linkedin_urls(conn)
    with conn:
        for member_id, row in imported.items():
            candidate_id = "candidate:linkedin:" + member_id
            url = row["linkedin_url"]
            queries.upsert_candidates(conn, [(candidate_id, row["full_name"], 0,
                                               json.dumps(row, ensure_ascii=False), now)])
            queries.insert_candidate_sources(conn, [(candidate_id, SourceChannel.LINKEDIN.value)])
            if (candidate_id, url) not in verdicts:
                fingerprint = hashlib.sha256((member_id + "|" + url).encode()).hexdigest()
                insert_linkedin(conn, (candidate_id, url, member_id, "linkedin_network", "confirmed", "machine",
                                       fingerprint, None, "", now))
            if candidate_id not in parents:
                append_parent_rows(conn, [(candidate_id, "li:" + member_id, "singleton", None, now)])
        queries.upsert_connections(conn, rows)
    return LinkedInImport(len(rows), len(imported), missing, suppressed)


class ImportLoad(Node):
    name = "import_load"
    reads = ("current_parent", "deleted_parents")
    writes = ("candidates", "candidate_identifiers", "candidate_sources", "connections", "owner",
              "candidate_linkedins", "candidate_parent")

    def required_files(self) -> tuple[Path, ...]:
        # Only the owner is required. Each channel's importer writes its file only when that
        # channel was linked, so a missing CSV means "this user has no such channel".
        return (self.data_root / OWNER_JSON,)

    def __init__(self, conn: sqlite3.Connection, data_root: Path, *, msgvault_db: Path = DEFAULT_MSGVAULT_DB) -> None:
        super().__init__(conn, data_root)
        self.msgvault_db = msgvault_db

    def execute(self) -> dict[str, int]:
        conn: sqlite3.Connection = self.conn
        now: str = now_iso()
        # Owner first: the candidate passes need its addresses and numbers for the owner flag.
        owner: OwnerProfile = load_owner(conn, self.data_root / OWNER_JSON)
        suppressions = load_suppression_index(self.data_root, kinds=("delete",))
        # Two passes, one per linked channel file, one identifier kind each.
        gmail = GmailImport([], 0)
        if (self.data_root / GMAIL_CSV).exists():
            gmail = gmail_candidates(
                self.data_root / GMAIL_CSV,
                owner,
                self.msgvault_db,
                data_root=self.data_root,
                suppressions=suppressions,
            )
        phones: list[Candidate] = []
        phone_suppressed: list[int] = []
        if (self.data_root / MESSAGES_CSV).exists():
            phones = phone_candidates(
                self.data_root / MESSAGES_CSV,
                owner,
                data_root=self.data_root,
                suppressions=suppressions,
                suppressed_out=phone_suppressed,
            )
        candidates: list[Candidate] = gmail.candidates + phones
        write_candidates(conn, candidates, now)
        linkedin = LinkedInImport(0, 0, 0)
        if (self.data_root / CONNECTIONS_CSV).exists():
            linkedin = write_connections(
                conn,
                self.data_root / CONNECTIONS_CSV,
                now,
                data_root=self.data_root,
                suppressions=suppressions,
            )

        # The manifest counts come from what was just written, not from querying it back.
        counts: dict[str, int] = {
            "candidates": len(candidates) + linkedin.candidates,
            "identifiers_email": len(gmail.candidates),
            "identifiers_phone": len(phones),
            "shared_mailboxes_dropped": gmail.shared_mailboxes_dropped,
            "suppressed_deleted": gmail.suppressed_deleted + sum(phone_suppressed) + linkedin.suppressed_deleted,
            "connections": linkedin.connections,
            "source_linkedin": linkedin.candidates,
            "linkedin_missing_member_id": linkedin.missing_member_id,
            "owner_flagged": 0,
            "source_gmail_msgvault": 0,
            "source_imessage": 0,
            "source_whatsapp": 0,
        }
        for c in candidates:
            counts["owner_flagged"] += int(c.is_owner)
            for source in c.sources:
                counts["source_" + source.value] += 1
        return counts


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Load the import CSVs and owner.json into the v2 store.")
    parser.add_argument("--data-root", type=Path, default=Path(".powerpacks"))
    parser.add_argument("--msgvault-db", type=Path, default=DEFAULT_MSGVAULT_DB, help="the Gmail archive the names are read from")
    args = parser.parse_args(argv)
    conn = open_store(store_path(args.data_root))
    manifest = ImportLoad(conn, args.data_root, msgvault_db=args.msgvault_db).run()
    print(manifest.status, manifest.counts, manifest.error or "")
    if manifest.status == "completed":
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
