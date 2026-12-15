"""Connected message accounts, read live from each source's own store.

Nothing here keeps an account list. Every read goes to the store the source
tool owns, so the page can never disagree with it:

    Gmail     ~/.msgvault/msgvault.db  sources + sync_runs + messages (one row per account)
              sign-in: auth-check's per-account probe (msgvault verify, no mail download)
    iMessage  ~/Library/Messages/chat.db  message/handle counts, newest message
    WhatsApp  .powerpacks/messages/wacli/wacli.db  message/chat counts, newest message
    LinkedIn  discover/linkedin/Connections.csv  connection count; the file's age is its sync

Contact counts and the last import come from each discover manifest. An
expired Gmail sign-in is the 7-day grant of a Testing-status OAuth app lapsing.

`signed_in` is the one answer to which sources need no sign-in, read the same
way: setup takes the sources it names, and its Connect screen shows it. Only a
sign-in writes it (msgvault's tokens, macOS's Full Disk Access, wacli's link, the
sign-in browser's LinkedIn session).

Changelog:
  2026-12-11: `_imessage_account` reads `chat.db` through the same fresh child process as `_messages_readable` so granting Full Disk Access with "Later" no longer leaves Accounts reporting "Needs Full Disk Access."
  2026-11-04: shorter Gmail notes, one wording for every source's staleness; Accounts' card points to Scheduled tasks for a reconnect.
  2026-11-04: `signed_in` also names the mailboxes signed in now (`healthy_mailboxes`), so a refresh
              syncs those while an expired one waits for its reconnect instead of stopping all of Gmail.
  2026-11-04: `gmail_tokens`, so the server reuses a Gmail check until a sign-in writes a token;
              Accounts lists the mailboxes its sign-in check found instead of asking msgvault again.
  2026-10-13: `signed_in`, shared by setup and its Connect screen.
  2026-09-28: created for the local Accounts page.
"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

_REPO_ROOT = Path(__file__).resolve().parents[4]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from packs.ingestion.primitives.common.paths import (  # noqa: E402
    DEFAULT_DISCOVER_DIR,
    DEFAULT_MSGVAULT_DB,
    MESSAGES_OUT_DIR,
)
from packs.ingestion.primitives.discover.linkedin.connections import BROWSER_PROFILE  # noqa: E402
from packs.ingestion.primitives.discover.messages.chatdb import apple_timestamp_to_iso  # noqa: E402
from packs.ingestion.primitives.discover.messages.extract_imessage import DEFAULT_CHAT_DB  # noqa: E402
from packs.ingestion.primitives.setup.automations.chrome_profiles import has_cookie  # noqa: E402
from packs.ingestion.primitives.discover.messages.wacli import auth as wacli_auth  # noqa: E402
from packs.ingestion.primitives.discover.messages.wacli.paths import DEFAULT_STORE  # noqa: E402
from packs.ingestion.primitives.discover.messages.wacli.runtime import PrimitiveFailed  # noqa: E402
from packs.ingestion.primitives.discover.messages.wacli.store_db import whatsapp_epoch_to_iso  # noqa: E402
from packs.ingestion.primitives.imports.status import linkedin_connections_count  # noqa: E402
from packs.ingestion.primitives.setup.automations import msgvault_home  # noqa: E402
from packs.ingestion.primitives.setup.automations.accounts import check_account, stored_mailboxes  # noqa: E402

Source = Literal["gmail", "imessage", "whatsapp", "linkedin"]
Health = Literal["ok", "warning", "error", "off"]
# auth-check verdicts (setup/automations/accounts.py CHECK_BUCKETS).
SignIn = Literal["healthy", "missing_token", "reauthorization_required", "transient_error"]

# Staleness window follows the scheduled refresh frequency (daily -> 2d, weekly -> 9d, monthly -> 35d).
STALE_SYNC_DAYS = 2
STALE_DAYS_BY_FREQUENCY: dict[str, int] = {"daily": 2, "weekly": 9, "monthly": 35}
# LinkedIn has no sync: the user re-downloads Connections.csv now and then.
STALE_LINKEDIN_DAYS = 30

MSGVAULT_HOME = DEFAULT_MSGVAULT_DB.parent
# Reads Messages' count and newest date, or exits non-zero: run in a fresh child process
# (_messages_stats), because macOS caches a Full Disk Access denial per process until restart.
_MESSAGES_PROBE = (
    "import json, sqlite3, sys; "
    "row = sqlite3.connect(f'file:{sys.argv[1]}?mode=ro', uri=True)"
    ".execute('SELECT COUNT(*), MAX(date) FROM message').fetchone(); "
    "print(json.dumps(list(row)))"
)
IMESSAGE_MANIFEST = MESSAGES_OUT_DIR / "imessage.manifest.json"
WHATSAPP_MANIFEST = MESSAGES_OUT_DIR / "whatsapp.contacts.csv.manifest.json"
GMAIL_MANIFEST = DEFAULT_DISCOVER_DIR / "gmail" / "manifest.json"
LINKEDIN_EXPORT = DEFAULT_DISCOVER_DIR / "linkedin" / "Connections.csv"


@dataclass(frozen=True)
class Account:
    source: Source
    name: str
    health: Health
    note: str
    messages: int
    contacts: int
    latest_message_at: str | None
    last_sync_at: str | None


@dataclass(frozen=True)
class SignedIn:
    """Which sources need no sign-in, and Gmail's mailboxes (the Google app's owner first: it is
    the one that lets the others in). `gmail` is every mailbox signed in (the Connect screen's
    row); `healthy_mailboxes` are the ones signed in now, which setup syncs."""
    linkedin: bool
    gmail: bool
    imessage: bool
    whatsapp: bool
    mailboxes: tuple[str, ...]
    healthy_mailboxes: tuple[str, ...] = ()


ALL_SOURCES = ("linkedin", "gmail", "imessage", "whatsapp")


def signed_in(signins: dict[str, SignIn] | None = None, sources: tuple[str, ...] = ALL_SOURCES) -> SignedIn:
    """Each source's sign-in, read where it lives; only `sources` are read, the rest answer no
    (a LinkedIn-only setup run never touches msgvault or Messages). Gmail counts once every
    stored mailbox's sign-in is healthy now; setup syncs only `healthy_mailboxes`, since an
    expired one would open Google's consent mid-setup."""
    if "gmail" not in sources:
        signins = {}
    elif signins is None:
        signins = gmail_signins()
    owner = msgvault_home.load_setup_state(MSGVAULT_HOME).email.lower() if signins else ""
    mailboxes = tuple(sorted(signins, key=lambda email: email != owner))
    return SignedIn(
        linkedin="linkedin" in sources and _linkedin_session(),
        gmail=bool(signins) and all(state == "healthy" for state in signins.values()),
        imessage="imessage" in sources and _messages_readable(),
        whatsapp="whatsapp" in sources and _whatsapp_linked(),
        mailboxes=mailboxes,
        healthy_mailboxes=tuple(email for email in mailboxes if signins[email] == "healthy"),
    )


