# -*- coding: utf-8 -*-
"""Reel-Engine v2: aus einem langen Video wenige, starke Reels mit Story-Schnitt.

Ablauf:
  plane    -> Claude (headless) liest Transkript + Lautheits-Ausschläge und baut einen Schnittplan
              (Cold Open, Kontext, Pointe, Reaktion; mehrere Momente zu einer Story) -> schnittplan.json
  rendere  -> 9:16 Vollbild mit Gesichts-Tracking, Jump-Cuts (Pausen raus), Punch-in-Zooms,
              Wort-für-Wort-Untertitel mit Hervorhebung, Headline, Fortschrittsbalken, Lautheit -14 LUFS
  auto     -> plane + rendere alle Reels mit Score >= --min

Nur für Material, das genutzt werden DARF (Kampagne mit Freigabe / eigenes Material).

  python reel.py auto input\\video.mp4 --anzahl 2 --kampagne <id>
  python reel.py plane input\\video.mp4
  python reel.py rendere input\\video.mp4 --nr 1
"""
import argparse, datetime, json, os, re, statistics, subprocess, sys, pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import clipper as C  # noqa: E402  (FFMPEG, transcribe, loudness, duration, outdir, ass_time)
import kamera as K  # noqa: E402  (SoloCut: Kameramann, Titelbild, Qualitätsprüfung)
import schrift as S  # noqa: E402  (mitgelieferte Schrift Anton, assets/fonts)

ROOT = C.ROOT
import ki  # noqa: E402  (Community: austauschbare KI, siehe tools/ki.py)
CLAUDE = ki.CLAUDE
W, H, FPS = 1080, 1920, 30
CAM_H = 640  # Gaming-Layout: Höhe der Facecam oben
EMPH = re.compile(r"(\$?\d[\d,.]*k?|\b(no way|oh my god|omg|what|wtf|insane|crazy|never|won|lost|free|first|last|million|"
                  r"why|how|stop|wait|look|real|fake|banned|world|record|biggest|best|worst)\b|!)", re.I)


# ------------------------------------------------------------------ Signale
def lautheit(video, d):
    f = d / "lautheit.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    vals = C.loudness(video)
    f.write_text(json.dumps(vals), encoding="utf-8")
    return vals


def moment_karte(words, loud):
    """Transkript in Zeilen mit Zeitstempeln + Markern für Lautheits-Ausschläge (Schreie, Lachen, Hype)."""
    base = statistics.median(loud) if loud else -30
    lines, cur = [], []

    def flush():
        if not cur:
            return
        s, e = cur[0]["s"], cur[-1]["e"]
        seg = loud[int(s):int(e) + 1] or [base]
        peak = max(seg) - base
        mark = f"  [LAUT +{peak:.0f}dB]" if peak >= 9 else ""
        lines.append(f"[{s:7.2f}-{e:7.2f}] " + " ".join(w["w"] for w in cur) + mark)
        cur.clear()

    for i, w in enumerate(words):
        if cur and (w["s"] - cur[-1]["e"] > 0.8):
            gap_s, gap_e = cur[-1]["e"], w["s"]
            flush()
            seg = loud[int(gap_s):int(gap_e) + 1]
            if seg and max(seg) - base >= 9 and gap_e - gap_s >= 1.0:
                lines.append(f"[{gap_s:7.2f}-{gap_e:7.2f}] (keine Worte, aber LAUT +{max(seg) - base:.0f}dB: Schrei/Lachen/Reaktion?)")
        cur.append(w)
        if w["w"].endswith((".", "?", "!")) or len(cur) >= 14:
            flush()
    flush()
    return "\n".join(lines)


# ------------------------------------------------------------------ Planung (Claude als Cutter)
EDITOR_PROMPT = """You are a top short-form video editor (TikTok / YouTube Shorts / Instagram Reels) for a clip channel.
Today: {today}. Your job: turn this stream footage into {anzahl} (or FEWER) reels with VERY high viral potential.
Quality over quantity: it is better to return 1 great reel than 3 average ones. If nothing is strong, return an empty list.

WHAT WORKS (be strict):
- Funny, absurd, unexpected or truly unique moments. Real emotion (shock, hype, laughing, awkwardness).
- A random viewer who does NOT know the streamer or the platform must instantly understand and care.
- SECOND 0-1 decides everything: open with the strongest line / reaction / most absurd image (cold open), NO intro, no "so", no greetings.
- Then the shortest possible context, then the payoff, end on a reaction or a line that loops back to the start.
- You may combine 2-6 segments from different parts of the footage into ONE coherent story (one topic). Cut out filler words,
  repetitions ("bro bro", "chat chat"), dead air and slow parts by splitting segments. Never change the meaning of what was said.
- Total length 15-35 seconds (ideal 20-28). Each segment >= 1.0 s. Use the timestamps exactly (start a segment at a line/word
  start, end it at a line end). The cold open may repeat a moment that appears again later in the reel.
- Headline (hook): English, max 7 words, creates a curiosity gap, understandable without knowing anyone, no lies,
  no ALL-CAPS spam, max 1 emoji. Example style: "He had no idea he just won $10,000".
- Caption: English, 1-2 short sentences + question to drive comments; hashtags 4-6 (include required campaign tags).
- Score 1-10 = honest chance to stop a random scroller AND keep them to the end. 8+ only if you would bet on it.

CAMPAIGN RULES (must be followed, otherwise the reel is worthless - they ALWAYS beat the style recipe): {regeln}

STYLE RECIPE from our analysis of what is going viral RIGHT NOW (apply it where the footage allows; never mislead viewers,
never invent events that did not happen in the footage):
{stil}

FOOTAGE ({dauer:.0f} s). Format: [start-end] words. [LAUT +XdB] = loud spike (scream, laugh, hype).
{karte}

Answer ONLY with JSON (no markdown, no text before/after):
{{"reels":[{{"titel":"short internal name","hook":"…","segmente":[{{"von":12.34,"bis":15.10,"rolle":"cold_open|kontext|pointe|reaktion|loop"}}],
"caption":"…","hashtags":["#…"],"score":8,"warum":"1-2 sentences in German: why this works for random viewers",
"risiko":"German: what could make it flop or break campaign rules"}}]}}"""


# Token-Sparmodus (gemessen 28.11.: ~25.000 -> ~1.700 Token Grundlast je Aufruf, Kosten -86 %): eigenes kurzes
# Systemprompt statt des Claude-Code-Agentenprompts, keine Projekt-/Memory-Dateien, nur das Read-Werkzeug (für Bilder).
SCHLANK = ["--system-prompt", "You are a precise expert analyst for short-form video editing. Follow the user's instructions "
           "exactly. When asked for JSON, answer only with valid JSON. Use the Read tool to look at image files when told to.",
           "--setting-sources", "user", "--tools", "Read", "--allowedTools", "Read"]


def claude_cmd():
    return ki.befehl(system=SCHLANK[1], claude_zusatz=SCHLANK[2:])


def claude_json(prompt, timeout=1200, cwd=None):
    return ki.json_antwort(prompt, timeout=timeout, cwd=cwd, system=SCHLANK[1], claude_zusatz=SCHLANK[2:])


def kampagnen_regeln(kid):
    if not kid:
        return "none given - keep it brand-safe, no other brand logos, English only."
    d = json.loads((ROOT / "dashboard" / "data.json").read_text(encoding="utf-8"))
    c = next((c for c in d.get("campaigns", []) if c.get("id") == kid), None)
    return f"{c.get('name')}: {c.get('regeln', '')}" if c else "unknown campaign"


STIL_DIR = ROOT / "dashboard" / "stil"


def stil_profil(video, kampagne=None):
    """Passendstes Stil-Profil (dashboard/stil/*.json): Begriff kommt in Kampagnenname/Dateiname vor, sonst das neueste."""
    profs = []
    for f in STIL_DIR.glob("*.json"):
        if f.name == "radar.json":
            continue
        try:
            profs.append(json.loads(f.read_text(encoding="utf-8")))
        except ValueError:
            pass
    if not profs:
        return None
    text = (pathlib.Path(video).stem + " " + kampagnen_regeln(kampagne)).lower()
    passend = [p for p in profs if any(t and t in text for t in re.split(r"\W+", p.get("begriff", "").lower()))]
    return max(passend or profs, key=lambda p: p.get("zeit", ""))


