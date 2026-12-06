# -*- coding: utf-8 -*-
"""Stream-Wächter: beobachtet EINEN Streamer rund um die Uhr und protokolliert alles.

Läuft dauerhaft im Hintergrund (Aufgabenplanung bei Anmeldung + Autopilot startet ihn neu, falls er fehlt).
  * Live-Erkennung alle ~60 s auf Twitch, Kick und YouTube (öffentliche Daten, keine Anmeldung nötig)
  * Aufnahme des Streams (yt-dlp) -> alle 30 Min. ein Teil an die Clip-Fabrik (inkl. Chat-Signalen)
  * Chat-Mitschnitt: Twitch (offizielles IRC, anonymer Lesezugang), Kick (öffentliche Nachrichtenliste),
    YouTube (Live-Chat über yt-dlp)
  * Chat-Explosionen (plötzlich viel mehr Nachrichten) -> SOFORT-Clip der letzten ~90 s
  * Titel-, Spiel- und Zuschauerverlauf, Tagebuch je 30 Min. (aus dem Fabrik-Plan, keine Zusatzkosten)
  * Offline: Aktivitäten-Feed (neue YouTube-Videos/Shorts, neue VODs, meistgesehene Zuschauer-Clips)
Alles landet in ROOT/streams/<session>/ (session.json, chat.jsonl) und streams/feed.json.

  python waechter.py            # Dauerbetrieb
  python waechter.py once       # ein einzelner Prüfdurchlauf (Test)
"""
import collections, datetime, json, os, re, socket, statistics, subprocess, sys, pathlib, threading, time, urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import clipper as C  # noqa: E402
import fabrik as F  # noqa: E402

ROOT = C.ROOT
STREAMS = ROOT / "streams"
LIVE = ROOT / "input" / "live"
HEART = ROOT / "dashboard" / "waechter.json"
LIVE_ST = ROOT / "dashboard" / "live_state.json"
FEED = STREAMS / "feed.json"
PY = sys.executable.replace("pythonw.exe", "python.exe")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36",
      "Accept": "application/json, text/plain, */*"}
TEIL_MIN = 30
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def now():
    return datetime.datetime.now()


