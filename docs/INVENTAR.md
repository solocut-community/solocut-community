# Inventar: was funktioniert (Stand 05.12.2026, geprüft unter Windows 10 mit Python 3.12)

**A = sofort nutzbar und getestet · B = funktioniert nach Einrichtung (Modell, KI, Konto) · C = nicht enthalten oder noch Baustelle**

## A: sofort nutzbar
| Teil | Geprüft durch |
|---|---|
| `tools/clipper.py` analyse + schneide (Lautheit, Whisper „small“, 9:16, ASS-Untertitel) | Test `test_schnitt_voll` (Testvideo → Kandidaten → 1080×1920-Clip) und Probelauf mit gesprochenem Testvideo |
| Dashboard `dashboard/server.py` + `index.html` | gestartet, Seite lädt ohne JS-Fehler, `/api/state` antwortet |
| `tools/ki.py` (Anbieterwahl, Fehler bei „aus“, JSON aus Antworttext) | `test_grundlagen.KiSchnittstelle` |
| Alle 26 Module importierbar | `test_grundlagen.Module` + Import-Probelauf |
| Werkzeug `scripts/werkzeug.py` (start, tests) | lokal ausgeführt; `update`, `feature`, `sync`, `gruppe` brauchen Git + GitHub-Repo, siehe unten |

## B: funktioniert nach Einrichtung
| Teil | Was es braucht |
|---|---|
| Clip-Fabrik `tools/fabrik.py` (Momente finden, Gutachter, Endprüfung) | eine KI in `config/ki.json`. **Getestet ist nur Claude Code** (stammt aus der Originalversion). Codex/Gemini/Ollama sind angebunden, aber ungetestet. Bilder lesen (Gutachter mit Standbildern) können nur KIs mit Datei-Lesezugriff. |
| `reel.py`, `kamera.py` (Story-Schnitt, virtueller Kameramann) | wie Fabrik: KI für die Planung |
| Genaue Spracherkennung `sprache.py`, `whisper_gpu.py`, `asr_onnx.py`, `qwen_asr_client.py`, `qwen_dienst.py` | große Modelle (large-v3 / deutsches Turbo-Modell, Parakeet/Canary, Qwen-ASR), teils NVIDIA-GPU |
| Wort-Ausrichtung `ausrichtung.py` (MMS_FA über torchaudio) | torch + torchaudio; **Modellgewichte CC-BY-NC**, siehe LIZENZEN.md |
| Trends im Dashboard | Claude Code mit Websuche. Andere KIs liefern hier nichts Brauchbares (keine Websuche). |
| Live-Wächter `waechter.py`, `live.py`, `twitch_api.py`, Stil-Analyse `stil.py` | yt-dlp, Internet, Kanalname des Streamers |
| Posten `dashboard/platforms.py` | eigene offizielle API-Zugänge (YouTube, Instagram); liegen lokal in `dashboard/.verbindungen/` |
| Streamer-Wissen / Lexikon | eigene Dateien nach den Beispielen in `config/` |

## C: nicht enthalten / Baustelle
| Teil | Grund |
|---|---|
| ~40 Prüfstand-, Studien- und Einzelkunden-Skripte der Originalversion (`aga_*`, `pruefstand*`, `ref_*`, `studie*`, `asr_*_test`, `zeit_reparatur*` …) | kundenspezifisch oder reine Messwerkzeuge; bei Bedarf einzeln bereinigt übernehmen |
| `dashboard/morgen_check.py` | an die private Installation gebunden |
| `fabrik.html` direkt über `/fabrik.html` | liefert 404; das Dashboard nutzt eigene Routen. Prüfen, ob die Seite noch gebraucht wird (gutes erstes Issue) |
| Tests für Fabrik mit echter KI | kosten KI-Kontingent; bisher nur manuell |
| macOS/Linux | Skripte vorhanden, aber nur unter Windows getestet |
| `asr_wer_fleurs.py` | Mess-Skript, braucht eigene Referenztexte |
| Schriften | **Teilweise gelöst (06.12.2026):** Untertitel (`Cap`, `Cue` in `reel.py`) und drawtext in `fabrik.py`/`stil.py` nutzen die mitgelieferte **Anton** (SIL OFL, `assets/fonts/`, über `tools/schrift.py`). Offen: Stile `Hook`/`Name` in `reel.py` und `clipper.py` nutzen noch **Arial Black** (Windows-Systemschrift); unter macOS/Linux greift dort eine Ersatzschrift |

## Gute erste Aufgaben für die Gruppe
1. Fabrik mit Codex, Gemini und Ollama ausprobieren und `ki.py` verbessern.
2. `fabrik.html`-Route klären.
3. Test für `ass_time` und die Untertitel-Gruppierung schreiben.
4. Skripte unter macOS/Linux testen.
5. ~~Freie Untertitel-Schrift (z. B. Anton, OFL) mitliefern und Impact/Arial-Pfade ersetzen.~~ **Erledigt 06.12.2026** (Branch `schrift-anton`). Folgeaufgabe: `Arial Black` in den Stilen `Hook`/`Name` (`reel.py`) und in `clipper.py` durch eine freie Schrift ersetzen.
