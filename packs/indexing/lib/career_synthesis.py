"""Holistic Career Synthesis for the person summary search index.

Replaces sparse/blank raw LinkedIn ``About`` blurbs in the summary search index
with a concise, factual, open-vocabulary synthesis grounded in each person's
full career history, employer descriptions/sectors, and education.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import re
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from packs.shared import models

CAREER_SYNTHESIS_VERSION = "v3_synth_v3"
DEFAULT_MAX_COMPLETION_TOKENS = 400

SYNTH_SYSTEM_PROMPT_V3 = """You write concise, factual, open-vocabulary career syntheses for a professional search index.
Given a person's work history, employer descriptions, education, and LinkedIn bio, write one dense factual prose paragraph (90-180 words; concise for sparse profiles, up to 180 words for rich multi-role careers) that maximizes searchability for recruiting and expert discovery.

Strict Rules:
1. Ground EVERY fact strictly in the provided profile data — never invent company products, industries, client sectors, funding, dates, or roles not supported by the text. If the source bio states multiple same-name people cannot be consolidated, stick strictly to the listed structured roles without merging conflicting biographies.
2. Never merge a position with no listed company into a neighboring employer, and never attribute general bio skills to a specific employer unless the source connects them.
3. Preserve exact credentials and seniority faithfully: keep degree names exact (do not turn "Master's" into "MSc" or "MFE" into "MS"), and never inflate roles (e.g., a Teaching Assistant assisted with courses, not "taught courses"; a contributor contributed, not "built").
4. Tense accuracy: State CURRENT roles (marked [CURRENT]) first in present tense, explaining what each current employer builds, sells, or operates from its description/sectors. State ended/prior roles in past tense ("Previously..."). If NO position is marked [CURRENT], write the entire career strictly in past tense.
5. Completeness for rich profiles: Retain exact current job title(s), all major current/past employers, explicitly named clients/startups/boards from the bio, concrete functional crafts, industries, and education (schools, degrees, fields).
6. Use gender-neutral phrasing (the person's name or "they/their") unless pronouns are explicit in the bio.
7. ZERO meta-commentary: Never mention missing details, gaps, "headline", "unspecified company", "unnamed organization", "does not specify", or "not provided" — simply state available facts cleanly and omit unavailable details.
8. Plain prose paragraph only (no markdown, no bullets, no headings, no decorative symbols)."""


def clip_clean(text: Any, max_chars: int) -> str:
    """Clip text cleanly at sentence or word boundary — never mid-word."""
    s = " ".join(str(text or "").split())
    if len(s) <= max_chars:
        return s
    cut = s[:max_chars]
    for punct in (". ", "! ", "? ", "; "):
        idx = cut.rfind(punct)
        if idx >= int(max_chars * 0.6):
            return cut[: idx + 1].strip()
    sp = cut.rfind(" ")
    return (cut[:sp] if sp > 0 else cut).rstrip(" ,;:-")


def _json_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value.strip():
        try:
            parsed = json.loads(value)
            if isinstance(parsed, list):
                return parsed
        except Exception:
            pass
    return []


def _norm_company_key(name: Any) -> str:
    return " ".join(str(name or "").strip().lower().split())


def compact_profile_for_synthesis(
    person: Mapping[str, Any],
    *,
    company_lookup: Mapping[str, Mapping[str, Any]] | None = None,
) -> str:
    """Render a hydrated or unified person dict into clean structured evidence for synthesis."""
    parts: list[str] = []
    name = str(person.get("full_name") or person.get("name") or "").strip()
    if name:
        parts.append(f"Name: {name}")
    headline = clip_clean(person.get("headline") or "", 220)
    if headline:
        parts.append(f"Headline: {headline}")
    loc = str(person.get("location") or person.get("location_raw") or "").strip()
    if not loc:
        loc = ", ".join(str(person.get(k) or "").strip() for k in ("city", "state", "country") if person.get(k))
    if loc:
        parts.append(f"Location: {loc}")
    bio = clip_clean(person.get("summary") or person.get("about") or "", 800)
    if bio:
        parts.append(f"Bio: {bio}")

    raw_positions = _json_list(person.get("positions") or person.get("work_experiences"))
    positions = [p for p in raw_positions if isinstance(p, Mapping)]
    has_current = any(p.get("is_current") is True for p in positions)
    if positions:
        parts.append(f"Work History (has_current_position={has_current}):")
        for p in positions[:10]:
            is_cur = p.get("is_current") is True
            start = str(p.get("start_date") or p.get("start") or "").strip()
            end = str(p.get("end_date") or p.get("end") or "").strip()
            cur = "CURRENT" if is_cur else f"PAST {start}..{end}".strip()
            title = str(p.get("position_title") or p.get("title") or p.get("position") or p.get("role") or "").strip()
            comp = str(p.get("company_name") or p.get("company") or p.get("organization") or "").strip()
            desc = clip_clean(p.get("description") or p.get("summary") or "", 400)
            cdesc = clip_clean(p.get("company_description") or "", 320)
            secs = _json_list(p.get("company_sectors") or p.get("company_sector_types"))

            if company_lookup and (not cdesc or not secs):
                cmeta = None
                for key_cand in (
                    str(p.get("company_id") or p.get("company_urn") or "").strip(),
                    _norm_company_key(comp),
                ):
                    if key_cand and key_cand in company_lookup:
                        cmeta = company_lookup[key_cand]
                        break
                if cmeta:
                    if not cdesc:
                        cdesc = clip_clean(cmeta.get("description") or cmeta.get("semantic_text") or "", 320)
                    if not secs:
                        secs = _json_list(cmeta.get("sector_types"))

            line = f"- [{cur}] {title} at {comp}" if comp else f"- [{cur}] {title} (no employer listed)"
            if secs:
                line += f" (sectors: {', '.join(str(s) for s in secs[:5])})"
            if cdesc:
                line += f" | Company: {cdesc}"
            if desc:
                line += f" | Role: {desc}"
            parts.append(line)

    edus = [e for e in _json_list(person.get("education")) if isinstance(e, Mapping)]
    if edus:
        edu_strs: list[str] = []
        for e in edus[:4]:
            school = str(e.get("school_name") or e.get("school") or e.get("institution") or "").strip()
            degree = str(e.get("degree") or e.get("degree_name") or "").strip()
            field = str(e.get("field_of_study") or e.get("field") or "").strip()
            txt = " ".join(x for x in (school, degree, field) if x)
            if txt:
                edu_strs.append(txt)
        if edu_strs:
            parts.append("Education: " + "; ".join(edu_strs))

    return "\n".join(parts).strip()


def profile_synthesis_hash(compact_text: str, *, version: str = CAREER_SYNTHESIS_VERSION) -> str:
    return hashlib.sha256(f"{version}\n{compact_text}".encode("utf-8")).hexdigest()[:24]


def _default_openai_call(compact_text: str, *, model: str, api_key: str) -> str:
    payload: dict[str, Any] = {
        "model": model,
        "max_completion_tokens": DEFAULT_MAX_COMPLETION_TOKENS,
        "messages": [
            {"role": "system", "content": SYNTH_SYSTEM_PROMPT_V3},
            {"role": "user", "content": compact_text},
        ],
    }
    if models.takes_reasoning_effort(model):
        payload["reasoning_effort"] = models.INDEX_CAREER_SYNTHESIS_EFFORT
    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            txt = (data["choices"][0]["message"]["content"] or "").strip()
            if txt:
                return txt
        except Exception:
            if attempt < 3:
                time.sleep(1.0 * (attempt + 1))
                continue
    return ""


def _parse_ym(value: Any) -> int:
    """Parse a date-like value into YYYYMM (0 when unparseable)."""
    if isinstance(value, Mapping):
        try:
            year = int(value.get("year") or 0)
            month = int(value.get("month") or 0)
            return year * 100 + month if year > 0 else 0
        except (TypeError, ValueError):
            return 0
    s = str(value or "").strip()
    m = re.match(r"(\d{4})(?:[-/](\d{1,2}))?", s)
    if m:
        year = int(m.group(1))
        month = int(m.group(2)) if m.group(2) else 0
        return year * 100 + month
    return 0


def max_position_ym(person: Mapping[str, Any]) -> int:
    """Return the latest position start YYYYMM across positions/work_experiences."""
    raw_positions = _json_list(person.get("positions") or person.get("work_experiences"))
    best = 0
    for p in raw_positions:
        if not isinstance(p, Mapping):
            continue
        ym = max(
            _parse_ym(p.get("start_date")),
            _parse_ym(p.get("starts_at")),
            _parse_ym(p.get("start")),
            _parse_ym(p.get("start_year")),
        )
        if ym > best:
            best = ym
    return best


def load_synthesis_cache_index(
    paths: Sequence[Path | str],
    *,
    version: str = CAREER_SYNTHESIS_VERSION,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Load syntheses from one or more JSONL cache files, indexed by content hash and person_id."""
    by_hash: dict[str, dict[str, Any]] = {}
    by_person: dict[str, dict[str, Any]] = {}
    for raw_path in paths:
        if not raw_path:
            continue
        path = Path(raw_path)
        if not path.exists():
            continue
        with path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                row_ver = str(row.get("prompt_version") or "").strip()
                if row_ver and version and row_ver != version:
                    continue
                h = str(row.get("hash") or "").strip()
                pid = str(row.get("person_id") or row.get("id") or "").strip()
                txt = str(row.get("summary") or "").strip()
                if not txt:
                    continue
                if h:
                    by_hash[h] = row
                if pid:
                    by_person[pid] = row
    return by_hash, by_person


def load_synthesis_cache(paths: Sequence[Path | str]) -> dict[str, dict[str, Any]]:
    """Load content-hash-keyed syntheses from one or more JSONL cache files."""
    by_hash, _ = load_synthesis_cache_index(paths)
    return by_hash


def synthesize_career_summaries(
    people_rows: Sequence[Mapping[str, Any]],
    *,
    person_id_fn: Callable[[Mapping[str, Any]], str],
    company_lookup: Mapping[str, Mapping[str, Any]] | None = None,
    cache_path: Path | None = None,
    seed_cache_paths: Sequence[Path | str] = (),
    model: str = models.INDEX_CAREER_SYNTHESIS,
    api_key: str | None = None,
    allow_llm: bool = True,
    concurrency: int = 48,
    llm_fn: Callable[[str], str] | None = None,
) -> tuple[dict[str, str], dict[str, int]]:
    """Generate/reuse holistic career syntheses keyed by person_id.

    Returns ``(syntheses_by_person_id, stats)``. Unchanged profiles (matching
    ``profile_synthesis_hash`` or an up-to-date ``cloud_seed`` row for the same
    ``person_id``) hit the cache with zero LLM calls. When ``allow_llm`` is False
    or no API key / ``llm_fn`` is available, returns cached entries only and lets
    callers fall back cleanly to deterministic text.
    """
    cache_sources: list[Path | str] = [*seed_cache_paths, *([cache_path] if cache_path else [])]
    cached_by_hash, cached_by_person = load_synthesis_cache_index(cache_sources)

    resolved_key = (api_key or os.environ.get("OPENAI_API_KEY") or "").strip()
    can_call_llm = bool(allow_llm and (llm_fn is not None or resolved_key))

    syntheses: dict[str, str] = {}
    to_generate: list[tuple[str, str, int, str]] = []
    cache_hits = 0

    for row in people_rows or ():
        pid = person_id_fn(row)
        if not pid:
            continue
        compact = compact_profile_for_synthesis(row, company_lookup=company_lookup)
        if not compact:
            continue
        h = profile_synthesis_hash(compact)
        pos_ym = max_position_ym(row)
        hit = cached_by_hash.get(h)
        if hit is None:
            person_hit = cached_by_person.get(pid)
            if person_hit is not None and person_hit.get("source") == "cloud_seed":
                seed_max_ym = int(person_hit.get("max_start_ym") or 202612)
                if pos_ym <= seed_max_ym:
                    hit = person_hit
        if hit and hit.get("summary"):
            syntheses[pid] = str(hit["summary"])
            cache_hits += 1
        elif can_call_llm:
            to_generate.append((pid, h, pos_ym, compact))

    generated = 0
    failed = 0
    if to_generate:
        call = llm_fn or (lambda text: _default_openai_call(text, model=model, api_key=resolved_key))
        lock = threading.Lock()
        if cache_path:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_fh = cache_path.open("a", encoding="utf-8") if cache_path else None
        try:
            def _worker(item: tuple[str, str, int, str]) -> tuple[str, str, int, str]:
                pid, h, pos_ym, compact = item
                return pid, h, pos_ym, (call(compact) or "").strip()

            max_workers = max(1, min(concurrency, len(to_generate)))
            with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
                for pid, h, pos_ym, txt in ex.map(_worker, to_generate):
                    if txt:
                        with lock:
                            syntheses[pid] = txt
                            generated += 1
                            if cache_fh is not None:
                                cache_fh.write(json.dumps({
                                    "person_id": pid,
                                    "id": pid,
                                    "hash": h,
                                    "max_start_ym": pos_ym,
                                    "prompt_version": CAREER_SYNTHESIS_VERSION,
                                    "model": model,
                                    "summary": txt,
                                }, ensure_ascii=False) + "\n")
                                if generated % 100 == 0:
                                    cache_fh.flush()
                    else:
                        failed += 1
            if cache_fh is not None:
                cache_fh.flush()
        finally:
            if cache_fh is not None:
                cache_fh.close()

    stats = {
        "total_people": len(people_rows or ()),
        "cache_hits": cache_hits,
        "generated": generated,
        "failed": failed,
        "llm_enabled": int(can_call_llm),
    }
    return syntheses, stats
