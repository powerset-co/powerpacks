"""Unit tests for unified packs.search.core.temporal and packs.search.core.role_routing."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
for extra in (
    ROOT / "packs/search/primitives/shared",
    ROOT / "packs/search/primitives/lib",
    ROOT / "packs/search/primitives/apply_prefilters",
):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from packs.search.core import (  # noqa: E402
    derive_is_current_company,
    derive_is_current_role,
    derive_role_function,
    resolve_role_shortcut,
)
from packs.search.primitives.apply_prefilters import apply_prefilters  # noqa: E402
from packs.search.primitives.shared import search_common  # noqa: E402


class SharedTemporalDerivationTests(unittest.TestCase):
    def test_role_and_company_temporals_are_strictly_independent(self) -> None:
        cases = [
            # Role only -> role set, company stays None (no cross-copy)
            ([{"value": "Software engineer", "temporal": "current", "meaning": "role"}], True, None),
            ([{"value": "Former CTO", "temporal": "past", "meaning": "role"}], False, None),
            ([{"value": "Engineer", "temporal": "all", "meaning": "role"}], None, None),
            # Company only -> company set, role stays None (no cross-copy)
            ([{"value": "Works at Google", "temporal": "current", "meaning": "company"}], None, True),
            ([{"value": "Previously at Meta", "temporal": "past", "meaning": "company"}], None, False),
            ([{"value": "Worked at Stripe", "temporal": "all", "meaning": "company"}], None, None),
            # Current role + all-time experience (e.g. engineers with industrial automation experience)
            (
                [
                    {"value": "Engineer", "temporal": "current", "meaning": "role"},
                    {"value": "Industrial automation experience", "temporal": "all", "meaning": "experience"},
                ],
                True,
                None,
            ),
            # Current role + explicit current company + all-time experience -> company stays True
            (
                [
                    {"value": "Engineer", "temporal": "current", "meaning": "role"},
                    {"value": "Works at Google", "temporal": "current", "meaning": "company"},
                    {"value": "Robotics experience", "temporal": "all", "meaning": "experience"},
                ],
                True,
                True,
            ),
            # Current role + past company
            (
                [
                    {"value": "Current CTO", "temporal": "current", "meaning": "role"},
                    {"value": "Formerly at Meta", "temporal": "past", "meaning": "company"},
                ],
                True,
                False,
            ),
            # Current role + education/location/general -> never pollutes is_current_company
            (
                [
                    {"value": "Engineer", "temporal": "current", "meaning": "role"},
                    {"value": "Stanford MBA", "temporal": "all", "meaning": "education"},
                ],
                True,
                None,
            ),
            ([{"value": "Based in New York", "temporal": "current", "meaning": "location"}], None, None),
            ([{"value": "Stanford MBA", "temporal": "current", "meaning": "education"}], None, None),
            ([{"value": "Smart person", "temporal": "current", "meaning": "general"}], None, None),
            # Mixed same-meaning temporals -> None (fail open for recall)
            (
                [
                    {"value": "Current CTO", "temporal": "current", "meaning": "role"},
                    {"value": "Former SWE", "temporal": "past", "meaning": "role"},
                ],
                None,
                None,
            ),
            (
                [
                    {"value": "Works at Stripe", "temporal": "current", "meaning": "company"},
                    {"value": "Worked at Google", "temporal": "all", "meaning": "company"},
                ],
                None,
                None,
            ),
            # Experience / investor without company trait
            ([{"value": "Previously in robotics", "temporal": "past", "meaning": "experience"}], None, False),
            ([{"value": "Backed by Sequoia", "temporal": "all", "meaning": "investor"}], None, None),
            # Empty / plain string traits
            ([], None, None),
            (["Software engineer"], None, None),
        ]
        for traits, exp_role, exp_company in cases:
            with self.subTest(traits=traits):
                self.assertIs(derive_is_current_role(traits), exp_role)
                self.assertIs(derive_is_current_company(traits), exp_company)

    def test_supports_object_traits_and_explicit_override(self) -> None:
        obj_traits = [SimpleNamespace(value="Engineer", temporal="past", meaning="role")]
        self.assertIs(derive_is_current_role(obj_traits), False)
        self.assertIs(derive_is_current_role(obj_traits, explicit_override=True), True)
        self.assertIs(derive_is_current_company(obj_traits, explicit_override=False), False)

    def test_company_people_payload_never_inherits_is_current_role(self) -> None:
        # "engineers with industrial automation experience": is_current_role=True, is_current_company=None
        payload = {
            "bm25_queries": ["engineer"],
            "semantic_query": "Engineers with industrial automation experience",
            "sector_types": ["robotics_drones"],
            "is_current_role": True,
        }
        adj = apply_prefilters.company_people_payload(
            payload,
            ["covariant-id"],
            base_candidate_ids=None,
            include_role_filters=False,
        )
        self.assertNotIn("is_current_role", adj)
        self.assertNotIn("is_current_company", adj)
        tp_filter = search_common.filters_from_role_payload(adj)
        self.assertNotIn("is_current", str(tp_filter))

        # Explicit is_current_company=True DOES propagate into company-people filter
        cur_payload = {**payload, "is_current_company": True}
        adj_cur = apply_prefilters.company_people_payload(
            cur_payload,
            ["google-id"],
            base_candidate_ids=None,
            include_role_filters=False,
        )
        self.assertIs(adj_cur.get("is_current_company"), True)
        self.assertNotIn("is_current_role", adj_cur)
        self.assertIn("('is_current', 'Eq', True)", str(search_common.filters_from_role_payload(adj_cur)))


class SharedRoleRoutingTests(unittest.TestCase):
    def test_resolve_role_shortcut_cases(self) -> None:
        self.assertEqual(resolve_role_shortcut([]), (False, []))
        self.assertEqual(resolve_role_shortcut(None), (False, []))
        self.assertEqual(resolve_role_shortcut(["founder"]), (True, []))

        is_f, cs = resolve_role_shortcut(["Co-Founder", "chief_technology_officer"])
        self.assertTrue(is_f)
        self.assertEqual([c["role_id"] for c in cs], ["chief_technology_officer"])

        is_f, cs = resolve_role_shortcut(["chief_technology_officer", "chief_financial_officer"])
        self.assertFalse(is_f)
        self.assertEqual([c["role_id"] for c in cs], ["chief_technology_officer", "chief_financial_officer"])

        # Mixed roles stay off shortcuts
        self.assertEqual(resolve_role_shortcut(["software_engineer", "chief_technology_officer"]), (False, []))
        self.assertEqual(resolve_role_shortcut(["founder", "software_engineer"]), (False, []))
        self.assertEqual(resolve_role_shortcut(["admin_assistant"]), (False, []))

    def test_derive_role_function_and_downstream_shortcut_checks(self) -> None:
        self.assertEqual(derive_role_function(["founder"]), "founder")
        self.assertEqual(derive_role_function(["founder", "chief_executive_officer"]), "founder")
        # Mixed founder + non-founder/non-C-suite must NOT return "founder"
        self.assertIsNone(derive_role_function(["founder", "software_engineer"], ["engineering"]))
        self.assertEqual(derive_role_function(["software_engineer"]), "engineer")
        self.assertEqual(derive_role_function(["admin_assistant"], ["operations"]), "operations")
        self.assertIsNone(derive_role_function([], ["general"]))

        # Downstream shortcut helpers mirror resolve_role_shortcut on mixed founder queries
        mixed = {"role_ids": ["founder", "software_engineer"]}
        self.assertFalse(search_common.detects_founder_shortcut(mixed))
        self.assertEqual(search_common.shortcut_role_id_filter(mixed), [])

        pure = {"role_ids": ["founder", "chief_executive_officer"]}
        self.assertTrue(search_common.detects_founder_shortcut(pure))
        self.assertEqual(search_common.shortcut_role_id_filter(pure), ["founder", "chief_executive_officer"])

    def test_filters_from_role_payload_company_scoped_never_leaks_is_current_role(self) -> None:
        # Company-scoped intersection / filter-only query with is_current_role=True,
        # is_current_company=None must not inject is_current=True onto the company filter.
        payload = {
            "company_ids": ["robotics-company"],
            "role_ids": ["chief_executive_officer"],
            "csuite_shortcut_role_id": "chief_executive_officer",
            "is_current_role": True,
        }
        flt = search_common.filters_from_role_payload(payload)
        self.assertNotIn("is_current", str(flt))

        # Explicit is_current_company=False DOES apply
        flt_past = search_common.filters_from_role_payload({**payload, "is_current_company": False})
        self.assertIn("('is_current', 'Eq', False)", str(flt_past))


if __name__ == "__main__":
    unittest.main()