def _linkedin_session() -> bool:
    """The sign-in browser's LinkedIn session: an unexpired `li_at` cookie in its profile."""
    return has_cookie(BROWSER_PROFILE.expanduser() / "Default" / "Cookies", "linkedin.com", "li_at")


def _messages_stats() -> tuple[int, int | None] | None:
    """Messages count and newest Apple timestamp, read in a fresh child process: macOS answers a
    process once, so only a new one sees a permission granted since."""
    completed = subprocess.run([sys.executable, "-c", _MESSAGES_PROBE, str(DEFAULT_CHAT_DB)],
                               capture_output=True, text=True)
    if completed.returncode != 0:
        return None
    try:
        messages, latest = json.loads(completed.stdout)
    except (ValueError, TypeError):
        return None
    return int(messages), latest


def _messages_readable() -> bool:
    """Whether macOS lets Powerpacks read Messages (Full Disk Access), asked in a fresh child
    process: macOS answers a process once, so only a new one sees a permission granted since."""
    return _messages_stats() is not None


def _whatsapp_linked() -> bool:
    """wacli's link to the phone; before wacli is installed there is none."""
    try:
        return wacli_auth.auth_status(DEFAULT_STORE).authenticated
    except (PrimitiveFailed, OSError):
        return False


def gmail_tokens() -> tuple[tuple[str, int], ...]:
    """msgvault's saved Google tokens and when each was written. A sign-in writes one, so a
    change here means a Gmail check is out of date; nothing else reads a token's contents."""
    try:
        return tuple(sorted((token.name, token.stat().st_mtime_ns)
                            for token in (MSGVAULT_HOME / "tokens").glob("*.json")))
    except OSError:
        return ()


def read_accounts(signins: dict[str, SignIn] | None = None) -> list[Account]:
    """Every account. `signins` reuses earlier Gmail sign-in checks; None checks now."""
    return [*_gmail_accounts(signins), _imessage_account(), _whatsapp_account(), _linkedin_account()]


