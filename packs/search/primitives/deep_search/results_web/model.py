"""Typed boundary for saved deep-search result and pond artifacts.

Flow: `load_catalog(root)` reads the compact catalog written when searches save.
`load_search(root, run_id)` parses one run and the runs its summary references. `load_searches` keeps the whole-root parse for callers that want
every run in memory.

Changelog:
  2026-11-21: `PersonProfile` is one person's full profile for the drawer; `set_run` says whose rows are light.
  2026-11-16: `load_search` reads the current step only; nothing asked for another one.
  2026-11-09: SearchResult exposes `steps` and `current_step`.
  2026-11-09: quick runs carry `steps` and `current_step`; `record_quick_search`
      writes s1 and `select_quick_step` repoints the readers at the current step.
  2026-11-03: positions carry the company's `logo_url` and candidates their `headline`, so the
      page can badge the avatar with the current company and show the headline under the role.
  2026-10-09: `record_quick_search` saves a quick search as a one-pond run, its
      rows ranked by the reranker's score and trait scores, no screen.
  2026-09-26: explicit catalog registration and cached counts; one-run loads
      follow the summary's referenced runs instead of dropping their pond rows.
"""

from __future__ import annotations

import gzip
import json
import math
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable

from packs.indexing.lib.io import write_json
from packs.search.primitives.shared.human_ratings import (
    QUALIFICATION_SCORE_TYPE,
    convert_rating,
    score_1_to_5,
)

FIT_LABELS_FILE = "fit-labels.jsonl"
CATALOG_FILE = "catalog.json"

GROUPS = (
    ("send_worthy", "Matched"),
    ("chat_worthy", "Potential"),
    ("wrong_timing_relationship", "Wrong timing / relationship"),
    ("passed", "Not a fit"),
)


@dataclass(frozen=True)
class TeamMember:
    name: str
    title: str
    linkedin_url: str
    location: str
    started_on: str


@dataclass(frozen=True)
class TeamSimilarity:
    rank: int
    candidate_count: int
    score: float
    method: str
    closest_names: tuple[str, ...]


@dataclass(frozen=True)
class TraitScore:
    name: str
    score: float
    confidence: float
    reason: str
    meaning: str = ""
    # A filter the search applied (a hard trait): met by every result, never scored by an LLM.
    hard: bool = False


@dataclass(frozen=True)
class Position:
    title: str
    company: str
    company_url: str
    start_date: str
    end_date: str
    is_current: bool
    description: str
    headcount: int
    stage: str
    funding: float
    position_index: int
    logo_url: str = ""


@dataclass(frozen=True)
class Education:
    school: str
    degree: str
    field_of_study: str
    start_year: int
    end_year: int


@dataclass(frozen=True)
class PondCandidate:
    person_id: str
    title: str
    company: str
    location: str
    avatar_url: str
    final_score: float
    traits: tuple[TraitScore, ...]
    name: str = ""
    linkedin_url: str = ""
    reasoning: str = ""
    vertical_sources: tuple[str, ...] = ()
    matched_positions: tuple[int, ...] = ()
    summary: str = ""
    profile_location: str = ""
    positions: tuple[Position, ...] = ()
    education: tuple[Education, ...] = ()
    source_channel: str = ""
    source_operator: str = ""
    cross_encoder_score: float | None = None
    cross_encoder_score_1_to_5: float | None = None
    cross_encoder_score_type: str = ""
    cross_encoder_threshold: float | None = None
    cross_encoder_passed: bool | None = None
    cross_encoder_status: str = ""
    headline: str = ""


@dataclass(frozen=True)
class PersonProfile:
    """What the drawer adds to a row once opened: a set run's rows carry only current and matched roles."""

    headline: str
    summary: str
    positions: tuple[Position, ...]
    education: tuple[Education, ...]


@dataclass(frozen=True)
class CandidatePond:
    run_id: str
    pond_n: int
    query: str


@dataclass(frozen=True)
class MoveLikelihood:
    label: str
    why: str


@dataclass(frozen=True)
class CandidateJudgment:
    domain_score: int | None
    opportunity_cap: int | None
    overall_score: int | None
    domain_reason: str
    opportunity_reason: str
    company_context: str
    model: str
    status: str


def _candidate_judgment(raw: dict[str, Any] | None) -> CandidateJudgment | None:
    if raw is None:
        return None
    domain, opportunity = raw.get("domain") or {}, raw.get("opportunity") or {}
    scores = (domain.get("score"), opportunity.get("cap"), raw.get("overall_score"))
    for score, allowed in zip(scores, ((1, 2, 3, 4, 5), (2, 3, 5), (1, 2, 3, 4, 5))):
        if score is not None and (type(score) is not int or score not in allowed):
            raise ValueError("Candidate judgment scores must be integers on their documented scale")
    return CandidateJudgment(*scores, domain.get("why", ""), opportunity.get("why", ""),
                             opportunity.get("company_context", ""), raw["model"], raw["status"])


