"""Search code shared by network-search-api (cloud) and powerpacks local search. See README.md."""
from .backend import RetrievalDriver, SearchBackend
from .fusion import DEFAULT_VERTICAL_WEIGHTS, blend_prior_scores, fuse_vertical_scores
from .prefilter import can_shortcut_base_ids, intersect_candidate_ids
from .prior import compute_person_prior
from .retriever import (
    FilterOnlyOutput,
    FilterOnlyRunResult,
    RetrievalPlan,
    RetrievalResult,
    VerticalOutput,
    VerticalRunResult,
    active_verticals_for_plan,
    cap_scored_results,
    effective_summary_query,
    fuse_vertical_rows,
    resolve_prior_mode,
    run_filter_only_fallback,
    run_retrieval,
    run_verticals,
)
from .title_filter import fetch_title_matches, glob_terms

__all__ = [
    "DEFAULT_VERTICAL_WEIGHTS",
    "FilterOnlyOutput",
    "FilterOnlyRunResult",
    "RetrievalDriver",
    "RetrievalPlan",
    "RetrievalResult",
    "SearchBackend",
    "VerticalOutput",
    "VerticalRunResult",
    "active_verticals_for_plan",
    "blend_prior_scores",
    "can_shortcut_base_ids",
    "cap_scored_results",
    "compute_person_prior",
    "effective_summary_query",
    "fetch_title_matches",
    "fuse_vertical_rows",
    "fuse_vertical_scores",
    "glob_terms",
    "intersect_candidate_ids",
    "resolve_prior_mode",
    "run_filter_only_fallback",
    "run_retrieval",
    "run_verticals",
]
