"""Opt-in background runner and fast O(1) status inspection for Powerpacks Memory v2.

NEVER spawns work on server boot or import. Work starts strictly when the user
calls ``POST /api/memory/build``.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from packs.memory.builder import build_memory, read_status_file
from packs.memory.paths import SourcePaths, db_path, discover_sources, probe_sources
from packs.memory.store import read_stats


@dataclass
class _ActiveJob:
    thread: threading.Thread
    cancel: threading.Event
    mode: str


_LOCK = threading.Lock()
_JOBS: dict[Path, _ActiveJob] = {}


def _key(root: Path) -> Path:
    return root.resolve()


def is_building(root: Path) -> bool:
    with _LOCK:
        job = _JOBS.get(_key(root))
        return job is not None and job.thread.is_alive()


def get_status(
    root: Path,
    *,
    paths: SourcePaths | None = None,
    use_probe_cache: bool = True,
) -> dict[str, Any]:
    """Return instant (<50ms) status without ever creating ``memory_v2.sqlite``."""
    resolved_paths = paths or discover_sources(root)
    building = is_building(root)
    stats = read_stats(root)
    built = stats is not None and (stats.get("entities", 0) > 0 or stats.get("threads", 0) > 0 or bool(stats.get("complete")))
    file_status = read_status_file(root)
    sources = probe_sources(resolved_paths, use_cache=use_probe_cache)

    progress: dict[str, Any] | None = None
    error: str | None = None
    if building:
        progress = file_status or {
            "status": "building",
            "stage": "starting",
            "done": 0,
            "total": 1,
            "percent": 0,
            "message": "Starting Memory build…",
            "started_at": "",
            "elapsed_seconds": 0.0,
        }
    elif file_status:
        st = file_status.get("status")
        if st == "error":
            error = str(file_status.get("error") or file_status.get("message") or "Memory build failed")
        elif st == "stopped":
            progress = file_status

    return {
        "built": built,
        "building": building,
        "db_exists": db_path(root).is_file(),
        "sources": sources,
        "stats": stats,
        "progress": progress,
        "error": error,
    }


def start_build(
    root: Path,
    *,
    mode: str = "incremental",
    paths: SourcePaths | None = None,
) -> dict[str, Any]:
    """Start a guarded opt-in background build thread if one is not already active."""
    if mode not in ("incremental", "rebuild"):
        raise ValueError("mode must be 'incremental' or 'rebuild'")

    key = _key(root)
    resolved_paths = paths or discover_sources(root)
    with _LOCK:
        existing = _JOBS.get(key)
        if existing is not None and existing.thread.is_alive():
            return get_status(root, paths=resolved_paths)

        cancel = threading.Event()

        def _worker() -> None:
            try:
                build_memory(root, mode=mode, paths=resolved_paths, cancel=cancel)
            except Exception:
                # Error details are already persisted to status_v2.json by build_memory().
                pass
            finally:
                with _LOCK:
                    cur = _JOBS.get(key)
                    if cur is not None and cur.thread is threading.current_thread():
                        _JOBS.pop(key, None)

        thread = threading.Thread(
            target=_worker,
            name=f"powerpacks-memory-{mode}",
            daemon=True,
        )
        _JOBS[key] = _ActiveJob(thread=thread, cancel=cancel, mode=mode)
        thread.start()

    return get_status(root, paths=resolved_paths, use_probe_cache=False)


def stop_build(root: Path, *, paths: SourcePaths | None = None) -> dict[str, Any]:
    """Signal the active build thread (if any) to stop cleanly."""
    with _LOCK:
        job = _JOBS.get(_key(root))
        if job is not None and job.thread.is_alive():
            job.cancel.set()
    return get_status(root, paths=paths)


def wait_for_build(root: Path, timeout: float = 30.0) -> bool:
    """Block until any active build for ``root`` finishes (used by tests)."""
    with _LOCK:
        job = _JOBS.get(_key(root))
    if job is None:
        return True
    job.thread.join(timeout=timeout)
    return not job.thread.is_alive()
