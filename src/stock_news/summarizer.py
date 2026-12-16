"""AI-powered market news summarization using Google Gemini API."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any, List

import requests

from .fetcher import Article

logger = logging.getLogger(__name__)


@dataclass
class NewsHighlight:
    title: str
    summary: str
    source: str
    url: str
    impact: str = ""


@dataclass
class DigestSummary:
    tldr: List[str] = field(default_factory=list)
    market_sentiment: str = ""
    watchlist_highlights: List[NewsHighlight] = field(default_factory=list)
    poland_highlights: List[NewsHighlight] = field(default_factory=list)
    foreign_highlights: List[NewsHighlight] = field(default_factory=list)
    used_ai: bool = True
    model_used: str = ""
    warning: str = ""


def _format_articles_for_prompt(articles: List[Article], prefix: str) -> str:
    if not articles:
        return "(brak nowych wiadomości w tym przedziale czasu)"
    lines: List[str] = []
    for idx, art in enumerate(articles, start=1):
        pub_str = art.published.strftime("%Y-%m-%d %H:%M UTC") if art.published else "brak daty"
        wl = f" [WATCHLIST: {', '.join(art.matched_watchlist)}]" if art.matched_watchlist else ""
        lines.append(
            f"[{prefix}{idx}] Tytuł: {art.title}{wl}\n"
            f"Źródło: {art.source} | Data: {pub_str}\n"
            f"URL: {art.url}\n"
            f"Opis: {art.summary or '(brak opisu)'}"
        )
    return "\n\n".join(lines)


def build_prompt(
    pl_articles: List[Article],
    foreign_articles: List[Article],
    watchlist: List[str],
    extra_focus: str | None = None,
) -> str:
    """Build a structured Polish prompt for Google Gemini."""
    focus_instruction = ""
    if extra_focus:
        focus_instruction = (
            f"\nDODATKOWE POLECENIE OD UŻYTKOWNIKA (priorytet!):\n"
            f"Użytkownik poprosił o szczególne zwrócenie uwagi na: {extra_focus}\n"
            f"Uwzględnij te tematy w sekcji watchlist_highlights oraz TL;DR, jeśli są o nich wiadomości "
            f"(lub krótko zaznacz brak istotnych nowych informacji w podanych źródłach).\n"
        )

    watchlist_str = ", ".join(watchlist) if watchlist else "(brak zdefiniowanej listy)"

    return f"""Jesteś doświadczonym polskim analitykiem rynków finansowych.
Na podstawie poniższych nagłówków i skrótów wiadomości giełdowych z Polski i ze świata przygotuj zwięzłe, merytoryczne podsumowanie po POLSKU.

Zasady:
1. Wybierz wyłącznie NAJWAŻNIEJSZE wiadomości rynkowe (pomijaj clickbait, reklamy, powtórki tego samego tematu).
2. JĘZYK POLSKI OBOWIĄZKOWY W CAŁYM RAPORCIE: KAŻDY tytuł (`title`), streszczenie (`summary`), komentarz (`impact`), punkt w `tldr` oraz `market_sentiment` — w tym WSZYSTKIE wiadomości ze świata (`foreign_highlights` i `watchlist_highlights`) — MUSZĄ być napisane naturalną polszczyzną. ZAWSZE tłumacz angielskie nagłówki i opisy na język polski, nigdy nie zostawiaj zdań ani tytułów po angielsku.
3. Korzystaj WYŁĄCZNIE z podanych niżej artykułów i kopiuj ich dokładne pola `url` oraz `source` — nigdy nie wymyślaj linków ani faktów.
4. Jeśli kilka artykułów opisuje to samo wydarzenie, połącz je w jeden konkretny punkt z najlepszym linkiem.
5. Zwróć WYŁĄCZNIE poprawny obiekt JSON o dokładnie takiej strukturze:
{{
  "tldr": [
    "3 do 5 krótkich, konkretnych punktów podsumowujących najważniejsze wydarzenia dnia na giełdach"
  ],
  "market_sentiment": "1-2 zdania o ogólnym sentymencie rynkowym (Polska + świat).",
  "watchlist_highlights": [
    {{
      "title": "Krótki tytuł po polsku",
      "summary": "2-3 zdania konkretnego streszczenia",
      "impact": "Krótki komentarz: co to oznacza dla inwestora",
      "source": "Nazwa źródła z danych wejściowych",
      "url": "Dokładny URL z danych wejściowych"
    }}
  ],
  "poland_highlights": [
    {{
      "title": "Krótki tytuł po polsku",
      "summary": "2-3 zdania konkretnego streszczenia",
      "impact": "Krótki komentarz rynkowy",
      "source": "Nazwa źródła",
      "url": "Dokładny URL"
    }}
  ],
  "foreign_highlights": [
    {{
      "title": "Krótki tytuł po polsku",
      "summary": "2-3 zdania konkretnego streszczenia",
      "impact": "Krótki komentarz rynkowy",
      "source": "Nazwa źródła",
      "url": "Dokładny URL"
    }}
  ]
}}

