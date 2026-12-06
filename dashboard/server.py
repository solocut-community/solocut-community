# -*- coding: utf-8 -*-
"""Clipping-Dashboard: lokaler Server (nur 127.0.0.1), keine Zusatzpakete noetig.

Start:  python dashboard\\server.py      -> http://127.0.0.1:8777 (SOLOCUT_PORT ändert den Port)
Daten:  dashboard\\data.json (Kampagnen, Clips, Aufrufe, Trends)
"""
import json, os, re, sys, time, uuid, threading, subprocess, pathlib, mimetypes, webbrowser, datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, unquote, parse_qs

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import platforms as PF  # noqa: E402

DASH = pathlib.Path(__file__).resolve().parent
ROOT = DASH.parent
INPUT = ROOT / "input"
OUTPUT = ROOT / "output"
CLIPPER = ROOT / "tools" / "clipper.py"
REEL = ROOT / "tools" / "reel.py"
DATA = DASH / "data.json"
PORT = int(os.environ.get("SOLOCUT_PORT", "8777"))  # Community: eigener Port, kollidiert nicht mit anderen Installationen
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
AUTO_LOG = DASH / "auto_log.txt"

LOCK = threading.Lock()
JOBS = {}


# ------------------------------------------------------------------ data
def load():
    if DATA.exists():
        d = json.loads(DATA.read_text(encoding="utf-8"))
    else:
        d = {}
    d.setdefault("sources", {})
    d.setdefault("campaigns", [])
    d.setdefault("clips", {})
    d.setdefault("trends", {"updated": None, "items": []})
    return d


def save(d):
    tmp = DATA.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, DATA)


def today():
    return datetime.date.today().isoformat()


def state():
    with LOCK:
        d = load()
    INPUT.mkdir(exist_ok=True); OUTPUT.mkdir(exist_ok=True)
    sources = []
    for f in sorted(INPUT.iterdir()):
        if f.suffix.lower() not in VIDEO_EXT:
            continue
        meta = d["sources"].get(f.name, {})
        od = OUTPUT / f.stem
        kf = od / "kandidaten.json"
        cands = json.loads(kf.read_text(encoding="utf-8")) if kf.exists() else None
        sources.append(dict(name=f.name, stem=f.stem, size_mb=round(f.stat().st_size / 1e6, 1),
                            added=datetime.date.fromtimestamp(f.stat().st_mtime).isoformat(),
                            rechte=meta.get("rechte", "offen"), kampagne=meta.get("kampagne", ""),
                            notiz=meta.get("notiz", ""), kandidaten=cands,
                            analysed=cands is not None))
    clips = []
    for mp4 in sorted(list(OUTPUT.glob("*/clip_*.mp4")) + list(OUTPUT.glob("*/reel_*.mp4"))):
        rel = mp4.relative_to(ROOT).as_posix()
        meta = dict(d["clips"].get(rel, {}))
        rj = mp4.with_suffix(".json")
        if mp4.name.startswith("reel_") and rj.exists():  # Story-Reel: Hook/Score/Länge aus dem Schnittplan
            try:
                rm = json.loads(rj.read_text(encoding="utf-8"))
                meta.setdefault("hook", rm.get("hook", "")); meta.setdefault("bewertung", rm.get("score"))
                meta.setdefault("kampagne", rm.get("kampagne") or "")
                meta["reel"] = dict(laenge=rm.get("laenge"), schnitte=len(rm.get("stuecke", [])),
                                    warum=rm.get("warum", ""), risiko=rm.get("risiko", ""))
            except (OSError, ValueError):
                pass
        views = meta.get("views", [])
        clips.append(dict(path=rel, file=mp4.name, source=meta.get("source", mp4.parent.name),
                          created=meta.get("created") or datetime.date.fromtimestamp(mp4.stat().st_mtime).isoformat(),
                          hook=meta.get("hook", ""), von=meta.get("von"), bis=meta.get("bis"),
                          kampagne=meta.get("kampagne", d["sources"].get(_source_name(mp4.parent.name), {}).get("kampagne", "")),
                          status=meta.get("status", "erstellt"), uploads=meta.get("uploads", []),
                          views=views, aufrufe=(views[-1]["aufrufe"] if views else 0),
                          auszahlung=meta.get("auszahlung", 0), notiz=meta.get("notiz", ""),
                          bewertung=meta.get("bewertung"), reel=meta.get("reel"),
                          caption=(mp4.with_suffix(".txt").read_text(encoding="utf-8-sig")
                                   if mp4.with_suffix(".txt").exists() else "")))
    jobs = sorted(JOBS.values(), key=lambda j: -j["started"])[:15]
    auto = {}
    if AUTO_LOG.exists():
        lines = AUTO_LOG.read_text(encoding="utf-8").strip().splitlines()
        auto = {"letzter": lines[-1] if lines else ""}
    return dict(sources=sources, clips=clips, campaigns=d["campaigns"], trends=d["trends"], jobs=jobs,
                kampsuche=d.get("kampsuche", {}), autopilot=d.get("autopilot", {}), stil=stil_uebersicht(),
                today=today(), verbindungen=PF.status(), auto=auto)


def stil_uebersicht():
    sd = DASH / "stil"
    out = {"profile": [], "radar": None}
    if not sd.exists():
        return out
    for f in sd.glob("*.json"):
        try:
            j = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if f.name == "radar.json":
            out["radar"] = dict(zeit=j.get("zeit"), stunden=j.get("stunden"), begriffe=j.get("begriffe"), videos=j.get("videos", [])[:15])
        else:
            out["profile"].append(j)
    out["profile"].sort(key=lambda p: p.get("zeit", ""), reverse=True)
    return out


FABRIK_OUT = OUTPUT / "fabrik"


def _rj(p, default=None):
    try:
        return json.loads(pathlib.Path(p).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default


# Posting-Slots (deutsche Zeit) = US-Nachmittag/Abend, wenn das englische Publikum scrollt
SLOTS = ["17:00", "19:00", "21:00", "23:00", "01:00"]


def naechster_slot(plan, plattform, ab=None):
    """Nächster freier Slot dieser Plattform (mind. 20 Min. in der Zukunft)."""
    belegt = {x["zeit"] for x in plan if x["plattform"] == plattform and x.get("status") == "geplant"}
    start = ab or datetime.datetime.now() + datetime.timedelta(minutes=20)
    for tag in range(0, 14):
        d0 = (start + datetime.timedelta(days=tag)).date()
        for s in SLOTS:
            h, m = map(int, s.split(":"))
            t = datetime.datetime.combine(d0, datetime.time(h, m))
            if t >= start and t.isoformat(timespec="minutes") not in belegt:
                return t.isoformat(timespec="minutes")
    return (start + datetime.timedelta(days=14)).isoformat(timespec="minutes")


def plan_auto(plattformen, pro_tag=5, min_score=None):
    """Füllt die nächsten freien Slots mit den besten noch nicht geposteten/geplanten Clips.
    Regel gegen Repost-Abstrafung: pro Plattform und Tag höchstens 1 Variante je Moment."""
    with LOCK:
        d = load()
        if min_score is None:
            min_score = (d.get("autopilot") or {}).get("min_score") or 8
        plan = d.setdefault("plan", [])
        geplant ={(x["path"], x["plattform"]) for x in plan if x.get("status") in ("geplant", "gepostet")}
        clips = []
        for mp4 in FABRIK_OUT.glob("*/*.mp4") if FABRIK_OUT.exists() else []:
            rel = mp4.relative_to(ROOT).as_posix()
            if d["clips"].get(rel, {}).get("uploads"):
                continue
            meta = _rj(mp4.with_suffix(".json"), {}) or {}
            if (meta.get("score") or 0) < min_score or d["clips"].get(rel, {}).get("erledigt"):
                continue
            q = (meta.get("qualitaet") or {}).get("score", 100)
            if q < 60:  # Qualitätsprüfung nicht bestanden (schwarz, Standbild, Stille, kein Gesicht)
                continue
            # bei gleichem Score: bessere Bildqualität zuerst
            clips.append((meta.get("score") or 0, q, mp4.stat().st_mtime, rel, meta.get("moment") or rel))
        clips.sort(reverse=True)
        neu = 0
        for p in plattformen:
            cap = min(pro_tag, 5) if p == "youtube" else pro_tag
            tag_mom, tag_n = {}, {}
            for x in plan:
                if x["plattform"] == p and x.get("status") == "geplant":
                    t = x["zeit"][:10]
                    tag_n[t] = tag_n.get(t, 0) + 1
                    tag_mom.setdefault(t, set()).add((_rj((ROOT / x["path"]).with_suffix(".json"), {}) or {}).get("moment"))
            ab = None
            for sc, _q, _, rel, mom in clips:
                if (rel, p) in geplant:
                    continue
                for _ in range(10):
                    z = naechster_slot(plan, p, ab)
                    t = z[:10]
                    if tag_n.get(t, 0) < cap and mom not in tag_mom.get(t, set()):
                        break
                    ab = datetime.datetime.fromisoformat(z) + datetime.timedelta(minutes=1)
                else:
                    continue
                if datetime.datetime.fromisoformat(z) > datetime.datetime.now() + datetime.timedelta(days=2):
                    break  # höchstens ~2 Tage im Voraus planen
                plan.append(dict(id=f"{time.time():.3f}{neu}", path=rel, plattform=p, zeit=z, status="geplant", auto=True))
                geplant.add((rel, p)); tag_n[t] = tag_n.get(t, 0) + 1; tag_mom.setdefault(t, set()).add(mom)
                neu += 1; ab = None
        save(d)
    return neu


STREAMS = ROOT / "streams"
WAECHTER = ROOT / "tools" / "waechter.py"


def waechter_status():
    h = _rj(DASH / "waechter.json", {}) or {}
    h["laeuft"] = bool(h.get("ts")) and time.time() - h["ts"] < 150
    return h


def waechter_start():
    if waechter_status()["laeuft"]:
        return False
    pyw = pathlib.Path(sys.executable).with_name("pythonw.exe")
    subprocess.Popen([str(pyw if pyw.exists() else sys.executable), "-W", "ignore", str(WAECHTER)], cwd=str(ROOT),
                     creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0),
                     env=dict(os.environ, PYTHONIOENCODING="utf-8"), close_fds=True)
    return True


