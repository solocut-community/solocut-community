# -*- coding: utf-8 -*-
"""Offizielle Plattform-Verknuepfungen fuer die Clip-Zentrale (nur offizielle APIs).

Zugangsdaten liegen in dashboard\\.verbindungen\\<plattform>.json und werden NIE an den Browser
oder in Logs ausgegeben.
  instagram: Graph API (Business/Creator-Konto), Token + IG-User-ID, Reels per Resumable Upload
  youtube:   YouTube Data API v3, OAuth (Desktop-Client), Upload + Statistiken
  tiktok:    Content Posting API (Entwurf in die TikTok-Inbox) + Display API (Aufrufe)
"""
import base64, hashlib, json, os, pathlib, secrets, ssl, time, urllib.error, urllib.parse, urllib.request


def _tls_kontext():
    """Windows-Zertifikatsspeicher + aktuelle Mozilla-Liste (certifi). Manchen Windows-Installationen fehlen neue
    Stammzertifikate (z. B. GoDaddy-Root von api.telegram.org) -> 'self-signed certificate in certificate chain'.
    Die Prüfung bleibt voll aktiv, es werden nur mehr vertrauenswürdige Wurzeln gekannt."""
    ctx = ssl.create_default_context()
    try:
        import certifi
        ctx.load_verify_locations(certifi.where())
    except ImportError:
        pass
    return ctx


urllib.request.install_opener(urllib.request.build_opener(urllib.request.HTTPSHandler(context=_tls_kontext())))

DIR = pathlib.Path(__file__).resolve().parent / ".verbindungen"
DIR.mkdir(exist_ok=True)
PORT = 8766
REDIRECT = {"youtube": f"http://127.0.0.1:{PORT}/oauth/youtube", "tiktok": f"http://127.0.0.1:{PORT}/oauth/tiktok/"}
IG_V = "v27.0"
IG_G = f"https://graph.facebook.com/{IG_V}"


IG_I = f"https://graph.instagram.com/{IG_V}"


def _ig(tok):
    """Server für den Token: beim Verbinden getestet und gespeichert (Meta gibt je nach Weg EAA… oder IGAA… aus)."""
    c = cfg("instagram")
    if c.get("token") == tok and c.get("host"):
        return c["host"]
    return IG_I if str(tok).startswith("IG") else IG_G


def _ig_probe(token, user_id):
    """Findet den passenden Server und prüft, ob der Token Statistiken (Insights) lesen darf."""
    info, host, err = None, None, None
    for h in ([IG_I, IG_G] if token.startswith("IG") else [IG_G, IG_I]):
        try:
            info = http(f"{h}/{user_id}?" + urllib.parse.urlencode({"fields": "username", "access_token": token}))
            host = h
            break
        except Exception as e:  # noqa
            err = e
    if not host:
        raise err
    stats = False
    try:  # Facebook-Login-Tokens: Berechtigungsliste direkt abfragen
        perms = http(f"{IG_G}/me/permissions?access_token={urllib.parse.quote(token)}").get("data", [])
        stats = any(p.get("status") == "granted" and p.get("permission") in
                    ("instagram_manage_insights", "instagram_business_manage_insights") for p in perms)
    except Exception:  # noqa
        pass
    if not stats:  # sonst praktisch testen: Insights des neuesten Beitrags lesen
        try:
            m = http(f"{host}/{user_id}/media?" + urllib.parse.urlencode({"fields": "id", "limit": 1, "access_token": token}))
            mid = (m.get("data") or [{}])[0].get("id")
            if mid:
                http(f"{host}/{mid}/insights?" + urllib.parse.urlencode({"metric": "views", "access_token": token}))
                stats = True
        except Exception:  # noqa
            pass
    return info, host, stats
PENDING = {}  # state -> (plattform, verifier)


# ------------------------------------------------------------------ helpers
def cfg(p):
    f = DIR / f"{p}.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def save_cfg(p, d):
    f = DIR / f"{p}.json"
    f.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def _scrub(text, c):
    for k in ("token", "access_token", "refresh_token", "client_secret"):
        if c.get(k):
            text = text.replace(c[k], "<geheim>")
    return text


def http(url, data=None, headers=None, method=None, raw=False, timeout=300):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
            if raw:
                return r, body
            return json.loads(body.decode() or "{}")
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        try:
            j = json.loads(body)
        except Exception:
            j = {"body": body[:400]}
        raise RuntimeError(f"HTTP {e.code}: {json.dumps(j, ensure_ascii=False)[:500]}")


