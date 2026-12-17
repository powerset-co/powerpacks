"""Tests ensuring duplicate or repeated searches get a fresh hashed run dir."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from packs.search.primitives.search_network_pipeline import search_network_pipeline as pipeline


class UniqueSearchRunsTest(unittest.TestCase):
    def test_reuses_unexecuted_explicit_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            explicit = Path(tmp) / "industrial-automation-engineers"
            explicit.mkdir()
            (explicit / "expand_search_request.json").write_text("{}", encoding="utf-8")
            self.assertEqual(pipeline.prepare_output_dir("industrial automation", str(explicit)), explicit)

    def test_appends_hash_when_ledger_already_exists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            explicit = Path(tmp) / "industrial-automation-engineers"
            explicit.mkdir()
            (explicit / "pipeline.ledger.json").write_text("{}", encoding="utf-8")
            chosen = pipeline.prepare_output_dir("industrial automation", str(explicit))
            self.assertNotEqual(chosen, explicit)
            self.assertEqual(chosen.parent, explicit.parent)
            self.assertTrue(chosen.name.startswith("industrial-automation-engineers-"))

    def test_implicit_prepare_dirs_have_unique_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(pipeline, "ROOT", Path(tmp)):
                first = pipeline.prepare_output_dir("industrial automation", None)
                second = pipeline.prepare_output_dir("industrial automation", None)
            self.assertNotEqual(first, second)


if __name__ == "__main__":
    unittest.main()
