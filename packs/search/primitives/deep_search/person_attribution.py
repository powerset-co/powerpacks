#!/usr/bin/env python3
"""Save set-scoped network attribution alongside search results, without rescoring."""

from __future__ import annotations

import argparse
import gzip
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from packs.ingestion.primitives.common.jsonio import write_json
from packs.shared import powerset_api


def _read_local_warmth(db_path: Path) -> dict[str, float]:
    """Read per-family warmth scores from deep-context-v2.sqlite next to the local index."""
    from packs.indexing.primitives.sync_cloud.sync_cloud import read_warmth

    store = db_path.parent.parent / "deep-context" / "deep-context-v2.sqlite"
    try:
        return read_warmth(store)
    except sqlite3.Error:
        return {}


def local_network_attribution(db_path: Path, person_ids: list[str]) -> dict[str, Any]:
    """Read saved source counts and warmth for the one owner of a local index."""
    import duckdb
    from dataclasses import asdict
    from packs.indexing.lib.gmail_accounts import load_gmail_contact_accounts
    from packs.indexing.primitives.upload_powerset.models import CLOUD_SOURCE_CHANNEL
    from packs.search.primitives.deep_search.results_web.model import (
        GmailAccountDetail,
        NetworkOperator,
        NetworkSource,
        PersonAttribution,
    )

    if not person_ids:
        return {}
    manifest_path = db_path.with_name("manifest.json")
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    operator_id = manifest.get("operator_id") or "local"
    owner_path = db_path.parent.parent / "deep-context" / "owner.json"
    owner = json.loads(owner_path.read_text()) if owner_path.exists() else {}
    operator_name = owner.get("name") or "Local network"
    with duckdb.connect(str(db_path), read_only=True) as conn:
        exists = conn.execute(
            "SELECT count(*) FROM information_schema.tables "
            "WHERE table_schema = 'main' AND table_name = 'local_person_profiles'"
        ).fetchone()
        if not exists or not exists[0]:
            return {}
        columns = {str(col[1]) for col in conn.execute("PRAGMA table_info(local_person_profiles)").fetchall()}
        if not {"person_id", "source_channels", "interaction_counts"} <= columns:
            return {}
        has_public_identifier = "public_identifier" in columns
        has_total = "total_interactions" in columns
        has_artifacts = "source_artifacts" in columns
        has_primary_email = "primary_email" in columns
        has_all_emails = "all_emails" in columns
        select_fields = [
            "person_id",
            "source_channels",
            "interaction_counts",
            "total_interactions" if has_total else "NULL",
            "public_identifier" if has_public_identifier else "NULL",
            "primary_email" if has_primary_email else "NULL",
            "all_emails" if has_all_emails else "NULL",
            "source_artifacts" if has_artifacts else "NULL",
        ]
        rows = conn.execute(
            f"SELECT {', '.join(select_fields)} "
            "FROM local_person_profiles WHERE person_id IN (SELECT unnest(?))",
            [person_ids],
        ).fetchall()
    warmth_by_slug = _read_local_warmth(db_path) if has_public_identifier else {}
    gmail_index = load_gmail_contact_accounts(db_path.parent.parent)
    result = {}
    for person_id, labels, raw_counts, total, public_identifier, primary_email, all_emails, source_artifacts in rows:
        counts = json.loads(raw_counts) if raw_counts else {}
        channels = sorted({CLOUD_SOURCE_CHANNEL.get(label, label) for label in labels or []} | counts.keys())
        sources = tuple(sorted(
            (NetworkSource(channel, int(counts.get(channel) or 0), 1) for channel in channels),
            key=lambda source: (-source.total_interactions, source.channel),
        ))
        slug = str(public_identifier or "").strip().lower()
        person_warmth = warmth_by_slug.get(slug) if slug else None
        gmail_interactions = int(counts.get("gmail") or 0)
        gmail_mailboxes = (
            gmail_index.mailboxes_for_person(
                public_identifier=slug,
                primary_email=primary_email,
                all_emails=all_emails,
                source_artifacts=source_artifacts,
                fallback_interactions=gmail_interactions,
            )
            if "gmail" in channels
            else []
        )
        gmail_details = tuple(
            GmailAccountDetail(email=mailbox, interactions=interactions)
            for mailbox, interactions in gmail_mailboxes
        )
        operator = NetworkOperator(
            operator_id=operator_id, operator_name=operator_name, channels=tuple(channels),
            gmail_interactions=gmail_interactions,
            message_interactions=sum(int(counts.get(channel) or 0) for channel in ("imessage", "whatsapp")),
            gmail_account_details=gmail_details,
            warmth=person_warmth,
        )
        result[person_id] = asdict(PersonAttribution(
            person_id=person_id, sources=sources, operators=(operator,),
            total_interactions=int(total or sum(source.total_interactions for source in sources)),
            warmth=person_warmth,
        ))
    return result


