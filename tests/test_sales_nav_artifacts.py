import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Optional

from packs.shared.csv_io import CsvIO


ROOT = Path(__file__).resolve().parents[1]
PRIMITIVE = ROOT / "packs/sales-nav/primitives/sales_nav_artifacts/sales_nav_artifacts.py"


def load_primitive():
    import importlib.util
    spec = importlib.util.spec_from_file_location("sales_nav_artifacts", PRIMITIVE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


class CareerFactsTests(unittest.TestCase):
    facts = staticmethod(load_primitive().career_facts)

    def test_work_years_start_after_college_and_skip_internships(self) -> None:
        experiences = [
            {"title": "Fund Controller", "company_name": "Northwind Admin, LLC", "start_year": 2025, "is_current": True},
            {"title": "Senior Fund Accountant", "company_name": "Northwind Admin", "start_year": 2021, "end_year": 2025},
            {"title": "Summer Analyst", "company_name": "Big Bank", "start_year": 2020, "end_year": 2020},
            {"title": "Cashier", "company_name": "Shop", "start_year": 2016, "end_year": 2018},
        ]
        education = [
            {"school": "Lincoln High", "degree": "High School Diploma", "end_year": 2016},
            {"school": "UC Berkeley", "degree": "Bachelor of Science", "field_of_study": "Economics", "end_year": 2020},
            {"school": "Stanford GSB", "degree": "MBA", "end_year": 2024},
        ]
        self.assertEqual(
            self.facts("Fund Controller", experiences, education, this_year=2026, company="Northwind Admin"),
            {
                "role_start_year": 2025,
                "work_years": 5,
                "prior_same_firm": True,
                "schools": "Lincoln High (High School Diploma, 2016) | UC Berkeley (Bachelor of Science, Economics, 2020) | Stanford GSB (MBA, 2024)",
            },
        )

    def test_current_role_is_the_one_matching_the_title(self) -> None:
        experiences = [{"title": "Board Member", "start_year": 2026, "is_current": True},
                       {"title": "Controller", "start_year": 2023, "is_current": True}]
        self.assertEqual(self.facts("controller", experiences, [], this_year=2026)["role_start_year"], 2023)

    def test_no_degree_falls_back_to_the_first_job_and_empty_profiles_stay_blank(self) -> None:
        self.assertEqual(
            self.facts("Controller", [{"title": "Accountant", "company_name": "Other Co", "start_year": 2010}], [], this_year=2026, company="Acme"),
            {"role_start_year": None, "work_years": 16, "prior_same_firm": False, "schools": ""},
        )
        self.assertEqual(
            self.facts("Controller", [], [], this_year=2026, company="Acme"),
            {"role_start_year": None, "work_years": None, "prior_same_firm": None, "schools": ""},
        )

    def test_future_graduation_year_preserves_work_years_and_schools_while_blocking_future_jobs(self) -> None:
        experiences = [
            {"title": "Software Engineer", "company_name": "Example Labs", "start_year": 2025, "is_current": True},
            {"title": "Future Role", "company_name": "Example Labs", "start_year": 2028, "is_current": True},
        ]
        education = [{"school": "Stanford University", "degree": "BS", "field_of_study": "CS", "end_year": 2027}]
        got = self.facts("Software Engineer", experiences, education, this_year=2026, company="Example Labs")
        self.assertEqual(got["role_start_year"], 2025)
        self.assertEqual(got["work_years"], 1)
        self.assertEqual(got["schools"], "Stanford University (BS, CS, 2027)")

    def test_norm_firm_only_strips_trailing_legal_suffixes(self) -> None:
        mod = load_primitive()
        self.assertEqual(mod._norm_firm("Northwind Admin, LLC"), "northwind admin")
        self.assertEqual(mod._norm_firm("Co-op Bank"), "co op bank")
        self.assertEqual(mod._norm_firm("LP Analytics Inc."), "lp analytics")

    def test_csv_value_neutralizes_spreadsheet_formulas_but_keeps_plain_numbers(self) -> None:
        mod = load_primitive()
        self.assertEqual(mod.csv_value("=cmd|' /C calc'!A0"), "'=cmd|' /C calc'!A0")
        self.assertEqual(mod.csv_value("+SUM(A1:A2)"), "'+SUM(A1:A2)")
        self.assertEqual(mod.csv_value("-1+1"), "'-1+1")
        self.assertEqual(mod.csv_value("@evil"), "'@evil")
        self.assertEqual(mod.csv_value("-5"), "-5")
        self.assertEqual(mod.csv_value("Normal Title"), "Normal Title")
        self.assertEqual(mod.csv_value(2025), 2025)


class SalesNavArtifactsTests(unittest.TestCase):
    def run_json(self, args: list[str], *, cwd: Optional[Path] = None) -> dict:
        proc = subprocess.run(
            [sys.executable, str(PRIMITIVE), *args],
            cwd=str(cwd or ROOT),
            text=True,
            capture_output=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        return json.loads(proc.stdout)

    def test_a_birth_year_page_adds_age_and_keeps_the_profile(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "run"
            state_path = Path(self.run_json(["init", "--query", "controllers", "--set-id", "set-1", "--conversation-id", "conv-1",
                                             "--out-dir", str(out_dir), "--run-id", "run-1"])["state"])
            profile = {"member_id": 7, "name": "Sam Sample", "title": "Controller", "mutual_count": 3,
                       "experiences": [{"title": "Controller", "start_year": 2024, "is_current": True}],
                       "education": [{"degree": "BS", "end_year": 2015}]}
            for name, leads in (("profile", [profile]), ("ages", [{"member_id": 7, "inferred_birth_year": 1993}])):
                page = Path(td) / f"{name}.json"
                page.write_text(json.dumps({"leads": leads}))
                self.run_json(["ingest-page", "--state", str(state_path), "--response", str(page)])
            row, = [json.loads(line) for line in (out_dir / "leads.jsonl").read_text().splitlines() if line.strip()]
        self.assertEqual((row["name"], row["mutual_count"], row["role_start_year"], row["inferred_birth_year"]), ("Sam Sample", 3, 2024, 1993))
        self.assertEqual(row["age"], __import__("datetime").datetime.now().year - 1993)

    def test_ingest_pagination_urls_export_and_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            out_dir = td_path / "sales-nav-run"
            init = self.run_json([
                "init",
                "--query", "VP engineering at Stripe",
                "--set-id", "set-123",
                "--conversation-id", "conv-123",
                "--out-dir", str(out_dir),
                "--run-id", "run-123",
            ])
            state_path = Path(init["state"])

            page1 = {
                "artifact_id": "artifact-1",
                "total_count": 100,
                "results_returned": 2,
                "has_more": True,
                "next_start_offset": 25,
                "filters_used": {"title": "VP Engineering"},
                "leads": [
                    {
                        "member_id": 101,
                        "profile_id": "profile-101",
                        "name": "Ada Lovelace",
                        "title": "VP Engineering",
                        "headline": "VP Engineering at Stripe",
                        "summary": "Builds financial infrastructure teams.",
                        "company": "Stripe",
                        "location": "San Francisco",
                        "linkedin_url": "https://www.linkedin.com/in/ada",
                        "source_account_ids": ["acct-a"],
                        "mutual_count": 2,
                        "total_mutual_count": 2,
                        "total_interactions": 4,
                        "mutual_member_ids": [201, 202],
                        "mutuals": [
                            {
                                "member_id": 201,
                                "name": "Mallory Mutual",
                                "person_id": "person-201",
                                "total_interactions": 12,
                                "operators": [
                                    {
                                        "operator_id": "op-1",
                                        "operator_name": "Op One",
                                        "source_channels": ["sales_nav"],
                                        "total_interactions": 12,
                                        "gmail_accounts": ["op-one@example.com"],
                                    }
                                ],
                            },
                            {"member_id": 202, "first_name": "Pat"},
                        ],
                    },
                    {
                        "member_id": 102,
                        "name": "Grace Hopper",
                        "title": "Head of Engineering",
                        "company": "Stripe",
                        "location": "New York",
                        "source_account_ids": ["acct-b"],
                        "mutual_member_ids": [],
                        "mutuals": [],
                    },
                ],
            }
            page1_path = td_path / "page1.json"
            page1_path.write_text(json.dumps(page1))
            ingest1 = self.run_json(["ingest-page", "--state", str(state_path), "--response", str(page1_path)])
            self.assertEqual(ingest1["lead_count"], 2)
            self.assertEqual(ingest1["mutual_edge_count"], 2)

            # get_artifact compact page shape for pagination. Lead 101 appears
            # again with an added source account/mutual; lead 103 is new.
            page2 = {
                "id": "artifact-1",
                "conversation_id": "conv-123",
                "page": {
                    "kind": "sales_nav_leads",
                    "offset": 25,
                    "limit": 25,
                    "returned": 2,
                    "total": 100,
                    "has_more": True,
                    "next_offset": 50,
                    "results": [
                        {
                            "member_id": 101,
                            "name": "Ada Lovelace",
                            "title": "VP Engineering",
                            "company": "Stripe",
                            "location": "San Francisco",
                            "total_interactions": 9,
                            "operators": [
                                {"operator_id": "op-2", "operator_name": "Op Two", "source_channels": ["sales_nav"]}
                            ],
                            "mutuals": [
                                {
                                    "member_id": 203,
                                    "name": "Quinn Mutual",
                                    "linkedin_url": "https://www.linkedin.com/in/quinn",
                                    "total_interactions": 3,
                                }
                            ],
                        },
                        {
                            "member_id": 103,
                            "name": "Barbara Liskov",
                            "title": "Engineering Leader",
                            "company": "Stripe",
                            "location": "Boston",
                            "mutuals": [{"member_id": 204, "name": "Riley Mutual"}],
                        },
                    ],
                },
            }
            page2_path = td_path / "page2.json"
            page2_path.write_text(json.dumps(page2))
            ingest2 = self.run_json(["ingest-page", "--state", str(state_path), "--response", str(page2_path)])
            self.assertEqual(ingest2["lead_count"], 3)
            self.assertEqual(ingest2["mutual_edge_count"], 4)

            pending = self.run_json(["pending-mutual-ids", "--state", str(state_path)])
            self.assertEqual(pending["member_ids"], [201, 202, 204])

            urls = {"resolved": {"201": "https://www.linkedin.com/in/mallory", "202": "https://www.linkedin.com/in/pat"}, "unresolved": [204], "cache_only": True}
            urls_path = td_path / "urls.json"
            urls_path.write_text(json.dumps(urls))
            url_out = self.run_json(["ingest-member-urls", "--state", str(state_path), "--response", str(urls_path)])
            self.assertEqual(url_out["resolved_count"], 2)
            pending_after_cache_only = self.run_json(["pending-mutual-ids", "--state", str(state_path)])
            self.assertEqual(pending_after_cache_only["member_ids"], [])
            pending_retry = self.run_json(["pending-mutual-ids", "--state", str(state_path), "--include-unresolved"])
            self.assertEqual(pending_retry["member_ids"], [204])

            enriched_artifact = {
                "id": "artifact-1",
                "conversation_id": "conv-123",
                "content": {
                    "extended_results": {
                        "leads": [
                            {
                                "member_id": 101,
                                "name": "Ada Lovelace",
                                "title": "VP Engineering",
                                "company": "Stripe",
                                "headline": "VP Engineering, Payments Platform",
                                "summary": "Led real estate finance and payments platform engineering.",
                                "enriched": True,
                                "experiences": [
                                    {"company_name": "Stripe", "title": "VP Engineering", "start_year": 2021, "end_year": None, "is_current": True},
                                    {"company_name": "Brookfield", "title": "Engineering Advisor", "start_year": 2018, "end_year": 2020, "is_current": False},
                                ],
                                "education": [
                                    {"school": "MIT", "degree": "BS", "field_of_study": "Computer Science", "end_year": 2010}
                                ],
                            }
                        ]
                    }
                },
            }
            enriched_path = td_path / "enriched.json"
            enriched_path.write_text(json.dumps(enriched_artifact))
            ingest_enriched = self.run_json(["ingest-page", "--state", str(state_path), "--response", str(enriched_path), "--prefer-content"])
            self.assertEqual(ingest_enriched["lead_count"], 3)

            exported = self.run_json(["export", "--state", str(state_path)])
            leads_csv = Path(exported["leads_csv"])
            mutuals_csv = Path(exported["mutuals_csv"])
            self.assertEqual(leads_csv.parent.name, "exports")
            self.assertEqual(mutuals_csv.parent.name, "exports")
            self.assertTrue(leads_csv.exists())
            self.assertTrue(mutuals_csv.exists())
            with leads_csv.open(newline="") as handle:
                lead_rows = list(CsvIO.dict_reader(handle))
            with mutuals_csv.open(newline="") as handle:
                mutual_rows = list(CsvIO.dict_reader(handle))
            self.assertEqual(len(lead_rows), 3)
            self.assertEqual(len(mutual_rows), 4)
            ada = next(row for row in lead_rows if row["member_id"] == "101")
            self.assertNotIn("source_account_id", ada)
            self.assertEqual(json.loads(ada["source_account_ids"]), ["acct-a"])
            self.assertEqual(ada["total_interactions"], "9")
            self.assertEqual(ada["enriched"], "True")
            self.assertIn("real estate finance", ada["summary"])
            self.assertIn("Brookfield", ada["experiences"])
            self.assertIn("MIT", ada["education"])
            self.assertEqual(ada["schools"], "MIT (BS, Computer Science, 2010)")
            self.assertEqual(ada["prior_same_firm"], "False")
            self.assertEqual(ada["mutual_names"], "Mallory Mutual; Quinn Mutual; Pat")
            self.assertIn("203", ada["mutual_member_ids"])
            mallory = next(row for row in mutual_rows if row["mutual_member_id"] == "201")
            self.assertEqual(mallory["mutual_linkedin_url"], "https://www.linkedin.com/in/mallory")
            self.assertEqual(mallory["total_interactions"], "12")
            self.assertEqual(json.loads(mallory["operators"])[0]["gmail_accounts"], ["op-one@example.com"])

            lookup = self.run_json(["lookup", "--state", str(state_path), "--query", "ada"])
            self.assertEqual(lookup["count"], 1)
            self.assertEqual(lookup["results"][0]["member_id"], "101")
            self.assertEqual(lookup["results"][0]["total_interactions"], 9)
            self.assertEqual(len(lookup["results"][0]["mutuals"]), 3)
            self.assertEqual(lookup["results"][0]["mutuals"][0]["total_interactions"], 12)
            profile_lookup = self.run_json(["lookup", "--state", str(state_path), "--query", "real estate"])
            self.assertEqual(profile_lookup["count"], 1)
            self.assertEqual(profile_lookup["results"][0]["member_id"], "101")

            state = json.loads(state_path.read_text())
            self.assertEqual(state["counts"], {"leads": 3, "member_urls": 2, "mutual_edges": 4})
            self.assertEqual(state["artifact_ids"], ["artifact-1"])


if __name__ == "__main__":
    unittest.main()
