"""Narrow, sort or score the current quick-search rows and append or select a saved step.

Two tools, the cloud agent's split (api_v2/agents/react_tools.py query_results / score_results):
a hard criterion (age, place, school, company, seniority, dates, counts) is SQL over the rows
showing, free and exact; a qualitative one is the OpenAI judge.
"""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
import sys
import tempfile

import duckdb

from packs.indexing.lib.io import write_json
from packs.search.primitives.hydrate_people.hydrate_people import fetch_api_person_rows
from packs.search.primitives.deep_search.results_web.model import original_quick_step, refine_interrupted, select_quick_step
from packs.search.primitives.lib.powerpacks_contracts import normalize_hydrated_context
from packs.search.primitives.lib.usage_pricing import load_prices, row_cost_usd
from packs.search.primitives.persist_search_results.results_io import hydrated_profiles, now_iso, read_jsonl, step_output
from packs.shared import models
from packs.search.primitives.shared.openai_client import _usage_row as usage_row, make_openai_client
from packs.search.primitives.search_network_pipeline.refine_prompt import build_prompt, candidate_xml, cohort_summary

PRICES = load_prices()
MIN_RERANK_SCORE = 0.5
MIN_INITIAL_SCORE = 0.3
BATCH_SIZE = 2
# Cloud api_v2/search/agent_rerank.py:367,430 caps concurrent batches at 200.
MAX_CONCURRENT_BATCHES = 200
# The tables a `--sql` query sees: the cloud QueryEngine's four (api_v2/agents/tools/query_engine.py),
# same column names, from the local hydrated profile. Enum-like text is lower-cased as the cloud does,
# so the cloud prompt's values ('series_b', 'c-suite', 'venture_backed_startup') match here too.
TABLES = {
    "candidates": {"person_id": "VARCHAR", "name": "VARCHAR", "headline": "VARCHAR", "summary": "VARCHAR",
                   "location": "VARCHAR", "all_current_titles": "VARCHAR", "linkedin_followers": "INTEGER",
                   "linkedin_connections": "INTEGER", "x_twitter_followers": "INTEGER", "total_interactions": "INTEGER",
                   "inferred_age": "INTEGER", "inferred_birth_year": "INTEGER", "total_years_experience": "DOUBLE",
                   "tech_skills": "VARCHAR[]", "base_score": "DOUBLE"},
    "positions": {"person_id": "VARCHAR", "position_index": "INTEGER", "is_matched": "BOOLEAN", "is_current": "BOOLEAN",
                  "position_title": "VARCHAR", "company_name": "VARCHAR", "company_domain": "VARCHAR",
                  "seniority_band": "VARCHAR", "role_track": "VARCHAR", "company_headcount": "INTEGER",
                  "company_funding_total": "DOUBLE", "company_stage": "VARCHAR", "company_sector_types": "VARCHAR[]",
                  "company_entity_types": "VARCHAR[]", "investor_names": "VARCHAR[]", "location": "VARCHAR",
                  "start_date": "VARCHAR", "end_date": "VARCHAR", "tenure_years": "DOUBLE"},
    "education": {"person_id": "VARCHAR", "school_name": "VARCHAR", "degree": "VARCHAR", "field_of_study": "VARCHAR",
                  "start_year": "INTEGER", "end_year": "INTEGER", "graduation_year": "INTEGER"},
    "trait_scores": {"person_id": "VARCHAR", "trait_name": "VARCHAR", "score": "DOUBLE"},
}
LOWER = ("seniority_band", "company_stage", "role_track")
LOWER_LISTS = ("company_sector_types", "company_entity_types")
_INT32_MIN = -(2**31)
_INT32_MAX = 2**31 - 1
_ALWAYS_LOCAL_CANDIDATE_COLS = frozenset({"person_id", "total_interactions", "base_score"})
_ROW_BACKED_CANDIDATE_COLS = frozenset({"name", "headline", "location", "inferred_age", "inferred_birth_year"})
_POPULATED_LOCAL_CANDIDATE_COLS = (
    "name", "headline", "location",
    "inferred_age", "inferred_birth_year", "summary",
    "linkedin_followers", "linkedin_connections", "x_twitter_followers", "tech_skills",
)


