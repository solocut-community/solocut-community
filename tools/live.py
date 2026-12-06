# -*- coding: utf-8 -*-
"""Live-Wächter: Ist der Streamer live? -> Stream im Hintergrund aufnehmen und alle ~30 Min. den neuen Teil
an die Clip-Fabrik geben (Clips entstehen schon WÄHREND des Streams, solange das Thema heiß ist).

  python live.py check     # vom Autopilot alle 30 Min. aufgerufen
"""
import datetime, json, os, subprocess, sys, pathlib, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import clipper as C  # noqa: E402
import fabrik as F  # noqa: E402

LIVE = C.ROOT / "input" / "live"
ST = C.ROOT / "dashboard" / "live_state.json"
CHUNK_MIN = 30


def st():
    return json.loads(ST.read_text(encoding="utf-8")) if ST.exists() else {}


def save(s):
    ST.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")


def live_urls(c):
    n = c.get("name", "").strip().lstrip("@")
    urls = [u for u in c.get("live_kanaele", []) if u]
    if n and not urls:
        urls = [f"https://www.twitch.tv/{n}", f"https://kick.com/{n}", f"https://www.youtube.com/@{n}/live"]
    return urls


def ist_live(url):
    import yt_dlp
    try:
        with yt_dlp.YoutubeDL(dict(quiet=True, no_warnings=True, skip_download=True)) as y:
            i = y.extract_info(url, download=False)
        return bool(i.get("is_live")) or i.get("live_status") == "is_live", i.get("title", "")
    except Exception:  # noqa
        return False, ""


def laeuft(pid):
    if not pid:
        return False
    r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
    return str(pid) in r.stdout


def dauer(f):
    try:
        return C.duration(str(f))
    except Exception:  # noqa
        return 0.0


def chunk(rec, von, bis, nr):
    out = LIVE / f"{rec.stem}_teil{nr:02d}.mp4"
    subprocess.run([C.FFMPEG, "-v", "error", "-y", "-ss", f"{von:.1f}", "-i", str(rec), "-t", f"{bis - von:.1f}",
                    "-c", "copy", str(out)], check=True)
    return out


def check():
    c, s = F.cfg(), st()
    if not c.get("name") and not c.get("live_kanaele"):
        print("Kein Streamer eingetragen."); return
    LIVE.mkdir(parents=True, exist_ok=True)
    rec = s.get("aufnahme")
    if rec and not laeuft(rec.get("pid")):  # Stream vorbei -> letzten Teil verarbeiten
        f = pathlib.Path(rec["datei"])
        if f.exists():
            d = dauer(f)
            if d - rec.get("verarbeitet_bis", 0) > 60:
                teil = chunk(f, rec.get("verarbeitet_bis", 0), d, rec.get("teil", 0) + 1)
                subprocess.run([sys.executable, "-W", "ignore", str(pathlib.Path(__file__).parent / "fabrik.py"), "lokal", str(teil)])
        s.setdefault("verlauf", []).insert(0, dict(rec, ende=datetime.datetime.now().isoformat(timespec="minutes")))
        s["verlauf"] = s["verlauf"][:20]
        s.pop("aufnahme", None); save(s)
        print("Stream beendet, letzter Teil verarbeitet.")
        rec = None
    if rec:  # Aufnahme läuft -> neuen halbstündigen Teil an die Fabrik
        f = pathlib.Path(rec["datei"])
        d = dauer(f) if f.exists() else 0
        if d - rec.get("verarbeitet_bis", 0) >= CHUNK_MIN * 60:
            nr = rec.get("teil", 0) + 1
            teil = chunk(f, rec.get("verarbeitet_bis", 0), d - 5, nr)
            rec.update(teil=nr, verarbeitet_bis=d - 5); s["aufnahme"] = rec; save(s)
            subprocess.run([sys.executable, "-W", "ignore", str(pathlib.Path(__file__).parent / "fabrik.py"), "lokal", str(teil)])
        print(f"Aufnahme läuft ({d / 60:.0f} Min.)")
        return
    for u in live_urls(c):
        live, titel = ist_live(u)
        if not live:
            continue
        datei = LIVE / f"{F.slug(c.get('name'))}_{datetime.datetime.now():%Y%m%d_%H%M}.ts"
        p = subprocess.Popen([sys.executable, "-m", "yt_dlp", "-f", "best[height<=1080]/best", "--hls-use-mpegts", "--no-part",
                              "-o", str(datei), u], cwd=str(LIVE), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0))
        s["aufnahme"] = dict(url=u, titel=titel, datei=str(datei), pid=p.pid, start=datetime.datetime.now().isoformat(timespec="minutes"),
                             verarbeitet_bis=0, teil=0)
        save(s)
        print(f"LIVE erkannt: {u} – Aufnahme gestartet ({titel})")
        return
    print("Nicht live.")


if __name__ == "__main__":
    check()
