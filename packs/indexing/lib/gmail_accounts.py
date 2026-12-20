"""Resolve per-person Gmail mailbox email(s) and counts from local discovery artifacts."""

from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

_GMAIL_ARTIFACT_DIR_RE = re.compile(r"(?:^|[/\\])discover[/\\]gmail[/\\]([^/\\]+)[/\\]", re.IGNORECASE)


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


def _gmail_interaction_count(raw: Any) -> int:
    if not raw:
        return 0
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return 0
    if isinstance(raw, dict):
        return _parse_int(raw.get("gmail"))
    return 0


def _collect_mailbox_dirs(gmail_root: Path) -> list[tuple[str, Path, str]]:
    """Return [(folder_name_lower, folder_path, mailbox_email_lower), ...] for discovered Gmail accounts."""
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

    # Single-account root fallback when artifacts were written directly in discover/gmail/
    if not entries and manifest:
        emails = [
            str(e).strip().lower()
            for e in (manifest.get("account_emails") or ([manifest.get("account_email")] if manifest.get("account_email") else []))
            if str(e or "").strip() and "@" in str(e)
        ]
        if len(emails) == 1 and (
            (gmail_root / "gmail_contacts_aggregated.csv").is_file() or (gmail_root / "people.csv").is_file()
        ):
            entries.append(("", gmail_root, emails[0]))

    return entries


def _record_contact_csv(
    folder_path: Path,
    mailbox: str,
    contact_to_mailboxes: dict[str, dict[str, int]],
) -> None:
    agg_path = folder_path / "gmail_contacts_aggregated.csv"
    if agg_path.is_file():
        try:
            with agg_path.open(encoding="utf-8", newline="") as handle:
                for row in csv.DictReader(handle):
                    email = str(row.get("email") or "").strip().lower()
                    if not email or "@" not in email:
                        continue
                    count = _parse_int(row.get("total_messages"))
                    bucket = contact_to_mailboxes.setdefault(email, {})
                    bucket[mailbox] = max(bucket.get(mailbox, 0), count)
        except OSError:
            pass

    people_path = folder_path / "people.csv"
    if people_path.is_file():
        try:
            with people_path.open(encoding="utf-8", newline="") as handle:
                for row in csv.DictReader(handle):
                    count = _gmail_interaction_count(row.get("interaction_counts"))
                    emails = set()
                    primary = str(row.get("primary_email") or "").strip().lower()
                    if primary and "@" in primary:
                        emails.add(primary)
                    for extra in _iter_strings(row.get("all_emails")):
                        norm = extra.strip().lower()
                        if norm and "@" in norm:
                            emails.add(norm)
                    for email in emails:
                        bucket = contact_to_mailboxes.setdefault(email, {})
                        if mailbox not in bucket:
                            bucket[mailbox] = count
                        elif count > bucket[mailbox]:
                            bucket[mailbox] = count
        except OSError:
            pass


@dataclass(frozen=True)
class GmailAccountIndex:
    """In-memory map of local Gmail discovery subdirs and contact emails to operator mailboxes."""

    dir_to_mailbox: Mapping[str, str] = field(default_factory=dict)
    contact_email_to_mailboxes: Mapping[str, Mapping[str, int]] = field(default_factory=dict)

    def mailboxes_for_person(
        self,
        *,
        primary_email: Any = None,
        all_emails: Any = None,
        source_artifacts: Any = None,
        fallback_interactions: int = 0,
    ) -> list[tuple[str, int]]:
        """Return [(mailbox_email, interactions), ...] ordered by (-interactions, mailbox_email)."""
        counts: dict[str, int] = {}
        person_emails: set[str] = set()
        if isinstance(primary_email, str):
            norm = primary_email.strip().lower()
            if norm and "@" in norm:
                person_emails.add(norm)
        for raw in _iter_strings(all_emails):
            norm = raw.strip().lower()
            if norm and "@" in norm:
                person_emails.add(norm)

        for contact_email in person_emails:
            for mailbox, msg_count in self.contact_email_to_mailboxes.get(contact_email, {}).items():
                counts[mailbox] = counts.get(mailbox, 0) + msg_count

        if self.dir_to_mailbox:
            for path_text in _iter_strings(source_artifacts):
                match = _GMAIL_ARTIFACT_DIR_RE.search(path_text)
                if not match:
                    continue
                folder = match.group(1).strip().lower()
                mailbox = self.dir_to_mailbox.get(folder)
                if mailbox and mailbox not in counts:
                    counts[mailbox] = 0

        if not counts:
            return []

        if len(counts) == 1:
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
        """Return {contact_email: [(mailbox_email, interactions), ...]} for matched contact emails."""
        person_emails: list[str] = []
        seen: set[str] = set()
        if isinstance(primary_email, str):
            norm = primary_email.strip().lower()
            if norm and "@" in norm and norm not in seen:
                seen.add(norm)
                person_emails.append(norm)
        for raw in _iter_strings(all_emails):
            norm = raw.strip().lower()
            if norm and "@" in norm and norm not in seen:
                seen.add(norm)
                person_emails.append(norm)

        out: dict[str, list[tuple[str, int]]] = {}
        for contact_email in person_emails:
            mb_map = self.contact_email_to_mailboxes.get(contact_email)
            if mb_map:
                out[contact_email] = sorted(mb_map.items(), key=lambda item: (-item[1], item[0]))
        return out


def load_gmail_contact_accounts(data_root: Path) -> GmailAccountIndex:
    """Load per-mailbox contact mappings from `.powerpacks/network-import/discover/gmail/`."""
    gmail_root = data_root / "network-import" / "discover" / "gmail"
    dir_to_mailbox: dict[str, str] = {}
    contact_to_mailboxes: dict[str, dict[str, int]] = {}
    for folder_name, folder_path, mailbox in _collect_mailbox_dirs(gmail_root):
        if folder_name:
            dir_to_mailbox[folder_name] = mailbox
        _record_contact_csv(folder_path, mailbox, contact_to_mailboxes)
    return GmailAccountIndex(
        dir_to_mailbox=dir_to_mailbox,
        contact_email_to_mailboxes=contact_to_mailboxes,
    )
