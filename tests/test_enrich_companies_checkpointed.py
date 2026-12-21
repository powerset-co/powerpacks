import json
import os
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

from packs.indexing.lib.contracts import load_search_contract, validate_record
from packs.indexing.primitives.build_processing_pipeline.build_processing_pipeline import _company_corpus_to_record
from packs.indexing.primitives.enrich_companies_checkpointed import enrich_companies_checkpointed as stage
from packs.indexing.primitives.enrich_companies_checkpointed import rapidapi_company


class EnrichCompaniesCheckpointedTests(unittest.TestCase):
    def _write_jsonl(self, path: Path, rows: list[dict]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(row, sort_keys=True) + "\n" for row in rows), encoding="utf-8")

    def test_artifact_provider_preserves_classification_fields_and_validates_tpuf_record(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            input_path = root / "input.jsonl"
            artifact_path = root / "companies_corpus_v3.jsonl"
            output_path = root / "out.jsonl"
            self._write_jsonl(input_path, [{"company_urn": "urn:li:company:1", "company_name": "Acme AI", "description": "AI infrastructure", "allowed_operator_ids": ["operator:test"]}])
            self._write_jsonl(artifact_path, [{
                "company_urn": "seed-urn",
                "company_name": "Acme AI",
                "entity_types": ["venture_backed_startup"],
                "sector_types": ["ai_ml", "infra_devtools"],
                "technology_types": ["ai_ml", "developer_tools"],
                "customer_type": "Business (B2B)",
                "funding_stage": "SEED",
                "company_type": "STARTUP",
                "ownership_status": "PRIVATE",
                "stage": "Seed",
                "accelerators": ["YC"],
                "yc_batches": ["W24"],
                "doc2query": ["ai infrastructure company"],
                "d2q_text": "ai infrastructure company",
                "word_text": "venture backed startup ai infrastructure",
                "semantic_text": "Acme AI builds AI infrastructure for developers.",
                "confidence_score": 0.92,
                "logo_url": "https://example.com/logo.png",
            }])

            manifest = stage.run(Namespace(
                input=str(input_path),
                output=str(output_path),
                output_dir=str(root / "checkpoint"),
                checkpoint_every=100,
                provider="artifact",
                artifact_path=str(artifact_path),
                artifact_missing_policy="error",
                dry_run=False,
                estimate=False,
                allow_paid=False,
                model=None,
                api_key=None,
                base_url=None,
                force=False,
                stop_after_chunks=None,
            ))

            self.assertEqual(manifest["provider"], "artifact")
            row = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(row["company_urn"], "urn:li:company:1")
            self.assertEqual(row["sector_types"], ["ai_ml", "infra_devtools"])
            self.assertEqual(row["funding_stage"], "SEED")
            self.assertEqual(row["accelerators"], ["YC"])
            self.assertEqual(row["confidence_score"], 0.92)

            record = _company_corpus_to_record(row)
            record["vector"] = [0.01] * 1536
            result = validate_record(record, load_search_contract("turbopuffer/companies.namespace.json"))
            self.assertTrue(result["ok"], result)

    def test_provider_output_missing_schema_fields_uses_local_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            input_path = root / "input.jsonl"
            artifact_path = root / "companies_corpus_v3.jsonl"
            self._write_jsonl(input_path, [{"company_urn": "urn:li:company:1", "company_name": "Acme AI"}])
            self._write_jsonl(artifact_path, [{"company_name": "Acme AI", "entity_types": ["venture_backed_startup"]}])

            output_path = root / "out.jsonl"
            manifest = stage.run(Namespace(
                input=str(input_path),
                output=str(output_path),
                output_dir=str(root / "checkpoint"),
                checkpoint_every=100,
                provider="artifact",
                artifact_path=str(artifact_path),
                artifact_missing_policy="error",
                dry_run=False,
                estimate=False,
                allow_paid=False,
                model=None,
                api_key=None,
                base_url=None,
                force=False,
                stop_after_chunks=None,
            ))
            self.assertEqual(manifest["status"], "completed")
            row = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(row["entity_types"], ["venture_backed_startup"])
            self.assertEqual(row["technology_types"], [])
            self.assertEqual(row["accelerators"], [])

    def test_openai_dry_run_does_not_write_or_require_paid_approval(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            input_path = root / "input.jsonl"
            output_path = root / "out.jsonl"
            self._write_jsonl(input_path, [{"company_urn": "urn:li:company:1", "company_name": "Acme AI"}])

            result = stage.run(Namespace(
                input=str(input_path),
                output=str(output_path),
                output_dir=str(root / "checkpoint"),
                checkpoint_every=100,
                provider="openai",
                artifact_path=None,
                artifact_missing_policy="error",
                dry_run=True,
                estimate=False,
                allow_paid=False,
                model=None,
                api_key=None,
                base_url=None,
                force=False,
                stop_after_chunks=None,
            ))
            self.assertEqual(result["status"], "dry_run")
            self.assertFalse(output_path.exists())
            self.assertFalse((root / "checkpoint").exists())

    def test_artifact_provider_can_pay_for_missing_companies(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            input_path = root / "input.jsonl"
            artifact_path = root / "companies_corpus_v3.jsonl"
            output_path = root / "out.jsonl"
            self._write_jsonl(input_path, [
                {"company_urn": "urn:li:company:1", "company_name": "Acme AI"},
                {"company_urn": "urn:li:company:2", "company_name": "Missing Co"},
            ])
            self._write_jsonl(artifact_path, [{
                "company_urn": "seed-urn",
                "company_name": "Acme AI",
                "entity_types": ["venture_backed_startup"],
                "sector_types": ["ai_ml"],
                "technology_types": ["ai_ml"],
                "customer_type": "Business (B2B)",
                "funding_stage": "SEED",
                "company_type": "STARTUP",
                "ownership_status": "PRIVATE",
                "stage": "Seed",
                "accelerators": [],
                "yc_batches": [],
                "doc2query": ["ai company"],
                "d2q_text": "ai company",
                "word_text": "ai",
                "semantic_text": "Acme AI",
                "confidence_score": 0.9,
            }])

            def fake_classifier(_row, **_kwargs):
                return {
                    "entity_types": ["venture_backed_startup"],
                    "sector_types": ["saas"],
                    "technology_types": [],
                    "customer_type": "Business (B2B)",
                    "funding_stage": "SEED",
                    "company_type": "STARTUP",
                    "ownership_status": "PRIVATE",
                    "stage": "Seed",
                    "accelerators": [],
                    "yc_batches": [],
                    "doc2query": ["missing company"],
                    "d2q_text": "missing company",
                    "word_text": "missing",
                    "semantic_text": "Missing Co",
                    "confidence_score": 0.8,
                }

            def fake_stream(rows, *, on_result, **_kwargs):
                try:
                    for i, row in enumerate(rows):
                        on_result(i, fake_classifier(row))
                except stage.StopStreaming as stop:
                    return stop.payload
                return None

            with mock.patch.object(stage, "stream_openai_company_classifiers", side_effect=fake_stream) as mocked:
                manifest = stage.run(Namespace(
                    input=str(input_path),
                    output=str(output_path),
                    output_dir=str(root / "checkpoint"),
                    checkpoint_every=100,
                    provider="artifact",
                    artifact_path=str(artifact_path),
                    artifact_missing_policy="error",
                    dry_run=False,
                    estimate=False,
                    allow_paid=True,
                    model=None,
                    api_key="test",
                    base_url=None,
                    force=False,
                    stop_after_chunks=None,
                ))
            self.assertEqual(mocked.call_count, 1)
            self.assertEqual(manifest["counts"]["artifact_hits"], 1)
            self.assertEqual(manifest["counts"]["artifact_misses"], 1)
            self.assertEqual(manifest["counts"]["paid_calls"], 1)

    def test_normalize_website_domain_strips_scheme_www_and_path(self) -> None:
        self.assertEqual(stage.normalize_website_domain("https://www.Acme.com/about?utm=1"), "acme.com")
        self.assertEqual(stage.normalize_website_domain("http://acme.io"), "acme.io")
        self.assertEqual(stage.normalize_website_domain("www.acme.co.uk/team"), "acme.co.uk")
        self.assertEqual(stage.normalize_website_domain("acme.dev"), "acme.dev")
        self.assertEqual(stage.normalize_website_domain("https://acme.com:8443/#top"), "acme.com")
        self.assertEqual(stage.normalize_website_domain(""), "")
        self.assertEqual(stage.normalize_website_domain(None), "")

    def test_apply_rapidapi_context_backfills_without_overwriting(self) -> None:
        record = {"headcount": None, "founded_year": "", "website_domain": "", "logo_url": ""}
        context = {"headcount": 42, "founded_year": 2019, "website": "https://www.acme.ai/about", "logo_url": "https://media.licdn.com/x/acme"}
        stage.apply_rapidapi_context(record, context)
        self.assertEqual(record["headcount"], 42)
        self.assertEqual(record["founded_year"], 2019)
        self.assertEqual(record["website_domain"], "acme.ai")
        self.assertEqual(record["logo_url"], "https://media.licdn.com/x/acme")

        existing = {"headcount": 100, "founded_year": 1999, "website_domain": "existing.com", "logo_url": "https://cdn/existing.png"}
        stage.apply_rapidapi_context(existing, context)
        self.assertEqual(existing["headcount"], 100)
        self.assertEqual(existing["founded_year"], 1999)
        self.assertEqual(existing["website_domain"], "existing.com")
        self.assertEqual(existing["logo_url"], "https://cdn/existing.png")

        untouched = {"headcount": 0, "founded_year": 0, "website_domain": ""}
        stage.apply_rapidapi_context(untouched, {})
        self.assertEqual(untouched, {"headcount": 0, "founded_year": 0, "website_domain": ""})

    def test_artifact_path_backfills_rapidapi_context_from_disk_cache_without_network(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            input_path = root / "input.jsonl"
            artifact_path = root / "companies_corpus_v3.jsonl"
            output_path = root / "out.jsonl"
            cache_dir = root / "rapidapi-cache"
            cache_dir.mkdir()
            self._write_jsonl(input_path, [
                {"company_urn": "urn:li:company:1", "company_name": "Acme AI", "rapidapi_company_id": "12345"},
                {"company_urn": "urn:li:company:2", "company_name": "Uncached Co", "rapidapi_company_id": "99999"},
            ])
            base_artifact = {
                "entity_types": ["venture_backed_startup"],
                "sector_types": ["ai_ml"],
                "doc2query": ["ai company"],
                "d2q_text": "ai company",
                "word_text": "ai",
                "confidence_score": 0.9,
            }
            self._write_jsonl(artifact_path, [
                {**base_artifact, "company_name": "Acme AI", "semantic_text": "Acme AI"},
                {**base_artifact, "company_name": "Uncached Co", "semantic_text": "Uncached Co"},
            ])
            # Warm disk cache for one company only; the other is a miss and must be skipped.
            (cache_dir / "12345.json").write_text(json.dumps({
                "data": {
                    "staffCount": 42,
                    "founded": {"year": 2019},
                    "website": "https://www.acme.ai/about?utm=1",
                    "description": "AI infrastructure",
                }
            }), encoding="utf-8")

            with mock.patch.dict(os.environ, {"POWERSET_API_KEY": "test-key", "POWERPACKS_RAPIDAPI_COMPANY_CACHE": str(cache_dir)}), \
                    mock.patch.object(rapidapi_company, "fetch_company_details", side_effect=AssertionError("network fetch attempted")), \
                    mock.patch.object(rapidapi_company, "fetch_company_details_batch", side_effect=AssertionError("network batch fetch attempted")):
                manifest = stage.run(Namespace(
                    input=str(input_path),
                    output=str(output_path),
                    output_dir=str(root / "checkpoint"),
                    checkpoint_every=100,
                    provider="artifact",
                    artifact_path=str(artifact_path),
                    artifact_missing_policy="error",
                    dry_run=False,
                    estimate=False,
                    allow_paid=False,
                    model=None,
                    api_key=None,
                    base_url=None,
                    force=False,
                    stop_after_chunks=None,
                ))
            self.assertEqual(manifest["status"], "completed")
            rows = {row["company_name"]: row for line in output_path.read_text(encoding="utf-8").splitlines() for row in [json.loads(line)]}
            cached_row = rows["Acme AI"]
            self.assertEqual(cached_row["headcount"], 42)
            self.assertEqual(cached_row["founded_year"], 2019)
            self.assertEqual(cached_row["website_domain"], "acme.ai")
            uncached_row = rows["Uncached Co"]
            self.assertFalse(uncached_row.get("headcount"))
            self.assertFalse(uncached_row.get("founded_year"))

    def test_paid_run_fetches_only_companies_without_a_cached_payload(self) -> None:
        # Four corpus-known companies: a cached payload without a logo (free, left
        # alone), one whose people.csv row already carries a logo (never bought),
        # a cached failure and a company never fetched (the two network calls).
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            input_path = root / "input.jsonl"
            artifact_path = root / "companies_corpus_v3.jsonl"
            output_path = root / "out.jsonl"
            cache_dir = root / "rapidapi-cache"
            cache_dir.mkdir()
            self._write_jsonl(input_path, [
                {"company_urn": "urn:li:company:1", "company_name": "Plain Co", "rapidapi_company_id": "1"},
                {"company_urn": "urn:li:company:2", "company_name": "Failed Co", "rapidapi_company_id": "2"},
                {"company_urn": "urn:li:company:3", "company_name": "Absent Co", "rapidapi_company_id": "3"},
                {"company_urn": "urn:li:company:4", "company_name": "Logo Co", "rapidapi_company_id": "4", "logo_url": "https://x/own.png"},
            ])
            base_artifact = {"entity_types": ["venture_backed_startup"], "sector_types": ["ai_ml"], "doc2query": ["ai company"],
                             "d2q_text": "ai company", "word_text": "ai", "confidence_score": 0.9}
            self._write_jsonl(artifact_path, [{**base_artifact, "company_name": name, "semantic_text": name} for name in ("Plain Co", "Failed Co", "Absent Co", "Logo Co")])
            (cache_dir / "1.json").write_text(json.dumps({"success": True, "data": {"staffCount": 7, "logos": [], "Images": {"logo": ""}}}), encoding="utf-8")
            (cache_dir / "2.json").write_text(json.dumps({"success": False, "data": None, "message": "The request failed. You will not be charged for this request"}), encoding="utf-8")

            def fetch(cid, **_kwargs):
                return {"success": True, "data": {"logos": [{"url": f"https://x/{cid}.png", "width": 200}]}}

            with mock.patch.dict(os.environ, {"POWERSET_API_KEY": "test-key", "POWERPACKS_RAPIDAPI_COMPANY_CACHE": str(cache_dir)}), \
                    mock.patch.object(rapidapi_company, "fetch_company_details", side_effect=fetch) as fetched, \
                    mock.patch.object(rapidapi_company._RATE_LIMITER, "wait"), \
                    mock.patch.object(stage, "stream_openai_company_classifiers", side_effect=AssertionError("paid classification attempted")):
                manifest = stage.run(Namespace(
                    input=str(input_path), output=str(output_path), output_dir=str(root / "checkpoint"), checkpoint_every=100,
                    provider="artifact", artifact_path=str(artifact_path), artifact_missing_policy="error",
                    dry_run=False, estimate=False, allow_paid=True, model=None, api_key="test", base_url=None,
                    force=False, stop_after_chunks=None,
                ))
            self.assertEqual(manifest["status"], "completed")
            self.assertEqual(sorted(call.args[0] for call in fetched.call_args_list), ["2", "3"])
            rows = {row["company_urn"]: row for line in output_path.read_text(encoding="utf-8").splitlines() for row in [json.loads(line)]}
            self.assertEqual((rows["urn:li:company:1"]["headcount"], rows["urn:li:company:1"]["logo_url"]), (7, ""))
            self.assertEqual(rows["urn:li:company:2"]["logo_url"], "https://x/2.png")
            self.assertEqual(rows["urn:li:company:3"]["logo_url"], "https://x/3.png")
            self.assertEqual(rows["urn:li:company:4"]["logo_url"], "https://x/own.png")

    def test_rapidapi_context_joins_by_company_id_not_name(self) -> None:
        # Two companies share a name but not a RapidAPI id; each gets its own payload.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            input_path = root / "input.jsonl"
            artifact_path = root / "companies_corpus_v3.jsonl"
            output_path = root / "out.jsonl"
            cache_dir = root / "rapidapi-cache"
            cache_dir.mkdir()
            self._write_jsonl(input_path, [
                {"company_urn": "urn:li:company:1", "company_name": "Acme", "rapidapi_company_id": "1"},
                {"company_urn": "urn:li:company:2", "company_name": "Acme", "rapidapi_company_id": "2"},
                {"company_urn": "urn:li:company:3", "company_name": "Slug Co", "company_public_identifier": "slug-co"},
            ])
            base_artifact = {"entity_types": ["venture_backed_startup"], "sector_types": ["ai_ml"], "doc2query": ["ai company"],
                             "d2q_text": "ai company", "word_text": "ai", "confidence_score": 0.9}
            self._write_jsonl(artifact_path, [
                {**base_artifact, "company_name": "Acme", "semantic_text": "Acme"},
                {**base_artifact, "company_name": "Slug Co", "linkedin_url": "https://www.linkedin.com/company/slug-co", "semantic_text": "Slug Co"},
            ])
            for name, payload in (
                ("1.json", {"success": True, "data": {"staffCount": 10, "logos": [{"url": "https://x/acme-1.png", "width": 200}]}}),
                ("2.json", {"success": True, "data": {"staffCount": 20, "logos": [{"url": "https://x/acme-2.png", "width": 200}]}}),
                ("slug__slug-co.json", {"success": True, "data": {"staffCount": 30, "logos": [{"url": "https://x/slug-co.png", "width": 200}]}}),
            ):
                (cache_dir / name).write_text(json.dumps(payload), encoding="utf-8")

            with mock.patch.dict(os.environ, {"POWERSET_API_KEY": "test-key", "POWERPACKS_RAPIDAPI_COMPANY_CACHE": str(cache_dir)}), \
                    mock.patch.object(rapidapi_company, "fetch_company_details", side_effect=AssertionError("network fetch attempted")), \
                    mock.patch.object(rapidapi_company, "fetch_company_details_by_slug", side_effect=AssertionError("network fetch attempted")):
                manifest = stage.run(Namespace(
                    input=str(input_path), output=str(output_path), output_dir=str(root / "checkpoint"), checkpoint_every=100,
                    provider="artifact", artifact_path=str(artifact_path), artifact_missing_policy="error",
                    dry_run=False, estimate=False, allow_paid=False, model=None, api_key=None, base_url=None,
                    force=False, stop_after_chunks=None,
                ))
            self.assertEqual(manifest["status"], "completed")
            rows = {row["company_urn"]: row for line in output_path.read_text(encoding="utf-8").splitlines() for row in [json.loads(line)]}
            self.assertEqual([(rows[urn]["headcount"], rows[urn]["logo_url"]) for urn in ("urn:li:company:1", "urn:li:company:2", "urn:li:company:3")], [
                (10, "https://x/acme-1.png"), (20, "https://x/acme-2.png"), (30, "https://x/slug-co.png"),
            ])

    def test_openai_paid_path_persists_rapidapi_context_fields(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            input_path = root / "input.jsonl"
            output_path = root / "out.jsonl"
            self._write_jsonl(input_path, [
                {"company_urn": "urn:li:company:1", "company_name": "Acme AI", "rapidapi_company_id": "12345"},
            ])

            def fake_stream(rows, *, on_result, **_kwargs):
                for i, _row in enumerate(rows):
                    on_result(i, {
                        "entity_types": ["venture_backed_startup"],
                        "sector_types": ["ai_ml"],
                        "technology_types": [],
                        "customer_type": "Business (B2B)",
                        "funding_stage": "SEED",
                        "company_type": "STARTUP",
                        "ownership_status": "PRIVATE",
                        "stage": "Seed",
                        "accelerators": [],
                        "yc_batches": [],
                        "doc2query": ["ai company"],
                        "d2q_text": "ai company",
                        "word_text": "ai",
                        "semantic_text": "Acme AI",
                        "confidence_score": 0.9,
                    })
                return None

            fake_responses = {
                "12345": {
                    "data": {
                        "staffCount": 42,
                        "founded": {"year": 2019},
                        "website": "https://www.acme.ai/about?utm=1",
                        "description": "AI infrastructure",
                    }
                }
            }

            with mock.patch.dict(os.environ, {"RAPIDAPI_LINKEDIN_KEY": "test-key"}, clear=True), \
                    mock.patch.object(rapidapi_company, "fetch_company_details_batch", return_value=fake_responses) as fetched, \
                    mock.patch.object(stage, "stream_openai_company_classifiers", side_effect=fake_stream):
                manifest = stage.run(Namespace(
                    input=str(input_path),
                    output=str(output_path),
                    output_dir=str(root / "checkpoint"),
                    checkpoint_every=100,
                    provider="openai",
                    artifact_path=None,
                    artifact_missing_policy="error",
                    dry_run=False,
                    estimate=False,
                    allow_paid=True,
                    model=None,
                    api_key="test",
                    base_url=None,
                    force=False,
                    stop_after_chunks=None,
                ))
            self.assertEqual(manifest["status"], "completed")
            fetched.assert_called_once_with(["12345"])
            row = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(row["headcount"], 42)
            self.assertEqual(row["founded_year"], 2019)
            self.assertEqual(row["website_domain"], "acme.ai")

    def test_slug_row_never_falls_back_to_bare_name_and_matches_renamed_slug_by_domain_and_name(self) -> None:
        """A slugged company that misses slug: must NOT collide on bare name: with a different
        company (e.g. a VC fund sharing the same short name), but CAN reuse a renamed slug in
        the past corpus when both normalized website_domain and company_name match."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            input_path = root / "input.jsonl"
            artifact_path = root / "companies_corpus_v3.jsonl"
            output_path = root / "out.jsonl"
            cache_dir = root / "rapidapi-cache"
            cache_dir.mkdir()
            self._write_jsonl(input_path, [
                # Renamed slug whose RapidAPI website matches an existing past-corpus company of same name
                {"company_urn": "urn:li:company:10", "company_name": "Orbit", "company_public_identifier": "orbithq", "logo_url": "https://x/own-logo.png"},
                # Distinct slug sharing the name "Orbit" with a DIFFERENT website — must NOT inherit Orbit Bank OR Orbit Fund!
                {"company_urn": "urn:li:company:11", "company_name": "Orbit", "company_public_identifier": "orbit-robotics", "logo_url": "https://x/own-logo2.png"},
                # Generic placeholder — must NEVER match bare name: in the corpus
                {"company_urn": "urn:li:company:12", "company_name": "Self-Employed", "company_public_identifier": "self-emp-1"},
            ])
            self._write_jsonl(artifact_path, [
                {
                    "company_urn": "urn:seed:1",
                    "company_name": "Orbit",
                    "linkedin_url": "https://www.linkedin.com/company/orbit-fund",
                    "website_domain": "orbitfund.example",
                    "entity_types": ["vc_firm"],
                    "sector_types": [],
                    "doc2query": ["orbit fund vc"],
                    "d2q_text": "orbit fund vc",
                    "word_text": "vc firm",
                    "semantic_text": "Orbit Fund is a venture capital firm.",
                    "confidence_score": 0.9,
                },
                {
                    "company_urn": "urn:seed:2",
                    "company_name": "Orbit",
                    "linkedin_url": "https://www.linkedin.com/company/orbitbank",
                    "website_domain": "orbit.example",
                    "funding_total": 123000000.0,
                    "entity_types": ["venture_backed_startup", "bank"],
                    "sector_types": ["fintech", "saas"],
                    "doc2query": ["orbit fintech"],
                    "d2q_text": "orbit fintech",
                    "word_text": "fintech startup",
                    "semantic_text": "Orbit provides banking software for startups.",
                    "confidence_score": 0.95,
                },
                {
                    "company_urn": "urn:seed:3",
                    "company_name": "Self-Employed",
                    "entity_types": ["vc_firm"],
                    "sector_types": ["govtech"],
                    "doc2query": ["poison"],
                    "d2q_text": "poison",
                    "word_text": "poison",
                    "semantic_text": "Poisoned generic row.",
                    "confidence_score": 0.9,
                },
            ])

            fetched_slugs: list[str] = []

            def fake_fetch_by_slug(slugs, **_kwargs):
                fetched_slugs.extend(slugs)
                payloads = {
                    "orbithq": {"success": True, "data": {"website": "https://orbit.example", "staffCount": 500, "description": "Startup banking platform.", "industries": ["Financial Services"]}},
                    "orbit-robotics": {"success": True, "data": {"website": "https://orbitrobotics.example", "staffCount": 35, "description": "Autonomous warehouse robots.", "industries": ["Robotics"]}},
                    "self-emp-1": {"success": True, "data": {"description": "Independent work."}},
                }
                return {s: payloads[s] for s in slugs if s in payloads}

            classified_inputs: list[tuple[str, dict]] = []

            def fake_stream(rows, *, rapidapi_contexts, on_result, **_kwargs):
                for i, (row, ctx) in enumerate(zip(rows, rapidapi_contexts)):
                    classified_inputs.append((row["company_urn"], ctx))
                    on_result(i, {
                        "entity_types": ["venture_backed_startup"] if row["company_urn"] == "urn:li:company:11" else [],
                        "sector_types": ["robotics_drones"] if row["company_urn"] == "urn:li:company:11" else [],
                        "confidence_score": 0.88,
                        "semantic_text": ctx.get("description") or row["company_name"],
                        "doc2query": [row["company_name"]],
                        "signals_semantic_text": "",
                        "signals_doc2query": [],
                    })
                return None

            with mock.patch.dict(os.environ, {"POWERSET_API_KEY": "test-key", "POWERPACKS_RAPIDAPI_COMPANY_CACHE": str(cache_dir)}), \
                    mock.patch.object(rapidapi_company, "fetch_company_details_batch_by_slug", side_effect=fake_fetch_by_slug), \
                    mock.patch.object(stage, "stream_openai_company_classifiers", side_effect=fake_stream):
                manifest = stage.run(Namespace(
                    input=str(input_path), output=str(output_path), output_dir=str(root / "checkpoint"), checkpoint_every=100,
                    provider="artifact", artifact_path=str(artifact_path), artifact_missing_policy="error",
                    dry_run=False, estimate=False, allow_paid=True, model=None, api_key="test", base_url=None,
                    force=False, stop_after_chunks=None,
                ))

            self.assertEqual(manifest["status"], "completed")
            # Even though orbithq & orbit-robotics already had logo_url, RapidAPI MUST still fetch them
            # because they missed slug: in the corpus! Generic placeholder self-emp-1 short-circuits
            # with zero RapidAPI/OpenAI spend.
            self.assertEqual(sorted(fetched_slugs), ["orbit-robotics", "orbithq"])
            # orbithq matched orbitbank via (orbit.example, orbit) AFTER RapidAPI fetch -> 0 OpenAI call!
            # Only orbit-robotics went to OpenAI, WITH full RapidAPI context!
            self.assertEqual([urn for urn, _ in classified_inputs], ["urn:li:company:11"])
            self.assertEqual(classified_inputs[0][1]["description"], "Autonomous warehouse robots.")
            rows = {row["company_urn"]: row for line in output_path.read_text(encoding="utf-8").splitlines() for row in [json.loads(line)]}
            self.assertEqual(rows["urn:li:company:10"]["entity_types"], ["venture_backed_startup", "bank"])
            self.assertEqual(rows["urn:li:company:10"]["sector_types"], ["fintech", "saas"])
            self.assertEqual(rows["urn:li:company:10"]["funding_total"], 123000000.0)
            self.assertEqual(rows["urn:li:company:10"]["headcount"], 500)
            self.assertEqual(rows["urn:li:company:10"]["website_domain"], "orbit.example")
            self.assertEqual(rows["urn:li:company:11"]["entity_types"], ["venture_backed_startup"])
            self.assertEqual(rows["urn:li:company:11"]["sector_types"], ["robotics_drones"])
            self.assertEqual(rows["urn:li:company:12"]["entity_types"], [])
            self.assertEqual(rows["urn:li:company:12"]["sector_types"], [])
            self.assertEqual(rows["urn:li:company:12"]["website_domain"], "")

    def test_subsidiary_sharing_parent_domain_with_different_name_does_not_collide(self) -> None:
        artifact = {
            "slug:parentco": {"company_name": "ParentCo", "website_domain": "parent.example", "entity_types": []},
            "domain_name:parent.example|parentco": {"company_name": "ParentCo", "website_domain": "parent.example", "entity_types": []},
        }
        sub = {"company_name": "ParentCo Cloud", "company_public_identifier": "parentco-cloud", "website_domain": "parent.example"}
        self.assertIsNone(stage.lookup_artifact_row(artifact, sub))

    def test_build_company_corpus_does_not_copy_employee_job_description(self) -> None:
        from packs.indexing.lib.artifacts import build_company_corpus
        people = [{
            "id": "p1",
            "public_identifier": "alex-example",
            "full_name": "Alex Example",
            "work_experiences": [{
                "title": "General Counsel",
                "company_name": "Orbit",
                "company_public_identifier": "orbithq",
                "description": "I was the first lawyer at Orbit and scaled the legal team.",
            }],
        }]
        companies = build_company_corpus(people)
        self.assertEqual(len(companies), 1)
        self.assertEqual(companies[0]["description"], "")

    def test_generic_canonical_names_never_match_bare_name_and_dry_run_uses_cached_rapidapi(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            input_path = root / "input.jsonl"
            artifact_path = root / "companies_corpus_v3.jsonl"
            output_path = root / "out.jsonl"
            cache_dir = root / "rapidapi-cache"
            cache_dir.mkdir()
            self._write_jsonl(input_path, [
                {"company_urn": "urn:li:company:20", "company_name": "Consulting"},
                {"company_urn": "urn:li:company:21", "company_name": "Orbit", "company_public_identifier": "orbithq"},
            ])
            self._write_jsonl(artifact_path, [
                {"company_urn": "urn:seed:c", "company_name": "Consulting", "entity_types": ["vc_firm"], "sector_types": ["fintech"]},
                {"company_urn": "urn:seed:o", "company_name": "Orbit", "linkedin_url": "https://www.linkedin.com/company/orbitbank", "website_domain": "orbit.example", "entity_types": ["venture_backed_startup"], "sector_types": ["fintech"]},
            ])
            (cache_dir / "slug__orbithq.json").write_text(
                json.dumps({"success": True, "data": {"website": "https://orbit.example"}}),
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"POWERSET_API_KEY": "test-key", "POWERPACKS_RAPIDAPI_COMPANY_CACHE": str(cache_dir)}):
                dry = stage.run(Namespace(
                    input=str(input_path), output=str(output_path), output_dir=str(root / "checkpoint"),
                    checkpoint_every=100, provider="artifact", artifact_path=str(artifact_path),
                    artifact_missing_policy="error", dry_run=True, estimate=False, allow_paid=False,
                    model=None, api_key=None, base_url=None, force=False, stop_after_chunks=None,
                ))
            # Consulting short-circuits as generic (never hits corpus or fails missing);
            # orbithq hits via cached RapidAPI website domain -> 0 missing!
            self.assertEqual(dry["missing_artifact_companies"], [])
            self.assertIsNone(stage.lookup_artifact_row(
                stage.load_company_artifact(str(artifact_path), needed_keys={"name:consulting"}),
                {"company_name": "Consulting"},
            ))

    def test_pipeline_estimate_honors_cached_rapidapi_slug_and_record_domain_conflicts(self) -> None:
        from packs.indexing.primitives.build_processing_pipeline import build_processing_pipeline as pipeline
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cache_dir = root / "rapidapi-cache"
            cache_dir.mkdir()
            (cache_dir / "123.json").write_text(
                json.dumps({"success": True, "data": {"universalName": "example-robotics", "website": "https://robotics.example"}}),
                encoding="utf-8",
            )
            args = Namespace(output_dir=str(root / "out"), default_operator_id=None, skip_unresolved_companies=True)
            row = {"company_urn": "synthetic:1", "company_name": "Example Robotics", "rapidapi_company_id": "123"}
            with mock.patch.dict(os.environ, {"POWERSET_API_KEY": "test-key", "POWERPACKS_RAPIDAPI_COMPANY_CACHE": str(cache_dir)}), \
                    mock.patch.object(pipeline, "_arg_artifact", return_value=None):
                est = pipeline.estimate_costs(args, [], [row])["stages"]["company_enrichment"]
            self.assertEqual(est["calls"], 1)
            self.assertEqual(est["artifact_coverage"]["skipped_unresolved"], 0)

            # Existing record with conflicting website_domain must NOT count as reused
            row2 = {"company_urn": "synthetic:2", "company_name": "Example", "linkedin_url": "https://www.linkedin.com/company/example", "website_domain": "new.example"}
            old_rec = {**row2, "website_domain": "old.example"}
            with mock.patch.object(pipeline, "_arg_artifact", return_value=None), \
                    mock.patch.object(pipeline, "_records_company_index", return_value={"slug:example": old_rec}), \
                    mock.patch.object(stage.LinkedInApiConfig, "resolve", return_value=Namespace(api_key="")):
                est2 = pipeline.estimate_costs(args, [], [row2])["stages"]["company_enrichment"]
            self.assertEqual(est2["calls"], 1)

    def test_unusable_insufficient_info_rows_and_employee_bios_are_rejected_and_generics_neutralized(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            input_path = root / "input.jsonl"
            artifact_path = root / "companies_corpus_v3.jsonl"
            output_path = root / "out.jsonl"
            cache_dir = root / "rapidapi-cache"
            cache_dir.mkdir()
            self._write_jsonl(input_path, [
                {"company_urn": "urn:li:company:30", "company_name": "State Dept", "company_public_identifier": "statedept", "logo_url": "https://x/state.png"},
                {
                    "company_urn": "urn:li:company:31",
                    "company_name": "Freelance, self-employed",
                    "company_public_identifier": "freelance-4",
                    "website_domain": "bogus.example",
                    "customer_type": "Business (B2B)",
                    "accelerators": ["Y Combinator"],
                    "yc_batches": ["W24"],
                },
                {"company_urn": "urn:li:company:32", "company_name": "Clean Co", "company_public_identifier": "cleanco", "logo_url": "https://x/clean.png"},
            ])
            self._write_jsonl(artifact_path, [
                {
                    "company_urn": "urn:seed:bad",
                    "company_name": "State Dept",
                    "linkedin_url": "https://www.linkedin.com/company/statedept",
                    "entity_types": [],
                    "sector_types": [],
                    "semantic_text": "Insufficient information to classify: no website provided.",
                    "confidence_score": 0.0,
                },
                {
                    "company_urn": "urn:seed:gen",
                    "company_name": "Freelance, self-employed",
                    "linkedin_url": "https://www.linkedin.com/company/freelance-4",
                    "website_domain": "bogus.example",
                    "entity_types": ["venture_backed_startup"],
                    "sector_types": ["fintech"],
                    "semantic_text": "Poisoned freelance row.",
                    "confidence_score": 0.9,
                },
                {
                    "company_urn": "urn:seed:bio",
                    "company_name": "Clean Co",
                    "linkedin_url": "https://www.linkedin.com/company/cleanco",
                    "website_domain": "clean.example",
                    "description": "I was the first engineer at Clean Co.",
                    "entity_types": ["venture_backed_startup"],
                    "sector_types": ["saas"],
                    "semantic_text": "Clean Co builds SaaS tools.",
                    "doc2query": ["clean co"],
                    "confidence_score": 0.9,
                },
            ])
            fetched_slugs: list[str] = []

            def fake_fetch_by_slug(slugs, **_kwargs):
                fetched_slugs.extend(slugs)
                return {"statedept": {"success": True, "data": {"website": "https://state.gov", "description": "U.S. diplomatic agency."}}}

            def fake_stream(rows, *, rapidapi_contexts, on_result, **_kwargs):
                for i, _row in enumerate(rows):
                    on_result(i, {
                        "entity_types": ["government_public_sector"],
                        "sector_types": [],
                        "confidence_score": 0.95,
                        "semantic_text": "U.S. diplomatic agency.",
                        "doc2query": ["state dept"],
                        "signals_semantic_text": "",
                        "signals_doc2query": [],
                    })
                return None

            with mock.patch.dict(os.environ, {"POWERSET_API_KEY": "test-key", "POWERPACKS_RAPIDAPI_COMPANY_CACHE": str(cache_dir)}), \
                    mock.patch.object(rapidapi_company, "fetch_company_details_batch_by_slug", side_effect=fake_fetch_by_slug), \
                    mock.patch.object(stage, "stream_openai_company_classifiers", side_effect=fake_stream):
                manifest = stage.run(Namespace(
                    input=str(input_path), output=str(output_path), output_dir=str(root / "checkpoint"),
                    checkpoint_every=100, provider="artifact", artifact_path=str(artifact_path),
                    artifact_missing_policy="error", dry_run=False, estimate=False, allow_paid=True,
                    model=None, api_key="test", base_url=None, force=False, stop_after_chunks=None,
                ))

            self.assertEqual(manifest["status"], "completed")
            # statedept rejected unusable "Insufficient information" row and fetched RapidAPI;
            # freelance-4 short-circuited without RapidAPI/OpenAI!
            self.assertEqual(fetched_slugs, ["statedept"])
            rows = {row["company_urn"]: row for line in output_path.read_text(encoding="utf-8").splitlines() for row in [json.loads(line)]}
            self.assertEqual(rows["urn:li:company:30"]["entity_types"], ["government_public_sector"])
            self.assertEqual(rows["urn:li:company:31"]["entity_types"], [])
            self.assertEqual(rows["urn:li:company:31"]["sector_types"], [])
            self.assertEqual(rows["urn:li:company:31"]["website_domain"], "")
            self.assertEqual(rows["urn:li:company:31"]["char_text"], "Freelance, self-employed")
            self.assertEqual(rows["urn:li:company:31"]["customer_type"], "")
            self.assertEqual(rows["urn:li:company:31"]["accelerators"], [])
            self.assertEqual(rows["urn:li:company:31"]["yc_batches"], [])
            # Employee bio stripped from legacy corpus row!
            self.assertEqual(rows["urn:li:company:32"]["description"], "")
            self.assertEqual(rows["urn:li:company:32"]["entity_types"], ["venture_backed_startup"])

    def test_embed_records_rejects_stale_cached_vector_when_semantic_text_changes(self) -> None:
        from packs.indexing.lib.artifact_io import write_parquet_rows
        from packs.indexing.primitives.embed_records_checkpointed import embed_records_checkpointed as emb_stage

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            in_jsonl = root / "companies.jsonl"
            cache_pq = root / "cache.parquet"
            out_pq = root / "out.parquet"
            self._write_jsonl(in_jsonl, [
                {"company_urn": "u-same", "company_name": "SameCo", "semantic_text": "Unchanged text"},
                {"company_urn": "u-healed", "company_name": "Orbit", "semantic_text": "Healed fintech text"},
                {"company_urn": "u-blank", "company_name": "BlankCache", "semantic_text": "Verified company text"},
            ])
            write_parquet_rows(
                cache_pq,
                [
                    {"company_urn": "u-same", "semantic_text": "Unchanged text", "embedding": [1.0, 0.0, 0.0, 0.0]},
                    {"company_urn": "u-healed", "semantic_text": "Old VC Fund text", "embedding": [0.0, 1.0, 0.0, 0.0]},
                    {"company_urn": "u-blank", "semantic_text": "", "embedding": [0.0, 0.5, 0.5, 0.0]},
                ],
                float_array_fields=("embedding",),
            )
            reembedded_texts: list[str] = []

            def fake_embed_batches(text_groups, **_kwargs):
                for group in text_groups:
                    reembedded_texts.extend(group)
                return [[[0.0, 0.0, 1.0, 0.0] for _ in group] for group in text_groups]

            with mock.patch.object(emb_stage, "openai_embedding_batches", side_effect=fake_embed_batches):
                manifest = emb_stage.run(Namespace(
                    input=str(in_jsonl),
                    output=str(out_pq),
                    output_dir=str(root / "cp"),
                    id_field="company_urn",
                    text_fields="semantic_text",
                    copy_fields="company_urn,company_name,semantic_text",
                    checkpoint_every=100,
                    provider="openai",
                    input_embeddings=str(cache_pq),
                    input_id_field="company_urn",
                    input_embedding_field="embedding",
                    input_text_field="semantic_text",
                    allow_paid=True,
                    api_key="test",
                    base_url=None,
                    model="text-embedding-3-small",
                    concurrency=1,
                    dimension=4,
                    api_batch_size=16,
                    cost_per_1k_tokens=0.00002,
                    dry_run=False,
                    force=False,
                    stop_after_chunks=None,
                ))

            self.assertEqual(manifest["counts"]["artifact_hits"], 1)
            self.assertEqual(manifest["counts"]["artifact_misses"], 2)
            self.assertEqual(manifest["counts"]["paid_calls"], 2)
            self.assertEqual(reembedded_texts, ["Healed fintech text", "Verified company text"])

            # Verify dry-run estimate parity: includes generic placeholders AND counts stale/blank cached vectors as misses!
            from packs.indexing.primitives.build_processing_pipeline import build_processing_pipeline as pipeline
            art_jsonl = root / "art.jsonl"
            self._write_jsonl(art_jsonl, [
                {"company_urn": "u-same", "company_name": "SameCo", "linkedin_url": "https://linkedin.com/company/sameco", "semantic_text": "Unchanged text", "entity_types": [], "sector_types": []},
                {"company_urn": "u-healed", "company_name": "Orbit", "linkedin_url": "https://linkedin.com/company/orbit", "semantic_text": "Healed fintech text", "entity_types": [], "sector_types": []},
            ])
            est = pipeline.estimate_costs(
                Namespace(
                    output_dir=str(root / "est-out"),
                    default_operator_id=None,
                    skip_unresolved_companies=True,
                    company_input_classifications=str(art_jsonl),
                    company_input_embeddings=str(cache_pq),
                ),
                [],
                [
                    {"company_urn": "u-same", "company_name": "SameCo", "company_public_identifier": "sameco"},
                    {"company_urn": "u-healed", "company_name": "Orbit", "company_public_identifier": "orbit"},
                    {"company_urn": "u-gen", "company_name": "Self-Employed"},
                ],
            )
            emb_est = est["stages"]["company_embeddings"]
            # u-same is a hit; u-healed (stale text) + u-gen (neutralized generic) are both counted as embedding calls!
            self.assertEqual(emb_est["calls"], 2)
            self.assertEqual(emb_est["artifact_coverage"]["reused"], 1)

            # Existing record vectors with stale semantic_text or in uncached_ids MUST NOT bypass validation!
            stale_rec_est = pipeline._embedding_cost_stage(
                provider="openai",
                model="text-embedding-3-small",
                rows=[{"company_urn": "u-test", "semantic_text": "Self-Employed"}],
                id_field="company_urn",
                text_fields="semantic_text",
                input_embeddings=None,
                available_texts={"u-test": "Old polluted company text"},
                input_text_field="semantic_text",
            )
            self.assertEqual(stale_rec_est["calls"], 1)
            uncached_rec_est = pipeline._embedding_cost_stage(
                provider="openai",
                model="text-embedding-3-small",
                rows=[{"company_urn": "u-test", "semantic_text": "Same"}],
                id_field="company_urn",
                text_fields="semantic_text",
                input_embeddings=None,
                available_ids={"u-test"},
                uncached_ids={"u-test"},
            )
            self.assertEqual(uncached_rec_est["calls"], 1)

    def test_strip_disqualified_vbs_enforces_public_exited_and_institutional_rules(self) -> None:
        # Public / acquired / exited companies NEVER retain venture_backed_startup
        self.assertEqual(
            stage.normalize_classification_output({
                "entity_types": ["venture_backed_startup"],
                "sector_types": ["saas", "saas"],
                "ownership_status": "PUBLIC",
            })["entity_types"],
            [],
        )
        self.assertEqual(
            stage.normalize_classification_output({
                "entity_types": ["venture_backed_startup", "bank"],
                "ownership_status": "ACQUIRED_OR_MERGED",
            })["entity_types"],
            ["bank"],
        )
        self.assertEqual(
            stage.normalize_classification_output({
                "entity_types": ["venture_backed_startup"],
                "funding_stage": "EXITED",
            })["entity_types"],
            [],
        )
        # Mutually exclusive institutional types strip venture_backed_startup
        for excl in ("nonprofit", "government_public_sector", "vc_firm", "pe_firm", "foundation_endowment", "sovereign_wealth_fund", "family_office"):
            out = stage.normalize_classification_output({"entity_types": [excl, "venture_backed_startup"]})
            self.assertEqual(out["entity_types"], [excl], excl)
        # Private neobank / insurtech / club startups legitimately keep venture_backed_startup
        out_neobank = stage.normalize_classification_output({
            "entity_types": ["venture_backed_startup", "bank"],
            "ownership_status": "PRIVATE",
            "funding_stage": "SERIES_C",
        })
        self.assertEqual(out_neobank["entity_types"], ["venture_backed_startup", "bank"])

    def test_curated_canon_overrides_stale_artifact_tags_and_guards_domain_conflicts(self) -> None:
        from packs.indexing.lib import company_curated_canon as canon_lib

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            canon_file = root / "curated_canon.jsonl"
            self._write_jsonl(canon_file, [{
                "canonical_name": "MegaCloud",
                "slugs": ["megacloud"],
                "domains": ["megacloud.example"],
                "ownership_status": "PUBLIC",
                "entity_types": [],
                "sector_types": ["infra_devtools", "physical_compute"],
                "source": "test_canon",
            }])
            input_path = root / "input.jsonl"
            artifact_path = root / "artifact.jsonl"
            output_path = root / "out.jsonl"
            self._write_jsonl(input_path, [
                # Matched by company_public_identifier (no linkedin_url on input row!)
                {"company_urn": "urn:li:company:101", "company_name": "MegaCloud", "company_public_identifier": "megacloud"},
                # Same slug but conflicting domain -> must NOT override
                {"company_urn": "urn:li:company:102", "company_name": "OtherCo", "company_public_identifier": "megacloud", "website_domain": "otherco.example"},
            ])
            self._write_jsonl(artifact_path, [
                {
                    "company_urn": "seed-101",
                    "company_name": "MegaCloud",
                    "linkedin_url": "https://www.linkedin.com/company/megacloud",
                    "website_domain": "megacloud.example",
                    "entity_types": ["venture_backed_startup"],
                    "sector_types": ["saas", "fintech", "iot", "infra_devtools"],
                    "word_text": "venture backed startup saas fintech iot",
                    "semantic_text": "MegaCloud operates global cloud infrastructure.",
                    "doc2query": ["megacloud cloud"],
                    "confidence_score": 0.9,
                },
                {
                    "company_urn": "seed-102",
                    "company_name": "OtherCo",
                    "linkedin_url": "https://www.linkedin.com/company/megacloud",
                    "website_domain": "otherco.example",
                    "entity_types": ["venture_backed_startup"],
                    "sector_types": ["fintech"],
                    "word_text": "venture backed startup fintech",
                    "semantic_text": "OtherCo builds fintech tools.",
                    "doc2query": ["otherco"],
                    "confidence_score": 0.9,
                },
            ])
            canon_lib.clear_cache()
            with mock.patch.object(canon_lib, "CANON_PATH", canon_file):
                canon_lib.clear_cache()
                manifest = stage.run(Namespace(
                    input=str(input_path),
                    output=str(output_path),
                    output_dir=str(root / "cp"),
                    checkpoint_every=100,
                    provider="artifact",
                    artifact_path=str(artifact_path),
                    artifact_missing_policy="error",
                    dry_run=False,
                    estimate=False,
                    allow_paid=False,
                    model=None,
                    api_key=None,
                    base_url=None,
                    force=False,
                    stop_after_chunks=None,
                ))
            canon_lib.clear_cache()
            self.assertEqual(manifest["status"], "completed")
            rows = {r["company_urn"]: r for line in output_path.read_text().splitlines() for r in [json.loads(line)]}
            self.assertEqual(rows["urn:li:company:101"]["entity_types"], [])
            self.assertEqual(rows["urn:li:company:101"]["sector_types"], ["infra_devtools", "physical_compute"])
            self.assertEqual(rows["urn:li:company:101"]["ownership_status"], "PUBLIC")
            self.assertEqual(rows["urn:li:company:101"]["word_text"], "infra devtools physical compute")
            # Conflicting domain preserved its own tags
            self.assertEqual(rows["urn:li:company:102"]["entity_types"], ["venture_backed_startup"])
            self.assertEqual(rows["urn:li:company:102"]["sector_types"], ["fintech"])

    def test_curated_canon_rejects_homonyms_preserves_source_slug_and_cleans_word_text(self) -> None:
        from packs.indexing.lib import company_curated_canon as canon_lib

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            canon_file = root / "curated_canon.jsonl"
            self._write_jsonl(canon_file, [
                {
                    "canonical_name": "Flex",
                    "slugs": ["flex-fintech"],
                    "domains": ["flexfintech.example"],
                    "ownership_status": "PRIVATE",
                    "entity_types": ["venture_backed_startup"],
                    "sector_types": ["fintech"],
                },
                {
                    "canonical_name": "Flex",
                    "slugs": ["flex-mfg"],
                    "domains": ["flexmfg.example"],
                    "ownership_status": "PUBLIC",
                    "entity_types": [],
                    "sector_types": ["hardware"],
                },
            ])
            canon_lib.clear_cache()
            # 1. Name-only lookup on homonym "Flex" must return None (never pick arbitrarily!)
            self.assertIsNone(canon_lib.lookup_curated_canon({"company_name": "Flex"}, canon_path=canon_file))
            # Slugged lookup still resolves deterministically
            self.assertEqual(
                canon_lib.lookup_curated_canon({"company_name": "Flex", "linkedin_url": "https://linkedin.com/company/flex-mfg"}, canon_path=canon_file)["sector_types"],
                ["hardware"],
            )
            # 2. Source row's company_linkedin_url takes precedence over artifact's conflicting linkedin_url
            with mock.patch.object(canon_lib, "CANON_PATH", canon_file):
                canon_lib.clear_cache()
                overlaid = stage.apply_curated_canon(
                    {
                        "company_urn": "urn:li:company:201",
                        "company_name": "Flex",
                        "linkedin_url": "https://linkedin.com/company/flex-fintech",
                        "entity_types": ["venture_backed_startup"],
                        "sector_types": ["fintech"],
                        "word_text": "venture backed startup fintech",
                    },
                    source_row={
                        "company_name": "Flex",
                        "company_linkedin_url": "https://linkedin.com/company/flex-mfg",
                    },
                )
            canon_lib.clear_cache()
            self.assertEqual(overlaid["entity_types"], [])
            self.assertEqual(overlaid["sector_types"], ["hardware"])
            self.assertEqual(overlaid["word_text"], "hardware")

            # 3. Stripping VBS on public / EXITED non-canon rows also cleans stale word_text!
            pub_out = stage.normalize_classification_output({
                "entity_types": ["venture_backed_startup"],
                "sector_types": ["saas", "fintech"],
                "ownership_status": "PUBLIC",
                "word_text": "venture backed startup saas fintech",
            })
            self.assertEqual(pub_out["entity_types"], [])
            self.assertEqual(pub_out["word_text"], "saas fintech")

            exited_out = stage.normalize_classification_output({
                "entity_types": ["venture_backed_startup"],
                "sector_types": [],
                "funding_stage": "EXITED",
                "word_text": "venture backed startup",
            })
            self.assertEqual(exited_out["entity_types"], [])
            self.assertEqual(exited_out["word_text"], "")

            # 4. Merge path preserves intentional empty word_text clearing for PUBLIC and EXITED
            for extra in ({"ownership_status": "PUBLIC"}, {"funding_stage": "EXITED"}):
                merged_pub = stage.merge_enrichment(
                    {
                        "company_urn": "urn:li:company:202",
                        "company_name": "MatureCorp",
                        "entity_types": ["venture_backed_startup"],
                        "sector_types": [],
                        "word_text": "venture backed startup",
                        **extra,
                    },
                    {
                        "entity_types": ["venture_backed_startup"],
                        "sector_types": [],
                        "confidence_score": 0.9,
                        "doc2query": ["mature corp"],
                        "semantic_text": "MatureCorp enterprise services.",
                        "word_text": "venture backed startup",
                    },
                )
                self.assertEqual(merged_pub["entity_types"], [], extra)
                self.assertEqual(merged_pub["word_text"], "", extra)


if __name__ == "__main__":
    unittest.main()
