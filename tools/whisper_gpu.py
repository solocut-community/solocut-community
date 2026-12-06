# -*- coding: utf-8 -*-
"""Whisper large-v3 auf der Grafikkarte (RX 570 über Vulkan): whisper.cpp v1.9.6, selbst aus dem offiziellen Quellcode
gebaut (gpu/build). Gleiche Schnittstelle wie sprache.whisper_woerter: (Audio 16 kHz float32, Offset) -> Wörter.
Einstellungen wie in der CPU-Version: Beam 5, kein Kontext aus dem vorherigen Text (-mc 0), keine VAD."""
import json, os, pathlib, re, subprocess, tempfile, wave

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
CLI = ROOT / "gpu/build/src/whisper.cpp-1.9.6/build/bin/whisper-cli.exe"
MODELLE = {"q5": ROOT / "gpu/whisper_vulkan/modelle/ggml-large-v3-q5_0.bin",
           "f16": ROOT / "gpu/whisper_vulkan/modelle/ggml-large-v3.bin"}


def verfuegbar(variante="q5"):
    return CLI.exists() and MODELLE[variante].exists()


def _wav(x, pfad):
    pcm = (np.clip(np.asarray(x, dtype=np.float32), -1, 1) * 32767).astype("<i2")
    with wave.open(str(pfad), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(pcm.tobytes())


def woerter(x, a, sprache="de", variante="q5", extra=()):
    with tempfile.TemporaryDirectory() as td:
        wav = pathlib.Path(td) / "a.wav"
        _wav(x, wav)
        r = subprocess.run([str(CLI), "-m", str(MODELLE[variante]), "-f", str(wav), "-l", sprache, "-bs", "5", "-mc", "0",
                            "-ojf", "-of", str(pathlib.Path(td) / "out"), "-np", "-t", "2", *extra],
                           capture_output=True, timeout=1800, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        jf = pathlib.Path(td) / "out.json"
        if not jf.exists():
            raise RuntimeError(f"whisper.cpp fehlgeschlagen: {r.stderr.decode('utf-8', 'replace')[-300:]}")
        j = json.loads(jf.read_text(encoding="utf-8", errors="replace"))
    out, cur = [], None
    for seg in j.get("transcription", []):
        for t in seg.get("tokens", []):
            txt = t.get("text", "")
            if txt.startswith("[_") or not txt.strip() and not txt.startswith(" "):
                continue
            s, e, p = t["offsets"]["from"] / 1000, t["offsets"]["to"] / 1000, float(t.get("p", 1.0))
            if t.get("t_dtw", -1) >= 0:  # DTW-Zeit (Einheiten 10 ms) ist deutlich genauer als die Segment-Offsets
                s = t["t_dtw"] / 100; e = max(e, s + 0.05) if e - s < 1.5 else s + 0.4
            if cur is None or txt.startswith(" ") or cur.get("neu_seg"):
                if cur:
                    out.append(cur)
                cur = dict(w=txt.strip(), s=s, e=e, ps=[p])
            else:
                cur["w"] += txt; cur["e"] = e; cur["ps"].append(p)
        if cur:
            cur["neu_seg"] = True
    if cur:
        out.append(cur)
    res = []
    for w in out:
        t = w["w"].strip()
        if not t or re.fullmatch(r"[.…\-]+", t):
            continue
        res.append(dict(w=t, s=round(a + w["s"], 3), e=round(a + max(w["e"], w["s"] + 0.05), 3), p=round(min(w["ps"]), 3)))
    return res


if __name__ == "__main__":
    import sys, time
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
    import sprache as S
    x = S.audio_np(str(ROOT / "asr_test/eis_polizei.wav"), 0, 19)
    t = time.time()
    ws = woerter(x, 0.0)
    print(f"{time.time() - t:.1f} s", " ".join(w["w"] for w in ws))
    print(ws[:5])
