"""Fast Goldfish-grade local hybrid search and verbatim drill-down for Powerpacks Memory v2.

Zero LLM calls and zero vector-blob scans at query time:
- Smart query planner with #895 possessive/standalone layer disambiguation
  ("my family" / "family" -> family layer, while "family office" stays text search).
- Conjunction-first FTS5 retrieval with exact-phrase boost and graceful OR fallback.
- Multi-signal reranking (field-weighted BM25, exact/prefix name & alias bonus,
  two-way human thread evidence boost, warmth multiplier, recency decay).
- XSS-safe highlighted snippets via FTS5 sentinel escaping.
- On-demand verbatim drill-down from read-only source DBs (zero DB bloat).
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from packs.memory.clean import (
    clean_email_body,
    highlight_excerpt,
    normalize_name,
    safe_highlighted_snippet,
    truncate_text,
)
from packs.memory.paths import SourcePaths, discover_sources, open_readonly_sqlite
from packs.memory.store import open_read

STOP_WORDS = frozenset(
    "a an and are at by for from how i in is me my of on or our s that the this to was were what which who whom with show list find all".split()
)

# Longest phrases first so multi-word phrases win over single words.
LAYER_PHRASES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("significant other", ("romantic_partner",)),
    ("romantic partner", ("romantic_partner",)),
    ("limited partners", ("lp",)),
    ("limited partner", ("lp",)),
    ("close friends", ("close_friend", "friend")),
    ("close friend", ("close_friend", "friend")),
    ("best friends", ("close_friend", "friend")),
    ("best friend", ("close_friend", "friend")),
    ("co-workers", ("coworker_current", "coworker_past", "colleague")),
    ("co-worker", ("coworker_current", "coworker_past", "colleague")),
    ("coworkers", ("coworker_current", "coworker_past", "colleague")),
    ("coworker", ("coworker_current", "coworker_past", "colleague")),
    ("colleagues", ("coworker_current", "coworker_past", "colleague")),
    ("colleague", ("coworker_current", "coworker_past", "colleague")),
    ("classmates", ("classmate",)),
    ("classmate", ("classmate",)),
    ("investors", ("investor",)),
    ("investor", ("investor",)),
    ("angels", ("investor",)),
    ("angel", ("investor",)),
    ("founders", ("founder",)),
    ("founder", ("founder",)),
    ("recruiters", ("recruiter",)),
    ("recruiter", ("recruiter",)),
    ("advisors", ("mentor_or_advisor",)),
    ("advisor", ("mentor_or_advisor",)),
    ("mentors", ("mentor_or_advisor",)),
    ("mentor", ("mentor_or_advisor",)),
    ("relatives", ("family",)),
    ("siblings", ("family",)),
    ("sibling", ("family",)),
    ("parents", ("family",)),
    ("brother", ("family",)),
    ("sister", ("family",)),
    ("mother", ("family",)),
    ("father", ("family",)),
    ("family", ("family",)),
    ("mom", ("family",)),
    ("dad", ("family",)),
    ("friends", ("close_friend", "friend")),
    ("friend", ("close_friend", "friend")),
    ("girlfriend", ("romantic_partner",)),
    ("boyfriend", ("romantic_partner",)),
    ("husband", ("romantic_partner",)),
    ("spouse", ("romantic_partner",)),
    ("partner", ("romantic_partner",)),
    ("wife", ("romantic_partner",)),
    ("lps", ("lp",)),
    ("lp", ("lp",)),
    ("vcs", ("investor",)),
    ("vc", ("investor",)),
)

_LAYER_ALT = "|".join(re.escape(phrase) for phrase, _ in LAYER_PHRASES)
_POSSESSIVE_LAYER_RE = re.compile(rf"\b(?:my|our)\s+({_LAYER_ALT})\b", re.IGNORECASE)
_LEADING_WRAPPER_RE = re.compile(
    r"^(?:(?:show\s+me|who\s+are|who\s+is|list|find|all)\s+)+",
    re.IGNORECASE,
)
_FILTER_TOKEN_RE = re.compile(
    r"""\b(from|person|channel|in|include):(?:"([^"]+)"|'([^']+)'|(\S+))""",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"[0-9A-Za-zÀ-ÖØ-öø-ÿ]+")
_LAYER_LOOKUP = dict(LAYER_PHRASES)
_VALID_CHANNELS = frozenset({"all", "gmail", "whatsapp", "imessage"})


@dataclass(frozen=True)
class QueryPlan:
    raw: str
    mode: str  # "browse" | "layer" | "hybrid" | "text"
    layers: tuple[str, ...]
    terms: tuple[str, ...]
    phrase_terms: tuple[str, ...]
    channel: str
    hide_automated: bool
    from_filter: str
    in_filter: str


