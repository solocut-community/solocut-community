# -*- coding: utf-8 -*-
"""Zeit-Wächter (01.12.: "Untertitel versetzt zum Ton – verbessern und sicherstellen, dass es nicht mehr vorkommt").
Ursache (gemessen 01.12., Referenzclip): sprache.erkenne richtet die Wörter mit MMS aus,
BEVOR der Abgleich/Kontext-Korrektur den Text festlegt. Steht im Text noch ein nicht gesagtes oder fehlt ein Wort,
verschiebt die CTC-Ausrichtung alles danach (dort +513 ms). Dieselbe Ausrichtung auf dem FERTIGEN Text: +6 ms.
Vor jedem Render:
  1. Versatz der aktuellen Zeiten am Audio messen (Einsätze nach Sprechpausen, wie zeit_pruefung.py)
  2. Kandidat: fertigen Text neu ausrichten (20-s-Stücke an Pausen), manuelle Wörter bleiben unberührt
  3. die gemessen bessere Variante nehmen
  4. bleibt ein gleichmäßiger Restversatz >= 60 ms, alle Wörter um diesen Wert schieben
Ergebnis steht im Log und als meta['zeit_waechter']."""
import statistics as st

import ausrichtung as A
import zeit_pruefung as Z

MANUELL = ("manuell", "manuell_text", "manuell_neu", "manuell_zeit")
# v2 (01.12. abends, Referenzclip „Bodycount"):
#  - Maßstab ist der LAUTE Einsatz (zeit_pruefung.einsatz_laut). Die alte Messung (Pause + 8 dB) traf bei leiser Vor-Kopie
#    (Echo/Stimmverzerrer) die falsche Stelle und hat genau diesen Clip in die falsche Richtung „repariert".
#  - Die MMS-Ausrichtung hängt vom Fensterbeginn ab (dieselben Wörter: -111 / +294 / +593 ms) -> mehrere Kandidaten
#    (verschiedene Fenster), der am Ton gemessen beste gewinnt.
#  - Ziel ist nicht 0, sondern der Vorlauf eines menschlichen Cutters: er setzt Untertitel ~0,1 s VOR den Stimmeinsatz (Bodycount: -94/-140 ms).
VORLAUF = 0.10


def _manuell(w):
    return w.get("quelle") == "manuell" or any(w.get(k) for k in MANUELL)


def versatz(db, ws, ziel=0.0):
    """Median-Abweichung vom Ziel (s; + = Untertitel zu spät), Anzahl messbarer Wörter, |Median|.
    ziel = gewünschte Lage relativ zum lauten Einsatz (z. B. -VORLAUF)."""
    ws = sorted(ws, key=lambda w: w["s"])
    d, pos = [], []
    for i in range(1, len(ws)):
        v, w = ws[i - 1], ws[i]
        ende_vor = v["s"] + max(0.08, v["e"] - v["s"])
        if w["s"] - ende_vor < 0.25:
            continue
        nach = ws[i + 1]["s"] if i + 1 < len(ws) else w["s"] + 1.2  # bis 1,2 s nach dem Wort suchen (Bodycount: -0,82 s)
        t = Z.einsatz_laut(db, max(ende_vor + 0.1, w["s"] - 0.8), min(w["s"] + 1.2, max(w["s"] + 0.8, nach)), ende_vor + 0.02)
        if t is not None:
            d.append(w["s"] - t - ziel)
            pos.append(w["s"])
    if not d:
        return None, 0, None
    versatz.letzte = d
    versatz.pos = pos
    return st.median(d), len(d), st.median(abs(x) for x in d)


def _einheitlich(d, m):
    """Anteil der Messpunkte, die in dieselbe Richtung wie der Median abweichen (gleichmäßiger Versatz?)."""
    return sum(1 for x in d if x * m > 0) / len(d) if d else 0.0


def _kandidaten(video, words, segs):
    """Neu-Ausrichtungen des fertigen Textes mit unterschiedlichen Fenstern (MMS ist fensterabhängig)."""
    out = []
    try:
        out.append(("neu ausgerichtet", A.richte_segmente_aus(video, [dict(w) for w in words], segs)[0]))
    except Exception:  # noqa
        pass
    # Mehrere Fenster / Noise-Gate wurden 01.12. getestet: nach dem Fix des Ton-Sprungs (clipper.ton) liefert MMS in jedem
    # Fenster dieselben Zeiten -> ein Kandidat genügt
    return out


