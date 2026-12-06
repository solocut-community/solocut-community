# -*- coding: utf-8 -*-
"""Clip-Fabrik: EIN Streamer, ~50 Clips pro Tag, tokensparend.

Ablauf pro neuem Stream/VOD (oder lokaler Aufnahme):
  1. nur TON laden (klein) -> Lautheit pro Sekunde -> die lautesten/hype-reichsten Fenster
  2. nur diese Fenster transkribieren (lokal, faster-whisper)
  3. EIN Claude-Aufruf: die 10 besten Momente + je 5 echte Varianten (Hook, Ablauf, Länge) + Hook-Vorrat fürs Recycling
  4. nur die nötigen VIDEO-Ausschnitte laden
  5. alle Varianten lokal rendern (reel.render_core) -> output/fabrik/<datum>/
Recycling (ohne neue Claude-Kosten): starke Momente mit unbenutzten Hooks aus dem Vorrat + anderem Look neu rendern.

  python fabrik.py scan                # neue VODs suchen und verarbeiten (bis Tageslimit)
  python fabrik.py lokal input\\x.mp4   # lokale Datei (z. B. Live-Aufnahme) verarbeiten
  python fabrik.py recycle --n 10      # 10 neue Varianten aus dem Hook-Vorrat
"""
import argparse, datetime, json, os, re, statistics, subprocess, sys, pathlib, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import clipper as C  # noqa: E402
import reel as R  # noqa: E402

ROOT = C.ROOT
DASH = ROOT / "dashboard"
WORK = ROOT / "fabrik"
OUT = ROOT / "output" / "fabrik"
CFG = DASH / "streamer.json"
STATE = DASH / "fabrik_state.json"
DEFAULT = dict(name="", kanaele=[], euro_pro_100k=100, clips_pro_tag=50, momente=10, varianten=5, max_alter_tage=4,
               sprache="en", hinweise="")
# Looks nach der Schnittstil-Studie: 1-2 Wörter pro Untertitel, Weiß + gelbes Keyword dominiert die Top-Videos;
# die anderen Looks sind bewusste Test-Varianten. Text-Teaser („WAIT FOR IT“) ersetzt durch Aktions-Tags der KI.
LOOKS = [dict(name="Top-Clipper Gelb", wpg=1, hl="#FFE600", cue=""),
         dict(name="Gelb 2 Wörter", wpg=2, hl="#FFD400", cue="", grade="eq=contrast=1.06:saturation=1.15"),
         dict(name="Hype", wpg=1, hl="#FFC400", cue="", grade="eq=contrast=1.10:saturation=1.22:gamma=0.97"),
         dict(name="Cyan", wpg=1, hl="#00E5FF", cue="", grade="eq=saturation=1.05"),
         dict(name="Grün", wpg=2, hl="#22c55e", cue="", grade="colorbalance=rs=0.04:bs=-0.03,eq=saturation=1.08")]


CUE_DE = {"*WAIT FOR IT*": "*WARTE AB*", "*WATCH THIS*": "*PASS AUF*", "*WAIT…*": "*WARTE…*"}


def look_fuer(i, sprache="en"):
    L = dict(LOOKS[i % len(LOOKS)])
    if sprache == "de" and L.get("cue"):
        L["cue"] = CUE_DE.get(L["cue"], L["cue"])
    return L


def cfg():
    c = json.loads(CFG.read_text(encoding="utf-8-sig")) if CFG.exists() else {}
    c = {**DEFAULT, **c}
    # Primärstreamer (29.11.): Standard für Recherche/Verarbeitung, wenn kein anderer Name gesetzt
    # ist. Bewusst NICHT in "name"/"live_kanaele" gespeichert – die starten im Server/Autopilot automatisch Wächter + Scan.
    p = (c.get("primaer") or {}) if isinstance(c.get("primaer"), dict) else {}
    if p.get("login") and not c.get("name"):
        c.update(name=p["login"], anzeigename=p.get("anzeigename") or p["login"], sprache=p.get("sprache") or c["sprache"])
        if not c.get("kanaele"):
            c["kanaele"] = [f"https://www.twitch.tv/{p['login']}/videos?filter=archives&sort=time"]
    return c


def state():
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"vods": {}, "tage": {}, "momente": {}}


def save_state(s):
    STATE.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")


def heute():
    return datetime.date.today().isoformat()


def heute_n(s):
    return s.get("tage", {}).get(heute(), 0)


def log(msg):
    print(f"{datetime.datetime.now():%H:%M:%S} {msg}", flush=True)


def claude_erreichbar():
    """Kurzer Test, ob Claude antwortet (False z. B. bei leerem Kontingent)."""
    return R.ki.erreichbar()  # Community: gewählte KI aus tools/ki.py


def warte_auf_claude(wofuer="", max_stunden=15):
    """Bei leerem Kontingent alle 15 min testen; True sobald Claude wieder antwortet, False nach max_stunden."""
    for _ in range(int(max_stunden * 4)):
        log(f"Claude-Kontingent leer – {wofuer} wartet 15 min …".replace("  ", " "))
        time.sleep(900)
        if claude_erreichbar():
            log(f"Claude wieder erreichbar – {wofuer} geht weiter")
            return True
    return False


def slug(t):
    return re.sub(r"[^a-z0-9]+", "-", str(t).lower()).strip("-")[:40] or "clip"


# ------------------------------------------------------------------ Quellen
def kanal_urls(c):
    urls = list(c.get("kanaele") or [])
    n = c.get("name", "").strip().lstrip("@")
    if n and not urls:
        urls = [f"https://www.twitch.tv/{n}/videos?filter=archives&sort=time", f"https://www.youtube.com/@{n}/streams"]
    return urls


def neue_vods(c, s):
    import yt_dlp
    out = []
    for u in kanal_urls(c):
        try:
            with yt_dlp.YoutubeDL(dict(extract_flat=True, playlistend=6, quiet=True, no_warnings=True)) as y:
                info = y.extract_info(u, download=False)
        except Exception as e:  # noqa
            log(f"Kanal nicht lesbar: {u} ({str(e)[:100]})"); continue
        for e in (info.get("entries") or [])[:6]:
            if not e:
                continue
            vid = str(e.get("id"))
            if vid in s["vods"] or e.get("live_status") == "is_live":
                continue
            url = e.get("url") or e.get("webpage_url")
            if url and not url.startswith("http"):
                url = "https://www.youtube.com/watch?v=" + url
            out.append(dict(id=vid, url=url, titel=e.get("title", ""), dauer=e.get("duration") or 0, quelle=u,
                            ts=e.get("timestamp") or e.get("release_timestamp")))
    if c.get("max_alter_tage"):
        grenze = time.time() - c["max_alter_tage"] * 86400
        out = [v for v in out if not v["ts"] or v["ts"] >= grenze]
    return out


def lade_ton(vod, wd):
    import yt_dlp
    f = next(iter(wd.glob("ton.*")), None)
    if f:
        return f
    opts = dict(format="bestaudio/Audio_Only/worst", outtmpl=str(wd / "ton.%(ext)s"), quiet=True, no_warnings=True, noprogress=True)
    if (vod.get("dauer") or 0) > 6 * 3600:  # Marathon-Streams: nur die ersten 6 h (sonst blockiert der PC stundenlang)
        opts["download_ranges"] = yt_dlp.utils.download_range_func(None, [(0, 6 * 3600)])
    with yt_dlp.YoutubeDL(opts) as y:
        y.download([vod["url"]])
    return next(wd.glob("ton.*"))


def lade_ausschnitt(vod, a, b, ziel):
    import yt_dlp
    if ziel.exists():
        return ziel
    with yt_dlp.YoutubeDL(dict(format="bv*[height<=1080]+ba/b[height<=1080]/b", outtmpl=str(ziel.with_suffix(".%(ext)s")),
                               merge_output_format="mp4", download_ranges=yt_dlp.utils.download_range_func(None, [(a, b)]),
                               force_keyframes_at_cuts=True, ffmpeg_location=str(pathlib.Path(C.FFMPEG).parent),
                               quiet=True, no_warnings=True, noprogress=True)) as y:
        y.download([vod["url"]])
    if not ziel.exists():
        alt = next(ziel.parent.glob(ziel.stem + ".*"), None)
        if alt:
            alt.rename(ziel)
    return ziel


# ------------------------------------------------------------------ Analyse (tokensparend)
def hype_fenster(loud, n=30, breite=90):
    """Die n lautesten, sich nicht überlappenden Fenster (Lautheits-Spitzen = Schreie, Lachen, Hype)."""
    if not loud:
        return []
    base = statistics.median(loud)
    score = [0.0] * len(loud)
    for i in range(len(loud)):  # Spitzen über ~6 s glätten
        seg = loud[max(0, i - 3):i + 4]
        score[i] = max(seg) - base + 0.3 * (sum(seg) / len(seg) - base)
    order = sorted(range(len(loud)), key=lambda i: -score[i])
    wins = []
    for i in order:
        a = max(0, i - breite * 0.6)
        b = min(len(loud), a + breite)
        if all(b <= w[0] or a >= w[1] for w in wins):
            wins.append((a, b))
        if len(wins) >= n:
            break
    return sorted(wins)


_WM = None


def transkribiere_fenster(audio, wins, sprache="en"):
    global _WM
    from faster_whisper import WhisperModel
    import numpy as np
    if _WM is None:  # Englisch: schnelles base.en; andere Sprachen: mehrsprachiges small (genauer bei Deutsch)
        _WM = WhisperModel("base.en" if sprache == "en" else "small", device="cpu", compute_type="int8")
    opt = {} if sprache == "en" else {"language": sprache}
    words = []
    UEB = 8.0  # Überlappung (29.11.): jedes Fenster 8 s weiter hören, Wörter nur bis zur Fenstergrenze übernehmen
    for k, (a, b) in enumerate(wins):
        a0 = max(0.0, a - UEB)
        x = C.ton(audio, a0, b + UEB)  # 01.12.: exakt statt ffmpeg -ss (sprang bis 1,5 s daneben)
        if not len(x):
            continue
        segs, _ = _WM.transcribe(x, word_timestamps=True, vad_filter=True,
                                 vad_parameters=dict(min_silence_duration_ms=800, speech_pad_ms=400),
                                 condition_on_previous_text=False, **opt)
        ws = [dict(w=w.word.strip(), s=round(a0 + w.start, 2), e=round(a0 + w.end, 2)) for sg in segs for w in (sg.words or [])]
        lo = words[-1]["s"] if words else -1.0  # nichts doppelt: nur Wörter nach dem letzten übernommenen
        # im Überlappungsbereich vor a nur Wörter, die das vorige Fenster an seiner Kante verloren hat (deutlich nach lo)
        words += [w for w in ws if (w["s"] < b or k == len(wins) - 1)
                  and (w["s"] > lo + 0.3 if w["s"] < a else w["s"] > lo + 0.05)]
    return words


# ------------------------------------------------------------------ Untertitel-Feinschrift
FEIN_MODELL = "large-v3"  # Test 27.11.: genauestes Modell (ehrliche statt erdige Meinung, keine erfundenen Wörter), ~2x Echtzeit
_FM = None

KORREKTUR_PROMPT = """You proofread automatic speech recognition for burned-in subtitles of a {sprache} stream clip of the streamer {name}.
Context: {kontext}
Below are the recognised words with index. Fix ONLY words that are clearly misheard (wrong word that sounds similar, broken
slang/anglicisms like "geragebaitet", names, gaming terms, numbers, wrong compound splits) or obvious hallucinations
(e.g. "..." fragments, repeated filler, text that was not spoken). Keep the speaker's colloquial style, dialect forms and
grammar exactly as spoken (e.g. German "drinne", "nich", "haste", "isso" stay) - do NOT rewrite, do NOT normalise dialect,
do NOT improve wording, do NOT translate. If two readings are possible, keep the recognised word. Keep punctuation minimal. One index = one subtitle word: give the corrected
single word (it may contain a hyphen) or "" to delete it.

WORDS:
{woerter}

Answer ONLY with JSON: {{"korrekturen":[{{"i":12,"w":"ehrliche"}}],"sicherheit":"hoch|mittel|niedrig"}}"""


def _spannen(m, pad=1.2):
    ts = sorted((x["von"] - pad, x["bis"] + pad) for v in m.get("varianten", []) for x in v.get("segmente", []))
    out = []
    for a, b in ts:
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((max(0.0, a), b))
    return out


def feinschrift(audio, m, words, c, wd):
    """Clip-Passagen eines Moments mit FEIN_MODELL neu transkribieren (Beam-Search, Kontext-Prompt) und von Claude
    gegen-lesen lassen. Ersetzt die Wörter in diesen Zeitspannen und speichert sie in woerter.json (auch fürs Studio)."""
    fein_f = wd / "fein.json"
    fertig = json.loads(fein_f.read_text(encoding="utf-8")) if fein_f.exists() else []
    spannen = [sp for sp in _spannen(m) if not any(f[0] <= sp[0] and sp[1] <= f[1] for f in fertig)]
    if not spannen:
        return words
    if c.get("sprache_v2", True):
        return feinschrift_v2(audio, m, words, c, wd, spannen, fertig)
    return feinschrift_v1(audio, m, words, c, wd, spannen, fertig)


WAHL_PROMPT = """Two independent speech recognisers disagreed at some places of a {sprache} stream clip of {name}.
Context of the clip: {kontext}
For each place you get the text before/after and the candidate readings (A = Whisper, B = second model). You can NOT hear
the audio. Choose a reading ONLY if one is clearly a real, grammatical {sprache} utterance in this context and the other is
clearly garbled; otherwise answer "?" (the word is then hidden - a missing word is better than a wrong one). Never write a
new word, only choose A, B or "?". Dialect/slang as spoken is fine.

{stellen}

Answer ONLY with JSON: {{"wahl":[{{"k":0,"x":"A|B|?"}}]}}"""