def _decoded(value, default):
    return json.loads(value) if isinstance(value, str) and value.strip() else value or default


def _has_zero_trait_score(traits):
    traits = _decoded(traits, {})
    if not isinstance(traits, dict):
        return False
    traits = traits.get("trait_scores", traits)
    if not isinstance(traits, dict):
        return False
    for name, value in traits.items():
        if name in ("overall_reasoning", "matched_position_indexes", "vertical_sources"):
            continue
        score = value.get("score") if isinstance(value, dict) else value
        if isinstance(score, (int, float)) and score == 0:
            return True
    return False


def _score_batch(client, model, batch, query, criteria, summary):
    xml = "\n".join(["<candidates>", *(candidate_xml(profile) for profile in batch), "</candidates>"])
    params = {"model": model, "messages": [{"role": "user", "content": build_prompt(query, criteria, summary, xml)}]}
    if models.takes_reasoning_effort(model):
        params.update(max_completion_tokens=4096, reasoning_effort="low")
    else:
        params.update(max_tokens=4096, temperature=0.1)
    response = client.chat.completions.create(**params)
    content = response.choices[0].message.content.strip()
    if "```json" in content:
        content = content.split("```json")[1].split("```")[0].strip()
    elif "```" in content:
        content = content.split("```")[1].split("```")[0].strip()
    parsed = json.loads(content)
    results, query_type = (parsed, "rerank") if isinstance(parsed, list) else (parsed.get("results", []), parsed.get("query_type", "rerank"))
    valid_ids = {profile["person_id"] for profile in batch}
    scores = []
    for item in results:
        pid = item.get("person_id", "")
        if pid not in valid_ids:
            if len(pid) > 36 and pid[:36] in valid_ids:
                pid = pid[:36]
            else:
                continue
        scores.append((pid, float(item.get("score", 0)), item.get("reasoning", "")))
    usage = usage_row(model, response, 0)
    return scores, query_type, (row_cost_usd(usage, PRICES) or 0) if usage else 0


def _coerce_varchar(value):
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return None if not math.isfinite(value) else str(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, (list, tuple)):
        parts = [_coerce_varchar(item) for item in value]
        joined = ", ".join(part for part in parts if part)
        return joined or None
    if isinstance(value, dict):
        return json.dumps(value, sort_keys=True)
    return str(value)


def _coerce_int(value):
    if value is None or isinstance(value, bool):
        return None
    num = None
    if isinstance(value, int):
        num = value
    elif isinstance(value, float):
        if math.isfinite(value):
            num = int(value)
    elif isinstance(value, str):
        text = value.strip().replace(",", "")
        if text:
            try:
                num = int(text)
            except ValueError:
                try:
                    parsed = float(text)
                except ValueError:
                    return None
                if math.isfinite(parsed):
                    num = int(parsed)
    if num is None or num < _INT32_MIN or num > _INT32_MAX:
        return None
    return num