Limity:
- `poland_highlights`: 4 do 7 najważniejszych newsów z Polski (GPW, spółki, makro, NBP).
- `foreign_highlights`: 4 do 7 najważniejszych newsów ze świata (USA, Europa, Fed/EBC, big tech, surowce).
- `watchlist_highlights`: 0 do 5 newsów pasujących do listy obserwowanej ({watchlist_str}) lub dodatkowego polecenia użytkownika. Jeśli brak pasujących newsów, zwróć pustą listę [].
{focus_instruction}
=== WIADOMOŚCI Z POLSKI ===
{_format_articles_for_prompt(pl_articles, "PL")}

=== WIADOMOŚCI ZE ŚWIATA ===
{_format_articles_for_prompt(foreign_articles, "INT")}
"""


def _parse_highlights(items: Any) -> List[NewsHighlight]:
    result: List[NewsHighlight] = []
    if not isinstance(items, list):
        return result
    for item in items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title", "")).strip()
        url = str(item.get("url", "")).strip()
        if not title:
            continue
        result.append(
            NewsHighlight(
                title=title,
                summary=str(item.get("summary", "")).strip(),
                impact=str(item.get("impact", "")).strip(),
                source=str(item.get("source", "")).strip(),
                url=url,
            )
        )
    return result


def _strip_code_fences(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    # Extract outermost JSON object if the model added prose around it (e.g. Gemma)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


def _friendly_error_message(exc: Exception) -> str:
    msg = str(exc)
    if "503" in msg or "UNAVAILABLE" in msg:
        return "Serwery Google AI były chwilowo przeciążone (503) na wszystkich zapasowych modelach — poniżej wybrane najnowsze nagłówki."
    if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
        return "Wyczerpano chwilowy limit zapytań Google AI — poniżej wybrane najnowsze nagłówki."
    return "Podsumowanie AI było chwilowo niedostępne — poniżej wybrane najnowsze nagłówki."


def build_fallback_summary(
    pl_articles: List[Article],
    foreign_articles: List[Article],
    reason: str,
) -> DigestSummary:
    """Create a clean non-AI fallback digest when Gemini is unavailable."""
    watchlist_arts = [a for a in (pl_articles + foreign_articles) if a.matched_watchlist][:5]

    def to_highlights(arts: List[Article], limit: int = 7) -> List[NewsHighlight]:
        return [
            NewsHighlight(
                title=a.title,
                summary=a.summary or "Kliknij link, aby przeczytać pełną wiadomość.",
                source=a.source,
                url=a.url,
            )
            for a in arts[:limit]
        ]

    tldr = [
        f"Zebrano {len(pl_articles)} wiadomości z Polski i {len(foreign_articles)} ze świata.",
        "Podsumowanie wygenerowane w trybie awaryjnym bez AI (wyświetlono najnowsze nagłówki).",
    ]
    return DigestSummary(
        tldr=tldr,
        market_sentiment="Tryb awaryjny — brak analizy sentymentu AI.",
        watchlist_highlights=to_highlights(watchlist_arts, limit=5),
        poland_highlights=to_highlights(pl_articles, limit=7),
        foreign_highlights=to_highlights(foreign_articles, limit=7),
        used_ai=False,
        warning=reason,
    )


def _pick_groq_models(headers: dict) -> List[str]:
    """Fetch currently active chat models from Groq API and rank the best ones first."""
    fallback_defaults = ["openai/gpt-oss-120b", "meta-llama/llama-4-maverick-17b-128e-instruct", "llama-3.3-70b-versatile"]
    try:
        resp = requests.get("https://api.groq.com/openai/v1/models", headers=headers, timeout=15)
        resp.raise_for_status()
        models = [m.get("id", "") for m in resp.json().get("data", []) if m.get("id")]
    except Exception as exc:
        logger.warning("Nie udało się pobrać listy modeli Groq: %s", exc)
        return fallback_defaults

    skip_substrings = ("whisper", "guard", "tts", "playai", "embed", "safeguard", "prompt-guard", "orpheus")
    chat_models = [m for m in models if not any(bad in m.lower() for bad in skip_substrings)]

    def rank(name: str) -> tuple[int, str]:
        low = name.lower()
        if "llama-4" in low or "70b" in low or "120b" in low:
            return (0, low)
        if "qwen" in low or "gpt-oss" in low or "deepseek" in low or "kimi" in low:
            return (1, low)
        if "llama" in low:
            return (2, low)
        return (3, low)

    chat_models.sort(key=rank)
    selected = chat_models[:5] or fallback_defaults
    logger.info("Wybrane modele Groq do sprawdzenia: %s", ", ".join(selected))
    return selected


def _summarize_with_groq(
    pl_articles: List[Article],
    foreign_articles: List[Article],
    watchlist: List[str],
    extra_focus: str | None,
    groq_api_key: str,
) -> tuple[dict, str]:
    """Optional fallback AI summarizer using Groq free-tier API (auto-discovers active models)."""
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {
        "Authorization": f"Bearer {groq_api_key}",
        "Content-Type": "application/json",
    }
    # Compact prompt (max 14 articles/region) so it fits comfortably within Groq Free Tier TPM limits
    compact_prompt = build_prompt(
        pl_articles[:14],
        foreign_articles[:14],
        watchlist,
        extra_focus=extra_focus,
    )
    for groq_model in _pick_groq_models(headers):
        # Try JSON mode first (cleanest JSON), then plain mode if the model rejects response_format
        for use_json_mode in (True, False):
            payload: dict[str, Any] = {
                "model": groq_model,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "Jesteś polskim analitykiem giełdowym. Zwróć WYŁĄCZNIE poprawny, zwarty obiekt JSON "
                            "w języku polskim. Unikaj cudzysłowów wewnątrz tekstów (używaj pojedynczych apostrofów)."
                        ),
                    },
                    {"role": "user", "content": compact_prompt},
                ],
                "temperature": 0.2,
                "max_tokens": 4096,
            }
            if use_json_mode:
                payload["response_format"] = {"type": "json_object"}
            try:
                resp = requests.post(url, headers=headers, json=payload, timeout=45)
                if not resp.ok:
                    logger.warning(
                        "Zapasowy model Groq %s (json_mode=%s) niedostępny (%d): %s",
                        groq_model,
                        use_json_mode,
                        resp.status_code,
                        resp.text[:200],
                    )
                    # Don't retry same model on 413/429
                    if resp.status_code in (413, 429):
                        break
                    continue
                data = resp.json()
                content = data["choices"][0]["message"].get("content") or ""
                if not content.strip():
                    continue
                parsed = json.loads(_strip_code_fences(content))
                logger.info("Podsumowanie wygenerowane przez zapasowy model Groq: %s", groq_model)
                return parsed, f"Groq ({groq_model})"
            except Exception as exc:
                logger.warning("Zapasowy model Groq %s (json_mode=%s) błąd: %s", groq_model, use_json_mode, exc)
    raise RuntimeError("Groq fallback unavailable")


def summarize_with_gemini(
    pl_articles: List[Article],
    foreign_articles: List[Article],
    watchlist: List[str],
    model: str = "gemini-4-hydrogen",
    api_key: str | None = None,
    extra_focus: str | None = None,
    client: Any = None,
) -> DigestSummary:
    """Summarize Polish and foreign market news using Google Gemini API."""
    if not pl_articles and not foreign_articles:
        return DigestSummary(
            tldr=["Brak nowych wiadomości giełdowych w zadanym przedziale czasu."],
            market_sentiment="Brak danych do oceny sentymentu.",
            used_ai=False,
            warning="Nie pobrano żadnych artykułów z kanałów RSS.",
        )

    resolved_key = api_key or os.getenv("GEMINI_API_KEY", "").strip()
    if client is None and not resolved_key:
        logger.warning("Brak GEMINI_API_KEY — przełączanie na tryb awaryjny bez AI.")
        return build_fallback_summary(
            pl_articles,
            foreign_articles,
            reason="Nie ustawiono klucza GEMINI_API_KEY.",
        )

    prompt = build_prompt(pl_articles, foreign_articles, watchlist, extra_focus=extra_focus)

    try:
        if client is None:
            from google import genai
            from google.genai import types

            client = genai.Client(
                api_key=resolved_key,
                http_options=types.HttpOptions(
                    timeout=25_000,
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            )
            json_config = types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.2,
            )

            candidate_models = [model]
            for fallback_model in (
                "gemini-4-hydrogen",
                "gemini-3.8-flash",
                "gemini-3.5-flash",
                "gemini-3.5-flash-lite",
            ):
                if fallback_model not in candidate_models:
                    candidate_models.append(fallback_model)

            raw_text = ""
            used_model = model
            last_exc: Exception | None = None
            for candidate in candidate_models:
                try:
                    response = client.models.generate_content(
                        model=candidate,
                        contents=prompt,
                        config=json_config,
                    )
                    raw_text = _strip_code_fences(getattr(response, "text", "") or "")
                    used_model = candidate
                    logger.info("Podsumowanie wygenerowane przez model AI: %s", used_model)
                    break
                except Exception as call_exc:
                    last_exc = call_exc
                    logger.warning("Model %s niedostępny (%s), sprawdzam kolejny...", candidate, call_exc)
                    continue

            data = None
            if raw_text:
                data = json.loads(raw_text)
            else:
                groq_key = os.getenv("GROQ_API_KEY", "").strip()
                if groq_key:
                    logger.info("Wszystkie modele Gemini przeciążone — przełączam na zapasowe Groq AI...")
                    data, used_model = _summarize_with_groq(
                        pl_articles,
                        foreign_articles,
                        watchlist,
                        extra_focus,
                        groq_key,
                    )
                elif last_exc is not None:
                    raise last_exc
        else:
            used_model = model
            response = client.models.generate_content(
                model=model,
                contents=prompt,
            )
            raw_text = _strip_code_fences(getattr(response, "text", "") or "")
            data = json.loads(raw_text)

        if data is None:
            raise RuntimeError("Brak danych z modelu AI.")

        tldr = [str(item).strip() for item in data.get("tldr", []) if str(item).strip()]
        return DigestSummary(
            tldr=tldr,
            market_sentiment=str(data.get("market_sentiment", "")).strip(),
            watchlist_highlights=_parse_highlights(data.get("watchlist_highlights")),
            poland_highlights=_parse_highlights(data.get("poland_highlights")),
            foreign_highlights=_parse_highlights(data.get("foreign_highlights")),
            used_ai=True,
            model_used=used_model,
        )
    except Exception as exc:
        logger.exception("Błąd podczas generowania podsumowania przez Gemini: %s", exc)
        return build_fallback_summary(
            pl_articles,
            foreign_articles,
            reason=_friendly_error_message(exc),
        )
