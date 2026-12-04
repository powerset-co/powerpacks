"""The one thing shared search code needs from a search backend.

Shared search code (this package) never imports a database client. It speaks
TurboPuffer-style filter tuples, e.g. ``("And", [("country", "In", ["US"]),
("position_title", "IGlob", "*cfo*")])``, against logical namespaces
(``"people"``, ``"summaries"``, ...). Each runtime hands it a backend:

- network-search-api: TurboPuffer (``api_v2/search/shared_backend.py``)
- powerpacks local search: DuckDB (``local_search_backend.DuckDBBackend``)

Add a method here only when a shared stage needs it, and implement it on both.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Protocol


class SearchBackend(Protocol):
    async def filter_rows(
        self,
        namespace: str,
        filters: Optional[tuple],
        include_attributes: List[str],
    ) -> List[Dict[str, Any]]:
        """Every row matching ``filters`` (no ranking, no cap): ``[{"id": ..., attr: value}]``."""
        ...
