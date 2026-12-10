#!/usr/bin/env python3
"""Class search: people from one school's graduating class, ranked for a hiring brief, handed out N a day.

One folder per candidate list, `.powerpacks/class-search/<list>/`:
  brief.md       the hiring brief: first line is the query, each `- ` line an expected trait
  people.jsonl   everyone collected from the school's People tab (url, name, headline, location)
  pages.json     the alumni pages already read, so `collect` resumes where it stopped
  profiles.jsonl the full profile of each person (RapidAPI, through the shared profile cache)
  ranked.csv     everyone scored against the brief, best first, with saved Talent Index scores
  sent.json      everyone already handed out, so no day repeats a person
  exports/<date>_<list>_day<N>.csv

Commands (each prints one JSON summary):
  collect  --list L --school-id ID --year Y [--function F ...] [--geo G ...] [--max-pages N]
  profiles --list L
  rank     --list L            (LLM rerank against brief.md; reads saved Talent Index scores, free)
  day      --list L [--size 20] [--date YYYY-MM-DD]

Collecting uses the user's own LinkedIn session and its one daily budget
(linkedin_session.DAY_CAP); a run reads as many pages as the budget allows and the next
run continues. Talent Index scores are read, never started: an unscored person shows blank.

Created: 2026-12-04
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from packs.ingestion.primitives.discover.linkedin import linkedin_session  # noqa: E402
from packs.ingestion.schemas.people_schema import extract_public_identifier  # noqa: E402

LISTS = ROOT / ".powerpacks/class-search"
PROFILE_CACHE = ROOT / ".powerpacks/network-import/profile_cache_v2"
RERANK = ROOT / "packs/search/primitives/llm_rerank_candidates/llm_rerank_candidates.py"
SLICE_CAP = 1000  # LinkedIn shows at most about this many people per filter set


def emit(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True))


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []


def append_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("a") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")


def read_json(path: Path, default: Any) -> Any:
    return json.loads(path.read_text()) if path.exists() else default


def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True))


# ── collect ─────────────────────────────────────────────────────────────────────

def next_pages(state: dict[str, Any], slices: list[dict[str, Any]], limit: int) -> list[dict[str, Any]]:
    """The next unread page of each slice, round-robin, until `limit`. A slice is done when a
    page comes back short or it reaches its total (capped at SLICE_CAP)."""
    pages = []
    for page_index in range(SLICE_CAP // linkedin_session.ALUMNI_PAGE):
        for item in slices:
            key = slice_key(item)
            done = state.setdefault(key, {"next": 0, "total": None, "finished": False})
            start = page_index * linkedin_session.ALUMNI_PAGE
            if done["finished"] or start != done["next"]:
                continue
            if done["total"] is not None and start >= min(done["total"], SLICE_CAP):
                continue  # past the end LinkedIn reported
            pages.append({**item, "start": start})
            done["next"] = start + linkedin_session.ALUMNI_PAGE  # tentative; `collect` confirms from the answer
            if len(pages) >= limit:
                return pages
    return pages


def slice_key(item: dict[str, Any]) -> str:
    return "/".join(str(item.get(k) or "") for k in ("school_id", "year", "function", "geo"))


def collect(folder: Path, slices: list[dict[str, Any]], max_pages: int, browse=linkedin_session.alumni) -> dict[str, Any]:
    state_path, people_path = folder / "pages.json", folder / "people.jsonl"
    state = read_json(state_path, {})
    planned = next_pages(json.loads(json.dumps(state)), slices, max_pages)
    result = browse(planned) if planned else {"status": "completed", "pages": [], "not_run": 0}
    known = {row["url"] for row in read_jsonl(people_path)}
    new = []
    for page in result["pages"]:
        done = state.setdefault(slice_key(page), {"next": 0, "total": None, "finished": False})
        if page.get("error"):
            continue  # not marked read: the next run asks again
        done["total"] = page["count"]
        done["next"] = page["start"] + linkedin_session.ALUMNI_PAGE
        done["finished"] = len(page["people"]) < linkedin_session.ALUMNI_PAGE or done["next"] >= min(page["count"], SLICE_CAP)
        for person in page["people"]:
            if person["url"] and person["url"] not in known:
                known.add(person["url"])
                new.append({**person, "year": page["year"], "school_id": page["school_id"]})
    append_jsonl(people_path, new)
    write_json(state_path, state)
    unfinished = sum(1 for item in slices if not state.get(slice_key(item), {}).get("finished"))
    return {"command": "collect", "status": result["status"], "pages_read": len(result["pages"]),
            "new_people": len(new), "people": len(known), "slices_unfinished": unfinished,
            "requests_today": result.get("requests_today"), "day_cap": result.get("day_cap")}


# ── profiles ────────────────────────────────────────────────────────────────────

def compact(normalized: dict[str, Any]) -> dict[str, Any]:
    from packs.search.primitives.fetch_person_profile.fetch_person_profile import summary_from_normalized
    return summary_from_normalized(normalized, source="rapidapi")


def profiles(folder: Path, fetch=None) -> dict[str, Any]:
    if fetch is None:
        from packs.ingestion.primitives.enrich.rapidapi_client import rapidapi_profile

        def fetch(slug: str, url: str) -> dict[str, Any]:
            return rapidapi_profile(slug, url, cache_dir=PROFILE_CACHE)
    path = folder / "profiles.jsonl"
    have = {row["url"] for row in read_jsonl(path)}
    added, failed = [], 0
    for person in read_jsonl(folder / "people.jsonl"):
        slug = extract_public_identifier(person["url"]) or ""
        if person["url"] in have or not slug:
            continue
        normalized = fetch(slug, person["url"]).get("normalized_profile") or {}
        if normalized.get("success") is not True:
            failed += 1  # not saved: the next run tries again
            continue
        added.append({"url": person["url"], "year": person.get("year"), "profile": compact(normalized)})
    append_jsonl(path, added)
    return {"command": "profiles", "new_profiles": len(added), "failed": failed, "profiles": len(have) + len(added)}


# ── rank ────────────────────────────────────────────────────────────────────────

def read_brief(path: Path) -> tuple[str, list[str]]:
    lines = [line.strip() for line in path.read_text().splitlines() if line.strip()]
    if not lines:
        raise ValueError(f"{path} is empty: write the query on the first line and one '- trait' per line")
    return lines[0], [line[2:].strip() for line in lines[1:] if line.startswith("- ")]


def saved_taste(urls: list[str], post=None) -> dict[str, float]:
    """Talent Index scores Reporting already saved (free; never starts scoring)."""
    if post is None:
        from packs.indexing.primitives.fetch_taste_scores.fetch_taste_scores import api_post
        post = api_post(ROOT)
    scores = {}
    for i in range(0, len(urls), 100):
        batch = urls[i:i + 100]
        answer = post("/v2/taste/people", {"linkedin_urls": batch, "scoring_mode": "employee"})
        for url, result in zip(batch, answer.get("results") or []):
            if result.get("score") is not None:
                scores[url] = float(result["score"])
    return scores


def rank(folder: Path, rerank=None, post=None) -> dict[str, Any]:
    query, traits = read_brief(folder / "brief.md")
    rows = read_jsonl(folder / "profiles.jsonl")
    if not rows:
        raise ValueError("no profiles yet: run `collect` then `profiles` first")
    items = folder / "rank-input.jsonl"
    items.write_text("".join(json.dumps({"id": row["url"], **row["profile"]}) + "\n" for row in rows))
    out = folder / "rank-output.jsonl"
    if rerank is None:
        def rerank(in_path: Path, out_path: Path) -> None:
            cmd = [sys.executable, str(RERANK), "--in", str(in_path), "--out", str(out_path), "--query", query]
            for trait in traits:
                cmd += ["--traits", trait]
            subprocess.run(cmd, check=True, cwd=ROOT)
    rerank(items, out)
    scored = {row["id"]: row for row in read_jsonl(out)}
    taste = saved_taste([row["url"] for row in rows], post)
    ranked = []
    for row in rows:
        verdict = scored.get(row["url"]) or {}
        ranked.append({"name": row["profile"].get("full_name"), "linkedin_url": row["url"], "class": row.get("year"),
                       "headline": row["profile"].get("headline"), "fit": round(float(verdict.get("score") or 0), 3),
                       "talent_index": taste.get(row["url"], ""), "why": verdict.get("reason") or verdict.get("error") or ""})
    ranked.sort(key=lambda r: (-r["fit"], -(r["talent_index"] or 0)))
    write_csv(folder / "ranked.csv", ranked)
    return {"command": "rank", "ranked": len(ranked), "fit_0_5_plus": sum(r["fit"] >= 0.5 for r in ranked),
            "with_talent_index": len(taste), "file": str(folder / "ranked.csv")}


# ── day ─────────────────────────────────────────────────────────────────────────

def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]) if rows else ["linkedin_url"])
        writer.writeheader()
        writer.writerows(rows)


def day(folder: Path, size: int, on: str) -> dict[str, Any]:
    with (folder / "ranked.csv").open(newline="") as handle:
        ranked = list(csv.DictReader(handle))
    sent = read_json(folder / "sent.json", {"days": []})
    already = {url for d in sent["days"] for url in d["urls"]}
    picks = [row for row in ranked if row["linkedin_url"] not in already][:size]
    if not picks:
        return {"command": "day", "status": "empty", "message": "everyone ranked has been handed out"}
    number = len(sent["days"]) + 1
    path = folder / "exports" / f"{on}_{folder.name}_day{number}.csv"
    write_csv(path, picks)
    sent["days"].append({"day": number, "date": on, "urls": [row["linkedin_url"] for row in picks]})
    write_json(folder / "sent.json", sent)
    return {"command": "day", "day": number, "people": len(picks), "file": str(path),
            "left": sum(1 for row in ranked if row["linkedin_url"] not in already) - len(picks)}


# ── CLI ─────────────────────────────────────────────────────────────────────────

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("collect", "profiles", "rank", "day"):
        sub = commands.add_parser(name)
        sub.add_argument("--list", required=True, help="the candidate list's name, e.g. stanford-2025")
        if name == "collect":
            sub.add_argument("--school-id", type=int, required=True)
            sub.add_argument("--year", type=int, action="append", required=True)
            sub.add_argument("--function", action="append", default=[], help="slice by current job function id")
            sub.add_argument("--geo", action="append", default=[], help="slice by LinkedIn geo id")
            sub.add_argument("--max-pages", type=int, default=linkedin_session.DAY_CAP)
        if name == "day":
            sub.add_argument("--size", type=int, default=20)
            sub.add_argument("--date", default=date.today().isoformat())
    args = parser.parse_args(argv)
    folder = LISTS / args.list
    folder.mkdir(parents=True, exist_ok=True)
    try:
        if args.command == "collect":
            slices = [{"school_id": args.school_id, "year": year, "function": function, "geo": geo}
                      for year in args.year for function in (args.function or [None]) for geo in (args.geo or [None])]
            payload = collect(folder, slices, args.max_pages)
        elif args.command == "profiles":
            payload = profiles(folder)
        elif args.command == "rank":
            payload = rank(folder)
        else:
            payload = day(folder, args.size, args.date)
    except (RuntimeError, ValueError, subprocess.CalledProcessError) as error:
        emit({"primitive": "class_search", "command": args.command, "status": "failed", "message": str(error)})
        return 1
    emit({"primitive": "class_search", "list": args.list, **payload})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
