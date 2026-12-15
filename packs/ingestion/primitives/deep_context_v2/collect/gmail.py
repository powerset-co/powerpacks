"""Gmail messages for one candidate from the msgvault archive, opened read-only.

Rows are fetched by participation (sender or recipient) for each of the candidate's emails;
only the candidate's own words and the owner's own words are kept. Bodies are cut at quoted
history and windowed to head and tail; messages are ranked by signal, breadth across threads
first, and near-duplicates dropped.

Created: 2026-10-06
"""
from __future__ import annotations

import html
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from packs.ingestion.primitives.deep_context_v2.collect.bundle import EmailHeaders
from packs.ingestion.primitives.deep_context_v2.text_similarity import jaccard, shingles

SNIPPET_CHARS = 200
HEAD_CHARS = 300
TAIL_CHARS = 300
# Three fetched rows per kept message leaves room for per-thread ranking and dedup.
CANDIDATE_ROWS_PER_OUTPUT = 3
MAX_MESSAGE_RECIPIENTS = 200
NEARDUP_THRESHOLD = 0.6
QUOTE_CUT = re.compile(
    r"(?im)^\s*(on .{0,120}wrote:|-+\s*original message\s*-+|-+\s*forwarded message\s*-+|"
    r"from:\s.+|sent from my .+|get outlook for .+)\s*$"
)
SIGNAL_FEATURES = (
    (re.compile(r"\+?\d[\d().\-  ]{7,}\d"), 3),
    (
        re.compile(
            r"https?://|www\.|linkedin\.com/in/|github\.com/|"
            r"[a-z0-9-]+\.(?:com|io|co|org|net)\b",
            re.I,
        ),
        2,
    ),
    (re.compile(r"(?<![\w.])@[A-Za-z0-9_]{2,}"), 1),
    (
        re.compile(
            r"\b(?:co-?founder|founder|ceo|cto|coo|cfo|vp|head of|director|"
            r"principal|engineer|developer|manager|realtor|broker|partner|associate|"
            r"analyst|consultant|professor|lecturer|recruiter|designer|attorney|"
            r"architect|scientist)\b",
            re.I,
        ),
        2,
    ),
    (re.compile(r"\b(?:DRE|CalBRE|NMLS|License|Lic\.?)\s*#?\s*\d", re.I), 3),
    (
        re.compile(
            r"\b(?:at|@)\s+[A-Z][A-Za-z0-9&.\-]+"
            r"(?:\s+[A-Z][A-Za-z0-9&.\-]+)*"
        ),
        1,
    ),
)

PARTICIPANT_IDS_SQL = "SELECT id FROM participants WHERE LOWER(email_address) = ?"
_RECENT_SELECT = """
SELECT COALESCE(m.sent_at, m.received_at, m.internal_date) AS at,
       m.id AS message_id, m.conversation_id, c.source_conversation_id AS thread_id,
       LOWER(sp.email_address) AS sender_email, sp.display_name AS sender_name,
       m.subject, m.snippet, mb.body_text
"""
# The newest rows are picked from the message headers alone, then the bodies are read for those
# rows only. Joining message_bodies before the LIMIT read and sorted every body the person ever
# sent or received: 156 s of a 270 s collect on a 279k-message archive (2026-11-06).
_RECENT_SQL = """
, top AS (
SELECT COALESCE(m.sent_at, m.received_at, m.internal_date) AS at,
       m.id AS message_id, m.conversation_id, c.source_conversation_id AS thread_id,
       LOWER(sp.email_address) AS sender_email, sp.display_name AS sender_name,
       m.subject, m.snippet, m.source_message_id
FROM messages m
LEFT JOIN participants sp ON sp.id = m.sender_id
LEFT JOIN conversations c ON c.id = m.conversation_id
WHERE m.message_type = 'email'
  AND (m.deleted_at IS NULL OR m.deleted_at = '')
  AND (m.deleted_from_source_at IS NULL OR m.deleted_from_source_at = '')
  AND m.id IN (SELECT id FROM ids)
-- Content survives store rebuilds; physical row ids do not.
ORDER BY at DESC,
         COALESCE(sender_email, '') DESC,
         COALESCE(m.subject, '') DESC,
         COALESCE(m.snippet, '') DESC,
         COALESCE(c.source_conversation_id, '') DESC,
         COALESCE(m.source_message_id, '') DESC
LIMIT ?
)
SELECT top.at, top.message_id, top.conversation_id, top.thread_id,
       top.sender_email, top.sender_name, top.subject, top.snippet, mb.body_text
FROM top
LEFT JOIN message_bodies mb ON mb.message_id = top.message_id
ORDER BY top.at DESC,
         COALESCE(top.sender_email, '') DESC,
         COALESCE(top.subject, '') DESC,
         COALESCE(top.snippet, '') DESC,
         COALESCE(mb.body_text, '') DESC,
         COALESCE(top.thread_id, '') DESC,
         COALESCE(top.source_message_id, '') DESC
"""


