# -*- coding: utf-8 -*-
"""Einen einzelnen Moment manuell rendern (ohne Gutachter-Freigabe), z. B. damit ein Mensch selbst urteilt.
Aufruf: python tools/einzel_render.py <fabrik-ordner> <titel> <hook> <von>-<bis> [<von>-<bis> ...]
Zeiten = Sekunden in quelle.mp4. Szenen-Agent, Regie, Ausrichtung, Render und Endprüfung laufen wie im Nachtlauf."""
import json, os, pathlib, sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import fabrik as F  # noqa: E402


def main():
    wd = F.WORK / sys.argv[1]
    titel, hook = sys.argv[2], sys.argv[3]
    zus = (wd / "zusammenfassung.txt").read_text(encoding="utf-8").strip() if (wd / "zusammenfassung.txt").exists() else titel
    segs = [dict(von=float(a), bis=float(b)) for a, b in (z.split("-") for z in sys.argv[4:])]
    c = dict(F.cfg(), min_punkte=80, endpruefung=True,  # Streamer/Sprache aus dashboard/streamer.json
             ueberarbeitungen=int(os.environ.get("UEBERARBEITUNGEN", "1")))
    s = F.state()
    for k in ("tage", "momente", "vods", "community"):
        s.setdefault(k, {})
    src = wd / "quelle.mp4"
    wf = wd / "woerter.json"
    if not wf.exists():
        n = len(F.C.loudness(str(src)))
        F.log(f"Transkribiere Ausschnitt ({n} s) …")
        wf.write_text(json.dumps(F.transkribiere_fenster(src, [(0, n)], "de"), ensure_ascii=False), encoding="utf-8")
    words = json.loads(wf.read_text(encoding="utf-8"))
    m = dict(titel=titel, zusammenfassung=zus, varianten=[dict(flow="story", hook=hook, headline=True, segmente=segs)])
    try:
        words = F.feinschrift(src, m, words, c, wd)
    except Exception as e:  # noqa
        F.log(f"Feinschrift übersprungen: {str(e)[:160]}")
    a, b = min(x["von"] for x in segs) - 2, max(x["bis"] for x in segs) + 2
    n = F.render_moment(src, m, 0.0, [w for w in words if a - 30 <= w["s"] <= b + 30], {}, s, c, wd.name, f"{wd.name}#0", 1)
    F.log(f"EINZEL FERTIG ({n} freigegeben)")


if __name__ == "__main__":
    main()
