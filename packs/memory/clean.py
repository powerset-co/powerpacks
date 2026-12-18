"""Fast zero-LLM text cleaning, identifier normalization, and automated-mail classification."""

from __future__ import annotations

import html
import re
from typing import Iterable

# Sentinel tokens used in SQLite FTS5 snippet() so we can HTML-escape safely before emitting <mark>.
MARK_OPEN_SENTINEL = "\u0002MEMMARK\u0002"
MARK_CLOSE_SENTINEL = "\u0003MEMMARK\u0003"

_STYLE_SCRIPT_RE = re.compile(r"<(script|style|head)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t\r\f\v]+")
_MULTI_NL_RE = re.compile(r"\n{3,}")
_QUOTE_HEADER_RE = re.compile(
    r"(?im)^(?:on .{10,120} wrote:|from:\s+.+\nsent:\s+.+|-----original message-----|begin forwarded message:|--+ ?forwarded message ?--+)"
)
_SIGNATURE_RE = re.compile(
    r"(?im)^(?:--\s*$|__\s*$|sent from my (?:iphone|ipad|android|mobile)|get outlook for )"
)
_PHONE_NON_DIGIT_RE = re.compile(r"[^\d]")

AUTOMATED_GMAIL_LABELS = frozenset({
    "category_promotions",
    "category_updates",
    "category_forums",
    "category_social",
    "promotions",
    "updates",
    "forums",
    "social",
    "spam",
    "trash",
})

AUTOMATED_LOCAL_PARTS = frozenset({
    "noreply",
    "no-reply",
    "no_reply",
    "donotreply",
    "do-not-reply",
    "do_not_reply",
    "notifications",
    "notification",
    "notify",
    "newsletter",
    "newsletters",
    "updates",
    "update",
    "mailer-daemon",
    "mailer_daemon",
    "postmaster",
    "bounce",
    "bounces",
    "automated",
    "auto-confirm",
    "calendar-notification",
    "digest",
    "marketing",
    "hello",
    "support",
    "billing",
    "receipts",
    "receipt",
    "invoice",
    "invoices",
    "alerts",
    "alert",
    "news",
    "info",
    "security",
    "accounts",
    "orders",
    "order",
    "shipping",
    "shipment",
    "feedback",
    "survey",
    "surveys",
    "promo",
    "promotions",
    "offers",
    "deals",
    "events",
    "reminders",
    "reminder",
    "subscriptions",
    "unsubscribe",
    "verify",
    "verification",
    "confirm",
    "confirmation",
    "help",
    "helpdesk",
    "tickets",
    "robot",
    "bot",
    "daemon",
})

AUTOMATED_LOCAL_PREFIXES = (
    "noreply",
    "no-reply",
    "donotreply",
    "do-not-reply",
    "notification",
    "newsletter",
    "bounce",
    "mailer-daemon",
    "calendar-notification",
    "auto-",
)

AUTOMATED_DOMAIN_SUBSTRINGS = (
    "mailchimp.com",
    "list-manage.com",
    "sendgrid.net",
    "substack.com",
    "beehiiv.com",
    "amazonses.com",
    "sparkpostmail.com",
    "mailgun.org",
    "mandrillapp.com",
    "klaviyomail.com",
    "hubspotemail.net",
    "intercom-mail.com",
    "zendesk.com",
    "freshdesk.com",
    "calendar.google.com",
    "docs.google.com",
    "facebookmail.com",
    "linkedin.com",
    "e.linkedin.com",
    "notifications.google.com",
    "accounts.google.com",
    "stripe.com",
    "docusign.net",
    "docusign.com",
    "uber.com",
    "lyftmail.com",
    "doordash.com",
    "github.com",
    "slack.com",
    "atlassian.net",
    "linear.app",
    "notion.so",
    "figma.com",
    "vercel.com",
    "amazonaws.com",
)

AUTOMATED_SUBDOMAIN_PREFIXES = (
    "mail.",
    "email.",
    "em.",
    "mg.",
    "news.",
    "newsletter.",
    "notifications.",
    "notify.",
    "updates.",
    "marketing.",
    "promo.",
    "bounce.",
    "reply.",
    "e.",
)


def normalize_email(raw: str | None) -> str:
    if not raw:
        return ""
    value = raw.strip().lower()
    if "<" in value and ">" in value:
        start = value.rfind("<")
        end = value.find(">", start)
        if end > start:
            value = value[start + 1 : end].strip()
    return value


def phone_variants(raw: str | None) -> tuple[str, ...]:
    """Return normalized phone keys (full digits and 10-digit US key if +1)."""
    if not raw:
        return ()
    text = raw.split("@", 1)[0]
    digits = _PHONE_NON_DIGIT_RE.sub("", text)
    if len(digits) < 7:
        return ()
    if len(digits) == 11 and digits.startswith("1"):
        return (digits, digits[1:])
    if len(digits) == 10:
        return (digits, "1" + digits)
    return (digits,)


def normalize_name(raw: str | None) -> str:
    if not raw:
        return ""
    return " ".join(raw.casefold().split())