class HydratePersonAttribution:
    def __init__(self, run_dir: Path, *, env_file: Path | None = None,
                 results: dict[str, Any] | None = None) -> None:
        self.run_dir = run_dir
        self.env_file = env_file
        self._results = results

    def run(self, *, refresh: bool = False) -> dict[str, Any]:
        path = self.run_dir / "results.json"
        in_memory = self._results is not None
        results = self._results if in_memory else json.loads(path.read_text(encoding="utf-8"))
        retrieval = results.get("retrieval") or {}
        local = retrieval.get("backend") == "local"
        set_id = retrieval.get("set_id")
        if not local and not set_id:
            return {"status": "failed", "error": "Saved search has no set ID"}

        person_ids: set[str] = set()
        for group in (results.get('summary', {}).get('groups') or {}).values():
            person_ids.update(row['person'] for row in group)
        for iteration in results.get("iterations", []):
            person_ids.update(row["person"] for row in iteration.get("shortlist_grades", []))
            artifact = (iteration.get("arm", {}).get("artifacts") or {}).get("jsonl")
            if not artifact:
                continue
            rows_path = Path(artifact)
            if not rows_path.is_absolute():
                rows_path = ROOT / rows_path
            opener = gzip.open if rows_path.suffix == ".gz" else open
            with opener(rows_path, "rt", encoding="utf-8") as handle:
                person_ids.update(json.loads(line)["person_id"] for line in handle if line.strip())

        saved = results.get("person_attribution") or {}
        missing = sorted(person_ids if refresh else person_ids - saved.keys())
        if not missing:
            return {"status": "cached", "people": len(saved), "fetched": 0}
        try:
            if local:
                rows = local_network_attribution(Path(retrieval["db_path"]), missing)
            else:
                rows = powerset_api.person_attribution(self.env_file, set_id, missing)
        except (Exception, SystemExit) as exc:  # a signed-out bearer_token() raises SystemExit
            return {"status": "failed", "error": f"Network attribution lookup failed ({type(exc).__name__})"}

        fetched = {person_id: {"person_id": person_id, "sources": [], "operators": [],
                               "total_interactions": 0} for person_id in missing}
        fetched.update(rows)
        results["person_attribution"] = saved | fetched
        results.pop("person_attribution_error", None)
        if not in_memory:
            write_json(path, results)
        return {"status": "hydrated", "people": len(results["person_attribution"]),
                "fetched": len(fetched), "with_sources": sum(bool(row["sources"]) for row in fetched.values())}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument("--refresh", action="store_true", help="Refresh saved attribution without rescoring")
    args = parser.parse_args(argv)
    payload = HydratePersonAttribution(args.run_dir, env_file=args.env_file).run(refresh=args.refresh)
    print(json.dumps(payload, indent=2))
    return 0 if payload["status"] in {"hydrated", "cached", "skipped"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
