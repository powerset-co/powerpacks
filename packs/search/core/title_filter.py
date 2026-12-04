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

_PUNCT = set("&/,+' -")  # punctuation kept inside a literal piece
_CUT = "\x00"


def _class_end(regex: str, i: int) -> int:
    """Index of the `]` closing the character class opened at i."""
    j = i + 1
    if regex[j:j + 1] == "^":
        j += 1
    if regex[j:j + 1] == "]":
        j += 1
    while regex[j] != "]":
        j += 2 if regex[j] == "\\" else 1
    return j


def _group_end(regex: str, i: int) -> int:
    """Index of the `)` closing the group opened at i."""
    depth = 0
    while True:
        ch = regex[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "[":
            i = _class_end(regex, i)
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1


def _quantifier(regex: str, i: int) -> tuple[Optional[bool], int]:
    """(optional?, next index) for a quantifier at i; (None, i) when there is none."""
    ch = regex[i:i + 1]
    if ch and ch in "?*+":
        optional, i = ch != "+", i + 1
    elif ch == "{":
        end = regex.index("}", i)
        optional, i = regex[i + 1:end].split(",")[0].strip() in ("", "0"), end + 1
    else:
        return None, i
    if regex[i:i + 1] in ("?", "+"):  # lazy / possessive
        i += 1
    return optional, i


def _branches(regex: str) -> List[str]:
    """Top-level `a|b|c` branches."""
    out, start, i = [], 0, 0
    while i < len(regex):
        ch = regex[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "[":
            i = _class_end(regex, i)
        elif ch == "(":
            i = _group_end(regex, i)
        elif ch == "|":
            out.append(regex[start:i])
            start = i + 1
        i += 1
    out.append(regex[start:])
    return out


def _branch_terms(branch: str) -> Optional[set]:
    """Terms one of which every match of this branch contains.

    The longest required literal piece if one is long enough, else the terms of
    a required (non-optional) group.
    """
    text, groups, i = [], [], 0
    while i < len(branch):
        ch = branch[i]
        if ch == "(":
            end = _group_end(branch, i)
            inner = branch[i + 1:end]
            optional, i = _quantifier(branch, end + 1)
            if inner.startswith("?:"):
                inner = inner[2:]
            if not optional and not inner.startswith("?"):  # lookarounds aren't text
                groups.append(inner)
            text.append(_CUT)
            continue
        if ch == "[":
            _, i = _quantifier(branch, _class_end(branch, i) + 1)
            text.append(_CUT)
            continue
        if ch == "\\":
            esc = branch[i + 1:i + 2]
            char, i = (esc if esc in _PUNCT else None), i + 2
        else:
            char, i = (ch if ch.isalnum() or ch in _PUNCT else None), i + 1
        optional, i = _quantifier(branch, i)
        if char is None or optional:
            text.append(_CUT)
        elif optional is False:  # repeated: required once, but not a fixed run
            text.extend([char, _CUT])
        else:
            text.append(char)

    best = max((r.strip() for r in "".join(text).split(_CUT)), key=len)
    if len(best) >= MIN_LITERAL:
        return {best.lower()}
    options = [t for t in (_terms(g) for g in groups) if t]
    if not options:
        return None
    return min(options, key=lambda t: (len(t), -min(map(len, t))))


def _terms(regex: str) -> Optional[set]:
    terms = set()
    for branch in _branches(regex):
        found = _branch_terms(branch)
        if found is None:
            return None
        terms |= found
    return terms


def glob_terms(regex: str) -> Optional[List[str]]:
    """Literal pieces such that every regex match contains at least one of them.

    None when that can't be guaranteed (a branch has no literal piece long
    enough, directly or in a required group), in which case the caller skips
    the filter fetch.
    """
    try:
        terms = _terms(regex)
    except (IndexError, ValueError):  # unbalanced group or class
        return None
    return sorted(terms) if terms else None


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
