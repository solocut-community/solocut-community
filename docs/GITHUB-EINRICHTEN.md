# GitHub einrichten: Klick-Anleitung für Betreuer

Alles ist vorbereitet. Diese Schritte brauchen dein Konto und deine Entscheidung (Konten, Einladungen).
Dauer: etwa 20 Minuten.

## 1. Organisation oder persönliches Repo?
| | Persönliches Repo + Collaborators | Organisation (kostenlos) |
|---|---|---|
| Einrichtung | 1 Minute | 3 Minuten |
| Rechte | alle Eingeladenen haben Schreibrechte | Rollen: Mitglied, Maintainer, Owner; Teams |
| Wenn jemand aussteigt | Zugang entziehen | Zugang entziehen; das Repo gehört nicht einer Person |
| Branch-Schutz bei privaten Repos | nur mit GitHub Pro | nur mit Team-Plan |
| Branch-Schutz bei öffentlichen Repos | kostenlos | kostenlos |

**Empfehlung:** eine kostenlose **Organisation** (z. B. `solocut-community`), das Repo **öffentlich**. So gibt es Branch-Schutz kostenlos, die Gruppen-Seite läuft ohne Token, und das Projekt hängt nicht an einem privaten Konto.
Soll der Code (noch) privat bleiben, gilt: privates Repo ohne Branch-Schutz. Die Regel „nur über PR“ muss die Gruppe dann selbst einhalten.

## 2. Organisation und Repo anlegen
1. github.com → oben rechts Profilbild → „Your organizations“ → „New organization“ → „Free“.
2. Name eintragen, „My personal account“ wählen, die Bedingungen lesen und bestätigen.
3. In der Organisation: „New repository“ → Name `solocut-community` → **Public** → *nichts* ankreuzen (kein README, keine .gitignore, keine Lizenz, das alles ist schon da) → „Create repository“.
4. Den angezeigten Befehl kopieren und im Projektordner ausführen:
   ```
   git remote add origin https://github.com/<org>/solocut-community.git
   git push -u origin main
   ```
   (Git installieren: https://git-scm.com/downloads. Beim ersten Push öffnet sich ein Anmeldefenster.)

## 3. Mitglieder einladen (erst wenn du soweit bist)
Organisation → „People“ → „Invite member“ → GitHub-Name oder E-Mail → Rolle „Member“.
Danach im Repo → „Settings“ → „Collaborators and teams“ → Team „entwickler“ mit **Write** hinzufügen.
Du bleibst Owner. Eine zweite vertrauenswürdige Person als Owner verhindert, dass das Projekt hängt, wenn du nicht erreichbar bist.

## 4. main schützen
Repo → „Settings“ → „Rules“ → „Rulesets“ → „New branch ruleset“:
- Name `main-schutz`, Enforcement **Active**, Target „Include default branch“
- ✔ Restrict deletions · ✔ Block force pushes
- ✔ Require a pull request before merging → Required approvals **1**
- ✔ Require status checks to pass → „Add checks“ → `schnell` (und nach dem ersten Lauf `voll`)
- „Create“

## 5. Kleinigkeiten
- „Settings“ → „General“ → Pull Requests: nur **Allow squash merging** anhaken, dazu ✔ „Automatically delete head branches“.
- „Settings“ → „Pages“ → Source „Deploy from a branch“ → `main` / `/docs` → Save. Die Gruppen-Seite ist dann unter `https://<org>.github.io/solocut-community/gruppe/` erreichbar.
- Lizenz: siehe `docs/LIZENZEN.md` unten.
- Labels `fehler` und `idee` entstehen automatisch mit dem ersten Issue.

## 6. Releases
Wenn `main` einen guten Stand hat:
1. `CHANGELOG.md`: „Unveröffentlicht“ in `## 0.2.0 – <Datum>` umbenennen (per PR).
2. Repo → „Releases“ → „Draft a new release“ → Tag `v0.2.0` neu anlegen, Ziel `main` → „Generate release notes“ → „Publish release“.
Versionsregel: 0.x.0 bei neuen Funktionen, 0.x.y bei Fehlerbehebungen.
