"""Unit tests for Stock Exchange News Digest."""

from __future__ import annotations

import json
import os
import sys
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from stock_news.config import load_app_config, load_email_config, load_imap_config
from stock_news.emailer import render_email
from stock_news.fetcher import Article, clean_html, deduplicate_and_rank, find_watchlist_matches
from stock_news.reply_trigger import extract_reply_focus, is_matching_trigger_subject
from stock_news.summarizer import DigestSummary, NewsHighlight, summarize_with_gemini


class TestConfig(unittest.TestCase):
    def test_load_default_config(self) -> None:
        cfg = load_app_config()
        self.assertGreater(len(cfg.feeds_pl), 0)
        self.assertGreater(len(cfg.feeds_foreign), 0)
        self.assertIn("WIG20", cfg.watchlist)
        self.assertEqual(cfg.hours_lookback, 24)

    def test_empty_optional_env_vars_fall_back_to_defaults(self) -> None:
        env = {
            "SMTP_HOST": "",
            "SMTP_PORT": "",
            "SMTP_USER": "user@gmail.com",
            "SMTP_PASSWORD": "secret",
            "EMAIL_FROM": "",
            "EMAIL_TO": "a@gmail.com, b@gmail.com",
            "IMAP_HOST": "",
            "IMAP_PORT": "",
            "IMAP_USER": "",
            "IMAP_PASSWORD": "",
            "ALLOWED_TRIGGER_SENDERS": "",
        }
        with patch.dict(os.environ, env, clear=False):
            email_cfg = load_email_config()
            imap_cfg = load_imap_config()
        self.assertEqual(email_cfg.smtp_host, "smtp.gmail.com")
        self.assertEqual(email_cfg.smtp_port, 587)
        self.assertEqual(email_cfg.email_from, "user@gmail.com")
        self.assertEqual(email_cfg.email_to, ["a@gmail.com", "b@gmail.com"])
        self.assertEqual(imap_cfg.imap_host, "imap.gmail.com")
        self.assertEqual(imap_cfg.imap_port, 993)
        self.assertEqual(imap_cfg.allowed_senders, ["a@gmail.com", "b@gmail.com"])


class TestFetcherHelpers(unittest.TestCase):
    def test_clean_html_strips_tags_and_truncates(self) -> None:
        raw = "<p>WIG20 rośnie o <strong>2,5%</strong> po decyzji NBP.</p>"
        self.assertEqual(clean_html(raw), "WIG20 rośnie o 2,5% po decyzji NBP.")

        long_raw = "<p>" + ("A" * 400) + "</p>"
        cleaned = clean_html(long_raw, max_len=50)
        self.assertLessEqual(len(cleaned), 50)
        self.assertTrue(cleaned.endswith("…"))

    def test_watchlist_matching_case_insensitive(self) -> None:
        matches = find_watchlist_matches(
            "Kurs akcji ORLEN i nvidia w górę na otwarciu sesji",
            ["Orlen", "PKO BP", "NVIDIA"],
        )
        self.assertEqual(matches, ["Orlen", "NVIDIA"])

    def test_deduplicate_and_rank_prioritizes_watchlist_then_recency(self) -> None:
        now = datetime.now(timezone.utc)
        articles = [
            Article(
                title="Zwykły news nowy",
                url="https://example.com/1?utm_source=rss",
                source="Bankier",
                region="pl",
                published=now,
            ),
            Article(
                title="Zwykły news duplikat URL",
                url="https://example.com/1?utm_source=other",
                source="Bankier",
                region="pl",
                published=now - timedelta(minutes=5),
            ),
            Article(
                title="Orlen publikuje wyniki",
                url="https://example.com/2",
                source="Strefa",
                region="pl",
                published=now - timedelta(hours=3),
                matched_watchlist=["Orlen"],
            ),
            Article(
                title="Orlen publikuje wyniki!",
                url="https://other.com/orlen",
                source="Money",
                region="pl",
                published=now - timedelta(hours=2),
                matched_watchlist=["Orlen"],
            ),
        ]
        ranked = deduplicate_and_rank(articles, max_total=10)
        self.assertEqual(len(ranked), 2)
        self.assertEqual(ranked[0].title, "Orlen publikuje wyniki")
        self.assertEqual(ranked[1].title, "Zwykły news nowy")


