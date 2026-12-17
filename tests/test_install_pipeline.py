"""Stage doubles prove the installer's order, deferral and resume boundaries over deep-context v2.

Changelog:
- 2026-10-07: the stages come from deep_context_v2/run.py; the spend approval, the Modal dispatch
  recovery and their tests are gone. Nothing asks; an unchanged people.csv reuses its index.
- 2026-10-07: v2 stages (load, collect, synthesize, dedupe, worth, enrich, realize); the v1 seed,
  readiness, profile-prefetch, workflow-state and wacli tests are gone with those stages.
"""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import duckdb

from packs.ingestion.primitives.deep_context_v2.collect.collect import Collect
from packs.ingestion.primitives.deep_context_v2.db import queries, store
from packs.ingestion.primitives.deep_context_v2.node import Manifest
from packs.ingestion.primitives.deep_context_v2.run import _stage
from packs.ingestion.primitives.deep_context_v2.dedupe.dedupe import Dedupe
from packs.ingestion.primitives.deep_context_v2.enrich.enrich import Enrich
from packs.ingestion.primitives.deep_context_v2.import_load.load import ImportLoad
from packs.ingestion.primitives.deep_context_v2.synthesize.synthesize import Synthesize
from packs.ingestion.primitives.deep_context_v2.worth.worth import Worth
from packs.indexing.lib.people import index_fingerprint, interaction_rows
from packs.powerset.primitives.install import pipeline
from packs.powerset.primitives.install.pipeline import ProcessingOnboarding, write_interactions
from packs.powerset.primitives.install.status import InstallStatus
from packs.powerset.primitives.install.steps import InstallStep

PAID = ("synthesize", "dedupe", "worth", "enrich")


class InstallPipelineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.reset_pipeline(Path(self.temp.name))
        stages = (
            (ImportLoad, "run", "load"),
            (Collect, "run", "collect"),
            (Synthesize, "estimate", "synthesize-estimate"),
            (Synthesize, "run", "synthesize"),
            (Dedupe, "estimate", "dedupe-estimate"),
            (Dedupe, "run", "dedupe"),
            (Worth, "estimate", "worth-estimate"),
            (Worth, "run", "worth"),
            (Enrich, "estimate", "enrich-estimate"),
            (Enrich, "run", "enrich"),
        )
        for primitive, method, name in stages:
            def operation(node, *args, name=name, method=method, **kwargs):
                payload = self.native(name, node=node, **kwargs)
                if method == "run":
                    return SimpleNamespace(status=payload["status"], counts={}, error=None)
                return payload
            mocked = patch.object(primitive, method, autospec=True, side_effect=operation)
            mocked.start()
            self.addCleanup(mocked.stop)
        functions = {
            "open_store": self.open_store,
            "archive_v1": lambda data_root: self.native("archive-v1"),
            "build_owner": lambda data_root, url, emails: self.native("owner", url=url, emails=emails),
            "realize": self.realize,
            "validate_search_index": lambda *args, **kwargs: self.native("search-validate"),
            "write_interactions": lambda duckdb_path, people: self.native("index-interactions"),
        }
        for name, operation in functions.items():
            mocked = patch.object(pipeline, name, side_effect=operation)
            mocked.start()
            self.addCleanup(mocked.stop)
        self.patch = patch.object(pipeline.subprocess, "run", side_effect=self.external)
        self.subprocess = self.patch.start()
        self.addCleanup(self.patch.stop)

    def reset_pipeline(self, root):
        self.root = root.resolve()
        self.status = InstallStatus(self.root)
        self.retry = "bin/onboard --source gmail --gmail-email casey@example.com --sync-after 2025-01-01"
        self.status.write('step.waiting', step=InstallStep.DEEP_CONTEXT, pid=os.getpid(), retry_command=self.retry)
        # This import run reads messages from the Gmail import on disk.
        gmail = self.root / ".powerpacks/network-import/import/gmail/people.csv"
        gmail.parent.mkdir(parents=True, exist_ok=True)
        gmail.write_text("id,primary_email\ncandidate:email:casey@example.com,casey@example.com\n", encoding="utf-8")
        owner = self.root / ".powerpacks/deep-context/owner.json"
        owner.parent.mkdir(parents=True)
        owner.write_text("{}")
        self.people = self.root / ".powerpacks/network-import/merged/people.csv"
        self.index = self.root / ".powerpacks/search-index"
        self.csv = "id,full_name\nsynthetic-jordan,Jordan Bravo\n"
        self.pending = {name: False for name in PAID}  # which paid stages have work this run
        self.cost = {name: 0.1 for name in PAID}
        self.validation_status = "ok"
        self.calls = []
        self.paid_commands = []
        self.failing_command = ""
        self.exiting_command = ""
        self.fail_at = 0
        self.failure_after = ""
        # (phase, done, total) a stage reports while it runs, and the page line after each.
        self.progress = []
        self.lines = []

    def open_store(self, path):
        """A real, empty v2 store with an owner row: the stage classes read it when they are built."""
        conn = store.open_store(path)
        queries.upsert_owner(conn, json.dumps({"name": "Casey Owner", "emails": ["casey@example.com"]}), "synthetic", store.now_iso())
        conn.commit()
        return conn

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def native(self, command, *, node=None, **kwargs):
        self.calls.append((command, {"node": node, **kwargs}))
        payload = {"status": "completed"}
        if command == self.failing_command or len(self.calls) == self.fail_at:
            raise RuntimeError("[synthetic] source read failed")
        if command == self.exiting_command:
            raise SystemExit("PARALLEL_API_KEY not set")
        if command.endswith("-estimate"):
            stage = command[: -len("-estimate")]
            payload = {"estimated_cost_usd": self.cost[stage] if self.pending[stage] else 0.0, "pending": int(self.pending[stage])}
        elif command in PAID:
            if self.pending[command]:
                self.paid_commands.append(command)
            self.pending[command] = False
            for phase, done, total in self.progress:
                node.progress(phase, done, total)
                self.lines.append(self.status.read()["message"])
        elif command == "realize":
            self.write(self.people, self.csv)
            self.write(self.index / "people.csv", self.csv)
        elif command == "import-linkedin":
            self.write(self.root / ".powerpacks/network-import/import/linkedin/people.csv", self.csv)
        elif command == "index":
            self.paid_commands.append("index")
            self.write(self.index / "local-search.duckdb", "synthetic index")
            self.write(self.index / "manifest.json", '{"status":"ok"}')
            # The download writes the indexed file's fingerprint beside the index (linkedin_modal_pipeline).
            argv = kwargs["argv"]
            people = Path(argv[argv.index("--people-csv") + 1])
            self.write(self.index / "people.sha256", index_fingerprint(people))
        elif command == "search-validate":
            payload = {"status": self.validation_status, "total_people": 1,
                       "summary": "Search index ready: 1 people searchable."}
        if command == self.failure_after:
            raise RuntimeError("[synthetic] failed after saving native outputs")
        return payload

    def external(self, argv, **kwargs):
        if argv[0] == "open":
            return subprocess.CompletedProcess(argv, 0)
        self.assertIn("packs/indexing/modal/linkedin_modal_pipeline.py", argv)
        self.assertEqual(kwargs["cwd"], self.root)
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        name = "import-linkedin" if "import-linkedin" in argv else "index"
        payload = self.native(name, argv=argv)
        return subprocess.CompletedProcess(argv, 0, json.dumps(payload))

    def realize(self, data_root):
        self.native("realize")
        return self.people

    def run_pipeline(self):
        return ProcessingOnboarding(self.root).run()

    def did(self, stage):
        return any(name == stage for name, _ in self.calls)

    def indexed(self):
        return self.did("index")

    def all_pending(self):
        for name in PAID:
            self.pending[name] = True

    def test_new_linkedin_connections_import_before_load_once(self):
        connections = self.root / ".powerpacks/network-import/discover/linkedin/Connections.csv"
        self.write(connections, "First Name,Last Name,URL\nJordan,Bravo,https://www.linkedin.com/in/jordan-bravo\n")
        self.run_pipeline()
        names = [name for name, _ in self.calls]
        self.assertEqual(names.count("import-linkedin"), 1)
        self.assertLess(names.index("import-linkedin"), names.index("load"))
        self.run_pipeline()
        self.assertEqual([name for name, _ in self.calls].count("import-linkedin"), 1)

    def test_no_linkedin_connections_never_imports_linkedin(self):
        self.run_pipeline()
        self.assertFalse(self.did("import-linkedin"))

    def test_v1_state_is_archived_before_the_store_opens(self):
        self.run_pipeline()
        names = [name for name, _ in self.calls]
        self.assertLess(names.index("archive-v1"), names.index("load"))

    def test_direct_runner_stops_on_native_payload_failures(self):
        for native_state in ("failed", "fail", "missing", "not_ready"):
            with self.subTest(native_state=native_state):
                flow = ProcessingOnboarding(self.root)
                payload = {"status": native_state, "reason": "Synthetic native stop"}
                with self.assertRaises(pipeline._Stopped):
                    flow._run("synthetic-stage", lambda: payload, "discover.reading")
                result = self.status.read()
                self.assertEqual(result["status"], "failed")
                self.assertEqual(result["installer_pid"], 0)
                self.assertEqual(result["action"]["details"], payload)
                self.assertNotIn("ready", result["steps"])

    def test_direct_runner_captures_native_output_in_installation_log(self):
        def operation():
            print("Synthetic native output")
            print("Synthetic native progress", file=sys.stderr)
            return {"status": "completed"}

        result = ProcessingOnboarding(self.root)._run("synthetic-stage", operation, "discover.reading")
        self.assertEqual(result["status"], "completed")
        log = self.status.log_path.read_text()
        self.assertIn("[install] synthetic-stage", log)
        self.assertIn("Synthetic native output", log)
        self.assertIn("Synthetic native progress", log)

    def test_a_failed_stage_is_recorded_with_its_manifest_error(self):
        with patch.object(Collect, "run",
                          return_value=SimpleNamespace(status="failed", counts={"bundles": 0}, error="chat.db unreadable")):
            result = self.run_pipeline()
        self.assertEqual((result["step"], result["status"]), ("deep_context", "failed"))
        self.assertEqual(result["action"]["details"]["error"], "chat.db unreadable")
        self.assertFalse(self.did("synthesize-estimate"))

    def test_a_full_run_asks_nothing_at_any_estimate_and_only_validator_marks_ready(self):
        self.all_pending()
        for name in PAID:
            self.cost[name] = 10_000
        result = self.run_pipeline()
        for stage in ("load", "collect", *PAID, "realize"):
            self.assertTrue(self.did(stage), stage)
        self.assertTrue(self.indexed())
        self.assertEqual((result["step"], result["status"]), ("ready", "completed"))
        self.assertNotIn("review", result["plan"])
        self.assertEqual(result["retry_command"], self.retry)
        self.assertEqual(self.calls[-1][0], "search-validate")
        self.assertEqual(result["action"]["kind"], "details")  # no review offer: the page counts them live

    def test_long_stages_put_their_counts_on_the_page_as_calls_come_back(self):
        self.all_pending()
        self.progress = [("facts", 1, 3), ("facts", 2, 3), ("facts", 3, 3), ("research", 2, 5), ("judge", 4, 4),
                         ("unknown", 1, 1)]
        self.run_pipeline()
        # Each paid stage reports; synthesize's second count comes within the write interval and is
        # not written, the last count of a phase always is, and enrich's phases have their own lines.
        self.assertEqual(self.lines[:6], [
            "Learning about your contacts: 1 of 3", "Learning about your contacts: 1 of 3",
            "Learning about your contacts: 3 of 3", "Learning about your contacts: 3 of 3",
            "Learning about your contacts: 3 of 3", "Learning about your contacts: 3 of 3"])
        self.assertEqual(self.lines[-3:], [
            "Enriching your contacts: 2 of 5 researched",
            "Enriching your contacts: 4 of 4 LinkedIn matches checked",
            "Enriching your contacts: 4 of 4 LinkedIn matches checked"])
        self.assertEqual(self.status.read()["status"], "completed")

    def test_zero_total_progress_keeps_the_stage_line(self):
        flow = ProcessingOnboarding(self.root)
        with patch.object(flow, "_write") as writes:
            for stage, phases in (("synthesize", ("facts",)), ("worth", ("families", "labels")),
                                  ("enrich", ("research", "judge"))):
                counter = flow._counter(stage)
                for phase in phases:
                    counter(phase, 0, 0)
            writes.assert_not_called()

    def test_phase_counter_uses_its_own_rate_and_keeps_throttling_and_final_write(self):
        flow = ProcessingOnboarding(self.root)
        counter = flow._counter("enrich")
        with patch.object(pipeline.time, "monotonic", side_effect=[100, 104, 105, 105, 200, 204]):
            counter("research", 0, 10)
            first = self.status.read()
            self.assertNotIn("left_seconds", first["action"]["details"])
            counter("research", 2, 10)
            record = self.status.read()
            self.assertEqual(record["message"], "Enriching your contacts: 2 of 10 researched")
            self.assertEqual(record["action"]["details"],
                             {"done": 2, "total": 10, "left_seconds": 16})
            counter("research", 3, 10)
            self.assertEqual(self.status.read()["message"], record["message"])
            counter("research", 10, 10)
            self.assertEqual(self.status.read()["action"]["details"]["left_seconds"], 0)
            counter("judge", 0, 10)
            self.assertNotIn("left_seconds", self.status.read()["action"]["details"])
            counter("judge", 2, 10)
            record = self.status.read()
            self.assertEqual(record["event"], "enrich.enrich.judge")
            self.assertEqual(record["action"]["details"]["left_seconds"], 16)
        print(record["message"], record["action"]["details"])

    def test_worth_estimate_and_labels_both_publish_counts(self):
        flow = ProcessingOnboarding(self.root)
        node = Worth(self.open_store(self.root / "test.sqlite"), self.root, limit=10)
        self.addCleanup(node.conn.close)
        with patch.object(node, "estimate", side_effect=lambda: node.progress("families", 2, 2) or {}), \
                patch.object(node, "run", side_effect=lambda: (
                    node.progress("labels", 3, 3) or
                    Manifest("worth", "completed", "", "", {}, None))):
            with patch.object(flow, "_write", wraps=flow._write) as writes:
                flow._stage("worth", node)
        events = [call.args[0] for call in writes.call_args_list]
        self.assertIn("discover.worth.families", events)
        self.assertIn("discover.worth.labels", events)
        self.assertEqual(self.status.read()["message"], "Grouping each person's contacts: 3 of 3")

    def test_cli_stage_line_starts_with_prose_and_preserves_counts_and_failure(self):
        output = io.StringIO()
        manifest = Manifest("worth", "completed", "", "", {"families": 2}, None)
        node = SimpleNamespace(run=lambda: manifest)
        with redirect_stdout(output):
            _stage("worth", node)
        self.assertEqual(output.getvalue(), "Grouping each person's contacts — worth: completed families=2\n")
        print(output.getvalue().strip())
        node.run = lambda: Manifest("worth", "failed", "", "", {}, "synthetic failure")
        with redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            _stage("worth", node)

    def test_new_message_counts_alone_are_written_locally_without_a_rebuild(self):
        self.csv = "id,full_name,interaction_counts,last_interaction\nsynthetic-jordan,Jordan Bravo,{},\n"
        self.run_pipeline()
        self.calls.clear()
        self.csv = ('id,full_name,interaction_counts,last_interaction\n'
                    'synthetic-jordan,Jordan Bravo,"{""gmail"": 3}",2026-11-06T12:00:00+00:00\n')
        self.run_pipeline()
        self.assertFalse(self.indexed())
        self.assertTrue(self.did("index-interactions"))
        self.calls.clear()
        self.csv = ('id,full_name,interaction_counts,last_interaction\n'
                    'synthetic-jordan,Jordan B. Bravo,"{""gmail"": 3}",2026-11-06T12:00:00+00:00\n')
        self.run_pipeline()
        self.assertTrue(self.indexed())
        self.assertFalse(self.did("index-interactions"))

    def test_write_interactions_sets_the_profile_counts(self):
        people = self.root / "people.csv"
        people.write_text('id,full_name,interaction_counts,last_interaction\n'
                          'synthetic-jordan,Jordan Bravo,"{""imessage"": 2, ""gmail"": 3}",2026-11-06T12:00:00+00:00\n')
        [(person_id, *_)] = interaction_rows(people)
        index = self.root / "local-search.duckdb"
        with closing(duckdb.connect(str(index))) as conn:
            conn.execute("CREATE TABLE local_person_profiles (id VARCHAR, interaction_counts JSON, "
                         "total_interactions BIGINT, last_interaction VARCHAR)")
            conn.execute("INSERT INTO local_person_profiles VALUES (?, '{}', 0, '')", [person_id])
        # The module's own function: setUp patches pipeline.write_interactions for the runs.
        self.assertEqual(write_interactions(index, people), {"status": "completed", "people": 1, "updated": 1})
        with closing(duckdb.connect(str(index), read_only=True)) as conn:
            row = conn.execute("SELECT interaction_counts::VARCHAR, total_interactions, last_interaction "
                               "FROM local_person_profiles").fetchone()
        self.assertEqual(row, ('{"gmail": 3, "imessage": 2}', 5, "2026-11-06T12:00:00+00:00"))

    def test_completed_index_resumes_without_rebuild_and_revalidates(self):
        self.run_pipeline()
        self.calls.clear()
        result = self.run_pipeline()
        self.assertFalse(self.indexed())
        self.assertEqual(result["status"], "completed")
        self.assertEqual(self.calls[-1][0], "search-validate")
        self.calls.clear()
        self.assertEqual(self.run_pipeline()["status"], "completed")
        self.assertFalse(self.indexed())

    def test_roster_change_prevents_old_index_reuse(self):
        self.run_pipeline()
        self.csv = "id,full_name\nsynthetic-casey,Casey Example\n"
        self.calls.clear()
        result = self.run_pipeline()
        self.assertEqual((result["step"], result["status"]), ("ready", "completed"))
        self.assertTrue(self.indexed())  # rebuilt for the new roster, not reused

    def test_native_failure_is_logged_and_stops_before_paid_work(self):
        self.failing_command = "collect"
        result = self.run_pipeline()
        self.assertEqual(result["status"], "failed")
        self.assertIn("source read failed", self.status.log_path.read_text())
        self.assertFalse(self.did("synthesize"))
        self.assertFalse(self.indexed())

    def test_a_step_that_exits_is_a_recorded_failure_with_its_reason(self):
        self.exiting_command = "collect"
        result = self.run_pipeline()
        self.assertEqual(result["status"], "failed")
        self.assertIn("PARALLEL_API_KEY not set", result["action"]["details"]["error"])
        self.assertFalse(self.indexed())

    def test_ready_keeps_the_search_check_for_the_agent(self):
        result = self.run_pipeline()
        self.assertEqual(result["event"], "search.ready")
        self.assertEqual(result["action"]["details"]["validation"]["status"], "ok")
        self.assertEqual(result["action"]["details"]["left_to_fix"], [])

    def test_research_that_cannot_run_is_skipped_and_the_index_still_builds(self):
        self.pending["enrich"] = True
        self.exiting_command = "enrich"
        result = self.run_pipeline()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["steps"]["enrich"]["status"], "skipped")
        self.assertIn("PARALLEL_API_KEY not set", result["action"]["details"]["left_to_fix"][0]["error"])
        self.assertIn("Research and LinkedIn matching didn't finish", result["note"])
        self.assertTrue(self.indexed())

    def test_enrichment_that_fails_still_builds_the_index_and_says_what_to_fix(self):
        self.pending["enrich"] = True
        self.failing_command = "enrich"
        result = self.run_pipeline()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["steps"]["enrich"]["status"], "skipped")
        self.assertTrue(self.indexed())
        self.assertIn("source read failed", result["action"]["details"]["left_to_fix"][0]["error"])

    def test_each_stage_failure_resumes_without_repeating_completed_paid_work(self):
        self.all_pending()
        self.assertEqual(self.run_pipeline()["status"], "completed")
        baseline = self.calls.copy()
        matrix_root = self.root
        for position, command in enumerate(baseline, 1):
            with self.subTest(command=command, position=position):
                self.reset_pipeline(matrix_root / str(position))
                self.all_pending()
                self.fail_at = position
                result = self.run_pipeline()
                if command[0] in ("enrich", "enrich-estimate"):
                    # Search is built without a deferred step; it is skipped, not failed.
                    self.assertEqual((result["step"], result["status"]), ("ready", "completed"))
                    self.assertEqual(result["steps"]["enrich"]["status"], "skipped")
                    self.fail_at = 0
                    continue
                self.assertEqual(result["status"], "failed")
                self.assertEqual(len(self.calls), position)
                self.assertNotIn("ready", result["steps"])
                self.assertEqual(result["installer_pid"], 0)
                self.assertEqual(result["retry_command"], self.retry)
                indexed = (self.index / "manifest.json").is_file()
                self.fail_at = 0
                self.calls.clear()
                result = self.run_pipeline()
                self.assertEqual((result["step"], result["status"]), ("ready", "completed"))
                self.assertEqual(self.indexed(), not indexed)
                self.assertCountEqual(self.paid_commands, [*PAID, "index"])
                self.calls.clear()
                self.assertEqual(self.run_pipeline()["status"], "completed")
                self.assertFalse(self.indexed())
                self.assertEqual(len(self.paid_commands), 5)

    def test_missing_owner_is_built_from_the_linkedin_session_and_gmail_address(self):
        (self.root / ".powerpacks/deep-context/owner.json").unlink()
        self.write(self.root / ".powerpacks/network-import/discover/linkedin/connections.json",
                   json.dumps({"complete": True, "owner_url": "https://www.linkedin.com/in/casey-owner"}))
        self.run_pipeline()
        owner = next(options for name, options in self.calls if name == "owner")
        self.assertEqual((owner["url"], owner["emails"]),
                         ("https://www.linkedin.com/in/casey-owner", ["casey@example.com"]))
        self.assertTrue(self.did("collect"))

    def test_a_saved_profile_link_stands_in_for_the_linkedin_session(self):
        # The Connect screen's link, looked up here once setup's credentials are in.
        (self.root / ".powerpacks/deep-context/owner.json").unlink()
        self.retry += " --linkedin-url https://www.linkedin.com/in/casey-owner"
        self.status.write('step.waiting', step=InstallStep.DEEP_CONTEXT, pid=os.getpid(), retry_command=self.retry)
        self.run_pipeline()
        owner = next(options for name, options in self.calls if name == "owner")
        self.assertEqual(owner["url"], "https://www.linkedin.com/in/casey-owner")
        self.assertTrue(self.did("collect"))

    def test_missing_owner_without_a_linkedin_session_hands_off(self):
        (self.root / ".powerpacks/deep-context/owner.json").unlink()
        result = self.run_pipeline()
        self.assertEqual(result["action"]["kind"], "owner")
        self.assertEqual(result["status"], "waiting")
        self.assertFalse(self.did("owner"))
        self.assertFalse(self.did("load"))

    def test_a_failed_index_build_stops_and_the_rerun_builds_again(self):
        with patch.object(pipeline.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "")) as modal:
            result = self.run_pipeline()
        self.assertEqual((result["step"], result["status"]), ("index", "failed"))
        self.assertEqual(result["action"]["details"]["returncode"], 1)
        self.assertEqual(modal.call_count, 1)
        self.assertFalse(self.did("search-validate"))
        self.calls.clear()
        self.assertEqual(self.run_pipeline()["status"], "completed")
        self.assertCountEqual(self.paid_commands, ["index"])

    def test_the_index_builds_from_the_file_realize_hands_back(self):
        # The index builds from exactly the file returned by realize.
        result = self.run_pipeline()
        self.assertEqual((result["step"], result["status"]), ("ready", "completed"))
        indexed = self.people
        commands = [" ".join(map(str, call.args[0])) for call in self.subprocess.call_args_list]
        self.assertTrue(any("index-people" in command and str(indexed) in command for command in commands), commands)

    def test_a_failed_rebuild_over_an_old_index_is_tried_again(self):
        # An index exists; the people file changes; Modal fails. The next run must build again, not
        # take the index on disk for the new file (the fingerprint is written only after a build).
        self.assertEqual(self.run_pipeline()["status"], "completed")
        self.csv = "id,full_name\nsynthetic-jordan,Jordan Bravo\nsynthetic-sam,Sam Li\n"
        with patch.object(pipeline.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "")):
            self.assertEqual(self.run_pipeline()["status"], "failed")
        self.calls.clear()
        self.paid_commands.clear()
        self.assertEqual(self.run_pipeline()["status"], "completed")
        self.assertEqual(self.paid_commands, ["index"])

    def test_a_missing_duckdb_rebuilds_even_with_a_manifest(self):
        self.assertEqual(self.run_pipeline()["status"], "completed")
        (self.index / "local-search.duckdb").unlink()
        self.calls.clear()
        self.paid_commands.clear()
        self.assertEqual(self.run_pipeline()["status"], "completed")
        self.assertEqual(self.paid_commands, ["index"])

    def test_paid_outputs_completed_before_command_failure_are_reused_on_resume(self):
        matrix_root = self.root
        for stage in (*PAID, "index"):
            with self.subTest(stage=stage):
                self.reset_pipeline(matrix_root / stage)
                self.all_pending()
                self.failure_after = stage
                result = self.run_pipeline()
                if stage == "enrich":
                    # Enrichment failing is deferred: search is still built.
                    self.assertEqual((result["status"], self.indexed()), ("completed", True))
                    self.failure_after = ""
                    continue
                self.assertEqual(result["status"], "failed")
                self.assertIn(stage, self.paid_commands)
                self.failure_after = ""
                self.calls.clear()
                result = self.run_pipeline()
                self.assertEqual((result["step"], result["status"]), ("ready", "completed"))
                self.assertEqual(self.indexed(), stage != "index")
                self.assertCountEqual(self.paid_commands, [*PAID, "index"])

    def test_validator_failure_never_claims_ready(self):
        self.validation_status = "fail"
        result = self.run_pipeline()
        self.assertEqual((result["step"], result["status"]), ("validate", "failed"))
        self.assertNotIn("ready", result["steps"])
        self.assertFalse((self.index / "people.sha256").exists())
        # Next run with the same people.csv must rebuild on Modal instead of reusing the failed index.
        self.validation_status = "ok"
        self.calls.clear()
        self.paid_commands.clear()
        result = self.run_pipeline()
        self.assertEqual((result["step"], result["status"]), ("ready", "completed"))
        self.assertTrue(self.indexed())
        self.assertFalse(self.did("index-interactions"))

    def test_reused_index_failing_validation_self_heals_in_same_run(self):
        self.assertEqual(self.run_pipeline()["status"], "completed")
        self.calls.clear()
        self.paid_commands.clear()
        statuses = iter(["fail", "ok"])

        def validate_side_effect(*_args, **_kwargs):
            status = next(statuses)
            return {"status": status, "total_people": 1, "summary": f"status={status}"}

        with patch.object(pipeline, "validate_search_index", side_effect=validate_side_effect):
            result = self.run_pipeline()
        self.assertEqual((result["step"], result["status"]), ("ready", "completed"))
        self.assertTrue(self.did("index-interactions"))
        self.assertTrue(self.indexed())
        self.assertEqual(self.paid_commands, ["index"])

    def test_corrupt_duckdb_during_write_interactions_self_heals_in_same_run(self):
        self.assertEqual(self.run_pipeline()["status"], "completed")
        self.calls.clear()
        self.paid_commands.clear()
        with patch.object(pipeline, "write_interactions", side_effect=duckdb.IOException("corrupt db")):
            result = self.run_pipeline()
        self.assertEqual((result["step"], result["status"]), ("ready", "completed"))
        self.assertTrue(self.indexed())
        self.assertEqual(self.paid_commands, ["index"])

    def test_local_validation_preserves_verified_hosted_network_count(self):
        self.status.write('step.waiting', step=InstallStep.DEEP_CONTEXT, pid=0, retry_command=self.retry, network_name="Personal Network", person_count=328)
        result = self.run_pipeline()
        self.assertEqual(result["person_count"], 328)
        self.assertIn("1 people searchable", result["message"])


if __name__ == "__main__":
    unittest.main()
