"""CLI entry point for Stock Exchange News Digest."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from .config import load_app_config, load_email_config, load_imap_config
from .emailer import render_email, send_email
from .fetcher import fetch_all_news
from .reply_trigger import check_for_reply_triggers
from .summarizer import summarize_with_gemini

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("stock_news")


def run_digest(
    config_path: str | None = None,
    hours_lookback: int | None = None,
    extra_focus: str | None = None,
    dry_run: bool = False,
    output_html: str | None = None,
    triggered_by_reply: bool = False,
    reply_to_sender: str | None = None,
    in_reply_to: str | None = None,
) -> int:
    """Fetch news, summarize via Google Gemini, and send (or preview) email."""
    app_config = load_app_config(config_path)

    pl_articles, foreign_articles = fetch_all_news(
        app_config,
        hours_lookback=hours_lookback,
        extra_focus=extra_focus,
    )

    summary = summarize_with_gemini(
        pl_articles=pl_articles,
        foreign_articles=foreign_articles,
        watchlist=app_config.watchlist,
        model=app_config.gemini_model,
        extra_focus=extra_focus,
    )

    subject, plain_text, html_body = render_email(
        summary=summary,
        subject_prefix=app_config.email_subject_prefix,
        extra_focus=extra_focus,
        triggered_by_reply=triggered_by_reply,
    )

    if output_html:
        out_path = Path(output_html)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(html_body, encoding="utf-8")
        logger.info("Zapisano podgląd HTML do: %s", out_path)

    if dry_run:
        logger.info("Tryb --dry-run: e-mail NIE został wysłany.")
        print("\n" + plain_text)
        return 0

    email_config = load_email_config()
    recipients = [reply_to_sender] if reply_to_sender else None
    send_email(
        email_config=email_config,
        subject=subject,
        plain_text=plain_text,
        html_body=html_body,
        recipients=recipients,
        in_reply_to=in_reply_to,
    )
    return 0


def run_check_replies(
    config_path: str | None = None,
    hours_lookback: int | None = None,
    dry_run: bool = False,
) -> int:
    """Check IMAP inbox for reply triggers and send fresh digests when requested."""
    app_config = load_app_config(config_path)
    imap_config = load_imap_config()

    triggers = check_for_reply_triggers(
        imap_config=imap_config,
        subject_prefix=app_config.email_subject_prefix,
        dry_run=dry_run,
    )

    if not triggers:
        logger.info("Brak nowych odpowiedzi wyzwalających raport.")
        return 0

    for req in triggers:
        logger.info("Uruchamianie raportu na żądanie dla: %s", req.sender)
        run_digest(
            config_path=config_path,
            hours_lookback=hours_lookback,
            extra_focus=req.focus_query,
            dry_run=dry_run,
            triggered_by_reply=True,
            reply_to_sender=req.sender,
            in_reply_to=req.message_id,
        )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="stock-news",
        description="Cykliczny przegląd wiadomości giełdowych (Polska + świat) z podsumowaniem Gemini AI.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_p = subparsers.add_parser("run", help="Pobierz wiadomości, podsumuj przez Gemini i wyślij e-mail.")
    run_p.add_argument("--config", default=None, help="Ścieżka do pliku config.yaml.")
    run_p.add_argument("--hours", type=int, default=None, help="Ile godzin wstecz pobierać newsy (domyślnie z config.yaml).")
    run_p.add_argument("--focus", default=None, help="Dodatkowe spółki/tematy, na które Gemini ma zwrócić uwagę.")
    run_p.add_argument("--dry-run", action="store_true", help="Nie wysyłaj maila, tylko wypisz podsumowanie w konsoli.")
    run_p.add_argument("--output-html", default=None, help="Opcjonalna ścieżka do zapisu podglądu HTML.")

    reply_p = subparsers.add_parser(
        "check-replies",
        help="Sprawdź skrzynkę IMAP pod kątem odpowiedzi na maila i wyślij raport na żądanie.",
    )
    reply_p.add_argument("--config", default=None, help="Ścieżka do pliku config.yaml.")
    reply_p.add_argument("--hours", type=int, default=None, help="Ile godzin wstecz pobierać newsy.")
    reply_p.add_argument("--dry-run", action="store_true", help="Tylko sprawdź bez oznaczania jako przeczytane i bez wysyłki.")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "run":
        return run_digest(
            config_path=args.config,
            hours_lookback=args.hours,
            extra_focus=args.focus,
            dry_run=args.dry_run,
            output_html=args.output_html,
        )
    if args.command == "check-replies":
        return run_check_replies(
            config_path=args.config,
            hours_lookback=args.hours,
            dry_run=args.dry_run,
        )
    return 1


if __name__ == "__main__":
    sys.exit(main())
