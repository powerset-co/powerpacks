"""Shared 100%-coverage static person quality & network prior.

Computes a deterministic ``0.0-1.0`` ``prior_score`` decomposed into:
- ``pedigree_prior``: Talent Taste score when available, with a deterministic
  fallback from company pedigree, seniority/experience, social reach, and
  profile completeness for unscored people.
- ``network_prior``: relationship warmth, interaction volume, recency, channel
  diversity, reciprocity, and worth/notability signals.
- ``is_noise``: hard demotion for deleted, ``worth='no'``, automated senders,
  or transactional/support accounts so they never crowd top-K pools.

Pure Python stdlib only so both cloud indexing/search (TurboPuffer) and local
indexing/search (DuckDB) compute identical priors.
"""
from __future__ import annotations

import math
from typing import Any, Dict, Optional

_SENIORITY_SCORES: Dict[str, float] = {
    "c-suite": 1.0,
    "c_suite": 1.0,
    "owner": 0.95,
    "founder": 0.95,
    "partner": 0.92,
    "vice-president": 0.88,
    "vp": 0.88,
    "director": 0.78,
    "principal": 0.76,
    "staff": 0.72,
    "manager": 0.65,
    "senior": 0.58,
    "mid": 0.42,
    "junior": 0.28,
    "entry": 0.20,
    "trainee": 0.15,
    "intern": 0.15,
}

_STAGE_SCORES: Dict[str, float] = {
    "public": 0.90,
    "ipo": 0.90,
    "acquired": 0.82,
    "late": 0.85,
    "growth": 0.85,
    "series_d": 0.85,
    "series_c": 0.82,
    "series_b": 0.78,
    "series_a": 0.72,
    "seed": 0.62,
    "pre_seed": 0.52,
}

_MODE_WEIGHTS: Dict[str, tuple[float, float]] = {
    "balanced": (0.65, 0.35),
    "employee": (0.75, 0.25),
    "founder": (0.80, 0.20),
    "network": (0.30, 0.70),
}


def _clamp01(value: float) -> float:
    if value <= 0.0:
        return 0.0
    if value >= 1.0:
        return 1.0
    return float(value)


def _log_norm(value: Optional[float], scale: float) -> float:
    if value is None or value <= 0 or scale <= 0:
        return 0.0
    return _clamp01(math.log1p(float(value)) / math.log1p(float(scale)))


def _normalize_taste(score: Optional[float]) -> Optional[float]:
    """Normalize a 1..10 Taste prediction into [0, 1]."""
    if score is None:
        return None
    try:
        val = float(score)
    except (TypeError, ValueError):
        return None
    if math.isnan(val) or math.isinf(val):
        return None
    # Reporting Taste scores sit on a 1..10 scale; also accept 0..1 pre-normalized.
    if 0.0 <= val <= 1.0:
        return val
    return _clamp01((val - 1.0) / 9.0)