def log(msg):
    line = f"{now():%d.%m. %H:%M:%S} {msg}"
    if sys.stdout:
        print(line, flush=True)
    with (STREAMS / "waechter.log").open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def rj(p, d=None):
    try:
        return json.loads(pathlib.Path(p).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return d


def wj(p, obj):
    p = pathlib.Path(p)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def _tls():
    import ssl
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(certifi.where())
    except ImportError:
        pass
    return ctx


urllib.request.install_opener(urllib.request.build_opener(urllib.request.HTTPSHandler(context=_tls())))


def http(url, timeout=15):
    return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read().decode("utf-8", "replace")


def notify(titel, text):
    try:
        sys.path.insert(0, str(ROOT / "dashboard"))
        import platforms as PF
        PF.notify(titel, text)
    except Exception as e:  # noqa
        log(f"Benachrichtigung fehlgeschlagen: {str(e)[:100]}")


# ------------------------------------------------------------------ Plattformen (öffentliche Daten)
def name_von(c, plattform):
    for u in c.get("live_kanaele") or []:
        m = re.search({"twitch": r"twitch\.tv/([^/?#]+)", "kick": r"kick\.com/([^/?#]+)",
                       "youtube": r"youtube\.com/(@[^/?#]+)"}[plattform], u)
        if m:
            return m.group(1)
    n = (c.get("name") or "").strip().lstrip("@")
    return ("@" + n if plattform == "youtube" else n) if n else ""


def twitch_status(n):
    """decapi.me: öffentliche Twitch-Kurzinfos ohne Anmeldung."""
    up = http(f"https://decapi.me/twitch/uptime/{n}")
    if "offline" in up.lower() or "not found" in up.lower():
        return None
    info = dict(live=True, url=f"https://www.twitch.tv/{n}")
    for k in ("title", "game", "viewercount"):
        try:
            info[k] = http(f"https://decapi.me/twitch/{k}/{n}").strip()
        except Exception:  # noqa
            pass
    info["zuschauer"] = int(re.sub(r"\D", "", info.pop("viewercount", "") or "0") or 0)
    info["titel"], info["spiel"] = info.pop("title", ""), info.pop("game", "")
    return info


_KICK = {}


def kick_status(n):
    d = json.loads(http(f"https://kick.com/api/v2/channels/{n}"))
    _KICK[n] = d.get("id")
    ls = d.get("livestream")
    if not ls or not ls.get("is_live", True):
        return None
    cats = ls.get("categories") or [{}]
    return dict(live=True, url=f"https://kick.com/{n}", titel=ls.get("session_title", ""), spiel=(cats[0] or {}).get("name", ""),
                zuschauer=int(ls.get("viewer_count") or 0), kanal_id=d.get("id"))


def youtube_status(n):
    import yt_dlp
    try:
        with yt_dlp.YoutubeDL(dict(quiet=True, no_warnings=True, skip_download=True)) as y:
            i = y.extract_info(f"https://www.youtube.com/{n}/live", download=False)
    except Exception:  # noqa
        return None
    if not (i.get("is_live") or i.get("live_status") == "is_live"):
        return None
    return dict(live=True, url=i.get("webpage_url") or f"https://www.youtube.com/{n}/live", titel=i.get("title", ""),
                spiel=", ".join(i.get("categories") or []), zuschauer=int(i.get("concurrent_view_count") or 0), video_id=i.get("id"))


STATUS = dict(twitch=twitch_status, kick=kick_status, youtube=youtube_status)


# ------------------------------------------------------------------ Chat-Mitschnitt
class Chat:
    """Schreibt jede Nachricht als Zeile nach chat.jsonl: {"s": Sekunde seit Stream-Start, "u": Name, "m": Text}."""

    def __init__(self, sess, plattform, info, n):
        self.sess, self.pl, self.info, self.n = sess, plattform, info, n
        self.f = (STREAMS / sess["id"] / "chat.jsonl").open("a", encoding="utf-8")
        self.t0 = datetime.datetime.fromisoformat(sess["start_exakt"]).timestamp()
        self.anzahl, self.stop, self.lock = 0, threading.Event(), threading.Lock()
        self.letzte = collections.deque(maxlen=30000)  # (zeit, text) für Explosions-Analyse
        self.proc = None
        threading.Thread(target=self.lauf, daemon=True).start()

    def schreib(self, user, msg):
        t = time.time()
        with self.lock:
            self.f.write(json.dumps(dict(s=round(t - self.t0, 1), u=user, m=msg), ensure_ascii=False) + "\n")
            self.anzahl += 1
            self.letzte.append((t, msg))
            if self.anzahl % 50 == 0:
                self.f.flush()

    def lauf(self):
        while not self.stop.is_set():
            try:
                {"twitch": self.twitch, "kick": self.kick, "youtube": self.youtube}[self.pl]()
            except Exception as e:  # noqa
                log(f"Chat ({self.pl}) unterbrochen: {str(e)[:120]} – neuer Versuch in 20 s")
            self.stop.wait(20)

    def twitch(self):  # offizielles Twitch-IRC, anonymer Lesezugang (justinfan) – keine Anmeldung
        s = socket.create_connection(("irc.chat.twitch.tv", 6667), timeout=300)
        s.sendall(f"NICK justinfan{int(time.time()) % 100000}\r\nCAP REQ :twitch.tv/tags\r\nJOIN #{self.n.lower()}\r\n".encode())
        buf = ""
        while not self.stop.is_set():
            data = s.recv(8192)
            if not data:
                raise ConnectionError("Verbindung geschlossen")
            buf += data.decode("utf-8", "replace")
            *lines, buf = buf.split("\r\n")
            for l in lines:
                if l.startswith("PING"):
                    s.sendall(b"PONG :tmi.twitch.tv\r\n")
                elif " PRIVMSG " in l:
                    m = re.search(r"display-name=([^;]*).*? PRIVMSG #\S+ :(.*)$", l)
                    if m:
                        self.schreib(m.group(1), m.group(2))
        s.close()

    def kick(self):  # öffentliche Liste der letzten Nachrichten, alle 3 s abgefragt
        kid = self.info.get("kanal_id") or _KICK.get(self.n)
        gesehen = collections.deque(maxlen=3000)
        while not self.stop.is_set():
            d = json.loads(http(f"https://kick.com/api/v2/channels/{kid}/messages"))
            for m in reversed((d.get("data") or {}).get("messages") or []):
                if m["id"] in gesehen:
                    continue
                gesehen.append(m["id"])
                self.schreib((m.get("sender") or {}).get("username", "?"), m.get("content", ""))
            self.stop.wait(3)

    def youtube(self):  # Live-Chat-Mitschnitt über yt-dlp (schreibt fortlaufend eine JSON-Zeile pro Aktion)
        ziel = STREAMS / self.sess["id"] / "yt_chat"
        self.proc = subprocess.Popen([PY, "-m", "yt_dlp", "--skip-download", "--write-subs", "--sub-langs", "live_chat",
                                      "-o", str(ziel), self.info["url"]], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=NOWIN)
        datei, pos = None, 0
        while not self.stop.is_set() and self.proc.poll() is None:
            datei = datei or next(iter(ziel.parent.glob("yt_chat*.live_chat.json*")), None)
            if datei and datei.exists():
                with datei.open(encoding="utf-8", errors="replace") as f:
                    f.seek(pos)
                    for line in f:
                        try:
                            for act in json.loads(line).get("replayChatItemAction", {}).get("actions", [json.loads(line)]):
                                r = (act.get("addChatItemAction") or {}).get("item", {}).get("liveChatTextMessageRenderer")
                                if r:
                                    self.schreib((r.get("authorName") or {}).get("simpleText", "?"),
                                                 "".join(x.get("text", "") for x in r.get("message", {}).get("runs", [])))
                        except ValueError:
                            pass
                    pos = f.tell()
            self.stop.wait(3)

    def rate(self, sek):
        grenze = time.time() - sek
        with self.lock:
            return sum(1 for t, _ in self.letzte if t >= grenze)

    def top_texte(self, sek=40, n=6):
        grenze = time.time() - sek
        with self.lock:
            msgs = [m for t, m in self.letzte if t >= grenze]
        c = collections.Counter(re.sub(r"\s+", " ", m.strip().upper())[:40] for m in msgs if m.strip())
        return [f"{k} ×{v}" if v > 1 else k for k, v in c.most_common(n)]

    def ende(self):
        self.stop.set()
        if self.proc and self.proc.poll() is None:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)], capture_output=True, creationflags=NOWIN)
        with self.lock:
            self.f.flush(); self.f.close()


