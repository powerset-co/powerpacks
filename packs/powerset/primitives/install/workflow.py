"""Run selected local imports and show their progress on the install page.

Source manifests own reuse. Gmail authorization, Messages permission checks
and the LinkedIn login continue in this process; missing setup or failed
primitives stop the flow. It never starts enrichment, provider calls, or uploads.

Changelog:
  2026-12-10: under the desktop app, setup and refresh reuse the saved LinkedIn session directly
    instead of running a second LinkedIn login check or popping Chrome if the session lapsed.
  2026-11-06: a refresh syncs each Gmail mailbox from its own last sync (msgvault's resume marker,
    as the Accounts Sync button does) instead of rescanning the setup's year with --noresume.
  2026-11-04: under the desktop app, Gmail syncs the mailboxes signed in now even when another's
      sign-in expired; the expired one is only re-read from the mail already archived, so its
      contacts stay, and it never opens Google's consent mid-run.
  2026-11-04: the Connect screen's WhatsApp link waits CONNECT_LINK_SECONDS (10 min) for a scan or a
      phone number, then ends as `whatsapp.expired`, handed back, instead of renewing the QR for up
      to 3 h: setup's lock is free again for LinkedIn or Gmail.
  2026-10-27: the Gmail and LinkedIn tools step says when it downloads Powerpacks' own browser.
  2026-10-24: the LinkedIn count's read/total go in the event's details too, so the
      onboarding page can estimate the time left from them.
  2026-10-13: `connect()` runs only the chosen sources' tools and logins, into the connect
      record: the desktop app's Connect screen connects each source this way before setup.
      Under the desktop app, setup leaves out every source not signed in (accounts.signed_in,
      what the Connect screen shows), so it never waits on the user (Gmail no longer asks which
      mailbox there).
  2026-10-05: every write names a status_prose event; a primitive's own text goes
      to the action's details. Google Cloud stages, the LinkedIn count and the
      WhatsApp download count show on the page as they happen.
  2026-10-05: LinkedIn's login is its own step, and the plan lists every
      login step before every sync step, the order a run takes them. The
      WhatsApp scan starts its history download in the background; the WhatsApp
      sync step waits for it, then fetches older messages and imports.
  2026-10-05: Gmail defaults to the Powerset login's address when no address
      was given; it asks only when there is no Powerset account.
  2026-10-05: when the automated Google Cloud setup stops, the step says so in
      one line and keeps Google's details for the agent instead of handing the
      user its manual steps (open the console, download the client secret).
  2026-10-03: Gmail's OAuth app is created in process (headless Chrome after
      one login) instead of stopping for the agent; LinkedIn prepares its own
      tools; the unreachable `skip` source, the Gmail-account question, the
      second "already running" check and the standalone main() are deleted.
      Gmail asks once which accounts to add (the first owns the OAuth app)
      unless msgvault already has some, and makes every one an OAuth test
      user before its consent. A run prepares every tool, then collects every
      login back to back (LinkedIn, Google, Full Disk Access, WhatsApp QR),
      then syncs and imports on its own.
  2026-11-19: a first Gmail sync starts on the main Google project at once while up to nine
      more are set up beside it; each joins the running sync when ready. A refresh uses the main one.
  2026-10-03: LinkedIn is a default source, runs first, and reads the
      connections list in Chrome instead of waiting for LinkedIn's emailed export.
"""
from __future__ import annotations

import argparse
import os
import shlex
import threading
import time
import traceback
from datetime import date, timedelta
from enum import Enum
from pathlib import Path
from typing import Callable