def compute_person_prior(
    *,
    # Taste scores (Reporting 1..10 scale, optional)
    employee_taste: Optional[float] = None,
    founder_taste: Optional[float] = None,
    company_taste: Optional[float] = None,
    # Pedigree / career signals (100%-coverage fallback)
    seniority_band: Optional[str] = None,
    years_of_experience: Optional[float] = None,
    company_funding_total: Optional[float] = None,
    company_headcount: Optional[int] = None,
    company_stage: Optional[str] = None,
    is_yc_company: bool = False,
    linkedin_followers: Optional[int] = None,
    linkedin_connections: Optional[int] = None,
    x_twitter_followers: Optional[int] = None,
    has_positions: bool = True,
    has_summary: bool = False,
    # Network / relationship signals
    warmth: Optional[float] = None,  # 0..4 ordinal scale
    total_interactions: Optional[int] = None,
    days_since_last_interaction: Optional[float] = None,
    channel_count: int = 0,
    sent_count: Optional[int] = None,
    received_count: Optional[int] = None,
    worth: Optional[str] = None,  # "yes" | "maybe" | "no"
    notable: Optional[float] = None,  # 0..1 probability
    owner_would_intro: Optional[float] = None,  # 0..1 probability
    # Noise signals
    is_deleted: bool = False,
    is_automated_sender: Optional[float] = None,
    is_transactional: Optional[float] = None,
    is_support_billing: Optional[float] = None,
    # Blending mode: "balanced" | "employee" | "founder" | "network"
    mode: str = "balanced",
) -> Dict[str, Any]:
    """Compute decomposed ``prior_score``, ``pedigree_prior``, ``network_prior``, ``is_noise``."""
    worth_norm = str(worth or "").strip().lower()
    is_noise = bool(
        is_deleted
        or worth_norm == "no"
        or (is_automated_sender is not None and float(is_automated_sender) >= 0.7)
        or (is_transactional is not None and float(is_transactional) >= 0.7)
        or (is_support_billing is not None and float(is_support_billing) >= 0.7)
    )

    # 1. Pedigree prior (0..1)
    emp_t = _normalize_taste(employee_taste)
    fnd_t = _normalize_taste(founder_taste)
    comp_t = _normalize_taste(company_taste)

    chosen_taste: Optional[float] = None
    if mode == "founder":
        chosen_taste = fnd_t if fnd_t is not None else emp_t
    elif mode == "employee":
        chosen_taste = emp_t if emp_t is not None else fnd_t
    elif emp_t is not None and fnd_t is not None:
        chosen_taste = max(emp_t, fnd_t)
    else:
        chosen_taste = emp_t if emp_t is not None else fnd_t

    # Deterministic 100%-coverage pedigree fallback
    sen_key = str(seniority_band or "").strip().lower()
    seniority_signal = _SENIORITY_SCORES.get(sen_key, 0.35 if has_positions else 0.25)

    stage_key = str(company_stage or "").strip().lower().replace(" ", "_").replace("-", "_")
    company_parts = []
    if comp_t is not None:
        company_parts.append(comp_t)
    if company_funding_total and company_funding_total > 0:
        company_parts.append(_log_norm(company_funding_total, 500_000_000.0))
    if stage_key in _STAGE_SCORES:
        company_parts.append(_STAGE_SCORES[stage_key])
    if company_headcount and company_headcount > 0:
        company_parts.append(_log_norm(company_headcount, 10_000.0) * 0.85)
    if is_yc_company:
        company_parts.append(0.80)
    company_signal = max(company_parts) if company_parts else 0.25

    social_signal = max(
        _log_norm(linkedin_followers, 50_000.0),
        _log_norm(x_twitter_followers, 50_000.0),
        _log_norm(linkedin_connections, 5_000.0) * 0.7,
    )
    yoe_signal = _clamp01(float(years_of_experience) / 15.0) if years_of_experience and years_of_experience > 0 else 0.25
    completeness = (0.6 if has_positions else 0.0) + (0.4 if has_summary else 0.0)
    notable_signal = _clamp01(float(notable)) if notable is not None else 0.0

    heuristic_pedigree = _clamp01(
        0.35 * company_signal
        + 0.25 * seniority_signal
        + 0.15 * social_signal
        + 0.10 * yoe_signal
        + 0.10 * completeness
        + 0.05 * notable_signal
    )

    if chosen_taste is not None:
        pedigree_prior = _clamp01(0.85 * chosen_taste + 0.15 * heuristic_pedigree)
    else:
        pedigree_prior = heuristic_pedigree

    # 2. Network / warmth prior (0..1)
    warmth_signal = _clamp01(float(warmth) / 4.0) if warmth is not None else None
    interaction_signal = _log_norm(total_interactions, 200.0)
    if days_since_last_interaction is not None and days_since_last_interaction >= 0:
        # Half-life ~180 days
        recency_signal = math.exp(-float(days_since_last_interaction) / 260.0)
    else:
        recency_signal = 0.0
    channel_signal = _clamp01(float(channel_count) / 3.0) if channel_count > 0 else 0.0

    reciprocity = 0.0
    if sent_count is not None and received_count is not None and max(sent_count, received_count) > 0:
        reciprocity = min(sent_count, received_count) / max(sent_count, received_count)

    intro_signal = _clamp01(float(owner_would_intro)) if owner_would_intro is not None else 0.0
    worth_bonus = 0.15 if worth_norm == "yes" else (0.05 if worth_norm == "maybe" else 0.0)

    if warmth_signal is not None:
        network_prior = _clamp01(
            0.45 * warmth_signal
            + 0.20 * interaction_signal
            + 0.15 * recency_signal
            + 0.10 * reciprocity
            + 0.10 * max(channel_signal, intro_signal)
            + worth_bonus
        )
    else:
        network_prior = _clamp01(
            0.40 * interaction_signal
            + 0.25 * recency_signal
            + 0.15 * reciprocity
            + 0.10 * channel_signal
            + 0.10 * intro_signal
            + worth_bonus
        )

    w_ped, w_net = _MODE_WEIGHTS.get(mode, _MODE_WEIGHTS["balanced"])
    prior_score = _clamp01(w_ped * pedigree_prior + w_net * network_prior)
    if is_noise:
        prior_score = round(prior_score * 0.05, 6)
    else:
        prior_score = round(prior_score, 6)

    return {
        "prior_score": prior_score,
        "pedigree_prior": round(pedigree_prior, 6),
        "network_prior": round(network_prior, 6),
        "is_noise": is_noise,
    }
