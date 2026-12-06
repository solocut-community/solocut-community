# Zusammenarbeit: jede Person mit eigener KI, alle auf demselben Stand

## Das Prinzip in einem Bild
```
  Person A + Claude ─┐                      ┌─ Gruppen-Seite (wer macht was)
  Person B + Codex  ─┼─► GitHub (main +  ───┼─ Desktop-Meldung (beobachten)
  Person C + Gemini ─┘   feature-Branches)  └─ WhatsApp/Discord/Telegram (optional, automatisch)
```
- **GitHub ist die eine Wahrheit.** Niemand schickt Dateien per Chat herum.
- Jede Person arbeitet in ihrem **eigenen Branch**. Konflikte entstehen erst beim Zusammenführen und werden dann bewusst gelöst.
- Jede KI liest **dieselben Regeln** (`AGENTS.md`). Deshalb passen die Ergebnisse zusammen, egal welche KI sie geschrieben hat.
- **Der Fortschritt wird automatisch geteilt:** `sync` lädt deinen Stand hoch, `beobachten` macht das alle 15 Minuten und meldet, wenn auf `main` etwas Neues ist.

## Werkzeuge
| Werkzeug | Was es tut |
|---|---|
| `scripts\sync` | speichert ungesicherte Änderungen als Zwischenstand-Commit, übernimmt den neuesten `main`, lädt deinen Branch hoch. Pusht nie auf `main`. |
| `scripts\gruppe` | zeigt im Terminal: neu auf `main` seit deinem letzten Sync, alle Branches mit Autor, Zeit und letzter Änderung, offene PRs |
| `scripts\beobachten` | läuft im Hintergrund: alle 15 Min. `sync` plus Desktop-Meldung bei neuen `main`-Ständen |
| **Gruppen-Seite** `docs/gruppe/index.html` | dieselbe Übersicht im Browser, für alle per GitHub Pages: Branches, offene PRs, letzte Änderungen auf `main`, Test-Status. Aktualisiert sich alle 5 Minuten. |

### Damit deine KI auf dem neuesten Stand startet
Zu Beginn jeder Sitzung sagst du deiner KI:
> „Führe `python scripts/werkzeug.py update` und `python scripts/werkzeug.py gruppe` aus, lies AGENTS.md und sag mir, was sich seit gestern geändert hat.“

Am Ende:
> „Führe die Tests aus, dann `python scripts/werkzeug.py sync`.“

## Benachrichtigungen
| Weg | Einrichtung | Kosten |
|---|---|---|
| GitHub-App am Handy | App installieren, Repo „Watch“ → „All Activity“ | kostenlos |
| E-Mail | Repo → „Watch“ → „Custom“ → Pull requests, Releases | kostenlos |
| Desktop | `scripts\beobachten` laufen lassen | kostenlos |
| Discord oder Telegram-Gruppe | Discord: Kanal → Integrationen → Webhook-URL → im Repo „Settings“ → „Webhooks“ (URL + `/github` anhängen). Telegram: Bot „GitHub“ in die Gruppe holen | kostenlos |

## WhatsApp-Gruppe
WhatsApp bietet **keine offizielle kostenlose Schnittstelle** für automatische Nachrichten in Gruppen. Bots über inoffizielle Wege verstoßen gegen die WhatsApp-Regeln und riskieren eine Sperre der Nummer. Deshalb:
- **WhatsApp für Absprachen** unter Menschen („Wer übernimmt das Untertitel-Issue?“).
- **Automatische Meldungen** über GitHub-App, Discord oder Telegram (siehe oben).
- WhatsApp-Community mit Ankündigungskanal: Gruppe „SoloCut“ → Gruppeninfo → „Ankündigungen“. Dort postet eine Person pro Release den Link zu „Releases“ und zur Gruppen-Seite.

### Gruppenregeln (vorschlagen und anpinnen)
1. Eine Aufgabe = ein Issue = ein Branch. Wer etwas anfängt, schreibt es ins Issue („mach ich“).
2. Keine Dateien über WhatsApp, alles über GitHub.
3. Abends `sync`, morgens `update`.
4. PRs innerhalb von 48 Stunden prüfen. Wer prüft, schreibt im Chat 👀.
5. Keine Zugangsdaten und keine Videos von Streamern in Chat oder Repo.

## Was passiert bei Konflikten?
Siehe `CONTRIBUTING.md`. Kurz: `sync` bricht ab und meldet den Konflikt. Dann zusammenführen, nie einfach überschreiben.
