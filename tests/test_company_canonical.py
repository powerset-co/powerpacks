"""Tests for deterministic offline company canonicalization & accent-folded locations."""
from __future__ import annotations

import json
import unittest

from packs.indexing.lib import company_canonical
from packs.indexing.lib.artifacts import build_company_corpus, company_canonical_key
from packs.indexing.lib.identity import company_uuid
from packs.indexing.lib.location_normalization import _norm_key
from packs.indexing.lib.people import build_roles, build_unified_profiles


def _person(pid: str, slug: str, experiences: list[dict]) -> dict:
    return {
        "id": pid,
        "public_identifier": slug,
        "full_name": f"Person {slug}",
        "linkedin_url": f"https://www.linkedin.com/in/{slug}",
        "work_experiences": experiences,
        "education": [],
    }


class CompanyCanonicalMappingIntegrityTests(unittest.TestCase):
    def test_checked_in_mapping_has_unique_ids_slugs_and_valid_parents(self) -> None:
        rows = company_canonical.read_rows()
        self.assertGreaterEqual(len(rows), 50)

        keys = {r["canonical_key"] for r in rows}
        seen_ids: set[str] = set()
        seen_slugs: set[str] = set()
        for row in rows:
            ckey = row["canonical_key"]
            self.assertTrue(ckey.startswith("linkedin_company:"), ckey)
            self.assertTrue(row["canonical_name"])
            for li_id in row.get("li_company_ids") or []:
                self.assertNotIn(li_id, seen_ids, f"duplicate li_company_id {li_id}")
                seen_ids.add(li_id)
            for slug in row.get("slugs") or []:
                norm_slug = company_canonical.normalize_company_slug(slug)
                self.assertNotIn(norm_slug, seen_slugs, f"duplicate slug {norm_slug}")
                seen_slugs.add(norm_slug)
            parent_key = row.get("parent_key")
            if parent_key:
                self.assertIn(parent_key, keys, f"dangling parent_key {parent_key} on {ckey}")
                self.assertNotEqual(parent_key, ckey)


