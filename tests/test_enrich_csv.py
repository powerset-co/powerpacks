import tempfile
import unittest
from pathlib import Path

import httpx

from packs.search.primitives.enrich_csv import enrich_csv
from packs.shared.csv_io import CsvIO


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = CsvIO.dict_writer(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


class EnrichCsvTalentIndexTests(unittest.TestCase):
    def test_talent_index_batches_dedupes_unicode_skips_invalid_and_neutralizes_formulas(self) -> None:
        seen_batches: list[list[str]] = []

        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.url.host, "reporting.powerset.co")
            self.assertEqual(request.url.params.get("scoring_mode"), "employee")
            urls = request.url.params.get_list("linkedin_url")
            seen_batches.append(urls)
            results = []
            for url in urls:
                if "jos" in url:
                    # Echo lowercase percent-encoding to verify canonical response matching
                    results.append({"linkedin_url": url.lower(), "status": "scored", "score": 8.42, "scored_at": "2026-12-01T00:00:00Z"})
                else:
                    results.append({"linkedin_url": url, "status": "not_scored", "score": None, "scored_at": None})
            return httpx.Response(200, json={"scoring_mode": "employee", "results": results})

        with tempfile.TemporaryDirectory() as td:
            inp = Path(td) / "in.csv"
            out = Path(td) / "out.csv"
            _write_csv(inp, ["name", "linkedin_url"], [
                {"name": "José", "linkedin_url": "https://linkedin.com/in/José-García/"},
                {"name": "=HYPERLINK(\"x\")", "linkedin_url": "https://www.linkedin.com/in/jos%c3%a9-garc%c3%ada?trk=1"},
                {"name": "Grace", "linkedin_url": "https://www.linkedin.com/in/grace"},
                {"name": "Bad Handle", "linkedin_url": "https://www.linkedin.com/in/o%E2%80%99brien"},
                {"name": "No URL", "linkedin_url": ""},
            ])
            with httpx.Client(transport=httpx.MockTransport(handler)) as http:
                summary = enrich_csv.enrich_talent_index(inp, out, api_key="test-key", http=http)
            rows = CsvIO.read_dict_rows(out)

        self.assertEqual(len(seen_batches), 1)
        self.assertEqual(seen_batches[0], ["https://www.linkedin.com/in/jos%C3%A9-garc%C3%ADa", "https://www.linkedin.com/in/grace"])
        self.assertEqual((summary["total_rows"], summary["unique_urls"], summary["scored"], summary["unscored"], summary["skipped_invalid_urls"]),
                         (5, 2, 2, 1, 2))
        self.assertEqual(rows[0]["talent_index"], "8.42")
        self.assertEqual(rows[0]["talent_index_scored_at"], "2026-12-01T00:00:00Z")
        self.assertEqual(rows[1]["name"], "'=HYPERLINK(\"x\")")
        self.assertEqual(rows[1]["talent_index"], "8.42")
        self.assertEqual(rows[2]["talent_index"], "")
        self.assertEqual(rows[3]["talent_index"], "")


