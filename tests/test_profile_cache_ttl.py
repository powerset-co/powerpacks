"""Tests for profile cache max-age TTL and Modal stale-profile refresh."""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from packs.indexing.modal.refresh_profiles import refresh_people_csv_profiles
from packs.ingestion.primitives.enrich import profile_cache, rapidapi_client
from packs.ingestion.schemas.people_schema import PEOPLE_SCHEMA_COLUMNS
from packs.shared.csv_io import CsvIO


def _raw_profile(slug: str, company: str, title: str) -> dict:
    return {
        "username": slug,
        "firstName": "Raghavendra",
        "lastName": "Prabhu",
        "headline": f"{title} at {company}",
        "position": [
            {
                "companyName": company,
                "title": title,
                "start": {"year": 2026, "month": 3, "day": 0},
                "end": {"year": 0, "month": 0, "day": 0},
            }
        ],
        "educations": [{"schoolName": "Stanford University"}],
    }


class ProfileCacheTTLTests(unittest.TestCase):
    def test_missing_fetched_at_is_stale_when_max_age_enabled_but_usable_offline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            # Legacy pre-seeded Harmonic dump: no fetched_at timestamp at all.
            legacy = {
                "public_identifier": "rvprabhu",
                "full_name": "Raghavendra Prabhu",
                "headline": "Cofounder & CEO at Tezi AI",
                "experiences": [{"company": "Tezi AI", "title": "Cofounder & CEO"}],
                "education": [],
            }
            path = cache_dir / "rvprabhu.json"
            path.write_text(json.dumps(legacy), encoding="utf-8")

            # Offline / unlimited callers still read it.
            self.assertIsNotNone(profile_cache.read_usable_cached_profile(path))
            # Online TTL callers treat missing fetched_at as stale.
            self.assertIsNone(profile_cache.read_usable_cached_profile(path, max_age_days=30))
            status, reason, _, _ = profile_cache.classify_rapidapi_cache_status(
                {"public_identifier": "rvprabhu", "linkedin_url": "https://www.linkedin.com/in/rvprabhu"},
                cache_dir, 24.0, max_age_days=30,
            )
            self.assertEqual((status, reason), ("miss", "cache entry stale"))

    def test_fresh_entry_hits_and_expired_entry_refreshes_from_gateway(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            stale_ts = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat().replace("+00:00", "Z")
            stale_raw = _raw_profile("rvprabhu", "Tezi AI", "Co-Founder & CEO")
            path = cache_dir / "rvprabhu.json"
            path.write_text(json.dumps({
                "fetched_at": stale_ts,
                "public_identifier": "rvprabhu",
                "raw_response": stale_raw,
                "normalized_profile": {
                    "success": True,
                    "full_name": "Raghavendra Prabhu",
                    "experiences": [{"company": "Tezi AI", "title": "Co-Founder & CEO"}],
                    "education": [],
                },
            }), encoding="utf-8")

            fresh_raw = _raw_profile("rvprabhu", "Headway", "VP of Engineering")
            client = rapidapi_client.RapidApiClient("ps_api_test", retry_attempts=1)
            with patch.object(rapidapi_client.RapidApiClient, "http_json", return_value=(200, fresh_raw, "")) as http:
                res = client.get_profile(
                    "rvprabhu",
                    "https://www.linkedin.com/in/rvprabhu",
                    cache_dir=cache_dir,
                    max_age_days=30,
                )
            self.assertEqual(http.call_count, 1)
            self.assertTrue(res["fetched"])
            self.assertEqual(res["normalized_profile"]["headline"], "VP of Engineering at Headway")

            # Subsequent call inside 30d hits disk cache without calling gateway again.
            with patch.object(rapidapi_client.RapidApiClient, "http_json", side_effect=AssertionError("should hit cache")):
                res2 = client.get_profile(
                    "rvprabhu",
                    "https://www.linkedin.com/in/rvprabhu",
                    cache_dir=cache_dir,
                    max_age_days=30,
                )
            self.assertTrue(res2["from_cache"])
            self.assertFalse(res2["fetched"])

    def test_refresh_people_csv_updates_stale_rows_and_preserves_other_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_dir = root / "profile_cache_v2"
            cache_dir.mkdir()
            (cache_dir / "rvprabhu.json").write_text(json.dumps({
                "public_identifier": "rvprabhu",
                "full_name": "Raghavendra Prabhu",
                "headline": "Cofounder & CEO at Tezi AI",
                "experiences": [{"company": "Tezi AI", "title": "Cofounder & CEO"}],
            }), encoding="utf-8")

            in_csv = root / "people.csv"
            out_csv = root / "people.refreshed.csv"
            row = {col: "" for col in PEOPLE_SCHEMA_COLUMNS}
            row.update({
                "id": "cfc167ef-34f4-5fcb-b868-e42ce64f8bc5",
                "public_identifier": "rvprabhu",
                "linkedin_url": "https://www.linkedin.com/in/rvprabhu",
                "full_name": "Raghavendra Prabhu",
                "headline": "Cofounder & CEO at Tezi AI",
                "current_company": "Tezi AI",
                "current_title": "Cofounder & CEO",
                "primary_email": "raghav@example.com",
            })
            CsvIO.write_dict_rows(in_csv, PEOPLE_SCHEMA_COLUMNS, [row])

            fresh_raw = _raw_profile("rvprabhu", "Headway", "VP of Engineering")
            client = rapidapi_client.RapidApiClient("ps_api_test", retry_attempts=1)
            with patch.object(rapidapi_client.RapidApiClient, "http_json", return_value=(200, fresh_raw, "")):
                stats = refresh_people_csv_profiles(in_csv, out_csv, cache_dir, max_age_days=30, client=client)

            self.assertEqual(stats["fetched_from_gateway"], 1)
            self.assertEqual(stats["merged_from_cache"], 1)
            out_rows = CsvIO.read_dict_rows(out_csv)
            self.assertEqual(len(out_rows), 1)
            self.assertEqual(out_rows[0]["current_company"], "Headway")
            self.assertEqual(out_rows[0]["current_title"], "VP of Engineering")
            self.assertEqual(out_rows[0]["primary_email"], "raghav@example.com")
            self.assertTrue(out_rows[0]["enriched_at"])

    def test_refresh_people_csv_preserves_existing_work_experiences_when_gateway_returns_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_dir = root / "profile_cache_v2"
            cache_dir.mkdir()
            in_csv = root / "people.csv"
            out_csv = root / "people.refreshed.csv"
            prior_exps = [{"company_name": "Thumbtack", "title": "VP Engineering"}]
            prior_edu = [{"school_name": "MIT"}]
            row = {col: "" for col in PEOPLE_SCHEMA_COLUMNS}
            row.update({
                "id": "11111111-1111-1111-1111-111111111111",
                "public_identifier": "sparse-person",
                "linkedin_url": "https://www.linkedin.com/in/sparse-person",
                "full_name": "Sparse Person",
                "headline": "VP Engineering",
                "current_company": "Thumbtack",
                "current_title": "VP Engineering",
                "work_experiences": json.dumps(prior_exps),
                "education": json.dumps(prior_edu),
            })
            CsvIO.write_dict_rows(in_csv, PEOPLE_SCHEMA_COLUMNS, [row])

            sparse_raw = {
                "username": "sparse-person",
                "firstName": "Sparse",
                "lastName": "Person",
                "headline": "Advisor & Investor",
                "summary": "Former engineering leader.",
                "position": [],
                "educations": [{"schoolName": "Stanford University"}],
            }
            client = rapidapi_client.RapidApiClient("ps_api_test", retry_attempts=1)
            with patch.object(rapidapi_client.RapidApiClient, "http_json", return_value=(200, sparse_raw, "")):
                stats = refresh_people_csv_profiles(in_csv, out_csv, cache_dir, max_age_days=30, client=client)

            self.assertEqual(stats["merged_from_cache"], 1)
            out_rows = CsvIO.read_dict_rows(out_csv)
            self.assertEqual(out_rows[0]["headline"], "Advisor & Investor")
            self.assertEqual(json.loads(out_rows[0]["work_experiences"]), prior_exps)
            self.assertEqual(json.loads(out_rows[0]["education"])[0]["school_name"], "Stanford University")

            # And when a refreshed profile omits education, existing education is preserved too.
            no_edu_raw = {
                "username": "sparse-person",
                "firstName": "Sparse",
                "lastName": "Person",
                "headline": "VP Engineering at Headway",
                "position": [{"companyName": "Headway", "title": "VP Engineering"}],
                "educations": [],
            }
            cache_dir2 = root / "profile_cache_v2_2"
            cache_dir2.mkdir()
            out_csv2 = root / "people.refreshed2.csv"
            with patch.object(rapidapi_client.RapidApiClient, "http_json", return_value=(200, no_edu_raw, "")):
                stats2 = refresh_people_csv_profiles(in_csv, out_csv2, cache_dir2, max_age_days=30, client=client)
            self.assertEqual(stats2["merged_from_cache"], 1)
            out_rows2 = CsvIO.read_dict_rows(out_csv2)
            self.assertEqual(out_rows2[0]["current_company"], "Headway")
            self.assertEqual(json.loads(out_rows2[0]["education"]), prior_edu)


if __name__ == "__main__":
    unittest.main()
