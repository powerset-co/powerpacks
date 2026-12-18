"""Opt-in, zero-LLM, Goldfish-inspired local Memory for Powerpacks."""

from packs.memory.builder import BuildCancelled, build_memory
from packs.memory.paths import SourcePaths, db_path, discover_sources, probe_sources, status_path
from packs.memory.runner import get_status, is_building, start_build, stop_build, wait_for_build
from packs.memory.search import get_person_detail, get_thread_detail, plan_query, search_memory

__all__ = [
    "BuildCancelled",
    "SourcePaths",
    "build_memory",
    "db_path",
    "discover_sources",
    "get_person_detail",
    "get_status",
    "get_thread_detail",
    "is_building",
    "plan_query",
    "probe_sources",
    "search_memory",
    "start_build",
    "status_path",
    "stop_build",
    "wait_for_build",
]
