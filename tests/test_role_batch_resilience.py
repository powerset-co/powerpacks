"""Tests for recursive role batch halving on timeout/network failure."""
from __future__ import annotations

import asyncio
import unittest
from unittest.mock import patch

from packs.indexing.primitives.enrich_roles_checkpointed import enrich_roles_checkpointed as mod


class RoleBatchHalvingTests(unittest.TestCase):
    def test_oversized_batch_timeout_halves_instead_of_aborting(self) -> None:
        roles = [
            {
                "title_hash": f"h{i}",
                "normalized_title": f"software engineer {i}",
                "normalized_description": "builds systems",
                "raw_title": f"Software Engineer {i}",
                "raw_description": "builds systems",
            }
            for i in range(4)
        ]
        seen_sizes: list[int] = []

        async def fake_batch(client, cluster, sub, **kwargs):
            seen_sizes.append(len(sub))
            if len(sub) > 2:
                raise RuntimeError("OpenAI role batch enrichment failed: network: Request timed out.")
            return {
                "classifications": [
                    {
                        "idx": j,
                        "role_function": "engineering",
                        "role_domain": "software",
                        "seniority": "senior",
                        "dense_text": f"role {r['title_hash']}",
                    }
                    for j, r in enumerate(sub)
                ]
            }

        results: list[tuple[dict, dict]] = []
        with patch.object(mod, "call_openai_role_batch_async", side_effect=fake_batch):
            asyncio.run(
                mod.stream_role_enrichments_async(
                    roles,
                    api_key="test-key",
                    base_url="https://api.openai.com/v1",
                    model="gpt-5.1",
                    timeout=30,
                    concurrency=4,
                    batch_size=4,
                    on_result=lambda base, enr: results.append((base, enr)),
                )
            )

        self.assertEqual(seen_sizes, [4, 2, 2])
        self.assertEqual({b["title_hash"] for b, _ in results}, {"h0", "h1", "h2", "h3"})


if __name__ == "__main__":
    unittest.main()
