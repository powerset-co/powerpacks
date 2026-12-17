"""Offline unit tests for packs.ingestion.primitives.discover.gmail.msgvault.mine."""
from __future__ import annotations

import asyncio
import csv
import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path

from packs.ingestion.primitives.discover.gmail.msgvault import mine


def _create_synthetic_msgvault(db_path: Path) -> None:
    con = sqlite3.connect(db_path)
    con.executescript(
        """
        CREATE TABLE sources (
            id INTEGER PRIMARY KEY,
            source_type TEXT,
            identifier TEXT,
            last_sync_at TEXT
        );
        CREATE TABLE labels (
            id INTEGER PRIMARY KEY,
            name TEXT
        );
        CREATE TABLE participants (
            id INTEGER PRIMARY KEY,
            email_address TEXT,
            display_name TEXT,
            domain TEXT
        );
        CREATE TABLE messages (
            id INTEGER PRIMARY KEY,
            conversation_id INTEGER,
            source_id INTEGER,
            source_message_id TEXT,
            rfc822_message_id TEXT,
            sent_at TEXT,
            sender_id INTEGER,
            is_from_me INTEGER,
            account_address TEXT,
            subject TEXT,
            snippet TEXT,
            deleted_at TEXT
        );
        CREATE TABLE message_bodies (
            message_id INTEGER PRIMARY KEY,
            body_text TEXT,
            body_html TEXT
        );
        CREATE TABLE message_recipients (
            message_id INTEGER,
            participant_id INTEGER,
            recipient_type TEXT,
            display_name TEXT,
            email_address TEXT
        );
        CREATE TABLE message_labels (
            message_id INTEGER,
            label_id INTEGER
        );
        CREATE VIRTUAL TABLE messages_fts USING fts5(subject, body);
        """
    )

    # Two owner accounts (testing cross-account RFC-822 dedup)
    con.executemany(
        "INSERT INTO sources VALUES (?, ?, ?, ?)",
        [
            (1, "gmail", "owner@acme.vc", "2026-12-15 10:00:00"),
            (2, "gmail", "owner.personal@gmail.com", "2026-12-15 10:00:00"),
        ],
    )
    con.executemany("INSERT INTO labels VALUES (?, ?)", [(1, "INBOX"), (2, "DRAFT"), (3, "SPAM")])
    con.executemany(
        "INSERT INTO participants VALUES (?, ?, ?, ?)",
        [
            (1, "owner@acme.vc", "Owner", "acme.vc"),
            (2, "owner.personal@gmail.com", "Owner Personal", "gmail.com"),
            (3, "alice@oakendowment.org", "Alice Endowment", "oakendowment.org"),
            (4, "bob@recruitingagency.com", "Bob Recruiter", "recruitingagency.com"),
            (5, "noreply@newsletter.io", "Weekly Digest", "newsletter.io"),
            (6, "carol@startup.ai", "Carol Founder", "startup.ai"),
            (7, "dave@otherfirm.vc", "Dave Introducer", "otherfirm.vc"),
            (8, "sara@olympiad.org", "Sara Olympiad", "olympiad.org"),
        ],
    )

    msgs = [
        # LP thread (cid 10): 1 received from Alice, 1 sent by owner, 1 cross-account duplicate copy, 1 other-shared from Dave cc'ing Alice
        (101, 10, 1, "smid_101", "<msg-101@oakendowment.org>", "2026-05-01 12:00:00+00:00", 3, 0, "owner@acme.vc",
         "Fund II LP diligence & data room", "Interested in Fund II limited partner allocation", None,
         "Hi Owner, our endowment would like access to the Fund II data room for LP diligence."),
        # Exact duplicate synced on second Gmail account (same rfc822_message_id!)
        (102, 10, 2, "smid_102_dup", "<msg-101@oakendowment.org>", "2026-05-01 12:00:00+00:00", 3, 0, "owner.personal@gmail.com",
         "Fund II LP diligence & data room", "Interested in Fund II limited partner allocation", None,
         "Hi Owner, our endowment would like access to the Fund II data room for LP diligence."),
        # Owner reply to Alice
        (103, 10, 1, "smid_103", "<msg-103@acme.vc>", "2026-05-02 15:00:00+00:00", 1, 1, "owner@acme.vc",
         "Re: Fund II LP diligence & data room", "Sharing the Fund II deck and data room", None,
         "Hi Alice, here is our Fund II data room link.\n\nOn Fri, May 1, 2026 at 12:00 PM Alice wrote:\n> Quoted text here"),
        # Third-party intro from Dave to Owner & Alice -> "Other shared" for Alice
        (104, 10, 1, "smid_104", "<msg-104@otherfirm.vc>", "2026-04-30 09:00:00+00:00", 7, 0, "owner@acme.vc",
         "Intro: Alice (Oak Endowment) <> Owner", "Warm intro for Fund II", None,
         "Connecting you two regarding Oak Endowment's emerging manager mandate."),
        # Draft that should be excluded
        (105, 10, 1, "smid_105_draft", "<msg-105@acme.vc>", "2026-05-03 10:00:00+00:00", 1, 1, "owner@acme.vc",
         "Draft follow-up LP", "Draft text", None,
         "Draft unsent limited partner follow up"),
        # Automated newsletter that should be filtered out
        (201, 20, 1, "smid_201", "<msg-201@newsletter.io>", "2026-05-04 08:00:00+00:00", 5, 0, "owner@acme.vc",
         "Limited partner weekly newsletter", "Fundraising digest", None,
         "Top LP fundraising news this week."),
        # Job hunting thread (cid 30)
        (301, 30, 2, "smid_301", "<msg-301@recruitingagency.com>", "2026-06-10 14:00:00+00:00", 4, 0, "owner.personal@gmail.com",
         "Head of Engineering role - Series B AI", "Exciting next role with equity package", None,
         "Hi, reaching out about a Head of Engineering opportunity with strong compensation."),
        (302, 30, 2, "smid_302", "<msg-302@gmail.com>", "2026-06-11 16:00:00+00:00", 2, 1, "owner.personal@gmail.com",
         "Re: Head of Engineering role - Series B AI", "Happy to chat next week", None,
         "Thanks Bob, open to chatting next Tuesday."),
        # Custom topic thread (cid 40) - Olympiad
        (401, 40, 2, "smid_401", "<msg-401@olympiad.org>", "2026-07-01 11:00:00+00:00", 8, 0, "owner.personal@gmail.com",
         "Iran Math and Science Olympiad Alumni", "Connecting IMO medalists", None,
         "Hi, organizing a dinner for Iran Math Olympiad and IPhO alumni in SF."),
        # Recruiting thread (cid 50) - candidate sourcing
        (501, 50, 1, "smid_501", "<msg-501@acme.vc>", "2026-08-01 11:00:00+00:00", 1, 1, "owner@acme.vc",
         "Founding Engineer technical screen", "Following up on onsite feedback", None,
         "Hi Carol, excited to move you to the onsite final round for Founding Engineer."),
    ]
    for m in msgs:
        con.execute(
            "INSERT INTO messages VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            m[:12],
        )
        con.execute("INSERT INTO message_bodies VALUES (?, ?, '')", (m[0], m[12]))
        con.execute("INSERT INTO messages_fts(rowid, subject, body) VALUES (?, ?, ?)", (m[0], m[9], m[12]))

    # Recipients
    con.executemany(
        "INSERT INTO message_recipients VALUES (?, ?, ?, ?, ?)",
        [
            (101, 1, "to", "Owner", "owner@acme.vc"),
            (102, 2, "to", "Owner Personal", "owner.personal@gmail.com"),
            (103, 3, "to", "Alice Endowment", "alice@oakendowment.org"),
            (104, 1, "to", "Owner", "owner@acme.vc"),
            (104, 3, "cc", "Alice Endowment", "alice@oakendowment.org"),
            (105, 3, "to", "Alice Endowment", "alice@oakendowment.org"),
            (201, 1, "to", "Owner", "owner@acme.vc"),
            (301, 2, "to", "Owner Personal", "owner.personal@gmail.com"),
            (302, 4, "to", "Bob Recruiter", "bob@recruitingagency.com"),
            (401, 2, "to", "Owner Personal", "owner.personal@gmail.com"),
            (501, 6, "to", "Carol Founder", "carol@startup.ai"),
        ],
    )
    # Mark msg 105 as DRAFT
    con.execute("INSERT INTO message_labels VALUES (105, 2)")
    con.commit()
    con.close()


class MsgvaultMineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "msgvault.db"
        _create_synthetic_msgvault(self.db_path)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_discover_lps_dedups_and_filters_drafts_and_auto(self) -> None:
        res = mine.run_discover(self.db_path, preset_name="lps")
        summary = res["summary"]
        self.assertEqual(summary["preset"], "lps")
        self.assertEqual(summary["excluded_draft_spam_trash"], 1)
        self.assertGreaterEqual(summary["filtered_automated_messages"], 1)

        # Ensure newsletter and draft did not leak into threads
        cids = [t["cid"] for t in res["threads"]]
        self.assertIn(10, cids)
        self.assertNotIn(20, cids)

        # Cross-account duplicate (101 & 102) should deduplicate to 1 message in matched pool
        contact_emails = {c["email"] for c in res["contacts"]}
        self.assertIn("alice@oakendowment.org", contact_emails)
        self.assertNotIn("noreply@newsletter.io", contact_emails)

    def test_discover_job_hunting_recruiting_and_custom_presets(self) -> None:
        jh = mine.run_discover(self.db_path, preset_name="job-hunting")
        self.assertIn(30, [t["cid"] for t in jh["threads"]])

        rec = mine.run_discover(self.db_path, preset_name="recruiting")
        self.assertIn(50, [t["cid"] for t in rec["threads"]])

        cust = mine.run_discover(
            self.db_path,
            preset_name="custom",
            extra_queries=['olympiad OR "math olympiad" OR IPhO'],
        )
        self.assertEqual([t["cid"] for t in cust["threads"]], [40])
        # Single inbound match on custom preset must score >= default min_score (15)
        self.assertEqual(len(cust["groups"]), 1)
        self.assertGreaterEqual(cust["groups"][0]["score"], 15)
        # Real employee emails at tech companies must NOT be filtered as automated senders
        self.assertIsNone(mine.DEFAULT_AUTO_SENDER_RE.search("alice@stripe.com"))
        self.assertIsNone(mine.DEFAULT_AUTO_SENDER_RE.search("bob@apple.com"))
        self.assertIsNotNone(mine.DEFAULT_AUTO_SENDER_RE.search("noreply@stripe.com"))

    def test_threads_strips_quotes_and_dedups(self) -> None:
        bundles = mine.run_threads(self.db_path, cids=[10])
        self.assertEqual(len(bundles), 1)
        # 101+102 dedup to 1, 105 draft excluded -> 3 messages (104, 101, 103)
        self.assertEqual(len(bundles[0]["messages"]), 3)
        msg_103 = next(m for m in bundles[0]["messages"] if m["msg_id"] == 103)
        self.assertNotIn("Quoted text here", msg_103["body"])
        self.assertIn("Fund II data room link", msg_103["body"])

    def test_build_exact_direction_math_and_verify(self) -> None:
        out_dir = Path(self.tmp.name) / "out"
        payload = {
            "preset": "lps",
            "slug": "test_lps",
            "entities": [
                {
                    "group": "Oak Endowment",
                    "type": "Group",
                    "quick_summary": "Endowment requesting Fund II data room.",
                    "emails": ["alice@oakendowment.org"],
                    "display_people": {"alice@oakendowment.org": "Alice Endowment"},
                    "relationship": "Fund outreach / discussion",
                    "invested": "No",
                    "funds": "Fund II",
                    "invested_funds": "",
                    "decisions": "Requested data room (May 2026)",
                    "evidence_ids": [104, 101, 103],
                    "latest_relevant": "2026-05-02",
                    "context": "Intro'd by Dave; requested Fund II data room; owner sent link.",
                    "next_step": "Follow up on diligence questions",
                },
                {
                    "group": "Indirect LP Mention",
                    "type": "Group",
                    "quick_summary": "Referenced in thread 101 (no direct emails).",
                    "emails": [],
                    "mentioned_people": "Mentioned in body",
                    "relationship": "Potential LP / introduction",
                    "evidence_ids": [101],  # Reuses msg 101 -> footnote deduplicated!
                    "latest_relevant": "2026-05-01",
                    "context": "Indirect mention",
                    "next_step": "None",
                },
            ],
        }
        meta = mine.run_build(self.db_path, payload, out_dir, slug="test_lps")
        self.assertEqual(meta["verified_rows"], 2)
        self.assertEqual(meta["verified_footnotes"], 3)  # 104, 101, 103 deduplicated!
        self.assertTrue(meta["direction_math_verified"])

        csv_path = Path(meta["csv_path"])
        with open(csv_path, newline="", encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        oak = rows[0]
        # Alice: msg 103 (Sent=1), msg 101/102 dedup (Recv=1), msg 104 from Dave cc Alice (Other=1) => Total=3!
        self.assertEqual(int(oak["Total unique emails"]), 3)
        self.assertEqual(int(oak["Sent by owner"]), 1)
        self.assertEqual(int(oak["Received from contacts"]), 1)
        self.assertEqual(int(oak["Other shared emails"]), 1)
        self.assertEqual(oak["First email"], "2026-04-30")
        self.assertEqual(oak["Latest email"], "2026-05-02")
        self.assertIn("authuser=owner%40acme.vc#all/smid_103", oak["Source evidence"])

        # CLI verify passes cleanly
        rc = mine.main(["--db", str(self.db_path), "verify", "--csv", str(csv_path)])
        self.assertEqual(rc, 0)

    def test_summary_only_contains_zero_pii(self) -> None:
        res = mine.run_discover(self.db_path, preset_name="lps")
        summary_json = json.dumps(res["summary"])
        for sensitive in ("alice@oakendowment.org", "Alice Endowment", "oakendowment.org", "owner@acme.vc", "Fund II LP diligence"):
            self.assertNotIn(sensitive, summary_json)
        self.assertGreaterEqual(res["summary"]["candidate_groups_org"], 1)
        group_keys = {g["group_key"] for g in res["groups"]}
        self.assertIn("org:oakendowment.org", group_keys)

    def test_classify_checkpoint_strips_hallucinated_ids_and_builds_4tab_xlsx(self) -> None:
        disc = mine.run_discover(self.db_path, preset_name="lps")
        out_dir = Path(self.tmp.name) / "run_out"
        ckpt = out_dir / "classify_checkpoint.jsonl"
        calls = []

        class FakeCaller:
            async def call(self, *, system_prompt, user_prompt, schema, schema_name, context):
                calls.append(context)
                if context == "org:oakendowment.org":
                    return {
                        "keep": True,
                        "exclude_category": "",
                        "exclude_reason": "",
                        "group_name": "Oak Endowment",
                        "entity_type": "Group",
                        "quick_summary": "Endowment evaluating Fund II data room.",
                        "relationship": "Fund outreach / discussion",
                        "invested": "No",
                        "funds": "Fund II",
                        "invested_funds": "",
                        "decisions": "Deferred to Q3 committee (May 2026)",
                        "latest_relevant": "2026-05-02",
                        "context": "Requested Fund II data room after warm intro.",
                        "next_step": "Follow up in Q3",
                        # Include one valid msg_id (103) and one hallucinated msg_id (999999)
                        "evidence_ids": [103, 999999],
                        "historical_decisions": [
                            {
                                "date": "2026-05-02",
                                "decision_type": "Deferred / revisit later",
                                "subject_or_fund": "Fund II",
                                "reason": "Waiting for Q3 IC meeting",
                                "evidence_id": 103,
                            }
                        ],
                    }
                return {
                    "keep": False,
                    "exclude_category": "Other introducer",
                    "exclude_reason": "Excluded in test",
                    "group_name": context,
                    "entity_type": "Group",
                    "quick_summary": "",
                    "relationship": "Excluded",
                    "invested": "No",
                    "funds": "",
                    "invested_funds": "",
                    "decisions": "",
                    "latest_relevant": "",
                    "context": "",
                    "next_step": "",
                    "evidence_ids": [],
                    "historical_decisions": [],
                }

        classified = asyncio.run(
            mine._classify_groups_async(
                db_path=self.db_path,
                discover_data=disc,
                preset=mine.PRESETS["lps"],
                checkpoint_path=ckpt,
                model="test-model",
                effort="low",
                concurrency=4,
                max_groups=50,
                min_score=0,
                owner_only=False,
                max_msgs_per_group=10,
                max_chars_per_msg=700,
                topic_hint="",
                caller=FakeCaller(),
            )
        )
        self.assertEqual(classified["classification_summary"]["kept_entities"], 1)
        self.assertEqual(classified["classification_summary"]["historical_decisions_count"], 1)
        # Hallucinated msg_id 999999 must be stripped!
        self.assertEqual(classified["entities"][0]["evidence_ids"], [103])

        # Second run uses checkpoint -> 0 new LLM calls!
        first_call_count = len(calls)
        classified2 = asyncio.run(
            mine._classify_groups_async(
                db_path=self.db_path,
                discover_data=disc,
                preset=mine.PRESETS["lps"],
                checkpoint_path=ckpt,
                model="test-model",
                effort="low",
                concurrency=4,
                max_groups=50,
                min_score=0,
                owner_only=False,
                max_msgs_per_group=10,
                max_chars_per_msg=700,
                topic_hint="",
                caller=FakeCaller(),
            )
        )
        self.assertEqual(len(calls), first_call_count)
        self.assertEqual(classified2["classification_summary"]["cached_from_checkpoint"], first_call_count)

        # Build 4-tab .xlsx + CSV + verify
        meta = mine.run_build(self.db_path, classified, out_dir, slug="oak_lps")
        xlsx_path = Path(meta["xlsx_path"])
        self.assertTrue(xlsx_path.exists())
        self.assertEqual(meta["historical_decisions_rows"], 1)
        with zipfile.ZipFile(xlsx_path) as zf:
            names = set(zf.namelist())
            for sheet in ("xl/worksheets/sheet1.xml", "xl/worksheets/sheet2.xml", "xl/worksheets/sheet3.xml", "xl/worksheets/sheet4.xml"):
                self.assertIn(sheet, names)
            wb_xml = zf.read("xl/workbook.xml").decode("utf-8")
            self.assertIn("Groups &amp; Individuals", wb_xml)
            self.assertIn("Historical Decisions", wb_xml)
            self.assertIn("Audit Footnotes", wb_xml)
            fn_xml = zf.read("xl/worksheets/sheet4.xml").decode("utf-8")
            self.assertIn("hyperlinks", fn_xml)

        ver = mine.verify_csv_file(self.db_path, Path(meta["csv_path"]))
        self.assertTrue(ver["ok"], ver["errors"])

    def test_classify_rejects_ungrounded_citations_and_invalidates_stale_checkpoint(self) -> None:
        disc = mine.run_discover(self.db_path, preset_name="lps")
        out_dir = Path(self.tmp.name) / "ungrounded_out"
        ckpt = out_dir / "classify_checkpoint.jsonl"
        calls = []

        class BadCitationCaller:
            async def call(self, *, system_prompt, user_prompt, schema, schema_name, context):
                calls.append(context)
                return {
                    "keep": True,
                    "exclude_category": "",
                    "exclude_reason": "",
                    "group_name": "Hallucinated Firm",
                    "entity_type": "Group",
                    "quick_summary": "Claims investment without valid msg_id.",
                    "relationship": "Existing investor / representative",
                    "invested": "Yes",
                    "funds": "Fund II",
                    "invested_funds": "Fund II",
                    "decisions": "",
                    "latest_relevant": "2026-05-02",
                    "context": "",
                    "next_step": "",
                    "evidence_ids": [999999],
                    "historical_decisions": [
                        {
                            "date": "2026-05-02",
                            "decision_type": "Committed / invested",
                            "subject_or_fund": "Fund II",
                            "reason": "Bogus citation",
                            "evidence_id": 888888,
                        }
                    ],
                }

        res = asyncio.run(
            mine._classify_groups_async(
                db_path=self.db_path,
                discover_data=disc,
                preset=mine.PRESETS["lps"],
                checkpoint_path=ckpt,
                model="test-model",
                effort="low",
                concurrency=4,
                max_groups=50,
                min_score=0,
                owner_only=False,
                max_msgs_per_group=10,
                max_chars_per_msg=700,
                topic_hint="topic A",
                caller=BadCitationCaller(),
            )
        )
        # Must NOT fabricate citations or keep an entity with zero valid evidence_ids
        self.assertEqual(res["classification_summary"]["kept_entities"], 0)
        self.assertEqual(res["classification_summary"]["historical_decisions_count"], 0)
        first_calls = len(calls)

        # Changing topic_hint must invalidate checkpoint and re-run classification
        asyncio.run(
            mine._classify_groups_async(
                db_path=self.db_path,
                discover_data=disc,
                preset=mine.PRESETS["lps"],
                checkpoint_path=ckpt,
                model="test-model",
                effort="low",
                concurrency=4,
                max_groups=50,
                min_score=0,
                owner_only=False,
                max_msgs_per_group=10,
                max_chars_per_msg=700,
                topic_hint="topic B",
                caller=BadCitationCaller(),
            )
        )
        self.assertEqual(len(calls), first_calls * 2)


if __name__ == "__main__":
    unittest.main()
