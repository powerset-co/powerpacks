#!/usr/bin/env python3
"""Read-only, index-backed msgvault research & inbox mining primitive.

Supports reusable presets (`lps`, `recruiting`, `job-hunting`, `angels-founders`, `custom`)
for 3-stage grounded research over local Gmail archives in `msgvault.db`:

  1. `discover` — Multi-pass FTS5 + domain recall, cross-account RFC-822 dedup,
     automated-sender filtering, and ranked candidate threads/contacts.
  2. `threads`  — Compact, quote-stripped, token-budgeted thread bundles for agent reading.
  3. `build`    — Exact deduplicated `Sent + Received + Other shared = Total unique` math,
     clickable Gmail deep-links (`#all/<source_message_id>` & `#search/rfc822msgid`),
     CSV + Markdown audit report generation, and hard citation verification.
  4. `verify`   — Re-verify any generated JSON/CSV against `msgvault.db`.
  5. `presets`  — Inspect built-in presets, query packs, and output schemas.

Always opens `msgvault.db` strictly read-only (`mode=ro`) with tolerant UTF-8 decoding.
No LLM calls, no network calls, no spend.
"""
from __future__ import annotations

import argparse
import csv
import dataclasses
import json
import os
import re
import sqlite3
import sys
import time
import urllib.parse
from collections import defaultdict
from pathlib import Path
from typing import Any

# Common consumer/free email domains (excluded from organization-domain grouping)
PERSONAL_DOMAINS: frozenset[str] = frozenset({
    "gmail.com", "googlemail.com", "yahoo.com", "ymail.com", "hotmail.com",
    "outlook.com", "live.com", "msn.com", "icloud.com", "me.com", "mac.com",
    "aol.com", "proton.me", "protonmail.com", "pm.me", "hey.com", "fastmail.com",
    "zoho.com", "comcast.net", "verizon.net", "att.net", "sbcglobal.net",
})

# Automated / bulk / transactional senders filtered from candidate discovery
DEFAULT_AUTO_SENDER_RE = re.compile(
    r"(no-?reply|noreply|donotreply|do-not-reply|notifications?@|newsletter|"
    r"mailer-daemon|postmaster|bounces?@|automated|calendar-notification|"
    r"digest@|marketing@|billing@|receipts?@|invoices?@|support@|hello@|"
    r"news@|press@|alerts?@|invitations@linkedin|messages-noreply@|dmarc|"
    r"unsubscribe@|updates@|info@|events@|@substack\.com$|@beehiiv\.com$|"
    r"@mailchimp\.|@sendgrid\.|@amazonses\.|@docs\.google\.com$|"
    r"@calendar\.google\.com$|@github\.com$|@linkedin\.com$|@stripe\.com$|"
    r"@docusign\.|@dropbox\.com$|@calendly\.com$|@zoom\.us$|@slack\.com$|"
    r"@linear\.app$|@notion\.so$|@figma\.com$|@vercel\.com$|@cloudflare\.com$|"
    r"@amazon\.com$|@uber\.com$|@airbnb\.com$|@doordash\.com$|@instacart\.com$|"
    r"@delta\.com$|@united\.com$|@aa\.com$|@southwest\.com$|@netflix\.com$|"
    r"@spotify\.com$|@apple\.com$|@chase\.com$|@americanexpress\.com$|"
    r"@fidelity\.com$|@schwab\.com$|@vanguard\.com$)",
    re.IGNORECASE,
)

EXCLUDED_LABEL_NAMES: frozenset[str] = frozenset({"DRAFT", "DRAFTS", "SPAM", "TRASH"})


@dataclasses.dataclass(frozen=True)
class Preset:
    name: str
    title: str
    description: str
    queries: tuple[tuple[str, str], ...]
    domain_regex: str
    strong_tags: tuple[str, ...]
    relationship_taxonomy: tuple[str, ...]
    columns: tuple[str, ...]
    extra_fields: tuple[tuple[str, str], ...]  # (entity_json_key, csv_column_name)
    exclusion_guidance: str