@dataclass(frozen=True)
class EmailMessage:
    at: str  # "" when the source row had no timestamp
    sender: str
    from_role: str  # "contact" | "me"
    subject: str
    snippet: str  # the cleaned body; Gmail's preview line only when there is no body
    email_headers: EmailHeaders


@dataclass(frozen=True)
class EmailRankedMessage:
    rank: tuple[int, int, str]  # signal score, 1 if the candidate wrote it, timestamp
    message: EmailMessage


def person_messages(slots: str) -> str:
    """The prefix of every per-person query: the ids of the mail the person sent or received, each
    once (msgvault also files the sender as a 'from' recipient, and one person can be both To and
    Cc). Both halves are point lookups on the sender and participant indexes, materialized first,
    and the query body joins messages to them with CROSS JOIN so SQLite keeps that order. Left to
    its statistics it walked every email in a 273k-message archive for every person instead: 4.8 s
    for a person with one email, 10 hours a run (2026-11-05)."""
    return (f"WITH ids(id) AS MATERIALIZED (SELECT id FROM messages WHERE sender_id IN ({slots}) "
            f"UNION SELECT message_id FROM message_recipients WHERE participant_id IN ({slots})) ")


def open_msgvault(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{path.expanduser().resolve()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    con.text_factory = lambda raw: raw.decode("utf-8", errors="replace")
    return con


def account_emails(con: sqlite3.Connection) -> set[str]:
    """The owner's own addresses: every synced msgvault source."""
    accounts = set()
    for row in con.execute("SELECT LOWER(identifier) AS ident FROM sources").fetchall():
        if str(row["ident"] or "").strip():
            accounts.add(str(row["ident"]).strip())
    return accounts


def _participant_ids(con: sqlite3.Connection, email: str) -> list[int]:
    ids = []
    for row in con.execute(PARTICIPANT_IDS_SQL, (email.lower(),)).fetchall():
        ids.append(row["id"])
    return ids



def fetch_recent_rows(con: sqlite3.Connection, email: str, fetch_limit: int) -> list[sqlite3.Row]:
    """The newest `fetch_limit` emails the candidate sent or received, each once."""
    ids = _participant_ids(con, email)
    if not ids:
        return []
    slots = ",".join("?" for _ in ids)
    return con.execute(person_messages(slots) + _RECENT_SQL, (*ids, *ids, fetch_limit)).fetchall()


def count_messages_for(con: sqlite3.Connection, email: str, accounts: set[str]) -> int:
    """Uncapped count: mail the candidate sent, plus mail the owner sent to the candidate."""
    contact_ids = _participant_ids(con, email)
    if not contact_ids:
        return 0
    owner_ids: list[Any] = []
    if accounts:
        lowered = []
        for account in accounts:
            lowered.append(account.lower())
        lowered.sort()
        placeholders = ",".join("?" for _ in lowered)
        for row in con.execute(
            f"SELECT id FROM participants WHERE LOWER(email_address) IN ({placeholders})", lowered
        ).fetchall():
            owner_ids.append(row["id"])
    contact_slots = ",".join("?" for _ in contact_ids)
    senders = f"m.sender_id IN ({contact_slots})"
    params: list[Any] = [*contact_ids, *contact_ids, *contact_ids]
    if owner_ids:
        senders = f"({senders} OR m.sender_id IN ({','.join('?' for _ in owner_ids)}))"
        params.extend(owner_ids)
    sql = person_messages(contact_slots) + (
        "SELECT COUNT(*) AS n FROM ids CROSS JOIN messages m ON m.id = ids.id "
        "WHERE m.message_type='email' "
        "AND (m.deleted_at IS NULL OR m.deleted_at = '') "
        "AND (m.deleted_from_source_at IS NULL OR m.deleted_from_source_at = '') "
        f"AND {senders}"
    )
    return int(con.execute(sql, params).fetchone()["n"])


def thread_participant_rosters(con: sqlite3.Connection, emails: Sequence[str], max_threads: int) -> list[dict[str, Any]]:
    """Who was on the candidate's most recent threads: subject plus `name <email>` per recipient."""
    normalized = []
    for email in emails:
        normalized.append(email.lower())
    placeholders = ",".join("?" for _ in normalized)
    participant_ids = []
    for row in con.execute(f"SELECT id FROM participants WHERE LOWER(email_address) IN ({placeholders})", normalized):
        participant_ids.append(row[0])
    if not participant_ids:
        return []
    pid_slots = ",".join("?" for _ in participant_ids)
    conversations = con.execute(
        person_messages(pid_slots) + """
        SELECT m.conversation_id, MAX(COALESCE(m.sent_at, m.received_at, m.internal_date)) AS at,
               MAX(m.subject) AS subject
        FROM ids CROSS JOIN messages m ON m.id = ids.id
        WHERE m.message_type='email' AND m.conversation_id IS NOT NULL
        GROUP BY m.conversation_id ORDER BY at DESC LIMIT ?""",
        [*participant_ids, *participant_ids, max_threads],
    )
    threads: list[dict[str, Any]] = []
    for conversation_id, _at, subject in conversations:
        recipients = con.execute(
            """SELECT DISTINCT LOWER(p.email_address) AS email,
                      COALESCE(NULLIF(p.display_name, ''), NULLIF(mr.display_name, ''), '') AS name
               FROM messages m
               JOIN message_recipients mr ON mr.message_id = m.id
               JOIN participants p ON p.id = mr.participant_id
               WHERE m.conversation_id = ?""",
            (conversation_id,),
        )
        roster = []
        seen = set()
        for email, name in recipients:
            if email and email not in seen:
                seen.add(email)
                if name:
                    roster.append(f"{name} <{email}>")
                else:
                    roster.append(email)
        if roster:
            threads.append({"subject": (subject or "(no subject)")[:120], "participants": roster})
    return threads


def clean_text(value: object, limit: int | None = None) -> str:
    text = html.unescape(str(value or ""))
    text = re.sub(r"\s+", " ", text).strip()
    if limit is not None and 0 < limit < len(text):
        text = text[:limit]
    return text


def clean_body(value: object) -> str:
    """Keep the new message and its signature; drop quoted history; window to head and tail."""
    text = html.unescape(str(value or ""))
    cut = QUOTE_CUT.search(text)
    if cut:
        text = text[: cut.start()]
    lines = []
    for line in text.splitlines():
        if not line.lstrip().startswith(">"):
            lines.append(line)
    text = re.sub(r"\s+", " ", " ".join(lines)).strip()
    if not text:
        return ""
    if len(text) <= HEAD_CHARS + TAIL_CHARS:
        return text
    return f"{text[:HEAD_CHARS].strip()} … {text[-TAIL_CHARS:].strip()}"


def signal_score(text: str) -> int:
    """Signature and bio features, plus a small length bonus."""
    text = text or ""
    score = 0
    for pattern, weight in SIGNAL_FEATURES:
        if pattern.search(text):
            score += weight
    return score + min(len(text) // 200, 3)


def _ranked_order_key(ranked: EmailRankedMessage) -> tuple[int, int, str, str, str, str, str]:
    """Signal, role, time, then content to break ties."""
    message = ranked.message
    signal, role, at = ranked.rank
    return (signal, role, at, message.sender, message.subject, message.snippet, message.email_headers.render())


def select_emails(rows: list[sqlite3.Row], email: str, per_person: int, accounts: set[str],
                  headers: dict[int, EmailHeaders]) -> list[EmailMessage]:
    """The candidate's and the owner's own mail, thread leaders first, then the rest, near-duplicates dropped."""
    by_thread: dict[tuple[str, object], list[EmailRankedMessage]] = {}
    for index, row in enumerate(rows):
        sender = str(row["sender_email"] or "").strip()
        if sender == email:
            from_role = "contact"
        elif sender and sender in accounts:
            from_role = "me"
        else:
            continue  # a third party's message on a shared thread
        if row["body_text"]:
            text = clean_body(row["body_text"])
        else:
            text = clean_text(row["snippet"], SNIPPET_CHARS)
        if not text:
            continue
        at = str(row["at"] or "").strip()
        message = EmailMessage(at=at, sender=sender, from_role=from_role, subject=clean_text(row["subject"]),
                               snippet=text, email_headers=headers[row["message_id"]])
        if from_role == "contact":
            role_rank = 1
        else:
            role_rank = 0
        conversation_id = row["conversation_id"]
        # A message without a thread is its own bucket; `index` only makes the key unique.
        if conversation_id in (None, "", "None"):
            key = ("msg", index)
        else:
            key = ("thread", conversation_id)
        by_thread.setdefault(key, []).append(EmailRankedMessage((signal_score(text), role_rank, at), message))
    leaders = []
    rest = []
    for messages in by_thread.values():
        messages.sort(key=_ranked_order_key, reverse=True)
        leaders.append(messages[0])
        rest.extend(messages[1:])
    leaders.sort(key=_ranked_order_key, reverse=True)
    rest.sort(key=_ranked_order_key, reverse=True)
    kept: list[EmailMessage] = []
    kept_shingles: list[tuple[EmailHeaders, frozenset[str]]] = []
    for ranked in leaders + rest:
        if len(kept) >= per_person:
            break
        message_shingles = shingles(ranked.message.snippet)
        duplicate = False
        for prior_headers, prior in kept_shingles:
            if ranked.message.email_headers == prior_headers and jaccard(message_shingles, prior) >= NEARDUP_THRESHOLD:
                duplicate = True
                break
        if duplicate:
            continue
        kept.append(ranked.message)
        kept_shingles.append((ranked.message.email_headers, message_shingles))
    return kept


def recent_emails_for(con: sqlite3.Connection, email: str, per_person: int, accounts: set[str]) -> list[EmailMessage]:
    rows = fetch_recent_rows(con, email, per_person * CANDIDATE_ROWS_PER_OUTPUT)
    selected = [row for row in rows if row["sender_email"] == email or row["sender_email"] in accounts]
    recipients: dict[int, dict[str, set[str]]] = {row["message_id"]: {"to": set(), "cc": set(), "bcc": set()}
                                               for row in selected}
    # Only bounded candidate rows, in portable SQLite parameter batches; never the archive's full roster.
    message_ids = list(recipients)
    omitted: set[int] = set()
    own_addresses = sorted(accounts | {email})
    own_slots = ",".join("?" for _ in own_addresses)
    for start in range(0, len(message_ids), 500):
        ids = message_ids[start:start + 500]
        slots = ",".join("?" for _ in ids)
        for row in con.execute(
            f"""SELECT * FROM (
                SELECT mr.message_id, LOWER(mr.recipient_type) AS role, LOWER(p.email_address) AS email,
                       COALESCE(NULLIF(mr.display_name, ''), p.display_name) AS name,
                       ROW_NUMBER() OVER (PARTITION BY mr.message_id ORDER BY
                           CASE WHEN LOWER(p.email_address) IN ({own_slots}) THEN 0 ELSE 1 END,
                           LOWER(mr.recipient_type), LOWER(p.email_address),
                           COALESCE(NULLIF(mr.display_name, ''), p.display_name, '')) AS position
                FROM message_recipients mr JOIN participants p ON p.id = mr.participant_id
                WHERE mr.message_id IN ({slots}) AND LOWER(mr.recipient_type) IN ('to', 'cc', 'bcc')
                ) WHERE position <= ?""", [*own_addresses, *ids, MAX_MESSAGE_RECIPIENTS + 1]
        ):
            if row["position"] > MAX_MESSAGE_RECIPIENTS:
                omitted.add(row["message_id"])
                continue
            address = clean_text(row["email"])
            name = clean_text(row["name"])
            if address:
                recipients[row["message_id"]][row["role"]].add(f"{name} <{address}>" if name else address)
    headers = {}
    for row in selected:
        sender = clean_text(row["sender_email"])
        name = clean_text(row["sender_name"])
        roles = recipients[row["message_id"]]
        headers[row["message_id"]] = EmailHeaders(
            f"{name} <{sender}>" if name else sender,
            tuple(sorted(roles["to"])), tuple(sorted(roles["cc"])), tuple(sorted(roles["bcc"])),
            clean_text(row["thread_id"]), tuple(sorted(accounts)), row["message_id"] in omitted,
        )
    return select_emails(selected, email, per_person, accounts, headers)