def gmail_signins(signins: dict[str, SignIn] | None = None) -> dict[str, SignIn]:
    """Probe the sign-in of every mailbox msgvault holds, unless the cached list still matches."""
    emails = stored_mailboxes(MSGVAULT_HOME)
    if signins is not None and signins.keys() == set(emails):
        return signins
    with ThreadPoolExecutor(max_workers=len(emails) or 1) as pool:
        checks = pool.map(lambda email: check_account(MSGVAULT_HOME, email, stored=True).status, emails)
    return dict(zip(emails, checks))


# ---------------------------------------------------------------- Gmail


@dataclass(frozen=True)
class _GmailRow:
    email: str
    messages: int
    latest_message_at: str | None
    last_sync_at: str | None
    last_run_status: str | None
    last_run_error: str | None


def _gmail_accounts(signins: dict[str, SignIn] | None) -> list[Account]:
    # A sign-in check names every mailbox msgvault held when it ran; each msgvault command
    # opens (and migrates) its whole database, which takes seconds on a large mailbox.
    if signins is None:
        signins = gmail_signins()
    emails = tuple(signins)
    if not emails:
        return [Account("gmail", "Gmail", "off", "Not connected", 0, 0, None, None)]
    rows = _gmail_rows(DEFAULT_MSGVAULT_DB, emails)
    contacts = _gmail_contacts()
    return [_gmail_account(row, signins[row.email.lower()], contacts.get(row.email.lower(), 0)) for row in rows]


def _gmail_rows(db: Path, emails: tuple[str, ...]) -> list[_GmailRow]:
    """Each mailbox's messages and last sync, from msgvault's database, for the mailboxes msgvault
    named (so the tables exist)."""
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
        conn.text_factory = lambda raw: raw.decode("utf-8", errors="replace")
        sources = conn.execute(
            "SELECT id, identifier, last_sync_at FROM sources WHERE source_type = 'gmail' "
            f"AND lower(identifier) IN ({','.join('?' * len(emails))}) ORDER BY identifier", emails
        ).fetchall()
        # Single covering-index pass over idx_messages_source for all mailboxes' counts, plus
        # one indexed newest-timestamp lookup per mailbox (avoids 30s+ table scans on 800k-row DBs).
        counts = dict(conn.execute("SELECT source_id, COUNT(*) FROM messages GROUP BY source_id").fetchall())
        has_source_sent_idx = bool(
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = 'idx_messages_source_sent_at'"
            ).fetchone()
        )
        # Prefer covering seek on idx_messages_source_sent_at(source_id, sent_at DESC) when present;
        # on older DBs before msgvault v0.22.3-powerset.1 runs, unary `+source_id` steers SQLite to
        # idx_messages_sent_at instead of full-scanning idx_messages_deleted.
        latest_sql = (
            "SELECT sent_at FROM messages WHERE source_id = ? AND sent_at IS NOT NULL "
            "ORDER BY sent_at DESC LIMIT 1"
            if has_source_sent_idx
            else "SELECT sent_at FROM messages WHERE +source_id = ? AND sent_at IS NOT NULL "
            "ORDER BY sent_at DESC LIMIT 1"
        )
        rows = []
        for source_id, email, last_sync_at in sources:
            messages = int(counts.get(source_id, 0))
            latest_row = conn.execute(latest_sql, (source_id,)).fetchone() if messages else None
            latest = latest_row[0] if latest_row else None
            run = conn.execute(
                "SELECT status, error_message FROM sync_runs WHERE source_id = ? ORDER BY started_at DESC LIMIT 1",
                (source_id,),
            ).fetchone()
            rows.append(_GmailRow(
                email=email,
                messages=messages,
                latest_message_at=_sqlite_iso(latest),
                last_sync_at=_sqlite_iso(last_sync_at),
                last_run_status=run[0] if run else None,
                last_run_error=run[1] if run else None,
            ))
    return rows


def _gmail_contacts() -> dict[str, int]:
    manifest = _read_json(GMAIL_MANIFEST)
    return {child["account_email"].lower(): child["contacts"] for child in manifest.get("children", [])}


def _gmail_account(row: _GmailRow, signin: SignIn, contacts: int) -> Account:
    health, note = _gmail_health(row, signin)
    return Account(
        source="gmail",
        name=row.email,
        health=health,
        note=note,
        messages=row.messages,
        contacts=contacts,
        latest_message_at=row.latest_message_at,
        last_sync_at=row.last_sync_at,
    )


