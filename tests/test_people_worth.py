"""People worth, labels and tags on synthetic v2 stores."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from packs.ingestion.primitives.deep_context_v2.db import queries, queries_share
from packs.ingestion.primitives.deep_context_v2.db.store import open_store
from packs.ingestion.primitives.deep_context_v2.lookup import matches
from packs.ingestion.primitives.deep_context_v2.synthesize.facts import OwnedIdentifiers, SynthesizedFacts
from packs.ingestion.primitives.share.store import TagStore
from packs.ingestion.primitives.deep_context_v2.db.queries_realize import FAMILY_COLUMNS

NOW = "2026-10-07T20:00:00Z"
LATER = "2026-10-07T21:00:00Z"


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = open_store(Path(self.tmp.name) / "store.sqlite")
        queries.upsert_candidates(self.conn, [("c1", "Jordan Bravo", 0, "{}", NOW), ("c2", "Casey Delta", 0, "{}", NOW)])
        self.conn.commit()

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def _parent(self, parent_id: str, *candidates: str) -> None:
        self.conn.executemany(
            "INSERT INTO candidate_parent (candidate_id, parent_id, reason, verdict_ref, created_at) VALUES (?, ?, 'human', NULL, ?)",
            [(candidate, parent_id, LATER) for candidate in candidates])
        self.conn.commit()

    def _facts(self, candidate_id: str, name: str) -> None:
        facts = SynthesizedFacts(canonical_name=name, aliases=(), employers=(), title="", school="", field_of_study="",
                                 location="", relationship_to_owner="", relationship_category="", topics=(),
                                 notable_events=(), identifiers=(), owned_identifiers=OwnedIdentifiers((), (), ()),
                                 shared_context=(), confidence=0.9, is_owner=False)
        self.conn.execute(
            "INSERT INTO facts (candidate_id, facts_json, input_fingerprint, model, reasoning_effort, synthesized_at) "
            "VALUES (?, ?, 'f', 'm', 'low', ?)", (candidate_id, json.dumps(facts.to_payload()), NOW))
        self.conn.commit()


class FamilyTagsTests(StoreTests):
    def test_a_merged_family_keeps_every_members_human_word(self) -> None:
        # Two people the human tagged separately: one labelled family (older), one later cleared.
        self._parent("p:a", "c1")
        self._parent("p:b", "c2")
        self.conn.executemany("INSERT INTO person_tags (candidate_id, tags, note, updated_at) VALUES (?, ?, ?, ?)",
                              [("c1", "is_family", "landlord", NOW), ("c2", "", "", LATER)])
        self.conn.commit()
        # Dedupe merges them: the family's tags are the union, so the label stands.
        self._parent("li:42", "c1", "c2")
        held = TagStore(self.conn).load()
        self.assertEqual(set(held), {"li:42"})
        self.assertEqual(held["li:42"].tags, frozenset({"is_family"}))
        self.assertEqual(queries_share.current_tags(self.conn)["li:42"].tags, "is_family")

    def test_tags_from_two_members_add_up(self) -> None:
        self._parent("li:42", "c1", "c2")
        self.conn.executemany("INSERT INTO person_tags (candidate_id, tags, note, updated_at) VALUES (?, ?, ?, ?)",
                              [("c1", "is_family", "", NOW), ("c2", "is_recruiter", "note", LATER)])
        self.conn.commit()
        held = queries_share.current_tags(self.conn)["li:42"]
        self.assertEqual(held.tags, "is_family|is_recruiter")
        self.assertEqual((held.note, held.updated_at), ("note", LATER))


class LookupTests(StoreTests):
    def test_a_typed_name_matches_one_written_name_not_words_pooled_across_the_family(self) -> None:
        self._parent("li:42", "c1", "c2")
        self._facts("c1", "Jordan Bravo")
        self._facts("c2", "Casey Delta")
        self.assertEqual([match.parent_id for match in matches(self.conn, name="Jordan Bravo")], ["li:42"])
        self.assertEqual([match.parent_id for match in matches(self.conn, name="casey")], ["li:42"])
        self.assertEqual(matches(self.conn, name="Jordan Delta"), [])


class PeopleWorthTests(StoreTests):
    def setUp(self) -> None:
        super().setUp()
        from unittest import mock
        from packs.ingestion.primitives.deep_context_v2.realize.realize import Realize
        from packs.ingestion.primitives.share.person_labels import PersonLabels
        from packs.ingestion.primitives.share.web.model import SharePeople
        from packs.ingestion.primitives.share.web.server import ShareRoutes

        signed_in_patch = mock.patch("packs.indexing.lib.cloud_suppress._is_signed_in", return_value=False)
        signed_in_patch.start()
        self.addCleanup(signed_in_patch.stop)

        self.root = Path(self.tmp.name)
        self._parent("p:a", "c1", "c2")
        self._facts("c1", "Jordan Bravo")
        self.conn.executemany("INSERT INTO candidate_sources VALUES (?, 'gmail_msgvault')", [("c1",), ("c2",)])
        self.conn.executemany("INSERT INTO candidate_identifiers VALUES (?, 'email', ?, ?)",
                              [(candidate, f"{candidate}@example.com", f"{candidate}@example.com")
                               for candidate in ("c1", "c2")])
        self.conn.execute("INSERT INTO worth (candidate_id, worth, decided_by, reason, input_fingerprint, created_at) "
                          "VALUES ('c1', 'maybe', 'machine', 'uncertain', 'v1', ?)", (NOW,))  # judged before 2026-10-28
        self.conn.commit()
        Realize(self.conn, self.root).run()
        PersonLabels(self.conn, self.root).run()
        queries_share.write_tags(self.conn, [("c1", "is_recruiter", "keep note", NOW)])
        self.people = SharePeople(self.conn, self.root)
        self.routes = ShareRoutes(self.conn, self.people, self.people.load)

    def post(self, path: str, payload: object):
        from test_logbook_people import Handler
        from urllib.parse import urlparse
        handler = Handler(body=json.dumps(payload).encode())
        self.assertTrue(self.routes.post(handler, urlparse(path)))
        return handler.response_status, json.loads(handler.wfile.getvalue())

    def test_worth_write_returns_human_worth_for_the_whole_family_and_keeps_tags(self) -> None:
        from dataclasses import asdict
        initial, = self.people.load()
        # A machine "maybe" from before the detectors is not a call: the page shows the person as not assessed.
        self.assertEqual((initial.worth, initial.worth_source, initial.reason), ("", "machine", "unjudged"))
        self.assertNotIn("share", asdict(initial))
        self.assertNotIn("share_source", asdict(initial))
        labels = [tuple(row) for row in self.conn.execute("SELECT * FROM person_labels")]
        # Keep ('yes') writes human worth for every member and keeps tags & families row in place.
        code, payload = self.post("/api/people/worth", {"ids": ["p:a"], "worth": "yes"})
        self.assertEqual(code, 200)
        updated, = payload["rows"]
        self.assertEqual((updated["worth"], updated["worth_source"], updated["reason"]), ("yes", "human", "human_worth"))
        self.assertEqual(updated["tags"], ["is_recruiter"])
        self.assertNotIn("share", updated)
        human = self.conn.execute("SELECT candidate_id, worth, reason, labels_json, input_fingerprint FROM worth "
                                  "WHERE decided_by = 'human' ORDER BY seq DESC LIMIT 2").fetchall()
        self.assertEqual({tuple(row) for row in human}, {(c, "yes", "human", None, None) for c in ("c1", "c2")})
        self.assertEqual([tuple(row) for row in self.conn.execute("SELECT * FROM person_labels")], labels)
        self.assertEqual(queries_share.current_tags(self.conn)["p:a"].note, "keep note")
        realized = f"SELECT {', '.join(FAMILY_COLUMNS)} FROM families"
        before = [tuple(row) for row in self.conn.execute(realized)]
        self.post("/api/people/worth", {"ids": ["p:a"], "worth": "yes"})
        self.assertEqual([tuple(row) for row in self.conn.execute(realized)], before)
        self.assertEqual(self.conn.execute("SELECT worth, reason FROM families").fetchone()[:], ("yes", "human_worth"))

        # Skip ('no') records human worth, stays in families (for People's Skip tab), and records a reversible skip suppression.
        code, payload = self.post("/api/people/worth", {"ids": ["p:a"], "worth": "no"})
        self.assertEqual(code, 200)
        self.assertEqual(payload["cloud_sync"], "local_only")
        skipped, = payload["rows"]
        self.assertEqual((skipped["worth"], skipped["worth_source"], skipped["reason"]), ("no", "human", "human_worth"))
        human_no = self.conn.execute("SELECT candidate_id, worth, reason, labels_json, input_fingerprint FROM worth "
                                     "WHERE decided_by = 'human' ORDER BY seq DESC LIMIT 2").fetchall()
        self.assertEqual({tuple(row) for row in human_no}, {(c, "no", "human", None, None) for c in ("c1", "c2")})
        self.assertEqual(queries_share.deleted_parents(self.conn), set())
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM families").fetchone()[0], 1)
        self.assertEqual(self.people.load()[0].worth, "no")
        # Flipping back to Keep ('yes') reverses the skip suppression cleanly.
        code, payload = self.post("/api/people/worth", {"ids": ["p:a"], "worth": "yes"})
        self.assertEqual(code, 200)
        self.assertEqual(payload["rows"][0]["worth"], "yes")

    def get(self, path: str):
        from test_logbook_people import Handler
        from urllib.parse import urlparse
        handler = Handler()
        self.assertTrue(self.routes.get(handler, urlparse(path)))
        return json.loads(handler.wfile.getvalue())

    def test_the_page_reads_its_view_from_the_table_and_follows_a_write(self) -> None:
        page = self.get("/api/people/page?limit=50")
        self.assertEqual((page["matching"], page["totals"], page["ids"]), (1, {"unjudged": 1}, []))
        row = dict(zip(page["columns"], page["rows"][0]))
        self.assertEqual((row["parent_id"], row["name"], row["tags"]), ("p:a", "Jordan Bravo", ["is_recruiter"]))
        self.assertEqual(self.get("/api/people/page?q=bravo")["matching"], 1)
        self.assertEqual(self.get("/api/people/page?q=casey")["matching"], 0)
        self.assertEqual(self.get("/api/people/page?filter.tags=is_recruiter&filter.channels=gmail")["matching"], 1)
        self.assertEqual(self.get("/api/people/page?filter.channels=whatsapp")["matching"], 0)
        self.assertEqual(self.get("/api/people/page?tab=yes")["matching"], 0)
        self.post("/api/people/worth", {"ids": ["p:a"], "worth": "yes"})
        page = self.get("/api/people/page?tab=yes&ids=1")
        self.assertEqual((page["matching"], page["totals"], page["ids"], page["rows"]), (1, {"yes": 1}, ["p:a"], []))
        # Skip moves the family to the Skip tab (reversible, stays visible in All & Skip tabs).
        code, payload = self.post("/api/people/worth", {"ids": ["p:a"], "worth": "no"})
        self.assertEqual(code, 200)
        self.assertEqual(payload["rows"][0]["worth"], "no")
        self.assertEqual(self.get("/api/people/page?limit=50")["matching"], 1)
        self.assertEqual(self.get("/api/people/page?tab=no")["matching"], 1)
        self.assertEqual(self.get("/api/people/page?tab=yes")["matching"], 0)

    def test_tags_keep_their_route_and_cannot_write_retired_decisions(self) -> None:
        code, payload = self.post("/api/people/tags", {"people": [{"parent_id": "p:a", "tags": ["is_family"]}]})
        self.assertEqual(code, 200)
        self.assertEqual(payload["rows"][0]["tags"], ["is_family"])
        self.assertEqual(payload["rows"][0]["worth_source"], "machine")
        for tag in ("share", "private"):
            self.assertEqual(self.post("/api/people/tags", {"people": [{"parent_id": "p:a", "tags": [tag]}]})[0], 400)

    def test_invalid_worth_requests_do_not_write(self) -> None:
        count = self.conn.execute("SELECT COUNT(*) FROM worth").fetchone()[0]
        for request in ({"ids": [], "worth": "yes"}, {"ids": ["p:a"], "worth": "maybe"}, {"ids": [1], "worth": "no"}, []):
            self.assertEqual(self.post("/api/people/worth", request)[0], 400)
        # An id that is no family on this machine writes nothing and comes back with no row.
        self.assertEqual(self.post("/api/people/worth", {"ids": ["missing"], "worth": "yes"}), (200, {"rows": []}))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM worth").fetchone()[0], count)

    def test_human_relationship_survives_label_refresh_and_tag_edits(self) -> None:
        from packs.ingestion.primitives.share.person_labels import PersonLabels

        before = [tuple(row) for row in self.conn.execute("SELECT * FROM person_labels")]
        code, payload = self.post("/api/people/relationship", {"parent_id": "p:a", "relationship_kind": "close_friend"})
        self.assertEqual(code, 200)
        self.assertEqual(payload["rows"][0]["relationship_kind"], "close_friend")
        self.assertEqual([tuple(row) for row in self.conn.execute("SELECT * FROM person_labels")], before)
        self.assertEqual(self.people.detail("p:a").relationship_kind_source, "human")
        self.assertNotIn("relationship_kind", self.people.detail("p:a").choice_p)
        self.assertEqual([tuple(row) for row in self.conn.execute(
            "SELECT candidate_id, relationship_kind FROM person_tags ORDER BY candidate_id")],
            [("c1", "close_friend"), ("c2", "close_friend")])
        self.post("/api/people/tags", {"people": [{"parent_id": "p:a", "tags": ["is_family"]}]})
        PersonLabels(self.conn, self.root).run()
        self.assertEqual(self.people.load()[0].relationship_kind, "close_friend")
        self.assertEqual(queries_share.current_tags(self.conn)["p:a"].note, "keep note")

    def test_relationship_controls_effective_flag_and_upload_labels(self) -> None:
        from packs.ingestion.primitives.share.store import share_rows

        self.conn.execute("INSERT INTO worth (candidate_id, worth, decided_by, reason, input_fingerprint, created_at) "
                          "VALUES ('c1', 'yes', 'machine', 'old', 'v2', ?)", (LATER,))
        self.conn.execute("UPDATE person_labels SET flag = 'family', labels_json = ?",
                          (json.dumps({"relationship_kind": "family", "relationship_kind_p": 0.9, "is_family": 0.9}),))
        self.conn.commit()
        self.assertEqual(self.people.detail("p:a").relationship_kind_source, "machine")
        self.assertEqual(share_rows(self.root / "store.sqlite"), ())
        for kind, flag in (("colleague", ""), ("family", "family"), ("romantic_partner", "romantic_partner")):
            self.assertEqual(self.post("/api/people/relationship", {"parent_id": "p:a", "relationship_kind": kind})[0], 200)
            self.assertEqual(self.people.load()[0].flag, flag)
            uploaded = share_rows(self.root / "store.sqlite")
            self.assertEqual(len(uploaded), int(not flag))
            if uploaded:
                self.assertEqual(json.loads(uploaded[0].labels_json)["relationship_kind"], kind)

    def test_rename_shows_everywhere_and_survives_refreshes(self) -> None:
        from packs.ingestion.primitives.deep_context_v2.realize.realize import Realize
        from packs.ingestion.primitives.share.person_labels import PersonLabels
        from packs.ingestion.primitives.share.store import share_rows

        self.conn.execute("INSERT INTO worth (candidate_id, worth, decided_by, reason, input_fingerprint, created_at) "
                          "VALUES ('c1', 'yes', 'machine', 'sure', 'v2', ?)", (LATER,))
        self.conn.commit()
        self.assertEqual(self.people.load()[0].name, "Jordan Bravo")
        code, payload = self.post("/api/people/name", {"parent_id": "p:a", "name": "  Jordan  B.  Bravo "})
        self.assertEqual(code, 200)
        self.assertEqual(payload["rows"][0]["name"], "Jordan B. Bravo")
        # Every member carries it; tags, note and relationship are untouched.
        self.assertEqual([tuple(row) for row in self.conn.execute(
            "SELECT candidate_id, name, tags, note FROM person_tags ORDER BY candidate_id")],
            [("c1", "Jordan B. Bravo", "is_recruiter", "keep note"), ("c2", "Jordan B. Bravo", "", "")])
        self.assertIn("Jordan Bravo", self.people.detail("p:a").aliases)
        self.assertEqual(share_rows(self.root / "store.sqlite")[0].full_name, "Jordan B. Bravo")
        self.assertEqual([match.name for match in matches(self.conn, name="B. Bravo")], ["Jordan B. Bravo"])
        # A labels pass and a realize keep it; the facts never changed.
        PersonLabels(self.conn, self.root).run()
        Realize(self.conn, self.root).run()
        self.assertEqual(self.people.load()[0].name, "Jordan B. Bravo")
        with (self.root / "network-import/merged/people.csv").open(encoding="utf-8") as handle:
            self.assertIn("Jordan B. Bravo", handle.read())
        self.assertEqual(json.loads(self.conn.execute("SELECT facts_json FROM facts").fetchone()[0])["canonical_name"], "Jordan Bravo")
        for request in ({"parent_id": "p:a", "name": "  "}, {"parent_id": "", "name": "X"}, {"name": "X"}, []):
            self.assertEqual(self.post("/api/people/name", request)[0], 400)

    def test_a_merged_family_wears_the_newest_name_whatever_was_tagged_since(self) -> None:
        self.conn.execute(
            "INSERT INTO person_tags (candidate_id, tags, note, updated_at, name, name_updated_at) VALUES ('c2', '', '', ?, 'Casey Delta', ?)",
            (NOW, NOW))
        self.conn.execute("UPDATE person_tags SET name = 'Jordan Bravo', name_updated_at = ? WHERE candidate_id = 'c1'", (LATER,))
        self.conn.commit()
        self.assertEqual(queries_share.names_by_parent(self.conn), {"p:a": "Jordan Bravo"})
        # A later tag edit on the other member moves its updated_at, not the name's time.
        self.post("/api/people/tags", {"people": [{"parent_id": "p:a", "tags": ["is_family"]}]})
        self.assertEqual(queries_share.names_by_parent(self.conn), {"p:a": "Jordan Bravo"})

    def test_relationship_keeps_the_latest_family_note(self) -> None:
        queries_share.write_tags(self.conn, [("c2", "is_family", "latest note", LATER)])
        self.post("/api/people/relationship", {"parent_id": "p:a", "relationship_kind": "friend"})
        held = queries_share.current_tags(self.conn)["p:a"]
        self.assertEqual((set(held.tags.split("|")), held.note), ({"is_recruiter", "is_family"}, "latest note"))

    def test_relationship_validation_does_not_write(self) -> None:
        for request in ({"parent_id": "p:a", "relationship_kind": "invalid"},
                        {"parent_id": "p:a"}, [], {"parent_id": 1, "relationship_kind": "family"}):
            self.assertEqual(self.post("/api/people/relationship", request)[0], 400)

    def test_unjudged_worth_and_source_are_empty(self) -> None:
        self.conn.execute("DELETE FROM worth")
        self.conn.commit()
        row, = self.people.load()
        self.assertEqual((row.worth, row.worth_source, row.reason), ("", "", "unjudged"))

    def test_changed_profile_keeps_in_progress_until_labels_refresh(self) -> None:
        from packs.ingestion.primitives.deep_context_v2.db import queries_review
        from packs.ingestion.primitives.deep_context_v2.realize.realize import Realize
        from packs.ingestion.primitives.share.person_labels import PersonLabels
        queries_review.insert_linkedin(self.conn, "c1", "https://www.linkedin.com/in/jordan-bravo",
                                       "4242", "human_override", "confirmed", "f1", NOW)
        self._parent("li:4242", "c1", "c2")
        self.conn.commit()
        # The page shows the family under its new key once realize has written it; the labels still name
        # the old profile until their pass runs, and the row says so.
        self.assertEqual(self.people.load(), ())
        Realize(self.conn, self.root).run()
        self.assertTrue(self.people.load()[0].in_progress)
        PersonLabels(self.conn, self.root).run()
        self.assertFalse(self.people.load()[0].in_progress)
        self.assertEqual(self.post("/api/people/worth", {"ids": ["li:4242"], "worth": "yes"})[0], 200)

    def test_real_http_rows_and_worth_write_use_the_same_contract(self) -> None:
        import threading
        import urllib.request
        from http.server import HTTPServer
        from packs.ingestion.primitives.share.web.server import make_handler

        server = HTTPServer(("127.0.0.1", 0), make_handler(self.routes))
        self.addCleanup(server.server_close)
        # Serve each request on the store's owning thread.
        url = f"http://127.0.0.1:{server.server_port}/api/people/"
        answers = []
        def request() -> None:
            body = json.dumps({"ids": ["p:a"], "worth": "yes"}).encode()
            with urllib.request.urlopen(urllib.request.Request(url + "worth", data=body), timeout=5) as response:
                answers.append(json.loads(response.read()))
            with urllib.request.urlopen(url + "rows", timeout=5) as response:
                answers.append(json.loads(response.read()))
            relationship = json.dumps({"parent_id": "p:a", "relationship_kind": "colleague"}).encode()
            with urllib.request.urlopen(urllib.request.Request(url + "relationship", data=relationship), timeout=5) as response:
                answers.append(json.loads(response.read()))
            with urllib.request.urlopen(url + "person?id=p%3Aa", timeout=5) as response:
                answers.append(json.loads(response.read()))
        client = threading.Thread(target=request)
        client.start()
        for _ in range(4):
            server.handle_request()
        client.join(5)
        updated = answers[0]["rows"][0]
        payload = answers[1]
        row = dict(zip(payload["columns"], payload["rows"][0]))
        self.assertEqual(row, updated)
        self.assertEqual((row["worth"], row["worth_source"]), ("yes", "human"))
        self.assertNotIn("share", payload["columns"])
        self.assertEqual(answers[2]["rows"][0]["relationship_kind"], "colleague")
        self.assertEqual(answers[3]["relationship_kind_source"], "human")
        self.assertNotIn("relationship_kind", answers[3]["choice_p"])

    def _family_rows(self, candidates: tuple[str, ...], parent_id: str) -> dict[str, int]:
        """table -> rows naming one of the candidates or the parent, for every table keyed by either."""
        found: dict[str, int] = {}
        for (table,) in self.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name <> 'sqlite_sequence'"):
            columns = {row["name"] for row in self.conn.execute(f"PRAGMA table_info({table})")}
            keys = [column for column in ("candidate_id", "candidate_a", "candidate_b") if column in columns]
            clauses = [f"{column} IN ({', '.join('?' * len(candidates))})" for column in keys]
            params: list[str] = [value for _ in keys for value in candidates]
            if "parent_id" in columns:
                clauses.append("parent_id = ?")
                params.append(parent_id)
            if clauses:
                found[table] = self.conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {' OR '.join(clauses)}", params).fetchone()[0]
        return found

    def _seed_every_table(self, candidates: tuple[str, str], parent_id: str) -> None:
        first, second = candidates
        self.conn.executemany("INSERT INTO candidate_names VALUES (?, ?)", [(c, f"name {c}") for c in candidates])
        self.conn.executemany("INSERT INTO bundles VALUES (?, '{\"groups\": [], \"messages\": []}', 'f', ?)", [(c, NOW) for c in candidates])
        self.conn.execute("INSERT INTO pair_verdicts VALUES (?, ?, 's', 1, 0.9, 'same', ?)", (first, second, NOW))
        self.conn.execute("INSERT INTO candidate_linkedins (candidate_id, linkedin_url, member_id, origin, verdict, decided_by, "
                          "judgment_fingerprint, confidence, reason, created_at) VALUES "
                          "(?, 'https://www.linkedin.com/in/example', '7', 'research', 'needs_review', 'machine', 'j', 0.5, '', ?)",
                          (first, NOW))
        self.conn.execute("INSERT INTO research VALUES (?, ?, 'failed', NULL, ?)", (f"h-{parent_id}", parent_id, NOW))
        self.conn.execute("INSERT INTO review_queue VALUES (?, 'detach', '', '', ?)", (parent_id, NOW))
        self.conn.commit()

    def test_delete_hides_one_family_and_keeps_every_row(self) -> None:
        from packs.ingestion.primitives.deep_context_v2.realize.realize import Realize
        from packs.ingestion.primitives.share.person_labels import PersonLabels
        queries.upsert_candidates(self.conn, [("c3", "Riley Echo", 0, "{}", NOW), ("c4", "Riley E", 0, "{}", NOW)])
        self._parent("p:b", "c3", "c4")
        self._facts("c3", "Riley Echo")
        self.conn.executemany("INSERT INTO candidate_sources VALUES (?, 'imessage')", [("c3",), ("c4",)])
        self.conn.executemany("INSERT INTO candidate_identifiers VALUES (?, 'phone', ?, ?)",
                              [("c3", "+15550100", "+15550100"), ("c4", "+15550101", "+15550101")])
        self.conn.execute("INSERT INTO worth (candidate_id, worth, decided_by, reason, input_fingerprint, created_at) "
                          "VALUES ('c3', 'yes', 'machine', 'close', 'v1', ?)", (NOW,))
        self.conn.commit()
        Realize(self.conn, self.root).run()
        PersonLabels(self.conn, self.root).run()
        queries_share.write_tags(self.conn, [("c3", "is_family", "", NOW)])
        self._seed_every_table(("c1", "c2"), "p:a")
        self._seed_every_table(("c3", "c4"), "p:b")
        self.conn.execute("INSERT INTO pair_verdicts VALUES ('c1', 'c3', 's', 0, 0.9, 'different', ?)", (NOW,))
        self.conn.commit()
        self.assertEqual({row.parent_id for row in self.people.load()}, {"p:a", "p:b"})
        kept = self._family_rows(("c3", "c4"), "p:b")
        deleted = self._family_rows(("c1", "c2"), "p:a")
        keyed = {table for table, count in deleted.items() if count}
        self.assertTrue({"candidates", "candidate_names", "candidate_identifiers", "candidate_sources", "bundles", "facts",
                         "candidate_parent", "pair_verdicts", "worth", "candidate_linkedins", "research", "person_tags",
                         "person_labels", "review_queue"} <= keyed)

        self.assertEqual(self.post("/api/people/delete", {"ids": ["p:a"]}), (200, {"deleted": 1, "cloud_sync": "local_only"}))

        self.assertEqual(self._family_rows(("c1", "c2"), "p:a"), {**deleted, "deleted_parents": 1, "families": 0})
        self.assertEqual(self._family_rows(("c3", "c4"), "p:b"), kept)
        self.assertIsNone(self.people.detail("p:a"))
        self.assertEqual([row.parent_id for row in self.people.load()], ["p:b"])
        # The labels pass (Refresh signals) walks the families table: the deleted family is not there.
        PersonLabels(self.conn, self.root).run()
        self.assertEqual([row.parent_id for row in self.people.load()], ["p:b"])
        from packs.ingestion.primitives.deep_context_v2.db import queries_realize, queries_worth
        self.assertNotIn("p:a", {member.family_key for member in queries_worth.members_with_facts(self.conn)})
        self.assertNotIn("p:a", {member.parent_id for member in queries_realize.members_of_talked_to_parents(self.conn)})

    def test_delete_takes_the_families_named_and_rejects_a_malformed_request(self) -> None:
        before = self._family_rows(("c1", "c2"), "p:a")
        for request in ({"ids": []}, {"ids": [1]}, []):
            self.assertEqual(self.post("/api/people/delete", request)[0], 400)
        self.assertEqual(self._family_rows(("c1", "c2"), "p:a"), before)
        self.assertEqual(self.post("/api/people/delete", {"ids": ["p:a", "p:missing"]})[0], 200)
        self.assertEqual([row.parent_id for row in self.people.load()], [])


    def test_delete_takes_the_person_out_of_search_and_syncs_the_cloud(self) -> None:
        """Delete reaches search at once: the person leaves local DuckDB and triggers cloud suppression;
        deleted_slugs stays fail-closed even if another family shares the slug."""
        from unittest import mock

        import duckdb

        from packs.indexing.lib.cloud_suppress import DrainResult
        from packs.indexing.lib.drop_people import INDEX_RELATIVE
        imported = json.dumps({"linkedin_url": "https://www.linkedin.com/in/Riley-Echo/"})
        queries.upsert_candidates(self.conn, [("candidate:linkedin:42", "Riley Echo", 0, imported, NOW),
                                              ("candidate:linkedin:43", "Sam Fox", 0,
                                               json.dumps({"linkedin_url": "https://www.linkedin.com/in/sam-fox"}), NOW)])
        self._parent("li:42", "candidate:linkedin:42")
        self._parent("li:43", "candidate:linkedin:43")
        self.conn.executemany("INSERT INTO candidate_sources VALUES (?, 'linkedin')",
                              [("candidate:linkedin:42",), ("candidate:linkedin:43",)])
        self.conn.commit()
        index = self.root / INDEX_RELATIVE
        index.parent.mkdir(parents=True, exist_ok=True)
        with duckdb.connect(str(index)) as conn:
            conn.execute("CREATE TABLE local_person_profiles (id VARCHAR, person_id VARCHAR, public_identifier VARCHAR)")
            conn.execute("CREATE TABLE local_people_positions (id VARCHAR, person_id VARCHAR)")
            conn.execute("CREATE TABLE local_companies (id VARCHAR)")
            conn.execute("INSERT INTO local_person_profiles VALUES ('r', 'r', 'riley-echo'), ('s', 's', 'sam-fox')")
            conn.execute("INSERT INTO local_people_positions VALUES ('r-0', 'r'), ('s-0', 's')")
            conn.execute("INSERT INTO local_companies VALUES ('co')")

        with mock.patch("packs.ingestion.primitives.share.web.model.drain_pending_suppressions",
                        return_value=DrainResult("synced", synced=1)) as drain:
            self.assertEqual(
                self.post("/api/people/delete", {"ids": ["li:42"]}),
                (200, {"deleted": 1, "cloud_sync": "synced"}),
            )
        with duckdb.connect(str(index), read_only=True) as conn:
            self.assertEqual(conn.execute("SELECT public_identifier FROM local_person_profiles").fetchall(), [("sam-fox",)])
            self.assertEqual(conn.execute("SELECT id FROM local_people_positions").fetchall(), [("s-0",)])
            self.assertEqual(conn.execute("SELECT id FROM local_companies").fetchall(), [("co",)])
        drain.assert_called_once_with(self.root.parent, data_root=self.root)
        # Fail-closed: a deleted slug stays in deleted_slugs even if another family row carries it.
        self.conn.execute(f"INSERT INTO families ({', '.join(FAMILY_COLUMNS)}) VALUES ({', '.join('?' * len(FAMILY_COLUMNS))})",
                          ("p:z", "Riley-Echo", *[""] * 8, "{}", ""))
        self.assertEqual(queries_share.deleted_slugs(self.conn), {"riley-echo"})

    def test_skip_drops_linkedin_and_non_linkedin_from_search_and_drains_cloud_suppress(self) -> None:
        from unittest import mock

        import duckdb

        from packs.indexing.lib.cloud_suppress import DrainResult
        from packs.indexing.lib.drop_people import INDEX_RELATIVE
        from packs.indexing.lib.identity import stable_person_id_from_key

        imported = json.dumps({"linkedin_url": "https://www.linkedin.com/in/Riley-Echo/"})
        queries.upsert_candidates(self.conn, [("candidate:linkedin:42", "Riley Echo", 0, imported, NOW)])
        self._parent("li:42", "candidate:linkedin:42")
        self.conn.execute("INSERT INTO candidate_sources VALUES ('candidate:linkedin:42', 'linkedin')")
        self.conn.commit()
        p_a_pid = stable_person_id_from_key("id:p:a")
        index = self.root / INDEX_RELATIVE
        index.parent.mkdir(parents=True, exist_ok=True)
        with duckdb.connect(str(index)) as conn:
            conn.execute("CREATE TABLE local_person_profiles (id VARCHAR, person_id VARCHAR, public_identifier VARCHAR)")
            conn.execute("CREATE TABLE local_people_positions (id VARCHAR, person_id VARCHAR)")
            conn.execute(
                "INSERT INTO local_person_profiles VALUES ('r', 'r', 'riley-echo'), (?, ?, '')",
                [p_a_pid, p_a_pid],
            )
            conn.execute("INSERT INTO local_people_positions VALUES ('r-0', 'r'), ('a-0', ?)", [p_a_pid])

        # Skipping a non-LinkedIn p: family drops it from local DuckDB and keeps it in families (Skip tab).
        with mock.patch("packs.ingestion.primitives.share.web.model.drain_pending_suppressions",
                        return_value=DrainResult("synced", synced=1)) as drain:
            code, payload = self.post("/api/people/worth", {"ids": ["p:a"], "worth": "no"})
            self.assertEqual(code, 200)
            self.assertEqual(payload["cloud_sync"], "synced")
            self.assertEqual(payload["rows"][0]["worth"], "no")
        drain.assert_called_once_with(self.root.parent, data_root=self.root)
        with duckdb.connect(str(index), read_only=True) as conn:
            self.assertEqual(conn.execute("SELECT person_id FROM local_person_profiles").fetchall(), [("r",)])
            self.assertEqual(conn.execute("SELECT id FROM local_people_positions").fetchall(), [("r-0",)])

        # Skipping a LinkedIn family drops it from local DuckDB AND drains cloud suppression.
        with mock.patch("packs.ingestion.primitives.share.web.model.drain_pending_suppressions",
                        return_value=DrainResult("synced", synced=1)) as drain:
            code, payload = self.post("/api/people/worth", {"ids": ["li:42"], "worth": "no"})
            self.assertEqual(code, 200)
            self.assertEqual(payload["cloud_sync"], "synced")
        drain.assert_called_once_with(self.root.parent, data_root=self.root)
        with duckdb.connect(str(index), read_only=True) as conn:
            self.assertEqual(conn.execute("SELECT person_id FROM local_person_profiles").fetchall(), [])
            self.assertEqual(conn.execute("SELECT id FROM local_people_positions").fetchall(), [])

    def test_open_store_backfills_deleted_parents_into_suppressions_and_keeps_human_skips(self) -> None:
        from packs.ingestion.primitives.deep_context_v2.db.store import open_store
        from packs.ingestion.primitives.privacy.suppressions import list_suppressions

        # Store located under <root>/deep-context/deep-context-v2.sqlite so data_root is <root>.
        dc_dir = self.root / "deep-context"
        dc_dir.mkdir(parents=True, exist_ok=True)
        store_file = dc_dir / "deep-context-v2.sqlite"
        conn = open_store(store_file)
        queries.upsert_candidates(conn, [("c1", "Jordan Bravo", 0, "{}", NOW), ("c2", "Casey Delta", 0, "{}", NOW)])
        conn.executemany(
            "INSERT INTO candidate_parent (candidate_id, parent_id, reason, verdict_ref, created_at) VALUES (?, ?, 'human', NULL, ?)",
            [("c1", "p:del", NOW), ("c2", "p:skip", NOW)],
        )
        conn.execute("INSERT INTO deleted_parents (parent_id, deleted_at) VALUES ('p:del', ?)", (NOW,))
        conn.execute(
            "INSERT INTO worth (candidate_id, worth, decided_by, reason, input_fingerprint, created_at) "
            "VALUES ('c2', 'no', 'human', 'human', NULL, ?)",
            (LATER,),
        )
        conn.commit()
        conn.close()

        reopened = open_store(store_file)
        try:
            # Fail-closed: existing deleted_parents stay deleted and are backfilled into suppressions.sqlite;
            # human worth='no' is NOT auto-deleted into deleted_parents.
            self.assertEqual(queries_share.deleted_parents(reopened), {"p:del"})
            records = list_suppressions(self.root, kind="delete", active_only=True)
            self.assertEqual(len(records), 1)
            self.assertIn("p:del", records[0].keys.get("parent_id", ()))
        finally:
            reopened.close()

    def test_skip_retry_recovers_after_transient_duckdb_drop_failure(self) -> None:
        from unittest import mock

        import duckdb

        from packs.indexing.lib.drop_people import INDEX_RELATIVE
        from packs.indexing.lib.identity import stable_person_id_from_key

        p_a_pid = stable_person_id_from_key("id:p:a")
        index = self.root / INDEX_RELATIVE
        index.parent.mkdir(parents=True, exist_ok=True)
        with duckdb.connect(str(index)) as dcon:
            dcon.execute("CREATE TABLE local_person_profiles (id VARCHAR, person_id VARCHAR, public_identifier VARCHAR)")
            dcon.execute("INSERT INTO local_person_profiles VALUES (?, ?, '')", [p_a_pid, p_a_pid])

        # First Skip commits worth='no' + suppression ledger entry, then fails while rewriting DuckDB.
        with mock.patch("packs.ingestion.primitives.share.web.model.drop_suppressed_from_duckdb", side_effect=OSError("busy")):
            with self.assertRaises(OSError):
                self.post("/api/people/worth", {"ids": ["p:a"], "worth": "no"})
        self.assertEqual(self.people.load()[0].worth, "no")
        with duckdb.connect(str(index), read_only=True) as dcon:
            self.assertEqual(dcon.execute("SELECT person_id FROM local_person_profiles").fetchall(), [(p_a_pid,)])

        # Retrying Skip cleans up DuckDB cleanly.
        code, payload = self.post("/api/people/worth", {"ids": ["p:a"], "worth": "no"})
        self.assertEqual(code, 200)
        self.assertEqual(payload["rows"][0]["worth"], "no")
        with duckdb.connect(str(index), read_only=True) as dcon:
            self.assertEqual(dcon.execute("SELECT person_id FROM local_person_profiles").fetchall(), [])


class DeletedImportTests(StoreTests):
    def test_an_import_keeps_a_deleted_family_hidden(self) -> None:
        from packs.ingestion.primitives.deep_context_v2.db import queries_share
        from packs.ingestion.primitives.deep_context_v2.import_load.load import MESSAGES_CSV, OWNER_JSON, ImportLoad
        root = Path(self.tmp.name) / "data"
        (root / OWNER_JSON).parent.mkdir(parents=True)
        (root / OWNER_JSON).write_text("{}")
        (root / MESSAGES_CSV).parent.mkdir(parents=True)
        (root / MESSAGES_CSV).write_text("full_name,source_channels,primary_phone\nRiley Echo,imessage,+15550100\n")
        ImportLoad(self.conn, root).execute()
        self._parent("p:riley", "candidate:phone:+15550100")
        queries_share.delete_parents(self.conn, ("p:riley",), NOW)

        ImportLoad(self.conn, root).execute()

        parent = self.conn.execute("SELECT parent_id FROM current_parent WHERE candidate_id = 'candidate:phone:+15550100'")
        self.assertEqual(parent.fetchone()[0], "p:riley")
        self.assertEqual(queries_share.deleted_parents(self.conn), {"p:riley"})


class DeletedMembersStayTests(StoreTests):
    def test_a_deleted_familys_members_never_move_and_a_live_member_joining_it_stays_hidden(self) -> None:
        from packs.ingestion.primitives.deep_context_v2.db import queries_share
        from packs.ingestion.primitives.deep_context_v2.db.queries_dedupe import append_parent_rows, current_parents
        self._parent("p:gone", "c1")
        self._parent("p:live", "c2")
        queries_share.delete_parents(self.conn, ("p:gone",), NOW)

        append_parent_rows(self.conn, [("c1", "li:7", "judge_confirmed", "candidate_linkedins:1", LATER),
                                       ("c2", "p:gone", "sol_same", "pair_verdicts:c1|c2|s", LATER)])

        self.assertEqual(current_parents(self.conn), {"c1": "p:gone", "c2": "p:gone"})

    def test_dedupe_and_research_leave_a_deleted_family_out(self) -> None:
        from packs.ingestion.primitives.deep_context_v2.db import queries_share
        from packs.ingestion.primitives.deep_context_v2.db.queries_dedupe import facts_fingerprints
        from packs.ingestion.primitives.deep_context_v2.db.schema import VIEW_TABLES
        from packs.ingestion.primitives.deep_context_v2.enrich.family import load_families
        from packs.ingestion.primitives.deep_context_v2.enrich.research import ResearchStep
        self._parent("p:gone", "c1")
        self._parent("p:live", "c2")
        self._facts("c1", "Jordan Bravo")
        self._facts("c2", "Casey Delta")
        self.conn.executemany("INSERT INTO worth (candidate_id, worth, decided_by, reason, input_fingerprint, created_at) "
                              "VALUES (?, 'yes', 'machine', 'close', 'v1', ?)", [("c1", NOW), ("c2", NOW)])
        queries_share.delete_parents(self.conn, ("p:gone",), NOW)

        self.assertEqual(set(facts_fingerprints(self.conn)), {"c2"})
        research = ResearchStep(self.conn, Path(self.tmp.name), limit=None)
        # What Node.run enforces: only declared tables, a declared view read through its tables.
        research._implied_reads = {table for view in research.reads for table in VIEW_TABLES.get(view, ())}
        self.conn.set_authorizer(research._authorizer)
        try:
            families = load_families(self.conn)
        finally:
            self.conn.set_authorizer(None)
        self.assertEqual([family.parent_id for family in families], ["p:live"])


class WorthMigrationTests(StoreTests):
    def test_schema_five_adds_relationship_without_changing_existing_rows(self) -> None:
        self.conn.execute("INSERT INTO person_tags (candidate_id, tags, note, updated_at) "
                          "VALUES ('c1', 'is_family', 'keep note', ?)", (NOW,))
        self.conn.execute("ALTER TABLE person_tags DROP COLUMN relationship_kind")
        self.conn.execute("UPDATE meta SET value = '5' WHERE key = 'schema_version'")
        self.conn.commit()
        self.conn.close()
        self.conn = open_store(Path(self.tmp.name) / "store.sqlite")
        self.assertEqual(tuple(self.conn.execute("SELECT candidate_id, tags, note, updated_at, relationship_kind "
                                                "FROM person_tags").fetchone()),
                         ("c1", "is_family", "keep note", NOW, None))

    def test_schema_four_drops_derived_share_and_only_the_retired_tags(self) -> None:
        from packs.ingestion.primitives.deep_context_v2.db.schema import SCHEMA_VERSION
        self.conn.execute("CREATE TABLE share (candidate_id TEXT PRIMARY KEY, share TEXT)")
        self.conn.execute("CREATE VIEW current_share AS SELECT * FROM share")
        self.conn.execute("INSERT INTO share VALUES ('c1', 'yes')")
        self.conn.execute("INSERT INTO person_tags (candidate_id, tags, note, updated_at) VALUES ('c1', 'is_family|private|share|is_recruiter', 'keep note', ?)", (NOW,))
        self.conn.execute("INSERT INTO person_tags (candidate_id, tags, note, updated_at) VALUES ('c2', 'private|share', '', ?)", (LATER,))
        self.conn.execute("UPDATE meta SET value = '4' WHERE key = 'schema_version'")
        self.conn.commit()
        self.conn.close()
        self.conn = open_store(Path(self.tmp.name) / "store.sqlite")
        self.assertEqual(self.conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()[0], str(SCHEMA_VERSION))
        self.assertEqual(self.conn.execute("SELECT name FROM sqlite_master WHERE name IN ('share', 'current_share')").fetchall(), [])
        self.assertEqual([tuple(row) for row in self.conn.execute("SELECT tags, note, updated_at FROM person_tags ORDER BY candidate_id")],
                         [("is_family|is_recruiter", "keep note", NOW), ("", "", LATER)])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM candidates").fetchone()[0], 2)
        self.conn.close()
        self.conn = open_store(Path(self.tmp.name) / "store.sqlite")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM person_tags").fetchone()[0], 2)


if __name__ == "__main__":
    unittest.main()
