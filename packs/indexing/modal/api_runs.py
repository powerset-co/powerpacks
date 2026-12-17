"""The index runs through the Powerset API (network-search-api, /v2/powerpacks/modal): upload an
input file, start a run, read its status, download an output. The laptop signs in with its Powerset
credentials and holds no Modal token for these; the API derives the operator from the account.
Transfers use gzip level 6; deploy the API gzip routes before releasing this client.

Created: 2026-10-26
"""
from __future__ import annotations

import gzip
import hashlib
import http.client
import json
import os
import shutil
import tempfile
import time
import urllib.error
import urllib.request
import zlib
from collections.abc import Callable
from pathlib import Path

from packs.powerset.primitives.auth import auth
from packs.powerset.primitives.pull_runtime_keys.pull_runtime_keys import DEFAULT_API_BASE

PREFIX = "/v2/powerpacks/modal"


TRANSIENT_HTTP_CODES: frozenset[int] = frozenset({408, 429, 500, 502, 503, 504})
DEFAULT_API_RETRY_BACKOFF: tuple[float, ...] = (2.0, 5.0, 15.0)
DEFAULT_STALE_RETRY_BACKOFF: tuple[float, ...] = (5.0, 15.0, 30.0)


class RunError(RuntimeError):
    """The API refused or could not answer; the message is what it said."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code

    @property
    def transient(self) -> bool:
        return self.status_code in TRANSIENT_HTTP_CODES


class StaleArtifactError(RunError):
    """A downloaded run artifact did not match the run's published digest or manifest."""


def is_transient_error(exc: BaseException) -> bool:
    """Whether `exc` is a retryable transport, server 5xx/429, truncated stream, or stale-volume error."""
    if isinstance(exc, StaleArtifactError):
        return True
    if isinstance(exc, RunError):
        return exc.transient
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in TRANSIENT_HTTP_CODES
    return isinstance(exc, (OSError, http.client.HTTPException, EOFError, zlib.error))


def _base() -> str:
    return os.environ.get("POWERSET_API_URL", DEFAULT_API_BASE).rstrip("/") + PREFIX


def _token() -> str:
    credentials = auth._credentials_with_fresh_token(
        Path(os.environ.get("POWERPACKS_CREDENTIALS_PATH", str(auth.DEFAULT_CREDENTIALS_PATH))),
        os.environ.get("POWERPACKS_AUTH0_DOMAIN"), os.environ.get("POWERPACKS_AUTH0_CLIENT_ID"))
    return str(credentials["access_token"])


def _call(
    method: str,
    path: str,
    body: dict | None = None,
    timeout: int = 60,
    *,
    backoff: tuple[float, ...] = DEFAULT_API_RETRY_BACKOFF,
) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    for attempt in range(len(backoff) + 1):
        request = urllib.request.Request(_base() + path, data=data, method=method, headers={
            "Authorization": f"Bearer {_token()}", "Accept": "application/json",
            **({"Content-Type": "application/json"} if data is not None else {})})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and method == "GET":
                return {}
            err = RunError(
                f"{method} {path}: HTTP {exc.code} {exc.read().decode('utf-8', 'replace')[:300]}",
                status_code=exc.code,
            )
            if err.transient and attempt < len(backoff):
                delay = backoff[attempt]
                print(f"retrying {method} {path} after HTTP {exc.code}; waiting {delay:g}s", flush=True)
                time.sleep(delay)
                continue
            raise err from exc
        except (OSError, http.client.HTTPException) as exc:
            if attempt < len(backoff):
                delay = backoff[attempt]
                print(f"retrying {method} {path} after {type(exc).__name__} ({exc}); waiting {delay:g}s", flush=True)
                time.sleep(delay)
                continue
            raise
    raise AssertionError("unreachable")


def upload(path: Path, name: str, *, backoff: tuple[float, ...] = DEFAULT_API_RETRY_BACKOFF) -> str:
    """Puts one input file where the API can reach it; returns the object name to start a run with."""
    with tempfile.TemporaryFile() as handle:
        with path.open("rb") as source, gzip.GzipFile(fileobj=handle, mode="wb", compresslevel=6, mtime=0) as compressed:
            shutil.copyfileobj(source, compressed, length=1 << 20)
        size = handle.tell()
        for attempt in range(len(backoff) + 1):
            handle.seek(0)
            session = _call("POST", "/uploads", {"name": name + ".gz"}, backoff=backoff)
            request = urllib.request.Request(session["upload_url"], data=handle, method="PUT", headers={
                "Content-Type": "application/octet-stream", "Content-Length": str(size)})
            try:
                with urllib.request.urlopen(request, timeout=3600):
                    return str(session["object"])
            except Exception as exc:  # noqa: BLE001 - retry transient GCS upload transport/5xx errors
                if is_transient_error(exc) and attempt < len(backoff):
                    delay = backoff[attempt]
                    print(f"retrying upload {name} after {type(exc).__name__} ({exc}); waiting {delay:g}s", flush=True)
                    time.sleep(delay)
                    continue
                raise
    raise AssertionError("unreachable")


