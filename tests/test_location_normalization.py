import ast
import csv
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from packs.search.core import location as loc
from packs.search.primitives.deep_search import location_scope as ls

ROOT = Path(__file__).resolve().parents[1]


class TestLocationNormalization(unittest.TestCase):
    def test_prefer_metro_area_filters_is_idempotent_and_all_or_nothing(self):
        nyc = {"cities": ["New York City"], "countries": ["US"]}
        preferred = {"metro_areas": ["New York Metropolitan Area"]}
        self.assertEqual(ls.prefer_metro_area_filters(nyc), preferred)
        self.assertEqual(ls.prefer_metro_area_filters(preferred), preferred)
        self.assertEqual(
            ls.prefer_metro_area_filters({
                "cities": ["San Francisco", "Raleigh"],
                "countries": ["United States"],
            }),
            {
                "cities": ["San Francisco", "Raleigh"],
                "countries": ["United States"],
            },
        )

    def test_aliases_are_canonicalized_without_changing_filter_family(self):
        cases = (
            ({"states": ["CA"], "countries": ["US"]},
             {"states": ["California"], "countries": ["United States"]}),
            ({"cities": ["New York City"], "countries": ["US"]},
             {"cities": ["New York"], "countries": ["United States"]}),
            ({"metro_areas": ["New York City metropolitan area"]},
             {"metro_areas": ["New York Metropolitan Area"]}),
            ({"metro_areas": ["London Metropolitan Area"]},
             {"metro_areas": ["London Metropolitan Area"]}),
            ({"metro_areas": ["London Area"]},
             {"metro_areas": ["London Metropolitan Area"]}),
            ({"metro_areas": ["tri state area"]},
             {"metro_areas": ["New York Metropolitan Area"]}),
            ({"metro_areas": ["tri-state area"]},
             {"metro_areas": ["New York Metropolitan Area"]}),
            ({"metro_areas": ["Dallas\u2013Fort Worth Metroplex"]},
             {"metro_areas": ["Dallas-Fort Worth Metropolitan Area"]}),
        )
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(ls.canonicalize_location_filters(raw), expected)

    def test_every_local_canonical_metro_is_idempotent(self):
        mapping = loc.load_location_mapping()
        metros = {
            value
            for values in mapping["city_to_metro"].values()
            for value in (values if isinstance(values, list) else [values])
        }
        for metro in sorted(metros):
            with self.subTest(metro=metro):
                self.assertEqual(
                    ls.canonicalize_location_filters({"metro_areas": [metro]}),
                    {"metro_areas": [metro]},
                )

    def test_city_canonicalization_is_field_aware(self):
        for city, country in (("Washington", "United States"), ("Victoria", "Canada")):
            with self.subTest(city=city):
                expected = {"cities": [city], "countries": [country]}
                self.assertEqual(ls.canonicalize_location_filters(expected), expected)

    def test_ambiguous_state_abbreviations_need_country_context(self):
        with self.assertRaisesRegex(ValueError, "country qualifier"):
            ls.canonicalize_location_filters({"states": ["WA"]})
        for country, state in (("United States", "Washington"), ("Australia", "Western Australia")):
            with self.subTest(country=country):
                self.assertEqual(
                    ls.canonicalize_location_filters({"states": ["WA"], "countries": [country]}),
                    {"states": [state], "countries": [country]},
                )

    def test_query_label_keeps_every_location_alternative(self):
        self.assertEqual(
            ls.query_location_label({"cities": ["San Francisco", "New York"], "countries": ["US"]}),
            "San Francisco Bay Area or New York Metropolitan Area",
        )
        self.assertEqual(
            ls.query_location_label({"countries": ["US", "Germany"]}),
            "United States or Germany",
        )
        self.assertEqual(
            ls.query_location_label({"macro_regions": ["Western Europe", "Eurasia"]}),
            "Europe",
        )
        self.assertEqual(ls.query_location_label({}), "")

    # ------------------------------------------------------------------
    # Single-source-of-truth & Bug #1-#4 regression tests
    # ------------------------------------------------------------------

    def test_london_ingest_and_query_agree_on_london_metropolitan_area(self):
        for kwargs in (
            {"city": "London", "state": "England", "country": "United Kingdom"},
            {"city": "London", "state": "London, City of", "country": "United Kingdom"},
            {"location_raw": "London Area"},
            {"city": "London", "state": "England", "country": "UK", "metro_areas": ["London Area, United Kingdom"]},
        ):
            with self.subTest(kwargs=kwargs):
                out = loc.normalize_location_fields(**kwargs)
                self.assertEqual(out["city"], "London")
                self.assertEqual(out["country"], "United Kingdom")
                self.assertEqual(out["metro_areas"], ["London Metropolitan Area"])
        self.assertEqual(
            ls.prefer_metro_area_filters({"cities": ["London"], "countries": ["UK"]}),
            {"metro_areas": ["London Metropolitan Area"]},
        )

    def test_australia_and_non_us_state_expansion_is_country_scoped(self):
        perth = loc.normalize_location_fields(city="Perth", state="WA", country="Australia")
        self.assertEqual(perth["state"], "Western Australia")
        self.assertEqual(perth["country"], "Australia")

        darwin = loc.normalize_location_fields(city="Darwin", state="NT", country="Australia")
        self.assertEqual(darwin["state"], "Northern Territory")

        yellowknife = loc.normalize_location_fields(city="Yellowknife", state="NT", country="Canada")
        self.assertEqual(yellowknife["state"], "Northwest Territories")

        seattle = loc.normalize_location_fields(city="Seattle", state="WA", country="United States")
        self.assertEqual(seattle["state"], "Washington")

        # Ambiguous state codes without country must NOT guess
        self.assertEqual(loc.expand_state("WA", ""), "WA")
        self.assertEqual(loc.expand_state("NT", ""), "NT")

        # Non-US/CA/AU countries must NEVER expand 2-letter codes into US states
        for state, country in (("SC", "Brazil"), ("PA", "Brazil"), ("MA", "Brazil"), ("AL", "Brazil"), ("GA", "India")):
            with self.subTest(state=state, country=country):
                self.assertEqual(loc.expand_state(state, country), state)

        # Dirty LinkedIn metro suffixes on US states are cleaned
        dirty_or = loc.normalize_location_fields(city="Portland", state="Oregon Metropolitan Area", country="US")
        self.assertEqual(dirty_or["state"], "Oregon")
        self.assertEqual(dirty_or["metro_areas"], ["Portland Metropolitan Area"])

        dirty_me = loc.normalize_location_fields(city="Portland", state="Maine Metropolitan Area", country="US")
        self.assertEqual(dirty_me["state"], "Maine")
        self.assertEqual(dirty_me["metro_areas"], [])

    def test_homonym_cities_never_collapse_to_wrong_metro(self):
        # Bare ambiguous cities stay exact-city (no guessing)
        for bare in ("Portland", "Cambridge", "London", "San Jose", "Vancouver"):
            with self.subTest(bare=bare):
                self.assertEqual(loc.unambiguous_metro_areas_for_city(bare), [])

        # US multi-state homonym needs state, not just country
        self.assertEqual(loc.unambiguous_metro_areas_for_city("Portland", country="United States"), [])
        self.assertEqual(
            loc.unambiguous_metro_areas_for_city("Portland", state="Oregon", country="United States"),
            ["Portland Metropolitan Area"],
        )
        self.assertEqual(
            loc.unambiguous_metro_areas_for_city("Portland", state="Maine", country="United States"),
            [],
        )

        # Cross-country homonyms disambiguate cleanly by country
        self.assertEqual(
            loc.unambiguous_metro_areas_for_city("London", country="United Kingdom"),
            ["London Metropolitan Area"],
        )
        self.assertEqual(loc.unambiguous_metro_areas_for_city("London", country="Canada"), [])
        self.assertEqual(loc.unambiguous_metro_areas_for_city("Cambridge", country="United Kingdom"), [])
        self.assertEqual(loc.unambiguous_metro_areas_for_city("San José", country="Costa Rica"), [])

        # Ingest preserves Portland ME, Cambridge UK, London ON, San José CR without wrong metros
        p_me = loc.normalize_location_fields(city="Portland", state="Maine", country="United States")
        self.assertEqual(p_me["metro_areas"], [])
        c_uk = loc.normalize_location_fields(city="Cambridge", state="England", country="United Kingdom")
        self.assertEqual(c_uk["metro_areas"], [])
        l_on = loc.normalize_location_fields(city="London", state="Ontario", country="Canada")
        self.assertEqual(l_on["metro_areas"], [])
        sj_cr = loc.normalize_location_fields(city="San José", state="San José", country="Costa Rica")
        self.assertEqual(sj_cr["metro_areas"], [])

    def test_fold_location_handles_dots_dashes_saint_and_non_nfkd_latin(self):
        self.assertEqual(
            loc.fold_location("Washington D.C. Metropolitan Area"),
            loc.fold_location("Washington DC Metropolitan Area"),
        )
        self.assertEqual(loc.fold_location("Washington, D.C."), loc.fold_location("Washington DC"))
        self.assertEqual(loc.resolve_city_alias("Washington, D.C."), "Washington")
        self.assertEqual(loc.fold_location("St. Louis"), loc.fold_location("St Louis"))
        self.assertEqual(loc.fold_location("St. Louis"), loc.fold_location("Saint Louis"))
        self.assertEqual(loc.fold_location("Dallas\u2013Fort Worth"), loc.fold_location("Dallas-Fort Worth"))
        self.assertEqual(loc.fold_location("tri-state area"), loc.fold_location("tri state area"))
        self.assertEqual(loc.fold_location("København"), loc.fold_location("Kobenhavn"))
        self.assertEqual(loc.fold_location("Łódź"), loc.fold_location("Lodz"))
        self.assertEqual(loc.fold_location("Straße"), loc.fold_location("Strasse"))

    def test_expand_metro_variants_and_core_city_detection(self):
        london_variants = loc.expand_metro_variants("London Metropolitan Area")
        self.assertEqual(london_variants[0], "London Metropolitan Area")
        self.assertIn("London Area", london_variants)
        self.assertIn("London Area, United Kingdom", london_variants)
        self.assertIn(
            "Greater Minneapolis-St. Paul Area",
            loc.expand_metro_variants("Minneapolis-Saint Paul Metropolitan Area"),
        )
        self.assertIn(
            "Greater Bengaluru Area",
            loc.expand_metro_variants("Bengaluru Metropolitan Area"),
        )
        self.assertTrue(loc.is_core_metro_city("SF", "San Francisco Bay Area"))
        self.assertTrue(loc.is_core_metro_city("New York City", "New York Metropolitan Area"))
        self.assertTrue(loc.is_core_metro_city("Washington, D.C.", "Washington D.C. Metropolitan Area"))
        self.assertFalse(loc.is_core_metro_city("Palo Alto", "San Francisco Bay Area"))
        self.assertTrue(loc.is_ambiguous_city("Portland"))
        self.assertFalse(loc.is_ambiguous_city("Dallas"))

    def test_exonyms_canonicalize_at_ingest_and_expand_at_query(self):
        blr = loc.normalize_location_fields(city="Bangalore", state="Karnataka", country="India")
        self.assertEqual(blr["city"], "Bengaluru")
        self.assertEqual(blr["metro_areas"], ["Bengaluru Metropolitan Area"])

        muc = loc.normalize_location_fields(city="München", state="Bavaria", country="Germany")
        self.assertEqual(muc["city"], "Munich")
        self.assertEqual(muc["metro_areas"], ["Munich Metropolitan Area"])

        # Query-time equivalence group keeps both spellings so legacy cloud rows still match
        self.assertEqual(loc.expand_city_variants("Bangalore"), ["Bengaluru", "Bangalore"])
        self.assertEqual(loc.expand_city_variants("Bengaluru"), ["Bengaluru", "Bangalore"])
        self.assertEqual(loc.expand_city_variants("München"), ["Munich", "München", "Muenchen"])
        # Exact-string dedup preserves accent/spelling variants for exact In filters
        self.assertEqual(loc.expand_city_variants("Zürich"), ["Zurich", "Zürich"])
        self.assertEqual(loc.expand_city_variants("New York City"), ["New York", "New York City"])
        self.assertEqual(loc.expand_city_variants("SF"), ["San Francisco"])
        # Country-scoped: Bangalore in US is NOT rewritten to Bengaluru
        self.assertEqual(loc.expand_city_variants("Bangalore", country="United States"), ["Bangalore"])

        # expand_metro_variants preserves non-lowercase caller spellings (never drops legacy rows)
        self.assertEqual(
            loc.expand_metro_variants("San Juan metropolitan area"),
            ["San Juan Metropolitan Area", "San Juan metropolitan area"],
        )
        self.assertEqual(
            loc.expand_metro_variants("Zürich Metropolitan Area"),
            ["Zurich Metropolitan Area", "Zürich Metropolitan Area"],
        )
        self.assertEqual(
            loc.expand_metro_variants("Greater Boston"),
            ["Boston Metropolitan Area", "Greater Boston"],
        )
        # Delimiter-bounded metro matching rejects prefix junk like 'Waco Area Chamber'
        self.assertEqual(loc.normalize_location_fields(location_raw="Waco Area Chamber")["metro_areas"], [])
        self.assertEqual(
            loc.normalize_location_fields(location_raw="Greater Oxford Area, United Kingdom")["metro_areas"],
            ["Greater Oxford Area"],
        )

    def test_city_plus_latam_stays_or_in_search_common(self):
        sys.path.insert(0, str(ROOT / "packs/search/primitives/lib"))
        sys.path.insert(0, str(ROOT / "packs/search/primitives/shared"))
        import search_common  # type: ignore[import-not-found]

        flt = search_common.filters_from_role_payload({
            "cities": ["Miami"],
            "macro_regions": ["LATAM"],
        })
        self.assertIsNotNone(flt)
        assert flt is not None
        self.assertEqual(flt[0], "Or")
        clause_fields = {c[0] for c in flt[1]}
        self.assertEqual(clause_fields, {"city", "country"})

    def test_folded_city_overrides_are_case_insensitive(self):
        out = loc.normalize_location_fields(city="york", state="new york", country="United States")
        self.assertEqual(out["city"], "New York")
        self.assertEqual(out["metro_areas"], ["New York Metropolitan Area"])

    def test_mapping_self_consistency_and_csv_validation(self):
        raw = json.loads(loc.read_location_data_text("location_normalization_map.json"))
        self.assertNotIn("state_expansions", raw)

        # Every metro_to_city entry must declare an explicit canonical 'metro', and
        # ingest + query vocabulary must agree on all 157 entries verbatim.
        vocab = loc.metro_vocabulary()
        for mk, fix in raw["metro_to_city"].items():
            explicit_metro = fix.get("metro", "")
            self.assertTrue(explicit_metro, f"metro_to_city[{mk!r}] missing explicit 'metro'")
            self.assertEqual(
                vocab.get(loc.fold_location(mk)),
                explicit_metro,
                f"query vocab disagrees with metro_to_city[{mk!r}]['metro']",
            )
            out_metro = loc.normalize_location_fields(location_raw=mk)
            self.assertIn(explicit_metro, out_metro["metro_areas"])
            out_city = loc.normalize_location_fields(
                city=fix.get("city", ""),
                state=fix.get("state", ""),
                country=fix.get("country", ""),
            )
            if out_city["metro_areas"]:
                self.assertIn(
                    out_city["metro_areas"][0],
                    out_metro["metro_areas"],
                    f"metro_to_city[{mk!r}] produced {out_metro['metro_areas']}, expected {out_city['metro_areas'][0]!r}",
                )

        # No fold collisions in location_raw_overrides
        seen_lro: dict[str, str] = {}
        for k in raw["location_raw_overrides"]:
            fk = loc.fold_location(k)
            self.assertNotIn(fk, seen_lro, f"Fold collision in location_raw_overrides: {seen_lro.get(fk)!r} vs {k!r}")
            seen_lro[fk] = k

        # Every legacy_metro_spellings key and value must resolve to the canonical key
        for canonical, variants in raw.get("legacy_metro_spellings", {}).items():
            self.assertEqual(loc.resolve_metro_alias(canonical), canonical)
            for variant in variants:
                self.assertEqual(
                    loc.resolve_metro_alias(variant),
                    canonical,
                    f"legacy_metro_spellings[{canonical!r}] variant {variant!r} resolved to {loc.resolve_metro_alias(variant)!r}",
                )

        # Every region_aliases country must exist in country_macro_region.csv
        csv_countries = {
            row["country_name"].strip()
            for row in csv.DictReader(io.StringIO(loc.read_location_data_text("country_macro_region.csv")))
            if row.get("country_name")
        }
        latam = raw["region_aliases"]["country_groups"]["LATAM"]
        self.assertEqual(len(latam), 21)
        for country in latam:
            self.assertIn(country, csv_countries, f"LATAM country {country!r} missing from CSV")

    def test_core_location_module_is_stdlib_only(self):
        src = (ROOT / "packs/search/core/location.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        stdlib = set(sys.stdlib_module_names)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    self.assertIn(top, stdlib, f"Non-stdlib import in core/location.py: {top}")
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                top = node.module.split(".")[0]
                self.assertIn(top, stdlib, f"Non-stdlib import in core/location.py: {top}")

    def test_search_core_wheel_installs_isolated_and_loads_location_data(self):
        """Build powerpacks-search-core wheel, install into isolated dir, and load both data files."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            wheel_dir = tmp_path / "dist"
            install_dir = tmp_path / "site"
            wheel_dir.mkdir()
            install_dir.mkdir()
            build = subprocess.run(
                ["uv", "build", "--wheel", "--out-dir", str(wheel_dir), str(ROOT / "packages/search-core")],
                capture_output=True,
                text=True,
            )
            self.assertEqual(build.returncode, 0, f"uv build failed: {build.stderr}")
            wheels = list(wheel_dir.glob("powerpacks_search_core-*.whl"))
            self.assertEqual(len(wheels), 1, f"Expected 1 wheel, got {wheels}")

            # Extract wheel directly into isolated site dir and run python -I (isolated mode)
            import zipfile
            with zipfile.ZipFile(wheels[0]) as zf:
                zf.extractall(install_dir)

            probe = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-c",
                    (
                        f"import sys; sys.path.insert(0, {str(install_dir)!r}); "
                        "from packs.search.core.location import normalize_location_fields, expand_region_alias, expand_city_variants; "
                        "r = normalize_location_fields(city='London', state='England', country='UK'); "
                        "assert r['metro_areas'] == ['London Metropolitan Area'], r; "
                        "assert r['macro_region'] == 'Western Europe', r; "
                        "assert len(expand_region_alias('LATAM')[1]) == 21; "
                        "assert expand_city_variants('Bangalore') == ['Bengaluru', 'Bangalore']; "
                        "assert normalize_location_fields(city='Aliso Viejo', state='California', country='US')['metro_areas'] == ['Los Angeles Metropolitan Area']; "
                        "assert normalize_location_fields(city='Clemmons', state='North Carolina', country='US')['metro_areas'] == ['Winston-Salem Metropolitan Area']; "
                        "assert normalize_location_fields(city='Hilo', state='Hawaii', country='US')['metro_areas'] == []; "
                        "assert normalize_location_fields(city='Chiang Mai', state='', country='Thailand')['metro_areas'] == []; "
                        "print('WHEEL_OK')"
                    ),
                ],
                cwd=tmp,
                capture_output=True,
                text=True,
            )
            self.assertEqual(probe.returncode, 0, f"Isolated wheel probe failed: {probe.stderr}")
            self.assertIn("WHEEL_OK", probe.stdout)

    def test_state_granularity_and_location_prompt_rule_3(self):
        from packs.search.primitives.expand_search_request import parallel_extractors

        for query, loc_in, expected in (
            ("based in California", {"states": ["California"], "countries": ["United States"]}, {"states": ["California"]}),
            ("help us find engineers in California", {"states": ["California"], "countries": ["United States"]}, {"states": ["California"]}),
            ("California or Canada", {"states": ["California"], "countries": ["Canada"]}, {"states": ["California"], "countries": ["Canada"]}),
            ("Ontario or CAN", {"states": ["Ontario"], "countries": ["Canada"]}, {"states": ["Ontario"], "countries": ["Canada"]}),
            ("can you find engineers in Ontario", {"states": ["Ontario"], "countries": ["Canada"]}, {"states": ["Ontario"]}),
            ("California or LATAM", {"states": ["California"], "macro_regions": ["Americas"]}, {"states": ["California"], "macro_regions": ["Americas"]}),
            ("California or Latin America", {"states": ["California"], "macro_regions": ["Americas"]}, {"states": ["California"], "macro_regions": ["Americas"]}),
            ("engineers in California or US", {"states": ["California"], "countries": ["United States"]}, {"states": ["California"], "countries": ["United States"]}),
            ("California or us", {"states": ["California"], "countries": ["United States"]}, {"states": ["California"], "countries": ["United States"]}),
            ("California or u.s.", {"states": ["California"], "countries": ["United States"]}, {"states": ["California"], "countries": ["United States"]}),
            ("California or usa", {"states": ["California"], "countries": ["United States"]}, {"states": ["California"], "countries": ["United States"]}),
            ("England or uk", {"states": ["England"], "countries": ["United Kingdom"]}, {"states": ["England"], "countries": ["United Kingdom"]}),
            ("engineers in Georgia, US", {"states": ["Georgia"], "countries": ["United States"]}, {"states": ["Georgia"], "countries": ["United States"]}),
        ):
            with self.subTest(query=query):
                self.assertEqual(parallel_extractors._merge({}, {}, loc_in, {}, {}, {}, {}, query), expected)
        for raw, expected in (
            ({"states": ["CA"], "countries": ["US"], "macro_regions": ["Americas"]}, {"states": ["California"]}),
            ({"states": ["Ontario"], "countries": ["Canada"]}, {"states": ["Ontario"]}),
            ({"states": ["WA"], "countries": ["United States"]}, {"states": ["Washington"]}),
            ({"states": ["WA"], "countries": ["Australia"]}, {"states": ["Western Australia"]}),
            ({"states": ["GA"], "countries": ["US"], "macro_regions": ["Americas"]}, {"states": ["Georgia"], "countries": ["United States"]}),
            ({"states": ["VIC"], "countries": ["Australia"]}, {"states": ["Victoria"], "countries": ["Australia"]}),
            ({"states": ["California"], "countries": ["United States", "Canada"]}, {"states": ["California"], "countries": ["Canada"]}),
            ({"states": ["Texas"], "macro_regions": ["Western Europe", "Eurasia"]}, {"states": ["Texas"], "macro_regions": ["Western Europe", "Eurasia"]}),
            ({"company_states": ["California"], "company_countries": ["United States"]}, {"company_states": ["California"], "company_countries": ["United States"]}),
        ):
            with self.subTest(raw=raw):
                flt = dict(raw)
                parallel_extractors._apply_extracted_location_granularity(flt)
                self.assertEqual(flt, expected)
        prompt = (ROOT / "packs/search/primitives/expand_search_request/prompts/location.txt").read_text(encoding="utf-8")
        for present in ('states: ["California"], countries: []', 'states: ["Ontario"], countries: []', 'states: ["California"], countries: ["Canada"]', 'states: ["Georgia"], countries: ["United States"]', 'states: ["Victoria"], countries: ["Australia"]'):
            self.assertIn(present, prompt)
        for absent in ('states: ["California"], countries: ["United States"]', 'states: ["Ontario"], countries: ["Canada"]'):
            self.assertNotIn(absent, prompt)

    def test_empty_state_city_split_literal_metros_country_junk_and_expanded_metros(self):
        # Empty-state trailing ", <state>" splitting recovers Culver City -> LA metro
        cc = loc.normalize_location_fields(city="Culver City, California", state="", country="United States")
        self.assertEqual(cc["city"], "Culver City")
        self.assertEqual(cc["state"], "California")
        self.assertEqual(cc["metro_areas"], ["Los Angeles Metropolitan Area"])

        amh = loc.normalize_location_fields(city="Amherst, Massachusetts", state="", country="United States")
        self.assertEqual(amh["city"], "Amherst")
        self.assertEqual(amh["state"], "Massachusetts")

        # Literal canonical metro strings stored in city resolve cleanly
        det = loc.normalize_location_fields(city="Detroit Metropolitan Area", state="", country="United States")
        self.assertEqual(det["metro_areas"], ["Detroit Metropolitan Area"])
        nash = loc.normalize_location_fields(city="Nashville Metropolitan Area", state="", country="United States")
        self.assertEqual(nash["metro_areas"], ["Nashville Metropolitan Area"])

        # Country-as-city junk clears city while city-states are preserved
        us_junk = loc.normalize_location_fields(city="United States", state="", country="United States")
        self.assertEqual(us_junk["city"], "")
        sg = loc.normalize_location_fields(city="Singapore", state="", country="Singapore")
        self.assertEqual(sg["city"], "Singapore")
        self.assertEqual(sg["metro_areas"], ["Singapore Metropolitan Area"])

        # Expanded major world & US cities/suburbs resolve to canonical metros
        for kwargs, expected_metro in (
            ({"city": "Dubai", "state": "", "country": "United Arab Emirates"}, "Dubai Metropolitan Area"),
            ({"city": "Paris", "state": "Île-de-France", "country": "France"}, "Paris Metropolitan Area"),
            ({"city": "Toronto", "state": "Ontario", "country": "Canada"}, "Toronto Metropolitan Area"),
            ({"city": "Houston", "state": "Texas", "country": "United States"}, "Houston Metropolitan Area"),
            ({"city": "Salt Lake City", "state": "Utah", "country": "United States"}, "Salt Lake City Metropolitan Area"),
            ({"city": "Mumbai", "state": "Maharashtra", "country": "India"}, "Mumbai Metropolitan Area"),
            ({"city": "Berlin", "state": "Berlin", "country": "Germany"}, "Berlin Metropolitan Area"),
            ({"city": "Bellevue", "state": "Washington", "country": "United States"}, "Seattle Metropolitan Area"),
            ({"city": "Arlington", "state": "Virginia", "country": "United States"}, "Washington D.C. Metropolitan Area"),
            ({"city": "Greenwich", "state": "Connecticut", "country": "United States"}, "New York Metropolitan Area"),
            ({"city": "Burlingame", "state": "California", "country": "United States"}, "San Francisco Bay Area"),
            ({"city": "Miami Beach", "state": "Florida", "country": "United States"}, "Miami Metropolitan Area"),
        ):
            with self.subTest(kwargs=kwargs):
                out = loc.normalize_location_fields(**kwargs)
                self.assertIn(expected_metro, out["metro_areas"])

        # Coverage tracking distinguishes mapped, verified non-metro, and unseen cities
        self.assertFalse(loc.is_unmapped_city("Burlingame", "California", "United States"))
        self.assertFalse(loc.is_unmapped_city("Portland", "Maine", "United States"))
        self.assertTrue(loc.is_unmapped_city("Atlantisville", "Oregon", "United States"))

    def test_canonical_geo_map_blocks_stretches_collisions_and_fixes_bad_inputs(self):
        # 1. Zero PII / LLM prose / oversized keys in location_normalization_map.json
        raw = json.loads(loc.read_location_data_text("location_normalization_map.json"))
        forbidden = ("linkedin", "cluster", "candidate cities", "most likely", "http", "office ", ";")
        for section in ("city_to_metro", "no_metro_cities", "city_overrides"):
            entries = raw.get(section) or {}
            keys = entries.keys() if isinstance(entries, dict) else entries
            for key in keys:
                k_low = str(key).lower()
                self.assertLessEqual(len(k_low), 65, f"Oversized key in {section}: {key!r}")
                for bad in forbidden:
                    self.assertNotIn(bad, k_low, f"Forbidden token {bad!r} in {section}: {key!r}")

        # 2. Extreme distance stretches stay unmapped (never forced into distant big metros)
        for city, state, country in (
            ("Hilo", "Hawaii", "United States"),
            ("Kahului", "Hawaii", "United States"),
            ("Juneau", "Alaska", "United States"),
            ("Fairbanks", "Alaska", "United States"),
            ("Roswell", "New Mexico", "United States"),
            ("Lewes", "Delaware", "United States"),
            ("Chiang Mai", "", "Thailand"),
            ("Baguio", "", "Philippines"),
            ("Cagayan de Oro", "", "Philippines"),
            ("Medellín", "", "Colombia"),
            ("Kaohsiung", "", "Taiwan"),
            ("Córdoba", "", "Argentina"),
            ("Odense", "", "Denmark"),
        ):
            with self.subTest(stretch=(city, state, country)):
                out = loc.normalize_location_fields(city=city, state=state, country=country)
                self.assertEqual(out["metro_areas"], [], f"Expected no metro stretch for {(city, state, country)}, got {out}")

        # 3. Cross-country metro buckets never collide
        self.assertEqual(
            loc.normalize_location_fields(city="Athens", state="Attica", country="Greece")["metro_areas"],
            ["Athens Metropolitan Area"],
        )
        self.assertEqual(
            loc.normalize_location_fields(city="Athens", state="Georgia", country="United States")["metro_areas"],
            [],
        )
        self.assertEqual(
            loc.normalize_location_fields(city="Birmingham", state="Alabama", country="United States")["metro_areas"],
            ["Birmingham Metropolitan Area"],
        )
        self.assertEqual(
            loc.normalize_location_fields(city="Birmingham", state="England", country="United Kingdom")["metro_areas"],
            ["West Midlands Metropolitan Area"],
        )
        self.assertEqual(
            loc.normalize_location_fields(city="Hamilton", state="Ontario", country="Canada")["metro_areas"],
            ["Hamilton Metropolitan Area"],
        )
        self.assertEqual(
            loc.normalize_location_fields(city="Hamilton", state="Waikato", country="New Zealand")["metro_areas"],
            [],
        )
        self.assertEqual(
            loc.normalize_location_fields(city="Pasadena", state="", country="United States")["metro_areas"],
            [],
        )
        self.assertEqual(
            loc.normalize_location_fields(city="Pasadena", state="California", country="United States")["metro_areas"],
            ["Los Angeles Metropolitan Area"],
        )
        self.assertEqual(
            loc.normalize_location_fields(city="Pasadena", state="Texas", country="United States")["metro_areas"],
            ["Houston Metropolitan Area"],
        )

        # 4. Wrong-metro bugs fixed to exact canonical metro
        for kwargs, expected in (
            ({"city": "Aliso Viejo", "state": "California", "country": "United States"}, "Los Angeles Metropolitan Area"),
            ({"city": "Claremont", "state": "California", "country": "United States"}, "Los Angeles Metropolitan Area"),
            ({"city": "Clemmons", "state": "North Carolina", "country": "United States"}, "Winston-Salem Metropolitan Area"),
            ({"city": "Leiden", "state": "South Holland", "country": "Netherlands"}, "Rotterdam-The Hague Metropolitan Area"),
            ({"city": "Westborough", "state": "Massachusetts", "country": "United States"}, "Worcester Metropolitan Area"),
            ({"city": "Bethesda", "state": "Maryland", "country": "United States"}, "Washington D.C. Metropolitan Area"),
            ({"city": "Henderson", "state": "Nevada", "country": "United States"}, "Las Vegas Metropolitan Area"),
            ({"city": "Bloomington", "state": "Minnesota", "country": "United States"}, "Minneapolis-Saint Paul Metropolitan Area"),
            ({"city": "Spring", "state": "Texas", "country": "United States"}, "Houston Metropolitan Area"),
            ({"city": "Kenosha", "state": "Wisconsin", "country": "United States"}, "Chicago Metropolitan Area"),
            ({"city": "Tel Aviv District", "state": "", "country": "Israel"}, "Tel Aviv Metropolitan Area"),
            ({"city": "National Capital Region", "state": "", "country": "Philippines"}, "Manila Metropolitan Area"),
            ({"city": "San Diego County", "state": "California", "country": "United States"}, "San Diego Metropolitan Area"),
            ({"city": "İstanbul", "state": "İstanbul", "country": "Türkiye"}, "Istanbul Metropolitan Area"),
            ({"city": "Ra\u2018ananna", "state": "Central", "country": "Israel"}, "Tel Aviv Metropolitan Area"),
        ):
            with self.subTest(fixed=kwargs):
                out = loc.normalize_location_fields(**kwargs)
                self.assertEqual(out["metro_areas"], [expected])

        # 5. Bad-input data hygiene (truncations, boroughs, typos, ZIPs, dirty provinces, junk)
        for kwargs, exp_city, exp_state, exp_country, exp_metro in (
            ({"city": "York", "state": "NY", "country": "US"}, "New York", "New York", "United States", ["New York Metropolitan Area"]),
            ({"city": "Francisco", "state": "CA", "country": "US"}, "San Francisco", "California", "United States", ["San Francisco Bay Area"]),
            ({"city": "Angeles", "state": "CA", "country": "US"}, "Los Angeles", "California", "United States", ["Los Angeles Metropolitan Area"]),
            ({"city": "Diego", "state": "CA", "country": "US"}, "San Diego", "California", "United States", ["San Diego Metropolitan Area"]),
            ({"city": "Queens", "state": "New York", "country": "United States"}, "Queens", "New York", "United States", ["New York Metropolitan Area"]),
            ({"city": "Bronx", "state": "New York", "country": "United States"}, "Bronx", "New York", "United States", ["New York Metropolitan Area"]),
            ({"city": "Manhattan", "state": "New York", "country": "United States"}, "Manhattan", "New York", "United States", ["New York Metropolitan Area"]),
            ({"city": "Orange County", "state": "California", "country": "United States"}, "Orange County", "California", "United States", ["Los Angeles Metropolitan Area"]),
            ({"city": "San Francisco", "state": "CA 94107", "country": "United States"}, "San Francisco", "California", "United States", ["San Francisco Bay Area"]),
            ({"city": "San Francisco", "state": "Californa", "country": "United States"}, "San Francisco", "California", "United States", ["San Francisco Bay Area"]),
            ({"city": "San Francisco", "state": "California", "country": "United Kingdom"}, "San Francisco", "California", "United States", ["San Francisco Bay Area"]),
            ({"city": "New York", "state": "New York", "country": "India"}, "New York", "New York", "United States", ["New York Metropolitan Area"]),
            ({"city": "Edinburgh", "state": "Edinburgh, City of", "country": "United Kingdom"}, "Edinburgh", "Edinburgh, City of", "United Kingdom", ["Edinburgh Metropolitan Area"]),
            ({"city": "Buenos Aires", "state": "Buenos Aires, Ciudad Autónoma de", "country": "Argentina"}, "Buenos Aires", "Buenos Aires, Ciudad Autónoma de", "Argentina", ["Buenos Aires Metropolitan Area"]),
            ({"city": "United States", "state": "Karnataka", "country": "India"}, "", "Karnataka", "India", []),
            ({"city": "California", "state": "", "country": "United States"}, "", "California", "United States", []),
        ):
            with self.subTest(bad_input=kwargs):
                out = loc.normalize_location_fields(**kwargs)
                self.assertEqual(out["city"], exp_city)
                self.assertEqual(out["state"], exp_state)
                self.assertEqual(out["country"], exp_country)
                self.assertEqual(out["metro_areas"], exp_metro)

        # LLM disambiguation prose is cleared safely instead of leaking
        prose = loc.normalize_location_fields(
            city="Most likely: Melbourne (if the sample linkedin profile is the match) other candidate cities: York, SF",
            state="",
            country="Most likely Australia for the sample cluster; other candidate locations: United Kingdom and United States",
        )
        self.assertEqual(prose["city"], "")
        self.assertEqual(prose["country"], "")
        self.assertEqual(prose["metro_areas"], [])


if __name__ == "__main__":
    unittest.main()
