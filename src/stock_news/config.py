"""Configuration loading from config.yaml and environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

import yaml
from dotenv import load_dotenv


DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config.yaml"


@dataclass(frozen=True)
class FeedConfig:
    name: str
    url: str


@dataclass(frozen=True)
class EmailConfig:
    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_password: str
    email_from: str
    email_to: List[str]


@dataclass(frozen=True)
class ImapConfig:
    imap_host: str
    imap_port: int
    imap_user: str
    imap_password: str
    allowed_senders: List[str]


@dataclass(frozen=True)
class AppConfig:
    hours_lookback: int = 24
    max_articles_per_feed: int = 12
    max_articles_per_region: int = 35
    gemini_model: str = "gemini-3.5-flash-lite"
    email_subject_prefix: str = "[Giełda] Podsumowanie rynków"
    watchlist: List[str] = field(default_factory=list)
    feeds_pl: List[FeedConfig] = field(default_factory=list)
    feeds_foreign: List[FeedConfig] = field(default_factory=list)


def _split_csv(value: str | None) -> List[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def load_app_config(config_path: Path | str | None = None) -> AppConfig:
    """Load application configuration from YAML and .env."""
    load_dotenv()

    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    raw: dict = {}
    if path.exists():
        with path.open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}

    feeds_pl = [
        FeedConfig(name=item["name"], url=item["url"])
        for item in raw.get("feeds_pl", [])
        if item.get("name") and item.get("url")
    ]
    feeds_foreign = [
        FeedConfig(name=item["name"], url=item["url"])
        for item in raw.get("feeds_foreign", [])
        if item.get("name") and item.get("url")
    ]

    gemini_model = (os.getenv("GEMINI_MODEL") or "").strip() or raw.get("gemini_model", "gemini-3.5-flash-lite")

    return AppConfig(
        hours_lookback=int(raw.get("hours_lookback", 24)),
        max_articles_per_feed=int(raw.get("max_articles_per_feed", 12)),
        max_articles_per_region=int(raw.get("max_articles_per_region", 35)),
        gemini_model=gemini_model,
        email_subject_prefix=str(raw.get("email_subject_prefix", "[Giełda] Podsumowanie rynków")),
        watchlist=[str(w).strip() for w in raw.get("watchlist", []) if str(w).strip()],
        feeds_pl=feeds_pl,
        feeds_foreign=feeds_foreign,
    )


def load_email_config() -> EmailConfig:
    """Load SMTP settings from environment variables."""
    load_dotenv()

    smtp_host = (os.getenv("SMTP_HOST") or "smtp.gmail.com").strip()
    smtp_port = int((os.getenv("SMTP_PORT") or "587").strip())
    smtp_user = (os.getenv("SMTP_USER") or "").strip()
    smtp_password = (os.getenv("SMTP_PASSWORD") or "").strip()
    email_from = (os.getenv("EMAIL_FROM") or smtp_user).strip()
    email_to = _split_csv(os.getenv("EMAIL_TO") or smtp_user)

    missing = []
    if not smtp_user:
        missing.append("SMTP_USER")
    if not smtp_password:
        missing.append("SMTP_PASSWORD")
    if not email_to:
        missing.append("EMAIL_TO")
    if missing:
        raise ValueError(f"Brak wymaganych zmiennych środowiskowych do wysyłki e-mail: {', '.join(missing)}")

    return EmailConfig(
        smtp_host=smtp_host,
        smtp_port=smtp_port,
        smtp_user=smtp_user,
        smtp_password=smtp_password,
        email_from=email_from,
        email_to=email_to,
    )


def load_imap_config() -> ImapConfig:
    """Load IMAP settings from environment variables (falls back to SMTP credentials)."""
    load_dotenv()

    imap_host = (os.getenv("IMAP_HOST") or "imap.gmail.com").strip()
    imap_port = int((os.getenv("IMAP_PORT") or "993").strip())
    imap_user = (os.getenv("IMAP_USER") or os.getenv("SMTP_USER") or "").strip()
    imap_password = (os.getenv("IMAP_PASSWORD") or os.getenv("SMTP_PASSWORD") or "").strip()
    allowed_raw = os.getenv("ALLOWED_TRIGGER_SENDERS") or os.getenv("EMAIL_TO") or imap_user
    allowed_senders = [addr.lower() for addr in _split_csv(allowed_raw)]

    missing = []
    if not imap_user:
        missing.append("IMAP_USER (lub SMTP_USER)")
    if not imap_password:
        missing.append("IMAP_PASSWORD (lub SMTP_PASSWORD)")
    if missing:
        raise ValueError(f"Brak wymaganych zmiennych środowiskowych do IMAP: {', '.join(missing)}")

    return ImapConfig(
        imap_host=imap_host,
        imap_port=imap_port,
        imap_user=imap_user,
        imap_password=imap_password,
        allowed_senders=allowed_senders,
    )
