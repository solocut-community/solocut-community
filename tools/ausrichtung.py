# -*- coding: utf-8 -*-
"""Forced Alignment: die (korrigierten) Wörter exakt auf das gesprochene Audio legen.
Whisper liefert Wortzeiten nur geschätzt (Attention), die oft 0,2-0,8 s danebenliegen. Hier richtet ein akustisches
CTC-Modell (torchaudio MMS_FA, wav2vec2, mehrsprachig inkl. Deutsch, lokal, kostenlos) den bekannten Text am Audio aus.
Schutz: Wörter, die sich nicht sicher ausrichten lassen (Text unlesbar, Sprung > 1,2 s), behalten ihre alte Zeit."""
import re, subprocess, unicodedata
import numpy as np

import clipper as C

_M = {}
SCHWELLE = 0.08  # kalibriert 28.11. (Roboter-Eis, Straßenlärm): < 0,08 = Wort akustisch praktisch nicht belegt -> weglassen


def _modell():
    if not _M:
        import torch
        from torchaudio.pipelines import MMS_FA as B
        torch.set_num_threads(C.THREADS)
        _M.update(model=B.get_model(with_star=False).eval(), tok=B.get_tokenizer(), al=B.get_aligner(), sr=B.sample_rate)
    return _M


def _zahl_wort(w):
    """'9' -> 'neun', '10,' -> 'zehn', '2026' -> 'zweitausendsechsundzwanzig' (nur für die Ausrichtung, Anzeige bleibt Ziffer).
    Vorher (bis 28.11.) wurden Zahlen NIE ausgerichtet und deshalb im Untertitel immer weggelassen."""
    def f(m):
        try:
            from num2words import num2words
            return num2words(int(m.group(0)), lang="de")
        except Exception:  # noqa
            return m.group(0)
    return re.sub(r"\d+", f, w)


def _norm(w):
    """MMS_FA kennt nur a-z und ' : Zahlen ausschreiben, Umlaute/ß umschreiben, Satzzeichen weg."""
    w = _zahl_wort(w).lower().replace("ß", "ss")
    w = unicodedata.normalize("NFKD", w)
    return re.sub(r"[^a-z']", "", "".join(c for c in w if not unicodedata.combining(c)))


GATE_DB = None  # z. B. 15: alles, was > 15 dB unter der lokalen Spitze liegt, wird vor der Ausrichtung stummgeschaltet


def _gate(x, sr, db_unter):
    """Noise-Gate (01.12., Bodycount): leise Vor-Kopien/Echos/Hintergrundstimmen ausblenden, damit MMS sich an der Stimme
    ausrichtet, die der Zuschauer hört. Lokale Spitze = Maximum im 2-s-Fenster, weiche 30-ms-Übergänge."""
    hop = sr // 100
    n = len(x) // hop
    if n < 10:
        return x
    db = 20 * np.log10(np.sqrt((x[:n * hop].reshape(n, hop) ** 2).mean(1)) + 1e-6)
    from numpy.lib.stride_tricks import sliding_window_view
    pad = np.pad(db, (100, 100), mode="edge")
    spitze = sliding_window_view(pad, 201).max(axis=1)[:n]
    g = (db >= spitze - db_unter).astype(np.float32)
    g = np.convolve(g, np.ones(3) / 3, mode="same")
    g = np.maximum(g, 0.02)
    gain = np.repeat(g, hop)
    out = x.copy()
    out[:len(gain)] *= gain
    return out


def _audio(video, a, b, sr):
    x = C.ton(video, a, b, sr)  # 01.12.: exakt (ffmpeg -ss sprang bis 1,5 s daneben, siehe clipper.ton)
    return _gate(x, sr, GATE_DB) if GATE_DB else x


# Star-Token (01.12., Referenz Bodycount): Steht im Audiofenster Sprache, die NICHT im Text ist (anderer Sprecher,
# herausgeschnittener Teil, Echo, nicht erkanntes Wort), muss reines CTC sie trotzdem auf die Textwörter verteilen ->
# ganze Passagen rutschen um 0,4-0,7 s (gemessen: dieselben Wörter je nach Fensterbeginn -111 / +294 / +593 ms).
# Ein '*'-Token zwischen den Wörtern und an den Rändern fängt solche Sprache auf. STAR_LOGP = Log-Wahrscheinlichkeit
# des Stars je Frame (Strafe; torchaudio-Standard 0 würde alles schlucken), kalibriert am Prüfstand.
STAR_LOGP = None  # getestet 01.12.: ohne messbaren Effekt (die Ursache war der ungenaue Ton-Sprung, s. clipper.ton)
# Vorlauf (01.12., Referenz Bodycount, mit exaktem Ton gemessen): der Referenz-Cutter setzt jedes Wort konstant ~115 ms VOR den
# MMS-Start (alle Fenster: -108 bis -138 ms). Untertitel erscheinen damit minimal vor dem Wort – wie bei Profi-Untertiteln.
VORLAUF = 0.11
STAR_MODUS = "alle"  # "alle" = zwischen allen Wörtern + Ränder, "kanten" = nur Anfang/Ende


