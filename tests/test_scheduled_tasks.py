"""Multi-task scheduler tests: cadence math, persistence, chaining, collision avoidance, artifacts, and API."""
from __future__ import annotations

import fcntl
import io
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import urlencode, urlparse

from packs.ingestion.primitives.refresh import api, daily, scheduler
from packs.shared.web import artifacts as web_artifacts


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone()


class CadenceMathTests(unittest.TestCase):
    def _task(self, **overrides):
        defaults = {
            "id": "t-1",
            "kind": "mine_inbox",
            "name": "LP scan",
            "enabled": True,
            "frequency": "weekly",
            "interval_hours": 6,
            "time": "09:00",
            "weekdays": (0,),
            "day": 1,
            "run_after_refresh": False,
            "enabled_at": "2026-11-01T00:00:00",
        }
        defaults.update(overrides)
        return scheduler.ScheduledTask(**defaults)

    def test_disabled_task_is_never_due(self):
        task = self._task(enabled=False)
        self.assertFalse(scheduler.due(at("2026-11-09T10:00:00"), task, None))
        self.assertIsNone(scheduler.next_run_at(at("2026-11-09T10:00:00"), task, None))

    def test_interval_cadence_and_spacing(self):
        task = self._task(frequency="interval", interval_hours=6, enabled_at="2026-11-03T06:00:00")
        self.assertFalse(scheduler.due(at("2026-11-03T11:59:00"), task, None))
        self.assertEqual(
            scheduler.next_run_at(at("2026-11-03T10:00:00"), task, None),
            at("2026-11-03T12:00:00"),
        )
        self.assertTrue(scheduler.due(at("2026-11-03T12:00:00"), task, None))
        # After a run starts at 12:00, not due again until 18:00.
        self.assertFalse(scheduler.due(at("2026-11-03T17:59:00"), task, at("2026-11-03T12:00:00")))
        self.assertTrue(scheduler.due(at("2026-11-03T18:00:00"), task, at("2026-11-03T12:00:00")))
        self.assertEqual(scheduler.schedule_summary(task), "Every 6 hours")
        self.assertEqual(scheduler.schedule_summary(self._task(frequency="interval", interval_hours=1)), "Every hour")

    def test_daily_and_catchup_window(self):
        task = self._task(frequency="daily", time="06:00", enabled_at="2026-11-01T00:00:00")
        last = at("2026-11-02T06:00:00")
        # Missed Nov 3 06:00; still far from Nov 4 06:00 -> catches up.
        self.assertTrue(scheduler.due(at("2026-11-03T23:00:00"), task, last))
        # Within 6h of Nov 4 06:00 -> waits for upcoming slot.
        self.assertFalse(scheduler.due(at("2026-11-04T01:00:00"), task, last))
        self.assertEqual(
            scheduler.next_run_at(at("2026-11-04T01:00:00"), task, last),
            at("2026-11-04T06:00:00"),
        )
        self.assertEqual(scheduler.schedule_summary(task), "Daily at 6:00 AM")

    def test_weekdays_skips_saturday_and_sunday(self):
        # 2026-11-06 is Friday, Nov 7 is Saturday, Nov 8 is Sunday, Nov 9 is Monday.
        task = self._task(frequency="weekdays", time="08:00", enabled_at="2026-11-01T00:00:00")
        last = at("2026-11-06T08:01:00")
        self.assertFalse(scheduler.due(at("2026-11-07T09:00:00"), task, last))
        self.assertFalse(scheduler.due(at("2026-11-08T09:00:00"), task, last))
        self.assertEqual(
            scheduler.next_run_at(at("2026-11-07T09:00:00"), task, last),
            at("2026-11-09T08:00:00"),
        )
        self.assertTrue(scheduler.due(at("2026-11-09T08:00:00"), task, last))
        self.assertEqual(scheduler.schedule_summary(task), "Weekdays at 8:00 AM")

    def test_weekly_multiday_schedule(self):
        # Mon=0, Thu=3; 2026-11-02 is Mon, 2026-11-05 is Thu, 2026-11-09 is Mon.
        task = self._task(
            frequency="weekly",
            weekdays=(0, 3),
            time="09:00",
            run_after_refresh=True,
            enabled_at="2026-11-01T00:00:00",
        )
        self.assertEqual(scheduler.schedule_summary(task), "Mon, Thu at 9:00 AM + after refresh")
        mon_run = at("2026-11-02T09:01:00")
        self.assertFalse(scheduler.due(at("2026-11-04T12:00:00"), task, mon_run))
        self.assertEqual(
            scheduler.next_run_at(at("2026-11-04T12:00:00"), task, mon_run),
            at("2026-11-05T09:00:00"),
        )
        self.assertTrue(scheduler.due(at("2026-11-05T09:00:00"), task, mon_run))
        thu_run = at("2026-11-05T09:02:00")
        self.assertEqual(
            scheduler.next_run_at(at("2026-11-05T10:00:00"), task, thu_run),
            at("2026-11-09T09:00:00"),
        )

    def test_monthly_short_month_clamping(self):
        task = self._task(frequency="monthly", day=31, time="09:30", enabled_at="2027-01-01T00:00:00")
        self.assertEqual(scheduler.schedule_summary(task), "Monthly on the 31st at 9:30 AM")
        self.assertEqual(
            scheduler.next_run_at(at("2027-02-10T10:00:00"), task, at("2027-01-31T09:31:00")),
            at("2027-02-28T09:30:00"),
        )
        self.assertTrue(scheduler.due(at("2027-02-28T09:30:00"), task, at("2027-01-31T09:31:00")))


class StoreAndLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()

    def test_wal_mode_and_task_crud(self):
        created = scheduler.create_task(
            self.root,
            {
                "kind": "mine_inbox",
                "name": "LP Weekly Scan",
                "frequency": "weekly",
                "weekdays": [0, 3],
                "time": "10:00",
                "run_after_refresh": True,
                "config": {"preset": "lps", "max_groups": 500},
            },
        )
        self.assertEqual(created.weekdays, (0, 3))
        self.assertTrue(created.run_after_refresh)
        self.assertEqual(created.config["preset"], "lps")
        self.assertEqual(created.config["max_groups"], 500)

        with sqlite3.connect(self.root / scheduler.DATABASE) as conn:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(mode.lower(), "wal")

        updated = scheduler.update_task(
            self.root,
            created.id,
            {"name": "LP Mon/Thu Scan", "enabled": False, "frequency": "daily", "time": "08:30"},
        )
        self.assertEqual(updated.name, "LP Mon/Thu Scan")
        self.assertFalse(updated.enabled)
        self.assertEqual(updated.frequency, "daily")
        self.assertEqual(updated.time, "08:30")

        self.assertTrue(scheduler.delete_task(self.root, created.id))
        self.assertIsNone(scheduler.get_task(self.root, created.id))
        self.assertFalse(scheduler.delete_task(self.root, "nonexistent"))

    def test_validation_rejects_invalid_inputs(self):
        with self.assertRaises(ValueError):
            scheduler.create_task(self.root, {"kind": "unknown", "name": "Bad"})
        with self.assertRaises(ValueError):
            scheduler.create_task(self.root, {"kind": "mine_inbox", "name": "Custom", "config": {"preset": "custom"}})
        with self.assertRaises(ValueError):
            scheduler.create_task(self.root, {"kind": "agent_prompt", "name": "Prompt", "config": {"prompt": "  "}})
        with self.assertRaises(ValueError):
            scheduler.create_task(self.root, {"kind": "logbook_refresh", "name": "Bad interval", "frequency": "interval", "interval_hours": 0})
        with self.assertRaises(ValueError):
            scheduler.create_task(self.root, {"kind": "logbook_refresh", "name": "Bad days", "frequency": "weekly", "weekdays": []})

    def test_slug_sanitization_and_artifact_discovery_compatible_with_preview(self):
        # Ensure blocked substrings like "token", "secret", "auth" are scrubbed from out_slug
        safe = scheduler.sanitize_slug("My Auth Token Secret Scan!")
        for blocked in ("auth", "token", "secret"):
            self.assertNotIn(blocked, safe)

        out_dir = self.root / scheduler.EXPORTS_ROOT / safe / "run-1"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / f"{safe}.csv").write_text("Group / individual,Total unique emails\nAcme,5\n", encoding="utf-8")
        (out_dir / f"{safe}_decisions.csv").write_text("Date,Group / individual\n2026-10-01,Acme\n", encoding="utf-8")
        (out_dir / f"{safe}_audit.md").write_text("# LP Audit\n\nAll good.\n", encoding="utf-8")
        # Secret file should never be exposed by discover_artifacts
        (out_dir / "token_dump.csv").write_text("x\n1\n", encoding="utf-8")

        found = scheduler.discover_artifacts(self.root, out_dir)
        self.assertEqual(len(found), 3)
        for item in found:
            self.assertTrue(item.path.startswith(".powerpacks/"))
            # Every discovered artifact must pass packs/shared/web/artifacts.py preview!
            preview = web_artifacts.preview(self.root, item.path)
            self.assertEqual(preview["path"], item.path)

    def test_collision_avoidance_while_onboard_lock_held(self):
        task = scheduler.create_task(
            self.root,
            {
                "kind": "mine_inbox",
                "name": "LP scan",
                "frequency": "interval",
                "interval_hours": 1,
                "config": {"preset": "lps"},
            },
        )
        lock_path = self.root / daily.ONBOARD_LOCK
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("a") as lock_file:
            fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                self.assertTrue(daily.setup_busy(self.root))
                with self.assertRaises(RuntimeError) as ctx:
                    scheduler.start_task(self.root, task.id, trigger="manual")
                self.assertIn("currently running", str(ctx.exception))
                # tick defers cleanly without crashing or starting
                with patch.object(scheduler, "due", return_value=True):
                    self.assertEqual(scheduler.tick(self.root), [])
            finally:
                fcntl.flock(lock_file, fcntl.LOCK_UN)

    def test_concurrency_mutex_and_stop_task(self):
        t1 = scheduler.create_task(self.root, {"kind": "logbook_refresh", "name": "Logbooks 1"})
        t2 = scheduler.create_task(self.root, {"kind": "logbook_refresh", "name": "Logbooks 2"})

        fake_proc = MagicMock()
        fake_proc.pid = os.getpid()
        fake_proc.wait.return_value = 0

        with patch.object(scheduler.subprocess, "Popen", return_value=fake_proc):
            run1 = scheduler.start_task(self.root, t1.id, trigger="manual")
            self.assertEqual(run1.status, "running")
            # Re-starting same task returns existing live run
            self.assertEqual(scheduler.start_task(self.root, t1.id, trigger="manual").id, run1.id)
            # Second task blocked while first is active (MAX_CONCURRENT_CUSTOM = 1)
            with self.assertRaises(RuntimeError):
                scheduler.start_task(self.root, t2.id, trigger="manual")

        stopped = scheduler.stop_task(self.root, t1.id)
        self.assertIsNotNone(stopped)
        assert stopped is not None
        self.assertEqual(stopped.status, "cancelled")
        self.assertEqual(stopped.summary, "Stopped by user")

    def test_trigger_after_refresh_chaining(self):
        t_chained = scheduler.create_task(
            self.root,
            {
                "kind": "mine_inbox",
                "name": "LP scan",
                "run_after_refresh": True,
                "config": {"preset": "lps"},
            },
        )
        t_disabled = scheduler.create_task(
            self.root,
            {
                "kind": "mine_inbox",
                "name": "Disabled scan",
                "enabled": False,
                "run_after_refresh": True,
                "config": {"preset": "recruiting"},
            },
        )
        del t_disabled

        fake_proc = MagicMock()
        fake_proc.pid = os.getpid()
        fake_proc.wait.return_value = 0
        with patch.object(scheduler.subprocess, "Popen", return_value=fake_proc) as popen:
            started = scheduler.trigger_after_refresh(self.root)
        self.assertEqual(len(started), 1)
        self.assertEqual(started[0].task_id, t_chained.id)
        self.assertEqual(started[0].trigger, "chained")
        popen.assert_called_once()

    def test_dead_pid_reconciliation(self):
        task = scheduler.create_task(self.root, {"kind": "logbook_refresh", "name": "Logbooks"})
        run_id = scheduler._insert_run(self.root, task, "scheduled")
        scheduler._update_run(self.root, run_id, pid=2**22 + 9999)
        self.assertEqual(scheduler.running_runs(self.root), [])
        closed = scheduler.get_run(self.root, run_id)
        assert closed is not None
        self.assertEqual(closed.status, "failed")
        self.assertIn("stopped", closed.error.lower())

    def test_run_once_mine_inbox_discovers_artifacts_and_metrics(self):
        task = scheduler.create_task(
            self.root,
            {
                "kind": "mine_inbox",
                "name": "LP scan",
                "config": {"preset": "lps", "out_slug": "scheduled-lps", "max_groups": 50},
            },
        )
        run_id = scheduler._insert_run(self.root, task, "manual")

        def fake_mine(command, **_kwargs):
            out_dir = Path(command[command.index("--out-dir") + 1])
            slug = command[command.index("--slug") + 1]
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / f"{slug}.xlsx").write_bytes(b"PK\x03\x04fake")
            (out_dir / f"{slug}.csv").write_text("Group / individual,Total unique emails\nFund A,10\n", encoding="utf-8")
            (out_dir / f"{slug}_audit.md").write_text("# Audit\n", encoding="utf-8")
            meta = {"verified_rows": 12, "historical_decisions_rows": 3}
            (out_dir / f"{slug}_meta.json").write_text(json.dumps(meta), encoding="utf-8")
            payload = {
                "classify": {"classified": 20, "failed": 0},
                "build": meta,
                "verify": {"ok": True},
            }
            return SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")

        with patch.object(scheduler.subprocess, "run", side_effect=fake_mine):
            finished = scheduler.run_once(self.root, run_id)

        self.assertEqual(finished.status, "ok")
        self.assertIn("12 verified rows", finished.summary)
        self.assertEqual(finished.metrics["rows_written"], 12)
        self.assertEqual(finished.metrics["orgs_classified"], 20)
        self.assertEqual(len(finished.artifacts), 3)
        self.assertEqual(finished.artifacts[0].label, "Workbook (.xlsx)")

    def test_run_once_agent_prompt_pipes_prompt_via_stdin_and_records_report(self):
        task = scheduler.create_task(
            self.root,
            {
                "kind": "agent_prompt",
                "name": "Weekly Brief",
                "config": {"prompt": "Summarize new AI contacts"},
            },
        )
        run_id = scheduler._insert_run(self.root, task, "manual")

        def fake_codex(command, **kwargs):
            self.assertEqual(kwargs["input"], b"Summarize new AI contacts")
            out_path = Path(command[command.index("--output-last-message") + 1])
            out_path.write_text("# Weekly Brief\n\nFound 4 new AI infra founders.\n", encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout=b"ok", stderr=b"")

        with patch.object(scheduler, "_codex_binary", return_value="codex"), \
                patch.object(scheduler.subprocess, "run", side_effect=fake_codex):
            finished = scheduler.run_once(self.root, run_id)

        self.assertEqual(finished.status, "ok")
        self.assertIn("Weekly Brief", finished.summary)
        self.assertEqual(len(finished.artifacts), 1)
        self.assertTrue(finished.artifacts[0].path.endswith("report.md"))


class TasksApiTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.route = api.TasksApi(self.root)

    def call_json(self, method: str, path: str, payload: dict | None = None):
        body = json.dumps(payload).encode("utf-8") if payload is not None else b""
        handler = MagicMock()
        handler.headers = {"Content-Length": str(len(body)), "Content-Type": "application/json"}
        handler.rfile = io.BytesIO(body)
        handler.wfile = io.BytesIO()
        handled = getattr(self.route, method)(handler, urlparse(path))
        self.assertTrue(handled, f"Route did not handle {method.upper()} {path}")
        return handler.send_response.call_args.args[0], json.loads(handler.wfile.getvalue())

    def call_form(self, method: str, path: str, fields: dict | None = None):
        body = urlencode(fields or {}).encode()
        handler = MagicMock()
        handler.headers = {"Content-Length": str(len(body))}
        handler.rfile = io.BytesIO(body)
        handler.wfile = io.BytesIO()
        self.assertTrue(getattr(self.route, method)(handler, urlparse(path)))
        return handler.send_response.call_args.args[0], json.loads(handler.wfile.getvalue())

    def test_legacy_refresh_routes_unchanged(self):
        code, payload = self.call_form("post", api.SETTINGS_PATH, {"enabled": "true", "time": "08:00"})
        self.assertEqual(code, 200)
        self.assertTrue(payload["settings"]["enabled"])
        code, payload = self.call_json("get", api.REFRESH_PATH)
        self.assertEqual(code, 200)
        self.assertIn("settings", payload)

    def test_tasks_crud_run_stop_log_and_estimate_routes(self):
        code, initial = self.call_json("get", api.TASKS_PATH)
        self.assertEqual(code, 200)
        self.assertEqual(initial["tasks"], [])
        self.assertGreaterEqual(len(initial["templates"]), 6)

        # Create
        code, created = self.call_json(
            "post",
            api.TASKS_PATH,
            {
                "kind": "mine_inbox",
                "name": "Scan emails for LPs",
                "frequency": "weekly",
                "weekdays": [0, 3],
                "time": "10:00",
                "run_after_refresh": True,
                "config": {"preset": "lps"},
            },
        )
        self.assertEqual(code, 201)
        task_id = created["task"]["id"]
        self.assertEqual(created["task"]["schedule_summary"], "Mon, Thu at 10:00 AM + after refresh")

        # Update
        code, updated = self.call_json(
            "post",
            f"/tasks/api/tasks/{task_id}",
            {"name": "LP Outreach Scan", "frequency": "weekdays", "time": "08:00"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(updated["task"]["name"], "LP Outreach Scan")
        self.assertEqual(updated["task"]["schedule_summary"], "Weekdays at 8:00 AM + after refresh")

        # Run + Log + Stop
        fake_proc = MagicMock()
        fake_proc.pid = os.getpid()
        fake_proc.wait.return_value = 0
        with patch.object(scheduler.subprocess, "Popen", return_value=fake_proc):
            code, started = self.call_json("post", f"/tasks/api/tasks/{task_id}/run")
        self.assertEqual(code, 200)
        run_id = started["run"]["id"]
        log_file = self.root / started["run"]["log_path"]
        log_file.write_text("line 1\nline 2\n", encoding="utf-8")

        code, log_payload = self.call_json("get", f"/tasks/api/runs/{run_id}/log")
        self.assertEqual(code, 200)
        self.assertEqual(log_payload["lines"], ["line 1", "line 2"])

        code, stopped = self.call_json("post", f"/tasks/api/tasks/{task_id}/stop")
        self.assertEqual(code, 200)
        self.assertEqual(stopped["run"]["status"], "cancelled")

        # Estimate (when msgvault.db missing)
        with patch("packs.ingestion.primitives.discover.gmail.msgvault.mine.resolve_db_path", return_value=self.root / "missing.db"):
            code, est = self.call_json("post", api.ESTIMATE_PATH, {"config": {"preset": "lps"}})
        self.assertEqual(code, 200)
        self.assertFalse(est["ok"])
        self.assertFalse(est["archive_exists"])

        # Delete
        code, deleted = self.call_json("post", f"/tasks/api/tasks/{task_id}/delete")
        self.assertEqual(code, 200)
        self.assertEqual(deleted["deleted"], task_id)
        self.assertEqual(deleted["tasks"], [])

        # Missing task returns 404
        code, _ = self.call_json("post", "/tasks/api/tasks/does-not-exist", {"name": "X"})
        self.assertEqual(code, 404)


if __name__ == "__main__":
    unittest.main()
