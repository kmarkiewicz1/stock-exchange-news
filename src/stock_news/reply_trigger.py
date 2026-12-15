"""IMAP reply checker that triggers on-demand digests when user replies to a summary email."""

from __future__ import annotations

import email
import imaplib
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.header import decode_header
from email.message import Message
from email.utils import parseaddr, parsedate_to_datetime
from typing import List, Set

from .config import ImapConfig

logger = logging.getLogger(__name__)

# Generic command words that mean "just send a normal fresh digest" (no special focus filter)
GENERIC_REFRESH_COMMANDS = {
    "odśwież",
    "odswiez",
    "refresh",
    "update",
    "aktualizuj",
    "aktualizacja",
    "sprawdź",
    "sprawdz",
    "raport",
    "nowy",
    "nowy raport",
    "podsumowanie",
    "ok",
    "dawaj",
    "run",
}

QUOTE_CUTOFF_PATTERNS = [
    re.compile(r"^on .+ wrote:\s*$", re.IGNORECASE),
    re.compile(r"^w dniu .+ napisa[łl].*:\s*$", re.IGNORECASE),
    re.compile(r"^dnia .+ napisa[łl].*:\s*$", re.IGNORECASE),
    re.compile(r"^-{2,}\s*original message\s*-{2,}", re.IGNORECASE),
    re.compile(r"^-{2,}\s*oryginalna wiadomość\s*-{2,}", re.IGNORECASE),
    re.compile(r"^from:\s+.+", re.IGNORECASE),
    re.compile(r"^od:\s+.+", re.IGNORECASE),
]


@dataclass
class ReplyTriggerRequest:
    sender: str
    subject: str
    message_id: str | None
    focus_query: str | None


def decode_mime_header(raw_value: str | None) -> str:
    """Decode MIME encoded-word headers (e.g. =?UTF-8?Q?...?=)."""
    if not raw_value:
        return ""
    parts: List[str] = []
    for chunk, charset in decode_header(raw_value):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts).strip()


def extract_plain_text_body(msg: Message) -> str:
    """Extract plain text body from an email.message.Message."""
    if msg.is_multipart():
        for part in msg.walk():
            content_type = part.get_content_type()
            disposition = str(part.get("Content-Disposition", "")).lower()
            if content_type == "text/plain" and "attachment" not in disposition:
                payload = part.get_payload(decode=True)
                if payload is not None:
                    charset = part.get_content_charset() or "utf-8"
                    return payload.decode(charset, errors="replace")
        return ""
    payload = msg.get_payload(decode=True)
    if payload is None:
        return ""
    charset = msg.get_content_charset() or "utf-8"
    return payload.decode(charset, errors="replace")


def extract_reply_focus(body: str) -> str | None:
    """Strip quoted original email & signature; return custom focus query or None."""
    if not body:
        return None

    clean_lines: List[str] = []
    for raw_line in body.splitlines():
        line = raw_line.strip()
        if line == "--":  # Standard email signature delimiter
            break
        if line.startswith(">"):
            break
        if any(pattern.match(line) for pattern in QUOTE_CUTOFF_PATTERNS):
            break
        clean_lines.append(line)

    text = " ".join(part for part in clean_lines if part).strip()
    if not text:
        return None

    normalized = re.sub(r"[.!?\s]+$", "", text.lower()).strip()
    if normalized in GENERIC_REFRESH_COMMANDS:
        return None

    return text[:200]


def is_matching_trigger_subject(subject: str, subject_prefix: str) -> bool:
    """Check whether the email subject is a reply to our digest or an explicit trigger."""
    subj_lower = subject.lower().strip()
    prefix_lower = subject_prefix.lower().strip()

    if prefix_lower and prefix_lower in subj_lower:
        return True
    if any(subj_lower.startswith(p) for p in ("re:", "odp:")) and (
        "giełd" in subj_lower or "gield" in subj_lower or "podsumowanie" in subj_lower
    ):
        return True
    if "[giełda]" in subj_lower or "[gielda]" in subj_lower or "raport giełdowy" in subj_lower:
        return True
    return False


