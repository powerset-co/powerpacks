"""A search's filters as hard traits: yes/no criteria the search itself guarantees.

Every person a search returns already passed its filters, so a filter needs no LLM to score it.
Prepare writes one trait per filter group from a template ("Based in San Francisco Bay Area",
"Went to Stanford University", "Under 35") marked ``hard: true``; the card shows them beside the
LLM's soft traits, the judges never see them, and each result shows them met. An LLM trait that
restates a hard trait (a location, or the filter's own school, company or investor) is dropped.
Seniority and role keywords stay filters of their own and make no trait.

The traits are derived from the filters each time (prepare, and again after the card's edits),
so the filters stay the one source of truth.
"""
from __future__ import annotations

from typing import Any

# The LLM trait meanings a hard trait can restate.
COVERED_MEANINGS = {"location", "education", "company", "investor"}

_WORDS = {"ai": "AI", "ml": "ML", "ar": "AR", "vr": "VR", "hr": "HR", "iot": "IoT", "saas": "SaaS",
          "vc": "VC", "pe": "PE", "devops": "DevOps", "insurtech": "InsurTech", "yc": "YC"}


def _label(value: Any) -> str:
    """A name as it is; a vocabulary id as words: ai_ml -> AI/ML, series_b -> series B."""
    if isinstance(value, dict):
        value = value.get("display_value") or value.get("name") or value.get("value") or value.get("id")
    text = str(value or "").strip()
    if "_" not in text and not text.islower():
        return text
    parts = [_WORDS.get(word, word.upper() if len(word) == 1 else word) for word in text.replace("_", " ").split()]
    return " ".join(parts).replace("AI ML", "AI/ML").replace("AR VR", "AR/VR")


def _names(filters: dict[str, Any], *keys: str) -> list[str]:
    out: list[str] = []
    for key in keys:
        value = filters.get(key)
        for item in value if isinstance(value, list) else [value] if value not in (None, "") else []:
            label = _label(item)
            if label and label not in out:
                out.append(label)
    return out


def _article(text: str) -> str:
    """'an' before a vowel sound (AI/ML, MBA, InsurTech, enterprise), else 'a'."""
    head = text.strip()
    if head[:1].lower() in "aeiou" or head.startswith(("HR", "MBA", "MD", "ML")):
        return "an"
    return "a"


def _either(names: list[str]) -> str:
    if len(names) > 3:
        return f"{', '.join(names[:2])} or {len(names) - 2} more"
    if len(names) <= 2:
        return " or ".join(names)
    return ", ".join(names[:-1]) + " or " + names[-1]


def _number(value: Any) -> str:
    number = float(value)
    for size, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "k")):
        if abs(number) >= size:
            short = number / size
            return f"{short:.0f}{suffix}" if short == int(short) else f"{short:.1f}{suffix}"
    return f"{number:.0f}"


def _range(filters: dict[str, Any], low: str, high: str, noun: str, *, money: bool = False,
           under: str = "Under", over: str = "Over") -> str | None:
    lo, hi = filters.get(low), filters.get(high)
    if lo is None and hi is None:
        return None
    show = (lambda v: "$" + _number(v)) if money else _number
    if lo is not None and hi is not None:
        return f"{noun} {show(lo)}–{show(hi)}".strip()
    if lo is not None:
        return f"{over} {show(lo)} {noun}".strip()
    return f"{under} {show(hi)} {noun}".strip()


def _dates(filters: dict[str, Any], after: str, before: str, noun: str) -> str | None:
    a, b = filters.get(after), filters.get(before)
    if a and b:
        return f"{noun} between {a} and {b}"
    if a:
        return f"{noun} after {a}"
    if b:
        return f"{noun} before {b}"
    return None


def _company_temporal(filters: dict[str, Any]) -> str:
    current = filters.get("is_current_company")
    return "current" if current is True else "past" if current is False else "all"


LOCATION_KEYS = ("metro_areas", "cities", "states", "countries", "macro_regions")
COMPANY_LOCATION_KEYS = ("company_metro_areas", "company_cities", "company_states", "company_countries",
                         "company_macro_regions")


