# -*- coding: utf-8 -*-
"""SoloCut – virtueller Kameramann, Titelbild-Wahl und Qualitätsprüfung (nur OpenCV + ffmpeg, offline, 0 €).

kamerafahrt()  verfolgt das Hauptgesicht über ein Stück (alle ~0,35 s) und erzeugt eine ruhige Schwenk-Kurve:
               Totzone (kleine Bewegungen lösen keinen Schwenk aus), Glättung und Höchstgeschwindigkeit wie bei einem
               echten Kameramann. Ergebnis ist ein ffmpeg-Ausdruck für crop=x.
waehle_cover() bewertet ~24 Bilder des fertigen Clips (Schärfe, Gesichtsgröße, Lächeln/offene Augen, Helligkeit,
               Abstand zu Schnitten) und speichert das beste als Vorschaubild + cover_ms (Instagram thumb_offset).
qualitaet()    findet schwarze Bilder, eingefrorene Bilder, lange Stille und Clips ohne sichtbares Gesicht.
"""
import math, pathlib, re, statistics, subprocess

import clipper as C

_K = {}


def _casc(name):
    import cv2
    if name not in _K:
        _K[name] = cv2.CascadeClassifier(cv2.data.haarcascades + name)
    return _K[name]


YUNET = pathlib.Path(__file__).resolve().parent / "modelle" / "face_detection_yunet_2023mar.onnx"
_YN = {}


def yunet(bgr, min_rel=0.02, schwelle=0.6):
    """OpenCV-YuNet (neuronales Netz): erkennt auch kleine Facecam-Gesichter, mit Cap, im Halbprofil.
    Gibt [(x, y, w, h, score)] zurück oder None, wenn das Modell fehlt."""
    import cv2
    if not YUNET.exists():
        return None
    h0, w0 = bgr.shape[:2]
    d = _YN.get((w0, h0))
    if d is None:
        d = _YN[(w0, h0)] = cv2.FaceDetectorYN.create(str(YUNET), "", (w0, h0), schwelle, 0.3, 5000)
    _, fs = d.detect(bgr)
    if fs is None:
        return []
    return [(int(f[0]), int(f[1]), int(f[2]), int(f[3]), float(f[-1])) for f in fs if f[2] >= w0 * min_rel]


def gesichter_im_bild(gray, min_rel=0.03, farbe=None):
    """Alle Gesichter als (x, y, w, h). Mit Farbbild: YuNet (genau); sonst/ohne Modell: Haar (frontal + Profil)."""
    import cv2
    h0, w0 = gray.shape[:2]
    if farbe is not None:
        yn = yunet(farbe, min_rel)
        if yn is not None:
            return [f[:4] for f in yn if f[1] + f[3] < h0 * 0.97]
    ms = max(16, int(w0 * min_rel))
    fs = list(_casc("haarcascade_frontalface_default.xml").detectMultiScale(gray, 1.08, 5, minSize=(ms, ms)))
    if not fs:
        fs = list(_casc("haarcascade_frontalface_alt2.xml").detectMultiScale(gray, 1.08, 4, minSize=(ms, ms)))
    if not fs:
        p = _casc("haarcascade_profileface.xml")
        fs = list(p.detectMultiScale(gray, 1.08, 5, minSize=(ms, ms)))
        fl = cv2.flip(gray, 1)
        fs += [(w0 - x - w, y, w, h) for (x, y, w, h) in p.detectMultiScale(fl, 1.08, 5, minSize=(ms, ms))]
    fs = [tuple(int(v) for v in f) for f in fs if f[1] + f[3] < h0 * 0.93]
    if farbe is not None:  # Bildschirme, Poster, Deko aussortieren: ein Gesicht hat Hautfarbe
        fs = [f for f in fs if hautanteil(farbe, f) >= 0.18]
    return fs


