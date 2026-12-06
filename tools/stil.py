# -*- coding: utf-8 -*-
"""Viral-Radar + Stil-Analyse.

  radar   : Welche Shorts zu einem Thema gehen JETZT (letzte Stunden) viral? Aufrufe/Stunde, Likes, Kommentare, Hashtags.
            Quelle: offizielle YouTube Data API (search.list = 100 Quota-Einheiten pro Begriff).
  analyse : Lädt die Top-Shorts NUR ZUR ANALYSE herunter (werden danach gelöscht, nie gepostet), misst Schnitt-Tempo
            (Szenenwechsel), Länge, Sprechtempo, Hook der ersten Sekunden, zieht Bildstreifen und lässt Claude den Schnitt-,
            Untertitel- und Animationsstil Punkt für Punkt analysieren -> Stil-Rezept, das reel.py beim Schneiden nutzt.

  python stil.py radar --begriffe "IShowSpeed|Kai Cenat" --stunden 24
  python stil.py analyse --begriff "IShowSpeed" --n 4
"""
import argparse, datetime, json, os, re, shutil, statistics, subprocess, sys, pathlib, urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import clipper as C  # noqa: E402
ROOT = C.ROOT
sys.path.insert(0, str(ROOT / "dashboard"))
import platforms as P  # noqa: E402

STIL = ROOT / "dashboard" / "stil"
import ki  # noqa: E402  Community: KI-Anbieter aus tools/ki.py
import schrift  # noqa: E402  mitgelieferte Schrift (assets/fonts), läuft auch unter macOS/Linux
FONT = schrift.ffmpeg_pfad(schrift.ANTON)


def key(s):
    return re.sub(r"[^a-z0-9]+", "-", str(s).lower()).strip("-")[:60] or "x"


def englisch(t):
    """Grob: Titel überwiegend lateinische Buchstaben (kein Kyrillisch/Koreanisch/…)."""
    buchst = [ch for ch in t if ch.isalpha()]
    return bool(buchst) and sum(ch.isascii() for ch in buchst) / len(buchst) > 0.9


def _iso_dur(s):
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    return sum(int(v or 0) * f for v, f in zip(m.groups(), (3600, 60, 1))) if m else 0


