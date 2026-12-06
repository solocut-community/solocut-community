# -*- coding: utf-8 -*-
"""Lernschleife: Was funktioniert bei UNS wirklich?

Verknüpft jeden geposteten Clip (data.json: uploads + Aufrufe) mit seinen Schnitt-Daten (Clip-.json:
Ablauf, Look, Länge, Hook, Score, Signal, Posting-Uhrzeit) und rechnet aus, welche Eigenschaften
überdurchschnittlich viele Aufrufe bringen. Ergebnis: dashboard/lernen.json (für die Oberfläche)
und prompt_text() (fließt in jede neue KI-Planung ein -> die Fabrik wird mit jedem Post besser).

  python lernen.py        # neu berechnen und Zusammenfassung ausgeben
"""
import datetime, json, pathlib, statistics, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
DASH = ROOT / "dashboard"
OUT = DASH / "lernen.json"
LOOK_NAMEN = ["Klassik Gelb", "Punchy Grün", "Hype Rot", "Clean Blau", "Warm Pink"]
FLOW_NAMEN = {"cold_open": "Pointe zuerst", "story": "Story", "reaction": "Reaktion zuerst", "short": "Kurz", "question": "Frage"}


def _rj(p, d=None):
    try:
        return json.loads(pathlib.Path(p).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return d


def laenge_bucket(s):
    if not s:
        return "?"
    return "unter 15 s" if s < 15 else "15–25 s" if s < 25 else "25–35 s" if s < 35 else "über 35 s"


def hook_typ(h):
    h = (h or "").strip()
    if not h:
        return "ohne Hook"
    if h.endswith("?"):
        return "Frage"
    if any(ch.isdigit() for ch in h):
        return "mit Zahl"
    if len(h.split()) <= 4:
        return "kurz (≤4 Wörter)"
    return "Aussage"


def datensaetze():
    d = _rj(DASH / "data.json", {}) or {}
    rows = []
    for rel, m in (d.get("clips") or {}).items():
        meta = _rj((ROOT / rel).with_suffix(".json"), {}) or {}
        for u in m.get("uploads", []):
            if u.get("aufrufe") is None:
                continue
            ts = u.get("ts")
            stunde = datetime.datetime.fromtimestamp(ts).hour if ts else None
            alter_h = (datetime.datetime.now().timestamp() - ts) / 3600 if ts else None
            flow = str(meta.get("flow") or "").replace("_neu", "")
            rows.append(dict(
                clip=rel, plattform=u.get("plattform", "?"), aufrufe=int(u.get("aufrufe") or 0), alter_h=alter_h,
                hook=meta.get("hook") or m.get("hook", ""), score=meta.get("score"),
                Ablauf=FLOW_NAMEN.get(flow, flow or "klassischer Clip"),
                Look=LOOK_NAMEN[meta["look"]] if isinstance(meta.get("look"), int) and meta["look"] < len(LOOK_NAMEN) else "Standard",
                Länge=laenge_bucket(meta.get("laenge")), Hook=hook_typ(meta.get("hook")),
                Uhrzeit=(f"{(stunde // 3) * 3:02d}–{(stunde // 3) * 3 + 3:02d} Uhr" if stunde is not None else "?"),
                Quelle=("Zuschauer-Clip" if str(meta.get("vod", "")).startswith("cc-") else "Stream/VOD" if meta.get("vod") else "Einzelclip"),
                Plattform=u.get("plattform", "?"), Recycling=("ja" if meta.get("recycling") else "nein")))
    return rows


DIMS = ["Ablauf", "Hook", "Länge", "Look", "Uhrzeit", "Plattform", "Quelle", "Recycling"]


def berechne():
    rows = datensaetze()
    # nur Posts, die mind. 24 h alt sind, fair vergleichen (jüngere sind noch nicht ausgespielt)
    reif = [r for r in rows if r["alter_h"] is None or r["alter_h"] >= 24] or rows
    gesamt_med = statistics.median([r["aufrufe"] for r in reif]) if reif else 0
    dims = {}
    for dim in DIMS:
        g = {}
        for r in reif:
            g.setdefault(r[dim], []).append(r["aufrufe"])
        dims[dim] = sorted([dict(wert=k, n=len(v), median=int(statistics.median(v)), schnitt=int(sum(v) / len(v)),
                                 faktor=round((statistics.median(v) + 1) / (gesamt_med + 1), 2)) for k, v in g.items()],
                           key=lambda x: -x["median"])
    # Score-Treffsicherheit: hat die KI-Bewertung die Aufrufe vorhergesagt?
    paare = [(r["score"], r["aufrufe"]) for r in reif if r.get("score")]
    treffer = None
    if len(paare) >= 6:
        hoch = [a for s, a in paare if s >= 8]
        tief = [a for s, a in paare if s < 8]
        if hoch and tief:
            treffer = dict(hoch=int(statistics.median(hoch)), tief=int(statistics.median(tief)))
    top = sorted(rows, key=lambda r: -r["aufrufe"])[:8]
    # Aufrufe pro Tag (aus der Verlaufs-Historie)
    d = _rj(DASH / "data.json", {}) or {}
    tage = {}
    for m in (d.get("clips") or {}).values():
        prev = 0
        for v in m.get("views", []):
            tage[v["datum"]] = tage.get(v["datum"], 0) + max(0, int(v["aufrufe"]) - prev)
            prev = int(v["aufrufe"])
    verlauf = [dict(tag=k, aufrufe=v) for k, v in sorted(tage.items())][-30:]
    erg = dict(zeit=datetime.datetime.now().isoformat(timespec="minutes"), posts=len(rows), reif=len(reif),
               median=int(gesamt_med), dims=dims, treffer=treffer, verlauf=verlauf,
               top=[dict(clip=r["clip"], hook=r["hook"], plattform=r["plattform"], aufrufe=r["aufrufe"], Ablauf=r["Ablauf"]) for r in top],
               erkenntnisse=erkenntnisse(dims, len(reif)))
    OUT.write_text(json.dumps(erg, ensure_ascii=False, indent=1), encoding="utf-8")
    return erg


def erkenntnisse(dims, n):
    """Kurze, laienverständliche Sätze. Nur Aussagen mit genug Daten (je Gruppe mind. 3 Posts)."""
    out = []
    if n < 6:
        return [f"Erst {n} ausgewertete Posts – ab ca. 6–10 Posts (älter als 24 h) zeigen sich erste Muster. Bis dahin testet die Fabrik bewusst alle Varianten gleichmäßig."]
    for dim in DIMS:
        g = [x for x in dims[dim] if x["n"] >= 3]
        if len(g) < 2:
            continue
        best, worst = g[0], g[-1]
        if best["faktor"] >= 1.3:
            out.append(f"{dim}: „{best['wert']}“ bringt {best['faktor']:.1f}× so viele Aufrufe wie üblich (Median {best['median']:,}, {best['n']} Posts)"
                       + (f" – „{worst['wert']}“ läuft am schwächsten." if worst["faktor"] < 0.8 else ".").replace(",", "."))
    return out or ["Noch kein klarer Gewinner – alle Varianten liegen nah beieinander. Weiter testen."]


def prompt_text():
    e = _rj(OUT) or berechne()
    if not e or e.get("reif", 0) < 6:
        return "(not enough data yet - keep testing all flows evenly)"
    zeilen = [f"{e['reif']} posts analysed, median {e['median']} views."]
    for dim in ("Ablauf", "Hook", "Länge"):
        g = [x for x in e["dims"].get(dim, []) if x["n"] >= 3]
        if len(g) >= 2:
            zeilen.append(f"{dim}: best = {g[0]['wert']} ({g[0]['faktor']}x), worst = {g[-1]['wert']} ({g[-1]['faktor']}x)")
    if e.get("top"):
        zeilen.append("Top hooks: " + " | ".join(f"\"{t['hook']}\" ({t['aufrufe']})" for t in e["top"][:4] if t.get("hook")))
    return "\n".join(zeilen)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    e = berechne()
    print(f"{e['posts']} Posts, {e['reif']} ausgewertet, Median {e['median']}")
    for s in e["erkenntnisse"]:
        print("-", s)