def form(url, params):
    return http(url, data=urllib.parse.urlencode(params).encode(), method="POST",
                headers={"Content-Type": "application/x-www-form-urlencoded"})


def status():
    out = {}
    for p in ("instagram", "youtube", "tiktok"):
        c = cfg(p)
        connected = bool(c.get("token") or c.get("refresh_token"))
        out[p] = dict(verbunden=connected, konto=c.get("konto", ""), app=bool(c.get("client_id") or c.get("client_key")),
                      hinweis=c.get("hinweis", ""), seit=c.get("seit", ""))
        if p == "tiktok":
            out[p].update(direkt_gewuenscht=bool(c.get("direct")), direkt=connected and "video.publish" in c.get("scope", ""),
                          geprueft=bool(c.get("audited")))
        if p == "instagram":
            out[p]["statistik"] = bool(c.get("statistik"))
    t = cfg("telegram")
    out["telegram"] = dict(verbunden=bool(t.get("token") and t.get("chat_id")), bot=t.get("bot", ""),
                           wartet=bool(t.get("token") and not t.get("chat_id")))
    return out


# ------------------------------------------------------------------ Benachrichtigungen (Windows + Telegram)
def tg_connect(token=None):
    """Bot-Token speichern; Chat-ID aus der letzten /start-Nachricht an den Bot holen."""
    c = cfg("telegram")
    if token:
        token = token.strip()
        me = http(f"https://api.telegram.org/bot{token}/getMe").get("result", {})
        c = {"token": token, "bot": "@" + me.get("username", "?")}
    if not c.get("token"):
        raise ValueError("Bitte zuerst den Bot-Token eintragen.")
    try:
        ups = http(f"https://api.telegram.org/bot{c['token']}/getUpdates?limit=20").get("result", [])
    except Exception as e:  # noqa
        raise RuntimeError(_scrub(str(e), c))
    chats = [u["message"]["chat"] for u in ups if u.get("message", {}).get("chat", {}).get("type") == "private"]
    if chats:
        c["chat_id"] = chats[-1]["id"]
    save_cfg("telegram", c)
    if c.get("chat_id"):
        tg_send("✅ Clip-Zentrale ist verbunden. Hier bekommst du ab jetzt jedes gepostete Reel mit Caption und Einreich-Link.")
    return dict(bot=c["bot"], verbunden=bool(c.get("chat_id")))


def tg_send(text, video=None):
    c = cfg("telegram")
    if not (c.get("token") and c.get("chat_id")):
        return False
    base = f"https://api.telegram.org/bot{c['token']}"
    try:
        if video and pathlib.Path(video).stat().st_size < 49 * 1024 * 1024:
            bnd = "----cz" + secrets.token_hex(8)
            parts = []
            for k, v in (("chat_id", str(c["chat_id"])), ("caption", text[:1024]), ("supports_streaming", "true")):
                parts.append(f"--{bnd}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
            parts.append(f"--{bnd}\r\nContent-Disposition: form-data; name=\"video\"; filename=\"{pathlib.Path(video).name}\"\r\n"
                         f"Content-Type: video/mp4\r\n\r\n".encode() + pathlib.Path(video).read_bytes() + b"\r\n")
            parts.append(f"--{bnd}--\r\n".encode())
            http(base + "/sendVideo", data=b"".join(parts), method="POST",
                 headers={"Content-Type": f"multipart/form-data; boundary={bnd}"})
            if len(text) > 1024:
                http(base + "/sendMessage", data=json.dumps({"chat_id": c["chat_id"], "text": text[1024:4000]}).encode(),
                     method="POST", headers={"Content-Type": "application/json"})
        else:
            http(base + "/sendMessage", data=json.dumps({"chat_id": c["chat_id"], "text": text[:4000],
                                                          "disable_web_page_preview": True}).encode(),
                 method="POST", headers={"Content-Type": "application/json"})
        return True
    except Exception as e:  # noqa
        print("Telegram-Fehler:", _scrub(str(e), c))
        return False


def win_toast(title, text):
    """Windows-Benachrichtigung rechts unten (ohne Zusatzprogramme)."""
    import subprocess
    esc = lambda s: str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("'", "''")  # noqa: E731
    ps = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null;"
          "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null;"
          f"$x = New-Object Windows.Data.Xml.Dom.XmlDocument; $x.LoadXml('<toast><visual><binding template=\"ToastGeneric\">"
          f"<text>{esc(title)}</text><text>{esc(text[:250])}</text></binding></visual></toast>');"
          "$id='{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
          "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id).Show("
          "[Windows.UI.Notifications.ToastNotification]::new($x))")
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=30,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:  # noqa
        pass


