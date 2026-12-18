"""SQLite schema and connection helpers for Powerpacks Memory v2 (memory_v2.sqlite)."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from packs.memory.paths import db_path, memory_dir

SCHEMA_VERSION = "1"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS watermarks (
    source TEXT PRIMARY KEY,
    cursor TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS entities (
    parent_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    aliases_json TEXT NOT NULL DEFAULT '[]',
    aliases_text TEXT NOT NULL DEFAULT '',
    emails_json TEXT NOT NULL DEFAULT '[]',
    phones_json TEXT NOT NULL DEFAULT '[]',
    linkedin_url TEXT NOT NULL DEFAULT '',
    public_identifier TEXT NOT NULL DEFAULT '',
    headline TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    company TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    school TEXT NOT NULL DEFAULT '',
    warmth REAL NOT NULL DEFAULT 0.0,
    relationship_kind TEXT NOT NULL DEFAULT '',
    labels_json TEXT NOT NULL DEFAULT '[]',
    labels_text TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    summary TEXT NOT NULL DEFAULT '',
    facts_text TEXT NOT NULL DEFAULT '',
    thread_count INTEGER NOT NULL DEFAULT 0,
    two_way_threads INTEGER NOT NULL DEFAULT 0,
    last_interaction_at TEXT NOT NULL DEFAULT '',
    channels_json TEXT NOT NULL DEFAULT '[]',
    has_logbook INTEGER NOT NULL DEFAULT 0,
    logbook_slug TEXT NOT NULL DEFAULT '',
    fingerprint TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_entities_norm_name ON entities(normalized_name);
CREATE INDEX IF NOT EXISTS idx_entities_warmth ON entities(warmth DESC, two_way_threads DESC);

CREATE VIRTUAL TABLE IF NOT EXISTS entity_fts USING fts5(
    parent_id UNINDEXED,
    display_name,
    aliases_text,
    title_company,
    labels_tags,
    summary_facts,
    tokenize='porter unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS entity_facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    parent_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    text TEXT NOT NULL,
    event_date TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'deep_context'
);

CREATE INDEX IF NOT EXISTS idx_entity_facts_parent ON entity_facts(parent_id);

CREATE TABLE IF NOT EXISTS entity_identifiers (
    kind TEXT NOT NULL,
    normalized_value TEXT NOT NULL,
    parent_id TEXT NOT NULL,
    PRIMARY KEY (kind, normalized_value, parent_id)
);

CREATE INDEX IF NOT EXISTS idx_entity_identifiers_lookup ON entity_identifiers(kind, normalized_value);
CREATE INDEX IF NOT EXISTS idx_entity_identifiers_parent ON entity_identifiers(parent_id);

CREATE TABLE IF NOT EXISTS entity_labels (
    parent_id TEXT NOT NULL,
    label TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'person_labels',
    PRIMARY KEY (parent_id, label)
);

CREATE INDEX IF NOT EXISTS idx_entity_labels_label ON entity_labels(label, parent_id);

CREATE TABLE IF NOT EXISTS threads (
    thread_id TEXT PRIMARY KEY,
    channel TEXT NOT NULL,
    source_key TEXT NOT NULL,
    window_start TEXT NOT NULL DEFAULT '',
    window_end TEXT NOT NULL DEFAULT '',
    subject TEXT NOT NULL DEFAULT '',
    participants_json TEXT NOT NULL DEFAULT '[]',
    participants_text TEXT NOT NULL DEFAULT '',
    snippet TEXT NOT NULL DEFAULT '',
    body_excerpt TEXT NOT NULL DEFAULT '',
    message_count INTEGER NOT NULL DEFAULT 0,
    sent_count INTEGER NOT NULL DEFAULT 0,
    is_two_way INTEGER NOT NULL DEFAULT 0,
    is_automated INTEGER NOT NULL DEFAULT 0,
    first_at TEXT NOT NULL DEFAULT '',
    last_at TEXT NOT NULL DEFAULT '',
    max_source_id INTEGER NOT NULL DEFAULT 0,
    gmail_thread_id TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_threads_channel_last ON threads(channel, last_at DESC);
CREATE INDEX IF NOT EXISTS idx_threads_auto_last ON threads(is_automated, last_at DESC);
CREATE INDEX IF NOT EXISTS idx_threads_auto_twoway_last ON threads(is_automated, is_two_way DESC, last_at DESC);
CREATE INDEX IF NOT EXISTS idx_threads_channel_auto_last ON threads(channel, is_automated, is_two_way DESC, last_at DESC);
CREATE INDEX IF NOT EXISTS idx_threads_last ON threads(last_at DESC);

CREATE VIRTUAL TABLE IF NOT EXISTS threads_fts USING fts5(
    thread_id UNINDEXED,
    subject,
    participants_text,
    body_text,
    tokenize='porter unicode61 remove_diacritics 2'
);

CREATE VIRTUAL TABLE IF NOT EXISTS threads_auto_fts USING fts5(
    thread_id UNINDEXED,
    subject,
    participants_text,
    body_text,
    tokenize='porter unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS thread_people (
    thread_id TEXT NOT NULL,
    parent_id TEXT NOT NULL,
    PRIMARY KEY (thread_id, parent_id)
);

CREATE INDEX IF NOT EXISTS idx_thread_people_parent ON thread_people(parent_id, thread_id);
"""