PRESETS: dict[str, Preset] = {
    "lps": Preset(
        name="lps",
        title="LP & Institutional Fundraising Outreach",
        description=(
            "Mine LPs, family offices, endowments, fund-of-funds, pensions, sovereigns, "
            "LP introducers, historical pass/defer decisions, and fund counsel/admin "
            "(matches the 21-column Master LP Outreach schema)."
        ),
        queries=(
            (
                "lp_explicit",
                '"limited partner" OR "limited partners" OR "LP update" OR "LP letter" '
                'OR "LP outreach" OR "LP list" OR "anchor LP" OR "potential LP" OR "prospective LP"',
            ),
            (
                "fundraising",
                'fundraise OR fundraising OR "fund I" OR "fund II" OR "fund III" '
                'OR "fund 1" OR "fund 2" OR "fund 3" OR "emerging manager" '
                'OR "first close" OR "final close" OR "growth fund"',
            ),
            (
                "lp_institution",
                '"family office" OR "fund of funds" OR endowment OR "sovereign wealth" '
                'OR pension OR foundation OR "institutional investor" OR "capital call" '
                'OR "subscription agreement" OR "sub docs" OR "side letter" OR LPA OR "K-1" OR PPM',
            ),
            (
                "diligence_materials",
                '"data room" OR dataroom OR "fund deck" OR "pitch deck" '
                'OR "quarterly update" OR "investor update" OR "co-invest" OR SPV',
            ),
            (
                "lp_token",
                "LP OR LPs",
            ),
        ),
        domain_regex=(
            r"(cap(ital)?|ventures?|partners?|fund|vc|invest|holdings?|equity|"
            r"asset|wealth|endow|family|trust|foundation|mgmt|management|advis|"
            r"pension|sovereign|allocation)\b"
        ),
        strong_tags=("lp_explicit", "fundraising", "lp_institution"),
        relationship_taxonomy=(
            "Existing investor / representative",
            "Fund outreach / discussion",
            "Potential LP / introduction",
            "Introducer / support",
            "Adviser / counsel",
            "Adviser / fund admin",
        ),
        columns=(
            "Group / individual",
            "Quick summary",
            "Invested in any vehicle?",
            "People — email totals",
            "Total unique emails",
            "Sent by owner",
            "Received from contacts",
            "Latest email",
            "Relationship",
            "Funds mentioned",
            "Invested funds — existing list",
            "Historical decisions",
            "Contact interactions (summed)",
            "Other shared emails",
            "First email",
            "Email addresses",
            "Source evidence",
            "Type",
            "Latest relevant interaction",
            "Interaction / current context",
            "Next step",
        ),
        extra_fields=(
            ("invested", "Invested in any vehicle?"),
            ("funds", "Funds mentioned"),
            ("invested_funds", "Invested funds — existing list"),
            ("decisions", "Historical decisions"),
        ),
        exclusion_guidance=(
            "Exclude inbound startup founder pitches, AngelList child-fund/scout deal alerts, "
            "personal real-estate escrow/wire emails, consumer banking/cards, hotel/travel receipts, "
            "recruiting blasts, secondary-broker spam, and personal angel investments unless relevant."
        ),
    ),
    "recruiting": Preset(
        name="recruiting",
        title="Recruiting & Hiring Pipeline",
        description=(
            "Mine candidates you sourced or interviewed, warm referrals, external recruiters/agencies, "
            "interview feedback, offers, and pass/decline decisions."
        ),
        queries=(
            (
                "candidate_sourcing",
                '"founding engineer" OR "head of engineering" OR "VP of engineering" '
                'OR "staff engineer" OR "principal engineer" OR "candidate shortlist" '
                'OR "hiring for" OR "open role" OR "job description"',
            ),
            (
                "interviews_offers",
                '"technical screen" OR "onsite" OR "final round" OR "offer letter" '
                'OR "reference check" OR "backchannel" OR "interview feedback" '
                'OR "debrief" OR "take-home" OR "work trial"',
            ),
            (
                "referrals_recruiting",
                'resume OR CV OR "warm intro" OR "great candidate" OR "referring" '
                'OR "referral" OR recruiter OR recruiting OR "executive search" '
                'OR "talent partner" OR "comp expectations" OR "equity package"',
            ),
        ),
        domain_regex=r"(recruit|talent|search|staffing|headhunt|people|hiring)\b",
        strong_tags=("candidate_sourcing", "interviews_offers"),
        relationship_taxonomy=(
            "Active candidate",
            "Past candidate / interviewed",
            "Warm referral / prospect",
            "Referrer / introducer",
            "External recruiter / agency",
            "Hired / team member",
        ),
        columns=(
            "Group / individual",
            "Quick summary",
            "Role / level",
            "Stage / outcome",
            "People — email totals",
            "Total unique emails",
            "Sent by owner",
            "Received from contacts",
            "Latest email",
            "Relationship",
            "Source / referrer",
            "Historical decisions",
            "Contact interactions (summed)",
            "Other shared emails",
            "First email",
            "Email addresses",
            "Source evidence",
            "Type",
            "Latest relevant interaction",
            "Interaction / current context",
            "Next step",
        ),
        extra_fields=(
            ("role", "Role / level"),
            ("stage", "Stage / outcome"),
            ("referrer", "Source / referrer"),
            ("decisions", "Historical decisions"),
        ),
        exclusion_guidance=(
            "Distinguish candidates you are hiring FROM inbound recruiters pitching roles to you "
            "(put those in `job-hunting`). Exclude automated ATS receipts, job-board digests, "
            "and cold recruiting-agency sales spam with no reply."
        ),
    ),
    "job-hunting": Preset(
        name="job-hunting",
        title="Job Hunting & Career Outreach",
        description=(
            "Mine roles pitched to you or explored, companies interviewed with, hiring managers, "
            "external recruiters/talent partners, compensation/equity discussions, and pass/decline history."
        ),
        queries=(
            (
                "inbound_roles",
                '"founding engineer" OR "head of eng" OR "head of engineering" '
                'OR "VP of engineering" OR "director of engineering" OR "staff engineer" '
                'OR "founding team" OR "engineering leader" OR "CTO" OR "co-founder"',
            ),
            (
                "job_search",
                '"job search" OR "next role" OR "next step" OR "new opportunity" '
                'OR "exploring opportunities" OR "open to chatting" OR "interview process" '
                'OR "onsite" OR "offer letter" OR "job offer" OR "compensation" OR "equity package"',
            ),
            (
                "recruiters_vc_talent",
                '"talent partner" OR "executive search" OR "portfolio companies" '
                'OR "Series A" OR "Series B" OR "Series C" OR "Pre-Seed" OR "Seed"'
                ' OR "Kleiner" OR "Sequoia" OR "General Catalyst" OR "a16z"',
            ),
        ),
        domain_regex=r"(recruit|talent|search|staffing|ventures?|capital|partners?|vc)\b",
        strong_tags=("inbound_roles", "job_search"),
        relationship_taxonomy=(
            "Interviewed / active process",
            "Hiring manager / founder outreach",
            "External recruiter / agency",
            "VC talent partner",
            "Warm intro / referral",
            "Cold inbound (unreplied)",
        ),
        columns=(
            "Group / individual",
            "Quick summary",
            "Role / title",
            "Stage / outcome",
            "People — email totals",
            "Total unique emails",
            "Sent by owner",
            "Received from contacts",
            "Latest email",
            "Relationship",
            "Comp / stage details",
            "Historical decisions",
            "Contact interactions (summed)",
            "Other shared emails",
            "First email",
            "Email addresses",
            "Source evidence",
            "Type",
            "Latest relevant interaction",
            "Interaction / current context",
            "Next step",
        ),
        extra_fields=(
            ("role", "Role / title"),
            ("stage", "Stage / outcome"),
            ("comp_details", "Comp / stage details"),
            ("decisions", "Historical decisions"),
        ),
        exclusion_guidance=(
            "Separate real two-way career conversations from unreplied cold blasts. "
            "Exclude candidates YOU were recruiting for your own company, startup deal pitches, "
            "and automated LinkedIn/job-board digests."
        ),
    ),
    "angels-founders": Preset(
        name="angels-founders",
        title="Angel Investing & Founder Deal Flow",
        description=(
            "Mine startup founders pitching or sending investor updates, SAFEs/priced rounds, "
            "co-investors, portfolio exits, and check/pass decisions."
        ),
        queries=(
            (
                "deal_pitches",
                '"seed round" OR "pre-seed" OR "Series A" OR "raising a" OR "pitch deck" '
                'OR "investor memo" OR "check size" OR "allocation" OR "lead investor"',
            ),
            (
                "angel_docs_updates",
                'SAFE OR "investor update" OR "quarterly update" OR "monthly update" '
                'OR "cap table" OR "pro rata" OR "pro-rata" OR "SPV" OR "syndicate" '
                'OR "wire instructions" OR "accredited investor" OR AIQ',
            ),
        ),
        domain_regex=r"(ventures?|capital|vc|angels?|labs?|ai)\b",
        strong_tags=("deal_pitches", "angel_docs_updates"),
        relationship_taxonomy=(
            "Portfolio company / invested",
            "Active deal / diligence",
            "Passed deal",
            "Co-investor / syndicate",
            "Founder introducer",
            "Deal counsel / admin",
        ),
        columns=(
            "Group / individual",
            "Quick summary",
            "Invested?",
            "Stage / round",
            "People — email totals",
            "Total unique emails",
            "Sent by owner",
            "Received from contacts",
            "Latest email",
            "Relationship",
            "Co-investors / introducer",
            "Historical decisions",
            "Contact interactions (summed)",
            "Other shared emails",
            "First email",
            "Email addresses",
            "Source evidence",
            "Type",
            "Latest relevant interaction",
            "Interaction / current context",
            "Next step",
        ),
        extra_fields=(
            ("invested", "Invested?"),
            ("stage", "Stage / round"),
            ("coinvestors", "Co-investors / introducer"),
            ("decisions", "Historical decisions"),
        ),
        exclusion_guidance=(
            "Exclude LP fundraising for your own fund (use `lps`), consumer/escrow wire emails, "
            "crowdfunding blasts (StartEngine, Gust), and SaaS vendor emails."
        ),
    ),
    "custom": Preset(
        name="custom",
        title="Custom Topic Inbox Research",
        description=(
            "Mine any ad-hoc topic, community, alumni network, or theme (e.g. Iran Math & Science "
            "Olympiad, AI infra researchers, customer discovery) via `--query` and `--domains-regex`."
        ),
        queries=(),
        domain_regex="",
        strong_tags=(),
        relationship_taxonomy=(
            "Direct contact / active",
            "Warm intro / referral",
            "Mentioned / indirect",
            "Community / organizer",
            "Adviser / collaborator",
        ),
        columns=(
            "Group / individual",
            "Quick summary",
            "Relevance / fit",
            "People — email totals",
            "Total unique emails",
            "Sent by owner",
            "Received from contacts",
            "Latest email",
            "Relationship",
            "Key signals / tags",
            "Historical decisions",
            "Contact interactions (summed)",
            "Other shared emails",
            "First email",
            "Email addresses",
            "Source evidence",
            "Type",
            "Latest relevant interaction",
            "Interaction / current context",
            "Next step",
        ),
        extra_fields=(
            ("relevance", "Relevance / fit"),
            ("signals", "Key signals / tags"),
            ("decisions", "Historical decisions"),
        ),
        exclusion_guidance=(
            "Pass one or more `--query` FTS5 expressions (and optional `--domains-regex`) tailored "
            "to your topic. Filter newsletters, automated alerts, and off-topic keyword collisions."
        ),
    ),
}


def resolve_db_path(explicit: str | None = None) -> Path:
    """Resolve local msgvault.db path cleanly without creating or mutating anything."""
    if explicit:
        return Path(explicit).expanduser().resolve()
    env_home = os.environ.get("MSGVAULT_HOME", "").strip()
    if env_home:
        cand = Path(env_home).expanduser() / "msgvault.db"
        if cand.exists():
            return cand.resolve()
    try:
        from packs.ingestion.primitives.setup.automations.msgvault_home import (
            db_path as mv_db_path,
            default_home,
        )

        cand = mv_db_path(default_home())
        if cand.exists():
            return cand.resolve()
    except Exception:
        pass
    return Path.home() / ".msgvault" / "msgvault.db"


def connect_ro(db_path: Path) -> sqlite3.Connection:
    """Open msgvault.db strictly read-only with tolerant UTF-8 decoding."""
    if not db_path.exists():
        raise FileNotFoundError(f"msgvault database not found: {db_path}")
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.text_factory = lambda b: b.decode("utf-8", errors="replace") if isinstance(b, (bytes, bytearray)) else b
    return con


