# Mitmachen

## Branches
| Branch | Zweck | Wer schreibt? |
|---|---|---|
| `main` | immer lauffähig, Basis für Releases | nur über Pull Requests |
| `feature/<name>` | neue Funktion | du |
| `fix/<name>` | Fehlerbehebung | du |

Anlegen mit `scripts\create-feature <name>` (für einen Fix: `scripts\create-feature <name> --fix`).

## Ablauf
1. `scripts\update-project`
2. `scripts\create-feature <name>`
3. Mit deiner KI arbeiten. Sie liest `AGENTS.md`. Kleine Schritte, regelmäßig committen.
4. `scripts\run-tests` (bei Schnitt- oder Untertitel-Änderungen: `scripts\run-tests --voll`)
5. Eine Zeile in `CHANGELOG.md` unter „Unveröffentlicht“
6. `scripts\sync` lädt deinen Branch hoch.
7. Auf GitHub einen Pull Request öffnen. Die Vorlage füllt sich automatisch.
8. Eine andere Person prüft. Die automatischen Tests (GitHub Actions) müssen grün sein, dann „Squash and merge“.

## Konflikte
`sync` meldet einen Konflikt, wenn `main` und dein Branch dieselben Zeilen geändert haben. Dann:
```
git fetch origin
git merge origin/main
```
Die betroffenen Dateien öffnen, beide Seiten verstehen und zusammenführen. Dabei hilft deine KI: „Löse den Merge-Konflikt in X, ohne Funktionen von main zu verlieren.“
Danach `git add -A`, `git commit`, `scripts\run-tests` und `scripts\sync`.
**Nie** einfach „meine Version nehmen“, ohne zu prüfen, was die andere Seite wollte.

## Commit-Nachrichten
Kurz, auf Deutsch, was und warum: `Untertitel: Wörter mit < 0,3 s zusammenfassen (flackerte)`.

## Was nicht ins Repo gehört
Videos, Ausgaben, Modelle, `config/*.json`, Streamer-Wissen und Zugangsdaten. Die `.gitignore` deckt das ab. Ein Test prüft auf Schlüssel und feste Pfade.