def open_write(root: Path) -> sqlite3.Connection:
    """Open or initialize ``memory_v2.sqlite`` with fast batched-build pragmas."""
    folder = memory_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    path = db_path(root)
    conn = sqlite3.connect(str(path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA cache_size = -65536")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA_SQL)
    conn.execute("INSERT INTO entity_fts(entity_fts, rank) VALUES ('rank', 'bm25(0.0, 12.0, 8.0, 5.0, 4.0, 2.0)')")
    conn.execute("INSERT INTO threads_fts(threads_fts, rank) VALUES ('rank', 'bm25(0.0, 6.0, 4.0, 2.0)')")
    conn.execute("INSERT INTO threads_auto_fts(threads_auto_fts, rank) VALUES ('rank', 'bm25(0.0, 6.0, 4.0, 2.0)')")
    conn.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
        (SCHEMA_VERSION,),
    )
    conn.commit()
    return conn


def open_read(root: Path) -> sqlite3.Connection:
    """Open an existing ``memory_v2.sqlite`` strictly read-only."""
    path = db_path(root)
    if not path.is_file():
        raise FileNotFoundError(f"Memory index has not been built yet: {path}")
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    conn.execute("PRAGMA temp_store = MEMORY")
    conn.execute("PRAGMA cache_size = -32768")
    return conn


def read_stats(root: Path) -> dict[str, Any] | None:
    """Read compact index stats from ``memory_v2.sqlite`` in O(1) without writing."""
    path = db_path(root)
    if not path.is_file():
        return None
    try:
        conn = open_read(root)
        try:
            meta = {str(r["key"]): str(r["value"]) for r in conn.execute("SELECT key, value FROM meta")}
            entities = int(conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0])
            threads = int(conn.execute("SELECT COUNT(*) FROM threads").fetchone()[0])
            automated = int(
                conn.execute("SELECT COUNT(*) FROM threads WHERE is_automated = 1").fetchone()[0]
            )
            facts = int(conn.execute("SELECT COUNT(*) FROM entity_facts").fetchone()[0])
            by_channel = {
                str(r["channel"]): int(r["cnt"])
                for r in conn.execute("SELECT channel, COUNT(*) AS cnt FROM threads GROUP BY channel")
            }
            wal = Path(str(path) + "-wal")
            size = path.stat().st_size + (wal.stat().st_size if wal.is_file() else 0)
            build_secs = float(meta.get("build_seconds", "0") or 0.0)
            return {
                "schema_version": meta.get("schema_version", SCHEMA_VERSION),
                "entities": entities,
                "threads": threads,
                "human_threads": max(0, threads - automated),
                "automated_threads": automated,
                "facts": facts,
                "channels": by_channel,
                "db_bytes": size,
                "built_at": meta.get("built_at", ""),
                "build_seconds": round(build_secs, 2),
                "complete": meta.get("complete", "0") == "1",
            }
        finally:
            conn.close()
    except (sqlite3.Error, OSError):
        return None


def get_watermark(conn: sqlite3.Connection, source: str) -> str:
    row = conn.execute("SELECT cursor FROM watermarks WHERE source = ?", (source,)).fetchone()
    return str(row["cursor"]) if row else ""


def set_watermark(conn: sqlite3.Connection, source: str, cursor: str, updated_at: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO watermarks(source, cursor, updated_at) VALUES (?, ?, ?)",
        (source, cursor, updated_at),
    )


def reset_all_tables(conn: sqlite3.Connection) -> None:
    """Clear all indexed content for a clean full rebuild."""
    conn.executescript(
        """
        DELETE FROM entity_fts;
        DELETE FROM entity_facts;
        DELETE FROM entity_identifiers;
        DELETE FROM entity_labels;
        DELETE FROM entities;
        DELETE FROM threads_fts;
        DELETE FROM threads_auto_fts;
        DELETE FROM thread_people;
        DELETE FROM threads;
        DELETE FROM watermarks;
        """
    )
    conn.commit()
