# Herkunft

SoloCut Community ist ein bereinigter Fork der privaten SoloCut-Version (Stand 05.12.2026).
Die private und die kommerzielle Version bleiben getrennt und werden von hier aus nicht verändert.

## Übernommen
26 Module aus `tools/` und das Dashboard (`server.py`, `index.html`, `fabrik.html`, `ut_editor.js`, `platforms.py`, `autopilot.py`, Icon).

## Geändert
- Alle KI-Aufrufe laufen über `tools/ki.py`. Vorher war fest der Pfad zu Claude Code eingetragen.
- Streamer-spezifische Regeln, Namen und das Lexikon wurden aus dem Code entfernt. Sie kommen jetzt aus `config/streamer/<name>.md` und `config/lexikon.json`.
- Der Dashboard-Port ist 8777 und lässt sich mit `SOLOCUT_PORT` ändern.
- Kein Standard-Streamer mehr in `twitch_api.py` und `einzel_render.py`.

## Bewusst NICHT übernommen
- Zugangsdaten (`dashboard/.verbindungen/`), Logs, Statusdateien, Videos, Ausgaben und Modelle.
- Studien-, Prüfstands- und Kundenskripte (siehe INVENTAR.md, Abschnitt C).

Das Bereinigungsskript liegt außerhalb des Repos (`solocut_fork_erstellen.py`) und kann den Fork bei Bedarf neu erzeugen.
