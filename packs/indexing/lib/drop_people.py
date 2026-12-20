"""Take people out of the local search index without a rebuild.

The People page's Delete hides a family in the store; the index is rebuilt from the store only on the next
refresh, and the cloud copy follows the index on the next sync. `drop_people` removes the family's LinkedIn
person from every person table of the index right away, on a copy that then replaces it (as the download does).

Changelog:
  2026-11-24: created; Delete on the People page reaches search at once.
"""
from __future__ import annotations

import shutil
from contextlib import closing
from pathlib import Path

import duckdb

INDEX_RELATIVE = Path("search-index/local-search.duckdb")  # under the data root (.powerpacks)


def drop_people_report(
    db: Path,
    slugs: set[str],
    *,
    person_ids: set[str] | None = None,
) -> tuple[int, int]:
    """Remove the matching people from every table with a person_id (views follow them).

    Matches LinkedIn profiles by lowercase ``public_identifier`` in ``slugs`` and non-LinkedIn
    profiles by ``person_id`` in ``person_ids``. Returns ``(total_dropped, cloud_dropped)`` where
    ``cloud_dropped`` counts removed rows that carried a LinkedIn slug (the rows cloud sync tracks).
    An index holding none of them is left untouched.
    """
    clean_slugs = sorted({s.strip().lower() for s in slugs if s and s.strip()})
    clean_ids = sorted({pid.strip() for pid in (person_ids or set()) if pid and pid.strip()})
    if (not clean_slugs and not clean_ids) or not db.exists():
        return 0, 0
    clauses: list[str] = []
    params: list[object] = []
    if clean_slugs:
        clauses.append("lower(public_identifier) IN (SELECT unnest(?))")
        params.append(clean_slugs)
    if clean_ids:
        clauses.append("CAST(person_id AS VARCHAR) IN (SELECT unnest(?))")
        params.append(clean_ids)
    with closing(duckdb.connect(str(db), read_only=True)) as conn:
        matched = conn.execute(
            f"SELECT CAST(person_id AS VARCHAR), COALESCE(public_identifier, '') "
            f"FROM local_person_profiles WHERE {' OR '.join(clauses)}",
            params,
        ).fetchall()
    if not matched:
        return 0, 0
    ids = [row[0] for row in matched]
    cloud_dropped = sum(1 for _, slug in matched if str(slug or "").strip())
    working = db.with_name(db.name + ".tmp")
    shutil.copyfile(db, working)
    with closing(duckdb.connect(str(working))) as conn:
        tables = [row[0] for row in conn.execute(
            "SELECT table_name FROM information_schema.columns JOIN information_schema.tables USING (table_schema, table_name) "
            "WHERE column_name = 'person_id' AND table_type = 'BASE TABLE' ORDER BY table_name").fetchall()]
        for table in tables:
            conn.execute(f'DELETE FROM "{table}" WHERE CAST(person_id AS VARCHAR) IN (SELECT unnest(?))', [ids])
    working.replace(db)
    return len(ids), cloud_dropped


def drop_people(db: Path, slugs: set[str], *, person_ids: set[str] | None = None) -> int:
    """Remove the people with these LinkedIn slugs (or local person_ids) from every table with a person_id.
    Returns how many profiles went; an index that holds none of them is left untouched."""
    return drop_people_report(db, slugs, person_ids=person_ids)[0]
