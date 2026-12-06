# Mitmachen bei SoloCut Community – Schritt für Schritt

Diese Anleitung ist für alle, die mit ihrer eigenen KI (Claude Code, Codex, Gemini CLI oder Ollama) an SoloCut mitarbeiten wollen.
Repo: `https://github.com/solocut-community/solocut-community` (wird gerade eingerichtet).

```
  Du + deine KI  ──►  dein Branch auf GitHub  ──►  Pull Request  ──►  main (gemeinsamer Stand)
                        ▲                                              │
                        └──────────── sync / update holt main ◄────────┘
```

## Teil 1 – Einmalig einrichten (ca. 20 Minuten)

### 1. GitHub-Konto und Einladung
1. Kostenloses Konto auf https://github.com anlegen, falls du noch keins hast.
2. Schick dem Projektinhaber deinen **GitHub-Benutzernamen**.
3. Du bekommst eine Einladung per E-Mail oder unter https://github.com/orgs/solocut-community/invitation. Auf **„Join solocut-community“** klicken.

Ohne Einladung geht es auch: Auf der Repo-Seite **„Fork“** klicken und dann mit Pull Requests aus deinem Fork arbeiten.

### 2. Programme installieren
| Programm | Windows | macOS / Linux |
|---|---|---|
| Python 3.12 | https://www.python.org/downloads/ (Haken bei „Add to PATH“) | Paketverwaltung oder python.org |
| Git | https://git-scm.com/downloads | `brew install git` / `apt install git` |
| ffmpeg | `winget install Gyan.FFmpeg` | `brew install ffmpeg` / `apt install ffmpeg` |

### 3. Eine KI wählen (eine reicht)
| KI | Kosten | Einrichtung | Status in SoloCut |
|---|---|---|---|
| Claude Code | Claude-Abo oder API | https://claude.com/claude-code | getestet |
| Codex CLI (OpenAI) | ChatGPT-Abo oder API | `npm install -g @openai/codex` | angebunden, noch ungetestet |
| Gemini CLI (Google) | kostenloses Kontingent | `npm install -g @google/gemini-cli` | angebunden, noch ungetestet |
| Ollama (lokal) | kostenlos, braucht starke Grafikkarte | https://ollama.com, dann `ollama pull qwen2.5:14b` | angebunden, noch ungetestet |

Für Codex und Gemini brauchst du Node.js (https://nodejs.org).

### 4. Projekt holen und starten
```
git clone https://github.com/solocut-community/solocut-community.git
cd solocut-community
scripts\start-dev.bat        (macOS/Linux: ./scripts/start-dev.sh)
```
- Beim ersten Start wird die Python-Umgebung eingerichtet. Das dauert 5–15 Minuten.
- Danach läuft das Dashboard unter http://127.0.0.1:8777.
- In `config\ki.json` bei `"anbieter"` deine KI eintragen: `claude`, `codex`, `gemini`, `ollama` oder `aus`.
- Beim ersten Hochladen öffnet Git ein Browserfenster zur Anmeldung bei GitHub. Das ist einmalig.

## Teil 2 – So arbeitest du jeden Tag mit deiner KI

Öffne deine KI im Projektordner (`claude`, `codex` oder `gemini` im Terminal). Sie liest automatisch die Regeln in `AGENTS.md`, damit alle KIs gleich arbeiten.

**Zu Beginn sagst du:**
> Führe `python scripts/werkzeug.py update` und `python scripts/werkzeug.py gruppe` aus, lies AGENTS.md und sag mir, was sich seit meinem letzten Mal geändert hat und welche Issues offen sind.

**Neue Aufgabe:**
> Lege mit `python scripts/werkzeug.py feature <kurzer-name>` einen Branch an und setze Issue #<Nummer> um. Halte dich an AGENTS.md und schreibe einen Test.

**Am Ende:**
> Führe die Tests aus (`python scripts/werkzeug.py tests`). Wenn sie grün sind: `python scripts/werkzeug.py sync`. Erstelle danach einen Pull Request mit kurzer Beschreibung.

Den Pull Request kannst du auch auf GitHub anlegen: Repo, dann „Compare & pull request“.

### Was die Werkzeuge tun
| Befehl | Wirkung |
|---|---|
| `update` | holt den neuesten gemeinsamen Stand (`main`) |
| `feature NAME` | neuer eigener Branch für eine Aufgabe |
| `tests` | prüft, ob alles noch läuft (`--voll`: mit echtem Testschnitt) |
| `sync` | speichert deinen Stand, übernimmt `main` und lädt deinen Branch hoch, nie direkt auf `main` |
| `gruppe` | zeigt, wer woran arbeitet und was neu ist |
| `beobachten` | alle 15 Minuten automatisch `sync`, Desktop-Meldung bei Neuem |

Alle Befehle starten mit `python scripts/werkzeug.py …`. Unter Windows geht auch ein Doppelklick auf die gleichnamige `.bat`-Datei.

## Teil 3 – Wie die Gruppe zusammenbleibt
- **Gruppen-Seite:** `https://solocut-community.github.io/solocut-community/gruppe/` (sobald GitHub Pages an ist). Sie zeigt Branches, offene Pull Requests, die letzten Änderungen und den Teststatus.
- **Meldungen am Handy:** GitHub-App installieren, im Repo „Watch“ und dann „All Activity“ wählen.
- **WhatsApp** ist für Absprachen da, nicht für Dateien. Details in [ZUSAMMENARBEIT.md](ZUSAMMENARBEIT.md).

### Spielregeln
1. Eine Aufgabe = ein Issue = ein Branch. Schreib „mach ich“ ins Issue, bevor du anfängst.
2. Nie direkt auf `main`. Alles läuft über Pull Requests, eine zweite Person prüft.
3. Tests grün vor jedem Pull Request.
4. Keine Zugangsdaten, keine Streamer-Videos, keine persönlichen Daten ins Repo.
5. Mit dem ersten Beitrag stimmst du der Beitragsvereinbarung in [LIZENZEN.md](LIZENZEN.md) zu (Lizenz AGPLv3).

## Probleme?
| Problem | Lösung |
|---|---|
| `git` oder `python` nicht gefunden | Programm installieren und das Terminal neu öffnen |
| `sync` meldet einen Konflikt | Deine KI bitten: „Löse den Merge-Konflikt mit main, ohne fremde Änderungen zu verwerfen.“ |
| Dashboard startet nicht | `python scripts/werkzeug.py tests` ausführen und die Fehlermeldung der KI zeigen |
| KI findet die Regeln nicht | Sag ihr: „Lies AGENTS.md.“ |
