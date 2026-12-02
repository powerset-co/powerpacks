"""msgvault home state and config for the setup automation.

Owns everything under `~/.msgvault/`: the setup-state JSON (project id, owner
email, per-OAuth-app records), config.toml parsing and edits, client-secret
JSON validation/copying, the msgvault binary (install check, invocation,
init-db), OAuth-app name validation, and the deterministic
`local-msg-vault-*` project id helpers.

`load_setup_state` is the boundary for the state JSON: it returns a frozen
`SetupState` for one OAuth app, so no caller navigates `oauth_apps.<name>` or
re-guards the file's shape.

Changelog:
  2026-12-02: `removed_mailboxes` / `set_mailbox_removed`: a mailbox removed on Accounts stays in
    the archive (its mail and contacts kept) but is no longer listed, signed in or synced.
  2026-10-05: removed `local_msg_vault_projects`; setup never adopts other visible projects.
  2026-09-23 (typed rows): the `oauth_apps` walk is now the named boundary
    `oauth_apps` / `oauth_app_record`, so `load_setup_state` and
    `save_oauth_app_state` read typed values; `local_msg_vault_projects` returns
    project ids (str) instead of gcloud JSON objects; `validate_client_secret`
    returns the frozen `ClientSecret` so no caller re-reads the dict; subprocess
    text reads through the `CommandResult` fields.
  2026-09-23 (simplification audit): `save_oauth_app_state` reads `oauth_apps` and
    its app entry once instead of repeating each `.get` behind two isinstance
    guards.
  2026-07-29 (setup style pass): `load_setup_state(home, app_name)` parses the
    state document into the frozen `SetupState` instead of handing back the raw
    dict. The three callers (status payload, project choice, test-user save)
    each carried their own `isinstance(..., dict)` walk down to
    `oauth_apps.<name>`; the walk now happens once, here, at the read.
  2026-07-23 (audit):
    - Split out of the former 1,770-line setup/msgvault_setup.py.
    - Account authorization/health payloads live in accounts.py; project
      choose/create lives in gcloud_project.py.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Repo-root bootstrap so `packs.*` imports work in module AND script mode.
_REPO_ROOT = Path(__file__).resolve().parents[5]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from packs.ingestion.primitives.setup.automations.shell import (  # noqa: E402
    CommandResult,
    command_error,
    command_output,
    progress,
    run_command,
    tail,
)


DEFAULT_HOME = Path("~/.msgvault")
DEFAULT_CONFIG = "config.toml"
DEFAULT_STATE_FILE = "local-msg-vault-state.json"
DEFAULT_PROJECT_NAME = "local-msg-vault"
INSTALL_COMMAND = "curl -fsSL https://msgvault.io/install.sh | bash"
OAUTH_APP_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def run_msgvault(args: list[str], home: Path, *, timeout: int = 120) -> CommandResult:
    """Run `msgvault --home <home> ...` with captured output."""
    return run_command(["msgvault", "--home", str(home), *args], timeout=timeout)


def ensure_msgvault(install: bool) -> dict[str, Any]:
    """Report the msgvault binary, installing it via curl when allowed."""
    path = shutil.which("msgvault")
    if path:
        version = run_command(["msgvault", "version"], timeout=15)
        return {
            "installed": True,
            "path": path,
            "version": command_output(version),
            "install_attempted": False,
        }
    if not install:
        return {
            "installed": False,
            "path": "",
            "version": "",
            "install_attempted": False,
            "install_command": INSTALL_COMMAND,
        }
    result = run_command(["bash", "-lc", INSTALL_COMMAND], timeout=600)
    path = shutil.which("msgvault")
    version = run_command(["msgvault", "version"], timeout=15) if path else CommandResult(ok=False, returncode=0)
    return {
        "installed": bool(path),
        "path": path or "",
        "version": command_output(version),
        "install_attempted": True,
        "install_ok": result.ok,
        "install_error": tail(result.stderr) if not result.ok else "",
        "install_command": INSTALL_COMMAND,
    }


def default_project_id(seed: str = "") -> str:
    """Return a `local-msg-vault-*` project id, deterministic when seeded."""
    if seed:
        digest = hashlib.sha1(seed.strip().lower().encode("utf-8")).hexdigest()[:10]
        return f"{DEFAULT_PROJECT_NAME}-{digest}"
    return f"{DEFAULT_PROJECT_NAME}-{secrets.token_hex(3)}"


@dataclass(frozen=True)
class SetupState:
    """One OAuth app's slice of the setup-state JSON, parsed at the read.

    The state document is a foreign blob written across many runs: the unnamed
    ("default") app is the top-level record and named apps live under
    `oauth_apps.<name>`. Everything a later step actually decides on is these
    three values, so they are parsed once and the shape guards stop here. The
    document also carries write-only diagnostic keys (`oauth_client_name`,
    `client_secret_path`, `client_id`) that no step reads; they are preserved
    by the read-modify-write writers and deliberately not modelled."""

    project_id: str = ""
    email: str = ""
    test_users: tuple[str, ...] = ()

    @classmethod
    def from_record(cls, record: Any) -> SetupState:
        """Parse one app record; anything that is not a JSON object is empty state."""
        if not isinstance(record, dict):
            return cls()
        raw_users = record.get("test_users")
        return cls(
            project_id=str(record.get("project_id") or ""),
            email=str(record.get("email") or ""),
            test_users=tuple(str(user) for user in raw_users) if isinstance(raw_users, list) else (),
        )


def setup_state_path(home: Path) -> Path:
    """Return the setup-state JSON path inside the msgvault home."""
    return home / DEFAULT_STATE_FILE


def read_state_document(home: Path) -> dict[str, Any]:
    """Read the whole setup-state JSON object, `{}` for a missing/corrupt file.

    The raw document, for the writers that must merge into it without dropping
    keys they do not model. Readers want `load_setup_state`."""
    path = setup_state_path(home)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def oauth_apps(document: dict[str, Any]) -> dict[str, Any]:
    """The state document's `oauth_apps` mapping, `{}` when absent or not an object."""
    apps = document.get("oauth_apps")
    return apps if isinstance(apps, dict) else {}


