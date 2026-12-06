# -*- coding: utf-8 -*-
"""NeMo-Modelle (Parakeet-TDT-0.6b-v3, Canary-1b-v2, primeLine-Parakeet-DE) über onnx-asr auf der CPU (int8).
Liefert Wörter mit Zeiten im selben Format wie faster-whisper: [{w, s, e, p}]."""
import re, time
import numpy as np

_M = {}
MODELLE = {
    "parakeet-v3": dict(name="nemo-parakeet-tdt-0.6b-v3", quant="int8"),
    "canary-1b-v2": dict(name="nemo-canary-1b-v2", quant="int8"),
    # int8-Variante liefert leeren Text (getestet 28.11.) -> volle Genauigkeit, trotzdem ~6x Echtzeit auf dem Ryzen 3
    "parakeet-de-primeline": dict(name="nemo-conformer-tdt", repo="OpenVoiceOS/primeline-parakeet-onnx", quant=None),
    # Cohere Transcribe 03-2026 (Apache-2.0, Platz 1 Open-ASR-Leaderboard), ONNX-Export für onnx-asr; Prüfstand 29.11.
    "cohere-2b": dict(name="nemo-conformer-aed", repo="OpenVoiceOS/cohere-transcribe-2b-onnx", quant="int8"),
}


def _opts():
    import onnxruntime as rt, clipper as C  # Threads = Kerne - 1 (CPU schonen, gleiche Ergebnisse)
    o = rt.SessionOptions()
    o.intra_op_num_threads = C.THREADS
    return o


def lade(key):
    import onnx_asr
    if key not in _M:
        cfg = MODELLE[key]
        if cfg.get("repo"):
            from huggingface_hub import snapshot_download
            muster = None
            if cfg.get("quant"):  # nur die quantisierte Variante laden (nicht zusätzlich mehrere GB Vollpräzision)
                muster = ["*.json", "*.txt", "*.yaml", "*.model", f"*{cfg['quant']}*"]
            pfad = snapshot_download(cfg["repo"], allow_patterns=muster)
            m = onnx_asr.load_model(cfg["name"], pfad, quantization=cfg.get("quant"), sess_options=_opts())
        else:
            m = onnx_asr.load_model(cfg["name"], quantization=cfg.get("quant"), sess_options=_opts())
        _M.clear()
        _M[key] = m.with_timestamps()
    return _M[key]


def _woerter(tokens, ts, offset, ende):
    """Subword-Tokens (SentencePiece: '▁' bzw. führendes Leerzeichen = Wortanfang) zu Wörtern mit Start/Ende."""
    out = []
    if tokens and not ts:  # Encoder-Decoder-Modelle (Canary, Cohere) liefern keine Zeiten -> vorläufig gleichmäßig verteilen,
        ts = [ende * i / len(tokens) for i in range(len(tokens))]  # die echten Wortzeiten setzt danach die Audio-Ausrichtung
    for i, (t, s) in enumerate(zip(tokens, ts)):
        neu = t.startswith((" ", "▁")) or not out
        txt = t.replace("▁", " ").strip()
        if not txt:
            continue
        if neu or not out:
            out.append(dict(w=txt, s=round(offset + float(s), 3)))
        else:
            out[-1]["w"] += txt
    for i, w in enumerate(out):  # Ende = Start des nächsten Wortes (max. 1 s), letztes Wort bis zum Audio-Ende
        nxt = out[i + 1]["s"] if i + 1 < len(out) else offset + ende
        w["e"] = round(min(nxt, w["s"] + 1.0), 3)
        w["p"] = None
    return [w for w in out if re.search(r"\w", w["w"])]


def stuecke(x, sr=16000, mini=4.0, maxi=9.0):
    """Schnittpunkte an der leisesten Stelle (50-ms-Energie) zwischen mini und maxi Sekunden – ohne VAD, die bei
    Straßenlärm Sprache verschluckt. Encoder-Decoder-Modelle (Cohere, Canary) geraten bei langen Stücken in
    Wiederholungsschleifen (Prüfstand 29.11.: 'Ich hab's auf die Tür auf den Fuffi' x6)."""
    h = sr // 20
    e = np.array([float(np.mean(x[i:i + h] ** 2)) for i in range(0, len(x), h)]) if len(x) else np.zeros(0)
    cuts, a = [0], 0
    while len(x) - a > maxi * sr:
        lo, hi = (a + int(mini * sr)) // h, (a + int(maxi * sr)) // h
        k = lo + int(np.argmin(e[lo:hi])) if hi > lo else hi
        a = k * h
        cuts.append(a)
    cuts.append(len(x))
    return list(zip(cuts[:-1], cuts[1:]))


def ohne_schleifen(words, n_max=8):
    """Wortfolgen, die sich direkt hintereinander >= 3-mal wiederholen (Decoder-Schleife), auf 1 Vorkommen kürzen.
    Echte Wiederholungen einzelner Wörter ('mach, mach, mach') bleiben (n=1 wird nicht gekürzt)."""
    t = [re.sub(r"\W", "", w["w"].lower()) for w in words]
    i, out = 0, []
    while i < len(words):
        cut = False
        for n in range(2, n_max + 1):
            seq = t[i:i + n]
            if len(seq) < n:
                break
            k = 1
            while t[i + k * n:i + (k + 1) * n] == seq:
                k += 1
            if k >= 3:
                out += words[i:i + n]
                i += k * n
                cut = True
                break
        if not cut:
            out.append(words[i])
            i += 1
    return out


def transkribiere(key, x, offset=0.0, sprache="de", sr=16000):
    m = lade(key)
    aed = key.startswith(("canary", "cohere"))
    kw = dict(language=sprache) if aed else {}
    t0 = time.time()
    x = np.asarray(x, dtype=np.float32)
    words, texte = [], []
    # Stücke 8-20 s: kürzer als ~6 s liefert Cohere nur <unk>-Ketten (getestet 29.11. an date_start/eis_start)
    for a, b in (stuecke(x, sr, 8.0, 20.0) if aed else [(0, len(x))]):
        r = m.recognize(x[a:b], sample_rate=sr, **kw)
        if "<unk>" in (r.text or "") and (b - a) < len(x):  # weggekippt -> mit 2 s mehr Kontext je Seite erneut
            a2, b2 = max(0, a - 2 * sr), min(len(x), b + 2 * sr)
            r2 = m.recognize(x[a2:b2], sample_rate=sr, **kw)
            if "<unk>" not in (r2.text or ""):
                w2 = _woerter(list(r2.tokens or []), list(r2.timestamps or []), offset + a2 / sr, (b2 - a2) / sr)
                words += [w for w in w2 if offset + a / sr - 0.5 <= w["s"] < offset + b / sr + 0.5] if r2.timestamps else w2
                texte.append(r2.text)
                continue
        toks = [t for t in (r.tokens or []) if "<unk>" not in t]
        words += _woerter(toks, list(r.timestamps or []) if len(toks) == len(r.tokens or []) else [], offset + a / sr, (b - a) / sr)
        texte.append(r.text)
    if aed:
        words = ohne_schleifen(words)
    return words, round(time.time() - t0, 1), " ".join(texte)
