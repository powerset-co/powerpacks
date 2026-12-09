"""Screen candidates against a cleaned JD with Luna on OpenAI's Decisions API (Climb C2).

Every hydrated candidate gets one request: the full qualification rubric + cleaned JD part,
marked as the explicit cached prefix (>=1,024 tokens so every candidate after the first reads
the prefix from cache), then the bounded profile part, and a multi-question payload (1-5
capability choice + 5 orthogonal qualification predicates) evaluated in a single forward pass.

The qualification score is Luna's probability that the rating is 3 or more; a candidate passes
at THRESHOLD. `expected_rating` (1.0..5.0) is carried forward for 50/50 blending with the
Stage 2 written domain judge. Answers are saved per exact request, so a rerun pays only for
new candidates. A refusal is never saved and never passes; the next run asks again.

Set POWERPACKS_JD_SCREEN_V1=1 to roll back to the legacy v1 single-question payload.

Changelog:
  2026-12-09: Climb C2 — move rubric into >=1,024-token cached prefix + multi-question predicates
              via packs.search.core.jd_scoring; optional opt-in Clef multi-Q helper.
  2026-11-06: replaces Jev (TypeSafe answers + a trained tree) as the JD screen.
"""
from __future__ import annotations

import asyncio
import json
import os
from datetime import date
from pathlib import Path
from typing import Any

import httpx

from packs.ingestion.primitives.deep_context_v2 import decisions
from packs.search.core.jd_scoring import (
    JD_CLEF_THRESHOLD,
    JD_DECISIONS_V2_QUESTIONS,
    JD_DECISIONS_V2_VERSION,
    JD_EVIDENCE_POLICY,
    JD_MAX_POSITIONS,
    JD_PASSING_CHOICES,
    JD_RATINGS,
    JD_SCREEN_THRESHOLD,
    bounded_jd_profile_evidence,
    build_clef_jd_screen_request,
    build_jd_screen_request,
    parse_clef_jd_screen_response,
    parse_jd_screen_answers,
)
from packs.shared import models

SCORE_TYPE = "qualification_score"
REQUEST_VERSION_V1 = "luna-capability-screen-v1-20261106"
REQUEST_VERSION = JD_DECISIONS_V2_VERSION
THRESHOLD = JD_SCREEN_THRESHOLD
PASSING = JD_PASSING_CHOICES
MAX_POSITIONS = JD_MAX_POSITIONS
EVIDENCE_POLICY = JD_EVIDENCE_POLICY
RATINGS = JD_RATINGS
QUESTIONS = JD_DECISIONS_V2_QUESTIONS
INSTRUCTIONS = (
    "Rate whether the person in `profile` can do the substantive work of `job` as of `reference_date`. "
    "Judge capability, not opportunity attractiveness, willingness, compensation, location, or "
    "overqualification. Identify the central responsibilities and essential specialties from the job; "
    "separate them from optional tools, desirable background, and promotion. Compare personal "
    "responsibilities and execution, not literal titles or keywords. Demonstrated equivalent methods "
    "count; missing tool names are not gaps when equivalent work is shown; matching broad duties does "
    "not resolve an essential specialty. Rate absolutely, without quotas. "
    "Sparse descriptions can support 3 through relevant role, domain, tenure, senior responsibility, or "
    "repeated experience. A generic title alone normally supports 2. An unresolved essential specialty "
    "supports 3 only when transfer is credible, otherwise 2. Company association cannot substitute for "
    "personal work required for 4. Quality means a company's established talent reputation in this work "
    "domain, or substantial relevant responsibility and execution elsewhere; unfamiliar companies are "
    "unknown, not weak; funding may support a close 2/3 decision but never proves ability. "
    "Check dated continuity: if relevant practice ended about five years ago followed by sustained "
    "unrelated work, historical direct fit permits at most 3 and historical adjacent fit becomes 2. "
    "Missing dates or descriptions alone do not establish a switch. Relevant leadership can support 4 "
    "when substantive responsibility is evidenced; seniority alone neither proves continuity nor "
    "disqualifies. Do not invent duties, achievements, company facts, or requirements."
)
QUESTION = {
    "type": "choice",
    "name": "capability",
    "instructions": INSTRUCTIONS,
    "choices": [{"value": value, "description": text} for value, text in RATINGS.items()],
}