@dataclass(frozen=True)
class PinJudgment:
    decision: str | None
    reason: str
    model: str
    status: str


def _pin_judgment(raw: dict[str, Any] | None) -> PinJudgment | None:
    if raw is None:
        return None
    if raw.get("decision") not in (None, "introduce", "review", "not_supported"):
        raise ValueError("Pin judgment decision must be introduce, review or not_supported")
    return PinJudgment(raw.get("decision"), _text(raw.get("reason")), raw["model"], raw["status"])


def _taste_score(raw: Any) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
        raise ValueError("Taste score must be a finite number")
    return float(raw)


def _pin_confidence(raw: Any) -> int | None:
    if raw is None:
        return None
    if type(raw) is not int or not 0 <= raw <= 100:
        raise ValueError("Pin confidence must be an integer between 0 and 100")
    return raw


@dataclass(frozen=True)
class Iteration:
    pond_n: int
    query: str
    candidates: tuple[PondCandidate, ...]

    def candidate(self, person_id: str) -> PondCandidate | None:
        return next((row for row in self.candidates if row.person_id == person_id), None)


@dataclass(frozen=True)
class Trait:
    """One trait a search asked for: its value and the temporal it applies to."""

    value: str
    temporal: str
    meaning: str
    # A filter the search applied, shown as a trait; its keys are the filters it stands for.
    hard: bool = False
    keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class Pond:
    run_id: str
    pond_n: int
    query: str
    diagnosis: str
    move: str
    reviewed_count: int
    below_threshold: bool
    result_count: int
    cost_usd: float
    candidates: tuple[PondCandidate, ...] = ()
    # A quick search records the filters and traits it ran with (record_quick_search); a
    # deep-search pond carries none.
    filters: dict[str, Any] = field(default_factory=dict)
    traits: tuple[Trait, ...] = ()


@dataclass(frozen=True)
class NetworkSource:
    channel: str
    total_interactions: int
    operator_count: int


@dataclass(frozen=True)
class GmailAccountDetail:
    email: str
    interactions: int


@dataclass(frozen=True)
class NetworkOperator:
    operator_id: str
    operator_name: str
    channels: tuple[str, ...]
    gmail_interactions: int | None
    message_interactions: int | None = None
    gmail_account_details: tuple[GmailAccountDetail, ...] = ()
    warmth: float | None = None  # this member's closeness to the person, 0-4


@dataclass(frozen=True)
class PersonAttribution:
    person_id: str
    sources: tuple[NetworkSource, ...]
    operators: tuple[NetworkOperator, ...]
    total_interactions: int
    warmth: float | None = None  # the highest among the members


def _person_attribution(raw: dict[str, Any] | None) -> PersonAttribution | None:
    if raw is None:
        return None
    return PersonAttribution(
        person_id=raw['person_id'],
        sources=tuple(NetworkSource(row['channel'], row['total_interactions'], row['operator_count'])
                      for row in raw['sources']),
        operators=tuple(NetworkOperator(row['operator_id'], row['operator_name'],
                                        tuple(row['channels']), row.get('gmail_interactions'),
                                        row.get('message_interactions'),
                                        tuple(GmailAccountDetail(account['email'], account['interactions'])
                                              for account in row.get('gmail_account_details', [])),
                                        row.get('warmth'))
                        for row in raw['operators']),
        total_interactions=raw['total_interactions'],
        warmth=raw.get('warmth'),
    )


@dataclass(frozen=True)
class Candidate:
    person_id: str
    name: str
    linkedin_url: str
    title: str
    company: str
    location: str
    avatar_url: str
    move_likelihood: MoveLikelihood | None
    why: str
    found_run: str
    found_pond: int
    found_query: str
    queries: tuple[str, ...]
    ponds: tuple[CandidatePond, ...]
    human_score: int | None = None
    human_note: str = ""
    candidate_judgment: CandidateJudgment | None = None
    network_attribution: PersonAttribution | None = None
    taste_score: float | None = None
    pin_confidence: int | None = None
    pin_judgment: PinJudgment | None = None
    team_similarity: TeamSimilarity | None = None

    @property
    def suggested_pin(self) -> bool:
        """The pin judge recommended an introduction; shown as a Suggested Pin badge under the overall reasoning."""
        return self.pin_judgment is not None and self.pin_judgment.decision == "introduce"