# ------------------------------------------------------------------ Sitzung
class Sitzung:
    def __init__(self, plattform, info, n, c):
        st = now()
        sid = f"{st:%Y-%m-%d_%H%M}_{plattform}"
        (STREAMS / sid).mkdir(parents=True, exist_ok=True)
        LIVE.mkdir(parents=True, exist_ok=True)
        self.c, self.pl, self.n = c, plattform, n
        self.datei = LIVE / f"{F.slug(c.get('name') or n)}_{st:%Y%m%d_%H%M}_{plattform}.ts"
        self.s = dict(id=sid, plattform=plattform, url=info["url"], start=st.isoformat(timespec="minutes"),
                      start_exakt=st.isoformat(timespec="seconds"), ende=None, titel=info.get("titel", ""), spiel=info.get("spiel", ""),
                      peak=info.get("zuschauer", 0), nachrichten=0, aufnahme=str(self.datei), teile=[], events=[], zuschauer=[],
                      chat_rate=[], explosionen=0, clips=0, status="live")
        self.rec = subprocess.Popen([PY, "-m", "yt_dlp", "-f", "bv*[height<=1080]+ba/best[height<=1080]/best", "--hls-use-mpegts", "--no-part",
                                     "--ffmpeg-location", str(pathlib.Path(C.FFMPEG).parent),
                                     "--no-live-from-start",
                                     "-o", str(self.datei), info["url"]], cwd=str(LIVE), stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, creationflags=NOWIN)
        self.rec_t0 = time.time()
        self.chat = Chat(self.s, plattform, info, n)
        self.verarbeitet_bis, self.letzte_explosion, self.offline_zaehler = 0.0, 0.0, 0
        self.raten = collections.deque(maxlen=120)  # Chat-Nachrichten je 30 s (1 h)
        self.event("start", f"Stream gestartet auf {plattform.capitalize()}: „{self.s['titel']}“" + (f" · {self.s['spiel']}" if self.s['spiel'] else ""))
        self.speichern()
        notify("🔴 Live: " + (c.get("name") or n), f"{plattform.capitalize()}: {self.s['titel']}\nAufnahme + Chat-Mitschnitt laufen.")

    def sek(self):
        return round(time.time() - self.rec_t0)

    @property
    def datei(self):
        """Tatsächliche Aufnahmedatei (YouTube hängt beim Zusammenführen eine Endung an)."""
        if self._datei.exists():
            return self._datei
        for p in sorted(self._datei.parent.glob(self._datei.stem + "*")):
            if "_teil" not in p.name and "_sofort" not in p.name and not p.name.endswith(".txt"):
                return p
        return self._datei

    @datei.setter
    def datei(self, v):
        self._datei = v

    def event(self, typ, text, **extra):
        self.s["events"].append(dict(zeit=now().isoformat(timespec="seconds"), sek=self.sek(), typ=typ, text=text, **extra))
        log(f"[{self.s['id']}] {text}")

    def speichern(self):
        self.s["nachrichten"] = self.chat.anzahl
        wj(STREAMS / self.s["id"] / "session.json", self.s)
        wj(LIVE_ST, dict(aufnahme=dict(start=self.s["start"], titel=self.s["titel"], plattform=self.pl, url=self.s["url"],
                                       sitzung=self.s["id"], datei=str(self.datei), spiel=self.s["spiel"])))

    def meta(self, info):
        if info.get("titel") and re.sub(r"\d", "", info["titel"]) != re.sub(r"\d", "", self.s["titel"]):
            self.event("titel", f"Neuer Titel: „{info['titel']}“"); self.s["titel"] = info["titel"]
        if info.get("spiel") and info["spiel"] != self.s["spiel"]:
            self.event("spiel", f"Wechsel zu: {info['spiel']}"); self.s["spiel"] = info["spiel"]
        z = info.get("zuschauer") or 0
        if z:
            self.s["zuschauer"].append([self.sek(), z])
            if z > self.s["peak"]:
                self.s["peak"] = z

    def takt(self):
        """Alle ~30 s: Chat-Rate messen, Explosionen erkennen."""
        r = self.chat.rate(30)
        self.raten.append(r)
        self.s["chat_rate"].append([self.sek(), r])
        self.s["chat_rate"] = self.s["chat_rate"][-2000:]
        if len(self.raten) < 8:
            return
        basis = statistics.median(list(self.raten)[:-1]) or 1
        if r >= max(3 * basis, basis + 25) and time.time() - self.letzte_explosion > 600:
            self.letzte_explosion = time.time()
            top = self.chat.top_texte()
            self.s["explosionen"] += 1
            self.event("explosion", f"Chat-Explosion: {r} Nachrichten in 30 s ({r / basis:.1f}× normal)", chat=top,
                       faktor=round(r / basis, 1))
            threading.Timer(30, self.sofort_clip, args=(self.sek(), top, round(r / basis, 1))).start()

    def sofort_clip(self, sek, top, faktor):
        """Die letzten ~90 s um die Explosion herum sofort an die Fabrik – wer zuerst postet, gewinnt."""
        try:
            von = max(0, sek - 80)
            out = LIVE / f"{self.datei.stem}_sofort_{sek}.mp4"
            subprocess.run([C.FFMPEG, "-v", "error", "-y", "-ss", str(von), "-i", str(self.datei), "-t", "110", "-c", "copy", str(out)],
                           check=True, creationflags=NOWIN)
            kontext = (f"\nSIGNAL - LIVE CHAT EXPLOSION: chat went {faktor}x above normal right at the end of this footage "
                       f"(around second {sek - von} of it). Most repeated chat messages: {' | '.join(top)}.\n"
                       "This is the moment - find what triggered it. Create 1 moment with the variants.\n")
            WARTESCHLANGE.append(dict(datei=out, kontext=kontext, titel=f"LIVE {self.s['titel']}", sitzung=self.s["id"], art="sofort",
                                      offset=von, momente=1))
        except Exception as e:  # noqa
            log(f"Sofort-Clip fehlgeschlagen: {str(e)[:150]}")

    def teil(self, final=False):
        d = F.C.duration(str(self.datei)) if self.datei.exists() else 0
        if d - self.verarbeitet_bis < (60 if final else TEIL_MIN * 60):
            return
        bis = d if final else d - 5
        nr = len(self.s["teile"]) + 1
        out = LIVE / f"{self.datei.stem}_teil{nr:02d}.mp4"
        subprocess.run([C.FFMPEG, "-v", "error", "-y", "-ss", f"{self.verarbeitet_bis:.1f}", "-i", str(self.datei),
                        "-t", f"{bis - self.verarbeitet_bis:.1f}", "-c", "copy", str(out)], check=True, creationflags=NOWIN)
        ex = [e for e in self.s["events"] if e["typ"] == "explosion" and self.verarbeitet_bis <= e["sek"] <= bis]
        kontext = ""
        if ex:
            kontext = ("\nSIGNAL - LIVE CHAT EXPLOSIONS in this footage (second of footage, factor, top chat):\n" + "\n".join(
                f"- ~{e['sek'] - self.verarbeitet_bis:.0f}s: {e.get('faktor')}x normal chat | {' | '.join(e.get('chat', []))}" for e in ex)
                + "\nPrioritise these moments.\n")
        self.s["teile"].append(dict(nr=nr, datei=str(out), offset=self.verarbeitet_bis, dauer=round(bis - self.verarbeitet_bis),
                                    work="lokal-" + out.stem))
        WARTESCHLANGE.append(dict(datei=out, kontext=kontext, titel=self.s["titel"], sitzung=self.s["id"], art="teil", nr=nr,
                                  offset=self.verarbeitet_bis))
        self.verarbeitet_bis = bis
        self.event("teil", f"Teil {nr} ({(bis - self.s['teile'][-1]['offset']) / 60:.0f} Min.) geht an die Clip-Fabrik")

    def beenden(self):
        if self.rec.poll() is None:  # ganzen Prozessbaum beenden (yt-dlp startet ffmpeg als Kindprozess)
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.rec.pid)], capture_output=True, creationflags=NOWIN)
        time.sleep(3)
        try:
            self.teil(final=True)
        except Exception as e:  # noqa
            log(f"Letzter Teil fehlgeschlagen: {str(e)[:120]}")
        self.chat.ende()
        self.s.update(ende=now().isoformat(timespec="minutes"), status="beendet", dauer_min=round(self.sek() / 60))
        self.event("ende", f"Stream beendet nach {self.sek() / 3600:.1f} h · Peak {self.s['peak']:,} Zuschauer · "
                           f"{self.chat.anzahl:,} Chat-Nachrichten · {self.s['explosionen']} Chat-Explosionen".replace(",", "."))
        self.speichern()
        wj(LIVE_ST, dict(letzte=self.s["id"]))
        notify("⚫ Stream beendet", self.s["events"][-1]["text"])


