from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from packs.indexing.lib.artifacts import build_education_corpus, stable_school_uuid
from packs.indexing.lib.identity import school_uuid
from packs.indexing.lib.school_parents import (
    MAPPING_PATH,
    apply_canonical_names,
    apply_same_names,
    flatten,
    normalize_name,
    school_rows,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packs/search/primitives/local"))
import local_resolve_education  # noqa: E402


REVIEWS_PATH = MAPPING_PATH.with_name("school_parent_reviews.jsonl")


def row(school_id, name, key=None, parent_id=None, source=None):
    return {"id": school_id, "key": key, "school_name": name, "parent_id": parent_id, "source": source}


def rows_of(*items):
    return {item["id"]: item for item in items}


class NormalizeNameTest(unittest.TestCase):
    def test_folds_case_accents_punctuation_the_and_alias(self):
        self.assertEqual(normalize_name("The Università-di Padova (UNIPD)"), "universita di padova")


class SameNamesTest(unittest.TestCase):
    def test_name_keyed_school_joins_the_provider_school(self):
        rows = rows_of(row("a", "The Wharton School", "provider:5290", source="seed"), row("b", "Wharton School", "name:wharton"))
        self.assertEqual(apply_same_names(rows, {}), 1)
        self.assertEqual((rows["b"]["parent_id"], rows["b"]["source"]), ("a", "name"))

    def test_two_provider_schools_stay_apart(self):
        rows = rows_of(row("a", "Lincoln High School", "provider:1"), row("b", "Lincoln High School", "provider:2"), row("c", "Lincoln High School", "name:lincoln"))
        self.assertEqual(apply_same_names(rows, {}), 0)

    def test_largest_name_keyed_school_wins_without_a_provider(self):
        rows = rows_of(row("a", "Menlo Atherton High", "name:a"), row("b", "Menlo-Atherton High", "name:b"))
        apply_same_names(rows, {"b": 9, "a": 1})
        self.assertEqual(rows["a"]["parent_id"], "b")
        self.assertIsNone(rows["b"]["parent_id"])

    def test_reviewed_rows_keep_their_decision(self):
        rows = rows_of(row("a", "X", "provider:1"), row("b", "X", "name:x", source="manual"))
        self.assertEqual(apply_same_names(rows, {}), 0)


class CanonicalNamesTest(unittest.TestCase):
    def test_translation_rolls_up_and_unchanged_is_reviewed(self):
        rows = rows_of(row("kth", "KTH Royal Institute of Technology"), row("kung", "Kungliga tekniska högskolan", "provider:4814"))
        apply_canonical_names(rows, ["kth", "kung"], {"Kungliga tekniska högskolan": "KTH Royal Institute of Technology"}, {})
        self.assertEqual(rows["kung"]["parent_id"], "kth")
        self.assertEqual((rows["kth"]["parent_id"], rows["kth"]["source"]), (None, "llm"))

    def test_unknown_canonical_name_leaves_no_parent(self):
        rows = rows_of(row("a", "Some College"))
        apply_canonical_names(rows, ["a"], {"Some College": "Nowhere University"}, {})
        self.assertEqual((rows["a"]["parent_id"], rows["a"]["source"]), (None, "llm"))


    def test_a_school_the_model_left_out_does_not_join_a_name_that_normalizes_to_nothing(self):
        rows = rows_of(row("a", "武汉大学"), row("b", "Stanford University"))
        apply_canonical_names(rows, ["b"], {}, {"a": 9})
        self.assertIsNone(rows["b"]["parent_id"])
        self.assertEqual(rows["b"]["source"], "llm")


class FlattenTest(unittest.TestCase):
    def test_chain_points_at_the_top(self):
        rows = rows_of(row("a", "A", parent_id="b"), row("b", "B", parent_id="c"), row("c", "C"))
        flatten(rows)
        self.assertEqual((rows["a"]["parent_id"], rows["b"]["parent_id"], rows["c"]["parent_id"]), ("c", "c", None))

    def test_loop_keeps_one_top(self):
        rows = rows_of(row("a", "A", parent_id="b"), row("b", "B", parent_id="a"), row("c", "C", parent_id="b"))
        flatten(rows)
        self.assertEqual((rows["a"]["parent_id"], rows["b"]["parent_id"], rows["c"]["parent_id"]), (None, "a", "a"))


class LocalSubSchoolTest(unittest.TestCase):
    def test_a_sub_school_name_resolves_to_the_parent_through_people_rows(self):
        class Query:
            def __init__(self, rows):
                self.rows = rows

            def query(self, **_):
                return SimpleNamespace(rows=self.rows)

        schools = Query([])
        education = Query([SimpleNamespace(id="e1", model_extra={"canonical_education_id": "harvard"})])
        namespaces = {"schools": schools, "education": education}
        with mock.patch.object(local_resolve_education.local_backend, "namespace", namespaces.get):
            result = asyncio.run(local_resolve_education.resolve_name("Harvard Business School", limit=100))
        self.assertEqual(result["resolved_ids"], ["harvard"])


class MappingFileTest(unittest.TestCase):
    def test_ids_match_their_keys_and_parents_exist_at_the_top(self):
        rows = school_rows()
        for school in rows.values():
            if school["key"]:
                self.assertEqual(school_uuid(school["key"]), school["id"])
            if school["parent_id"]:
                self.assertIsNone(rows[school["parent_id"]]["parent_id"])

    def test_the_file_keeps_every_reviewed_decision(self):
        rows = school_rows()
        with REVIEWS_PATH.open(encoding="utf-8") as handle:
            reviews = [json.loads(line) for line in handle if line.strip()]

        def family(school):
            return school["parent_id"] or school["id"]

        tops_by_name = {}
        for school in rows.values():
            tops_by_name.setdefault(normalize_name(school["school_name"]), set()).add(family(school))
        for review in reviews:
            school = rows[review["id"]]
            if review["decision"] == "merge":
                self.assertIn(family(school), tops_by_name[normalize_name(review["parent"])], review["child"])
            elif school["parent_id"] and review["decision"].startswith(("split", "reject")):
                self.assertNotEqual(rows[school["parent_id"]]["school_name"], review["parent"], review["child"])

    def test_kth_rolls_up_in_the_built_corpus(self):
        people = [
            {"name": "A", "linkedin_url": "https://linkedin.com/in/a", "education": json.dumps([{"school_id": "4814", "school_name": "Kungliga tekniska högskolan"}])},
            {"name": "B", "linkedin_url": "https://linkedin.com/in/b", "education": json.dumps([{"school_name": "KTH Royal Institute of Technology"}])},
        ]
        result = build_education_corpus(people)
        kth = stable_school_uuid({"school_name": "KTH Royal Institute of Technology"})
        self.assertEqual({rec["canonical_education_id"] for rec in result["education"]}, {kth})
        self.assertEqual(len({rec["education_id"] for rec in result["education"]}), 2)
        self.assertEqual([(s["id"], s["school_name"], s["person_count"]) for s in result["schools"]], [(kth, "KTH Royal Institute of Technology", 2)])

    def test_curated_subschools_and_twins_roll_up_with_distinct_campus_guardrails(self):
        rows = school_rows()

        def by_prefix(prefix):
            matches = [row_id for row_id in rows if row_id.startswith(prefix)]
            self.assertEqual(len(matches), 1, prefix)
            return rows[matches[0]]

        def family(prefix):
            school = by_prefix(prefix)
            return school["parent_id"] or school["id"]

        # Positive consolidations
        self.assertEqual(family("2887844e"), family("96051267"))  # Lauder Institute -> UPenn
        self.assertEqual(family("2df238ff"), family("55eaed1a"))  # Stanford in Berlin -> Stanford
        self.assertEqual(family("5167e290"), family("55eaed1a"))  # Stanford Centre Cape Town -> Stanford
        self.assertEqual(family("bbe9fbf5"), family("623b56d4"))  # ECornell -> Cornell
        self.assertEqual(family("d2822aab"), family("1e6c37b5"))  # City St George's -> City, Univ of London
        self.assertEqual(family("dbf3df52"), family("f6471a27"))  # Northeastern (CN) name -> provider

        # Negative guardrails: distinct institutions stay apart
        self.assertNotEqual(family("00b832c3"), family("a0c7e153"))  # Harvard-Westlake != Harvard
        self.assertNotEqual(family("5ee4b1e1"), family("a5359fe0"))  # Illinois Tech != Indian IIT
        self.assertNotEqual(family("f6471a27"), family("8158ce94"))  # Northeastern (CN) != Northeastern (US)
        self.assertNotEqual(family("3ea85155"), family("97d56d84"))  # Universidad Central (CO) != (CL)
        self.assertNotEqual(family("7e65018f"), family("ff665817"))  # St. John's (MD) != (NM)


if __name__ == "__main__":
    unittest.main()
