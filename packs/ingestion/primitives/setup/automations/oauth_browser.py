"""Browser automation for Google OAuth app setup and Gmail consent.

Drives Google Console in Chrome through the sibling google_oauth_browser.js
(playwright-core over a persistent profile): the create-OAuth-app flow that
downloads the client secret JSON, the add-test-users flow, and msgvault account
consent. Sign-in and challenges use a visible window in the same profile.

Changelog:
  2026-12-14: Serialize msgvault OAuth callbacks and reclaim stale orphaned msgvault listeners
    left on 127.0.0.1:8089 after an app quit, restart, or crash.
  2026-11-14: run_browser_mode runs a one-page Console mode: `accept-terms`.
  2026-10-27: ensure_chromium installs Playwright's Chromium into ~/.powerpacks/browsers
    (POWERPACKS_BROWSERS_DIR) once; every browser automation calls it before node, and
    common/browser.js launches that Chromium before any browser on the Mac.
  2026-10-09: login_gcloud approves `gcloud auth login` in the saved profile; one Google sign-in.
  2026-10-09: Use the bundled playwright-core before command-line npm dependencies.
  2026-09-23 (typed rows): `browser_status` / `browser_client_secret_path` are the
    named boundary for the browser script's JSON fields, so `browser_flows` reads
    typed values instead of `.get`-ing the payload; the subprocess result reads
    through `CommandResult`.
  2026-07-29 (setup style pass): DELETED `latest_client_secret` — the browser
    script reports the file it downloaded as `client_secret_path` and
    `browser_flows` reads that, so nothing has scanned the download directory
    for a newest match since the flow was extracted. Error text reads through
    `shell.command_error`.
  2026-07-23 (audit):
    - Split out of the former 1,770-line setup/msgvault_setup.py;
      google_oauth_browser.js moved here alongside its driver.
"""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
import queue
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from pathlib import Path
from typing import Any, Callable, Iterator

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None  # type: ignore[assignment]

# Repo-root bootstrap so `packs.*` imports work in module AND script mode.
_REPO_ROOT = Path(__file__).resolve().parents[5]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from packs.ingestion.primitives.setup.automations.gcloud_project import (  # noqa: E402
    GMAIL_SCOPES,
    console_urls,
)
from packs.ingestion.primitives.setup.automations.msgvault_home import (  # noqa: E402
    DEFAULT_HOME,
    configured_client_secret,
    config_path,
)
from packs.ingestion.primitives.setup.automations.shell import (  # noqa: E402
    CommandResult,
    command_error,
    parse_json_fragment,
    progress,
    run_command,
    run_streaming_command,
    tail,
)


DEFAULT_BROWSER_PROFILE = Path("~/.powerpacks/browser-profiles/google-oauth")
DEFAULT_DOWNLOAD_DIR = Path("~/.msgvault/oauth-downloads")
DEFAULT_NODE_DEPS = Path("~/.powerpacks/browser-node")
VENDORED_NODE_MODULES = _REPO_ROOT / "vendor/browser-node/node_modules"
# Powerpacks' own Chromium; common/browser.js reads the same folder and env override.
DEFAULT_BROWSERS_DIR = Path("~/.powerpacks/browsers")
DEFAULT_OAUTH_CLIENT_NAME = "local-msg-vault"
BROWSER_SCRIPT = Path(__file__).with_name("google_oauth_browser.js")
MSGVAULT_CALLBACK_PORT = 8089
_MSGVAULT_OAUTH_COMMAND = re.compile(r"(?:^|[\\/\s])msgvault(?:\.exe)?\b.*\badd-(?:account|quota-app)\b")
_OAUTH_CALLBACK_LOCK = threading.Lock()


class _CallbackBusy(Exception):
    """Another Powerpacks Gmail OAuth flow currently owns localhost:8089."""


