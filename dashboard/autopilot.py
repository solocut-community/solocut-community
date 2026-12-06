# -*- coding: utf-8 -*-
"""Autopilot der Clip-Zentrale (Windows-Aufgabenplanung, alle 30 Min.; läuft auch ohne offenes Dashboard).

Pro Lauf (Einstellungen in data.json -> "autopilot", änderbar im Dashboard):
 1. Viral-Radar (YouTube API) für die Kampagnen-Begriffe, höchstens alle 3 h.
 2. Stil-Analyse der aktuell viralen Shorts, höchstens 1x pro Tag und Begriff.
 3. Produktion: lizenzierte Quellvideos (Rechte = Kampagne/eigen, Kampagne aktiv) -> Story-Reels (reel.py),
    neu geplant, wenn ein frischeres Stil-Profil vorliegt.
 4. Posten: bestes noch nicht gepostetes Reel (Score >= min) auf Instagram + YouTube, nur im Zeitfenster,
    max. N pro Tag, mind. X h Abstand.
 5. Benachrichtigung (Windows + Telegram) mit Video, Caption, Kampagnen-Link und Einreich-Frist -> Nutzer reicht ein
    und lädt auf TikTok hoch.
Nie: Material ohne Rechte, Kampagnen beitreten, Bedingungen akzeptieren, Einreichen (keine offizielle Schnittstelle).
"""
import datetime, json, os, pathlib, subprocess, sys, time, traceback

DASH = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(DASH))
import server  # noqa: E402

PF, ROOT = server.PF, server.ROOT
PY = sys.executable.replace("pythonw.exe", "python.exe")
LOCKF = DASH / "autopilot.lock"
DEFAULT = dict(an=False, plattformen=["instagram", "youtube"], max_pro_tag=5, min_score=8, abstand_h=1,
               fenster=["16:00-02:00"], begriffe=[], radar_h=6)


def now():
    return datetime.datetime.now()


def settings():
    d = server.load()
    return d, {**DEFAULT, **d.get("autopilot", {})}


def log(msg):
    line = f"{now():%d.%m. %H:%M} · {msg}"
    with server.AUTO_LOG.open("a", encoding="utf-8") as f:
        f.write(f"{now():%d.%m.%Y %H:%M} · Autopilot: {msg}\n")
    with server.LOCK:
        d = server.load()
        a = d.setdefault("autopilot", {})
        a["log"] = ([line] + a.get("log", []))[:40]
        a["letzter_lauf"] = now().isoformat(timespec="minutes")
        server.save(d)
    print(line)


def setz(**kw):
    with server.LOCK:
        d = server.load()
        d.setdefault("autopilot", {}).update(kw)
        server.save(d)


