"""Fetch every position whose title matches the core patterns, as a filter.

Ranked role search returns at most ROLE_LIMIT positions per channel, so for a
common title (tens of thousands of matches) exact-title people can rank past
the cap and never be retrieved. A filter has no cap: we ask the backend for
titles containing a literal piece of each pattern (a superset), then keep the
rows the real regex matches.

Moved from network-search-api ``api_v2/search/title_filter.py`` (#287); both the
cloud role vertical and local role search call it.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .backend import SearchBackend

MIN_LITERAL = 3  # shorter pieces ("ai", "ml") would glob half the index
MAX_MATCHES = 50000  # broader than this is not a title search worth adding wholesale

_LITERAL_RUN = re.compile(r"[A-Za-z0-9&/,+' -]+")


def _split_alternatives(regex: str) -> Optional[List[str]]:
    """Top-level `a|b|c` branches; None when the regex nests alternation in groups."""
    if re.search(r"(?<!\\)[(\[{]", regex):  # unescaped group/class/repeat
        return None
    return regex.split("|")


def glob_terms(regex: str) -> Optional[List[str]]:
    """Literal pieces such that every regex match contains at least one of them.

    None when that can't be guaranteed (a branch has no literal piece long
    enough), in which case the caller skips the filter fetch.
    """
    branches = _split_alternatives(regex)
    if not branches:
        return None
    terms = []
    for branch in branches:
        text = branch.replace(r"\b", "").replace(r"\ ", " ").replace(r"\-", "-").replace(r"\&", "&")
        # A char followed by ? or * is optional, so it can't be part of a required literal.
        text = re.sub(r"(\\.|.)[?*]", "\x00", text)
        text = re.sub(r"\\.|[.^$+]", "\x00", text)
        runs = [r.strip() for r in _LITERAL_RUN.findall(text)]
        best = max(runs, key=len, default="")
        if len(best) < MIN_LITERAL:
            return None
        terms.append(best.lower())
    return sorted(set(terms))


async def fetch_title_matches(
    backend: SearchBackend,
    namespace: str,
    filters: Optional[tuple],
    core_patterns: List[Dict],
    include_attributes: Optional[List[str]] = None,
) -> Optional[Dict[str, Dict[str, Any]]]:
    """{position_id: row} for every position in `filters` whose title matches a core pattern.

    Rows carry ``position_title`` plus ``include_attributes``. None when the
    patterns can't be turned into a filter or more than MAX_MATCHES rows come
    back (too broad to add wholesale).
    """
    compiled, terms = [], set()
    for pattern in core_patterns:
        regex = pattern.get("regex", "")
        if not regex:
            continue
        pieces = glob_terms(regex)
        if pieces is None:
            return None
        try:
            compiled.append(re.compile(regex, re.IGNORECASE))
        except re.error:
            return None
        terms.update(pieces)
    if not terms:
        return None

    globs = [("position_title", "IGlob", f"*{term}*") for term in sorted(terms)]
    title_filter = globs[0] if len(globs) == 1 else ("Or", globs)
    if filters is None:
        combined = title_filter
    elif filters[0] == "And":
        combined = ("And", list(filters[1]) + [title_filter])
    else:
        combined = ("And", [filters, title_filter])

    attributes = ["position_title", *[a for a in include_attributes or [] if a != "position_title"]]
    rows = await backend.filter_rows(namespace, combined, attributes)
    matches = {
        row["id"]: row
        for row in rows
        if row.get("position_title") and any(p.search(row["position_title"]) for p in compiled)
    }
    return matches if len(matches) <= MAX_MATCHES else None
