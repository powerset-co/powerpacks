"""Team presence and local support threads, sent through the shared agent relay."""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import time
import urllib.request
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from uuid import UUID

from packs.ingestion.primitives.common.jsonio import now_iso, write_json
from packs.powerset.primitives.agent_inbox import agent_inbox
from packs.powerset.primitives.agent_inbox.messages import SupportRequest
from packs.powerset.primitives.pull_runtime_keys import pull_runtime_keys as auth
from packs.shared.web import account

SENT = Path(".powerpacks/support/sent")
_LOG = logging.getLogger(__name__)
_LAST_REPORT_AT: dict[str, float] = {}
_WHATSAPP_JID_DIGITS = re.compile(r"^(\d+)")


def _whatsapp_accounts(root: Path) -> list[str]:
    session_db = root / ".powerpacks/messages/wacli/session.db"
    if not session_db.is_file():
        return []
    try:
        with sqlite3.connect(f"file:{session_db}?mode=ro", uri=True) as conn:
            rows = conn.execute("SELECT jid FROM whatsmeow_device WHERE jid IS NOT NULL").fetchall()
    except sqlite3.Error:
        return []
    out: list[str] = []
    for (raw,) in rows:
        match = _WHATSAPP_JID_DIGITS.match(str(raw or "").strip())
        if match:
            phone = f"+{match.group(1)}"
            if phone not in out:
                out.append(phone)
    return out


def _imessage_accounts(chat_db: Path | None = None) -> list[str]:
    db = chat_db or (Path.home() / "Library/Messages/chat.db")
    if not db.is_file():
        return []
    try:
        with sqlite3.connect(f"file:{db}?mode=ro", uri=True) as conn:
            rows = conn.execute(
                "SELECT DISTINCT account_login FROM chat WHERE account_login IS NOT NULL AND account_login != ''"
            ).fetchall()
    except sqlite3.Error:
        return []
    phones: list[str] = []
    emails: list[str] = []
    for (raw,) in rows:
        text = str(raw or "").strip()
        if text.startswith("P:"):
            val = text[2:].strip()
            if val and val not in phones:
                phones.append(val)
        elif text.startswith("E:"):
            val = text[2:].strip().lower()
            if val and val not in emails:
                emails.append(val)
    return phones or emails


def local_linked_accounts(root: Path, *, chat_db: Path | None = None) -> dict[str, list[str]]:
    """This Mac's locally linked Gmail addresses and WhatsApp/iMessage phone handles."""
    gmail: list[str] = []
    try:
        from packs.ingestion.primitives.accounts.accounts import MSGVAULT_HOME, stored_mailboxes
        gmail = [email.strip().lower() for email in stored_mailboxes(MSGVAULT_HOME) if email and email.strip()]
    except Exception:
        gmail = []
    return {
        "gmail": list(dict.fromkeys(gmail)),
        "whatsapp": _whatsapp_accounts(root),
        "imessage": _imessage_accounts(chat_db),
    }


def report_linked_accounts(
    root: Path,
    *,
    env_file: Path | None = None,
    min_interval_seconds: float = 0.0,
) -> dict | None:
    """Report this @powerset.co member's locally linked accounts to /v2/team/linked-accounts."""
    me = account.read(root)
    if not account.is_team(me.get("email")):
        return None
    key = str(root.resolve())
    now = time.monotonic()
    if min_interval_seconds > 0 and now - _LAST_REPORT_AT.get(key, 0.0) < min_interval_seconds:
        return None
    resolved_env = env_file or (root / ".env")
    payload = local_linked_accounts(root)
    if not any(payload.values()):
        return None
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        auth.api_base(resolved_env).rstrip("/") + "/v2/team/linked-accounts",
        data=body,
        method="PUT",
        headers={
            "Authorization": f"Bearer {auth.bearer_token(resolved_env)}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=10) as response:
        result = json.load(response)
    _LAST_REPORT_AT[key] = now
    return result


def members(root: Path, email: str) -> dict:
    env_file = root / ".env"
    reply = agent_inbox._request(auth.api_base(env_file), "/v2/agents/presence", auth.bearer_token(env_file))
    rows = []
    for row in reply["agents"]:
        if row["email"].lower() == email.lower():
            continue
        rows.append({"operator_id": row["operator_id"], "name": row["name"], "email": row["email"],
                     "last_seen_at": row.get("last_seen_at") or ""})
    return {"me": {"email": email}, "members": rows}


def leaderboard(root: Path) -> dict:
    """The @powerset.co Powerpacks source-linking leaderboard from the Powerset API."""
    try:
        report_linked_accounts(root, min_interval_seconds=300)
    except (SystemExit, Exception) as exc:
        _LOG.debug("Skipping linked-accounts report: %s", exc)
    env_file = root / ".env"
    return agent_inbox._request(auth.api_base(env_file), "/v2/team/leaderboard", auth.bearer_token(env_file))


def thread(root: Path, operator_id: str) -> dict:
    operator_id = str(UUID(operator_id))
    messages = []
    for path in (root / SENT).glob("*.json"):
        row = json.loads(path.read_text(encoding="utf-8"))
        if row["thread_id"] == operator_id:
            messages.append({"id": row["id"], "direction": "out", "text": row["text"], "at": row["created_at"]})
    for path in (root / ".powerpacks/inbox").glob("*.json"):
        row = json.loads(path.read_text(encoding="utf-8"))
        if row["kind"] == "support_result" and row["from"]["operator_id"] == operator_id:
            messages.append({"id": row["id"], "direction": "in", "text": row["payload"]["text"],
                             "at": row["created_at"]})
    messages.sort(key=lambda row: datetime.fromisoformat(row["at"].replace("Z", "+00:00")))
    return {"messages": messages}


def ask(root: Path, body: bytes) -> dict:
    form = json.loads(body)
    if not isinstance(form, dict) or not isinstance(form.get("operator_id"), str):
        raise ValueError("operator_id must be a uuid")
    operator_id = str(UUID(form["operator_id"]))
    text = form.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text must not be empty")
    request = SupportRequest.parse({"text": text, "thread_id": operator_id})
    sent = agent_inbox.send(root / ".env", operator_id, "support_request", asdict(request))
    write_json(root / SENT / f"{sent['id']}.json",
               {"id": sent["id"], **asdict(request), "created_at": now_iso()})
    return thread(root, operator_id)
