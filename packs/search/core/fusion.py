"""Shared cross-vertical score fusion and prior blending for cloud and local search.

Different verticals produce scores on incompatible scales (e.g. role 3-way RRF
around 0.01-0.035, summary 2-way RRF around 0.005-0.016, company-signal cosine
similarity around 0.4-0.9). Taking raw ``max()`` lets cosine scores dominate
every other vertical regardless of rank. ``fuse_vertical_scores`` normalizes
every vertical onto a shared rank-based RRF scale.
"""
from __future__ import annotations

from typing import Dict, List, Mapping, Optional, Sequence
import re

DEFAULT_VERTICAL_WEIGHTS: Dict[str, float] = {
    "summary": 1.8,
    "role": 0.85,
    "company_signal": 0.45,
}

_SUMMARY_STOPWORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has", "have",
    "in", "into", "is", "it", "of", "on", "or", "that", "the", "their", "to", "who",
    "with", "work", "worked", "working", "works", "people", "person", "someone",
    "find", "me", "based", "living", "located", "experience", "background", "turned",
    "company", "companies", "startup", "startups", "firm", "firms", "space", "sector",
    "industry", "current", "currently", "former", "formerly", "role", "roles",
})


def summary_bm25_queries(
    raw_query: str,
    company_semantic_queries: Sequence[str] = (),
    *,
    fallback_role_bm25: Sequence[str] = (),
    max_terms: int = 32,
) -> List[str]:
    """Build query-aware BM25 query strings for holistic career summaries.

    Prefer the user's raw query + distinctive domain/background phrases from
    ``company_semantic_queries`` rather than generic role synonyms (e.g.
    ``['founder', 'CEO']``) that saturate large role pools and drown out
    domain/career matches.
    """
    cleaned_raw = " ".join(str(raw_query or "").split()).strip()
    if not cleaned_raw:
        return [str(q).strip() for q in (fallback_role_bm25 or ()) if str(q or "").strip()]

    queries: List[str] = [cleaned_raw]
    seen_tokens = {
        t for t in re.findall(r"[a-z0-9]+", cleaned_raw.lower())
        if len(t) >= 2 and t not in _SUMMARY_STOPWORDS
    }
    extra_tokens: List[str] = []
    budget = max(0, max_terms - len(seen_tokens))
    for csq in company_semantic_queries or ():
        for tok in re.findall(r"[a-z0-9]+", str(csq or "").lower()):
            if len(tok) < 2 or tok in _SUMMARY_STOPWORDS or tok in seen_tokens:
                continue
            seen_tokens.add(tok)
            extra_tokens.append(tok)
            if len(extra_tokens) >= budget:
                break
        if len(extra_tokens) >= budget:
            break
    if extra_tokens:
        queries.append(" ".join(extra_tokens))
    return queries


def fuse_vertical_scores(
    vertical_scores: Mapping[str, Mapping[str, float]],
    *,
    weights: Optional[Mapping[str, float]] = None,
    k: int = 60,
) -> Dict[str, float]:
    """Merge per-vertical ``{person_id: score}`` maps via weighted RRF.

    Within each vertical, candidates are ranked descending by their vertical
    score (ties broken deterministically by person_id), then combined as
    ``sum(weight / (k + rank))``. Candidates matched by multiple verticals
    naturally receive a boost, and no vertical's raw scale can drown out another.
    """
    effective_weights = weights if weights is not None else DEFAULT_VERTICAL_WEIGHTS
    fused: Dict[str, float] = {}
    for vertical_name, scores in vertical_scores.items():
        if not scores:
            continue
        weight = float(effective_weights.get(vertical_name, 1.0))
        if weight <= 0.0:
            continue
        ranked = sorted(scores.items(), key=lambda item: (-float(item[1]), str(item[0])))
        for rank, (person_id, _raw_score) in enumerate(ranked, start=1):
            fused[person_id] = fused.get(person_id, 0.0) + weight / (k + rank)
    return fused


def blend_prior_scores(
    relevance_scores: Mapping[str, float],
    prior_scores: Mapping[str, float],
    *,
    prior_weight: float = 0.15,
    default_prior: float = 0.25,
) -> Dict[str, float]:
    """Blend normalized ``0..1`` person priors into relevance scores.

    - If all relevance scores are effectively tied (e.g. filter-only ``1.0``),
      orders purely by ``prior_score`` so top candidates bubble to the front.
    - Otherwise min-max normalizes relevance to ``[0, 1]`` and computes
      ``(1 - w) * norm_relevance + w * prior`` so relevance stays primary while
      strong priors break ties and elevate better candidates within bands.
    """
    if not relevance_scores:
        return {}
    w = max(0.0, min(1.0, float(prior_weight)))
    values = [float(v) for v in relevance_scores.values()]
    lo, hi = min(values), max(values)
    span = hi - lo

    if span <= 1e-12:
        return {
            pid: max(0.0, min(1.0, float(prior_scores.get(pid, default_prior))))
            for pid in relevance_scores
        }

    out: Dict[str, float] = {}
    for pid, raw in relevance_scores.items():
        norm_rel = (float(raw) - lo) / span
        prior = max(0.0, min(1.0, float(prior_scores.get(pid, default_prior))))
        out[pid] = (1.0 - w) * norm_rel + w * prior
    return out
