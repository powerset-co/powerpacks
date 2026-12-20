"""Resolve per-person Gmail operator mailbox email(s) from canonical pipeline provenance.

Every Gmail contact imported into Powerpacks records its originating mailbox folder in
`source_artifacts` (`.powerpacks/network-import/discover/gmail/<account>/...`):
  1. `local_person_profiles.source_artifacts` (populated by `realize.py` -> `merged/people.csv` -> DuckDB)
  2. `deep-context-v2.sqlite` (`candidates.import_json` joined through `current_parent` / `families`,
     and `bundles.payload_json` `email_headers` for older single-dir imports) for already-built
     indexes that predate `realize.py` preserving `source_artifacts`.

No ad-hoc CSV mailbox discovery or external archive fallback is used to guess mailboxes; per-account
discovery CSVs are consulted only to split interaction counts across mailboxes already proven by
the pipeline.
"""

from __future__ import annotations

import csv
import json
import re
import sqlite3
from dataclasses import dataclass, field
from email.utils import getaddresses
from pathlib import Path
from typing import Any, Mapping

_GMAIL_ARTIFACT_DIR_RE = re.compile(r"(?:^|[/\\])discover[/\\]gmail[/\\]([^/\\]+)[/\\]", re.IGNORECASE)
_STORE_RELATIVE = Path("deep-context") / "deep-context-v2.sqlite"


def _iter_strings(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        if raw.startswith("["):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    return [str(item) for item in parsed if item]
            except ValueError:
                pass
        return [raw]
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if item]
    return []


def _parse_int(value: Any) -> int:
    if value is None or value == "":
        return 0
    try:
        return max(0, int(float(value)))
    except (TypeError, ValueError):
        return 0