@contextmanager
def _oauth_callback_lock(home: Path) -> Iterator[None]:
    """Serialize msgvault OAuth callback ownership across threads and Powerpacks processes."""
    if not _OAUTH_CALLBACK_LOCK.acquire(blocking=False):
        raise _CallbackBusy()
    lock_file = None
    try:
        if fcntl is not None:
            lock_path = home / ".oauth-callback.lock"
            lock_file = lock_path.open("a+", encoding="utf-8")
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise _CallbackBusy() from exc
        yield
    finally:
        if lock_file is not None:
            try:
                if fcntl is not None:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            finally:
                lock_file.close()
        _OAUTH_CALLBACK_LOCK.release()


def _port_is_free(port: int = MSGVAULT_CALLBACK_PORT) -> bool:
    """True when 127.0.0.1:<port> can be bound immediately without SO_REUSEADDR."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", port))
            return True
    except OSError:
        return False


def _listener_pids(port: int) -> list[int]:
    """PIDs currently listening on TCP <port>, or empty when lsof is unavailable."""
    try:
        completed = subprocess.run(
            ["lsof", "-nP", "-ti", f"tcp:{port}", "-sTCP:LISTEN"],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    pids: list[int] = []
    for raw in completed.stdout.split():
        try:
            pid = int(raw.strip())
        except ValueError:
            continue
        if pid != os.getpid() and pid not in pids:
            pids.append(pid)
    return pids


def _process_command(pid: int) -> str:
    """Full command line for `pid`, or empty if the process exited."""
    try:
        completed = subprocess.run(
            ["ps", "-o", "command=", "-p", str(pid)],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return completed.stdout.strip()


def _reclaim_callback_port(port: int = MSGVAULT_CALLBACK_PORT) -> str | None:
    """Stop stale orphaned msgvault OAuth listeners holding `port`; refuse unrelated apps.

    Called only while `_oauth_callback_lock` is held, so any `msgvault add-account` or
    `add-quota-app` process still listening on `port` is an orphan from an earlier crash,
    force-quit, or update. Returns an error message only if `port` remains blocked.
    """
    if _port_is_free(port):
        return None
    pids = _listener_pids(port)
    if not pids:
        return None
    stale: list[int] = []
    for pid in pids:
        command = _process_command(pid)
        if not command:
            continue
        if not _MSGVAULT_OAUTH_COMMAND.search(command):
            name = Path(command.split()[0]).name
            return f"Port {port} is in use by another app ({name}, pid {pid}). Close it and try again."
        stale.append(pid)
    if not stale:
        return None
    for pid in stale:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        except PermissionError:
            return f"Port {port} is held by a previous msgvault sign-in (pid {pid}) that Powerpacks cannot stop."
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if _port_is_free(port):
            print(f"[oauth] stopped stale msgvault OAuth listener (pids={stale}) on 127.0.0.1:{port}", flush=True)
            return None
        time.sleep(0.05)
    for pid in stale:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        if _port_is_free(port):
            print(f"[oauth] force-stopped stale msgvault OAuth listener (pids={stale}) on 127.0.0.1:{port}", flush=True)
            return None
        time.sleep(0.05)
    return f"Port {port} is still in use after stopping a previous Gmail sign-in. Try again."


def login_gcloud(cmd: list[str], email: str, *, profile_dir: Path = DEFAULT_BROWSER_PROFILE.expanduser(),
                 timeout_seconds: int = 900) -> CommandResult:
    """Run `gcloud auth login` with its consent in the saved Google profile, the sign-in the
    Console automation then reuses, so setup asks for Google once. gcloud opens its URL
    through Python's webbrowser, which runs $BROWSER: `true` opens nothing, and gcloud
    still prints the URL and waits on its localhost callback."""
    deps = ensure_chromium()
    if deps["status"] != "ok":
        return CommandResult(ok=False, message=deps["message"])
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            env={**os.environ, "BROWSER": "true"})
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            if not line.strip().startswith("https://accounts.google.com/o/oauth2/auth"):
                continue
            request = {"url": line.strip(), "email": email, "profileDir": str(profile_dir),
                       "timeoutSeconds": timeout_seconds}
            browser = run_streaming_command(
                ["node", str(BROWSER_SCRIPT), "--mode", "gcloud-login"], input_text=json.dumps(request),
                timeout=timeout_seconds + 45, env={**os.environ, "NODE_PATH": deps["node_path"]})
            payload = parse_json_fragment(browser.stdout) if browser.stdout.strip() else {
                "status": "error", "message": command_error(browser)}
            if payload["status"] != "ok":
                return CommandResult(ok=False, message=payload["message"])
            break
        returncode = proc.wait(timeout=60)
        return CommandResult(ok=returncode == 0, returncode=returncode)
    except subprocess.TimeoutExpired:
        return CommandResult(ok=False, returncode=124, message="gcloud login did not finish")
    finally:
        if proc.poll() is None:
            proc.terminate()


def authorize_account(
    home: Path, email: str, app_name: str, *, force: bool,
    profile_dir: Path = DEFAULT_BROWSER_PROFILE.expanduser(), timeout_seconds: int = 900,
    on_progress: Callable[[dict], None] | None = None, quota: bool = False,
    non_interactive: bool = False,
) -> dict[str, Any]:
    """Run msgvault's callback server and consent in the saved Google profile.

    `quota`: sign the mailbox in on `app_name` as an extra quota app (`add-quota-app`), whose
    token msgvault keeps apart from the account's own."""
    configured = configured_client_secret(home, app_name)
    if not configured or configured["status"] != "configured":
        return {"status": "error", "message": "msgvault OAuth client is not configured."}
    config = tomllib.loads(config_path(home).read_text())
    data_dir = Path(config.get("data", {}).get("data_dir", str(home))).expanduser()
    if not data_dir.is_absolute():
        data_dir = home / data_dir
    safe_email = email.replace("/", "_").replace("\\", "_").replace("..", "_")
    token = data_dir / "tokens" / (f"quota/{app_name}" if quota else "") / f"{safe_email}.json"
    backup = token.with_suffix(".json.bkup")
    saved_token = False
    proc = None
    success = False
    try:
        with _oauth_callback_lock(home):
            port_error = _reclaim_callback_port()
            if port_error:
                return {"status": "error", "message": port_error}
            saved_token = force and token.exists()
            if saved_token:
                while backup.exists():
                    backup = backup.with_name(backup.name + ".bkup")
                token.replace(backup)
            try:
                with tempfile.TemporaryDirectory(prefix="msgvault-browser-") as temporary:
                    # msgvault v0.14 calls `open` unconditionally. Only its child PATH
                    # suppresses that launch; the browser below owns this OAuth URL.
                    opener = Path(temporary) / "open"
                    opener.write_text("#!/bin/sh\nexit 0\n")
                    opener.chmod(0o700)
                    cmd = ["msgvault", "--home", str(home), "--local", "--no-log-file",
                           "add-quota-app" if quota else "add-account", email]
                    if force:
                        cmd.append("--force")
                    if app_name:
                        cmd.extend(["--oauth-app", app_name])
                    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                            env={**os.environ, "PATH": temporary + os.pathsep + os.environ["PATH"]})
                    lines: queue.Queue[str | None] = queue.Queue()

                    def read_output() -> None:
                        assert proc is not None and proc.stdout is not None
                        for line in proc.stdout:
                            lines.put(line)
                        lines.put(None)

                    threading.Thread(target=read_output, daemon=True).start()
                    seen_lines: list[str] = []
                    while True:
                        line = lines.get(timeout=30)
                        if line is None:
                            success = proc.wait(timeout=5) == 0 and token.exists()
                            detail = next((entry for entry in reversed(seen_lines)
                                           if entry and "http://" not in entry and "https://" not in entry), "")
                            return {"status": "ok" if success else "error",
                                    "message": "" if success else (detail or "msgvault account authorization failed.")}
                        stripped = line.strip()
                        if not stripped.startswith("https://accounts.google.com/"):
                            if stripped:
                                seen_lines.append(stripped)
                            continue
                        deps = ensure_chromium()
                        if deps["status"] != "ok":
                            return deps
                        effective_timeout = min(timeout_seconds, 60) if non_interactive else timeout_seconds
                        request = {"url": stripped, "email": email, "clientId": configured["client_id"],
                                   "clientName": DEFAULT_OAUTH_CLIENT_NAME, "profileDir": str(profile_dir),
                                   "timeoutSeconds": effective_timeout, "nonInteractive": non_interactive}
                        browser = run_streaming_command(
                            ["node", str(BROWSER_SCRIPT), "--mode", "authorize"], input_text=json.dumps(request),
                            timeout=effective_timeout + 45,
                            on_progress=on_progress,
                            env={**os.environ, "NODE_PATH": deps["node_path"]},
                        )
                        try:
                            payload = json.loads(browser.stdout)
                        except ValueError:
                            err_detail = tail(browser.stderr, 3) or tail(browser.stdout, 3)
                            return {
                                "status": "needs_user_action",
                                "message": f"Google authorization browser failed to start ({err_detail})." if err_detail
                                else "Google authorization browser failed to start. Retry authorization.",
                            }
                        if not browser.ok:
                            err_detail = str(payload.get("message") or "").strip() or tail(browser.stderr, 2)
                            failure = {
                                "status": "needs_user_action",
                                "message": err_detail or "Google authorization browser stopped. Retry authorization.",
                            }
                            if payload.get("reason"):
                                failure["reason"] = str(payload["reason"])
                            if payload.get("url_path"):
                                failure["url_path"] = str(payload["url_path"])
                            return failure
                        if payload["status"] != "ok":
                            return payload
                        success = proc.wait(timeout=30) == 0
                        success = success and token.exists()
                        return {"status": "ok" if success else "error",
                                "message": "" if success else "msgvault could not save the authorized account."}
            except (OSError, ValueError, queue.Empty, subprocess.TimeoutExpired) as exc:
                return {"status": "needs_user_action",
                        "message": f"msgvault authorization timed out or could not start ({type(exc).__name__}). Retry authorization."}
            finally:
                if proc is not None:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait()
                    if proc.stdout is not None:
                        proc.stdout.close()
                if saved_token and not success:
                    if token.exists():
                        failed_token = token.with_suffix(".json.bkup")
                        while failed_token.exists():
                            failed_token = failed_token.with_name(failed_token.name + ".bkup")
                        token.replace(failed_token)
                    backup.replace(token)
    except _CallbackBusy:
        return {"status": "needs_user_action",
                "message": "Another Gmail sign-in is already in progress. Finish signing in to the other mailbox first."}