def _tail(p, n=40):
    try:
        with open(p, "rb") as f:
            f.seek(0, 2); size = f.tell(); f.seek(max(0, size - 60000))
            lines = f.read().decode("utf-8", "replace").splitlines()[-n:]
        return [json.loads(l) for l in lines if l.startswith("{")]
    except (OSError, ValueError):
        return []


def sitzungen():
    out = []
    for f in sorted(STREAMS.glob("*/session.json"), reverse=True)[:60] if STREAMS.exists() else []:
        s = _rj(f, {}) or {}
        out.append({k: s.get(k) for k in ("id", "plattform", "url", "start", "ende", "titel", "spiel", "peak", "nachrichten",
                                          "explosionen", "clips", "status", "dauer_min")})
    return out


def live_state():
    h = waechter_status()
    akt = None
    if h.get("sitzung"):
        s = _rj(STREAMS / h["sitzung"] / "session.json", {}) or {}
        s["chat_rate"] = (s.get("chat_rate") or [])[-120:]
        s["chat"] = _tail(STREAMS / h["sitzung"] / "chat.jsonl", 40)
        akt = s
    feed = _rj(STREAMS / "feed.json", {}) or {}
    return dict(waechter=h, aktuell=akt, sitzungen=sitzungen(), feed=(feed.get("items") or [])[:40], feed_zeit=feed.get("geprueft"),
                log=[l for l in (STREAMS / "waechter.log").read_text(encoding="utf-8", errors="replace").splitlines()[-30:]][::-1]
                if (STREAMS / "waechter.log").exists() else [])


def suche(q, limit=60):
    """Durchsucht alles Gesagte (Transkripte) und den Chat aller aufgezeichneten Streams."""
    q = q.strip().lower()
    if len(q) < 2:
        return []
    treffer = []
    sys.path.insert(0, str(ROOT / "tools"))
    import fabrik as FB
    for sf in sorted(STREAMS.glob("*/session.json"), reverse=True) if STREAMS.exists() else []:
        s = _rj(sf, {}) or {}
        for t in s.get("teile", []):  # Gesagtes (Wort-Zeitstempel je Teil)
            words = _rj(FB.WORK / FB.slug(t["work"]) / "woerter.json", []) or []
            text = [w["w"] for w in words]
            for i in range(len(words)):
                fenster = " ".join(text[i:i + 8]).lower()
                if fenster.startswith(q.split()[0]) and q in fenster:
                    w = words[i]
                    treffer.append(dict(sitzung=s["id"], titel=s.get("titel"), quelle="gesagt", sek=round(t["offset"] + w["s"]),
                                        datei=t["datei"], von=w["s"], text=" ".join(text[max(0, i - 6):i + 14])))
                    if len(treffer) >= limit:
                        return treffer
        chatf = sf.parent / "chat.jsonl"
        if chatf.exists():
            for line in chatf.open(encoding="utf-8-sig", errors="replace"):
                if q in line.lower():
                    try:
                        m = json.loads(line)
                    except ValueError:
                        continue
                    if q not in m.get("m", "").lower():
                        continue
                    teil = next((t for t in s.get("teile", []) if t["offset"] <= m["s"] < t["offset"] + t["dauer"]), None)
                    treffer.append(dict(sitzung=s["id"], titel=s.get("titel"), quelle="chat", sek=round(m["s"]), user=m.get("u"),
                                        datei=teil["datei"] if teil else s.get("aufnahme"),
                                        von=(m["s"] - teil["offset"]) if teil else m["s"], text=m.get("m", "")))
                    if len(treffer) >= limit:
                        return treffer
    return treffer


STRIPS = OUTPUT / "_strips"


def _clip_pfad(rel):
    p = (ROOT / rel).resolve()
    if FABRIK_OUT.resolve() not in p.parents or not p.exists() or p.suffix != ".mp4":
        raise ValueError("Nur Fabrik-Clips")
    return p


def spur_laden(rel):
    """Untertitel-Spur eines Clips für den Editor. Ältere Clips ohne Spur: einmalig anlegen (Wörter am Audio ausgerichtet)."""
    p = _clip_pfad(rel)
    f = p.with_suffix(".untertitel.json")
    if not f.exists():
        r = subprocess.run([sys.executable, "-W", "ignore", str(ROOT / "tools" / "fabrik.py"), "spur", str(p)], cwd=str(ROOT),
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if not f.exists():
            raise ValueError("Untertitel-Spur konnte nicht angelegt werden: " + (r.stderr or r.stdout or "")[-300:])
    spur = _rj(f, {}) or {}
    roh = p.parent / "_roh" / p.name
    vd = p.parent / "_untertitel_verlauf" / p.stem
    spur.update(roh=(roh.relative_to(ROOT).as_posix() if roh.exists() else None), clip=rel,
                verlauf=sorted({int(m.group(1)) for x in vd.glob("v*.json") if (m := re.match(r"v(\d+)", x.stem))}) if vd.exists() else [])
    return spur


def spur_speichern(body):
    """Speichert die bearbeitete Spur. Konfliktschutz über 'version', jede alte Version bleibt im Verlauf erhalten.
    Prüft jedes Wort (Text, Zeiten innerhalb der Clip-Stücke, Start < Ende) – kaputte Daten werden nie geschrieben."""
    p = _clip_pfad(body["path"])
    f = p.with_suffix(".untertitel.json")
    with LOCK:
        alt = _rj(f, None)
        if not alt:
            raise ValueError("Keine Spur vorhanden")
        if int(body.get("version") or 0) != int(alt.get("version") or 0):
            raise ValueError(f"Die Spur wurde inzwischen geändert (Version {alt.get('version')}). Bitte neu laden.")
        lo, hi = min(a for a, _ in alt["stuecke"]), max(b for _, b in alt["stuecke"])
        ws, ids, repariert = [], set(), 0
        for w in body.get("woerter") or []:
            t = str(w.get("w", "")).strip()[:40]
            if not t:  # leeres Wort = gelöscht (so steht es im Editor)
                continue
            try:
                s, e = round(float(w["s"]), 3), round(float(w["e"]), 3)
            except (TypeError, ValueError, KeyError):
                raise ValueError(f"Wort {t!r} hat keine gültige Zeit")
            # Kleine Zeitfehler reparieren statt das ganze Speichern abzulehnen (29.11.: 'ihn.' 102.635-102.625 aus der
            # automatischen Zeitkorrektur blockierte den Export): Zeiten in den Clip legen, Ende nach Start, max. 10 s
            s2 = min(max(s, lo - 0.5), hi + 0.9)
            e2 = min(max(e, s2 + 0.08), hi + 1.0, s2 + 10)
            if e2 <= s2:
                e2 = s2 + 0.08
            if (s2, e2) != (s, e):
                s, e, repariert = round(s2, 3), round(e2, 3), repariert + 1
            wid = str(w.get("id") or "")[:20] or f"m{len(ws)}"
            if wid in ids:
                raise ValueError(f"Doppelte Wort-ID {wid}")
            ids.add(wid)
            ws.append(dict({k: w.get(k) for k in ("quelle", "unsicher", "zeit_ok", "alternativ", "p", "t", "hinweis",
                                                     "manuell_text", "manuell_neu", "manuell_zeit", "quelle_alt", "text_auto") if k in w},
                           id=wid, w=t, s=s, e=e, an=bool(w.get("an", True))))
        ws.sort(key=lambda w: w["s"])
        vd = p.parent / "_untertitel_verlauf" / p.stem
        vd.mkdir(parents=True, exist_ok=True)
        ziel, k = vd / f"v{alt.get('version') or 0}.json", 1
        while ziel.exists():  # eine vorhandene Verlaufsversion wird NIE überschrieben (v1 = Original der Automatik)
            ziel, k = vd / f"v{alt.get('version') or 0}_{k}.json", k + 1
        ziel.write_text(json.dumps(alt, ensure_ascii=False), encoding="utf-8")
        neu = dict(alt, woerter=ws, version=int(alt.get("version") or 0) + 1, geprueft=bool(body.get("geprueft", alt.get("geprueft"))),
                   bearbeitet=datetime.datetime.now().isoformat(timespec="seconds"))
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(neu, ensure_ascii=False, indent=0), encoding="utf-8")
        os.replace(tmp, f)  # atomar: nie eine halb geschriebene Spur
    return dict(version=neu["version"], n=len(ws), repariert=repariert)


