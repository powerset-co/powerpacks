#!/usr/bin/env python3
"""Deterministically generate packs/search/core/data/location/geo_city_to_metro.json.gz
from official GeoNames cities500 + US Census OMB CBSA July 2023 delineation data.

Zero LLM calls, zero user data, zero third-party dependencies (stdlib only).

Usage:
    python3 scripts/build_canonical_geo_map.py --geo-dir /path/to/geo_sources

Expected files in --geo-dir:
    - cities500.txt           (https://download.geonames.org/export/dump/cities500.zip)
    - admin1CodesASCII.txt    (https://download.geonames.org/export/dump/admin1CodesASCII.txt)
    - countryInfo.txt         (https://download.geonames.org/export/dump/countryInfo.txt)
    - cbsa_2023.xlsx          (https://www2.census.gov/programs-surveys/metro-micro/geographies/reference-files/2023/delineation-files/list1_2023.xlsx)
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import re
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "packs/search/core/data/location/geo_city_to_metro.json.gz"

_LATIN_TRANSLIT = str.maketrans({
    "ø": "o", "ł": "l", "ß": "ss", "æ": "ae", "œ": "oe", "đ": "d", "ð": "d", "þ": "th",
    "ı": "i", "\u2018": "'", "\u2019": "'", "\u02bc": "'",
})

US_FIPS_TO_ABBREV = {
    "01": "AL", "02": "AK", "04": "AZ", "05": "AR", "06": "CA", "08": "CO", "09": "CT",
    "10": "DE", "11": "DC", "12": "FL", "13": "GA", "15": "HI", "16": "ID", "17": "IL",
    "18": "IN", "19": "IA", "20": "KS", "21": "KY", "22": "LA", "23": "ME", "24": "MD",
    "25": "MA", "26": "MI", "27": "MN", "28": "MS", "29": "MO", "30": "MT", "31": "NE",
    "32": "NV", "33": "NH", "34": "NJ", "35": "NM", "36": "NY", "37": "NC", "38": "ND",
    "39": "OH", "40": "OK", "41": "OR", "42": "PA", "44": "RI", "45": "SC", "46": "SD",
    "47": "TN", "48": "TX", "49": "UT", "50": "VT", "51": "VA", "53": "WA", "54": "WV",
    "55": "WI", "56": "WY", "72": "PR",
}

US_ABBREV_TO_FULL = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana",
    "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon",
    "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia",
    "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
    "PR": "Puerto Rico",
}

COUNTRY_NAME_FIX = {
    "Czech Republic": "Czechia",
    "Macao": "Macao",
    "Hong Kong": "Hong Kong",
    "Viet Nam": "Vietnam",
    "Korea, Republic of": "South Korea",
    "Russian Federation": "Russia",
    "United States": "United States",
    "United Kingdom": "United Kingdom",
    "Turkiye": "Turkey",
    "Türkiye": "Turkey",
    "Ivory Coast": "Côte d'Ivoire",
    "Palestinian Territory": "Palestine",
    "Taiwan": "Taiwan",
    "Puerto Rico": "Puerto Rico",
    "The Netherlands": "Netherlands",
}


def fold_location(value: str) -> str:
    text = (value or "").strip()
    if not text:
        return ""
    text = "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))
    text = text.translate(_LATIN_TRANSLIT)
    text = text.replace("\u2013", "-").replace("\u2014", "-").replace("\u2212", "-")
    text = text.replace(".", "")
    text = re.sub(r"[-/,]+", " ", text)
    text = re.sub(r"\bst\b", "saint", text)
    return " ".join(text.split())


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def load_geonames(geo_dir: Path):
    iso_to_country = {}
    for line in (geo_dir / "countryInfo.txt").read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) >= 5:
            iso2, name = parts[0].strip(), parts[4].strip()
            iso_to_country[iso2] = COUNTRY_NAME_FIX.get(name, name)

    admin1 = {}
    for line in (geo_dir / "admin1CodesASCII.txt").read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        parts = line.split("\t")
        if len(parts) >= 3:
            admin1[parts[0].strip()] = parts[2].strip()

    cities = []
    for line in (geo_dir / "cities500.txt").read_text(encoding="utf-8").splitlines():
        parts = line.split("\t")
        if len(parts) < 15:
            continue
        fclass = parts[6].strip()
        if fclass != "P":
            continue
        cc = parts[8].strip()
        a1 = parts[10].strip()
        a2 = parts[11].strip()
        pop = int(parts[14]) if parts[14].isdigit() else 0
        country_name = iso_to_country.get(cc, cc)
        if cc == "US":
            state_name = US_ABBREV_TO_FULL.get(a1, admin1.get(f"{cc}.{a1}", ""))
        elif cc == "PR":
            state_name = "Puerto Rico"
        else:
            state_name = admin1.get(f"{cc}.{a1}", "")
        cities.append({
            "gid": int(parts[0]),
            "name": parts[1].strip(),
            "asciiname": parts[2].strip(),
            "altnames": parts[3].strip(),
            "lat": float(parts[4]),
            "lon": float(parts[5]),
            "fcode": parts[7].strip(),
            "cc": cc,
            "a1": a1,
            "a2": a2,
            "pop": pop,
            "country": country_name,
            "state": state_name,
        })
    return iso_to_country, admin1, cities


def load_cbsa(geo_dir: Path):
    ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(geo_dir / "cbsa_2023.xlsx") as z:
        ss_root = ET.fromstring(z.read("xl/sharedStrings.xml"))
        strings = ["".join(t.text or "" for t in si.findall(".//s:t", ns)) for si in ss_root.findall("s:si", ns)]
        sheet_root = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
        rows = []
        for row in sheet_root.findall(".//s:sheetData/s:row", ns):
            vals = []
            for c in row.findall("s:c", ns):
                ref = c.attrib.get("r", "")
                col_letters = "".join(ch for ch in ref if ch.isalpha())
                col_idx = 0
                for ch in col_letters:
                    col_idx = col_idx * 26 + (ord(ch) - ord("A") + 1)
                while len(vals) < col_idx - 1:
                    vals.append("")
                v = c.find("s:v", ns)
                if v is None:
                    vals.append("")
                elif c.attrib.get("t") == "s":
                    vals.append(strings[int(v.text)])
                else:
                    vals.append(v.text or "")
            rows.append(vals)

    county_to_cbsa = {}
    for r in rows[3:]:
        if len(r) < 11 or not r[0].isdigit():
            continue
        cbsa_code, _, csa_code, cbsa_title, kind, _, csa_title, county_name, state_name, fips_st, fips_cty = r[:11]
        st_abbr = US_FIPS_TO_ABBREV.get(fips_st.zfill(2), "")
        cty3 = fips_cty.zfill(3)
        if not st_abbr:
            continue
        county_to_cbsa[(st_abbr, cty3)] = {
            "cbsa_code": cbsa_code,
            "cbsa_title": cbsa_title,
            "kind": kind,
            "csa_code": csa_code,
            "csa_title": csa_title,
            "county_name": county_name,
            "state_name": state_name,
        }
    return county_to_cbsa


# Authoritative 307 canonical metros -> (iso2, admin1_or_empty, core_city_name)
# Every single metro is pinned to ONE unambiguous country/region — zero cross-country collisions.
CANONICAL_METRO_ANCHORS: dict[str, tuple[str, str, str]] = {
    # --- United States & Puerto Rico ---
    "Akron Metropolitan Area": ("US", "OH", "Akron"),
    "Albuquerque Metropolitan Area": ("US", "NM", "Albuquerque"),
    "Allentown Metropolitan Area": ("US", "PA", "Allentown"),
    "Anchorage Metropolitan Area": ("US", "AK", "Anchorage"),
    "Ann Arbor Metropolitan Area": ("US", "MI", "Ann Arbor"),
    "Asheville Metropolitan Area": ("US", "NC", "Asheville"),
    "Atlanta Metropolitan Area": ("US", "GA", "Atlanta"),
    "Augusta Metropolitan Area": ("US", "GA", "Augusta"),
    "Austin Metropolitan Area": ("US", "TX", "Austin"),
    "Baltimore Metropolitan Area": ("US", "MD", "Baltimore"),
    "Barnstable Town Metropolitan Area": ("US", "MA", "Barnstable"),
    "Baton Rouge Metropolitan Area": ("US", "LA", "Baton Rouge"),
    "Beaumont-Port Arthur Area": ("US", "TX", "Beaumont"),
    "Bellingham Metropolitan Area": ("US", "WA", "Bellingham"),
    "Birmingham Metropolitan Area": ("US", "AL", "Birmingham"),
    "Bloomington Metropolitan Area": ("US", "IN", "Bloomington"),
    "Boise Metropolitan Area": ("US", "ID", "Boise"),
    "Boston Metropolitan Area": ("US", "MA", "Boston"),
    "Boulder Metropolitan Area": ("US", "CO", "Boulder"),
    "Bozeman Metropolitan Area": ("US", "MT", "Bozeman"),
    "Bridgeport Metropolitan Area": ("US", "CT", "Bridgeport"),
    "Buffalo Metropolitan Area": ("US", "NY", "Buffalo"),
    "Burlington Metropolitan Area": ("US", "VT", "Burlington"),
    "Cape Coral-Fort Myers Metropolitan Area": ("US", "FL", "Fort Myers"),
    "Cedar Rapids Metropolitan Area": ("US", "IA", "Cedar Rapids"),
    "Champaign-Urbana Metropolitan Area": ("US", "IL", "Champaign"),
    "Charleston Metropolitan Area": ("US", "SC", "Charleston"),
    "Charlotte Metropolitan Area": ("US", "NC", "Charlotte"),
    "Chicago Metropolitan Area": ("US", "IL", "Chicago"),
    "Cincinnati Metropolitan Area": ("US", "OH", "Cincinnati"),
    "Cleveland Metropolitan Area": ("US", "OH", "Cleveland"),
    "Colorado Springs Metropolitan Area": ("US", "CO", "Colorado Springs"),
    "Columbia Metropolitan Area": ("US", "SC", "Columbia"),
    "Columbus Metropolitan Area": ("US", "OH", "Columbus"),
    "Dallas-Fort Worth Metropolitan Area": ("US", "TX", "Dallas"),
    "Dayton Metropolitan Area": ("US", "OH", "Dayton"),
    "Denver Metropolitan Area": ("US", "CO", "Denver"),
    "Des Moines Metropolitan Area": ("US", "IA", "Des Moines"),
    "Detroit Metropolitan Area": ("US", "MI", "Detroit"),
    "Eugene Metropolitan Area": ("US", "OR", "Eugene"),
    "Fargo Metropolitan Area": ("US", "ND", "Fargo"),
    "Fayetteville Metropolitan Area": ("US", "AR", "Fayetteville"),
    "Flint Metropolitan Area": ("US", "MI", "Flint"),
    "Fort Collins Metropolitan Area": ("US", "CO", "Fort Collins"),
    "Fort Wayne Metropolitan Area": ("US", "IN", "Fort Wayne"),
    "Grand Rapids Metropolitan Area": ("US", "MI", "Grand Rapids"),
    "Greater Bend Area": ("US", "OR", "Bend"),
    "Greater Duluth Area": ("US", "MN", "Duluth"),
    "Green Bay Metropolitan Area": ("US", "WI", "Green Bay"),
    "Greensboro Metropolitan Area": ("US", "NC", "Greensboro"),
    "Greenville Metropolitan Area": ("US", "SC", "Greenville"),
    "Harrisburg Metropolitan Area": ("US", "PA", "Harrisburg"),
    "Hartford Metropolitan Area": ("US", "CT", "Hartford"),
    "Hilton Head Island Metropolitan Area": ("US", "SC", "Hilton Head Island"),
    "Honolulu Metropolitan Area": ("US", "HI", "Honolulu"),
    "Houston Metropolitan Area": ("US", "TX", "Houston"),
    "Huntsville Metropolitan Area": ("US", "AL", "Huntsville"),
    "Indianapolis Metropolitan Area": ("US", "IN", "Indianapolis"),
    "Jackson Hole Metropolitan Area": ("US", "WY", "Jackson"),
    "Jackson Metropolitan Area": ("US", "MS", "Jackson"),
    "Jacksonville Metropolitan Area": ("US", "FL", "Jacksonville"),
    "Kalamazoo Metropolitan Area": ("US", "MI", "Kalamazoo"),
    "Kansas City Metropolitan Area": ("US", "MO", "Kansas City"),
    "Knoxville Metropolitan Area": ("US", "TN", "Knoxville"),
    "Lafayette Metropolitan Area": ("US", "LA", "Lafayette"),
    "Lancaster Metropolitan Area": ("US", "PA", "Lancaster"),
    "Lansing Metropolitan Area": ("US", "MI", "Lansing"),
    "Las Vegas Metropolitan Area": ("US", "NV", "Las Vegas"),
    "Lexington Metropolitan Area": ("US", "KY", "Lexington"),
    "Lincoln Metropolitan Area": ("US", "NE", "Lincoln"),
    "Little Rock Metropolitan Area": ("US", "AR", "Little Rock"),
    "Logan Metropolitan Area": ("US", "UT", "Logan"),
    "Los Angeles Metropolitan Area": ("US", "CA", "Los Angeles"),
    "Louisville Metropolitan Area": ("US", "KY", "Louisville"),
    "Lubbock Metropolitan Area": ("US", "TX", "Lubbock"),
    "Madison Metropolitan Area": ("US", "WI", "Madison"),
    "Memphis Metropolitan Area": ("US", "TN", "Memphis"),
    "Miami Metropolitan Area": ("US", "FL", "Miami"),
    "Milwaukee Metropolitan Area": ("US", "WI", "Milwaukee"),
    "Minneapolis-Saint Paul Metropolitan Area": ("US", "MN", "Minneapolis"),
    "Monterey Metropolitan Area": ("US", "CA", "Monterey"),
    "Nashville Metropolitan Area": ("US", "TN", "Nashville"),
    "New Haven Metropolitan Area": ("US", "CT", "New Haven"),
    "New London Metropolitan Area": ("US", "CT", "New London"),
    "New Orleans Metropolitan Area": ("US", "LA", "New Orleans"),
    "New York Metropolitan Area": ("US", "NY", "New York City"),
    "Oklahoma City Metropolitan Area": ("US", "OK", "Oklahoma City"),
    "Omaha Metropolitan Area": ("US", "NE", "Omaha"),
    "Orlando Metropolitan Area": ("US", "FL", "Orlando"),
    "Oxnard Metropolitan Area": ("US", "CA", "Oxnard"),
    "Palm Bay Metropolitan Area": ("US", "FL", "Palm Bay"),
    "Pensacola Metropolitan Area": ("US", "FL", "Pensacola"),
    "Philadelphia Metropolitan Area": ("US", "PA", "Philadelphia"),
    "Phoenix Metropolitan Area": ("US", "AZ", "Phoenix"),
    "Pittsburgh Metropolitan Area": ("US", "PA", "Pittsburgh"),
    "Portland Metropolitan Area": ("US", "OR", "Portland"),
    "Providence Metropolitan Area": ("US", "RI", "Providence"),
    "Provo Metropolitan Area": ("US", "UT", "Provo"),
    "Raleigh-Durham Metropolitan Area": ("US", "NC", "Raleigh"),
    "Reno Metropolitan Area": ("US", "NV", "Reno"),
    "Richmond Metropolitan Area": ("US", "VA", "Richmond"),
    "Riverside Metropolitan Area": ("US", "CA", "Riverside"),
    "Rochester Metropolitan Area": ("US", "NY", "Rochester"),
    "Sacramento Metropolitan Area": ("US", "CA", "Sacramento"),
    "Salisbury Metropolitan Area": ("US", "MD", "Salisbury"),
    "Salt Lake City Metropolitan Area": ("US", "UT", "Salt Lake City"),
    "San Antonio Metropolitan Area": ("US", "TX", "San Antonio"),
    "San Diego Metropolitan Area": ("US", "CA", "San Diego"),
    "San Francisco Bay Area": ("US", "CA", "San Francisco"),
    "San Juan Metropolitan Area": ("PR", "", "San Juan"),
    "Santa Barbara Metropolitan Area": ("US", "CA", "Santa Barbara"),
    "Santa Cruz Metropolitan Area": ("US", "CA", "Santa Cruz"),
    "Santa Rosa Metropolitan Area": ("US", "CA", "Santa Rosa"),
    "Savannah Metropolitan Area": ("US", "GA", "Savannah"),
    "Seattle Metropolitan Area": ("US", "WA", "Seattle"),
    "Sebastian Metropolitan Area": ("US", "FL", "Vero Beach"),
    "Sioux Falls Metropolitan Area": ("US", "SD", "Sioux Falls"),
    "South Bend Metropolitan Area": ("US", "IN", "South Bend"),
    "Springfield Metropolitan Area": ("US", "MA", "Springfield"),
    "St. George Metropolitan Area": ("US", "UT", "Saint George"),
    "St. Louis Metropolitan Area": ("US", "MO", "St. Louis"),
    "State College Metropolitan Area": ("US", "PA", "State College"),
    "Tallahassee Metropolitan Area": ("US", "FL", "Tallahassee"),
    "Tampa Bay Metropolitan Area": ("US", "FL", "Tampa"),
    "Trenton Metropolitan Area": ("US", "NJ", "Trenton"),
    "Tucson Metropolitan Area": ("US", "AZ", "Tucson"),
    "Tulsa Metropolitan Area": ("US", "OK", "Tulsa"),
    "Virginia Beach Metropolitan Area": ("US", "VA", "Virginia Beach"),
    "Washington D.C. Metropolitan Area": ("US", "DC", "Washington"),
    "Wichita Metropolitan Area": ("US", "KS", "Wichita"),
    "Wilmington Metropolitan Area": ("US", "NC", "Wilmington"),
    "Winston-Salem Metropolitan Area": ("US", "NC", "Winston-Salem"),
    "Worcester Metropolitan Area": ("US", "MA", "Worcester"),
    "York Metropolitan Area": ("US", "PA", "York"),
    "Youngstown Metropolitan Area": ("US", "OH", "Youngstown"),
    # --- Canada ---
    "Calgary Metropolitan Area": ("CA", "", "Calgary"),
    "Edmonton Metropolitan Area": ("CA", "", "Edmonton"),
    "Halifax Metropolitan Area": ("CA", "", "Halifax"),
    "Hamilton Metropolitan Area": ("CA", "08", "Hamilton"),
    "Kelowna Metropolitan Area": ("CA", "", "Kelowna"),
    "Moncton Metropolitan Area": ("CA", "", "Moncton"),
    "Montreal Metropolitan Area": ("CA", "", "Montréal"),
    "Ottawa Metropolitan Area": ("CA", "", "Ottawa"),
    "Quebec City Metropolitan Area": ("CA", "", "Québec"),
    "Regina Metropolitan Area": ("CA", "", "Regina"),
    "Saint John Metropolitan Area": ("CA", "", "Saint John"),
    "Saskatoon Metropolitan Area": ("CA", "", "Saskatoon"),
    "Sherbrooke Metropolitan Area": ("CA", "", "Sherbrooke"),
    "Toronto Metropolitan Area": ("CA", "", "Toronto"),
    "Vancouver Metropolitan Area": ("CA", "", "Vancouver"),
    "Winnipeg Metropolitan Area": ("CA", "", "Winnipeg"),
    # --- United Kingdom & Ireland ---
    "Aberdeen Metropolitan Area": ("GB", "", "Aberdeen"),
    "Bath Metropolitan Area": ("GB", "", "Bath"),
    "Belfast Metropolitan Area": ("GB", "", "Belfast"),
    "Bournemouth Metropolitan Area": ("GB", "", "Bournemouth"),
    "Brighton Metropolitan Area": ("GB", "", "Brighton"),
    "Bristol Metropolitan Area": ("GB", "", "Bristol"),
    "Chester Metropolitan Area": ("GB", "", "Chester"),
    "Cork Metropolitan Area": ("IE", "", "Cork"),
    "Dublin Metropolitan Area": ("IE", "", "Dublin"),
    "Edinburgh Metropolitan Area": ("GB", "", "Edinburgh"),
    "Glasgow Metropolitan Area": ("GB", "", "Glasgow"),
    "Gloucester Metropolitan Area": ("GB", "", "Gloucester"),
    "Greater Cardiff Area": ("GB", "", "Cardiff"),
    "Leeds Metropolitan Area": ("GB", "", "Leeds"),
    "Leicester Metropolitan Area": ("GB", "", "Leicester"),
    "Liverpool Metropolitan Area": ("GB", "", "Liverpool"),
    "London Metropolitan Area": ("GB", "", "London"),
    "Manchester Metropolitan Area": ("GB", "", "Manchester"),
    "Northampton Metropolitan Area": ("GB", "", "Northampton"),
    "Nottingham Metropolitan Area": ("GB", "", "Nottingham"),
    "Greater Oxford Area": ("GB", "", "Oxford"),
    "Portsmouth Metropolitan Area": ("GB", "", "Portsmouth"),
    "Reading Metropolitan Area": ("GB", "", "Reading"),
    "Sheffield Metropolitan Area": ("GB", "", "Sheffield"),
    "Southampton Metropolitan Area": ("GB", "", "Southampton"),
    "West Midlands Metropolitan Area": ("GB", "", "Birmingham"),
    # --- Europe ---
    "Aachen Metropolitan Area": ("DE", "", "Aachen"),
    "Aarhus Metropolitan Area": ("DK", "", "Aarhus"),
    "Amsterdam Metropolitan Area": ("NL", "", "Amsterdam"),
    "Annecy Metropolitan Area": ("FR", "", "Annecy"),
    "Antwerp Metropolitan Area": ("BE", "", "Antwerp"),
    "Athens Metropolitan Area": ("GR", "", "Athens"),
    "Augsburg Metropolitan Area": ("DE", "", "Augsburg"),
    "Avignon Metropolitan Area": ("FR", "", "Avignon"),
    "Barcelona Metropolitan Area": ("ES", "", "Barcelona"),
    "Basel Metropolitan Area": ("CH", "", "Basel"),
    "Berlin Metropolitan Area": ("DE", "", "Berlin"),
    "Bologna Metropolitan Area": ("IT", "", "Bologna"),
    "Bonn Metropolitan Area": ("DE", "", "Bonn"),
    "Bordeaux Metropolitan Area": ("FR", "", "Bordeaux"),
    "Breda Metropolitan Area": ("NL", "", "Breda"),
    "Bremen Metropolitan Area": ("DE", "", "Bremen"),
    "Brussels Metropolitan Area": ("BE", "", "Brussels"),
    "Budapest Metropolitan Area": ("HU", "", "Budapest"),
    "Cologne Metropolitan Area": ("DE", "", "Cologne"),
    "Copenhagen Metropolitan Area": ("DK", "", "Copenhagen"),
    "Düsseldorf Metropolitan Area": ("DE", "", "Düsseldorf"),
    "Eindhoven Metropolitan Area": ("NL", "", "Eindhoven"),
    "Florence Metropolitan Area": ("IT", "", "Florence"),
    "Frankfurt Rhine-Main Metropolitan Area": ("DE", "", "Frankfurt am Main"),
    "Geneva Metropolitan Area": ("CH", "", "Genève"),
    "Ghent Metropolitan Area": ("BE", "", "Ghent"),
    "Gothenburg Metropolitan Area": ("SE", "", "Gothenburg"),
    "Greater Angers Area": ("FR", "", "Angers"),
    "Greater Málaga Metropolitan Area": ("ES", "", "Málaga"),
    "Greater Palma de Mallorca Metropolitan Area": ("ES", "", "Palma"),
    "Greater Trieste Metropolitan Area": ("IT", "", "Trieste"),
    "Greater Turin Metropolitan Area": ("IT", "", "Turin"),
    "Greater Uppsala Metropolitan Area": ("SE", "", "Uppsala"),
    "Grenoble Metropolitan Area": ("FR", "", "Grenoble"),
    "Hamburg Metropolitan Area": ("DE", "", "Hamburg"),
    "Hanover Metropolitan Area": ("DE", "", "Hanover"),
    "Helsinki Metropolitan Area": ("FI", "", "Helsinki"),
    "Istanbul Metropolitan Area": ("TR", "", "Istanbul"),
    "Karlsruhe Metropolitan Area": ("DE", "", "Karlsruhe"),
    "Kortrijk Metropolitan Area": ("BE", "", "Kortrijk"),
    "Kraków Metropolitan Area": ("PL", "", "Kraków"),
    "Kyiv Metropolitan Area": ("UA", "", "Kyiv"),
    "Lausanne Metropolitan Area": ("CH", "", "Lausanne"),
    "Leipzig Metropolitan Area": ("DE", "", "Leipzig"),
    "Leuven Metropolitan Area": ("BE", "", "Leuven"),
    "Lille Metropolitan Area": ("FR", "", "Lille"),
    "Limassol Metropolitan Area": ("CY", "", "Limassol"),
    "Linz Metropolitan Area": ("AT", "", "Linz"),
    "Lisbon Metropolitan Area": ("PT", "", "Lisbon"),
    "Luxembourg City Metropolitan Area": ("LU", "", "Luxembourg"),
    "Lyon Metropolitan Area": ("FR", "", "Lyon"),
    "Maastricht Metropolitan Area": ("NL", "", "Maastricht"),
    "Madrid Metropolitan Area": ("ES", "", "Madrid"),
    "Malmö Metropolitan Area": ("SE", "", "Malmö"),
    "Marseille Metropolitan Area": ("FR", "", "Marseille"),
    "Milan Metropolitan Area": ("IT", "", "Milan"),
    "Montpellier Metropolitan Area": ("FR", "", "Montpellier"),
    "Moscow Metropolitan Area": ("RU", "", "Moscow"),
    "Munich Metropolitan Area": ("DE", "", "Munich"),
    "Nantes Metropolitan Area": ("FR", "", "Nantes"),
    "Nice Metropolitan Area": ("FR", "", "Nice"),
    "Nuremberg Metropolitan Area": ("DE", "", "Nuremberg"),
    "Oslo Metropolitan Area": ("NO", "", "Oslo"),
    "Paris Metropolitan Area": ("FR", "", "Paris"),
    "Prague Metropolitan Area": ("CZ", "", "Prague"),
    "Rome Metropolitan Area": ("IT", "", "Rome"),
    "Rotterdam-The Hague Metropolitan Area": ("NL", "", "Rotterdam"),
    "Ruhr Metropolitan Area": ("DE", "", "Essen"),
    "Saarbrücken Metropolitan Area": ("DE", "", "Saarbrücken"),
    "Sofia Metropolitan Area": ("BG", "", "Sofia"),
    "Stockholm Metropolitan Area": ("SE", "", "Stockholm"),
    "Strasbourg Metropolitan Area": ("FR", "", "Strasbourg"),
    "Stuttgart Metropolitan Area": ("DE", "", "Stuttgart"),
    "Tallinn Metropolitan Area": ("EE", "", "Tallinn"),
    "Toulouse Metropolitan Area": ("FR", "", "Toulouse"),
    "Utrecht Metropolitan Area": ("NL", "", "Utrecht"),
    "Valencia Metropolitan Area": ("ES", "", "Valencia"),
    "Vienna Metropolitan Area": ("AT", "", "Vienna"),
    "Vilnius Metropolitan Area": ("LT", "", "Vilnius"),
    "Warsaw Metropolitan Area": ("PL", "", "Warsaw"),
    "Wroclaw Metropolitan Area": ("PL", "", "Wrocław"),
    "Zurich Metropolitan Area": ("CH", "", "Zürich"),
    "s-Hertogenbosch Metropolitan Area": ("NL", "", "'s-Hertogenbosch"),
    # --- Middle East & Africa ---
    "Cape Town Metropolitan Area": ("ZA", "", "Cape Town"),
    "Dubai Metropolitan Area": ("AE", "", "Dubai"),
    "Haifa Metropolitan Area": ("IL", "", "Haifa"),
    "Jerusalem Metropolitan Area": ("IL", "", "Jerusalem"),
    "Johannesburg Metropolitan Area": ("ZA", "", "Johannesburg"),
    "Kuwait City Metropolitan Area": ("KW", "", "Kuwait City"),
    "Lagos Metropolitan Area": ("NG", "", "Lagos"),
    "Nairobi Metropolitan Area": ("KE", "", "Nairobi"),
    "Riyadh Metropolitan Area": ("SA", "", "Riyadh"),
    "Tel Aviv Metropolitan Area": ("IL", "", "Tel Aviv"),
    # --- APAC ---
    "Adelaide Metropolitan Area": ("AU", "", "Adelaide"),
    "Auckland Metropolitan Area": ("NZ", "", "Auckland"),
    "Bangkok Metropolitan Area": ("TH", "", "Bangkok"),
    "Beijing Metropolitan Area": ("CN", "", "Beijing"),
    "Bengaluru Metropolitan Area": ("IN", "", "Bengaluru"),
    "Brisbane Metropolitan Area": ("AU", "", "Brisbane"),
    "Canberra Metropolitan Area": ("AU", "", "Canberra"),
    "Chennai Metropolitan Area": ("IN", "", "Chennai"),
    "Christchurch Metropolitan Area": ("NZ", "", "Christchurch"),
    "Delhi Metropolitan Area": ("IN", "", "Delhi"),
    "Gold Coast Metropolitan Area": ("AU", "", "Gold Coast"),
    "Ho Chi Minh City Metropolitan Area": ("VN", "", "Ho Chi Minh City"),
    "Hong Kong Metropolitan Area": ("HK", "", "Hong Kong"),
    "Hyderabad Metropolitan Area": ("IN", "", "Hyderabad"),
    "Jakarta Metropolitan Area": ("ID", "", "Jakarta"),
    "Kuala Lumpur Metropolitan Area": ("MY", "", "Kuala Lumpur"),
    "Manila Metropolitan Area": ("PH", "", "Manila"),
    "Melbourne Metropolitan Area": ("AU", "", "Melbourne"),
    "Mumbai Metropolitan Area": ("IN", "", "Mumbai"),
    "Perth Metropolitan Area": ("AU", "", "Perth"),
    "Seoul Metropolitan Area": ("KR", "", "Seoul"),
    "Shanghai Metropolitan Area": ("CN", "", "Shanghai"),
    "Shenzhen Metropolitan Area": ("CN", "", "Shenzhen"),
    "Singapore Metropolitan Area": ("SG", "", "Singapore"),
    "Sydney Metropolitan Area": ("AU", "", "Sydney"),
    "Taipei Metropolitan Area": ("TW", "", "Taipei"),
    "Tokyo Metropolitan Area": ("JP", "", "Tokyo"),
    "Wellington Metropolitan Area": ("NZ", "", "Wellington"),
    # --- Latin America ---
    "Belo Horizonte Metropolitan Area": ("BR", "", "Belo Horizonte"),
    "Bogota Metropolitan Area": ("CO", "", "Bogotá"),
    "Buenos Aires Metropolitan Area": ("AR", "", "Buenos Aires"),
    "Mexico City Metropolitan Area": ("MX", "", "Mexico City"),
    "Monterrey Metropolitan Area": ("MX", "", "Monterrey"),
    "Panama City Metropolitan Area": ("PA", "", "Panama City"),
    "Rio de Janeiro Metropolitan Area": ("BR", "", "Rio de Janeiro"),
    "Santiago Metropolitan Area": ("CL", "", "Santiago"),
    "São Paulo Metropolitan Area": ("BR", "", "São Paulo"),
}

CROSS_BORDER_ALLOW = {
    "Geneva Metropolitan Area": [("FR", 35.0)],
    "Basel Metropolitan Area": [("FR", 25.0), ("DE", 25.0)],
    "Detroit Metropolitan Area": [("CA", 30.0)],
    "San Diego Metropolitan Area": [("MX", 35.0)],
    "Luxembourg City Metropolitan Area": [("FR", 25.0), ("BE", 25.0), ("DE", 25.0)],
    "Aachen Metropolitan Area": [("NL", 20.0), ("BE", 20.0)],
}

US_CBSA_FORCE_METRO = {
    "41860": "San Francisco Bay Area",
    "41940": "San Francisco Bay Area",
    "46700": "San Francisco Bay Area",
    "34900": "San Francisco Bay Area",
    "39580": "Raleigh-Durham Metropolitan Area",
    "20500": "Raleigh-Durham Metropolitan Area",
    "33100": "Miami Metropolitan Area",
    "19100": "Dallas-Fort Worth Metropolitan Area",
    "33460": "Minneapolis-Saint Paul Metropolitan Area",
    "45300": "Tampa Bay Metropolitan Area",
    "47900": "Washington D.C. Metropolitan Area",
    "35620": "New York Metropolitan Area",
    "16980": "Chicago Metropolitan Area",
    "28450": "Chicago Metropolitan Area",
    "31080": "Los Angeles Metropolitan Area",
    "14460": "Boston Metropolitan Area",
    "42660": "Seattle Metropolitan Area",
    "15980": "Cape Coral-Fort Myers Metropolitan Area",
    "47260": "Virginia Beach Metropolitan Area",
    "39340": "Provo Metropolitan Area",
    "41620": "Salt Lake City Metropolitan Area",
    "41980": "San Juan Metropolitan Area",
    "46520": "Honolulu Metropolitan Area",
}

US_CSA_HUB_METRO = {
    "408": "New York Metropolitan Area",
    "488": "San Francisco Bay Area",
    "176": "Chicago Metropolitan Area",
    "348": "Los Angeles Metropolitan Area",
    "148": "Boston Metropolitan Area",
    "548": "Washington D.C. Metropolitan Area",
    "370": "Miami Metropolitan Area",
    "500": "Seattle Metropolitan Area",
    "206": "Dallas-Fort Worth Metropolitan Area",
    "288": "Houston Metropolitan Area",
    "122": "Atlanta Metropolitan Area",
    "428": "Philadelphia Metropolitan Area",
    "220": "Detroit Metropolitan Area",
    "378": "Minneapolis-Saint Paul Metropolitan Area",
    "216": "Denver Metropolitan Area",
    "482": "Salt Lake City Metropolitan Area",
    "184": "Cleveland Metropolitan Area",
    "430": "Pittsburgh Metropolitan Area",
    "450": "Raleigh-Durham Metropolitan Area",
    "172": "Charlotte Metropolitan Area",
    "400": "Nashville Metropolitan Area",
    "422": "Orlando Metropolitan Area",
    "472": "Sacramento Metropolitan Area",
    "440": "Portland Metropolitan Area",
}

MAJOR_INTL_METROS = {
    "London Metropolitan Area", "Paris Metropolitan Area", "Tokyo Metropolitan Area",
    "Toronto Metropolitan Area", "Montreal Metropolitan Area", "Vancouver Metropolitan Area",
    "Sydney Metropolitan Area", "Melbourne Metropolitan Area", "Brisbane Metropolitan Area",
    "Mumbai Metropolitan Area", "Delhi Metropolitan Area", "Bengaluru Metropolitan Area",
    "Hyderabad Metropolitan Area", "Chennai Metropolitan Area",
    "Shanghai Metropolitan Area", "Beijing Metropolitan Area", "Shenzhen Metropolitan Area",
    "Seoul Metropolitan Area", "Taipei Metropolitan Area", "Hong Kong Metropolitan Area",
    "Singapore Metropolitan Area", "Manila Metropolitan Area", "Jakarta Metropolitan Area",
    "Bangkok Metropolitan Area", "Kuala Lumpur Metropolitan Area", "Ho Chi Minh City Metropolitan Area",
    "Dubai Metropolitan Area", "Riyadh Metropolitan Area", "Tel Aviv Metropolitan Area",
    "Istanbul Metropolitan Area", "Moscow Metropolitan Area", "Kyiv Metropolitan Area",
    "Madrid Metropolitan Area", "Barcelona Metropolitan Area", "Milan Metropolitan Area",
    "Rome Metropolitan Area", "Berlin Metropolitan Area", "Munich Metropolitan Area",
    "Hamburg Metropolitan Area", "Frankfurt Rhine-Main Metropolitan Area", "Cologne Metropolitan Area",
    "Düsseldorf Metropolitan Area", "Amsterdam Metropolitan Area", "Rotterdam-The Hague Metropolitan Area",
    "Brussels Metropolitan Area", "Zurich Metropolitan Area", "Vienna Metropolitan Area",
    "Warsaw Metropolitan Area", "Prague Metropolitan Area", "Budapest Metropolitan Area",
    "Stockholm Metropolitan Area", "Copenhagen Metropolitan Area", "Oslo Metropolitan Area",
    "Helsinki Metropolitan Area", "Dublin Metropolitan Area", "Manchester Metropolitan Area",
    "West Midlands Metropolitan Area", "Lisbon Metropolitan Area", "Athens Metropolitan Area",
    "Mexico City Metropolitan Area", "Monterrey Metropolitan Area",
    "São Paulo Metropolitan Area", "Rio de Janeiro Metropolitan Area", "Belo Horizonte Metropolitan Area",
    "Bogota Metropolitan Area", "Buenos Aires Metropolitan Area", "Santiago Metropolitan Area",
    "Johannesburg Metropolitan Area", "Cape Town Metropolitan Area", "Lagos Metropolitan Area",
    "Nairobi Metropolitan Area", "Auckland Metropolitan Area",
}

BLOCKED_CITY_COUNTRY = {
    ("cambridge", "united kingdom"),
    ("london", "canada"),
    ("san jose", "costa rica"),
}

NY_INNER_CT_CITIES = {
    "greenwich", "stamford", "darien", "new canaan", "norwalk", "westport", "wilton",
    "ridgefield", "weston", "old greenwich", "cos cob", "riverside", "byram", "rowayton",
    "southport", "fairfield",
}

BLOCKED_BY_COUNTRY = {
    ("portland", "united states"),
    ("cambridge", "united states"),
    ("cambridge", "united kingdom"),
    ("london", "canada"),
    ("san jose", "costa rica"),
    ("pasadena", "united states"),
    ("springfield", "united states"),
    ("arlington", "united states"),
    ("richmond", "united states"),
    ("columbus", "united states"),
    ("aurora", "united states"),
    ("antioch", "united states"),
    ("hawthorne", "united states"),
    ("venice", "united states"),
    ("darien", "united states"),
    ("fremont", "united states"),
    ("naples", "united states"),
}


def build_geo_map(geo_dir: Path, out_path: Path) -> dict:
    _, _, cities = load_geonames(geo_dir)
    county_to_cbsa = load_cbsa(geo_dir)

    by_cc_name = defaultdict(list)
    for c in cities:
        for nm in {fold_location(c["name"]), fold_location(c["asciiname"])}:
            if nm:
                by_cc_name[(c["cc"], nm)].append(c)

    anchors = {}
    missing_anchors = []
    for metro, (cc, a1, cname) in CANONICAL_METRO_ANCHORS.items():
        fn = fold_location(cname)
        cands = by_cc_name.get((cc, fn), [])
        if a1:
            a1_cands = [x for x in cands if x["a1"] == a1]
            if a1_cands:
                cands = a1_cands
        if not cands:
            cands = [
                x for x in cities
                if x["cc"] == cc and (not a1 or x["a1"] == a1)
                and fn in {fold_location(a) for a in x["altnames"].split(",") if a}
            ]
        if cands:
            anchors[metro] = max(cands, key=lambda x: x["pop"])
        else:
            missing_anchors.append((metro, cc, a1, cname))

    if missing_anchors:
        raise RuntimeError(f"Failed to anchor metros: {missing_anchors}")

    cbsa_to_metro = dict(US_CBSA_FORCE_METRO)
    for metro, anc in anchors.items():
        if anc["cc"] not in ("US", "PR"):
            continue
        st_abbr = "PR" if anc["cc"] == "PR" else anc["a1"]
        cty_fips = anc["a1"].zfill(3) if anc["cc"] == "PR" else anc["a2"]
        info = county_to_cbsa.get((st_abbr, cty_fips))
        if info and info["kind"] == "Metropolitan Statistical Area":
            code = info["cbsa_code"]
            if code not in cbsa_to_metro:
                core_city = fold_location(anc["asciiname"])
                if core_city in fold_location(info["cbsa_title"]) or metro == "Wilmington Metropolitan Area":
                    cbsa_to_metro[code] = metro

    anchors_by_cc = defaultdict(list)
    for metro, anc in anchors.items():
        anchors_by_cc[anc["cc"]].append((metro, anc))
    for metro, allow_list in CROSS_BORDER_ALLOW.items():
        if metro in anchors:
            anc = anchors[metro]
            for other_cc, max_km in allow_list:
                anchors_by_cc[other_cc].append((metro, {**anc, "_cross_max_km": max_km}))

    us_anchors = [(m, a) for m, a in anchors.items() if a["cc"] == "US"]
    ny_anc = anchors["New York Metropolitan Area"]

    exact_candidates = defaultdict(list)
    all_by_city_country = defaultdict(list)
    non_metro_exact = set()

    mapped_cities_count = 0
    for c in cities:
        cc = c["cc"]
        city_f = fold_location(c["asciiname"])
        name_f = fold_location(c["name"])
        state_f = fold_location(c["state"])
        country_f = fold_location(c["country"])
        if not city_f or not country_f:
            continue

        assigned = None
        if (city_f, country_f) in BLOCKED_CITY_COUNTRY or (name_f, country_f) in BLOCKED_CITY_COUNTRY:
            assigned = None
        elif cc in ("US", "PR"):
            st_abbr = "PR" if cc == "PR" else c["a1"]
            cty_fips = c["a1"].zfill(3) if cc == "PR" else c["a2"]
            info = county_to_cbsa.get((st_abbr, cty_fips))
            if st_abbr == "CT" and city_f in NY_INNER_CT_CITIES and haversine_km(c["lat"], c["lon"], ny_anc["lat"], ny_anc["lon"]) <= 85.0:
                assigned = "New York Metropolitan Area"
            elif info:
                cbsa_code = info["cbsa_code"]
                csa_code = info["csa_code"]
                if cbsa_code in cbsa_to_metro:
                    assigned = cbsa_to_metro[cbsa_code]
                elif csa_code in US_CSA_HUB_METRO:
                    hub = US_CSA_HUB_METRO[csa_code]
                    hub_anc = anchors[hub]
                    if haversine_km(c["lat"], c["lon"], hub_anc["lat"], hub_anc["lon"]) <= 75.0:
                        assigned = hub
            if not assigned and st_abbr not in ("HI", "AK", "PR"):
                best_d, best_m = 999999.0, None
                for m, a in us_anchors:
                    if a["a1"] in ("HI", "AK"):
                        continue
                    d = haversine_km(c["lat"], c["lon"], a["lat"], a["lon"])
                    if d < best_d:
                        best_d, best_m = d, m
                if best_d <= 55.0:
                    assigned = best_m
        else:
            cands = anchors_by_cc.get(cc, [])
            within = []
            for m, a in cands:
                d = haversine_km(c["lat"], c["lon"], a["lat"], a["lon"])
                max_r = a.get("_cross_max_km")
                if max_r is None:
                    max_r = 75.0 if (m in MAJOR_INTL_METROS or a["pop"] >= 1_500_000) else 50.0
                if d <= max_r:
                    within.append((d, m, a))
            if within:
                within.sort(key=lambda x: x[0])
                best_d, best_m, best_a = within[0]
                if best_a["pop"] < 600_000 and best_d > 15.0:
                    mega = [x for x in within if x[2]["pop"] >= 2_000_000 and x[0] <= 48.0]
                    if mega:
                        best_d, best_m, best_a = mega[0]
                assigned = best_m

        names = {city_f}
        if name_f:
            names.add(name_f)
        if c["pop"] >= 50_000 and c["altnames"]:
            for alt in c["altnames"].split(","):
                alt_s = alt.strip()
                if len(alt_s) < 4 or len(alt_s) > 40 or alt_s.isupper():
                    continue
                if not all(ord(ch) < 592 for ch in alt_s):
                    continue
                af = fold_location(alt_s)
                if af and len(af) >= 4 and not any(ch.isdigit() for ch in af):
                    if any(w in af.split() for w in ("city of", "municipality", "county", "district", "prefecture", "province", "governorate")):
                        continue
                    names.add(af)

        countries_for_city = [country_f]
        if cc == "PR":
            countries_for_city.append("united states")

        rank_score = c["pop"]
        if rank_score == 0 and c["fcode"] in ("PPLC", "PPLA", "PPLA2", "PPLA3"):
            rank_score = 50_000

        for nm in names:
            for ctry in countries_for_city:
                all_by_city_country[(nm, ctry)].append((rank_score, assigned, state_f))
                if assigned:
                    if state_f:
                        exact_candidates[(nm, state_f, ctry)].append((rank_score, assigned))
                else:
                    # Record verified non-metro GeoNames cities (pop >= 15k globally, or >= 2.5k in core English markets)
                    # so is_known_non_metro_city() works globally without storing any user data!
                    if c["pop"] >= 15_000 or (cc in ("US", "CA", "GB", "AU", "NZ", "IE") and c["pop"] >= 2_500):
                        non_metro_exact.add(f"{nm}|{state_f}|{ctry}")
        if assigned:
            mapped_cities_count += 1

    metro_list = sorted(anchors.keys())
    metro_idx = {m: i for i, m in enumerate(metro_list)}

    exact_map: dict[str, int] = {}
    for (nm, st, ctry), vals in sorted(exact_candidates.items()):
        by_m = defaultdict(int)
        for score, m in vals:
            by_m[m] = max(by_m[m], score)
        best_m, _ = max(by_m.items(), key=lambda x: x[1])
        exact_map[f"{nm}|{st}|{ctry}"] = metro_idx[best_m]

    by_country_map: dict[str, int] = {}
    for (nm, ctry), vals in sorted(all_by_city_country.items()):
        if (nm, ctry) in BLOCKED_BY_COUNTRY:
            continue
        by_m = defaultdict(int)
        for score, m, _st in vals:
            by_m[m] = max(by_m[m], score)
        mapped_ms = {m: p for m, p in by_m.items() if m is not None}
        if not mapped_ms:
            continue
        best_m, best_pop = max(mapped_ms.items(), key=lambda x: x[1])
        other_max_pop = max((p for m, p in by_m.items() if m != best_m), default=0)
        if other_max_pop == 0:
            by_country_map[f"{nm}|{ctry}"] = metro_idx[best_m]
        elif best_pop >= 50_000 and other_max_pop < 25_000 and best_pop >= 10 * other_max_pop:
            by_country_map[f"{nm}|{ctry}"] = metro_idx[best_m]

    # Non-metro set excludes anything that mapped in exact_map
    non_metro_list = sorted(k for k in non_metro_exact if k not in exact_map)

    out_obj = {
        "meta": {
            "source": "GeoNames cities500 + US Census OMB CBSA July 2023",
            "generated_at": str(date.today()),
            "metros": len(metro_list),
            "mapped_cities": mapped_cities_count,
            "exact_entries": len(exact_map),
            "by_country_entries": len(by_country_map),
            "non_metro_entries": len(non_metro_list),
        },
        "metros": metro_list,
        "exact": exact_map,
        "by_country": by_country_map,
        "non_metro": non_metro_list,
    }
    raw_bytes = json.dumps(out_obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(out_path, "wb", compresslevel=9) as f:
        f.write(raw_bytes)

    print(
        f"Wrote {out_path} ({out_path.stat().st_size / 1024:.1f} KB gz, {len(raw_bytes) / 1024:.1f} KB raw): "
        f"{len(metro_list)} metros, {mapped_cities_count:,} cities, {len(exact_map):,} exact, "
        f"{len(by_country_map):,} by_country, {len(non_metro_list):,} non_metro"
    )
    return out_obj["meta"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--geo-dir", type=Path, required=True, help="Directory with GeoNames cities500 + Census CBSA xlsx")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()
    build_geo_map(args.geo_dir, args.out)


if __name__ == "__main__":
    main()