def plan_query(
    raw_query: str,
    *,
    channel: str = "all",
    hide_automated: bool = True,
) -> QueryPlan:
    """Parse structured filters, #895 layer disambiguation, and clean FTS5 terms."""
    text = (raw_query or "").strip()
    resolved_channel = channel.lower() if channel.lower() in _VALID_CHANNELS else "all"
    resolved_hide_auto = hide_automated
    from_filter = ""
    in_filter = ""

    def _consume_filter(match: re.Match[str]) -> str:
        nonlocal resolved_channel, resolved_hide_auto, from_filter, in_filter
        key = match.group(1).lower()
        val = (match.group(2) or match.group(3) or match.group(4) or "").strip()
        if key == "channel" and val.lower() in _VALID_CHANNELS:
            resolved_channel = val.lower()
        elif key in ("from", "person") and val:
            from_filter = val
        elif key == "in" and val:
            in_filter = val
        elif key == "include" and val.lower() in ("automated", "all", "newsletters"):
            resolved_hide_auto = False
        return " "

    remainder = _FILTER_TOKEN_RE.sub(_consume_filter, text).strip()

    layers: list[str] = []
    # Case 1: explicit possessive "my/our <layer>" (e.g. "my family", "my investors at stripe").
    def _consume_possessive(match: re.Match[str]) -> str:
        phrase = match.group(1).lower()
        for lbl in _LAYER_LOOKUP.get(phrase, ()):
            if lbl not in layers:
                layers.append(lbl)
        return " "

    remainder = _POSSESSIVE_LAYER_RE.sub(_consume_possessive, remainder).strip()

    # Case 2: standalone layer word/phrase (e.g. "family", "lps", "investors", "close friends")
    # WITHOUT triggering on compound phrases like "family office" or "royal family".
    if not layers and remainder:
        stripped = _LEADING_WRAPPER_RE.sub("", remainder).strip().lower()
        if stripped in _LAYER_LOOKUP:
            layers.extend(_LAYER_LOOKUP[stripped])
            remainder = ""

    # Tokenize remaining free text cleanly (safe against FTS5 syntax errors).
    raw_words = [w.lower() for w in _WORD_RE.findall(remainder) if w]
    content_words = [w for w in raw_words if w not in STOP_WORDS]
    if not content_words and raw_words:
        content_words = list(raw_words)

    if not layers and not content_words and not from_filter and not in_filter:
        mode = "browse"
    elif layers and not content_words:
        mode = "layer"
    elif layers and content_words:
        mode = "hybrid"
    else:
        mode = "text"

    return QueryPlan(
        raw=text,
        mode=mode,
        layers=tuple(layers),
        terms=tuple(content_words[:12]),
        phrase_terms=tuple(raw_words[:10]),
        channel=resolved_channel,
        hide_automated=resolved_hide_auto,
        from_filter=from_filter,
        in_filter=in_filter,
    )


def _recency_decay(iso_ts: str, now_ts: float) -> float:
    if not iso_ts:
        return 0.0
    try:
        raw = iso_ts.replace("Z", "+00:00")
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        age_days = max(0.0, (now_ts - dt.timestamp()) / 86400.0)
        return math.exp(-age_days / 365.0)
    except ValueError:
        return 0.0


def _fts_phrase(terms: tuple[str, ...]) -> str:
    return '"' + " ".join(terms) + '"'


def _fts_and(terms: tuple[str, ...]) -> str:
    parts = [f'"{t}"' for t in terms[:-1]]
    last = terms[-1]
    parts.append(f"{last}*" if len(last) >= 2 else f'"{last}"')
    return " AND ".join(parts)


def _fts_or(terms: tuple[str, ...]) -> str:
    return " OR ".join(f"{t}*" if len(t) >= 2 else f'"{t}"' for t in terms)


def _fts_single(term: str) -> str:
    if len(term) >= 2:
        return f'"{term}" OR {term}*'
    return f'"{term}"'


def _parse_json_list(raw: str | None) -> list[Any]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except ValueError:
        return []


def _matches_in_filter(row: sqlite3.Row, needle: str) -> bool:
    if not needle:
        return True
    low = needle.casefold()
    for field in ("location", "company", "school", "headline", "facts_text"):
        val = str(row[field] or "").casefold()
        if low in val:
            return True
    return False


def _matches_from_filter(name: str, aliases: str, needle: str) -> bool:
    if not needle:
        return True
    low = needle.casefold()
    return low in name.casefold() or low in aliases.casefold()