def oauth_app_record(document: dict[str, Any], app_name: str) -> dict[str, Any]:
    """The record for one named app, `{}` when absent or not an object.

    The read-modify-write writers merge into the raw record so diagnostic keys
    they do not model survive; this and `oauth_apps` are the only places the
    `oauth_apps.<name>` walk happens."""
    record = oauth_apps(document).get(app_name)
    return record if isinstance(record, dict) else {}


def load_setup_state(home: Path, app_name: str = "") -> SetupState:
    """Return the frozen state for one OAuth app ("" = the unnamed default app).

    A named app with no record yet is empty state, not the default app's."""
    document = read_state_document(home)
    if not app_name:
        return SetupState.from_record(document)
    return SetupState.from_record(oauth_app_record(document, app_name))


def save_setup_state(home: Path, state: dict[str, Any]) -> None:
    """Merge truthy state values into the setup-state JSON on disk."""
    path = setup_state_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    current = read_state_document(home)
    current.update({key: value for key, value in state.items() if value})
    path.write_text(json.dumps(current, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def removed_mailboxes(home: Path) -> frozenset[str]:
    """The mailboxes removed on Accounts, lower-cased."""
    raw = read_state_document(home).get("removed_mailboxes")
    return frozenset(str(email).strip().lower() for email in raw) if isinstance(raw, list) else frozenset()


def set_mailbox_removed(home: Path, email: str, removed: bool) -> None:
    """Remove a mailbox from Accounts, or bring it back (a new sign-in for it does)."""
    email = email.strip().lower()
    current = removed_mailboxes(home)
    wanted = current | {email} if removed else current - {email}
    if wanted == current:
        return
    path = setup_state_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    document = read_state_document(home)
    document["removed_mailboxes"] = sorted(wanted)
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def save_oauth_app_state(home: Path, app_name: str, state: dict[str, Any]) -> None:
    """Merge truthy state values under oauth_apps.<app_name>, or top-level when unnamed."""
    if not app_name:
        save_setup_state(home, state)
        return
    path = setup_state_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    current = read_state_document(home)
    apps = oauth_apps(current)
    existing = oauth_app_record(current, app_name)
    existing.update({key: value for key, value in state.items() if value})
    apps[app_name] = existing
    current["oauth_apps"] = apps
    path.write_text(json.dumps(current, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def validate_oauth_app(app_name: str | None) -> str:
    """Return a validated OAuth app name ("" when unset), raising ValueError otherwise."""
    if not app_name:
        return ""
    if not OAUTH_APP_RE.match(app_name):
        raise ValueError("--oauth-app must contain only letters, numbers, underscores, or dashes")
    return app_name


def config_path(home: Path) -> Path:
    """Return the msgvault config.toml path inside the home."""
    return home / DEFAULT_CONFIG


def db_path(home: Path) -> Path:
    """Return the msgvault SQLite database path inside the home."""
    return home / "msgvault.db"


def parse_toml_string(raw: str) -> str:
    """Decode a TOML string value leniently (JSON-quoted or bare)."""
    value = raw.strip()
    if not value:
        return ""
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, str) else str(parsed)
    except json.JSONDecodeError:
        return value.strip("'\"")


def parse_client_secret_paths(path: Path) -> dict[str, str]:
    """Return client_secrets paths from config.toml keyed by app ("default" for [oauth])."""
    if not path.exists():
        return {}
    section = ""
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped.strip("[]")
            continue
        if "=" not in stripped:
            continue
        key, raw = stripped.split("=", 1)
        if key.strip() != "client_secrets":
            continue
        if section == "oauth":
            values["default"] = parse_toml_string(raw)
        elif section.startswith("oauth.apps."):
            values[section.removeprefix("oauth.apps.")] = parse_toml_string(raw)
    return values


@dataclass(frozen=True)
class ClientSecret:
    """A validated installed-app OAuth client secret, or the reason it is not one.

    The client_secret JSON is Google's shape; it is parsed once here so callers
    read fields instead of re-guarding the file."""

    ok: bool
    message: str = ""
    client_id: str = ""
    has_client_secret: bool = False
    redirect_uris: tuple[str, ...] = ()


def validate_client_secret(path: Path) -> ClientSecret:
    """Validate an installed-app OAuth client secret JSON file."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ClientSecret(ok=False, message=f"{path} does not exist")
    except json.JSONDecodeError as exc:
        return ClientSecret(ok=False, message=f"{path} is not valid JSON: {exc}")
    if not isinstance(data, dict):
        return ClientSecret(ok=False, message="client secret JSON must be an object")
    installed = data.get("installed")
    if not isinstance(installed, dict):
        return ClientSecret(ok=False, message="expected an installed-app OAuth JSON with an 'installed' object")
    missing = [key for key in ("client_id", "client_secret") if not installed.get(key)]
    if missing:
        return ClientSecret(ok=False, message=f"client secret JSON is missing: {', '.join(missing)}")
    redirects = installed.get("redirect_uris")
    return ClientSecret(
        ok=True,
        client_id=str(installed.get("client_id") or ""),
        has_client_secret=bool(installed.get("client_secret")),
        redirect_uris=tuple(redirects) if isinstance(redirects, list) else (),
    )


def destination_secret_path(home: Path, app_name: str) -> Path:
    """Return the in-home destination path for a (possibly app-named) client secret."""
    suffix = f"_{app_name}" if app_name else ""
    return home / f"client_secret{suffix}.json"


def copy_client_secret(source: Path, home: Path, app_name: str, *, copy_secret: bool) -> dict[str, Any]:
    """Validate a client secret and copy it into the home (chmod 600) unless referenced in place."""
    validation = validate_client_secret(source)
    if not validation.ok:
        return {"ok": False, "message": validation.message}
    if copy_secret:
        dest = destination_secret_path(home, app_name)
        home.mkdir(parents=True, exist_ok=True)
        if source.resolve() != dest.resolve():
            shutil.copyfile(source, dest)
        os.chmod(dest, 0o600)
    else:
        dest = source
    return {
        "ok": True,
        "source": str(source),
        "path": str(dest),
        "client_id": validation.client_id,
        "redirect_uris": list(validation.redirect_uris),
    }


def configured_client_secret(home: Path, app_name: str) -> dict[str, Any] | None:
    """Return the configured client secret record for an app, or None when unconfigured."""
    key = app_name or "default"
    secret_paths = parse_client_secret_paths(config_path(home))
    if key not in secret_paths:
        return None
    raw_path = secret_paths[key]
    if not raw_path:
        return None
    path = Path(raw_path).expanduser()
    validation = validate_client_secret(path)
    if not validation.ok:
        return {
            "status": "invalid",
            "path": str(path),
            "message": validation.message,
        }
    return {
        "status": "configured",
        "config": str(config_path(home)),
        "client_secret_path": str(path),
        "client_id": validation.client_id,
        "redirect_uris": list(validation.redirect_uris),
    }


def set_toml_value(text: str, table: str, key: str, value: str | int | list[str]) -> str:
    """Set key = value inside a TOML table, appending the table when absent."""
    lines = text.splitlines()
    header = f"[{table}]"
    quoted = json.dumps(value)
    key_line = f"{key} = {quoted}"
    start = -1
    end = len(lines)
    for i, line in enumerate(lines):
        if line.strip() == header:
            start = i
            break
    if start == -1:
        if lines and lines[-1].strip():
            lines.append("")
        lines.extend([header, key_line])
        return "\n".join(lines).rstrip() + "\n"
    for i in range(start + 1, len(lines)):
        stripped = lines[i].strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            end = i
            break
    for i in range(start + 1, end):
        stripped = lines[i].strip()
        if stripped.startswith(f"{key}") and "=" in stripped:
            lines[i] = key_line
            return "\n".join(lines).rstrip() + "\n"
    lines.insert(start + 1, key_line)
    return "\n".join(lines).rstrip() + "\n"


# Gmail charges 60 units to download a message, against 6,000 a minute for one person: 100
# messages a minute. Upstream msgvault still prices a download at 5, and its setting is a whole
# number where 1 is already 600 messages a minute, so 0, which it raises to its floor of 0.1: 60 a
# minute, measured 2026-11-16 on msgvault 0.22.0 with no refusal. The app ships the powerset-co
# fork (desktop/scripts/bundle-runtime.sh), which prices a download at 60 and reads 0 as "not
# set": about 95 a minute, measured 2026-11-17. One value keeps both under the quota.
GMAIL_RATE_LIMIT_QPS = 0


def write_msgvault_config(path: Path, client_secret_path: Path, app_name: str = "") -> None:
    """Point config.toml's [oauth] (or [oauth.apps.<name>]) client_secrets at the file, chmod 600."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    table = "oauth" if not app_name else f"oauth.apps.{app_name}"
    before = text
    text = set_toml_value(text, table, "client_secrets", str(client_secret_path))
    text = set_toml_value(text, "sync", "rate_limit_qps", GMAIL_RATE_LIMIT_QPS)
    # An unchanged config is left alone: a sync may be starting on it while an extra project is set up.
    if text != before:
        path.write_text(text, encoding="utf-8")
    os.chmod(path, 0o600)


def pace_gmail_sync(home: Path) -> None:
    """Set msgvault's Gmail pace in the home's config.toml, whatever it held before."""
    path = config_path(home)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    paced = set_toml_value(text, "sync", "rate_limit_qps", GMAIL_RATE_LIMIT_QPS)
    if paced != text:
        path.write_text(paced, encoding="utf-8")


# Gmail counts a person's quota per Google project, so the first sync of a mailbox reads through
# extra projects, each at its own 95 messages a minute (measured 2026-11-19: 94, 187, 266 and 717 a
# minute through 1, 2, 3 and 10 projects, no refusal). Daily syncs use the one main project.
# A fresh Google account may own 12 projects: the main one and these 11. Setup makes them one after
# another while the sync runs and stops when the sync ends or Google refuses another project.
GMAIL_QUOTA_APPS = tuple(f"quota{n}" for n in range(2, 13))
# An extra project takes about two minutes to set up; a sync shorter than a few of those gains nothing.
GMAIL_QUOTA_MIN_MESSAGES = 1000


def msgvault_has_quota_apps() -> bool:
    """True when the installed msgvault reads through quota apps (the powerset-co fork, 0.22.2 on)."""
    try:
        return subprocess.run(["msgvault", "add-quota-app", "--help"], capture_output=True, timeout=15).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def name_gmail_quota_apps(home: Path, apps: list[str]) -> None:
    """Name the extra OAuth apps msgvault's Gmail sync also reads through ([] for none).

    Each is named with where its client secret will be, before it exists: msgvault skips an app
    whose secret or sign-in is not there yet and looks again every 30 seconds, so the config is
    written once, before the sync, and an app set up during the sync joins it."""
    path = config_path(home)
    before = path.read_text(encoding="utf-8") if path.exists() else ""
    text = before
    for app in apps:
        text = set_toml_value(text, f"oauth.apps.{app}", "client_secrets", str(destination_secret_path(home, app)))
    if apps or "quota_apps" in text:
        text = set_toml_value(text, "sync", "quota_apps", apps)
    if text != before:
        path.write_text(text, encoding="utf-8")


GMAIL_DRAFTS_SOURCE_RE = re.compile(r"^\[\[gmail\.drafts\]\]\s*\n(?:(?!\[).*\n?)*?\s*source_id\s*=\s*(\d+)", re.MULTILINE)


def gmail_source_ids(home: Path) -> list[int]:
    """msgvault's ids for the home's Gmail mailboxes, `[]` when there is no archive yet."""
    path = db_path(home)
    if not path.exists():
        return []
    try:
        with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as con:
            rows = con.execute(
                "SELECT id FROM sources WHERE source_type IS NULL OR LOWER(source_type) = 'gmail' ORDER BY id"
            ).fetchall()
    except sqlite3.Error:
        return []
    return [int(row[0]) for row in rows]


def grant_gmail_drafts(home: Path) -> list[int]:
    """Let msgvault create reply drafts in every Gmail mailbox of the home; returns the ids added.

    msgvault refuses a draft (`draft_disabled`) until config.toml holds a `[[gmail.drafts]]`
    block for the mailbox's source id. It never sends; the app's chat asks before each draft.
    A block already there, enabled or not, is left as the user has it. msgvault's background
    process reads the blocks when it starts."""
    path = config_path(home)
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    granted = {int(source_id) for source_id in GMAIL_DRAFTS_SOURCE_RE.findall(text)}
    missing = [source_id for source_id in gmail_source_ids(home) if source_id not in granted]
    if not missing:
        return []
    blocks = "".join(f"\n[[gmail.drafts]]\nsource_id = {source_id}\nenabled = true\n" for source_id in missing)
    path.write_text((text.rstrip() + "\n" if text.strip() else "") + blocks, encoding="utf-8")
    return missing


def init_db(home: Path) -> dict[str, Any]:
    """Run `msgvault init-db` for the home and report the database path."""
    progress("Initializing msgvault database...")
    result = run_msgvault(["init-db"], home, timeout=120)
    if result.ok:
        progress("msgvault database ready.")
        return {"status": "ok", "path": str(db_path(home))}
    return {"status": "error", "path": str(db_path(home)), "message": command_error(result)}