def notify(title, text, video=None):
    win_toast(title, text)
    return tg_send(f"{title}\n\n{text}", video)


def disconnect(p):
    f = DIR / f"{p}.json"
    c = cfg(p)
    keep = {k: c[k] for k in ("client_id", "client_secret", "client_key") if k in c}
    if keep:
        save_cfg(p, keep)
    elif f.exists():
        f.unlink()


# ------------------------------------------------------------------ Instagram
def ig_connect(token, user_id):
    token, user_id = token.strip(), user_id.strip()
    info, host, stats = _ig_probe(token, user_id)
    save_cfg("instagram", {"token": token, "user_id": user_id, "konto": "@" + info.get("username", "?"),
                           "seit": time.strftime("%Y-%m-%d"), "erneuert": time.time(), "host": host, "statistik": stats})
    return info.get("username")


def ig_refresh(min_age_days=20):
    """Instagram-Token (60 Tage gueltig) verlaengern, wenn er aelter als min_age_days ist."""
    c = cfg("instagram")
    if not c.get("token"):
        return "nicht verbunden"
    if c["token"].startswith("EAA"):
        # Facebook-Token (Meta-App, z. B. System-User): graph.instagram.com kann ihn nicht verlängern
        return "Facebook-Token (EAA): keine automatische Verlängerung nötig/möglich"
    if time.time() - c.get("erneuert", 0) < min_age_days * 86400 and c.get("erneuert"):
        return "aktuell"
    try:
        r = http("https://graph.instagram.com/refresh_access_token?" + urllib.parse.urlencode(
            {"grant_type": "ig_refresh_token", "access_token": c["token"]}))
        c.update(token=r["access_token"], erneuert=time.time())
        save_cfg("instagram", c)
        return "Token verlängert"
    except Exception as e:
        raise RuntimeError(_scrub(str(e), c))


def ig_publish(path, caption, job):
    c = cfg("instagram")
    if not c.get("token"):
        raise RuntimeError("Instagram ist nicht verbunden.")
    tok, uid = c["token"], c["user_id"]
    try:
        params = {"media_type": "REELS", "upload_type": "resumable", "caption": caption, "share_to_feed": "true",
                  "access_token": tok}
        try:  # SoloCut: automatisch gewähltes Titelbild (schärfstes Bild mit Gesicht) als Reel-Cover
            cms = json.loads(pathlib.Path(path).with_suffix(".json").read_text(encoding="utf-8")).get("cover_ms")
            if cms is not None:
                params["thumb_offset"] = str(int(cms))
        except (OSError, ValueError):
            pass
        blob = pathlib.Path(path).read_bytes()
        # Instagram antwortet beim Hochladen gelegentlich mit "ProcessingFailedError" (vorübergehend).
        # Dann mit frischem Container bis zu 3x neu versuchen, statt den ganzen Post abzubrechen.
        for versuch in range(1, 4):
            try:
                cid = form(f"{_ig(tok)}/{uid}/media", params)["id"]
                up = http(f"https://rupload.facebook.com/ig-api-upload/{IG_V}/{cid}", data=blob, method="POST",
                          headers={"Authorization": f"OAuth {tok}", "offset": "0", "file_size": str(len(blob)),
                                   "Content-Type": "application/octet-stream"})
                if not up.get("success"):
                    raise RuntimeError(f"Upload fehlgeschlagen: {up}")
                break
            except RuntimeError as e:
                if versuch == 3 or not any(s in str(e) for s in ("ProcessingFailed", "retriable", "HTTP 5")):
                    raise RuntimeError(f"Upload nach {versuch} Versuch(en) fehlgeschlagen: {e}")
                job["log"] = f"Instagram-Upload hakt, Versuch {versuch + 1} von 3 …"
                time.sleep(10 * versuch)
        job["log"] = "Instagram verarbeitet das Video …"
        st = None
        for _ in range(40):
            st = http(f"{_ig(tok)}/{cid}?" + urllib.parse.urlencode({"fields": "status_code", "access_token": tok}))
            if st.get("status_code") in ("FINISHED", "ERROR", "EXPIRED"):
                break
            time.sleep(15)
        if (st or {}).get("status_code") != "FINISHED":
            raise RuntimeError(f"Verarbeitung: {st}")
        mid = form(f"{_ig(tok)}/{uid}/media_publish", {"creation_id": cid, "access_token": tok})["id"]
        info = http(f"{_ig(tok)}/{mid}?" + urllib.parse.urlencode({"fields": "permalink", "access_token": tok}))
        return {"plattform": "instagram", "url": info.get("permalink", ""), "id": mid}
    except Exception as e:
        raise RuntimeError(_scrub(str(e), c))


