"""Fast, batched, cancellable, incremental indexer for Powerpacks Memory v2.

Zero LLM calls. Engineered for ~23,000+ people and ~838,000+ Gmail messages plus
WhatsApp/iMessage archives:
- Single WAL SQLite database (``.powerpacks/memory/memory_v2.sqlite``).
- Batched transactions (2,000 rows per commit).
- Throttled atomic status writes (``.powerpacks/memory/status_v2.json``, <= ~3/sec).
- True incremental watermarks per source so "Update Memory" finishes in <1s.
- Cooperative cancellation via ``threading.Event`` so Stop halts cleanly in <1s.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from packs.memory.clean import (
    AUTOMATED_GMAIL_LABELS,
    clean_email_body,
    is_automated_thread,
    normalize_email,
    normalize_name,
    phone_variants,
    truncate_text,
)
from packs.memory.paths import (
    SourcePaths,
    clear_probe_cache,
    discover_sources,
    memory_dir,
    open_readonly_sqlite,
    status_path,
)
from packs.memory.store import (
    get_watermark,
    open_write,
    reset_all_tables,
    set_watermark,
)

BATCH_SIZE = 2000
BODY_FETCH_CHUNK = 500
HIGH_VOLUME_SENDER_THRESHOLD = 20
STATUS_THROTTLE_SECONDS = 0.35

_CANONICAL_TAG_LABELS = {
    "lp": "lp",
    "lps": "lp",
    "limited partner": "lp",
    "limited_partner": "lp",
    "investor": "investor",
    "angel": "investor",
    "vc": "investor",
    "founder": "founder",
    "family": "family",
    "romantic_partner": "romantic_partner",
    "romantic partner": "romantic_partner",
    "partner": "romantic_partner",
    "spouse": "romantic_partner",
    "close_friend": "close_friend",
    "close friend": "close_friend",
    "friend": "friend",
    "coworker": "coworker_past",
    "colleague": "colleague",
    "coworker_current": "coworker_current",
    "coworker_past": "coworker_past",
    "classmate": "classmate",
    "mentor": "mentor_or_advisor",
    "advisor": "mentor_or_advisor",
    "mentor_or_advisor": "mentor_or_advisor",
    "recruiter": "recruiter",
}


class BuildCancelled(Exception):
    """Raised when a build is cancelled via its cooperative stop event."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _iso_month(ts_str: str) -> str:
    if len(ts_str) >= 7 and ts_str[4:5] == "-":
        return ts_str[:7]
    return "unknown"


def _unix_to_iso(ts: int | float | None) -> str:
    if ts is None:
        return ""
    val = float(ts)
    if val <= 0:
        return ""
    if val > 10_000_000_000:
        val /= 1000.0
    try:
        return datetime.fromtimestamp(val, tz=timezone.utc).isoformat(timespec="seconds")
    except (OverflowError, OSError, ValueError):
        return ""


class ProgressTracker:
    """Throttled atomic writer for ``.powerpacks/memory/status_v2.json``."""

    def __init__(self, root: Path, mode: str) -> None:
        self.root = root
        self.path = status_path(root)
        self.mode = mode
        self.started_monotonic = time.monotonic()
        self.started_at = _utc_now()
        self._last_write = 0.0
        self.state: dict[str, Any] = {
            "status": "building",
            "mode": mode,
            "stage": "starting",
            "done": 0,
            "total": 0,
            "percent": 0,
            "message": "Starting Memory build…",
            "started_at": self.started_at,
            "updated_at": self.started_at,
            "elapsed_seconds": 0.0,
            "error": None,
        }

    def update(
        self,
        *,
        stage: str,
        done: int,
        total: int,
        message: str,
        percent: int | None = None,
        force: bool = False,
    ) -> None:
        now = time.monotonic()
        stage_changed = stage != self.state.get("stage")
        pct = percent if percent is not None else (int(min(99, (done * 100) / total)) if total > 0 else 0)
        self.state.update(
            {
                "status": "building",
                "stage": stage,
                "done": done,
                "total": total,
                "percent": max(0, min(100, pct)),
                "message": message,
                "updated_at": _utc_now(),
                "elapsed_seconds": round(now - self.started_monotonic, 2),
                "error": None,
            }
        )
        if force or stage_changed or (now - self._last_write) >= STATUS_THROTTLE_SECONDS:
            self._flush(now)

    def finish(self, status: str, message: str, *, error: str | None = None) -> None:
        now = time.monotonic()
        self.state.update(
            {
                "status": status,
                "stage": status,
                "percent": 100 if status == "ready" else self.state.get("percent", 0),
                "message": message,
                "updated_at": _utc_now(),
                "elapsed_seconds": round(now - self.started_monotonic, 2),
                "error": error,
            }
        )
        self._flush(now)

    def _flush(self, now: float) -> None:
        memory_dir(self.root).mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f"{self.path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
        tmp.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.path)
        self._last_write = now


