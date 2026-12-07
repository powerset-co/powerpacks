# Search & Entity Product Spec

> Canonical contract for search semantics, shared retrieval parity, and entity identity across Powerpacks (local DuckDB) and Powerset cloud search.
> Every rule below states **what is enforced or relied on today**, its code home, and the test that pins it. Do not change a rule silently to optimize recall or fix a one-off case — update this spec and its invariant tests in the same PR.

---

## 1. Search Filter Semantics

### Hard filters vs. soft signals
- **Hard facts are exact filters — never silently loosened.** Hard filters (`company_ids`, `education_ids`, `investors`, `yc_batches`, `funding_stage_*`, `role_ids`, `seniority_bands`, `role_tracks`, person locations, company HQ locations, date ranges, `degree_levels`, `fields_of_study`) combine **OR within a category, AND across categories**. They are never re-judged by an LLM and never bypassed when a resolved filter returns `[]` (`None` = no filter; `[]` = zero matches → empty search).
  - Code: `packs/search/core/prefilter.py` (`intersect_candidate_ids`), `packs/search/core/retriever.py` (`run_retrieval`).
- **Company location filters match the company's HQ only.** `company_cities`, `company_states`, `company_countries`, `company_metro_areas`, and `company_macro_regions` filter on the company's own HQ attributes — **never** expanded or rewritten to person residence (`cities`/`metro_areas`). A company with no HQ on file, or only a satellite office in that city, does not match.
  - Code: `packs/search/primitives/local/local_resolve_companies.py:191-195` (cloud twin: `api_v2/search/turbopuffer_client.py:298-312`, enforced after `network-search-api#307`).
- **Person location filters are deterministic and accent-folded.** `cities`, `states`, `countries`, `metro_areas`, and `macro_regions` are ORed with each other on person positions and ANDed with every other filter. Location normalization folds Unicode accents (NFKD) on both input and mapping-table keys (`packs/indexing/lib/location_normalization.py:158-175`) and maps cities to metros deterministically. A city stays a city; do not silently widen a city filter to a country or non-US metro.
  - Tests: `tests/test_location_normalization.py`.
- **`role_ids` is a hard filter (`ContainsAny`), not an additive union.** Seniority bands (`seniority_bands`) and `role_tracks` are likewise hard filters on every people query.
- **Zero-position people survive filter-only searches.** When a search has no role query and filters only on person-level facts (e.g., education, operator scope), `base_candidate_ids` returns matching people directly even if they have zero indexed work positions.
  - Code: `packs/search/core/prefilter.py:53` (`can_use_base_candidate_shortcut`), `packs/search/core/retriever.py`.
- **Bare queries return empty.** A search with no role query and no active filters returns `0` people (`packs/search/core/retriever.py:433`). The summary vertical (`effective_summary_query`, `packs/search/core/retriever.py:129`) never falls back to the raw user query when hard filters are active.

### Domain intent & industry searches (`has_domain_intent`)
- **Current shipped behavior:** When `has_domain_intent=True` (or when `sector_types` and `company_semantic_queries` are both present without a founder override), retrieval runs in **`COMPANY_UNION`** mode (broad role search unioned with people at resolved companies); `role_function == "founder"` with a company filter always uses **`COMPANY_INTERSECTION`**.
- **Industry company filtering:** Semantic company retrieval is filtered by an LLM industry predicate (`local_resolve_companies.py` locally; `company_decisions.py` in cloud) to drop name-only noise.
- **Open design items (tracked, not yet changed in code):**
  1. Moving industry + role queries from `COMPANY_UNION` to companies-then-role (`COMPANY_INTERSECTION`).
  2. Reconciling `has_domain_intent` defaults across request/intent layers (`False` on execute vs. `True` on intent fallback).

### Traits, current vs. past, and search flow
- **Traits govern current vs. past.** Current/past scoping is derived from trait temporal flags (`current` / `past` / `all`), not a standalone `is_current` execute flag. Every standard search must carry at least one trait; summary search stays enabled.
- **Powerpacks owns expansion.** Powerpacks expands every query locally (`packs/search/primitives/expand_search_request/`). For a local index, resolution and retrieval run offline against DuckDB. For a Powerset set, Powerpacks resolves names via `POST /v2/search/resolve` (no LLM) and executes via `POST /v2/search/execute`.
- **Person-name lookup shortcut.** Queries asking for a named person (`intent_type: person_lookup`) resolve directly against contacts/profiles without running role search or LLM ranking.
- **Scope is always an explicit CLI argument.** The target set (`--set-id`) or local index (`--db`) is passed explicitly on the command, never persisted to `.env` or inferred from environment defaults.

---

## 2. Shared Retrieval Core & Local ↔ Cloud Parity