def start(kind: str, object_name: str, **params: object) -> str:
    """Starts a run (`import-linkedin` or `index-people`) over an uploaded input; returns its label."""
    return str(_call("POST", f"/runs/{kind}", {"object": object_name, **params}, timeout=600)["label"])


def status(label: str) -> dict | None:
    """The run's status.json, or None before the run has written one."""
    # Single attempt here: callers (`watch_run`, `linkedin_setup.watch`) own the poll/backoff loop.
    return _call("GET", f"/runs/{label}", backoff=()) or None


def download(
    label: str,
    name: str,
    target: Path,
    *,
    expected_bytes: int | None = None,
    expected_sha256: str | None = None,
    verify: Callable[[Path], str | None] | None = None,
) -> int:
    """Streams one output file to `target` (the previous copy renamed .bkup); bytes written, -1 if
    the API has no such file.

    When `expected_bytes`, `expected_sha256`, or `verify` is provided, the staged `.tmp` file is
    validated BEFORE replacing `target`; a mismatch unlinks `.tmp` and raises `StaleArtifactError`,
    leaving any previous `target` untouched.
    """
    request = urllib.request.Request(f"{_base()}/runs/{label}/files/{name}.gz",
                                     headers={"Authorization": f"Bearer {_token()}"})
    try:
        response = urllib.request.urlopen(request, timeout=3600)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return -1
        raise RunError(f"GET {label}/files/{name}: HTTP {exc.code}", status_code=exc.code) from exc
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    written = 0
    digest = hashlib.sha256() if expected_sha256 else None
    try:
        with response, gzip.GzipFile(fileobj=response, mode="rb") as source, tmp.open("wb") as handle:
            for chunk in iter(lambda: source.read(1 << 20), b""):
                handle.write(chunk)
                if digest is not None:
                    digest.update(chunk)
                written += len(chunk)
        if expected_bytes is not None and written != expected_bytes:
            raise StaleArtifactError(
                f"{label}/{name} size mismatch: downloaded {written} bytes, expected {expected_bytes}"
            )
        if expected_sha256 and digest is not None and digest.hexdigest() != expected_sha256:
            raise StaleArtifactError(
                f"{label}/{name} sha256 mismatch: downloaded {digest.hexdigest()[:12]}, expected {expected_sha256[:12]}"
            )
        if verify is not None:
            reason = verify(tmp)
            if reason:
                raise StaleArtifactError(f"{label}/{name} verification failed: {reason}")
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    if target.exists():
        backup = target.with_name(target.name + ".bkup")
        target.replace(backup)
        print(f"existing {target.name} renamed to {backup.name}")
    tmp.replace(target)
    return written


def verify_duckdb_matches_manifest(db_path: Path, manifest_path: Path) -> str | None:
    """Confirm a staged DuckDB matches the table counts in its companion manifest.json.

    Catches a stale Modal Volume read even when talking to a server build that does not yet
    publish artifact hashes in `status.json`. Returns None on match or an error reason.
    """
    if not manifest_path.is_file():
        return None
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    tables = manifest.get("tables") if isinstance(manifest, dict) else None
    if not isinstance(tables, dict):
        return None
    checked = {
        table: int(tables[table])
        for table in ("local_person_profiles", "local_people_positions")
        if isinstance(tables.get(table), int)
    }
    if not checked:
        return None
    import duckdb

    try:
        con = duckdb.connect(str(db_path), read_only=True)
        try:
            for table, expected in checked.items():
                actual = int(con.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0])
                if actual != expected:
                    return f"{table}={actual} != manifest {expected}"
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001 - corrupt/partial DuckDB should retry cleanly
        return f"could not read DuckDB ({type(exc).__name__}: {exc})"
    return None


def download_with_retry(
    label: str,
    name: str,
    target: Path,
    *,
    artifact: dict | None = None,
    verify: Callable[[Path], str | None] | None = None,
    backoff: tuple[float, ...] = DEFAULT_STALE_RETRY_BACKOFF,
) -> int:
    """Download `name` and retry when Modal Volume propagation serves a stale copy."""
    expected_bytes = (
        int(artifact["bytes"])
        if isinstance(artifact, dict) and isinstance(artifact.get("bytes"), int)
        else None
    )
    expected_sha256 = (
        str(artifact["sha256"])
        if isinstance(artifact, dict) and isinstance(artifact.get("sha256"), str) and artifact["sha256"]
        else None
    )
    kwargs: dict = {}
    if expected_bytes is not None:
        kwargs["expected_bytes"] = expected_bytes
    if expected_sha256 is not None:
        kwargs["expected_sha256"] = expected_sha256
    if verify is not None:
        kwargs["verify"] = verify

    for attempt in range(len(backoff) + 1):
        try:
            return download(label, name, target, **kwargs)
        except Exception as exc:  # noqa: BLE001 - retry stale volume reads and transient transfer errors
            if not is_transient_error(exc) or attempt >= len(backoff):
                raise
            delay = backoff[attempt]
            reason = "stale volume read" if isinstance(exc, StaleArtifactError) else type(exc).__name__
            print(f"retrying {label}/{name} after {reason} ({exc}); waiting {delay:g}s", flush=True)
            time.sleep(delay)
    raise AssertionError("unreachable")