def pruefe(video, words, segs, log=print):
    """words: alle Wörter (Quellzeit). segs: [{von, bis}] des Clips. Gibt (words, info) zurück."""
    im = lambda w: any(x["von"] - 0.3 <= w["s"] < x["bis"] + 0.3 for x in segs)  # noqa: E731
    idx = [i for i, w in enumerate(words) if im(w)]
    if len(idx) < 3:
        return words, dict(status="zu wenige Wörter")
    db = Z.rms_db(video)
    ziel = -VORLAUF
    versatz.letzte = []
    m0, n0, a0 = versatz(db, [words[i] for i in idx], ziel)
    wahl, m, n, a, dl = "bisher", m0, n0, a0, list(versatz.letzte) if m0 is not None else []
    pl = list(getattr(versatz, "pos", [])) if m0 is not None else []
    m1 = a1 = None
    for name, neu in _kandidaten(video, words, segs):
        for i in idx:
            if _manuell(words[i]):
                neu[i] = dict(words[i])
        mk, nk, ak = versatz(db, [neu[i] for i in idx], ziel)
        if m1 is None:
            m1, a1 = mk, ak
        if ak is not None and nk >= 3 and (a is None or ak < a - 0.02):
            words, wahl, m, n, a, dl = neu, name, mk, nk, ak, list(versatz.letzte)
            pl = list(versatz.pos)
    # gleichmäßiger Restversatz -> verschieben. v2: nicht neu messen (die Messfenster wandern mit den Wörtern und machten
    # das Ergebnis zufällig, Bodycount: +104 ms blieb stehen), sondern verschieben, wenn die Abweichung EINHEITLICH ist
    schub = 0.0
    if m is not None and n >= 8 and abs(m) >= 0.12 and _einheitlich(dl, m) >= 0.75:
        schub = -m
        words = [dict(w) for w in words]
        for i in idx:
            if not _manuell(words[i]):
                words[i]["s"] = round(words[i]["s"] + schub, 3)
                words[i]["e"] = round(words[i]["e"] + schub, 3)
        dl = [x + schub for x in dl]
        a, m = st.median(abs(x) for x in dl), st.median(dl)
    # v2c: Restversatz JE ABSCHNITT (Bodycount: nur ein Teil lag wegen einer leisen Vor-Kopie daneben). Abschnitte =
    # Sprechblöcke, getrennt an Pausen >= 1,5 s (die Schnittstücke stehen vor dem Render noch nicht fest)
    bl, ws_s = [], sorted(words[i]["s"] for i in idx)
    for t in ws_s:
        if bl and t - bl[-1]["bis"] < 1.5:
            bl[-1]["bis"] = t
        else:
            bl.append(dict(von=t, bis=t))
    stueck_schub = {}
    for k, sg in enumerate(bl):
        dk = [x for x, p in zip(dl, pl) if sg["von"] - 0.3 <= p < sg["bis"] + 0.3]
        if len(dk) < 4:
            continue
        mk = st.median(dk)
        if abs(mk) >= 0.15 and _einheitlich(dk, mk) >= 0.8:
            words = [dict(w) for w in words]
            for i in idx:
                if sg["von"] - 0.3 <= words[i]["s"] < sg["bis"] + 0.3 and not _manuell(words[i]):
                    words[i]["s"] = round(words[i]["s"] - mk, 3)
                    words[i]["e"] = round(words[i]["e"] - mk, 3)
            stueck_schub[k] = round(-mk * 1000)
            dl = [x - mk if sg["von"] - 0.3 <= p < sg["bis"] + 0.3 else x for x, p in zip(dl, pl)]
    if stueck_schub:
        a, m = st.median(abs(x) for x in dl), st.median(dl)
        log(f"Zeit-Wächter: Schub je Stück (ms): {stueck_schub}")
    f = lambda x: None if x is None else round(x * 1000)  # noqa: E731
    info = dict(vorher_ms=f(m0), vorher_abs_ms=f(a0), neu_ms=f(m1), neu_abs_ms=f(a1), wahl=wahl, schub_ms=f(schub),
                nachher_ms=f(m), nachher_abs_ms=f(a), messpunkte=n)
    log(f"Zeit-Wächter: Versatz vorher {f(m0)} ms (|{f(a0)}|), neu ausgerichtet {f(m1)} ms (|{f(a1)}|) -> {wahl}"
        f"{f', Schub {f(schub)} ms' if schub else ''}; jetzt {f(m)} ms (|{f(a)}|, {n} Messpunkte)")
    if a is not None and a > 0.15:
        log("Zeit-Wächter: WARNUNG – Untertitel weiterhin ungenau (> 150 ms), im Editor prüfen")
    return words, info