@dataclass(frozen=True)
class CandidateGroup:
    key: str
    label: str
    candidates: tuple[Candidate, ...]


@dataclass(frozen=True)
class SearchStep:
    id: str
    parent: str | None
    criteria: str | None
    query_type: str | None
    shown: int
    scored: int | None
    cost_usd: float
    created_at: str
    sql: str | None = None


@dataclass(frozen=True)
class SearchResult:
    run_id: str
    title: str
    company: str
    created_at: str
    total_cost_usd: float
    ponds: tuple[Pond, ...]
    groups: tuple[CandidateGroup, ...]
    jd_text: str
    candidates: tuple[Candidate, ...]
    team: tuple[TeamMember, ...] = ()
    team_fetched_at: str = ""
    team_status: str = ""
    steps: tuple[SearchStep, ...] = ()
    current_step: str | None = None
    # A Powerset-ranked search: the people the API turned down, kept in their own file (load_bad).
    bad_count: int = 0
    # The first good people of a Powerset-ranked search are in and the rest are still downloading.
    partial: bool = False
    # Workspace (Powerset set) id when the search ran against a cloud workspace; None for local runs.
    set_id: str | None = None

    @property
    def queries(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(pond.query for pond in self.ponds if pond.query))

    def candidate(self, person_id: str) -> Candidate | None:
        return next((row for row in self.candidates if row.person_id == person_id), None)

    def group_of(self, person_id: str) -> CandidateGroup | None:
        return next((group for group in self.groups
                     if any(row.person_id == person_id for row in group.candidates)), None)


@dataclass(frozen=True)
class SearchCard:
    """One indexed list row; no results body is opened when listing searches."""

    run_id: str
    title: str
    company: str
    status: str
    created_at: str
    updated_at: str
    search_version: str
    candidates: int
    ponds_run: int
    cost_usd: float
    pinned: int = 0
    ce_scored: int = 0
    score_5: int = 0
    score_4: int = 0
    score_3: int = 0


@dataclass(frozen=True)
class _RawRun:
    run_id: str
    payload: dict[str, Any]
    iterations: tuple[Iteration, ...]


def _text(value: Any) -> str:
    if isinstance(value, list):
        return "; ".join(str(item).strip() for item in value if str(item).strip())
    return str(value or "").strip()


