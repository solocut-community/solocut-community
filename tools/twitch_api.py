# -*- coding: utf-8 -*-
"""Offizielle Twitch Helix API (App-Zugang, nur lesend): genaue VOD-Stelle (vod_offset) zu Zuschauer-Clips.
Zugangsdaten in dashboard/.verbindungen/twitch.json (werden nie ausgegeben)."""
import json, pathlib, sys, time, urllib.parse, urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
CFG = ROOT / "dashboard" / ".verbindungen" / "twitch.json"
_TOK = {}


def _cfg():
    return json.loads(CFG.read_text(encoding="utf-8-sig"))


def token():
    if _TOK.get("t") and _TOK["bis"] > time.time() + 60:
        return _TOK["t"]
    c = _cfg()
    data = urllib.parse.urlencode(dict(client_id=c["client_id"], client_secret=c["client_secret"],
                                       grant_type="client_credentials")).encode()
    with urllib.request.urlopen(urllib.request.Request("https://id.twitch.tv/oauth2/token", data=data), timeout=30) as r:
        j = json.loads(r.read())
    _TOK.update(t=j["access_token"], bis=time.time() + j.get("expires_in", 3600))
    return _TOK["t"]


def helix(pfad, **q):
    url = "https://api.twitch.tv/helix/" + pfad + "?" + urllib.parse.urlencode(q, doseq=True)
    req = urllib.request.Request(url, headers={"Client-Id": _cfg()["client_id"], "Authorization": "Bearer " + token()})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def user_id(login):
    d = helix("users", login=login).get("data") or []
    return d[0]["id"] if d else None


def clips(login, n=500, started_at=None):
    bid, out, cur = user_id(login), [], None
    while bid and len(out) < n:
        q = dict(broadcaster_id=bid, first=100)
        if cur:
            q["after"] = cur
        if started_at:
            q["started_at"] = started_at
        j = helix("clips", **q)
        out += j.get("data") or []
        cur = (j.get("pagination") or {}).get("cursor")
        if not cur:
            break
    return out


if __name__ == "__main__":
    login = sys.argv[1] if len(sys.argv) > 1 else sys.exit("Aufruf: python tools/twitch_api.py <twitch-login>")
    cs = clips(login, 300)
    mit = [c for c in cs if c.get("video_id") and c.get("vod_offset") is not None]
    print(f"Verbindung ok: {len(cs)} Clips von {login}, {len(mit)} mit genauer VOD-Stelle")
    f = ROOT / "fabrik" / f"{login}_helix_clips.json"
    f.write_text(json.dumps(cs, ensure_ascii=False, indent=1), encoding="utf-8")
    for c in sorted(mit, key=lambda c: -c["view_count"])[:12]:
        print(f"{c['view_count']:>7}  v{c['video_id']}  @{c['vod_offset']:>6}s  {c['duration']:>4}s  {c['title'][:50]}")