class TestSummarizer(unittest.TestCase):
    def test_summarize_with_mock_gemini_client(self) -> None:
        fake_json = {
            "tldr": ["WIG20 wzrósł o 1,5%.", "S&P 500 ustanowił nowy rekord."],
            "market_sentiment": "Umiarkowany optymizm na rynkach akcji.",
            "watchlist_highlights": [
                {
                    "title": "Orlen zwiększa dywidendę",
                    "summary": "Spółka zapowiedziała wyższą wypłatę dla akcjonariuszy.",
                    "impact": "Pozytywne dla kursu PKN.",
                    "source": "Bankier.pl",
                    "url": "https://example.com/orlen",
                }
            ],
            "poland_highlights": [
                {
                    "title": "WIG20 na plusie",
                    "summary": "Banki ciągną indeks w górę.",
                    "impact": "Poprawa nastrojów na GPW.",
                    "source": "Bankier.pl",
                    "url": "https://example.com/wig20",
                }
            ],
            "foreign_highlights": [
                {
                    "title": "Fed utrzymuje stopy",
                    "summary": "Rezerwa Federalna bez zmian.",
                    "impact": "Wsparcie dla spółek technologicznych.",
                    "source": "CNBC",
                    "url": "https://example.com/fed",
                }
            ],
        }

        class FakeModels:
            def generate_content(self, model: str, contents: str, **kwargs):
                return SimpleNamespace(text=json.dumps(fake_json))

        fake_client = SimpleNamespace(models=FakeModels())
        pl_arts = [
            Article(title="Orlen zwiększa dywidendę", url="https://example.com/orlen", source="Bankier.pl", region="pl")
        ]
        foreign_arts = [
            Article(title="Fed holds rates", url="https://example.com/fed", source="CNBC", region="foreign")
        ]

        result = summarize_with_gemini(
            pl_articles=pl_arts,
            foreign_articles=foreign_arts,
            watchlist=["Orlen"],
            client=fake_client,
        )
        self.assertTrue(result.used_ai)
        self.assertEqual(len(result.tldr), 2)
        self.assertEqual(result.watchlist_highlights[0].title, "Orlen zwiększa dywidendę")
        self.assertEqual(result.poland_highlights[0].source, "Bankier.pl")
        self.assertEqual(result.foreign_highlights[0].source, "CNBC")

    def test_summarize_fallback_without_api_key(self) -> None:
        pl_arts = [
            Article(title="WIG20 otwiera się wyżej", url="https://example.com/1", source="Bankier.pl", region="pl")
        ]
        result = summarize_with_gemini(
            pl_articles=pl_arts,
            foreign_articles=[],
            watchlist=[],
            api_key="",
        )
        self.assertFalse(result.used_ai)
        self.assertTrue(len(result.poland_highlights) == 1)
        self.assertTrue(bool(result.warning))


class TestEmailRenderer(unittest.TestCase):
    def test_render_email_contains_sections_and_reply_hint(self) -> None:
        summary = DigestSummary(
            tldr=["Punkt 1", "Punkt 2"],
            market_sentiment="Optymistyczny",
            watchlist_highlights=[
                NewsHighlight(title="Orlen <test>", summary="Opis", impact="Pozytywny", source="Bankier", url="https://example.com/o")
            ],
            poland_highlights=[
                NewsHighlight(title="GPW w górę", summary="Opis PL", impact="Wzrosty", source="Bankier", url="https://example.com/pl")
            ],
            foreign_highlights=[
                NewsHighlight(title="S&P 500 rekord", summary="Opis US", impact="Hossa", source="CNBC", url="https://example.com/us")
            ],
        )
        subject, text, html_body = render_email(
            summary=summary,
            subject_prefix="[Giełda] Podsumowanie rynków",
            extra_focus="Orlen, NVIDIA",
            triggered_by_reply=True,
            now=datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc),
        )
        self.assertIn("[Giełda] Podsumowanie rynków", subject)
        self.assertIn("Orlen, NVIDIA", subject)
        self.assertIn("Orlen &lt;test&gt;", html_body)  # HTML properly escaped
        self.assertIn("Wygenerowano na żądanie", html_body)
        self.assertIn("GPW w górę", text)
        self.assertIn("S&P 500 rekord", text)


class TestReplyTrigger(unittest.TestCase):
    def test_extract_reply_focus_strips_quotes_and_generic_commands(self) -> None:
        generic_reply = "Odśwież\n\nW dniu 15.12.2026 o 08:00 użytkownik napisał:\n> Stary raport..."
        self.assertIsNone(extract_reply_focus(generic_reply))

        custom_reply = (
            "Orlen, KGHM, NVIDIA\n\n"
            "On Tue, Dec 15, 2026 at 8:00 AM Stock News wrote:\n"
            "> Przegląd wiadomości giełdowych..."
        )
        self.assertEqual(extract_reply_focus(custom_reply), "Orlen, KGHM, NVIDIA")

        empty_reply = "\n> Quoted text only"
        self.assertIsNone(extract_reply_focus(empty_reply))

    def test_subject_matching(self) -> None:
        prefix = "[Giełda] Podsumowanie rynków"
        self.assertTrue(is_matching_trigger_subject("Re: [Giełda] Podsumowanie rynków (15.12.2026 07:30)", prefix))
        self.assertTrue(is_matching_trigger_subject("Odp: Podsumowanie giełdowe", prefix))
        self.assertTrue(is_matching_trigger_subject("Raport giełdowy", prefix))
        self.assertFalse(is_matching_trigger_subject("Faktura za prąd", prefix))


if __name__ == "__main__":
    unittest.main()
