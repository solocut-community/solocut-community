# Änderungen

## Unveröffentlicht
- Untertitel und drawtext nutzen die mitgelieferte Schrift Anton (SIL OFL, `assets/fonts/`) statt Impact/Arial aus `C:/Windows/Fonts`, damit das Rendern auch unter macOS/Linux gleich aussieht.

## 0.1.0 – 05.12.2026 (erste Community-Fassung)
- Fork der privaten SoloCut-Version, bereinigt (keine Zugangsdaten, keine Streamer-Daten, keine festen Pfade).
- KI-Anbindung zentral in `tools/ki.py`: claude, codex, gemini, ollama oder aus.
- Streamer-Wissen und Lexikon pro Projekt in `config/` statt im Code.
- Dashboard-Port 8777 (änderbar mit `SOLOCUT_PORT`).
- Werkzeug für die Gruppe: start, update, feature, tests, gruppe, sync, beobachten.
- Tests: Module, KI-Schnittstelle, Projektregeln, voller Schnitt-Test.
- Gruppen-Seite `docs/gruppe/` zeigt, wer woran arbeitet.
