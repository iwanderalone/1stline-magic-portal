"""Mail Reporter Service — IMAP polling, classification, and Telegram delivery.

Classification flow:
  1. User-defined rules checked first (by priority, non-builtin)
  2. Built-in hardcoded logic as fallback (adobe, yandex, onboarding, offboarding)
  3. General catch-all

Display config (label, color, hashtag, mentions) always comes from the DB rule,
making everything configurable without code changes.
"""
import asyncio
import hashlib
import imaplib
import email as email_lib
import logging
import re
import uuid
from datetime import datetime, date, timezone
from email.header import decode_header
from email.utils import parsedate_to_datetime
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from bs4 import BeautifulSoup
from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import AsyncSessionFactory
from app.core.encryption import decrypt
from app.services.mail_rules import evaluate, parse_conditions
from app.models.models import MailboxConfig, EmailLog, MailRoutingRule
from app.services.backup_alert_parser import BackupSummary, parse_backup_alert

logger = logging.getLogger(__name__)

# ─── Built-in rule seed data ─────────────────────────────────────────
# Seeded on first startup via seed_routing_rules() in main.py

_MENTIONS_SUPPORT = get_settings().MAIL_MENTIONS_SUPPORT
_MENTIONS_ONBOARDING = get_settings().MAIL_MENTIONS_ONBOARDING

BUILTIN_RULES = [
    {
        "builtin_key": "adobe",
        "name": "Adobe Verification Code",
        "label": "🔴 Adobe",
        "color": "#ef4444",
        "hashtag": "#adobe",
        "mention_users": "",
        "include_body": False,
        "priority": 100,
    },
    {
        "builtin_key": "yandex_support",
        "name": "Yandex 360 Support",
        "label": "🟡 Yandex Support",
        "color": "#f59e0b",
        "hashtag": "#yandexsupport",
        "mention_users": _MENTIONS_SUPPORT,
        "include_body": True,
        "priority": 100,
    },
    {
        "builtin_key": "onboarding",
        "name": "Onboarding Request",
        "label": "🔵 Onboarding",
        "color": "#3b82f6",
        "hashtag": "#onboarding #offboarding",
        "mention_users": _MENTIONS_ONBOARDING,
        "include_body": True,
        "priority": 100,
    },
    {
        "builtin_key": "offboarding",
        "name": "Offboarding Request",
        "label": "🔵 Offboarding",
        "color": "#3b82f6",
        "hashtag": "#onboarding #offboarding",
        "mention_users": _MENTIONS_ONBOARDING,
        "include_body": True,
        "priority": 100,
    },
    {
        "builtin_key": "backup_alerts",
        "name": "Backup Alerts",
        "label": "🗄️ Backup Alerts",
        "color": "#10b981",
        "hashtag": "#backup",
        "mention_users": "",
        "include_body": False,
        "priority": 100,
    },
    {
        "builtin_key": "general",
        "name": "General Email",
        "label": "📩 General",
        "color": "#6b7280",
        "hashtag": "#email",
        "mention_users": "",
        "include_body": True,
        "priority": 100,
    },
]

# ─── Hardcoded classification patterns ───────────────────────────────

ONBOARDING_KEYWORDS = [
    "onboarding", "new employee", "new hire", "create account",
    "make account", "new user", "employee joining", "welcome aboard",
    "start date", "first day", "new joiner", "new staff",
    "give access", "grant access",
]
OFFBOARDING_KEYWORDS = [
    "offboarding", "termination", "employee leaving", "deactivate account",
    "delete account", "disable account", "last day", "resignation",
    "employee departure", "remove access", "exit process",
    "deactivation", "revoke access",
]
YANDEX_SUPPORT_SENDER = "support-team@360.yandex.ru"

ADOBE_TEXT_CODE_PATTERNS = [
    re.compile(r"(?:verification\s*code|adobe\s*code|your\s*code\s*is|one.time\s*(?:pass)?code)[:\s]*(\d{4,8})", re.I),
    re.compile(r"(\d{4,8})\s*(?:is\s*your\s*(?:adobe\s*)?(?:verification\s*)?code)", re.I),
    re.compile(r"(?:code)[:\s]+(\d{4,8})", re.I),
    re.compile(r"(?:use|enter|input|type)\s+(\d{4,8})\b", re.I),
    re.compile(r"^\s*(\d{4,8})\s*$", re.M),
]

_CLEANUP_PATTERNS = [
    re.compile(r"\[image\s*:+[^\]]*\]", re.I),
    re.compile(r"\[https?://[^\]]+\]"),
    re.compile(r"<https?://[^>]+>"),
    re.compile(r"(https?://\S+)\s+\1", re.I),
    re.compile(r"^https?://\S*(?:click|track|open|pixel|unsub|beacon|redirect)\S*$", re.I | re.M),
]
_BARE_URL_LINE = re.compile(r"^https?://\S+$")