def hautanteil(bgr, f):
    """Anteil hautfarbener Pixel (YCrCb-Bereich, für alle Hauttöne) in der inneren Gesichtsbox."""
    import cv2
    x, y, w, h = f
    roi = bgr[y + h // 5:y + h * 4 // 5, x + w // 5:x + w * 4 // 5]
    if roi.size == 0:
        return 0.0
    ycc = cv2.cvtColor(roi, cv2.COLOR_BGR2YCrCb)
    m = cv2.inRange(ycc, (30, 133, 77), (255, 180, 135))
    return float((m > 0).mean())


def person_ohne_gesicht(cap, g, t_abs, prev=None):
    """Horizontale Position (0-1) der Person, wenn kein Gesicht erkennbar ist:
    1. Oberkörper-Erkennung, 2. Bewegung (Differenz zu einem Bild 0,2 s später) - der Streamer bewegt sich, der Raum nicht."""
    import cv2
    import numpy as np
    h, w = g.shape[:2]
    ub = _casc("haarcascade_upperbody.xml").detectMultiScale(g, 1.05, 3, minSize=(int(w * 0.18), int(w * 0.18)))
    ub = [b for b in ub if b[1] + b[3] < h * 0.97]
    if len(ub):
        b = max(ub, key=lambda b: b[2] * b[3] * (1.0 if prev is None else max(0.3, 1 - abs((b[0] + b[2] / 2) / w - prev) * 2)))
        return (b[0] + b[2] / 2) / w
    cap.set(cv2.CAP_PROP_POS_MSEC, (t_abs + 0.2) * 1000)
    ok, fr2 = cap.read()
    if not ok:
        return None
    g2 = cv2.cvtColor(cv2.resize(fr2, (w, h)), cv2.COLOR_BGR2GRAY)
    d = cv2.absdiff(cv2.GaussianBlur(g, (9, 9), 0), cv2.GaussianBlur(g2, (9, 9), 0))
    d[int(h * 0.9):, :] = 0  # Overlays unten ignorieren
    m = (d > 18).astype(np.float32)
    col = m.sum(axis=0)
    if col.sum() < h * w * 0.004:  # kaum Bewegung -> unsicher
        return None
    col = np.convolve(col, np.ones(41) / 41, mode="same")
    if prev is not None:  # Bewegung nahe der Person zählt mehr als z. B. ein scrollender Chat am Rand
        xs = np.arange(w) / w
        col = col * np.exp(-((xs - prev) ** 2) / (2 * 0.12 ** 2))
    return float(np.argmax(col)) / w


def kamerafahrt(video, a, b, cw, SW, x_static, lo=0, schritt=0.35):
    """Keyframes [(t, x)] (t relativ zum Stückanfang, x = linke Kante des Ausschnitts in Quell-Pixeln) oder None,
    wenn ein fester Ausschnitt genügt. cw = Ausschnittbreite, x_static = bisheriger fester Wert."""
    import cv2
    L = b - a
    if L < 1.2 or cw >= SW - 4:
        return None
    n = max(3, min(18, int(L / schritt) + 1))
    cap = cv2.VideoCapture(str(video))
    pts = []
    # Startpunkt = Hauptgesicht des ganzen Segments (Median über viele Bilder) -> Fehlerkennungen können nicht "entführen"
    prev = (x_static + cw / 2) / SW
    groesse = []  # Größen der bestätigten Gesichter
    for k in range(n):
        t = min(L - 0.05, k * L / (n - 1))
        cap.set(cv2.CAP_PROP_POS_MSEC, (a + t) * 1000)
        ok, fr = cap.read()
        if not ok:
            continue
        h0, w0 = fr.shape[:2]
        sc = 640 / w0
        klein = cv2.resize(fr, (640, int(h0 * sc)))
        g = cv2.cvtColor(klein, cv2.COLOR_BGR2GRAY)
        # Plausibilität wie ein Mensch: Gesichter springen nicht in 0,35 s quer durchs Bild und ändern nicht ihre Größe
        ref = statistics.median(groesse) if groesse else None
        fs = [f for f in gesichter_im_bild(g, farbe=klein)
              if abs((f[0] + f[2] / 2) / 640 - prev) < 0.2 and (ref is None or 0.55 < (f[2] / 640) / ref < 1.8)]
        if not fs:  # Gesicht verloren (zur Seite gelehnt, weggedreht) -> Person über Oberkörper/Bewegung nahe der letzten Position
            cx = person_ohne_gesicht(cap, g, a + t, prev)
            if cx is not None and abs(cx - prev) > 0.15:
                cx = None  # z. B. scrollender Chat oder Bildschirm im Hintergrund -> ignorieren, Kamera bleibt stehen
            if cx is not None:
                prev = cx
            pts.append((t, None if cx is None else cx * SW)); continue
        f = max(fs, key=lambda f: f[2] * f[3] * max(0.25, 1 - abs((f[0] + f[2] / 2) / 640 - prev) * 2.2))
        cx = (f[0] + f[2] / 2) / 640
        prev = cx
        groesse.append(f[2] / 640)
        pts.append((t, cx * SW))
    cap.release()
    gut = [p for p in pts if p[1] is not None]
    if len(gut) < max(2, len(pts) * 0.4):
        return None
    # Lücken füllen (letzter bekannter Wert)
    last = gut[0][1]
    voll = []
    for t, x in pts:
        last = x if x is not None else last
        voll.append((t, last))
    # Kameramann: Totzone 7 % der Bildbreite, Glättung, max. 0,35 Bildbreiten pro Sekunde
    dz, vmax = cw * 0.07, cw * 0.35
    ziel = voll[0][1]
    pos = [ziel]
    for i in range(1, len(voll)):
        dt = voll[i][0] - voll[i - 1][0]
        d = voll[i][1] - ziel
        if abs(d) > dz:
            ziel += math.copysign(abs(d) - dz, d) * 0.75
        step = max(-vmax * dt, min(vmax * dt, ziel - pos[-1]))
        pos.append(pos[-1] + step)
    xs = [min(max(p - cw / 2, lo), SW - cw) for p in pos]
    if max(xs) - min(xs) < SW * 0.012:
        return [(0.0, int(statistics.median(xs)))] if abs(statistics.median(xs) - x_static) > SW * 0.02 else None
    return [(round(voll[i][0], 3), int(xs[i])) for i in range(len(xs))]


def schwenk_folgen(video, a, b, cw, SW, x0, schritt=0.2):
    """Regie-Ausschnitt an den Schwenk der Handkamera koppeln: globale Bildverschiebung (Phasenkorrelation) messen und den
    Ausschnitt mitführen, damit der von der Regie gewählte Bildinhalt im Fenster bleibt. Keyframes [(t, x)] oder None."""
    import cv2
    import numpy as np
    L = b - a
    if L < 0.8 or cw >= SW - 4:
        return None
    cap = cv2.VideoCapture(str(video))
    prev, cum, keys = None, 0.0, []
    n = max(2, int(L / schritt) + 1)
    for k in range(n):
        t = min(L - 0.04, k * schritt)
        cap.set(cv2.CAP_PROP_POS_MSEC, (a + t) * 1000)
        ok, fr = cap.read()
        if not ok:
            continue
        g = cv2.cvtColor(cv2.resize(fr, (320, int(fr.shape[0] * 320 / fr.shape[1]))), cv2.COLOR_BGR2GRAY).astype(np.float32)
        if prev is not None:
            (dx, _), resp = cv2.phaseCorrelate(prev, g)
            if resp > 0.05 and abs(dx) < 80:  # unsichere Messung (Bewegungsunschärfe) ignorieren
                cum += dx * SW / 320
        prev = g
        keys.append((round(t, 2), cum))
    cap.release()
    if len(keys) < 2 or max(abs(c) for _, c in keys) < SW * 0.03:
        return None  # Kamera steht ruhig genug: fester Ausschnitt
    glatt = []
    for i in range(len(keys)):  # ruhig wie ein Mensch: gleitender Mittelwert
        w = [keys[j][1] for j in range(max(0, i - 2), min(len(keys), i + 3))]
        glatt.append((keys[i][0], int(min(max(x0 + sum(w) / len(w), 0), SW - cw))))
    return glatt


def x_ausdruck(keys):
    """Stückweise lineare Kurve als ffmpeg-Ausdruck (Kommas sind durch die Anführungszeichen geschützt)."""
    if len(keys) == 1:
        return str(keys[0][1])
    expr = str(keys[-1][1])
    for (t0, x0), (t1, x1) in reversed(list(zip(keys, keys[1:]))):
        if t1 - t0 <= 0:
            continue
        seg = f"{x0}+({x1 - x0})*(t-{t0})/{t1 - t0:.3f}"
        expr = f"if(lt(t,{t1}),{seg},{expr})"
    return f"'{expr}'"


def _schaerfe(gray):
    import cv2
    return cv2.Laplacian(gray, cv2.CV_64F).var()


def waehle_cover(video, total, schnitte=(), n=24):
    """Bestes Titelbild im ersten 70 % des Clips. Rückgabe dict(ms, gesicht_anteil, bild=numpy-Bild)."""
    import cv2
    cap = cv2.VideoCapture(str(video))
    kand = []
    for k in range(n):
        t = 0.4 + (max(total * 0.7, 1.5) - 0.4) * k / (n - 1)
        if t >= total - 0.2:
            break
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, fr = cap.read()
        if not ok:
            continue
        sm = cv2.resize(fr, (360, 640))
        g = cv2.cvtColor(sm, cv2.COLOR_BGR2GRAY)
        mitte = g[110:560, :]  # Headline oben und Fortschrittsbalken unten nicht bewerten
        sch = math.log1p(_schaerfe(mitte))
        hell = g.mean()
        fs = gesichter_im_bild(mitte, 0.08, farbe=sm[110:560, :])
        gs, laecheln, augen = 0.0, 0, 0
        if fs:
            x, y, w, h = max(fs, key=lambda f: f[2] * f[3])
            gs = w / 360
            roi = mitte[y:y + h, x:x + w]
            unten = roi[h // 2:, :]
            laecheln = len(_casc("haarcascade_smile.xml").detectMultiScale(unten, 1.6, 18, minSize=(max(8, w // 5), max(6, h // 10))))
            augen = len(_casc("haarcascade_eye.xml").detectMultiScale(roi[:h // 2, :], 1.1, 6, minSize=(max(6, w // 8),) * 2))
        nah_schnitt = any(0 <= t - s < 0.25 for s in schnitte)  # Weiß-Blitz / Bewegungsunschärfe direkt nach Schnitt
        score = (sch * 1.0 + (2.5 + gs * 6 if fs else 0) + min(laecheln, 1) * 1.2 + min(augen, 2) * 0.5
                 - abs(hell - 120) / 45 - (2.5 if nah_schnitt else 0) - (0.15 * t / max(total, 1)))
        kand.append((score, t, bool(fs), fr))
    cap.release()
    if not kand:
        return None
    best = max(kand, key=lambda k: k[0])
    return dict(ms=int(best[1] * 1000), gesicht_anteil=round(sum(1 for k in kand if k[2]) / len(kand), 2), bild=best[3])


def qualitaet(video, total, gesicht_anteil=None):
    """Technische Prüfung des fertigen Clips. Rückgabe dict(score 0-100, hinweise[])."""
    p = subprocess.run([C.FFMPEG, "-hide_banner", "-nostats", "-i", str(video), "-vf",
                        "blackdetect=d=0.3:pix_th=0.10,freezedetect=n=0.003:d=1.2", "-af", "silencedetect=n=-38dB:d=1.0",
                        "-f", "null", "-"], capture_output=True, text=True, encoding="utf-8", errors="replace")
    log = p.stderr
    schwarz = sum(float(x) for x in re.findall(r"black_duration:([\d.]+)", log))
    still = sum(float(x) for x in re.findall(r"silence_duration: ([\d.]+)", log))
    frier = sum(float(x) for x in re.findall(r"freeze_duration: ([\d.]+)", log))
    score, h = 100, []
    if schwarz > 0.2:
        score -= min(40, int(schwarz * 25)); h.append(f"{schwarz:.1f} s schwarzes Bild")
    if frier > 0:
        score -= min(35, int(frier * 15)); h.append(f"{frier:.1f} s Standbild")
    if still > 0:
        score -= min(30, int(still * 12)); h.append(f"{still:.1f} s Stille")
    if gesicht_anteil is not None and gesicht_anteil < 0.35:
        score -= 15; h.append("Gesicht selten im Bild")
    if total < 8:
        score -= 15; h.append("sehr kurz")
    elif total > 45:
        score -= 10; h.append("lang für Shorts")
    return dict(score=max(0, score), hinweise=h)
