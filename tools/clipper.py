# -*- coding: utf-8 -*-
"""Lokaler Clipper: langes Video -> Kandidaten -> 9:16-Shorts mit Untertiteln. Kostenlos, offline.

Nur fuer Material, das du nutzen DARFST (eigene Aufnahmen, Clipping-Kampagnen mit Freigabe des Creators).

  python clipper.py analyse  input\\video.mp4            -> output\\<name>\\kandidaten.json + transkript.txt
  python clipper.py schneide input\\video.mp4 --top 5     -> output\\<name>\\clip_01.mp4 ...
  python clipper.py schneide input\\video.mp4 --von 312.5 --bis 341 --hook "Das hat niemand kommen sehen"
"""
import argparse, json, os, re, subprocess, sys, pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
import shutil
# ffmpeg: zuerst die Windows-Installation aus scripts/setup (LOCALAPPDATA), sonst ffmpeg aus dem PATH (macOS/Linux)
FF = pathlib.Path(os.environ.get("LOCALAPPDATA") or pathlib.Path.home()) / "ffmpeg/ffmpeg-9.0.2-essentials_build/bin"
if (FF / "ffmpeg.exe").exists():
    FFMPEG, FFPROBE = str(FF / "ffmpeg.exe"), str(FF / "ffprobe.exe")
else:
    FFMPEG, FFPROBE = shutil.which("ffmpeg") or "ffmpeg", shutil.which("ffprobe") or "ffprobe"

# CPU schonen ohne Qualitätsverlust (29.11.): niedrigere Prozess-Priorität (Windows: BELOW_NORMAL, wird an
# ffmpeg-Unterprozesse vererbt) -> der PC bleibt bedienbar, Ergebnisse sind identisch, nur bei Last etwas langsamer.
# Rechen-Threads = Kerne - 1, damit ein Kern für Browser/Desktop frei bleibt. SOLOCUT_VOLLGAS=1 schaltet beides ab.
THREADS = max(1, (os.cpu_count() or 4) - 1) if os.environ.get("SOLOCUT_VOLLGAS") != "1" else (os.cpu_count() or 4)
if os.name == "nt" and os.environ.get("SOLOCUT_VOLLGAS") != "1":
    try:
        import ctypes, ctypes.wintypes as _wt
        _k = ctypes.windll.kernel32
        _k.GetCurrentProcess.restype = _wt.HANDLE  # 64-bit-Handle, sonst schlägt SetPriorityClass still fehl
        _k.SetPriorityClass.argtypes = (_wt.HANDLE, _wt.DWORD)
        _k.SetPriorityClass(_k.GetCurrentProcess(), 0x00004000)  # BELOW_NORMAL
    except Exception:  # noqa
        pass
os.environ.setdefault("OMP_NUM_THREADS", str(THREADS))
HYPE = re.compile(r"\b(oh my god|no way|what|bro|wtf|holy|let'?s go|insane|crazy|alter|krass|digga|nein|was)\b", re.I)


def ton(video, a, b, sr=16000):
    """EXAKTER Ton-Ausschnitt a..b (Sekunden) als float32 mono.
    01.12. (der Referenz Bodycount): `ffmpeg -ss X -i datei -vn` springt in unseren Quellen bei ~50 % der Startpunkte
    falsch (landet am nächsten 2-s-Keyframe, bis +1,5 s; gemessen 69 von 141 Positionen) -> alle Modell- und
    Ausrichtungszeiten waren je nach Fensterbeginn um bis zu 1,5 s versetzt. Deshalb wird der Ton je Quelle EINMAL komplett
    dekodiert (Zeitachse wie beim Render, Lücken mit Stille aufgefüllt) und als 16-bit-PCM zwischengespeichert; jeder
    Ausschnitt ist danach sample-genau und schneller als ein neuer ffmpeg-Aufruf."""
    import numpy as np
    video = pathlib.Path(video)
    cache = video.with_name(f"{video.name}.ton{sr}.s16")
    if not cache.exists() or cache.stat().st_size == 0 or cache.stat().st_mtime < video.stat().st_mtime:
        tmp = cache.with_suffix(f".tmp{os.getpid()}")
        r = subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(video), "-vn", "-ac", "1", "-ar", str(sr),
                            "-af", "aresample=async=1:first_pts=0", "-f", "s16le", str(tmp)], capture_output=True)
        if r.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
            tmp.unlink(missing_ok=True)
            # Notfall: Ausgabe-Seek (ab Dateianfang dekodieren, langsam aber exakt)
            raw = subprocess.run([FFMPEG, "-v", "error", "-i", str(video), "-ss", f"{max(0.0, a):.3f}", "-t", f"{b - max(0.0, a):.3f}",
                                  "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"], capture_output=True).stdout
            return np.frombuffer(raw, dtype=np.float32).copy()
        os.replace(tmp, cache)
    m = np.memmap(cache, dtype="<i2", mode="r")
    i0, i1 = int(round(max(0.0, a) * sr)), int(round(max(0.0, b) * sr))
    return (np.asarray(m[i0:min(i1, len(m))], dtype=np.float32) / 32768.0)


def outdir(video):
    d = ROOT / "output" / pathlib.Path(video).stem
    d.mkdir(parents=True, exist_ok=True)
    return d


def duration(video):
    r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video],
                       capture_output=True, text=True)
    return float(r.stdout.strip())


def loudness(video):
    """Lautheit pro Sekunde (RMS dB) ueber ffmpeg astats."""
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", video, "-vn", "-af",
                        "aresample=16000,asetnsamples=16000,astats=metadata=1:reset=1,"
                        "ametadata=print:key=lavfi.astats.Overall.RMS_level", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="ignore")
    vals = [float(v) if v not in ("-inf", "inf") else -90.0
            for v in re.findall(r"RMS_level=(-?[\d.]+|-inf)", r.stderr)]
    return vals