def _use_v1() -> bool:
    return os.environ.get("POWERPACKS_JD_SCREEN_V1", "").strip().lower() in {"1", "true", "yes"}


def profile_evidence(profile: dict, as_of: str) -> dict:
    """Bounded JD evidence shape, most recent MAX_POSITIONS only, and only those employers."""
    return bounded_jd_profile_evidence(profile, as_of, max_positions=MAX_POSITIONS)


def build_request(*, jd: str, profile: dict, as_of: str) -> dict:
    """One Decisions request: rubric + job as >=1,024-token cached prefix, then bounded profile."""
    if not isinstance(jd, str) or not jd.strip():
        raise ValueError("Luna screening requires a cleaned JD")
    date.fromisoformat(as_of)
    if _use_v1():
        job = {"job": jd, "reference_date": as_of, "evidence_policy": EVIDENCE_POLICY}
        candidate = {"profile": profile_evidence(profile, as_of)}
        return {
            "model": models.SEARCH_JD_SCREEN,
            "input": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "input_text",
                            "text": json.dumps(job, ensure_ascii=False),
                            "prompt_cache_breakpoint": {"mode": "explicit"},
                        },
                        {"type": "input_text", "text": json.dumps(candidate, ensure_ascii=False)},
                    ],
                }
            ],
            "questions": [QUESTION],
            "prompt_cache_options": {"mode": "explicit"},
        }
    return build_jd_screen_request(
        jd=jd,
        profile=profile,
        as_of=as_of,
        model=models.SEARCH_JD_SCREEN,
        max_positions=MAX_POSITIONS,
    )


def refused(answers: list[dict]) -> bool:
    return any(answer.get("type") == "refusal" for answer in answers)


def _screen(answers: list[dict]) -> dict:
    return parse_jd_screen_answers(answers, threshold=THRESHOLD)


async def score_candidates(*, jd: str, profiles: dict[str, dict], output_dir: Path, as_of: str) -> dict:
    """Every candidate's qualification score and pass, with exact-request answer caching."""
    version = REQUEST_VERSION_V1 if _use_v1() else REQUEST_VERSION
    result: dict[str, Any] = {
        "status": "ok" if profiles else "empty",
        "model": models.SEARCH_JD_SCREEN,
        "request_version": version,
        "assessment_date": as_of,
        "score_type": SCORE_TYPE,
        "threshold": THRESHOLD,
        "scores": [],
        "artifacts": [],
        "requests": 0,
        "cached_candidates": 0,
    }
    if not profiles:
        return result
    cache_dir = output_dir / "luna"
    requests: dict[str, dict] = {}
    candidate_requests: dict[str, str] = {}
    for person_id, profile in profiles.items():
        request = build_request(jd=jd, profile=profile, as_of=as_of)
        digest = decisions.request_digest(version, request)
        requests[digest] = request
        candidate_requests[person_id] = digest
    saved = {digest for digest in requests if decisions.saved_answers(cache_dir, digest, refused) is not None}
    answers = await decisions.decide_all(
        requests,
        cache_dir,
        cache_only=False,
        stage=os.environ.get("POWERPACKS_USAGE_STAGE", "luna_screen"),
        on_progress=lambda done, total: None,
        refused=refused,
    )
    result["requests"] = len(requests) - len(saved)
    result["artifacts"] = [str(decisions.cache_path(cache_dir, digest)) for digest in requests]
    for person_id, digest in candidate_requests.items():
        result["cached_candidates"] += int(digest in saved)
        result["scores"].append({"id": person_id, **_screen(answers[digest]), "threshold": THRESHOLD})
    return result