def _coerce_double(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        num = float(value)
        return num if math.isfinite(num) else None
    if isinstance(value, str):
        text = value.strip().replace(",", "")
        if not text:
            return None
        try:
            num = float(text)
        except ValueError:
            return None
        return num if math.isfinite(num) else None
    return None


def _coerce_bool(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        if value == 1:
            return True
        if value == 0:
            return False
        return None
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("true", "t", "1", "yes", "y"):
            return True
        if text in ("false", "f", "0", "no", "n"):
            return False
        return None
    return None


def _coerce_varchar_list(value, *, lower=False):
    if value is None or isinstance(value, (bool, dict)):
        return []
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return []
        if stripped.startswith("["):
            try:
                parsed = json.loads(stripped)
            except json.JSONDecodeError:
                items = [stripped]
            else:
                items = parsed if isinstance(parsed, list) else [stripped]
        else:
            items = [stripped]
    elif isinstance(value, (list, tuple, set)):
        items = list(value)
    else:
        items = [value]
    out = []
    for item in items:
        text = _coerce_varchar(item)
        if text is None:
            continue
        cleaned = text.strip()
        if not cleaned:
            continue
        out.append(cleaned.lower() if lower else cleaned)
    return out


def _coerce_value(value, duck_type):
    if duck_type == "VARCHAR":
        return _coerce_varchar(value)
    if duck_type == "INTEGER":
        return _coerce_int(value)
    if duck_type == "DOUBLE":
        return _coerce_double(value)
    if duck_type == "BOOLEAN":
        return _coerce_bool(value)
    if duck_type == "VARCHAR[]":
        return _coerce_varchar_list(value)
    return value


def _coerce_row(table, row):
    return {key: _coerce_value(row.get(key), duck_type) for key, duck_type in TABLES[table].items()}


def _lower(value):
    text = _coerce_varchar(value)
    if text is None:
        return None
    cleaned = text.strip().lower()
    return cleaned or None


def _table_rows(inputs):
    """The four tables' rows, one profile at a time, coerced to declared TABLES DuckDB types."""
    rows = {name: [] for name in TABLES}
    for profile in inputs:
        pid = _coerce_varchar(profile.get("person_id")) or ""
        raw_positions = profile.get("positions")
        positions = [pos for pos in raw_positions if isinstance(pos, dict)] if isinstance(raw_positions, list) else []
        current = [
            " at ".join(
                part
                for part in (_coerce_varchar(position.get("position_title")), _coerce_varchar(position.get("company_name")))
                if part and part.strip()
            )
            for position in positions
            if _coerce_bool(position.get("is_current")) is True
        ]
        years_exp = profile.get("years_of_experience")
        if years_exp is None:
            years_exp = profile.get("total_years_experience")
        rows["candidates"].append(_coerce_row("candidates", {
            **{key: profile.get(key) for key in TABLES["candidates"]},
            "person_id": pid,
            "all_current_titles": " | ".join(title for title in current if title) or None,
            "total_years_experience": years_exp,
        }))
        matched = set()
        raw_matched = profile.get("matched_position_indexes")
        if isinstance(raw_matched, (list, tuple, set)):
            for item in raw_matched:
                idx = _coerce_int(item)
                if idx is not None:
                    matched.add(idx)
        for fallback_index, position in enumerate(positions):
            pos_index = _coerce_int(position.get("position_index"))
            if pos_index is None:
                pos_index = fallback_index
            row = {key: position.get(key) for key in TABLES["positions"]}
            row.update({key: _lower(row[key]) for key in LOWER})
            row.update({key: _coerce_varchar_list(row[key], lower=True) for key in LOWER_LISTS})
            row.update(person_id=pid, position_index=pos_index, is_matched=pos_index in matched)
            rows["positions"].append(_coerce_row("positions", row))
        raw_education = profile.get("education")
        if isinstance(raw_education, list):
            for school in raw_education:
                if not isinstance(school, dict):
                    continue
                rows["education"].append(_coerce_row("education", {
                    **{key: school.get(key) for key in TABLES["education"]},
                    "person_id": pid,
                }))
        raw_traits = profile.get("trait_scores")
        if isinstance(raw_traits, dict):
            for trait, value in raw_traits.items():
                if trait in ("overall_reasoning", "matched_position_indexes", "vertical_sources"):
                    continue
                score = value.get("score") if isinstance(value, dict) else value
                coerced_score = _coerce_double(score)
                if coerced_score is not None:
                    rows["trait_scores"].append(_coerce_row("trait_scores", {
                        "person_id": pid,
                        "trait_name": trait,
                        "score": coerced_score,
                    }))
    return rows


def _sql_rows(inputs, sql):
    """person_id -> reasoning (the query's `reasoning` column, or None) for the rows a SQL query
    returns, in its order, from the four tables built in memory."""
    with tempfile.TemporaryDirectory() as raw, duckdb.connect() as conn:
        for name, rows in _table_rows(inputs).items():
            path = Path(raw) / f"{name}.jsonl"
            path.write_text("".join(json.dumps(row, allow_nan=False) + "\n" for row in rows))
            conn.execute(f"CREATE TABLE {name} AS SELECT * FROM read_json(?, format='newline_delimited', columns=?)",
                         [str(path), TABLES[name]])
        result = conn.execute(sql)
        columns = [column[0] for column in result.description]
        if "person_id" not in columns:
            raise ValueError("the query must return person_id")
        at, why = columns.index("person_id"), columns.index("reasoning") if "reasoning" in columns else None
        ordered = {}
        for row in result.fetchall():
            ordered.setdefault(row[at], row[why] if why is not None else None)
        return ordered


def _is_populated(value, duck_type):
    if duck_type == "VARCHAR[]":
        return bool(value)
    if duck_type == "VARCHAR":
        return value is not None and bool(value.strip())
    return value is not None


def _resolved_candidate_value(col, profile, row):
    duck_type = TABLES["candidates"][col]
    raw = profile.get(col) if isinstance(profile, dict) else None
    coerced = _coerce_value(raw, duck_type)
    if not _is_populated(coerced, duck_type) and col in _ROW_BACKED_CANDIDATE_COLS:
        row_coerced = _coerce_value(row.get(col), duck_type)
        if _is_populated(row_coerced, duck_type):
            return row_coerced
    return coerced


def _candidate_column_populated(col, profiles, rows):
    if not rows:
        return True
    duck_type = TABLES["candidates"][col]
    for row in rows:
        value = _resolved_candidate_value(col, profiles.get(row["person_id"]), row)
        if not _is_populated(value, duck_type):
            return False
    return True


def _bind_sql(tables, sql):
    with duckdb.connect() as conn:
        for name, columns in tables.items():
            col_defs = ", ".join(f"{col} {dtype}" for col, dtype in columns.items())
            conn.execute(f"CREATE TABLE {name} ({col_defs})")
        conn.sql(sql)


def _can_skip_api_hydration(sql, profiles, rows):
    if not sql or not sql.strip():
        return False
    local_candidates = {col: TABLES["candidates"][col] for col in _ALWAYS_LOCAL_CANDIDATE_COLS}
    for col in _POPULATED_LOCAL_CANDIDATE_COLS:
        if _candidate_column_populated(col, profiles, rows):
            local_candidates[col] = TABLES["candidates"][col]
    local_tables = {
        "candidates": local_candidates,
        "trait_scores": TABLES["trait_scores"],
    }
    try:
        _bind_sql(local_tables, sql)
        return True
    except (duckdb.BinderException, duckdb.CatalogException):
        try:
            _bind_sql(TABLES, sql)
        except (duckdb.BinderException, duckdb.CatalogException):
            return True
        except duckdb.Error:
            return False
        return False
    except duckdb.Error:
        return False


def _fallback_profile(row):
    return {
        "person_id": row["person_id"],
        "name": _resolved_candidate_value("name", None, row) or "",
        "headline": _resolved_candidate_value("headline", None, row),
        "location": _resolved_candidate_value("location", None, row),
        "inferred_birth_year": _resolved_candidate_value("inferred_birth_year", None, row),
        "inferred_age": _resolved_candidate_value("inferred_age", None, row),
        "positions": [],
        "education": [],
        "tech_skills": [],
    }


def _pool(project, ledger, current, *, screened, run_dir, env_file, sql=None):
    """The rows showing and each one's hydrated profile, the judge's and the SQL tables' input.
    `screened` drops the first step's rows the page hides: under the 0.3 cut or with a zero trait."""
    state = json.loads((project / ledger["state"]).read_text())
    profiles = hydrated_profiles(state)
    if not profiles:
        raise ValueError("quick run has no hydrated profiles")
    rows = read_jsonl(project / current["jsonl"])
    if screened:
        rows = [
            row for row in rows
            if (_coerce_double(row.get("final_score")) or 0.0) >= MIN_INITIAL_SCORE
            and not _has_zero_trait_score(row.get("trait_scores"))
        ]
    if step_output(state, "execute_role_search").get("set_id") and rows and not _can_skip_api_hydration(sql, profiles, rows):
        full = {}
        for person in fetch_api_person_rows([row["person_id"] for row in rows], env_file, cache_dir=run_dir / "people"):
            pid = person.get("id") or person.get("person_id")
            if pid:
                full[str(pid)] = normalize_hydrated_context(person)
        for row in rows:
            pid = row["person_id"]
            hydrated = full.get(pid)
            if hydrated is None:
                continue
            existing = profiles.get(pid)
            total_interactions = existing.get("total_interactions") if isinstance(existing, dict) else None
            if total_interactions is None:
                total_interactions = hydrated.get("total_interactions")
            profiles[pid] = dict(hydrated, total_interactions=total_interactions)
    inputs = []
    for row in rows:
        pid = row["person_id"]
        existing = profiles.get(pid)
        if isinstance(existing, dict):
            base = dict(existing)
            for key in _ROW_BACKED_CANDIDATE_COLS:
                resolved = _resolved_candidate_value(key, base, row)
                if _is_populated(resolved, TABLES["candidates"][key]):
                    base[key] = resolved
        else:
            base = _fallback_profile(row)
        base_score = _coerce_double(row.get("final_score"))
        profile = dict(base, person_id=pid, base_score=0.0 if base_score is None else base_score)
        for key, default in (("matched_position_indexes", []), ("trait_scores", {}), ("vertical_sources", [])):
            decoded = _decoded(row.get(key), default)
            profile[key] = decoded if isinstance(decoded, type(default)) else default
        nested_traits = profile["trait_scores"].get("trait_scores")
        if isinstance(nested_traits, dict):
            profile["trait_scores"] = nested_traits
        inputs.append(profile)
    return rows, inputs


def _sql_step(rows, inputs, sql):
    """The rows a SQL query keeps, in its order; a `reasoning` column replaces the row's."""
    found = _sql_rows(inputs, sql)
    order = {pid: index for index, pid in enumerate(found)}
    kept = sorted((dict(row, overall_reasoning=found[row["person_id"]]) if found[row["person_id"]] else row
                   for row in rows if row["person_id"] in found), key=lambda row: order[row["person_id"]])
    return kept, "sort" if len(kept) == len(rows) else "filter", 0


def _judge_step(rows, inputs, query, criteria, model, env):
    """The rows the judge keeps. It only keeps or drops: kept rows keep their trait score and the
    order they had (only a SQL sort reorders). Also the judge's query type and what the calls cost."""
    summary = cohort_summary(inputs)
    batches = [inputs[i:i + BATCH_SIZE] for i in range(0, len(inputs), BATCH_SIZE)]
    with make_openai_client(api_key=env["OPENAI_API_KEY"], api_base=env.get("OPENAI_API_BASE") or env.get("OPENAI_BASE_URL")) as client, \
            ThreadPoolExecutor(max_workers=max(1, min(len(batches), MAX_CONCURRENT_BATCHES))) as executor:
        scored = list(executor.map(lambda batch: _score_batch(client, model, batch, query, criteria, summary), batches))
    votes = Counter(query_type for _, query_type, _ in scored)
    judged = {pid: (score, reasoning) for scores, _, _ in scored for pid, score, reasoning in scores}
    kept = [dict(row, overall_reasoning=judged[row["person_id"]][1]) for row in rows
            if row["person_id"] in judged and judged[row["person_id"]][0] >= MIN_RERANK_SCORE]
    return kept, votes.most_common(1)[0][0] if votes else "rerank", sum(cost for _, _, cost in scored)


def rerank(run_dir: Path, *, criteria: str | None, use: str | None, model: str, env: dict[str, str], sql: str | None = None,
           env_file: Path | None = None):
    """Go back to a saved step (`use`), or add one from the rows showing: by SQL, else by the judge."""
    run_dir = run_dir.expanduser().resolve()
    if run_dir.parent.name != "search" or run_dir.parent.parent.name != ".powerpacks":
        raise ValueError("rerank requires a quick run under .powerpacks/search/")
    project, root, run_id = run_dir.parent.parent.parent, run_dir.parent.parent / "deep-search", run_dir.name
    catalog_path = root / "catalog.json"
    catalog = json.loads(catalog_path.read_text())
    card = catalog[run_id]
    if card["status"] == "running" and not refine_interrupted(card):
        raise ValueError("quick run is still running")
    result_path = root / run_id / "results.json"
    payload = json.loads(result_path.read_text())
    steps = payload.get("steps") or [original_quick_step(payload)]
    parent = payload.get("current_step", "s1")
    if use is not None:
        step = next((step for step in steps if step["id"] == use), None)
        if step is None:
            raise ValueError(f"unknown step: {use}")
        return _save(payload, steps, step, result_path, card, catalog_path, catalog, run_id, use)
    ledger = json.loads((run_dir / "pipeline.ledger.json").read_text())
    current = next(step for step in steps if step["id"] == parent)
    if sql is None and not env.get("OPENAI_API_KEY"):
        raise ValueError("OPENAI_API_KEY is required")
    rows, inputs = _pool(project, ledger, current, screened=parent == "s1" and sql is None, run_dir=run_dir, env_file=env_file, sql=sql)
    if sql is not None:
        kept, query_type, cost = _sql_step(rows, inputs, sql)
    else:
        card.update(status="running", refine_pid=os.getpid(), updated_at=now_iso())
        write_json(catalog_path, catalog)
        try:
            kept, query_type, cost = _judge_step(rows, inputs, payload["iterations"][0]["query"], criteria, model, env)
        except BaseException:
            card.pop("refine_pid", None)
            card.update(status="failed", updated_at=now_iso())
            write_json(catalog_path, catalog)
            raise
    step_id = f"s{len(steps) + 1}"
    jsonl = (project / steps[0]["jsonl"]).with_suffix(f".{step_id}.jsonl")
    jsonl.write_text("".join(json.dumps(row) + "\n" for row in kept))
    step = dict(id=step_id, parent=parent, criteria=criteria, sql=sql, query_type=query_type, shown=len(kept),
                scored=len(rows), jsonl=str(jsonl.relative_to(project)), cost_usd=cost, created_at=now_iso())
    steps.append(step)
    return _save(payload, steps, step, result_path, card, catalog_path, catalog, run_id, use)


def _save(payload, steps, step, result_path, card, catalog_path, catalog, run_id, use):
    payload["steps"] = steps
    select_quick_step(payload, step)
    write_json(result_path, payload)
    card.pop("refine_pid", None)
    card.update(status="completed", candidates=step["shown"], updated_at=now_iso())
    write_json(catalog_path, catalog)
    print(f'search: {step["shown"]} kept of {step["scored"]} for "{step["criteria"]}"', file=sys.stderr)
    return {"primitive": "search_network_pipeline", "status": "completed",
            "step": {"run_id": run_id, **{key: step[key] for key in ("id", "parent", "criteria", "query_type", "shown", "scored")},
                     "cost_usd": 0 if use is not None else step["cost_usd"]}}
