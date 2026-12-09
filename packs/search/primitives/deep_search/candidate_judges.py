"""Independent qualification and opportunity judgments over bounded original profile evidence."""
from __future__ import annotations

import functools
import json
import os
from datetime import date
from pathlib import Path
from typing import Any, Mapping

from packs.search.core.jd_scoring import bounded_jd_profile_evidence
from packs.search.primitives.lib.cached_prompt import cached_messages
from packs.shared import models

PROMPTS = Path(__file__).resolve().parents[2] / "prompts"


def domain_model() -> str:
    return os.environ.get("POWERPACKS_JD_DOMAIN_MODEL") or models.JD_DOMAIN


def domain_effort() -> str:
    return os.environ.get("POWERPACKS_JD_DOMAIN_EFFORT") or models.JD_DOMAIN_EFFORT


JUDGE_CONFIG = {
    "model": models.JD_DOMAIN,
    "reasoning_effort": models.JD_DOMAIN_EFFORT,
    "service_tier": "flex",
    "store": False,
    "max_completion_tokens": 2500,
    "response_format": {"type": "json_object"},
    "extra_body": {"prompt_cache_options": {"mode": "explicit"}},
}
OPPORTUNITY_REVIEW_CONFIG = {
    "model": models.JD_OPPORTUNITY_REVIEW,
    "reasoning_effort": models.JD_OPPORTUNITY_REVIEW_EFFORT,
    "service_tier": "flex",
    "store": False,
    "max_completion_tokens": 2500,
    "extra_body": {"prompt_cache_options": {"mode": "explicit"}},
}
JUDGE_GUIDANCE = (
    "Apply this stage's rubric; capability ratings, domain ratings, and opportunity caps are not interchangeable. "
    "Identify the central work before comparing evidence. Distinguish demonstrated responsibilities, credible contextual "
    "inference, and missing detail. Evaluate equivalent methods rather than exact terminology. A missing tool name is not "
    "a missing capability when equivalent work is supported; generic profession or employer association alone is not proof "
    "of an essential specialty. Sparse descriptions do not establish inability or a career switch. Consider relevant "
    "historical work and supported continuity. Keep technical qualification separate from opportunity scope. Explain the "
    "decisive distinction from the adjacent rating using supplied evidence; do not invent accomplishments, personal intent, "
    "or company facts.\n"
)
OPPORTUNITY_GUIDANCE = (
    "Distinguish technical/project leadership from demonstrated people or organizational management. Architecture ownership "
    "and missing current coding detail alone do not establish an organizational-scope reduction. Explain the actual "
    "responsibility being lost before imposing a cap.\n"
)
_OPPORTUNITY_PROPERTIES = {
    "why": {"type": "string"},
    "cap": {"type": "integer", "enum": [2, 3, 5]},
    "current_scope": {"type": "string"},
    "target_scope": {"type": "string"},
    "company_context": {"type": "string"},
    "missing_facts": {"type": "array", "items": {"type": "string"}},
}
_DOMAIN_PROPERTIES = {
    "score": {"type": ["integer", "null"], "enum": [1, 2, 3, 4, 5, None]},
    "fit_0_100": {"type": "integer", "minimum": 0, "maximum": 100},
    "evidence": {"type": "array", "items": {"type": "string"}},
    "concerns": {"type": "array", "items": {"type": "string"}},
    "why": {"type": "string"},
}


@functools.lru_cache(maxsize=8)
def _load_prompt(dimension: str) -> str:
    return (PROMPTS / f"{dimension}-judge.txt").read_text(encoding="utf-8")


def _strict_schema(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "candidate_judge",
            "strict": True,
            "schema": {
                "type": "object",
                "properties": properties,
                "required": list(properties),
                "additionalProperties": False,
            },
        },
    }