def read_status_file(root: Path) -> dict[str, Any] | None:
    path = status_path(root)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _check_cancel(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise BuildCancelled("Build cancelled by user")


def _normalize_label(raw: str) -> str:
    val = raw.strip().lower().replace("-", "_").replace(" ", "_")
    if val.startswith("is_"):
        val = val[3:]
    return _CANONICAL_TAG_LABELS.get(val, val)


def _dc_fingerprint(dc: sqlite3.Connection) -> str:
    def _val(sql: str) -> str:
        try:
            row = dc.execute(sql).fetchone()
            return str(row[0]) if row and row[0] is not None else ""
        except sqlite3.Error:
            return ""

    parts = [
        _val("SELECT COUNT(*) FROM families"),
        _val("SELECT COUNT(*) FROM deleted_parents"),
        _val("SELECT COUNT(*) || ':' || COALESCE(MAX(synthesized_at), '') FROM facts"),
        _val("SELECT COUNT(*) || ':' || COALESCE(MAX(updated_at), '') FROM person_labels"),
        _val("SELECT COUNT(*) || ':' || COALESCE(MAX(updated_at), '') FROM person_tags"),
        _val("SELECT COALESCE(MAX(seq), 0) FROM candidate_parent"),
    ]
    return "|".join(parts)


def _load_owner_from_dc(dc: sqlite3.Connection) -> tuple[set[str], set[str]]:
    owner_emails: set[str] = set()
    owner_phones: set[str] = set()
    try:
        row = dc.execute("SELECT payload_json FROM owner LIMIT 1").fetchone()
        if row and row["payload_json"]:
            payload = json.loads(row["payload_json"])
            if isinstance(payload, dict):
                for item in payload.get("emails") or ():
                    addr = normalize_email(item if isinstance(item, str) else str(item.get("value", "")))
                    if addr:
                        owner_emails.add(addr)
                for item in payload.get("phones") or ():
                    raw_phone = item if isinstance(item, str) else str(item.get("value", ""))
                    for variant in phone_variants(raw_phone):
                        owner_phones.add(variant)
    except (sqlite3.Error, ValueError, AttributeError):
        pass
    return owner_emails, owner_phones


def _load_identifier_maps(
    mem: sqlite3.Connection,
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    email_to_parents: dict[str, list[str]] = defaultdict(list)
    phone_to_parents: dict[str, list[str]] = defaultdict(list)
    for row in mem.execute("SELECT kind, normalized_value, parent_id FROM entity_identifiers"):
        kind = str(row["kind"])
        val = str(row["normalized_value"])
        pid = str(row["parent_id"])
        if kind == "email":
            email_to_parents[val].append(pid)
        elif kind == "phone":
            phone_to_parents[val].append(pid)
    return email_to_parents, phone_to_parents


def _format_shared_context(raw: Any) -> list[str]:
    """Turn Deep Context shared_context (string, dict, or list of overlap dicts) into readable lines."""
    if not raw:
        return []
    if isinstance(raw, str):
        text = raw.strip()
        return [text] if text else []
    items = raw if isinstance(raw, list) else [raw]
    lines: list[str] = []
    for item in items:
        if isinstance(item, str):
            text = item.strip()
            if text:
                lines.append(text)
        elif isinstance(item, dict):
            detail = str(item.get("detail") or item.get("summary") or "").strip()
            evidence = str(item.get("evidence") or item.get("context") or "").strip()
            overlap = str(item.get("overlap") or "").strip()
            if detail and evidence:
                lines.append(f"{detail}: {evidence}")
            elif evidence:
                lines.append(evidence)
            elif detail:
                lines.append(f"{overlap}: {detail}" if overlap else detail)
    return lines


def _build_entities(
    mem: sqlite3.Connection,
    paths: SourcePaths,
    *,
    mode: str,
    progress: ProgressTracker,
    cancel: threading.Event | None,
) -> tuple[dict[str, list[str]], dict[str, list[str]], set[str]]:
    """Stage 1: Index canonical entities, aliases, facts, labels, and identifiers from Deep Context."""
    owner_emails: set[str] = set()
    if not paths.deep_context_db.is_file():
        return defaultdict(list), defaultdict(list), owner_emails

    dc = open_readonly_sqlite(paths.deep_context_db)
    try:
        owner_emails, _ = _load_owner_from_dc(dc)
        fp = _dc_fingerprint(dc)
        if mode == "incremental" and fp == get_watermark(mem, "dc_fingerprint"):
            progress.update(
                stage="people",
                done=1,
                total=1,
                percent=20,
                message="People & dossiers up to date",
                force=True,
            )
            e_map, p_map = _load_identifier_maps(mem)
            return e_map, p_map, owner_emails

        deleted: set[str] = set()
        try:
            for row in dc.execute("SELECT parent_id FROM deleted_parents"):
                deleted.add(str(row[0]))
        except sqlite3.Error:
            pass

        # Current candidate -> parent mapping in one O(N) linear pass.
        cand_to_parent: dict[str, str] = {}
        try:
            for row in dc.execute("SELECT candidate_id, parent_id FROM candidate_parent ORDER BY seq ASC"):
                cand_to_parent[str(row[0])] = str(row[1])
        except sqlite3.Error:
            pass

        owner_parents: set[str] = set()
        aliases_by_parent: dict[str, set[str]] = defaultdict(set)
        emails_by_parent: dict[str, set[str]] = defaultdict(set)
        phones_by_parent: dict[str, set[str]] = defaultdict(set)
        facts_by_parent: dict[str, list[dict[str, Any]]] = defaultdict(list)
        labels_by_parent: dict[str, dict[str, str]] = defaultdict(dict)
        tags_by_parent: dict[str, set[str]] = defaultdict(set)
        notes_by_parent: dict[str, list[str]] = defaultdict(list)
        rel_override_by_parent: dict[str, str] = {}
        name_override_by_parent: dict[str, str] = {}
        warmth_fallback: dict[str, float] = {}

        _check_cancel(cancel)

        try:
            for row in dc.execute("SELECT candidate_id, display_name, is_owner FROM candidates"):
                cid = str(row["candidate_id"])
                pid = cand_to_parent.get(cid, cid)
                if int(row["is_owner"] or 0):
                    owner_parents.add(pid)
                dname = str(row["display_name"] or "").strip()
                if dname:
                    aliases_by_parent[pid].add(dname)
        except sqlite3.Error:
            pass

        try:
            for row in dc.execute("SELECT candidate_id, name FROM candidate_names"):
                cid = str(row["candidate_id"])
                pid = cand_to_parent.get(cid, cid)
                nm = str(row["name"] or "").strip()
                if nm:
                    aliases_by_parent[pid].add(nm)
        except sqlite3.Error:
            pass

        try:
            for row in dc.execute("SELECT candidate_id, kind, normalized_value, display_value FROM candidate_identifiers"):
                cid = str(row["candidate_id"])
                pid = cand_to_parent.get(cid, cid)
                kind = str(row["kind"] or "")
                val = str(row["normalized_value"] or row["display_value"] or "").strip()
                if kind == "email":
                    em = normalize_email(val)
                    if em:
                        emails_by_parent[pid].add(em)
                elif kind == "phone":
                    if val:
                        phones_by_parent[pid].add(val)
        except sqlite3.Error:
            pass

        _check_cancel(cancel)

        try:
            for row in dc.execute("SELECT candidate_id, facts_json FROM facts"):
                cid = str(row["candidate_id"])
                pid = cand_to_parent.get(cid, cid)
                try:
                    parsed = json.loads(row["facts_json"])
                except (ValueError, TypeError):
                    continue
                if isinstance(parsed, dict):
                    if parsed.get("is_owner"):
                        owner_parents.add(pid)
                    facts_by_parent[pid].append(parsed)
        except sqlite3.Error:
            pass

        try:
            for row in dc.execute("SELECT candidate_id, labels_json FROM person_labels"):
                cid = str(row["candidate_id"])
                pid = cand_to_parent.get(cid, cid)
                try:
                    parsed = json.loads(row["labels_json"])
                except (ValueError, TypeError):
                    continue
                if not isinstance(parsed, dict):
                    continue
                if parsed.get("is_owner"):
                    owner_parents.add(pid)
                w = parsed.get("warmth")
                if isinstance(w, (int, float)):
                    warmth_fallback[pid] = max(warmth_fallback.get(pid, 0.0), float(w))
                rk = parsed.get("relationship_kind")
                if isinstance(rk, str) and rk.strip():
                    labels_by_parent[pid].setdefault(_normalize_label(rk), "person_labels")
                for key, val in parsed.items():
                    if key.startswith("is_") and key not in ("is_owner", "is_automated_sender", "is_transactional", "is_stranger"):
                        if isinstance(val, (int, float)) and float(val) >= 0.5:
                            labels_by_parent[pid][_normalize_label(key)] = "person_labels"
        except sqlite3.Error:
            pass

        try:
            for row in dc.execute("SELECT candidate_id, tags, relationship_kind, name, note FROM person_tags"):
                cid = str(row["candidate_id"])
                pid = cand_to_parent.get(cid, cid)
                raw_tags = str(row["tags"] or "")
                for tag in raw_tags.split("|"):
                    t = tag.strip()
                    if t:
                        tags_by_parent[pid].add(t)
                        norm_t = _normalize_label(t)
                        if norm_t in _CANONICAL_TAG_LABELS.values():
                            labels_by_parent[pid][norm_t] = "person_tags"
                rk = str(row["relationship_kind"] or "").strip()
                if rk:
                    rel_override_by_parent[pid] = rk
                    labels_by_parent[pid][_normalize_label(rk)] = "person_tags"
                nm = str(row["name"] or "").strip()
                if nm:
                    name_override_by_parent[pid] = nm
                note = str(row["note"] or "").strip()
                if note:
                    notes_by_parent[pid].append(note)
        except sqlite3.Error:
            pass

        families = dc.execute(
            """
            SELECT parent_id, public_identifier, linkedin_url, name, headline, title,
                   company, location, last_interaction, relationship_kind, warmth,
                   labels, tags, is_owner
            FROM families
            """
        ).fetchall()
    finally:
        dc.close()

    total = len(families)
    progress.update(
        stage="people",
        done=0,
        total=max(1, total),
        percent=2,
        message=f"Indexing {total:,} people & dossiers…",
        force=True,
    )

    # Refresh entity tables cleanly.
    mem.executescript(
        """
        DELETE FROM entity_fts;
        DELETE FROM entity_facts;
        DELETE FROM entity_identifiers;
        DELETE FROM entity_labels;
        DELETE FROM entities;
        """
    )

    email_to_parents: dict[str, list[str]] = defaultdict(list)
    phone_to_parents: dict[str, list[str]] = defaultdict(list)

    entity_rows: list[tuple[Any, ...]] = []
    fts_rows: list[tuple[Any, ...]] = []
    fact_rows: list[tuple[Any, ...]] = []
    ident_rows: list[tuple[Any, ...]] = []
    label_rows: list[tuple[Any, ...]] = []

    def _flush_entity_batch() -> None:
        if not entity_rows:
            return
        mem.executemany(
            """
            INSERT OR REPLACE INTO entities (
                parent_id, display_name, normalized_name, aliases_json, aliases_text,
                emails_json, phones_json, linkedin_url, public_identifier, headline,
                title, company, location, school, warmth, relationship_kind,
                labels_json, labels_text, tags_json, summary, facts_text,
                last_interaction_at, fingerprint
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            entity_rows,
        )
        mem.executemany(
            """
            INSERT INTO entity_fts (
                parent_id, display_name, aliases_text, title_company, labels_tags, summary_facts
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            fts_rows,
        )
        if fact_rows:
            mem.executemany(
                "INSERT INTO entity_facts (parent_id, kind, text, event_date, source) VALUES (?, ?, ?, ?, ?)",
                fact_rows,
            )
        if ident_rows:
            mem.executemany(
                "INSERT OR IGNORE INTO entity_identifiers (kind, normalized_value, parent_id) VALUES (?, ?, ?)",
                ident_rows,
            )
        if label_rows:
            mem.executemany(
                "INSERT OR REPLACE INTO entity_labels (parent_id, label, source) VALUES (?, ?, ?)",
                label_rows,
            )
        mem.commit()
        entity_rows.clear()
        fts_rows.clear()
        fact_rows.clear()
        ident_rows.clear()
        label_rows.clear()

    processed = 0
    for fam in families:
        processed += 1
        if processed % BATCH_SIZE == 0:
            _check_cancel(cancel)
            _flush_entity_batch()
            pct = 2 + int((processed / max(1, total)) * 23)
            progress.update(
                stage="people",
                done=processed,
                total=total,
                percent=pct,
                message=f"Indexed {processed:,} / {total:,} people…",
            )

        pid = str(fam["parent_id"])
        if pid in deleted or pid in owner_parents or int(fam["is_owner"] or 0):
            continue

        display_name = name_override_by_parent.get(pid) or str(fam["name"] or "").strip()
        aliases = set(aliases_by_parent.get(pid, ()))
        title = str(fam["title"] or "").strip()
        company = str(fam["company"] or "").strip()
        headline = str(fam["headline"] or "").strip()
        location = str(fam["location"] or "").strip()
        school = ""
        summary_parts: list[str] = []
        facts_chunks: list[str] = []
        seen_fact_keys: set[tuple[str, str]] = set()

        def _add_fact(kind: str, text: str, event_date: str = "", source: str = "deep_context") -> None:
            cleaned = text.strip()
            if not cleaned:
                return
            key = (kind, cleaned.casefold())
            if key in seen_fact_keys:
                return
            seen_fact_keys.add(key)
            fact_rows.append((pid, kind, cleaned, event_date, source))
            facts_chunks.append(cleaned)

        for fdoc in facts_by_parent.get(pid, ()):
            cname = str(fdoc.get("canonical_name") or "").strip()
            if cname:
                if not display_name:
                    display_name = cname
                aliases.add(cname)
            for al in fdoc.get("aliases") or ():
                if isinstance(al, str) and al.strip():
                    aliases.add(al.strip())
            if not title and isinstance(fdoc.get("title"), str) and fdoc["title"].strip():
                title = fdoc["title"].strip()
            if not location and isinstance(fdoc.get("location"), str) and fdoc["location"].strip():
                location = fdoc["location"].strip()
            sch = str(fdoc.get("school") or "").strip()
            fos = str(fdoc.get("field_of_study") or "").strip()
            if sch:
                if not school:
                    school = sch
                _add_fact("school", f"{sch} ({fos})" if fos else sch)
            for emp in fdoc.get("employers") or ():
                if isinstance(emp, str) and emp.strip():
                    _add_fact("employer", emp)
                    if not company:
                        company = emp.strip()
                elif isinstance(emp, dict):
                    emp_name = str(emp.get("name") or emp.get("company") or "").strip()
                    emp_role = str(emp.get("title") or emp.get("role") or "").strip()
                    if emp_name:
                        _add_fact("employer", f"{emp_role} at {emp_name}" if emp_role else emp_name)
                        if not company:
                            company = emp_name
            rel_to_owner = str(fdoc.get("relationship_to_owner") or "").strip()
            if rel_to_owner:
                summary_parts.append(rel_to_owner)
                _add_fact("relationship", rel_to_owner)
            for shared_line in _format_shared_context(fdoc.get("shared_context")):
                summary_parts.append(shared_line)
                _add_fact("shared_context", shared_line)
            for topic in fdoc.get("topics") or ():
                if isinstance(topic, str) and topic.strip():
                    _add_fact("topic", topic)
            for ev in fdoc.get("notable_events") or ():
                if isinstance(ev, str) and ev.strip():
                    _add_fact("event", ev)
                elif isinstance(ev, dict):
                    ev_text = str(ev.get("summary") or ev.get("event") or ev.get("description") or "").strip()
                    ev_date = str(ev.get("date") or "").strip()
                    if ev_text:
                        _add_fact("event", ev_text, event_date=ev_date)

        for note in notes_by_parent.get(pid, ()):
            summary_parts.append(note)
            _add_fact("note", note, source="human_note")

        if not display_name:
            display_name = next(iter(sorted(aliases)), "") or str(fam["public_identifier"] or pid)

        aliases.discard(display_name)
        aliases_list = sorted(a for a in aliases if a and a.casefold() != display_name.casefold())

        # Merge labels from families.labels, person_labels, person_tags, relationship_kind
        person_lbls = dict(labels_by_parent.get(pid, {}))
        try:
            fam_labels = json.loads(fam["labels"] or "[]")
            if isinstance(fam_labels, list):
                for raw_l in fam_labels:
                    if isinstance(raw_l, str) and raw_l.strip():
                        if raw_l in ("is_owner", "is_automated_sender", "is_transactional", "is_stranger"):
                            continue
                        person_lbls.setdefault(_normalize_label(raw_l), "families")
        except ValueError:
            pass

        tags = set(tags_by_parent.get(pid, ()))
        try:
            fam_tags = json.loads(fam["tags"] or "[]")
            if isinstance(fam_tags, list):
                for t in fam_tags:
                    if isinstance(t, str) and t.strip():
                        tags.add(t.strip())
                        nt = _normalize_label(t)
                        if nt in _CANONICAL_TAG_LABELS.values():
                            person_lbls[nt] = "person_tags"
        except ValueError:
            pass

        rel_kind = rel_override_by_parent.get(pid) or str(fam["relationship_kind"] or "").strip()
        if rel_kind:
            person_lbls.setdefault(_normalize_label(rel_kind), "families")

        labels_list = sorted(lbl for lbl in person_lbls if lbl)
        tags_list = sorted(tags)
        for lbl in labels_list:
            label_rows.append((pid, lbl, person_lbls[lbl]))

        raw_warmth = fam["warmth"]
        warmth = float(raw_warmth) if isinstance(raw_warmth, (int, float)) else warmth_fallback.get(pid, 0.0)
        warmth = max(0.0, min(4.0, warmth))

        emails_list = sorted(e for e in emails_by_parent.get(pid, ()) if e not in owner_emails)
        phones_list = sorted(phones_by_parent.get(pid, ()))

        for em in emails_list:
            ident_rows.append(("email", em, pid))
            email_to_parents[em].append(pid)
        for ph in phones_list:
            for variant in phone_variants(ph):
                ident_rows.append(("phone", variant, pid))
                phone_to_parents[variant].append(pid)

        aliases_text = " ".join(aliases_list)
        labels_text = " ".join(lbl.replace("_", " ") for lbl in labels_list)
        title_company = " ".join(part for part in (title, company, headline, location, school) if part)
        labels_tags = " ".join(
            part for part in (labels_text, rel_kind.replace("_", " "), " ".join(tags_list)) if part
        )
        summary = " · ".join(dict.fromkeys(summary_parts))
        facts_text = " | ".join(facts_chunks)
        summary_facts = " ".join(part for part in (summary, facts_text) if part)

        entity_rows.append(
            (
                pid,
                display_name,
                normalize_name(display_name),
                json.dumps(aliases_list, ensure_ascii=False),
                aliases_text,
                json.dumps(emails_list, ensure_ascii=False),
                json.dumps(phones_list, ensure_ascii=False),
                str(fam["linkedin_url"] or ""),
                str(fam["public_identifier"] or ""),
                headline,
                title,
                company,
                location,
                school,
                warmth,
                rel_kind,
                json.dumps(labels_list, ensure_ascii=False),
                labels_text,
                json.dumps(tags_list, ensure_ascii=False),
                truncate_text(summary, 1000),
                truncate_text(facts_text, 3000),
                str(fam["last_interaction"] or ""),
                fp,
            )
        )
        fts_rows.append(
            (
                pid,
                display_name,
                aliases_text,
                title_company,
                labels_tags,
                truncate_text(summary_facts, 3500),
            )
        )

    _flush_entity_batch()
    set_watermark(mem, "dc_fingerprint", fp, _utc_now())
    mem.commit()
    progress.update(
        stage="people",
        done=total,
        total=max(1, total),
        percent=25,
        message=f"Indexed {total:,} people & dossiers",
        force=True,
    )
    return email_to_parents, phone_to_parents, owner_emails


def _upsert_threads_batch(
    mem: sqlite3.Connection,
    thread_rows: list[tuple[Any, ...]],
    human_fts_rows: list[tuple[Any, ...]],
    auto_fts_rows: list[tuple[Any, ...]],
    link_rows: list[tuple[str, str]],
    *,
    incremental: bool,
) -> None:
    if not thread_rows:
        return
    if incremental:
        tids = [row[0] for row in thread_rows]
        for idx in range(0, len(tids), BODY_FETCH_CHUNK):
            chunk = tids[idx : idx + BODY_FETCH_CHUNK]
            placeholders = ",".join("?" for _ in chunk)
            mem.execute(f"DELETE FROM threads_fts WHERE thread_id IN ({placeholders})", chunk)
            mem.execute(f"DELETE FROM threads_auto_fts WHERE thread_id IN ({placeholders})", chunk)
            mem.execute(f"DELETE FROM thread_people WHERE thread_id IN ({placeholders})", chunk)
    mem.executemany(
        """
        INSERT OR REPLACE INTO threads (
            thread_id, channel, source_key, window_start, window_end, subject,
            participants_json, participants_text, snippet, body_excerpt,
            message_count, sent_count, is_two_way, is_automated,
            first_at, last_at, max_source_id, gmail_thread_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        thread_rows,
    )
    if human_fts_rows:
        mem.executemany(
            "INSERT INTO threads_fts (thread_id, subject, participants_text, body_text) VALUES (?, ?, ?, ?)",
            human_fts_rows,
        )
    if auto_fts_rows:
        mem.executemany(
            "INSERT INTO threads_auto_fts (thread_id, subject, participants_text, body_text) VALUES (?, ?, ?, ?)",
            auto_fts_rows,
        )
    if link_rows:
        mem.executemany(
            "INSERT OR IGNORE INTO thread_people (thread_id, parent_id) VALUES (?, ?)",
            link_rows,
        )
    mem.commit()


def _build_gmail(
    mem: sqlite3.Connection,
    paths: SourcePaths,
    *,
    email_to_parents: dict[str, list[str]],
    owner_emails: set[str],
    mode: str,
    progress: ProgressTracker,
    cancel: threading.Event | None,
) -> None:
    """Stage 2: Stream Gmail conversations from msgvault.db with zero-LLM noise filtering."""
    if not paths.msgvault_db.is_file():
        return

    mv = open_readonly_sqlite(paths.msgvault_db)
    try:
        msg_cols = {str(r[1]) for r in mv.execute("PRAGMA table_info(messages)")}
        if not {"id", "conversation_id"}.issubset(msg_cols):
            return

        # Collect Gmail account addresses as owner emails.
        owner = set(owner_emails)
        try:
            for row in mv.execute("SELECT identifier FROM sources WHERE source_type = 'gmail'"):
                addr = normalize_email(row[0])
                if addr:
                    owner.add(addr)
        except sqlite3.Error:
            pass

        watermark = int(get_watermark(mem, "msgvault_max_msg_id") or "0") if mode == "incremental" else 0
        deleted_filter = "deleted_at IS NULL"
        if "deleted_from_source_at" in msg_cols:
            deleted_filter += " AND deleted_from_source_at IS NULL"

        row_max = mv.execute(f"SELECT COALESCE(MAX(id), 0) FROM messages WHERE {deleted_filter}").fetchone()
        max_msg_id = int(row_max[0]) if row_max else 0
        if mode == "incremental" and watermark > 0 and max_msg_id <= watermark:
            progress.update(
                stage="gmail",
                done=1,
                total=1,
                percent=70,
                message="Gmail conversations up to date",
                force=True,
            )
            return

        incremental = mode == "incremental" and watermark > 0
        affected_convs: list[int] | None = None
        if incremental:
            affected_convs = [
                int(r[0])
                for r in mv.execute(
                    f"SELECT DISTINCT conversation_id FROM messages WHERE id > ? AND {deleted_filter}",
                    (watermark,),
                )
            ]
            if not affected_convs:
                set_watermark(mem, "msgvault_max_msg_id", str(max_msg_id), _utc_now())
                mem.commit()
                return
            total_convs = len(affected_convs)
        else:
            row_cnt = mv.execute("SELECT COUNT(*) FROM conversations").fetchone()
            total_convs = max(1, int(row_cnt[0]) if row_cnt else 1)

        fast_inc = incremental and affected_convs is not None and len(affected_convs) < 5000

        # Load participants lookup table (id -> (email_lower, display_name)).
        participants: dict[int, tuple[str, str]] = {}
        try:
            for row in mv.execute("SELECT id, email_address, display_name FROM participants"):
                participants[int(row[0])] = (normalize_email(row[1]), str(row[2] or "").strip())
        except sqlite3.Error:
            pass

        # Identify automated & sent label IDs.
        automated_label_ids: set[int] = set()
        sent_label_ids: set[int] = set()
        try:
            for row in mv.execute("SELECT id, name, system_role FROM labels"):
                lid = int(row[0])
                lname = str(row[1] or "").strip().lower()
                srole = str(row[2] or "").strip().lower()
                if srole == "sent" or lname == "sent":
                    sent_label_ids.add(lid)
                if lname in AUTOMATED_GMAIL_LABELS:
                    automated_label_ids.add(lid)
        except sqlite3.Error:
            pass

        # Pre-load automated and sent message ID sets using label index (scoped on fast incremental).
        automated_msg_ids: set[int] = set()
        sent_msg_ids: set[int] = set()
        if fast_inc:
            assert affected_convs is not None
            for idx in range(0, len(affected_convs), BODY_FETCH_CHUNK):
                chunk = affected_convs[idx : idx + BODY_FETCH_CHUNK]
                ph = ",".join("?" for _ in chunk)
                try:
                    for row in mv.execute(
                        f"""
                        SELECT ml.message_id, ml.label_id
                        FROM message_labels ml
                        JOIN messages m ON m.id = ml.message_id
                        WHERE m.conversation_id IN ({ph})
                        """,
                        chunk,
                    ):
                        mid_val, lid_val = int(row[0]), int(row[1])
                        if lid_val in automated_label_ids:
                            automated_msg_ids.add(mid_val)
                        if lid_val in sent_label_ids:
                            sent_msg_ids.add(mid_val)
                except sqlite3.Error:
                    pass
        else:
            if automated_label_ids:
                ph = ",".join("?" for _ in automated_label_ids)
                try:
                    for row in mv.execute(
                        f"SELECT message_id FROM message_labels WHERE label_id IN ({ph})",
                        tuple(automated_label_ids),
                    ):
                        automated_msg_ids.add(int(row[0]))
                except sqlite3.Error:
                    pass
            if sent_label_ids:
                ph = ",".join("?" for _ in sent_label_ids)
                try:
                    for row in mv.execute(
                        f"SELECT message_id FROM message_labels WHERE label_id IN ({ph})",
                        tuple(sent_label_ids),
                    ):
                        sent_msg_ids.add(int(row[0]))
                except sqlite3.Error:
                    pass

        # Detect high-volume one-way senders (>20 distinct conversations and never sent by owner).
        high_volume_senders: set[str] = set()
        if not fast_inc:
            try:
                owner_pids = {pid for pid, (em, _) in participants.items() if em in owner}
                for row in mv.execute(
                    f"""
                    SELECT sender_id, COUNT(DISTINCT conversation_id) AS convs
                    FROM messages
                    WHERE {deleted_filter} AND sender_id IS NOT NULL
                    GROUP BY sender_id
                    HAVING convs >= ?
                    """,
                    (HIGH_VOLUME_SENDER_THRESHOLD,),
                ):
                    sid = int(row[0])
                    if sid not in owner_pids and sid in participants:
                        em = participants[sid][0]
                        if em:
                            high_volume_senders.add(em)
            except sqlite3.Error:
                pass

        # Load conversation metadata (scoped on fast incremental!).
        conv_meta: dict[int, tuple[str, str]] = {}
        try:
            if fast_inc:
                assert affected_convs is not None
                for idx in range(0, len(affected_convs), BODY_FETCH_CHUNK):
                    chunk = affected_convs[idx : idx + BODY_FETCH_CHUNK]
                    ph = ",".join("?" for _ in chunk)
                    for row in mv.execute(
                        f"SELECT id, source_conversation_id, title FROM conversations WHERE id IN ({ph})",
                        chunk,
                    ):
                        conv_meta[int(row[0])] = (str(row[1] or ""), str(row[2] or "").strip())
            else:
                for row in mv.execute("SELECT id, source_conversation_id, title FROM conversations"):
                    conv_meta[int(row[0])] = (str(row[1] or ""), str(row[2] or "").strip())
        except sqlite3.Error:
            pass

        progress.update(
            stage="gmail",
            done=0,
            total=total_convs,
            percent=26,
            message=f"Indexing {total_convs:,} Gmail conversations…",
            force=True,
        )

        # Build safe SELECT clause compatible with all msgvault schema versions.
        is_from_me_expr = "COALESCE(is_from_me, 0)" if "is_from_me" in msg_cols else "0"
        list_id_expr = "COALESCE(list_id, '')" if "list_id" in msg_cols else "''"
        sent_at_expr = "COALESCE(sent_at, received_at, '')" if "received_at" in msg_cols else "COALESCE(sent_at, '')"
        subject_expr = "COALESCE(subject, '')" if "subject" in msg_cols else "''"
        snippet_expr = "COALESCE(snippet, '')" if "snippet" in msg_cols else "''"
        sender_expr = "sender_id" if "sender_id" in msg_cols else "NULL"

        select_cols = (
            f"id, conversation_id, {sender_expr} AS sender_id, {is_from_me_expr} AS is_from_me, "
            f"{list_id_expr} AS list_id, {sent_at_expr} AS msg_at, {subject_expr} AS subject, "
            f"{snippet_expr} AS snippet"
        )

        has_bodies_table = (
            mv.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='message_bodies'").fetchone()
            is not None
        )
        has_recipients_table = (
            mv.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='message_recipients'").fetchone()
            is not None
        )

        def _iter_rows() -> Any:
            if affected_convs is not None:
                for idx in range(0, len(affected_convs), BODY_FETCH_CHUNK):
                    chunk = affected_convs[idx : idx + BODY_FETCH_CHUNK]
                    ph = ",".join("?" for _ in chunk)
                    cursor = mv.execute(
                        f"SELECT {select_cols} FROM messages WHERE conversation_id IN ({ph}) AND {deleted_filter} "
                        "ORDER BY conversation_id, sent_at DESC, id DESC",
                        chunk,
                    )
                    yield from cursor
            else:
                cursor = mv.execute(
                    f"SELECT {select_cols} FROM messages WHERE {deleted_filter} "
                    "ORDER BY conversation_id, sent_at DESC"
                )
                yield from cursor

        # Stream conversations in batches of BATCH_SIZE to bound peak memory flat.
        pending_convs: list[dict[str, Any]] = []
        processed_convs = 0

        def _flush_gmail_batch() -> None:
            if not pending_convs:
                return
            _check_cancel(cancel)

            # Collect message IDs needing bodies & recipients ONLY for human conversations!
            human_body_ids: list[int] = []
            human_recip_ids: list[int] = []
            for conv in pending_convs:
                if not conv["is_automated"]:
                    human_body_ids.extend(conv["top_msg_ids"][:2])
                    human_recip_ids.extend(conv["top_msg_ids"][:4])

            bodies: dict[int, tuple[str, str]] = {}
            if has_bodies_table and human_body_ids:
                for idx in range(0, len(human_body_ids), BODY_FETCH_CHUNK):
                    chunk = human_body_ids[idx : idx + BODY_FETCH_CHUNK]
                    ph = ",".join("?" for _ in chunk)
                    for r in mv.execute(
                        f"SELECT message_id, body_text, body_html FROM message_bodies WHERE message_id IN ({ph})",
                        chunk,
                    ):
                        bodies[int(r[0])] = (str(r[1] or ""), str(r[2] or ""))

            recips_by_msg: dict[int, list[int]] = defaultdict(list)
            if has_recipients_table and human_recip_ids:
                for idx in range(0, len(human_recip_ids), BODY_FETCH_CHUNK):
                    chunk = human_recip_ids[idx : idx + BODY_FETCH_CHUNK]
                    ph = ",".join("?" for _ in chunk)
                    for r in mv.execute(
                        f"SELECT message_id, participant_id FROM message_recipients WHERE message_id IN ({ph})",
                        chunk,
                    ):
                        recips_by_msg[int(r[0])].append(int(r[1]))

            thread_rows: list[tuple[Any, ...]] = []
            human_fts_rows: list[tuple[Any, ...]] = []
            auto_fts_rows: list[tuple[Any, ...]] = []
            link_rows: list[tuple[str, str]] = []

            for conv in pending_convs:
                cid = conv["cid"]
                thread_id = f"gmail:{cid}"
                src_conv_id, conv_title = conv_meta.get(cid, ("", ""))
                subject = conv["subject"] or conv_title or "(no subject)"
                is_auto = conv["is_automated"]

                # Gather unique participants (senders + recipients for human threads).
                all_pids: set[int] = set(conv["sender_ids"])
                if not is_auto:
                    for mid in conv["top_msg_ids"][:4]:
                        all_pids.update(recips_by_msg.get(mid, ()))

                part_entries: list[dict[str, str]] = []
                part_tokens: list[str] = []
                linked_parents: set[str] = set()

                for pid in all_pids:
                    em, dname = participants.get(pid, ("", ""))
                    if not em and not dname:
                        continue
                    if em in owner:
                        continue
                    matched_parents = email_to_parents.get(em, []) if em else []
                    for parent_id in matched_parents:
                        linked_parents.add(parent_id)
                    part_entries.append(
                        {
                            "name": dname or em,
                            "address": em,
                            "parent_id": matched_parents[0] if matched_parents else "",
                        }
                    )
                    if dname:
                        part_tokens.append(dname)
                    if em:
                        part_tokens.append(em)

                # Limit stored participant list cleanly for huge CC lists.
                if len(part_entries) > 25:
                    part_entries = part_entries[:25]
                participants_text = " ".join(dict.fromkeys(part_tokens))[:800]

                if is_auto:
                    short = truncate_text(conv["latest_snippet"], 240)
                    snippet = short
                    body_excerpt = short
                else:
                    body_parts: list[str] = []
                    for mid in conv["top_msg_ids"][:2]:
                        btext, bhtml = bodies.get(mid, ("", ""))
                        cleaned = clean_email_body(btext, bhtml, conv["latest_snippet"], max_chars=900)
                        if cleaned:
                            body_parts.append(cleaned)
                    joined = "\n\n".join(dict.fromkeys(body_parts)) or conv["latest_snippet"]
                    body_excerpt = truncate_text(joined, 1500)
                    snippet = truncate_text(conv["latest_snippet"] or body_excerpt, 300)

                thread_rows.append(
                    (
                        thread_id,
                        "gmail",
                        str(cid),
                        "",
                        "",
                        truncate_text(subject, 300),
                        json.dumps(part_entries, ensure_ascii=False),
                        participants_text,
                        snippet,
                        body_excerpt,
                        conv["msg_count"],
                        conv["sent_count"],
                        1 if conv["is_two_way"] else 0,
                        1 if is_auto else 0,
                        conv["first_at"],
                        conv["last_at"],
                        conv["max_id"],
                        src_conv_id,
                    )
                )
                fts_entry = (
                    thread_id,
                    truncate_text(subject, 300),
                    participants_text,
                    body_excerpt if body_excerpt else snippet,
                )
                if is_auto:
                    auto_fts_rows.append(fts_entry)
                else:
                    human_fts_rows.append(fts_entry)
                for parent_id in linked_parents:
                    link_rows.append((thread_id, parent_id))

            _upsert_threads_batch(mem, thread_rows, human_fts_rows, auto_fts_rows, link_rows, incremental=incremental)
            pending_convs.clear()

        # Group streamed rows by conversation_id (already ordered by conversation_id, sent_at DESC).
        cur_cid: int | None = None
        cur: dict[str, Any] = {}

        def _finalize_current() -> None:
            nonlocal processed_convs
            if cur_cid is None:
                return
            is_two_way = cur["sent_count"] > 0 and cur["recv_count"] > 0
            sender_emails = [participants[sid][0] for sid in cur["non_owner_sender_ids"] if sid in participants]
            cur["is_two_way"] = is_two_way
            cur["is_automated"] = is_automated_thread(
                sent_count=cur["sent_count"],
                is_two_way=is_two_way,
                sender_emails=sender_emails,
                has_list_id=cur["has_list_id"],
                has_automated_label=cur["has_auto_label"],
                high_volume_senders=high_volume_senders,
            )
            pending_convs.append(cur)
            processed_convs += 1
            if len(pending_convs) >= BATCH_SIZE:
                _flush_gmail_batch()
                pct = 26 + int((min(processed_convs, total_convs) / max(1, total_convs)) * 49)
                progress.update(
                    stage="gmail",
                    done=processed_convs,
                    total=total_convs,
                    percent=min(75, pct),
                    message=f"Indexed {processed_convs:,} / {total_convs:,} Gmail conversations…",
                )

        row_counter = 0
        for row in _iter_rows():
            row_counter += 1
            if row_counter % 4000 == 0:
                _check_cancel(cancel)

            mid = int(row[0])
            cid = int(row[1])
            sid = int(row[2]) if row[2] is not None else None
            is_from_me_col = bool(row[3])
            has_list_id = bool(row[4])
            msg_at = str(row[5] or "")
            subj = str(row[6] or "").strip()
            snip = str(row[7] or "").strip()

            sender_email = participants[sid][0] if (sid is not None and sid in participants) else ""
            is_sent = is_from_me_col or (mid in sent_msg_ids) or (bool(sender_email) and sender_email in owner)
            is_auto_lbl = mid in automated_msg_ids

            if cid != cur_cid:
                _finalize_current()
                cur_cid = cid
                cur = {
                    "cid": cid,
                    "msg_count": 0,
                    "sent_count": 0,
                    "recv_count": 0,
                    "has_list_id": False,
                    "has_auto_label": False,
                    "subject": "",
                    "latest_snippet": "",
                    "first_at": msg_at,
                    "last_at": msg_at,
                    "max_id": mid,
                    "top_msg_ids": [],
                    "sender_ids": set(),
                    "non_owner_sender_ids": set(),
                }

            cur["msg_count"] += 1
            if is_sent:
                cur["sent_count"] += 1
            else:
                cur["recv_count"] += 1
                if sid is not None:
                    cur["non_owner_sender_ids"].add(sid)
            if sid is not None:
                cur["sender_ids"].add(sid)
            if has_list_id:
                cur["has_list_id"] = True
            if is_auto_lbl:
                cur["has_auto_label"] = True
            if not cur["subject"] and subj:
                cur["subject"] = subj
            if not cur["latest_snippet"] and snip:
                cur["latest_snippet"] = snip
            if msg_at:
                if not cur["first_at"] or msg_at < cur["first_at"]:
                    cur["first_at"] = msg_at
                if not cur["last_at"] or msg_at > cur["last_at"]:
                    cur["last_at"] = msg_at
            if mid > cur["max_id"]:
                cur["max_id"] = mid
            if len(cur["top_msg_ids"]) < 4:
                cur["top_msg_ids"].append(mid)

        _finalize_current()
        _flush_gmail_batch()

        set_watermark(mem, "msgvault_max_msg_id", str(max_msg_id), _utc_now())
        mem.commit()
        progress.update(
            stage="gmail",
            done=processed_convs,
            total=max(1, processed_convs),
            percent=75,
            message=f"Indexed {processed_convs:,} Gmail conversations",
            force=True,
        )
    finally:
        mv.close()


def _build_whatsapp(
    mem: sqlite3.Connection,
    paths: SourcePaths,
    *,
    phone_to_parents: dict[str, list[str]],
    mode: str,
    progress: ProgressTracker,
    cancel: threading.Event | None,
) -> None:
    """Stage 3: Index WhatsApp conversations grouped by (chat_jid, YYYY-MM) from wacli.db."""
    if not paths.wacli_db.is_file():
        return

    wa = open_readonly_sqlite(paths.wacli_db)
    try:
        watermark = int(get_watermark(mem, "wacli_max_rowid") or "0") if mode == "incremental" else 0
        max_row = wa.execute("SELECT COALESCE(MAX(rowid), 0) FROM messages").fetchone()
        max_rowid = int(max_row[0]) if max_row else 0
        if mode == "incremental" and watermark > 0 and max_rowid <= watermark:
            progress.update(
                stage="whatsapp",
                done=1,
                total=1,
                percent=85,
                message="WhatsApp messages up to date",
                force=True,
            )
            return

        chats: dict[str, tuple[str, str]] = {}
        try:
            for r in wa.execute("SELECT jid, kind, name FROM chats"):
                chats[str(r[0])] = (str(r[1] or "dm"), str(r[2] or "").strip())
        except sqlite3.Error:
            pass

        contacts: dict[str, tuple[str, str]] = {}
        try:
            for r in wa.execute(
                "SELECT jid, phone, COALESCE(NULLIF(full_name,''), NULLIF(push_name,''), NULLIF(first_name,''), NULLIF(business_name,''), NULLIF(system_name,''), '') FROM contacts"
            ):
                contacts[str(r[0])] = (str(r[1] or ""), str(r[2] or "").strip())
        except sqlite3.Error:
            pass

        group_members: dict[str, list[str]] = defaultdict(list)
        try:
            for r in wa.execute("SELECT group_jid, user_jid FROM group_participants"):
                group_members[str(r[0])].append(str(r[1]))
        except sqlite3.Error:
            pass

        incremental = mode == "incremental" and watermark > 0
        if incremental:
            affected_chats = [
                str(r[0])
                for r in wa.execute("SELECT DISTINCT chat_jid FROM messages WHERE rowid > ?", (watermark,))
            ]
            if not affected_chats:
                set_watermark(mem, "wacli_max_rowid", str(max_rowid), _utc_now())
                mem.commit()
                return
            ph = ",".join("?" for _ in affected_chats)
            rows_iter = wa.execute(
                f"""
                SELECT rowid, chat_jid, chat_name, sender_jid, sender_name, ts, from_me,
                       COALESCE(NULLIF(display_text, ''), NULLIF(text, ''), NULLIF(media_caption, ''), '') AS body
                FROM messages
                WHERE chat_jid IN ({ph}) AND COALESCE(revoked, 0) = 0 AND COALESCE(deleted_for_me, 0) = 0
                ORDER BY chat_jid, ts ASC
                """,
                affected_chats,
            )
        else:
            rows_iter = wa.execute(
                """
                SELECT rowid, chat_jid, chat_name, sender_jid, sender_name, ts, from_me,
                       COALESCE(NULLIF(display_text, ''), NULLIF(text, ''), NULLIF(media_caption, ''), '') AS body
                FROM messages
                WHERE COALESCE(revoked, 0) = 0 AND COALESCE(deleted_for_me, 0) = 0
                ORDER BY chat_jid, ts ASC
                """
            )

        progress.update(
            stage="whatsapp",
            done=0,
            total=max(1, len(chats)),
            percent=76,
            message="Indexing WhatsApp conversations…",
            force=True,
        )

        # Group by (chat_jid, YYYY-MM)
        windows: dict[tuple[str, str], dict[str, Any]] = {}
        row_count = 0
        for row in rows_iter:
            row_count += 1
            if row_count % 4000 == 0:
                _check_cancel(cancel)
            body = str(row[7] or "").strip()
            if not body:
                continue
            rowid = int(row[0])
            chat_jid = str(row[1])
            chat_name = str(row[2] or "").strip()
            sender_jid = str(row[3] or "")
            sender_name = str(row[4] or "").strip()
            ts = int(row[5] or 0)
            from_me = bool(row[6])
            iso = _unix_to_iso(ts)
            month = _iso_month(iso)
            key = (chat_jid, month)
            win = windows.get(key)
            if win is None:
                win = {
                    "chat_jid": chat_jid,
                    "month": month,
                    "chat_name": chat_name,
                    "msg_count": 0,
                    "sent_count": 0,
                    "recv_count": 0,
                    "first_at": iso,
                    "last_at": iso,
                    "first_ts": ts,
                    "last_ts": ts,
                    "max_rowid": rowid,
                    "sender_jids": set(),
                    "sender_names": {},
                    "lines": [],
                }
                windows[key] = win
            win["msg_count"] += 1
            if from_me:
                win["sent_count"] += 1
            else:
                win["recv_count"] += 1
                if sender_jid:
                    win["sender_jids"].add(sender_jid)
            if sender_jid and sender_name:
                win["sender_names"][sender_jid] = sender_name
            if not win["chat_name"] and chat_name:
                win["chat_name"] = chat_name
            if iso and (not win["first_at"] or iso < win["first_at"]):
                win["first_at"] = iso
                win["first_ts"] = ts
            if iso and (not win["last_at"] or iso > win["last_at"]):
                win["last_at"] = iso
                win["last_ts"] = ts
            if rowid > win["max_rowid"]:
                win["max_rowid"] = rowid

            speaker = "Me" if from_me else (sender_name or contacts.get(sender_jid, ("", ""))[1] or sender_jid.split("@")[0])
            win["lines"].append(f"{speaker}: {truncate_text(body, 280)}")

        thread_rows: list[tuple[Any, ...]] = []
        human_fts_rows: list[tuple[Any, ...]] = []
        auto_fts_rows: list[tuple[Any, ...]] = []
        link_rows: list[tuple[str, str]] = []

        for win in windows.values():
            chat_jid = win["chat_jid"]
            month = win["month"]
            kind, meta_name = chats.get(chat_jid, ("dm", ""))
            is_auto = kind in ("broadcast", "newsletter")
            is_two_way = win["sent_count"] > 0 and win["recv_count"] > 0

            # Resolve participants from chat_jid, sender_jids, and group_participants.
            candidate_jids: set[str] = set(win["sender_jids"])
            if kind == "dm":
                candidate_jids.add(chat_jid)
            elif chat_jid in group_members:
                candidate_jids.update(group_members[chat_jid][:25])

            part_entries: list[dict[str, str]] = []
            part_tokens: list[str] = []
            linked_parents: set[str] = set()
            for jid in sorted(candidate_jids):
                phone_raw, cname = contacts.get(jid, ("", ""))
                display = cname or win["sender_names"].get(jid, "") or phone_raw or jid.split("@")[0]
                matched: list[str] = []
                for source_phone in (phone_raw, jid):
                    for variant in phone_variants(source_phone):
                        if variant in phone_to_parents:
                            matched.extend(phone_to_parents[variant])
                for pid in matched:
                    linked_parents.add(pid)
                part_entries.append(
                    {
                        "name": display,
                        "address": phone_raw or jid.split("@")[0],
                        "parent_id": matched[0] if matched else "",
                    }
                )
                if display:
                    part_tokens.append(display)

            subject = meta_name or win["chat_name"] or (part_entries[0]["name"] if part_entries else chat_jid.split("@")[0])
            if month != "unknown":
                subject = f"{subject} ({month})"
            participants_text = " ".join(dict.fromkeys(part_tokens))[:600]
            # Keep the most recent lines fitting 1,500 chars.
            excerpt_lines = win["lines"][-30:]
            body_excerpt = truncate_text("\n".join(excerpt_lines), 1500)
            snippet = truncate_text(win["lines"][-1] if win["lines"] else "", 280)
            thread_id = f"whatsapp:{chat_jid}:{month}"

            thread_rows.append(
                (
                    thread_id,
                    "whatsapp",
                    chat_jid,
                    str(win["first_ts"]),
                    str(win["last_ts"]),
                    truncate_text(subject, 300),
                    json.dumps(part_entries[:25], ensure_ascii=False),
                    participants_text,
                    snippet,
                    body_excerpt,
                    win["msg_count"],
                    win["sent_count"],
                    1 if is_two_way else 0,
                    1 if is_auto else 0,
                    win["first_at"],
                    win["last_at"],
                    win["max_rowid"],
                    "",
                )
            )
            fts_entry = (thread_id, truncate_text(subject, 300), participants_text, body_excerpt)
            if is_auto:
                auto_fts_rows.append(fts_entry)
            else:
                human_fts_rows.append(fts_entry)
            for pid in linked_parents:
                link_rows.append((thread_id, pid))

            if len(thread_rows) >= BATCH_SIZE:
                _check_cancel(cancel)
                _upsert_threads_batch(mem, thread_rows, human_fts_rows, auto_fts_rows, link_rows, incremental=incremental)
                thread_rows.clear()
                human_fts_rows.clear()
                auto_fts_rows.clear()
                link_rows.clear()

        _upsert_threads_batch(mem, thread_rows, human_fts_rows, auto_fts_rows, link_rows, incremental=incremental)
        set_watermark(mem, "wacli_max_rowid", str(max_rowid), _utc_now())
        mem.commit()
        progress.update(
            stage="whatsapp",
            done=len(windows),
            total=max(1, len(windows)),
            percent=85,
            message=f"Indexed {len(windows):,} WhatsApp threads",
            force=True,
        )
    finally:
        wa.close()


def _build_imessage(
    mem: sqlite3.Connection,
    paths: SourcePaths,
    *,
    email_to_parents: dict[str, list[str]],
    phone_to_parents: dict[str, list[str]],
    mode: str,
    progress: ProgressTracker,
    cancel: threading.Event | None,
) -> None:
    """Stage 4: Index iMessage conversations from chat.db (graceful skip if unreadable)."""
    if not paths.imessage_db.exists():
        return
    try:
        from packs.ingestion.primitives.discover.messages import chatdb
    except ImportError:
        return

    try:
        im = open_readonly_sqlite(paths.imessage_db, immutable=True)
    except (PermissionError, sqlite3.Error, OSError):
        progress.update(
            stage="imessage",
            done=0,
            total=1,
            percent=92,
            message="Skipped iMessage (Full Disk Access not granted)",
            force=True,
        )
        return

    try:
        watermark = int(get_watermark(mem, "imessage_max_rowid") or "0") if mode == "incremental" else 0
        max_row = im.execute("SELECT COALESCE(MAX(ROWID), 0) FROM message").fetchone()
        max_rowid = int(max_row[0]) if max_row else 0
        if mode == "incremental" and watermark > 0 and max_rowid <= watermark:
            progress.update(
                stage="imessage",
                done=1,
                total=1,
                percent=92,
                message="iMessage conversations up to date",
                force=True,
            )
            return

        msg_cols = {str(r[1]) for r in im.execute("PRAGMA table_info(message)")}
        has_attr = "attributedBody" in msg_cols
        has_assoc = "associated_message_type" in msg_cols

        chats: dict[int, tuple[str, str]] = {}
        try:
            for r in im.execute("SELECT ROWID, chat_identifier, display_name FROM chat"):
                chats[int(r[0])] = (str(r[1] or ""), str(r[2] or "").strip())
        except sqlite3.Error:
            pass

        handles: dict[int, str] = {}
        try:
            for r in im.execute("SELECT ROWID, id FROM handle"):
                handles[int(r[0])] = str(r[1] or "").strip()
        except sqlite3.Error:
            pass

        chat_handles: dict[int, list[str]] = defaultdict(list)
        try:
            for r in im.execute("SELECT chat_id, handle_id FROM chat_handle_join"):
                h = handles.get(int(r[1]), "")
                if h:
                    chat_handles[int(r[0])].append(h)
        except sqlite3.Error:
            pass

        incremental = mode == "incremental" and watermark > 0
        assoc_clause = (
            "AND (m.associated_message_type IS NULL OR m.associated_message_type NOT BETWEEN 2000 AND 3006)"
            if has_assoc
            else ""
        )
        attr_col = "m.attributedBody AS attributed_body" if has_attr else "NULL AS attributed_body"

        if incremental:
            affected = [
                int(r[0])
                for r in im.execute(
                    "SELECT DISTINCT cmj.chat_id FROM chat_message_join cmj WHERE cmj.message_id > ?",
                    (watermark,),
                )
            ]
            if not affected:
                set_watermark(mem, "imessage_max_rowid", str(max_rowid), _utc_now())
                mem.commit()
                return
            ph = ",".join("?" for _ in affected)
            cursor = im.execute(
                f"""
                SELECT m.ROWID AS rowid, cmj.chat_id, m.handle_id, m.is_from_me, m.date, m.text, {attr_col}
                FROM message m
                JOIN chat_message_join cmj ON cmj.message_id = m.ROWID
                WHERE cmj.chat_id IN ({ph}) {assoc_clause}
                ORDER BY cmj.chat_id, m.date ASC
                """,
                affected,
            )
        else:
            cursor = im.execute(
                f"""
                SELECT m.ROWID AS rowid, cmj.chat_id, m.handle_id, m.is_from_me, m.date, m.text, {attr_col}
                FROM message m
                JOIN chat_message_join cmj ON cmj.message_id = m.ROWID
                WHERE 1=1 {assoc_clause}
                ORDER BY cmj.chat_id, m.date ASC
                """
            )

        progress.update(
            stage="imessage",
            done=0,
            total=max(1, len(chats)),
            percent=86,
            message="Indexing iMessage conversations…",
            force=True,
        )

        windows: dict[tuple[int, str], dict[str, Any]] = {}
        row_count = 0
        for row in cursor:
            row_count += 1
            if row_count % 4000 == 0:
                _check_cancel(cancel)
            text = chatdb.message_text(row)
            if not text:
                continue
            rowid = int(row["rowid"])
            chat_id = int(row["chat_id"])
            hid = int(row["handle_id"]) if row["handle_id"] is not None else None
            from_me = bool(row["is_from_me"])
            raw_date = row["date"]
            iso = chatdb.apple_timestamp_to_iso(raw_date) or ""
            month = _iso_month(iso)
            key = (chat_id, month)
            win = windows.get(key)
            if win is None:
                win = {
                    "chat_id": chat_id,
                    "month": month,
                    "msg_count": 0,
                    "sent_count": 0,
                    "recv_count": 0,
                    "first_at": iso,
                    "last_at": iso,
                    "first_date": raw_date,
                    "last_date": raw_date,
                    "max_rowid": rowid,
                    "handles": set(),
                    "lines": [],
                }
                windows[key] = win
            win["msg_count"] += 1
            if from_me:
                win["sent_count"] += 1
            else:
                win["recv_count"] += 1
            handle_str = handles.get(hid, "") if hid is not None else ""
            if handle_str:
                win["handles"].add(handle_str)
            if iso and (not win["first_at"] or iso < win["first_at"]):
                win["first_at"] = iso
                win["first_date"] = raw_date
            if iso and (not win["last_at"] or iso > win["last_at"]):
                win["last_at"] = iso
                win["last_date"] = raw_date
            if rowid > win["max_rowid"]:
                win["max_rowid"] = rowid
            speaker = "Me" if from_me else (handle_str or "Contact")
            win["lines"].append(f"{speaker}: {truncate_text(text, 280)}")

        thread_rows: list[tuple[Any, ...]] = []
        human_fts_rows: list[tuple[Any, ...]] = []
        auto_fts_rows: list[tuple[Any, ...]] = []
        link_rows: list[tuple[str, str]] = []

        for win in windows.values():
            chat_id = win["chat_id"]
            month = win["month"]
            chat_ident, chat_dname = chats.get(chat_id, ("", ""))
            all_handles = set(win["handles"]) | set(chat_handles.get(chat_id, ()))
            if chat_ident and not chat_ident.startswith("chat"):
                all_handles.add(chat_ident)

            part_entries: list[dict[str, str]] = []
            part_tokens: list[str] = []
            linked_parents: set[str] = set()
            for h in sorted(all_handles):
                matched: list[str] = []
                if "@" in h:
                    em = normalize_email(h)
                    if em in email_to_parents:
                        matched.extend(email_to_parents[em])
                else:
                    for variant in phone_variants(h):
                        if variant in phone_to_parents:
                            matched.extend(phone_to_parents[variant])
                for pid in matched:
                    linked_parents.add(pid)
                part_entries.append(
                    {"name": h, "address": h, "parent_id": matched[0] if matched else ""}
                )
                part_tokens.append(h)

            is_two_way = win["sent_count"] > 0 and win["recv_count"] > 0
            # Short-code SMS alerts (5-6 digit handles with 0 owner replies) are automated.
            is_auto = (
                not is_two_way
                and win["sent_count"] == 0
                and bool(all_handles)
                and all(h.isdigit() and len(h) <= 6 for h in all_handles)
            )
            subject = chat_dname or (part_entries[0]["name"] if part_entries else f"Chat {chat_id}")
            if month != "unknown":
                subject = f"{subject} ({month})"
            participants_text = " ".join(dict.fromkeys(part_tokens))[:600]
            body_excerpt = truncate_text("\n".join(win["lines"][-30:]), 1500)
            snippet = truncate_text(win["lines"][-1] if win["lines"] else "", 280)
            thread_id = f"imessage:{chat_id}:{month}"

            thread_rows.append(
                (
                    thread_id,
                    "imessage",
                    str(chat_id),
                    str(win["first_date"] or ""),
                    str(win["last_date"] or ""),
                    truncate_text(subject, 300),
                    json.dumps(part_entries[:25], ensure_ascii=False),
                    participants_text,
                    snippet,
                    body_excerpt,
                    win["msg_count"],
                    win["sent_count"],
                    1 if is_two_way else 0,
                    1 if is_auto else 0,
                    win["first_at"],
                    win["last_at"],
                    win["max_rowid"],
                    "",
                )
            )
            fts_entry = (thread_id, truncate_text(subject, 300), participants_text, body_excerpt)
            if is_auto:
                auto_fts_rows.append(fts_entry)
            else:
                human_fts_rows.append(fts_entry)
            for pid in linked_parents:
                link_rows.append((thread_id, pid))

            if len(thread_rows) >= BATCH_SIZE:
                _check_cancel(cancel)
                _upsert_threads_batch(mem, thread_rows, human_fts_rows, auto_fts_rows, link_rows, incremental=incremental)
                thread_rows.clear()
                human_fts_rows.clear()
                auto_fts_rows.clear()
                link_rows.clear()

        _upsert_threads_batch(mem, thread_rows, human_fts_rows, auto_fts_rows, link_rows, incremental=incremental)
        set_watermark(mem, "imessage_max_rowid", str(max_rowid), _utc_now())
        mem.commit()
        progress.update(
            stage="imessage",
            done=len(windows),
            total=max(1, len(windows)),
            percent=92,
            message=f"Indexed {len(windows):,} iMessage threads",
            force=True,
        )
    except (PermissionError, sqlite3.Error, OSError):
        pass
    finally:
        im.close()


def _build_logbook(mem: sqlite3.Connection, paths: SourcePaths) -> None:
    """Stage 5: Link any saved Powerpacks logbook entries onto canonical entities."""
    manifest = paths.logbook_dir / "manifest.json"
    if not manifest.is_file():
        return
    try:
        raw = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    entries: list[tuple[str, dict[str, Any]]] = []
    if isinstance(raw, dict):
        inner = raw.get("entries")
        if isinstance(inner, dict):
            entries = [(str(k), v) for k, v in inner.items() if isinstance(v, dict)]
        elif isinstance(inner, list):
            entries = [(str(v.get("slug", "")), v) for v in inner if isinstance(v, dict)]
        else:
            entries = [(str(k), v) for k, v in raw.items() if isinstance(v, dict)]
    updates: list[tuple[str, str]] = []
    for slug, meta in entries:
        pid = str(meta.get("parent_id") or "").strip()
        resolved_slug = str(meta.get("slug") or slug).strip()
        if pid and resolved_slug:
            updates.append((resolved_slug, pid))
    if updates:
        mem.executemany(
            "UPDATE entities SET has_logbook = 1, logbook_slug = ? WHERE parent_id = ?",
            updates,
        )
        mem.commit()


def _backfill_entity_stats(mem: sqlite3.Connection, progress: ProgressTracker) -> None:
    """Stage 6: Backfill thread_count, two_way_threads, last_interaction_at, channels_json."""
    progress.update(
        stage="finalizing",
        done=0,
        total=1,
        percent=95,
        message="Updating interaction stats & finalizing index…",
        force=True,
    )
    rows = mem.execute(
        """
        SELECT
            tp.parent_id,
            COUNT(*) AS thread_count,
            SUM(CASE WHEN t.is_two_way = 1 THEN 1 ELSE 0 END) AS two_way_threads,
            MAX(t.last_at) AS last_at,
            GROUP_CONCAT(DISTINCT t.channel) AS channels
        FROM thread_people tp
        JOIN threads t ON t.thread_id = tp.thread_id
        WHERE t.is_automated = 0
        GROUP BY tp.parent_id
        """
    ).fetchall()

    updates: list[tuple[int, int, str, str, str]] = []
    for r in rows:
        chans = sorted({c for c in str(r["channels"] or "").split(",") if c})
        updates.append(
            (
                int(r["thread_count"] or 0),
                int(r["two_way_threads"] or 0),
                str(r["last_at"] or ""),
                json.dumps(chans),
                str(r["parent_id"]),
            )
        )
    if updates:
        for idx in range(0, len(updates), BATCH_SIZE):
            mem.executemany(
                """
                UPDATE entities
                SET thread_count = ?,
                    two_way_threads = ?,
                    last_interaction_at = CASE
                        WHEN ? > last_interaction_at THEN ?
                        ELSE last_interaction_at
                    END,
                    channels_json = ?
                WHERE parent_id = ?
                """,
                [(tc, tw, la, la, ch, pid) for tc, tw, la, ch, pid in updates[idx : idx + BATCH_SIZE]],
            )
            mem.commit()


def build_memory(
    root: Path,
    *,
    mode: str = "incremental",
    paths: SourcePaths | None = None,
    cancel: threading.Event | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Build or incrementally update ``.powerpacks/memory/memory_v2.sqlite``."""
    if mode not in ("incremental", "rebuild"):
        raise ValueError(f"Unsupported build mode: {mode}")

    resolved_paths = paths or discover_sources(root)
    started = time.monotonic()
    progress = ProgressTracker(root, mode)
    progress.update(
        stage="starting",
        done=0,
        total=1,
        percent=1,
        message="Opening local Memory database…",
        force=True,
    )
    if on_progress:
        on_progress(dict(progress.state))

    mem = open_write(root)
    try:
        if mode == "rebuild":
            reset_all_tables(mem)

        _check_cancel(cancel)
        email_to_parents, phone_to_parents, owner_emails = _build_entities(
            mem, resolved_paths, mode=mode, progress=progress, cancel=cancel
        )
        _check_cancel(cancel)
        _build_gmail(
            mem,
            resolved_paths,
            email_to_parents=email_to_parents,
            owner_emails=owner_emails,
            mode=mode,
            progress=progress,
            cancel=cancel,
        )
        _check_cancel(cancel)
        _build_whatsapp(
            mem,
            resolved_paths,
            phone_to_parents=phone_to_parents,
            mode=mode,
            progress=progress,
            cancel=cancel,
        )
        _check_cancel(cancel)
        _build_imessage(
            mem,
            resolved_paths,
            email_to_parents=email_to_parents,
            phone_to_parents=phone_to_parents,
            mode=mode,
            progress=progress,
            cancel=cancel,
        )
        _check_cancel(cancel)
        _build_logbook(mem, resolved_paths)
        _backfill_entity_stats(mem, progress)

        elapsed = round(time.monotonic() - started, 2)
        now_iso = _utc_now()
        mem.executemany(
            "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
            [
                ("built_at", now_iso),
                ("build_seconds", str(elapsed)),
                ("mode", mode),
                ("complete", "1"),
            ],
        )
        mem.commit()
        clear_probe_cache()
        progress.finish("ready", f"Memory ready ({elapsed:.1f}s)")
        return dict(progress.state)
    except BuildCancelled:
        mem.commit()
        progress.finish("stopped", "Build stopped")
        return dict(progress.state)
    except Exception as exc:
        mem.rollback()
        progress.finish("error", f"Build failed: {exc}", error=str(exc))
        raise
    finally:
        mem.close()