def _number(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _optional_number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    return float(value)


def _optional_bool(value: Any) -> bool | None:
    if value is None or value == "":
        return None
    if type(value) is bool:
        return value
    if value in (0, 1):
        return bool(value)
    if isinstance(value, str) and value.lower() in ("true", "false"):
        return value.lower() == "true"
    raise ValueError(f"Invalid optional boolean: {value!r}")


def _cross_encoder_rating(row: dict[str, Any]) -> float | None:
    score_type = _text(row.get("cross_encoder_score_type"))
    if score_type == QUALIFICATION_SCORE_TYPE:
        return None
    saved = _optional_number(row.get("cross_encoder_score_1_to_5"))
    if saved is not None:
        return saved
    score = _optional_number(row.get("cross_encoder_score"))
    if score is None:
        return None
    return score_1_to_5(score, score_type=score_type or "raw_yes_minus_no_logit")


def _artifact_path(root: Path, value: Any) -> Path | None:
    raw = _text(value)
    if not raw:
        return None
    path = Path(raw)
    return path if path.is_absolute() else root.parent.parent / path


def _jsonl_rows(path: Path | None) -> Iterable[dict[str, Any]]:
    if path is None or not path.exists():
        return ()
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as handle:
        return tuple(json.loads(line) for line in handle if line.strip())


def _traits(value: Any) -> tuple[TraitScore, ...]:
    if isinstance(value, str):
        value = json.loads(value) if value.strip() else {}
    if not isinstance(value, dict):
        return ()
    traits: list[TraitScore] = []
    for name, raw in value.items():
        hard = False
        if isinstance(raw, dict):
            score = _number(raw.get("score"))
            confidence = _number(raw.get("confidence"))
            reason = _text(raw.get("reason"))
            hard = raw.get("hard") is True
        else:
            score, confidence, reason = _number(raw), 0.0, ""
        traits.append(TraitScore(_text(name), score, confidence, reason, hard=hard))
    return tuple(traits)


def _list(value: Any) -> list[Any]:
    if isinstance(value, str):
        value = json.loads(value) if value.strip() else []
    return list(value or [])


def _positions(value: Any) -> tuple[Position, ...]:
    positions = []
    for index, raw in enumerate(_list(value)):
        domain = _text(raw.get("company_domain"))
        positions.append(Position(
            title=_text(raw.get("position_title")),
            company=_text(raw.get("company_name")),
            company_url=f"https://{domain}" if domain else _text(raw.get("company_linkedin_url")),
            start_date=_text(raw.get("start_date")),
            end_date=_text(raw.get("end_date")),
            is_current=bool(raw.get("is_current")),
            description=_text(raw.get("description")),
            headcount=int(_number(raw.get("company_headcount"))),
            stage=_text(raw.get("company_stage")),
            funding=_number(raw.get("company_funding_total")),
            logo_url=_text(raw.get("company_logo_url") or raw.get("logo_url")),
            position_index=int(raw.get("position_index", index)),
        ))
    return tuple(positions)


def _education(value: Any) -> tuple[Education, ...]:
    return tuple(Education(
        school=_text(raw.get("school_name")),
        degree=_text(raw.get("degree")),
        field_of_study=_text(raw.get("field_of_study")),
        start_year=int(_number(raw.get("start_year"))),
        end_year=int(_number(raw.get("end_year"))),
    ) for raw in _list(value))


def person_profile(context: dict[str, Any]) -> PersonProfile:
    """One person's full profile as POST /v2/hydrate returns it."""
    return PersonProfile(headline=_text(context.get("headline")), summary=_text(context.get("summary")),
                         positions=_positions(context.get("positions")), education=_education(context.get("education")))


_SET_ID_FLAG_RE = re.compile(r"--set-id(?:=|\s+)([^\s'\"`]+)")


def set_run(root: Path, run_id: str) -> bool:
    """A search of a Powerset set: its rows hold only what the list shows."""
    ledger = _payload(root.parent / "search" / run_id / "pipeline.ledger.json")
    return ledger is not None and ledger.get("mode") != "local_duckdb"


def run_set_id(root: Path, run_id: str) -> str | None:
    """Resolve the workspace (set) id recorded for a cloud search run, or None for local runs."""
    ledger = _payload(root.parent / "search" / run_id / "pipeline.ledger.json")
    if ledger is None or ledger.get("mode") == "local_duckdb":
        return None
    direct = _text(ledger.get("set_id"))
    if direct:
        return direct
    steps = ledger.get("steps")
    if isinstance(steps, dict):
        for step in steps.values():
            if not isinstance(step, dict):
                continue
            step_set = _text(step.get("set_id"))
            if step_set:
                return step_set
            match = _SET_ID_FLAG_RE.search(_text(step.get("command")))
            if match:
                return match.group(1)
    return None


def _pond_candidates(root: Path, iteration: dict[str, Any], *, set_run: bool = False) -> tuple[PondCandidate, ...]:
    artifacts = ((iteration.get("arm") or {}).get("artifacts") or {})
    result_path = _artifact_path(root, artifacts.get("jsonl"))
    profile_path = _artifact_path(root, artifacts.get("profiles_path"))
    result_rows = {
        _text(row.get("person_id")): row
        for row in _jsonl_rows(result_path)
    }
    profiles = {
        _text(row.get("person_id")): row
        for row in _jsonl_rows(profile_path)
    }
    candidates = []
    for person_id, row in result_rows.items():
        profile = profiles.get(person_id, {})
        sources = tuple(_text(item) for item in _list(row.get("vertical_sources")) if _text(item))
        matched = tuple(int(index) for index in _list(row.get("matched_position_indexes")))
        if sources == ("summary",):
            # Summary-only evidence must not mark the first position as matched.
            matched = ()
        candidates.append(PondCandidate(
            person_id=person_id,
            name=_text(row.get("name") or profile.get("name")),
            linkedin_url=_text(row.get("linkedin_url") or profile.get("linkedin_url")),
            title=_text(row.get("current_titles")),
            company=_text(row.get("current_companies")),
            location=_text(row.get("location")),
            avatar_url=_text(profile.get("profile_picture_url")),
            final_score=_number(row.get("final_score")),
            traits=_traits(row.get("trait_scores")),
            reasoning=_text(row.get("overall_reasoning")),
            vertical_sources=sources,
            matched_positions=matched,
            summary="" if set_run else _text(profile.get("summary")),
            headline=_text(row.get("headline") or profile.get("headline")),
            profile_location=_text(profile.get("location")),
            positions=_positions(profile.get("positions")),
            education=() if set_run else _education(profile.get("education")),
            source_channel=_text(row.get("source_channel")),
            source_operator=_text(row.get("source_operator")),
            cross_encoder_score=_optional_number(row.get("cross_encoder_score")),
            cross_encoder_score_1_to_5=_cross_encoder_rating(row),
            cross_encoder_score_type=_text(row.get("cross_encoder_score_type")),
            cross_encoder_threshold=_optional_number(row.get("cross_encoder_threshold")),
            cross_encoder_passed=_optional_bool(row.get("cross_encoder_passed")),
            cross_encoder_status=_text(row.get("cross_encoder_status")),
        ))
    return tuple(candidates)


def _parse_iterations(root: Path, run_id: str, payload: dict[str, Any],
                      ) -> tuple[Iteration, ...]:
    iterations: list[Iteration] = []
    light = set_run(root, run_id)
    candidate_cache: dict[tuple[str, str], tuple[PondCandidate, ...]] = {}
    for raw in payload.get("iterations") or []:
        pond_n = int(raw.get("pond_n") or 0)
        artifacts = ((raw.get("arm") or {}).get("artifacts") or {})
        cache_key = (_text(artifacts.get("jsonl")), _text(artifacts.get("profiles_path")))
        candidates = candidate_cache.get(cache_key)
        if candidates is None:
            candidates = _pond_candidates(root, raw, set_run=light)
            candidate_cache[cache_key] = candidates
        iterations.append(Iteration(
            pond_n=pond_n,
            query=_text(raw.get("query")),
            candidates=candidates,
        ))
    return tuple(iterations)


def _candidate(raw: dict[str, Any], raw_runs: dict[str, _RawRun],
               attribution: dict[str, Any] | None = None,
               similarity: dict[str, Any] | None = None) -> Candidate:
    person_id = _text(raw.get("person"))
    found_by = raw.get("found_by") or []
    sources: list[CandidatePond] = []
    best: CandidatePond | None = None
    pond_row: PondCandidate | None = None
    queries: list[str] = []
    for found in found_by:
        run_id = _text(found.get("run"))
        pond_n = int(found.get("pond") or 0)
        query = _text(found.get("query"))
        if query:
            queries.append(query)
        run = raw_runs.get(run_id)
        if run is None:
            continue
        for iteration in run.iterations:
            if iteration.pond_n != pond_n:
                continue
            hit = iteration.candidate(person_id)
            if hit is None:
                continue
            source = CandidatePond(run_id, pond_n, query or iteration.query)
            sources.append(source)
            if pond_row is None or hit.final_score > pond_row.final_score:
                best, pond_row = source, hit
    move = raw.get("move_likelihood")
    return Candidate(
        person_id=person_id,
        name=_text(raw.get("name")),
        linkedin_url=_text(raw.get("linkedin_url")),
        title=(pond_row.title if pond_row and pond_row.title else _text(raw.get("title"))),
        company=(pond_row.company if pond_row and pond_row.company else _text(raw.get("company"))),
        location=pond_row.location if pond_row else "",
        avatar_url=pond_row.avatar_url if pond_row else "",
        move_likelihood=(MoveLikelihood(label=_text(move["label"]), why=_text(move["why"]))
                         if move else None),
        why=_text(raw.get("why")),
        found_run=best.run_id if best else (_text(found_by[0].get("run")) if found_by else ""),
        found_pond=best.pond_n if best else (int(found_by[0].get("pond") or 0) if found_by else 0),
        found_query=best.query if best else (_text(found_by[0].get("query")) if found_by else ""),
        queries=tuple(dict.fromkeys(queries)),
        ponds=tuple(sources),
        human_score=raw.get("human_score"),
        human_note=_text(raw.get("human_note")),
        candidate_judgment=_candidate_judgment(raw.get("candidate_judgment")),
        network_attribution=_person_attribution(attribution),
        taste_score=_taste_score(raw.get("taste_score")),
        pin_confidence=_pin_confidence(raw.get("pin_confidence")),
        pin_judgment=_pin_judgment(raw.get("pin_judgment")),
        team_similarity=(TeamSimilarity(**{**similarity,
            "closest_names": tuple(similarity["closest_names"])}) if similarity else None),
    )


def _search(root: Path, run_id: str, payload: dict[str, Any],
            raw_runs: dict[str, _RawRun]) -> SearchResult:
    summary = payload["summary"]
    reviewed_people: dict[tuple[str, int], set[str]] = {}
    for candidates in (summary.get("groups") or {}).values():
        for candidate in candidates or []:
            for found in candidate.get("found_by") or []:
                pond = (_text(found.get("run")), int(found.get("pond") or 0))
                reviewed_people.setdefault(pond, set()).add(_text(candidate.get("person")))
    ponds: list[Pond] = []
    for raw in summary.get("pond_chain") or []:
        source_run = _text(raw.get("run"))
        pond_n = int(raw.get("pond_n") or 0)
        source = raw_runs.get(source_run)
        rows = next((iteration.candidates for iteration in reversed(source.iterations)
                     if iteration.pond_n == pond_n), ()) if source else ()
        ponds.append(Pond(
            run_id=source_run,
            pond_n=pond_n,
            query=_text(raw.get("query")),
            diagnosis=_text(raw.get("diagnosis")),
            move=_text(raw.get("move")),
            reviewed_count=len(reviewed_people.get((source_run, pond_n), set())),
            below_threshold=bool(raw.get("below_threshold")),
            result_count=int(raw.get("result_count") or 0),
            cost_usd=_number(raw.get("cost_usd")),
            candidates=rows,
            filters=dict(raw.get("filters") or {}),
            traits=tuple(Trait(value=_text(trait.get("value")), temporal=_text(trait.get("temporal")),
                               meaning=_text(trait.get("meaning")), hard=trait.get("hard") is True,
                               keys=tuple(str(key) for key in trait.get("keys") or []))
                         for trait in raw.get("traits") or []),
        ))
    raw_groups = summary.get("groups") or {}
    raw_candidates = {_text(row.get("person")): dict(row)
                      for rows in raw_groups.values() for row in rows}
    for pond in ponds:
        if not pond.candidates:
            continue
        source = raw_runs[pond.run_id]
        grades = {_text(row.get("person")): row
                  for iteration in source.payload.get("iterations", [])
                  if iteration.get("pond_n") == pond.pond_n
                  for row in iteration.get("shortlist_grades", [])}
        for row in pond.candidates:
            raw = raw_candidates.setdefault(row.person_id, dict(grades.get(row.person_id) or {
                "person": row.person_id, "name": row.name,
                "linkedin_url": row.linkedin_url,
            }))
            raw.setdefault("found_by", [])
            found = {"run": pond.run_id, "pond": pond.pond_n, "query": pond.query}
            if found not in raw["found_by"]:
                raw["found_by"].append(found)
    for label in _jsonl_rows(root / run_id / FIT_LABELS_FILE):
        score = convert_rating(label.get("human", {}))["score"]
        raw = raw_candidates.get(label["person_id"])
        if raw is not None and score is not None:
            raw.update(human_score=score, human_note=label["human"]["note"])
    attribution = payload.get('person_attribution') or {}
    team_path = root / run_id / "team.json"
    team = json.loads(team_path.read_text()) if team_path.is_file() else {}
    status_path = root / run_id / "team-status.json"
    status = json.loads(status_path.read_text()) if status_path.is_file() else {}
    similarity_path = root / run_id / "team-similarity.json"
    similarities = (json.loads(similarity_path.read_text())
                    if similarity_path.is_file() and status.get("status", "ready") == "ready" else {})
    candidates = {key: _candidate(row, raw_runs, attribution.get(key), similarities.get(key))
                  for key, row in raw_candidates.items()}
    groups = tuple(CandidateGroup(
        key=key,
        label=label,
        candidates=tuple(candidates[_text(row.get("person"))]
                         for row in raw_groups.get(key) or []),
    ) for key, label in GROUPS)
    jd_path = root / run_id / "jd.txt"
    return SearchResult(
        run_id=run_id,
        title=_text(payload.get("title")) or run_id,
        company=_text(payload.get("company")),
        created_at=_text(payload.get("created_at") or payload.get("updated_at")),
        total_cost_usd=_number(summary.get("total_cost_usd")),
        ponds=tuple(ponds),
        groups=groups,
        jd_text=jd_path.read_text(encoding="utf-8").strip() if jd_path.is_file() else "",
        candidates=tuple(candidates.values()),
        steps=tuple(SearchStep(**{key: value for key, value in step.items() if key != "jsonl"})
                    for step in payload.get("steps", [])),
        current_step=payload.get("current_step"),
        bad_count=int((payload.get("bad_results") or {}).get("count") or 0),
        partial=bool(payload.get("partial")),
        set_id=run_set_id(root, run_id),
        team=tuple(TeamMember(**row) for row in team.get("members", [])),
        team_fetched_at=team.get("fetched_at", ""),
        team_status=str(status.get("reason") or
                        (status.get("status") if status.get("status") != "ready" else "") or ""),
    )


def _payload(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload if isinstance(payload, dict) else None


def _referenced_runs(payload: dict[str, Any]) -> set[str]:
    """The runs a summary points at: its pond chain and every candidate's finding runs."""
    summary = payload.get("summary") or {}
    runs = {_text(row.get("run")) for row in summary.get("pond_chain") or []}
    for rows in (summary.get("groups") or {}).values():
        for row in rows or []:
            runs.update(_text(found.get("run")) for found in row.get("found_by") or [])
    return {run for run in runs if run}


def _searches(root: Path, payloads: dict[str, dict[str, Any]]) -> tuple[SearchResult, ...]:
    raw_runs = {run_id: _RawRun(run_id, payload, _parse_iterations(root, run_id, payload))
                for run_id, payload in payloads.items()}
    searches = tuple(_search(root, run_id, payload, raw_runs)
                     for run_id, payload in payloads.items()
                     if isinstance(payload.get("summary"), dict))
    return tuple(sorted(searches, key=lambda search: (search.created_at, search.run_id), reverse=True))


def load_search(root: Path, run_id: str) -> SearchResult | None:
    """One run's search, with the runs its summary references loaded alongside."""
    payload = _payload(root / run_id / "results.json")
    if payload is None or not isinstance(payload.get("summary"), dict):
        return None
    payloads = {run_id: payload}
    for other in sorted(_referenced_runs(payload) - {run_id}):
        referenced = _payload(root / other / "results.json")
        if referenced is not None:
            payloads[other] = referenced
    return next(search for search in _searches(root, payloads) if search.run_id == run_id)


def load_bad(root: Path, run_id: str) -> tuple[PondCandidate, ...] | None | str:
    """The people a Powerset-ranked search turned down, read from the same artifacts and by the same
    loader as the run's own people; None while they are still downloading, the error text when the
    download failed."""
    bad = (_payload(root / run_id / "results.json") or {}).get("bad_results") or {}
    rows, error = _artifact_path(root, bad.get("jsonl")), _artifact_path(root, bad.get("error"))
    if rows is not None and rows.exists():
        return _pond_candidates(root, {"arm": {"artifacts": bad}}, set_run=True)
    if error is not None and error.exists():
        return error.read_text()
    # Still downloading while its process lives; one that died without rows or an error stopped.
    pid = _artifact_path(root, bad.get("pid"))
    if pid is None or not pid.exists():
        return None
    try:
        os.kill(int(pid.read_text()), 0)
    except (ProcessLookupError, ValueError):
        return "the download stopped"
    except PermissionError:  # alive, another user's
        pass
    return None


def load_searches(root: Path, run_id: str | None = None) -> tuple[SearchResult, ...]:
    """Every summary-bearing run under root, or the one run named (with its references)."""
    if run_id is not None:
        search = load_search(root, run_id)
        return (search,) if search else ()
    payloads = {path.parent.name: payload for path in sorted(root.glob("*/results.json"))
                if (payload := _payload(path)) is not None}
    return _searches(root, payloads)


def refine_interrupted(row: dict[str, Any]) -> bool:
    """A refine stopped mid-judge (killed, the app quit) leaves its run "running" with the pid of a
    process that is gone: it failed, and the run still shows the step before it."""
    pid = row.get("refine_pid")
    if row.get("status") != "running" or not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        pass
    return False


def _catalog_card(row: dict[str, Any]) -> SearchCard:
    card = {key: value for key, value in row.items() if key != "refine_pid"}
    if refine_interrupted(row):
        card["status"] = "failed"
    return SearchCard(**card)


def load_catalog(root: Path) -> tuple[SearchCard, ...]:
    """Registered searches, newest first, without opening any run artifacts."""
    cards = (_catalog_card(row) for row in (_payload(root / CATALOG_FILE) or {}).values())
    return tuple(sorted(cards, key=lambda card: (card.created_at, card.run_id), reverse=True))


def _pinned_count(tagged: dict[str, Any]) -> int:
    return sum(any(tag.casefold() == "pinned" for tag in tags)
               for tags in tagged.get("assignments", {}).values())


def index_search(root: Path, run_id: str, manifest: dict[str, Any]) -> None:
    """Cache CE table counts from saved result rows and judgments, without profiles."""
    payload = _payload(root / run_id / "results.json")
    if payload is None:
        raise ValueError(f"Search has no saved results: {run_id}")
    summary = payload.get("summary") or {}
    candidates = {row["person"]: row for rows in (summary.get("groups") or {}).values() for row in rows}
    runs = {run_id: payload}
    artifacts = set()
    for pond in summary.get("pond_chain") or []:
        source_id = pond["run"]
        if source_id not in runs:
            runs[source_id] = _payload(root / source_id / "results.json") or {}
        iterations = [row for row in runs[source_id].get("iterations") or []
                      if row["pond_n"] == pond["pond_n"]]
        if not iterations:
            continue
        artifact = ((iterations[-1].get("arm") or {}).get("artifacts") or {}).get("jsonl")
        artifacts.add(_artifact_path(root, artifact))
        grades = {row["person"]: row for iteration in iterations
                  for row in iteration.get("shortlist_grades") or []}
        for person_id, row in grades.items():
            candidates.setdefault(person_id, row)
    ce_people = {_text(row.get("person_id")) for path in artifacts for row in _jsonl_rows(path)
                 if row.get("cross_encoder_score") is not None}
    scores = [(candidates.get(person_id, {}).get("candidate_judgment") or {}).get("overall_score")
              for person_id in ce_people]
    card = SearchCard(
        run_id=run_id, title=_text(manifest.get("title")) or run_id,
        company=_text(manifest.get("company")), status=manifest["status"],
        created_at=_text(manifest.get("created_at")), updated_at=_text(manifest.get("updated_at")),
        search_version=_text(manifest.get("search_version")),
        candidates=len(ce_people), ce_scored=len(ce_people), ponds_run=int(manifest.get("ponds_run") or 0),
        cost_usd=_number(summary.get("total_cost_usd")),
        pinned=_pinned_count(_payload(root / run_id / "tags.json") or {}),
        score_5=scores.count(5), score_4=scores.count(4), score_3=scores.count(3),
    )
    catalog = _payload(root / CATALOG_FILE) or {}
    catalog[run_id] = asdict(card)
    write_json(root / CATALOG_FILE, catalog)


def update_catalog_pins(root: Path, run_id: str, tagged: dict[str, Any]) -> None:
    """Refresh persisted pin counts without loading candidate profiles."""
    catalog = _payload(root / CATALOG_FILE) or {}
    if run_id not in catalog:
        return
    catalog[run_id]["pinned"] = _pinned_count(tagged)
    write_json(root / CATALOG_FILE, catalog)


def original_quick_step(payload: dict[str, Any]) -> dict[str, Any]:
    return {"id": "s1", "parent": None, "criteria": None, "sql": None, "query_type": None,
            "shown": payload["summary"]["pond_chain"][0]["result_count"], "scored": None,
            "jsonl": payload["iterations"][0]["arm"]["artifacts"]["jsonl"],
            "cost_usd": 0, "created_at": payload["created_at"]}


def select_quick_step(payload: dict[str, Any], step: dict[str, Any]) -> None:
    payload["current_step"] = step["id"]
    payload["iterations"][0]["arm"]["artifacts"]["jsonl"] = step["jsonl"]
    payload["summary"]["pond_chain"][0]["result_count"] = step["shown"]


def record_quick_search(root: Path, run_id: str, *, query: str, title: str | None = None, filters: dict[str, Any],
                        traits: list[dict[str, Any]], created_at: str, jsonl: str, profiles_path: str,
                        status: str, person_attribution: dict[str, Any] | None = None,
                        person_attribution_error: str | None = None,
                        bad_results: dict[str, Any] | None = None, partial: bool = False) -> None:
    """Save a quick search as a one-pond run beside the deep ones, with the filters and traits it
    ran with and, on a Powerset set, who in the set knows each person (the deep runs' shape), and
    list it. When that lookup failed, the run carries the error instead of silently showing no sources."""
    rows = len(tuple(_jsonl_rows(_artifact_path(root, jsonl))))
    artifacts = {"jsonl": jsonl, "profiles_path": profiles_path}
    payload: dict[str, Any] = {
        "title": title or query,
        "created_at": created_at,
        "iterations": [{"pond_n": 1, "query": query, "arm": {"artifacts": artifacts}}],
        "summary": {"pond_chain": [{"run": run_id, "pond_n": 1, "query": query, "result_count": rows,
                                    "filters": filters, "traits": traits}],
                    "groups": {}, "total_cost_usd": 0},
    }
    if person_attribution:
        payload["person_attribution"] = person_attribution
    if person_attribution_error:
        payload["person_attribution_error"] = person_attribution_error
    if bad_results:  # a Powerset-ranked search: the bad results' rows and profiles files, and how many
        payload["bad_results"] = bad_results
    if partial:  # the rest of the good people are still downloading; the page reads the run again
        payload["partial"] = True
    payload["steps"] = [original_quick_step(payload)]
    payload["current_step"] = "s1"
    write_json(root / run_id / "results.json", payload)
    card = SearchCard(run_id=run_id, title=title or query, company="", status=status,
                      created_at=created_at, updated_at=created_at, search_version="quick",
                      candidates=rows, ponds_run=1, cost_usd=0.0)
    catalog = _payload(root / CATALOG_FILE) or {}
    catalog[run_id] = asdict(card)
    write_json(root / CATALOG_FILE, catalog)
