import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest import mock

from packs.ingestion.primitives.setup.automations import accounts, msgvault_home, oauth_browser, shell


class MsgvaultConsentTests(unittest.TestCase):
    def test_existing_authorization_needs_no_browser_runtime(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "home"
            home.mkdir()
            secret = home / "client_secret.json"
            secret.write_text(json.dumps({"installed": {"client_id": "synthetic", "client_secret": "synthetic"}}))
            msgvault_home.write_msgvault_config(home / "config.toml", secret)
            (home / "tokens").mkdir()
            (home / "tokens/casey@example.com.json").write_text("SYNTHETIC_EXISTING_TOKEN")
            binary = root / "msgvault"
            binary.write_text("#!/bin/sh\necho 'Account is already authorized.'\n")
            binary.chmod(0o700)
            with mock.patch.dict(os.environ, {"PATH": str(root) + os.pathsep + os.environ["PATH"]}), \
                mock.patch.object(oauth_browser, "ensure_chromium") as runtime:
                result = oauth_browser.authorize_account(home, "casey@example.com", "", force=False)
            self.assertEqual(result["status"], "ok")
            runtime.assert_not_called()

    def test_real_child_protocol_cleans_up_and_restores_custom_data_dir(self):
        for outcome in ("ok", "needs_user_action"):
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                home = root / "home"
                home.mkdir()
                secret = home / "client_secret.json"
                secret.write_text(json.dumps({"installed": {"client_id": "synthetic", "client_secret": "PRIVATE_FIXTURE_SECRET"}}))
                msgvault_home.write_msgvault_config(home / "config.toml", secret)
                with (home / "config.toml").open("a") as config:
                    config.write('[data]\ndata_dir = "archive"\n')
                token = home / "archive/tokens/casey@example.com.json"
                token.parent.mkdir(parents=True)
                token.write_text("PRIVATE_FIXTURE_TOKEN")
                binary = root / "msgvault"
                binary.write_text("#!/usr/bin/env python3\nimport os,sys,time\nfrom pathlib import Path\n"
                    "home=Path(sys.argv[sys.argv.index('--home')+1])\n"
                    "(home/'child.pid').write_text(str(os.getpid()))\n"
                    "print('https://accounts.google.com/o/oauth2/auth?state=PRIVATE_FIXTURE_STATE',flush=True)\n"
                    "while not (home/'archive/tokens/casey@example.com.json').exists(): time.sleep(.01)\n")
                binary.chmod(0o700)
                browser = root / "browser.js"
                browser.write_text('const fs=require("fs");\nconst request=JSON.parse(fs.readFileSync(0,"utf8"));\n'
                    + (f'fs.writeFileSync({json.dumps(str(token))}, "NEW_FIXTURE_TOKEN");\n' if outcome == "ok" else "")
                    + 'process.stderr.write(\'powerpacks-progress {"stage":"sign_in"}\\n\');\n'
                    + f'console.log(JSON.stringify({{status:{json.dumps(outcome)}}}));\n')
                output = StringIO()
                stages = []
                with mock.patch.dict(os.environ, {"PATH": str(root) + os.pathsep + os.environ["PATH"]}), \
                    mock.patch.object(oauth_browser, "BROWSER_SCRIPT", browser), \
                    mock.patch.object(oauth_browser, "ensure_chromium", return_value={"status": "ok", "node_path": "synthetic"}), \
                    redirect_stderr(output):
                    result = oauth_browser.authorize_account(home, "casey@example.com", "", force=True,
                                                             timeout_seconds=1, on_progress=stages.append)
                self.assertEqual(result["status"], outcome)
                self.assertEqual(stages, [{"stage": "sign_in"}])
                self.assertNotIn("PRIVATE_FIXTURE", output.getvalue() + json.dumps(result))
                self.assertEqual(token.read_text(), "NEW_FIXTURE_TOKEN" if outcome == "ok" else "PRIVATE_FIXTURE_TOKEN")
                with self.assertRaises(ProcessLookupError):
                    os.kill(int((home / "child.pid").read_text()), 0)

    def test_add_account_uses_saved_session_for_new_and_expired_accounts(self):
        with mock.patch.object(oauth_browser, "authorize_account", return_value={"status": "ok"}) as authorize:
            for force in (False, True):
                result = accounts.add_account(Path("/synthetic"), "casey@example.com", "", headless=False, force=force)
                self.assertEqual(result["status"], "ok")
                self.assertEqual(authorize.call_args.kwargs, {"force": force, "on_progress": None})

    def test_headless_instructions_are_not_reported_as_authorized(self):
        with mock.patch.object(accounts, "run_visible_command", return_value=shell.CommandResult(ok=True)):
            result = accounts.add_account(Path("/synthetic"), "casey@example.com", "", headless=True, force=False)
        self.assertEqual(result["status"], "needs_user_action")

    def test_callback_outcome_and_failures_preserve_existing_token(self):
        for browser_status in ("ok", "error", "needs_user_action", "invalid-json", "timeout", "nonzero"):
            with self.subTest(browser_status=browser_status), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                home = root / "vault"
                home.mkdir()
                secret = home / "client_secret.json"
                secret.write_text(json.dumps({"installed": {"client_id": "synthetic.apps.googleusercontent.com", "client_secret": "SYNTHETIC_SECRET"}}))
                msgvault_home.write_msgvault_config(home / "config.toml", secret)
                token = home / "tokens" / "casey@example.com.json"
                token.parent.mkdir()
                token.write_text("SYNTHETIC_OLD_TOKEN")
                binary = root / "msgvault"
                binary.write_text("#!/usr/bin/env python3\nimport os,sys,time\nfrom pathlib import Path\n"
                    "home=Path(sys.argv[sys.argv.index('--home')+1])\n"
                    "os.system('open https://accounts.google.com/SYNTHETIC_AUTH_URL')\n"
                    "print('https://accounts.google.com/o/oauth2/auth?state=SYNTHETIC_STATE',flush=True)\n"
                    "while not (home/'tokens'/'casey@example.com.json').exists(): time.sleep(.01)\n")
                binary.chmod(0o700)

                def browser(cmd, **kwargs):
                    request = json.loads(kwargs["input_text"])
                    self.assertEqual(request["clientId"], "synthetic.apps.googleusercontent.com")
                    self.assertNotIn("SYNTHETIC_STATE", " ".join(cmd))
                    if browser_status == "timeout":
                        raise subprocess.TimeoutExpired(cmd, 1)
                    if browser_status in ("ok", "nonzero"):
                        token.write_text("SYNTHETIC_NEW_TOKEN")
                    status = "ok" if browser_status == "nonzero" else browser_status
                    output = "invalid" if browser_status == "invalid-json" else json.dumps({"status": status})
                    return shell.CommandResult(ok=browser_status != "nonzero", returncode=1 if browser_status == "nonzero" else 0, stdout=output)

                with mock.patch.dict(os.environ, {"PATH": str(root) + os.pathsep + os.environ["PATH"]}), \
                    mock.patch.object(oauth_browser, "ensure_chromium", return_value={"status": "ok", "node_path": "synthetic"}), \
                    mock.patch.object(oauth_browser, "run_streaming_command", side_effect=browser):
                    result = oauth_browser.authorize_account(home, "casey@example.com", "", force=True, timeout_seconds=1)
                self.assertNotIn("SYNTHETIC_STATE", json.dumps(result))
                self.assertNotIn("SYNTHETIC_SECRET", json.dumps(result))
                if browser_status == "ok":
                    self.assertEqual(result["status"], "ok")
                    self.assertEqual(token.read_text(), "SYNTHETIC_NEW_TOKEN")
                    self.assertEqual(token.with_suffix(".json.bkup").read_text(), "SYNTHETIC_OLD_TOKEN")
                else:
                    self.assertNotEqual(result["status"], "ok")
                    self.assertEqual(token.read_text(), "SYNTHETIC_OLD_TOKEN")

    def test_reclaim_callback_port_skips_inspection_when_port_is_free(self):
        with mock.patch.object(oauth_browser, "_port_is_free", return_value=True), \
             mock.patch.object(oauth_browser, "_listener_pids") as listener_pids:
            self.assertIsNone(oauth_browser._reclaim_callback_port(8089))
        listener_pids.assert_not_called()

    def test_reclaim_callback_port_stops_stale_msgvault_listener(self):
        free_states = iter([False, False, True])
        with mock.patch.object(oauth_browser, "_port_is_free", side_effect=lambda _p: next(free_states)), \
             mock.patch.object(oauth_browser, "_listener_pids", return_value=[42424]), \
             mock.patch.object(oauth_browser, "_process_command",
                               return_value="/usr/local/bin/msgvault --home /tmp/vault --local add-account casey@example.com --force"), \
             mock.patch.object(oauth_browser.os, "kill") as kill_mock:
            error = oauth_browser._reclaim_callback_port(8089)
        self.assertIsNone(error)
        kill_mock.assert_called_once_with(42424, oauth_browser.signal.SIGTERM)

    def test_reclaim_callback_port_refuses_unrelated_app_without_killing(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "vault"
            home.mkdir()
            secret = home / "client_secret.json"
            secret.write_text(json.dumps({"installed": {"client_id": "synthetic", "client_secret": "synthetic"}}))
            msgvault_home.write_msgvault_config(home / "config.toml", secret)
            token = home / "tokens" / "casey@example.com.json"
            token.parent.mkdir()
            token.write_text("SYNTHETIC_EXISTING_TOKEN")
            with mock.patch.object(oauth_browser, "_port_is_free", return_value=False), \
                 mock.patch.object(oauth_browser, "_listener_pids", return_value=[51515]), \
                 mock.patch.object(oauth_browser, "_process_command", return_value="/usr/bin/python3 -m http.server 8089"), \
                 mock.patch.object(oauth_browser.os, "kill") as kill_mock:
                result = oauth_browser.authorize_account(home, "casey@example.com", "", force=True)
            kill_mock.assert_not_called()
            self.assertEqual(result["status"], "error")
            self.assertIn("python3", result["message"])
            self.assertIn("51515", result["message"])
            # Existing token was not touched when port was blocked.
            self.assertEqual(token.read_text(), "SYNTHETIC_EXISTING_TOKEN")

    def test_authorize_account_rejects_concurrent_signin_without_touching_token(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "vault"
            home.mkdir()
            secret = home / "client_secret.json"
            secret.write_text(json.dumps({"installed": {"client_id": "synthetic", "client_secret": "synthetic"}}))
            msgvault_home.write_msgvault_config(home / "config.toml", secret)
            token = home / "tokens" / "casey@example.com.json"
            token.parent.mkdir()
            token.write_text("SYNTHETIC_EXISTING_TOKEN")
            with oauth_browser._oauth_callback_lock(home), \
                 mock.patch.object(oauth_browser, "_reclaim_callback_port") as reclaim:
                result = oauth_browser.authorize_account(home, "casey@example.com", "", force=True)
            reclaim.assert_not_called()
            self.assertEqual(result["status"], "needs_user_action")
            self.assertIn("already in progress", result["message"])
            self.assertEqual(token.read_text(), "SYNTHETIC_EXISTING_TOKEN")

    def test_reclaim_callback_port_reclaims_real_stale_listener_process(self):
        import socket

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        with tempfile.TemporaryDirectory() as temporary:
            fake_msgvault = Path(temporary) / "msgvault"
            fake_msgvault.write_text(
                "#!/usr/bin/env python3\n"
                "import socket, sys, time\n"
                "s = socket.socket()\n"
                "s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n"
                f"s.bind(('127.0.0.1', {port}))\n"
                "s.listen(1)\n"
                "print('listening', flush=True)\n"
                "while True: time.sleep(1)\n"
            )
            fake_msgvault.chmod(0o700)
            stale = subprocess.Popen(
                [str(fake_msgvault), "--home", temporary, "--local", "add-account", "casey@example.com", "--force"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            try:
                assert stale.stdout is not None
                self.assertEqual(stale.stdout.readline().strip(), "listening")
                self.assertFalse(oauth_browser._port_is_free(port))
                error = oauth_browser._reclaim_callback_port(port)
                self.assertIsNone(error)
                self.assertTrue(oauth_browser._port_is_free(port))
                stale.wait(timeout=3)
            finally:
                if stale.poll() is None:
                    stale.kill()
                    stale.wait()
                if stale.stdout is not None:
                    stale.stdout.close()
                if stale.stderr is not None:
                    stale.stderr.close()


if __name__ == "__main__":
    unittest.main()
