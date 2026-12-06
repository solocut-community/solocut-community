# Lizenz: Vergleich und Empfehlung

**Gewählt am 06.12.2026: AGPLv3** (kostenlos, Datei LICENSE im Repo).

> Das ist keine Rechtsberatung. Vor einer kommerziellen Nutzung im Zweifel fachlich prüfen lassen.

## Die vier Kandidaten
| | MIT | Apache 2.0 | GPLv3 | AGPLv3 |
|---|---|---|---|---|
| Andere dürfen es kommerziell nutzen | ja | ja | ja | ja |
| Andere dürfen geschlossene Kopien verkaufen | **ja** | **ja** | nein (bei Weitergabe muss der Code offen sein) | nein |
| Gilt auch, wenn es nur als Online-Dienst läuft | nein | nein | nein | **ja** |
| Patentschutz für Beitragende | nein | ja | ja | ja |
| Aufwand | minimal | gering (NOTICE-Datei) | mittel | mittel |
| Wirkung | maximale Verbreitung | wie MIT, rechtlich sauberer | Verbesserungen bleiben offen | wie GPL, auch für SaaS |

## Was für SoloCut zählt
1. Es gibt eine **kommerzielle Version** (Sulu-Cut). Mit MIT/Apache könnte jemand die Community-Version nehmen und als geschlossenen Clip-Dienst verkaufen, also direkt gegen das Projekt.
2. Ein Clip-Werkzeug wird meist als **Dienst** angeboten (Kunde schickt Stream, bekommt Clips). Nur die AGPL deckt diesen Fall ab.
3. Damit Verbesserungen der Gruppe auch in die kommerzielle Version dürfen, brauchen alle Beitragenden eine kurze **Beitragsvereinbarung** (CLA): Sie geben dem Projektinhaber das Recht, ihre Beiträge auch unter anderer Lizenz zu nutzen. Ohne CLA gilt für fremden Code nur die AGPL.

## Empfehlung
**AGPLv3 + kurze Beitragsvereinbarung**, wenn die kommerzielle Version geschützt bleiben soll (empfohlen).
Alternative: **Apache 2.0**, wenn maximale Verbreitung wichtiger ist als Schutz vor Konkurrenz. Dann sollte die kommerzielle Version aber Funktionen haben, die hier nicht enthalten sind.

Beispiel für eine Beitragsvereinbarung (in den PR-Text, Häkchen genügt):
> Ich habe das Recht an diesem Beitrag und erlaube dem Projektinhaber, ihn unter der Projektlizenz und unter anderen Lizenzen (auch kommerziell) zu verwenden.

## Lizenzen der Abhängigkeiten und Modelle (wichtig!)
| Teil | Lizenz | Folge |
|---|---|---|
| faster-whisper, CTranslate2 | MIT | unkritisch |
| Whisper-Modelle (OpenAI) | MIT | unkritisch |
| yt-dlp | Unlicense | unkritisch; Plattform-Regeln beachten |
| OpenCV, numpy, Pillow | Apache/BSD/HPND | unkritisch |
| ffmpeg | LGPL/GPL (je nach Build) | als separates Programm aufgerufen, nicht eingebaut |
| Schrift **Anton** (`assets/fonts/Anton-Regular.ttf`, Quelle: github.com/google/fonts, `ofl/anton`) | SIL Open Font License 1.1 | mitgeliefert und kommerziell nutzbar; `OFL.txt` muss beiliegen; Schrift nicht allein verkaufen; kein reservierter Schriftname |
| torch/torchaudio | BSD | unkritisch |
| **MMS_FA-Gewichte** (Wort-Ausrichtung) | **CC-BY-NC 4.0** | **nicht kommerziell!** Für kommerzielle Nutzung abschalten oder ersetzen |
| Parakeet/Canary (NVIDIA) | CC-BY-4.0 | Namensnennung |
| Qwen-ASR | je nach Modell Apache 2.0 | vor Nutzung prüfen |

## Umsetzen (Klicks)
GitHub → Repo → „Add file“ → „Create new file“ → Name `LICENSE` → rechts „Choose a license template“ → **GNU Affero General Public License v3.0** → „Review and submit“ → „Commit changes“.