# ------------------------------------------------------------------ Radar (YouTube Data API)
def radar(begriffe, stunden=24, n=8):
    seit = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=stunden)).strftime("%Y-%m-%dT%H:%M:%SZ")
    ids, treffer = [], {}
    for b in begriffe:
        r = P.http("https://www.googleapis.com/youtube/v3/search?" + urllib.parse.urlencode(dict(
            part="snippet", q=b, type="video", videoDuration="short", order="viewCount", publishedAfter=seit,
            maxResults=n, relevanceLanguage="en")), headers=P._yt_h())
        for it in r.get("items", []):
            vid = it["id"]["videoId"]
            treffer.setdefault(vid, b)
            if vid not in ids:
                ids.append(vid)
    out = []
    jetzt = datetime.datetime.now(datetime.timezone.utc)
    for i in range(0, len(ids), 50):
        r = P.http("https://www.googleapis.com/youtube/v3/videos?" + urllib.parse.urlencode(dict(
            part="snippet,statistics,contentDetails", id=",".join(ids[i:i + 50]))), headers=P._yt_h())
        for v in r.get("items", []):
            sn, st = v["snippet"], v.get("statistics", {})
            pub = datetime.datetime.fromisoformat(sn["publishedAt"].replace("Z", "+00:00"))
            h = max((jetzt - pub).total_seconds() / 3600, 0.25)
            views = int(st.get("viewCount", 0))
            text = sn.get("title", "") + " " + sn.get("description", "")
            out.append(dict(id=v["id"], url=f"https://www.youtube.com/shorts/{v['id']}", titel=sn.get("title", ""),
                            kanal=sn.get("channelTitle", ""), begriff=treffer.get(v["id"]), alter_h=round(h, 1),
                            aufrufe=views, pro_stunde=int(views / h), likes=int(st.get("likeCount", 0)),
                            kommentare=int(st.get("commentCount", 0)),
                            like_quote=round(int(st.get("likeCount", 0)) / views * 100, 2) if views else 0,
                            laenge=_iso_dur(v.get("contentDetails", {}).get("duration")),
                            hashtags=sorted(set(h.lower() for h in re.findall(r"#\w+", text)))[:15],
                            tags=sn.get("tags", [])[:15]))
    out = [v for v in out if englisch(v["titel"])]  # Kanal ist komplett englisch
    out.sort(key=lambda x: -x["pro_stunde"])
    STIL.mkdir(parents=True, exist_ok=True)
    data = dict(zeit=datetime.datetime.now().isoformat(timespec="minutes"), stunden=stunden, begriffe=begriffe, videos=out)
    (STIL / "radar.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    for v in out[:12]:
        print(f"{v['pro_stunde']:>9,}/h  {v['aufrufe']:>10,}  {v['laenge']:>3}s  {v['kanal'][:18]:18} | {v['titel'][:60]}")
    return data


# ------------------------------------------------------------------ Messungen
def schnitte(mp4):
    """Szenenwechsel (harte Schnitte) über ffmpeg scdet."""
    r = subprocess.run([C.FFMPEG, "-hide_banner", "-i", str(mp4), "-vf", "scale=320:-2,scdet=threshold=12", "-an", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="ignore")
    return [round(float(t), 2) for t in re.findall(r"lavfi\.scd\.time:\s*([\d.]+)", r.stderr)]


def worte(mp4):
    from faster_whisper import WhisperModel
    import numpy as np
    raw = subprocess.run([C.FFMPEG, "-v", "error", "-i", str(mp4), "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                         capture_output=True).stdout
    if not raw:
        return []
    global _WM
    try:
        _WM
    except NameError:
        _WM = WhisperModel("base", device="cpu", compute_type="int8")
    segs, _ = _WM.transcribe(np.frombuffer(raw, dtype=np.float32), word_timestamps=True, vad_filter=True)
    return [dict(w=w.word.strip(), s=round(w.start, 2)) for s in segs for w in (s.words or [])]


def streifen(mp4, ziel, dauer):
    """Bildstreifen mit Zeitstempel: erste 3 s dicht (Hook), danach alle ~dauer/10 s."""
    ts = [0.0, 0.4, 0.8, 1.3, 2.0, 3.0] + [round(3 + (dauer - 3.2) * k / 9, 1) for k in range(1, 10)]
    files = []
    for i, t in enumerate(ts):
        f = ziel / f"f{i:02d}.jpg"
        subprocess.run([C.FFMPEG, "-v", "error", "-y", "-ss", str(t), "-i", str(mp4), "-frames:v", "1", "-vf",
                        f"scale=300:-2,drawtext=fontfile='{FONT}':text='{t:.1f}s':x=6:y=6:fontsize=22:fontcolor=yellow:box=1:boxcolor=black@0.7",
                        str(f)], capture_output=True)
        if f.exists():
            files.append(f)
    sheet = ziel / "streifen.jpg"
    if files:
        lst = ziel / "l.txt"
        subprocess.run([C.FFMPEG, "-v", "error", "-y", "-i", str(ziel / "f%02d.jpg"), "-vf", "tile=8x2:padding=4",
                        "-frames:v", "1", str(sheet)], capture_output=True)
        for f in files:
            f.unlink()
        lst.unlink(missing_ok=True)
    return sheet if sheet.exists() else None


STIL_PROMPT = """You are an expert analyst of viral short-form video (YouTube Shorts / TikTok / Reels). Topic: "{begriff}".
Below are the {n} fastest-growing Shorts of the last {stunden} h for this topic (real numbers from the YouTube API) with measurements.
For each video there is a frame strip image (Read it!): file {{id}}/streifen.jpg - 16 frames with timestamps (first 6 frames = first 3 seconds).

DATA:
{daten}

TASK: analyse POINT BY POINT, as precisely as possible, what makes these videos go viral, so we can REPLICATE (and improve) it
for our own clips from licensed stream footage (we cannot copy their footage, only their style and structure):
1. Hook (second 0-1 and 0-3): what is shown/said/written, text formula, visual trick.
2. Editing: average shot length, cut rhythm, jump cuts, zoom/punch-ins, speed ramps, transitions, b-roll, memes, freeze frames.
3. Framing/layout: full-frame, split-screen, facecam position, crop, borders, background.
4. Captions/text: font look, size, colors, highlight words, words per line, position, animation (pop, bounce, karaoke),
   emojis, headline/title bar.
5. Animation / motion graphics (if any): style, what is animated, how often.
6. Sound: music/SFX hints (from the transcript gaps and loudness), voice-over or original audio.
7. Story structure + length + ending (loop, cliffhanger, CTA).
8. Topics/angles + title formulas + hashtags that repeat.
9. What would make it even MORE viral than these (concrete).
Be concrete and measurable. Do not invent numbers - use the measurements.

Answer ONLY with JSON:
{{"zusammenfassung":"3-4 sentences German",
"punkte":[{{"bereich":"Hook|Schnitt|Layout|Untertitel|Animation|Sound|Struktur|Themen|Hashtags|Verbesserung","beobachtung":"German, concrete","beleg":"which video ids / timestamps","nachbauen":"German: exactly how we replicate it"}}],
"titel_formeln":["English title/headline patterns with placeholders"],
"hashtags":["#…"],
"rezept":{{"laenge_s":[min,max],"schnitt_alle_s":1.8,"woerter_pro_untertitel":1-3,"untertitel_position":"mitte|unten|oben",
"highlight_farbe":"#hex","zoom_haeufigkeit":"jeder_schnitt|jeder_zweite|selten","layout":"vollbild|split|facecam_oben",
"headline":"immer|nur_anfang|nie","cold_open":true,"loop_ende":true,"pausen_max_s":0.35,
"editor_hinweise":"English, 3-6 bullet-style sentences for the AI editor that plans our reels"}}}}"""


def analyse(begriff, n=4, stunden=48):
    data = radar([begriff], stunden=stunden, n=10)
    vids = [v for v in data["videos"] if 8 <= v["laenge"] <= 90 and englisch(v["titel"])][:n]
    if not vids:
        raise SystemExit("Keine passenden Shorts gefunden.")
    k = key(begriff)
    ziel = STIL / k
    if ziel.exists():
        shutil.rmtree(ziel)
    ziel.mkdir(parents=True)
    import yt_dlp
    zeilen = []
    for v in vids:
        vd = ziel / v["id"]; vd.mkdir()
        mp4 = vd / "v.mp4"
        try:
            with yt_dlp.YoutubeDL(dict(format="bv*[height<=720]+ba/b[height<=720]/bv*+ba/b", outtmpl=str(vd / "v.%(ext)s"),
                                       merge_output_format="mp4", ffmpeg_location=str(pathlib.Path(C.FFMPEG).parent),
                                       quiet=True, no_warnings=True, noplaylist=True)) as y:
                y.download([v["url"]])
        except Exception as e:  # noqa
            print("Download fehlgeschlagen:", v["id"], str(e)[:120]); continue
        if not mp4.exists():
            cands = list(vd.glob("v.*"))
            if not cands:
                continue
            mp4 = cands[0]
        dur = C.duration(str(mp4))
        cuts = schnitte(mp4)
        ws = worte(mp4)
        loud = C.loudness(str(mp4))
        m = dict(dauer=round(dur, 1), schnitte=len(cuts), schnitt_alle_s=round(dur / (len(cuts) + 1), 2),
                 erster_schnitt_s=cuts[0] if cuts else None, schnitt_zeiten=cuts[:40],
                 worte_pro_s=round(len(ws) / dur, 2) if dur else 0,
                 erste_3s=" ".join(w["w"] for w in ws if w["s"] < 3), transkript=" ".join(w["w"] for w in ws)[:700],
                 lautheit_median_db=round(statistics.median(loud), 1) if loud else None)
        streifen(mp4, vd, dur)
        mp4.unlink(missing_ok=True)  # nur Analyse – Video sofort löschen
        v["messung"] = m
        (vd / "info.json").write_text(json.dumps(v, ensure_ascii=False, indent=1), encoding="utf-8")
        zeilen.append(f"- id {v['id']} | {v['titel']} | channel {v['kanal']} | {v['aufrufe']:,} views in {v['alter_h']} h "
                      f"({v['pro_stunde']:,}/h) | likes {v['like_quote']}% | hashtags {' '.join(v['hashtags'])}\n  measurements: "
                      + json.dumps(m, ensure_ascii=False))
        print(f"gemessen: {v['id']}  {dur:.0f}s, {len(cuts)} Schnitte (alle {m['schnitt_alle_s']}s), {m['worte_pro_s']} Worte/s")
    if not zeilen:
        raise SystemExit("Kein Video konnte analysiert werden.")
    prompt = STIL_PROMPT.format(begriff=begriff, n=len(zeilen), stunden=stunden, daten="\n".join(zeilen))
    S = __import__("reel").SCHLANK
    try:
        res = ki.text_antwort(prompt, timeout=1500, cwd=str(ziel), system=S[1], claude_zusatz=S[2:])
    except RuntimeError as e:
        raise SystemExit("KI-Fehler: " + str(e)[-800:])
    mm = re.search(r"\{.*\}", res, re.S)
    if not mm:
        raise SystemExit("Keine Analyse erhalten:\n" + res[-800:])
    an = json.loads(mm.group(0))
    an.update(begriff=begriff, key=k, zeit=datetime.datetime.now().isoformat(timespec="minutes"),
              videos=[dict((x, v.get(x)) for x in ("id", "url", "titel", "kanal", "aufrufe", "pro_stunde", "alter_h",
                                                  "like_quote", "laenge", "hashtags", "messung")) for v in vids if v.get("messung")])
    (STIL / f"{k}.json").write_text(json.dumps(an, ensure_ascii=False, indent=1), encoding="utf-8")
    print("Stil-Profil gespeichert:", STIL / f"{k}.json")
    print(an.get("zusammenfassung", ""))
    return an


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("modus", choices=["radar", "analyse"])
    ap.add_argument("--begriffe", default="")
    ap.add_argument("--begriff", default="")
    ap.add_argument("--stunden", type=int, default=24)
    ap.add_argument("--n", type=int, default=4)
    a = ap.parse_args()
    if a.modus == "radar":
        radar([b.strip() for b in a.begriffe.split("|") if b.strip()], a.stunden)
    else:
        analyse(a.begriff, a.n, max(a.stunden, 48))


if __name__ == "__main__":
    sys.exit(main())