def _extract_referenced_ids(msg: Message) -> Set[str]:
    """Extract normalized Message-IDs from In-Reply-To and References headers."""
    ids: Set[str] = set()
    for header_name in ("In-Reply-To", "References"):
        raw = msg.get(header_name) or ""
        for token in re.findall(r"<[^>]+>", raw):
            ids.add(token.strip())
    return ids


def _is_recent_message(msg: Message, max_age_hours: int = 24) -> bool:
    """Return True if the message Date is within max_age_hours (or unparseable)."""
    date_hdr = msg.get("Date")
    if not date_hdr:
        return True
    try:
        dt = parsedate_to_datetime(date_hdr)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        cutoff = datetime.now(timezone.utc) - timedelta(hours=max_age_hours)
        return dt >= cutoff
    except Exception:
        return True


def check_for_reply_triggers(
    imap_config: ImapConfig,
    subject_prefix: str,
    dry_run: bool = False,
    max_triggers: int = 3,
) -> List[ReplyTriggerRequest]:
    """Poll IMAP INBOX for recent replies from allowed senders (works even for self-replies marked Seen by Gmail)."""
    triggers: List[ReplyTriggerRequest] = []
    mail = imaplib.IMAP4_SSL(imap_config.imap_host, imap_config.imap_port)
    try:
        mail.login(imap_config.imap_user, imap_config.imap_password)
        mail.select("INBOX")

        since_date = (datetime.now(timezone.utc) - timedelta(days=2)).strftime("%d-%b-%Y")
        status, data = mail.search(None, "SINCE", since_date)
        if status != "OK" or not data or not data[0]:
            logger.info("Brak ostatnich wiadomości w skrzynce IMAP (od %s).", since_date)
            return []

        msg_ids = data[0].split()[-40:]
        logger.info("Sprawdzanie %d ostatnich wiadomości w INBOX (od %s).", len(msg_ids), since_date)

        parsed_messages: List[tuple[bytes, Message]] = []
        answered_ids: Set[str] = set()

        for msg_num in msg_ids:
            # Use BODY.PEEK[] so we never mark unrelated emails as read
            fetch_status, msg_data = mail.fetch(msg_num, "(BODY.PEEK[])")
            if fetch_status != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                continue

            parsed = email.message_from_bytes(msg_data[0][1])
            parsed_messages.append((msg_num, parsed))

            if parsed.get("X-Stock-News-Digest"):
                answered_ids.update(_extract_referenced_ids(parsed))

        for msg_num, parsed in reversed(parsed_messages):
            if len(triggers) >= max_triggers:
                break

            # Skip our own outgoing digest emails
            if parsed.get("X-Stock-News-Digest"):
                continue

            if not _is_recent_message(parsed, max_age_hours=24):
                continue

            sender_addr = parseaddr(parsed.get("From", ""))[1].lower().strip()
            subject = decode_mime_header(parsed.get("Subject"))
            message_id = (parsed.get("Message-ID") or "").strip() or None

            if sender_addr not in imap_config.allowed_senders:
                continue

            if not is_matching_trigger_subject(subject, subject_prefix):
                continue

            if message_id and message_id in answered_ids:
                continue

            # Ensure this is either a reply or an explicit new trigger email
            is_reply_header = bool(parsed.get("In-Reply-To") or parsed.get("References"))
            is_reply_subject = any(subject.lower().strip().startswith(p) for p in ("re:", "odp:"))
            is_explicit_new = (
                "raport giełdowy" in subject.lower()
                or "odśwież" in subject.lower()
                or "odswiez" in subject.lower()
            )
            if not (is_reply_header or is_reply_subject or is_explicit_new):
                continue

            body = extract_plain_text_body(parsed)
            focus = extract_reply_focus(body)

            triggers.append(
                ReplyTriggerRequest(
                    sender=sender_addr,
                    subject=subject,
                    message_id=message_id,
                    focus_query=focus,
                )
            )
            logger.info(
                "Wykryto prośbę o raport z e-maila od %s (temat: '%s', fokus: %s)",
                sender_addr,
                subject,
                focus or "brak (pełny raport)",
            )

            if not dry_run:
                mail.store(msg_num, "+FLAGS", "\\Seen")
    finally:
        try:
            mail.close()
        except Exception:
            pass
        try:
            mail.logout()
        except Exception:
            pass

    return triggers
