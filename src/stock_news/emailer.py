"""HTML and plain-text email builder and SMTP sender."""

from __future__ import annotations

import html
import logging
import smtplib
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import List, Tuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .config import EmailConfig
from .summarizer import DigestSummary, NewsHighlight

logger = logging.getLogger(__name__)


def _now_warsaw() -> datetime:
    try:
        return datetime.now(ZoneInfo("Europe/Warsaw"))
    except ZoneInfoNotFoundError:
        return datetime.now(timezone.utc)


def _render_highlights_html(items: List[NewsHighlight], accent_color: str) -> str:
    if not items:
        return '<p style="color:#64748b;font-size:14px;margin:8px 0;">Brak istotnych wiadomości w tej kategorii.</p>'

    cards: List[str] = []
    for item in items:
        title_esc = html.escape(item.title)
        summary_esc = html.escape(item.summary)
        source_esc = html.escape(item.source) if item.source else "Źródło"
        url_esc = html.escape(item.url, quote=True)
        impact_html = ""
        if item.impact:
            impact_html = (
                f'<p style="margin:6px 0 0 0;font-size:13px;color:#0f172a;'
                f'background:#f8fafc;padding:6px 10px;border-left:3px solid {accent_color};border-radius:3px;">'
                f'<strong>Wpływ:</strong> {html.escape(item.impact)}</p>'
            )

        title_block = (
            f'<a href="{url_esc}" style="color:#0f172a;text-decoration:none;font-weight:700;font-size:15px;">'
            f"{title_esc}</a>"
            if item.url
            else f'<span style="color:#0f172a;font-weight:700;font-size:15px;">{title_esc}</span>'
        )
        link_block = (
            f' &middot; <a href="{url_esc}" style="color:{accent_color};text-decoration:none;">Czytaj więcej &rarr;</a>'
            if item.url
            else ""
        )

        cards.append(
            f"""
            <div style="border:1px solid #e2e8f0;border-radius:8px;padding:14px 16px;margin-bottom:12px;background:#ffffff;">
              <div style="margin-bottom:6px;">{title_block}</div>
              <p style="margin:0;font-size:14px;line-height:1.5;color:#334155;">{summary_esc}</p>
              {impact_html}
              <div style="margin-top:8px;font-size:12px;color:#64748b;">
                Źródło: {source_esc}{link_block}
              </div>
            </div>
            """
        )
    return "\n".join(cards)


def _render_highlights_text(items: List[NewsHighlight]) -> str:
    if not items:
        return "  (brak istotnych wiadomości w tej kategorii)\n"
    lines: List[str] = []
    for item in items:
        lines.append(f"* {item.title}")
        if item.summary:
            lines.append(f"  {item.summary}")
        if item.impact:
            lines.append(f"  Wpływ: {item.impact}")
        if item.source or item.url:
            lines.append(f"  Źródło: {item.source} | {item.url}")
        lines.append("")
    return "\n".join(lines)