# ------------------------------------------------------------------ Verarbeitung (eine Fabrik-Aufgabe nach der anderen)
WARTESCHLANGE = collections.deque()
_AKTIV = {"proc": None, "job": None}


def verarbeitung():
    p, job = _AKTIV["proc"], _AKTIV["job"]
    if p and p.poll() is None:
        return
    if p and job:  # fertig -> Tagebuch + Clip-Zahl in die Sitzung übernehmen
        _AKTIV.update(proc=None, job=None)
        sf = STREAMS / job["sitzung"] / "session.json"
        s = SESSION.s if SESSION and SESSION.s["id"] == job["sitzung"] else rj(sf)
        plan = rj(F.WORK / F.slug("lokal-" + pathlib.Path(job["datei"]).stem) / "plan.json", {}) or {}
        clips = []
        for d in sorted(F.OUT.glob("*"))[-2:]:
            for j in d.glob("*.json"):
                m = rj(j, {}) or {}
                if m.get("vod") == "lokal-" + pathlib.Path(job["datei"]).stem:
                    clips.append(str(j.with_suffix(".mp4").relative_to(ROOT).as_posix()))
        if s:
            ev = dict(zeit=now().isoformat(timespec="seconds"), sek=round(job.get("offset", 0)), typ="tagebuch" if job["art"] == "teil" else "sofortclip",
                      text=(plan.get("tagebuch") or ("Sofort-Clip zur Chat-Explosion" if job["art"] == "sofort" else "Teil verarbeitet")),
                      themen=plan.get("themen", []), clips=clips, teil=job.get("nr"))
            s["events"].append(ev)
            s["clips"] = s.get("clips", 0) + len(clips)
            if SESSION and SESSION.s["id"] == job["sitzung"]:
                SESSION.speichern()
            else:
                wj(sf, s)
        log(f"Fabrik fertig ({job['art']}): {len(clips)} Clips")
        if clips and job["art"] == "sofort":
            notify("⚡ Sofort-Clip bereit", f"{len(clips)} Varianten zur Chat-Explosion – im Dashboard unter „Heute“.")
    if WARTESCHLANGE:
        job = WARTESCHLANGE.popleft()
        kf = pathlib.Path(job["datei"]).with_suffix(".kontext.txt")
        kf.write_text(job.get("kontext", ""), encoding="utf-8")
        _AKTIV.update(job=job, proc=subprocess.Popen(
            [PY, "-W", "ignore", str(ROOT / "tools" / "fabrik.py"), "lokal", str(job["datei"]), "--kontext", str(kf), "--titel", job["titel"], "--prio"],
            cwd=str(ROOT), stdout=open(STREAMS / "fabrik_live.log", "a", encoding="utf-8"), stderr=subprocess.STDOUT,
            env=dict(os.environ, PYTHONIOENCODING="utf-8"), creationflags=NOWIN))


