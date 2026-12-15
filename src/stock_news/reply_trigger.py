"""IMAP reply checker that triggers on-demand digests when user replies to a summary email."""

from __future__ import annotations

import email
import imaplib
import logging
import re
from dataclasses import dataclass
from email.header import decode_header
from email.message import Message
from email.utils import parseaddr
from typing import List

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


def check_for_reply_triggers(
    imap_config: ImapConfig,
    subject_prefix: str,
    dry_run: bool = False,
    max_triggers: int = 3,
) -> List[ReplyTriggerRequest]:
    """Poll IMAP INBOX for unread replies from allowed senders."""
    triggers: List[ReplyTriggerRequest] = []
    mail = imaplib.IMAP4_SSL(imap_config.imap_host, imap_config.imap_port)
    try:
        mail.login(imap_config.imap_user, imap_config.imap_password)
        mail.select("INBOX")

        status, data = mail.search(None, "UNSEEN")
        if status != "OK" or not data or not data[0]:
            logger.info("Brak nieprzeczytanych wiadomości w skrzynce IMAP.")
            return []

        msg_ids = data[0].split()
        logger.info("Sprawdzanie %d nieprzeczytanych wiadomości w INBOX.", len(msg_ids))

        for msg_num in reversed(msg_ids):
            if len(triggers) >= max_triggers:
                break

            # Use BODY.PEEK[] so we don't mark unrelated emails as read
            fetch_status, msg_data = mail.fetch(msg_num, "(BODY.PEEK[])")
            if fetch_status != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                continue

            raw_bytes = msg_data[0][1]
            parsed = email.message_from_bytes(raw_bytes)

            sender_addr = parseaddr(parsed.get("From", ""))[1].lower().strip()
            subject = decode_mime_header(parsed.get("Subject"))
            message_id = parsed.get("Message-ID")

            if sender_addr not in imap_config.allowed_senders:
                continue

            if not is_matching_trigger_subject(subject, subject_prefix):
                continue

            # Ignore our own outgoing digest emails if sender == recipient and subject isn't a reply
            is_reply_header = bool(parsed.get("In-Reply-To") or parsed.get("References"))
            is_reply_subject = any(subject.lower().strip().startswith(p) for p in ("re:", "odp:"))
            is_explicit_new = "raport giełdowy" in subject.lower() or "odśwież" in subject.lower() or "odswiez" in subject.lower()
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