def candidate_judge_messages(
    *,
    dimension: str,
    jd: str,
    candidate: Mapping[str, Any],
    hiring_company: Mapping[str, Any],
    pond_query: str,
    target_level: Any = None,
    comp_band: Any = None,
    as_of: str | None = None,
) -> list[dict[str, Any]]:
    resolved_as_of = as_of or date.today().isoformat()
    shared = {
        "as_of": resolved_as_of,
        "job_description": jd,
        "pond_query": pond_query,
        "target_level": target_level,
        "comp_band": comp_band,
        "hiring_company": {
            key: value
            for key, value in hiring_company.items()
            if key != "pull_note" and value not in (None, "", [])
        },
    }
    current_company = {
        key.removeprefix("current_company_"): value
        for key, value in candidate.items()
        if key.startswith("current_company_") and value not in (None, "", [])
    }
    # Strip current_company_* from candidate before bounded_jd_profile_evidence so it is not duplicated.
    raw_profile = {k: v for k, v in candidate.items() if not k.startswith("current_company_")}
    evidence = {
        "candidate": bounded_jd_profile_evidence(raw_profile, resolved_as_of),
        "current_company": current_company,
    }
    return cached_messages(
        _load_prompt(dimension),
        json.dumps(shared, ensure_ascii=False),
        json.dumps(evidence, ensure_ascii=False, separators=(",", ":")),
    )


def candidate_judge_request(
    *,
    dimension: str,
    opportunity_review: bool = False,
    **inputs: Any,
) -> dict[str, Any]:
    messages = candidate_judge_messages(dimension=dimension, **inputs)
    if dimension == "domain":
        request = {
            **JUDGE_CONFIG,
            "model": domain_model(),
            "reasoning_effort": domain_effort(),
            "messages": messages,
            "response_format": _strict_schema(_DOMAIN_PROPERTIES),
        }
        return request
    if dimension == "opportunity" and opportunity_review:
        # Restore strict JSON schema and guidance on independent Terra cap=2 review!
        guided = [dict(messages[0]), *messages[1:]]
        guided[0]["content"] = guided[0]["content"] + "\n\n" + JUDGE_GUIDANCE + "\n\n" + OPPORTUNITY_GUIDANCE
        return {
            **OPPORTUNITY_REVIEW_CONFIG,
            "messages": guided,
            "response_format": _strict_schema(_OPPORTUNITY_PROPERTIES),
        }
    request = {
        **JUDGE_CONFIG,
        "model": models.JD_OPPORTUNITY,
        "reasoning_effort": models.JD_OPPORTUNITY_EFFORT,
        "messages": [dict(messages[0]), *messages[1:]],
        "response_format": _strict_schema(_OPPORTUNITY_PROPERTIES),
    }
    request["messages"][0]["content"] += "\n\n" + JUDGE_GUIDANCE + "\n\n" + OPPORTUNITY_GUIDANCE
    return request


def parse_candidate_judge(raw: str, dimension: str) -> dict[str, Any]:
    payload = json.loads(raw)
    if not isinstance(payload, dict):
        raise ValueError("Judge response must be an object")
    score_key = "score" if dimension == "domain" else "cap"
    score = payload.get(score_key)
    allowed = (1, 2, 3, 4, 5) if dimension == "domain" else (2, 3, 5)
    if not (dimension == "domain" and score is None and "score" in payload):
        if type(score) is not int or score not in allowed:
            raise ValueError(f"{dimension} requires an integer {score_key}")
    text_fields = ("why",) if dimension == "domain" else (
        "why",
        "current_scope",
        "target_scope",
        "company_context",
    )
    list_fields = ("evidence", "concerns") if dimension == "domain" else ("missing_facts",)
    for key in text_fields:
        if not isinstance(payload.get(key), str) or not payload[key].strip():
            raise ValueError(f"{dimension} requires {key}")
    for key in list_fields:
        if not isinstance(payload.get(key), list) or any(not isinstance(item, str) for item in payload[key]):
            raise ValueError(f"{dimension} requires a string list for {key}")
    parsed: dict[str, Any] = {key: payload[key] for key in (score_key, *text_fields, *list_fields)}
    if dimension == "domain" and "fit_0_100" in payload and payload["fit_0_100"] is not None:
        fit = payload["fit_0_100"]
        if type(fit) is not int or not 0 <= fit <= 100:
            raise ValueError("domain fit_0_100 must be an integer 0..100")
        parsed["fit_0_100"] = fit
    return parsed