def _collect_mailbox_dirs(gmail_root: Path) -> list[tuple[str, Path, str]]:
    """Return [(folder_name_lower, folder_path, mailbox_email_lower), ...] from Gmail manifests."""
    entries: list[tuple[str, Path, str]] = []
    seen_dirs: set[Path] = set()
    manifest_path = gmail_root / "manifest.json"
    manifest: dict[str, Any] = {}
    if manifest_path.is_file():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                manifest = loaded
        except (OSError, ValueError):
            manifest = {}

    for child in manifest.get("children") or []:
        if not isinstance(child, dict):
            continue
        mailbox = str(child.get("account_email") or "").strip().lower()
        art_dir = str(child.get("artifact_dir") or "").strip()
        if not mailbox or "@" not in mailbox or not art_dir:
            continue
        folder_name = Path(art_dir).name.strip()
        if not folder_name:
            continue
        folder_path = gmail_root / folder_name
        resolved = folder_path.resolve()
        if resolved in seen_dirs:
            continue
        seen_dirs.add(resolved)
        entries.append((folder_name.lower(), folder_path, mailbox))

    if gmail_root.is_dir():
        for child_manifest in sorted(gmail_root.glob("*/manifest.json")):
            folder_path = child_manifest.parent
            resolved = folder_path.resolve()
            if resolved in seen_dirs:
                continue
            try:
                data = json.loads(child_manifest.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            mailbox = str(data.get("account_email") or "").strip().lower()
            if not mailbox or "@" not in mailbox:
                continue
            seen_dirs.add(resolved)
            entries.append((folder_path.name.strip().lower(), folder_path, mailbox))

    return entries


def _mailboxes_from_artifacts(source_artifacts: Any, dir_to_mailbox: Mapping[str, str]) -> set[str]:
    found: set[str] = set()
    if not dir_to_mailbox:
        return found
    for path_text in _iter_strings(source_artifacts):
        match = _GMAIL_ARTIFACT_DIR_RE.search(path_text)
        if not match:
            continue
        folder = match.group(1).strip().lower()
        mailbox = dir_to_mailbox.get(folder)
        if mailbox:
            found.add(mailbox)
    return found


@dataclass(frozen=True)
class _CandidateBundle:
    """Observed Gmail mailbox counts from one candidate's bounded Deep Context bundle sample."""

    mailbox_counts: Mapping[str, int] = field(default_factory=dict)
    unmatched_messages: int = 0
    owner_mailbox_count: int = 0


def _mailboxes_from_bundle(payload_json: str, known_mailboxes: set[str]) -> _CandidateBundle:
    """Extract operator mailbox evidence from one candidate's bounded Deep Context bundle email_headers."""
    if not payload_json:
        return _CandidateBundle(owner_mailbox_count=len(known_mailboxes))
    try:
        payload = json.loads(payload_json)
    except ValueError:
        return _CandidateBundle(owner_mailbox_count=len(known_mailboxes))
    if not isinstance(payload, dict):
        return _CandidateBundle(owner_mailbox_count=len(known_mailboxes))
    counts: dict[str, int] = {}
    unmatched = 0
    max_owners = len(known_mailboxes)
    for msg in payload.get("messages") or []:
        if not isinstance(msg, dict) or msg.get("channel") != "gmail":
            continue
        headers = msg.get("email_headers")
        if not isinstance(headers, dict):
            unmatched += 1
            continue
        owner_addrs = {
            str(addr).strip().lower()
            for addr in (headers.get("account_emails") or [])
            if str(addr or "").strip() and "@" in str(addr)
        } | known_mailboxes
        max_owners = max(max_owners, len(owner_addrs))
        if not owner_addrs:
            unmatched += 1
            continue
        raw_fields: list[str] = []
        sender = headers.get("sender")
        if isinstance(sender, str) and sender.strip():
            raw_fields.append(sender)
        for key in ("to", "cc", "bcc", "recipients"):
            raw_fields.extend(_iter_strings(headers.get(key)))
        matched_this_msg: set[str] = set()
        for _, addr in getaddresses(raw_fields):
            norm = addr.strip().lower()
            if norm and norm in owner_addrs:
                matched_this_msg.add(norm)
        if not matched_this_msg:
            unmatched += 1
            continue
        for mb in matched_this_msg:
            counts[mb] = counts.get(mb, 0) + 1
    return _CandidateBundle(
        mailbox_counts=counts,
        unmatched_messages=unmatched,
        owner_mailbox_count=max_owners,
    )


def _load_deep_context_mailboxes(
    store_path: Path,
    dir_to_mailbox: Mapping[str, str],
) -> tuple[
    dict[str, set[str]],
    dict[str, set[str]],
    dict[str, _CandidateBundle],
    dict[str, set[str]],
    dict[str, set[str]],
]:
    """Read canonical Gmail mailbox provenance from deep-context-v2.sqlite.

    Stores non-artifact candidate bundles keyed by `candidate_id` (referenced by slug/email ID sets)
    so overlapping slug/email lookups evaluate each candidate's bundle evidence exactly once.
    """
    slug_to_mailboxes: dict[str, set[str]] = {}
    contact_to_mailboxes: dict[str, set[str]] = {}
    candidate_bundles: dict[str, _CandidateBundle] = {}
    slug_to_bundle_cids: dict[str, set[str]] = {}
    contact_to_bundle_cids: dict[str, set[str]] = {}
    if not store_path.is_file():
        return slug_to_mailboxes, contact_to_mailboxes, candidate_bundles, slug_to_bundle_cids, contact_to_bundle_cids
    known_mailboxes = set(dir_to_mailbox.values())
    try:
        with sqlite3.connect(f"file:{store_path}?mode=ro", uri=True) as conn:
            tables = {
                str(r[0])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')").fetchall()
            }
            if not {"candidates", "candidate_sources"} <= tables:
                return (
                    slug_to_mailboxes,
                    contact_to_mailboxes,
                    candidate_bundles,
                    slug_to_bundle_cids,
                    contact_to_bundle_cids,
                )

            has_families = {"families", "current_parent"} <= tables
            has_bundles = "bundles" in tables
            has_identifiers = "candidate_identifiers" in tables

            cand_to_slugs: dict[str, set[str]] = {}
            if has_families:
                for cid, slug in conn.execute(
                    "SELECT cp.candidate_id, lower(f.public_identifier) "
                    "FROM current_parent cp "
                    "JOIN families f ON f.parent_id = cp.parent_id "
                    "WHERE coalesce(f.public_identifier, '') != ''"
                ).fetchall():
                    if cid and slug:
                        cand_to_slugs.setdefault(str(cid), set()).add(str(slug))

            cand_to_emails: dict[str, set[str]] = {}
            if has_identifiers:
                for cid, email in conn.execute(
                    "SELECT candidate_id, lower(normalized_value) "
                    "FROM candidate_identifiers WHERE kind = 'email' AND coalesce(normalized_value, '') != ''"
                ).fetchall():
                    if cid and email and "@" in str(email):
                        cand_to_emails.setdefault(str(cid), set()).add(str(email))

            bundle_sql = (
                "LEFT JOIN bundles b ON b.candidate_id = c.candidate_id"
                if has_bundles
                else ""
            )
            bundle_col = "b.payload_json" if has_bundles else "NULL"
            rows = conn.execute(
                f"SELECT c.candidate_id, c.import_json, {bundle_col} "
                "FROM candidates c "
                "JOIN candidate_sources cs ON cs.candidate_id = c.candidate_id "
                f"{bundle_sql} "
                "WHERE cs.source IN ('gmail_msgvault', 'gmail')"
            ).fetchall()

            for row_idx, (cid, import_json, bundle_json) in enumerate(rows):
                cid_str = str(cid or f"__row_{row_idx}")
                try:
                    imp = json.loads(import_json) if import_json else {}
                except ValueError:
                    imp = {}
                if not isinstance(imp, dict):
                    imp = {}

                artifact_mailboxes = _mailboxes_from_artifacts(imp.get("source_artifacts"), dir_to_mailbox)

                emails = set(cand_to_emails.get(cid_str, ()))
                primary = str(imp.get("primary_email") or "").strip().lower()
                if primary and "@" in primary:
                    emails.add(primary)
                for extra in _iter_strings(imp.get("all_emails")):
                    norm = extra.strip().lower()
                    if norm and "@" in norm:
                        emails.add(norm)

                if artifact_mailboxes:
                    for slug in cand_to_slugs.get(cid_str, ()):
                        slug_to_mailboxes.setdefault(slug, set()).update(artifact_mailboxes)
                    for email in emails:
                        contact_to_mailboxes.setdefault(email, set()).update(artifact_mailboxes)
                else:
                    if cid_str not in candidate_bundles:
                        candidate_bundles[cid_str] = _mailboxes_from_bundle(str(bundle_json or ""), known_mailboxes)
                    for slug in cand_to_slugs.get(cid_str, ()):
                        slug_to_bundle_cids.setdefault(slug, set()).add(cid_str)
                    for email in emails:
                        contact_to_bundle_cids.setdefault(email, set()).add(cid_str)
    except sqlite3.Error:
        return {}, {}, {}, {}, {}
    return slug_to_mailboxes, contact_to_mailboxes, candidate_bundles, slug_to_bundle_cids, contact_to_bundle_cids


def _load_per_mailbox_counts(
    mailbox_dirs: list[tuple[str, Path, str]],
) -> dict[str, dict[str, int]]:
    """Load optional per-(contact_email, mailbox) message counts to split counts across proven mailboxes."""
    counts: dict[str, dict[str, int]] = {}
    for _, folder_path, mailbox in mailbox_dirs:
        agg_path = folder_path / "gmail_contacts_aggregated.csv"
        if not agg_path.is_file():
            continue
        try:
            with agg_path.open(encoding="utf-8", newline="") as handle:
                for row in csv.DictReader(handle):
                    email = str(row.get("email") or "").strip().lower()
                    if not email or "@" not in email:
                        continue
                    msg_count = _parse_int(row.get("total_messages"))
                    bucket = counts.setdefault(email, {})
                    bucket[mailbox] = max(bucket.get(mailbox, 0), msg_count)
        except OSError:
            continue
    return counts


@dataclass(frozen=True)
class GmailAccountIndex:
    """Canonical map of pipeline Gmail provenance to operator mailboxes."""

    dir_to_mailbox: Mapping[str, str] = field(default_factory=dict)
    slug_to_mailboxes: Mapping[str, set[str]] = field(default_factory=dict)
    contact_email_to_mailboxes: Mapping[str, set[str]] = field(default_factory=dict)
    candidate_bundles: Mapping[str, _CandidateBundle] = field(default_factory=dict)
    slug_to_bundle_cids: Mapping[str, set[str]] = field(default_factory=dict)
    contact_email_to_bundle_cids: Mapping[str, set[str]] = field(default_factory=dict)
    # Count splits only; never used to discover mailboxes not proven by pipeline provenance.
    contact_email_mailbox_counts: Mapping[str, Mapping[str, int]] = field(default_factory=dict)

    def _contact_emails(self, primary_email: Any, all_emails: Any) -> list[str]:
        emails: list[str] = []
        seen: set[str] = set()
        if isinstance(primary_email, str):
            norm = primary_email.strip().lower()
            if norm and "@" in norm and norm not in seen:
                seen.add(norm)
                emails.append(norm)
        for raw in _iter_strings(all_emails):
            norm = raw.strip().lower()
            if norm and "@" in norm and norm not in seen:
                seen.add(norm)
                emails.append(norm)
        return emails

    def _collect_bundle_cids(self, slug: str, person_emails: list[str]) -> set[str]:
        cids: set[str] = set()
        if slug:
            cids.update(self.slug_to_bundle_cids.get(slug, ()))
        for contact_email in person_emails:
            cids.update(self.contact_email_to_bundle_cids.get(contact_email, ()))
        return cids

    def _resolve_provenance(
        self,
        *,
        public_identifier: Any = None,
        primary_email: Any = None,
        all_emails: Any = None,
        source_artifacts: Any = None,
        fallback_interactions: int = 0,
    ) -> tuple[set[str], list[str], bool]:
        """Return (proven_mailboxes, person_emails, is_exhaustive).

        Always combines exhaustive artifact provenance AND any legacy/sampled bundle evidence across
        all distinct merged candidates of the person (deduplicated by candidate_id) before checking
        exclusivity.
        """
        exhaustive: set[str] = set()
        exhaustive.update(_mailboxes_from_artifacts(source_artifacts, self.dir_to_mailbox))

        slug = str(public_identifier or "").strip().lower()
        if slug:
            exhaustive.update(self.slug_to_mailboxes.get(slug, ()))

        person_emails = self._contact_emails(primary_email, all_emails)
        for contact_email in person_emails:
            exhaustive.update(self.contact_email_to_mailboxes.get(contact_email, ()))

        bundle_cids = self._collect_bundle_cids(slug, person_emails)
        bundle_mailboxes: set[str] = set()
        observed_total = 0
        unmatched_total = 0
        max_owners = len(set(self.dir_to_mailbox.values()))
        for cid in bundle_cids:
            ev = self.candidate_bundles.get(cid)
            if ev is None:
                continue
            bundle_mailboxes.update(ev.mailbox_counts)
            observed_total += sum(ev.mailbox_counts.values())
            unmatched_total += ev.unmatched_messages
            max_owners = max(max_owners, ev.owner_mailbox_count)

        proven = exhaustive | bundle_mailboxes
        if not proven:
            return set(), person_emails, False

        # If every merged Gmail candidate had exhaustive artifact provenance (no non-artifact /
        # sampled-bundle candidate contributed to this person), exclusivity is exhaustively known.
        if not bundle_cids:
            return proven, person_emails, True

        # Mixed or bundle-only provenance: a capped bundle sample can prove a mailbox participated,
        # but only establishes exclusivity when (a) only one mailbox was observed/proven AND
        # (b) either there is at most one configured operator mailbox OR every recorded interaction
        # is accounted for across distinct candidate bundles with zero unmatched messages.
        all_interactions_observed = (
            fallback_interactions > 0
            and unmatched_total == 0
            and observed_total >= int(fallback_interactions)
        )
        is_exhaustive = len(proven) == 1 and (max_owners <= 1 or all_interactions_observed)
        return proven, person_emails, is_exhaustive

    def mailboxes_for_person(
        self,
        *,
        public_identifier: Any = None,
        primary_email: Any = None,
        all_emails: Any = None,
        source_artifacts: Any = None,
        fallback_interactions: int = 0,
    ) -> list[tuple[str, int]]:
        """Return [(mailbox_email, interactions), ...] ordered by (-interactions, mailbox_email)."""
        proven, person_emails, is_exhaustive = self._resolve_provenance(
            public_identifier=public_identifier,
            primary_email=primary_email,
            all_emails=all_emails,
            source_artifacts=source_artifacts,
            fallback_interactions=fallback_interactions,
        )
        if not proven:
            return []

        counts: dict[str, int] = {mb: 0 for mb in proven}
        for contact_email in person_emails:
            mb_counts = self.contact_email_mailbox_counts.get(contact_email, {})
            for mb in proven:
                if mb in mb_counts:
                    counts[mb] += mb_counts[mb]

        if len(counts) == 1 and is_exhaustive:
            sole_mailbox = next(iter(counts))
            if counts[sole_mailbox] == 0 and fallback_interactions > 0:
                counts[sole_mailbox] = int(fallback_interactions)

        return sorted(counts.items(), key=lambda item: (-item[1], item[0]))

    def exclusive_mailbox_for_person(
        self,
        *,
        public_identifier: Any = None,
        primary_email: Any = None,
        all_emails: Any = None,
        source_artifacts: Any = None,
        fallback_interactions: int = 0,
    ) -> str | None:
        """Return the sole operator mailbox only when pipeline provenance exhaustively proves exclusivity."""
        proven, _, is_exhaustive = self._resolve_provenance(
            public_identifier=public_identifier,
            primary_email=primary_email,
            all_emails=all_emails,
            source_artifacts=source_artifacts,
            fallback_interactions=fallback_interactions,
        )
        if is_exhaustive and len(proven) == 1:
            return next(iter(proven))
        return None

    def mailboxes_by_contact_email(
        self,
        *,
        public_identifier: Any = None,
        primary_email: Any = None,
        all_emails: Any = None,
    ) -> dict[str, list[tuple[str, int]]]:
        """Return {contact_email: [(mailbox_email, interactions), ...]} only when all emails are exhaustively proven.

        Returns an empty dict if any merged candidate of the person relies on non-artifact / bundle
        evidence, preventing partial per-email splits from dropping aggregate interactions.
        """
        slug = str(public_identifier or "").strip().lower()
        person_emails = self._contact_emails(primary_email, all_emails)
        if self._collect_bundle_cids(slug, person_emails):
            return {}
        out: dict[str, list[tuple[str, int]]] = {}
        for contact_email in person_emails:
            proven = self.contact_email_to_mailboxes.get(contact_email)
            if not proven:
                continue
            mb_counts = self.contact_email_mailbox_counts.get(contact_email, {})
            pairs = [(mb, mb_counts.get(mb, 0)) for mb in proven]
            out[contact_email] = sorted(pairs, key=lambda item: (-item[1], item[0]))
        return out


def load_gmail_contact_accounts(data_root: Path) -> GmailAccountIndex:
    """Load canonical Gmail mailbox provenance from manifests + deep-context-v2.sqlite."""
    gmail_root = data_root / "network-import" / "discover" / "gmail"
    mailbox_dirs = _collect_mailbox_dirs(gmail_root)
    dir_to_mailbox = {folder_name: mailbox for folder_name, _, mailbox in mailbox_dirs if folder_name}
    (
        slug_to_mailboxes,
        contact_to_mailboxes,
        candidate_bundles,
        slug_to_bundle_cids,
        contact_to_bundle_cids,
    ) = _load_deep_context_mailboxes(
        data_root / _STORE_RELATIVE,
        dir_to_mailbox,
    )
    count_splits = _load_per_mailbox_counts(mailbox_dirs)
    return GmailAccountIndex(
        dir_to_mailbox=dir_to_mailbox,
        slug_to_mailboxes=slug_to_mailboxes,
        contact_email_to_mailboxes=contact_to_mailboxes,
        candidate_bundles=candidate_bundles,
        slug_to_bundle_cids=slug_to_bundle_cids,
        contact_email_to_bundle_cids=contact_to_bundle_cids,
        contact_email_mailbox_counts=count_splits,
    )
