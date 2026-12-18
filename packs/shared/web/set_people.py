"""Browse and search people across a Powerset set via the signed-in Powerset API."""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from packs.powerset.primitives.pull_runtime_keys import pull_runtime_keys as auth


def _get(root: Path, path: str, *, timeout: int = 30) -> Any:
    env_file = root / ".env"
    token = auth.bearer_token(env_file)
    base = auth.api_base(env_file).rstrip("/")
    req = urllib.request.Request(
        base + path,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.load(response)


def list_people(
    root: Path,
    set_id: str,
    *,
    search: str = "",
    page: int = 0,
    page_size: int = 50,
) -> dict[str, Any]:
    """Paginated people list across all members of a Powerset set."""
    sid = set_id.strip()
    if not sid:
        raise ValueError("set_id is required")
    params: dict[str, str | int] = {
        "page": max(0, int(page)),
        "page_size": max(1, min(200, int(page_size))),
    }
    if search.strip():
        params["search"] = search.strip()
    qs = urllib.parse.urlencode(params)
    return _get(root, f"/v2/set-contacts/{urllib.parse.quote(sid)}?{qs}")


def person_detail(root: Path, person_id: str) -> dict[str, Any]:
    """Full profile (with current + past work history) for one person visible in requester sets."""
    pid = person_id.strip()
    if not pid:
        raise ValueError("person_id is required")
    return _get(root, f"/v2/contacts/person/{urllib.parse.quote(pid)}")