def run(args, timeout=3600):
    p = subprocess.run([PY, "-W", "ignore"] + args, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout, env=dict(os.environ, PYTHONIOENCODING="utf-8"),
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return p.returncode, (p.stdout + "\n" + p.stderr).strip()


def im_fenster(fenster):
    t = now().strftime("%H:%M")
    for f in fenster:
        a, b = f.split("-")
        if (a <= t <= b) if a <= b else (t >= a or t <= b):
            return True
    return False


def begriffe(d, s):
    if s.get("begriffe"):
        return s["begriffe"][:2]
    if fabrik_cfg().get("name"):
        return [fabrik_cfg()["name"]]
    out = []
    for c in d.get("campaigns", []):
        if c.get("status", "aktiv") != "aktiv":
            continue
        for w in ("IShowSpeed", "Kai Cenat", "xQc", "Adin Ross", "MrBeast", "Kick", "Twitch"):
            if w.lower() in (c.get("name", "") + c.get("regeln", "")).lower() and w not in out:
                out.append(w)
    return []  # SoloCut: ohne eingetragenen Streamer kein Radar (spart YouTube-Kontingent)


# ------------------------------------------------------------------ Schritte
def schritt_radar(d, s):
    last = s.get("radar_zeit")
    if last and now() - datetime.datetime.fromisoformat(last) < datetime.timedelta(hours=s["radar_h"]):
        return
    b = begriffe(d, s)
    if not b:
        return
    rc, out = run([str(ROOT / "tools" / "stil.py"), "radar", "--begriffe", "|".join(b), "--stunden", "12"], 600)
    setz(radar_zeit=now().isoformat(timespec="minutes"))
    log(f"Viral-Radar ({', '.join(b)}): " + ("ok" if rc == 0 else "Fehler " + out[-200:]))


def schritt_stil(d, s):
    for b in begriffe(d, s)[:1]:
        f = server.DASH / "stil" / (server.re.sub(r"[^a-z0-9]+", "-", b.lower()).strip("-") + ".json")
        if f.exists() and time.time() - f.stat().st_mtime < 20 * 3600:
            continue
        rc, out = run([str(ROOT / "tools" / "stil.py"), "analyse", "--begriff", b, "--n", "4"], 2400)
        log(f"Stil-Analyse „{b}“: " + ("neues Rezept gespeichert" if rc == 0 else "Fehler " + out[-200:]))
        return True


def stil_zeit():
    fs = [f for f in (server.DASH / "stil").glob("*.json") if f.name != "radar.json"]
    return max((f.stat().st_mtime for f in fs), default=0)


def schritt_produktion(d, s):
    aktiv = {c["id"] for c in d.get("campaigns", []) if c.get("status", "aktiv") == "aktiv"}
    for name, m in d.get("sources", {}).items():
        src = server.INPUT / name
        if not src.exists() or m.get("rechte") not in ("kampagne", "eigen"):
            continue
        if m.get("rechte") == "kampagne" and m.get("kampagne") not in aktiv:
            continue
        plan = server.OUTPUT / src.stem / "schnittplan.json"
        if plan.exists() and plan.stat().st_mtime >= stil_zeit():
            continue  # schon mit dem aktuellen Stil geschnitten
        args = [str(ROOT / "tools" / "reel.py"), "auto", str(src), "--anzahl", "2", "--min", str(s["min_score"] - 1)]
        if m.get("kampagne"):
            args += ["--kampagne", m["kampagne"]]
        rc, out = run(args, 3600)
        n = out.count("-> ")
        log(f"Produktion {name}: " + (f"{n} Reel(s) gerendert" if rc == 0 else "Fehler " + out[-200:]))
        return True  # pro Lauf nur ein Quellvideo (CPU schonen)


def schritt_live(d, s):
    """Der Stream-Wächter (tools/waechter.py) läuft dauerhaft. Der Autopilot ist nur der Notfall-Neustarter."""
    if not fabrik_cfg().get("name") and not fabrik_cfg().get("live_kanaele"):
        return
    if server.waechter_start():
        log("Stream-Wächter war nicht aktiv – neu gestartet")


def fabrik_cfg():
    try:
        return json.loads((DASH / "streamer.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}


def schritt_fabrik(d, s):
    c = fabrik_cfg()
    if not c.get("name") and not c.get("kanaele"):
        return
    last = s.get("fabrik_zeit")
    if last and now() - datetime.datetime.fromisoformat(last) < datetime.timedelta(hours=2):
        return
    setz(fabrik_zeit=now().isoformat(timespec="minutes"))
    rc, out = run([str(ROOT / "tools" / "fabrik.py"), "scan"], 4 * 3600)
    fertig = [l for l in out.splitlines() if "FERTIG" in l]
    log("Fabrik: " + (fertig[-1].split("FERTIG:")[-1].strip() if fertig else ("Fehler " + out[-200:] if rc else "nichts Neues")))
    return True


def reel_score(mp4):
    try:
        return json.loads(mp4.with_suffix(".json").read_text(encoding="utf-8")).get("score", 0)
    except (OSError, ValueError):
        return 0


def schritt_posten(d, s):
    if not s.get("auto_auswahl", True) or not im_fenster(s["fenster"]):
        return
    heute = server.today()
    posts = s.get("posts", [])
    if posts and time.time() - posts[-1]["ts"] < s["abstand_h"] * 3600:
        return
    # pro Plattform: Tageslimit (YouTube-API max. 5 Uploads/Tag) + Momente, die heute dort schon liefen
    cap = {p: (min(s["max_pro_tag"], 5) if p == "youtube" else s["max_pro_tag"]) for p in s["plattformen"]}
    heute_ups, momente_heute = {p: 0 for p in cap}, {p: set() for p in cap}
    for rel0, m0 in d["clips"].items():
        for u in m0.get("uploads", []):
            if u.get("datum") == heute and u.get("plattform") in cap:
                heute_ups[u["plattform"]] += 1
                momente_heute[u["plattform"]].add(m0.get("moment") or rel0)
    for x in d.get("plan", []):  # heute noch geplante Posts zählen mit -> kein Überposten
        if x.get("status") == "geplant" and x.get("zeit", "")[:10] == heute and x["plattform"] in cap:
            heute_ups[x["plattform"]] += 1
    offen = [p for p in cap if heute_ups[p] < cap[p]]
    if not offen:
        return
    aktiv = {c["id"]: c for c in d.get("campaigns", []) if c.get("status", "aktiv") == "aktiv"}
    kand = []
    for mp4 in list(server.OUTPUT.glob("*/reel_*.mp4")) + list(server.OUTPUT.glob("fabrik/*/*.mp4")):
        rel = mp4.relative_to(ROOT).as_posix()
        m = d["clips"].get(rel, {})
        if m.get("uploads") or m.get("erledigt"):
            continue
        meta = json.loads(mp4.with_suffix(".json").read_text(encoding="utf-8")) if mp4.with_suffix(".json").exists() else {}
        kid = m.get("kampagne") or meta.get("kampagne")
        if kid and kid not in aktiv:
            continue
        mom = meta.get("moment") or rel
        ziele = [p for p in offen if mom not in momente_heute[p]]
        sc = m.get("bewertung") or meta.get("score", 0) or 0
        if (meta.get("qualitaet") or {}).get("score", 100) < 60:
            continue  # SoloCut-Qualitätsprüfung nicht bestanden
        if meta.get("freigabe") is not True or "_verworfen" in rel:
            continue  # nur Clips, die die Endprüfung (A-E, >= 85 Punkte, Story >= 16, verständlich >= 12) bestanden haben
        if sc >= s["min_score"] and ziele:
            kand.append((sc, mp4.stat().st_mtime, mp4, rel, meta, kid, ziele, mom))
    if not kand:
        return
    sc, _, mp4, rel, meta, kid, ziele, mom = max(kand, key=lambda k: (k[0], k[1]))
    veroeffentliche(mp4, rel, meta, kid, ziele, mom, sc, aktiv, posts)


def yt_heute(d):
    return sum(1 for m in d["clips"].values() for u in m.get("uploads", [])
               if u.get("plattform") == "youtube" and u.get("datum") == server.today())


def schritt_plan(d, s):
    """Posting-Plan: geplante Posts zur geplanten Uhrzeit veröffentlichen (unabhängig vom Zeitfenster)."""
    jetzt = now().isoformat(timespec="minutes")
    faellig = [p for p in d.get("plan", []) if p.get("status") == "geplant" and p.get("zeit", "9") <= jetzt]
    if not faellig:
        return
    p = sorted(faellig, key=lambda x: x["zeit"])[0]
    mp4 = ROOT / p["path"]

    def markiere(status, info=""):
        with server.LOCK:
            dd = server.load()
            for x in dd.get("plan", []):
                if x.get("id") == p["id"]:
                    x["status"], x["info"] = status, info
            server.save(dd)

    if not mp4.exists():
        return markiere("fehler", "Datei fehlt")
    if p["plattform"] == "youtube" and yt_heute(d) >= 6:  # API-Kontingent: auf morgen verschieben
        with server.LOCK:
            dd = server.load()
            for x in dd.get("plan", []):
                if x.get("id") == p["id"]:
                    x["zeit"] = (datetime.datetime.fromisoformat(x["zeit"]) + datetime.timedelta(days=1)).isoformat(timespec="minutes")
                    x["info"] = "YouTube-Tageslimit erreicht – auf morgen verschoben"
            server.save(dd)
        return
    meta = json.loads(mp4.with_suffix(".json").read_text(encoding="utf-8")) if mp4.with_suffix(".json").exists() else {}
    ok = veroeffentliche(mp4, p["path"], meta, None, [p["plattform"]], meta.get("moment") or p["path"], meta.get("score"),
                         {}, s.get("posts", []), still=False)
    markiere("gepostet" if ok else "fehler", "" if ok else "siehe Protokoll")
    return True


def schritt_autoplan(d, s):
    if s.get("auto_plan") is False:
        return
    last = s.get("autoplan_zeit")
    if last and now() - datetime.datetime.fromisoformat(last) < datetime.timedelta(hours=4):
        return
    setz(autoplan_zeit=now().isoformat(timespec="minutes"))
    pl = [p for p in s["plattformen"] if (PF.status().get(p) or {}).get("verbunden")]
    n = server.plan_auto(pl, s["max_pro_tag"]) if pl else 0
    if n:
        log(f"Posting-Plan: {n} Posts eingeplant")


def schritt_views(d, s):
    """Alle 3 h echte Aufrufe abrufen und die Lernschleife neu berechnen."""
    last = s.get("views_zeit")
    if last and now() - datetime.datetime.fromisoformat(last) < datetime.timedelta(hours=3):
        return
    setz(views_zeit=now().isoformat(timespec="minutes"))
    if not any(u.get("url") for m in d["clips"].values() for u in m.get("uploads", [])):
        return
    out = server.views_task({"log": ""})
    sys.path.insert(0, str(ROOT / "tools"))
    import lernen
    e = lernen.berechne()
    log(f"Aufrufe: {out.splitlines()[0]} · Lernschleife: {e['reif']} Posts ausgewertet")


def veroeffentliche(mp4, rel, meta, kid, ziele, mom, sc, aktiv, posts, still=False):
    heute = server.today()
    caption = mp4.with_suffix(".txt").read_text(encoding="utf-8-sig").strip() if mp4.with_suffix(".txt").exists() else ""
    titel = (meta.get("hook") or caption.split("\n")[0])[:95]
    job = {"log": ""}
    erg, urls = [], {}
    for p in ziele:
        try:
            r = PF.ig_publish(mp4, caption, job) if p == "instagram" else PF.yt_publish(mp4, titel, caption, "public", job)
            with server.LOCK:
                dd = server.load()
                mm = dd["clips"].setdefault(rel, {})
                mm.setdefault("uploads", []).append({**r, "datum": heute, "ts": time.time(), "auto": True})
                mm["status"] = "hochgeladen"
                mm["moment"] = mom
                if kid:
                    mm["kampagne"] = kid
                server.save(dd)
            urls[p] = r.get("url")
            erg.append(f"✓ {p}: {r.get('url')}")
        except Exception as e:  # noqa
            erg.append(f"✗ {p}: {str(e)[:160]}")
    if not urls:
        log("Posten fehlgeschlagen: " + " | ".join(erg))
        PF.notify("⚠ Autopilot: Posten fehlgeschlagen", " | ".join(erg))
        return False
    setz(posts=(posts + [dict(datum=heute, ts=time.time(), clip=rel, urls=urls)])[-60:])
    k = aktiv.get(kid, {})
    frist = (now() + datetime.timedelta(minutes=30)).strftime("%H:%M")
    text = (f"🎬 „{titel}“ (Score {sc}/10) ist online:\n" + "\n".join(f"• {p}: {u}" for p, u in urls.items())
            + (f"\n\n💰 Jetzt bei „{k.get('name')}“ einreichen – bis {frist} Uhr!\n{k.get('link', '')}" if k else "")
            + "\n\n📱 TikTok: dieses Video speichern und hochladen, Caption:\n\n" + caption)
    PF.notify("Neues Reel gepostet", text, mp4)
    log(f"Gepostet: {mp4.name} ({' / '.join(urls)})")
    return True


def main():
    if LOCKF.exists() and time.time() - LOCKF.stat().st_mtime < 3 * 3600:
        return  # vorheriger Lauf arbeitet noch
    LOCKF.write_text(str(os.getpid()))
    try:
        d, s = settings()
        if not s["an"]:
            return
        for name, fn in (("Plan", schritt_plan), ("Posten", schritt_posten), ("Live", schritt_live),
                         ("Fabrik", schritt_fabrik), ("Auto-Plan", schritt_autoplan), ("Aufrufe", schritt_views), ("Radar", schritt_radar),
                         ("Stil", schritt_stil), ("Plan", schritt_plan),
                         ("Posten", schritt_posten)):
            try:
                d, s = settings()
                fn(d, s)
            except Exception as e:  # noqa
                log(f"{name}: FEHLER {str(e)[:200]}")
                with (DASH / "auto_fehler.txt").open("a", encoding="utf-8") as f:
                    f.write(f"\n--- {now()}\n{traceback.format_exc()}")
    finally:
        LOCKF.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