# ─── Utilities ────────────────────────────────────────────────────────

def _make_fingerprint(msg_id: str, mailbox_email: str) -> str:
    raw = f"{mailbox_email}:{msg_id}".encode()
    return hashlib.sha256(raw).hexdigest()[:24]


def escape_html(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def safe_decode_header(raw) -> str:
    if raw is None:
        return "Unknown"
    parts = decode_header(raw)
    decoded = []
    for fragment, charset in parts:
        if isinstance(fragment, bytes):
            try:
                decoded.append(fragment.decode(charset or "utf-8", errors="replace"))
            except (LookupError, UnicodeDecodeError):
                decoded.append(fragment.decode("utf-8", errors="replace"))
        else:
            decoded.append(fragment)
    return " ".join(decoded)


# ─── Body Cleaning ────────────────────────────────────────────────────

# Tags that end a line of prose. Everything else (span, b, a, font, …) is
# inline and must NOT introduce a break — marketing HTML wraps sentences in
# dozens of inline spans, and breaking on those shredded one sentence across
# six lines in the reader.
_BREAK = "\x00"   # stands in for a structural line break during extraction

_BLOCK_TAGS = [
    "p", "div", "tr", "li", "ul", "ol", "table", "tbody", "thead",
    "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre",
    "section", "article", "header", "footer", "hr",
]


def clean_email_body(raw: str, content_type: str = "text/html") -> str:
    if content_type == "text/plain":
        text = BeautifulSoup(raw, "html.parser").get_text(separator="\n")
    else:
        soup = BeautifulSoup(raw, "html.parser")
        for tag in soup(["script", "style", "img", "picture", "video",
                         "audio", "iframe", "object", "embed", "svg",
                         "noscript", "map", "area"]):
            tag.decompose()
        for a_tag in soup.find_all("a"):
            link_text = a_tag.get_text()
            if link_text.strip():
                a_tag.replace_with(link_text)
            else:
                a_tag.decompose()
        # Line breaks come from block structure only. A sentinel marks them so
        # that newlines in the HTML *source* — mailers hard-wrap their markup
        # around 78 chars, mid-sentence — can be flattened first.
        for br in soup.find_all("br"):
            br.replace_with(_BREAK)
        for tag in soup.find_all(_BLOCK_TAGS):
            tag.append(_BREAK)
        text = soup.get_text(separator=" ")
        text = re.sub(r"\s+", " ", text)               # every real whitespace run → one space
        text = text.replace(_BREAK, "\n")              # then the structural breaks come back
        text = re.sub(r" ?\n ?", "\n", text)
        text = re.sub(r"\s+([,.!?;:])", r"\1", text)   # "приложение ." → "приложение." 

    for pattern in _CLEANUP_PATTERNS:
        text = pattern.sub("", text)

    lines = [line.strip() for line in text.splitlines()]
    cleaned = []
    blank_count = 0
    seen_urls: set = set()
    for line in lines:
        if not line:
            blank_count += 1
            if blank_count <= 1:
                cleaned.append("")
            continue
        blank_count = 0
        if _BARE_URL_LINE.match(line):
            url_normalized = line.rstrip("/").lower()
            if url_normalized in seen_urls:
                continue
            seen_urls.add(url_normalized)
        else:
            for url_match in re.finditer(r"https?://\S+", line):
                seen_urls.add(url_match.group().rstrip("/").lower())
        cleaned.append(line)

    while cleaned and (not cleaned[-1] or _BARE_URL_LINE.match(cleaned[-1])):
        cleaned.pop()

    result = "\n".join(cleaned).strip()
    if len(result) > 3000:
        result = result[:3000] + "\n\n[… message truncated]"
    return result


# ─── Body Extraction ─────────────────────────────────────────────────

def _get_raw_parts(msg) -> tuple[str, str]:
    html_parts, text_parts = [], []
    if msg.is_multipart():
        for part in msg.walk():
            disp = str(part.get("Content-Disposition", ""))
            if "attachment" in disp:
                continue
            ct = part.get_content_type()
            if ct not in ("text/plain", "text/html"):
                continue
            try:
                payload = part.get_payload(decode=True)
                if payload is None:
                    continue
                charset = part.get_content_charset() or "utf-8"
                decoded = payload.decode(charset, errors="replace")
            except Exception:
                continue
            if ct == "text/html":
                html_parts.append(decoded)
                text_parts.append(BeautifulSoup(decoded, "html.parser").get_text(separator=" "))
            else:
                text_parts.append(decoded)
    else:
        try:
            payload = msg.get_payload(decode=True)
            charset = msg.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if msg.get_content_type() == "text/html":
                html_parts.append(decoded)
                text_parts.append(BeautifulSoup(decoded, "html.parser").get_text(separator=" "))
            else:
                text_parts.append(decoded)
        except Exception:
            pass
    return "\n".join(html_parts), "\n".join(text_parts)


def extract_body(msg) -> str:
    plain_body = None
    html_body = None
    if msg.is_multipart():
        for part in msg.walk():
            ct = part.get_content_type()
            if "attachment" in str(part.get("Content-Disposition", "")):
                continue
            try:
                payload = part.get_payload(decode=True)
                if payload is None:
                    continue
                charset = part.get_content_charset() or "utf-8"
                text = payload.decode(charset, errors="replace")
            except Exception:
                continue
            if ct == "text/plain" and plain_body is None:
                plain_body = clean_email_body(text, "text/plain")
            elif ct == "text/html" and html_body is None:
                html_body = clean_email_body(text, "text/html")
    else:
        try:
            payload = msg.get_payload(decode=True)
            charset = msg.get_content_charset() or "utf-8"
            text = payload.decode(charset, errors="replace")
            return clean_email_body(text, msg.get_content_type())
        except Exception:
            return "[Could not decode email body]"
    return plain_body or html_body or "[Empty message body]"


# ─── Adobe Code Extraction ────────────────────────────────────────────

def _extract_adobe_code_from_html(html: str) -> Optional[str]:
    try:
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup.find_all(["td", "span", "div", "p", "b", "strong", "h1", "h2", "h3"]):
            text = tag.get_text(strip=True)
            if re.fullmatch(r"\d{4,8}", text):
                if 2020 <= int(text) <= 2035 and len(text) == 4:
                    continue
                return text
        m = re.search(r"<(?:td|span|div|p|b|strong)\b[^>]*>\s*(\d{4,8})\s*</", html, re.I | re.S)
        if m:
            val = m.group(1)
            if not (2020 <= int(val) <= 2035 and len(val) == 4):
                return val
    except Exception:
        pass
    return None


def _extract_adobe_code_from_text(text: str) -> Optional[str]:
    for pattern in ADOBE_TEXT_CODE_PATTERNS:
        m = pattern.search(text)
        if m:
            return m.group(1)
    return None


# ─── Hardcoded Classification (built-in fallback) ────────────────────

def classify_email(sender: str, subject: str, body: str,
                   raw_html: str = "", raw_text: str = "") -> tuple[str, dict]:
    """Built-in classification. Returns (category_key, extra_data)."""
    full_text = f"{subject} {body}"
    all_text = f"{subject} {sender} {body} {raw_text}".lower()

    if "vzdump backup status" in subject.lower():
        backup_body = raw_text or body
        return "backup_alerts", {"summary": parse_backup_alert(subject, sender, backup_body)}

    is_adobe = (
        "adobe" in subject.lower()
        or "adobe" in sender.lower()
        or "@adobe.com" in sender.lower()
        or ("adobe" in all_text and ("verif" in all_text or "code" in all_text))
    )
    if is_adobe:
        code = None
        if raw_html:
            code = _extract_adobe_code_from_html(raw_html)
        if not code:
            code = _extract_adobe_code_from_text(subject)
        if not code and raw_text:
            code = _extract_adobe_code_from_text(raw_text)
        if not code:
            code = _extract_adobe_code_from_text(body)
        if code:
            return "adobe", {"code": code}
        # Mentions Adobe but carries no code ("Access to Adobe Premiere Pro"
        # from a colleague, an Adobe newsletter): not a code — classify on.
        logger.info("Adobe mention without a code, classified as other mail: %r", subject[:80])

    if YANDEX_SUPPORT_SENDER.lower() in sender.lower():
        return "yandex_support", {}

    text_lower = full_text.lower()
    is_onboard = any(kw in text_lower for kw in ONBOARDING_KEYWORDS)
    is_offboard = any(kw in text_lower for kw in OFFBOARDING_KEYWORDS)
    if is_onboard:
        return "onboarding", {}
    if is_offboard:
        return "offboarding", {}

    return "general", {}


# ─── User Rule Matching ───────────────────────────────────────────────

def _rule_matches(rule: MailRoutingRule, sender: str, subject: str, body: str,
                  recipient: str = "") -> bool:
    """Check if a user-defined rule matches this email.

    Condition lists take precedence; rules written before they existed still
    match through match_type/match_values.
    """
    conditions = parse_conditions(getattr(rule, "conditions", None))
    if conditions:
        return evaluate(
            conditions, getattr(rule, "match_mode", "all") or "all",
            subject=subject, body=body, sender=sender, recipient=recipient,
        )

    values = [v.strip().lower() for v in (rule.match_values or "").split(",") if v.strip()]
    if not values:
        return False

    match_type = (rule.match_type or "").lower()
    subject_l = subject.lower()
    sender_l = sender.lower()
    body_l = body.lower()

    if match_type == "keyword":
        return any(v in subject_l or v in body_l for v in values)
    if match_type == "subject_keyword":
        return any(v in subject_l for v in values)
    if match_type == "sender":
        return any(v in sender_l for v in values)
    if match_type == "sender_domain":
        return any(v in sender_l for v in values)
    return False


async def apply_rule_to_existing(db, rule: MailRoutingRule, dry_run: bool = True) -> dict:
    """Put already-received mail under a (new) user rule, as the poll would
    have done had the rule existed then: an email moves when the rule matches
    it and it currently sits in no rule, a built-in category, or a user rule
    with a lower priority (a higher number). Status, comments and Telegram are
    untouched — nothing is re-sent. The recipient isn't stored, so a
    recipient-only condition can't match old mail.

    Returns {"matched": n, "moved": n} — `moved` is what changes (or would)."""
    if rule.is_builtin or not rule.enabled:
        return {"matched": 0, "moved": 0}
    rules = {r.id: r for r in (await db.execute(select(MailRoutingRule))).scalars().all()}

    def outranks(current_id) -> bool:
        """The email's current rule would still win over this one: an enabled
        user rule with the same or a better (lower) priority."""
        cur = rules.get(current_id)
        return bool(cur and not cur.is_builtin and cur.enabled and cur.priority <= rule.priority)

    q = select(EmailLog.id, EmailLog.sender, EmailLog.subject, EmailLog.body, EmailLog.rule_id).where(
        EmailLog.category != "filtered")
    if rule.mailbox_id is not None:
        q = q.where(EmailLog.mailbox_id == rule.mailbox_id)
    matched, move_ids = 0, []
    for row in (await db.execute(q)).all():
        if not _rule_matches(rule, row.sender or "", row.subject or "", row.body or ""):
            continue
        matched += 1
        if row.rule_id != rule.id and not outranks(row.rule_id):
            move_ids.append(row.id)
    if move_ids and not dry_run:
        from sqlalchemy import update
        for i in range(0, len(move_ids), 1000):
            await db.execute(update(EmailLog).where(EmailLog.id.in_(move_ids[i:i + 1000]))
                             .values(rule_id=rule.id, category=rule.name[:50]))
        await db.commit()
        logger.info("[mail-reporter] rule %s applied to %d existing email(s)", rule.name, len(move_ids))
    return {"matched": matched, "moved": len(move_ids)}


async def _notify_rule_users(db, rule: MailRoutingRule, subject: str,
                             sender: str, mailbox_email: str) -> int:
    """DM every portal user the rule names, on their linked Telegram account.

    This is separate from the group message: the rule's `mention_users` string
    tags people inside the channel post, while this reaches them directly.
    Users without a linked account are skipped silently — linking is opt-in.
    """
    import json as _json_mod
    from app.models.models import User

    raw = getattr(rule, "notify_user_ids", None)
    if not raw:
        return 0
    try:
        ids = [str(x) for x in (_json_mod.loads(raw) or []) if x]
    except (TypeError, ValueError):
        logger.warning("[mail-reporter] rule %s has unparseable notify_user_ids", rule.id)
        return 0
    if not ids:
        return 0

    try:
        uuids = [uuid.UUID(x) for x in ids]
    except ValueError:
        logger.warning("[mail-reporter] rule %s has non-uuid notify_user_ids", rule.id)
        return 0

    result = await db.execute(
        select(User).where(User.id.in_(uuids), User.is_active.is_(True))
    )
    text = (
        f"{escape_html(rule.label)}\n"
        f"<b>{escape_html(subject or '(no subject)')}</b>\n"
        f"{escape_html(sender)} → {escape_html(mailbox_email)}"
    )

    delivered = 0
    for user in result.scalars().all():
        if not user.telegram_chat_id:
            continue
        if await send_telegram_message(user.telegram_chat_id, text, None):
            delivered += 1
        else:
            logger.warning("[mail-reporter] rule DM to %s failed", user.username)
    return delivered


# ─── Message Formatting ───────────────────────────────────────────────

def format_message(category: str, extra: dict, sender: str, recipient: str,
                   subject: str, timestamp: datetime, body: str, mailbox_email: str,
                   display: Optional[dict] = None) -> str:
    """Build a Telegram message.

    display dict keys: label, hashtag, mention_users, include_body
    Falls back to safe generic template if display is None.
    """
    from app.core.dynamic_settings import eff
    settings = get_settings()
    try:
        local_tz = ZoneInfo(eff("PORTAL_TIMEZONE", settings.PORTAL_TIMEZONE))
    except ZoneInfoNotFoundError:
        local_tz = ZoneInfo("UTC")
    local_time = timestamp.astimezone(local_tz).strftime("%Y-%m-%d %H:%M")

    safe_subject  = escape_html(subject)
    safe_sender   = escape_html(sender)
    safe_recipient = escape_html(recipient)
    safe_body     = escape_html(body)
    safe_mailbox  = escape_html(mailbox_email)

    # Adobe gets special treatment regardless of display config
    if category == "adobe":
        code = extra.get("code", "N/A")
        label = display.get("label", "🔴 Adobe") if display else "🔴 Adobe"
        hashtag = display.get("hashtag", "#adobe") if display else "#adobe"
        mentions = (display.get("mention_users") or "").strip() if display else ""
        mention_line = f"{mentions}\n" if mentions else ""
        return (
            f"{label} <b>{hashtag}</b>\n"
            f"{mention_line}"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"New Adobe Code: <code>{escape_html(code)}</code>\n"
            f"Mailbox: {safe_mailbox}\n"
            f"🕐 {local_time}"
        )

    if category == "backup_alerts":
        summary = extra.get("summary")
        if not isinstance(summary, BackupSummary):
            summary = parse_backup_alert(subject, sender, body)

        label = display.get("label", "🗄️ Backup Alerts") if display else "🗄️ Backup Alerts"
        hashtag = display.get("hashtag", "#backup") if display else "#backup"
        mentions = (display.get("mention_users") or "").strip() if display else ""
        mention_line = f"{mentions}\n" if mentions else ""

        icon = "✅" if summary.status == "successful" else "❌" if summary.status == "failed" else "⚠️"
        failed = [
            entry for entry in summary.entries
            if entry.status.lower() not in {"ok", "success", "successful"}
        ]
        ok_count = len(summary.entries) - len(failed)

        lines = [
            f"{label} <b>{escape_html(hashtag)}</b>",
            mention_line.rstrip(),
            "━━━━━━━━━━━━━━━━━━━━",
            f"{icon} <b>Proxmox backup {escape_html(summary.status)}</b>",
            f"<b>Host:</b> {escape_html(summary.host)}",
            f"<b>VMs:</b> {ok_count}/{len(summary.entries)} ok",
            f"<b>Total:</b> {escape_html(summary.total_size or 'n/a')} in {escape_html(summary.total_time or 'n/a')}",
            f"🕐 {local_time}",
            "",
        ]
        lines = [line for line in lines if line]

        for entry in summary.entries:
            marker = "✓" if entry.status.lower() in {"ok", "success", "successful"} else "✗"
            lines.append(
                f"{marker} <code>{escape_html(entry.vmid)}</code> "
                f"{escape_html(entry.name)} — {escape_html(entry.duration)}, {escape_html(entry.size)}"
            )

        if failed:
            lines.extend(["", "<b>Needs attention:</b>"])
            for entry in failed:
                lines.append(
                    f"{escape_html(entry.vmid)} {escape_html(entry.name)}: "
                    f"{escape_html(entry.status)}"
                )

        if not summary.entries:
            lines.extend(["", "<i>No VM details found in backup email.</i>"])

        return "\n".join(lines)

    # Generic template driven by display config
    if display:
        label     = display.get("label", "📩 Email")
        hashtag   = display.get("hashtag") or ""
        mentions  = (display.get("mention_users") or "").strip()
        inc_body  = display.get("include_body", True)

        header = f"{label}"
        if hashtag:
            header += f" <b>{escape_html(hashtag)}</b>"
        mention_line = f"{mentions}\n" if mentions else ""
        body_section = f"\n<blockquote expandable>{safe_body}</blockquote>" if inc_body else ""

        return (
            f"{header}\n"
            f"{mention_line}"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"<b>From:</b> {safe_sender}\n"
            f"<b>To:</b> {safe_recipient}\n"
            f"<b>Subject:</b> {safe_subject}\n"
            f"🕐 {local_time}"
            f"{body_section}"
        )

    # Absolute fallback (no rule config found)
    return (
        f"📩 <b>#email</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"<b>From:</b> {safe_sender}\n"
        f"<b>To:</b> {safe_recipient}\n"
        f"<b>Subject:</b> {safe_subject}\n"
        f"🕐 {local_time}\n\n"
        f"<blockquote expandable>{safe_body}</blockquote>"
    )


# ─── Telegram Target Resolution ───────────────────────────────────────

def _resolve_target(telegram_target: str) -> tuple[str, str]:
    from app.core.dynamic_settings import eff
    settings = get_settings()
    target = (telegram_target or "").strip()
    if not target:
        return (
            eff("MAIL_DEFAULT_CHAT_ID", settings.MAIL_DEFAULT_CHAT_ID),
            eff("MAIL_DEFAULT_THREAD_ID", settings.MAIL_DEFAULT_THREAD_ID),
        )
    if ":" in target:
        parts = target.split(":", 1)
        return parts[0].strip(), parts[1].strip()
    return target, ""


# ─── IMAP Sync (runs in thread executor) ─────────────────────────────

def _connect_imap(email_addr: str, password: str) -> imaplib.IMAP4_SSL:
    settings = get_settings()
    mail = imaplib.IMAP4_SSL(settings.MAIL_IMAP_SERVER, settings.MAIL_IMAP_PORT,
                              timeout=settings.MAIL_IMAP_TIMEOUT)
    mail.login(email_addr, password)
    return mail


def _test_imap_connection(email_addr: str, password: str) -> dict:
    try:
        mail = _connect_imap(email_addr, password)
        mail.select("INBOX", readonly=True)
        mail.logout()
        return {"success": True, "message": f"Connected to INBOX for {email_addr}"}
    except imaplib.IMAP4.error as e:
        return {"success": False, "message": f"IMAP auth/protocol error: {e}"}
    except (OSError, TimeoutError) as e:
        return {"success": False, "message": f"Connection failed: {e}"}
    except Exception as e:
        return {"success": False, "message": f"Unexpected error: {e}"}


def _parse_message(raw_bytes: bytes) -> dict:
    msg = email_lib.message_from_bytes(raw_bytes)
    msg_id = msg.get("Message-ID", "")
    if not msg_id:
        msg_id = f"{msg.get('Date', '')}|{msg.get('Subject', '')}"
    raw_html, raw_text = _get_raw_parts(msg)
    try:
        timestamp = parsedate_to_datetime(msg["Date"])
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=timezone.utc)
    except Exception:
        timestamp = datetime.now(timezone.utc)
    return {
        "msg_id": msg_id,
        "subject": safe_decode_header(msg["Subject"]),
        "sender": safe_decode_header(msg["From"]),
        "recipient": safe_decode_header(msg["To"]),
        "body": extract_body(msg), "raw_html": raw_html,
        "raw_text": raw_text, "timestamp": timestamp,
    }