def _mit_star(em, m, toks):
    import torch
    star = torch.full(em.shape[:-1] + (1,), float(STAR_LOGP), dtype=em.dtype)
    em2 = torch.cat([em, star], dim=-1)
    folge, wo = [], []
    for k, t in enumerate(toks):
        if STAR_MODUS == "alle" or k == 0:
            folge.append("*")
        wo.append(len(folge)); folge.append(t)
    folge.append("*")
    spans = m["al"](em2[0], m["tok"](folge))
    return [spans[i] for i in wo]


def richte_aus(video, words, a, b):
    """Wörter mit a <= s < b neu ausrichten (Zeiten in Sekunden von `video`). Gibt (neue Wortliste, Statistik) zurück."""
    import torch
    m = _modell()
    idx = [i for i, w in enumerate(words) if a <= w["s"] < b]
    ok_idx = [i for i in idx if _norm(words[i]["w"])]
    if len(ok_idx) < 1:  # vorher < 2: einzelne Wörter (z. B. Lesart "zehn") bekamen nie einen Score und verloren jeden Abgleich
        return words, dict(n=len(idx), ausgerichtet=0)
    a0, b0 = max(0.0, a - 0.4), b + 0.4
    wav = _audio(video, a0, b0, m["sr"])
    if len(wav) < m["sr"] * 0.5:
        return words, dict(n=len(idx), ausgerichtet=0)
    with torch.inference_mode():
        em, _ = m["model"](torch.from_numpy(wav).unsqueeze(0))
        if STAR_LOGP is None:
            spans = m["al"](em[0], m["tok"]([_norm(words[i]["w"]) for i in ok_idx]))
        else:
            spans = _mit_star(em, m, [_norm(words[i]["w"]) for i in ok_idx])
    ratio = len(wav) / em.size(1) / m["sr"]
    out, shifts, n = [dict(w) for w in words], [], 0
    # Neu (28.11., Messung Clown-Clip): der CTC-Score ist bei kurzen Funktionswörtern ("du", "ich", "von") fast immer
    # < 0,08, obwohl sie klar gesprochen sind -> 26 % der Wörter fehlten im Untertitel. Der Score entscheidet deshalb
    # NICHT mehr allein über Anzeigen/Weglassen (das macht der Modell-Abgleich in sprache.py), sondern nur über die
    # Zeit: zeit_ok = Wort sitzt akustisch plausibel an dieser Stelle.
    for i in idx:
        out[i]["zeit_ok"] = False
    for i, sp in zip(ok_idx, spans):
        s, e = a0 + sp[0].start * ratio - VORLAUF, a0 + sp[-1].end * ratio
        L = sum(len(t) for t in [range(x.start, x.end + 1) for x in sp])
        score = sum(x.score * (x.end - x.start + 1) for x in sp) / max(L, 1)  # Akustik-Sicherheit 0-1
        out[i]["sicher"] = round(float(score), 3)
        if abs(s - words[i]["s"]) <= 1.2 and e > s:
            shifts.append(abs(s - words[i]["s"]))
            out[i]["s"], out[i]["e"] = round(s, 3), round(max(e, s + 0.08), 3)
            out[i]["zeit_ok"] = True
            n += 1
        if score < SCHWELLE and words[i].get("quelle") not in ("beide", "manuell", "mehrheit-whisper", "mehrheit-zweit") and (words[i].get("p") or 0) < 0.5:
            out[i]["unsicher"] = True  # akustisch kaum belegt UND von keinem zweiten Modell / hoher Wahrscheinlichkeit gestützt
    return out, dict(n=len(idx), ausgerichtet=n, mittel_ms=round(1000 * float(np.mean(shifts))) if shifts else 0,
                     max_ms=round(1000 * float(np.max(shifts))) if shifts else 0)


def richte_segmente_aus(video, words, segs):
    """Alle Segmente eines Clips ausrichten (lange Segmente in ~20-s-Stücke an Wortgrenzen)."""
    ges = dict(n=0, ausgerichtet=0, mittel=[], max_ms=0)
    for x in segs:
        a = x["von"] - 0.3
        while a < x["bis"] + 0.3:
            b = min(a + 20.0, x["bis"] + 0.3)
            if b < x["bis"] + 0.3:  # an einer Wortpause trennen
                cand = [w["e"] for w in words if b - 4 < w["e"] < b]
                b = max(cand) + 0.02 if cand else b
            words, st = richte_aus(video, words, a, b)
            ges["n"] += st["n"]; ges["ausgerichtet"] += st["ausgerichtet"]
            if st.get("mittel_ms") is not None and st["ausgerichtet"]:
                ges["mittel"].append(st["mittel_ms"]); ges["max_ms"] = max(ges["max_ms"], st.get("max_ms", 0))
            a = b
    mi = ges.pop("mittel")
    ges["mittel_ms"] = round(float(np.mean(mi))) if mi else 0
    return words, ges