def feinschrift_v2(audio, m, words, c, wd, spannen, fertig):
    """Mehrstufige Erkennung (sprache.erkenne): large-v3 + primeLine-Parakeet, Abgleich am Audio, Forced Alignment mit
    Zeitprüfung. Die KI darf bei strittigen Stellen nur zwischen den beiden gehörten Lesarten wählen."""
    import sprache as S
    fein_f = wd / "fein.json"
    sprache = c.get("sprache", "de")
    name = c.get("anzeigename") or c.get("name") or ""
    log(f"Feinschrift v2: {len(spannen)} Passagen ({sum(b - a for a, b in spannen):.0f} s) – large-v3 + {S.ZWEIT} …")
    auto_f = wd / "woerter_auto.json"  # Versionierung: Original-Transkript nie verlieren
    if not auto_f.exists():
        auto_f.write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
    prot = []
    # Kanten: die neue Schrift ersetzt die alte in der um 0,8 s erweiterten Spanne (sonst doppelte Wörter an den Grenzen)
    spannen = [(max(0.0, a - 0.8), b + 0.8) for a, b in spannen]
    zus = []  # Lücken < 15 s zwischen Abschnitten mit-erkennen: der Szenen-Agent nimmt sie oft in die Originalszene auf
    for a, b in sorted(spannen):
        if zus and a - zus[-1][1] < 15:
            zus[-1] = (zus[-1][0], max(zus[-1][1], b))
        else:
            zus.append((a, b))
    spannen = zus
    neu, st = S.erkenne(audio, spannen, sprache=sprache, protokoll=prot, log=log)
    alt_n = sum(1 for w in words if any(a <= w["s"] < b for a, b in spannen))
    if len(neu) < 0.6 * alt_n:
        log(f"Feinschrift v2: nur {len(neu)} statt {alt_n} Wörter – alte Schrift bleibt"); return words
    strittig = [k for k, p in enumerate(prot) if p.get("unsicher") and p.get("whisper") and p.get("zweit")]
    if strittig:
        try:
            text = " ".join(w["w"] for w in neu)
            stellen = "\n".join(f'{k}: A="{prot[k]["whisper"]}" | B="{prot[k]["zweit"]}" | near: '
                                f'"{" ".join(w["w"] for w in neu if abs(w["s"] - prot[k]["zeit"]) < 4)[:160]}"' for k in strittig)
            j = R.claude_json(WAHL_PROMPT.format(sprache={"de": "German"}.get(sprache, sprache), name=name or "the streamer",
                                                 kontext=(m.get("zusammenfassung") or m.get("titel") or "")[:300],
                                                 stellen=stellen), timeout=600)
            n_k = 0
            for x in (j or {}).get("wahl", []):
                k, wahl = int(x.get("k", -1)), str(x.get("x", "?")).strip().upper()
                if k not in strittig or wahl not in ("A", "B"):
                    continue
                p = prot[k]
                if (wahl == "A") == (p["wahl"] == p["whisper"]):  # gewählte Lesart steht schon drin -> nur freigeben
                    for w in neu:
                        if w.get("quelle") == p["quelle"] and abs(w["s"] - p["zeit"]) < 3 and w["w"] in p["wahl"].split():
                            w["unsicher"], w["quelle"] = False, "ki-wahl"
                    n_k += 1
            log(f"Feinschrift v2: {n_k} strittige Stellen von der KI entschieden (nur Auswahl, kein neues Wort)")
            del text
        except Exception as e:  # noqa
            log(f"KI-Auswahl übersprungen: {str(e)[:120]}")
    try:  # Kontext-Korrektur (Namen/Begriffe aus dem Zusammenhang, nur klangähnlich) – gemessen an der Referenz
        import kontext_korrektur as K  # 29.11.: 82,2 % -> 85,8 %; ohne Audio-Veto und ohne Einblenden (beides schadete)
        neu, kprot = K.korrigiere(neu, info=f"{m.get('titel') or ''}. {m.get('zusammenfassung') or m.get('story') or ''}"[:500],
                                  video=None, log=log, einblenden=False)
        (wd / "kontext_korrektur.json").write_text(json.dumps(kprot, ensure_ascii=False, indent=1), encoding="utf-8")
    except Exception as e:  # noqa
        log(f"Kontext-Korrektur übersprungen: {str(e)[:120]}")
    log(f"Feinschrift v2: {st['n']} Wörter, beide Modelle einig {st['beide']}, unsicher {st['unsicher']}, Zeit unsicher "
        f"{st.get('zeit_unsicher', 0)}")
    out = [w for w in words if not any(a <= w["s"] < b for a, b in spannen)] + neu
    out.sort(key=lambda w: w["s"])
    out = ohne_kantendubletten(out)
    (wd / "woerter.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    (wd / "sprache_protokoll.json").write_text(json.dumps(dict(stat=st, abweichungen=prot), ensure_ascii=False, indent=1),
                                               encoding="utf-8")
    fein_f.write_text(json.dumps(fertig + [list(sp) for sp in spannen]), encoding="utf-8")
    return out


def ohne_kantendubletten(ws):
    """Gleiches Wort zweimal innerhalb von 0,7 s, eines davon aus der alten Grobschrift (ohne 'quelle') -> altes weg."""
    import sprache as S
    out = []
    for w in ws:
        if out and S._n(w["w"]) == S._n(out[-1]["w"]) and w["s"] - out[-1]["s"] < 0.7 and (not w.get("quelle") or not out[-1].get("quelle")):
            if not out[-1].get("quelle"):
                out[-1] = w
            continue
        out.append(w)
    return out


