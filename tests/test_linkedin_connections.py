"""The Chrome connections read keeps the export newest-first and asks only for new rows."""
import contextlib
import io
import json
import sys
import threading
import zipfile
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from packs.ingestion.primitives.discover.linkedin.connections import LinkedInConnections, read_export, save_pictures
from packs.ingestion.primitives.setup.automations.shell import CommandResult, run_streaming_command

MODULE = "packs.ingestion.primitives.discover.linkedin.connections"
EXPORT = (
    "Notes:\n\"Exported from LinkedIn\"\n\n"
    "First Name,Last Name,URL,Email Address,Company,Position,Connected On\n"
    "Casey,Lane,https://www.linkedin.com/in/casey-lane,casey@example.com,Example Co,Engineer,01 Jan 2026\n"
)


class ProgressLineTests(unittest.TestCase):
    def test_progress_lines_reach_the_callback_and_stay_in_the_log(self):
        seen = []
        line = "powerpacks-progress " + json.dumps({"read": 5, "total": 9})
        script = f"import sys; print({line!r}, file=sys.stderr); print('{{}}')"
        with contextlib.redirect_stderr(io.StringIO()):
            result = run_streaming_command([sys.executable, "-c", script], timeout=30, on_progress=seen.append)
        self.assertEqual(seen, [{"read": 5, "total": 9}])
        self.assertIn("powerpacks-progress", result.stderr)


class LinkedInConnectionsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.csv = Path(temp.name) / "discover/linkedin/Connections.csv"
        self.known = []
        deps = patch(f"{MODULE}.ensure_chromium", return_value={"status": "ok", "node_path": "/tmp/node_modules"})
        deps.start()
        self.addCleanup(deps.stop)

    def scrape(self, browser_payload, export=None, pages=()):
        self.exports = []

        def browser(command, *, timeout, env, on_progress=None):
            if "--export" in command:
                self.exports.append(command[command.index("--export") + 1])
                return CommandResult(ok=True, stdout=json.dumps(export))
            known_file = command[command.index("--known-file") + 1]
            self.known = json.loads(Path(known_file).read_text())
            self.flags = {flag: command[command.index(flag) + 1] for flag in ("--stop-after-known", "--max-loads")}
            self.start = command[command.index("--start") + 1]
            for page in pages:  # pages the browser sends as it reads them
                on_progress(page)
            return CommandResult(ok=True, stdout=json.dumps(browser_payload))
        with patch(f"{MODULE}.run_streaming_command", side_effect=browser):
            return LinkedInConnections(csv_path=self.csv, profile_dir=self.csv.parent / "profile").run()

    def rows(self):
        return self.csv.read_text(encoding="utf-8").splitlines()

    def test_first_read_writes_the_export_columns(self):
        result = self.scrape({"status": "ok", "owner_slug": "casey-owner", "total": 1, "loads": 3, "stopped": "end", "connections": [
            {"slug": "jordan-bravo", "name": "Jordan Bravo", "headline": "Founder at Example", "connected_on": "October 2, 2026"},
        ]})
        self.assertEqual(result["status"], "completed")
        self.assertEqual((result["connections"], result["added"]), (1, 1))
        self.assertEqual(self.known, [])
        self.assertEqual(self.rows(), [
            "First Name,Last Name,URL,Email Address,Company,Position,Connected On",
            "Jordan,Bravo,https://www.linkedin.com/in/jordan-bravo,,,Founder at Example,\"October 2, 2026\"",
        ])

    def test_rerun_sends_known_people_and_puts_new_ones_on_top_of_the_existing_export(self):
        self.csv.parent.mkdir(parents=True)
        self.csv.write_text(EXPORT, encoding="utf-8")
        result = self.scrape({"status": "ok", "owner_slug": "casey-owner", "total": 2, "loads": 1, "stopped": "known", "connections": [
            {"slug": "jordan-bravo", "name": "Jordan Bravo", "headline": "Founder", "connected_on": ""},
            {"slug": "casey-lane", "name": "Casey Lane", "headline": "Engineer", "connected_on": ""},
        ]})
        self.assertEqual(self.known, ["casey-lane"])
        self.assertEqual((result["connections"], result["added"]), (2, 1))
        rows = self.rows()
        self.assertTrue(rows[1].startswith("Jordan,Bravo,https://www.linkedin.com/in/jordan-bravo"))
        self.assertIn("casey@example.com", rows[2])

    def manifest(self):
        return json.loads(self.csv.with_name("connections.json").read_text())

    def test_capped_run_says_the_rest_keeps_syncing_and_the_next_run_goes_deeper(self):
        cards = [{"slug": f"person-{n}", "name": f"Person {n}", "headline": "", "connected_on": ""} for n in range(3)]
        first = self.scrape({"status": "ok", "owner_slug": "casey-owner", "total": 3, "loads": 300, "stopped": "limit", "connections": cards[:2]})
        self.assertEqual(self.flags, {"--stop-after-known": "25", "--max-loads": "300"})
        self.assertFalse(first["complete"])
        self.assertEqual(first["outcome"], "limit")
        self.assertEqual((self.manifest()["complete"], self.manifest()["loads"]), (False, 300))

        second = self.scrape({"status": "ok", "owner_slug": "casey-owner", "total": 3, "loads": 320, "stopped": "end", "connections": cards})
        self.assertEqual(self.flags, {"--stop-after-known": "0", "--max-loads": "600"})
        self.assertEqual((second["connections"], second["added"], second["complete"]), (3, 1, True))
        self.assertEqual(second["outcome"], "read")

        self.scrape({"status": "ok", "owner_slug": "casey-owner", "total": 3, "loads": 1, "stopped": "known", "connections": cards[:1]})
        self.assertEqual(self.flags, {"--stop-after-known": "25", "--max-loads": "300"})
        self.assertTrue(self.manifest()["complete"])

    def test_a_page_without_a_count_is_read_as_far_as_it_goes(self):
        # LinkedIn in another language: the count line was not recognized, the cards were.
        cards = [{"slug": f"person-{n}", "name": f"Person {n}", "headline": "", "connected_on": ""} for n in range(10)]
        result = self.scrape({"status": "ok", "owner_slug": "casey-owner", "total": None, "loads": 16, "stopped": "end",
                              "connections": cards})
        self.assertEqual((result["status"], result["outcome"], result["complete"], result["total"]),
                         ("completed", "read", True, None))

    def test_a_read_that_stalls_early_is_not_complete_and_says_why(self):
        # LinkedIn stopped sending cards after 10 of the 298 it says there are.
        cards = [{"slug": f"person-{n}", "name": f"Person {n}", "headline": "", "connected_on": ""} for n in range(10)]
        result = self.scrape({"status": "ok", "owner_slug": "casey-owner", "total": 298, "loads": 16, "stopped": "end",
                              "connections": cards}, export={"status": "ok", "export": "pending"})
        self.assertEqual(result["status"], "completed")
        self.assertFalse(result["complete"])
        self.assertEqual((result["outcome"], result["read"], result["total"]), ("export_requested", 10, 298))
        self.assertEqual((self.manifest()["complete"], self.manifest()["total"], self.manifest()["stopped"]),
                         (False, 298, "stalled"))
        self.scrape({"status": "ok", "owner_slug": "casey-owner", "total": 298, "loads": 45, "stopped": "end",
                     "connections": cards}, export={"status": "ok", "export": "pending"})
        self.assertEqual(self.flags["--stop-after-known"], "0")

    def test_a_stall_asks_linkedin_for_the_data_export(self):
        cards = [{"slug": f"person-{n}", "name": f"Person {n}", "headline": "", "connected_on": ""} for n in range(10)]
        result = self.scrape({"status": "ok", "owner_slug": "casey-owner", "total": 298, "loads": 16, "stopped": "end",
                              "connections": cards}, export={"status": "ok", "export": "requested"})
        self.assertEqual(self.exports, ["request"])
        self.assertEqual(result["outcome"], "export_requested")
        self.assertEqual(self.manifest()["export"], "requested")

    def test_a_crashed_read_keeps_what_it_read_and_asks_for_the_export(self):
        # The tab died 2,181 people into a list of 6,145.
        cards = [{"slug": f"person-{n}", "name": f"Person {n}", "headline": "", "connected_on": ""} for n in range(2181)]
        result = self.scrape({"status": "ok", "owner_slug": "casey-owner", "total": 6145, "loads": 225,
                              "stopped": "crashed", "connections": cards}, export={"status": "ok", "export": "requested"})
        self.assertEqual((result["status"], result["outcome"], result["complete"], result["connections"]),
                         ("completed", "export_requested", False, 2181))
        self.assertEqual(self.exports, ["request"])
        self.assertEqual(len(self.rows()), 2182)
        self.assertEqual((self.manifest()["stopped"], self.manifest()["loads"]), ("stalled", 225))

    def test_the_run_after_a_stall_imports_the_ready_export_instead_of_reading_again(self):
        self.csv.parent.mkdir(parents=True)
        self.csv.write_text(EXPORT, encoding="utf-8")
        self.csv.with_name("connections.json").write_text(json.dumps(
            {"complete": False, "stopped": "stalled", "total": 3, "loads": 16, "export": "requested"}))
        archive = self.csv.parent / "linkedin-export.zip"
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.writestr("Connections.csv", "Notes:\n\"When exporting your connection data...\"\n\n" + EXPORT
                            + "Riley,Echo,https://www.linkedin.com/in/riley-echo,,Example,Founder,01 Oct 2026\n")
        result = self.scrape({"status": "error", "message": "the list must not be read"},
                             export={"status": "ok", "export": "downloaded", "path": str(archive)})
        self.assertEqual(self.exports, ["fetch"])
        self.assertEqual((result["status"], result["outcome"], result["complete"], result["added"]),
                         ("completed", "export_imported", True, 1))
        self.assertIn("riley-echo", self.csv.read_text(encoding="utf-8"))
        self.assertEqual((self.manifest()["stopped"], self.manifest()["complete"]), ("export", True))

    def test_each_page_is_written_as_it_lands_and_a_dead_run_goes_on_from_where_it_got(self):
        # The browser read two pages of LinkedIn's API, then died before it could answer.
        people = [{"slug": f"person-{n}", "name": f"Person {n}", "headline": "", "connected_on": ""} for n in range(80)]
        pages = [{"read": 40, "total": 6145, "cards": people[:40], "offset": 40},
                 {"read": 80, "total": 6145, "cards": people[40:], "offset": 80}]
        result = self.scrape({"status": "error", "message": "page.evaluate: Target crashed"}, pages=pages)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(len(self.rows()), 81)
        self.assertEqual((self.manifest()["complete"], self.manifest()["offset"]), (False, 80))

        # The next run starts a page back from there and adds only the people it has not got.
        more = [{"slug": f"person-{n}", "name": f"Person {n}", "headline": "", "connected_on": ""} for n in range(40, 120)]
        result = self.scrape({"status": "ok", "owner_slug": "casey-owner", "total": 120, "loads": 3, "stopped": "end",
                              "offset": 120, "connections": more})
        self.assertEqual((self.start, self.flags["--stop-after-known"]), ("40", "0"))
        self.assertEqual((result["connections"], result["added"], result["complete"]), (120, 40, True))
        self.assertEqual(len(self.rows()), 121)

    def test_a_whole_list_read_before_stays_whole_when_a_top_up_dies(self):
        self.csv.parent.mkdir(parents=True)
        self.csv.write_text(EXPORT, encoding="utf-8")
        self.csv.with_name("connections.json").write_text(json.dumps({"complete": True, "offset": 1, "total": 1}))
        page = {"read": 1, "total": 2, "offset": 40, "cards": [
            {"slug": "jordan-bravo", "name": "Jordan Bravo", "headline": "", "connected_on": ""}]}
        self.scrape({"status": "error", "message": "killed"}, pages=[page])
        self.assertEqual(self.start, "0")
        self.assertIn("jordan-bravo", self.rows()[1])
        self.assertEqual(self.manifest(), {"complete": True, "offset": 1, "total": 1})

    def test_a_read_to_the_end_is_the_whole_list_and_records_how_far_it_got(self):
        # LinkedIn counts 298 but its list shows 294.
        cards = [{"slug": f"person-{n}", "name": f"Person {n}", "headline": "", "connected_on": ""} for n in range(294)]
        result = self.scrape({"status": "ok", "owner_slug": "casey-owner", "total": 298, "loads": 45, "stopped": "end",
                              "connections": cards})
        self.assertTrue(result["complete"])
        self.assertEqual((result["outcome"], result["connections"], result["total"]), ("partial", 294, 298))
        self.assertEqual((self.manifest()["connections"], self.manifest()["total"], self.manifest()["loads"]),
                         (294, 298, 45))

    def test_nothing_new_leaves_the_csv_alone_and_records_the_owner(self):
        self.csv.parent.mkdir(parents=True)
        self.csv.write_text(EXPORT, encoding="utf-8")
        before = self.csv.stat().st_mtime_ns
        result = self.scrape({"status": "ok", "owner_slug": "casey-owner", "total": 1, "loads": 1, "stopped": "known", "connections": [
            {"slug": "Casey-Lane", "name": "Casey Lane", "headline": "Engineer", "connected_on": ""},
        ]})
        self.assertEqual((result["added"], result["connections"]), (0, 1))
        self.assertEqual(self.csv.stat().st_mtime_ns, before)
        self.assertEqual(self.manifest()["owner_url"], "https://www.linkedin.com/in/casey-owner")

    def test_login_not_finished_waits_and_keeps_the_existing_export(self):
        self.csv.parent.mkdir(parents=True)
        self.csv.write_text(EXPORT, encoding="utf-8")
        result = self.scrape({"status": "needs_user_action", "message": "Log in to LinkedIn in the Chrome window Powerpacks opened."})
        self.assertEqual(result["status"], "needs_user_action")
        self.assertEqual(self.csv.read_text(encoding="utf-8"), EXPORT)

    def test_a_line_break_inside_a_quoted_position_survives_a_top_up(self):
        self.csv.parent.mkdir(parents=True)
        self.csv.write_text(
            'Notes:\n"When exporting your connection data, you may notice that some of the email addresses are missing."\n\n'
            "First Name,Last Name,URL,Email Address,Company,Position,Connected On\n"
            'Old,Friend,https://www.linkedin.com/in/old,,Bar,"Head of Growth\nAdvisor",01 Jan 2023\n'
            'Sep,Char,https://www.linkedin.com/in/sep,,Baz,"Engineer\u2028Builder",05 May 2022\n', encoding="utf-8")
        self.scrape({"status": "ok", "total": 3, "stopped": "known", "loads": 1, "owner_slug": "",
                     "connections": [{"name": "New Person", "slug": "new", "headline": "CTO", "connected_on": "24 Nov 2026"}]})
        rows = read_export(self.csv)
        self.assertEqual([row["Position"] for row in rows], ["CTO", "Head of Growth\nAdvisor", "Engineer\u2028Builder"])

    def test_browser_error_fails_without_writing(self):
        result = self.scrape({"status": "error", "message": "chrome is not installed"})
        self.assertEqual(result, {"status": "failed", "message": "chrome is not installed"})
        self.assertFalse(self.csv.exists())

    def test_no_login_passes_flag_and_stops_immediately_when_export_fetch_is_signed_out(self):
        commands = []

        def browser(command, *, timeout, env, on_progress=None):
            commands.append((command, timeout))
            return CommandResult(ok=True, stdout=json.dumps({
                "status": "needs_user_action", "signed_out": True,
                "message": "LinkedIn is signed out. Sign in on Accounts.",
            }))

        self.csv.parent.mkdir(parents=True)
        self.csv.write_text(EXPORT, encoding="utf-8")
        self.csv.with_name("connections.json").write_text(json.dumps({"complete": False, "stopped": "stalled"}))
        with patch(f"{MODULE}.run_streaming_command", side_effect=browser):
            result = LinkedInConnections(
                csv_path=self.csv, profile_dir=self.csv.parent / "profile", allow_login=False
            ).run()
        self.assertEqual(result["status"], "needs_user_action")
        self.assertEqual(len(commands), 1)
        cmd, timeout = commands[0]
        self.assertEqual(cmd[cmd.index("--no-login") + 1], "1")
        self.assertLess(timeout, 900)


class PictureCdn(BaseHTTPRequestHandler):
    """LinkedIn's picture CDN as it answers: 403 to urllib's default User-Agent."""

    def do_GET(self):
        refused = self.headers.get("User-Agent", "").startswith("Python-urllib")
        self.send_response(403 if refused else 200)
        self.end_headers()
        if not refused:
            self.wfile.write(b"jpeg")

    def log_message(self, *args):
        pass


class SavePicturesTests(unittest.TestCase):
    def test_pictures_are_saved_from_a_cdn_that_refuses_pythons_user_agent(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), PictureCdn)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        url = f"http://127.0.0.1:{server.server_port}/ann.jpg"
        self.assertEqual(save_pictures([{"slug": "ann-a", "picture": url}], folder), 1)
        self.assertEqual((folder / "ann-a.jpg").read_bytes(), b"jpeg")


if __name__ == "__main__":
    unittest.main()