def _table_columns(con: sqlite3.Connection, table: str) -> set[str]:
    return {str(r[1]).lower() for r in con.execute(f"PRAGMA table_info({table})")}


def _has_table(con: sqlite3.Connection, name: str) -> bool:
    row = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type IN ('table','view') AND name = ?",
        (name,),
    ).fetchone()
    return row is not None


def gmail_all_url(account: str, source_message_id: str) -> str:
    if not account or not source_message_id:
        return ""
    return (
        f"https://mail.google.com/mail/u/?authuser={urllib.parse.quote(account, safe='')}"
        f"#all/{urllib.parse.quote(source_message_id, safe='')}"
    )


def gmail_rfc_url(account: str, rfc822_message_id: str) -> str:
    clean = (rfc822_message_id or "").strip().strip("<>")
    if not account or not clean:
        return ""
    q = urllib.parse.quote(f"rfc822msgid:{clean}", safe="")
    return f"https://mail.google.com/mail/u/?authuser={urllib.parse.quote(account, safe='')}#search/{q}"


def _dedup_key(rfc822_message_id: str | None, source_message_id: str | None, msg_id: int) -> str:
    rfc = (rfc822_message_id or "").strip().lower()
    if rfc:
        return rfc
    smid = (source_message_id or "").strip()
    if smid:
        return f"src:{smid}"
    return f"id:{msg_id}"


def _load_archive_meta(con: sqlite3.Connection, own_override: set[str] | None = None) -> dict[str, Any]:
    msg_cols = _table_columns(con, "messages")
    mr_cols = _table_columns(con, "message_recipients") if _has_table(con, "message_recipients") else set()
    p_cols = _table_columns(con, "participants") if _has_table(con, "participants") else set()

    sources = []
    own_emails: set[str] = set(own_override or set())
    if _has_table(con, "sources"):
        for sid, stype, ident, last_sync in con.execute(
            "SELECT id, COALESCE(source_type,'gmail'), COALESCE(identifier,''), COALESCE(last_sync_at,'') FROM sources ORDER BY id"
        ):
            sources.append({"id": sid, "type": stype, "identifier": ident, "last_sync_at": last_sync})
            if ident and "@" in ident:
                own_emails.add(ident.strip().lower())

    excluded_label_ids: list[int] = []
    if _has_table(con, "labels"):
        for lid, lname in con.execute("SELECT id, name FROM labels"):
            if (lname or "").strip().upper() in EXCLUDED_LABEL_NAMES:
                excluded_label_ids.append(int(lid))

    total_msgs, min_dt, max_dt = con.execute(
        "SELECT COUNT(*), MIN(sent_at), MAX(sent_at) FROM messages WHERE deleted_at IS NULL AND sent_at IS NOT NULL"
    ).fetchone()

    return {
        "msg_cols": msg_cols,
        "mr_cols": mr_cols,
        "p_cols": p_cols,
        "sources": sources,
        "own_emails": own_emails,
        "excluded_label_ids": excluded_label_ids,
        "total_messages": int(total_msgs or 0),
        "min_sent_at": (min_dt or "")[:10],
        "max_sent_at": (max_dt or "")[:10],
        "has_fts": _has_table(con, "messages_fts"),
        "has_bodies": _has_table(con, "message_bodies"),
    }


def _account_expr(msg_cols: set[str]) -> str:
    if "account_address" in msg_cols:
        return "COALESCE(NULLIF(m.account_address, ''), s.identifier, '')"
    return "COALESCE(s.identifier, '')"


def _rfc_expr(msg_cols: set[str]) -> str:
    return "COALESCE(m.rfc822_message_id, '')" if "rfc822_message_id" in msg_cols else "''"


def _is_from_me_expr(msg_cols: set[str]) -> str:
    return "COALESCE(m.is_from_me, 0)" if "is_from_me" in msg_cols else "0"


def _excluded_msg_ids_for(con: sqlite3.Connection, msg_ids: list[int], excluded_label_ids: list[int]) -> set[int]:
    if not msg_ids or not excluded_label_ids or not _has_table(con, "message_labels"):
        return set()
    excluded: set[int] = set()
    ph_l = ",".join("?" * len(excluded_label_ids))
    chunk = 400
    for i in range(0, len(msg_ids), chunk):
        sub = msg_ids[i : i + chunk]
        ph_m = ",".join("?" * len(sub))
        for (mid,) in con.execute(
            f"SELECT DISTINCT message_id FROM message_labels WHERE label_id IN ({ph_l}) AND message_id IN ({ph_m})",
            excluded_label_ids + sub,
        ):
            excluded.add(int(mid))
    return excluded


def strip_quoted_body(text: str, max_chars: int = 1200) -> str:
    """Strip deep quote chains & normalize whitespace while preserving the fresh message content."""
    if not text:
        return ""
    clean = text.replace("\r\n", "\n").replace("\r", "\n")
    lines_out: list[str] = []
    for line in clean.splitlines():
        stripped = line.strip()
        if stripped.startswith(">"):
            continue
        if re.match(r"^On .+ wrote:\s*$", stripped):
            break
        if re.match(r"^-{3,}\s*Original Message\s*-{3,}$", stripped, re.I):
            break
        lines_out.append(line.rstrip())
    joined = re.sub(r"\n{3,}", "\n\n", "\n".join(lines_out)).strip()
    if not joined:
        # Fallback to first non-empty lines if entire message was a forward/quote
        joined = re.sub(r"\n{3,}", "\n\n", clean).strip()
    if len(joined) > max_chars:
        return joined[:max_chars].rstrip() + "\n...[truncated]"
    return joined


def cmd_presets(args: argparse.Namespace) -> int:
    payload = [
        {
            "name": p.name,
            "title": p.title,
            "description": p.description,
            "queries": [{"tag": t, "fts": q} for t, q in p.queries],
            "domain_regex": p.domain_regex,
            "relationship_taxonomy": list(p.relationship_taxonomy),
            "columns": list(p.columns),
            "exclusion_guidance": p.exclusion_guidance,
        }
        for p in PRESETS.values()
    ]
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        for p in PRESETS.values():
            print(f"- {p.name:16s} | {p.title}")
            print(f"    {p.description}")
            print(f"    queries={len(p.queries)}, columns={len(p.columns)}")
    return 0


