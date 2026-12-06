# -*- coding: utf-8 -*-
"""Misst den Versatz Untertitel <-> Ton in einem FERTIGEN Clip (ohne Zuhören).
Für Wörter nach einer Sprechpause wird der echte Einsatz im Clip-Ton gemessen (wie zeit_pruefung.py) und mit der
Anzeigezeit 't' aus <clip>.untertitel.json verglichen. Positiv = Untertitel kommt ZU SPÄT, negativ = zu früh.
Aufruf: python tools/ut_versatz.py <clip.mp4> [...]"""
import json, pathlib, statistics as st, sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import zeit_pruefung as Z  # noqa: E402


def messen(clip):
    clip = pathlib.Path(clip)
    spur = json.loads(clip.with_suffix("").with_suffix(".untertitel.json").read_text(encoding="utf-8")) \
        if clip.with_suffix("").with_suffix(".untertitel.json").exists() else \
        json.loads(pathlib.Path(str(clip)[:-4] + ".untertitel.json").read_text(encoding="utf-8"))
    ws = [w for w in spur["woerter"] if w.get("an", True) and w.get("t") is not None]
    ws.sort(key=lambda w: w["t"])
    db = Z.rms_db(clip)
    d = []
    for i in range(1, len(ws)):
        vor, w = ws[i - 1], ws[i]
        ende_vor = vor["t"] + max(0.05, vor["e"] - vor["s"])
        if w["t"] - ende_vor < 0.25:
            continue
        t = Z.einsatz(db, max(ende_vor + 0.1, w["t"] - 0.8), w["t"] + 0.8, ende_vor + 0.02)
        if t is not None:
            d.append(w["t"] - t)
    return d


def bericht(clip):
    d = messen(clip)
    if not d:
        return dict(clip=pathlib.Path(clip).name, n=0)
    a = [abs(x) for x in d]
    return dict(clip=pathlib.Path(clip).name, n=len(d), median_ms=round(st.median(d) * 1000), abs_median_ms=round(st.median(a) * 1000),
                ueber_200ms=round(sum(x > .2 for x in a) / len(a) * 100))


if __name__ == "__main__":
    for c in sys.argv[1:]:
        print(bericht(c))