# ------------------------------------------------------------------ Aktivitäten-Feed (auch wenn er offline ist)
def feed_pruefen(c):
    feed = rj(FEED, {"items": []}) or {"items": []}
    bekannt = {x["id"] for x in feed["items"]}
    neu = []
    quellen = []
    yt = name_von(c, "youtube")
    if yt:
        quellen += [("YouTube-Video", f"https://www.youtube.com/{yt}/videos"), ("YouTube-Short", f"https://www.youtube.com/{yt}/shorts")]
    tw = name_von(c, "twitch")
    if tw:
        quellen += [("Twitch-VOD", f"https://www.twitch.tv/{tw}/videos?filter=archives&sort=time"),
                    ("Zuschauer-Clip", f"https://www.twitch.tv/{tw}/clips?filter=clips&range=24hr")]
    import yt_dlp
    for art, u in quellen:
        try:
            with yt_dlp.YoutubeDL(dict(extract_flat=True, playlistend=6, quiet=True, no_warnings=True)) as y:
                info = y.extract_info(u, download=False)
        except Exception:  # noqa
            continue
        for e in (info.get("entries") or [])[:6]:
            if not e or not e.get("id"):
                continue
            iid = f"{art}:{e['id']}"
            if iid in bekannt:
                continue
            url = e.get("url") or ""
            if url and not url.startswith("http"):
                url = "https://www.youtube.com/watch?v=" + url
            neu.append(dict(id=iid, art=art, titel=e.get("title", ""), url=url, aufrufe=e.get("view_count"),
                            dauer=e.get("duration"), gefunden=now().isoformat(timespec="minutes")))
    if neu:
        erst = not feed["items"]
        feed["items"] = (neu + feed["items"])[:300]
        wj(FEED, feed)
        if not erst:
            log(f"Feed: {len(neu)} neue Aktivitäten ({', '.join(sorted({x['art'] for x in neu}))})")
    feed["geprueft"] = now().isoformat(timespec="minutes")
    wj(FEED, feed)


