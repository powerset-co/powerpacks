"""Tests ensuring duplicate or repeated searches never collide with already-executed runs."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from packs.search.primitives.search_network_pipeline import search_network_pipeline as pipeline


class UniqueSearchRunsTest(unittest.TestCase):
    def test_reuses_unexecuted_explicit_dir_for_preview_reprepare(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            quick_root = root / ".powerpacks/search"
            deep_root = root / ".powerpacks/deep-search"
            explicit = quick_root / "industrial-automation-engineers"
            explicit.mkdir(parents=True)
            (explicit / "expand_search_request.json").write_text("{}", encoding="utf-8")

            with (
                mock.patch.object(pipeline, "QUICK_SEARCH_ROOT", quick_root),
                mock.patch.object(pipeline, "DEEP_SEARCH_ROOT", deep_root),
            ):
                chosen = pipeline.prepare_output_dir("engineers with industrial automation", str(explicit))

            self.assertEqual(chosen, explicit)

    def test_allocates_fresh_dir_when_ledger_already_exists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            quick_root = root / ".powerpacks/search"
            deep_root = root / ".powerpacks/deep-search"
            explicit = quick_root / "industrial-automation-engineers"
            explicit.mkdir(parents=True)
            ledger = explicit / "pipeline.ledger.json"
            ledger.write_text(json.dumps({"steps": {"persist_search_results": {"status": "completed"}}}), encoding="utf-8")
            decision = explicit / "decision.json"
            decision.write_text(json.dumps({"surface": "people", "backend": "powerset"}), encoding="utf-8")
            # Ensure decision.json looks newer than the old ledger (as when Step 1 wrote it before prepare).
            ledger_mtime = ledger.stat().st_mtime
            os.utime(decision, (ledger_mtime + 10, ledger_mtime + 10))

            with (
                mock.patch.object(pipeline, "QUICK_SEARCH_ROOT", quick_root),
                mock.patch.object(pipeline, "DEEP_SEARCH_ROOT", deep_root),
            ):
                chosen = pipeline.prepare_output_dir("engineers with industrial automation", str(explicit))

            self.assertNotEqual(chosen, explicit)
            self.assertEqual(chosen.parent, quick_root)
            self.assertTrue(chosen.name.startswith("industrial-automation-engineers-"))
            self.assertFalse((chosen / "pipeline.ledger.json").exists())
            self.assertTrue((chosen / "decision.json").exists())
            self.assertEqual(json.loads((chosen / "decision.json").read_text(encoding="utf-8"))["backend"], "powerset")

    def test_allocates_fresh_dir_when_recorded_deep_search_exists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            quick_root = root / ".powerpacks/search"
            deep_root = root / ".powerpacks/deep-search"
            explicit = quick_root / "industrial-automation-engineers"
            explicit.mkdir(parents=True)
            (deep_root / "industrial-automation-engineers").mkdir(parents=True)

            with (
                mock.patch.object(pipeline, "QUICK_SEARCH_ROOT", quick_root),
                mock.patch.object(pipeline, "DEEP_SEARCH_ROOT", deep_root),
            ):
                chosen = pipeline.prepare_output_dir("engineers with industrial automation", str(explicit))

            self.assertNotEqual(chosen, explicit)
            self.assertEqual(chosen.parent, quick_root)
            self.assertTrue(chosen.name.startswith("industrial-automation-engineers-"))

    def test_does_not_copy_stale_decision_older_than_old_ledger(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            quick_root = root / ".powerpacks/search"
            deep_root = root / ".powerpacks/deep-search"
            explicit = quick_root / "industrial-automation-engineers"
            explicit.mkdir(parents=True)
            decision = explicit / "decision.json"
            decision.write_text(json.dumps({"reason": "old"}), encoding="utf-8")
            ledger = explicit / "pipeline.ledger.json"
            ledger.write_text("{}", encoding="utf-8")
            old_mtime = ledger.stat().st_mtime - 60
            os.utime(decision, (old_mtime, old_mtime))

            with (
                mock.patch.object(pipeline, "QUICK_SEARCH_ROOT", quick_root),
                mock.patch.object(pipeline, "DEEP_SEARCH_ROOT", deep_root),
            ):
                chosen = pipeline.prepare_output_dir("engineers with industrial automation", str(explicit))

            self.assertNotEqual(chosen, explicit)
            self.assertFalse((chosen / "decision.json").exists())

    def test_implicit_prepare_dirs_are_unique_back_to_back(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch.object(pipeline, "ROOT", root):
                first = pipeline.prepare_output_dir("engineers with industrial automation", None)
                second = pipeline.prepare_output_dir("engineers with industrial automation", None)
            self.assertNotEqual(first, second)


if __name__ == "__main__":
    unittest.main()