def untertitel(rel):
    """Alle Untertitel-Wörter eines Clips in Abspiel-Reihenfolge, mit ihrem Index in woerter.json (zum Korrigieren)."""
    p = (ROOT / rel).resolve()
    if FABRIK_OUT.resolve() not in p.parents or not p.exists():
        raise ValueError("Nur Fabrik-Clips")
    meta = _rj(p.with_suffix(".json"), {}) or {}
    mk = str(meta.get("moment", "")).split("#")[0]
    wf = ROOT / "fabrik" / mk / "woerter.json"
    if not mk or not wf.exists():
        raise ValueError("Für diesen Clip gibt es keine bearbeitbaren Untertitel.")
    ws = _rj(wf, []) or []
    off = float(meta.get("offset") or 0)
    out, t = [], 0.0
    for a, b in meta.get("stuecke") or []:
        for i, w in enumerate(ws):
            s = w["s"] - off
            if a <= s < b:
                out.append(dict(i=i, w=w["w"], t=round(t + s - a, 2)))
        t += b - a
    return dict(woerter=out, datei=str(wf.relative_to(ROOT)))


def filmstrip(rel):
    """Filmstreifen + Tonspur des Quellmaterials rund um einen Clip (für die Timeline im Studio). Wird zwischengespeichert."""
    p = (ROOT / rel).resolve()
    if FABRIK_OUT.resolve() not in p.parents or not p.exists():
        raise ValueError("Nur Fabrik-Clips")
    meta = _rj(p.with_suffix(".json"), {}) or {}
    src = pathlib.Path(meta.get("quelle", ""))
    segs = meta.get("segmente") or []
    if not src.exists() or not segs:
        raise ValueError("Quellmaterial fehlt")
    sys.path.insert(0, str(ROOT / "tools"))
    import clipper as CL
    dur = CL.duration(str(src))
    # Segmente sind in Abspiel-Reihenfolge (Cold Open kann später im Stream liegen) → ganzen Bereich abdecken
    a = max(0.0, min(min(s["von"] for s in segs) - 3, segs[0]["von"] - 10))
    b = min(dur, max(max(s["bis"] for s in segs) + 3, segs[-1]["bis"] + 10))
    STRIPS.mkdir(parents=True, exist_ok=True)
    key = re.sub(r"[^\w]+", "_", p.stem) + f"_{int(a * 10)}_{int(b * 10)}"
    img, wav = STRIPS / (key + ".jpg"), STRIPS / (key + "_wave.png")
    n = 24
    if not img.exists():
        subprocess.run([CL.FFMPEG, "-v", "error", "-y", "-ss", f"{a:.2f}", "-t", f"{b - a:.2f}", "-i", str(src), "-an",
                        "-vf", f"fps={n / max(b - a, 1):.4f},scale=-2:96,tile={n}x1", "-frames:v", "1", "-q:v", "5", str(img)],
                       capture_output=True, timeout=180)
    if not wav.exists():
        subprocess.run([CL.FFMPEG, "-v", "error", "-y", "-ss", f"{a:.2f}", "-t", f"{b - a:.2f}", "-i", str(src), "-vn",
                        "-filter_complex", "aformat=channel_layouts=mono,showwavespic=s=1600x80:colors=0x8aa4ff:scale=sqrt",
                        "-frames:v", "1", str(wav)], capture_output=True, timeout=180)
    return dict(von=round(a, 2), bis=round(b, 2), n=n, segmente=segs,
                bild=img.relative_to(ROOT).as_posix() if img.exists() else "",
                welle=wav.relative_to(ROOT).as_posix() if wav.exists() else "")


def fabrik_state():
    with LOCK:
        d = load()
    cfg = {**dict(name="", kanaele=[], live_kanaele=[], euro_pro_100k=100, clips_pro_tag=50, momente=10, varianten=5, hinweise=""),
           **(_rj(DASH / "streamer.json", {}) or {})}
    fs = _rj(DASH / "fabrik_state.json", {}) or {}
    clips = []
    tage = sorted([p for p in FABRIK_OUT.glob("*") if p.is_dir() and not p.name.startswith("_")], reverse=True)[:7] if FABRIK_OUT.exists() else []
    for tag in tage:
        # 30.11.: ALLE gerenderten Clips sichtbar – freigegeben, von der Endprüfung verworfen, Sichtung (< Schwelle)
        dateien = [(m, "freigegeben") for m in tag.glob("*.mp4")]
        dateien += [(m, "endpruefung") for m in tag.glob("_verworfen/*.mp4")]
        dateien += [(m, "sichtung") for m in tag.glob("_sichtung*/*.mp4")]
        for mp4, bereich in sorted(dateien, key=lambda x: x[0].stat().st_mtime, reverse=True):
            if mp4.name.startswith("_tmp_"):
                continue
            rel = mp4.relative_to(ROOT).as_posix()
            meta = _rj(mp4.with_suffix(".json"), {}) or {}
            m = d["clips"].get(rel, {})
            views = m.get("views", [])
            clips.append(dict(path=rel, tag=tag.name, file=mp4.name, bereich=bereich, punkte=meta.get("punkte_gutachter") or meta.get("punkte_gesamt"),
                              hook=meta.get("hook", ""), score=meta.get("score"),
                              flow=meta.get("flow", ""), laenge=meta.get("laenge"), moment=meta.get("moment", ""),
                              recycling=meta.get("recycling", False), warum=meta.get("warum", ""),
                              look=meta.get("look"), vod=meta.get("vod", ""), quelle_titel=meta.get("quelle_titel", ""),
                              zusammenfassung=meta.get("zusammenfassung", ""), bearbeitet=meta.get("bearbeitet", ""),
                              segmente=meta.get("segmente", []), score_details=meta.get("score_details") or {},
                              hook_pool=[h for h in (fs.get("momente", {}).get(meta.get("moment", ""), {}).get("hook_pool") or []) if h != meta.get("hook")][:8],
                              erstellt=meta.get("erstellt", ""), editierbar=bool(meta.get("quelle")) and pathlib.Path(meta.get("quelle", "")).exists(),
                              caption=(mp4.with_suffix(".txt").read_text(encoding="utf-8-sig") if mp4.with_suffix(".txt").exists() else ""),
                              thumb=(mp4.with_suffix(".jpg").relative_to(ROOT).as_posix() if mp4.with_suffix(".jpg").exists() else ""),
                              uploads=m.get("uploads", []), aufrufe=(views[-1]["aufrufe"] if views else 0),
                              status=m.get("status", "erstellt"), erledigt=m.get("erledigt", []),
                              qualitaet=meta.get("qualitaet") or {}, cover_ms=meta.get("cover_ms"), kamera=meta.get("kamera") or 0,
                              gutachten=meta.get("gutachten", ""), score_planer=meta.get("score_planer"),
                              score_gutachter=meta.get("score_gutachter"), hook_gutachter=bool(meta.get("hook_gutachter"))))
    alle = [dict(path=p, aufrufe=(m.get("views") or [{}])[-1].get("aufrufe", 0), uploads=m.get("uploads", []))
            for p, m in d["clips"].items()]
    views_total = sum(x["aufrufe"] or 0 for x in alle)
    heute_posts = sum(1 for x in alle for u in x["uploads"] if u.get("datum") == today())
    vods = sorted(((k, v) for k, v in fs.get("vods", {}).items()), key=lambda kv: kv[1].get("datum", ""), reverse=True)[:12]
    wissen = _rj(DASH / "wissen.json", {}) or {}
    jobs = sorted(JOBS.values(), key=lambda j: -j["started"])[:10]
    return dict(today=today(), cfg=cfg, clips=clips, heute_erstellt=fs.get("tage", {}).get(today(), 0),
                momente=len(fs.get("momente", {})), vods=[dict(id=k, **v) for k, v in vods], live=_rj(DASH / "live_state.json", {}) or {},
                kpi=dict(aufrufe=views_total, euro=round(views_total / 100000 * cfg.get("euro_pro_100k", 100), 2),
                         gepostet_heute=heute_posts),
                autopilot=d.get("autopilot", {}), verbindungen=PF.status(), wissen=wissen, stil=stil_uebersicht(), jobs=jobs,
                plan=sorted([x for x in d.get("plan", []) if x.get("status") != "gepostet" or x.get("zeit", "") >= (datetime.datetime.now() - datetime.timedelta(days=2)).isoformat()],
                            key=lambda x: x.get("zeit", "")),
                lernen=_rj(DASH / "lernen.json", {}) or {}, slots=SLOTS, waechter=waechter_status(),
                community=len(fs.get("community", {})), ig_stats=bool((PF.status().get("instagram") or {}).get("statistik")))