def transcribe(video, d, model="small"):
    cache = d / "woerter.json"
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    from faster_whisper import WhisperModel
    import numpy as np
    raw = subprocess.run([FFMPEG, "-v", "error", "-i", video, "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout  # ohne PyAV (Versionskonflikt)
    audio = np.frombuffer(raw, dtype=np.float32)
    m = WhisperModel(model, device="cpu", compute_type="int8")
    segs, _ = m.transcribe(audio, word_timestamps=True, vad_filter=True)
    words = [dict(w=w.word.strip(), s=round(w.start, 2), e=round(w.end, 2))
             for s in segs for w in (s.words or [])]
    cache.write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
    return words


def analyse(video, win=30, step=5, top=10):
    d = outdir(video)
    words = transcribe(video, d)
    loud = loudness(video)
    dur = duration(video)
    base = sorted(loud)[len(loud) // 2] if loud else -30
    cands = []
    t = 0.0
    while t + win <= dur:
        seg = loud[int(t):int(t + win)]
        peak = max(seg) - base if seg else 0
        ws = [w for w in words if t <= w["s"] < t + win]
        text = " ".join(w["w"] for w in ws)
        rate = len(ws) / win
        hype = len(HYPE.findall(text))
        score = round(peak * 0.5 + rate * 2 + hype * 3, 2)
        cands.append(dict(von=t, bis=t + win, score=score, peak_db=round(peak, 1), hype=hype, text=text[:400]))
        t += step
    cands.sort(key=lambda c: -c["score"])
    picked = []
    for c in cands:  # keine Ueberlappung
        if all(c["bis"] <= p["von"] or c["von"] >= p["bis"] for p in picked):
            picked.append(c)
        if len(picked) >= top:
            break
    (d / "kandidaten.json").write_text(json.dumps(picked, ensure_ascii=False, indent=1), encoding="utf-8")
    lines, cur, start = [], [], None
    for w in words:
        start = w["s"] if start is None else start
        cur.append(w["w"])
        if w["w"].endswith((".", "?", "!")) or len(cur) > 18:
            lines.append(f"[{start:7.1f}] " + " ".join(cur)); cur, start = [], None
    (d / "transkript.txt").write_text("\n".join(lines), encoding="utf-8")
    print(f"{len(picked)} Kandidaten -> {d / 'kandidaten.json'}")
    for i, p in enumerate(picked, 1):
        print(f"{i:2}. {p['von']:7.1f}-{p['bis']:7.1f}s  score {p['score']}  | {p['text'][:90]}")


def ass_time(t):
    h, r = divmod(max(t, 0), 3600); m, s = divmod(r, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def write_ass(words, von, bis, hook, path):
    hdr = ("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n[V4+ Styles]\n"
           "Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, BorderStyle, Outline, Shadow, Alignment, MarginV\n"
           "Style: Cap,Arial Black,78,&H00FFFFFF,&H00000000,&H64000000,1,1,6,2,2,520\n"
           "Style: Hook,Arial Black,62,&H00000000,&H00FFFFFF,&H00FFFFFF,1,3,18,0,8,170\n\n"
           "[Events]\nFormat: Layer, Start, End, Style, Text\n")
    ev = []
    if hook:
        ev.append(f"Dialogue: 0,{ass_time(0)},{ass_time(min(3.5, bis - von))},Hook,{hook}")
    ws = [w for w in words if von <= w["s"] < bis]
    for i in range(0, len(ws), 3):  # 3 Woerter pro Einblendung
        g = ws[i:i + 3]
        ev.append(f"Dialogue: 0,{ass_time(g[0]['s'] - von)},{ass_time(g[-1]['e'] - von)},Cap,"
                  + " ".join(x["w"] for x in g).upper())
    path.write_text(hdr + "\n".join(ev), encoding="utf-8-sig")


def cut(video, von, bis, hook, out, words):
    ass = out.with_suffix(".ass")
    write_ass(words, von, bis, hook, ass)
    assf = str(ass).replace("\\", "/").replace(":", "\\:")
    vf = ("[0:v]split[a][b];[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=20:2[bg];"
          "[b]scale=1080:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,ass='" + assf + "'[v]")
    subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-ss", str(von), "-to", str(bis), "-i", video,
                    "-filter_complex", vf, "-map", "[v]", "-map", "0:a?", "-c:v", "libx264", "-crf", "20",
                    "-preset", "medium", "-c:a", "aac", "-b:a", "160k", "-r", "30", str(out)], check=True)
    print("->", out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("modus", choices=["analyse", "schneide"])
    ap.add_argument("video")
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--laenge", type=int, default=30)
    ap.add_argument("--von", type=float); ap.add_argument("--bis", type=float)
    ap.add_argument("--hook", default="")
    a = ap.parse_args()
    if a.modus == "analyse":
        return analyse(a.video, win=a.laenge, top=max(a.top, 10))
    d = outdir(a.video)
    words = transcribe(a.video, d)
    if a.von is not None:
        n = len(list(d.glob("clip_*.mp4"))) + 1
        return cut(a.video, a.von, a.bis, a.hook, d / f"clip_{n:02d}.mp4", words)
    kf = d / "kandidaten.json"
    if not kf.exists():
        analyse(a.video, win=a.laenge)
    for i, c in enumerate(json.loads(kf.read_text(encoding="utf-8"))[:a.top], 1):
        cut(a.video, c["von"], c["bis"], c.get("hook", a.hook), d / f"clip_{i:02d}.mp4", words)


if __name__ == "__main__":
    sys.exit(main())