def ensure_playwright_core(node_deps: Path = DEFAULT_NODE_DEPS.expanduser()) -> dict[str, Any]:
    """Use bundled playwright-core, or install command-line dependencies with npm."""
    if (VENDORED_NODE_MODULES / "playwright-core").is_dir():
        return {"status": "ok", "installed": False, "node_path": str(VENDORED_NODE_MODULES)}
    if not shutil.which("node"):
        return {"status": "error", "message": "node is not installed"}
    if not shutil.which("npm"):
        return {"status": "error", "message": "npm is not installed"}
    package_dir = node_deps / "node_modules" / "playwright-core"
    if package_dir.exists():
        return {
            "status": "ok",
            "installed": False,
            "node_path": str(node_deps / "node_modules"),
        }
    node_deps.mkdir(parents=True, exist_ok=True)
    progress("Installing browser automation runtime...")
    result = run_command(["npm", "install", "--prefix", str(node_deps), "playwright-core"], timeout=300)
    if not result.ok:
        return {"status": "error", "message": command_error(result)}
    progress("Browser automation runtime ready.")
    return {
        "status": "ok",
        "installed": True,
        "node_path": str(node_deps / "node_modules"),
    }


def browsers_dir() -> Path:
    """Where Powerpacks keeps its own Chromium."""
    return Path(os.environ.get("POWERPACKS_BROWSERS_DIR") or DEFAULT_BROWSERS_DIR).expanduser()