def hard_traits(filters: dict[str, Any]) -> list[dict[str, Any]]:
    """The filters as hard traits, in the card's order: who they are, where, where they worked, school."""
    f = filters or {}
    traits: list[dict[str, Any]] = []

    def add(value: str | None, keys: tuple[str, ...], meaning: str, temporal: str = "all") -> None:
        if value:
            traits.append({"value": value, "temporal": temporal, "meaning": meaning, "hard": True,
                           "keys": [key for key in keys if f.get(key) not in (None, "", [])]})

    def group(keys: tuple[str, ...], text, meaning: str, temporal: str = "all") -> None:
        names = _names(f, *keys)
        if names:
            add(text(_either(names)), keys, meaning, temporal)

    company = _company_temporal(f)
    works = {"current": "Works at", "past": "Worked at", "all": "Has worked at"}[company]
    group(LOCATION_KEYS, lambda names: f"Based in {names}", "location", "current")
    lo, hi = f.get("age_min"), f.get("age_max")
    if lo is not None or hi is not None:
        add(f"Age {lo}–{hi}" if lo is not None and hi is not None else f"Over {lo}" if lo is not None else f"Under {hi}",
            ("age_min", "age_max"), "general")
    add(_range(f, "years_experience_min", "years_experience_max", "years of experience",
               under="Under", over="Over"), ("years_experience_min", "years_experience_max"), "experience")
    group(("tech_skills",), lambda names: f"Knows {names}", "experience")
    add(_dates(f, "position_after_date", "position_before_date", "In the role"),
        ("position_after_date", "position_before_date"), "experience")
    group(("company_names",), lambda names: f"{works} {names}", "company", company)
    if not f.get("company_names") and f.get("company_ids"):
        add(f"{works} the selected companies", ("company_ids",), "company", company)
    group(("investor_names",), lambda names: f"Company backed by {names}", "investor", company)
    group(("sector_types",), lambda names: f"{works} {_article(names)} {names} company", "company", company)
    group(("entity_types",), lambda names: f"{works} {_article(names)} {names.lower()}", "company", company)
    group(("technology_types",), lambda names: f"Company builds {names}", "company", company)
    group(("customer_types", "customer_type"), lambda names: f"Company sells to {names}", "company", company)
    lo, hi = f.get("funding_stage_min"), f.get("funding_stage_max")
    if lo or hi:
        stage = f"{_label(lo)} to {_label(hi)}" if lo and hi and lo != hi else _label(lo or hi)
        add(f"Company at {stage} stage", ("funding_stage_min", "funding_stage_max"), "company", company)
    group(("stages", "company_stages", "stage"), lambda names: f"Company at {names} stage", "company", company)
    add(_range(f, "funding_amount_min", "funding_amount_max", "raised", money=True),
        ("funding_amount_min", "funding_amount_max"), "company", company)
    add(_range(f, "valuation_min", "valuation_max", "valuation", money=True),
        ("valuation_min", "valuation_max"), "company", company)
    add(_range(f, "headcount_min", "headcount_max", "employees"), ("headcount_min", "headcount_max"), "company", company)
    lo, hi = f.get("founded_year_min"), f.get("founded_year_max")
    if lo or hi:
        add(f"Company founded {lo}–{hi}" if lo and hi else f"Company founded {'in or after ' + str(lo) if lo else 'in or before ' + str(hi)}",
            ("founded_year_min", "founded_year_max"), "company", company)
    add(_dates(f, "last_funding_after", "last_funding_before", "Company last raised"),
        ("last_funding_after", "last_funding_before"), "company", company)
    group(("yc_batches",), lambda names: f"Company in YC {names}", "company", company)
    group(("accelerators",), lambda names: f"Company went through {names}", "company", company)
    group(COMPANY_LOCATION_KEYS, lambda names: f"Company based in {names}", "location", company)
    group(("education_names",), lambda names: f"Went to {names}", "education")
    if not f.get("education_names") and f.get("education_ids"):
        add("Went to the selected schools", ("education_ids",), "education")
    group(("degree_levels",), lambda names: f"Has {_article(names)} {names} degree", "education")
    group(("fields_of_study",), lambda names: f"Studied {names}", "education")
    lo, hi = f.get("graduation_year_min"), f.get("graduation_year_max")
    if lo or hi:
        add(f"Graduated {lo}–{hi}" if lo and hi else f"Graduated {'in or after ' + str(lo) if lo else 'in or before ' + str(hi)}",
            ("graduation_year_min", "graduation_year_max"), "education")
    for low, high, noun in (("x_followers_min", "x_followers_max", "X followers"),
                            ("li_followers_min", "li_followers_max", "LinkedIn followers"),
                            ("li_connections_min", "li_connections_max", "LinkedIn connections"),
                            ("ig_followers_min", "ig_followers_max", "Instagram followers")):
        add(_range(f, low, high, noun, under="Fewer than", over="More than"), (low, high), "general")
    add(_range(f, "operator_interaction_min", "operator_interaction_max", "interactions with you",
               under="Fewer than", over="At least"), ("operator_interaction_min", "operator_interaction_max"), "general")
    add(_range(f, "set_interaction_min", "set_interaction_max", "interactions with the set",
               under="Fewer than", over="At least"), ("set_interaction_min", "set_interaction_max"), "general")
    return traits


def is_hard(trait: Any) -> bool:
    return isinstance(trait, dict) and trait.get("hard") is True


def soft_traits(traits: Any) -> list[Any]:
    """The traits a judge scores: every trait but the hard ones."""
    return [trait for trait in traits or [] if not is_hard(trait)]


# Words too common in names to say a trait is about that name.
_GENERIC = {"university", "college", "school", "institute", "company", "companies", "capital", "ventures",
            "partners", "group", "area", "metro", "metropolitan", "greater", "united", "states", "the", "of",
            "and", "at", "in", "for"}


def _words(text: Any) -> set[str]:
    cleaned = "".join(char.lower() if char.isalnum() else " " for char in str(text or ""))
    return {word for word in cleaned.split() if len(word) > 1 and word not in _GENERIC}


def _repeats(trait: Any, hard: list[dict[str, Any]], filters: dict[str, Any]) -> bool:
    """Whether a soft trait restates a hard one: a location (the filter owns geography), or the same
    meaning naming one of that filter's own values ("Attended Stanford" beside Stanford University).
    A trait the filter does not decide ("Sells to banks" beside a fintech filter) is kept and judged."""
    if not isinstance(trait, dict) or trait.get("meaning") not in COVERED_MEANINGS:
        return False
    same = [each for each in hard if each["meaning"] == trait["meaning"]]
    if trait["meaning"] == "location":
        return bool(same)
    said = _words(trait.get("value"))
    return any(said & _words(name) for each in same for name in _names(filters, *each["keys"]))


def with_hard_traits(payload: dict[str, Any]) -> dict[str, Any]:
    """The payload with its hard traits rebuilt from its filters, after its soft traits. A soft trait
    that restates a hard one is dropped, so no judge scores what a filter decides."""
    if not isinstance(payload, dict) or payload.get("intent_type") == "person_lookup":
        return payload
    filters = payload.get("role_search_filters") or {}
    hard = hard_traits(filters)
    soft = [trait for trait in soft_traits(payload.get("traits")) if not _repeats(trait, hard, filters)]
    return {**payload, "traits": soft + hard}
