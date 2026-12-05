"""Protocols shared search code expects from concrete search backends.

Shared search code (this package) never imports a database client. Each runtime
hands it thin drivers:

- ``SearchBackend``: low-level filter scan used by ``packs.search.core.title_filter``
  (network-search-api TurboPuffer, powerpacks DuckDB).
- ``RetrievalDriver``: storage driver for ``packs.search.core.retriever``
  (network-search-api TurboPuffer + Postgres, powerpacks local DuckDB).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Protocol, TYPE_CHECKING

if TYPE_CHECKING:
    from .retriever import FilterOnlyOutput, RetrievalPlan, VerticalOutput


class SearchBackend(Protocol):
    async def filter_rows(
        self,
        namespace: str,
        filters: Optional[tuple],
        include_attributes: List[str],
    ) -> List[Dict[str, Any]]:
        """Every row matching ``filters`` (no ranking, no cap): ``[{"id": ..., attr: value}]``."""
        ...


class RetrievalDriver(Protocol):
    """Pluggable storage driver for ``packs.search.core.retriever``."""

    async def search_vertical(
        self,
        vertical: str,
        plan: "RetrievalPlan",
    ) -> "VerticalOutput":
        """Execute one vertical (``'role'``, ``'summary'``, or ``'company_signal'``)."""
        ...

    async def filter_only_people(
        self,
        plan: "RetrievalPlan",
    ) -> "FilterOnlyOutput":
        """Fetch matching person IDs / rows when no search vertical produces hits."""
        ...

    async def scope_person_ids(
        self,
        person_ids: List[str],
        plan: "RetrievalPlan",
    ) -> List[str]:
        """Enforce tenant/operator membership on shortcutted ``base_candidate_ids``."""
        ...

    async def fetch_priors(
        self,
        person_ids: List[str],
        prior_mode: str,
    ) -> Dict[str, float]:
        """Return ``{person_id: prior_score}`` in ``[0, 1]`` for filter-only ordering."""
        ...
