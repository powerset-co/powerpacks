"""Unit tests for packs.shared.web.artifacts (scoped preview + download API)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from packs.ingestion.primitives.discover.gmail.msgvault.xlsx_writer import write_xlsx
from packs.shared.web import artifacts


class WebArtifactsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.exports = self.root / ".powerpacks" / "exports" / "lps"
        self.exports.mkdir(parents=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_csv_preview_and_download(self) -> None:
        csv_file = self.exports / "lp_outreach.csv"
        csv_file.write_text("Name,Emails,Link\nOak Endowment,3,https://mail.google.com/mail/u/#all/abc\n", encoding="utf-8")

        data = artifacts.preview(self.root, ".powerpacks/exports/lps/lp_outreach.csv")
        self.assertEqual(data["kind"], "table")
        self.assertEqual(data["name"], "lp_outreach.csv")
        self.assertEqual(len(data["sheets"]), 1)
        self.assertEqual(data["sheets"][0]["head"], ["Name", "Emails", "Link"])
        self.assertEqual(data["sheets"][0]["rows"][0][0], "Oak Endowment")
        self.assertEqual(data["sheets"][0]["total_rows"], 1)

        raw, mime, fname = artifacts.read_bytes(self.root, f"file://{csv_file}")
        self.assertEqual(fname, "lp_outreach.csv")
        self.assertIn("text/csv", mime)
        self.assertIn(b"Oak Endowment", raw)

    def test_xlsx_multi_sheet_preview(self) -> None:
        xlsx_file = self.exports / "report.xlsx"
        write_xlsx(
            xlsx_file,
            [
                ("Groups & Individuals", ["Group", "Emails"], [["Oak Endowment", 5]]),
                ("Historical Decisions", ["Date", "Decision"], [["2026-05-01", "Deferred"]]),
            ],
        )
        data = artifacts.preview(self.root, ".powerpacks/exports/lps/report.xlsx")
        self.assertEqual(data["kind"], "table")
        self.assertEqual([s["name"] for s in data["sheets"]], ["Groups & Individuals", "Historical Decisions"])
        self.assertEqual(data["sheets"][0]["rows"], [["Oak Endowment", "5"]])
        self.assertEqual(data["sheets"][1]["rows"], [["2026-05-01", "Deferred"]])

    def test_markdown_and_json_preview(self) -> None:
        md_file = self.exports / "audit.md"
        md_file.write_text("# Audit\n\n- Verified 3 rows\n", encoding="utf-8")
        md_data = artifacts.preview(self.root, ".powerpacks/exports/lps/audit.md")
        self.assertEqual(md_data["kind"], "markdown")
        self.assertIn("# Audit", md_data["text"])

        js_file = self.exports / "meta.json"
        js_file.write_text('{"rows":3,"ok":true}', encoding="utf-8")
        js_data = artifacts.preview(self.root, ".powerpacks/exports/lps/meta.json")
        self.assertEqual(js_data["kind"], "json")
        self.assertIn('\n  "rows": 3', js_data["text"])

    def test_rejects_traversal_outside_powerpacks_and_sensitive_files(self) -> None:
        env_file = self.root / ".env"
        env_file.write_text("OPENAI_API_KEY=secret\n", encoding="utf-8")
        db_file = self.root / ".powerpacks" / "deep-context.sqlite"
        db_file.write_bytes(b"sqlite")
        codex_file = self.root / ".powerpacks" / "codex-home" / "auth.json"
        codex_file.parent.mkdir(parents=True)
        codex_file.write_text('{"token":"x"}', encoding="utf-8")
        cred_file = self.root / ".powerpacks" / "credentials.json"
        cred_file.write_text('{"secret":"y"}', encoding="utf-8")
        token_file = self.root / ".powerpacks" / "exports" / "oauth_token.json"
        token_file.write_text('{"access_token":"z"}', encoding="utf-8")

        for bad, expected_status in (
            (".env", 403),
            ("../.env", 403),
            (".powerpacks/../.env", 403),
            (".powerpacks/deep-context.sqlite", 415),
            (".powerpacks/codex-home/auth.json", 403),
            (".powerpacks/credentials.json", 403),
            (".powerpacks/exports/oauth_token.json", 403),
            (".powerpacks/exports/lps/does_not_exist.csv", 404),
        ):
            with self.subTest(path=bad):
                with self.assertRaises(artifacts.ArtifactError) as ctx:
                    artifacts.preview(self.root, bad)
                self.assertEqual(ctx.exception.status, expected_status)


if __name__ == "__main__":
    unittest.main()
