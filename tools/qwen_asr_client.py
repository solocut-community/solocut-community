# -*- coding: utf-8 -*-
"""Client für den Qwen3-ASR-Dienst (tools/qwen_dienst.py in .venv_qwen). Der Dienst wird beim ersten Aufruf gestartet
und bleibt geladen (Modell-Ladezeit ~30-60 s einmalig). Qwen liefert nur Text, keine Zeiten -> wird als unabhängige
Schiedsstimme für strittige Stellen genutzt (Text-Vergleich), nicht als Zeitquelle."""
import atexit, json, pathlib, subprocess, tempfile, threading, wave

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
PY = ROOT / ".venv_qwen" / "Scripts" / "python.exe"
DIENST = ROOT / "tools" / "qwen_dienst.py"
_P = {}
_LOCK = threading.Lock()


def verfuegbar():
    return PY.exists() and DIENST.exists()


def _start():
    if "p" in _P and _P["p"].poll() is None:
        return _P["p"]
    p = subprocess.Popen([str(PY), "-W", "ignore", str(DIENST)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True, encoding="utf-8", cwd=str(ROOT),
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    while True:
        z = p.stdout.readline()
        if not z:
            raise RuntimeError("Qwen-Dienst startet nicht")
        try:
            if json.loads(z).get("bereit"):
                break
        except ValueError:
            continue
    _P["p"] = p
    atexit.register(stop)
    return p


def stop():
    p = _P.pop("p", None)
    if p and p.poll() is None:
        try:
            p.stdin.close(); p.wait(timeout=10)
        except Exception:  # noqa
            p.kill()


def text(x, kontext=""):
    """x: Audio 16 kHz float32 -> erkannter Text (str)."""
    with _LOCK:
        p = _start()
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            pfad = f.name
        pcm = (np.clip(np.asarray(x, dtype=np.float32), -1, 1) * 32767).astype("<i2")
        with wave.open(pfad, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000); w.writeframes(pcm.tobytes())
        p.stdin.write(json.dumps(dict(wav=pfad, kontext=kontext)) + "\n"); p.stdin.flush()
        z = p.stdout.readline()
        pathlib.Path(pfad).unlink(missing_ok=True)
        r = json.loads(z)
        if "fehler" in r:
            raise RuntimeError(r["fehler"])
        return r["text"]


def woerter(x, a, sprache="de"):
    """Wie die anderen Engines: [{w, s, e, p}] – Zeiten nur gleichmäßig verteilt (grob), Text ist das Wertvolle."""
    t = text(x)
    toks = t.split()
    d = len(x) / 16000
    return [dict(w=w, s=round(a + d * i / max(1, len(toks)), 3), e=round(a + d * (i + 1) / max(1, len(toks)), 3), p=None)
            for i, w in enumerate(toks)]
