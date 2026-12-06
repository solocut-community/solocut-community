# SoloCut Community

Aus langen Streams und Videos werden automatisch 9:16-Kurzclips mit Wort-Untertiteln. Alles läuft lokal und kostenlos.
Für die Auswahl der Momente nutzt SoloCut **deine eigene KI**: Claude Code, Codex, Gemini CLI oder lokal Ollama.

> Nur Material verarbeiten, das du nutzen darfst (eigene Inhalte oder mit Erlaubnis des Creators).

## In 5 Minuten starten (Windows)
1. Installieren: [Python 3.12](https://www.python.org/downloads/) (Haken bei „Add to PATH“), [Git](https://git-scm.com/downloads), ffmpeg (`winget install Gyan.FFmpeg`).
2. Repo holen: `git clone <REPO-URL>` und dann `cd solocut-community`.
3. Doppelklick auf `scripts\start-dev.bat`. Beim ersten Mal wird `.venv` eingerichtet (einige Minuten), danach öffnet sich das Dashboard unter http://127.0.0.1:8777.
4. KI wählen: In `config\ki.json` bei `"anbieter"` einen Wert eintragen: `claude`, `codex`, `gemini`, `ollama` oder `aus`.

Unter Linux und macOS gibt es dieselben Skripte als `.sh`.

## Ohne Dashboard: ein Clip aus einem Video
```
python tools/clipper.py analyse mein_video.mp4 --top 5 --laenge 30
python tools/clipper.py schneide mein_video.mp4 --von 120 --bis 150 --hook "Das hat keiner erwartet"
```
Das Ergebnis landet in `output/<videoname>/` (1080×1920, mit Untertiteln).

## Gemeinsam entwickeln: jede Person mit eigener KI
| Schritt | Befehl (Windows / Linux / macOS) |
|---|---|
| Neuesten Stand holen | `scripts\update-project.bat` / `scripts/update-project.sh` |
| Neue Aufgabe beginnen | `scripts\create-feature.bat untertitel-farben` |
| Tests | `scripts\run-tests.bat` (vor dem PR zusätzlich `--voll`) |
| Eigenen Stand teilen | `scripts\sync.bat` lädt deinen Branch hoch und übernimmt `main` |
| Sehen, was die anderen tun | `scripts\gruppe.bat` oder die Gruppen-Seite `docs/gruppe/index.html` |
| Automatisch auf dem Laufenden bleiben | `scripts\beobachten.bat`: alle 15 Min. Sync, mit Desktop-Meldung bei Neuem |

Deine KI liest automatisch die Regeln in **[AGENTS.md](AGENTS.md)**: `CLAUDE.md`, `GEMINI.md` und die Copilot-Datei verweisen dorthin.
So arbeiten alle KIs nach denselben Regeln. Wie das Zusammenspiel funktioniert, steht in [docs/ZUSAMMENARBEIT.md](docs/ZUSAMMENARBEIT.md).

## Dokumentation
- **[docs/MITMACHEN.md](docs/MITMACHEN.md): Schritt-für-Schritt-Anleitung für neue Mitglieder (Einladung, Installation, Arbeiten mit der eigenen KI)**
- [CONTRIBUTING.md](CONTRIBUTING.md): Branches, Pull Requests, Tests, Konflikte
- [docs/INVENTAR.md](docs/INVENTAR.md): was funktioniert sofort (A), mit Einrichtung (B) und was fehlt (C)
- [docs/ZUSAMMENARBEIT.md](docs/ZUSAMMENARBEIT.md): Sync, Benachrichtigungen, WhatsApp-Gruppe
- [docs/GITHUB-EINRICHTEN.md](docs/GITHUB-EINRICHTEN.md): Repo, Rechte, Branch-Schutz, Releases (Klick-Anleitung)
- [docs/LIZENZEN.md](docs/LIZENZEN.md): Lizenzvergleich und Modell-Lizenzen
- [docs/HERKUNFT.md](docs/HERKUNFT.md): woher der Code stammt und was entfernt wurde

## Lizenz
GNU Affero General Public License v3.0 (AGPLv3), siehe [LICENSE](LICENSE). Beiträge nur mit der kurzen Beitragsvereinbarung aus [docs/LIZENZEN.md](docs/LIZENZEN.md). Modell-Lizenzen beachten (MMS_FA nur nicht kommerziell).