async def score_candidates_clef(
    *,
    jd: str,
    profiles: dict[str, dict],
    output_dir: Path,
    as_of: str,
    account_id: str,
    token: str,
    model_slug: str = "clef",
    concurrency: int = 16,
) -> dict:
    """Opt-in Cloudflare Clef multi-question JD screen using the untruncated instructions workaround."""
    version = f"clef-capability-screen-v1-{model_slug}"
    result: dict[str, Any] = {
        "status": "ok" if profiles else "empty",
        "model": f"@cf/cloudflare/{model_slug}",
        "request_version": version,
        "assessment_date": as_of,
        "score_type": SCORE_TYPE,
        "threshold": JD_CLEF_THRESHOLD,
        "scores": [],
        "artifacts": [],
        "requests": 0,
        "cached_candidates": 0,
    }
    if not profiles:
        return result
    cache_dir = output_dir / f"clef-{model_slug}"
    cache_dir.mkdir(parents=True, exist_ok=True)
    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/@cf/cloudflare/{model_slug}"
    sem = asyncio.Semaphore(max(1, concurrency))

    requests: dict[str, dict] = {}
    candidate_requests: dict[str, str] = {}
    for person_id, profile in profiles.items():
        req = build_clef_jd_screen_request(jd=jd, profile=profile, as_of=as_of, max_positions=MAX_POSITIONS)
        digest = decisions.request_digest(version, req)
        requests[digest] = req
        candidate_requests[person_id] = digest

    parsed_by_digest: dict[str, dict[str, Any]] = {}
    missing: dict[str, dict] = {}
    for digest, req in requests.items():
        cpath = decisions.cache_path(cache_dir, digest)
        if cpath.is_file():
            parsed_by_digest[digest] = json.loads(cpath.read_text(encoding="utf-8"))["parsed"]
            result["cached_candidates"] += 1
        else:
            missing[digest] = req

    if missing:
        async with httpx.AsyncClient(http2=True, timeout=httpx.Timeout(90.0, connect=10.0)) as http:
            async def fetch(digest: str, body: dict) -> None:
                async with sem:
                    resp = await http.post(url, headers={"Authorization": f"Bearer {token}"}, json=body)
                    resp.raise_for_status()
                    payload = resp.json()
                parsed = parse_clef_jd_screen_response(payload, threshold=JD_CLEF_THRESHOLD)
                parsed_by_digest[digest] = parsed
                cpath = decisions.cache_path(cache_dir, digest)
                tmp = cpath.with_suffix(".partial")
                tmp.write_text(json.dumps({"parsed": parsed, "usage": (payload.get("result") or payload).get("usage")}, ensure_ascii=False), encoding="utf-8")
                tmp.replace(cpath)

            await asyncio.gather(*(fetch(digest, body) for digest, body in missing.items()))
        result["requests"] = len(missing)

    result["artifacts"] = [str(decisions.cache_path(cache_dir, digest)) for digest in requests]
    for person_id, digest in candidate_requests.items():
        result["scores"].append({"id": person_id, **parsed_by_digest[digest], "threshold": JD_CLEF_THRESHOLD})
    return result


async def choose(*, state: dict, question: dict, cache_dir: Path, version: str) -> dict:
    """One choice question over a small state, cached like the screen: the chosen answer."""
    # One request per JD: explicit mode with no breakpoint keeps it out of the prompt cache.
    request = {
        "model": models.SEARCH_JD_SCREEN,
        "input": json.dumps(state, ensure_ascii=False),
        "questions": [question],
        "prompt_cache_options": {"mode": "explicit"},
    }
    digest = decisions.request_digest(version, request)
    answers = await decisions.decide_all(
        {digest: request},
        cache_dir,
        cache_only=False,
        stage=os.environ.get("POWERPACKS_USAGE_STAGE", "luna_choice"),
        on_progress=lambda done, total: None,
        refused=refused,
    )
    answer = next(answer for answer in answers[digest] if answer["name"] == question["name"])
    if answer["type"] == "refusal":
        raise RuntimeError("Luna declined to answer")
    return answer