def ig_views(media_id):
    c = cfg("instagram")
    try:
        r = http(f"{_ig(c['token'])}/{media_id}/insights?" + urllib.parse.urlencode({"metric": "views", "access_token": c["token"]}))
        return int(r["data"][0]["values"][0]["value"])
    except Exception as e:
        raise RuntimeError(_scrub(str(e), c))


# ------------------------------------------------------------------ OAuth (YouTube + TikTok)
def set_app(p, client_id, client_secret):
    c = cfg(p)
    if p == "tiktok":
        c["client_key"] = client_id.strip()
    else:
        c["client_id"] = client_id.strip()
    c["client_secret"] = client_secret.strip()
    save_cfg(p, c)


def auth_url(p):
    c = cfg(p)
    state = secrets.token_urlsafe(16)
    if p == "youtube":
        if not c.get("client_id"):
            raise RuntimeError("Erst Client-ID und Client-Secret von Google eintragen.")
        PENDING[state] = (p, None)
        return "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
            "client_id": c["client_id"], "redirect_uri": REDIRECT[p], "response_type": "code",
            "scope": "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly",
            "access_type": "offline", "prompt": "consent", "state": state})
    if p == "tiktok":
        if not c.get("client_key"):
            raise RuntimeError("Erst Client-Key und Client-Secret von TikTok eintragen.")
        verifier = secrets.token_urlsafe(48)
        PENDING[state] = (p, verifier)
        return "https://www.tiktok.com/v2/auth/authorize/?" + urllib.parse.urlencode({
            "client_key": c["client_key"], "redirect_uri": REDIRECT[p], "response_type": "code",
            # video.publish (Direkt-Posten) nur anfragen, wenn im TikTok-Portal freigeschaltet (Schalter im Dashboard)
            "scope": "user.info.basic,video.upload,video.list" + (",video.publish" if c.get("direct") else ""), "state": state,
            "code_challenge": hashlib.sha256(verifier.encode()).hexdigest(), "code_challenge_method": "S256"})
    raise RuntimeError("Unbekannte Plattform")


def oauth_callback(p, query):
    state = query.get("state", [""])[0]
    if state not in PENDING or PENDING[state][0] != p:
        raise RuntimeError("Ungültige oder abgelaufene Anmeldung. Bitte im Dashboard neu verbinden.")
    _, verifier = PENDING.pop(state)
    if "error" in query:
        raise RuntimeError("Anmeldung abgebrochen: " + query.get("error_description", query["error"])[0])
    code = query["code"][0]
    c = cfg(p)
    try:
        if p == "youtube":
            t = form("https://oauth2.googleapis.com/token", {"code": code, "client_id": c["client_id"],
                     "client_secret": c["client_secret"], "redirect_uri": REDIRECT[p], "grant_type": "authorization_code"})
            c.update(access_token=t["access_token"], refresh_token=t.get("refresh_token", c.get("refresh_token")),
                     expires=time.time() + t.get("expires_in", 3600) - 60, seit=time.strftime("%Y-%m-%d"))
            save_cfg(p, c)
            ch = http("https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true", headers=_yt_h())
            c = cfg(p); c["konto"] = (ch.get("items") or [{}])[0].get("snippet", {}).get("title", "?")
        else:
            t = form("https://open.tiktokapis.com/v2/oauth/token/", {"client_key": c["client_key"],
                     "client_secret": c["client_secret"], "code": code, "grant_type": "authorization_code",
                     "redirect_uri": REDIRECT[p], "code_verifier": verifier})
            if "access_token" not in t:
                raise RuntimeError(f"TikTok-Token: {t}")
            c.update(access_token=t["access_token"], refresh_token=t["refresh_token"], scope=t.get("scope", ""),
                     expires=time.time() + t.get("expires_in", 86400) - 60, seit=time.strftime("%Y-%m-%d"))
            save_cfg(p, c)
            # user.info.basic erlaubt nur open_id/union_id/avatar_url/display_name; "username" bräuchte user.info.profile
            try:
                u = http("https://open.tiktokapis.com/v2/user/info/?fields=open_id,display_name", headers=_tt_h())
                name = u.get("data", {}).get("user", {}).get("display_name") or "?"
            except Exception:
                name = "verbunden (Name nicht abrufbar)"
            c = cfg(p); c["konto"] = name
        save_cfg(p, c)
        return c["konto"]
    except Exception as e:
        raise RuntimeError(_scrub(str(e), c))


