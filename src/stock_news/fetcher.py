"""RSS news fetcher for Polish and foreign stock market feeds."""

from __future__ import annotations

import calendar
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Iterable, List, Tuple
from urllib.parse import urlparse, urlunparse

import feedparser
import requests
from bs4 import BeautifulSoup

from .config import AppConfig, FeedConfig

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 15
USER_AGENT = (
    "Mozilla/5.0 (compatible; StockExchangeNewsBot/1.0; "
    "+https://github.com/stock-exchange-news)"
)


@dataclass
class Article:
    title: str
    url: str
    source: str
    region: str  # "pl" or "foreign"
    published: datetime | None = None
    summary: str = ""
    matched_watchlist: List[str] = field(default_factory=list)


def clean_html(raw_html: str, max_len: int = 320) -> str:
    """Strip HTML tags and collapse whitespace."""
    if not raw_html:
        return ""
    soup = BeautifulSoup(raw_html, "html.parser")
    text = soup.get_text(separator=" ", strip=True)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        return text[: max_len - 1].rstrip() + "…"
    return text


def normalize_url(url: str) -> str:
    """Normalize URL by stripping query/fragment noise for deduplication."""
    if not url:
        return ""
    parsed = urlparse(url.strip())
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/"), "", "", ""))


def normalize_title(title: str) -> str:
    """Normalize title for fuzzy deduplication."""
    return re.sub(r"[^a-ząćęłńóśźż0-9]+", " ", title.lower()).strip()


def _parse_entry_datetime(entry: dict) -> datetime | None:
    for key in ("published_parsed", "updated_parsed"):
        struct_time = entry.get(key)
        if struct_time:
            try:
                timestamp = calendar.timegm(struct_time)
                return datetime.fromtimestamp(timestamp, tz=timezone.utc)
            except (OverflowError, ValueError, TypeError):
                continue
    return None


def find_watchlist_matches(text: str, keywords: Iterable[str]) -> List[str]:
    """Return keywords that appear in the given text (case-insensitive)."""
    lowered = text.lower()
    matches: List[str] = []
    for kw in keywords:
        kw_clean = kw.strip()
        if kw_clean and kw_clean.lower() in lowered:
            matches.append(kw_clean)
    return matches


def fetch_feed(
    feed: FeedConfig,
    region: str,
    cutoff: datetime,
    max_articles: int,
    keywords: List[str],
    session: requests.Session | None = None,
) -> List[Article]:
    """Fetch and parse a single RSS feed, returning recent articles."""
    http = session or requests.Session()
    try:
        resp = http.get(
            feed.url,
            headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/xml, text/xml, */*"},
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
    except requests.RequestException as exc:
        logger.warning("Nie udało się pobrać kanału '%s' (%s): %s", feed.name, feed.url, exc)
        return []

    parsed = feedparser.parse(resp.content)
    if getattr(parsed, "bozo", False) and not parsed.entries:
        logger.warning("Błąd parsowania RSS '%s': %s", feed.name, getattr(parsed, "bozo_exception", "unknown"))
        return []

    articles: List[Article] = []
    for entry in parsed.entries[: max_articles * 2]:
        title = clean_html(entry.get("title", ""), max_len=240)
        url = (entry.get("link") or "").strip()
        if not title or not url:
            continue

        published = _parse_entry_datetime(entry)
        if published is not None and published < cutoff:
            continue

        raw_summary = entry.get("summary") or entry.get("description") or ""
        summary = clean_html(raw_summary, max_len=320)
        matches = find_watchlist_matches(f"{title} {summary}", keywords)

        articles.append(
            Article(
                title=title,
                url=url,
                source=feed.name,
                region=region,
                published=published,
                summary=summary,
                matched_watchlist=matches,
            )
        )
        if len(articles) >= max_articles:
            break

    logger.info("Pobrano %d wiadomości z '%s' (%s)", len(articles), feed.name, region)
    return articles


def deduplicate_and_rank(articles: List[Article], max_total: int) -> List[Article]:
    """Deduplicate articles by URL/title and sort by watchlist relevance then recency."""
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    unique: List[Article] = []

    for art in articles:
        norm_url = normalize_url(art.url)
        norm_title = normalize_title(art.title)
        if (norm_url and norm_url in seen_urls) or (norm_title and norm_title in seen_titles):
            continue
        if norm_url:
            seen_urls.add(norm_url)
        if norm_title:
            seen_titles.add(norm_title)
        unique.append(art)

    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    unique.sort(
        key=lambda a: (
            1 if a.matched_watchlist else 0,
            len(a.matched_watchlist),
            a.published or epoch,
        ),
        reverse=True,
    )
    return unique[:max_total]


def fetch_all_news(
    config: AppConfig,
    hours_lookback: int | None = None,
    extra_focus: str | None = None,
) -> Tuple[List[Article], List[Article]]:
    """Fetch Polish and foreign market news according to configuration."""
    lookback = hours_lookback if hours_lookback is not None else config.hours_lookback
    cutoff = datetime.now(timezone.utc) - timedelta(hours=lookback)

    keywords = list(config.watchlist)
    if extra_focus:
        extra_terms = [t.strip() for t in re.split(r"[,;\n]+", extra_focus) if t.strip()]
        keywords.extend(extra_terms)

    session = requests.Session()
    pl_raw: List[Article] = []
    for feed in config.feeds_pl:
        pl_raw.extend(fetch_feed(feed, "pl", cutoff, config.max_articles_per_feed, keywords, session))

    foreign_raw: List[Article] = []
    for feed in config.feeds_foreign:
        foreign_raw.extend(fetch_feed(feed, "foreign", cutoff, config.max_articles_per_feed, keywords, session))

    pl_articles = deduplicate_and_rank(pl_raw, config.max_articles_per_region)
    foreign_articles = deduplicate_and_rank(foreign_raw, config.max_articles_per_region)

    logger.info(
        "Łącznie po deduplikacji: %d wiadomości PL, %d wiadomości zagranicznych.",
        len(pl_articles),
        len(foreign_articles),
    )
    return pl_articles, foreign_articles