from packs.ingestion.primitives.accounts.accounts import signed_in
from packs.ingestion.primitives.common.jsonio import read_json
from packs.ingestion.primitives.discover.gmail.discover import GmailDiscovery
from packs.ingestion.primitives.discover.linkedin.connections import CONNECTIONS_CSV, SCRAPE_RECORD, LinkedInConnections
from packs.ingestion.primitives.discover.gmail.msgvault.sync import parse_msgvault_sync_date
from packs.ingestion.primitives.discover.messages.discover import MessagesDiscovery
from packs.ingestion.primitives.discover.messages.extract_imessage import IMessageExtractor
from packs.ingestion.primitives.discover.messages.wacli import auth
from packs.ingestion.primitives.discover.messages.wacli.paths import DEFAULT_STORE
from packs.ingestion.primitives.discover.messages.wacli.runtime import PrimitiveBlocked
from packs.ingestion.primitives.imports import common as import_common
from packs.ingestion.primitives.imports.gmail.importer import GmailImport
from packs.ingestion.primitives.imports.messages.importer import MessagesImport
from packs.ingestion.primitives.setup.automations import accounts, gmail_token, msgvault_home, oauth_browser
from packs.ingestion.primitives.setup.automations.browser_flows import BrowserSetup, TestUsers
from packs.ingestion.primitives.setup.automations.oauth_browser import chromium_installed
from packs.ingestion.primitives.setup.msgvault_setup import build_parser as msgvault_parser
from packs.powerset.primitives.install.controller import GMAIL_PAGE_SHOT, permission_app
from packs.powerset.primitives.install.status import InstallStatus
from packs.powerset.primitives.install.status_prose import source_counts
from packs.powerset.primitives.install.steps import PROCESSING_STEPS, InstallState, InstallStep
from packs.powerset.primitives.install.tools import ImportTools


class Source(str, Enum):
    """Members run in this order; LinkedIn first so its one login comes up front."""
    LINKEDIN = "linkedin"
    GMAIL = "gmail"
    IMESSAGE = "imessage"
    WHATSAPP = "whatsapp"


# A run walks every source's login steps, then every source's sync steps; the
# plan lists them in that order so the page shows them as they happen.
_LOGIN_STEPS = {
    Source.LINKEDIN: (InstallStep.LINKEDIN_LOGIN,),
    Source.GMAIL: (InstallStep.GMAIL_TOOLS, InstallStep.GMAIL_LOGIN),
    Source.IMESSAGE: (InstallStep.IMESSAGE_ACCESS,),
    Source.WHATSAPP: (InstallStep.WHATSAPP_TOOLS, InstallStep.WHATSAPP_LOGIN),
}
_SYNC_STEPS = {
    Source.LINKEDIN: (InstallStep.LINKEDIN,),
    Source.GMAIL: (InstallStep.GMAIL_SYNC, InstallStep.GMAIL_IMPORT),
    Source.IMESSAGE: (InstallStep.IMESSAGE_IMPORT,),
    Source.WHATSAPP: (InstallStep.WHATSAPP_SYNC, InstallStep.WHATSAPP_IMPORT),
}
_SOURCE_STEPS = {source: _LOGIN_STEPS[source] + _SYNC_STEPS[source] for source in Source}
_SUCCESS = {"ok", "completed", "linked", "skipped"}
_WAITING = {"needs_user_action", "blocked_user_action", "needs_approval"}
_DEFAULT_SOURCES = (Source.LINKEDIN, Source.GMAIL, Source.IMESSAGE, Source.WHATSAPP)


class GmailCount:
    """The Gmail sync's count over every mailbox: each mailbox reports its own read and total
    as it syncs, one after another; the page gets the sums, so the count never starts over."""

    def __init__(self) -> None:
        self.mailboxes: dict[str, tuple[int, int]] = {}

    def add(self, email: str, read: int, total: int) -> dict[str, int]:
        self.mailboxes[email] = (read, total)
        return {"read": sum(read for read, _ in self.mailboxes.values()),
                "total": sum(total for _, total in self.mailboxes.values())}

    def left(self) -> int:
        """Messages the sync still has to read in the mailboxes it has started."""
        return sum(total - read for read, total in list(self.mailboxes.values()))

_PERMISSION_POLL_SECONDS = 2
# How often the extra-project setup looks at how much mail the sync has left.
_QUOTA_CHECK_SECONDS = 15
# How long the Connect screen's WhatsApp link holds setup's lock waiting on a scan or a phone number.
CONNECT_LINK_SECONDS = int(os.environ.get("POWERPACKS_WHATSAPP_CONNECT_SECONDS", "600"))
DESKTOP = os.environ.get("POWERPACKS_DESKTOP") == "1"
_TOOL_STEPS = {Source.LINKEDIN: InstallStep.LINKEDIN_LOGIN, Source.GMAIL: InstallStep.GMAIL_TOOLS,
               Source.WHATSAPP: InstallStep.WHATSAPP_TOOLS}


