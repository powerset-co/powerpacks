# Shared search core

Search logic that runs the same in the cloud (network-search-api, TurboPuffer)
and in local search (DuckDB). Fix it here once; both get it.

Rules:

- Pure Python 3.10+, standard library only. Never import a database client,
  `api_v2`, `shared.*`, or a powerpacks primitive. Talk to data only through
  `SearchBackend` (`backend.py`), using TurboPuffer-style filter tuples and
  logical namespaces (`people`, `summaries`, ...).
- Imports inside the package are relative (`from .backend import ...`).
- Nothing with real personal data: this repository is public.

How each side gets it:

- network-search-api installs `packages/search-core` as a git dependency pinned
  to a powerpacks commit (same pattern as `packages/results-viewer`), and
  passes its TurboPuffer backend.
- powerpacks imports it from the checkout (`from packs.search.core import ...`)
  and passes `local_search_backend.DuckDBBackend`.

A new file here must also be listed in `packages/search-core/pyproject.toml`.

| Module | Used by cloud | Used by local |
| --- | --- | --- |
| `title_filter.py` | role vertical, every core-regex title match (incl. grouped patterns & founders) | `local_search_backend.hybrid_role_rows` |
| `prefilter.py` | pre-filter intersection (`base_candidate_ids`) & 0-position shortcut | `apply_prefilters` & `local_search_backend` |
| `fusion.py` | cross-vertical RRF score normalization & prior blending | `execute_role_search` cross-vertical merge & prior blending |
| `prior.py` | static `prior_score` (pedigree + Taste + warmth + noise gating) | `local_person_priors` & filter-only ordering |
