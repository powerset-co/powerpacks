#!/usr/bin/env python3
"""Jonathan-scale benchmark for Powerpacks Memory v2.

Generates a realistic synthetic dataset (default: 23,000 people + 200,000 emails,
configurable up to 838,000+ emails with --emails 838000) inside a temp directory,
then measures:
- O(1) first-visit source probe latency
- Full build time & resulting SQLite size
- Incremental update time (+50 new emails)
- p50 / p95 search latency across 10 diverse queries
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
import sqlite3
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packs.memory import SourcePaths, build_memory, db_path, get_status, search_memory  # noqa: E402
from packs.memory.paths import clear_probe_cache  # noqa: E402

FIRST_NAMES = [
    "Annmay", "Patrick", "Elena", "David", "Sarah", "Michael", "Rachel", "Daniel", "Priya", "Marcus",
    "Olivia", "Kevin", "Hannah", "Alex", "Maya", "Lucas", "Claire", "Nathan", "Sofia", "Ethan",
]
LAST_NAMES = [
    "Yang", "Lin", "Rivera", "Chen", "Patel", "Kim", "O'Brien", "Miller", "Gupta", "Brooks",
    "Zhang", "Garcia", "Nguyen", "Taylor", "Anderson", "Shah", "Cohen", "Park", "Ross", "Bennett",
]
COMPANIES = [
    "Stripe", "OpenAI", "Anthropic", "Sequoia Capital", "Benchmark", "Helix Therapeutics",
    "Redwood Ventures", "Figma", "Linear", "Databricks", "Summit Family Office", "Acme Robotics",
    "Scale AI", "Rippling", "Plaid", "Ramp", "Retool", "Anduril", "Brex", "Vercel",
]
TITLES = [
    "Software Engineer", "Staff Engineer", "CEO & Founder", "Managing Partner", "VP Engineering",
    "Product Manager", "Principal", "Head of AI", "Research Scientist", "Angel Investor",
]
TOPICS = [
    "Series A biotech founder fundraising and protein folding",
    "Stripe payments infrastructure and fintech compliance",
    "Kyoto architecture trip and December ryokan booking",
    "Fund II LP commitment and quarterly portfolio update",
    "Recruiting senior distributed systems engineers in San Francisco",
    "Enterprise GTM strategy and outbound sales conversion",
    "AI agent evaluation harness and local SQLite performance",
    "Seed round term sheet and board governance",
]


def _generate_dc(path: Path, n_people: int) -> list[tuple[str, str]]:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=OFF")
    conn.executescript(
        """
        CREATE TABLE owner (owner_key TEXT PRIMARY KEY, payload_json TEXT NOT NULL, content_fingerprint TEXT NOT NULL, projected_at TEXT NOT NULL);
        CREATE TABLE deleted_parents (parent_id TEXT PRIMARY KEY, deleted_at TEXT NOT NULL);
        CREATE TABLE candidates (candidate_id TEXT PRIMARY KEY, display_name TEXT NOT NULL, is_owner INTEGER NOT NULL DEFAULT 0, import_json TEXT NOT NULL DEFAULT '{}', imported_at TEXT NOT NULL DEFAULT '2026-01-01T00:00:00Z');
        CREATE TABLE candidate_parent (seq INTEGER PRIMARY KEY AUTOINCREMENT, candidate_id TEXT NOT NULL, parent_id TEXT NOT NULL, reason TEXT NOT NULL DEFAULT 'singleton', verdict_ref TEXT, created_at TEXT NOT NULL DEFAULT '2026-01-01T00:00:00Z');
        CREATE TABLE candidate_names (candidate_id TEXT NOT NULL, name TEXT NOT NULL, PRIMARY KEY (candidate_id, name));
        CREATE TABLE candidate_identifiers (candidate_id TEXT NOT NULL, kind TEXT NOT NULL, normalized_value TEXT NOT NULL, display_value TEXT NOT NULL, PRIMARY KEY (candidate_id, kind, normalized_value));
        CREATE TABLE facts (candidate_id TEXT PRIMARY KEY, facts_json TEXT NOT NULL, input_fingerprint TEXT NOT NULL DEFAULT 'fp', model TEXT NOT NULL DEFAULT 'test', reasoning_effort TEXT NOT NULL DEFAULT 'low', synthesized_at TEXT NOT NULL DEFAULT '2026-10-01T00:00:00Z');
        CREATE TABLE person_labels (candidate_id TEXT PRIMARY KEY, public_identifier TEXT NOT NULL DEFAULT '', full_name TEXT NOT NULL DEFAULT '', worth TEXT NOT NULL DEFAULT 'yes', flag TEXT NOT NULL DEFAULT '', labels_json TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT '2026-10-01T00:00:00Z');
        CREATE TABLE person_tags (candidate_id TEXT PRIMARY KEY, tags TEXT NOT NULL DEFAULT '', relationship_kind TEXT, name TEXT, name_updated_at TEXT, note TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL DEFAULT '2026-10-01T00:00:00Z');
        CREATE TABLE families (parent_id TEXT PRIMARY KEY, public_identifier TEXT NOT NULL DEFAULT '', linkedin_url TEXT NOT NULL DEFAULT '', name TEXT NOT NULL, headline TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '', company TEXT NOT NULL DEFAULT '', location TEXT NOT NULL DEFAULT '', profile_picture_url TEXT NOT NULL DEFAULT '', source_channels TEXT NOT NULL DEFAULT '', interaction_counts TEXT NOT NULL DEFAULT '{}', last_interaction TEXT NOT NULL DEFAULT '', relationship_kind TEXT NOT NULL DEFAULT '', warmth REAL, labels TEXT NOT NULL DEFAULT '[]', tags TEXT NOT NULL DEFAULT '[]', is_owner INTEGER NOT NULL DEFAULT 0);
        """
    )
    conn.execute(
        "INSERT INTO owner VALUES ('owner', ?, 'fp', '2026-10-01T00:00:00Z')",
        (json.dumps({"name": "Jonathan Owner", "emails": ["owner@bench.test"]}),),
    )

    rng = random.Random(42)
    contacts: list[tuple[str, str]] = []
    fam_rows = []
    cand_rows = []
    cp_rows = []
    id_rows = []
    fact_rows = []
    lbl_rows = []
    tag_rows = []

    for i in range(n_people):
        pid = f"p{i}"
        cid = f"c{i}"
        fn = FIRST_NAMES[i % len(FIRST_NAMES)]
        ln = LAST_NAMES[(i // len(FIRST_NAMES)) % len(LAST_NAMES)]
        name = f"{fn} {ln}" if i < 400 else f"{fn} {ln} {i}"
        comp = COMPANIES[i % len(COMPANIES)]
        title = TITLES[i % len(TITLES)]
        email = f"person{i}@{comp.lower().replace(' ', '')}.example.com"
        warmth = round(rng.uniform(0.2, 3.9), 2)
        labels = []
        tags = []
        rk = "acquaintance"
        if i % 250 == 0:
            labels.append("is_family")
            rk = "family"
        if i % 80 == 0:
            labels.append("is_investor")
            tags.append("lp")
        if i % 25 == 0:
            labels.append("is_founder")
        if i % 40 == 0:
            labels.append("is_close_friend")
            rk = "close_friend"

        fam_rows.append((pid, f"slug-{i}", f"https://linkedin.com/in/slug-{i}", name, f"{title} at {comp}", title, comp, "San Francisco, CA", "2026-12-01T10:00:00Z", rk, warmth, json.dumps(labels), json.dumps(tags)))
        cand_rows.append((cid, name))
        cp_rows.append((cid, pid))
        id_rows.append((cid, "email", email, email))
        if i % 3 == 0:
            fact_rows.append((cid, json.dumps({"canonical_name": name, "relationship_to_owner": f"Worked together on {TOPICS[i % len(TOPICS)]}", "topics": [TOPICS[i % len(TOPICS)]]})))
        if labels:
            lbl_rows.append((cid, name, json.dumps({k: 0.9 for k in labels} | {"warmth": warmth})))
        if tags:
            tag_rows.append((cid, "|".join(tags), rk, ""))
        if i < 2500:
            contacts.append((name, email))

    conn.executemany(
        "INSERT INTO families (parent_id, public_identifier, linkedin_url, name, headline, title, company, location, last_interaction, relationship_kind, warmth, labels, tags) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        fam_rows,
    )
    conn.executemany("INSERT INTO candidates (candidate_id, display_name) VALUES (?,?)", cand_rows)
    conn.executemany("INSERT INTO candidate_parent (candidate_id, parent_id) VALUES (?,?)", cp_rows)
    conn.executemany("INSERT INTO candidate_identifiers (candidate_id, kind, normalized_value, display_value) VALUES (?,?,?,?)", id_rows)
    conn.executemany("INSERT INTO facts (candidate_id, facts_json) VALUES (?,?)", fact_rows)
    conn.executemany("INSERT INTO person_labels (candidate_id, full_name, labels_json) VALUES (?,?,?)", lbl_rows)
    conn.executemany("INSERT INTO person_tags (candidate_id, tags, relationship_kind, note) VALUES (?,?,?,?)", tag_rows)
    conn.commit()
    conn.close()
    return contacts


def _generate_msgvault(path: Path, n_emails: int, contacts: list[tuple[str, str]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=OFF")
    conn.executescript(
        """
        CREATE TABLE sources (id INTEGER PRIMARY KEY, source_type TEXT NOT NULL, identifier TEXT NOT NULL);
        CREATE TABLE labels (id INTEGER PRIMARY KEY, source_id INTEGER, name TEXT NOT NULL, system_role TEXT);
        CREATE TABLE participants (id INTEGER PRIMARY KEY, email_address TEXT, display_name TEXT);
        CREATE TABLE conversations (id INTEGER PRIMARY KEY, source_id INTEGER, source_conversation_id TEXT, conversation_type TEXT, title TEXT);
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY,
            conversation_id INTEGER NOT NULL,
            source_id INTEGER NOT NULL,
            sender_id INTEGER,
            is_from_me INTEGER DEFAULT 0,
            list_id TEXT,
            sent_at TEXT,
            received_at TEXT,
            subject TEXT,
            snippet TEXT,
            deleted_at TEXT,
            deleted_from_source_at TEXT
        );
        CREATE TABLE message_bodies (message_id INTEGER PRIMARY KEY, body_text TEXT, body_html TEXT);
        CREATE TABLE message_recipients (id INTEGER PRIMARY KEY AUTOINCREMENT, message_id INTEGER NOT NULL, participant_id INTEGER NOT NULL, recipient_type TEXT NOT NULL DEFAULT 'to');
        CREATE TABLE message_labels (message_id INTEGER NOT NULL, label_id INTEGER NOT NULL, PRIMARY KEY (message_id, label_id));
        """
    )
    conn.execute("INSERT INTO sources VALUES (1, 'gmail', 'owner@bench.test')")
    conn.execute("INSERT INTO labels VALUES (1, 1, 'SENT', 'sent')")
    conn.execute("INSERT INTO labels VALUES (2, 1, 'CATEGORY_PROMOTIONS', NULL)")

    part_rows = [(1, "owner@bench.test", "Jonathan Owner")]
    for idx, (name, email) in enumerate(contacts, start=2):
        part_rows.append((idx, email, name))
    auto_start = len(part_rows) + 1
    for j in range(100):
        part_rows.append((auto_start + j, f"noreply{j}@newsletter{j}.example.com", f"Newsletter {j}"))
    conn.executemany("INSERT INTO participants VALUES (?,?,?)", part_rows)

    # Realistic ratio: ~70% automated/newsletter single-message threads, ~30% human threads (~3 msgs/thread).
    mid = 0
    cid = 0
    conv_batch = []
    msg_batch = []
    body_batch = []
    recip_batch = []
    lbl_batch = []

    def _flush() -> None:
        if conv_batch:
            conn.executemany("INSERT INTO conversations VALUES (?,?,?,?,?)", conv_batch)
            conv_batch.clear()
        if msg_batch:
            conn.executemany("INSERT INTO messages (id, conversation_id, source_id, sender_id, is_from_me, list_id, sent_at, subject, snippet) VALUES (?,?,?,?,?,?,?,?,?)", msg_batch)
            msg_batch.clear()
        if body_batch:
            conn.executemany("INSERT INTO message_bodies VALUES (?,?,?)", body_batch)
            body_batch.clear()
        if recip_batch:
            conn.executemany("INSERT INTO message_recipients (message_id, participant_id, recipient_type) VALUES (?,?,?)", recip_batch)
            recip_batch.clear()
        if lbl_batch:
            conn.executemany("INSERT INTO message_labels VALUES (?,?)", lbl_batch)
            lbl_batch.clear()

    n_human_contacts = len(contacts)
    while mid < n_emails:
        cid += 1
        is_auto = (cid % 10) >= 3  # 70% automated
        topic = TOPICS[cid % len(TOPICS)]
        day = (cid % 28) + 1
        month = (cid % 12) + 1
        ts = f"2026-{month:02d}-{day:02d}T12:00:00+00:00"
        if is_auto:
            mid += 1
            sid = auto_start + (cid % 100)
            subj = f"Weekly Digest #{cid}: {topic[:40]}"
            conv_batch.append((cid, 1, f"auto{cid}", "email_thread", subj))
            msg_batch.append((mid, cid, 1, sid, 0, "<digest.example.com>", ts, subj, f"Automated digest covering {topic}."))
            lbl_batch.append((mid, 2))
        else:
            person_pid = 2 + (cid % n_human_contacts)
            subj = f"Re: {topic[:48]} (#{cid})"
            conv_batch.append((cid, 1, f"hum{cid}", "email_thread", subj))
            n_in_conv = min(3, n_emails - mid)
            for k in range(n_in_conv):
                mid += 1
                from_me = 1 if (k % 2 == 1) else 0
                sid = 1 if from_me else person_pid
                recip_pid = person_pid if from_me else 1
                msg_batch.append((mid, cid, 1, sid, from_me, None, ts, subj, f"Discussing {topic} in detail."))
                body_batch.append((mid, f"Hi, following up on {topic}. Let us meet next week to review the numbers.", None))
                recip_batch.append((mid, recip_pid, "to"))
                if from_me:
                    lbl_batch.append((mid, 1))
        if len(msg_batch) >= 10_000:
            _flush()
    _flush()

    # Match production msgvault indexes so the benchmark measures real production scan paths!
    conn.executescript(
        """
        CREATE INDEX idx_messages_conversation ON messages(conversation_id, sent_at DESC);
        CREATE INDEX idx_message_labels_label ON message_labels(label_id);
        CREATE INDEX idx_message_recipients_message ON message_recipients(message_id);
        """
    )
    conn.commit()
    conn.close()
    return mid


def main() -> None:
    parser = argparse.ArgumentParser(description="Jonathan-scale benchmark for Powerpacks Memory v2.")
    parser.add_argument("--people", type=int, default=23_000, help="Number of canonical people (default: 23000)")
    parser.add_argument("--emails", type=int, default=200_000, help="Number of Gmail messages (default: 200000)")
    args = parser.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="pp-memory-bench-"))
    try:
        dc_db = tmp / ".powerpacks" / "deep-context" / "deep-context-v2.sqlite"
        mv_db = tmp / "msgvault" / "msgvault.db"
        paths = SourcePaths(
            deep_context_db=dc_db,
            msgvault_db=mv_db,
            wacli_db=tmp / "none_wacli.db",
            imessage_db=tmp / "none_chat.db",
            logbook_dir=tmp / "none_logbook",
        )

        t_gen = time.monotonic()
        contacts = _generate_dc(dc_db, args.people)
        max_mid = _generate_msgvault(mv_db, args.emails, contacts)
        gen_secs = time.monotonic() - t_gen
        print(f"Generated fixture: {args.people:,} people + {args.emails:,} emails in {gen_secs:.2f}s")

        # 1. Measure O(1) first-visit probe
        clear_probe_cache()
        t_probe = time.monotonic()
        pre_status = get_status(tmp, paths=paths, use_probe_cache=False)
        probe_ms = (time.monotonic() - t_probe) * 1000.0
        assert not pre_status["built"] and not db_path(tmp).exists()
        print(f"First-visit GET /api/memory probe: {probe_ms:.2f} ms (db_exists={db_path(tmp).exists()})")

        # 2. Full build
        t_build = time.monotonic()
        build_res = build_memory(tmp, mode="rebuild", paths=paths)
        build_secs = time.monotonic() - t_build
        size_mb = db_path(tmp).stat().st_size / (1024 * 1024)
        print(
            f"Full build ({args.people:,} people + {args.emails:,} emails): "
            f"{build_secs:.2f}s | status={build_res['status']} | sqlite={size_mb:.1f} MB"
        )

        # 3. Incremental update (+50 new emails)
        mv = sqlite3.connect(str(mv_db))
        for i in range(1, 51):
            mid = max_mid + i
            cid = 9_000_000 + i
            mv.execute("INSERT INTO conversations VALUES (?, 1, ?, 'email_thread', ?)", (cid, f"inc{i}", f"Incremental sync #{i}"))
            mv.execute(
                "INSERT INTO messages (id, conversation_id, source_id, sender_id, is_from_me, sent_at, subject, snippet) VALUES "
                "(?, ?, 1, 2, 0, '2026-12-18T17:00:00+00:00', ?, 'Brand new incremental update payload')",
                (mid, cid, f"Incremental sync #{i}"),
            )
            mv.execute("INSERT INTO message_bodies VALUES (?, 'Brand new incremental update payload for benchmark.', NULL)", (mid,))
        mv.commit()
        mv.close()

        t_inc = time.monotonic()
        build_memory(tmp, mode="incremental", paths=paths)
        inc_ms = (time.monotonic() - t_inc) * 1000.0
        print(f"Incremental update (+50 new emails): {inc_ms:.1f} ms")

        # 4. Search latency across 10 diverse queries
        queries = [
            "Annmay",
            "Patrick Lin",
            "my family",
            "family office",
            "my lps",
            "my investors",
            "series a biotech founder",
            "stripe payments infrastructure",
            "kyoto ryokan",
            "from:Patrick fintech",
        ]
        latencies = []
        for q in queries:
            res = search_memory(tmp, q, limit=25)
            latencies.append(res["took_ms"])
            print(
                f"  q={q!r:32s} -> {res['took_ms']:5.2f} ms "
                f"(people={len(res['people']):2d}, threads={len(res['threads']):2d}, mode={res['plan']['mode']})"
            )
        p50 = statistics.median(latencies)
        p95 = sorted(latencies)[int(0.95 * (len(latencies) - 1))]
        print(f"Search latency summary: p50={p50:.2f} ms | p95={p95:.2f} ms | max={max(latencies):.2f} ms")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
