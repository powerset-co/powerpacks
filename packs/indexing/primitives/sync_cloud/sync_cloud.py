#!/usr/bin/env python3
"""Sync this install's network into the Powerset cloud through network-search-api.

Flow: read every person with a LinkedIn slug from the local search index -> fingerprint each
(their index rows, sources, Gmail addresses and warmth) -> POST /v2/network-sync/diff with
{person_id: fingerprint} -> the cloud answers which people changed and which were removed ->
POST /v2/network-sync/apply in gzipped batches carrying only those people (profile, sources,
search documents, and the companies/schools they reference).

Limits: a batch is at most BATCH_PEOPLE people and is halved until it gzips under MAX_BATCH_GZ
(Cloud Run refuses bodies over 32 MiB). Vectors travel as base64 float32. Rows are read from
DuckDB per batch, so memory is one batch plus the people list without their hydrated profiles.
A failed batch is retried with backoff; a run that still fails stops, and the next run's diff
asks again for exactly the people the cloud has not acknowledged.

The cloud decides everything else (access lists, deletes, position ids); this side only reads.
A run that changes nothing is one diff request.

Changelog:
  2026-11-14: created.
"""

from __future__ import annotations

import argparse
import array
import base64
import gzip
import hashlib
import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

import duckdb

REPO = Path(__file__).resolve().parents[4]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from packs.indexing.lib.cloud_suppress import drain_pending_suppressions  # noqa: E402
from packs.indexing.lib.gmail_accounts import GmailAccountIndex, load_gmail_contact_accounts  # noqa: E402
from packs.indexing.lib.identity import position_uuid  # noqa: E402
from packs.indexing.primitives.upload_powerset import local_index  # noqa: E402
from packs.indexing.primitives.upload_powerset.models import LocalPerson, PersonProfile  # noqa: E402
from packs.ingestion.primitives.deep_context_v2.db.store import STORE_RELATIVE_PATH  # noqa: E402
from packs.ingestion.primitives.privacy.suppressions import (  # noqa: E402
    EMPTY_INDEX,
    SuppressionIndex,
    load_suppression_index,
)

DEFAULT_ROOT = REPO
INDEX_RELATIVE = Path(".powerpacks/search-index/local-search.duckdb")
BATCH_PEOPLE = 100
MAX_BATCH_GZ = 8 * 2**20
RETRIES = 4
# Laptop namespace name -> the cloud's logical name.
PERSON_DOCS = {"people": "people", "summaries": "summaries", "education": "people_education"}

# path, gzipped JSON body -> parsed JSON reply
Api = Callable[[str, bytes], dict[str, Any]]