class CompanyCanonicalUnificationTests(unittest.TestCase):
    def test_people_roles_profiles_and_companies_agree_across_all_google_forms(self) -> None:
        people = [
            _person("p1", "a", [{"title": "SWE", "company_id": "1441", "company_name": "Google"}]),
            _person("p2", "b", [{"title": "SWE", "company_linkedin_url": "https://www.linkedin.com/company/1441", "company_name": "Google"}]),
            _person("p3", "c", [{"title": "SWE", "company_linkedin_url": "https://www.linkedin.com/company/google/", "company_name": "Google LLC"}]),
            _person("p4", "d", [{"title": "SWE", "company_name": "Google"}]),
        ]
        roles = build_roles(people)
        profiles = build_unified_profiles(people)
        companies = build_company_corpus(people)

        expected_id = company_uuid("linkedin_company:google")
        self.assertEqual({r["company_id"] for r in roles}, {expected_id})
        self.assertEqual({p["positions"][0]["company_id"] for p in profiles}, {expected_id})
        self.assertEqual(len(companies), 1)
        self.assertEqual(companies[0]["id"], expected_id)
        self.assertEqual(companies[0]["person_count"], 4)

    def test_rebrands_and_alternate_slugs_unify_and_preserve_aliases(self) -> None:
        people = [
            _person("p1", "a", [{"title": "SWE", "company_linkedin_url": "https://www.linkedin.com/company/facebook", "company_name": "Facebook"}]),
            _person("p2", "b", [{"title": "SWE", "company_linkedin_url": "https://www.linkedin.com/company/meta", "company_name": "Meta"}]),
            _person("p3", "c", [{"title": "SWE", "company_id": "10667", "company_name": "Meta Platforms"}]),
        ]
        roles = build_roles(people)
        companies = build_company_corpus(people)

        meta_id = company_uuid("linkedin_company:meta")
        self.assertEqual({r["company_id"] for r in roles}, {meta_id})
        self.assertEqual(len(companies), 1)
        self.assertEqual(companies[0]["id"], meta_id)
        self.assertEqual(companies[0]["person_count"], 3)
        self.assertIn("Facebook", companies[0]["name_aliases"])
        self.assertIn("Meta", companies[0]["name_aliases"])

    def test_trailing_dot_slug_and_subsidiary_parent_id(self) -> None:
        self.assertEqual(
            company_canonical_key({"company_linkedin_url": "https://linkedin.com/company/whatsapp."}),
            "linkedin_company:whatsapp",
        )
        people = [
            _person("p1", "a", [{"title": "Researcher", "company_linkedin_url": "https://www.linkedin.com/company/deepmind", "company_name": "DeepMind"}]),
        ]
        companies = build_company_corpus(people)
        self.assertEqual(len(companies), 1)
        self.assertEqual(companies[0]["id"], company_uuid("linkedin_company:googledeepmind"))
        self.assertEqual(companies[0]["parent_company_id"], company_uuid("linkedin_company:google"))

    def test_local_cross_row_unification_for_unknown_startup(self) -> None:
        people = [
            _person("p1", "a", [{"title": "CEO", "company_id": "9876543", "company_linkedin_url": "https://www.linkedin.com/company/acme-quantum", "company_name": "Acme Quantum"}]),
            _person("p2", "b", [{"title": "CTO", "company_id": "9876543", "company_name": "Acme Quantum"}]),
            _person("p3", "c", [{"title": "SWE", "company_name": "Acme  Quantum"}]),
        ]
        roles = build_roles(people)
        profiles = build_unified_profiles(people)
        companies = build_company_corpus(people)

        expected = company_uuid("linkedin_company:acme-quantum")
        self.assertEqual({r["company_id"] for r in roles}, {expected})
        self.assertEqual({p["positions"][0]["company_id"] for p in profiles}, {expected})
        self.assertEqual(len(companies), 1)
        self.assertEqual(companies[0]["person_count"], 3)

    def test_ambiguous_names_and_generic_placeholders_never_falsely_merge(self) -> None:
        people = [
            _person("p1", "a", [{"title": "CEO", "company_linkedin_url": "https://www.linkedin.com/company/apex-bio", "company_name": "Apex"}]),
            _person("p2", "b", [{"title": "CEO", "company_linkedin_url": "https://www.linkedin.com/company/apex-fintech", "company_name": "Apex"}]),
            _person("p3", "c", [{"title": "SWE", "company_name": "Apex"}]),
            _person("p4", "d", [{"title": "Founder", "company_linkedin_url": "https://www.linkedin.com/company/stealth-123", "company_name": "Stealth Startup"}]),
            _person("p5", "e", [{"title": "Founder", "company_name": "Stealth Startup"}]),
        ]
        companies = build_company_corpus(people)
        # All 5 stay distinct — ambiguous "Apex" and generic "Stealth Startup" never merge
        self.assertEqual(len(companies), 5)

    def test_location_norm_key_strips_diacritics(self) -> None:
        self.assertEqual(_norm_key("São Paulo"), _norm_key("Sao Paulo"))
        self.assertEqual(_norm_key("Zürich"), _norm_key("Zurich"))
        self.assertEqual(_norm_key("Montréal"), _norm_key("Montreal"))

    def test_top_level_rapidapi_company_id_and_non_latin_names(self) -> None:
        # Identical top-level rapidapi_company_id with different display names unify
        people = [
            _person("p1", "a", [{"title": "SWE", "rapidapi_company_id": "555123", "company_name": "Foo Labs"}]),
            _person("p2", "b", [{"title": "PM", "rapidapi_company_id": "555123", "company_name": "Foo Laboratories Inc"}]),
            # Distinct non-Latin and mixed-script company names must NOT collapse
            _person("p3", "c", [{"title": "SWE", "company_name": "百度 AI"}]),
            _person("p4", "d", [{"title": "SWE", "company_name": "腾讯 AI"}]),
            # Ambiguous single-word English names must NOT auto-merge into curated tech giants without URL/ID
            _person("p5", "e", [{"title": "Owner", "company_name": "Square"}]),
            _person("p6", "f", [{"title": "Owner", "company_name": "Scale"}]),
        ]
        roles = build_roles(people)
        companies = build_company_corpus(people)

        self.assertEqual(roles[0]["company_id"], roles[1]["company_id"])
        self.assertEqual(roles[0]["company_linkedin_url"], "https://www.linkedin.com/company/555123")
        self.assertTrue(roles[2]["company_id"])
        self.assertTrue(roles[3]["company_id"])
        self.assertNotEqual(roles[2]["company_id"], roles[3]["company_id"])
        self.assertNotEqual(roles[4]["company_id"], company_uuid("linkedin_company:joinblock"))
        self.assertNotEqual(roles[5]["company_id"], company_uuid("linkedin_company:scaleai"))
        self.assertEqual(len(companies), 5)

    def test_accented_location_mapping_keys_match_ascii_and_accented(self) -> None:
        from packs.indexing.lib.location_normalization import normalize_location_fields

        zurich_ascii = normalize_location_fields(city="Zurich", state="Zurich", country="Switzerland")
        zurich_acc = normalize_location_fields(city="Zürich", state="Zürich", country="Switzerland")
        self.assertEqual(zurich_ascii["metro_areas"], zurich_acc["metro_areas"])
        self.assertTrue(zurich_ascii["metro_areas"])

    def test_rapidapi_zero_company_id_is_no_id(self) -> None:
        first = {"company_name": "Powertronix", "company_key": "rapidapi:0", "rapidapi_company_id": "0"}
        second = {"company_name": "Freelance", "company_key": "rapidapi:0", "rapidapi_company_id": "0"}
        self.assertTrue(company_canonical.canonical_company_key(first).startswith("name:"))
        self.assertNotEqual(company_canonical.canonical_company_key(first), company_canonical.canonical_company_key(second))

    def test_zero_company_id_does_not_hide_a_real_id(self) -> None:
        exp = {"company_id": "0", "company_linkedin_url": "https://www.linkedin.com/company/1441", "company_name": "UnknownCo"}
        self.assertNotEqual(company_canonical.canonical_company_key(exp), "name:unknownco")
        self.assertEqual(
            company_canonical.canonical_company_key(exp),
            company_canonical.canonical_company_key({"company_id": "1441", "company_name": "UnknownCo"}),
        )


if __name__ == "__main__":
    unittest.main()