def run_discover(
    db_path: Path,
    preset_name: str = "lps",
    extra_queries: list[str] | None = None,
    domains_regex: str | None = None,
    exclude_domains: set[str] | None = None,
    own_emails_override: set[str] | None = None,
    after: str | None = None,
    before: str | None = None,
    max_per_query: int = 2500,
    max_domain_contacts: int = 120,
    limit_threads: int = 150,
    limit_contacts: int = 200,
    include_automated: bool = False,
) -> dict[str, Any]:
    t0 = time.monotonic()
    if preset_name not in PRESETS:
        raise ValueError(f"Unknown preset: {preset_name!r}. Choose from {sorted(PRESETS)}")
    preset = PRESETS[preset_name]

    queries: list[tuple[str, str]] = list(preset.queries)
    for idx, q in enumerate(extra_queries or [], start=1):
        if q.strip():
            queries.append((f"custom_{idx}", q.strip()))

    dom_pattern_str = domains_regex if domains_regex is not None else preset.domain_regex
    dom_re = re.compile(dom_pattern_str, re.IGNORECASE) if dom_pattern_str else None
    excl_doms = {d.strip().lower() for d in (exclude_domains or set()) if d.strip()}

    con = connect_ro(db_path)
    try:
        meta = _load_archive_meta(con, own_emails_override)
        own_emails: set[str] = meta["own_emails"]
        msg_cols = meta["msg_cols"]
        mr_cols = meta["mr_cols"]
        acct_expr = _account_expr(msg_cols)
        rfc_expr = _rfc_expr(msg_cols)
        from_me_expr = _is_from_me_expr(msg_cols)

        date_clauses = ["m.deleted_at IS NULL", "m.sent_at IS NOT NULL"]
        date_params: list[Any] = []
        if after:
            date_clauses.append("m.sent_at >= ?")
            date_params.append(after)
        if before:
            date_clauses.append("m.sent_at <= ?")
            date_params.append(before + "T23:59:59Z" if len(before) == 10 else before)
        where_date = " AND ".join(date_clauses)

        # 1) Multi-pass FTS5 query recall (bounded per query for fast scaling on 200k+ DBs)
        matched_tags: dict[int, set[str]] = defaultdict(set)
        query_hits: dict[str, dict[str, Any]] = {}
        if meta["has_fts"] and queries:
            for tag, fts_q in queries:
                qt0 = time.monotonic()
                try:
                    rows = con.execute(
                        f"""
                        SELECT m.id
                        FROM messages m
                        JOIN messages_fts f ON f.rowid = m.id
                        WHERE messages_fts MATCH ? AND {where_date}
                        ORDER BY m.id DESC
                        LIMIT ?
                        """,
                        [fts_q] + date_params + [max_per_query],
                    ).fetchall()
                    ids = [int(r[0]) for r in rows]
                    for mid in ids:
                        matched_tags[mid].add(tag)
                    query_hits[tag] = {
                        "hits": len(ids),
                        "capped": len(ids) >= max_per_query,
                        "ms": int((time.monotonic() - qt0) * 1000),
                    }
                except sqlite3.Error as exc:
                    query_hits[tag] = {"hits": 0, "error": str(exc)}

        # 2) Optional domain-regex participant recall (catches investor/recruiting contacts even without keyword hits)
        domain_matched_pids: list[int] = []
        if dom_re and _has_table(con, "participants"):
            for pid, em, dom in con.execute(
                "SELECT id, COALESCE(email_address,''), COALESCE(domain,'') FROM participants WHERE email_address IS NOT NULL"
            ):
                em_l = em.strip().lower()
                dom_l = (dom.strip().lower() or (em_l.split("@")[-1] if "@" in em_l else ""))
                if not em_l or em_l in own_emails or dom_l in PERSONAL_DOMAINS or dom_l in excl_doms:
                    continue
                if not include_automated and DEFAULT_AUTO_SENDER_RE.search(em_l):
                    continue
                if dom_re.search(dom_l):
                    domain_matched_pids.append(int(pid))

        domain_msg_ids: set[int] = set()
        if domain_matched_pids:
            # Find messages involving domain-matched participants (sender or recipient), bounded cleanly
            chunk = 400
            for i in range(0, min(len(domain_matched_pids), 4000), chunk):
                sub = domain_matched_pids[i : i + chunk]
                ph = ",".join("?" * len(sub))
                for (mid,) in con.execute(
                    f"""
                    SELECT m.id FROM messages m
                    WHERE m.sender_id IN ({ph}) AND {where_date}
                    ORDER BY m.id DESC LIMIT ?
                    """,
                    sub + date_params + [max_domain_contacts * 8],
                ):
                    domain_msg_ids.add(int(mid))
                for (mid,) in con.execute(
                    f"""
                    SELECT DISTINCT mr.message_id FROM message_recipients mr
                    JOIN messages m ON m.id = mr.message_id
                    WHERE mr.participant_id IN ({ph}) AND {where_date}
                    ORDER BY mr.message_id DESC LIMIT ?
                    """,
                    sub + date_params + [max_domain_contacts * 8],
                ):
                    domain_msg_ids.add(int(mid))
            for mid in domain_msg_ids:
                matched_tags[mid].add("domain_match")

        raw_ids = list(matched_tags.keys())
        excluded_ids = _excluded_msg_ids_for(con, raw_ids, meta["excluded_label_ids"])
        kept_ids = [mid for mid in raw_ids if mid not in excluded_ids]

        # 3) Hydrate metadata ONLY for kept candidate messages (chunked by 400 for SQLite variable limits)
        msg_rows: dict[int, dict[str, Any]] = {}
        chunk = 400
        for i in range(0, len(kept_ids), chunk):
            sub = kept_ids[i : i + chunk]
            ph = ",".join("?" * len(sub))
            for r in con.execute(
                f"""
                SELECT m.id, m.conversation_id, COALESCE(m.source_message_id,''), {rfc_expr},
                       m.sent_at, {from_me_expr}, {acct_expr}, COALESCE(m.subject,''),
                       substr(COALESCE(m.snippet,''), 1, 200),
                       COALESCE(p.email_address,''), COALESCE(p.display_name,''), COALESCE(p.domain,'')
                FROM messages m
                LEFT JOIN sources s ON s.id = m.source_id
                LEFT JOIN participants p ON p.id = m.sender_id
                WHERE m.id IN ({ph})
                """,
                sub,
            ):
                mid = int(r[0])
                semail = (r[9] or "").strip().lower()
                is_me = bool(r[5]) or (semail in own_emails)
                msg_rows[mid] = {
                    "id": mid,
                    "cid": r[1],
                    "smid": r[2],
                    "rfc": r[3],
                    "sent_at": r[4] or "",
                    "is_from_me": is_me,
                    "account": r[6],
                    "subject": r[7],
                    "snippet": r[8],
                    "sender_email": semail,
                    "sender_name": (r[10] or "").strip(),
                    "sender_domain": (r[11] or "").strip().lower() or (semail.split("@")[-1] if "@" in semail else ""),
                    "tags": sorted(matched_tags[mid]),
                }

        # Deduplicate matched messages across accounts by RFC-822 Message-ID
        dedup_matched: dict[str, dict[str, Any]] = {}
        for mid in sorted(msg_rows):
            rec = msg_rows[mid]
            dk = _dedup_key(rec["rfc"], rec["smid"], mid)
            if dk not in dedup_matched:
                dedup_matched[dk] = rec
            else:
                dedup_matched[dk]["tags"] = sorted(set(dedup_matched[dk]["tags"]) | set(rec["tags"]))

        kept_dedup_ids = [rec["id"] for rec in dedup_matched.values()]

        # Hydrate recipients ONLY for deduplicated candidate messages
        recips_by_mid: dict[int, list[tuple[str, str, str, str]]] = defaultdict(list)
        email_col_expr = (
            "COALESCE(NULLIF(p.email_address,''), mr.email_address, '')"
            if "email_address" in mr_cols
            else "COALESCE(p.email_address, '')"
        )
        name_col_expr = (
            "COALESCE(NULLIF(mr.display_name,''), p.display_name, '')"
            if "display_name" in mr_cols
            else "COALESCE(p.display_name, '')"
        )
        for i in range(0, len(kept_dedup_ids), chunk):
            sub = kept_dedup_ids[i : i + chunk]
            ph = ",".join("?" * len(sub))
            for mid, rtype, em, nm, dom in con.execute(
                f"""
                SELECT mr.message_id, COALESCE(mr.recipient_type,''),
                       {email_col_expr}, {name_col_expr}, COALESCE(p.domain,'')
                FROM message_recipients mr
                LEFT JOIN participants p ON p.id = mr.participant_id
                WHERE mr.message_id IN ({ph})
                """,
                sub,
            ):
                em_l = (em or "").strip().lower()
                dom_l = (dom or "").strip().lower() or (em_l.split("@")[-1] if "@" in em_l else "")
                recips_by_mid[int(mid)].append((rtype, em_l, (nm or "").strip(), dom_l))

        # Filter automated senders & group into threads and external contacts
        filtered_auto = 0
        threads_map: dict[Any, list[dict[str, Any]]] = defaultdict(list)
        contacts_map: dict[str, dict[str, Any]] = defaultdict(
            lambda: {
                "names": set(),
                "domain": "",
                "matched_msgs": 0,
                "sent_in_matched": 0,
                "recv_in_matched": 0,
                "tags": set(),
                "cids": set(),
                "first_at": "",
                "last_at": "",
                "sample_subjects": [],
            }
        )

        for rec in dedup_matched.values():
            semail = rec["sender_email"]
            sdom = rec["sender_domain"]
            if not rec["is_from_me"] and not include_automated:
                if DEFAULT_AUTO_SENDER_RE.search(semail) or sdom in excl_doms:
                    filtered_auto += 1
                    continue
            cid = rec["cid"] if rec["cid"] is not None else f"msg:{rec['id']}"
            threads_map[cid].append(rec)

            # Collect external participants on this message
            ext_parts: set[tuple[str, str, str]] = set()
            if semail and semail not in own_emails:
                ext_parts.add((semail, rec["sender_name"], sdom))
            for _, em, nm, dom in recips_by_mid[rec["id"]]:
                if em and em not in own_emails:
                    ext_parts.add((em, nm, dom))

            for em, nm, dom in ext_parts:
                if not include_automated and (DEFAULT_AUTO_SENDER_RE.search(em) or dom in excl_doms):
                    continue
                cst = contacts_map[em]
                if nm:
                    cst["names"].add(nm)
                cst["domain"] = dom
                cst["matched_msgs"] += 1
                if rec["is_from_me"]:
                    cst["sent_in_matched"] += 1
                elif semail == em:
                    cst["recv_in_matched"] += 1
                cst["tags"].update(rec["tags"])
                cst["cids"].add(cid)
                dt = rec["sent_at"][:10]
                if dt:
                    if not cst["first_at"] or dt < cst["first_at"]:
                        cst["first_at"] = dt
                    if not cst["last_at"] or dt > cst["last_at"]:
                        cst["last_at"] = dt
                if rec["subject"] and len(cst["sample_subjects"]) < 4 and rec["subject"] not in cst["sample_subjects"]:
                    cst["sample_subjects"].append(rec["subject"][:90])

        # Hydrate full conversation stats (total msgs & owner replies across entire thread) via idx_messages_conversation
        int_cids = [c for c in threads_map if isinstance(c, int)]
        conv_stats: dict[int, tuple[int, int, str, str]] = {}
        for i in range(0, len(int_cids), chunk):
            sub = int_cids[i : i + chunk]
            ph = ",".join("?" * len(sub))
            for cid, tot, me_cnt, fdt, ldt in con.execute(
                f"""
                SELECT m.conversation_id, COUNT(*), SUM(CASE WHEN {from_me_expr} = 1 THEN 1 ELSE 0 END),
                       MIN(m.sent_at), MAX(m.sent_at)
                FROM messages m
                WHERE m.conversation_id IN ({ph}) AND m.deleted_at IS NULL AND m.sent_at IS NOT NULL
                GROUP BY m.conversation_id
                """,
                sub,
            ):
                conv_stats[int(cid)] = (int(tot), int(me_cnt or 0), (fdt or "")[:10], (ldt or "")[:10])

        strong_set = set(preset.strong_tags)
        ranked_threads = []
        two_way_threads = 0
        owner_replied_threads = 0
        for cid, items in threads_map.items():
            items.sort(key=lambda x: x["sent_at"])
            last = items[-1]
            tot, me_cnt, fdt, ldt = conv_stats.get(
                cid,
                (len(items), sum(1 for x in items if x["is_from_me"]), items[0]["sent_at"][:10], last["sent_at"][:10]),
            )
            tags = sorted({t for x in items for t in x["tags"]})
            ext_emails = sorted(
                {
                    em
                    for x in items
                    for em in ([x["sender_email"]] + [r[1] for r in recips_by_mid[x["id"]]])
                    if em and em not in own_emails and (include_automated or not DEFAULT_AUTO_SENDER_RE.search(em))
                }
            )
            has_strong = bool(strong_set & set(tags))
            non_domain_tags = [t for t in tags if t != "domain_match"]
            # Priority score: owner participated > multi-msg > strong FTS hit > tag breadth > recency
            score = (
                (40 if me_cnt > 0 else 0)
                + (15 if tot >= 2 else 0)
                + (20 if has_strong else 0)
                + min(len(non_domain_tags) * 8, 24)
                + min(len(items) * 2, 16)
            )
            if tot >= 2:
                two_way_threads += 1
            if me_cnt > 0:
                owner_replied_threads += 1
            ranked_threads.append(
                {
                    "cid": cid,
                    "score": score,
                    "total_msgs": tot,
                    "owner_msgs": me_cnt,
                    "matched_msgs": len(items),
                    "first_at": fdt,
                    "last_at": ldt,
                    "tags": tags,
                    "account": last["account"],
                    "subject": last["subject"],
                    "sender_email": last["sender_email"],
                    "external_emails": ext_emails[:10],
                    "snippet": last["snippet"],
                    "latest_msg_id": last["id"],
                    "latest_gmail_url": gmail_all_url(last["account"], last["smid"]),
                }
            )

        ranked_threads.sort(key=lambda x: (x["score"], x["last_at"]), reverse=True)

        ranked_contacts = []
        unique_domains: set[str] = set()
        for em, cst in contacts_map.items():
            if cst["domain"] and cst["domain"] not in PERSONAL_DOMAINS:
                unique_domains.add(cst["domain"])
            non_dom_tags = [t for t in cst["tags"] if t != "domain_match"]
            score = (
                (30 if cst["sent_in_matched"] > 0 else 0)
                + (15 if cst["recv_in_matched"] > 0 else 0)
                + (20 if (strong_set & cst["tags"]) else 0)
                + min(len(non_dom_tags) * 6, 18)
                + min(cst["matched_msgs"] * 2, 20)
            )
            ranked_contacts.append(
                {
                    "email": em,
                    "names": sorted(cst["names"])[:3],
                    "domain": cst["domain"],
                    "score": score,
                    "matched_msgs": cst["matched_msgs"],
                    "sent_in_matched": cst["sent_in_matched"],
                    "recv_in_matched": cst["recv_in_matched"],
                    "thread_count": len(cst["cids"]),
                    "cids": sorted(cst["cids"], key=str)[:15],
                    "tags": sorted(cst["tags"]),
                    "first_at": cst["first_at"],
                    "last_at": cst["last_at"],
                    "sample_subjects": cst["sample_subjects"],
                }
            )
        ranked_contacts.sort(key=lambda x: (x["score"], x["last_at"]), reverse=True)

        elapsed_ms = int((time.monotonic() - t0) * 1000)

        summary = {
            "preset": preset.name,
            "preset_title": preset.title,
            "elapsed_ms": elapsed_ms,
            "archive_sources_count": len(meta["sources"]),
            "archive_total_messages": meta["total_messages"],
            "archive_date_range": [meta["min_sent_at"], meta["max_sent_at"]],
            "has_fts": meta["has_fts"],
            "query_hits": query_hits,
            "domain_matched_participants": len(domain_matched_pids),
            "raw_candidate_messages": len(raw_ids),
            "excluded_draft_spam_trash": len(excluded_ids),
            "dedup_candidate_messages": len(dedup_matched),
            "filtered_automated_messages": filtered_auto,
            "candidate_threads_total": len(ranked_threads),
            "candidate_threads_two_way": two_way_threads,
            "candidate_threads_owner_replied": owner_replied_threads,
            "candidate_external_contacts": len(ranked_contacts),
            "candidate_external_org_domains": len(unique_domains),
        }

        return {
            "summary": summary,
            "preset_meta": {
                "name": preset.name,
                "title": preset.title,
                "relationship_taxonomy": list(preset.relationship_taxonomy),
                "columns": list(preset.columns),
                "exclusion_guidance": preset.exclusion_guidance,
            },
            "sources": meta["sources"],
            "own_emails": sorted(own_emails),
            "threads": ranked_threads[:limit_threads],
            "contacts": ranked_contacts[:limit_contacts],
        }
    finally:
        con.close()


