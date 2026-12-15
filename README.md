# Stock Exchange News Digest

Automatyczny program w Pythonie, który cyklicznie pobiera wiadomości giełdowe z Polski (GPW, WIG20, makro) oraz ze świata (USA, Europa, rynki globalne), wybiera i podsumowuje najważniejsze informacje po polsku przy pomocy **Google Gemini API**, a następnie wysyła estetyczny raport na e-mail.

Działa w chmurze na **GitHub Actions** (bez potrzeby włączonego komputera), pozwala na **ręczne uruchomienie** oraz **wyzwolenie świeżego raportu przez odpowiedź na e-mail**.

---

## Możliwości

- **Polskie i zagraniczne źródła RSS** (Bankier, Strefa Inwestorów, Money.pl, Investing.com PL/EN, CNBC, Yahoo Finance, MarketWatch) — łatwo edytowalne w `config.yaml`.
- **Podsumowanie AI przez Google Gemini** — selekcja najważniejszych wiadomości, tłumaczenie zagranicznych newsów na polski, sekcja *TL;DR*, sentyment rynkowy i komentarz *Wpływ*.
- **Własna lista obserwowanych spółek i tematów (`watchlist`)** — wiadomości o wskazanych spółkach/indeksach są priorytetyzowane i wyróżniane.
- **Praca bez włączonego komputera (GitHub Actions)** — domyślnie pn.–pt. przed otwarciem GPW (7:30/8:30) i po zamknięciu GPW (17:30/18:30).
- **Ręczne uruchomienie** — przycisk *Run workflow* w GitHub Actions (także z telefonu w aplikacji GitHub) z możliwością podania własnego zakresu godzin lub spółek.
- **Wyzwalanie odpowiedzią na e-mail** — odpowiedz na dowolny mail z podsumowaniem:
  - napisz np. `odśwież` (albo wyślij pustą odpowiedź), aby dostać pełny świeży raport,
  - albo napisz konkretne spółki/tematy, np. `Orlen, NVIDIA, Fed`, aby dostać świeży raport ze szczególnym naciskiem na te tematy!

---

## Jak to uruchomić w chmurze (GitHub Actions) — krok po kroku

### 1. Wygeneruj klucz Google Gemini API
1. Wejdź na [Google AI Studio](https://aistudio.google.com/apikey).
2. Kliknij **Create API key** i skopiuj klucz.

### 2. Przygotuj konto e-mail (najprościej Gmail)
1. Włącz weryfikację dwuetapową (2FA) na koncie Google.
2. Wejdź w [Hasła do aplikacji Google](https://myaccount.google.com/apppasswords) i utwórz nowe hasło aplikacji (np. o nazwie `Stock News`).
3. Jeśli chcesz korzystać z wyzwalania odpowiedzią na maila, upewnij się w ustawieniach Gmaila (*Ustawienia → Przekazywanie i POP/IMAP*), że **IMAP jest włączony**.

### 3. Wrzuć repozytorium na GitHub i dodaj sekrety
1. Utwórz nowe repozytorium na GitHubie (może być **Private**).
2. Wypchnij ten kod do repozytorium.
3. W repozytorium wejdź w **Settings → Secrets and variables → Actions → New repository secret** i dodaj poniższe sekrety:

| Nazwa sekretu | Wymagany | Przykładowa wartość |
|---|---|---|
| `GEMINI_API_KEY` | Tak | `AIzaSy...` |
| `SMTP_HOST` | Opcjonalny (domyślnie `smtp.gmail.com`) | `smtp.gmail.com` |
| `SMTP_PORT` | Opcjonalny (domyślnie `587`) | `587` |
| `SMTP_USER` | Tak | `twoj.email@gmail.com` |
| `SMTP_PASSWORD` | Tak | `16-znakowe hasło aplikacji` |
| `EMAIL_FROM` | Opcjonalny (domyślnie `SMTP_USER`) | `twoj.email@gmail.com` |
| `EMAIL_TO` | Tak | `twoj.email@gmail.com` (można kilka po przecinku) |
| `IMAP_HOST` | Opcjonalny (domyślnie `imap.gmail.com`) | `imap.gmail.com` |
| `IMAP_PORT` | Opcjonalny (domyślnie `993`) | `993` |
| `ALLOWED_TRIGGER_SENDERS` | Opcjonalny (domyślnie `EMAIL_TO`) | `twoj.email@gmail.com` |
| `GEMINI_MODEL` | Opcjonalny (domyślnie z `config.yaml`) | `gemini-4-neon` |

### 4. Przetestuj ręczne uruchomienie
1. Wejdź w zakładkę **Actions** w swoim repozytorium na GitHubie.
2. Wybierz workflow **Stock News Digest** → kliknij **Run workflow**.
3. Po ok. 30 sekundach powinieneś dostać pierwszy e-mail z podsumowaniem!

---

## Jak działa wyzwalanie odpowiedzią na e-mail?

Workflow `.github/workflows/check-email-replies.yml` uruchamia się automatycznie co **5 minut** (w godz. 07:00–23:59 czasu polskiego) i sprawdza skrzynkę odbiorczą przez IMAP:
- szuka ostatnich wiadomości od adresów z `ALLOWED_TRIGGER_SENDERS` (domyślnie `EMAIL_TO`),
- sprawdza, czy wiadomość jest odpowiedzią na podsumowanie (np. temat `Re: [Giełda] Podsumowanie rynków...`) lub nowym mailem z frazą `raport giełdowy` / `[Giełda]`,
- nie oznacza innych, niezwiązanych maili jako przeczytanych (używa `BODY.PEEK[]`),
- pilnuje po nagłówku `X-Stock-News-Digest` / `In-Reply-To`, aby na każdą prośbę odpowiedzieć dokładnie raz (działa też przy odpisywaniu samemu sobie w Gmailu).

> **Wskazówka:** Na prywatnym repozytorium na darmowym planie GitHub (2000 min/mies.) harmonogram `*/5 6-22 * * *` może zbliżyć się do miesięcznego limitu minut. Jeśli zauważysz zbliżanie się do limitu w *Settings → Billing*, możesz zmienić `*/5` na `*/10` lub `*/15`.

---

## Uruchamianie lokalne (opcjonalne)

```bash
pip install -r requirements.txt
copy .env.example .env   # uzupełnij zmienne w .env
```

Podgląd bez wysyłki maila (`--dry-run` + zapis podglądu HTML):
```powershell
$env:PYTHONPATH = "src"
python -m stock_news.main run --dry-run --output-html output/preview.html
```

Pełne uruchomienie z wysyłką maila:
```powershell
$env:PYTHONPATH = "src"
python -m stock_news.main run
```

Uruchomienie z naciskiem na konkretne spółki:
```powershell
$env:PYTHONPATH = "src"
python -m stock_news.main run --focus "Orlen, KGHM, NVIDIA"
```

Sprawdzenie odpowiedzi w skrzynce IMAP:
```powershell
$env:PYTHONPATH = "src"
python -m stock_news.main check-replies
```

---

## Dostosowywanie konfiguracji

Wszystkie źródła RSS, lista spółek (`watchlist`), okno czasowe (`hours_lookback`) oraz model Gemini znajdują się w pliku `config.yaml`. Po zmianie i wysłaniu commita na GitHub nowa konfiguracja zadziała automatycznie przy kolejnym uruchomieniu.