def chromium_installed() -> bool:
    """Whether Playwright finished installing Chromium there (it writes this marker last)."""
    return any(browsers_dir().glob("chromium-*/INSTALLATION_COMPLETE"))


def ensure_chromium(on_progress: Callable[[str], None] = progress) -> dict[str, Any]:
    """playwright-core (ensure_playwright_core) and its Chromium, downloaded once by playwright-core's
    own installer, so the automations run on a Mac with no Chromium browser of its own."""
    deps = ensure_playwright_core()
    if deps["status"] != "ok" or chromium_installed():
        return deps
    on_progress("Downloading the browser Powerpacks uses (about 180 MB).")
    command = ["node", str(Path(deps["node_path"]) / "playwright-core/cli.js"), "install", "--no-shell", "chromium"]
    # FORCE_COLOR=0: plain lines for the Connect screen, which shows the last one.
    env = {**os.environ, "PLAYWRIGHT_BROWSERS_PATH": str(browsers_dir()), "FORCE_COLOR": "0"}
    last_line = ""
    try:
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env) as proc:
            assert proc.stdout is not None
            for line in proc.stdout:
                last_line = line.rstrip()
                on_progress(last_line)
            returncode = proc.wait()
    except OSError as exc:
        return {"status": "error", "message": f"Powerpacks could not download its browser: {exc}"}
    if returncode != 0:
        return {"status": "error", "message": f"Powerpacks could not download its browser: {last_line or returncode}"}
    return deps