def cmd_discover(args: argparse.Namespace) -> int:
    db_path = resolve_db_path(args.db)
    excl_doms = {d.strip().lower() for d in (args.exclude_domains or "").split(",") if d.strip()}
    own_ov = {e.strip().lower() for e in (args.own_emails or "").split(",") if e.strip()}
    result = run_discover(
        db_path=db_path,
        preset_name=args.preset,
        extra_queries=args.query or [],
        domains_regex=args.domains_regex,
        exclude_domains=excl_doms,
        own_emails_override=own_ov or None,
        after=args.after,
        before=args.before,
        max_per_query=args.max_per_query,
        limit_threads=args.limit_threads,
        limit_contacts=args.limit_contacts,
        include_automated=args.include_automated,
    )
    if args.out:
        out_path = Path(args.out).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")

    if args.summary_only:
        print(json.dumps(result["summary"], indent=2))
    else:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def run_threads(
    db_path: Path,
    cids: list[int] | None = None,
    emails: list[str] | None = None,
    max_chars_per_msg: int = 1200,
    max_msgs_per_thread: int = 12,
    max_threads: int = 80,
) -> list[dict[str, Any]]:
    con = connect_ro(db_path)
    try:
        meta = _load_archive_meta(con)
        msg_cols = meta["msg_cols"]
        mr_cols = meta["mr_cols"]
        acct_expr = _account_expr(msg_cols)
        rfc_expr = _rfc_expr(msg_cols)
        from_me_expr = _is_from_me_expr(msg_cols)

        target_cids: list[int] = list(dict.fromkeys(cids or []))
        if emails:
            em_l = [e.strip().lower() for e in emails if e.strip()]
            if em_l:
                ph = ",".join("?" * len(em_l))
                pids = [
                    int(r[0])
                    for r in con.execute(
                        f"SELECT id FROM participants WHERE LOWER(email_address) IN ({ph})",
                        em_l,
                    )
                ]
                if pids:
                    ph_p = ",".join("?" * len(pids))
                    seen_cids = set(target_cids)
                    for (cid,) in con.execute(
                        f"""
                        SELECT DISTINCT m.conversation_id FROM messages m
                        WHERE m.deleted_at IS NULL AND m.conversation_id IS NOT NULL
                          AND (m.sender_id IN ({ph_p})
                               OR m.id IN (SELECT message_id FROM message_recipients WHERE participant_id IN ({ph_p})))
                        ORDER BY m.sent_at DESC
                        LIMIT ?
                        """,
                        pids + pids + [max_threads],
                    ):
                        if int(cid) not in seen_cids:
                            seen_cids.add(int(cid))
                            target_cids.append(int(cid))

        target_cids = target_cids[:max_threads]
        body_join = "LEFT JOIN message_bodies mb ON mb.message_id = m.id" if meta["has_bodies"] else ""
        body_expr = "COALESCE(mb.body_text, m.snippet, '')" if meta["has_bodies"] else "COALESCE(m.snippet, '')"
        email_col_expr = (
            "COALESCE(NULLIF(p.email_address,''), mr.email_address, '')"
            if "email_address" in mr_cols
            else "COALESCE(p.email_address, '')"
        )

        bundles: list[dict[str, Any]] = []
        for cid in target_cids:
            rows = con.execute(
                f"""
                SELECT m.id, COALESCE(m.source_message_id,''), {rfc_expr}, m.sent_at, {from_me_expr},
                       {acct_expr}, COALESCE(m.subject,''),
                       COALESCE(p.display_name,''), COALESCE(p.email_address,''), {body_expr}
                FROM messages m
                LEFT JOIN sources s ON s.id = m.source_id
                LEFT JOIN participants p ON p.id = m.sender_id
                {body_join}
                WHERE m.conversation_id = ? AND m.deleted_at IS NULL AND m.sent_at IS NOT NULL
                ORDER BY m.sent_at ASC
                """,
                (cid,),
            ).fetchall()
            if not rows:
                continue

            # Exclude drafts/spam/trash and deduplicate cross-account copies
            row_ids = [int(r[0]) for r in rows]
            excl = _excluded_msg_ids_for(con, row_ids, meta["excluded_label_ids"])
            dedup_rows = []
            seen_keys: set[str] = set()
            for r in rows:
                mid = int(r[0])
                if mid in excl:
                    continue
                dk = _dedup_key(r[2], r[1], mid)
                if dk in seen_keys:
                    continue
                seen_keys.add(dk)
                dedup_rows.append(r)
            if not dedup_rows:
                continue

            # Keep first message + most recent N-1 messages when thread exceeds cap
            omitted = 0
            if len(dedup_rows) > max_msgs_per_thread:
                omitted = len(dedup_rows) - max_msgs_per_thread
                dedup_rows = [dedup_rows[0]] + dedup_rows[-(max_msgs_per_thread - 1) :]

            msgs_out = []
            for r in dedup_rows:
                mid, smid, rfc, sent, is_me, acct, subj, sname, semail, body = r
                recs = [
                    f"{rt}:{em.lower()}"
                    for rt, em in con.execute(
                        f"""
                        SELECT COALESCE(mr.recipient_type,''), {email_col_expr}
                        FROM message_recipients mr
                        LEFT JOIN participants p ON p.id = mr.participant_id
                        WHERE mr.message_id = ?
                        """,
                        (mid,),
                    )
                    if em
                ]
                msgs_out.append(
                    {
                        "msg_id": int(mid),
                        "source_message_id": smid,
                        "rfc822_message_id": rfc,
                        "sent_at": sent,
                        "is_from_me": bool(is_me),
                        "account": acct,
                        "from": f"{sname} <{semail}>".strip() if sname else semail,
                        "recipients": recs[:16],
                        "gmail_url": gmail_all_url(acct, smid),
                        "body": strip_quoted_body(body or "", max_chars=max_chars_per_msg),
                    }
                )
            bundles.append(
                {
                    "cid": cid,
                    "subject": dedup_rows[0][6],
                    "message_count": len(dedup_rows) + omitted,
                    "omitted_middle_messages": omitted,
                    "messages": msgs_out,
                }
            )
        return bundles
    finally:
        con.close()