def stil_text(p):
    if not p:
        return "none yet - use the rules above."
    r = p.get("rezept", {})
    return (f"(analysed {p.get('zeit')}, topic '{p.get('begriff')}')\n- {r.get('editor_hinweise', '')}\n"
            f"- target length {r.get('laenge_s')} s, picture change every ~{r.get('schnitt_alle_s')} s\n"
            f"- headline formulas that work now: {' | '.join(p.get('titel_formeln', [])[:5])}\n"
            f"- hashtags that work now: {' '.join(p.get('hashtags', [])[:10])}")


def plane(video, anzahl=2, kampagne=None):
    d = C.outdir(video)
    words = C.transcribe(video, d)
    loud = lautheit(video, d)
    dur = C.duration(video)
    prof = stil_profil(video, kampagne)
    prompt = EDITOR_PROMPT.format(today=datetime.date.today().isoformat(), anzahl=anzahl, regeln=kampagnen_regeln(kampagne),
                                  dauer=dur, karte=moment_karte(words, loud), stil=stil_text(prof))
    plan = claude_json(prompt)
    reels = []
    for r in plan.get("reels", []) or []:
        segs = []
        for s in r.get("segmente", []) or []:
            try:
                a, b = max(0.0, float(s["von"])), min(dur, float(s["bis"]))
            except (KeyError, TypeError, ValueError):
                continue
            if b - a >= 0.6:
                segs.append(dict(von=round(a, 2), bis=round(b, 2), rolle=str(s.get("rolle", ""))[:20]))
        if not segs:
            continue
        r["segmente"] = segs
        r["score"] = max(1, min(10, int(r.get("score", 5) or 5)))
        r["kampagne"] = kampagne
        reels.append(r)
    reels.sort(key=lambda r: -r["score"])
    out = dict(video=str(video), erstellt=datetime.datetime.now().isoformat(timespec="seconds"), reels=reels,
               stil=(prof or {}).get("key"), rezept=(prof or {}).get("rezept", {}))
    (d / "schnittplan.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    for i, r in enumerate(reels, 1):
        L = sum(s["bis"] - s["von"] for s in r["segmente"])
        print(f"{i}. [{r['score']}/10] {r.get('hook')}  ({len(r['segmente'])} Segmente, {L:.0f}s)  {r.get('warum', '')}")
    return out


# ------------------------------------------------------------------ Rendern
def stuecke(words, loud, von, bis, gap=0.45, pad=0.10):
    """Segment in sprechende Stücke teilen: stille Pausen raus (Jump-Cuts), laute Reaktionen bleiben."""
    base = statistics.median(loud) if loud else -30
    ws = [w for w in words if w["e"] > von and w["s"] < bis]
    if not ws:
        return [(von, bis)]
    out, s = [], max(von, ws[0]["s"] - pad) if ws[0]["s"] - von > 0.4 else von
    for a, b in zip(ws, ws[1:]):
        g0, g1 = a["e"], b["s"]
        seg = loud[int(g0):int(g1) + 1]
        laut = seg and max(seg) - base >= 8
        if g1 - g0 > gap and not laut:
            out.append((s, min(bis, g0 + pad)))
            s = max(von, g1 - pad)
    end = min(bis, ws[-1]["e"] + 0.35) if bis - ws[-1]["e"] > 0.8 else bis
    out.append((s, end))
    return [(round(a, 3), round(b, 3)) for a, b in out if b - a >= 0.25]


def rms_kurve(video):
    """Pegel des echten Audios in 10-ms-Schritten (dB) – Grundlage für saubere Schnittpunkte."""
    import numpy as np
    p = subprocess.run([C.FFMPEG, "-v", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                       capture_output=True)
    x = np.frombuffer(p.stdout, dtype=np.float32)
    n = len(x) // 160
    return 20 * np.log10(np.sqrt((x[:n * 160].reshape(n, 160) ** 2).mean(1) + 1e-10)) if n else np.zeros(1)


HANDLE_VOR, HANDLE_NACH = 0.12, 0.18   # Mindest-Luft vor dem ersten / nach dem letzten Laut eines Wortes


def saubere_grenzen(pieces, words, rms):
    """Schnittpunkte nie in einem Wort: (1) Grenze, die in einem (ausgerichteten) Wort liegt, vor bzw. hinter das Wort legen,
    (2) Handle vor/nach dem Wort, (3) im erlaubten Fenster den leisesten 10-ms-Punkt des echten Audios wählen.
    Nur echte Schnitte werden verschoben; durchlaufender Ton (Regie-Bildwechsel) wird an eine Wortlücke gelegt."""
    import numpy as np
    ws = sorted(words, key=lambda w: w["s"])
    R = len(rms)
    ruhe = float(np.percentile(rms, 30)) if R else -60  # "Ruhe" = Pegel der leisesten 30 % (Straßengeräusch-Boden)

    def leise(lo, hi):
        i0, i1 = max(0, int(lo * 100)), min(R - 1, int(hi * 100))
        if i1 <= i0:
            return (lo + hi) / 2
        return (i0 + int(np.argmin(rms[i0:i1 + 1]))) / 100

    def in_wort(t):
        return next((w for w in ws if w["s"] - 0.02 < t < w["e"] + 0.02), None)
    out = [list(p) for p in pieces]
    for k in range(len(out)):
        a, b = out[k]
        durch_vor = k > 0 and abs(out[k - 1][1] - a) < 0.01
        durch_nach = k + 1 < len(out) and abs(out[k + 1][0] - b) < 0.01
        if not durch_vor:  # Start
            w = in_wort(a)
            if w:
                a = w["s"]
            vor = [x["e"] for x in ws if x["e"] <= a - 0.01]
            nxt = [x["s"] for x in ws if x["s"] >= a - 0.02]
            lo = max(a - HANDLE_VOR - 0.12, (max(vor) + 0.02) if vor else 0.0)
            hi = min(a - HANDLE_VOR + 0.02, (min(nxt) - HANDLE_VOR) if nxt else a)
            a = leise(lo, hi) if hi > lo else max(lo, a - HANDLE_VOR)
        if not durch_nach:  # Ende
            w = in_wort(b)
            if w:
                b = w["e"]
            nach = [x["s"] for x in ws if x["s"] >= b + 0.01]
            vor = [x["e"] for x in ws if x["e"] <= b + 0.02]
            lo = max(b + HANDLE_NACH - 0.02, (max(vor) + HANDLE_NACH) if vor else b)
            hi = min(b + HANDLE_NACH + 0.15, (min(nach) - 0.03) if nach else b + 0.4)
            b = leise(lo, hi) if hi > lo else min(b + HANDLE_NACH, (min(nach) - 0.03) if nach else b + HANDLE_NACH)
        else:  # Bildwechsel bei durchlaufendem Ton: in die nächste Wortlücke legen
            w = in_wort(b)
            if w:
                b = w["e"] + 0.01 if w["e"] - b < b - w["s"] else w["s"] - 0.01
            out[k + 1][0] = b
        # Akustik-Kontrolle: liegt an der Kante noch Sprache (auch Wörter, die Whisper nicht erkannt hat), bis zur
        # nächsten echten Ruhe ausweichen – lieber einen Moment mehr stehen lassen als eine Silbe abschneiden
        if not durch_vor and a * 100 < R and rms[int(a * 100)] > ruhe + 4:
            for t in np.arange(a, max(0.0, a - 1.5), -0.01):
                if np.mean(rms[max(0, int(t * 100) - 3):int(t * 100) + 2]) < ruhe:
                    a = max(0.0, t - 0.03); break
        if not durch_nach and b * 100 < R and rms[int(b * 100)] > ruhe + 4:
            nach = [x["s"] for x in ws if x["s"] >= b + 0.01]
            grenze = min(b + 1.0, (min(nach) - 0.03) if nach else b + 1.0)
            for t in np.arange(b, grenze, 0.01):
                if np.mean(rms[int(t * 100):int(t * 100) + 5]) < ruhe:
                    b = t + 0.03; break
        out[k] = [round(max(a, 0.0), 3), round(b, 3)]
    for k in range(1, len(out)):  # keine Überlappung (sonst doppelte Silben)
        if out[k][0] < out[k - 1][1] and abs(out[k][0] - out[k - 1][1]) > 0.01:
            m = (out[k][0] + out[k - 1][1]) / 2
            out[k - 1][1] = out[k][0] = round(m, 3)
    return [tuple(p) for p in out if p[1] - p[0] >= 0.2]


def schnitt_bericht(pieces, words, rms):
    """Für die Endprüfung: jeder echte Schnitt mit letztem Wort davor, erstem danach und Pegel an der Schnittkante."""
    import numpy as np
    med = float(np.median(rms)) if len(rms) else -40
    rep, off = [], 0.0
    for k, (a, b) in enumerate(pieces):
        if k + 1 < len(pieces) and abs(pieces[k + 1][0] - b) > 0.01:
            vor = [w for w in words if a <= w["s"] < b]
            nach = [w for w in words if pieces[k + 1][0] <= w["s"] < pieces[k + 1][1]]
            pe = float(rms[min(len(rms) - 1, int(b * 100))]) if len(rms) else 0
            pa = float(rms[min(len(rms) - 1, int(pieces[k + 1][0] * 100))]) if len(rms) else 0
            rep.append(dict(zeit=round(off + b - a, 1), vor=vor[-1]["w"] if vor else "", nach=nach[0]["w"] if nach else "",
                            pegel_ende_db=round(pe - med, 1), pegel_start_db=round(pa - med, 1)))
        off += b - a
    return rep


def av_versatz(out):
    """Audio-/Video-Synchronität der EXPORTDATEI: Startzeit- und Längenunterschied der Streams (Sekunden)."""
    p = subprocess.run([C.FFPROBE, "-v", "error", "-show_entries", "stream=codec_type,start_time,duration", "-of", "json",
                        str(out)], capture_output=True, text=True)
    try:
        st = {s["codec_type"]: s for s in json.loads(p.stdout)["streams"]}
        v, a = st["video"], st["audio"]
        # Start-Versatz + Längenunterschied (eine Drift über die Schnitte zeigt sich als Längenunterschied);
        # 1 AAC-Frame (21 ms) Rundung am Ende ist normal
        return round(max(abs(float(v.get("start_time", 0)) - float(a.get("start_time", 0))),
                         max(0.0, abs(float(v.get("duration", 0)) - float(a.get("duration", 0))) - 0.025)), 3)
    except Exception:  # noqa
        return None


_CASC = None


def gesichter(video, s, e, n=12):
    """Hauptgesicht + evtl. zweites Gesicht (z. B. Fan im Handy/Call), normiert: dict(main=(cx,cy,fw), second=… oder None).
    SoloCut: Hauptgesicht = das BESTÄNDIGSTE Gesicht (in den meisten Bildern an derselben Stelle), nicht das größte -
    so gewinnen Bildschirme, Poster oder Deko, die einmal wie ein Gesicht aussehen, nie gegen die echte Person."""
    import cv2
    cap = cv2.VideoCapture(str(video))
    alle, frames = [], 0
    for k in range(n):
        t = s + (e - s) * (k + 0.5) / n
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, fr = cap.read()
        if not ok:
            continue
        frames += 1
        h0, w0 = fr.shape[:2]
        hh = h0 * 640 / w0
        klein = cv2.resize(fr, (640, int(hh)))
        g = cv2.cvtColor(klein, cv2.COLOR_BGR2GRAY)
        for f in K.gesichter_im_bild(g, farbe=klein):
            alle.append(((f[0] + f[2] / 2) / 640, (f[1] + f[3] / 2) / hh, f[2] / 640, k))
    cap.release()
    if not alle:
        return None
    med = lambda L: tuple(statistics.median(v[i] for v in L) for i in range(3))  # noqa: E731
    cluster = []
    for p in alle:  # Gruppen gleicher Position und ähnlicher Größe über die Bilder
        cl = [q for q in alle if abs(q[0] - p[0]) < 0.07 and abs(q[1] - p[1]) < 0.12 and 0.6 < q[2] / p[2] < 1.65]
        nk = len({q[3] for q in cl})
        # Deko/Poster stehen pixelgenau still, echte Gesichter wackeln immer ein wenig
        lebendig = nk < 3 or statistics.pstdev(q[0] for q in cl) + statistics.pstdev(q[2] for q in cl) > 0.002
        cluster.append((nk * (1.0 if lebendig else 0.4), statistics.median(q[2] for q in cl), cl, lebendig))
    cluster.sort(key=lambda c: (-c[0], -c[1]))
    haupt = cluster[0]
    m = med(haupt[2])
    zweit = None
    for nk, _, cl, lebendig in cluster[1:]:
        c = med(cl)
        if lebendig and abs(c[0] - m[0]) > m[2] * 0.9 and c[2] >= m[2] * 0.15 and nk >= max(3, frames * 0.5):
            zweit = c
            break
    return dict(main=m, second=zweit)


def facecam(video, s, e, n=12):
    """Erkennt eine Facecam (Gaming-Stream): ein KLEINES Gesicht, das über viele Bilder an derselben Stelle bleibt.
    Spielfiguren bewegen sich, die Facecam nicht. Rückgabe (cx, cy, fw) normiert oder None."""
    global _CASC
    import cv2
    if _CASC is None:
        _CASC = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    cap = cv2.VideoCapture(str(video))
    pts, frames = [], 0
    for k in range(n):
        cap.set(cv2.CAP_PROP_POS_MSEC, (s + (e - s) * (k + 0.5) / n) * 1000)
        ok, fr = cap.read()
        if not ok:
            continue
        frames += 1
        h0, w0 = fr.shape[:2]
        sc = 960 / w0; hh = h0 * sc
        klein = cv2.resize(fr, (960, int(hh)))
        g = cv2.cvtColor(klein, cv2.COLOR_BGR2GRAY)
        fs = K.gesichter_im_bild(g, 0.015, farbe=klein)
        for (x, y, w, h) in fs:
            if w / 960 < 0.08:  # echte Facecam-Gesichter sind klein (YuNet-Box); eine seitlich sitzende Person ist keine Facecam
                pts.append(((x + w / 2) / 960, (y + h / 2) / hh, w / 960, k))
    cap.release()
    if frames < 4 or not pts:
        return None
    best = None
    for p in pts:  # größter stabiler Cluster
        cl = [q for q in pts if abs(q[0] - p[0]) < 0.035 and abs(q[1] - p[1]) < 0.05]
        nk = len({q[3] for q in cl})
        if not best or nk > best[0]:
            best = (nk, cl)
    nk, cl = best
    if nk < max(4, frames * 0.5):
        return None
    cx, cy, fw = (statistics.median(q[i] for q in cl) for i in range(3))
    if 0.3 < cx < 0.7 and 0.3 < cy < 0.7:
        return None  # mittig = eher Vollbild-Kamera, keine Facecam-Ecke
    return cx, cy, fw


_CAMS = {}

# Layout-Werte (1080x1920). Kalibriert aus der Schnittstil-Studie (studie/ergebnis.json), siehe stil_aus_studie().
#   Zustände (nie zwei Ausschnitte übereinander):
#   A "rahmen": ganzes 16:9-Bild 1080x608 bei y=656 vor unscharf gezoomtem Hintergrund (Kontext, Gaming, 2+ Personen)
#   B "band"  : 3:4-Ausschnitt 1080x1440 bei y=240 mit schwarzen Balken, folgt dem Gesicht (IRL-Standard der Top-Videos)
#   C "cam"   : Facecam als Vollbild (9:16) bzw. 3:4-Band, wenn die Quelle dafür zu klein ist - bei Reaktionsspitzen
LAYOUT = dict(
    rahmen_y=656, rahmen_gross_y=420, hintergrund="blur",
    band_y=240, band_h=1440,
    punch_in=1.25, punch_in_start=1.15, punch_pointe=1.7, punch_ende=1.7, punch_rahmen=1.15,
    reframe_s=2.2,           # spätestens so oft Bildwechsel (Reframe/Punch-in), Ziel-Schnitt der Top 20: 2,4 s
    cam_anteil=0.35, cam_max_s=2.5,
    cap_y=1180, tag_y=900, hook_y=360, hook_bis_s=10 ** 4,  # Studie 2: Headline y 300-520; 29.11.: Überschrift dauerhaft sichtbar
    cap_px=96, cap_rand=8, hook_px=66, tag_px=76,   # Schriftgrößen (px bei 1080x1920) – Untertitel dürfen das Bild nicht zudecken
    cap_min_y=1020, cap_max_y=1420,                  # Untertitel-Mitte: über der App-Leiste unten (TikTok/Reels ~320-420 px)
    name_zeigen=False,       # Studie: Top-Clips nutzen kein Namens-Badge, sondern Gesicht in Sekunde 1 + Name im Titel/Hook
    fortschritt=False,       # kein Fortschrittsbalken / kein Branding in den Top 20
)
RH = W * 9 // 16 // 2 * 2  # 608


def teile_lang(p, words, ziel):
    """Lange Stücke an Wortgrenzen in ~ziel-Sekunden-Teile zerlegen (Reframe ohne Zeitverlust, Ton läuft durch)."""
    a, b = p
    if b - a <= ziel * 1.45:
        return [p]
    grenzen = [w["s"] for w in words if a + 1.0 < w["s"] < b - 1.0]
    out, start = [], a
    while b - start > ziel * 1.45:
        soll = start + ziel
        kand = [g for g in grenzen if g >= start + 1.2]
        if not kand:
            break
        t = min(kand, key=lambda g: abs(g - soll))
        if b - t < 1.0:
            break
        out.append((start, t)); start = t
    out.append((start, b))
    return out


def _band_box(cx, cy, z, SW, SH, aspect=3 / 4):
    """Hochformat-Ausschnitt (3:4 oder 9:16) um das Gesicht; z = Punch-in."""
    return _box(cx, cy, SH * 0.94 / z, aspect, SW, SH)


def _cam_voll(cam, z, SW, SH):
    """Facecam als Hochformat: 9:16 wenn die Quelle genug Auflösung hat (>= 720 Zeilen bei 1080p), sonst 3:4-Band."""
    ccx, ccy, cfw = cam
    h = min(cfw * SW * 5.5 / z, SH)  # enger auf die Facecam (7.0 zeigte halb Spiel, halb Gesicht)
    aspect = 9 / 16 if h >= SH * 0.66 else 3 / 4
    w = h * aspect
    x = min(max(ccx * SW - w / 2, 0), SW - w)
    y = min(max(ccy * SH - h * 0.42, 0), SH - h)
    return ("voll" if aspect == 9 / 16 else "band"), (int(w) // 2 * 2, int(h) // 2 * 2, int(x), int(y))


def untertitel_y(crop, info, SW, SH):
    """Untertitel-Mitte so legen, dass sie NIE das Gesicht verdeckt: unter das Kinn (Hochformat) bzw. unter den Rahmen."""
    art, box = crop[0], crop[1]
    cap = LAYOUT["cap_px"]
    if art == "rahmen":
        hh, top = rahmen_geometrie(box)
        if hh >= 1000:  # großer Rahmen: unteres Drittel IM Rahmen (unter dem Rahmen wäre schon die App-Leiste)
            ziel = top + hh - cap * 1.25
            cam = info.get("cam")
            if cam:  # Facecam-Ecke im Bild: Untertitel ÜBER den Kopf der Facecam, nie aufs Gesicht
                s = hh / max(box[1], 1)
                kopf = top + (cam[1] * SH - box[3]) * s - cam[2] * SW * 0.8 * s
                ziel = min(ziel, kopf - cap * 0.75)
            return int(max(ziel, top + hh * 0.45))
        return int(min(top + hh + cap * 0.85, LAYOUT["cap_max_y"]))
    cw, ch, x, y = box
    fx, fy, fw = (info.get("cam") if art == "voll" and info.get("cam") else info["f"]["main"])
    oy, oh = (LAYOUT["band_y"], LAYOUT["band_h"]) if art == "band" else (0, H)
    s = oh / max(ch, 1)
    mitte = oy + (fy * SH - y) * s
    halb = fw * SW * 0.68 * s  # halbe Gesichtshöhe inkl. Kinn
    ziel = mitte + halb + cap * 0.95
    if ziel > LAYOUT["cap_max_y"]:  # Kinn zu tief (App-Leiste): Untertitel über den Kopf statt aufs Gesicht
        oben = mitte - halb * 1.5 - cap * 1.6  # Platz auch für den Aktions-Tag darunter
        if oben >= 300:
            return int(oben)
    return int(min(max(ziel, LAYOUT["cap_min_y"]), LAYOUT["cap_max_y"]))


FUELL = re.compile(r"^(ä+h+m*|ö+h+m*|e+h+m*|u+h+m*|u+m+|hm+|mhm)[.,!?…]*$", re.I)
ZENSUR = re.compile(r"\b(fuck\w*|shit\w*|bitch\w*|nigg\w*|fick\w*|hurensohn\w*|wichser\w*|fotze\w*)\b", re.I)


def zensiere(w):
    """Schimpfwörter im Untertitel wie die Top-Clipper zensieren (F*CK) – der Ton bleibt original."""
    def f(m):
        s = m.group(0)
        i = next((k for k in range(1, len(s)) if s[k].lower() in "aeiouäöü"), 1)
        return s[:i] + "*" + s[i + 1:]
    return ZENSUR.sub(f, w)


def rahmen_geometrie(box):
    """Ausgabe-Höhe und Oberkante des Rahmens aus dem Seitenverhältnis des Ausschnitts (16:9 schmal, 4:3 groß)."""
    cw, ch = box[0], box[1]
    hh = int(round(W * ch / max(cw, 1) / 2)) * 2
    top = LAYOUT["rahmen_y"] if hh <= RH + 8 else (LAYOUT["rahmen_gross_y"] if hh >= 1000 else int((H - hh) / 2) - 40)
    return hh, top


def _rahmen_box(cx, cy, z, SW, SH, aspect=None):
    """Rahmen-Ausschnitt um den Fokus: aspect 16/9 = ganzes Bild (schmaler Rahmen), 4/3 = großer Rahmen (Seiten leicht
    beschnitten, füllt mehr vom Bildschirm). z > 1 = Punch-in."""
    aspect = aspect or LAYOUT.get("rahmen_aspect", SW / SH)
    w, h = SW / z, SW / z / aspect
    if h > SH / z:
        h = SH / z; w = h * aspect
    x = min(max(cx * SW - w / 2, 0), SW - w)
    y = min(max(cy * SH - h / 2, 0), SH - h)
    return int(w) // 2 * 2, int(h) // 2 * 2, int(x), int(y)


def _cam_box(cam, SW, SH):
    """16:9-Ausschnitt um die Facecam eines Gaming-Streams (für die Facecam-Einblendung im Rahmen)."""
    ccx, ccy, cfw = cam
    w = min(max(cfw * SW * 3.8, SW * 0.2), SW * 0.5)
    h = w * 9 / 16
    x = min(max(ccx * SW - w / 2, 0), SW - w)
    y = min(max(ccy * SH - h * 0.45, 0), SH - h)
    return int(w) // 2 * 2, int(h) // 2 * 2, int(x), int(y)


def facecam_momente(pieces, cams, loud):
    """Reaktionsspitzen für die Facecam: Stücke, deren Lautheit am deutlichsten über dem Umfeld liegt (Schrei, Lachen).
    Nie das erste Stück (der Hook zeigt die Aktion), nie mehr als 2 hintereinander. Das letzte Stück ist immer Facecam."""
    kand = [i for i, c in enumerate(cams) if c and 0 < i < len(pieces) - 1]
    if not kand:
        return set()
    base = statistics.median(loud) if loud else -30

    def peak(i):
        a, b = pieces[i]
        xs = loud[int(a):int(b) + 1] if loud else []
        return (max(xs) if xs else -90) - base
    n = max(1, round(len(kand) * LAYOUT["cam_anteil"]))
    wahl = set()
    for i in sorted(kand, key=lambda i: -peak(i)):
        if len(wahl) >= n:
            break
        if {i - 1, i - 2} <= wahl or {i + 1, i + 2} <= wahl or {i - 1, i + 1} <= wahl:
            continue
        wahl.add(i)
    return wahl


def _box(cx, cy, h, aspect, SW, SH, ybias=0.42, bottom=0.945):
    """Ausschnitt (w,h,x,y) mit Seitenverhältnis aspect (=w/h) um (cx,cy); Logo-Leiste unten bleibt draußen."""
    h = min(h, SH * bottom); w = h * aspect
    if w > SW:
        w = SW; h = w / aspect
    lo = SW * 0.16 if SW - w >= SW * 0.16 else 0  # Overlay-Zähler am linken Rand der Quelle meiden
    x = min(max(cx * SW - w / 2, lo), SW - w)
    y = min(max(cy * SH - h * ybias, 0), SH * bottom - h)
    return int(w) // 2 * 2, int(h) // 2 * 2, int(x), int(max(y, 0))


def _ass_farbe(hexc, default="&H0000E6FF&"):
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", str(hexc or ""))
    return f"&H00{m.group(1)[4:6]}{m.group(1)[2:4]}{m.group(1)[0:2]}&".upper() if m else default


ZAHL = re.compile(r"\d")


def roh_pfad(out):
    """Vorschau ohne Untertitel für den Editor: <tag>/_roh/<clip>.mp4 (Unterordner -> taucht in keiner Clipliste auf)."""
    out = pathlib.Path(out)
    return out.parent / "_roh" / out.name.replace("_tmp_", "")


def spur_pfad(out):
    return pathlib.Path(out).with_suffix(".untertitel.json")


def ist_manuell(w):
    """Von Hand bearbeitet: Text geändert, Wort eingefügt oder Zeit angepasst (Editor setzt diese Marken)."""
    return w.get("quelle") == "manuell" or bool(w.get("manuell_text") or w.get("manuell_neu") or w.get("manuell_zeit"))


def schreibe_spur(out, words, pieces, starts, total, wpg, hl, cap_y, keywords=()):
    """Untertitel-Spur des Clips (Grundlage des Editors): JEDES Wort der Clip-Stücke mit Quellzeit (s/e in Sekunden des
    Quellvideos), Clip-Zeit t, Herkunft und der Entscheidung 'an' (wird angezeigt). Beim Export rendert genau diese
    Spur; IDs bleiben über Bearbeitungen stabil."""
    ws, nid = [], 0
    for k, (a, b) in enumerate(pieces):
        for w in words:
            if a <= w["s"] < b:
                t = str(w["w"]).strip()
                an = w["an"] if "an" in w else bool(t) and not FUELL.match(re.sub(r"[.,!?…]+$", "", t)) and not w.get("unsicher")
                ws.append(dict(id=w.get("id") or f"w{nid}", w=t, s=round(w["s"], 3), e=round(min(w["e"], b), 3),
                               t=round(starts[k] + w["s"] - a, 3), an=bool(an), quelle=w.get("quelle") or "auto",
                               unsicher=bool(w.get("unsicher")), zeit_ok=w.get("zeit_ok"), alternativ=w.get("alternativ") or "",
                               p=w.get("p"), **{k: w[k] for k in ("hinweis", "manuell_text", "manuell_neu", "manuell_zeit",
                                                                  "quelle_alt", "text_auto") if w.get(k)}))
                nid += 1
    try:  # Projekt-Lexikon: nur Prüf-Hinweise für den Editor, ändert nie ein Wort
        import lexikon
        lexikon.markiere(ws)
    except Exception:  # noqa
        pass
    alt = {}
    f = spur_pfad(out)
    endgueltig = spur_pfad(pathlib.Path(out).with_name(pathlib.Path(out).name.replace("_tmp_", "")))
    for kand in (f, endgueltig):  # Export rendert nach _tmp_<clip>: Version/geprüft aus der echten Spur fortführen
        if kand.exists():          # (sonst fiel die Version auf 1 zurück und der Verlauf hätte v1 = Original überschrieben)
            try:
                alt = json.loads(kand.read_text(encoding="utf-8")); break
            except ValueError:
                alt = {}
    # Manuelle Korrekturen haben Vorrang (29.11.): eine neue automatische Erkennung darf sie nie überschreiben.
    # Wörter aus der alten Spur, die von Hand geändert/eingefügt/zeitlich angepasst wurden, gewinnen gegen das neue Ergebnis.
    man_alt = {w["id"]: w for w in alt.get("woerter") or [] if ist_manuell(w)}
    if man_alt:
        ws = [dict(man_alt.pop(w["id"]), t=w["t"]) if w["id"] in man_alt else w for w in ws]
        lo, hi = (pieces[0][0], pieces[-1][1]) if pieces else (0, 0)
        ws += [w for w in man_alt.values() if lo <= w.get("s", -1) < hi]  # von Hand hinzugefügt, im neuen Ergebnis nicht da
        ws.sort(key=lambda w: w["s"])
    spur = dict(version=int(alt.get("version") or 0) + 1, fps=FPS, laenge=round(total, 3),
                stuecke=[[round(a, 4), round(b, 4)] for a, b in pieces], starts=[round(x, 4) for x in starts],
                wpg=wpg, hl=hl, cap_y=[list(x) for x in cap_y], cap_px=LAYOUT["cap_px"], cap_y_std=LAYOUT["cap_y"],
                keywords=[str(k) for k in keywords or ()], geprueft=bool(alt.get("geprueft")), woerter=ws)
    f.write_text(json.dumps(spur, ensure_ascii=False, indent=0), encoding="utf-8")
    return spur


def ass_events(words, pieces, hook, total, cues=(), hl="#22c55e", wpg=3, keywords=(), cap_y=(), name=""):
    kw = {re.sub(r"\W", "", t.lower()) for k in keywords or () if k for t in str(k).split()}
    kw = {t for t in kw if len(t) >= 4 or re.search(r"\d", t)}  # keine Füllwörter („we“, „the“) einfärben
    hdr = ("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 0\n\n[V4+ Styles]\n"
           "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
           "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
           # Studie: Condensed Bold (Anton/Bebas/Impact), Großbuchstaben, Weiß, 8 px schwarze Kontur + Schatten, Pop
           f"Style: Cap,{S.NAME},{LAYOUT['cap_px']},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,0,0,0,0,100,100,1,0,1,{LAYOUT['cap_rand']},4,5,130,130,0,1\n"
           # Hook nur 0-2,5 s: weiße fette Schrift mit schwarzer Kontur (keine weiße Box), Name/Keyword gelb
           f"Style: Hook,Arial Black,{LAYOUT['hook_px']},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,6,3,5,130,130,0,1\n"
           "Style: Name,Arial Black,40,&H00FFFFFF,&H00FFFFFF,&H00FF4691,&H00FF4691,1,0,0,0,100,100,0,0,3,14,0,5,70,70,0,1\n"
           # Aktions-Tags in Sternchen (*LAUGHS*), Cyan
           f"Style: Cue,{S.NAME},{LAYOUT['tag_px']},&H00FFE500,&H00FFE500,&H00000000,&H64000000,0,0,0,0,100,100,1,0,1,7,4,5,130,130,0,1\n\n"
           "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    T = C.ass_time
    hl_c, zahl_c = _ass_farbe(hl, "&H0000E6FF&"), "&H0000E6FF&"
    ev = []
    hook = re.sub(r"[^\w\s$€%!?.,'’\"„“\-–:&#()/]", "", hook or "").strip()  # Emojis kann libass nicht -> nur in der Caption
    if hook:
        if name:  # Streamer-Name im Hook gelb hervorheben (so erkennen Fremde, wer das ist)
            hook = re.sub(re.escape(name), lambda m: "{\\c&H0000E6FF&}" + m.group(0) + "{\\c&H00FFFFFF&}", hook, flags=re.I)
        ev.append(f"Dialogue: 1,{T(0)},{T(min(LAYOUT['hook_bis_s'], total))},Hook,,0,0,0,,"
                  f"{{\\pos(540,{LAYOUT['hook_y']})\\fad(0,120)\\fscx92\\fscy92\\t(0,120,\\fscx100\\fscy100)}}{hook}")
    if name and LAYOUT["name_zeigen"]:
        ev.append(f"Dialogue: 1,{T(0)},{T(total)},Name,,0,0,0,,{{\\pos(540,1700)}}{name}")

    def ypos(t):
        for a, b, y in cap_y:
            if a <= t < b:
                return y
        return LAYOUT["cap_y"]
    for t0, txt in cues:  # Aktions-Tags (*LACHT*, *RENNT*) direkt unter dem Untertitel – nie mitten im Bild
        txt = "*" + re.sub(r"[^\w\s!?.'’\-]", "", str(txt)).strip().upper() + "*"
        ty = int(ypos(max(t0, 0)) + LAYOUT["cap_px"] * 1.05)  # unter dem Untertitel: verdeckt weder Gesicht noch Bild
        ev.append(f"Dialogue: 2,{T(max(t0, 0))},{T(min(t0 + 1.1, total))},Cue,,0,0,0,,"
                  f"{{\\pos(540,{ty})\\fscx70\\fscy70\\t(0,80,\\fscx112\\fscy112)\\t(80,140,\\fscx100\\fscy100)}}{txt}")
    tl, off = [], 0.0  # Wörter auf die neue Zeitachse legen
    for a, b in pieces:
        for w in words:
            if a <= w["s"] < b:
                # Profi-Untertitel: keine Satzzeichen außer ? und !, keine Füllwörter (äh, ähm, uh …)
                t = re.sub(r"^[\"'„“”«»(\[]+|[\"'„“”«»)\].,;:…]+$", "", str(w["w"]).strip())
                if not t:
                    continue
                if "an" in w:  # Untertitel-Spur (Editor): die gespeicherte Entscheidung gilt, manuelle Wörter immer
                    if not w["an"]:
                        continue
                # Unsicheres Wort (Akustik bestätigt Text/Zeit nicht): lieber weglassen als falsch oder asynchron zeigen
                elif FUELL.match(t) or w.get("unsicher"):
                    continue
                tl.append(dict(w=t, s=w["s"] - a + off, e=min(w["e"], b) - a + off))
        off += b - a
    i = 0
    while i < len(tl):  # 1-3 Wörter pro Einblendung, kurze Wörter zusammen
        g = [tl[i]]
        while len(g) < wpg and i + len(g) < len(tl) and sum(len(x["w"]) for x in g) < 11 \
                and tl[i + len(g)]["s"] - g[-1]["e"] < 0.25:
            g.append(tl[i + len(g)])
        nxt = tl[i + len(g)]["s"] if i + len(g) < len(tl) else total
        end = min(max(g[-1]["e"], g[0]["s"] + 0.35), nxt)
        farbig = False  # genau EIN Highlight-Wort pro Einblendung: Zahlen gelb, sonst Rezept-Farbe

        def fmt(x):
            nonlocal farbig
            wort = zensiere(x["w"]).upper()
            if not farbig and ((re.sub(r"\W", "", x["w"].lower()) in kw) if kw else EMPH.search(x["w"])):
                farbig = True
                return "{\\c" + (zahl_c if ZAHL.search(x["w"]) else hl_c) + "}" + wort + "{\\c&H00FFFFFF&}"
            return wort
        txt = " ".join(fmt(x) for x in g)
        # Pop wie bei den Top-Clippern: 80 % -> 110 % -> 100 % in 120 ms
        ev.append(f"Dialogue: 0,{T(g[0]['s'])},{T(end)},Cap,,0,0,0,,{{\\pos(540,{ypos(g[0]['s'])})"
                  f"\\fscx80\\fscy80\\t(0,70,\\fscx110\\fscy110)\\t(70,120,\\fscx100\\fscy100)}}{txt}")
        i += len(g)
    return hdr + "\n".join(ev)


def whoosh():
    f = pathlib.Path(__file__).resolve().parent / "whoosh.wav"
    if not f.exists():
        subprocess.run([C.FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "anoisesrc=d=0.42:c=pink:a=0.9:r=48000",
                        "-af", "highpass=f=500,lowpass=f=7000,afade=t=in:d=0.30:curve=exp,afade=t=out:st=0.30:d=0.12,volume=0.55",
                        "-ac", "2", str(f)], check=True)
    return f


def rendere(video, nr=1, plan=None):
    d = C.outdir(video)
    plan = plan or json.loads((d / "schnittplan.json").read_text(encoding="utf-8"))
    r = plan["reels"][nr - 1]
    words = C.transcribe(video, d)
    loud = lautheit(video, d)
    n = len(list(d.glob("reel_*.mp4"))) + 1
    return render_core(video, r, plan.get("rezept") or {}, d / f"reel_{n:02d}.mp4", words, loud)


_FACES = {}


def render_core(video, r, rez, out, words, loud):
    """Rendert ein Reel r (segmente mit von/bis in Sekunden von `video`) nach `out`. r["stil"] variiert den Look:
    wpg (Wörter pro Untertitel), hl (Highlight-Farbe), cue (Teaser-Text oder ""), zoom (bool), headline (bool)."""
    import cv2
    cap = cv2.VideoCapture(str(video)); SW, SH = int(cap.get(3)), int(cap.get(4)); cap.release()
    st = r.get("stil") or {}
    # REGIE (seit 28.11.): Kameraplan aus der Story (Claude sieht das Material) statt Gesichtserkennung + Zoom-Muster.
    # Dann: keine Punch-in-Wechsel alle 2,2 s, kein Whoosh, natürliche Pausen (Reaktionen) bleiben stehen.
    regie = [x for x in (r.get("regie") or []) if isinstance(x, dict)]

    def shot_bei(t):
        for sh in regie:
            if sh["von"] - 0.05 <= t < sh["bis"] + 0.05:
                return sh
        return min(regie, key=lambda sh: min(abs(t - sh["von"]), abs(t - sh["bis"])))
    # Studie: alle Pausen > 0,3 s raus, spätestens alle ~2,2 s ein Bildwechsel (nur ohne Regie)
    # Runde 3 (Originalszene): nur echter Leerlauf (> 1,6 s ohne Sprache/Lautes) wird gekürzt, nicht entfernt - es bleiben
    # 0,3 s Luft auf jeder Seite, damit der Rhythmus des Gesprächs erhalten bleibt
    original = bool(r.get("szene") is not None or r.get("original"))
    gap, pad = (1.6, 0.3) if original else ((1.2, 0.10) if regie else (0.3, 0.10))
    cuts = sorted({sh["von"] for sh in regie} | {sh["bis"] for sh in regie})
    pieces, info, seg_start, pointe_idx = [], [], [], None
    for si, s in enumerate(r["segmente"]):
        sub = []
        for p in stuecke(words, loud, s["von"], s["bis"], gap=gap, pad=pad):
            if regie:  # Bildwechsel nur dort, wo die Regie eine neue Einstellung will
                a_, cur = p[1], p[0]
                for t in cuts:
                    if cur + 0.5 < t < a_ - 0.5:
                        sub.append((cur, t)); cur = t
                sub.append((cur, a_))
            else:
                sub += teile_lang(p, words, LAYOUT["reframe_s"])
        if original and len(sub) > 1:  # keine Fragmente: Pause lieber stehen lassen als ein < 3,5-s-Schnipsel erzeugen
            m_ = [list(sub[0])]
            for p in sub[1:]:
                kurz = (m_[-1][1] - m_[-1][0]) < 3.5 or (p[1] - p[0]) < 3.5
                if kurz and p[0] - m_[-1][1] < 3.0:
                    m_[-1][1] = p[1]
                else:
                    m_.append(list(p))
            sub = [tuple(p) for p in m_]
        seg_start.append(len(pieces))
        if s.get("rolle") == "pointe" and pointe_idx is None:
            pointe_idx = len(pieces)
        if regie:
            for p in sub:
                info.append(dict(f=dict(main=(0.5, 0.42, 0.07), second=None), cam=None, zwei=False))
                pieces.append(p)
            continue
        fk = (str(video), round(s["von"], 1), round(s["bis"], 1))
        if fk not in _FACES:
            g0 = gesichter(video, s["von"], s["bis"])
            if g0 is None:  # Gesicht in diesem Teil abgewandt: Position aus der Umgebung (±20 s) übernehmen, nicht blind Bildmitte
                g0 = gesichter(video, max(0.0, s["von"] - 20), s["bis"] + 20, n=16)
            _FACES[fk] = g0 or dict(main=(0.5, 0.42, 0.12), second=None)
        f = _FACES[fk]
        mx, my, mw = f["main"]
        if fk not in _CAMS:
            _CAMS[fk] = facecam(video, s["von"], s["bis"]) if st.get("gaming", True) and mw < 0.085 else None
        cam = _CAMS[fk]
        sec = f["second"]
        probe = _band_box(mx, my, 1.0, SW, SH)
        zwei = bool(sec) and not (probe[2] <= sec[0] * SW - sec[2] * SW * 0.6 and sec[0] * SW + sec[2] * SW * 0.6 <= probe[2] + probe[0])
        for p in sub:
            info.append(dict(f=f, cam=cam, zwei=zwei))
            pieces.append(p)
    n = len(pieces)
    if regie and n:  # natürliches Ende: kurze Nachwirkung (Lachen/Reaktion) stehen lassen, ohne in den nächsten Satz zu laufen
        a_, b_ = pieces[-1]
        naechst = [w["s"] for w in words if w["s"] >= b_ - 0.02]
        pieces[-1] = (a_, round(min(b_ + 0.8, (min(naechst) - 0.05) if naechst else b_ + 0.8), 3))
    # Schnittpunkte am echten Audio prüfen: nie in einem Wort, Handles, leisester Punkt (28.11. Runde 2)
    rms = rms_kurve(video)
    alt = list(pieces)
    pieces = saubere_grenzen(pieces, words, rms)
    if len(pieces) != len(alt):  # Sicherheitsnetz: Stückzahl muss zu info passen
        pieces = alt
    # A/V-Sync: Stückgrenzen aufs Bildraster legen – sonst rundet jedes Stück das Bild auf ganze Frames, der Ton nicht,
    # und der Ton driftet pro Schnitt bis zu 1 Frame weg (gemessen 159 ms nach 5 Schnitten)
    pieces = [(round(round(a * FPS) / FPS, 4), round(round(b * FPS) / FPS, 4)) for a, b in pieces]
    schnitte = schnitt_bericht(pieces, words, rms)
    cam_set = facecam_momente(pieces, [x["cam"] for x in info], loud)
    zoom_an = st.get("zoom") is not False
    # Rahmen-Form wird pro Clip entschieden (KI-Feld "layout" oder Look): schmal = ganzes 16:9, groß = 4:3, füllt mehr
    form = r.get("layout") if isinstance(r.get("layout"), str) else (st.get("layout") or "auto")
    # Studie 2 (Hit vs. Flop): der kleine 16:9-Rahmen (608 px) nur als Kontext-Opener <= 1,5 s; Standard ist der GROSSE
    # Rahmen = 16:9 auf 1080 px Höhe skaliert (quadratischer Ausschnitt, Seiten beschnitten) vor Blur.
    ra = 1.0

    def gross_x(cam, mx_):
        """Quadratischer Ausschnitt: so nah an der Bildmitte wie möglich, aber Facecam-Ecke bleibt sichtbar."""
        halb = min(SW, SH) / SW / 2
        if not cam:
            return min(max(mx_, halb), 1 - halb)
        l, rr = cam[0] - cam[2] * 1.8, cam[0] + cam[2] * 1.8
        lo_, hi_ = rr - halb, l + halb
        return min(max(0.5, lo_), hi_) if lo_ <= hi_ else cam[0]
    crops = []
    for i, (p, x) in enumerate(zip(pieces, info)):
        if regie:
            sh = shot_bei((p[0] + p[1]) / 2)
            ex, ey, e = sh["x"], sh["y"], sh["einstellung"]
            x["f"] = dict(main=(ex, ey, 0.07), second=None)  # Untertitel-Lage am Bildfokus ausrichten
            # Studie 3 (frühere Cutter des Streamers): eng im 9:16 um die Interaktion; Balken/Blur nur wenn nötig
            if e == "totale":
                crops.append(("rahmen", _rahmen_box(gross_x(None, ex), ey, 1.0, SW, SH, ra), None))
            else:
                if e == "halbtotale":
                    art, box = "band", _band_box(ex, ey, 1.0, SW, SH)
                elif e == "nah":
                    art, box = "voll", _box(ex, ey, SH * 0.94 / 1.25, 9 / 16, SW, SH, ybias=0.34)
                else:  # halbnah = Standard: volle Bildhöhe, 9:16
                    art, box = "voll", _box(ex, ey, SH * 0.94, 9 / 16, SW, SH, ybias=0.4)
                try:  # Handkamera schwenkt -> Ausschnitt folgt dem Schwenk (A/B 28.11.: kein messbarer Vorteil -> standardmäßig aus)
                    keys = K.schwenk_folgen(video, p[0], p[1], box[0], SW, box[2]) if r.get("schwenk_folgen") else None
                except Exception:  # noqa
                    keys = None
                crops.append((art, box, keys))
            continue
        mx, my, mw = x["f"]["main"]
        gesicht_gross = mw * SW * 1.25 / SH >= 0.12  # Gesichtshöhe >= 12 % des Quellbilds -> 9:16-Vollbild statt 3:4-Band
        last, pointe = i == n - 1 and n > 1, i == pointe_idx
        wechsel = LAYOUT["punch_in"] if (i % 2 and zoom_an) else 1.0
        if x["cam"]:  # Gaming: ganzes Spielbild (A), bei Reaktionsspitzen und am Ende die Facecam groß (C)
            if last or i in cam_set:
                z = (LAYOUT["punch_ende"] / 1.25 if last and zoom_an else 1.0)
                kind, box = _cam_voll(x["cam"], z, SW, SH)
                crops.append((kind, box, None))
            else:
                zr = LAYOUT["punch_rahmen"] if (i % 2 and zoom_an) else 1.0
                if i == 0 and form == "rahmen_blur":  # ganzes 16:9 nur als kurzer Kontext-Opener
                    crops.append(("rahmen", _rahmen_box(0.5, 0.5, zr, SW, SH, 16 / 9), None))
                else:
                    crops.append(("rahmen", _rahmen_box(gross_x(x["cam"], 0.5), 0.5, zr, SW, SH, ra), None))
            continue
        if (x["zwei"] or form in ("rahmen_blur", "rahmen_gross")) and not (last or pointe):
            # zwei Personen oder bewusst gewählter Rahmen: großer Rahmen statt Split; 0-1,5 s optional ganzes 16:9 als Kontext;
            # Pointe + Ende bleiben Gesichts-Punch
            zr = LAYOUT["punch_rahmen"] if (i % 2 and zoom_an) else 1.0
            sec = x["f"]["second"]
            mitte = (mx + sec[0]) / 2 if sec else mx
            if i == 0 and (x["zwei"] or form == "rahmen_blur"):
                crops.append(("rahmen", _rahmen_box(mitte, my, 1.0, SW, SH, 16 / 9), None))
            else:
                crops.append(("rahmen", _rahmen_box(gross_x(None, mitte), my, zr, SW, SH, ra), None))
            continue
        if not zoom_an:
            z = 1.0
        elif last:
            z = LAYOUT["punch_ende"]     # Ende: harter Punch-in auf das Reaktionsgesicht
        elif pointe:
            z = LAYOUT["punch_pointe"]   # Pointe: harter Punch-in
        elif i == 0:
            z = LAYOUT["punch_in_start"]
        else:
            z = wechsel
        art = "voll" if gesicht_gross else "band"  # großes Gesicht: 9:16-Vollbild, Augen bei ~1/3 der Höhe
        box = _box(mx, my, SH * 0.94 / z, 9 / 16, SW, SH, ybias=0.34) if art == "voll" else _band_box(mx, my, z, SW, SH)
        keys = None
        if st.get("kamera", True):
            lo = SW * 0.16 if SW - box[0] >= SW * 0.16 else 0
            try:  # virtueller Kameramann: Ausschnitt folgt dem Gesicht ruhig und weich
                keys = K.kamerafahrt(video, p[0], p[1], box[0], SW, box[2], lo)
            except Exception:  # noqa
                keys = None
        crops.append((art, box, keys))
    total = sum(b - a for a, b in pieces)
    starts = [sum(b - a for a, b in pieces[:k]) for k in range(len(pieces))]
    cap_y = [(starts[k], starts[k] + pieces[k][1] - pieces[k][0], untertitel_y(crops[k], info[k], SW, SH)) for k in range(n)]
    name = (r.get("streamer_name") or "").strip()
    flash = set()  # Top-Clipper schneiden hart, ohne Weiß-Blitz
    cues = []  # Aktions-Tags der KI auf die neue Zeitachse legen
    for akt in r.get("aktionen") or []:
        try:
            tz = float(akt.get("zeit"))
        except (TypeError, ValueError):
            continue
        for k, (a, b) in enumerate(pieces):
            if a <= tz < b:
                cues.append((starts[k] + tz - a, akt.get("text") or ""))
                break
    # SFX (Whoosh) nur auf die harten Punch-ins: Pointe und Ende
    punch_sfx = [] if regie else sorted({k for k in (pointe_idx, n - 1 if n > 1 else None) if k is not None and k > 0})

    out = pathlib.Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    wpg_ = int(st.get("wpg") or rez.get("woerter_pro_untertitel") or 3)
    hl_ = st.get("hl") or rez.get("highlight_farbe") or "#22c55e"
    schreibe_spur(out, words, pieces, starts, total, wpg_, hl_, cap_y, r.get("highlight") or ())
    ass = out.with_suffix(".ass")
    ass.write_text(ass_events(words, pieces, r.get("hook", "") if (st.get("headline", True) and r.get("headline") is not False) else "", total, cues,
                              st.get("hl") or rez.get("highlight_farbe") or "#22c55e",
                              int(st.get("wpg") or rez.get("woerter_pro_untertitel") or 3),
                              r.get("highlight") or (), cap_y, name), encoding="utf-8-sig")
    assf = str(ass).replace("\\", "/").replace(":", "\\:")

    args, fc, cat = [C.FFMPEG, "-y", "-hide_banner", "-loglevel", "error"], [], ""
    for i, ((a, b), cr) in enumerate(zip(pieces, crops)):
        # Exakter Zuschnitt (A/V-Sync): 2 s vorher grob springen, dann bild- UND tongenau trimmen und beide Zeitachsen
        # auf 0 setzen. Reines -ss ließ den Ton bis zu 0,34 s versetzt starten (gemessen 28.11.: 164 ms im Export).
        L = b - a
        a0 = max(0.0, a - 2.0)
        args += ["-ss", f"{a0:.3f}", "-t", f"{L + (a - a0) + 0.5:.3f}", "-i", str(video)]
        fc.append(f"[{i}:v]trim=start={a - a0:.4f}:duration={L:.4f},setpts=PTS-STARTPTS[t{i}];"
                  f"[{i}:a]atrim=start={a - a0:.4f}:duration={L:.4f},asetpts=PTS-STARTPTS[ta{i}]")
        fx = ",fade=t=in:st=0:d=0.14:color=white" if i in flash else ""
        if st.get("grade"):  # leichte Farbabstimmung je Look -> jede Variante ist auch visuell eigenständig
            fx = "," + st["grade"] + fx
        if cr[0] == "rahmen":
            cw, ch, x, y = cr[1]
            rg = rahmen_geometrie(cr[1])
            scharf = ",unsharp=5:5:0.6:5:5:0.0" if W / max(cw, 1) > 1.25 else ""
            if LAYOUT["hintergrund"] == "schwarz":
                bg = f"color=c=black:s={W}x{H}:r={FPS}:d={L:.3f}[bg{i}];[t{i}]"
            else:  # unscharf vergrößertes Bild als Hintergrund (abgedunkelt), wie bei den großen Clip-Kanälen
                bg = (f"[t{i}]split[bs{i}][fs{i}];[bs{i}]scale=-2:480,crop=270:480,boxblur=10:2,scale={W}:{H},"
                      f"eq=brightness=-0.22:saturation=1.15,setsar=1[bg{i}];[fs{i}]")
            fc.append(f"{bg}crop={cw}:{ch}:{x}:{y},scale={W}:{rg[0]}:flags=lanczos{scharf},setsar=1[fg{i}];"
                      f"[bg{i}][fg{i}]overlay=0:{rg[1]}:shortest=1,fps={FPS}{fx},format=yuv420p[v{i}]")
        elif cr[0] == "band":  # 3:4-Hochformat mit schwarzen Balken oben/unten (IRL-Standard der Top-Videos)
            cw, ch, x, y = cr[1]
            xe = K.x_ausdruck(cr[2]) if len(cr) > 2 and cr[2] else str(x)
            scharf = ",unsharp=5:5:0.6:5:5:0.0" if W / max(cw, 1) > 1.25 else ""
            fc.append(f"[t{i}]crop={cw}:{ch}:{xe}:{y},scale={W}:{LAYOUT['band_h']}:flags=lanczos{scharf},"
                      f"pad={W}:{H}:0:{LAYOUT['band_y']}:black,setsar=1,fps={FPS}{fx},format=yuv420p[v{i}]")
        else:
            cw, ch, x, y = cr[1]
            xe = K.x_ausdruck(cr[2]) if len(cr) > 2 and cr[2] else str(x)
            scharf = ",unsharp=5:5:0.55:5:5:0.0" if W / max(cw, 1) > 1.25 else ""  # hochskalierte Ausschnitte nachschärfen
            fc.append(f"[t{i}]crop={cw}:{ch}:{xe}:{y},scale={W}:{H}:flags=lanczos{scharf},setsar=1,fps={FPS}{fx},format=yuv420p[v{i}]")
        fc.append(f"[ta{i}]aformat=sample_rates=48000:channel_layouts=stereo,afade=t=in:d=0.02,"
                  f"afade=t=out:st={max(L - 0.03, 0):.3f}:d=0.03[a{i}]")
        cat += f"[v{i}][a{i}]"
    fc.append(f"{cat}concat=n={len(pieces)}:v=1:a=1[cv][ca]")
    # Zweiter Ausgang im SELBEN Lauf: Vorschau ohne Untertitel (540p) für den Untertitel-Editor – identische Bilder/Zeiten
    fc.append("[cv]split=2[cvs][cvr]")
    fc.append("[cvr]scale=540:960:flags=bilinear[vroh]")
    if LAYOUT["fortschritt"]:
        fc.append(f"color=c=0x22c55e:s={W}x12:r={FPS}[pb];[cvs]ass='{assf}':{S.fontsdir()}[sv];"
                  f"[sv][pb]overlay=x='-w+w*t/{total:.3f}':y=H-12:shortest=1[v]")
    else:
        fc.append(f"[cvs]ass='{assf}':{S.fontsdir()}[v]")
    wt = [starts[k] for k in punch_sfx]
    if wt:  # selbst erzeugter Whoosh (kein fremder Sound) kurz vor den harten Punch-ins
        wi = len(pieces)
        args += ["-i", str(whoosh())]
        fc.append(f"[{wi}:a]aformat=sample_rates=48000:channel_layouts=stereo,asplit={len(wt)}" + "".join(f"[w{k}]" for k in range(len(wt))))
        for k, t0 in enumerate(wt):
            ms = int(max(t0 - 0.22, 0) * 1000)
            fc.append(f"[w{k}]adelay={ms}|{ms}[wd{k}]")
        fc.append("[ca]" + "".join(f"[wd{k}]" for k in range(len(wt))) + f"amix=inputs={len(wt) + 1}:normalize=0:duration=first[cm]")
        fc.append("[cm]loudnorm=I=-12:TP=-1.0:LRA=11,aresample=48000,asplit=2[a][aroh]")
    else:
        fc.append("[ca]loudnorm=I=-12:TP=-1.0:LRA=11,aresample=48000,asplit=2[a][aroh]")
    roh = roh_pfad(out)
    roh.parent.mkdir(exist_ok=True)
    # Upload-Qualität: höhere Bitrate als die Plattformen brauchen, damit nach deren Neu-Kodierung nichts matscht
    args += ["-filter_complex", ";".join(fc), "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "fast",
             "-crf", "18", "-profile:v", "high", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
             "-t", f"{total:.3f}", str(out),
             "-map", "[vroh]", "-map", "[aroh]", "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-g", "1",
             "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", "-t", f"{total:.3f}", str(roh)]
    subprocess.run(args, check=True)

    tags = " ".join(r.get("hashtags", []))
    out.with_suffix(".txt").write_text((r.get("caption", "") + "\n\n" + tags).strip(), encoding="utf-8")
    meta = dict(r, stuecke=pieces, laenge=round(total, 1), quelle=str(video),
                kamera=sum(1 for c in crops if c[0] in ("band", "voll") and len(c) > 2 and c[2]),
                layout_stuecke=[c[0] for c in crops], schnitte=schnitte, av_versatz=av_versatz(out))
    cov = None
    try:  # bestes Titelbild statt fester Sekunde
        cov = K.waehle_cover(out, total, starts[1:])
    except Exception:  # noqa
        cov = None
    if cov:
        import cv2
        im = cov["bild"]
        cv2.imwrite(str(out.with_suffix(".jpg")), cv2.resize(im, (360, int(im.shape[0] * 360 / im.shape[1]))),
                    [cv2.IMWRITE_JPEG_QUALITY, 88])
        meta["cover_ms"] = cov["ms"]
    else:
        subprocess.run([C.FFMPEG, "-v", "error", "-y", "-ss", f"{min(1.2, total / 2):.2f}", "-i", str(out), "-frames:v", "1",
                        "-vf", "scale=360:-2", "-q:v", "4", str(out.with_suffix(".jpg"))], capture_output=True)
    try:
        meta["qualitaet"] = K.qualitaet(out, total, cov["gesicht_anteil"] if cov else None)
    except Exception:  # noqa
        pass
    out.with_suffix(".json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    ass.unlink(missing_ok=True)
    q = (meta.get("qualitaet") or {}).get("score", "?")
    print(f"-> {out}  ({total:.1f}s, {len(pieces)} Schnitte, Score {r.get('score')}/10, Qualität {q}, Kamera {meta['kamera']})")
    return out


def auto(video, anzahl=2, kampagne=None, mindest=7):
    plan = plane(video, anzahl, kampagne)
    fertig = []
    for i, r in enumerate(plan["reels"], 1):
        if r["score"] >= mindest:
            fertig.append(rendere(video, i, plan))
        else:
            print(f"übersprungen (Score {r['score']} < {mindest}): {r.get('hook')}")
    if not fertig:
        print("Kein Reel stark genug - nichts gerendert. (Lieber keins als ein schwaches.)")
    return fertig


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("modus", choices=["plane", "rendere", "auto"])
    ap.add_argument("video")
    ap.add_argument("--anzahl", type=int, default=2)
    ap.add_argument("--kampagne")
    ap.add_argument("--nr", type=int, default=1)
    ap.add_argument("--min", type=int, default=7)
    a = ap.parse_args()
    if a.modus == "plane":
        plane(a.video, a.anzahl, a.kampagne)
    elif a.modus == "rendere":
        rendere(a.video, a.nr)
    else:
        auto(a.video, a.anzahl, a.kampagne, a.min)


if __name__ == "__main__":
    sys.exit(main())