def browser_status(payload: dict[str, Any]) -> str:
    """The status reported by google_oauth_browser.js, "error" when it reported none."""
    return str(payload.get("status") or "error")


def browser_client_secret_path(payload: dict[str, Any]) -> str:
    """The client-secret JSON path google_oauth_browser.js downloaded, "" when none."""
    return str(payload.get("client_secret_path") or "")


def run_browser_automation(
    *,
    project: str,
    email: str,
    oauth_client_name: str,
    profile_dir: Path,
    download_dir: Path,
    timeout_seconds: int,
    audience: str,
    on_progress: Callable[[dict], None] | None = None,
) -> dict[str, Any]:
    """Drive google_oauth_browser.js to create the OAuth app and download its secret;
    `on_progress` gets each stage it reaches."""
    progress("Opening Chrome to create the Google OAuth app...")
    deps = ensure_chromium()
    if deps["status"] != "ok":
        return deps
    download_dir.mkdir(parents=True, exist_ok=True)
    profile_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        "node",
        str(BROWSER_SCRIPT),
        "--project",
        project,
        "--email",
        email,
        "--client-name",
        oauth_client_name,
        "--profile-dir",
        str(profile_dir),
        "--download-dir",
        str(download_dir),
        "--timeout-seconds",
        str(timeout_seconds),
        "--audience",
        audience,
    ]
    env = {**os.environ, "NODE_PATH": deps["node_path"]}
    result = run_streaming_command(cmd, timeout=timeout_seconds + 180, env=env, on_progress=on_progress)
    payload: dict[str, Any]
    try:
        payload = parse_json_fragment(result.stdout)
    except json.JSONDecodeError:
        payload = {
            "status": "error",
            "message": command_error(result),
        }
    if not result.ok and browser_status(payload) == "ok":
        payload["status"] = "error"
    payload.setdefault("returncode", result.returncode)
    if result.stderr:
        payload.setdefault("log", tail(result.stderr))
    payload.setdefault("browser_deps", deps)
    if browser_status(payload) == "ok":
        progress("Google OAuth client secret downloaded.")
    else:
        progress("Chrome is waiting for Google OAuth setup to finish.")
    return payload