def cmd_threads(args: argparse.Namespace) -> int:
    db_path = resolve_db_path(args.db)
    cids: list[int] = []
    if args.cids:
        for tok in args.cids.split(","):
            tok = tok.strip()
            if tok.isdigit():
                cids.append(int(tok))
    if args.from_discover:
        disc = json.loads(Path(args.from_discover).expanduser().read_text(encoding="utf-8"))
        for th in disc.get("threads", [])[: args.top]:
            if isinstance(th.get("cid"), int):
                cids.append(th["cid"])
    emails = [e.strip() for e in (args.emails or "").split(",") if e.strip()]

    bundles = run_threads(
        db_path=db_path,
        cids=cids,
        emails=emails,
        max_chars_per_msg=args.max_chars,
        max_msgs_per_thread=args.max_msgs,
        max_threads=args.top,
    )

    if args.format == "json":
        rendered = json.dumps(bundles, indent=2, ensure_ascii=False)
    else:
        parts = []
        for b in bundles:
            parts.append(
                f"==================== CID {b['cid']} ({b['message_count']} msgs) | {b['subject']} ===================="
            )
            if b["omitted_middle_messages"]:
                parts.append(f"[... {b['omitted_middle_messages']} middle messages omitted ...]")
            for m in b["messages"]:
                parts.append(
                    f"--- msg_id={m['msg_id']} | {m['sent_at']} | acct={m['account']} | from={m['from']} | to=[{', '.join(m['recipients'])}]"
                )
                parts.append(m["body"])
        rendered = "\n".join(parts)

    if args.out:
        out_path = Path(args.out).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8")
        print(json.dumps({"threads": len(bundles), "bytes": len(rendered.encode("utf-8")), "out": str(out_path)}))
    else:
        print(rendered)
    return 0


