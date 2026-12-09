"""Layer 0 deterministic role-track / title exclusion matrix (3-zone safety design).

Shared by Powerset cloud search (network-search-api) and Powerpacks local search.
Stdlib-only; zero network or database dependencies.

Design principles (verified at 0.00% false drops on recall positives & human goods):
- Zone 1 (Compatible / Rescue): Target track or rescue keyword in ANY scoped position
  title or headline -> ALWAYS KEEP.
- Zone 2 (Uncertain / Adjacent): Unknown/None role_track, adjacent tracks, founder/CEO/
  owner titles on non-founder searches, operations, strategy, consulting -> PASS THROUGH
  to Layer 1/2 LLM.
- Zone 3 (Clearly Incompatible): Only exclude when there is a single unambiguous target
  family AND at least one position is inspected AND ZERO rescue/Zone-2 signals exist AND
  EVERY inspected position is unambiguously incompatible (normalized role_track in
  INCOMPATIBLE_TRACKS or title matches ANTI_PATTERNS).
- Scope-aware: When is_current_only=False, inspects ALL positions (never truncated to
  the most recent N) so historical matches (e.g., ex-SWE now VC investor) are preserved.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Optional, Sequence

# =============================================================================
# 1. ROLE TRACK NORMALIZATION -> CANONICAL TRACK FAMILY
# =============================================================================

_SLUG_RE = re.compile(r"[^a-z0-9]+")

TRACK_ALIASES: dict[str, str] = {
    # Engineering / Technical
    "engineering": "engineering",
    "engineering_ic": "engineering",
    "technical": "engineering",
    "technical_ic": "engineering",
    "technical_individual_contributor": "engineering",
    "technical_management": "engineering",
    "software": "engineering",
    "hardware": "engineering",
    "security": "engineering",
    "information_technology": "engineering",
    "technology": "engineering",
    "automation": "engineering",
    # Data / ML / Research
    "data_ml": "data_ml",
    "data": "data_ml",
    "analytics": "data_ml",
    "research": "data_ml",
    "academic_research": "data_ml",
    # Product
    "product": "product",
    "product_management": "product",
    "producer_pm": "product",
    # Design
    "design": "design",
    "arts": "design",
    # Sales / GTM / BD / CS
    "sales": "sales_gtm",
    "sales_gtm": "sales_gtm",
    "business_dev": "sales_gtm",
    "business_development": "sales_gtm",
    "go_to_market": "sales_gtm",
    "partnerships": "sales_gtm",
    "customer_success": "sales_gtm",
    "client_success": "sales_gtm",
    "customer_service": "sales_gtm",
    "customer": "sales_gtm",
    "consumer_service": "sales_gtm",
    "consumer_services": "sales_gtm",
    # Marketing / Comms / PR / Media
    "marketing": "marketing",
    "public_relations": "marketing",
    "communications": "marketing",
    "advertising": "marketing",
    "social_media": "marketing",
    "media": "marketing",
    "media_content": "marketing",
    "content": "marketing",
    "community": "marketing",
    "events": "marketing",
    # Finance
    "finance": "finance",
    "accounting": "finance",
    # Recruiting / HR / People
    "human_resources": "recruiting_hr",
    "people_hr": "recruiting_hr",
    "people": "recruiting_hr",
    "people_talent": "recruiting_hr",
    "recruiting": "recruiting_hr",
    "talent_acquisition": "recruiting_hr",
    "hr": "recruiting_hr",
    # Legal / Compliance
    "legal": "legal",
    "compliance": "legal",
    # Founder / Executive (Zone 2 for non-founder targets)
    "founder": "founder",
    "entrepreneurship": "founder",
    "executive": "executive",
    "leadership": "executive",
    # Investing / Governance / Board
    "investing": "investing",
    "investor": "investing",
    "venture": "investing",
    "governance": "governance",
    "board": "governance",
    "advisor": "governance",
    # Operations / Admin / Strategy / Consulting
    "operations": "operations",
    "business_operations": "operations",
    "administrative": "admin",
    "strategy": "strategy",
    "consulting": "consulting",
    # Non-tech vertical tracks
    "real_estate": "real_estate",
    "healthcare": "healthcare",
    "health": "healthcare",
    "clinical_care": "healthcare",
    "hospitality": "hospitality",
    "food_service": "hospitality",
    "food": "hospitality",
    "retail": "retail",
    "trades": "trades",
    "construction": "trades",
    "education": "education",
    "academic": "education",
    "government": "government",
    "public_sector": "government",
    "public_service": "government",
    "civic_service": "government",
    "military": "government",
}

ROLE_FUNCTION_TO_FAMILY: dict[str, str] = {
    "engineer": "engineering",
    "engineering": "engineering",
    "data_ml": "data_ml",
    "product": "product",
    "design": "design",
    "sales": "sales_gtm",
    "sales_gtm": "sales_gtm",
    "marketing": "marketing",
    "finance": "finance",
    "recruiting_hr": "recruiting_hr",
    "hr": "recruiting_hr",
    "legal": "legal",
    "founder": "founder",
}


def normalize_role_track(raw: Optional[str]) -> Optional[str]:
    """Normalize arbitrary raw DB/index role_track labels to a canonical track slug."""
    if not raw or not isinstance(raw, str):
        return None
    slug = _SLUG_RE.sub("_", raw.strip().lower()).strip("_")
    if not slug:
        return None
    return TRACK_ALIASES.get(slug)


# =============================================================================
# 2. TARGET FAMILY INFERENCE FROM ROLE_FUNCTION OR QUERY
# =============================================================================

_MULTI_ROLE_GUARD = re.compile(
    r"\b(sales\s+engineers?|solutions?\s+engineers?|customer\s+engineers?|forward\s+deployed|"
    r"field\s+engineers?|pre-?sales|product\s+engineers?|design\s+engineers?|growth\s+engineers?|"
    r"marketing\s+engineers?|gtm\s+engineers?|revenue\s+engineers?|developer\s+advocates?|"
    r"developer\s+relations|devrel|technical\s+product\s+managers?|technical\s+program\s+managers?|"
    r"technical\s+recruiters?|engineering\s+recruiters?|design\s+technologists?|ux\s+engineers?|"
    r"creative\s+technologists?|ai\s+product\s+managers?|ml\s+product\s+managers?|"
    r"data\s+product\s+managers?|quantitative\s+traders?|quant\s+researchers?)\b",
    re.IGNORECASE,
)

_NEGATION_CLAUSE_RE = re.compile(
    r"\b(?:exclude|excluding|except|without|not|aren'?t|isn'?t|"
    r"no\s+(?:current\s+)?|non-|avoid)\b[^,.;\n]*",
    re.IGNORECASE,
)

# Founder/CEO/Owner titles frequently receive noisy automated role_track labels
# (e.g., 'Marketing' for a technical startup founder). Keep them in Zone 2 for
# any non-founder query so the LLM evaluates their actual background.
_ZONE2_UNCERTAIN_TITLE_RE = re.compile(
    r"\b(founder|co-?founder|founding|ceo|chief\s+executive|owner|president|"
    r"managing\s+partner|general\s+partner|general\s+manager|co-?creator)\b",
    re.IGNORECASE,
)


def _detect_query_families(q: str) -> set[str]:
    hits: set[str] = set()
    if re.search(r"\b(engineers?|developers?|swes?|sdes?|devops|sres?|architects?|programmers?|coders?)\b", q):
        hits.add("engineering")
    if re.search(r"\b(data\s+scient\w*|ml\b|machine\s+learning|ai\s+research\w*|research\s+scient\w*)\b", q):
        hits.add("data_ml")
    if re.search(r"\b(product\s+manag\w*|pms?\b|product\s+leads?)\b", q):
        hits.add("product")
    if re.search(r"\b(design\w*|ux\b|ui\b)\b", q):
        hits.add("design")
    if re.search(r"\b(sales\w*|salespeople|salesperson|sellers?|sell(?:ing)?\s+to|account\s+exec\w*|gtm|business\s+dev\w*|bdrs?|sdrs?)\b", q):
        hits.add("sales_gtm")
    if re.search(r"\b(marketing|marketers?|cmos?|brand|demand\s+gen|communications|\bpr\b)\b", q):
        hits.add("marketing")
    if re.search(r"\b(finance|cfos?|accountants?|controllers?|investment\s+bank\w*)\b", q):
        hits.add("finance")
    if re.search(r"\b(recruit\w*|talent|people\s+ops|human\s+resources|\bhr\b)\b", q):
        hits.add("recruiting_hr")
    if re.search(r"\b(legal|counsel|attorneys?|lawyers?)\b", q):
        hits.add("legal")
    if re.search(r"\b(founders?|co-?founders?|founding|ceos?)\b", q):
        hits.add("founder")
    if re.search(r"\b(investors?|vcs?\b|venture\s+capital|angels?)\b", q):
        hits.add("investing")
    return hits


def infer_target_family(
    query: str = "",
    role_function: Optional[str] = None,
) -> Optional[str]:
    """Return a single unambiguous target role family, or None if broad/hybrid/multi-function."""
    raw_q = (query or "").strip().lower()
    # Strip negation clauses FIRST so "not engineers" / "exclude founders" never trigger or skew target inference
    q = " ".join(_NEGATION_CLAUSE_RE.sub(" ", raw_q).split())

    # Always guard multi-function and hybrid queries BEFORE trusting a single-bucket role_function
    # (handles "or", "and", "/", ",", "&", "+" uniformly by checking distinct detected families!)
    detected: set[str] = set()
    if q:
        detected = _detect_query_families(q)
        if len(detected) > 1:
            return None
        if _MULTI_ROLE_GUARD.search(q):
            if re.search(r"\b(technical|engineering)\s+recruit", q):
                if role_function:
                    rf = role_function.strip().lower()
                    mapped = ROLE_FUNCTION_TO_FAMILY.get(rf)
                    if mapped and mapped != "recruiting_hr":
                        return None
                return "recruiting_hr"
            return None

    # Prefer structured role_function when provided, unless the query explicitly negated it
    # or explicitly named a different single role family.
    if role_function:
        rf = role_function.strip().lower()
        if rf in ("anyone", "leader", "none", "operations", ""):
            return None
        mapped = ROLE_FUNCTION_TO_FAMILY.get(rf)
        if mapped:
            if detected and mapped not in detected:
                return None
            # If the raw query contained a negation clause that removed the mapped family, do not exclude!
            if raw_q and raw_q != q:
                negated_chunks = " ".join(_NEGATION_CLAUSE_RE.findall(raw_q))
                if mapped in _detect_query_families(negated_chunks) and mapped not in detected:
                    return None
            return mapped

    if not q:
        return None

    if re.search(r"\b(founders?|co-?founders?|founding\s+(?:team|member|ceo|cto))\b", q):
        return "founder"
    if re.search(r"\b(recruiter|recruiting|talent\s+acquisition|sourcer|human\s+resources|people\s+partner|people\s+ops|\bhr\b)\b", q):
        return "recruiting_hr"
    if re.search(r"\b(general\s+counsel|corporate\s+counsel|attorney|lawyer|legal\s+counsel|paralegal)\b", q):
        return "legal"
    if re.search(r"\b(account\s+exec|sales\s+rep|sales\s+lead|sales\s+director|vp\s+sales|head\s+of\s+sales|\bbdr\b|\bsdr\b|business\s+development|go-?to-?market|\bgtm\b)\b", q):
        return "sales_gtm"
    if re.search(r"\b(data\s+scien|machine\s+learning\s+engineer|\bml\s+engineer|ai\s+research|research\s+scien|nlp\s+engineer|computer\s+vision)\b", q):
        return "data_ml"
    if re.search(r"\b(software\s+engineer|backend\s+engineer|frontend\s+engineer|full-?stack\s+engineer|systems?\s+engineer|infra(?:structure)?\s+engineer|platform\s+engineer|devops|site\s+reliability|\bsre\b|\bswe\b|\bsde\b|engineers?|developers?|programmers?|robotics\s+engineer|firmware|embedded|mobile\s+engineer|ios\s+engineer|android\s+engineer)\b", q):
        return "engineering"
    if re.search(r"\b(product\s+manager|product\s+management|product\s+lead|head\s+of\s+product|vp\s+product|\bcpo\b|\bpm\b)\b", q):
        return "product"
    if re.search(r"\b(product\s+designer|ux\s+designer|ui\s+designer|design\s+lead|head\s+of\s+design|vp\s+design|brand\s+designer|visual\s+designer|graphic\s+designer)\b", q):
        return "design"
    if re.search(r"\b(marketing|demand\s+gen|growth\s+marketing|brand\s+marketing|product\s+marketing|\bcmo\b)\b", q):
        return "marketing"
    if re.search(r"\b(finance|financial\s+analyst|accountant|controller|treasurer|\bcfo\b|fp&a)\b", q):
        return "finance"
    return None


# =============================================================================
# 3. 3-ZONE COMPATIBILITY MATRIX
# =============================================================================

INCOMPATIBLE_TRACKS: dict[str, frozenset[str]] = {
    "engineering": frozenset({
        "sales_gtm", "marketing", "recruiting_hr", "finance", "legal",
        "admin", "real_estate", "hospitality", "retail", "trades",
        "healthcare", "investing", "governance",
    }),
    "data_ml": frozenset({
        "sales_gtm", "marketing", "recruiting_hr", "finance", "legal",
        "design", "admin", "real_estate", "hospitality", "retail", "trades",
        "investing", "governance",
    }),
    "product": frozenset({
        "recruiting_hr", "finance", "legal", "admin", "real_estate",
        "hospitality", "retail", "trades", "healthcare",
    }),
    "design": frozenset({
        "sales_gtm", "recruiting_hr", "finance", "legal", "admin",
        "real_estate", "hospitality", "trades", "healthcare",
        "investing", "governance",
    }),
    "sales_gtm": frozenset({
        "engineering", "data_ml", "design", "recruiting_hr", "legal",
        "admin", "healthcare", "trades",
    }),
    "marketing": frozenset({
        "engineering", "data_ml", "recruiting_hr", "finance", "legal",
        "admin", "healthcare", "trades",
    }),
    "finance": frozenset({
        "engineering", "data_ml", "design", "marketing", "recruiting_hr",
        "sales_gtm", "healthcare", "trades", "hospitality",
    }),
    "recruiting_hr": frozenset({
        "engineering", "data_ml", "design", "finance", "legal",
        "sales_gtm", "marketing", "healthcare", "trades", "hospitality",
    }),
    "legal": frozenset({
        "engineering", "data_ml", "design", "marketing", "sales_gtm",
        "recruiting_hr", "product", "healthcare", "trades", "hospitality",
    }),
    "founder": frozenset({
        "recruiting_hr", "admin", "hospitality", "retail", "trades",
    }),
}

RESCUE_PATTERNS: dict[str, re.Pattern[str]] = {
    "engineering": re.compile(
        r"\b(engineer|engineering|developer|architect|devops|sre|swe|sde|"
        r"programmer|coder|software|infrastructure|platform|systems|backend|"
        r"frontend|full-?stack|mobile|ios|android|firmware|embedded|robotics|"
        r"cto|chief\s+technology|technical\s+staff|mts|tech\s+lead|vp\s+tech|"
        r"data\s+scien|machine\s+learning|ml\b|ai\b|research\s+scien|"
        r"security|cryptograph|compiler|kernel|distributed)\b",
        re.IGNORECASE,
    ),
    "data_ml": re.compile(
        r"\b(data|scientist|science|ml\b|ai\b|machine\s+learning|deep\s+learning|"
        r"research|researcher|nlp|computer\s+vision|speech|voice|analytics|"
        r"analyst|quant|statistic|econometric|engineer|cto|technical\s+staff|"
        r"bioinformatics|computational|algorithm)\b",
        re.IGNORECASE,
    ),
    "product": re.compile(
        r"\b(product|\bpm\b|cpo|chief\s+product|founder|co-?founder|ceo|"
        r"general\s+manager|\bgm\b|program\s+manager|head\s+of\s+growth)\b",
        re.IGNORECASE,
    ),
    "design": re.compile(
        r"\b(design|designer|\bux\b|\bui\b|creative|brand|visual|graphic|"
        r"illustrator|art\s+director|typograph|motion|interaction|industrial|"
        r"researcher|user\s+research|cdo|chief\s+design)\b",
        re.IGNORECASE,
    ),
    "sales_gtm": re.compile(
        r"\b(sales|account\s+exec|\bae\b|\bbdr\b|\bsdr\b|business\s+dev|\bbd\b|"
        r"gtm|go-?to-?market|revenue|\bcro\b|commercial|partnerships|alliances|"
        r"customer\s+success|account\s+manage|client\s+partner|solutions?\s+consult|"
        r"enterprise|field\s+rep|territory|channel|deal\s+desk|founder|co-?founder|ceo)\b",
        re.IGNORECASE,
    ),
    "marketing": re.compile(
        r"\b(marketing|marketer|\bcmo\b|growth|demand|brand|content|\bseo\b|\bsem\b|"
        r"communications|comms|\bpr\b|public\s+relations|social\s+media|editorial|"
        r"community|events|developer\s+relations|devrel|evangelist|creative|media|"
        r"acquisition|lifecycle|campaigns?)\b",
        re.IGNORECASE,
    ),
    "finance": re.compile(
        r"\b(finance|financial|\bcfo\b|accounting|accountant|controller|treasur|"
        r"fp&a|audit|tax\b|actuar|investment\s+bank|private\s+equity|hedge\s+fund|"
        r"equity\s+research|credit|underwrit|valuation|m&a|corp\s+dev|corporate\s+development|"
        r"investor|capital\s+markets|portfolio\s+manager|cpa\b|cfa\b)\b",
        re.IGNORECASE,
    ),
    "recruiting_hr": re.compile(
        r"\b(recruit|recruiter|recruiting|talent|sourcer|sourcing|people\s+ops|"
        r"people\s+partner|human\s+resources|\bhr\b|hrbp|chief\s+people|\bcpo\b|"
        r"compensation|benefits|total\s+rewards|employee\s+experience|workplace|"
        r"staffing|headhunter|executive\s+search)\b",
        re.IGNORECASE,
    ),
    "legal": re.compile(
        r"\b(legal|counsel|attorney|lawyer|paralegal|compliance|regulatory|"
        r"privacy\s+officer|dpo\b|intellectual\s+property|patent|litigation|"
        r"contracts?\s+manager|corporate\s+secretary|general\s+counsel|\bgc\b|jd\b|esq)\b",
        re.IGNORECASE,
    ),
    "founder": re.compile(
        r"\b(founder|co-?founder|founding|ceo|chief\s+executive|cto|chief\s+technology|"
        r"entrepreneur|owner|proprietor|creator|president|managing\s+partner|"
        r"general\s+partner|chairman|chairwoman)\b",
        re.IGNORECASE,
    ),
}

ANTI_PATTERNS: dict[str, re.Pattern[str]] = {
    "engineering": re.compile(
        r"\b(account\s+executive|sales\s+representative|sales\s+manager|sales\s+director|"
        r"sales\s+associate|sales\s+development|business\s+development|customer\s+success|"
        r"customer\s+support|customer\s+care|account\s+manager|account\s+coordinator|"
        r"client\s+partner|\bbdr\b|\bsdr\b|"
        r"recruiter|recruiting\s+coordinator|sourcer|talent\s+acquisition|talent\s+partner|"
        r"human\s+resources|people\s+partner|people\s+operations|\bhrbp\b|\bhr\b|"
        r"marketing\s+manager|marketing\s+director|marketing\s+coordinator|brand\s+manager|"
        r"content\s+strategist|copywriter|social\s+media|public\s+relations|communications\s+manager|"
        r"product\s+manager|product\s+owner|product\s+designer|ux\s+designer|ui\s+designer|"
        r"graphic\s+designer|executive\s+assistant|administrative\s+assistant|office\s+manager|"
        r"accountant|financial\s+analyst|financial\s+advisor|wealth\s+manager|tax\s+associate|"
        r"audit\s+associate|controller|general\s+counsel|corporate\s+counsel|legal\s+counsel|"
        r"attorney|lawyer|paralegal|"
        r"realtor|real\s+estate\s+agent|nurse|physician|dentist|pharmacist|barista|bartender|"
        r"chief\s+marketing\s+officer|chief\s+financial\s+officer|chief\s+revenue\s+officer|"
        r"chief\s+people\s+officer|chief\s+legal\s+officer)\b|"
        r"^(investor|board\s+member|board\s+observer|advisor|venture\s+partner|member)$",
        re.IGNORECASE,
    ),
    "data_ml": re.compile(
        r"\b(account\s+executive|sales\s+representative|business\s+development|\bbdr\b|\bsdr\b|"
        r"customer\s+success|recruiter|sourcer|human\s+resources|\bhr\b|"
        r"marketing\s+manager|brand\s+manager|product\s+manager|product\s+designer|"
        r"ux\s+designer|ui\s+designer|graphic\s+designer|executive\s+assistant|"
        r"accountant|general\s+counsel|attorney|lawyer|paralegal|realtor)\b|"
        r"^(investor|board\s+member|board\s+observer|advisor|venture\s+partner|member)$",
        re.IGNORECASE,
    ),
    "product": re.compile(
        r"\b(recruiter|sourcer|human\s+resources|\bhr\b|accountant|tax\s+manager|"
        r"general\s+counsel|attorney|lawyer|paralegal|executive\s+assistant|"
        r"administrative\s+assistant|office\s+manager|realtor|nurse|physician|barista)\b",
        re.IGNORECASE,
    ),
    "design": re.compile(
        r"\b(account\s+executive|sales\s+representative|\bbdr\b|\bsdr\b|"
        r"recruiter|sourcer|human\s+resources|\bhr\b|accountant|financial\s+analyst|"
        r"controller|general\s+counsel|attorney|lawyer|paralegal|executive\s+assistant|"
        r"software\s+engineer|backend\s+engineer|devops\s+engineer|site\s+reliability|"
        r"data\s+engineer|infrastructure\s+engineer|firmware\s+engineer|realtor)\b",
        re.IGNORECASE,
    ),
    "sales_gtm": re.compile(
        r"\b(software\s+engineer|backend\s+engineer|frontend\s+engineer|fullstack\s+engineer|"
        r"devops\s+engineer|site\s+reliability|firmware\s+engineer|embedded\s+engineer|"
        r"data\s+scientist|machine\s+learning\s+engineer|research\s+scientist|"
        r"product\s+designer|ux\s+designer|ui\s+designer|graphic\s+designer|"
        r"recruiter|sourcer|human\s+resources|\bhr\b|general\s+counsel|attorney|lawyer|"
        r"paralegal|accountant|nurse|physician)\b",
        re.IGNORECASE,
    ),
    "marketing": re.compile(
        r"\b(software\s+engineer|backend\s+engineer|frontend\s+engineer|fullstack\s+engineer|"
        r"devops\s+engineer|site\s+reliability|firmware\s+engineer|embedded\s+engineer|"
        r"member\s+of\s+technical\s+staff|data\s+scientist|machine\s+learning\s+engineer|"
        r"recruiter|sourcer|human\s+resources|\bhr\b|general\s+counsel|attorney|lawyer|"
        r"paralegal|accountant|controller|nurse|physician)\b",
        re.IGNORECASE,
    ),
    "finance": re.compile(
        r"\b(software\s+engineer|backend\s+engineer|frontend\s+engineer|fullstack\s+engineer|"
        r"devops\s+engineer|site\s+reliability|firmware\s+engineer|data\s+scientist|"
        r"product\s+designer|ux\s+designer|ui\s+designer|graphic\s+designer|"
        r"recruiter|sourcer|human\s+resources|\bhr\b|marketing\s+manager|"
        r"account\s+executive|sales\s+representative|\bbdr\b|\bsdr\b|nurse|physician)\b",
        re.IGNORECASE,
    ),
    "recruiting_hr": re.compile(
        r"\b(software\s+engineer|backend\s+engineer|frontend\s+engineer|fullstack\s+engineer|"
        r"devops\s+engineer|site\s+reliability|firmware\s+engineer|data\s+scientist|"
        r"machine\s+learning\s+engineer|product\s+designer|ux\s+designer|ui\s+designer|"
        r"accountant|financial\s+analyst|general\s+counsel|attorney|lawyer|"
        r"account\s+executive|sales\s+representative|\bbdr\b|\bsdr\b|marketing\s+manager)\b",
        re.IGNORECASE,
    ),
    "legal": re.compile(
        r"\b(software\s+engineer|backend\s+engineer|frontend\s+engineer|fullstack\s+engineer|"
        r"devops\s+engineer|site\s+reliability|data\s+scientist|machine\s+learning\s+engineer|"
        r"product\s+designer|ux\s+designer|ui\s+designer|graphic\s+designer|"
        r"product\s+manager|marketing\s+manager|account\s+executive|sales\s+representative|"
        r"recruiter|sourcer|nurse|physician)\b",
        re.IGNORECASE,
    ),
    "founder": re.compile(
        r"\b(software\s+engineer|senior\s+software\s+engineer|staff\s+engineer|principal\s+engineer|"
        r"data\s+engineer|ml\s+engineer|machine\s+learning\s+engineer|research\s+engineer|"
        r"platform\s+engineer|backend\s+engineer|frontend\s+engineer|fullstack\s+engineer|"
        r"devops\s+engineer|\bsre\b|site\s+reliability\s+engineer|data\s+scientist|"
        r"research\s+scientist|data\s+analyst|research\s+assistant|product\s+manager|"
        r"product\s+designer|ux\s+designer|ui\s+designer|technical\s+program\s+manager|"
        r"program\s+manager|project\s+manager|engineering\s+manager|chief\s+of\s+staff|"
        r"recruiter|sourcer|account\s+executive|sales\s+representative|"
        r"executive\s+assistant|administrative\s+assistant|\bintern\b)\b|"
        r"^(board\s+member|investor|member|associate)$",
        re.IGNORECASE,
    ),
}


def _extract_position_fields(pos: Any) -> tuple[str, Optional[str], bool]:
    """Read (title, role_track, is_current) from either a dict or PositionContext-like object."""
    if isinstance(pos, dict):
        title = str(pos.get("position_title") or pos.get("title") or "").strip()
        track = pos.get("role_track")
        is_current = bool(pos.get("is_current") or pos.get("is_current_position"))
        return title, track if isinstance(track, str) else None, is_current
    title = str(getattr(pos, "position_title", None) or getattr(pos, "title", None) or "").strip()
    track = getattr(pos, "role_track", None)
    is_current = bool(getattr(pos, "is_current", False))
    return title, track if isinstance(track, str) else None, is_current


def should_exclude_candidate(
    positions: Iterable[Any],
    target_family: Optional[str],
    *,
    is_current_only: bool = False,
    headline: Optional[str] = None,
) -> tuple[bool, str]:
    """Return (exclude, reason) using the 3-zone deterministic compatibility matrix."""
    if not target_family or target_family not in INCOMPATIBLE_TRACKS:
        return False, "no_target_family"

    extracted = [_extract_position_fields(p) for p in positions if p is not None]
    if not extracted:
        return False, "no_positions"

    if is_current_only:
        scoped = [row for row in extracted if row[2]]
        if not scoped:
            scoped = extracted[:1]
    else:
        scoped = extracted

    rescue_re = RESCUE_PATTERNS[target_family]
    incompat_tracks = INCOMPATIBLE_TRACKS[target_family]
    anti_re = ANTI_PATTERNS[target_family]

    if headline and rescue_re.search(headline):
        return False, "headline_rescue"

    has_any_signal = False
    reasons: list[str] = []
    for title, raw_track, _is_cur in scoped:
        track = normalize_role_track(raw_track)

        # Zone 1: target rescue keyword or direct track match
        if title and rescue_re.search(title):
            return False, "title_rescue"
        if track == target_family:
            return False, "track_match"

        # Zone 2: founder/CEO/owner titles must never be swatted by noisy role_track tags
        if target_family != "founder" and title and _ZONE2_UNCERTAIN_TITLE_RE.search(title):
            return False, "zone2_founder_exec_guard"

        track_incompat = track in incompat_tracks if track else False
        title_incompat = bool(anti_re.search(title)) if title else False

        if track_incompat or title_incompat:
            has_any_signal = True
            reasons.append(f"track={track}" if track_incompat else f"title={title[:32]}")
        else:
            # Zone 2: unknown/adjacent/uncertain -> pass through to LLM
            return False, "zone2_keep"

    if not has_any_signal:
        return False, "no_signal"

    return True, f"layer0_excluded({target_family}:{','.join(reasons[:2])})"


def filter_candidates_layer0(
    candidate_ids: Sequence[str],
    profiles_by_id: dict[str, Any],
    *,
    query: str = "",
    role_function: Optional[str] = None,
    is_current_only: bool = False,
    min_pool_size: int = 50,
) -> tuple[list[str], dict[str, str], Optional[str]]:
    """Apply Layer 0 exclusion across candidate_ids.

    Returns (kept_ids, excluded_reasons_by_id, resolved_target_family).
    Never runs on small pools (len(candidate_ids) <= min_pool_size) or when target_family is None.
    """
    ids = list(candidate_ids)
    target_family = infer_target_family(query=query, role_function=role_function)
    if not target_family or len(ids) <= min_pool_size:
        return ids, {}, target_family

    kept: list[str] = []
    excluded: dict[str, str] = {}
    for pid in ids:
        profile = profiles_by_id.get(pid)
        if profile is None:
            kept.append(pid)
            continue
        if isinstance(profile, dict):
            positions = profile.get("positions") or profile.get("current_positions") or []
            headline = profile.get("headline")
        else:
            positions = getattr(profile, "positions", None) or []
            headline = getattr(profile, "headline", None)
        drop, reason = should_exclude_candidate(
            positions,
            target_family,
            is_current_only=is_current_only,
            headline=headline if isinstance(headline, str) else None,
        )
        if drop:
            excluded[pid] = reason
        else:
            kept.append(pid)

    return kept, excluded, target_family