def strip_html(raw_html: str) -> str:
    if not raw_html:
        return ""
    cleaned = _STYLE_SCRIPT_RE.sub(" ", raw_html)
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    cleaned = html.unescape(cleaned)
    cleaned = _WS_RE.sub(" ", cleaned)
    return cleaned.strip()


def clean_email_body(
    body_text: str | None,
    body_html: str | None = None,
    snippet: str | None = None,
    *,
    max_chars: int = 1500,
) -> str:
    """Extract clean, compact conversational text without quoted chains or HTML noise."""
    raw = (body_text or "").strip()
    if raw:
        lines: list[str] = []
        for line in raw.splitlines():
            stripped = line.strip()
            if stripped.startswith(">"):
                continue
            lines.append(line)
        text = "\n".join(lines)
        match = _QUOTE_HEADER_RE.search(text)
        if match and match.start() > 20:
            text = text[: match.start()]
        sig = _SIGNATURE_RE.search(text)
        if sig and sig.start() > 20:
            text = text[: sig.start()]
        text = _WS_RE.sub(" ", text)
        text = _MULTI_NL_RE.sub("\n\n", text).strip()
        if text:
            return truncate_text(text, max_chars)

    if body_html:
        text = strip_html(body_html)
        if text:
            return truncate_text(text, max_chars)

    return truncate_text((snippet or "").strip(), max_chars)


def truncate_text(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    if max_chars <= 1:
        return text[:max_chars]
    cut = text[: max_chars - 1].rstrip()
    last_space = cut.rfind(" ")
    if last_space > max_chars // 2:
        cut = cut[:last_space]
    return cut + "…"


def is_automated_sender(email_addr: str) -> bool:
    """Fast heuristic for automated/bulk/transactional sender addresses."""
    addr = normalize_email(email_addr)
    if not addr or "@" not in addr:
        return False
    local, _, domain = addr.partition("@")
    if not local or not domain:
        return False
    local_base = local.split("+", 1)[0]
    if local_base in AUTOMATED_LOCAL_PARTS:
        return True
    if any(local_base.startswith(prefix) for prefix in AUTOMATED_LOCAL_PREFIXES):
        return True
    if any(domain == sub or domain.endswith("." + sub) for sub in AUTOMATED_DOMAIN_SUBSTRINGS):
        return True
    if any(domain.startswith(prefix) for prefix in AUTOMATED_SUBDOMAIN_PREFIXES):
        return True
    # Long opaque/VERP bounce local parts (e.g. bounces+123456-abcde@...)
    if len(local) >= 28 and sum(ch.isdigit() for ch in local) >= 8:
        return True
    return False


def is_automated_thread(
    *,
    sent_count: int,
    is_two_way: bool,
    sender_emails: Iterable[str],
    has_list_id: bool,
    has_automated_label: bool,
    high_volume_senders: set[str] | None = None,
) -> bool:
    """Classify whether an email thread is automated/newsletter/bulk (zero LLM)."""
    if sent_count > 0 or is_two_way:
        return False
    if has_automated_label or has_list_id:
        return True
    emails = [normalize_email(e) for e in sender_emails if e]
    if not emails:
        return False
    if all(is_automated_sender(e) for e in emails):
        return True
    if high_volume_senders and all(e in high_volume_senders for e in emails):
        return True
    return False


def safe_highlighted_snippet(raw_snippet: str) -> str:
    """Escape arbitrary snippet HTML while preserving only our FTS5 <mark> sentinels."""
    escaped = html.escape(raw_snippet or "", quote=True)
    return (
        escaped.replace(MARK_OPEN_SENTINEL, "<mark>")
        .replace(MARK_CLOSE_SENTINEL, "</mark>")
        .strip()
    )


def highlight_excerpt(text: str, terms: tuple[str, ...], *, max_chars: int = 240) -> str:
    """Extract a concise window around the first matching term and wrap matches in XSS-safe <mark>."""
    cleaned = " ".join((text or "").split())
    if not cleaned:
        return ""
    valid_terms = [t for t in terms if t]
    if not valid_terms:
        return html.escape(truncate_text(cleaned, max_chars), quote=True)

    pattern = re.compile(
        r"\b(" + "|".join(re.escape(t) + r"[0-9A-Za-zÀ-ÖØ-öø-ÿ]*" for t in valid_terms) + r")",
        re.IGNORECASE,
    )
    first = pattern.search(cleaned)
    if first and len(cleaned) > max_chars:
        start = max(0, first.start() - max_chars // 3)
        end = min(len(cleaned), start + max_chars)
        window = cleaned[start:end]
        if start > 0:
            sp = window.find(" ")
            if 0 < sp < 30:
                window = window[sp + 1 :]
            window = "…" + window
        if end < len(cleaned):
            sp = window.rfind(" ")
            if sp > len(window) - 30:
                window = window[:sp]
            window = window + "…"
    else:
        window = truncate_text(cleaned, max_chars)

    out: list[str] = []
    pos = 0
    for match in pattern.finditer(window):
        if match.start() > pos:
            out.append(html.escape(window[pos : match.start()], quote=True))
        out.append("<mark>" + html.escape(match.group(0), quote=True) + "</mark>")
        pos = match.end()
    if pos < len(window):
        out.append(html.escape(window[pos:], quote=True))
    return "".join(out)