def _compute_entity_stats_indexed(
    con: sqlite3.Connection,
    meta: dict[str, Any],
    emails: set[str],
) -> dict[str, Any]:
    """Compute exact deduplicated Sent/Received/Other/Total stats via indexed participant lookups."""
    emails_l = {e.strip().lower() for e in emails if e and e.strip()}
    if not emails_l:
        return {
            "total": 0,
            "sent": 0,
            "recv": 0,
            "other": 0,
            "summed_contact_interactions": 0,
            "per_person": {},
            "first_email": "",
            "latest_email": "",
        }

    msg_cols = meta["msg_cols"]
    mr_cols = meta["mr_cols"]
    rfc_expr = _rfc_expr(msg_cols)
    from_me_expr = _is_from_me_expr(msg_cols)
    own_emails: set[str] = meta["own_emails"]

    ph = ",".join("?" * len(emails_l))
    pids = [
        int(r[0])
        for r in con.execute(
            f"SELECT id FROM participants WHERE LOWER(email_address) IN ({ph})",
            list(emails_l),
        )
    ]
    if not pids:
        return {
            "total": 0,
            "sent": 0,
            "recv": 0,
            "other": 0,
            "summed_contact_interactions": 0,
            "per_person": {e: 0 for e in emails_l},
            "first_email": "",
            "latest_email": "",
        }

    ph_p = ",".join("?" * len(pids))
    mids_set: set[int] = set()
    for (mid,) in con.execute(
        f"SELECT id FROM messages WHERE sender_id IN ({ph_p}) AND deleted_at IS NULL AND sent_at IS NOT NULL",
        pids,
    ):
        mids_set.add(int(mid))
    for (mid,) in con.execute(
        f"""
        SELECT DISTINCT mr.message_id
        FROM message_recipients mr
        JOIN messages m ON m.id = mr.message_id
        WHERE mr.participant_id IN ({ph_p}) AND m.deleted_at IS NULL AND m.sent_at IS NOT NULL
        """,
        pids,
    ):
        mids_set.add(int(mid))

    mids = sorted(mids_set)
    excl = _excluded_msg_ids_for(con, mids, meta["excluded_label_ids"])
    mids = [m for m in mids if m not in excl]

    if not mids:
        return {
            "total": 0,
            "sent": 0,
            "recv": 0,
            "other": 0,
            "summed_contact_interactions": 0,
            "per_person": {e: 0 for e in emails_l},
            "first_email": "",
            "latest_email": "",
        }

    # Fetch deduplicated messages for these mids
    dedup: dict[str, dict[str, Any]] = {}
    mid_to_dk: dict[int, str] = {}
    chunk = 400
    for i in range(0, len(mids), chunk):
        sub = mids[i : i + chunk]
        ph_m = ",".join("?" * len(sub))
        for mid, smid, rfc, sent, is_me, semail in con.execute(
            f"""
            SELECT m.id, COALESCE(m.source_message_id,''), {rfc_expr}, m.sent_at,
                   {from_me_expr}, COALESCE(p.email_address,'')
            FROM messages m
            LEFT JOIN participants p ON p.id = m.sender_id
            WHERE m.id IN ({ph_m})
            ORDER BY m.id ASC
            """,
            sub,
        ):
            sem_l = (semail or "").strip().lower()
            dk = _dedup_key(rfc, smid, int(mid))
            mid_to_dk[int(mid)] = dk
            if dk not in dedup:
                dedup[dk] = {
                    "sent_at": sent or "",
                    "is_from_me": bool(is_me) or (sem_l in own_emails),
                    "sender_email": sem_l,
                    "matched_emails": set(),
                }
            if sem_l in emails_l:
                dedup[dk]["matched_emails"].add(sem_l)

    email_col_expr = (
        "COALESCE(NULLIF(p.email_address,''), mr.email_address, '')"
        if "email_address" in mr_cols
        else "COALESCE(p.email_address, '')"
    )
    for i in range(0, len(mids), chunk):
        sub = mids[i : i + chunk]
        ph_m = ",".join("?" * len(sub))
        for mid, em in con.execute(
            f"""
            SELECT mr.message_id, {email_col_expr}
            FROM message_recipients mr
            LEFT JOIN participants p ON p.id = mr.participant_id
            WHERE mr.message_id IN ({ph_m}) AND mr.participant_id IN ({ph_p})
            """,
            sub + pids,
        ):
            em_l = (em or "").strip().lower()
            if em_l in emails_l and int(mid) in mid_to_dk:
                dedup[mid_to_dk[int(mid)]]["matched_emails"].add(em_l)

    sent_keys, recv_keys, other_keys = set(), set(), set()
    per_person: dict[str, set[str]] = defaultdict(set)
    dates: list[str] = []

    for dk, rec in dedup.items():
        if not rec["matched_emails"]:
            continue
        for em in rec["matched_emails"]:
            per_person[em].add(dk)
        if rec["sent_at"]:
            dates.append(rec["sent_at"])
        if rec["is_from_me"]:
            sent_keys.add(dk)
        elif rec["sender_email"] in emails_l:
            recv_keys.add(dk)
        else:
            other_keys.add(dk)

    total_keys = sent_keys | recv_keys | other_keys
    if len(sent_keys) + len(recv_keys) + len(other_keys) != len(total_keys):
        raise AssertionError("Direction buckets overlapped")

    return {
        "total": len(total_keys),
        "sent": len(sent_keys),
        "recv": len(recv_keys),
        "other": len(other_keys),
        "summed_contact_interactions": sum(len(v) for v in per_person.values()),
        "per_person": {e: len(per_person.get(e, set())) for e in sorted(emails_l)},
        "first_email": min(dates)[:10] if dates else "",
        "latest_email": max(dates)[:10] if dates else "",
    }


def run_build(
    db_path: Path,
    entities_payload: dict[str, Any],
    out_dir: Path,
    slug: str | None = None,
) -> dict[str, Any]:
    preset_name = entities_payload.get("preset", "custom")
    if preset_name not in PRESETS:
        raise ValueError(f"Unknown preset: {preset_name!r}")
    preset = PRESETS[preset_name]
    entities = entities_payload.get("entities", [])
    excluded_audit = entities_payload.get("excluded", [])
    run_slug = slug or entities_payload.get("slug") or f"{preset.name}_research"

    con = connect_ro(db_path)
    try:
        meta = _load_archive_meta(con)
        msg_cols = meta["msg_cols"]
        acct_expr = _account_expr(msg_cols)
        rfc_expr = _rfc_expr(msg_cols)

        # Hydrate & verify every cited evidence_id upfront
        all_ev_ids = sorted({int(mid) for ent in entities for mid in ent.get("evidence_ids", [])})
        ev_map: dict[int, dict[str, Any]] = {}
        chunk = 400
        for i in range(0, len(all_ev_ids), chunk):
            sub = all_ev_ids[i : i + chunk]
            ph = ",".join("?" * len(sub))
            for mid, smid, rfc, sent, acct, subj, semail in con.execute(
                f"""
                SELECT m.id, COALESCE(m.source_message_id,''), {rfc_expr}, COALESCE(m.sent_at,''),
                       {acct_expr}, COALESCE(m.subject,''), COALESCE(p.email_address,'')
                FROM messages m
                LEFT JOIN sources s ON s.id = m.source_id
                LEFT JOIN participants p ON p.id = m.sender_id
                WHERE m.id IN ({ph}) AND m.deleted_at IS NULL
                """,
                sub,
            ):
                ev_map[int(mid)] = {
                    "id": int(mid),
                    "smid": smid,
                    "rfc": rfc,
                    "sent_at": sent,
                    "account": acct,
                    "subject": subj,
                    "sender_email": (semail or "").lower(),
                    "gmail_all_url": gmail_all_url(acct, smid),
                    "gmail_rfc_url": gmail_rfc_url(acct, rfc),
                }

        missing_ev = [mid for mid in all_ev_ids if mid not in ev_map]
        if missing_ev:
            raise ValueError(f"Evidence message IDs not found in msgvault.db: {missing_ev}")

        # Deduplicate footnotes by msg_id
        footnote_num_by_mid: dict[int, int] = {}
        footnotes: list[tuple[int, dict[str, Any]]] = []
        rows: list[dict[str, Any]] = []

        for ent in entities:
            emails_set = {e.strip().lower() for e in ent.get("emails", []) if e and e.strip()}
            st = _compute_entity_stats_indexed(con, meta, emails_set)
            assert st["sent"] + st["recv"] + st["other"] == st["total"]

            ev_links = []
            for raw_mid in ent.get("evidence_ids", []):
                mid = int(raw_mid)
                m = ev_map[mid]
                if mid not in footnote_num_by_mid:
                    fn_num = len(footnotes) + 1
                    footnote_num_by_mid[mid] = fn_num
                    footnotes.append((fn_num, m))
                fn = footnote_num_by_mid[mid]
                ev_links.append(f"[{fn}] {m['sent_at'][:10]} ({m['account']}) {m['gmail_all_url']}")

            display_people = {k.lower(): v for k, v in (ent.get("display_people") or {}).items()}
            if emails_set:
                people_str = "; ".join(
                    f"{display_people.get(em, em)} ({st['per_person'].get(em, 0)})"
                    for em in sorted(emails_set)
                )
                email_str = "; ".join(sorted(emails_set))
            else:
                people_str = ent.get("mentioned_people", "")
                email_str = ""

            row: dict[str, Any] = {
                "Group / individual": ent.get("group", ""),
                "Quick summary": ent.get("quick_summary", ""),
                "People — email totals": people_str,
                "Total unique emails": st["total"],
                "Sent by owner": st["sent"],
                "Received from contacts": st["recv"],
                "Latest email": st["latest_email"],
                "Relationship": ent.get("relationship", ""),
                "Contact interactions (summed)": st["summed_contact_interactions"],
                "Other shared emails": st["other"],
                "First email": st["first_email"],
                "Email addresses": email_str,
                "Source evidence": " | ".join(ev_links),
                "Type": ent.get("type", "Group"),
                "Latest relevant interaction": ent.get("latest_relevant", st["latest_email"]),
                "Interaction / current context": ent.get("context", ""),
                "Next step": ent.get("next_step", ""),
            }
            for json_key, col_name in preset.extra_fields:
                row[col_name] = ent.get(json_key, "")
            rows.append(row)

        out_dir.mkdir(parents=True, exist_ok=True)
        csv_path = out_dir / f"{run_slug}.csv"
        audit_path = out_dir / f"{run_slug}_audit.md"
        meta_path = out_dir / f"{run_slug}_meta.json"

        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(preset.columns), extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)

        with open(audit_path, "w", encoding="utf-8") as f:
            f.write(f"# {preset.title} — Local `msgvault` Audit Report\n\n")
            f.write(f"- **Preset:** `{preset.name}`\n")
            f.write(f"- **Archive corpus:** {meta['total_messages']:,} messages ({meta['min_sent_at']} → {meta['max_sent_at']})\n")
            f.write(f"- **Verified rows:** {len(rows)} | **Unique audit footnotes:** {len(footnotes)}\n\n")

            f.write("## Extracted Entities\n\n")
            f.write("| Group / Individual | Type | Relationship | Direct Emails (S/R/O) | Latest | Summary |\n")
            f.write("|---|---|---|---|---|---|\n")
            for r in rows:
                sro = f"{r['Total unique emails']} ({r['Sent by owner']}/{r['Received from contacts']}/{r['Other shared emails']})"
                f.write(
                    f"| {r['Group / individual']} | {r['Type']} | {r['Relationship']} | "
                    f"{sro} | {r['Latest relevant interaction']} | {r['Quick summary']} |\n"
                )

            if excluded_audit:
                f.write("\n## Excluded / False-Positive Audit\n\n")
                f.write("| Category | Examples | Why Excluded |\n|---|---|---|\n")
                for ex in excluded_audit:
                    f.write(f"| {ex.get('category','')} | {ex.get('examples','')} | {ex.get('reason','')} |\n")

            f.write("\n## Audit Footnotes (Deduplicated & Verified Against `msgvault.db`)\n\n")
            for fn_num, m in footnotes:
                rfc_part = f" | [Search RFC-ID]({m['gmail_rfc_url']})" if m["gmail_rfc_url"] else ""
                f.write(
                    f"{fn_num}. **{m['sent_at'][:10]}** | `{m['sender_email']}` | {m['subject']} | "
                    f"[Open in Gmail]({m['gmail_all_url']}){rfc_part} | Local `msg_id={m['id']}` (`{m['account']}`)\n"
                )

        # Strictly sanitized run summary (zero PII)
        rel_counts: dict[str, int] = defaultdict(int)
        for r in rows:
            rel_counts[r["Relationship"] or "Unspecified"] += 1
        sanitized_meta = {
            "preset": preset.name,
            "slug": run_slug,
            "archive_total_messages": meta["total_messages"],
            "verified_rows": len(rows),
            "verified_footnotes": len(footnotes),
            "direction_math_verified": True,
            "relationship_counts": dict(sorted(rel_counts.items())),
            "csv_path": str(csv_path),
            "audit_path": str(audit_path),
        }
        meta_path.write_text(json.dumps(sanitized_meta, indent=2), encoding="utf-8")
        return sanitized_meta
    finally:
        con.close()