def _refresh(p):
    c = cfg(p)
    if not c.get("refresh_token"):
        raise RuntimeError(f"{p} ist nicht verbunden.")
    if c.get("access_token") and time.time() < c.get("expires", 0):
        return c["access_token"]
    if p == "youtube":
        t = form("https://oauth2.googleapis.com/token", {"client_id": c["client_id"], "client_secret": c["client_secret"],
                 "refresh_token": c["refresh_token"], "grant_type": "refresh_token"})
    else:
        t = form("https://open.tiktokapis.com/v2/oauth/token/", {"client_key": c["client_key"],
                 "client_secret": c["client_secret"], "refresh_token": c["refresh_token"], "grant_type": "refresh_token"})
        c["refresh_token"] = t.get("refresh_token", c["refresh_token"])
    c.update(access_token=t["access_token"], expires=time.time() + t.get("expires_in", 3600) - 60)
    save_cfg(p, c)
    return c["access_token"]


def _yt_h():
    return {"Authorization": "Bearer " + _refresh("youtube")}


def _tt_h():
    return {"Authorization": "Bearer " + _refresh("tiktok"), "Content-Type": "application/json; charset=UTF-8"}


# ------------------------------------------------------------------ YouTube
def yt_publish(path, title, description, privacy, job):
    c = cfg("youtube")
    try:
        blob = pathlib.Path(path).read_bytes()
        meta = {"snippet": {"title": title[:100], "description": description[:4900], "categoryId": "20"},
                "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False}}
        r, _ = http("https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
                    data=json.dumps(meta).encode(), method="POST", raw=True,
                    headers={**_yt_h(), "Content-Type": "application/json; charset=UTF-8",
                             "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(len(blob))})
        loc = r.headers["Location"]
        job["log"] = "Video wird zu YouTube hochgeladen …"
        v = http(loc, data=blob, method="PUT", headers={**_yt_h(), "Content-Type": "video/mp4"})
        return {"plattform": "youtube", "url": f"https://www.youtube.com/shorts/{v['id']}", "id": v["id"],
                "privat": v.get("status", {}).get("privacyStatus")}
    except Exception as e:
        raise RuntimeError(_scrub(str(e), c))


def yt_views(ids):
    c = cfg("youtube")
    try:
        r = http("https://www.googleapis.com/youtube/v3/videos?part=statistics&id=" + ",".join(ids), headers=_yt_h())
        return {i["id"]: int(i["statistics"].get("viewCount", 0)) for i in r.get("items", [])}
    except Exception as e:
        raise RuntimeError(_scrub(str(e), c))


# ------------------------------------------------------------------ TikTok
def tt_publish(path, job):
    c = cfg("tiktok")
    try:
        blob = pathlib.Path(path).read_bytes()
        n = len(blob)
        init = http("https://open.tiktokapis.com/v2/post/publish/inbox/video/init/", method="POST", headers=_tt_h(),
                    data=json.dumps({"source_info": {"source": "FILE_UPLOAD", "video_size": n, "chunk_size": n,
                                                     "total_chunk_count": 1}}).encode())
        d = init.get("data", {})
        if not d.get("upload_url"):
            raise RuntimeError(f"TikTok init: {init}")
        job["log"] = "Video wird zu TikTok hochgeladen …"
        http(d["upload_url"], data=blob, method="PUT", raw=True,
             headers={"Content-Type": "video/mp4", "Content-Range": f"bytes 0-{n - 1}/{n}", "Content-Length": str(n)})
        return {"plattform": "tiktok", "url": "", "id": d.get("publish_id"), "entwurf": True}
    except Exception as e:
        raise RuntimeError(_scrub(str(e), c))


def tt_set_direct(on):
    c = cfg("tiktok"); c["direct"] = bool(on); save_cfg("tiktok", c)


def tt_creator_info():
    """Pflicht laut TikTok Content Sharing Guidelines: vor jedem Direkt-Post Konto, erlaubte Sichtbarkeiten und
    Interaktions-Einstellungen des Creators abfragen und im Formular anzeigen."""
    c = cfg("tiktok")
    try:
        r = http("https://open.tiktokapis.com/v2/post/publish/creator_info/query/", method="POST",
                 headers=_tt_h(), data=b"{}")
        if (r.get("error") or {}).get("code", "ok") != "ok":
            raise RuntimeError(r["error"].get("message") or r["error"]["code"])
        return r.get("data", {})
    except Exception as e:
        raise RuntimeError(_scrub(str(e), c))


TT_ERR = {
    "unaudited_client_can_only_post_to_private_accounts":
        "TikTok erlaubt Direkt-Posten erst nach der App-Prüfung (Audit). Bis dahin bitte „Als Entwurf“ wählen.",
    "spam_risk_too_many_posts": "TikTok-Tageslimit für Posts erreicht. Morgen erneut versuchen.",
    "privacy_level_option_mismatch": "Diese Sichtbarkeit ist für dein Konto gerade nicht erlaubt. Andere wählen.",
    "scope_not_authorized": "Direkt-Posten ist noch nicht freigeschaltet: im TikTok-Portal „Direct Post“ aktivieren und neu verbinden.",
}


def tt_direct_publish(path, opts, job):
    """Direkt-Post (video.publish). opts: title, privacy_level, disable_comment/duet/stitch,
    brand_content_toggle, brand_organic_toggle."""
    c = cfg("tiktok")
    try:
        blob = pathlib.Path(path).read_bytes(); n = len(blob)
        post_info = {"title": (opts.get("title") or "")[:2200], "privacy_level": opts["privacy_level"],
                     "disable_comment": bool(opts.get("disable_comment")), "disable_duet": bool(opts.get("disable_duet")),
                     "disable_stitch": bool(opts.get("disable_stitch")),
                     "brand_content_toggle": bool(opts.get("brand_content_toggle")),
                     "brand_organic_toggle": bool(opts.get("brand_organic_toggle"))}
        try:
            init = http("https://open.tiktokapis.com/v2/post/publish/video/init/", method="POST", headers=_tt_h(),
                        data=json.dumps({"post_info": post_info, "source_info": {"source": "FILE_UPLOAD", "video_size": n,
                                         "chunk_size": n, "total_chunk_count": 1}}).encode())
        except RuntimeError as e:
            for k, v in TT_ERR.items():
                if k in str(e):
                    raise RuntimeError(v)
            raise
        d = init.get("data", {})
        if not d.get("upload_url"):
            raise RuntimeError(f"TikTok init: {init}")
        job["log"] = "Video wird zu TikTok hochgeladen …"
        http(d["upload_url"], data=blob, method="PUT", raw=True,
             headers={"Content-Type": "video/mp4", "Content-Range": f"bytes 0-{n - 1}/{n}", "Content-Length": str(n)})
        job["log"] = "TikTok verarbeitet das Video …"
        st = {}
        for _ in range(40):
            time.sleep(6)
            st = http("https://open.tiktokapis.com/v2/post/publish/status/fetch/", method="POST", headers=_tt_h(),
                      data=json.dumps({"publish_id": d["publish_id"]}).encode()).get("data", {})
            if st.get("status") in ("PUBLISH_COMPLETE", "FAILED"):
                break
        if st.get("status") == "FAILED":
            raise RuntimeError(f"TikTok: Veröffentlichung fehlgeschlagen ({st.get('fail_reason', '?')})")
        ids = st.get("publicaly_available_post_id") or st.get("publicly_available_post_id") or []
        # TikTok liefert mit user.info.basic keinen @Namen -> optional "handle" in der TikTok-Verbindung eintragen
        handle = (cfg("tiktok").get("handle") or "").lstrip("@")
        url = f"https://www.tiktok.com/@{handle}/video/{ids[0]}" if ids and handle else ""
        return {"plattform": "tiktok", "url": url, "id": d["publish_id"], "direkt": True,
                "sichtbarkeit": opts["privacy_level"], **({} if url else {"entwurf": False, "verarbeitung": True})}
    except Exception as e:
        raise RuntimeError(_scrub(str(e), c))


def tt_videos():
    """Letzte TikTok-Videos des verbundenen Kontos: [{id, share_url, view_count, title}]"""
    c = cfg("tiktok")
    try:
        r = http("https://open.tiktokapis.com/v2/video/list/?fields=id,title,share_url,view_count,create_time",
                 method="POST", headers=_tt_h(), data=json.dumps({"max_count": 20}).encode())
        return r.get("data", {}).get("videos", [])
    except Exception as e:
        raise RuntimeError(_scrub(str(e), c))