def _gmail_health(row: _GmailRow, signin: SignIn) -> tuple[Health, str]:
    if signin == "reauthorization_required":
        return "error", "Sign-in expired"
    if signin == "missing_token":
        return "error", "Not signed in"
    if row.last_run_status == "failed":
        # Signed in, so it's the sync to retry, not the sign-in.
        return "warning", f"Last sync failed: {row.last_run_error or 'unknown error'}"
    stale_days = _stale_sync_days()
    if _days_since(row.last_sync_at) > stale_days:
        return "warning", f"No sync in the last {stale_days} days"
    if signin == "transient_error":
        return "warning", "Couldn't reach Google to check the sign-in."
    return "ok", "Up to date"


# ---------------------------------------------------------------- iMessage


def _imessage_account() -> Account:
    manifest = _read_json(IMESSAGE_MANIFEST)
    contacts = manifest.get("counts", {}).get("contacts", 0)
    imported_at = manifest.get("completed_at")
    stats = _messages_stats()
    if stats is None:
        return Account("imessage", "iMessage", "error", "Needs Full Disk Access.",
                       0, contacts, None, imported_at)
    messages, latest = stats
    health, note = _import_health(imported_at)
    return Account("imessage", "iMessage", health, note, messages, contacts,
                   apple_timestamp_to_iso(latest), imported_at)


# ---------------------------------------------------------------- WhatsApp


def _whatsapp_account() -> Account:
    db = DEFAULT_STORE / "wacli.db"
    if not db.exists():
        return Account("whatsapp", "WhatsApp", "off", "Not connected", 0, 0, None, None)
    manifest = _read_json(WHATSAPP_MANIFEST)
    with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
        messages, latest = conn.execute("SELECT COUNT(*), MAX(ts) FROM messages").fetchone()
    imported_at = manifest.get("completed_at")
    if not _whatsapp_linked() or not manifest.get("auth", {}).get("authenticated_after", True):
        health, note = "error", "WhatsApp unlinked this Mac. Link it again on Accounts."
    else:
        health, note = _import_health(imported_at)
    return Account(
        source="whatsapp",
        name="WhatsApp",
        health=health,
        note=note,
        messages=messages,
        contacts=manifest.get("counts", {}).get("contacts", 0),
        latest_message_at=whatsapp_epoch_to_iso(latest),
        last_sync_at=imported_at,
    )


# ---------------------------------------------------------------- LinkedIn


def _linkedin_account() -> Account:
    """The Connections.csv export: its connection count, and its age from when it
    was saved here. LinkedIn has no live store, so "last sync" is the export."""
    if not LINKEDIN_EXPORT.exists():
        return Account("linkedin", "LinkedIn", "off", "No Connections.csv yet.", 0, 0, None, None)
    saved_at = datetime.fromtimestamp(LINKEDIN_EXPORT.stat().st_mtime, timezone.utc).isoformat()
    age = _days_since(saved_at)
    if not _linkedin_session():
        health, note = "error", "LinkedIn signed out. Sign in again to keep connections in sync."
    elif age > STALE_LINKEDIN_DAYS:
        health, note = "warning", f"No sync in the last {int(age)} days"
    else:
        health, note = "ok", "Up to date"
    return Account("linkedin", "LinkedIn", health, note, 0, linkedin_connections_count(LINKEDIN_EXPORT),
                   None, saved_at)


# ---------------------------------------------------------------- shared


def _stale_sync_days() -> int:
    from packs.ingestion.primitives.refresh.daily import read_settings

    settings = read_settings(Path.cwd())
    if not settings.enabled:
        return STALE_SYNC_DAYS
    return STALE_DAYS_BY_FREQUENCY.get(settings.frequency, STALE_SYNC_DAYS)


def _import_health(imported_at: str | None) -> tuple[Health, str]:
    if imported_at is None:
        return "off", "Not imported yet"
    stale_days = _stale_sync_days()
    if _days_since(imported_at) > stale_days:
        return "warning", f"No sync in the last {stale_days} days"
    return "ok", "Up to date"


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text()) if path.exists() else {}


def _sqlite_iso(value: str | None) -> str | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace(" ", "T"))
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).isoformat()


def _days_since(iso: str | None) -> float:
    if iso is None:
        return float("inf")
    moment = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return (datetime.now(timezone.utc) - moment).total_seconds() / 86_400


if __name__ == "__main__":
    print(json.dumps([asdict(account) for account in read_accounts()], indent=2))
