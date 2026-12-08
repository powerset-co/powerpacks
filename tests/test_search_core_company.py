"""Synthetic unit tests for pure-Python company helpers in packs.search.core.company."""

from datetime import date

from packs.search.core import (
    SENIORITY_ORDER,
    collapse_company_people_positions,
    company_match_tier,
    compute_position_tenure_years,
    escape_like,
    normalize_domain_query,
    normalize_text,
    people_sort_key,
    sort_company_name_candidates,
)


def test_escape_like_and_normalize_helpers():
    assert escape_like(r"100%_a\b") == r"100\%\_a\\b"
    assert normalize_domain_query("https://www.Example.com/docs") == "example.com"
    assert normalize_domain_query("http://sample.io/") == "sample.io"
    assert normalize_domain_query("  WWW.Acme.org ") == "acme.org"
    assert normalize_domain_query("") == ""
    assert normalize_text("  Alice   Example  ") == "alice example"
    assert normalize_text(None) == ""
    assert SENIORITY_ORDER["founder"] < SENIORITY_ORDER["vp"] < SENIORITY_ORDER["manager"]


def test_company_match_tier_and_sorting():
    assert company_match_tier("Acme", "acme.example", "acme", "acme") == 0
    assert company_match_tier("Acme Labs", "acme.example", "acme.example", "acme.example") == 0
    assert company_match_tier("Acme Labs", "acmelabs.example", "acm", "acm") == 1
    assert company_match_tier("North Acme Corp", "north.example", "acme", "acme") == 2
    assert company_match_tier("SuperAcmeCorp", "super.example", "acme", "acme") == 3

    rows = [
        {"id": "4", "name": "SuperAcmeCorp", "website_domain": "super.example", "headcount": 9000, "people_count": 50},
        {"id": "2", "name": "Acme Labs", "website_domain": "acmelabs.example", "headcount": 500, "people_count": 10},
        {"id": "1", "name": "Acme", "website_domain": "acme.example", "headcount": 50, "people_count": 1},
        {"id": "3", "name": "North Acme Corp", "website_domain": "north.example", "headcount": 8000, "people_count": 30},
    ]
    assert [r["id"] for r in sort_company_name_candidates(
        rows, query_lower="acme", domain_query="acme", eff_sort="people", eff_dir="desc"
    )] == ["1", "2", "3", "4"]
    assert [r["id"] for r in sort_company_name_candidates(
        rows, query_lower="acme", domain_query="acme", eff_sort="name", eff_dir="desc"
    )] == ["1", "2", "3", "4"]


def test_compute_position_tenure_years_decimal_round_half_up():
    as_of = date(2026, 6, 1)
    assert compute_position_tenure_years(date(2024, 6, 1), None, True, as_of_date=as_of) == 2.0
    assert compute_position_tenure_years(date(2020, 1, 1), None, False, as_of_date=as_of) is None
    assert compute_position_tenure_years(date(2025, 1, 1), date(2024, 1, 1), False, as_of_date=as_of) is None
    assert compute_position_tenure_years(date(2026, 5, 25), date(2026, 5, 28), False, as_of_date=as_of) is None
    # Exact decimal ROUND_HALF_UP boundary checks
    assert compute_position_tenure_years(None, None, True, stored_tenure=1.25, as_of_date=as_of) == 1.3
    assert compute_position_tenure_years(None, None, True, stored_tenure=1.24, as_of_date=as_of) == 1.2
    assert compute_position_tenure_years(None, None, False, stored_tenure=0.0, as_of_date=as_of) is None
    assert compute_position_tenure_years(None, None, False, stored_tenure=-2.0, as_of_date=as_of) is None


def test_collapse_company_people_positions_and_sort_keys():
    as_of = date(2026, 6, 1)
    rows = [
        {
            "person_id": "p1",
            "company_id": "c1",
            "ordinal": 1,
            "position_title": "Engineer",
            "seniority_band": "senior",
            "is_current": False,
            "start_date": date(2023, 1, 1),
            "end_date": date(2024, 1, 1),
            "tenure_years_stored": None,
            "description": "Past desc",
            "full_name": "Jordan Example",
            "headline": "VP Eng",
            "public_identifier": "jordan-example",
            "operator_ids": ["op1"],
        },
        {
            "person_id": "p1",
            "company_id": "c1",
            "ordinal": 0,
            "position_title": "VP Engineering",
            "seniority_band": "vp",
            "is_current": True,
            "start_date": date(2024, 6, 1),
            "end_date": None,
            "tenure_years_stored": None,
            "description": "Current desc",
            "full_name": "Jordan Example",
            "headline": "VP Eng",
            "public_identifier": "jordan-example",
            "operator_ids": ["op2"],
        },
        {
            "person_id": "p2",
            "company_id": "c1",
            "ordinal": 0,
            "position_title": "Founder",
            "seniority_band": "founder",
            "is_current": True,
            "start_date": date(2025, 6, 1),
            "end_date": None,
            "tenure_years_stored": None,
            "description": "Founder desc",
            "full_name": "Casey Example",
            "headline": "Founder",
            "public_identifier": "casey-example",
            "operator_ids": ["op1"],
        },
    ]
    people, counts = collapse_company_people_positions(
        rows, people_limit=10, people_sort="current", people_dir="desc", include_descriptions=True, as_of_date=as_of
    )
    assert counts == {"c1": 2}
    # Founder sorts ahead of VP under current desc
    assert [p["id"] for p in people["c1"]] == ["p2", "p1"]
    assert people["c1"][1]["tenure_years"] == 3.0
    assert people["c1"][1]["_operator_ids"] == {"op1", "op2"}

    # include_descriptions=False strips descriptions cleanly
    people_no_desc, _ = collapse_company_people_positions(
        rows, people_limit=10, include_descriptions=False, as_of_date=as_of
    )
    assert all(p["position_description"] is None for p in people_no_desc["c1"])

    # people_sort_key handles status alias and case-insensitive seniority
    k_founder = people_sort_key({"id": "a", "name": "A", "is_current": True, "seniority_band": "FOUNDER", "tenure_years": 1.0}, people_sort="status")
    k_vp = people_sort_key({"id": "b", "name": "B", "is_current": True, "seniority_band": "VP", "tenure_years": 5.0}, people_sort="status")
    assert k_founder < k_vp