def _search_threads(
    conn: sqlite3.Connection,
    plan: QueryPlan,
    *,
    limit: int,
    now_ts: float,
    layer_parents: set[str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Search conversations and also return per-person matching human thread evidence."""
    where_parts = ["1=1"]
    base_params: list[Any] = []
    if plan.channel != "all":
        where_parts.append("t.channel = ?")
        base_params.append(plan.channel)
    if plan.hide_automated:
        where_parts.append("t.is_automated = 0")
    where_sql = " AND ".join(where_parts)

    # Candidate map: thread_id -> (row, best_bm25_pos, tier_bonus, snippet_html)
    candidates: dict[str, tuple[sqlite3.Row, float, float, str]] = {}

    if plan.mode == "layer" and layer_parents:
        pids = list(layer_parents)[:15]
        ph = ",".join("?" for _ in pids)
        layer_where = where_sql.replace("t.is_automated", "+t.is_automated").replace("t.channel", "+t.channel")
        rows = conn.execute(
            f"""
            SELECT DISTINCT t.*
            FROM thread_people tp
            JOIN threads t ON t.thread_id = tp.thread_id
            WHERE tp.parent_id IN ({ph}) AND {layer_where}
            ORDER BY +t.is_two_way DESC, +t.last_at DESC
            LIMIT ?
            """,
            (*pids, *base_params, limit),
        ).fetchall()
        for r in rows:
            candidates[str(r["thread_id"])] = (r, 1.0, 0.0, "")
    elif plan.mode == "browse" or (not plan.terms and not plan.from_filter and not plan.in_filter):
        rows = conn.execute(
            f"""
            SELECT t.*
            FROM threads t
            WHERE {where_sql}
            ORDER BY t.is_two_way DESC, t.last_at DESC
            LIMIT ?
            """,
            (*base_params, limit),
        ).fetchall()
        for r in rows:
            candidates[str(r["thread_id"])] = (r, 1.0, 0.0, "")
    elif plan.terms:
        fts_tables = ("threads_fts",) if plan.hide_automated else ("threads_fts", "threads_auto_fts")
        phrase_needle = " ".join(plan.phrase_terms).casefold() if len(plan.phrase_terms) >= 2 else ""

        def _run_fts(match_expr: str, tier_bonus: float, cap: int) -> None:
            for tbl in fts_tables:
                table_cap = cap if tbl == "threads_fts" else min(cap, 30)
                try:
                    fts_hits = conn.execute(
                        f"SELECT thread_id, rank FROM {tbl} WHERE {tbl} MATCH ? ORDER BY rank LIMIT ?",
                        (match_expr, table_cap),
                    ).fetchall()
                except sqlite3.OperationalError:
                    continue
                if not fts_hits:
                    continue
                rank_by_id = {str(r[0]): max(0.1, -float(r[1] or 0.0)) for r in fts_hits}
                tids = list(rank_by_id.keys())
                ph = ",".join("?" for _ in tids)
                rows = conn.execute(
                    f"SELECT t.* FROM threads t WHERE t.thread_id IN ({ph}) AND {where_sql.replace('t.is_automated', '+t.is_automated').replace('t.channel', '+t.channel')}",
                    (*tids, *base_params),
                ).fetchall()
                for r in rows:
                    tid = str(r["thread_id"])
                    bm25_pos = rank_by_id.get(tid, 0.1)
                    bonus = tier_bonus
                    if phrase_needle:
                        hay = f"{r['subject']} {r['body_excerpt']}".casefold()
                        if phrase_needle in hay:
                            bonus = max(bonus, 12.0)
                    prev = candidates.get(tid)
                    if prev is None or (bm25_pos + bonus) > (prev[1] + prev[2]):
                        candidates[tid] = (r, bm25_pos, bonus, "")

        if len(plan.terms) >= 2:
            _run_fts(_fts_and(plan.terms), 8.0, 120)
            if len(candidates) < max(limit * 2, 30):
                _run_fts(_fts_or(plan.terms), 0.0, 100)
        else:
            _run_fts(_fts_single(plan.terms[0]), 4.0, 120)
    else:
        # Filter-only query (e.g. from:alice or in:acme)
        rows = conn.execute(
            f"SELECT t.* FROM threads t WHERE {where_sql} ORDER BY t.last_at DESC LIMIT 150",
            base_params,
        ).fetchall()
        for r in rows:
            candidates[str(r["thread_id"])] = (r, 1.0, 0.0, "")

    if not candidates:
        return [], {}

    # Batch-fetch linked people & max warmth for shortlisted threads.
    tids = list(candidates.keys())
    thread_to_people: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for idx in range(0, len(tids), 500):
        chunk = tids[idx : idx + 500]
        ph = ",".join("?" for _ in chunk)
        for r in conn.execute(
            f"""
            SELECT tp.thread_id, tp.parent_id, e.warmth
            FROM thread_people tp
            JOIN entities e ON e.parent_id = tp.parent_id
            WHERE tp.thread_id IN ({ph})
            """,
            chunk,
        ):
            thread_to_people[str(r["thread_id"])].append((str(r["parent_id"]), float(r["warmth"] or 0.0)))

    scored: list[tuple[float, dict[str, Any], list[str]]] = []
    for tid, (row, bm25_pos, tier_bonus, snip_html) in candidates.items():
        if plan.from_filter and not _matches_from_filter(
            str(row["participants_text"] or ""), str(row["subject"] or ""), plan.from_filter
        ):
            continue
        if plan.in_filter:
            haystack = f"{row['subject']} {row['participants_text']} {row['body_excerpt']}".casefold()
            if plan.in_filter.casefold() not in haystack:
                continue

        linked = thread_to_people.get(tid, [])
        max_warmth = max((w for _, w in linked), default=0.0)
        is_two_way = bool(row["is_two_way"])
        sent_count = int(row["sent_count"] or 0)
        is_auto = bool(row["is_automated"])
        recency = _recency_decay(str(row["last_at"] or ""), now_ts)

        two_way_mult = 1.6 if is_two_way else (1.25 if sent_count > 0 else 1.0)
        warmth_mult = 1.0 + 0.15 * max_warmth
        recency_mult = 0.65 + 0.35 * recency
        auto_mult = 0.15 if is_auto else 1.0

        score = (bm25_pos + tier_bonus) * two_way_mult * warmth_mult * recency_mult * auto_mult

        item = {
            "thread_id": tid,
            "channel": str(row["channel"]),
            "subject": str(row["subject"] or "(no subject)"),
            "participants": _parse_json_list(row["participants_json"]),
            "snippet": str(row["snippet"] or ""),
            "snippet_html": snip_html,
            "_excerpt": str(row["body_excerpt"] or row["snippet"] or row["subject"] or ""),
            "message_count": int(row["message_count"] or 0),
            "sent_count": sent_count,
            "is_two_way": is_two_way,
            "is_automated": is_auto,
            "first_at": str(row["first_at"] or ""),
            "last_at": str(row["last_at"] or ""),
            "gmail_url": (
                f"https://mail.google.com/mail/u/0/#all/{row['gmail_thread_id']}"
                if row["channel"] == "gmail" and row["gmail_thread_id"]
                else None
            ),
            "score": round(score, 3),
        }
        scored.append((score, item, [pid for pid, _ in linked]))

    scored.sort(key=lambda x: (x[0], x[1]["last_at"]), reverse=True)

    # Highlight only the top winning results + top evidence entries (saves 90% regex work).
    top_items: list[dict[str, Any]] = []
    for _, item, _ in scored[:limit]:
        raw_ex = str(item.pop("_excerpt", ""))
        item["snippet_html"] = (
            highlight_excerpt(raw_ex, plan.terms) if plan.terms else safe_highlighted_snippet(item["snippet"])
        )
        top_items.append(item)

    # Collect per-person human thread evidence for People cross-boost.
    person_evidence: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for _, item, linked_pids in scored[: max(limit * 3, 60)]:
        if item["is_automated"]:
            continue
        for pid in linked_pids:
            ev_list = person_evidence[pid]
            if len(ev_list) < 3:
                snip = item["snippet_html"]
                if not snip:
                    raw_ex = str(item.get("_excerpt", item["snippet"]))
                    snip = highlight_excerpt(raw_ex, plan.terms) if plan.terms else safe_highlighted_snippet(item["snippet"])
                ev_list.append(
                    {
                        "thread_id": item["thread_id"],
                        "channel": item["channel"],
                        "subject": item["subject"],
                        "snippet_html": snip,
                        "last_at": item["last_at"],
                        "is_two_way": item["is_two_way"],
                        "score": item["score"],
                    }
                )

    return top_items, person_evidence


def _name_match_bonus(display_name: str, aliases_list: list[str], raw_terms: tuple[str, ...]) -> float:
    if not raw_terms:
        return 0.0
    q = " ".join(raw_terms).casefold()
    norm = normalize_name(display_name)
    if norm == q:
        return 25.0
    name_parts = norm.split()
    if len(raw_terms) == 1 and q in name_parts:
        return 16.0
    for al in aliases_list:
        al_norm = normalize_name(str(al))
        if al_norm == q:
            return 18.0
        if len(raw_terms) == 1 and q in al_norm.split():
            return 13.0
    if norm.startswith(q) or any(part.startswith(q) for part in name_parts):
        return 9.0
    for al in aliases_list:
        al_norm = normalize_name(str(al))
        if al_norm.startswith(q):
            return 7.0
    return 0.0


def _search_people(
    conn: sqlite3.Connection,
    plan: QueryPlan,
    person_evidence: dict[str, list[dict[str, Any]]],
    *,
    limit: int,
    now_ts: float,
) -> list[dict[str, Any]]:
    """Search canonical entities with layer filtering, BM25, name/alias bonus, warmth, and thread evidence."""
    # Optional layer membership filter.
    allowed_parents: set[str] | None = None
    if plan.layers:
        ph = ",".join("?" for _ in plan.layers)
        allowed_parents = {
            str(r[0])
            for r in conn.execute(
                f"SELECT DISTINCT parent_id FROM entity_labels WHERE label IN ({ph})",
                plan.layers,
            )
        }
        if not allowed_parents:
            # Graceful fallback: if no contacts have this label yet (e.g. "LP" on a smaller archive),
            # fall back to free-text search instead of returning an empty People list.
            if not plan.phrase_terms:
                return []
            allowed_parents = None
            plan = QueryPlan(
                raw=plan.raw,
                mode="text",
                layers=(),
                terms=plan.terms or plan.phrase_terms,
                phrase_terms=plan.phrase_terms,
                channel=plan.channel,
                hide_automated=plan.hide_automated,
                from_filter=plan.from_filter,
                in_filter=plan.in_filter,
            )

    # Candidate map: parent_id -> (row, bm25_pos, tier_bonus, snippet_html)
    candidates: dict[str, tuple[sqlite3.Row, float, float, str]] = {}

    if plan.mode == "browse":
        rows = conn.execute(
            """
            SELECT * FROM entities
            ORDER BY warmth DESC, two_way_threads DESC, last_interaction_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        for r in rows:
            candidates[str(r["parent_id"])] = (
                r,
                1.0,
                0.0,
                safe_highlighted_snippet(str(r["summary"] or r["headline"] or "")),
            )
    elif plan.mode == "layer":
        assert allowed_parents is not None
        ph = ",".join("?" for _ in plan.layers)
        for r in conn.execute(
            f"""
            SELECT DISTINCT e.*
            FROM entity_labels el
            JOIN entities e ON e.parent_id = el.parent_id
            WHERE el.label IN ({ph})
            ORDER BY +e.warmth DESC, +e.two_way_threads DESC, +e.last_interaction_at DESC
            LIMIT ?
            """,
            (*plan.layers, max(limit * 2, 50)),
        ):
            candidates[str(r["parent_id"])] = (
                r,
                2.0,
                0.0,
                safe_highlighted_snippet(str(r["summary"] or r["headline"] or "")),
            )
    else:
        # Free-text or hybrid (layer + text) search.
        if plan.terms:
            phrase_needle = " ".join(plan.phrase_terms).casefold() if len(plan.phrase_terms) >= 2 else ""
            # 1. Indexed B-tree prefix probe on normalized_name (zero full-table scans!).
            joined_q = " ".join(plan.terms).casefold()
            upper_bound = joined_q + "\uffff"
            for r in conn.execute(
                """
                SELECT * FROM entities
                WHERE normalized_name >= ? AND normalized_name <= ?
                LIMIT 40
                """,
                (joined_q, upper_bound),
            ):
                pid = str(r["parent_id"])
                if allowed_parents is not None and pid not in allowed_parents:
                    continue
                candidates[pid] = (r, 2.0, 4.0, "")

            # 2. Tiered FTS5 query on entity_fts (two separate queries: pure FTS5 rank + PK fetch).
            def _run_entity_fts(match_expr: str, tier_bonus: float, cap: int) -> None:
                try:
                    fts_hits = conn.execute(
                        "SELECT parent_id, rank FROM entity_fts WHERE entity_fts MATCH ? ORDER BY rank LIMIT ?",
                        (match_expr, cap),
                    ).fetchall()
                except sqlite3.OperationalError:
                    return
                if not fts_hits:
                    return
                rank_by_id = {
                    str(r[0]): max(0.1, -float(r[1] or 0.0))
                    for r in fts_hits
                    if allowed_parents is None or str(r[0]) in allowed_parents
                }
                if not rank_by_id:
                    return
                pids = list(rank_by_id.keys())
                ph = ",".join("?" for _ in pids)
                for r in conn.execute(f"SELECT * FROM entities WHERE parent_id IN ({ph})", pids):
                    pid = str(r["parent_id"])
                    bm25_pos = rank_by_id.get(pid, 0.1)
                    bonus = tier_bonus
                    if phrase_needle:
                        hay = f"{r['display_name']} {r['headline']} {r['company']} {r['summary']} {r['facts_text']}".casefold()
                        if phrase_needle in hay:
                            bonus = max(bonus, 12.0)
                    prev = candidates.get(pid)
                    if prev is None or (bm25_pos + bonus) > (prev[1] + prev[2]):
                        candidates[pid] = (r, bm25_pos, bonus, "")

            if len(plan.terms) >= 2:
                _run_entity_fts(_fts_and(plan.terms), 8.0, 120)
                if len(candidates) < max(limit * 2, 30):
                    _run_entity_fts(_fts_or(plan.terms), 0.0, 100)
            else:
                _run_entity_fts(_fts_single(plan.terms[0]), 4.0, 120)

        # 3. Pull in people who have strong matching human thread evidence even if their dossier lacks the keyword.
        missing_ev_pids = [
            pid
            for pid in person_evidence
            if pid not in candidates and (allowed_parents is None or pid in allowed_parents)
        ][:80]
        if missing_ev_pids:
            ph = ",".join("?" for _ in missing_ev_pids)
            for r in conn.execute(f"SELECT * FROM entities WHERE parent_id IN ({ph})", missing_ev_pids):
                pid = str(r["parent_id"])
                top_ev = person_evidence[pid][0]
                candidates[pid] = (r, 0.5, 0.0, top_ev["snippet_html"])

        # 4. If only from/in filters were specified with no terms/layers, scan filtered entities.
        if not plan.terms and not plan.layers and (plan.from_filter or plan.in_filter):
            for r in conn.execute(
                "SELECT * FROM entities ORDER BY warmth DESC, two_way_threads DESC LIMIT 200"
            ):
                candidates[str(r["parent_id"])] = (
                    r,
                    1.0,
                    0.0,
                    safe_highlighted_snippet(str(r["summary"] or r["headline"] or "")),
                )

    scored: list[tuple[float, dict[str, Any]]] = []
    for pid, (row, bm25_pos, tier_bonus, snip_html) in candidates.items():
        if plan.in_filter and not _matches_in_filter(row, plan.in_filter):
            continue
        if plan.from_filter and not _matches_from_filter(
            str(row["display_name"] or ""), str(row["aliases_text"] or ""), plan.from_filter
        ):
            continue

        aliases = [str(a) for a in _parse_json_list(row["aliases_json"])]
        labels = [str(lb) for lb in _parse_json_list(row["labels_json"])]
        tags = [str(t) for t in _parse_json_list(row["tags_json"])]
        channels = [str(c) for c in _parse_json_list(row["channels_json"])]
        warmth = float(row["warmth"] or 0.0)
        recency = _recency_decay(str(row["last_interaction_at"] or ""), now_ts)

        name_bonus = _name_match_bonus(str(row["display_name"] or ""), aliases, plan.terms)
        ev_threads = person_evidence.get(pid, [])
        ev_bonus = min(12.0, sum(float(ev["score"]) for ev in ev_threads[:3]) * 0.25)

        if plan.mode in ("browse", "layer"):
            score = (warmth * 10.0) + min(10.0, int(row["two_way_threads"] or 0) * 0.5) + (recency * 3.0)
        else:
            score = (
                (bm25_pos + tier_bonus + name_bonus + ev_bonus)
                * (1.0 + 0.25 * warmth)
                * (0.8 + 0.35 * recency)
            )

        scored.append(
            (
                score,
                {
                    "parent_id": pid,
                    "display_name": str(row["display_name"] or ""),
                    "aliases": aliases,
                    "title": str(row["title"] or ""),
                    "company": str(row["company"] or ""),
                    "headline": str(row["headline"] or ""),
                    "location": str(row["location"] or ""),
                    "school": str(row["school"] or ""),
                    "linkedin_url": str(row["linkedin_url"] or ""),
                    "warmth": round(warmth, 2),
                    "relationship_kind": str(row["relationship_kind"] or ""),
                    "labels": labels,
                    "tags": tags,
                    "summary": str(row["summary"] or ""),
                    "snippet_html": snip_html,
                    "_raw_snip": str(row["summary"] or row["facts_text"] or row["headline"] or ""),
                    "thread_count": int(row["thread_count"] or 0),
                    "two_way_threads": int(row["two_way_threads"] or 0),
                    "last_interaction_at": str(row["last_interaction_at"] or ""),
                    "channels": channels,
                    "has_logbook": bool(row["has_logbook"]),
                    "logbook_slug": str(row["logbook_slug"] or ""),
                    "matching_threads": ev_threads,
                    "score": round(score, 3),
                },
            )
        )

    scored.sort(
        key=lambda x: (x[0], x[1]["warmth"], x[1]["two_way_threads"], x[1]["last_interaction_at"]),
        reverse=True,
    )
    results: list[dict[str, Any]] = []
    for _, item in scored[:limit]:
        raw_snip = str(item.pop("_raw_snip", ""))
        if not item["snippet_html"]:
            item["snippet_html"] = (
                highlight_excerpt(raw_snip, plan.terms) if plan.terms else safe_highlighted_snippet(raw_snip)
            )
        results.append(item)
    return results


def search_memory(
    root: Path,
    query: str = "",
    *,
    scope: str = "all",
    channel: str = "all",
    include_automated: bool = False,
    limit: int = 25,
) -> dict[str, Any]:
    """Run fast local hybrid search over ``memory_v2.sqlite`` (<50ms typical)."""
    t0 = time.monotonic()
    bounded_limit = max(1, min(100, int(limit)))
    normalized_scope = scope.lower() if scope.lower() in ("all", "people", "threads") else "all"
    plan = plan_query(query, channel=channel, hide_automated=not include_automated)
    now_ts = time.time()

    conn = open_read(root)
    try:
        threads: list[dict[str, Any]] = []
        person_evidence: dict[str, list[dict[str, Any]]] = {}

        layer_parents: set[str] | None = None
        if plan.mode == "layer" and plan.layers:
            ph = ",".join("?" for _ in plan.layers)
            layer_parents = {
                str(r[0])
                for r in conn.execute(
                    f"""
                    SELECT DISTINCT e.parent_id
                    FROM entity_labels el
                    JOIN entities e ON e.parent_id = el.parent_id
                    WHERE el.label IN ({ph})
                    ORDER BY +e.warmth DESC, +e.two_way_threads DESC
                    LIMIT 15
                    """,
                    plan.layers,
                )
            }

        # Always run thread search when scope includes threads OR when free-text query can enrich People.
        if normalized_scope in ("all", "threads") or (normalized_scope == "people" and plan.terms):
            thread_limit = bounded_limit if normalized_scope in ("all", "threads") else min(bounded_limit, 40)
            threads, person_evidence = _search_threads(
                conn, plan, limit=thread_limit, now_ts=now_ts, layer_parents=layer_parents
            )

        people: list[dict[str, Any]] = []
        if normalized_scope in ("all", "people"):
            people = _search_people(conn, plan, person_evidence, limit=bounded_limit, now_ts=now_ts)

        if normalized_scope == "people":
            threads = []
        elif normalized_scope == "threads":
            people = []

        took_ms = round((time.monotonic() - t0) * 1000.0, 2)
        return {
            "query": plan.raw,
            "took_ms": took_ms,
            "plan": {
                "mode": plan.mode,
                "layers": list(plan.layers),
                "terms": list(plan.terms),
                "hide_automated": plan.hide_automated,
                "channel": plan.channel,
                "from_filter": plan.from_filter,
                "in_filter": plan.in_filter,
            },
            "people": people,
            "threads": threads,
        }
    finally:
        conn.close()


def get_person_detail(root: Path, parent_id: str, *, thread_limit: int = 30) -> dict[str, Any] | None:
    """Return full entity dossier + structured facts + recent conversations."""
    if not parent_id:
        return None
    conn = open_read(root)
    try:
        row = conn.execute("SELECT * FROM entities WHERE parent_id = ?", (parent_id,)).fetchone()
        if row is None:
            return None
        facts = [
            {
                "kind": str(f["kind"]),
                "text": str(f["text"]),
                "event_date": str(f["event_date"] or ""),
                "source": str(f["source"] or ""),
            }
            for f in conn.execute(
                "SELECT kind, text, event_date, source FROM entity_facts WHERE parent_id = ? ORDER BY id ASC LIMIT 200",
                (parent_id,),
            )
        ]
        threads = [
            {
                "thread_id": str(t["thread_id"]),
                "channel": str(t["channel"]),
                "subject": str(t["subject"] or "(no subject)"),
                "participants": _parse_json_list(t["participants_json"]),
                "snippet": str(t["snippet"] or ""),
                "message_count": int(t["message_count"] or 0),
                "sent_count": int(t["sent_count"] or 0),
                "is_two_way": bool(t["is_two_way"]),
                "is_automated": bool(t["is_automated"]),
                "first_at": str(t["first_at"] or ""),
                "last_at": str(t["last_at"] or ""),
                "gmail_url": (
                    f"https://mail.google.com/mail/u/0/#all/{t['gmail_thread_id']}"
                    if t["channel"] == "gmail" and t["gmail_thread_id"]
                    else None
                ),
            }
            for t in conn.execute(
                """
                SELECT t.*
                FROM thread_people tp
                JOIN threads t ON t.thread_id = tp.thread_id
                WHERE tp.parent_id = ? AND t.is_automated = 0
                ORDER BY t.last_at DESC
                LIMIT ?
                """,
                (parent_id, max(1, min(100, int(thread_limit)))),
            )
        ]
        return {
            "parent_id": str(row["parent_id"]),
            "display_name": str(row["display_name"] or ""),
            "aliases": [str(a) for a in _parse_json_list(row["aliases_json"])],
            "emails": [str(e) for e in _parse_json_list(row["emails_json"])],
            "phones": [str(p) for p in _parse_json_list(row["phones_json"])],
            "linkedin_url": str(row["linkedin_url"] or ""),
            "public_identifier": str(row["public_identifier"] or ""),
            "headline": str(row["headline"] or ""),
            "title": str(row["title"] or ""),
            "company": str(row["company"] or ""),
            "location": str(row["location"] or ""),
            "school": str(row["school"] or ""),
            "warmth": round(float(row["warmth"] or 0.0), 2),
            "relationship_kind": str(row["relationship_kind"] or ""),
            "labels": [str(lb) for lb in _parse_json_list(row["labels_json"])],
            "tags": [str(t) for t in _parse_json_list(row["tags_json"])],
            "summary": str(row["summary"] or ""),
            "thread_count": int(row["thread_count"] or 0),
            "two_way_threads": int(row["two_way_threads"] or 0),
            "last_interaction_at": str(row["last_interaction_at"] or ""),
            "channels": [str(c) for c in _parse_json_list(row["channels_json"])],
            "has_logbook": bool(row["has_logbook"]),
            "logbook_slug": str(row["logbook_slug"] or ""),
            "facts": facts,
            "threads": threads,
        }
    finally:
        conn.close()


def _verbatim_gmail(paths: SourcePaths, conv_id: int, limit: int) -> list[dict[str, Any]]:
    if not paths.msgvault_db.is_file():
        return []
    mv = open_readonly_sqlite(paths.msgvault_db)
    try:
        msg_cols = {str(r[1]) for r in mv.execute("PRAGMA table_info(messages)")}
        deleted_filter = "m.deleted_at IS NULL"
        if "deleted_from_source_at" in msg_cols:
            deleted_filter += " AND m.deleted_from_source_at IS NULL"
        is_from_me_expr = "COALESCE(m.is_from_me, 0)" if "is_from_me" in msg_cols else "0"
        sent_at_expr = "COALESCE(m.sent_at, m.received_at, '')" if "received_at" in msg_cols else "COALESCE(m.sent_at, '')"
        has_bodies = (
            mv.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='message_bodies'").fetchone()
            is not None
        )
        body_join = "LEFT JOIN message_bodies mb ON mb.message_id = m.id" if has_bodies else ""
        body_cols = "mb.body_text, mb.body_html" if has_bodies else "'' AS body_text, '' AS body_html"
        rows = mv.execute(
            f"""
            SELECT m.id, {sent_at_expr} AS sent_at, {is_from_me_expr} AS is_from_me,
                   m.subject, m.snippet, p.display_name, p.email_address, {body_cols}
            FROM messages m
            LEFT JOIN participants p ON p.id = m.sender_id
            {body_join}
            WHERE m.conversation_id = ? AND {deleted_filter}
            ORDER BY sent_at DESC, m.id DESC
            LIMIT ?
            """,
            (conv_id, limit),
        ).fetchall()
        messages: list[dict[str, Any]] = []
        for r in reversed(rows):
            body = clean_email_body(r["body_text"], r["body_html"], r["snippet"], max_chars=8000)
            from_me = bool(r["is_from_me"])
            sender_email = str(r["email_address"] or "")
            sender_name = str(r["display_name"] or sender_email or ("Me" if from_me else "Unknown"))
            messages.append(
                {
                    "id": str(r["id"]),
                    "sender": "Me" if from_me else sender_name,
                    "sender_address": sender_email,
                    "is_from_me": from_me,
                    "sent_at": str(r["sent_at"] or ""),
                    "subject": str(r["subject"] or ""),
                    "body": body,
                }
            )
        return messages
    finally:
        mv.close()


def _verbatim_whatsapp(
    paths: SourcePaths, chat_jid: str, win_start: str, win_end: str, limit: int
) -> list[dict[str, Any]]:
    if not paths.wacli_db.is_file():
        return []
    wa = open_readonly_sqlite(paths.wacli_db)
    try:
        params: list[Any] = [chat_jid]
        ts_clause = ""
        if win_start.isdigit() and win_end.isdigit():
            ts_clause = "AND m.ts BETWEEN ? AND ?"
            params.extend([int(win_start), int(win_end)])
        params.append(limit)
        rows = wa.execute(
            f"""
            SELECT m.rowid, m.ts, m.from_me, m.sender_jid, m.sender_name,
                   COALESCE(NULLIF(m.display_text, ''), NULLIF(m.text, ''), NULLIF(m.media_caption, ''), '') AS body
            FROM messages m
            WHERE m.chat_jid = ? {ts_clause}
              AND COALESCE(m.revoked, 0) = 0 AND COALESCE(m.deleted_for_me, 0) = 0
            ORDER BY m.ts DESC, m.rowid DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
        messages: list[dict[str, Any]] = []
        for r in reversed(rows):
            body = str(r["body"] or "").strip()
            if not body:
                continue
            from_me = bool(r["from_me"])
            ts = int(r["ts"] or 0)
            val = float(ts) / 1000.0 if ts > 10_000_000_000 else float(ts)
            sent_at = datetime.fromtimestamp(val, tz=timezone.utc).isoformat(timespec="seconds") if val > 0 else ""
            messages.append(
                {
                    "id": str(r["rowid"]),
                    "sender": "Me" if from_me else (str(r["sender_name"] or "") or str(r["sender_jid"] or "").split("@")[0]),
                    "sender_address": str(r["sender_jid"] or ""),
                    "is_from_me": from_me,
                    "sent_at": sent_at,
                    "subject": "",
                    "body": truncate_text(body, 4000),
                }
            )
        return messages
    finally:
        wa.close()


def _verbatim_imessage(
    paths: SourcePaths, chat_id: int, win_start: str, win_end: str, limit: int
) -> list[dict[str, Any]]:
    if not paths.imessage_db.exists():
        return []
    try:
        from packs.ingestion.primitives.discover.messages import chatdb

        im = open_readonly_sqlite(paths.imessage_db, immutable=True)
    except (ImportError, PermissionError, sqlite3.Error, OSError):
        return []
    try:
        msg_cols = {str(r[1]) for r in im.execute("PRAGMA table_info(message)")}
        attr_col = "m.attributedBody AS attributed_body" if "attributedBody" in msg_cols else "NULL AS attributed_body"
        assoc_clause = (
            "AND (m.associated_message_type IS NULL OR m.associated_message_type NOT BETWEEN 2000 AND 3006)"
            if "associated_message_type" in msg_cols
            else ""
        )
        params: list[Any] = [chat_id]
        date_clause = ""
        if win_start and win_end:
            try:
                date_clause = "AND m.date BETWEEN ? AND ?"
                params.extend([int(float(win_start)), int(float(win_end))])
            except ValueError:
                pass
        params.append(limit)
        rows = im.execute(
            f"""
            SELECT m.ROWID AS rowid, m.date, m.is_from_me, m.text, {attr_col}, h.id AS handle
            FROM message m
            JOIN chat_message_join cmj ON cmj.message_id = m.ROWID
            LEFT JOIN handle h ON h.ROWID = m.handle_id
            WHERE cmj.chat_id = ? {date_clause} {assoc_clause}
            ORDER BY m.date DESC, m.ROWID DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
        messages: list[dict[str, Any]] = []
        for r in reversed(rows):
            body = chatdb.message_text(r)
            if not body:
                continue
            from_me = bool(r["is_from_me"])
            messages.append(
                {
                    "id": str(r["rowid"]),
                    "sender": "Me" if from_me else str(r["handle"] or "Contact"),
                    "sender_address": str(r["handle"] or ""),
                    "is_from_me": from_me,
                    "sent_at": chatdb.apple_timestamp_to_iso(r["date"]) or "",
                    "subject": "",
                    "body": truncate_text(body, 4000),
                }
            )
        return messages
    finally:
        im.close()


def get_thread_detail(
    root: Path,
    thread_id: str,
    *,
    paths: SourcePaths | None = None,
    limit: int = 50,
) -> dict[str, Any] | None:
    """Open the source store read-only on demand and return verbatim messages for one thread."""
    if not thread_id:
        return None
    resolved_paths = paths or discover_sources(root)
    bounded = max(1, min(200, int(limit)))

    conn = open_read(root)
    try:
        row = conn.execute("SELECT * FROM threads WHERE thread_id = ?", (thread_id,)).fetchone()
        if row is None:
            return None
        linked_people = [
            {
                "parent_id": str(r["parent_id"]),
                "display_name": str(r["display_name"]),
                "warmth": round(float(r["warmth"] or 0.0), 2),
                "company": str(r["company"] or ""),
                "title": str(r["title"] or ""),
            }
            for r in conn.execute(
                """
                SELECT e.parent_id, e.display_name, e.warmth, e.company, e.title
                FROM thread_people tp
                JOIN entities e ON e.parent_id = tp.parent_id
                WHERE tp.thread_id = ?
                ORDER BY e.warmth DESC
                """,
                (thread_id,),
            )
        ]
    finally:
        conn.close()

    channel = str(row["channel"])
    source_key = str(row["source_key"])
    win_start = str(row["window_start"] or "")
    win_end = str(row["window_end"] or "")

    verbatim_unavailable: str | None = None
    messages: list[dict[str, Any]] = []
    try:
        if channel == "gmail":
            messages = _verbatim_gmail(resolved_paths, int(source_key), bounded)
        elif channel == "whatsapp":
            messages = _verbatim_whatsapp(resolved_paths, source_key, win_start, win_end, bounded)
        elif channel == "imessage":
            messages = _verbatim_imessage(resolved_paths, int(source_key), win_start, win_end, bounded)
    except (PermissionError, sqlite3.Error, OSError, ValueError) as exc:
        verbatim_unavailable = str(exc)

    if not messages and row["body_excerpt"]:
        if verbatim_unavailable is None:
            verbatim_unavailable = "Original source store unavailable; showing indexed excerpt."

    return {
        "thread_id": str(row["thread_id"]),
        "channel": channel,
        "subject": str(row["subject"] or "(no subject)"),
        "participants": _parse_json_list(row["participants_json"]),
        "linked_people": linked_people,
        "message_count": int(row["message_count"] or 0),
        "sent_count": int(row["sent_count"] or 0),
        "is_two_way": bool(row["is_two_way"]),
        "is_automated": bool(row["is_automated"]),
        "first_at": str(row["first_at"] or ""),
        "last_at": str(row["last_at"] or ""),
        "snippet": str(row["snippet"] or ""),
        "body_excerpt": str(row["body_excerpt"] or ""),
        "gmail_url": (
            f"https://mail.google.com/mail/u/0/#all/{row['gmail_thread_id']}"
            if channel == "gmail" and row["gmail_thread_id"]
            else None
        ),
        "messages": messages,
        "truncated": int(row["message_count"] or 0) > len(messages) if messages else False,
        "verbatim_unavailable": verbatim_unavailable,
    }