class SourceOnboarding:
    def __init__(self, root: Path, *, sources: tuple[str, ...],
                 gmail_emails: tuple[str, ...] = (), sync_after: str = "",
                 wacli_store: Path | None = None, refresh: bool = False,
                 skip_sources: tuple[str, ...] = (), record: str = "manifest", linkedin_url: str = "") -> None:
        self.root = root.resolve()
        # `record`: "connect" for the Connect screen's runs, which leave setup's own record alone.
        self.status = InstallStatus(self.root, record)
        previous = self.status.read()
        command = shlex.split(previous["retry_command"])
        saved, _ = _parser().parse_known_args(command[1:] if Path(command[0]).name == "onboard" else [])
        selected = set(Source(source) for source in (sources or saved.source or _DEFAULT_SOURCES))
        self.sources = tuple(source for source in Source if source in selected)
        # A refresh of some sources (the scheduled refresh, a row's Sync) runs those alone but is not
        # a new choice: the saved command keeps every chosen source, so a later Try again or Sync
        # does not shrink to the one that happened to refresh last.
        recorded = selected | set(Source(source) for source in saved.source) if refresh and sources else selected
        self.recorded_sources = tuple(source for source in Source if source in recorded)
        skip_sources = skip_sources if sources else (*saved.skip_source, *skip_sources)
        self.skip_sources = tuple(dict.fromkeys(Source(source) for source in skip_sources))
        if not set(self.skip_sources) <= set(self.sources):
            raise ValueError("Skip only a selected source")
        self.gmail_emails = gmail_emails or tuple(saved.gmail_email)
        # Mailboxes whose sign-in lapsed: read from msgvault's archive, not synced (desktop only).
        self.gmail_unsynced: tuple[str, ...] = ()
        # Reuse imported mailboxes or saved choices. Native setup asks before defaulting
        # to the Powerset login; the CLI skill explains that default before setup.
        if not self.gmail_emails and Source.GMAIL in self.sources and Source.GMAIL not in self.skip_sources:
            home = Path(os.environ.get("MSGVAULT_HOME", "~/.msgvault")).expanduser()
            self.gmail_emails = tuple(sorted(
                accounts.VaultHealth.from_status(accounts.status_payload(home)).stored_emails - {""}))
        self.sync_after = sync_after or saved.sync_after or (
            (date.today() - timedelta(days=365)).isoformat() if Source.GMAIL in self.sources else "")
        wacli_store = wacli_store or saved.wacli_store
        self.wacli_store = wacli_store or self.root / DEFAULT_STORE
        self.refresh = refresh
        # Processing's owner step reads it from the saved command when LinkedIn's sign-in is unused.
        self.linkedin_url = linkedin_url or saved.linkedin_url
        self.step = InstallStep.SOURCES
        active = [source for source in self.sources if source not in self.skip_sources]
        if not active:
            next_steps = (InstallStep.READY,)
        else:
            next_steps = PROCESSING_STEPS
        steps = [InstallStep.SOURCES.value,
                 *(step.value for source in self.sources for step in _LOGIN_STEPS[source]),
                 *(step.value for source in self.sources for step in _SYNC_STEPS[source]),
                 *(step.value for step in next_steps)]
        history = [step for step in previous.get("plan", []) if step not in PROCESSING_STEPS and step not in steps
                   and previous.get("steps", {}).get(step, {}).get("status") in {"completed", "skipped"}]
        self.plan = list(dict.fromkeys([*history, *steps]))
        args = [str(self.root / "bin/onboard")]
        for source in self.recorded_sources:
            args.extend(("--source", source.value))
        for email in self.gmail_emails:
            args.extend(("--gmail-email", email))
        if self.sync_after:
            args.extend(("--sync-after", self.sync_after))
        if wacli_store is not None:
            args.extend(("--wacli-store", str(wacli_store)))
        if self.refresh:
            args.append("--refresh")
        for source in self.skip_sources:
            args.extend(("--skip-source", source.value))
        if self.linkedin_url:
            args.extend(("--linkedin-url", self.linkedin_url))
        self.retry_command = shlex.join(args)

    def _write(self, event: str, *, step: InstallStep | None = None, action: dict | None = None,
               details: dict | None = None, handed_back: bool = False, **values) -> dict:
        """Write `event`. `handed_back`: this run returns and the agent takes over, so no process owns it."""
        record = self.status.write(event, step=step or self.step, pid=0 if handed_back else os.getpid(),
                                   retry_command=self.retry_command, plan=self.plan, action=action,
                                   details=details, **values)
        self.step = InstallStep(record["step"])
        return record

    def _result(self, payload: dict, done: str, *, waiting: str = "step.waiting", failed: str = "step.failed",
                step: InstallStep | None = None, action: dict | None = None, **values) -> bool:
        """Write the event for a primitive's outcome; its own text stays in the details."""
        if payload["status"] in _SUCCESS:
            self._write(done, step=step, **values)
            return True
        waits = payload["status"] in _WAITING
        self._write(waiting if waits else failed, step=step, action=action, details=payload, handed_back=waits, **values)
        return False

    def _tools(self, source: Source, step: InstallStep) -> bool:
        downloads = source in (Source.GMAIL, Source.LINKEDIN) and not chromium_installed()
        self._write("tools.browser" if downloads else "tools.preparing", step=step)
        payload = ImportTools(sources=(source.value,)).run()
        return self._result(payload, "tools.ready", waiting="tools.needs_password", failed="tools.failed", step=step,
                            action={"command": payload["command"]} if "command" in payload else None)

    def _gmail_covered(self, current: import_common.ImportManifest) -> bool:
        manifest = Path(current.input.get("discovery_manifest", ".powerpacks/network-import/discover/gmail/manifest.json"))
        discovery = read_json(manifest, {})
        requested = parse_msgvault_sync_date(self.sync_after)
        coverage = {}
        for child in discovery.get("children", []):
            sync = child.get("sync", {})
            after = sync.get("sync_after")
            date = parse_msgvault_sync_date(after)
            covers = (child.get("status") == "completed" and sync.get("status") == "completed"
                      and after is not None and (after == "" or sync.get("sync_after_source") == "explicit_window")
                      and (after == "" or bool(date) and date <= requested)
                      and not sync.get("sync_before") and not sync.get("query") and not sync.get("limit"))
            coverage[child["account_email"].lower()] = covers
        return bool(requested) and all(coverage.get(email.lower(), False) for email in self.gmail_emails)

    def _gmail_connect(self) -> bool:
        self._write("gmail.checking")
        # The browser automation leaves a picture of Google Cloud here as it works; Sources shows it.
        os.environ["POWERPACKS_PAGE_SHOT"] = str(self.root / GMAIL_PAGE_SHOT)
        home = Path(os.environ.get("MSGVAULT_HOME", "~/.msgvault")).expanduser()
        local = accounts.status_payload(home)
        if not local["config"]["oauth_configured"]:
            self._write("gmail.app.starting")
            created = BrowserSetup.from_args(msgvault_parser().parse_args(
                ["browser-setup", "--home", str(home), "--email", self.gmail_emails[0]]),
                on_stage=self._gmail_stage).run()
            # A stop in Google Cloud is the agent's to fix; the user is not handed its steps.
            if not self._result(created, "gmail.app.ready", waiting="gmail.app.stopped", failed="gmail.app.failed"):
                return False
            local = accounts.status_payload(home)
        if local["database"]["exists"]:
            health = accounts.check_accounts_payload(home, list(self.gmail_emails))
            if health["status"] == "error":
                return self._result(health, "gmail.connected", failed="gmail.connect.failed")
            checks = health.get("accounts", [])
        else:
            checks = [accounts.check_account(home, email, stored=False).record()
                      for email in accounts.normalize_email_list(list(self.gmail_emails))]
            health = local
        authorize = [check for check in checks if check["status"] in {"missing_token", "reauthorization_required"}]
        # An authenticated mailbox has already consented. Add test users only
        # for mailboxes that need consent, before opening their OAuth window.
        if authorize:
            allowed = set(accounts.normalize_email_list(list(msgvault_home.load_setup_state(home, "").test_users)))
            missing = [check["email"] for check in authorize if check["email"] not in allowed]
            if missing:
                self._write("gmail.allowing")
                added = TestUsers.from_args(msgvault_parser().parse_args(
                    ["add-test-users", "--home", str(home), "--login-email", self.gmail_emails[0], *missing]),
                    on_stage=self._gmail_stage).run()
                if not self._result(added, "gmail.allowed", waiting="gmail.app.stopped", failed="gmail.allowing.failed"):
                    return False
        for check in authorize:
            self._write("gmail.connect", email=check["email"], details=check)
            result = accounts.add_account(home, check["email"], "", headless=False,
                                          force=check["status"] == "reauthorization_required",
                                          on_progress=lambda _: self._write("gmail.connect.waiting", email=check["email"], details=check))
            if not self._result(result, "gmail.connected", waiting="gmail.connect.waiting", failed="gmail.connect.failed"):
                return False
        if authorize:
            health = accounts.check_accounts_payload(home, list(self.gmail_emails))
        return self._result(health, "gmail.connected", waiting="gmail.connect.waiting", failed="gmail.connect.failed",
                            action={"command": "; ".join(item["authorize_command"] for item in health.get("accounts", [])
                                                         if "authorize_command" in item)})

    def _gmail_quota_apps(self, home: Path, synced: threading.Event, count: GmailCount) -> None:
        """Add extra Google projects to the running sync while the mail it has left needs them.

        Every Gmail sync, the first or a later one, starts on the main project; msgvault adds any
        extra project whose sign-in works within 30 seconds. Whenever the mail left would take
        GMAIL_QUOTA_WORTH_MINUTES or more at the current pace, the next extra project is counted
        in: one that already works costs nothing, otherwise it is set up (project, OAuth client,
        the mailboxes as test users, a sign-in per mailbox). So a daily sync of a few hundred
        messages asks Google nothing, and a large first sync or a long backlog grows to as many
        projects as it needs. Setup ends when the sync does, when Google says the account may own
        no more projects, or at a step that does not finish."""
        login = self.gmail_emails[0]
        projects = 1
        for app in msgvault_home.GMAIL_QUOTA_APPS:
            while count.left() < projects * msgvault_home.GMAIL_PROJECT_MESSAGES_A_MINUTE * msgvault_home.GMAIL_QUOTA_WORTH_MINUTES:
                if synced.wait(_QUOTA_CHECK_SECONDS):
                    return
            if synced.is_set():
                return
            projects += 1
            if all((check := gmail_token.check_token(home, email, quota_app=app)) and check.status == "healthy"
                   for email in self.gmail_emails):
                continue  # already reading
            base = ["--home", str(home), "--oauth-app", app,
                    "--project", msgvault_home.default_project_id(f"{login} {app}")]
            setup = BrowserSetup.from_args(msgvault_parser().parse_args(
                ["browser-setup", *base, "--email", login, "--no-init-db"]))
            result = setup.run()
            if result.get("project_limit"):
                return  # the sync reads through the projects it has
            # Google's console stalls now and then; the same setup run again picks up where it stopped.
            if result["status"] not in _SUCCESS and setup.run()["status"] not in _SUCCESS:
                return
            allowed = set(msgvault_home.load_setup_state(home, app).test_users)
            if not set(self.gmail_emails) <= allowed and TestUsers.from_args(msgvault_parser().parse_args(
                    ["add-test-users", *base, "--login-email", login, *self.gmail_emails])).run()["status"] != "ok":
                return
            if any(oauth_browser.authorize_account(home, email, app, force=False, quota=True)["status"] != "ok"
                   for email in self.gmail_emails):
                return

    def _gmail_quota_setup(self, home: Path, synced: threading.Event, count: GmailCount) -> threading.Thread | None:
        """Start adding extra projects beside the sync; None when this msgvault can't read through them."""
        apps = list(msgvault_home.GMAIL_QUOTA_APPS) if msgvault_home.msgvault_has_quota_apps() else []
        msgvault_home.name_gmail_quota_apps(home, apps)
        if not apps:
            return None
        setup = threading.Thread(target=self._gmail_quota_apps, args=(home, synced, count), daemon=True)
        setup.start()
        return setup

    def _gmail_stage(self, stage: str) -> None:
        """A stage the Google Cloud automation reached, as its page line."""
        self._write(f"gmail.app.{stage}")

    def _gmail_sync(self) -> bool:
        current = None if self.refresh else import_common.import_manifest_current("gmail")
        imported_emails = {item["account_email"].lower() for item in current.input.get("accounts", [])} if current else set()
        emails = (*self.gmail_emails, *self.gmail_unsynced)
        if current and imported_emails == {email.lower() for email in emails} and self._gmail_covered(current):
            self._write("gmail.sync.current")
            self._write("gmail.import.current")
            return True
        self._write("gmail.syncing")
        count = GmailCount()
        # A refresh syncs each mailbox from its own last sync; the window is the first import's.
        # The sync starts on the main Google project at once; extra ones join while it has much left.
        home = Path(os.environ.get("MSGVAULT_HOME", "~/.msgvault")).expanduser()
        synced = threading.Event()
        quota_setup = self._gmail_quota_setup(home, synced, count)
        try:
            result = GmailDiscovery(
                account_emails=list(emails), unsynced_emails=self.gmail_unsynced,
                sync_after="" if self.refresh else self.sync_after,
                no_attachments=True,
                on_progress=lambda email, read, total: self._write(
                    "gmail.syncing.count", **count.add(email, read, total), details=count.add(email, read, total))).run()
        finally:
            synced.set()
        if not self._result(result.to_payload(), "gmail.synced", waiting="gmail.sync.waiting", failed="gmail.sync.failed"):
            return False
        self._write("gmail.importing")
        importer = GmailImport()
        importer.run()
        if quota_setup:
            quota_setup.join()  # the project it was on when the sync ended
        return self._result(importer.written, "gmail.imported", failed="gmail.import.failed")

    def _imessage_access(self) -> bool:
        self._write("imessage.checking")
        extractor = IMessageExtractor()
        access = extractor.check(strict=True)
        chat = access.get("chat_db", {})
        settings = {"url": "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"}
        app = Path(permission_app() or "").stem or "the app running this session"
        if access["status"] == "blocked_user_action" and chat.get("exists") and not chat.get("missing_tables"):
            self._write("imessage.permission", app=app, details=access, action=settings)
            # Under the desktop app this never waits: iMessage is taken only once access is on.
            while (access["status"] == "blocked_user_action" and access["chat_db"].get("exists")
                   and not access["chat_db"].get("missing_tables")):
                time.sleep(_PERMISSION_POLL_SECONDS)
                access = extractor.check(strict=True)
        return self._result(access, "imessage.allowed", waiting="imessage.permission", failed="imessage.unavailable",
                            action=settings, app=app)

    def _whatsapp_link(self) -> bool:
        linked = auth.auth_status(self.wacli_store).authenticated
        # auth_report stays alive while wacli refreshes the QR artifact.
        if linked:
            self._write("whatsapp.checking")
        else:
            self._write("whatsapp.qr", details={"store": str(self.wacli_store)})
        connect = self.status.name == "connect"
        timeout = {"auth_timeout": CONNECT_LINK_SECONDS} if connect else {}
        while True:
            try:
                result = auth.auth_report(self.wacli_store, open_qr_page=False, **timeout)
                break
            except PrimitiveBlocked as blocked:
                if "command timed out after" not in blocked.payload.get("detail", ""):
                    raise
                if connect:
                    # Nobody linked in time: end, so the next sign-in can take setup's lock.
                    self._write("whatsapp.expired", details=blocked.payload, handed_back=True)
                    return False
                self._write("whatsapp.qr.refreshed")
        return self._result(result, "whatsapp.already_linked" if linked else "whatsapp.linked",
                            waiting="whatsapp.blocked", failed="whatsapp.failed")

    def _messages_sync(self, source: Source) -> bool:
        imessage = source is Source.IMESSAGE
        current = None if self.refresh else import_common.import_manifest_current("messages")
        contacts = self.root / f".powerpacks/messages/{source.value}.contacts.csv"
        store_matches = True
        if not imessage:
            exported = read_json(contacts.with_name("whatsapp.contacts.csv.manifest.json"), {})
            store_matches = bool(exported.get("store")) and Path(exported["store"]).resolve() == self.wacli_store.resolve()
        if current and contacts.exists() and store_matches:
            self._write("imessage.current" if imessage else "whatsapp.sync.current")
            if not imessage:
                self._write("whatsapp.import.current")
            return True
        if imessage:
            self._write("imessage.reading")
        else:
            self._write("whatsapp.downloading")
            auth.wait_for_history(self.wacli_store, on_count=lambda messages: self._write(
                "whatsapp.downloading.count", messages=messages))
            self._write("whatsapp.syncing")
        result = MessagesDiscovery(include_imessage=imessage, include_whatsapp=not imessage,
                                   wacli_store=self.wacli_store, open_qr_page=False).run()
        if imessage and not self._result(result.to_payload(), "imessage.importing", failed="imessage.read.failed"):
            return False
        if not imessage:
            if not self._result(result.to_payload(), "whatsapp.synced", waiting="whatsapp.sync.waiting",
                                failed="whatsapp.sync.failed"):
                return False
            self._write("whatsapp.importing")
        importer = MessagesImport()
        importer.run()
        if imessage:
            return self._result(importer.written, "imessage.imported", failed="imessage.import.failed")
        return self._result(importer.written, "whatsapp.imported", failed="whatsapp.import.failed")

    def _linkedin_current(self) -> bool:
        record = read_json(self.root / SCRAPE_RECORD, {}) or {}
        return bool(record.get("complete")) and (self.root / CONNECTIONS_CSV).is_file() and not self.refresh

    def _linkedin_login(self) -> bool:
        # Under the desktop app, Connect already signed LinkedIn in (and signed_in() checked it);
        # setup and refresh reuse that saved session directly instead of running Chrome twice.
        if DESKTOP and self.status.name != "connect":
            self._write("linkedin.login.done")
            return True
        self._write("linkedin.login.checking")
        payload = LinkedInConnections(csv_path=self.root / CONNECTIONS_CSV).login()
        return self._result(payload, "linkedin.login.done", failed="linkedin.login.failed",
                            waiting="linkedin.login.waiting")

    def _linkedin_sync(self) -> bool:
        if self._linkedin_current():
            self._write("linkedin.sync.current")
            return True
        self._write("linkedin.reading")
        result = LinkedInConnections(csv_path=self.root / CONNECTIONS_CSV, allow_login=not DESKTOP).run(
            on_count=lambda read, total: self._write(
                "linkedin.reading.count" if total is not None else "linkedin.reading.read", read=read, total=total,
                details={"read": read, "total": total}))
        # Under the desktop app, a lapsed LinkedIn session never opens Chrome or blocks other
        # sources; connections_browser.js cleared the dead cookie so Accounts and Tasks report it.
        if DESKTOP and result["status"] == "needs_user_action":
            self._write("source.skipped", step=InstallStep.LINKEDIN)
            return True
        return self._result(result, f"linkedin.done.{result.get('outcome')}", failed="linkedin.failed",
                            waiting="linkedin.waiting",
                            **{key: result[key] for key in ("connections", "added", "read", "total") if key in result})

    def run(self) -> dict:
        return self._guarded(self._run)

    def connect(self) -> dict:
        """The chosen sources' tools and logins, nothing after: the desktop app's Connect screen
        runs each source this way, so the setup run after it never waits on the user."""
        return self._guarded(lambda: self._write("sources.connected", handed_back=True)
                             if self._connect(list(self.sources)) else self.status.read())

    def _guarded(self, work: Callable[[], dict]) -> dict:
        """`work`'s record; a blocked primitive waits on the user, anything else fails the step."""
        try:
            if Path.cwd() != self.root:
                raise ValueError(f"Run bin/onboard from {self.root}")
            return work()
        except PrimitiveBlocked as exc:
            return self._write("step.waiting", details=exc.payload, handed_back=True,
                               action={"command": exc.payload["install_command"]} if exc.payload.get("install_command") else None)
        except Exception as exc:
            self.status.directory.mkdir(parents=True, exist_ok=True)
            with self.status.log_path.open("a", encoding="utf-8") as log:
                traceback.print_exc(file=log)
            return self._write("step.failed", details={"error_type": type(exc).__name__, "error": str(exc)})

    def _connect(self, active: list[Source]) -> bool:
        """Tools first (Homebrew can take minutes), then every login back to back while the user
        is here; whatever comes after runs without them."""
        for source in active:
            if source is Source.LINKEDIN and self._linkedin_current():
                continue
            if source in _TOOL_STEPS and not self._tools(source, _TOOL_STEPS[source]):
                return False
        logins = {Source.LINKEDIN: self._linkedin_login, Source.GMAIL: self._gmail_connect,
                  Source.IMESSAGE: self._imessage_access, Source.WHATSAPP: self._whatsapp_link}
        return all(logins[source]() for source in active)

    def _run(self) -> dict:
        previous = self.status.read()
        self._write("sources.selected")
        # Under the desktop app every sign-in happens on the Connect screen first: setup takes the
        # sources signed in (accounts.signed_in, the answer that screen shows) and leaves the rest
        # out, so it never waits on the user. Gmail syncs exactly the mailboxes signed in now; one
        # whose sign-in lapsed keeps its archived mail and is the run's problem to report.
        if DESKTOP:
            ready = signed_in(sources=tuple(source.value for source in self.sources))
            usable = {source: bool(ready.healthy_mailboxes) if source is Source.GMAIL else getattr(ready, source.value)
                      for source in self.sources}
            self.skip_sources = tuple(dict.fromkeys(
                [*self.skip_sources, *(source for source in self.sources if not usable[source])]))
            self.gmail_emails = ready.healthy_mailboxes
            self.gmail_unsynced = tuple(email for email in ready.mailboxes if email not in ready.healthy_mailboxes)
        for source in self.sources:
            for step in _SOURCE_STEPS[source]:
                if source in self.skip_sources:
                    self._write("source.skipped", step=step)
                elif previous.get("steps", {}).get(step.value, {}).get("status") == InstallState.SKIPPED:
                    self._write("source.not_started", step=step)
        if all(source in self.skip_sources for source in self.sources):
            return self._write("sources.all_skipped")
        active = [source for source in self.sources if source not in self.skip_sources]
        if Source.GMAIL in active and not self.gmail_emails:
            account = previous.get("account_email") or ""
            if not account:
                return self._write("gmail.which_accounts", handed_back=True)
            self.gmail_emails = (account,)
            self.retry_command = shlex.join([*shlex.split(self.retry_command), "--gmail-email", account])
        if not self._connect(active):
            return self.status.read()
        synced_any = False
        for source in active:
            if DESKTOP and self.refresh:
                try:
                    synced = (self._linkedin_sync() if source is Source.LINKEDIN else self._gmail_sync()
                              if source is Source.GMAIL else self._messages_sync(source))
                except Exception as exc:  # noqa: BLE001 - isolate one source's mid-sync crash on refresh
                    self.status.directory.mkdir(parents=True, exist_ok=True)
                    with self.status.log_path.open("a", encoding="utf-8") as log:
                        traceback.print_exc(file=log)
                    self._write("step.failed", step=_SYNC_STEPS[source][0],
                                details={"error_type": type(exc).__name__, "error": str(exc)})
                    synced = False
                synced_any = synced_any or synced
            else:
                synced = (self._linkedin_sync() if source is Source.LINKEDIN else self._gmail_sync()
                          if source is Source.GMAIL else self._messages_sync(source))
                if not synced:
                    return self.status.read()
                synced_any = True
        if not synced_any:
            return self.status.read()
        imports = [import_common.ImportManifest.read(source) for source in ("gmail", "messages")]
        counts = {item.source: item.stats["people"] for item in imports
                  if item.status == "completed" and "people" in item.stats}
        return self._write("sources.ready", step=InstallStep.DEEP_CONTEXT, counts=source_counts(counts),
                           action={"command": "bin/deep-context-v2 run"}, details={"counts": counts}, handed_back=True)


def _parser(*, add_help: bool = True) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, add_help=add_help)
    parser.add_argument("--source", choices=[source.value for source in Source], action="append", default=[])
    parser.add_argument("--skip-source", choices=[source.value for source in Source],
                        action="append", default=[], help="Skip a selected source for now")
    parser.add_argument("--gmail-email", action="append", default=[])
    parser.add_argument("--sync-after", default="")
    parser.add_argument("--wacli-store", type=Path)
    parser.add_argument("--refresh", action="store_true", help="Sync selected sources instead of reusing imported contacts")
    parser.add_argument("--linkedin-url", default="",
                        help="The owner's LinkedIn profile, for a setup without LinkedIn's sign-in")
    return parser