def _source_name(stem):
    for f in INPUT.iterdir() if INPUT.exists() else []:
        if f.stem == stem:
            return f.name
    return stem


# ------------------------------------------------------------------ jobs
def run_job(kind, label, args, on_done=None, script=None):
    jid = uuid.uuid4().hex[:8]
    job = dict(id=jid, kind=kind, label=label, status="laeuft", log="", started=time.time(), ended=None)
    JOBS[jid] = job

    def work():
        try:
            p = subprocess.run([sys.executable, "-W", "ignore", str(script or CLIPPER)] + args, cwd=str(ROOT),
                               capture_output=True, text=True, encoding="utf-8", errors="replace",
                               env=dict(os.environ, PYTHONIOENCODING="utf-8"),
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            job["log"] = (p.stdout + "\n" + p.stderr).strip()[-4000:]
            if p.returncode == 0:
                job["status"] = "fertig"
                if on_done:
                    on_done()
            else:
                job["status"] = "fehler"
        except Exception as e:  # noqa
            job["status"] = "fehler"; job["log"] = str(e)
        job["ended"] = time.time()

    threading.Thread(target=work, daemon=True).start()
    return jid


def run_task(kind, label, fn):
    """Python-Funktion als Hintergrund-Aufgabe; fn(job) liefert Log-Text."""
    if any(j["kind"] == kind and j["status"] == "laeuft" for j in JOBS.values()):
        raise ValueError("Diese Aufgabe läuft bereits.")
    jid = uuid.uuid4().hex[:8]
    job = dict(id=jid, kind=kind, label=label, status="laeuft", log="", started=time.time(), ended=None)
    JOBS[jid] = job

    def work():
        try:
            job["log"] = (fn(job) or "")[-4000:]
            job["status"] = "fertig"
        except Exception as e:  # noqa
            job["status"] = "fehler"; job["log"] = (job.get("log", "") + "\n" + str(e)).strip()[-4000:]
        job["ended"] = time.time()

    threading.Thread(target=work, daemon=True).start()
    return jid


# ------------------------------------------------------------------ Trends per KI (Community: tools/ki.py; Websuche nur mit Claude)
if str(ROOT / "tools") not in sys.path:  # ki.py liegt in tools/, auch beim Start über scripts/start-dev
    sys.path.insert(0, str(ROOT / "tools"))
import ki  # noqa: E402
WEB = ["--allowedTools", "WebSearch", "WebFetch"]


def ki_web(prompt, timeout):
    try:
        return ki.text_antwort(prompt, timeout=timeout, cwd=str(DASH), claude_zusatz=WEB)
    except RuntimeError as e:
        raise RuntimeError("KI-Fehler: " + str(e)[-1500:])
TREND_PROMPT = """Du bist der Trend-Rechercheur für das Clipping-Dashboard (heute: {today}).
Recherchiere mit WebSearch/WebFetch GRÜNDLICH und AKTUELL (letzte 7–14 Tage):
1. Welche Themen/Games/Events gerade auf TikTok, Instagram Reels, YouTube Shorts viral gehen und gutes Clip-Potenzial haben.
2. Welche Streamer/Creator gerade am meisten geclippt werden – NUR englischsprachige Streamer/Creator (Twitch/Kick/YouTube, US/UK/international). Der Clip-Kanal des Nutzers ist komplett englisch - keine deutschsprachigen Streamer vorschlagen.
3. Welche Clipping-Kampagnen (Content Rewards, Whop u. a.) gerade gut zahlen (CPM in $ pro 1.000 Aufrufe), inkl. Kategorie-Medianen.
Regeln: nur echte, belegbare Infos mit Quelle-URL; keine erfundenen Zahlen; wenn unsicher, sag es im Feld "hinweis".
Weise immer darauf hin, dass nur mit Kampagne/Freigabe geclippt werden darf, wo relevant.
Antworte AUSSCHLIESSLICH mit einem JSON-Objekt (kein Text davor/danach, kein Markdown) in genau diesem Format:
{{"items":[{{"titel":"…","kategorie":"Gaming|Streamer|Kampagnen|Saison|…","plattformen":["…"],"potenzial":1-5,
"warum":"1–3 Sätze, auf Deutsch, einfach erklärt","wer":["Streamer/Creator"],"suche":["2–3 Suchbegriffe"],
"hinweis":"optional","quelle":"https://…"}}]}}
Liefere 8–12 Items, sortiert nach Clip-Potenzial, nur englischsprachiger Content.

ZUSÄTZLICH im selben JSON-Objekt ein Feld "vorschlaege": 3–5 KONKRETE Clip-Vorschläge für HEUTE, abgeleitet aus den Trends
und passend zu den aktiven Kampagnen des Nutzers (falls vorhanden): {campaigns}
Der Nutzer ist Anfänger, hat ca. 1–2 h am Tag, schneidet mit einem lokalen Tool (9:16, Untertitel, Hook-Banner).
Jeder Vorschlag: {{"titel":"kurz","idee":"was genau clippen (welcher Streamer/Stream/Moment-Typ)",
"material":"wo es das Quellvideo LEGAL gibt (Kampagne auf Content Rewards/Whop, offizielles Clipping-Programm, eigenes Material)",
"hooks":["2–3 englische Hook-Texte, max. 8 Wörter"],"plattform":"TikTok|YouTube Shorts|Instagram",
"warum":"1 Satz","prioritaet":1-3}}
Nichts vorschlagen, wofür es keinen legalen Materialweg gibt – dann lieber den Hinweis "erst passende Kampagne suchen"."""


def trends_task(job):
    with LOCK:
        camps = [f"{c.get('name')} ({c.get('plattform')}, {c.get('cpm')} $/1k, Regeln: {c.get('regeln', '')[:150]})"
                 for c in load()["campaigns"] if c.get("status", "aktiv") == "aktiv"]
    prompt = TREND_PROMPT.format(today=today(), campaigns="; ".join(camps) or "noch keine")
    result = ki_web(prompt, 1800)
    m = re.search(r"\{.*\}", result, re.S)
    if not m:
        raise RuntimeError("Keine Trend-Daten in der Antwort:\n" + result[-1500:])
    parsed = json.loads(m.group(0))
    items = parsed.get("items", [])
    vors = []
    for v in parsed.get("vorschlaege", []) or []:
        if isinstance(v, dict) and v.get("titel"):
            vors.append(dict(titel=str(v["titel"])[:100], idee=str(v.get("idee", ""))[:500],
                             material=str(v.get("material", ""))[:400],
                             hooks=[str(h)[:80] for h in v.get("hooks", [])][:3],
                             plattform=str(v.get("plattform", ""))[:40], warum=str(v.get("warum", ""))[:300],
                             prioritaet=max(1, min(3, int(v.get("prioritaet", 2) or 2)))))
    clean = []
    for t in items:
        if not isinstance(t, dict) or not t.get("titel"):
            continue
        clean.append(dict(titel=str(t["titel"])[:120], kategorie=str(t.get("kategorie", ""))[:40],
                          plattformen=[str(x)[:30] for x in t.get("plattformen", [])][:5],
                          potenzial=max(0, min(5, int(t.get("potenzial", 3) or 3))),
                          warum=str(t.get("warum", ""))[:600], wer=[str(x)[:60] for x in t.get("wer", [])][:8],
                          suche=[str(x)[:80] for x in t.get("suche", [])][:4], hinweis=str(t.get("hinweis", ""))[:400],
                          quelle=str(t.get("quelle", ""))[:300] if str(t.get("quelle", "")).startswith("http") else ""))
    if len(clean) < 3:
        raise RuntimeError(f"Zu wenige gültige Trends ({len(clean)}). Alte Trends bleiben erhalten.")
    with LOCK:
        d = load()
        d["trends"] = {"updated": today(), "items": clean, "vorschlaege": vors,
                       "zeit": datetime.datetime.now().strftime("%H:%M")}
        save(d)
    return f"{len(clean)} Trends und {len(vors)} Vorschläge aktualisiert."


# ------------------------------------------------------------------ Kampagnen-Suche pro Trend
KAMP_PROMPT = """Du suchst für das Clipping-Dashboard (heute: {today}) BEZAHLTE Clipping-Kampagnen zu diesem Trend:
Trend: {titel}
Kategorie: {kategorie} · Creator: {wer} · Suchbegriffe: {suche}
Kontext: {warum}

Der Nutzer clippt NUR englischsprachig (eigener Kanal auf TikTok, YouTube Shorts, Instagram), Anfänger, noch kleine Konten.
Recherchiere mit WebSearch/WebFetch: Content Rewards (contentrewards.com), Whop (whop.com/discover, "content rewards"/"clipping"),
Vyro, Clipping-Programme der Creator selbst, Discord-/Website-Ankündigungen. Nur Kampagnen, die AKTUELL laufen (oder sehr wahrscheinlich),
die den Trend/Creator/das Thema direkt oder sehr nah betreffen.
Regeln: NICHTS erfinden. Jede Kampagne braucht eine echte URL, die direkt zur Kampagne (oder zur Kampagnen-Seite des Anbieters) führt.
Zahlen (CPM, Budget, Mindestaufrufe) nur, wenn du sie gesehen hast – sonst leer lassen und im "hinweis" sagen.
Wenn du nichts Passendes findest: leere Liste und im "fazit" ehrlich sagen, was du stattdessen tun würdest (z. B. ähnliche Kampagne).
Antworte AUSSCHLIESSLICH mit JSON (kein Text davor/danach, kein Markdown):
{{"kampagnen":[{{"name":"…","anbieter":"Content Rewards|Whop|…","url":"https://…","cpm":"z. B. 1.00 (in $ pro 1000 Aufrufe) oder leer",
"budget":"Restbudget/gesamt, falls bekannt","min_aufrufe":"falls bekannt","plattformen":["TikTok","YouTube","Instagram"],
"sprache":"Englisch|…","regeln":"1–2 Sätze, die wichtigsten Regeln auf Deutsch","passt":1-5,"vorteil":"1 Satz","nachteil":"1 Satz",
"stand":"wann zuletzt bestätigt aktiv","hinweis":"optional"}}],
"fazit":"2–3 Sätze auf Deutsch: welche Kampagne du dem Nutzer empfiehlst und warum (oder warum keine)","empfehlung":"Name der empfohlenen Kampagne oder leer"}}
Max. 6 Kampagnen, sortiert nach "passt" (Eignung für den Nutzer: Thema, Englisch, Plattformen, Anfängerfreundlichkeit, Bezahlung)."""


def kamp_key(titel):
    return re.sub(r"\s+", " ", str(titel)).strip().lower()[:120]


def kamp_task(trend):
    def fn(job):
        prompt = KAMP_PROMPT.format(today=today(), titel=trend.get("titel", ""), kategorie=trend.get("kategorie", ""),
                                    wer=", ".join(trend.get("wer", [])) or "-", suche=", ".join(trend.get("suche", [])) or "-",
                                    warum=trend.get("warum", ""))
        result = ki_web(prompt, 1500)
        m = re.search(r"\{.*\}", result, re.S)
        if not m:
            raise RuntimeError("Keine Kampagnen-Daten in der Antwort:\n" + result[-1500:])
        parsed = json.loads(m.group(0))
        liste = []
        for k in parsed.get("kampagnen", []) or []:
            if not isinstance(k, dict) or not k.get("name") or not str(k.get("url", "")).startswith("http"):
                continue
            try:
                passt = max(1, min(5, int(k.get("passt", 3) or 3)))
            except (TypeError, ValueError):
                passt = 3
            liste.append(dict(name=str(k["name"])[:100], anbieter=str(k.get("anbieter", ""))[:40], url=str(k["url"])[:400],
                              cpm=str(k.get("cpm", "") or "")[:30], budget=str(k.get("budget", "") or "")[:80],
                              min_aufrufe=str(k.get("min_aufrufe", "") or "")[:40],
                              plattformen=[str(x)[:20] for x in (k.get("plattformen") or [])][:4],
                              sprache=str(k.get("sprache", ""))[:30], regeln=str(k.get("regeln", ""))[:400], passt=passt,
                              vorteil=str(k.get("vorteil", ""))[:200], nachteil=str(k.get("nachteil", ""))[:200],
                              stand=str(k.get("stand", ""))[:60], hinweis=str(k.get("hinweis", ""))[:300]))
        liste.sort(key=lambda x: -x["passt"])
        with LOCK:
            d = load()
            d.setdefault("kampsuche", {})[kamp_key(trend.get("titel"))] = dict(
                titel=trend.get("titel"), datum=today(), zeit=datetime.datetime.now().strftime("%H:%M"), liste=liste,
                fazit=str(parsed.get("fazit", ""))[:600], empfehlung=str(parsed.get("empfehlung", ""))[:100])
            save(d)
        return f"{len(liste)} Kampagne(n) zu „{trend.get('titel')}“ gefunden."
    return fn


# ------------------------------------------------------------------ Views per yt-dlp
def tt_link_drafts():
    """TikTok-Entwürfe haben keinen Link. Sobald der Nutzer sie in der App gepostet hat, das passende Video über
    die offizielle video.list finden (erstes noch nicht zugeordnetes Video nach dem Entwurf) und den Link eintragen."""
    if not PF.status()["tiktok"]["verbunden"]:
        return []
    with LOCK:
        d = load()
    drafts = [(p, i, u) for p, m in d["clips"].items() for i, u in enumerate(m.get("uploads", []))
              if u.get("plattform") == "tiktok" and not u.get("url")]
    if not drafts:
        return []
    vids = PF.tt_videos()
    used = " ".join(u.get("url", "") for m in d["clips"].values() for u in m.get("uploads", []))
    free = sorted([v for v in vids if v.get("id") and v["id"] not in used], key=lambda v: v.get("create_time", 0))
    drafts.sort(key=lambda x: x[2].get("ts") or time.mktime(time.strptime(x[2]["datum"], "%Y-%m-%d")))
    done = []
    with LOCK:
        d = load()
        for p, i, u in drafts:
            since = (u.get("ts") or time.mktime(time.strptime(u["datum"], "%Y-%m-%d"))) - 120
            hit = next((v for v in free if v.get("create_time", 0) >= since), None)
            if not hit:
                continue
            free.remove(hit)
            uu = d["clips"][p]["uploads"][i]
            uu["url"] = hit.get("share_url") or f"https://www.tiktok.com/video/{hit['id']}"
            uu["video_id"] = hit["id"]; uu.pop("entwurf", None)
            done.append(f"✓ {pathlib.Path(p).name}: TikTok-Link gefunden")
        save(d)
    return done


def views_task(job):
    import yt_dlp
    link_log = []
    try:
        link_log = tt_link_drafts()
    except Exception as e:  # noqa
        link_log = [f"⚠ TikTok-Entwürfe: {str(e)[:160]}"]
    with LOCK:
        d = load()
    todo = [(path, u) for path, m in d["clips"].items() for u in m.get("uploads", []) if u.get("url")]
    if not todo:
        return "\n".join(link_log) or "Keine hochgeladenen Clips mit Link. Erst unter „Clips“ den Link zum Post eintragen."
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True,
            "socket_timeout": 20, "extract_flat": False}
    found, log = {}, []
    conn = PF.status()
    # 1) offizielle APIs, wo verbunden
    yt_ids = {u["id"]: (path, u) for path, u in todo if u.get("plattform") == "youtube" and u.get("id")}
    if yt_ids and conn["youtube"]["verbunden"]:
        try:
            for vid, n in PF.yt_views(list(yt_ids)).items():
                path, u = yt_ids[vid]; found[(path, u["url"])] = n
                log.append(f"✓ {pathlib.Path(path).name} (YouTube-API): {n:,}".replace(",", "."))
        except Exception as e:  # noqa
            log.append(f"⚠ YouTube-API: {str(e)[:160]}")
    if conn["tiktok"]["verbunden"] and any(u.get("plattform") == "tiktok" for _, u in todo):
        try:
            vids = PF.tt_videos()
            for path, u in todo:
                if u.get("plattform") != "tiktok":
                    continue
                hit = next((v for v in vids if v.get("id") and (v["id"] in u["url"] or v.get("share_url") == u["url"])), None)
                if hit:
                    found[(path, u["url"])] = int(hit.get("view_count", 0))
                    log.append(f"✓ {pathlib.Path(path).name} (TikTok-API): {hit.get('view_count', 0):,}".replace(",", "."))
        except Exception as e:  # noqa
            log.append(f"⚠ TikTok-API: {str(e)[:160]}")
    if conn["instagram"]["verbunden"]:
        for path, u in todo:
            if u.get("plattform") == "instagram" and u.get("id") and (path, u["url"]) not in found:
                try:
                    found[(path, u["url"])] = n = PF.ig_views(u["id"])
                    log.append(f"✓ {pathlib.Path(path).name} (Instagram-API): {n:,}".replace(",", "."))
                except Exception as e:  # noqa
                    log.append(f"⚠ Instagram-API: {str(e)[:160]}")
    # 2) Rest öffentlich per yt-dlp
    with yt_dlp.YoutubeDL(opts) as ydl:
        for path, u in todo:
            if (path, u["url"]) in found:
                continue
            try:
                info = ydl.extract_info(u["url"], download=False)
                vc = info.get("view_count")
                if vc is None:
                    raise ValueError("Plattform liefert keine Aufrufzahl")
                found[(path, u["url"])] = int(vc)
                log.append(f"✓ {pathlib.Path(path).name} ({u.get('plattform')}): {vc:,}".replace(",", "."))
            except Exception as e:  # noqa
                msg = str(e).split("\n")[0][:140]
                log.append(f"✗ {pathlib.Path(path).name} ({u.get('plattform')}): bitte manuell eintragen ({msg})")
    with LOCK:
        d = load()
        for path, m in d["clips"].items():
            ups = m.get("uploads", [])
            hit = False
            for u in ups:
                if (path, u.get("url")) in found:
                    u["aufrufe"] = found[(path, u["url"])]; u["stand"] = today(); hit = True
            if hit:
                total = sum(int(u.get("aufrufe", 0) or 0) for u in ups)
                add_views(m, total)
        save(d)
    return f"{len(found)} von {len(todo)} Links aktualisiert.\n" + "\n".join(link_log + log)