def _fetch_imap_emails(email_addr: str, password: str, monitor_since: date,
                       last_uid: Optional[int] = None,
                       uidvalidity: Optional[int] = None) -> tuple[list[dict], Optional[int]]:
    """New INBOX messages, oldest first, each with its "uid".

    With a cursor (last_uid under the same UIDVALIDITY) only messages above it
    are downloaded; without one, everything since monitor_since (the caller
    dedups). Returns (messages, the folder's UIDVALIDITY). Read-only: nothing
    is marked seen.
    """
    mail = None
    try:
        mail = _connect_imap(email_addr, password)
        mail.select("INBOX", readonly=True)
        try:
            current_validity = int(mail.response("UIDVALIDITY")[1][0])
        except (TypeError, ValueError, IndexError):
            current_validity = None

        if last_uid and uidvalidity and current_validity == uidvalidity:
            criteria = f"(UID {last_uid + 1}:*)"
        else:
            last_uid = 0
            criteria = f"(SINCE {monitor_since.strftime('%d-%b-%Y')})"
        status, data = mail.uid("search", None, criteria)
        if status != "OK" or not data or not data[0]:
            return [], current_validity
        # "N:*" always returns the newest message even when it is below N.
        uids = sorted(int(u) for u in data[0].split() if int(u) > (last_uid or 0))

        results = []
        for uid in uids:
            # A fetch that fails (Yandex drops long sessions mid-way) ends this
            # poll: returning only what came before it keeps the cursor below
            # the gap, so the next poll starts at the missing message instead
            # of skipping past it.
            try:
                status, msg_data = mail.uid("fetch", str(uid), "(RFC822)")
            except Exception as e:
                logger.warning(f"[mail-reporter] fetch stopped at uid {uid} for {email_addr}: {e}")
                break
            if status != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                if status != "OK":
                    logger.warning(f"[mail-reporter] fetch of uid {uid} for {email_addr} answered {status}")
                    break
                continue  # expunged in the meantime: nothing to read
            try:
                results.append({**_parse_message(msg_data[0][1]), "uid": uid})
            except Exception as e:
                # An unreadable message would block the mailbox forever if it
                # held the cursor — log it and move on.
                logger.error(f"Error parsing message uid {uid} from {email_addr}: {e}")
        return results, current_validity

    except Exception as e:
        raise RuntimeError(str(e)) from e
    finally:
        if mail:
            try:
                mail.logout()
            except Exception:
                pass