def render_email(
    summary: DigestSummary,
    subject_prefix: str = "[Giełda] Podsumowanie rynków",
    extra_focus: str | None = None,
    triggered_by_reply: bool = False,
    now: datetime | None = None,
) -> Tuple[str, str, str]:
    """Render (subject, plain_text, html_body) for the market news digest."""
    dt = now or _now_warsaw()
    date_str = dt.strftime("%Y-%m-%d %H:%M")

    subject = f"{subject_prefix} ({dt.strftime('%d.%m.%Y %H:%M')})"
    if extra_focus:
        short_focus = extra_focus.strip().replace("\n", " ")[:45]
        subject = f"{subject_prefix}: {short_focus} ({dt.strftime('%d.%m.%Y')})"

    trigger_badge = ""
    if triggered_by_reply:
        trigger_badge = (
            '<div style="display:inline-block;background:#dbeafe;color:#1e40af;'
            'font-size:12px;font-weight:600;padding:4px 10px;border-radius:999px;margin-top:8px;">'
            "Wygenerowano na żądanie (odpowiedź na e-mail)"
            "</div>"
        )

    focus_banner_html = ""
    if extra_focus:
        focus_banner_html = (
            f'<div style="background:#fef3c7;border:1px solid #f59e0b;border-radius:8px;'
            f'padding:10px 14px;margin-bottom:16px;font-size:13px;color:#92400e;">'
            f"<strong>Dodatkowy fokus zapytania:</strong> {html.escape(extra_focus)}"
            f"</div>"
        )

    warning_html = ""
    if summary.warning:
        warning_html = (
            f'<div style="background:#fee2e2;border:1px solid #ef4444;border-radius:8px;'
            f'padding:10px 14px;margin-bottom:16px;font-size:13px;color:#991b1b;">'
            f"<strong>Uwaga:</strong> {html.escape(summary.warning)}"
            f"</div>"
        )

    tldr_items_html = "".join(
        f'<li style="margin-bottom:6px;line-height:1.5;color:#1e293b;">{html.escape(point)}</li>'
        for point in summary.tldr
    )

    watchlist_section_html = ""
    if summary.watchlist_highlights:
        watchlist_section_html = f"""
        <h2 style="font-size:17px;color:#0f172a;border-bottom:2px solid #f59e0b;padding-bottom:6px;margin:24px 0 12px 0;">
          Obserwowane spółki i tematy
        </h2>
        {_render_highlights_html(summary.watchlist_highlights, accent_color="#d97706")}
        """

    html_body = f"""<!DOCTYPE html>
<html lang="pl">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{html.escape(subject)}</title>
</head>
<body style="margin:0;padding:0;background:#f1f5f9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;">
  <div style="max-width:680px;margin:20px auto;background:#ffffff;border-radius:12px;overflow:hidden;box-shadow:0 2px 8px rgba(15,23,42,0.08);">
    <div style="background:#0f172a;color:#ffffff;padding:22px 24px;">
      <h1 style="margin:0;font-size:21px;font-weight:700;">Przegląd wiadomości giełdowych</h1>
      <div style="margin-top:4px;font-size:13px;color:#94a3b8;">Wygenerowano: {html.escape(date_str)}</div>
      {trigger_badge}
    </div>

    <div style="padding:20px 24px;">
      {warning_html}
      {focus_banner_html}

      <div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:14px 18px;margin-bottom:18px;">
        <h2 style="margin:0 0 8px 0;font-size:16px;color:#0f172a;">TL;DR — Najważniejsze w skrócie</h2>
        <ul style="margin:0;padding-left:18px;font-size:14px;">
          {tldr_items_html}
        </ul>
      </div>

      <div style="background:#eff6ff;border-left:4px solid #2563eb;padding:12px 16px;border-radius:4px;margin-bottom:20px;font-size:14px;color:#1e3a8a;">
        <strong>Sentyment rynkowy:</strong> {html.escape(summary.market_sentiment)}
      </div>

      {watchlist_section_html}

      <h2 style="font-size:17px;color:#0f172a;border-bottom:2px solid #dc2626;padding-bottom:6px;margin:24px 0 12px 0;">
        Polska (GPW / makro)
      </h2>
      {_render_highlights_html(summary.poland_highlights, accent_color="#dc2626")}

      <h2 style="font-size:17px;color:#0f172a;border-bottom:2px solid #2563eb;padding-bottom:6px;margin:24px 0 12px 0;">
        Świat (USA / Europa / rynki globalne)
      </h2>
      {_render_highlights_html(summary.foreign_highlights, accent_color="#2563eb")}
    </div>

    <div style="background:#f8fafc;border-top:1px solid #e2e8f0;padding:16px 24px;font-size:12px;color:#64748b;line-height:1.5;">
      <strong>Chcesz odświeżyć raport?</strong> Po prostu odpowiedz na tego maila (np. napisz <em>odśwież</em> albo podaj konkretne spółki/tematy, np. <em>Orlen, NVIDIA, Fed</em>), a system automatycznie wyśle świeże podsumowanie.<br>
      {f'<span>Model AI: {html.escape(summary.model_used)}</span> &middot; ' if summary.model_used else ''}<em>Materiał ma charakter wyłącznie informacyjny i nie stanowi porady inwestycyjnej.</em>
    </div>
  </div>
</body>
</html>
"""

    text_parts = [
        f"{subject}",
        "=" * len(subject),
        f"Wygenerowano: {date_str}",
        "",
    ]
    if summary.warning:
        text_parts.append(f"UWAGA: {summary.warning}\n")
    if extra_focus:
        text_parts.append(f"DODATKOWY FOKUS: {extra_focus}\n")

    text_parts.append("TL;DR — NAJWAŻNIEJSZE W SKRÓCIE:")
    for point in summary.tldr:
        text_parts.append(f"- {point}")
    text_parts.append("")
    text_parts.append(f"SENTYMENT RYNKOWY: {summary.market_sentiment}\n")

    if summary.watchlist_highlights:
        text_parts.append("=== OBSERWOWANE SPÓŁKI I TEMATY ===")
        text_parts.append(_render_highlights_text(summary.watchlist_highlights))

    text_parts.append("=== POLSKA (GPW / MAKRO) ===")
    text_parts.append(_render_highlights_text(summary.poland_highlights))

    text_parts.append("=== ŚWIAT (USA / EUROPA) ===")
    text_parts.append(_render_highlights_text(summary.foreign_highlights))

    text_parts.append("---")
    text_parts.append(
        "Chcesz odświeżyć raport? Odpowiedz na tego maila (np. 'odśwież' lub podaj spółki: 'Orlen, NVIDIA')."
    )
    plain_text = "\n".join(text_parts)

    return subject, plain_text, html_body


def send_email(
    email_config: EmailConfig,
    subject: str,
    plain_text: str,
    html_body: str,
    recipients: List[str] | None = None,
    in_reply_to: str | None = None,
) -> None:
    """Send multipart HTML + plain-text email via SMTP."""
    to_list = recipients or email_config.email_to
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = email_config.email_from
    msg["To"] = ", ".join(to_list)
    msg["X-Stock-News-Digest"] = "1"
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to

    msg.attach(MIMEText(plain_text, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))

    if email_config.smtp_port == 465:
        with smtplib.SMTP_SSL(email_config.smtp_host, email_config.smtp_port, timeout=30) as server:
            server.login(email_config.smtp_user, email_config.smtp_password)
            server.sendmail(email_config.email_from, to_list, msg.as_string())
    else:
        with smtplib.SMTP(email_config.smtp_host, email_config.smtp_port, timeout=30) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(email_config.smtp_user, email_config.smtp_password)
            server.sendmail(email_config.email_from, to_list, msg.as_string())

    logger.info("Wysłano e-mail '%s' do: %s", subject, ", ".join(to_list))