def cmd_build(args: argparse.Namespace) -> int:
    db_path = resolve_db_path(args.db)
    payload = json.loads(Path(args.entities).expanduser().read_text(encoding="utf-8"))
    out_dir = Path(args.out_dir).expanduser()
    res = run_build(db_path=db_path, entities_payload=payload, out_dir=out_dir, slug=args.slug)
    print(json.dumps(res, indent=2))
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    db_path = resolve_db_path(args.db)
    csv_path = Path(args.csv).expanduser()
    con = connect_ro(db_path)
    try:
        errors: list[str] = []
        row_count = 0
        url_count = 0
        with open(csv_path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for idx, row in enumerate(reader, start=2):
                row_count += 1
                try:
                    tot = int(row.get("Total unique emails") or 0)
                    sent = int(row.get("Sent by owner") or 0)
                    recv = int(row.get("Received from contacts") or 0)
                    other = int(row.get("Other shared emails") or 0)
                    if sent + recv + other != tot:
                        errors.append(f"Row {idx} ({row.get('Group / individual')}): {sent}+{recv}+{other} != {tot}")
                except ValueError as exc:
                    errors.append(f"Row {idx}: non-integer counts ({exc})")

                ev = row.get("Source evidence") or ""
                for smid in re.findall(r"#all/([A-Za-z0-9_%-]+)", ev):
                    url_count += 1
                    decoded = urllib.parse.unquote(smid)
                    hit = con.execute(
                        "SELECT 1 FROM messages WHERE source_message_id = ? AND deleted_at IS NULL LIMIT 1",
                        (decoded,),
                    ).fetchone()
                    if not hit:
                        errors.append(f"Row {idx}: source_message_id {decoded!r} not found in msgvault.db")
        out = {
            "ok": len(errors) == 0,
            "rows_checked": row_count,
            "gmail_links_verified": url_count,
            "errors": errors,
        }
        print(json.dumps(out, indent=2))
        return 0 if not errors else 1
    finally:
        con.close()


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="msgvault-mine", description=__doc__.splitlines()[0])
    p.add_argument("--db", default=None, help="Path to msgvault.db (default: auto-resolved)")
    sub = p.add_subparsers(dest="command", required=True)

    sp_presets = sub.add_parser("presets", help="List available research presets and schemas")
    sp_presets.add_argument("--json", action="store_true")
    sp_presets.set_defaults(func=cmd_presets)

    sp_disc = sub.add_parser("discover", help="Stage 1: multi-pass FTS5 + domain candidate discovery")
    sp_disc.add_argument("--preset", default="lps", choices=sorted(PRESETS))
    sp_disc.add_argument("--query", action="append", default=[], help="Extra or custom FTS5 query (repeatable)")
    sp_disc.add_argument("--domains-regex", default=None, help="Override preset domain regex (empty string disables)")
    sp_disc.add_argument("--exclude-domains", default="", help="Comma-separated domains to exclude")
    sp_disc.add_argument("--own-emails", default="", help="Comma-separated extra owner emails")
    sp_disc.add_argument("--after", default=None, help="Filter sent_at >= YYYY-MM-DD")
    sp_disc.add_argument("--before", default=None, help="Filter sent_at <= YYYY-MM-DD")
    sp_disc.add_argument("--max-per-query", type=int, default=2500)
    sp_disc.add_argument("--limit-threads", type=int, default=150)
    sp_disc.add_argument("--limit-contacts", type=int, default=200)
    sp_disc.add_argument("--include-automated", action="store_true")
    sp_disc.add_argument("--out", default=None, help="Write full discovery JSON to file")
    sp_disc.add_argument("--summary-only", action="store_true", help="Print strictly sanitized aggregate stats only")
    sp_disc.set_defaults(func=cmd_discover)

    sp_th = sub.add_parser("threads", help="Stage 2: dump quote-stripped thread bundles for classification")
    sp_th.add_argument("--cids", default="", help="Comma-separated conversation IDs")
    sp_th.add_argument("--emails", default="", help="Comma-separated participant emails")
    sp_th.add_argument("--from-discover", default=None, help="Read top conversation IDs from a discover JSON file")
    sp_th.add_argument("--top", type=int, default=40, help="Max threads to dump")
    sp_th.add_argument("--max-chars", type=int, default=1200, help="Max characters per message body")
    sp_th.add_argument("--max-msgs", type=int, default=12, help="Max messages per thread")
    sp_th.add_argument("--format", choices=("text", "json"), default="text")
    sp_th.add_argument("--out", default=None, help="Write thread dump to file")
    sp_th.set_defaults(func=cmd_threads)

    sp_build = sub.add_parser("build", help="Stage 3: compute exact stats, build CSV & audit Markdown, verify citations")
    sp_build.add_argument("--entities", required=True, help="Path to classified entities JSON")
    sp_build.add_argument("--out-dir", required=True, help="Output directory (gitignored, e.g. .powerpacks/research/...)")
    sp_build.add_argument("--slug", default=None, help="Output filename slug")
    sp_build.set_defaults(func=cmd_build)

    sp_ver = sub.add_parser("verify", help="Verify direction math and Gmail source links in a generated CSV")
    sp_ver.add_argument("--csv", required=True)
    sp_ver.set_defaults(func=cmd_verify)

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