# ─── Async Orchestration ─────────────────────────────────────────────

def _local_time(ts: datetime) -> str:
    from app.core.dynamic_settings import eff
    try:
        tz = ZoneInfo(eff("PORTAL_TIMEZONE", get_settings().PORTAL_TIMEZONE))
    except ZoneInfoNotFoundError:
        tz = ZoneInfo("UTC")
    return ts.astimezone(tz).strftime("%Y-%m-%d %H:%M")


async def _check_one_mailbox(mb: MailboxConfig, user_rules: list, builtin_map: dict,
                             custom_builtin_rules: list = None, examples: str = ""):
    """Check a single mailbox using the provided pre-loaded rule sets."""
    from app.services.telegram_service import send_telegram_message
    from app.services import mail_triage

    monitor_since = mb.monitor_since or date.today()
    logger.info(f"[mail-reporter] Checking {mb.email} since {monitor_since}")

    try:
        raw_emails, uidvalidity = await asyncio.to_thread(
            _fetch_imap_emails, mb.email, decrypt(mb.password), monitor_since,
            mb.imap_last_uid, mb.imap_uidvalidity,
        )
    except RuntimeError as e:
        logger.error(f"[mail-reporter] IMAP failed for {mb.email}: {e!r}")
        async with AsyncSessionFactory() as db:
            row = await db.get(MailboxConfig, mb.id)
            if row:
                row.consecutive_failures += 1
                row.last_error = str(e)[:500]
                row.last_poll_at = datetime.now(timezone.utc)
                await db.commit()
        return

    triage_on = mail_triage.enabled()
    sent_count = skipped_filter = skipped_dedup = 0
    # The cursor only moves past messages that were stored; one that failed
    # to process is fetched again next poll (dedup keeps the rest single).
    cursor = mb.imap_last_uid if uidvalidity == mb.imap_uidvalidity else None
    cursor_blocked = False

    async with AsyncSessionFactory() as db:
        for raw in raw_emails:
            try:
                fingerprint = _make_fingerprint(raw["msg_id"], mb.email)

                # Dedup
                existing = await db.execute(
                    select(EmailLog).where(EmailLog.fingerprint == fingerprint)
                )
                if existing.scalar_one_or_none():
                    skipped_dedup += 1
                    if not cursor_blocked:
                        cursor = max(cursor or 0, raw["uid"])
                    continue

                # Subject filter
                subj = raw["subject"]
                if mb.subject_filter and mb.subject_filter.upper() != "NONE":
                    if mb.subject_filter.lower() not in subj.lower():
                        logger.info(f"[mail-reporter] SKIP [{mb.email}] '{subj}' — filter '{mb.subject_filter}'")
                        skipped_filter += 1
                        db.add(EmailLog(
                            mailbox_id=mb.id, fingerprint=fingerprint,
                            subject=subj[:500], sender=raw["sender"][:500],
                            category="filtered", telegram_sent=False,
                            skip_reason="filter", received_at=raw["timestamp"],
                        ))
                        await db.commit()
                        if not cursor_blocked:
                            cursor = max(cursor or 0, raw["uid"])
                        continue

                # ── Rule matching ───────────────────────────────────
                matched_rule: Optional[MailRoutingRule] = None
                category = None
                extra = {}

                # 1. User rules (non-builtin, ordered by priority), scoped to
                #    this mailbox or global (mailbox_id is None)
                for rule in user_rules:
                    if rule.mailbox_id not in (None, mb.id):
                        continue
                    if _rule_matches(rule, raw["sender"], raw["subject"], raw["body"], raw["recipient"]):
                        matched_rule = rule
                        category = rule.name
                        break

                # 1.5. Non-general built-in rules with custom match_values
                # These extend (not replace) hardcoded detection with admin-defined keywords
                if matched_rule is None and custom_builtin_rules:
                    for rule in custom_builtin_rules:
                        if _rule_matches(rule, raw["sender"], raw["subject"], raw["body"], raw["recipient"]):
                            matched_rule = rule
                            category = rule.builtin_key
                            break

                # 2. Built-in classification
                if matched_rule is None:
                    category, extra = classify_email(
                        raw["sender"], raw["subject"], raw["body"],
                        raw_html=raw["raw_html"], raw_text=raw["raw_text"],
                    )
                    matched_rule = builtin_map.get(category)

                # ── Display config from rule ────────────────────────
                display = None
                rule_target = None
                if matched_rule:
                    display = {
                        "label":        matched_rule.label,
                        "hashtag":      matched_rule.hashtag or "",
                        "mention_users": matched_rule.mention_users or "",
                        "include_body": matched_rule.include_body,
                    }
                    if matched_rule.telegram_target:
                        rule_target = matched_rule.telegram_target

                log = EmailLog(
                    mailbox_id=mb.id,
                    fingerprint=fingerprint,
                    subject=raw["subject"][:500],
                    sender=raw["sender"][:500],
                    category=category,
                    rule_id=matched_rule.id if matched_rule else None,
                    body=(raw["body"] or "")[:65536] or None,
                    telegram_sent=False,
                    extracted_code=extra.get("code") if category == "adobe" else None,
                    received_at=raw["timestamp"],
                    # only real RFC Message-IDs (fallback ids are "date|subject" strings)
                    message_id=raw["msg_id"][:500] if raw["msg_id"].startswith("<") else None,
                )

                # ── Triage: send now, keep for the digest, or keep quiet ──
                send_now = True
                urgent_text = None
                if triage_on:
                    if category == "adobe" or mail_triage.is_code(raw["subject"]):
                        log.triage = "code"
                    elif category == "backup_alerts":
                        summary = extra.get("summary")
                        failed = getattr(summary, "status", "") != "successful"
                        log.triage, log.triage_topic = ("urgent" if failed else "noise"), "services"
                        send_now = failed
                    else:
                        verdict = await mail_triage.classify(
                            mb.email, raw["sender"], raw["subject"], raw["body"], examples)
                        if verdict:  # None = model failed → old behaviour, sent as is
                            log.triage = verdict["verdict"]
                            log.triage_topic = verdict["topic"]
                            log.triage_summary = verdict["summary"]
                            log.triage_action = verdict["action"]
                            if log.triage != "urgent":
                                send_now = False
                            elif await mail_triage.is_repeat(db, raw["sender"], raw["subject"], raw["timestamp"]):
                                send_now = False
                                log.skip_reason = "repeat"
                            else:
                                urgent_text = True
                    if log.triage == "noise":
                        # Nothing to do: straight to the archive, out of the inbox count.
                        log.status = "solved"
                        log.solved_at = datetime.now(timezone.utc)

                db.add(log)
                await db.flush()   # the id goes into the portal link

                effective_target = rule_target or mb.telegram_target
                chat_id, thread_id = _resolve_target(effective_target)
                tg_target_str = f"{chat_id}:{thread_id}" if thread_id else chat_id
                sent = False
                if send_now:
                    if urgent_text:
                        message = mail_triage.format_urgent(log, mb.email, _local_time(raw["timestamp"]), display)
                    else:
                        message = format_message(
                            category, extra,
                            raw["sender"], raw["recipient"],
                            raw["subject"], raw["timestamp"],
                            raw["body"], mb.email,
                            display=display,
                        )
                    if not chat_id:
                        logger.warning(f"[mail-reporter] No Telegram target for {mb.email}")
                        log.skip_reason = "no_target"
                    else:
                        sent = await send_telegram_message(chat_id, message, thread_id or None)
                        if not sent:
                            log.skip_reason = "send_error"
                    log.telegram_sent = sent
                    log.telegram_target_used = tg_target_str if chat_id else None

                    if matched_rule is not None:
                        notified = await _notify_rule_users(
                            db, matched_rule, raw["subject"], raw["sender"], mb.email
                        )
                        if notified:
                            logger.info(
                                "[mail-reporter] rule '%s' notified %d user(s) directly",
                                matched_rule.name, notified,
                            )

                await db.commit()
                if not cursor_blocked:
                    cursor = max(cursor or 0, raw["uid"])

                if sent:
                    sent_count += 1
                    logger.info(
                        f"[mail-reporter] SENT [{category}/{log.triage or '-'}] '{raw['subject']}' "
                        f"from {mb.email} → {tg_target_str}"
                    )
                elif log.triage:
                    logger.info(f"[mail-reporter] HELD [{log.triage}] '{raw['subject']}' from {mb.email}")

            except Exception as e:
                cursor_blocked = True
                await db.rollback()
                logger.error(f"[mail-reporter] Error processing email from {mb.email}: {e}")

        # Update mailbox status
        row = await db.get(MailboxConfig, mb.id)
        if row:
            row.last_poll_at = datetime.now(timezone.utc)
            row.last_error = None
            row.consecutive_failures = 0
            row.imap_uidvalidity = uidvalidity
            if cursor:
                row.imap_last_uid = cursor

        await db.commit()

    logger.info(
        f"[mail-reporter] {mb.email} — "
        f"{len(raw_emails)} fetched, {sent_count} sent, "
        f"{skipped_dedup} dedup, {skipped_filter} filtered"
    )