def _json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def _cell(value: Any) -> str:
    """A DuckDB value as the CSV text LocalPerson parses: lists (source_channels) comma-joined, maps as JSON."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return ",".join(str(v) for v in value)
    return json.dumps(value, default=str)


def ordinals(person_id: str, work_experiences: Any) -> dict[str, int]:
    """Local position id -> the position's index in the profile, the way build_roles numbers them;
    the cloud names a position {person_id}-{index}."""
    experiences = [exp for exp in (_json(work_experiences) or []) if isinstance(exp, dict)]
    out = {}
    for idx, exp in enumerate(experiences):
        key = str(exp.get("id") or exp.get("position_id") or exp.get("urn") or "").strip() or idx
        out[position_uuid(person_id, key)] = idx
    return out


def read_warmth(store: Path) -> dict[str, float]:
    if not store.exists():
        return {}
    with sqlite3.connect(f"file:{store}?mode=ro", uri=True) as conn:
        rows = conn.execute("SELECT lower(public_identifier), warmth FROM families "
                            "WHERE public_identifier != '' AND warmth IS NOT NULL").fetchall()
    return {slug: round(float(warmth), 3) for slug, warmth in rows}


def read_hidden_slugs(store: Path, *, data_root: Path | None = None) -> set[str]:
    """LinkedIn slugs deleted or skipped (human OR machine worth='no') across suppressions.sqlite and deep-context-v2.sqlite.

    Never subtracts live `families`: if a person is suppressed/deleted/skipped, duplicate families carrying the
    same slug must not re-expose them to the cloud.
    """
    hidden: set[str] = set()
    resolved_root = data_root or (store.parent.parent if store.parent.name == "deep-context" else store.parent)
    sup_idx = load_suppression_index(resolved_root, kinds=("delete", "skip"))
    hidden.update(sup_idx.slugs)
    if not store.exists():
        return hidden - {""}
    from packs.ingestion.schemas.people_schema import extract_public_identifier

    with sqlite3.connect(f"file:{store}?mode=ro", uri=True) as conn:
        objects = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')")}
        if "current_profile" not in objects:
            return hidden - {""}
        hidden_selects: list[str] = []
        if "deleted_parents" in objects:
            hidden_selects.append("SELECT parent_id FROM deleted_parents")
        if "current_worth" in objects:
            hidden_selects.append("SELECT parent_id FROM current_worth WHERE worth = 'no'")
        if not hidden_selects:
            return hidden - {""}
        hidden_sql = " UNION ".join(hidden_selects)
        hidden.update(
            extract_public_identifier(str(row[0])).lower()
            for row in conn.execute(
                f"SELECT profile_key FROM current_profile WHERE profile_key IS NOT NULL "
                f"AND parent_id IN ({hidden_sql})"
            )
            if row[0]
        )
    return hidden - {""}


def read_people(
    con: Any,
    warmth: dict[str, float],
    gmail_accounts: GmailAccountIndex | None = None,
    hidden_slugs: set[str] | None = None,
    suppressions: SuppressionIndex | None = None,
) -> dict[str, dict[str, Any]]:
    """person_id -> what the cloud keeps about them apart from search documents."""
    rows = con.execute("SELECT * FROM local_person_profiles WHERE coalesce(public_identifier, '') != ''")
    columns = [c[0] for c in rows.description]
    excluded = {slug.lower() for slug in (hidden_slugs or set()) if slug}
    sup = suppressions or EMPTY_INDEX
    people = {}
    for values in rows.fetchall():
        row = dict(zip(columns, values))
        slug_norm = str(row.get("public_identifier") or "").strip().lower()
        if excluded and slug_norm in excluded:
            continue
        if sup:
            row_emails = [
                str(e).strip()
                for e in (row.get("primary_email"), *(_json(row.get("all_emails")) or [] if isinstance(row.get("all_emails"), str) and row.get("all_emails", "").startswith("[") else str(row.get("all_emails") or "").split(",")))
                if e
            ]
            row_phones = [
                str(p).strip()
                for p in (row.get("primary_phone"), *(_json(row.get("all_phones")) or [] if isinstance(row.get("all_phones"), str) and row.get("all_phones", "").startswith("[") else str(row.get("all_phones") or "").split(",")))
                if p
            ]
            if sup.match(
                person_id=str(row.get("person_id") or ""),
                slug=slug_norm,
                emails=row_emails,
                phones=row_phones,
            ):
                continue
        local = LocalPerson.from_csv_row({k: _cell(v) for k, v in row.items()} | {"id": str(row["person_id"])})
        profile = PersonProfile.from_db_row(row)
        gmail_by_contact = (
            gmail_accounts.mailboxes_by_contact_email(
                primary_email=row.get("primary_email"),
                all_emails=row.get("all_emails"),
            )
            if gmail_accounts and "gmail" in local.channels
            else {}
        )
        gmail_split_total = sum(
            sum(cnt for _, cnt in mb_pairs)
            for mb_pairs in gmail_by_contact.values()
        )
        gmail_aggregate_total = local.interaction_counts.get("gmail", 0)
        can_split_gmail = (
            len(gmail_by_contact) > 1
            and gmail_split_total >= gmail_aggregate_total
        )
        gmail_mailboxes = (
            gmail_accounts.mailboxes_for_person(
                public_identifier=profile.public_identifier,
                primary_email=row.get("primary_email"),
                all_emails=row.get("all_emails"),
                source_artifacts=row.get("source_artifacts"),
                fallback_interactions=gmail_aggregate_total,
            )
            if gmail_accounts and "gmail" in local.channels
            else []
        )
        sources = []
        for channel in local.channels:
            identifier = local.source_identifier(channel)
            if not identifier:
                continue
            if channel == "gmail" and can_split_gmail:
                # Distinct contact emails in separate mailboxes can each carry an exact source_account
                # and per-email interaction count under UNIQUE (operator, person, channel, identifier).
                for contact_email, mb_pairs in sorted(gmail_by_contact.items()):
                    entry: dict[str, Any] = {
                        "source_channel": "gmail",
                        "source_identifier": contact_email,
                        "total_interactions": sum(cnt for _, cnt in mb_pairs),
                        "last_interaction_at": local.last_interaction or None,
                    }
                    if len(mb_pairs) == 1:
                        entry["source_account"] = mb_pairs[0][0]
                    sources.append(entry)
                continue
            entry = {
                "source_channel": channel,
                "source_identifier": identifier.lower() if channel == "gmail" else identifier,
                "total_interactions": local.interaction_counts.get(channel, 0),
                "last_interaction_at": local.last_interaction or None,
            }
            # Only attribute a single unambiguous mailbox when every Gmail candidate of the person
            # has canonical per-account source_artifacts (no unresolved legacy sibling candidate).
            gmail_unresolved = bool(
                gmail_accounts
                and gmail_accounts.has_unresolved_provenance(
                    public_identifier=profile.public_identifier,
                    primary_email=row.get("primary_email"),
                    all_emails=row.get("all_emails"),
                )
            )
            if channel == "gmail" and len(gmail_mailboxes) == 1 and not gmail_unresolved:
                entry["source_account"] = gmail_mailboxes[0][0]
            sources.append(entry)
        emails = ([{"primary_email": local.primary_email.lower(), "display_name": profile.full_name,
                    "total_messages": local.interaction_counts.get("gmail", 0)}]
                  if "gmail" in local.channels and local.primary_email else [])
        profile.__dict__.pop("hydrated_context", None)  # read per batch; it is most of a profile's size
        people[profile.id] = {
            "person_id": profile.id,
            "public_identifier": profile.public_identifier,
            "warmth": warmth.get(profile.public_identifier),
            "profile": {k: v for k, v in vars(profile).items() if k not in ("id", "public_identifier") and v is not None},
            "sources": sources,
            "emails": emails,
            "_ordinals": ordinals(profile.id, row.get("work_experiences")),
            "_gmail_mailboxes": gmail_mailboxes,
        }
    return people


# Index tables a person's documents come from, with the column naming the person.
HASHED_TABLES = (("local_person_profiles", "person_id"), ("local_people_positions", "base_id"),
                 ("local_summaries", "base_id"), ("local_people_education", "base_id"))


def row_hashes(con: Any) -> dict[str, str]:
    """person_id -> one hash over all their index rows, computed inside DuckDB so vectors never reach Python."""
    parts: dict[str, list[str]] = {}
    for table, key in HASHED_TABLES:
        columns = [row[0] for row in con.execute(f"DESCRIBE {table}").fetchall()]
        # Vectors as text are most of the cost; DuckDB's native hash of the list is enough to see a change.
        cells = [f'CAST(hash(t."{c}") AS VARCHAR)' if c == "vector" else f"""coalesce(CAST(t."{c}" AS VARCHAR), '\\N')"""
                 for c in columns]
        row = f"md5(concat_ws(chr(31), {', '.join(cells)}))"
        rows = con.execute(f"""SELECT CAST("{key}" AS VARCHAR), md5(string_agg(h, ',' ORDER BY h))
                               FROM (SELECT "{key}", {row} AS h FROM {table} t) GROUP BY 1""").fetchall()
        for person_id, digest in rows:
            parts.setdefault(person_id, []).append(f"{table}:{digest}")
    return {person_id: "|".join(digests) for person_id, digests in parts.items()}


def fingerprints(con: Any, people: dict[str, dict[str, Any]]) -> dict[str, str]:
    """One hash per person over their index rows and everything else sent about them."""
    ids = tuple(sorted(people))
    index_hashes = row_hashes(con)
    out = {}
    for person_id in ids:
        person = people[person_id]
        extra = json.dumps(
            [
                index_hashes.get(person_id),
                person["sources"],
                person["emails"],
                person["warmth"],
                person.get("_gmail_mailboxes") or [],
            ],
            sort_keys=True,
            default=str,
        )
        out[person_id] = hashlib.sha256(extra.encode()).hexdigest()
    return out


def batch_payload(con: Any, people: dict[str, dict[str, Any]], ids: list[str], hashes: dict[str, str],
                  sent_entities: set[str]) -> dict[str, Any]:
    """One apply body: these people with their documents, and entities not sent earlier in this run."""
    docs: dict[str, dict[str, list[dict[str, Any]]]] = {pid: {} for pid in ids}
    summary_versions: dict[str, str] = {}
    if ids:
        try:
            sum_cols = {row[0] for row in con.execute("DESCRIBE local_summaries").fetchall()}
            if "career_synthesis_version" in sum_cols:
                for pid_val, ver_val in con.execute(
                    'SELECT CAST("base_id" AS VARCHAR), CAST("career_synthesis_version" AS VARCHAR) '
                    'FROM local_summaries WHERE CAST("base_id" AS VARCHAR) = ANY(?) '
                    'AND "career_synthesis_version" IS NOT NULL AND trim(CAST("career_synthesis_version" AS VARCHAR)) <> \'\'',
                    [list(ids)],
                ).fetchall():
                    if pid_val and ver_val:
                        summary_versions[str(pid_val)] = str(ver_val)
        except Exception:
            pass
    for logical, cloud in PERSON_DOCS.items():
        for doc in local_index.namespace_rows(con, logical, tuple(ids), {}, "", frozenset()):
            pid = str(doc.get("base_id") or doc.get("person_id") or doc.get("id"))
            if pid not in docs:
                continue
            if isinstance(doc.get("vector"), (list, tuple)):
                doc["vector"] = pack_vector(doc["vector"])
            if logical == "summaries" and pid in summary_versions:
                doc["career_synthesis_version"] = summary_versions[pid]
            if logical == "people":
                ordinal = people[pid]["_ordinals"].get(str(doc["id"]))
                if ordinal is None:
                    continue
                doc["ordinal"] = ordinal
            docs[pid].setdefault(cloud, []).append(doc)
    entities: dict[str, list[dict[str, Any]]] = {}
    for logical in ("companies", "schools"):
        wanted = sorted({eid for eids in local_index.entity_ids_by_person(con, logical, ids).values() for eid in eids}
                        - sent_entities)
        rows = local_index.namespace_rows(con, logical, tuple(wanted), {}, "", frozenset()) if wanted else []
        for row in rows:
            if isinstance(row.get("vector"), (list, tuple)):
                row["vector"] = pack_vector(row["vector"])
        entities[logical] = rows
    hydrated = dict(con.execute("SELECT person_id, hydrated_context FROM local_person_profiles WHERE CAST(person_id AS VARCHAR) = ANY(?)",
                                [list(ids)]).fetchall())
    out = []
    for pid in ids:
        person = {k: v for k, v in people[pid].items() if not k.startswith("_")}
        context = hydrated.get(pid)
        if isinstance(context, str) and context:
            person["profile"] = {**person["profile"], "hydrated_context": context}
        out.append({**person, "hash": hashes[pid], "docs": docs[pid]})
    return {
        "people": out,
        "companies": entities["companies"],
        "schools": entities["schools"],
    }


def pack_vector(vector: Any) -> str:
    """base64 little-endian float32: 8 KB for 1536 dims instead of ~30 KB of JSON numbers."""
    floats = array.array("f", vector)  # DuckDB hands back floats; converting one by one was most of the build
    if sys.byteorder != "little":
        floats.byteswap()
    return base64.b64encode(floats.tobytes()).decode()


def encode(body: dict[str, Any]) -> bytes:
    return gzip.compress(json.dumps(body, default=str, separators=(",", ":")).encode(), compresslevel=1)


def call_with_retry(api: Api, path: str, data: bytes, log: Callable[[str], None]) -> dict[str, Any]:
    """Retry network errors, timeouts, 429 and 5xx with backoff; anything else is raised at once."""
    for attempt in range(RETRIES):
        try:
            return api(path, data)
        except urllib.error.HTTPError as exc:
            if exc.code != 429 and exc.code < 500 or attempt == RETRIES - 1:
                raise
            log(f"cloud answered {exc.code}; retrying")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            if attempt == RETRIES - 1:
                raise
            log(f"network error ({type(exc).__name__}); retrying")
        time.sleep(2 ** (attempt + 1))
    raise AssertionError("unreachable")


def http_api(root: Path) -> Api:
    from packs.powerset.primitives.pull_runtime_keys import pull_runtime_keys

    env_file = root / ".env"
    base = pull_runtime_keys.api_base(env_file)

    def call(path: str, data: bytes) -> dict[str, Any]:
        request = urllib.request.Request(base + path, data=data, method="POST", headers={
            "Authorization": f"Bearer {pull_runtime_keys.bearer_token(env_file)}",
            "Content-Type": "application/json", "Content-Encoding": "gzip"})
        with urllib.request.urlopen(request, timeout=300) as response:
            return json.loads(response.read() or b"{}")
    return call


def sync(root: Path, api: Api, *, dry_run: bool = False, log: Callable[[str], None] = print) -> dict[str, Any]:
    started = time.monotonic()
    data_root = root / ".powerpacks"
    if not dry_run:
        # Drain any pending local suppressions (Delete/Skip/Unsuppress) to the cloud before diffing.
        try:
            drain_pending_suppressions(
                root,
                poster=lambda path, body: call_with_retry(api, path, encode(body), log),
            )
        except Exception as exc:  # noqa: BLE001 - non-fatal if remote lacks /suppress during rollout
            log(f"suppression outbox drain skipped ({type(exc).__name__}: {exc})")
    con = duckdb.connect(str(root / INDEX_RELATIVE), read_only=True)
    try:
        store_db = data_root / STORE_RELATIVE_PATH
        sup_idx = load_suppression_index(data_root, kinds=("delete", "skip"))
        people = read_people(
            con,
            read_warmth(store_db),
            gmail_accounts=load_gmail_contact_accounts(data_root),
            hidden_slugs=read_hidden_slugs(store_db, data_root=data_root),
            suppressions=sup_idx,
        )
        hashes = fingerprints(con, people)
        read_seconds = time.monotonic() - started
        plan = call_with_retry(api, "/v2/network-sync/diff", encode({"hashes": hashes}), log)
        upsert, remove = plan["upsert"], plan["remove"]
        summary: dict[str, Any] = {"people": len(people), "upsert": len(upsert), "remove": len(remove),
                                   "read_seconds": round(read_seconds, 2), "dry_run": dry_run}
        if dry_run:
            return summary
        totals: dict[str, int] = {"batches": 0, "bytes_sent": 0}
        sent: set[str] = set()
        queue = [upsert[i:i + BATCH_PEOPLE] for i in range(0, len(upsert), BATCH_PEOPLE)]
        pending_removals = list(remove)
        while queue or pending_removals:
            ids = queue.pop(0) if queue else []
            body = batch_payload(con, people, ids, hashes, sent) if ids else {"people": [], "companies": [], "schools": []}
            body["removed"], pending_removals = pending_removals, []
            data = encode(body)
            if len(data) > MAX_BATCH_GZ and len(ids) > 1:
                queue[:0] = [ids[:len(ids) // 2], ids[len(ids) // 2:]]
                pending_removals = body["removed"]
                continue
            try:
                result = call_with_retry(api, "/v2/network-sync/apply", data, log)
            except urllib.error.HTTPError as exc:
                if exc.code == 413 and len(ids) > 1:
                    queue[:0] = [ids[:len(ids) // 2], ids[len(ids) // 2:]]
                    pending_removals = body["removed"]
                    log(f"cloud answered 413 for {len(ids)} people; halving batch")
                    continue
                raise
            sent.update(str(row["id"]) for row in body["companies"] + body["schools"])
            for key, value in result.items():
                totals[key] = totals.get(key, 0) + int(value or 0)
            totals["batches"] += 1
            totals["bytes_sent"] += len(data)
            log(f"synced {totals['batches']} batches, {len(queue)} queued")
        return {**summary, **totals, "seconds": round(time.monotonic() - started, 2)}
    finally:
        con.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--dry-run", action="store_true", help="Ask the cloud what would change; write nothing.")
    args = parser.parse_args(argv)
    print(json.dumps(sync(args.root, http_api(args.root), dry_run=args.dry_run, log=lambda m: print(m, file=sys.stderr))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
