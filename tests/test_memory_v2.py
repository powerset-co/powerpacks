"""Comprehensive unit tests for Opt-In Local Memory v2 (packs/memory + packs/shared/web/memory.py)."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from packs.memory import (
    SourcePaths,
    build_memory,
    db_path,
    get_person_detail,
    get_status,
    get_thread_detail,
    plan_query,
    search_memory,
    start_build,
    status_path,
    stop_build,
    wait_for_build,
)
from packs.memory.paths import clear_probe_cache
from packs.shared.web.app import AppRoutes
from packs.shared.web.memory import MemoryApi


def _create_deep_context_fixture(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE owner (
            owner_key TEXT PRIMARY KEY,
            payload_json TEXT NOT NULL,
            content_fingerprint TEXT NOT NULL,
            projected_at TEXT NOT NULL
        );
        CREATE TABLE deleted_parents (
            parent_id TEXT PRIMARY KEY,
            deleted_at TEXT NOT NULL
        );
        CREATE TABLE candidates (
            candidate_id TEXT PRIMARY KEY,
            display_name TEXT NOT NULL,
            is_owner INTEGER NOT NULL DEFAULT 0,
            import_json TEXT NOT NULL DEFAULT '{}',
            imported_at TEXT NOT NULL DEFAULT '2026-01-01T00:00:00Z'
        );
        CREATE TABLE candidate_parent (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            candidate_id TEXT NOT NULL,
            parent_id TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT 'singleton',
            verdict_ref TEXT,
            created_at TEXT NOT NULL DEFAULT '2026-01-01T00:00:00Z'
        );
        CREATE TABLE candidate_names (
            candidate_id TEXT NOT NULL,
            name TEXT NOT NULL,
            PRIMARY KEY (candidate_id, name)
        );
        CREATE TABLE candidate_identifiers (
            candidate_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            normalized_value TEXT NOT NULL,
            display_value TEXT NOT NULL,
            PRIMARY KEY (candidate_id, kind, normalized_value)
        );
        CREATE TABLE facts (
            candidate_id TEXT PRIMARY KEY,
            facts_json TEXT NOT NULL,
            input_fingerprint TEXT NOT NULL DEFAULT 'fp',
            model TEXT NOT NULL DEFAULT 'test',
            reasoning_effort TEXT NOT NULL DEFAULT 'low',
            synthesized_at TEXT NOT NULL DEFAULT '2026-10-01T00:00:00Z'
        );
        CREATE TABLE person_labels (
            candidate_id TEXT PRIMARY KEY,
            public_identifier TEXT NOT NULL DEFAULT '',
            full_name TEXT NOT NULL DEFAULT '',
            worth TEXT NOT NULL DEFAULT 'yes',
            flag TEXT NOT NULL DEFAULT '',
            labels_json TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT '2026-10-01T00:00:00Z'
        );
        CREATE TABLE person_tags (
            candidate_id TEXT PRIMARY KEY,
            tags TEXT NOT NULL DEFAULT '',
            relationship_kind TEXT,
            name TEXT,
            name_updated_at TEXT,
            note TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT '2026-10-01T00:00:00Z'
        );
        CREATE TABLE families (
            parent_id TEXT PRIMARY KEY,
            public_identifier TEXT NOT NULL DEFAULT '',
            linkedin_url TEXT NOT NULL DEFAULT '',
            name TEXT NOT NULL,
            headline TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            company TEXT NOT NULL DEFAULT '',
            location TEXT NOT NULL DEFAULT '',
            profile_picture_url TEXT NOT NULL DEFAULT '',
            source_channels TEXT NOT NULL DEFAULT '',
            interaction_counts TEXT NOT NULL DEFAULT '{}',
            last_interaction TEXT NOT NULL DEFAULT '',
            relationship_kind TEXT NOT NULL DEFAULT '',
            warmth REAL,
            labels TEXT NOT NULL DEFAULT '[]',
            tags TEXT NOT NULL DEFAULT '[]',
            is_owner INTEGER NOT NULL DEFAULT 0
        );
        """
    )

    conn.execute(
        "INSERT INTO owner VALUES ('owner', ?, 'fp', '2026-10-01T00:00:00Z')",
        (json.dumps({"name": "Owner Person", "emails": ["owner@example.com"], "phones": ["+14155550000"]}),),
    )

    people = [
        # p1: Family member with alias
        (
            "p1",
            "annmay-yang",
            "https://www.linkedin.com/in/annmay-yang",
            "Annmay Yang",
            "Product Designer",
            "Staff Designer",
            "Design Studio",
            "San Francisco, CA",
            "2026-12-10T10:00:00Z",
            "family",
            3.9,
            json.dumps(["is_family", "is_close_friend"]),
            json.dumps([]),
        ),
        # p2: LP & Investor in fintech
        (
            "p2",
            "patrick-collison",
            "https://www.linkedin.com/in/patrick-lp",
            "Patrick Lin",
            "Managing Partner at Redwood Ventures",
            "Managing Partner",
            "Redwood Ventures",
            "Menlo Park, CA",
            "2026-12-05T10:00:00Z",
            "business_contact",
            3.4,
            json.dumps(["is_investor"]),
            json.dumps(["lp", "fintech"]),
        ),
        # p3: Founder at a Family Office (tests "family office" vs "my family" disambiguation!)
        (
            "p3",
            "david-fo",
            "https://www.linkedin.com/in/david-fo",
            "David Chen",
            "Principal at Summit Family Office",
            "Principal",
            "Summit Family Office",
            "New York, NY",
            "2026-11-20T10:00:00Z",
            "acquaintance",
            1.5,
            json.dumps(["is_investor"]),
            json.dumps([]),
        ),
        # p4: Exact multi-term match: Series A biotech founder
        (
            "p4",
            "elena-bio",
            "https://www.linkedin.com/in/elena-bio",
            "Elena Rivera",
            "Series A biotech founder & CEO",
            "CEO & Founder",
            "Helix Therapeutics",
            "Boston, MA",
            "2026-12-15T10:00:00Z",
            "colleague",
            3.1,
            json.dumps(["is_founder"]),
            json.dumps(["biotech"]),
        ),
        # p5: Single-term partial match ("founder" only, low warmth, old)
        (
            "p5",
            "sam-noise",
            "https://www.linkedin.com/in/sam-noise",
            "Sam Builder",
            "Founder of a coffee shop",
            "Founder",
            "Bean Co",
            "Austin, TX",
            "2022-01-01T10:00:00Z",
            "acquaintance",
            0.5,
            json.dumps(["is_founder"]),
            json.dumps([]),
        ),
        # p6: Deleted parent (must be excluded)
        (
            "p6",
            "ghost-deleted",
            "",
            "Ghost Person",
            "Deleted",
            "",
            "",
            "",
            "",
            "",
            1.0,
            "[]",
            "[]",
        ),
    ]
    conn.executemany(
        """
        INSERT INTO families (
            parent_id, public_identifier, linkedin_url, name, headline, title, company,
            location, last_interaction, relationship_kind, warmth, labels, tags
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        people,
    )
    conn.execute("INSERT INTO deleted_parents VALUES ('p6', '2026-10-02T00:00:00Z')")

    for pid, _, _, name, *_ in people:
        cid = f"c_{pid}"
        conn.execute("INSERT INTO candidates (candidate_id, display_name) VALUES (?, ?)", (cid, name))
        conn.execute("INSERT INTO candidate_parent (candidate_id, parent_id) VALUES (?, ?)", (cid, pid))

    conn.execute("INSERT INTO candidate_names VALUES ('c_p1', 'Annie')")
    conn.execute("INSERT INTO candidate_identifiers VALUES ('c_p1', 'email', 'annmay@example.com', 'annmay@example.com')")
    conn.execute("INSERT INTO candidate_identifiers VALUES ('c_p1', 'phone', '14155551111', '+1 (415) 555-1111')")
    conn.execute("INSERT INTO candidate_identifiers VALUES ('c_p2', 'email', 'patrick@redwood.vc', 'patrick@redwood.vc')")
    conn.execute("INSERT INTO candidate_identifiers VALUES ('c_p3', 'email', 'david@summitfo.com', 'david@summitfo.com')")
    conn.execute("INSERT INTO candidate_identifiers VALUES ('c_p4', 'email', 'elena@helixbio.com', 'elena@helixbio.com')")

    conn.execute(
        "INSERT INTO facts (candidate_id, facts_json) VALUES (?, ?)",
        (
            "c_p1",
            json.dumps(
                {
                    "canonical_name": "Annmay Yang",
                    "aliases": ["Annie"],
                    "relationship_to_owner": "Close family member",
                    "topics": ["Kyoto architecture", "family dinner"],
                    "notable_events": [{"date": "2026-09", "summary": "Visited Kyoto together"}],
                    "school": "RISD",
                }
            ),
        ),
    )
    conn.execute(
        "INSERT INTO facts (candidate_id, facts_json) VALUES (?, ?)",
        (
            "c_p2",
            json.dumps(
                {
                    "canonical_name": "Patrick Lin",
                    "relationship_to_owner": "Fund I LP and fintech angel investor",
                    "topics": ["fintech infrastructure", "Fund II commitment"],
                    "employers": [{"company": "Redwood Ventures", "title": "Managing Partner"}],
                }
            ),
        ),
    )
    conn.execute(
        "INSERT INTO facts (candidate_id, facts_json) VALUES (?, ?)",
        (
            "c_p4",
            json.dumps(
                {
                    "canonical_name": "Elena Rivera",
                    "relationship_to_owner": "Series A biotech founder working on protein folding",
                    "topics": ["Series A fundraising", "biotech", "computational biology"],
                }
            ),
        ),
    )
    conn.execute(
        "INSERT INTO person_labels (candidate_id, full_name, labels_json) VALUES (?, ?, ?)",
        ("c_p1", "Annmay Yang", json.dumps({"is_family": 0.98, "warmth": 3.9})),
    )
    conn.execute(
        "INSERT INTO person_labels (candidate_id, full_name, labels_json) VALUES (?, ?, ?)",
        ("c_p2", "Patrick Lin", json.dumps({"is_investor": 0.95, "warmth": 3.4})),
    )
    conn.execute(
        "INSERT INTO person_tags (candidate_id, tags, relationship_kind, note) VALUES (?, ?, ?, ?)",
        ("c_p2", "lp|fintech", "business_contact", "Anchor LP in Fund I"),
    )
    conn.commit()
    conn.close()


def _create_msgvault_fixture(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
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
        CREATE TABLE message_recipients (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            message_id INTEGER NOT NULL,
            participant_id INTEGER NOT NULL,
            recipient_type TEXT NOT NULL DEFAULT 'to'
        );
        CREATE TABLE message_labels (message_id INTEGER NOT NULL, label_id INTEGER NOT NULL, PRIMARY KEY (message_id, label_id));
        """
    )
    conn.execute("INSERT INTO sources VALUES (1, 'gmail', 'owner@example.com')")
    conn.execute("INSERT INTO labels VALUES (1, 1, 'SENT', 'sent')")
    conn.execute("INSERT INTO labels VALUES (2, 1, 'CATEGORY_PROMOTIONS', NULL)")

    conn.executemany(
        "INSERT INTO participants VALUES (?, ?, ?)",
        [
            (1, "owner@example.com", "Owner Person"),
            (2, "patrick@redwood.vc", "Patrick Lin"),
            (3, "noreply@newsletter.example.com", "Daily Biotech Digest"),
            (4, "elena@helixbio.com", "Elena Rivera"),
            (5, "xss@example.com", "Security Tester"),
        ],
    )
    conn.executemany(
        "INSERT INTO conversations VALUES (?, 1, ?, 'email_thread', ?)",
        [
            (10, "18aabbccdd", "Fund II commitment & fintech thesis"),
            (11, "18eeff0011", "Biotech Weekly Newsletter #42"),
            (12, "1822334455", "Series A biotech deck review"),
            (13, "1899887766", "XSS escaping test"),
        ],
    )
    # Conv 10: two-way human thread with Patrick
    conn.execute(
        "INSERT INTO messages (id, conversation_id, source_id, sender_id, is_from_me, sent_at, subject, snippet) VALUES "
        "(100, 10, 1, 2, 0, '2026-12-12T15:00:00+00:00', 'Fund II commitment & fintech thesis', 'Excited to double down on Fund II.')"
    )
    conn.execute(
        "INSERT INTO messages (id, conversation_id, source_id, sender_id, is_from_me, sent_at, subject, snippet) VALUES "
        "(101, 10, 1, 1, 1, '2026-12-12T16:30:00+00:00', 'Re: Fund II commitment & fintech thesis', 'Thanks Patrick, sending wiring instructions.')"
    )
    conn.execute(
        "INSERT INTO message_bodies VALUES (100, 'Excited to double down on Fund II and discuss fintech infrastructure next Tuesday.\n\n> quoted old text\n--\nSent from my iPhone', NULL)"
    )
    conn.execute(
        "INSERT INTO message_bodies VALUES (101, 'Thanks Patrick, sending the LP wiring instructions and updated memo shortly.', NULL)"
    )
    conn.execute("INSERT INTO message_recipients (message_id, participant_id, recipient_type) VALUES (100, 1, 'to')")
    conn.execute("INSERT INTO message_recipients (message_id, participant_id, recipient_type) VALUES (101, 2, 'to')")
    conn.execute("INSERT INTO message_labels VALUES (101, 1)")

    # Conv 11: automated newsletter (noreply + list_id + promo label)
    conn.execute(
        "INSERT INTO messages (id, conversation_id, source_id, sender_id, is_from_me, list_id, sent_at, subject, snippet) VALUES "
        "(102, 11, 1, 3, 0, '<biotech.newsletter.example.com>', '2026-12-16T08:00:00+00:00', 'Biotech Weekly Newsletter #42', 'Series A biotech founder trends and market digest.')"
    )
    conn.execute(
        "INSERT INTO message_bodies VALUES (102, 'Huge HTML newsletter about Series A biotech founder rounds.', '<h1>Newsletter</h1>')"
    )
    conn.execute("INSERT INTO message_labels VALUES (102, 2)")

    # Conv 12: two-way human thread with Elena about Series A biotech
    conn.execute(
        "INSERT INTO messages (id, conversation_id, source_id, sender_id, is_from_me, sent_at, subject, snippet) VALUES "
        "(103, 12, 1, 4, 0, '2026-12-14T11:00:00+00:00', 'Series A biotech deck review', 'Sharing our Helix Therapeutics Series A deck.')"
    )
    conn.execute(
        "INSERT INTO messages (id, conversation_id, source_id, sender_id, is_from_me, sent_at, subject, snippet) VALUES "
        "(104, 12, 1, 1, 1, '2026-12-14T12:00:00+00:00', 'Re: Series A biotech deck review', 'Looks sharp! Let us intro you to Redwood.')"
    )
    conn.execute(
        "INSERT INTO message_bodies VALUES (103, 'Sharing our Helix Therapeutics Series A biotech founder deck ahead of partner meeting.', NULL)"
    )
    conn.execute(
        "INSERT INTO message_bodies VALUES (104, 'Looks sharp! Happy to intro you to investors.', NULL)"
    )
    conn.execute("INSERT INTO message_recipients (message_id, participant_id, recipient_type) VALUES (104, 4, 'to')")

    # Conv 13: XSS payload test
    conn.execute(
        "INSERT INTO messages (id, conversation_id, source_id, sender_id, is_from_me, sent_at, subject, snippet) VALUES "
        "(105, 13, 1, 5, 0, '2026-12-10T09:00:00+00:00', 'XSS escaping test', 'Check payload <script>alert(1)</script> quantumflux')"
    )
    conn.execute(
        "INSERT INTO message_bodies VALUES (105, 'Check payload <script>alert(1)</script> quantumflux carefully.', NULL)"
    )
    conn.commit()
    conn.close()


