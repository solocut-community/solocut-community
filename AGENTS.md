# AGENTS.md – Regeln für alle KI-Assistenten (Claude, Codex, Gemini, Copilot, Cursor …)

Diese Datei ist die **eine** Quelle für KI-Regeln. `CLAUDE.md`, `GEMINI.md` und `.github/copilot-instructions.md` verweisen nur hierher.
Lies sie vollständig, bevor du etwas änderst.

## 1. Was das Projekt ist
SoloCut Community: Aus langen Streams/Videos automatisch 9:16-Kurzclips mit Untertiteln machen. Alles läuft lokal und kostenlos.
Mehrere Leute entwickeln gleichzeitig weiter, jede Person mit ihrer eigenen KI.

## 2. Architektur (kurz)
| Bereich | Dateien | Aufgabe |
|---|---|---|
| Kern-Schnitt | `tools/clipper.py` | ffmpeg, Lautheit, Transkription (faster-whisper), 9:16-Render mit ASS-Untertiteln. **Basis für alles.** |
| Reels | `tools/reel.py`, `tools/kamera.py` | Story-Schnitt, virtueller Kameramann (OpenCV), Titelbild, Qualitätsprüfung |
| Fabrik | `tools/fabrik.py` | Ganzer Ablauf: VODs holen → Momente finden (KI) → Gutachter (KI) → rendern → Endprüfung |
| Sprache | `tools/sprache.py`, `ausrichtung.py`, `zeit_pruefung.py`, `zeitwaechter.py`, `kontext_korrektur.py`, `lexikon.py` | mehrstufige Spracherkennung, Wort-Zeitstempel, Versatz-Schutz |
| KI-Anbindung | `tools/ki.py` | **einzige** Stelle, an der eine KI aufgerufen wird (claude/codex/gemini/ollama/aus) |
| Beobachten | `tools/waechter.py`, `tools/live.py`, `tools/stil.py` | Live-Erkennung, Aufnahme, Stil-Analyse (yt-dlp) |
| Oberfläche | `dashboard/server.py` (+ `fabrik.html`, `index.html`, `ut_editor.js`) | lokaler Server, nur 127.0.0.1, Port 8777 (`SOLOCUT_PORT`) |
| Plattformen | `dashboard/platforms.py` | nur offizielle APIs, Zugangsdaten liegen lokal in `dashboard/.verbindungen/` (nie committen) |
| Lernen | `tools/lernen.py`, `dashboard/autopilot.py` | Auswertung, was funktioniert; Autopilot |

## 3. Kritische Bereiche – nur mit Test und Begründung ändern
- `tools/clipper.py` (`transcribe`, `ass_time`, Render-Befehl): Alles hängt daran.
- Zeitstempel und Ausrichtung (`ausrichtung.py`, `zeit_pruefung.py`, `zeitwaechter.py`): Ein Fehler verschiebt alle Untertitel.
- `tools/ki.py`: Die Schnittstelle (`json_antwort`, `text_antwort`, `erreichbar`) bleibt stabil. Neue Anbieter kommen hinzu, ohne alte zu brechen.
- `dashboard/server.py` API-Pfade: Die Oberfläche und der Autopilot nutzen sie.

## 4. Konventionen
- Python 3.12, nur Standardbibliothek plus `requirements.txt`. Neue Pakete nur mit Begründung im PR.
- Deutsch in Code-Kommentaren, Oberfläche und Doku. Kurze, klare Sätze.
- Keine festen Pfade wie `C:\Users\...`. Pfade relativ zu `ROOT` (Projektordner).
- Keine Streamer-Namen, Personen oder privaten Daten im Code. Projektwissen gehört nach `config/` (siehe Beispiele), und das ist in `.gitignore`.
- Keine Geheimnisse (Tokens, Schlüssel, Passwörter) im Repo, auch nicht in Tests oder Beispielen.
- KI-Aufrufe nur über `tools/ki.py`, nie direkt `claude`, `codex` usw. starten.

## 5. Ablauf für jede Änderung
1. `scripts/update-project` – neuesten Stand von `main` holen.
2. `scripts/create-feature <kurzer-name>` – eigener Branch `feature/...` oder `fix/...`. **Nie direkt auf `main` arbeiten.**
3. Klein ändern. Pro PR ein Thema.
4. `scripts/run-tests` muss grün sein. Bei Änderungen am Schnitt zusätzlich `scripts/run-tests --voll`.
5. Änderung in `CHANGELOG.md` unter „Unveröffentlicht“ eintragen (eine Zeile, was und warum).
6. Pull Request mit der Vorlage öffnen. Mindestens eine andere Person prüft, dann wird gemergt.

## 6. Bestehende Funktionen schützen
- Nichts löschen oder umbenennen, was andere Dateien importieren, ohne alle Aufrufer anzupassen (`grep` vor jeder Umbenennung).
- Verhalten nur ändern, wenn ein Test das neue Verhalten zeigt.
- Bei Konflikten: nie fremde Änderungen blind überschreiben. Beide Seiten verstehen, zusammenführen, Tests laufen lassen.
- Unsicher? Im PR fragen statt raten.

## 7. Grenzen
- Nur Videos verarbeiten, die man nutzen darf (eigene Inhalte oder mit Erlaubnis des Creators).
- Plattform-Regeln einhalten, nur offizielle APIs, kein Umgehen von Schutzmaßnahmen.
- Modelle: Lizenz jedes Modells prüfen (siehe `docs/LIZENZEN.md`), manche sind nur nicht-kommerziell.