def add_views(m, n):
    v = m.setdefault("views", [])
    if v and v[-1]["datum"] == today():
        v[-1]["aufrufe"] = int(n)
    else:
        v.append({"datum": today(), "aufrufe": int(n)})


def safe_input(name):
    p = (INPUT / name).resolve()
    if p.parent != INPUT.resolve() or not p.exists():
        raise ValueError("Unbekannte Quelle")
    return p


# ------------------------------------------------------------------ actions
def act(path, body):
    if path == "/api/source":
        with LOCK:
            d = load()
            m = d["sources"].setdefault(body["name"], {})
            for k in ("rechte", "kampagne", "notiz"):
                if k in body:
                    m[k] = body[k]
            save(d)
        return {"ok": True}

    if path == "/api/analyse":
        src = safe_input(body["name"])
        with LOCK:
            if load()["sources"].get(src.name, {}).get("rechte", "offen") not in ("kampagne", "eigen"):
                raise ValueError("Erst die Rechte bestätigen (Kampagne oder eigenes Material).")
        laenge = int(body.get("laenge", 30))
        return {"job": run_job("analyse", f"Analyse: {src.name}",
                               ["analyse", str(src), "--laenge", str(laenge)])}

    if path == "/api/cut":
        src = safe_input(body["name"])
        with LOCK:
            d = load()
            smeta = d["sources"].get(src.name, {})
        if smeta.get("rechte", "offen") not in ("kampagne", "eigen"):
            raise ValueError("Erst die Rechte bestätigen (Kampagne oder eigenes Material).")
        von, bis = float(body["von"]), float(body["bis"])
        hook = (body.get("hook") or "").replace(",", " ").strip()[:80]
        od = OUTPUT / src.stem
        before = set(od.glob("clip_*.mp4")) if od.exists() else set()

        def done():
            new = sorted(set(od.glob("clip_*.mp4")) - before)
            with LOCK:
                dd = load()
                for f in new:
                    dd["clips"][f.relative_to(ROOT).as_posix()] = dict(
                        source=src.name, von=von, bis=bis, hook=hook, kampagne=smeta.get("kampagne", ""),
                        created=today(), status="erstellt", uploads=[], views=[])
                save(dd)

        return {"job": run_job("clip", f"Clip {von:.0f}-{bis:.0f}s: {src.name}",
                               ["schneide", str(src), "--von", str(von), "--bis", str(bis), "--hook", hook], done)}

    if path == "/api/reels":
        src = safe_input(body["name"])
        with LOCK:
            smeta = load()["sources"].get(src.name, {})
        if smeta.get("rechte", "offen") not in ("kampagne", "eigen"):
            raise ValueError("Erst die Rechte bestätigen (Kampagne oder eigenes Material).")
        args = ["auto", str(src), "--anzahl", str(int(body.get("anzahl", 2))), "--min", str(int(body.get("min", 7)))]
        if smeta.get("kampagne"):
            args += ["--kampagne", smeta["kampagne"]]
        return {"job": run_job("reel", f"Story-Reels: {src.name}", args, script=REEL)}

    if path == "/api/fabrik/config":
        f = DASH / "streamer.json"
        c = _rj(f, {}) or {}
        for k in ("name", "kanaele", "live_kanaele", "euro_pro_100k", "clips_pro_tag", "momente", "varianten", "hinweise"):
            if k in body:
                c[k] = body[k]
        f.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8")
        return {"ok": True}

    if path == "/api/fabrik/start":
        modus = body.get("modus", "scan")
        if any(j["kind"] == "fabrik" and j["status"] == "laeuft" for j in JOBS.values()):
            raise ValueError("Die Fabrik arbeitet schon.")
        args = {"scan": ["scan"], "recycle": ["recycle", "--n", str(int(body.get("n", 10)))],
                "clips": ["clips", "--n", str(int(body.get("n", 8)))]}.get(modus)
        if modus == "lokal":
            args = ["lokal", str(safe_input(body["name"]))]
        if not args:
            raise ValueError("Unbekannter Modus")
        return {"job": run_job("fabrik", {"scan": "Fabrik: neue Streams", "recycle": "Fabrik: Recycling",
                                          "clips": "Fabrik: Zuschauer-Clips",
                                          "lokal": "Fabrik: lokales Video"}[modus], args, script=ROOT / "tools" / "fabrik.py")}

    if path == "/api/spur/speichern":
        return spur_speichern(body)

    if path == "/api/fabrik/edit":
        p = (ROOT / body["path"]).resolve()
        if FABRIK_OUT.resolve() not in p.parents or not p.exists():
            raise ValueError("Nur Fabrik-Clips")
        aend = {k: body[k] for k in ("hook", "caption", "start", "ende", "look", "headline", "neu", "woerter") if k in body}
        with LOCK:
            if load()["clips"].get(body["path"], {}).get("uploads"):
                aend["neu"] = True  # gepostete Clips nie überschreiben
        return {"job": run_job("edit", f"Bearbeiten: {p.name}", ["edit", str(p), "--json", json.dumps(aend, ensure_ascii=False)],
                               script=ROOT / "tools" / "fabrik.py")}

    if path == "/api/plan/add":
        with LOCK:
            d = load()
            plan = d.setdefault("plan", [])
            zeit = body.get("zeit") or naechster_slot(plan, body["plattform"])
            plan.append(dict(id=f"{time.time():.3f}", path=body["path"], plattform=body["plattform"], zeit=zeit, status="geplant"))
            save(d)
        return {"ok": True, "zeit": zeit}

    if path == "/api/plan/del":
        with LOCK:
            d = load()
            d["plan"] = [x for x in d.get("plan", []) if x.get("id") != body["id"]]
            save(d)
        return {"ok": True}

    if path == "/api/plan/auto":
        return {"neu": plan_auto(body.get("plattformen") or ["youtube", "instagram"], int(body.get("pro_tag") or 5))}

    if path == "/api/suche":
        return {"treffer": suche(body.get("q", ""))}

    if path == "/api/live/moment":
        p = pathlib.Path(body["datei"]).resolve()
        if (INPUT / "live").resolve() not in p.parents or not p.exists():
            raise ValueError("Nur aufgezeichnete Streams")
        von = float(body["von"]); bis = float(body.get("bis") or von + 20)
        return {"job": run_job("fabrik", f"Fabrik: Moment {int(von)}s", ["moment", str(p), "--von", str(von), "--bis", str(bis),
                                                                          "--titel", body.get("titel") or p.stem],
                               script=ROOT / "tools" / "fabrik.py")}

    if path == "/api/waechter/start":
        return {"gestartet": waechter_start()}

    if path == "/api/lernen":
        sys.path.insert(0, str(ROOT / "tools"))
        import lernen
        return lernen.berechne()

    if path == "/api/fabrik/erledigt":  # z. B. TikTok von Hand hochgeladen
        with LOCK:
            d = load()
            m = d["clips"].setdefault(body["path"], {})
            e = set(m.get("erledigt", []))
            (e.add if body.get("an", True) else e.discard)(body["plattform"])
            m["erledigt"] = sorted(e)
            save(d)
        return {"ok": True}

    if path == "/api/fabrik/loeschen":
        p = (ROOT / body["path"]).resolve()
        if FABRIK_OUT.resolve() not in p.parents:
            raise ValueError("Nur Fabrik-Clips")
        for ext in (".mp4", ".json", ".txt", ".jpg"):
            p.with_suffix(ext).unlink(missing_ok=True)
        return {"ok": True}

    if path == "/api/stil":
        b = str(body.get("begriff", "")).strip()[:60]
        if not b:
            raise ValueError("Kein Begriff")
        return {"job": run_job("stil", f"Stil-Analyse: {b}", ["analyse", "--begriff", b, "--n", str(int(body.get("n", 4)))],
                               script=ROOT / "tools" / "stil.py")}

    if path == "/api/radar":
        b = [x for x in (body.get("begriffe") or []) if x][:3]
        if not b:
            raise ValueError("Keine Begriffe")
        return {"job": run_job("radar", "Viral-Radar: " + ", ".join(b), ["radar", "--begriffe", "|".join(b), "--stunden",
                               str(int(body.get("stunden", 12)))], script=ROOT / "tools" / "stil.py")}

    if path == "/api/autopilot":
        erlaubt = ("an", "plattformen", "max_pro_tag", "min_score", "abstand_h", "fenster", "begriffe", "auto_auswahl", "auto_plan")
        with LOCK:
            d = load()
            a = d.setdefault("autopilot", {})
            for k in erlaubt:
                if k in body:
                    a[k] = body[k]
            save(d)
        return {"ok": True}

    if path == "/api/autopilot/jetzt":
        subprocess.Popen([sys.executable.replace("pythonw.exe", "python.exe"), str(DASH / "autopilot.py")], cwd=str(DASH),
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return {"ok": True}

    if path == "/api/telegram":
        if body.get("test"):
            return {"ok": PF.notify("Clip-Zentrale Test", "Benachrichtigungen funktionieren ✅")}
        return PF.tg_connect(body.get("token") or None)

    if path == "/api/clip":
        with LOCK:
            d = load()
            m = d["clips"].setdefault(body["path"], {})
            for k in ("status", "notiz", "kampagne", "auszahlung", "hook", "bewertung"):
                if k in body:
                    m[k] = body[k]
            if body.get("upload"):
                u = body["upload"]; u["datum"] = today()
                m.setdefault("uploads", []).append(u)
                if m.get("status", "erstellt") == "erstellt":
                    m["status"] = "hochgeladen"
            if "aufrufe" in body:
                add_views(m, int(body["aufrufe"]))
            save(d)
        return {"ok": True}

    if path == "/api/campaign":
        with LOCK:
            d = load()
            if body.get("delete"):
                d["campaigns"] = [c for c in d["campaigns"] if c["id"] != body["id"]]
            else:
                c = next((c for c in d["campaigns"] if c["id"] == body.get("id")), None)
                if c is None:
                    c = {"id": uuid.uuid4().hex[:6]}; d["campaigns"].append(c)
                for k in ("name", "plattform", "cpm", "regeln", "link", "ende", "status"):
                    if k in body:
                        c[k] = body[k]
            save(d)
        return {"ok": True}

    if path == "/api/trends/refresh":
        return {"job": run_task("trends", "Claude checkt Trends", trends_task)}

    if path == "/api/trends/kampagnen":
        with LOCK:
            items = load()["trends"].get("items", [])
        t = next((x for x in items if kamp_key(x.get("titel")) == kamp_key(body.get("titel"))), None)
        if not t:
            raise ValueError("Trend nicht gefunden – bitte Seite neu laden.")
        return {"job": run_task("kamp:" + kamp_key(t["titel"]), "Kampagnen suchen: " + t["titel"], kamp_task(t))}

    if path == "/api/views/refresh":
        return {"job": run_task("views", "Aufrufe abrufen", views_task)}

    # ---- Plattform-Verknüpfungen
    if path == "/api/connect":
        p = body.get("plattform")
        if p == "instagram":
            return {"ok": True, "konto": PF.ig_connect(body["token"], body["user_id"])}
        if p in ("youtube", "tiktok"):
            if body.get("client_id"):
                PF.set_app(p, body["client_id"], body["client_secret"])
            return {"auth_url": PF.auth_url(p)}
        raise ValueError("Unbekannte Plattform")

    if path == "/api/tiktok/creator":
        return PF.tt_creator_info()

    if path == "/api/tiktok/direct":
        PF.tt_set_direct(body.get("on", True))
        return {"auth_url": PF.auth_url("tiktok")} if body.get("on", True) else {"ok": True}

    if path == "/api/disconnect":
        PF.disconnect(body["plattform"])
        return {"ok": True}

    if path == "/api/publish":
        rel, ziele = body["path"], body.get("plattformen", [])
        clipf = (ROOT / rel).resolve()
        if OUTPUT.resolve() not in clipf.parents or not clipf.is_file():
            raise ValueError("Clip nicht gefunden")
        caption = (body.get("caption") or "").strip()
        title = (body.get("titel") or caption.split("\n")[0] or clipf.stem)[:100]
        privacy = body.get("privat", "public")
        tt = body.get("tiktok") or {}
        if "tiktok" in ziele and tt.get("modus") == "direkt" and not tt.get("privacy_level"):
            raise ValueError("TikTok: bitte eine Sichtbarkeit auswählen")

        def pub(job):
            out = []
            for p in ziele:
                try:
                    if p == "instagram":
                        r = PF.ig_publish(clipf, caption, job)
                    elif p == "youtube":
                        r = PF.yt_publish(clipf, title, caption, privacy, job)
                    elif p == "tiktok" and tt.get("modus") == "direkt":
                        r = PF.tt_direct_publish(clipf, dict(tt, title=caption), job)
                    elif p == "tiktok":
                        r = PF.tt_publish(clipf, job)
                    else:
                        continue
                    with LOCK:
                        d = load()
                        m = d["clips"].setdefault(rel, {})
                        m.setdefault("uploads", []).append({**r, "datum": today(), "ts": time.time()})
                        m.setdefault("moment", (_rj(clipf.with_suffix(".json"), {}) or {}).get("moment") or rel)
                        if m.get("status", "erstellt") == "erstellt":
                            m["status"] = "hochgeladen"
                        save(d)
                    if p == "tiktok" and r.get("direkt"):
                        out.append(f"✓ TikTok direkt gepostet ({r.get('sichtbarkeit')}): {r.get('url') or 'Link folgt nach der Verarbeitung (Knopf „Link holen“)'}")
                    elif p == "tiktok":
                        out.append("✓ TikTok: Entwurf in deiner TikTok-App (Posteingang) – dort Text/Sound prüfen und posten, danach den Link hier eintragen.")
                    elif p == "youtube" and r.get("privat") == "private" and privacy != "private":
                        out.append(f"✓ YouTube: {r['url']} – noch PRIVAT (Google sperrt ungeprüfte API-Apps auf privat, siehe Verbindungen).")
                    else:
                        out.append(f"✓ {p.capitalize()}: {r.get('url')}")
                except Exception as e:  # noqa
                    out.append(f"✗ {p}: {str(e)[:300]}")
            if not any(x.startswith("✓") for x in out):
                raise RuntimeError("\n".join(out))
            return "\n".join(out)

        return {"job": run_task("publish", f"Veröffentlichen: {clipf.name} → {', '.join(ziele)}", pub)}

    if path == "/api/reveal":
        p = (ROOT / body["path"]).resolve()
        if ROOT.resolve() not in p.parents and p != ROOT.resolve():
            raise ValueError("Pfad ausserhalb des Clipping-Ordners")
        if p.is_file():
            subprocess.Popen(["explorer", "/select,", str(p)])
        else:
            p.mkdir(parents=True, exist_ok=True); os.startfile(str(p))
        return {"ok": True}

    raise ValueError("Unbekannte Aktion")


# ------------------------------------------------------------------ http
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path in ("/api/fabrik", "/api/live", "/api/live/sitzung", "/api/filmstrip", "/api/untertitel", "/api/spur"):
            try:
                if u.path == "/api/spur":
                    return self._json(spur_laden(parse_qs(u.query).get("path", [""])[0]))
                if u.path == "/api/untertitel":
                    return self._json(untertitel(parse_qs(u.query).get("path", [""])[0]))
                if u.path == "/api/filmstrip":
                    return self._json(filmstrip(parse_qs(u.query).get("path", [""])[0]))
                if u.path == "/api/live":
                    return self._json(live_state())
                if u.path == "/api/live/sitzung":
                    sid = parse_qs(u.query).get("id", [""])[0]
                    if not re.fullmatch(r"[\w\-]+", sid):
                        raise ValueError("ungültige Sitzung")
                    return self._json(_rj(STREAMS / sid / "session.json", {}) or {})
                return self._json(fabrik_state())
            except Exception as e:  # noqa
                return self._json({"error": str(e)}, 500)
        if u.path in ("/", "/index.html", "/alt"):
            page = "fabrik.html" if u.path != "/alt" and (DASH / "fabrik.html").exists() else "index.html"
            b = (DASH / page).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers(); self.wfile.write(b); return
        if u.path == "/ut_editor.js":  # Untertitel-Editor (eigene Datei, wird von fabrik.html geladen)
            b = (DASH / "ut_editor.js").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers(); self.wfile.write(b); return
        if u.path == "/api/state":
            return self._json(state())
        if u.path.rstrip("/") in ("/oauth/youtube", "/oauth/tiktok"):
            p = u.path.strip("/").split("/")[1]
            try:
                konto = PF.oauth_callback(p, parse_qs(u.query))
                msg, ok = f"✅ {p.capitalize()} verbunden: {konto}", True
            except Exception as e:  # noqa
                msg, ok = f"⚠ Verbindung fehlgeschlagen: {e}", False
            html = (f"<!doctype html><meta charset='utf-8'><title>Verbindung</title><body style='font:16px Segoe UI,sans-serif;"
                    f"padding:40px;background:#f4f6fa'><h2>{msg.replace('<', '&lt;')}</h2><p>Du kannst dieses Fenster schließen "
                    f"und zum Dashboard zurückkehren.</p><p><a href='/'>Zum Dashboard</a></p>"
                    + ("<script>setTimeout(()=>location.href='/',2500)</script>" if ok else "") + "</body>").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers(); self.wfile.write(html); return
        if u.path.startswith("/media/"):
            return self._media(unquote(u.path[len("/media/"):]))
        self.send_error(404)

    def _media(self, rel):
        p = (ROOT / rel).resolve()
        if not (str(p).startswith(str(INPUT.resolve())) or str(p).startswith(str(OUTPUT.resolve()))) or not p.is_file():
            return self.send_error(404)
        size = p.stat().st_size
        ctype = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                if m.group(2):
                    end = int(m.group(2))
                elif not m.group(1):
                    start = 0
            end = min(end, size - 1)
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        length = end - start + 1
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        self.end_headers()
        try:
            with open(p, "rb") as f:
                f.seek(start)
                left = length
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk); left -= len(chunk)
        except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
            pass

    def do_POST(self):
        u = urlparse(self.path)
        try:
            if u.path == "/api/upload":
                name = pathlib.Path(parse_qs(u.query).get("name", [""])[0]).name
                if pathlib.Path(name).suffix.lower() not in VIDEO_EXT:
                    raise ValueError("Nur Videodateien (mp4, mov, mkv, webm)")
                INPUT.mkdir(exist_ok=True)
                left = int(self.headers.get("Content-Length", 0))
                with open(INPUT / name, "wb") as f:
                    while left > 0:
                        chunk = self.rfile.read(min(1 << 20, left))
                        if not chunk:
                            break
                        f.write(chunk); left -= len(chunk)
                return self._json({"ok": True})
            n = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(n) or b"{}")
            return self._json(act(u.path, body))
        except Exception as e:  # noqa
            return self._json({"error": str(e)}, 400)