def feinschrift_v1(audio, m, words, c, wd, spannen, fertig):
    global _FM
    from faster_whisper import WhisperModel
    import numpy as np
    if _FM is None:
        _FM = WhisperModel(FEIN_MODELL, device="cpu", compute_type="int8", cpu_threads=C.THREADS)
    sprache = c.get("sprache", "en")
    name = c.get("anzeigename") or c.get("name") or ""
    prompt = ", ".join(x for x in [name, "Twitch", "Stream", "Chat"] + [str(t) for t in (m.get("highlight") or [])][:8] if x) + "."
    log(f"Feinschrift: {len(spannen)} Passagen ({sum(b - a for a, b in spannen):.0f} s) mit {FEIN_MODELL} …")
    neu = []
    for a, b in spannen:
        raw = C.ton(audio, a, b).tobytes()  # 01.12.: exakt statt ffmpeg -ss (sprang bis 1,5 s daneben)
        if not raw:
            continue
        alt_n = sum(1 for w in words if a <= w["s"] < b)
        ws = []
        for vad in (True, False):  # Straßenlärm: der VAD-Filter verschluckt manchmal ganze Passagen -> ohne VAD wiederholen
            segs, _ = _FM.transcribe(np.frombuffer(raw, dtype=np.float32), language=sprache, beam_size=5, word_timestamps=True,
                                     vad_filter=vad, initial_prompt=prompt, condition_on_previous_text=False)
            ws = [dict(w=w.word.strip(), s=round(a + w.start, 2), e=round(a + w.end, 2)) for sg in segs for w in (sg.words or [])
                  if w.word.strip() and not re.fullmatch(r"[.…\-]+", w.word.strip())]
            if len(ws) >= 0.6 * alt_n:
                break
        if len(ws) < 0.6 * alt_n:  # Schutz (28.11., Clown-Clip: 70 -> 0 Wörter): lieber die alte Schrift behalten
            log(f"Feinschrift {a:.0f}-{b:.0f} s: nur {len(ws)} statt {alt_n} Wörter – alte Schrift bleibt")
            continue
        neu.append((a, b, ws))
    # KI-Korrektur im Kontext (1 Aufruf pro Moment)
    alle = [w for _, _, ws in neu for w in ws]
    if alle:
        try:
            liste = "\n".join(f"{i}: {w['w']}" for i, w in enumerate(alle))
            j = R.claude_json(KORREKTUR_PROMPT.format(sprache={"de": "German"}.get(sprache, "English" if sprache == "en" else sprache),
                                                       name=name or "unknown", woerter=liste,
                                                       kontext=(m.get("zusammenfassung") or m.get("titel") or "")[:300]), timeout=600)
            n_k = 0
            for k in (j or {}).get("korrekturen", []):
                i = int(k.get("i", -1))
                if 0 <= i < len(alle) and isinstance(k.get("w"), str):
                    alle[i]["w"] = k["w"].strip(); n_k += 1
            log(f"Feinschrift: {len(alle)} Wörter, {n_k} von der KI korrigiert")
        except Exception as e:  # noqa
            log(f"KI-Korrektur übersprungen: {str(e)[:120]}")
    out = list(words)
    for a, b, ws in neu:
        out = [w for w in out if not (a <= w["s"] < b)] + [w for w in ws if w["w"]]
    out.sort(key=lambda w: w["s"])
    (wd / "woerter.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    fein_f.write_text(json.dumps(fertig + [[a, b] for a, b, _ in neu]), encoding="utf-8")
    return out


def studien_text():
    """Neueste Schnittstil-Studie (studie2 > studie) als Regeln für Planer + Gutachter – neue Studien wirken sofort."""
    for d in ("studie2", "studie"):
        f = ROOT / d / "ergebnis.json"
        if not f.exists():
            continue
        try:
            j = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        teile = []
        if j.get("moment_auswahl"):
            teile.append("WHICH MOMENTS BECOME HITS (from hit-vs-flop data): " + j["moment_auswahl"])
        if j.get("editor_hinweise"):
            teile.append("EDITING: " + j["editor_hinweise"])
        regeln = (j.get("entscheidung") or {}).get("regeln") or []
        if regeln:
            teile.append("LAYOUT DECISIONS: " + " | ".join(f"IF {r.get('wenn')} THEN {r.get('dann')}" for r in regeln[:14]))
        return "\n".join(teile)
    return ""


def streamer_text(c):
    """Streamer-spezifische Wissensbasis. Community: freier Text aus config/streamer/<name>.md (siehe Beispiel),
    optional zusätzlich eine Studien-Auswertung unter studie3/ergebnis.json."""
    eigen = R.ki.streamer_wissen(c.get("name"))
    f = ROOT / "studie3" / "ergebnis.json"
    if not f.exists():
        return ("\nSTREAMER KNOWLEDGE BASE:\n" + eigen + "\n") if eigen else ""
    try:
        j = json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        return ""
    p = j.get("persoenlichkeit") or {}
    typ = "; ".join(f"{t.get('kategorie')}: {t.get('performance')}" for t in (j.get("typologie") or [])[:8])
    return (("\nSTREAMER KNOWLEDGE BASE:\n" + eigen + "\n") if eigen else "") + ("\nSTREAMER STUDY - " + (c.get("name") or "the streamer") + " (study of clips of the streamer's shorts + clippers, hit vs flop in the same "
            "channel and period). Use it to judge which of HIS moments work:\n"
            f"- PERSONALITY/HUMOR: {p.get('humor', '')}\n- LANGUAGE: {p.get('sprachstil', '')}\n"
            f"- TYPICAL REACTIONS: {p.get('typische_reaktionen', '')}\n"
            f"- PEOPLE: {' | '.join(p.get('wiederkehrende_personen') or [])}\n"
            f"- CATEGORIES (performance): {typ}\n"
            f"- MOMENT SELECTION: {j.get('auswahl_kriterien', '')}\n- CONTEXT RULES: {j.get('kontext_regeln', '')}\n"
            f"- TITLE FORMULAS: {' | '.join(j.get('titel_formeln') or [])}\n"
            "(Visual style stays as our renderer does it - the client explicitly likes the current captions/font/facecam. "
            "His hits are mostly 8-25 s, but the client's rule wins: the complete story decides the length.)\n")


def wissen_text():
    try:
        w = json.loads((DASH / "wissen.json").read_text(encoding="utf-8"))
        return "\n".join(f"- [{r['evidenz']}] {r['regel']}" for r in w["regeln"])
    except (OSError, ValueError, KeyError):
        return ""


FABRIK_PROMPT = """You are the head editor of a top short-form clipping agency. Client streamer: {name}. Today {today}.
We are paid per view (100k views = {euro} EUR), so every clip must stop the scroll of a RANDOM viewer and keep them to the end.
{sprachregel}

OUR VIRALITY PLAYBOOK (research + platform facts; follow it):
{wissen}

CURRENT STYLE RECIPE (what is going viral right now):
{stil}

OUR EDITING STUDIES (hundreds of measured viral + flopped clipper Shorts; follow these):
{studie}

OUR OWN RESULTS SO FAR (real view data of our posted clips - lean towards what works, but keep testing):
{lernen}
{hinweise}{kontext}
FOOTAGE: transcript excerpts of the loudest / most hyped windows of the stream "{titel}". Format [start-end] words,
[LAUT +XdB] = loud spike (scream, laugh, hype). Times are seconds from stream start.
{karte}

TASK: pick UP TO {momente} truly EXCEPTIONAL moments - fewer or zero is correct if the footage has nothing excellent. One
excellent clip is worth more than ten average ones. Read the WHOLE footage, also calm parts: the best clip can be a quiet,
complete funny story, a smart or dry comment, an unexpected answer or a great dialogue - loud spikes are only hints, never
the only reason. For every candidate follow the conversation before AND after until its natural resolution (the real peak
often comes later than the first loud moment). Think in this structure: situation -> context (why) -> trigger ->
development -> peak -> resolution -> aftermath (a reaction/comment that rounds it off).
Skip boring/ad/sponsor/AFK parts. For EACH moment create {varianten} REAL variants that differ in flow and hook
(not just different text): e.g. "cold_open" (payoff first), "story" (chronological build-up, max tension), "reaction"
(reaction face first), "short" (10-14 s, only the peak + reaction), "question" (headline asks a question, payoff at the end).
Each variant: 1-3 segments (prefer ONE continuous scene), total 15-90 s (the story decides the length: 18 s if it is complete in 18 s, 70 s if it needs
70 s - never stretch, never cut the story short), each segment >= 1.0 s, exact timestamps from the footage, chronological
order unless a cold open is clearly understood once the following part explains it. Keep natural conversation flow: no
jump cuts that make the dialogue feel artificial; give the peak reaction enough room.
Also give a "hook_pool" of 8 extra different headline hooks per moment for later recycling.
Score honestly 1-10 (8+ only if you would bet on 100k+ views).

SOLOCUT EDITING RULES (from our study of the 173 most-viewed clipper Shorts of 45 big streamers; these make the difference
between 1k and 1M views):
- ONE moment per clip: trigger -> escalation -> ONE peak reaction -> end. Never a compilation, never a top-5 list.
- Frame 1 already shows action or the streamer's face in big emotion ("mitten im Geschehen") - no intro, no calm talking shot.
  The streamer's face must be clearly visible within the first second (that is how viewers recognise him).
- COMPLETE STORY (client's top rule): a stranger who never saw the streamer must understand WHO speaks, WHAT happened, WHY it
  is funny/interesting, HOW he reacts and HOW it ends. Include the real setup from the footage (start of the conversation,
  the question, the trigger) - context is more important than an artificially short length. Remove only material that does
  not improve the clip (dead air, repetitions, off-topic). Length follows the story: usually 18-60 s, up to 90 s if the
  setup is needed. Never show a punchline without its setup, a reaction without its trigger, or a question without context.
- NEVER start or end in the middle of a sentence or statement. A segment starts at the beginning of a sentence and ends when
  the statement/situation is finished (the renderer additionally snaps to sentence boundaries).
- NEVER invent context: no made-up quotes, no wrong attribution, no changed meaning, no fake drama. If context is missing in
  the footage, take the real earlier part of the same conversation, or use a short FACTUAL headline - or drop the moment.
- End on the natural resolution: include the short reaction/comment that rounds the moment off, then stop (the renderer ends on a close punch-in on the reaction face) - no artificial extension, no outro, no CTA,
  so it loops.
- No segment may start in the middle of a word or end before the punchline word is finished.
- MOST IMPORTANT (hit-vs-flop study: 69 % of hits vs 16 % of flops): a MUTED viewer must understand in the first second
  who does what and why it matters - face of the streamer + the trigger + a context word. Reorder segments if needed.
- "headline": true only if the first second is NOT self-explanatory (identity, money amount, backstory not visible);
  false when the image + first caption already explain it.
- QUALITY OVER QUANTITY: if a moment is not excellent, do not include it. Returning fewer moments (even zero) is correct.
- Hooks (headline, shown only during the first 2.5 s): max 7 words, FACTUAL (only what really happens in the footage, no clickbait, no changed meaning), curiosity gap, never spoil
  the payoff. Best forms: a question, a literal quote in quotes, or "[Streamer] + past-tense action + twist". Use the
  streamer's name in the hook when it helps a stranger know who this is.
- "aktionen": 0-4 asterisk action tags for NON-VERBAL beats so the clip works muted (e.g. *LAUGHS*, *RUNS*, *SHOCKED*,
  *DOOR OPENS*; German streams: *LACHT*, *RENNT*, *SCHOCKIERT*), each with the exact source second it happens.
- "titel": the YouTube/TikTok title: streamer name as FIRST word, past-tense action, twist, 1-2 emojis, 6-10 words.
- "layout" per variant - decide LIVE what fits this footage best (the renderer handles faces/facecam automatically):
  "auto" (default: IRL -> 3:4 face crop, gaming -> full 16:9 frame + facecam on reactions, 2 people -> full frame),
  "rahmen_gross" (bigger 4:3 frame - when the action/game detail is small and must be seen), "rahmen_blur" (whole 16:9
  frame - when the whole scene matters: several people, wide shots, screen content). Give the 2 variants of a moment
  DIFFERENT layouts when both are plausible, so we learn what works.
- "highlight": 3-8 exact SINGLE words (no phrases) from the spoken transcript of this variant that carry the emotion/stakes
  (numbers, names, shocking words) - they get colored in the subtitles.
- Each of the {momente} moments must be a DIFFERENT event (no two moments about the same thing).

Answer ONLY with JSON:
{{"tagebuch":"German, 2-4 sentences: what happened in this footage (log for the stream diary)","themen":["max 5 short topic tags"],
"momente":[{{"titel":"short internal","zusammenfassung":"German, 1 sentence","score":8,
"varianten":[{{"flow":"cold_open","hook":"max 7 words","segmente":[{{"von":123.4,"bis":127.9,"rolle":"cold_open|kontext|pointe|reaktion|loop"}}],
"caption":"1-2 sentences + a question","hashtags":["#…"],"score":8,"highlight":["word"],
"aktionen":[{{"zeit":125.2,"text":"*LAUGHS*"}}],"titel":"Streamer Did X 😭","layout":"auto","headline":true,
"score_details":{{"hook":8,"emotion":9,"verstaendlich":7,"trend":6}}}}],
"hook_pool":["…"]}}]}}"""

GUTACHTER_PROMPT = """You are a panel that decides which clips get posted on a viral short-form clip channel (TikTok, YouTube Shorts,
Reels) for the streamer {name}. Panel: (1) a bored 19-year-old US viewer who has NEVER heard of the streamer and swipes after
1 second, (2) a retention analyst who knows that the first second and the last second decide everything, (3) the streamer's
biggest fan who knows what the community finds legendary. Be harsh: most clips should NOT pass with 8+.

For each planned moment below you see its hooks and the spoken words of each variant. NOTE: these words come from a FAST
speech recognition pass and may contain recognition errors (odd or nonsense words, wrong names); the final subtitles are
re-transcribed with a much better model. Judge the SITUATION and story, never penalise a moment for garbled ASR words.
Judge: would the bored viewer stop scrolling in second 1? Would they understand it without context? Would they watch to the end
and share it? Is the hook concrete and honest, without spoiling the payoff?
DATA FROM OUR HIT-VS-FLOP STUDY (231 clips, same clipper channels): the strongest predictor by far is "the first second is
understandable muted" (69 % of hits vs 16 % of flops): who does what and why it matters. Second: a concrete moment that can be
told in one sentence ([Name] [past-tense verb] [specific person/object] [twist]) with visible stakes (money, celebrities, getting
caught, pranks, embarrassment). Vague moments ("bro was not ready"), compilations, slow monologues, tiny/hidden faces = flops.
A first second that is not self-explanatory (and cannot be fixed by reordering) caps hook at 4/12.
CONTEXT COMPLETENESS TEST (client's top rule): imagine showing each variant to a stranger who does not know the streamer, did not
see the stream and knows no insider jokes. Can they explain what happened? Do they get the punchline and his reaction? Is it
clear why it is funny/interesting? Does it have a clear start and a finished ending (no sentence cut off at start or end, no
punchline without setup, no reaction without trigger)? If ANY answer is no -> kontext_ok false, verstaendlich max 8/14 and
story max 7/12 (the moment then fails - nothing else can compensate).
Also reject anything that would misrepresent what happened (changed meaning, wrong attribution, invented drama).
Quality over quantity: keep=false for everything that is not clearly worth posting.

BINDING 100-POINT VIRALITY SCORE (client rule 29.11., revised; an internal estimate, NOT a view guarantee; judge the CONTENT,
not the editing effort; never inflate; a 79 is a 79 - never round up to reach the threshold; when unsure score lower):
hook (attention in the first 1-2 s, also muted) /12, unterhaltung (entertainment value, humor) /14, emotion (visible emotional
reactions, emotional impact) /8, ueberraschung (surprise / unexpected turn) /10, verstaendlich (understandable without knowing
the stream or the streamer) /14, spannung (dramaturgy: tension build-up, retention to the end) /10, story (standalone scene:
complete on its own with setup, peak, resolution) /12, kommentare (would people comment, argue, take sides, answer a question)
/7, teilen (rewatch and share potential: "send this to a friend") /8, av (are the IMPORTANT audio and image information
available: can you see the key action and the faces that matter, can you hear the key line) /5.
Publish threshold {schwelle}; story must be >= {min_story_pct} % of its maximum and verstaendlich >= {min_verst_pct} % - other
categories can NOT compensate.
SEPARATE TECHNIQUE FROM ENTERTAINMENT (client rule): rate the technical side separately in "technik" (bild and ton each 0-10:
10 = bright, sharp, faces large / every word clearly audible) and do NOT lower the
content categories because of it. Our subtitles are re-made with a much better recognition pipeline and can be corrected by
hand, so difficult speech recognition, garbled words in the text below, dialect, slang or noise must NEVER lower a content
score. Darkness, distance, shaky camera, noise only count in "av" (max 5) and in "technik" - unless the key action is truly
invisible or the key line truly inaudible: then set technik.ko=true (the clip cannot work, whatever its idea).
Also quiet moments (a smart comment, dry humor, a complete funny story) can score high - do not reward loudness.

{liste}

Answer ONLY with JSON:
{{"momente":[{{"i":0,"keep":true,"punkte":{{"hook":0,"unterhaltung":0,"emotion":0,"ueberraschung":0,"verstaendlich":0,
"spannung":0,"story":0,"kommentare":0,"teilen":0,"av":0}},"technik":{{"bild":0,"ton":0,"spracherkennung_schwer":false,
"ko":false,"grund":"German: technical problems, or 'keine'"}},"kontext_ok":true,"fehlt":"German: missing context or 'nichts'",
"mit_mehr_kontext":"German: would it work with more/other context from the stream? how?","warum":"German, 1-2 sentences",
"hooks":{{"0":"better factual hook for variant 0 (max 7 words, nothing that is not in the footage) or empty"}}}}]}}"""

# Viralitäts-Score (29.11., §9): Hook, Unterhaltung/Humor, Überraschung, Verständlichkeit ohne Vorwissen, Emotion,
# Eigenständigkeit/Story, Spannung, Kommentar-/Share-/Wiederholungspotenzial, Formateignung
# Überarbeitet 29.11. (Master-Prompt 2, §2): 10 Kriterien; Technik (Bild/Ton/Spracherkennung) getrennt von der Unterhaltung –
# ASR-Probleme senken keinen Inhaltswert mehr; nur "av" (5) misst, ob die wichtigen Bild-/Toninformationen da sind.
# Vorher: hook 10, unterhaltung 15, ueberraschung 10, verstaendlich 15, emotion 10, story 15, spannung 10, teilen 10, format 5
# und eine mehrdeutige Regel "score max 5" (alte 10er-Skala) bei unklarer erster Sekunde / fehlendem Kontext.
PUNKTE_MAX = dict(hook=12, unterhaltung=14, emotion=8, ueberraschung=10, verstaendlich=14, spannung=10, story=12, kommentare=7,
                  teilen=8, av=5)


def punkte_summe(p):
    """Summe des 100-Punkte-Systems – im Code berechnet (nicht der KI geglaubt), jede Kategorie auf ihr Maximum begrenzt."""
    p = p if isinstance(p, dict) else {}
    out = {}
    for k, mx in PUNKTE_MAX.items():
        try:
            out[k] = max(0, min(mx, int(round(float(p.get(k) or 0)))))
        except (TypeError, ValueError):
            out[k] = 0
    return sum(out.values()), out


def mind_anteil(c, key):
    """min_story / min_verstaendlich sind (historisch) auf der 15er-Skala angegeben -> Anteil 0..1."""
    return float(c.get(key, 12)) / 15.0


def freigabe_ok(gesamt, p, c):
    """Verbindlich: >= min_punkte UND Story und Verständlichkeit je >= ihr Mindestanteil (Standard 12/15 = 80 % der Skala)
    UND kein technisches K.-o. (Schlüsselhandlung unsichtbar / Schlüsselsatz unhörbar)."""
    return (gesamt >= int(c.get("min_punkte", 80))
            and p.get("story", 0) >= mind_anteil(c, "min_story") * PUNKTE_MAX["story"] - 1e-6
            and p.get("verstaendlich", 0) >= mind_anteil(c, "min_verstaendlich") * PUNKTE_MAX["verstaendlich"] - 1e-6)


def archiv(eintraege, c, stufe, quelle=""):
    """Archiv verworfener Kandidaten (fabrik/verworfen.jsonl): warum interessant, warum nicht, was fehlte – damit die
    Auswahl mit der Zeit besser wird."""
    if not eintraege:
        return
    f = WORK / "verworfen.jsonl"
    with open(f, "a", encoding="utf-8") as h:
        for e in eintraege:
            h.write(json.dumps(dict(e, stufe=stufe, quelle=quelle, streamer=c.get("name"),
                                    zeit=datetime.datetime.now().isoformat(timespec="minutes")), ensure_ascii=False) + "\n")


def moment_bilder(video, segs, ziel, n=8):
    """n Standbilder (320x180) gleichmäßig über die Segmente eines Moments als 4x2-Bogen – damit der Gutachter SIEHT,
    was passiert (Roboter, Türsteher, Geld …), statt nur das Transkript zu lesen."""
    L = sum(max(0.0, x["bis"] - x["von"]) for x in segs)
    if L <= 0:
        return None
    ts, acc = [], 0.0
    for k in range(n):
        t = L * (k + 0.5) / n
        for x in segs:
            d = x["bis"] - x["von"]
            if t <= d:
                ts.append(x["von"] + t); break
            t -= d
    tmp = ziel.parent / (ziel.stem + "_f")
    tmp.mkdir(exist_ok=True)
    for i, t in enumerate(ts):
        subprocess.run([C.FFMPEG, "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1", "-vf",
                        f"scale=320:180,drawtext=fontfile='C\\:/Windows/Fonts/arialbd.ttf':text='{t:.0f}s':x=4:y=4:fontsize=18:"
                        f"fontcolor=yellow:box=1:boxcolor=black@0.8", str(tmp / f"f{i:02d}.jpg")], capture_output=True)
    subprocess.run([C.FFMPEG, "-v", "error", "-y", "-i", str(tmp / "f%02d.jpg"), "-vf", "tile=4x2:padding=3:color=white",
                    "-frames:v", "1", str(ziel)], capture_output=True)
    for f in tmp.glob("*.jpg"):
        f.unlink()
    tmp.rmdir()
    return ziel if ziel.exists() else None


def gutachten(plan, words, c, video=None):
    """Zweite, unabhängige KI-Meinung (Gutachter, 100-Punkte-System). Mit video sieht er zusätzlich Standbilder jedes
    Moments aus dem Originalmaterial."""
    mom = plan.get("momente") or []
    if not mom:
        return plan
    zeilen, bilder = [], []
    for i, m in enumerate(mom):
        zeilen.append(f"MOMENT {i}: {m.get('titel')} – planner score {m.get('score')}")
        if video:
            try:
                b = moment_bilder(video, (m.get("varianten") or [{}])[0].get("segmente", []),
                                  pathlib.Path(video).parent / f"gutachter_m{i}.jpg")
                if b:
                    bilder.append(b)
                    zeilen.append(f"  IMAGES: read the file {b.name} with the Read tool (8 stills of the source footage across "
                                  f"this moment, source second top-left) - judge what is VISIBLE too")
            except Exception:  # noqa
                pass
        for vi, v in enumerate(m.get("varianten", [])[:5]):
            txt = " | ".join(" ".join(w["w"] for w in words if s.get("von", 0) <= w["s"] < s.get("bis", 0))
                             for s in v.get("segmente", []))
            zeilen.append(f"  variant {vi} [{v.get('flow')}] hook: \"{v.get('hook')}\" words: {txt[:1800]}")
    try:
        pr = GUTACHTER_PROMPT.format(name=c.get("name") or "the streamer", liste="\n".join(zeilen),
                                     schwelle=int(c.get("min_punkte", 80)),
                                     min_story_pct=round(100 * mind_anteil(c, "min_story")),
                                     min_verst_pct=round(100 * mind_anteil(c, "min_verstaendlich")))
        if c.get("sprache", "en") != "en":
            pr += ("\n\nIMPORTANT: this is a GERMAN stream for a German-speaking audience. The bored viewer is a 19-year-old from "
                   "Germany/Austria. Improved hooks must be in natural German.")
        pr += streamer_text(c)
    except Exception as e:  # noqa
        log(f"Gutachter-Prompt fehlerhaft ({str(e)[:120]}) – ohne Qualitätsprüfung wird nichts geschnitten")
        plan["momente"] = []; return plan

    def ein_gutachten():
        if bilder:
            return R.claude_json(pr, timeout=1200, cwd=str(pathlib.Path(video).parent))
        return R.claude_json(pr, timeout=900)

    # 28.11.: der Gutachter schwankte beim selben Moment um > 10 Punkte -> n unabhängige Bewertungen, Mittelwert zählt
    laeufe, soll = [], max(1, int(c.get("gutachter_runden", 3)))
    versuche, gewartet = 0, 0
    while len(laeufe) < soll and versuche < soll + 2:  # bis zu 2 Ersatzversuche bei ungültigem JSON (gemessen 29.11.)
        try:
            laeufe.append(ein_gutachten())
        except Exception as e:  # noqa
            log(f"Gutachter-Lauf fehlgeschlagen: {str(e)[:120]}")
            # 01.12.: bei leerem Kontingent gingen alle Läufe sofort verloren und der Moment wurde verworfen -> warten
            if gewartet < 3 and not claude_erreichbar():
                gewartet += 1
                if warte_auf_claude("Gutachter"):
                    continue
            versuche += 1
            continue
        versuche += 1
    if not laeufe:
        log("Gutachter nicht erreichbar – ohne Qualitätsprüfung wird nichts geschnitten")
        plan["momente"] = []; return plan
    je_moment = {}
    for g in laeufe:
        for x in g.get("momente") or []:
            try:
                je_moment.setdefault(int(x["i"]), []).append(x)
            except (KeyError, ValueError, TypeError):
                continue
    g = {"momente": []}
    for i, xs in je_moment.items():
        summen = [punkte_summe(x.get("punkte")) for x in xs]
        mittel = {k: sum(pk[k] for _, pk in summen) / len(summen) for k in PUNKTE_MAX}
        ref = sorted(zip(summen, xs), key=lambda t: t[0][0])[len(xs) // 2][1]  # Text der mittleren Bewertung
        g["momente"].append(dict(ref, i=i, punkte=mittel, _einzel=[s for s, _ in summen],
                                 kontext_ok=sum(x.get("kontext_ok", True) is not False for x in xs) * 2 > len(xs),
                                 # Technik getrennt (zählt nicht in die Punkte): K.-o. nur bei Mehrheit der Läufe
                                 technik_ko=sum(bool((x.get("technik") or {}).get("ko")) for x in xs) * 2 > len(xs),
                                 technik={k: round(sum(float((x.get("technik") or {}).get(k) or 0) for x in xs) / len(xs), 1)
                                          for k in ("bild", "ton")}))
    for x in g.get("momente") or []:
        try:
            m = mom[int(x["i"])]
        except (KeyError, ValueError, IndexError, TypeError):
            continue
        pk = {k: round(v, 1) for k, v in x["punkte"].items()}
        gesamt = round(sum(pk.values()))
        m["punkte_laeufe"] = x.get("_einzel")
        log(f"Gutachter {m.get('titel')}: Läufe {x.get('_einzel')} -> Mittel {gesamt}")
        ps = int(m.get("score") or 5)
        gs = max(1, min(10, round(gesamt / 10)))
        m["score_planer"], m["score_gutachter"] = ps, gs
        m["punkte"], m["punkte_gesamt"] = pk, gesamt
        m["score"] = gs  # der Gutachter mit dem 100-Punkte-System entscheidet
        m["gutachten"] = str(x.get("warum") or "")[:300]
        m["kontext_ok"] = x.get("kontext_ok", True) is not False
        m["kontext_fehlt"] = str(x.get("fehlt") or "")[:300]
        m["mit_mehr_kontext"] = str(x.get("mit_mehr_kontext") or "")[:300]
        # 28.11.: die Punkte entscheiden (Schwelle min_punkte, Standard 80) – nicht das keep-Bauchgefühl der KI
        m["keep_ki"] = bool(x.get("keep", True))
        m["technik"], m["technik_ko"] = x.get("technik"), bool(x.get("technik_ko"))
        m["keep"] = m["kontext_ok"] and not m["technik_ko"] and freigabe_ok(gesamt, pk, c)
        if m["technik_ko"]:
            m["gutachten"] = ("TECHNIK-K.-O. (Schlüsselhandlung nicht sichtbar oder Schlüsselsatz nicht hörbar). " + m["gutachten"])[:300]
        for k, h in (x.get("hooks") or {}).items():
            try:
                v = m["varianten"][int(k)]
            except (ValueError, IndexError, KeyError):
                continue
            h = str(h or "").strip()
            if h and len(h.split()) <= 9 and h != v.get("hook"):
                m.setdefault("hook_pool", []).insert(0, v.get("hook"))
                v["hook"], v["hook_gutachter"] = h, True
        for v in m.get("varianten", []):
            v["score"] = gs
    # Qualität vor Menge: nur Momente >= min_punkte (80) mit vollständiger Geschichte – notfalls KEIN Clip
    behalten = [m for m in mom if m.get("keep", False) and "punkte_gesamt" in m]
    raus = len(mom) - len(behalten)
    plan["momente"] = behalten
    plan["_verworfen_m"] = [m for m in mom if m not in behalten]
    plan["verworfen"] = [dict(titel=m.get("titel"), zusammenfassung=m.get("zusammenfassung"), punkte=m.get("punkte_gesamt"),
                              einzeln=m.get("punkte"), warum=m.get("gutachten"), fehlt=m.get("kontext_fehlt"),
                              mit_mehr_kontext=m.get("mit_mehr_kontext"),
                              zeiten=[[x.get("von"), x.get("bis")] for v in m.get("varianten", [])[:1] for x in v.get("segmente", [])])
                         for m in mom if m not in behalten]
    plan["gutachten"] = dict(geprueft=len(mom), aussortiert=raus, schwelle=int(c.get("min_punkte", 80)))
    log(f"Gutachter: {len(mom)} Momente geprüft, {raus} verworfen (Schwelle {c.get('min_punkte', 80)} Punkte, Story >= "
        f"{c.get('min_story', 12)}/15, verständlich >= {c.get('min_verstaendlich', 12)}/15)")
    for v in plan["verworfen"]:
        log(f"  verworfen: {v['titel']} ({v['punkte']} P.) – {v['warum']} {('| fehlt: ' + v['fehlt']) if v['fehlt'] else ''}")
    archiv(plan["verworfen"], c, "gutachter")
    return plan


SPRACHE = {"en": "Language of the stream: English; all hooks/captions in English.",
           "de": "Language of the stream: GERMAN. Write ALL hooks, captions, hook_pool and highlight words in natural, punchy "
                 "German (German TikTok/Reels slang is fine, no translation-German). Hashtags mixed German/English. "
                 "Target audience: German-speaking viewers who do not know the streamer. "
                 # Clips sollen den Streamer repräsentieren: sein Name statt "er"/Rollenbezeichnung
                 "NAMING RULE for every hook/headline/title: always write the streamer's name (exactly as given in the task) "
                 "instead of 'er'/'he' or a role ('Fake-Polizist', 'Türsteher-Typ'). "
                 "Other people: a man = 'Bro', a woman = 'sie'; never 'Passant'/'Typ'. Short and logical."}


def lern_text():
    try:
        import lernen
        return lernen.prompt_text()
    except Exception as e:  # noqa
        return "(no data yet)"


def plane_vod(titel, words, loud, c, kontext="", video=None):
    prof = R.stil_profil(c.get("name") or titel)
    if c.get("original", True):
        # Runde 3 (28.11.): alte Montage-Rezepte (alle ~2 s Bildwechsel, Pausen 0,35 s, Punch-ins) gelten NICHT mehr
        stil = ("ORIGINAL-SCENE STYLE (binding, replaces any older fast-cut recipe): ONE continuous original scene with original "
                "sound, natural start and natural end; remove only dead time (0-2 gaps, each justified); no montage of fragments, "
                "no picture change every 2 s, no punch-in pattern, no whoosh; pauses under 1.6 s stay. Best clippers of this "
                "streamer hold a take ~10-13 s and mostly use a single take. Prefer 1 segment, at most 3, chronological.")
        studie = "\n".join(z for z in studien_text().split("\n") if not z.startswith("EDITING: "))
    else:
        stil, studie = R.stil_text(prof), studien_text()
    prompt = FABRIK_PROMPT.format(name=c.get("name") or "the streamer", today=heute(), euro=c.get("euro_pro_100k", 100),
                                  wissen=wissen_text(), stil=stil, studie=studie, lernen=lern_text(), kontext=kontext,
                                  hinweise=(("EXTRA NOTES FROM THE CLIENT: " + c["hinweise"] + "\n") if c.get("hinweise") else "") + streamer_text(c),
                                  titel=titel, karte=R.moment_karte(words, loud), momente=c["momente"], varianten=c["varianten"],
                                  sprachregel=SPRACHE.get(c.get("sprache", "en"), SPRACHE["en"]))
    uebersicht = None
    if video and len(loud) <= 900:  # kurze Ausschnitte: der Planer SIEHT alle 10 s ein Bild (visuelle Momente, Lärm/Musik)
        try:
            n = max(1, len(loud) // 10)
            uebersicht = moment_bilder(video, [dict(von=0, bis=float(len(loud)))], pathlib.Path(video).parent / "uebersicht.jpg", n=min(n, 40))
        except Exception:  # noqa
            uebersicht = None
    if uebersicht:
        prompt += (f"\n\nIMAGES: read the file {uebersicht.name} with the Read tool: stills of the WHOLE footage, one every ~10 s "
                   "(source second top-left). The transcript can be garbled (music, street noise, slang) - use what you SEE "
                   "(people, roles, robot, money, reactions) to find and understand the moments.")
        plan = R.claude_json(prompt, timeout=1800, cwd=str(pathlib.Path(video).parent))
    else:
        plan = R.claude_json(prompt, timeout=1800)
    if c.get("gutachter", True):
        plan = gutachten(plan, words, c, video)
        # Behebbare Mängel: mit der Kritik des Gutachters neu schneiden und noch einmal prüfen (statt sofort zu verwerfen)
        for m in plan.pop("_verworfen_m", []):
            if (m.get("punkte_gesamt") or 0) < int(c.get("neuschnitt_ab", 45)) or not m.get("varianten"):
                continue
            v = m["varianten"][0]
            kritik = dict(schwaechen=[m.get("gutachten", ""), m.get("kontext_fehlt", "")],
                          verbesserungen=[m.get("mit_mehr_kontext", "")], punkte_gesamt=m.get("punkte_gesamt"))
            neu = ueberarbeite(v.get("segmente") or [], words, loud, kritik, v, m, c)
            if not neu:
                continue
            log(f"Neuschnitt nach Gutachter-Kritik: „{m.get('titel')}“ ({m.get('punkte_gesamt')} P.)")
            m2 = dict(m, varianten=[dict(v, segmente=neu["segmente"], hook=neu.get("hook") or v.get("hook"),
                                         headline=neu.get("headline", v.get("headline")))])
            for k in ("punkte", "punkte_gesamt", "keep", "kontext_ok"):
                m2.pop(k, None)
            p2 = gutachten(dict(momente=[m2]), words, c, video)
            p2.pop("_verworfen_m", None)
            plan["momente"] += p2.get("momente", [])
    return plan, (prof or {}).get("rezept", {})


# ------------------------------------------------------------------ Rendern
SATZENDE = re.compile(r"[.!?…]['\"“”»]?$")


def satzgrenzen(segs, words, zurueck=6.0, vor=5.0, pause=0.6, grenzen=None):
    """Kein Schnitt mitten im Satz: Segmentanfang auf den Satzbeginn zurück, Segmentende bis zum Satzende verlängern
    (Satzzeichen von Whisper oder Sprechpause >= pause s). Überlappende Segmente werden zusammengelegt."""
    ws = sorted(words, key=lambda w: w["s"])
    if not ws:
        return segs
    def satzanfang(i):
        return i == 0 or SATZENDE.search(ws[i - 1]["w"]) or ws[i]["s"] - ws[i - 1]["e"] >= pause
    def satzende(i):
        return i == len(ws) - 1 or SATZENDE.search(ws[i]["w"]) or ws[i + 1]["s"] - ws[i]["e"] >= pause
    out = []
    for sg in segs:
        innen = [i for i, w in enumerate(ws) if sg["von"] - 0.05 <= w["s"] < sg["bis"]]
        if not innen:
            out.append(dict(sg)); continue
        a, b = innen[0], innen[-1]
        k = a
        while not satzanfang(k) and k > 0 and sg["von"] - ws[k - 1]["s"] <= zurueck:
            k -= 1
        if satzanfang(k):
            a = k
        k = b
        while not satzende(k) and k < len(ws) - 1 and ws[k + 1]["e"] - sg["bis"] <= vor:
            k += 1
        if satzende(k):
            b = k
        von = min(sg["von"], max(ws[a]["s"] - 0.12, 0))
        bis = max(sg["bis"], ws[b]["e"] + 0.25)
        if b + 1 < len(ws):
            bis = min(bis, max(ws[b + 1]["s"] - 0.02, ws[b]["e"] + 0.05))  # nicht ins nächste Wort hinein
        for ga, gb in (grenzen or []):  # nie über die Naht zweier Zuschauer-Clips hinweg (anderes Material)
            if ga <= sg["von"] + 0.05 < gb:
                von, bis = max(von, ga), min(bis, gb - 0.02)
                break
        out.append(dict(sg, von=round(von, 2), bis=round(bis, 2)))
    zus = []
    for sg in out:  # Zeitlich überlappende Nachbarn verbinden (Reihenfolge der Story bleibt)
        if zus and zus[-1]["von"] <= sg["von"] <= zus[-1]["bis"] + 0.05:
            zus[-1]["bis"] = max(zus[-1]["bis"], sg["bis"])
        else:
            zus.append(sg)
    return zus



PRUEF_PROMPT = """You are the final quality control of a clipping agency for the streamer {name}. A finished clip is in front
of you. Watch it COMPLETELY "as if for the first time" using:
1. The full frame sheet: read the image file {streifen} with the Read tool - the FINISHED 1080x1920 clip, one frame every
   {schritt} s from start to end (timestamps top-left), so you see every camera decision and every caption.
2. The exact spoken words of the clip, "|" = cut between segments:
{text}
3. What was said right BEFORE the clip starts (in the source): "{davor}"
   and right AFTER it ends: "{danach}"
4. The camera plan (Regie) the editor used: {regie}
5. Caption timing: {sync}. Words with weak acoustic confirmation are deliberately LEFT OUT of the captions (a missing
   word is better than a wrong or late one) - do not penalise a missing uncertain word.
6. Every real cut, measured on the audio (clip time, last word before, first word after, level at the cut edge relative to
   the median level in dB - a high level right at the edge can mean a clipped syllable): {schnitte}
7. Audio/video sync of the exported file (difference of stream start/length in s): {av}
Clip length {laenge} s. Headline: "{hook}". Planned story: {story}

Run all checks strictly (German answers):
A Story: complete? enough context? development? peak understandable? resolution? works without prior knowledge?
B Sprache: all sentences complete at start/end and at every cut? important words cut off? (use the words before/after the clip)
C Kamera: in EVERY frame - does the picture show the person/object that carries the story at that moment (the one acting,
  the object handed over, the reaction that is the payoff)? any frame centred on an irrelevant bystander, a blurry surface,
  an empty area? decisive action outside the frame? perspective changes without a reason? mechanical zoom patterns?
D Untertitel/Bild: captions covering faces or the action? caption words that look misheard/garbled or do not fit the
  sentence? framing clean? image errors (black, blur, wrong person)?
E Schnitt/Ende: is the ORIGINAL SCENE preserved (continuous conversation, original order, original sound with its
  picture) or does it feel like a montage of fragments? too many cuts / shots too short? only dead time removed? natural transitions? reactions kept long enough? ending complete (last sentence + short after-reaction)
  or abrupt? unnecessary effects? would you watch it to the end and show it to someone?
For EVERY cut in list 6: before the cut - last word complete, statement finished, reaction needed? after the cut - next
statement starts completely, first word understandable, does the viewer know what it refers to? would a human editor cut here?
Then score with the binding 100-point system (never inflate; when unsure lower):
story /20 (storytelling & context), schnitt /20 (cut quality & natural transitions), woerter /15 (completeness of the spoken
words - nothing clipped), untertitel /15 (captions accurate & in sync), hook /10 (hook & tension), av_sync /10 (audio/video
sync), visuell /5 (visual design & camera), natuerlich /5 (naturalness & overall impression).
KNOCK-OUT flags (true = not releasable, regardless of points): ko_woerter (clipped words at important points),
ko_kontext (context lost / not understandable), ko_untertitel (clearly out-of-sync captions), ko_av (audio/video out of
sync), ko_ende (abrupt, incomplete ending).
Self-critique: better start? better end? removed something important? length justified? better not to publish?

Answer ONLY with JSON:
{{"A":{{"ok":true,"notiz":""}},"B":{{"ok":true,"notiz":"German: check every cut"}},"C":{{"ok":true,"notiz":"German: list wrong frames with time"}},
"D":{{"ok":true,"notiz":""}},"E":{{"ok":true,"notiz":""}},"punkte":{{"story":0,"schnitt":0,"woerter":0,"untertitel":0,
"hook":0,"av_sync":0,"visuell":0,"natuerlich":0}},"ko":{{"ko_woerter":false,"ko_kontext":false,"ko_untertitel":false,
"ko_av":false,"ko_ende":false}},"geschichte":"German, 1-2 sentences: what happens",
"warum_ohne_vorwissen":"German","schwaechen":["German"],"verbesserungen":["German: concrete, e.g. start 3 s earlier at '...'"],
"selbstkritik":"German, 2-3 sentences","empfehlung":"veroeffentlichen|ueberarbeiten|verwerfen"}}"""

# Endprüfung am FERTIGEN Clip (Master-Prompt 28.11. abends): Ausführung zählt – Kamera, Untertitel, Natürlichkeit, Ende
# Runde 2 (28.11. abends): Wort-Vollständigkeit, Schnittqualität und A/V-Sync zählen; K.-o.-Kriterien statt Mindestwerte
PUNKTE_ENDE = dict(story=20, schnitt=20, woerter=15, untertitel=15, hook=10, av_sync=10, visuell=5, natuerlich=5)
MIN_ENDE = {}
KO = ("ko_woerter", "ko_kontext", "ko_untertitel", "ko_av", "ko_ende")


def punkte_ende(p):
    p = p if isinstance(p, dict) else {}
    out = {}
    for k, mx in PUNKTE_ENDE.items():
        try:
            out[k] = max(0, min(mx, int(round(float(p.get(k) or 0)))))
        except (TypeError, ValueError):
            out[k] = 0
    return sum(out.values()), out


def freigabe_ende_ok(gesamt, p, c):
    """Verbindlich (29.11.: finale Auswahl ab 80): >= min_punkte_ende; K.-o.-Kriterien (Wörter, Kontext, Untertitel,
    A/V, Ende) werden separat geprüft – Punkte gleichen kritische Fehler nie aus."""
    return gesamt >= int(c.get("min_punkte_ende", 80)) and all(p.get(k, 0) >= v for k, v in MIN_ENDE.items())


REGIE_PROMPT = """You are the camera director of a top human editor for the streamer {name}. You decide the framing of a 9:16
short cut from 16:9 IRL footage. The story of this clip: {story}
Segments of the cut (source seconds) and what is said in them:
{text}

Read the image file {bild} with the Read tool: one still every ~{schritt} s of exactly this footage (16:9 source; the
yellow number top-left = source second). Thin grid lines mark x = 0.1 ... 0.9 (vertical) and y = 0.25 / 0.5 / 0.75.

STEP 1 - story map: what happens when (setting, who is involved, the action, the peak, the resolution) - look at the images.
STEP 2 - camera plan covering ALL segment time, shot types (all full screen 9:16 unless noted):
 "halbnah"    = DEFAULT. 9:16 window, full source height, about 30 % of the frame width: the interaction (one or two people
                close together, handing something over).
 "nah"        = 9:16, about 24 % width: ONLY a clear, large, sharp face whose reaction IS the payoff.
 "halbtotale" = 3:4 window (about 42 % width) with black bars: two actors a bit further apart (x-span up to ~0.38).
 "totale"     = square window (about 56 % width) with blurred bars - looks small on a phone, use ONLY if a tighter window
                would cut off a decisive actor (e.g. robot and police car far apart).
 x / y = centre of what must be visible (0-1). The window is clamped to the frame edges.
CHOOSE THE TIGHTEST WINDOW THAT STILL CONTAINS EVERYTHING DECISIVE. The streamer's previous cutters' hits are mostly ONE
continuous take tightly framed around the interaction - so hold one framing as long as the situation does not change.
BINDING RULES: the camera follows the STORY, not faces or loudness. Frame who carries the action NOW (who acts, the object
that is handed over, the victim's reaction if it is the payoff). Never centre a bystander without a role in the story (e.g.
someone handing out water in the background). Decisive action must be inside the window - if two actors are far apart, use
totale between them. Default is ONE framing for the whole clip (like the best former clippers: single take). Change the shot
only when the situation really changes (new actor enters, the action moves away); a shot lasts 6 s or more; no zoom patterns; same framing for the same situation. Keep the last shot calm on the resolution.
If the decisive action is not visible in this footage at all, say so in "fehlt".

Answer ONLY with JSON: {{"story_map":[{{"von":0.0,"bis":0.0,"station":"German"}}],
"shots":[{{"von":0.0,"bis":0.0,"einstellung":"halbnah|nah|halbtotale|totale","x":0.5,"y":0.45,"wer":"German: who/what is framed",
"grund":"German: why"}}],"fehlt":"German or empty"}}"""


SZENE_PROMPT = """You are an experienced human editor for the streamer {name}. NEW EDITING PHILOSOPHY (binding): keep the
ORIGINAL SCENE as it happened - one continuous piece of the real conversation, in its original order and timing, original
picture with original sound. You do NOT build a montage. You only remove dead time (long waiting, nothing happening,
technical interruptions, clearly irrelevant side situations). The streamer's best former clippers cut about once every
10-11 s and their hits are mostly ONE single take.

The moment the scout found: {story}
Its rough position (source seconds): {grob}

SOURCE TRANSCRIPT around it (format [start-end] words; [LAUT] = loud spike; speech recognition can be wrong):
{karte}
Also read the image file {bild} with the Read tool (one still every ~{schritt} s, yellow number = source second).

Decide:
1. "von": the natural START of the scene - start as LATE as possible while a stranger still understands what is going on
   (beginning of a sentence; the first second must already show/say what the situation is - 84 % of his hits do that).
   No warm-up, no unrelated chatter before.
2. "bis": the natural END - after the resolution and the reaction that completes it (finished sentence, laugh), before the
   next unrelated topic starts. Never cut a punchline's after-effect.
3. "raus": ONLY parts inside the scene that a human editor would really remove (dead time >= 2 s, a completely unrelated
   interruption, the camera pointing at nothing for several seconds). Each with a reason. Usually 0-2 entries. Never remove
   a statement that something later refers to, never remove reactions, never remove dramatic pauses (waiting for a reaction,
   tension before a punchline, an awkward/funny silence).
Length: the scene decides, but be tight - the best former clippers are 15-25 s (median hit 17 s); go longer (up to ~60 s)
only if the story really needs it. "raus" may also remove a longer uneventful stretch inside the scene (>= 4 s where nothing
new is said or happens), as long as what follows is still understood.

Answer ONLY with JSON: {{"von":0.0,"bis":0.0,"raus":[{{"von":0.0,"bis":0.0,"grund":"German"}}],
"szene":"German, 1-2 sentences: what happens from start to end","warum_start":"German","warum_ende":"German"}}"""


def szene(video, segs, words, loud, m, c, ordner, stem):
    """Originalszene statt Montage: ein zusammenhängender Abschnitt (natürlicher Anfang/Ende), nur Leerlauf raus."""
    a0, b1 = min(x["von"] for x in segs), max(x["bis"] for x in segs)
    lo, hi = max(0.0, a0 - 40), b1 + 30
    ws = [w for w in words if lo <= w["s"] <= hi]
    bild = ordner / f"{stem}_szene.jpg"
    schritt = regie_bilder(video, [dict(von=lo, bis=hi)], bild, maxn=48)
    try:
        j = R.claude_json(SZENE_PROMPT.format(name=c.get("anzeigename") or c.get("name") or "the streamer", bild=bild.name,
                                              story=json.dumps(dict(titel=m.get("titel"), zusammenfassung=m.get("zusammenfassung")),
                                                               ensure_ascii=False), grob=f"{a0:.1f}-{b1:.1f}",
                                              karte=R.moment_karte(ws, loud), schritt=schritt), timeout=900, cwd=str(ordner))
        von, bis = float(j["von"]), float(j["bis"])
    except Exception as e:  # noqa
        log(f"Szene nicht bestimmbar ({str(e)[:80]}) – Planer-Grenzen als eine durchgehende Szene")
        j, von, bis = {}, a0, b1
    finally:
        bild.unlink(missing_ok=True)
    if not (lo - 1 <= von < bis <= hi + 1 and 8 <= bis - von <= 120):
        von, bis = a0, b1
    # Schutz (28.11., Clown-Clip): die Szene darf den Kern des Plans nicht verlieren – mind. 70 % der geplanten Sekunden
    geplant = sum(x["bis"] - x["von"] for x in segs)
    drin = sum(max(0.0, min(bis, x["bis"]) - max(von, x["von"])) for x in segs)
    if geplant > 0 and drin / geplant < 0.7:
        log(f"Szene {von:.1f}-{bis:.1f} s enthält nur {drin / geplant:.0%} des geplanten Moments – Planer-Grenzen bleiben")
        j, von, bis = dict(j, raus=[]), a0, b1
    raus = sorted([(float(x["von"]), float(x["bis"])) for x in (j.get("raus") or [])
                   if isinstance(x, dict) and von < float(x.get("von", -1)) < float(x.get("bis", -1)) < bis
                   and float(x["bis"]) - float(x["von"]) >= 1.5])
    neu, cur = [], von
    for a, b in raus:
        if a > cur + 1.0:
            neu.append(dict(von=round(cur, 2), bis=round(a, 2), rolle="szene"))
        cur = max(cur, b)
    neu.append(dict(von=round(cur, 2), bis=round(bis, 2), rolle="szene"))
    neu = [x for x in satzgrenzen(neu, words, grenzen=m.get("grenzen")) if x["von"] >= 0]
    log(f"Szene: {von:.1f}-{bis:.1f} s ({bis - von:.0f} s Original), {len(raus)} Stelle(n) raus – {j.get('szene', '')[:120]}")
    return neu, j


def regie_bilder(video, segs, ziel, maxn=42):
    """Ein Standbild je ~1 s über alle Segmente, mit Zeitstempel (Quell-Sekunde) und x/y-Raster – Grundlage der Regie."""
    L = sum(x["bis"] - x["von"] for x in segs)
    schritt = max(1.0, round(L / maxn, 1))
    ts = []
    for x in segs:
        t = x["von"] + 0.2
        while t < x["bis"]:
            ts.append(t); t += schritt
    tmp = ziel.parent / (ziel.stem + "_f")
    tmp.mkdir(exist_ok=True)
    for i, t in enumerate(ts):
        subprocess.run([C.FFMPEG, "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1", "-vf",
                        "scale=384:216,drawgrid=w=iw/10:h=ih/4:t=1:c=white@0.45,"
                        f"drawtext=fontfile='C\\:/Windows/Fonts/arialbd.ttf':text='{t:.0f}':x=4:y=4:fontsize=22:"
                        f"fontcolor=yellow:box=1:boxcolor=black@0.85", str(tmp / f"f{i:03d}.jpg")], capture_output=True)
    rows = (len(ts) + 5) // 6
    subprocess.run([C.FFMPEG, "-v", "error", "-y", "-i", str(tmp / "f%03d.jpg"), "-vf", f"tile=6x{rows}:padding=4:color=black",
                    "-frames:v", "1", str(ziel)], capture_output=True)
    for f in tmp.glob("*.jpg"):
        f.unlink()
    tmp.rmdir()
    return schritt


def regie(video, segs, words, m, c, ordner, stem):
    """Story-Map + Kameraplan: Claude sieht das Material und legt pro Abschnitt Einstellung und Bildfokus fest."""
    bild = ordner / f"{stem}_regie.jpg"
    schritt = regie_bilder(video, segs, bild)
    text = "\n".join(f"[{x['von']:.1f}-{x['bis']:.1f}] {_text_um(words, x['von'], x['bis'])}" for x in segs)
    try:
        j = R.claude_json(REGIE_PROMPT.format(name=c.get("anzeigename") or c.get("name") or "the streamer", bild=bild.name,
                                              story=json.dumps(dict(titel=m.get("titel"), zusammenfassung=m.get("zusammenfassung")),
                                                               ensure_ascii=False), text=text[:3500], schritt=schritt),
                          timeout=900, cwd=str(ordner))
    except Exception as e:  # noqa
        log(f"Regie nicht möglich ({str(e)[:80]}) – ruhige Totale als sichere Einstellung")
        j = {}
    finally:
        bild.unlink(missing_ok=True)
    shots = []
    for x in j.get("shots") or []:
        try:
            sh = dict(von=float(x["von"]), bis=float(x["bis"]), einstellung=str(x.get("einstellung", "totale")),
                      x=min(max(float(x.get("x", 0.5)), 0.0), 1.0), y=min(max(float(x.get("y", 0.45)), 0.0), 1.0),
                      wer=str(x.get("wer", ""))[:80], grund=str(x.get("grund", ""))[:160])
        except (KeyError, TypeError, ValueError):
            continue
        if sh["einstellung"] not in ("totale", "halbtotale", "halbnah", "nah"):
            sh["einstellung"] = "halbtotale"
        if sh["bis"] > sh["von"]:
            shots.append(sh)
    if not shots:  # sichere Rückfallebene: ganze Handlung sichtbar, kein Gesichts-Raten
        shots = [dict(von=x["von"], bis=x["bis"], einstellung="totale", x=0.5, y=0.5, wer="", grund="Rückfall") for x in segs]
    shots.sort(key=lambda s: s["von"])
    return dict(shots=shots, story_map=j.get("story_map") or [], fehlt=j.get("fehlt") or "")


def _text_um(words, a, b):
    return " ".join(w["w"] for w in words if a <= w["s"] < b)


def endpruefung(out, segs, words, r, m, c):
    """Prüfungen A-E + 100 Punkte am FERTIGEN Clip (Bildstreifen + exakter Text + was davor/danach gesagt wurde)."""
    meta_f = out.with_suffix(".json")
    meta = json.loads(meta_f.read_text(encoding="utf-8"))
    L = float(meta.get("laenge") or sum(x["bis"] - x["von"] for x in segs))
    # den GANZEN Clip ansehen: ein Bild je Sekunde (bei > 60 s je 1,5 s), nicht nur Stichproben
    schritt = 1.0 if L <= 60 else 1.5
    strip = out.with_name(out.stem + "_pruef.jpg")
    subprocess.run([C.FFMPEG, "-v", "error", "-y", "-i", str(out), "-vf",
                    f"fps=1/{schritt},scale=180:320,drawtext=fontfile='C\\:/Windows/Fonts/arialbd.ttf':text='%{{pts\\:hms}}':"
                    f"x=3:y=3:fontsize=16:fontcolor=yellow:box=1:boxcolor=black@0.8,tile=10x{int(L / schritt) // 10 + 1}:padding=3:color=white",
                    "-frames:v", "1", str(strip)], capture_output=True)
    text = " | ".join(_text_um(words, x["von"], x["bis"]) for x in segs)
    a0, b1 = min(x["von"] for x in segs), max(x["bis"] for x in segs)
    rg = r.get("regie") or []
    pr = PRUEF_PROMPT.format(name=c.get("anzeigename") or c.get("name") or "the streamer", streifen=strip.name, text=text[:4000],
                             davor=_text_um(words, a0 - 12, a0)[-400:], danach=_text_um(words, b1, b1 + 10)[:300], laenge=round(L, 1),
                             hook=r.get("hook", ""), schritt=schritt,
                             regie=json.dumps([{k: s.get(k) for k in ("von", "bis", "einstellung", "wer")} for s in rg],
                                              ensure_ascii=False)[:1500] or "-",
                             sync=r.get("_sync") or "Whisper word times (not force-aligned)",
                             schnitte=json.dumps(meta.get("schnitte") or [], ensure_ascii=False)[:2500],
                             av=meta.get("av_versatz"),
                             story=json.dumps(dict(titel=m.get("titel"), zusammenfassung=m.get("zusammenfassung")),
                                              ensure_ascii=False))
    j = None
    fehler = 0
    while fehler < 3:
        try:
            j = R.claude_json(pr, timeout=900, cwd=str(out.parent)); break
        except Exception as e:  # noqa
            # 29.11.: bei leerem Kontingent warten statt aufgeben (Wartezeit zählt nicht als Fehlversuch)
            if not claude_erreichbar():
                if not warte_auf_claude("Endprüfung"):
                    break
                continue
            fehler += 1
            log(f"Endprüfung: neuer Versuch {fehler}/3 ({str(e)[:80]})")
    if not j:
        return dict(freigabe=False, grund="Endprüfung nicht möglich – Clip bleibt gesperrt")
    gesamt, pk = punkte_ende(j.get("punkte"))
    checks = all((j.get(k) or {}).get("ok") is not False for k in "ABCDE")
    ko = [k for k in KO if (j.get("ko") or {}).get(k) is True]
    av = meta.get("av_versatz")
    if av is None or av > 0.08:  # gemessen an der Exportdatei – asynchroner Ton ist nie freigabefähig
        ko.append("ko_av (gemessen)")
    j["ko_liste"] = ko
    # Freigabe = Prüfungen A-E ok + kein K.-o. + Punkte >= Schwelle. Die Empfehlung der KI kann nur noch mit "verwerfen"
    # sperren (wie beim Gutachter: die Punkte entscheiden, nicht das Bauchgefühl; 28./29.11.)
    frei = checks and not ko and freigabe_ende_ok(gesamt, pk, c) and j.get("empfehlung") != "verwerfen"
    try:  # Fehlerdatenbank: jede Endprüfung mit Schwächen je Verarbeitungsschritt
        with open(WORK / "fehler_db.jsonl", "a", encoding="utf-8") as h:
            h.write(json.dumps(dict(zeit=datetime.datetime.now().isoformat(timespec="minutes"), clip=out.name, punkte=gesamt,
                                    einzeln=pk, ko=ko, schnitt_B=(j.get("B") or {}).get("notiz"), kamera_C=(j.get("C") or {}).get("notiz"),
                                    untertitel_D=(j.get("D") or {}).get("notiz"), ende_E=(j.get("E") or {}).get("notiz"),
                                    schwaechen=j.get("schwaechen"), version="runde2"), ensure_ascii=False) + "\n")
    except Exception:  # noqa
        pass
    j.update(punkte=pk, punkte_gesamt=gesamt, freigabe=frei, checks_ok=checks)
    strip.unlink(missing_ok=True)
    return j


UEBERARBEIT_PROMPT = """You are the lead editor for the streamer {name}. Quality control rejected a clip. Re-cut it so the
story is COMPLETE and understandable for a stranger - using ONLY real footage (never invent anything, never change meaning).

QC result: {pf}

CURRENT segments (seconds on the source time axis): {segs}

SOURCE TRANSCRIPT around the moment (format [start-end] words; [LAUT] = loud spike):
{karte}

Rules: start at the beginning of a sentence where the situation/trigger is set up; end after the natural resolution
(+ the short reaction that rounds it off), never mid-sentence; remove only material that does not help (dead air,
repetition, off-topic). ORIGINAL-SCENE RULE: prefer ONE continuous segment of the real conversation; at most 3, in
original order, gaps only where dead time or a clearly irrelevant interruption is removed - never a montage of fragments; length is
whatever the story needs (15-90 s) - do NOT make the clip longer unless the QC asked for missing context; after the
resolution + short reaction the clip ends (never add people walking away or unrelated chatter). At every cut: never remove
a statement that a later sentence refers to (question -> answer, setup -> punchline, trigger -> reaction); better 2 s longer
and understandable than shorter and confusing. The headline (hook) must be factual, max 7 words; headline=false if the start explains itself.
If the moment cannot become a complete story with this footage, answer {{"aufgeben":true,"warum":"German"}}.

Answer ONLY with JSON: {{"segmente":[{{"von":0.0,"bis":0.0,"rolle":"kontext|ausloeser|entwicklung|hoehepunkt|aufloesung"}}],
"hook":"…","headline":true,"warum":"German, 1 sentence: what you changed"}}"""


def ueberarbeite(segs, words, loud, pf, r, m, c):
    """Überarbeitet einen von der Endprüfung abgelehnten Clip: neue Schnitte aus echtem Material rund um den Moment."""
    a0, b1 = min(x["von"] for x in segs), max(x["bis"] for x in segs)
    ws = [w for w in words if a0 - 60 <= w["s"] <= b1 + 45]
    if not ws:
        return None
    kurz = {k: pf.get(k) for k in ("A", "B", "C", "D", "E", "schwaechen", "verbesserungen", "selbstkritik", "punkte_gesamt")}
    pr = UEBERARBEIT_PROMPT.format(name=c.get("anzeigename") or c.get("name") or "the streamer",
                                   pf=json.dumps(kurz, ensure_ascii=False)[:3500], segs=json.dumps(segs),
                                   karte=R.moment_karte(ws, loud))
    j = None
    for versuch in range(2):
        try:
            j = R.claude_json(pr, timeout=900); break
        except Exception as e:  # noqa
            # 01.12.: bei leerem Kontingent warten statt den Moment aufzugeben
            if versuch == 0 and not claude_erreichbar() and warte_auf_claude("Überarbeitung"):
                continue
            log(f"Überarbeitung nicht möglich: {str(e)[:120]}"); return None
    if j is None:
        return None
    if j.get("aufgeben") or not j.get("segmente"):
        log(f"Überarbeitung aufgegeben: {j.get('warum', '')}"); return None
    neu = []
    for x in j["segmente"]:
        try:
            von, bis = float(x["von"]), float(x["bis"])
        except (KeyError, TypeError, ValueError):
            continue
        if bis - von >= 1.0 and von >= 0:
            neu.append(dict(von=round(von, 2), bis=round(bis, 2), rolle=str(x.get("rolle", ""))))
    neu = [x for x in satzgrenzen(neu, words, grenzen=m.get("grenzen")) if x["von"] >= 0]
    if not neu or not 8 <= sum(x["bis"] - x["von"] for x in neu) <= 100:
        return None
    return dict(segmente=neu, hook=str(j.get("hook") or "").strip()[:80], headline=j.get("headline", True) is not False,
                warum=j.get("warum", ""))


def render_moment(src_video, m, offset, words_abs, rez, s, c, vod_id, mk, max_n, recycling=False):
    """Alle Varianten eines Moments rendern. offset = Startzeit des Ausschnitts im Stream."""
    # Alle Felder behalten (quelle, p, unsicher, alternativ …) – bis 29.11. wurden sie hier verworfen, danach blendete die
    # Ausrichtung mangels Herkunft wieder pauschal aus
    words = [dict(w, s=w["s"] - offset, e=w["e"] - offset) for w in words_abs]
    loud = C.loudness(str(src_video))
    tag = OUT / heute()
    tag.mkdir(parents=True, exist_ok=True)
    fertig = 0
    for vi, v in enumerate(m.get("varianten", [])):
        if fertig >= max_n:
            break
        segs = [dict(von=round(x["von"] - offset, 2), bis=round(x["bis"] - offset, 2), rolle=x.get("rolle", "")) for x in v["segmente"]]
        if not segs or min(x["von"] for x in segs) < 0:
            continue
        vorher = round(sum(x["bis"] - x["von"] for x in segs), 1)
        segs = [x for x in satzgrenzen(segs, words, grenzen=m.get("grenzen")) if x["von"] >= 0]
        nachher = round(sum(x["bis"] - x["von"] for x in segs), 1)
        if abs(nachher - vorher) >= 0.3:
            log(f"Satzgrenzen: {vorher} s -> {nachher} s (kein Schnitt mitten im Satz)")
        akt = [dict(zeit=round(float(a["zeit"]) - offset, 2), text=str(a.get("text", ""))[:24])
               for a in (v.get("aktionen") or []) if isinstance(a, dict) and a.get("zeit") is not None]
        r = dict(v, segmente=segs, aktionen=akt, score=v.get("score") or m.get("score"), streamer_name=c.get("anzeigename") or c.get("name") or "",
                 stil=look_fuer(vi + (3 if recycling else 0), c.get("sprache", "en")))
        nr = len(list(tag.glob("*.mp4"))) + len(list((tag / "_verworfen").glob("*.mp4"))) + 1
        out = tag / f"{nr:03d}_{slug(m.get('titel'))}_{v.get('flow', 'v')}{'_rc' if recycling else ''}.mp4"
        runde, pf = 0, None
        if c.get("original", True):  # Runde 3: Originalszene statt Montage
            try:
                segs, sz = szene(src_video, segs, words, loud, m, c, tag, out.stem)
                r = dict(r, segmente=segs, szene=sz)
            except Exception as e:  # noqa
                log(f"Szenen-Agent übersprungen: {str(e)[:120]}")
        while True:
            im_clip = [w for w in words if any(x["von"] <= w["s"] < x["bis"] for x in segs)]
            schon = im_clip and all("zeit_ok" in w for w in im_clip)
            if schon:  # 29.11.: von sprache.erkenne bereits über die ganze Spanne ausgerichtet – ein 2. Lauf in 20-s-Stücken
                log("Ausrichtung: bereits ausgerichtet (Feinschrift v2) – kein zweiter Lauf")  # verschlechterte die Zeiten (gemessen)
            if c.get("ausrichtung", True) and not schon:  # Untertitel exakt aufs Audio (Forced Alignment), nicht geschätzt
                try:
                    import ausrichtung as A
                    fest = {i: dict(w) for i, w in enumerate(words) if "zeit_ok" in w}  # bereits ausgerichtet (v2)
                    words, st_ = A.richte_segmente_aus(src_video, words, segs)
                    for i, w0 in fest.items():  # deren Zeiten/Entscheidungen bleiben (2. Lauf verschlechterte sie)
                        words[i] = w0
                    r["_sync"] = (f"force-aligned to the audio with a wav2vec2 CTC model: {st_['ausgerichtet']} of {st_['n']} words, "
                                  f"mean correction {st_['mittel_ms']} ms")
                    log(f"Ausrichtung: {st_['ausgerichtet']}/{st_['n']} Wörter, Korrektur im Mittel {st_['mittel_ms']} ms")
                except Exception as e:  # noqa
                    log(f"Ausrichtung übersprungen: {str(e)[:120]}")
            if c.get("zeit_waechter", True):  # 01.12.: jeden Clip vor dem Render am Ton messen und Versatz beheben
                try:
                    import zeitwaechter as ZW
                    words, r["zeit_waechter"] = ZW.pruefe(src_video, words, segs, log=log)
                except Exception as e:  # noqa
                    log(f"Zeit-Wächter übersprungen: {str(e)[:120]}")
            if c.get("regie", True):  # Kamera folgt der Geschichte: Story-Map + Kameraplan vor dem Schnitt
                rg = regie(src_video, segs, words, m, c, tag, out.stem)
                r["regie"], r["story_map"], r["regie_fehlt"] = rg["shots"], rg["story_map"], rg["fehlt"]
                log(f"Regie: {len(rg['shots'])} Einstellungen – " + " | ".join(
                    f"{s['von']:.0f}-{s['bis']:.0f} {s['einstellung']} ({s['wer'][:30]})" for s in rg["shots"][:8]))
            try:
                R.render_core(src_video, r, rez, out, words, loud)
            except Exception as e:  # noqa
                log(f"Render-Fehler {out.name}: {str(e)[:200]}"); pf = "fehler"; break
            if not c.get("endpruefung", True):
                pf = None; break
            pf = endpruefung(out, segs, words, r, m, c)
            if pf.get("freigabe") or runde >= int(c.get("ueberarbeitungen", 2)) or pf.get("empfehlung") == "verwerfen":
                break
            neu = ueberarbeite(segs, words, loud, pf, r, m, c)
            if not neu:
                break
            runde += 1
            log(f"Überarbeitung {runde}: {pf.get('punkte_gesamt')} P. -> neue Schnitte "
                f"({round(sum(x['bis'] - x['von'] for x in neu['segmente']), 1)} s)")
            segs = neu["segmente"]
            r = dict(r, segmente=segs, hook=neu.get("hook") or r.get("hook"),
                     headline=neu.get("headline", r.get("headline")), ueberarbeitet=runde)
        if pf == "fehler":
            continue
        meta = json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))
        meta["ueberarbeitungen"] = runde
        meta.update(moment=mk, vod=vod_id, flow=v.get("flow"), recycling=recycling, streamer=c.get("name"),
                    erstellt=datetime.datetime.now().isoformat(timespec="minutes"), offset=offset,
                    look=LOOKS.index(next(L for L in LOOKS if L["hl"] == r["stil"]["hl"])), quelle_titel=m.get("titel"),
                    sprache=c.get("sprache", "en"),
                    zusammenfassung=m.get("zusammenfassung", ""), signal=m.get("signal", ""),
                    gutachten=m.get("gutachten", ""), score_planer=m.get("score_planer"), score_gutachter=m.get("score_gutachter"),
                    punkte_gutachter=m.get("punkte_gesamt"), punkte_einzeln_gutachter=m.get("punkte"),
                    quelle_zeitstempel=[[round(x["von"] + offset, 2), round(x["bis"] + offset, 2)] for x in segs])
        out.with_suffix(".json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
        if pf is not None:
            meta["pruefung"], meta["freigabe"] = pf, bool(pf.get("freigabe"))
            meta["punkte"] = pf.get("punkte_gesamt")
            out.with_suffix(".json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
            if not meta["freigabe"]:
                log(f"Endprüfung NICHT bestanden ({pf.get('punkte_gesamt')} P., {pf.get('empfehlung', '?')}): {out.name} – "
                    f"{'; '.join((pf.get('schwaechen') or [])[:2]) or pf.get('grund', '')}")
                # 30.11.: Punkte >= Schwelle, kein K.-o., nicht 'verwerfen' – nur an Prüfung A–E gescheitert ->
                # zur Sichtung (nicht ausgeliefert), Begründung als .txt daneben
                sichtung = ((pf.get("punkte_gesamt") or 0) >= int(c.get("min_punkte_ende", 80)) and not pf.get("ko_liste")
                            and pf.get("empfehlung") != "verwerfen")
                ab = tag / ("_sichtung_70plus" if sichtung else "_verworfen")
                ab.mkdir(exist_ok=True)
                if sichtung:
                    log(f"-> zur Sichtung (nicht ausgeliefert): {ab / out.name}")
                    (ab / (out.stem + "_GRUND.txt")).write_text(
                        f"{pf.get('punkte_gesamt')} Punkte – nur an den Pflichtprüfungen gescheitert, NICHT ausgeliefert.\n\n"
                        + "\n".join(f"{k}: {(pf.get(k) or {}).get('notiz', '')}" for k in "ABCDE" if (pf.get(k) or {}).get("ok") is False)
                        + "\n\nSchwächen:\n- " + "\n- ".join(pf.get("schwaechen") or []), encoding="utf-8")
                for f in (out, out.with_suffix(".json"), out.with_suffix(".ass"), out.with_suffix(".jpg"), out.with_suffix(".txt"),
                          R.spur_pfad(out)):  # .txt (Caption) seit 01.12. mit, sonst fehlt sie in SoloCut
                    if f.exists():
                        os.replace(f, ab / f.name)
                if R.roh_pfad(out).exists():
                    (ab / "_roh").mkdir(exist_ok=True)
                    os.replace(R.roh_pfad(out), ab / "_roh" / out.name)
                archiv([dict(titel=m.get("titel"), datei=out.name, punkte=pf.get("punkte_gesamt"), einzeln=pf.get("punkte"),
                             schwaechen=pf.get("schwaechen"), verbesserungen=pf.get("verbesserungen"),
                             selbstkritik=pf.get("selbstkritik"), zeiten=meta["quelle_zeitstempel"])], c, "endpruefung", vod_id)
                continue
            log(f"Endprüfung bestanden: {pf.get('punkte_gesamt')} Punkte – {out.name}")
        fertig += 1
        s["tage"][heute()] = heute_n(s) + 1
        save_state(s)
    return fertig


def verarbeite(vod, c, s, lokal=None):
    wd = WORK / slug(vod["id"])
    wd.mkdir(parents=True, exist_ok=True)
    s["vods"].setdefault(vod["id"], dict(titel=vod.get("titel"), url=vod.get("url"), status="läuft", datum=heute()))
    save_state(s)
    audio = lokal or lade_ton(vod, wd)
    log(f"Ton da: {audio}")
    lf = wd / "lautheit.json"
    loud = json.loads(lf.read_text()) if lf.exists() else C.loudness(str(audio))
    lf.write_text(json.dumps(loud))
    wf = wd / "woerter.json"
    if wf.exists():
        words = json.loads(wf.read_text(encoding="utf-8"))
    else:
        dauer = len(loud)
        if c.get("voll_sichtung", True) and dauer <= int(c.get("voll_sichtung_max_s", 5 * 3600)):
            # Vollständige Sichtung: ruhige Gespräche können die besten Geschichten enthalten – nichts überspringen
            wins = [(a, min(a + 1200, dauer)) for a in range(0, dauer, 1200)]
            log(f"Vollständige Sichtung: {dauer / 60:.0f} min Stream werden komplett transkribiert …")
        else:  # sehr lange Streams: breite Fenster um die Spitzen (mit Vorgeschichte und Auflösung)
            wins = hype_fenster(loud, n=min(40, max(6, dauer // 300)), breite=240)
            log(f"{len(wins)} breite Fenster (je 4 min) werden transkribiert …")
        words = transkribiere_fenster(audio, wins, c.get("sprache", "en"))
        wf.write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
    pf = wd / "plan.json"
    if pf.exists():
        plan, rez = json.loads(pf.read_text(encoding="utf-8")), {}
        rez = plan.get("_rezept", {})
    else:
        log("Claude plant Momente + Varianten (1 Aufruf) …")
        plan, rez = plane_vod(vod.get("titel", ""), words, loud, c, vod.get("kontext", ""), video=lokal)
        plan["_rezept"] = rez
        pf.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    momente = sorted(plan.get("momente", []), key=lambda m: -(m.get("score") or 0))
    gesamt = 0
    for k, m in enumerate(momente):
        frei = c["clips_pro_tag"] - heute_n(s)
        if frei <= 0:
            log("Tageslimit erreicht."); break
        times = [x for v in m.get("varianten", []) for x in v.get("segmente", [])]
        if not times:
            continue
        a, b = max(0, min(x["von"] for x in times) - 2), max(x["bis"] for x in times) + 2
        mk = f"{slug(vod['id'])}#{k}"
        if vod.get("grenzen"):
            m["grenzen"] = vod["grenzen"]
        s["momente"][mk] = dict(titel=m.get("titel"), score=m.get("score"), vod=vod["id"], url=vod.get("url"), lokal=str(lokal or ""),
                                von=a, bis=b, hook_pool=m.get("hook_pool", []), benutzt=[v.get("hook") for v in m.get("varianten", [])],
                                varianten=m.get("varianten", []), rezept=rez)
        if lokal:
            src, off = pathlib.Path(lokal), 0.0
        else:
            src, off = lade_ausschnitt(vod, a, b, wd / f"m{k:02d}.mp4"), a
        try:  # Untertitel-Qualität: die Clip-Passagen mit dem besten Modell neu hören + KI-Korrektur im Kontext
            words = feinschrift(audio, m, words, c, wd)
        except Exception as e:  # noqa
            log(f"Feinschrift übersprungen: {str(e)[:160]}")
        n = render_moment(src, m, off, [w for w in words if a <= w["s"] <= b], rez, s, c, vod["id"], mk, frei)
        gesamt += n
        log(f"Moment {k + 1}/{len(momente)} „{m.get('titel')}“ (Score {m.get('score')}): {n} Clips")
    s["vods"][vod["id"]]["status"] = "fertig"
    s["vods"][vod["id"]]["clips"] = gesamt
    save_state(s)
    return gesamt


def recycle(c, s, n=10):
    """Neue Varianten aus dem Hook-Vorrat der stärksten Momente – keine Claude-Kosten."""
    gesamt = 0
    for mk, m in sorted(s["momente"].items(), key=lambda kv: -(kv[1].get("score") or 0)):
        if gesamt >= n or heute_n(s) >= c["clips_pro_tag"]:
            break
        frei = [h for h in m.get("hook_pool", []) if h not in m.get("benutzt", [])]
        if not frei or not m.get("varianten"):
            continue
        neu = []
        for i, h in enumerate(frei[:2]):
            base = m["varianten"][i % len(m["varianten"])]
            neu.append(dict(base, hook=h, flow=(base.get("flow") or "v") + "_neu"))
        src = pathlib.Path(m["lokal"]) if m.get("lokal") else WORK / mk.split("#")[0] / f"m{int(mk.split('#')[1]):02d}.mp4"
        if not src.exists():
            continue
        off = 0.0 if m.get("lokal") else m["von"]
        wf = WORK / mk.split("#")[0] / "woerter.json"
        words = json.loads(wf.read_text(encoding="utf-8")) if wf.exists() else []
        got = render_moment(src, dict(m, varianten=neu), off, [w for w in words if m["von"] <= w["s"] <= m["bis"]],
                            m.get("rezept", {}), s, c, m["vod"], mk, n - gesamt, recycling=True)
        m.setdefault("benutzt", []).extend(x["hook"] for x in neu)
        save_state(s)
        gesamt += got
        log(f"Recycling „{m.get('titel')}“: {got} neue Varianten")
    return gesamt


# ------------------------------------------------------------------ Signal 1: Community-Clips (Zuschauer haben schon geclippt)
def community_clips(c, s, n=8, min_views=300):
    """Die meistgesehenen Twitch-Clips der letzten 24 h / 7 Tage, die wir noch nicht verarbeitet haben.
    Das stärkste Signal überhaupt: echte Zuschauer haben den Moment schon für clip-würdig gehalten."""
    import yt_dlp
    name = c.get("name", "").strip().lstrip("@")
    if not name:
        return []
    gesehen = set(s.setdefault("community", {}).keys())
    out = []
    for rng in ("24hr", "7d"):
        try:
            with yt_dlp.YoutubeDL(dict(extract_flat=True, playlistend=25, quiet=True, no_warnings=True)) as y:
                info = y.extract_info(f"https://www.twitch.tv/{name}/clips?filter=clips&range={rng}", download=False)
        except Exception as e:  # noqa
            log(f"Twitch-Clips nicht lesbar ({rng}): {str(e)[:120]}"); continue
        for e in info.get("entries") or []:
            if not e or str(e.get("id")) in gesehen or any(x["id"] == str(e.get("id")) for x in out):
                continue
            kanal = str(e.get("channel") or e.get("uploader_id") or e.get("uploader") or "").lower().lstrip("@")
            if c.get("nur_eigener_streamer", True) and kanal and kanal.replace(" ", "") != name.lower():
                continue  # nie Material eines anderen Kanals als Material des eigenen Streamers behandeln
            if (e.get("view_count") or 0) >= min_views and (e.get("duration") or 0) <= 62:
                out.append(dict(id=str(e["id"]), titel=e.get("title", ""), views=e.get("view_count") or 0,
                                dauer=e.get("duration") or 30, url=e.get("url"), zeitraum=rng))
    out.sort(key=lambda x: -x["views"])
    return out[:n]


def verarbeite_community(c, s, clips):
    """Lädt die Zuschauer-Clips, hängt sie zu einem Video zusammen und gibt es wie einen Stream in die Fabrik."""
    import yt_dlp
    if not clips:
        return 0
    wd = WORK / ("cc-" + datetime.datetime.now().strftime("%Y%m%d-%H%M"))
    wd.mkdir(parents=True, exist_ok=True)
    teile, idx, t, grenzen = [], [], 0.0, []
    for k, cl in enumerate(clips):
        f = wd / f"c{k:02d}.mp4"
        try:
            with yt_dlp.YoutubeDL(dict(format="best[height<=1080]/best", outtmpl=str(f), quiet=True, no_warnings=True,
                                       noprogress=True)) as y:
                y.download([cl["url"]])
        except Exception as e:  # noqa
            log(f"Clip-Download fehlgeschlagen: {cl['titel'][:40]} ({str(e)[:80]})"); continue
        if not f.exists():
            continue
        d = C.duration(str(f))
        teile.append(f)
        grenzen.append((round(t, 2), round(t + d, 2)))
        idx.append(f"[{t:.0f}-{t + d:.0f}s] viewer clip \"{cl['titel']}\" - {cl['views']:,} views on Twitch ({cl['zeitraum']})")
        t += d
        s["community"][cl["id"]] = dict(titel=cl["titel"], views=cl["views"], datum=heute())
    if not teile:
        return 0
    ziel = wd / "zusammen.mp4"
    args = [C.FFMPEG, "-y", "-v", "error"]
    for f in teile:
        args += ["-i", str(f)]
    fc = "".join(f"[{i}:v]scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,fps=30,setsar=1[v{i}];"
                 f"[{i}:a]aformat=sample_rates=48000:channel_layouts=stereo[a{i}];" for i in range(len(teile)))
    fc += "".join(f"[v{i}][a{i}]" for i in range(len(teile))) + f"concat=n={len(teile)}:v=1:a=1[v][a]"
    log(f"{len(teile)} Zuschauer-Clips werden zusammengefügt …")
    subprocess.run(args + ["-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "veryfast",
                           "-crf", "18", "-c:a", "aac", "-b:a", "192k", str(ziel)], check=True)
    for f in teile:
        f.unlink(missing_ok=True)
    save_state(s)
    kontext = ("\nSIGNAL - COMMUNITY CLIPS: this footage is a compilation of the streamer's MOST-VIEWED viewer clips. "
               "Each one is a candidate, NOT automatically good: use only clips that pass all quality rules "
               "(1 moment per clip, never mix two clips in one variant). Viewer clips are hard-cut at their start/end: if the story "
               "is cut off by the clip boundary (sentence continues, no resolution), do NOT use it. The viewer titles hint at "
               "what is funny:\n"
               + "\n".join(idx) + "\n")
    vod = dict(id=wd.name, titel=f"Top viewer clips {heute()}", url="", kontext=kontext, grenzen=grenzen)
    return verarbeite(vod, c, s, lokal=ziel)


# ------------------------------------------------------------------ Studio: einen Clip ohne KI nachbearbeiten
def bearbeite(clip, aend):
    """aend: hook, caption, start (s, +/- am Anfang), ende (s, +/- am Ende), look (0-4), headline (bool), neu (bool = neue Datei)."""
    clip = pathlib.Path(clip).resolve()
    meta = json.loads(clip.with_suffix(".json").read_text(encoding="utf-8"))
    src = pathlib.Path(meta["quelle"])
    if not src.exists():
        raise SystemExit("Quellmaterial nicht mehr vorhanden – Bearbeiten nicht möglich.")
    off = float(meta.get("offset") or 0)
    mk = meta.get("moment", "")
    wf = arbeitsordner(meta) / "woerter.json"
    words_abs = json.loads(wf.read_text(encoding="utf-8")) if wf.exists() else []
    korr = aend.get("woerter") or {}
    spur_f = R.spur_pfad(clip)
    if spur_f.exists() and not korr:
        # Untertitel-Spur (Editor oder letzter Render) ist maßgeblich: genau diese Wörter/Zeiten/Entscheidungen rendern.
        # Zeiten sind bereits Sekunden des Quellvideos -> kein Offset, keine neue Ausrichtung (die Spur ist ausgerichtet
        # bzw. von Hand gesetzt).
        spur = json.loads(spur_f.read_text(encoding="utf-8"))
        words_abs = None
        words = [dict(id=w["id"], w=w["w"], s=float(w["s"]), e=float(w["e"]), an=bool(w.get("an", True)),
                      quelle=w.get("quelle"), unsicher=w.get("unsicher"), zeit_ok=w.get("zeit_ok"),
                      alternativ=w.get("alternativ"), p=w.get("p")) for w in spur["woerter"] if str(w.get("w", "")).strip()]
        words.sort(key=lambda w: w["s"])
        log(f"Untertitel-Spur v{spur.get('version')}: {len(words)} Wörter ({sum(1 for w in words if w['an'])} angezeigt, "
            f"{sum(1 for w in words if w.get('quelle') == 'manuell')} manuell)")
    if korr and words_abs:  # Untertitel von Hand korrigiert: {Index: neues Wort}, "" = Wort löschen
        for k, v in korr.items():
            i = int(k)
            if 0 <= i < len(words_abs):
                words_abs[i]["w"] = str(v).strip()
        words_abs = [w for w in words_abs if w["w"]]
        wf.write_text(json.dumps(words_abs, ensure_ascii=False), encoding="utf-8")  # gilt auch für die anderen Varianten
        log(f"{len(korr)} Untertitel-Wörter korrigiert")
    if words_abs is not None:
        words = [dict(w, s=w["s"] - off, e=w["e"] - off) for w in words_abs]
    segs = [dict(x) for x in meta["segmente"]]
    dur = C.duration(str(src))
    segs[0]["von"] = round(min(max(0.0, segs[0]["von"] - float(aend.get("start") or 0)), segs[0]["bis"] - 0.8), 2)
    segs[-1]["bis"] = round(max(min(dur, segs[-1]["bis"] + float(aend.get("ende") or 0)), segs[-1]["von"] + 0.8), 2)
    if words_abs is None and not aend.get("start") and not aend.get("ende"):
        # Von Hand eingefügte/verschobene Wörter am Rand dürfen beim Export nicht herausfallen (29.11.:
        # 'Leben ist hart' am Ende fehlte, weil das letzte Stück neu auf 152,63 s statt 153,53 s endete):
        # Clip-Rand so weit verlängern, dass jedes angezeigte manuelle Wort ganz drin ist (max. 3 s).
        for w in spur["woerter"]:
            if not w.get("an", True) or not R.ist_manuell(w):
                continue
            s_, e_ = float(w["s"]), float(w["e"])
            if s_ >= segs[-1]["von"] and e_ > segs[-1]["bis"] and e_ - segs[-1]["bis"] <= 3:
                segs[-1]["bis"] = round(min(dur, e_ + 0.2), 3)
            if e_ <= segs[0]["bis"] and s_ < segs[0]["von"] and segs[0]["von"] - s_ <= 3:
                segs[0]["von"] = round(max(0.0, s_ - 0.15), 3)
    look =int(aend["look"]) if str(aend.get("look", "")).strip() != "" else int(meta.get("look") or 0)
    stil = look_fuer(look, meta.get("sprache", "en"))
    if aend.get("headline") is False:
        stil["headline"] = False
    r = {k: v for k, v in meta.items() if k not in ("stuecke", "laenge", "quelle")}
    r.update(segmente=segs, stil=stil, hook=(aend.get("hook") or meta.get("hook", "")).strip())
    if aend.get("caption") is not None:
        cap = aend["caption"].strip()
        r["caption"], r["hashtags"] = cap, []
    ziel = clip.with_name(clip.stem + "_v2.mp4") if aend.get("neu") else clip.with_name("_tmp_" + clip.name)
    R.render_core(src, r, meta.get("rezept") or {}, ziel, words, C.loudness(str(src)))
    m2 = json.loads(ziel.with_suffix(".json").read_text(encoding="utf-8"))
    m2.update(look=look, bearbeitet=datetime.datetime.now().isoformat(timespec="minutes"))
    ziel.with_suffix(".json").write_text(json.dumps(m2, ensure_ascii=False, indent=1), encoding="utf-8")
    if not aend.get("neu"):
        for ext in (".mp4", ".json", ".txt", ".jpg", ".untertitel.json"):
            t = ziel.with_suffix(ext)
            if t.exists():
                os.replace(t, clip.with_suffix(ext))
    log("FERTIG: bearbeitet")


def arbeitsordner(meta):
    """Arbeitsordner (woerter.json) eines Clips: aus 'moment' (<ordner>#k) oder 'vod' (Nachtlauf/Einzel-Render)."""
    for k in (str(meta.get("moment", "")).split("#")[0], str(meta.get("vod", ""))):
        if k and (WORK / k / "woerter.json").exists():
            return WORK / k
    q = pathlib.Path(str(meta.get("quelle") or "")).parent  # Sichtungs-/Liefer-Clips: Arbeitsordner = Ordner der Quelle
    if str(meta.get("quelle") or "") and (q / "woerter.json").exists():
        return q
    return WORK / str(meta.get("moment", "")).split("#")[0]


def spur_anlegen(clip):
    """Für ältere Clips ohne Untertitel-Spur: Wörter der Clip-Stücke aus woerter.json, am Audio ausgerichtet."""
    import ausrichtung as A
    clip = pathlib.Path(clip).resolve()
    meta = json.loads(clip.with_suffix(".json").read_text(encoding="utf-8"))
    src = pathlib.Path(meta["quelle"])
    off = float(meta.get("offset") or 0)
    wf = arbeitsordner(meta) / "woerter.json"
    words = [dict(w, s=w["s"] - off, e=w["e"] - off) for w in json.loads(wf.read_text(encoding="utf-8"))]
    pieces = [tuple(x) for x in meta["stuecke"]]
    words, st = A.richte_segmente_aus(src, words, [dict(von=a, bis=b) for a, b in pieces])
    starts = [sum(b - a for a, b in pieces[:k]) for k in range(len(pieces))]
    st_ = meta.get("stil") or {}
    spur = R.schreibe_spur(clip, words, pieces, starts, sum(b - a for a, b in pieces), int(st_.get("wpg") or 3),
                           st_.get("hl") or "#22c55e", [], meta.get("highlight") or ())
    log(f"Spur angelegt: {len(spur['woerter'])} Wörter, Ausrichtung {st}")
    return spur


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("modus", choices=["scan", "lokal", "recycle", "clips", "edit", "moment", "spur"])
    ap.add_argument("--von", type=float, default=0)
    ap.add_argument("--bis", type=float, default=0)
    ap.add_argument("datei", nargs="?")
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--json", default="{}")
    ap.add_argument("--kontext", default="", help="Textdatei mit Zusatz-Signalen (z. B. Chat-Explosionen)")
    ap.add_argument("--titel", default="")
    ap.add_argument("--prio", action="store_true", help="Live-Material: darf das Tageslimit um bis zu 15 Clips überschreiten")
    a = ap.parse_args()
    if a.modus == "edit":
        return bearbeite(a.datei, json.loads(a.json))
    if a.modus == "spur":
        return spur_anlegen(a.datei)
    c, s = cfg(), state()
    s.setdefault("tage", {}); s.setdefault("momente", {}); s.setdefault("vods", {}); s.setdefault("community", {})
    if a.modus == "moment":  # gezielt EINEN Moment clippen (z. B. aus der Stream-Suche)
        src = pathlib.Path(a.datei).resolve()
        von = max(0.0, a.von - 12)
        ziel = WORK / "momente" / f"{src.stem}_{int(a.von)}.mp4"
        ziel.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([C.FFMPEG, "-v", "error", "-y", "-ss", f"{von:.1f}", "-i", str(src), "-t", f"{a.bis + 12 - von:.1f}",
                        "-c", "copy", str(ziel)], check=True)
        c = dict(c, momente=1, clips_pro_tag=heute_n(s) + c.get("varianten", 5))  # Handauswahl zählt nicht gegen das Tageslimit
        k = (pathlib.Path(a.kontext).read_text(encoding="utf-8") if a.kontext and pathlib.Path(a.kontext).exists() else "")
        k += (f"\nTHE USER HAND-PICKED THIS MOMENT (around second {a.von - von:.0f}-{a.bis - von:.0f} of the footage). "
              "Build exactly 1 moment from it, even if you would rate it lower.\n")
        n = verarbeite(dict(id="lokal-" + ziel.stem, titel=a.titel or src.stem, url="", kontext=k), c, s, lokal=ziel)
        log(f"FERTIG: {n} neue Clips · heute gesamt {heute_n(s)}/{c['clips_pro_tag']}")
        return
    if a.modus == "clips":
        n = verarbeite_community(c, s, community_clips(c, s, a.n))
        log(f"FERTIG: {n} neue Clips · heute gesamt {heute_n(s)}/{c['clips_pro_tag']}")
        return
    if a.prio:
        c["clips_pro_tag"] = max(c["clips_pro_tag"], heute_n(s) + 15)
    if a.modus == "lokal":
        p = pathlib.Path(a.datei).resolve()
        vod = dict(id="lokal-" + p.stem, titel=a.titel or p.stem, url="",
                   kontext=pathlib.Path(a.kontext).read_text(encoding="utf-8") if a.kontext and pathlib.Path(a.kontext).exists() else "")
        n = verarbeite(vod, c, s, lokal=p)
    elif a.modus == "recycle":
        n = recycle(c, s, a.n)
    else:
        if not c.get("name") and not c.get("kanaele"):
            log("Noch kein Streamer eingetragen – nichts zu tun."); return
        n = 0
        if c.get("community_clips", True):
            try:
                n += verarbeite_community(c, s, community_clips(c, s, 8))
            except Exception as e:  # noqa
                log(f"Community-Clips: Fehler {str(e)[:200]}")
        for vod in neue_vods(c, s):
            if heute_n(s) >= c["clips_pro_tag"]:
                break
            log(f"Neuer Stream: {vod['titel']} ({vod['url']})")
            try:
                n += verarbeite(vod, c, s)
            except Exception as e:  # noqa
                s["vods"].setdefault(vod["id"], {})["status"] = "fehler: " + str(e)[:150]; save_state(s)
                log(f"Fehler bei {vod['id']}: {str(e)[:200]}")
        if heute_n(s) < c["clips_pro_tag"]:
            n += recycle(c, s, min(10, c["clips_pro_tag"] - heute_n(s)))
    log(f"FERTIG: {n} neue Clips · heute gesamt {heute_n(s)}/{c['clips_pro_tag']}")


if __name__ == "__main__":
    sys.exit(main())
