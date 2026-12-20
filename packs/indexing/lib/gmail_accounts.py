"""Resolve per-person Gmail operator mailbox email(s) from canonical pipeline `source_artifacts`.

Every Gmail contact imported through the per-account Gmail pipeline records its originating
mailbox folder in `source_artifacts` (`.powerpacks/network-import/discover/gmail/<account>/...`):
  1. `local_person_profiles.source_artifacts` (populated by `realize.py` -> `merged/people.csv` -> DuckDB)
  2. `deep-context-v2.sqlite` (`candidates.import_json` joined through `current_parent` / `families`)
     for already-built DuckDB indexes that predate `realize.py` preserving `source_artifacts`.

No CSV mailbox discovery, bundle-header sampling, or external archive fallback is used.
Per-account `gmail_contacts_aggregated.csv` files are consulted only to split interaction counts
across mailboxes already proven by `source_artifacts`.
"""

from __future__ import annotations

import csv
import json
import re
import sqlite3
from dataclasses import dataclass, field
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


def _load_deep_context_mailboxes(
    store_path: Path,
    dir_to_mailbox: Mapping[str, str],
) -> tuple[dict[str, set[str]], dict[str, set[str]], set[str], set[str]]:
    """Read canonical `source_artifacts` mailbox provenance from deep-context-v2.sqlite.

    Also records slugs/emails that have a Gmail candidate lacking per-account `source_artifacts`
    so callers never claim exclusive aggregate attribution when part of a family is unresolved.
    """
    slug_to_mailboxes: dict[str, set[str]] = {}
    contact_to_mailboxes: dict[str, set[str]] = {}
    unresolved_slugs: set[str] = set()
    unresolved_emails: set[str] = set()
    if not store_path.is_file() or not dir_to_mailbox:
        return slug_to_mailboxes, contact_to_mailboxes, unresolved_slugs, unresolved_emails
    try:
        with sqlite3.connect(f"file:{store_path}?mode=ro", uri=True) as conn:
            tables = {
                str(r[0])
                for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'view')").fetchall()
            }
            if not {"candidates", "candidate_sources"} <= tables:
                return slug_to_mailboxes, contact_to_mailboxes, unresolved_slugs, unresolved_emails

            has_families = {"families", "current_parent"} <= tables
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

            rows = conn.execute(
                "SELECT c.candidate_id, c.import_json "
                "FROM candidates c "
                "JOIN candidate_sources cs ON cs.candidate_id = c.candidate_id "
                "WHERE cs.source IN ('gmail_msgvault', 'gmail')"
            ).fetchall()

            for cid, import_json in rows:
                cid_str = str(cid or "")
                try:
                    imp = json.loads(import_json) if import_json else {}
                except ValueError:
                    imp = {}
                if not isinstance(imp, dict):
                    imp = {}

                slugs = cand_to_slugs.get(cid_str, set())
                emails = set(cand_to_emails.get(cid_str, ()))
                primary = str(imp.get("primary_email") or "").strip().lower()
                if primary and "@" in primary:
                    emails.add(primary)
                for extra in _iter_strings(imp.get("all_emails")):
                    norm = extra.strip().lower()
                    if norm and "@" in norm:
                        emails.add(norm)

                mailboxes = _mailboxes_from_artifacts(imp.get("source_artifacts"), dir_to_mailbox)
                if not mailboxes:
                    unresolved_slugs.update(slugs)
                    unresolved_emails.update(emails)
                    continue

                for slug in slugs:
                    slug_to_mailboxes.setdefault(slug, set()).update(mailboxes)
                for email in emails:
                    contact_to_mailboxes.setdefault(email, set()).update(mailboxes)
    except sqlite3.Error:
        return {}, {}, set(), set()
    return slug_to_mailboxes, contact_to_mailboxes, unresolved_slugs, unresolved_emails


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
    """Canonical map of pipeline `source_artifacts` provenance to operator mailboxes."""

    dir_to_mailbox: Mapping[str, str] = field(default_factory=dict)
    slug_to_mailboxes: Mapping[str, set[str]] = field(default_factory=dict)
    contact_email_to_mailboxes: Mapping[str, set[str]] = field(default_factory=dict)
    unresolved_slugs: frozenset[str] = frozenset()
    unresolved_emails: frozenset[str] = frozenset()
    # Count splits only; never used to discover mailboxes not proven by source_artifacts.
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

    def has_unresolved_provenance(
        self,
        *,
        public_identifier: Any = None,
        primary_email: Any = None,
        all_emails: Any = None,
    ) -> bool:
        """True if any merged Gmail candidate for this person lacked per-account `source_artifacts`."""
        slug = str(public_identifier or "").strip().lower()
        if slug and slug in self.unresolved_slugs:
            return True
        return any(email in self.unresolved_emails for email in self._contact_emails(primary_email, all_emails))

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
        proven: set[str] = set()
        proven.update(_mailboxes_from_artifacts(source_artifacts, self.dir_to_mailbox))

        slug = str(public_identifier or "").strip().lower()
        if slug:
            proven.update(self.slug_to_mailboxes.get(slug, ()))

        person_emails = self._contact_emails(primary_email, all_emails)
        for contact_email in person_emails:
            proven.update(self.contact_email_to_mailboxes.get(contact_email, ()))

        if not proven:
            return []

        counts: dict[str, int] = {mb: 0 for mb in proven}
        for contact_email in person_emails:
            mb_counts = self.contact_email_mailbox_counts.get(contact_email, {})
            for mb in proven:
                if mb in mb_counts:
                    counts[mb] += mb_counts[mb]

        if len(counts) == 1 and not self.has_unresolved_provenance(
            public_identifier=public_identifier,
            primary_email=primary_email,
            all_emails=all_emails,
        ):
            sole_mailbox = next(iter(counts))
            if counts[sole_mailbox] == 0 and fallback_interactions > 0:
                counts[sole_mailbox] = int(fallback_interactions)

        return sorted(counts.items(), key=lambda item: (-item[1], item[0]))

    def mailboxes_by_contact_email(
        self,
        *,
        primary_email: Any = None,
        all_emails: Any = None,
    ) -> dict[str, list[tuple[str, int]]]:
        """Return {contact_email: [(mailbox_email, interactions), ...]} for proven contact emails."""
        out: dict[str, list[tuple[str, int]]] = {}
        for contact_email in self._contact_emails(primary_email, all_emails):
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
    slug_to_mailboxes, contact_to_mailboxes, unresolved_slugs, unresolved_emails = _load_deep_context_mailboxes(
        data_root / _STORE_RELATIVE,
        dir_to_mailbox,
    )
    count_splits = _load_per_mailbox_counts(mailbox_dirs)
    return GmailAccountIndex(
        dir_to_mailbox=dir_to_mailbox,
        slug_to_mailboxes=slug_to_mailboxes,
        contact_email_to_mailboxes=contact_to_mailboxes,
        unresolved_slugs=frozenset(unresolved_slugs),
        unresolved_emails=frozenset(unresolved_emails),
        contact_email_mailbox_counts=count_splits,
    )