class Server(ThreadingHTTPServer):
    allow_reuse_address = False  # Windows: sonst koennen zwei Server denselben Port belegen

    def server_bind(self):
        import socket
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def taktgeber():
    """SoloCut braucht keine Windows-Aufgaben: der Server selbst startet den Stream-Wächter und alle 30 Min. den Autopilot."""
    time.sleep(20)
    while True:
        try:
            c = _rj(DASH / "streamer.json", {}) or {}
            if c.get("name") or c.get("live_kanaele"):
                waechter_start()
            if (load().get("autopilot") or {}).get("an"):
                subprocess.Popen([sys.executable.replace("pythonw.exe", "python.exe"), "-W", "ignore", str(DASH / "autopilot.py")],
                                 cwd=str(DASH), env=dict(os.environ, PYTHONIOENCODING="utf-8"),
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as e:  # noqa
            try:
                with (DASH / "auto_fehler.txt").open("a", encoding="utf-8") as f:
                    f.write(f"\n--- Taktgeber {datetime.datetime.now()}: {e}")
            except OSError:
                pass
        time.sleep(30 * 60)


def main():
    if sys.stdout is None:  # unsichtbar gestartet (pythonw) -> Ausgaben in eine Datei
        sys.stdout = sys.stderr = open(DASH / "server_log.txt", "a", encoding="utf-8", buffering=1)
    url = f"http://127.0.0.1:{PORT}"
    try:
        srv = Server(("127.0.0.1", PORT), H)
    except OSError:
        print(f"Das Dashboard laeuft bereits. Ich oeffne nur den Browser: {url}")
        if "--no-browser" not in sys.argv:
            webbrowser.open(url)
        time.sleep(3)
        return
    print(f"SoloCut laeuft: {url}")
    threading.Thread(target=taktgeber, daemon=True).start()
    if "--no-browser" not in sys.argv:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    srv.serve_forever()


if __name__ == "__main__":
    main()
