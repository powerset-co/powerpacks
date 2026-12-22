"""Take people out of the local search index without a rebuild.

The People page's Delete and Skip remove people from search right away, on a uniquely named
copy under an inter-process file lock that then atomically replaces `local-search.duckdb`.
Matches across LinkedIn slugs, local/cloud person_ids, emails, and phones so ID drift or
handle renames cannot leave ghosts behind.

Changelog:
  2026-12-21: add inter-process flock, unique temp files, email/phone matching, and
              `drop_suppressed_from_duckdb` for post-Modal-download and real-time scrubbing.
  2026-11-24: created; Delete on the People page reaches search at once.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Iterable, Iterator

import duckdb

INDEX_RELATIVE = Path("search-index/local-search.duckdb")  # under the data root (.powerpacks)
LOCK_SUFFIX = ".lock"


@contextmanager
def duckdb_write_lock(db: Path) -> Iterator[None]:
    """Serialize atomic replacements of `local-search.duckdb` across web server and refresh processes."""
    lock_path = db.with_name(f".{db.name}{LOCK_SUFFIX}")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _norm_emails(values: Iterable[str] | None) -> set[str]:
    out: set[str] = set()
    for raw in values or ():
        s = str(raw or "").strip().lower()
        if "@" in s:
            out.add(s)
    return out


def _norm_phone_digits(values: Iterable[str] | None) -> set[str]:
    out: set[str] = set()
    for raw in values or ():
        digits = re.sub(r"\D+", "", str(raw or ""))
        if digits:
            out.add(digits)
    return out


def _extract_list_values(raw: object) -> list[str]:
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


def _matching_rows(
    conn: duckdb.DuckDBPyConnection,
    clean_slugs: list[str],
    clean_ids: list[str],
    clean_emails: set[str],
    clean_phone_digits: set[str],
) -> list[tuple[str, str]]:
    cols = {
        str(row[0])
        for row in conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'main' AND table_name = 'local_person_profiles'"
        ).fetchall()
    }
    if not cols or "person_id" not in cols:
        return []

    matched_by_id: dict[str, str] = {}
    clauses: list[str] = []
    params: list[object] = []
    if clean_slugs and "public_identifier" in cols:
        clauses.append("lower(public_identifier) IN (SELECT unnest(?))")
        params.append(clean_slugs)
    if clean_ids:
        clauses.append("lower(CAST(person_id AS VARCHAR)) IN (SELECT unnest(?))")
        params.append(clean_ids)
        if "base_id" in cols:
            clauses.append("lower(CAST(base_id AS VARCHAR)) IN (SELECT unnest(?))")
            params.append(clean_ids)
        if "id" in cols:
            clauses.append("lower(CAST(id AS VARCHAR)) IN (SELECT unnest(?))")
            params.append(clean_ids)

    pub_expr = "COALESCE(public_identifier, '')" if "public_identifier" in cols else "''"
    if clauses:
        for pid, slug in conn.execute(
            f"SELECT CAST(person_id AS VARCHAR), {pub_expr} FROM local_person_profiles WHERE {' OR '.join(clauses)}",
            params,
        ).fetchall():
            matched_by_id[str(pid)] = str(slug or "")

    # Match by email / phone when provided (covers ID drift and slug renames).
    extra_cols = [c for c in ("primary_email", "all_emails", "primary_phone", "all_phones") if c in cols]
    if (clean_emails or clean_phone_digits) and extra_cols:
        select_exprs = [f"CAST(person_id AS VARCHAR)", pub_expr, *extra_cols]
        for row in conn.execute(f"SELECT {', '.join(select_exprs)} FROM local_person_profiles").fetchall():
            pid = str(row[0])
            if pid in matched_by_id:
                continue
            slug = str(row[1] or "")
            vals = dict(zip(extra_cols, row[2:]))
            hit = False
            if clean_emails:
                for candidate in [vals.get("primary_email"), *_extract_list_values(vals.get("all_emails"))]:
                    if str(candidate or "").strip().lower() in clean_emails:
                        hit = True
                        break
            if not hit and clean_phone_digits:
                for candidate in [vals.get("primary_phone"), *_extract_list_values(vals.get("all_phones"))]:
                    digits = re.sub(r"\D+", "", str(candidate or ""))
                    if digits and digits in clean_phone_digits:
                        hit = True
                        break
            if hit:
                matched_by_id[pid] = slug

    return list(matched_by_id.items())


def drop_people_report(
    db: Path,
    slugs: set[str],
    *,
    person_ids: set[str] | None = None,
    emails: set[str] | None = None,
    phones: set[str] | None = None,
    use_lock: bool = True,
) -> tuple[int, int]:
    """Remove matching people from every table with a person_id (views follow them).

    Matches LinkedIn profiles by lowercase ``public_identifier`` in ``slugs``, any profile by
    ``person_id`` in ``person_ids``, and fallback contact fields by ``emails`` / ``phones``.
    Returns ``(total_dropped, cloud_dropped)`` where ``cloud_dropped`` counts removed rows that
    carried a LinkedIn slug. An index holding none of them is left untouched.
    """
    clean_slugs = sorted({s.strip().lower() for s in slugs if s and s.strip()})
    clean_ids = sorted({pid.strip().lower() for pid in (person_ids or set()) if pid and pid.strip()})
    clean_emails = _norm_emails(emails)
    clean_phone_digits = _norm_phone_digits(phones)
    if not (clean_slugs or clean_ids or clean_emails or clean_phone_digits) or not db.exists():
        return 0, 0

    def _run() -> tuple[int, int]:
        if not db.exists():
            return 0, 0
        with closing(duckdb.connect(str(db), read_only=True)) as conn:
            matched = _matching_rows(conn, clean_slugs, clean_ids, clean_emails, clean_phone_digits)
        if not matched:
            return 0, 0
        ids = [row[0] for row in matched]
        cloud_dropped = sum(1 for _, slug in matched if str(slug or "").strip())
        fd, tmp_name = tempfile.mkstemp(prefix=f".{db.name}.", suffix=".tmp", dir=str(db.parent))
        os.close(fd)
        working = Path(tmp_name)
        try:
            shutil.copyfile(db, working)
            with closing(duckdb.connect(str(working))) as conn:
                tables = [
                    row[0]
                    for row in conn.execute(
                        "SELECT table_name FROM information_schema.columns "
                        "JOIN information_schema.tables USING (table_schema, table_name) "
                        "WHERE column_name = 'person_id' AND table_type = 'BASE TABLE' ORDER BY table_name"
                    ).fetchall()
                ]
                for table in tables:
                    conn.execute(
                        f'DELETE FROM "{table}" WHERE CAST(person_id AS VARCHAR) IN (SELECT unnest(?))',
                        [ids],
                    )
            working.replace(db)
        except Exception:
            working.unlink(missing_ok=True)
            raise
        return len(ids), cloud_dropped

    if use_lock:
        with duckdb_write_lock(db):
            return _run()
    return _run()


def drop_people(
    db: Path,
    slugs: set[str],
    *,
    person_ids: set[str] | None = None,
    emails: set[str] | None = None,
    phones: set[str] | None = None,
) -> int:
    """Remove matching people from every table with a person_id. Returns how many profiles went."""
    return drop_people_report(db, slugs, person_ids=person_ids, emails=emails, phones=phones)[0]


def drop_suppressed_from_duckdb(
    data_root: Path,
    db: Path | None = None,
    *,
    use_lock: bool = True,
) -> tuple[int, int]:
    """Drop every actively deleted or skipped person (from suppressions.sqlite + deep-context-v2.sqlite) from DuckDB."""
    from packs.indexing.lib.identity import stable_person_id_from_key
    from packs.ingestion.primitives.deep_context_v2.db.store import STORE_RELATIVE_PATH
    from packs.ingestion.primitives.privacy.suppressions import load_suppression_index
    from packs.ingestion.schemas.people_schema import extract_public_identifier

    target_db = db or (data_root / INDEX_RELATIVE)
    if not target_db.exists():
        return 0, 0

    idx = load_suppression_index(data_root, kinds=("delete", "skip"))
    slugs: set[str] = set(idx.slugs)
    person_ids: set[str] = set(idx.person_ids)
    emails: set[str] = set(idx.emails)
    phones: set[str] = set(idx.phones)

    store_db = data_root / STORE_RELATIVE_PATH
    if store_db.is_file():
        try:
            with closing(sqlite3.connect(f"file:{store_db}?mode=ro", uri=True, timeout=2.0)) as conn:
                objs = {
                    str(r[0])
                    for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')").fetchall()
                }
                hidden_selects: list[str] = []
                if "deleted_parents" in objs:
                    hidden_selects.append("SELECT parent_id FROM deleted_parents")
                if "current_worth" in objs:
                    hidden_selects.append("SELECT parent_id FROM current_worth WHERE worth = 'no'")
                if hidden_selects:
                    hidden_sql = " UNION ".join(hidden_selects)
                    hidden_parents = [str(r[0]) for r in conn.execute(hidden_sql).fetchall() if r[0]]
                    for pid in hidden_parents:
                        person_ids.add(stable_person_id_from_key(f"id:{pid}").lower())
                    if "current_profile" in objs:
                        for (pkey,) in conn.execute(
                            f"SELECT profile_key FROM current_profile "
                            f"WHERE profile_key IS NOT NULL AND parent_id IN ({hidden_sql})"
                        ).fetchall():
                            s = extract_public_identifier(str(pkey))
                            if s:
                                slugs.add(s.lower())
        except sqlite3.Error:
            pass

    return drop_people_report(
        target_db,
        slugs,
        person_ids=person_ids,
        emails=emails,
        phones=phones,
        use_lock=use_lock,
    )
