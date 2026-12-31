"""One call to the Powerset API (network-search-api) as the signed-in user.

Everything cloud in powerpacks goes through here: no install reads Postgres or TurboPuffer.

Changelog:
  2026-11-17: asks for gzip, so a page of profiles crosses the wire at about a quarter of its size.
  2026-11-16: created; the cloud's people, sets, attribution and companies come only from the API.
"""

from __future__ import annotations

from collections import deque
import base64
import gzip
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from packs.powerset.primitives.pull_runtime_keys import pull_runtime_keys

_TRANSIENT_ERRORS = (
    urllib.error.URLError,
    TimeoutError,
    ConnectionError,
    EOFError,
    json.JSONDecodeError,
)
_AUTH_OR_MISSING_STATUSES = frozenset({401, 403, 404})
_BISECTABLE_STATUSES = frozenset({400, 422, 500, 504})
_MAX_BISECT_ERRORS = 24
_MAX_ZERO_SUCCESS_BISECT_ERRORS = 4


def _is_retryable_error(exc: Exception) -> bool:
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code == 429 or exc.code >= 500
    return isinstance(exc, _TRANSIENT_ERRORS)


def _is_bisectable_error(exc: Exception) -> bool:
    return isinstance(exc, urllib.error.HTTPError) and exc.code in _BISECTABLE_STATUSES


def _call_with_retry(
    env_file: Path | None,
    path: str,
    body: Any = None,
    *,
    method: str | None = None,
    timeout: int = 60,
    tries: int = 3,
    backoff_seconds: float = 0.5,
) -> Any:
    """Call the Powerset API, retrying transient 5xx/429 and transport failures."""
    attempts = max(1, int(tries))
    kwargs: dict[str, Any] = {}
    if method is not None:
        kwargs["method"] = method
    if timeout != 60:
        kwargs["timeout"] = timeout
    for attempt in range(attempts):
        try:
            return call(env_file, path, body, **kwargs)
        except Exception as exc:
            if attempt + 1 >= attempts or not _is_retryable_error(exc):
                raise
            time.sleep(backoff_seconds * (2 ** attempt))


def call(env_file: Path | None, path: str, body: Any = None, *, method: str | None = None, timeout: int = 60) -> Any:
    """GET, or POST with a JSON body; {} for a reply with no body (a DELETE's 204). HTTP errors raise."""
    request = urllib.request.Request(
        pull_runtime_keys.api_base(env_file) + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {pull_runtime_keys.bearer_token(env_file)}",
                 "Content-Type": "application/json", "Accept-Encoding": "gzip"},
        method=method,
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        return json.loads(raw or b"{}")


def quote(value: str) -> str:
    return urllib.parse.quote(value, safe="")


def signed_in_subject(credentials_path: Path | None = None) -> str | None:
    """The Auth0 subject of the saved sign-in (POWERPACKS_CREDENTIALS_PATH, else ~/.powerpacks), or None.
    Reads the local token only; no network."""
    path = credentials_path or Path(os.environ.get("POWERPACKS_CREDENTIALS_PATH") or Path.home() / ".powerpacks" / "credentials.json")
    try:
        token = str(json.loads(path.read_text()).get("access_token") or "")
        part = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))).get("sub")
    except Exception:
        return None


def personal_set_id(env_file: Path | None) -> str | None:
    """The signed-in user's personal set (GET /v2/sets): the scope of a search that named no set."""
    for row in call(env_file, "/v2/sets"):
        if row.get("is_personal") and row.get("role") == "owner":
            return str(row["id"])
    return None


def person_attribution(
    env_file: Path | None,
    set_id: str,
    person_ids: list[str],
    *,
    tries: int = 3,
    chunk_size: int = 500,
) -> dict[str, dict[str, Any]]:
    """Set-scoped source badges, warmth, and members per person (POST /v2/sets/{id}/person-attribution).

    Retries transient batch failures, preserves succeeded chunks across partial failures,
    and bisects failing multi-person batches on HTTP 400/422/500/504 so one bad person_id
    never drops attribution for the rest of the payload. Raises if auth fails or 0 batches succeed.
    """
    if not person_ids:
        return {}
    path = f"/v2/sets/{quote(set_id)}/person-attribution"
    size = max(1, int(chunk_size))
    out: dict[str, dict[str, Any]] = {}
    succeeded = 0
    failed_people = 0
    last_error: Exception | None = None

    def _record_rows(rows: Any) -> None:
        nonlocal succeeded
        succeeded += 1
        if isinstance(rows, list):
            out.update({str(row["person_id"]): row for row in rows})

    def _bisect(chunk: list[str]) -> None:
        nonlocal failed_people, last_error
        mid = len(chunk) // 2
        queue: deque[list[str]] = deque([chunk[:mid], chunk[mid:]])
        bisect_errors = 0
        bisect_successes = 0
        while queue:
            sub = queue.popleft()
            try:
                _record_rows(call(env_file, path, {"person_ids": sub}))
                bisect_successes += 1
            except urllib.error.HTTPError as exc:
                if exc.code in _AUTH_OR_MISSING_STATUSES:
                    raise
                last_error = exc
                bisect_errors += 1
                hit_limit = bisect_errors >= _MAX_BISECT_ERRORS or (
                    bisect_successes == 0 and bisect_errors >= _MAX_ZERO_SUCCESS_BISECT_ERRORS
                )
                if len(sub) > 1 and _is_bisectable_error(exc) and not hit_limit:
                    sub_mid = len(sub) // 2
                    queue.append(sub[:sub_mid])
                    queue.append(sub[sub_mid:])
                else:
                    failed_people += len(sub)
                    if hit_limit:
                        failed_people += sum(len(rest) for rest in queue)
                        queue.clear()
            except _TRANSIENT_ERRORS as exc:
                last_error = exc
                failed_people += len(sub) + sum(len(rest) for rest in queue)
                queue.clear()

    for start in range(0, len(person_ids), size):
        chunk = person_ids[start:start + size]
        try:
            _record_rows(_call_with_retry(env_file, path, {"person_ids": chunk}, tries=tries))
        except urllib.error.HTTPError as exc:
            if exc.code in _AUTH_OR_MISSING_STATUSES:
                raise
            last_error = exc
            if len(chunk) > 1 and _is_bisectable_error(exc):
                _bisect(chunk)
            else:
                failed_people += len(chunk)
        except _TRANSIENT_ERRORS as exc:
            last_error = exc
            failed_people += len(chunk)

    if failed_people:
        if succeeded == 0 and last_error is not None:
            raise last_error
        print(
            f"[person-attribution] partial failure: skipped {failed_people}/{len(person_ids)} "
            f"people ({type(last_error).__name__}: {last_error})",
            file=sys.stderr,
        )
    return out