def run_browser_add_test_users(
    *,
    project: str,
    email: str,
    test_users: list[str],
    profile_dir: Path,
    download_dir: Path,
    timeout_seconds: int,
    oauth_client_name: str = DEFAULT_OAUTH_CLIENT_NAME,
    on_progress: Callable[[dict], None] | None = None,
) -> dict[str, Any]:
    """Drive google_oauth_browser.js in add-test-users mode for the consent screen."""
    progress("Opening Chrome to add Google OAuth test users...")
    deps = ensure_chromium()
    if deps["status"] != "ok":
        return deps
    download_dir.mkdir(parents=True, exist_ok=True)
    profile_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        "node",
        str(BROWSER_SCRIPT),
        "--mode",
        "add-test-users",
        "--project",
        project,
        "--email",
        email,
        "--client-name",
        oauth_client_name,
        "--profile-dir",
        str(profile_dir),
        "--download-dir",
        str(download_dir),
        "--timeout-seconds",
        str(timeout_seconds),
        "--test-users",
        ",".join(test_users),
    ]
    env = {**os.environ, "NODE_PATH": deps["node_path"]}
    result = run_streaming_command(cmd, timeout=timeout_seconds + 180, env=env, on_progress=on_progress)
    try:
        payload: dict[str, Any] = parse_json_fragment(result.stdout)
    except json.JSONDecodeError:
        payload = {
            "status": "error",
            "message": command_error(result),
        }
    if not result.ok and browser_status(payload) == "ok":
        payload["status"] = "error"
    payload.setdefault("returncode", result.returncode)
    if result.stderr:
        payload.setdefault("log", tail(result.stderr))
    payload.setdefault("browser_deps", deps)
    if browser_status(payload) == "ok":
        progress("Google OAuth test users updated.")
    else:
        progress("Chrome is waiting for Google OAuth test user setup to finish.")
    return payload


def run_browser_mode(
    mode: str,
    *,
    project: str,
    email: str,
    profile_dir: Path = DEFAULT_BROWSER_PROFILE.expanduser(),
    timeout_seconds: int = 900,
) -> dict[str, Any]:
    """Drive google_oauth_browser.js in a one-page mode (`accept-terms`) in the saved
    Google profile; a visible window opens only if Google needs a login."""
    deps = ensure_chromium()
    if deps["status"] != "ok":
        return deps
    with tempfile.TemporaryDirectory(prefix="msgvault-console-") as downloads:
        cmd = ["node", str(BROWSER_SCRIPT), "--mode", mode, "--project", project, "--email", email,
               "--profile-dir", str(profile_dir), "--download-dir", downloads,
               "--timeout-seconds", str(timeout_seconds)]
        result = run_streaming_command(cmd, timeout=timeout_seconds + 60,
                                       env={**os.environ, "NODE_PATH": deps["node_path"]})
    try:
        payload: dict[str, Any] = parse_json_fragment(result.stdout)
    except json.JSONDecodeError:
        payload = {"status": "error", "message": command_error(result)}
    if not result.ok and browser_status(payload) == "ok":
        payload["status"] = "error"
    if result.stderr:
        payload.setdefault("log", tail(result.stderr))
    return payload


def build_user_action(
    project: str | None,
    email: str | None,
    app_name: str,
    home: Path,
    oauth_client_name: str = DEFAULT_OAUTH_CLIENT_NAME,
) -> dict[str, Any]:
    """Build the manual OAuth-app instructions payload with a continue command."""
    urls = console_urls(project)
    cmd = [
        "uv",
        "run",
        "--project",
        ".",
        "python",
        "packs/ingestion/primitives/setup/msgvault_setup.py",
        "setup",
        "--client-secret",
        "/path/to/client_secret.json",
    ]
    if email:
        cmd.extend(["--email", email])
    if app_name:
        cmd.extend(["--oauth-app", app_name])
    if home != DEFAULT_HOME.expanduser():
        cmd.extend(["--home", str(home)])
    return {
        "message": f"Create a Google OAuth Desktop app named {oauth_client_name}, download the client secret JSON, then rerun with --client-secret.",
        "urls": urls,
        "steps": [
            "Enable the Gmail API for the selected project.",
            "Configure the OAuth consent screen. Add yourself as a test user if the app is in testing.",
            "Add Gmail OAuth scopes: " + ", ".join(GMAIL_SCOPES) + ".",
            f"Create an OAuth client named {oauth_client_name} with application type Desktop app.",
            "Download the JSON file and pass it back with --client-secret.",
        ],
        "automation_note": "Workspace accounts may require an internal OAuth audience or adding the Gmail address as a test user before authorization.",
        "instructions_url": "packs/ingestion/primitives/setup/msgvault_setup.py",
        "expected_client_type": "Desktop app",
        "oauth_client_name": oauth_client_name,
        "continue_command": " ".join(cmd),
    }