class EnrichCsvEmailsTests(unittest.TestCase):
    def test_emails_blocks_without_confirm_matches_redirected_urls_and_advances_capped_rows(self) -> None:
        class FakeApollo:
            def __init__(self) -> None:
                self.calls: list[list[str]] = []

            def bulk_match(self, urls: list[str]) -> list[dict]:
                self.calls.append(list(urls))
                matches = []
                for url in urls:
                    if url.endswith("/ada"):
                        # Apollo echoes a redirected vanity slug; positional matching must keep this email
                        matches.append({"linkedin_url": "https://www.linkedin.com/in/ada-redirected-slug", "email": "ada@example.com", "email_status": "verified"})
                    elif url.endswith("/overcap"):
                        matches.append({"linkedin_url": url, "email": "overcap@example.com", "email_status": "verified"})
                    else:
                        matches.append(None)
                return [{"matches": matches}]

        with tempfile.TemporaryDirectory() as td:
            inp = Path(td) / "in.csv"
            out = Path(td) / "out.csv"
            _write_csv(inp, ["name", "linkedin_url", "email"], [
                {"name": "Already", "linkedin_url": "https://www.linkedin.com/in/already", "email": "known@example.com"},
                {"name": "Already Dup", "linkedin_url": "https://www.linkedin.com/in/already/", "email": ""},
                {"name": "Ada", "linkedin_url": "https://www.linkedin.com/in/ada", "email": ""},
                {"name": "Grace", "linkedin_url": "https://www.linkedin.com/in/grace", "email": ""},
                {"name": "OverCap", "linkedin_url": "https://www.linkedin.com/in/overcap", "email": ""},
                {"name": "Missing", "linkedin_url": "", "email": ""},
            ])
            fake = FakeApollo()
            code, blocked = enrich_csv.enrich_emails(inp, out, api_key="k", max_credits=2, confirm_spend=False, apollo_client=fake)
            self.assertEqual(code, 20)
            self.assertEqual(blocked["status"], "blocked_approval")
            # Duplicate URL with existing email on another row must be reused with 0 Apollo calls
            self.assertEqual((blocked["existing_emails"], blocked["missing_unique_urls"], blocked["will_lookup"]), (2, 3, 2))
            self.assertEqual(fake.calls, [])
            self.assertFalse(out.exists())

            code, done1 = enrich_csv.enrich_emails(inp, out, api_key="k", max_credits=2, confirm_spend=True, apollo_client=fake)
            self.assertEqual(code, 0)
            self.assertEqual((done1["existing_emails"], done1["looked_up_urls"], done1["found"], done1["not_found"], done1["skipped_cap"], done1["no_linkedin_url"]),
                             (2, 2, 1, 1, 1, 1))
            self.assertEqual(fake.calls, [["https://www.linkedin.com/in/ada", "https://www.linkedin.com/in/grace"]])
            rows1 = CsvIO.read_dict_rows(out)
            self.assertEqual([r["email"] for r in rows1], ["known@example.com", "known@example.com", "ada@example.com", "", "", ""])
            self.assertEqual([r["email_status"] for r in rows1], ["existing", "existing", "verified", "not_found", "skipped_cap", "no_linkedin_url"])

            # Re-running on out.csv must skip BOTH found (ada) AND not_found (grace) and advance to overcap
            code2, done2 = enrich_csv.enrich_emails(out, out, api_key="k", max_credits=2, confirm_spend=True, apollo_client=fake)
            self.assertEqual(code2, 0)
            self.assertEqual(done2["looked_up_urls"], 1)
            self.assertEqual(done2["found"], 1)
            self.assertEqual(fake.calls[-1], ["https://www.linkedin.com/in/overcap"])
            rows2 = CsvIO.read_dict_rows(out)
            self.assertEqual([r["email"] for r in rows2], ["known@example.com", "known@example.com", "ada@example.com", "", "overcap@example.com", ""])
            self.assertEqual([r["email_status"] for r in rows2], ["existing", "existing", "verified", "not_found", "verified", "no_linkedin_url"])

    def test_emails_batch_two_failure_resumes_from_original_input_without_repeating_batch_one(self) -> None:
        class FlakyApollo:
            def __init__(self) -> None:
                self.calls: list[list[str]] = []
                self.fail_on_call = 2

            def bulk_match(self, urls: list[str]) -> list[dict]:
                self.calls.append(list(urls))
                if len(self.calls) == self.fail_on_call:
                    raise RuntimeError("Apollo 503")
                matches = []
                for idx, url in enumerate(urls):
                    if idx % 2 == 0:
                        matches.append({"linkedin_url": url, "email": f"u{idx}@example.com", "email_status": "verified"})
                    else:
                        matches.append(None)
                return [{"matches": matches}]

        with tempfile.TemporaryDirectory() as td:
            inp = Path(td) / "in.csv"
            out = Path(td) / "out.csv"
            # 12 unique URLs => batch 1 (10 URLs) succeeds & checkpoints, batch 2 (2 URLs) fails
            _write_csv(inp, ["name", "linkedin_url"], [
                {"name": f"Person {i}", "linkedin_url": f"https://www.linkedin.com/in/person-{i}"}
                for i in range(12)
            ])
            flaky = FlakyApollo()
            with self.assertRaisesRegex(RuntimeError, "Apollo 503"):
                enrich_csv.enrich_emails(inp, out, api_key="k", max_credits=20, confirm_spend=True, apollo_client=flaky)
            self.assertEqual(len(flaky.calls), 2)
            self.assertTrue(out.exists())

            # Resume using the ORIGINAL input and same output: batch 1 (both verified and not_found) must NOT repeat
            flaky.fail_on_call = -1
            code, resumed = enrich_csv.enrich_emails(inp, out, api_key="k", max_credits=20, confirm_spend=True, apollo_client=flaky)
            self.assertEqual(code, 0)
            self.assertEqual(resumed["existing_emails"], 10)
            self.assertEqual(resumed["looked_up_urls"], 2)
            self.assertEqual(flaky.calls[-1], ["https://www.linkedin.com/in/person-10", "https://www.linkedin.com/in/person-11"])
            rows = CsvIO.read_dict_rows(out)
            self.assertEqual(rows[0]["email"], "u0@example.com")
            self.assertEqual(rows[1]["email_status"], "not_found")
            self.assertEqual(rows[10]["email"], "u0@example.com")
            self.assertEqual(rows[11]["email_status"], "not_found")

    def test_emails_url_first_matching_handles_shuffled_plus_redirected_response(self) -> None:
        chunk = [
            "https://www.linkedin.com/in/alice",
            "https://www.linkedin.com/in/bob",
            "https://www.linkedin.com/in/carol",
        ]
        # Shuffled order: bob at index 0, redirected url for bob-slot (index 1 -> actually bob is claimed by URL!),
        # and alice at index 2, with carol redirected at index 2? Put carol redirected at index 2, bob at 0, alice at 1:
        resp = {
            "matches": [
                {"linkedin_url": "https://www.linkedin.com/in/bob", "email": "bob@example.com", "email_status": "verified"},
                {"linkedin_url": "https://www.linkedin.com/in/alice", "email": "alice@example.com", "email_status": "verified"},
                {"linkedin_url": "https://www.linkedin.com/in/carol-new-slug", "email": "carol@example.com", "email_status": "verified"},
            ]
        }
        got = enrich_csv._extract_matches_in_order(resp, chunk)
        self.assertEqual(got["https://www.linkedin.com/in/alice"], ("alice@example.com", "verified"))
        self.assertEqual(got["https://www.linkedin.com/in/bob"], ("bob@example.com", "verified"))
        self.assertEqual(got["https://www.linkedin.com/in/carol"], ("carol@example.com", "verified"))

    def test_emails_skips_apollo_when_zero_missing_even_without_confirm(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            inp = Path(td) / "in.csv"
            out = Path(td) / "out.csv"
            _write_csv(inp, ["name", "linkedin_url", "email"], [
                {"name": "Already", "linkedin_url": "https://www.linkedin.com/in/already", "email": "known@example.com"},
            ])
            code, done = enrich_csv.enrich_emails(inp, out, api_key="", max_credits=5, confirm_spend=False)
            self.assertEqual(code, 0)
            self.assertEqual(done["looked_up_urls"], 0)
            self.assertTrue(out.exists())


if __name__ == "__main__":
    unittest.main()