def _create_wacli_fixture(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE chats (jid TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT);
        CREATE TABLE contacts (
            jid TEXT PRIMARY KEY,
            phone TEXT,
            push_name TEXT,
            full_name TEXT,
            first_name TEXT,
            business_name TEXT,
            system_name TEXT,
            updated_at INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE group_participants (group_jid TEXT NOT NULL, user_jid TEXT NOT NULL, PRIMARY KEY (group_jid, user_jid));
        CREATE TABLE messages (
            rowid INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_jid TEXT NOT NULL,
            chat_name TEXT,
            msg_id TEXT NOT NULL,
            sender_jid TEXT,
            sender_name TEXT,
            ts INTEGER NOT NULL,
            from_me INTEGER NOT NULL,
            text TEXT,
            display_text TEXT,
            media_caption TEXT,
            revoked INTEGER NOT NULL DEFAULT 0,
            deleted_for_me INTEGER NOT NULL DEFAULT 0
        );
        """
    )
    conn.execute("INSERT INTO chats VALUES ('14155551111@s.whatsapp.net', 'dm', 'Annmay Yang')")
    conn.execute(
        "INSERT INTO contacts (jid, phone, full_name) VALUES ('14155551111@s.whatsapp.net', '+14155551111', 'Annmay Yang')"
    )
    conn.execute(
        "INSERT INTO messages (chat_jid, chat_name, msg_id, sender_jid, sender_name, ts, from_me, text) VALUES "
        "('14155551111@s.whatsapp.net', 'Annmay Yang', 'm1', '14155551111@s.whatsapp.net', 'Annmay', 1796900000, 0, 'Are we booking the ryokan in Kyoto for December?')"
    )
    conn.execute(
        "INSERT INTO messages (chat_jid, chat_name, msg_id, sender_jid, sender_name, ts, from_me, text) VALUES "
        "('14155551111@s.whatsapp.net', 'Annmay Yang', 'm2', 'me', 'Me', 1796900600, 1, 'Yes! Just confirmed the Kyoto ryokan reservation.')"
    )
    conn.commit()
    conn.close()


class MemoryV2Tests(unittest.TestCase):
    def setUp(self) -> None:
        clear_probe_cache()
        self.tmp = Path(tempfile.mkdtemp(prefix="pp-memory-v2-"))
        self.dc_db = self.tmp / ".powerpacks" / "deep-context" / "deep-context-v2.sqlite"
        self.mv_db = self.tmp / "msgvault" / "msgvault.db"
        self.wa_db = self.tmp / ".powerpacks" / "messages" / "wacli" / "wacli.db"
        self.im_db = self.tmp / "imessage" / "chat.db"
        self.lb_dir = self.tmp / ".powerpacks" / "logbook"

        _create_deep_context_fixture(self.dc_db)
        _create_msgvault_fixture(self.mv_db)
        _create_wacli_fixture(self.wa_db)

        self.lb_dir.mkdir(parents=True, exist_ok=True)
        (self.lb_dir / "manifest.json").write_text(
            json.dumps({"entries": {"annmay-yang": {"slug": "annmay-yang", "parent_id": "p1"}}}),
            encoding="utf-8",
        )
        # Preserve unrelated agent files inside .powerpacks/memory/
        mem_dir = self.tmp / ".powerpacks" / "memory"
        mem_dir.mkdir(parents=True, exist_ok=True)
        (mem_dir / "set_ids.json").write_text('{"keep": true}', encoding="utf-8")

        self.paths = SourcePaths(
            deep_context_db=self.dc_db,
            msgvault_db=self.mv_db,
            wacli_db=self.wa_db,
            imessage_db=self.im_db,
            logbook_dir=self.lb_dir,
        )

    def test_zero_write_o1_status_probe_before_build(self) -> None:
        t0 = time.monotonic()
        status = get_status(self.tmp, paths=self.paths, use_probe_cache=False)
        elapsed_ms = (time.monotonic() - t0) * 1000.0

        self.assertFalse(status["built"])
        self.assertFalse(status["building"])
        self.assertFalse(status["db_exists"])
        self.assertFalse(db_path(self.tmp).exists())
        self.assertFalse(status_path(self.tmp).exists())
        self.assertEqual(status["sources"]["deep_context"]["people"], 5)
        self.assertEqual(status["sources"]["gmail"]["messages"], 6)
        self.assertEqual(status["sources"]["gmail"]["conversations"], 4)
        self.assertEqual(status["sources"]["whatsapp"]["messages"], 2)
        self.assertEqual(status["sources"]["logbook"]["entries"], 1)
        self.assertLess(elapsed_ms, 150.0)
        # Unrelated file untouched
        self.assertEqual(
            json.loads((self.tmp / ".powerpacks" / "memory" / "set_ids.json").read_text(encoding="utf-8")),
            {"keep": True},
        )

    def test_build_search_quality_and_verbatim_drilldown(self) -> None:
        res = build_memory(self.tmp, mode="rebuild", paths=self.paths)
        self.assertEqual(res["status"], "ready")
        self.assertTrue(db_path(self.tmp).is_file())
        self.assertTrue(status_path(self.tmp).is_file())

        status = get_status(self.tmp, paths=self.paths, use_probe_cache=False)
        self.assertTrue(status["built"])
        self.assertEqual(status["stats"]["entities"], 5)  # p6 deleted excluded
        self.assertEqual(status["stats"]["automated_threads"], 1)  # Conv 11 newsletter
        self.assertEqual(status["stats"]["human_threads"], 4)  # 3 Gmail + 1 WhatsApp

        # 1. Exact name & alias lookup puts Annmay #1
        for query in ("Annmay", "Annie"):
            out = search_memory(self.tmp, query)
            self.assertTrue(out["people"], query)
            self.assertEqual(out["people"][0]["parent_id"], "p1", query)

        # 2. #895 layer disambiguation: "my family" and "family" -> family layer (p1 only, NOT p3 Family Office!)
        for query in ("my family", "family"):
            out = search_memory(self.tmp, query)
            self.assertEqual(out["plan"]["layers"], ["family"], query)
            self.assertEqual([p["parent_id"] for p in out["people"]], ["p1"], query)

        # 3. "family office" and "royal family" do NOT trigger family layer!
        fo_plan = plan_query("family office")
        self.assertEqual(fo_plan.layers, ())
        fo_out = search_memory(self.tmp, "family office")
        self.assertEqual(fo_out["people"][0]["parent_id"], "p3")

        royal_plan = plan_query("royal family")
        self.assertEqual(royal_plan.layers, ())

        # 4. "my lps" / "lps" -> LP layer (Patrick)
        for query in ("my lps", "lps"):
            out = search_memory(self.tmp, query)
            self.assertEqual(out["plan"]["layers"], ["lp"], query)
            self.assertEqual([p["parent_id"] for p in out["people"]], ["p2"], query)

        # 5. Hybrid layer + text: "my investors in fintech"
        hyb = search_memory(self.tmp, "my investors fintech")
        self.assertEqual(hyb["plan"]["layers"], ["investor"])
        self.assertEqual(hyb["people"][0]["parent_id"], "p2")

        # 6. Multi-term AND preference over single-term OR ("series a biotech founder")
        multi = search_memory(self.tmp, "series a biotech founder")
        self.assertEqual(multi["people"][0]["parent_id"], "p4")
        # Automated newsletter Conv 11 is filtered out by default; Elena's human thread Conv 12 is returned!
        self.assertEqual([t["thread_id"] for t in multi["threads"]], ["gmail:12"])

        # Including automated shows newsletter BELOW human two-way thread
        with_auto = search_memory(self.tmp, "series a biotech founder", include_automated=True)
        thread_ids = [t["thread_id"] for t in with_auto["threads"]]
        self.assertIn("gmail:11", thread_ids)
        self.assertEqual(thread_ids[0], "gmail:12")

        # 7. Cross-channel thread evidence boosts person (searching WhatsApp topic "ryokan" finds Annmay!)
        ryokan = search_memory(self.tmp, "ryokan")
        self.assertEqual(ryokan["people"][0]["parent_id"], "p1")
        self.assertTrue(ryokan["people"][0]["matching_threads"])
        self.assertEqual(ryokan["threads"][0]["channel"], "whatsapp")

        # 8. XSS-safe snippet escaping
        xss = search_memory(self.tmp, "quantumflux")
        self.assertTrue(xss["threads"])
        snip_html = xss["threads"][0]["snippet_html"]
        self.assertNotIn("<script>", snip_html)
        self.assertIn("&lt;script&gt;", snip_html)
        self.assertIn("<mark>quantumflux</mark>", snip_html)

        # 9. Person detail + logbook link + threads
        p_detail = get_person_detail(self.tmp, "p1")
        self.assertIsNotNone(p_detail)
        assert p_detail is not None
        self.assertTrue(p_detail["has_logbook"])
        self.assertEqual(p_detail["logbook_slug"], "annmay-yang")
        self.assertIn("Annie", p_detail["aliases"])
        self.assertTrue(any(t["channel"] == "whatsapp" for t in p_detail["threads"]))

        # 10. Verbatim drill-down (Gmail + WhatsApp)
        g_detail = get_thread_detail(self.tmp, "gmail:10", paths=self.paths)
        self.assertIsNotNone(g_detail)
        assert g_detail is not None
        self.assertEqual(len(g_detail["messages"]), 2)
        self.assertEqual(g_detail["gmail_url"], "https://mail.google.com/mail/u/0/#all/18aabbccdd")
        self.assertIn("wiring instructions", g_detail["messages"][1]["body"])
        self.assertEqual(g_detail["linked_people"][0]["parent_id"], "p2")

        wa_tid = ryokan["threads"][0]["thread_id"]
        w_detail = get_thread_detail(self.tmp, wa_tid, paths=self.paths)
        self.assertIsNotNone(w_detail)
        assert w_detail is not None
        self.assertEqual(len(w_detail["messages"]), 2)
        self.assertIn("ryokan", w_detail["messages"][0]["body"].lower())

    def test_incremental_update_only_indexes_new_messages(self) -> None:
        build_memory(self.tmp, mode="rebuild", paths=self.paths)
        before = search_memory(self.tmp, "zanzibar")
        self.assertEqual(before["threads"], [])

        # Append one brand-new Gmail message to msgvault.db
        mv = sqlite3.connect(str(self.mv_db))
        mv.execute("INSERT INTO conversations VALUES (99, 1, '18newthread', 'email_thread', 'Zanzibar retreat')")
        mv.execute(
            "INSERT INTO messages (id, conversation_id, source_id, sender_id, is_from_me, sent_at, subject, snippet) VALUES "
            "(200, 99, 1, 2, 0, '2026-12-18T12:00:00+00:00', 'Zanzibar retreat', 'Let us plan the Zanzibar retreat in Q1.')"
        )
        mv.execute(
            "INSERT INTO message_bodies VALUES (200, 'Let us plan the Zanzibar retreat for founders in Q1.', NULL)"
        )
        mv.commit()
        mv.close()

        t0 = time.monotonic()
        res = build_memory(self.tmp, mode="incremental", paths=self.paths)
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        self.assertEqual(res["status"], "ready")
        self.assertLess(elapsed_ms, 1000.0)

        after = search_memory(self.tmp, "zanzibar")
        self.assertEqual(len(after["threads"]), 1)
        self.assertEqual(after["threads"][0]["thread_id"], "gmail:99")

    def test_cancel_event_stops_build_cleanly(self) -> None:
        cancel = threading.Event()
        cancel.set()
        res = build_memory(self.tmp, mode="rebuild", paths=self.paths, cancel=cancel)
        self.assertEqual(res["status"], "stopped")

    def test_http_api_routes_and_origin_guard(self) -> None:
        api = MemoryApi(self.tmp, paths=self.paths)
        app = AppRoutes()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                if not (api.get(self, parsed) or app.get(self, parsed)):
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.end_headers()

            def do_POST(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlparse(self.path)
                if not api.post(self, parsed):
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.end_headers()

            def log_message(self, *args: object) -> None:
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        base = f"http://127.0.0.1:{server.server_address[1]}"

        # /memory SPA route served
        with urllib.request.urlopen(base + "/memory", timeout=5) as resp:
            self.assertEqual(resp.status, HTTPStatus.OK)
            self.assertIn(b"data-people-root", resp.read())

        # GET /api/memory before build -> built=False and no DB created
        with urllib.request.urlopen(base + "/api/memory", timeout=5) as resp:
            payload = json.loads(resp.read())
            self.assertFalse(payload["built"])
            self.assertFalse(db_path(self.tmp).exists())

        # Cross-origin POST rejected with 403
        bad_req = urllib.request.Request(
            base + "/api/memory/build",
            data=b'{"mode":"incremental"}',
            method="POST",
            headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(bad_req, timeout=5)
        self.assertEqual(ctx.exception.code, HTTPStatus.FORBIDDEN)

        # Valid local POST starts background build
        req = urllib.request.Request(
            base + "/api/memory/build",
            data=b'{"mode":"incremental"}',
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            self.assertEqual(resp.status, HTTPStatus.ACCEPTED)
        self.assertTrue(wait_for_build(self.tmp, timeout=10.0))

        # Search, person, thread endpoints return 200
        with urllib.request.urlopen(base + "/api/memory/search?q=my+lps", timeout=5) as resp:
            data = json.loads(resp.read())
            self.assertEqual(data["people"][0]["parent_id"], "p2")

        with urllib.request.urlopen(base + "/api/memory/person?id=p2", timeout=5) as resp:
            person = json.loads(resp.read())
            self.assertEqual(person["display_name"], "Patrick Lin")

        with urllib.request.urlopen(base + "/api/memory/thread?id=gmail:10", timeout=5) as resp:
            thread = json.loads(resp.read())
            self.assertEqual(len(thread["messages"]), 2)

        # Stop endpoint when idle still responds 202 cleanly
        stop_req = urllib.request.Request(
            base + "/api/memory/stop", data=b"{}", method="POST", headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(stop_req, timeout=5) as resp:
            self.assertEqual(resp.status, HTTPStatus.ACCEPTED)


if __name__ == "__main__":
    unittest.main()