- **One home for retrieval policy:** Retrieval orchestration, prefilter intersection, cross-vertical RRF fusion, title regex filtering, and prior ordering live in `packs/search/core/` (published to cloud as `powerpacks-search-core`). Any retrieval fix lands in `packs/search/core/` first so local DuckDB and cloud TurboPuffer stay behaviorally identical.
- **Offline-first open-source invariant:** Everything in `packs/indexing/` and `packs/search/` local mode must run 100% offline with zero cloud API dependency using checked-in public, non-PII mapping tables under `packs/indexing/data/`.
- **Deep search vs. standard (`fast`) search:** Standard search runs one expand → retrieve → rerank pass. Deep search (JDs, recruiting shortlists) screens every hydrated candidate, then evaluates domain qualifications and opportunity fit (`packs/search/primitives/deep_search/README.md`).

---

## 3. Entity Identity & Deduplication Invariants

### Stable UUIDv5 schema & Harmonic retirement
- **UUIDv5 namespace:** All generated company and school IDs use deterministic UUIDv5 under `POWERPACKS_INDEXING_NAMESPACE` (`packs/indexing/lib/identity.py:39,102-106`). Do not introduce an incompatible ID scheme.
- **Off Harmonic:** The pipeline is 100% off Harmonic. `urn:harmonic:*` strings are ignored at ingestion and indexing and never accepted as canonical company or school IDs.

### Sentinel ID guard (`"0"` is never an ID)
- **Rule:** `"0"`, `"None"`, `"null"`, empty strings, and `urn:harmonic:*` are **never** valid LinkedIn/RapidAPI company or school IDs. RapidAPI reports `"0"` for companies without a LinkedIn page; treating `"0"` as an ID collapses unrelated companies ("Freelance", university labs, small businesses) onto one shared company ID.
- **Enforcement:** Every company ID, slug, `company_key`, and `/company/<id>` URL must pass through `clean_company_id()` (`packs/ingestion/schemas/company_identity.py`) **as each source is read** — both at profile ingestion and at indexing (`packs/indexing/lib/company_canonical.py:139-146`), so a stored `"rapidapi:0"` never overrides or shadows a real ID or name fallback.
- **Tests:** `tests/test_company_canonical.py` (`test_rapidapi_zero_company_id_is_no_id`), `tests/test_company_identity.py` (`test_rapidapi_zero_is_not_a_company_id`).

### Companies
- **Canonical key precedence (`packs/indexing/lib/company_canonical.py:293`):**
  1. Checked-in public non-PII `packs/indexing/data/company/company_canonical.jsonl` match (by `li_company_ids`, `slugs`, `domains` when no conflicting slug, or unambiguous `aliases`).
  2. Immutable numeric LinkedIn `company_id` (including `/company/<digits>` URLs) over mutable slugs.
  3. LinkedIn company slug (`linkedin_company:<slug>`).
  4. Offline cross-row local unification (`build_local_company_map`, `packs/indexing/lib/company_canonical.py:346`) across rows sharing a LinkedIn ID, slug, or domain within a build.
  5. Normalized name fallback (`name:<normalized>`), preserving mixed-script/CJK names.
- **Same entity vs. subsidiaries:** Rebrands and duplicate IDs collapse to one `company_id` (preserving historical names in aliases). Subsidiaries carry an optional `parent_key` hierarchy rather than losing their distinct `company_id`.
- **No false merges:** Generic/ambiguous names (e.g., `"Freelance"`, `"Self-Employed"`, `"Stealth"`) never merge by name; never merge two companies with different non-empty LinkedIn slugs purely by `website_domain` (hosting/retail domains like `github.com` or `amazon.com` cause false collapses).
- **Tests:** `tests/test_company_canonical.py`.

### Schools
- **Canonical rollup table:** `packs/indexing/data/education/school_parents.jsonl` maps sub-schools and alternate names/translations to a single top-level `parent_id` (flat — no multi-hop chains; enforced by `flatten()` in `packs/indexing/lib/school_parents.py:147`).
- **Human reviews are binding:** Every decision in `packs/indexing/data/education/school_parent_reviews.jsonl` must be preserved. Distinct campuses and homonym institutions (e.g., Harvard-Westlake vs. Harvard, Illinois Institute of Technology vs. Indian IITs, UC campuses, country-qualified homonyms) stay separate.
- **Unseen provider schools stay apart:** Two distinct unseen `provider:<id>` schools with the same name do not auto-merge.
- **Never strip parent aliases:** Keep parent display names intact in `school_parents.jsonl`.
- **Tests:** `tests/test_school_parents.py`, `tests/test_unseen_school_parents.py`.

### Position `title_hash` contract
- All position-to-role joins use `title_hash = MD5(normalize(raw_title) + "|" + normalize(description[:500]))[:16]` — never raw title strings. Both local indexing and cloud pipelines truncate the description at 500 characters before hashing.
- **Tests:** `tests/test_company_identity.py` (`test_title_hash_matches_aleph_contract`).

---

## 4. Change & Evaluation Guardrails

- **No silent semantics changes for recall:** Never weaken a hard filter (such as expanding company HQ location to person location) to gain benchmark points.
- **Keep pool sizes bounded:** Retrieval changes must not blow up candidate pools (`median_pool <= 1.15x` baseline) or regress latency.
- **Public repo hygiene:** Powerpacks is open source. Never commit personal data, operator IDs, internal cloud schema/infrastructure details, local paths, or PII into docs, tests, or mapping files.
