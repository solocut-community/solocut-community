# -*- coding: utf-8 -*-
"""Objektive Prüfung der Wort-Startzeiten am Audio (ohne Zuhören): Für Wörter nach einer Sprechpause wird der echte
Einsatz als Energieanstieg gemessen (RMS 10 ms, Schwelle = Pausen-Grundrauschen + 8 dB). Verglichen werden mehrere
Zeitquellen (z. B. MMS-Ausrichtung 's', Parakeet 's2', Whisper 'sw').
Aufruf: python tools/zeit_pruefung.py <video> <woerter.json> [feld1,feld2,...]"""
import json, subprocess, sys, statistics as st, pathlib
import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import clipper as C  # noqa: E402

SR = 16000


def rms_db(video):
    raw = subprocess.run([C.FFMPEG, "-v", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                         capture_output=True).stdout
    x = np.frombuffer(raw, dtype=np.float32)
    n = len(x) // 160
    fr = x[:n * 160].reshape(n, 160)
    return 20 * np.log10(np.sqrt((fr ** 2).mean(axis=1)) + 1e-6)  # 1 Wert je 10 ms


def einsatz(db, a, b, pause_von):
    """Erster 10-ms-Frame in [a, b], dessen Pegel 8 dB über dem Median der Pause davor liegt (3 Frames stabil)."""
    p0, p1 = int(pause_von * 100), int(a * 100)
    if p1 - p0 < 8:
        return None
    boden = float(np.median(db[p0:p1]))
    i0, i1 = int(a * 100), min(len(db) - 3, int(b * 100))
    for i in range(i0, i1):
        if all(db[i + k] > boden + 8 for k in range(3)):
            return i / 100
    return None


def einsatz_laut(db, a, b, pause_von):
    """Wie einsatz(), aber am LAUTEN Einsatz (01.12., Referenz Bodycount): liegt vor der Hauptstimme eine leise Kopie
    (Echo, Stimmverzerrer, zweites Gerät; dort -37 dB vor -18 dB), zählt der Moment, ab dem die Stimme die Lautstärke
    erreicht, die der Zuschauer hört: Schwelle = max(Pause + 8 dB, Spitzenpegel im Fenster - 10 dB)."""
    p0, p1 = int(pause_von * 100), int(a * 100)
    if p1 - p0 < 8:
        return None
    boden = float(np.median(db[p0:p1]))
    i0, i1 = int(a * 100), min(len(db) - 3, int(b * 100))
    if i1 - i0 < 3:
        return None
    spitze = float(np.max(db[i0:i1 + 3]))
    schwelle = max(boden + 8, spitze - 10)
    for i in range(i0, i1):
        if all(db[i + k] > schwelle for k in range(3)):
            return i / 100
    return None


def main():
    video, wf = sys.argv[1], sys.argv[2]
    felder = (sys.argv[3] if len(sys.argv) > 3 else "s,s2").split(",")
    ws = [w for w in json.loads(pathlib.Path(wf).read_text(encoding="utf-8")) if all(w.get(f) is not None for f in felder)]
    db = rms_db(video)
    erg = {f: [] for f in felder}
    n = 0
    for i in range(1, len(ws)):
        vor = ws[i - 1]
        frueh = min(ws[i][f] for f in felder)
        spaet = max(ws[i][f] for f in felder)
        ende_vor = max(vor.get("e", vor["s"]), max(vor[f] for f in felder) + 0.15)
        if frueh - ende_vor < 0.25:  # nur Wörter nach einer echten Pause (sonst ist kein Einsatz messbar)
            continue
        t = einsatz(db, ende_vor + 0.1, spaet + 0.35, ende_vor + 0.02)
        if t is None:
            continue
        n += 1
        for f in felder:
            erg[f].append(ws[i][f] - t)
    print(f"{n} Wörter nach einer Pause mit messbarem Einsatz")
    for f, d in erg.items():
        if d:
            a = [abs(x) for x in d]
            print(f"  {f:4s}: Abweichung zum Audio-Einsatz Median {round(st.median(d) * 1000):+d} ms, |Median| {round(st.median(a) * 1000)} ms, "
                  f"<=100 ms: {round(sum(x <= .1 for x in a) / len(a) * 100)} %, <=200 ms: {round(sum(x <= .2 for x in a) / len(a) * 100)} %")


if __name__ == "__main__":
    main()
