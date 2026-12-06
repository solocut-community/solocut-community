# -*- coding: utf-8 -*-
"""Qwen3-ASR als Dienst (läuft in .venv_qwen, eigene Umgebung: neueres torch/transformers, die Haupt-Pipeline bleibt
unberührt). Protokoll: je Zeile JSON auf stdin {"wav": pfad, "kontext": ""} -> je Zeile JSON auf stdout {"text": ...}.
Start: .venv_qwen/Scripts/python.exe tools/qwen_dienst.py [modell]"""
import json, sys, time

import numpy as np
import soundfile as sf
import torch

MODELL = sys.argv[1] if len(sys.argv) > 1 else "Qwen/Qwen3-ASR-1.7B"


def main():
    from qwen_asr import Qwen3ASRModel
    torch.set_num_threads(3)
    t0 = time.time()
    m = Qwen3ASRModel.from_pretrained(MODELL, dtype=torch.float32, device_map="cpu", max_inference_batch_size=1,
                                      max_new_tokens=256)
    print(json.dumps(dict(bereit=True, ladezeit=round(time.time() - t0, 1))), flush=True)
    for zeile in sys.stdin:
        zeile = zeile.strip()
        if not zeile:
            continue
        try:
            auf = json.loads(zeile)
            x, sr = sf.read(auf["wav"], dtype="float32")
            t1 = time.time()
            r = m.transcribe(audio=(np.asarray(x, dtype=np.float32), sr), context=auf.get("kontext", ""), language="German")
            print(json.dumps(dict(text=r[0].text, sek=round(time.time() - t1, 2)), ensure_ascii=False), flush=True)
        except Exception as e:  # noqa
            print(json.dumps(dict(fehler=str(e)[:300])), flush=True)


if __name__ == "__main__":
    main()