async def check_all_mailboxes():
    try:
        await _check_all_mailboxes()
    except Exception as exc:
        logger.exception("check_all_mailboxes crashed: %s", exc)


async def _check_all_mailboxes():
    """APScheduler entry point. Loads rules once, then checks all enabled mailboxes."""
    async with AsyncSessionFactory() as db:
        mb_result = await db.execute(
            select(MailboxConfig).where(MailboxConfig.enabled == True)
        )
        mailboxes = mb_result.scalars().all()

        rule_result = await db.execute(
            select(MailRoutingRule)
            .where(MailRoutingRule.enabled == True)
            .order_by(MailRoutingRule.priority)
        )
        all_rules = rule_result.scalars().all()

    if not mailboxes:
        return

    user_rules  = [r for r in all_rules if not r.is_builtin]
    builtin_map = {r.builtin_key: r for r in all_rules if r.is_builtin and r.builtin_key}
    # Built-in rules (except general) that have custom match_values set by admins
    custom_builtin_rules = [
        r for r in all_rules
        if r.is_builtin and r.builtin_key != "general" and r.match_values and r.enabled
    ]

    examples = ""
    from app.services import mail_triage
    if mail_triage.enabled():
        async with AsyncSessionFactory() as db:
            examples = await mail_triage.load_examples(db)

    for mb in mailboxes:
        try:
            await _check_one_mailbox(mb, user_rules, builtin_map, custom_builtin_rules, examples)
        except Exception:
            logger.exception(f"[mail-reporter] Unhandled error for {mb.email}")