# ------------------------------------------------------------------ Hauptschleife
SESSION = None


def herzschlag(c, status):
    wj(HEART, dict(pid=os.getpid(), zeit=now().isoformat(timespec="seconds"), ts=time.time(), streamer=c.get("name", ""),
                   status=status, warteschlange=len(WARTESCHLANGE), verarbeitung=bool(_AKTIV["proc"] and _AKTIV["proc"].poll() is None),
                   sitzung=SESSION.s["id"] if SESSION else None))


def pruefe_live(c, runde):
    """Twitch + Kick jede Runde (schnell), YouTube jede 3. Runde (langsamer)."""
    for pl in ("twitch", "kick", "youtube"):
        n = name_von(c, pl)
        if not n or (pl == "youtube" and runde % 3):
            continue
        try:
            info = STATUS[pl](n)
        except Exception:  # noqa
            info = None
        if info:
            return pl, n, info
    return None, None, None


def main(einmal=False):
    global SESSION
    STREAMS.mkdir(parents=True, exist_ok=True)
    alt = rj(HEART, {}) or {}
    if not einmal and alt.get("pid") and alt.get("pid") != os.getpid() and time.time() - alt.get("ts", 0) < 150:
        r = subprocess.run(["tasklist", "/FI", f"PID eq {alt['pid']}", "/NH"], capture_output=True, text=True, creationflags=NOWIN)
        if str(alt["pid"]) in r.stdout:
            if sys.stdout:
                print("Wächter läuft bereits.")
            return
    log("Wächter gestartet.")
    runde, letzter_feed, letzter_meta = 0, 0.0, 0.0
    while True:
        c = F.cfg()
        if not c.get("name") and not c.get("live_kanaele"):
            herzschlag(c, "kein Streamer eingetragen")
            if einmal:
                return
            time.sleep(60); continue
        try:
            if SESSION:
                SESSION.takt()
                if time.time() - letzter_meta > 120:
                    letzter_meta = time.time()
                    info = None
                    try:
                        info = STATUS[SESSION.pl](SESSION.n)
                    except Exception:  # noqa
                        info = {"live": True}  # Netzwerkfehler != Stream vorbei
                    if info:
                        SESSION.meta(info); SESSION.offline_zaehler = 0
                    else:
                        SESSION.offline_zaehler += 1
                SESSION.teil()
                SESSION.speichern()
                if SESSION.offline_zaehler >= 3 or (SESSION.rec.poll() is not None and SESSION.offline_zaehler >= 1):
                    SESSION.beenden(); SESSION = None
                herzschlag(c, "live")
            else:
                if runde % 2 == 0:
                    pl, n, info = pruefe_live(c, runde // 2)
                    if pl:
                        SESSION = Sitzung(pl, info, n, c)
                        letzter_meta = time.time()
                if not SESSION and time.time() - letzter_feed > 1800:
                    letzter_feed = time.time()
                    feed_pruefen(c)
                herzschlag(c, "live" if SESSION else "wartet")
            verarbeitung()
        except Exception as e:  # noqa
            log(f"Fehler: {str(e)[:200]}")
        if einmal:
            return
        runde += 1
        time.sleep(30)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa
        pass
    main(einmal=len(sys.argv) > 1 and sys.argv[1] == "once")
