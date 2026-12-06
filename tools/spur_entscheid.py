# -*- coding: utf-8 -*-
"""Strittige Untertitel-Stellen entscheiden und den Clip neu rendern (gleicher Schnitt, Überschrift dauerhaft).
Regel: es wird NUR zwischen den Lesarten der beiden Modelle gewählt (Text des Wortes oder seine 'alternativ') oder der
Untertitel ausgeblendet – nie ein Wort erfunden. Entscheidungen werden als manuell markiert (Vorrang, Verlauf bleibt).
Aufruf: python tools/spur_entscheid.py <clip.mp4> <entscheid.json>   entscheid = {"w5": "ein paar Leute", "w30": null, ...}"""
import json, pathlib, sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import fabrik as F  # noqa: E402
import reel as R  # noqa: E402


def main(clip, ent):
    clip = pathlib.Path(clip).resolve()
    f = R.spur_pfad(clip)
    sp = json.loads(f.read_text(encoding="utf-8"))
    vd = clip.parent / "_untertitel_verlauf" / clip.stem
    vd.mkdir(parents=True, exist_ok=True)
    k = 0
    while (vd / f"v{sp.get('version', 0)}_{k}.json").exists():
        k += 1
    (vd / f"v{sp.get('version', 0)}_{k}.json").write_text(json.dumps(sp, ensure_ascii=False), encoding="utf-8")
    by = {w["id"]: w for w in sp["woerter"]}
    for wid, neu in ent.items():
        w = by[wid]
        if neu is None:
            w["an"] = False
            continue
        erlaubt = " ".join([w["w"], w.get("alternativ") or ""]).lower()
        for tok in neu.split():
            if tok.lower().strip(".,!?") not in erlaubt.replace(",", " ").replace(".", " ").replace("?", " ").replace("!", " ").split():
                raise SystemExit(f"{wid}: '{tok}' stammt aus keiner Lesart ({w['w']} | {w.get('alternativ')}) – abgelehnt")
        w.update(text_auto=w.get("text_auto") or w["w"], w=neu, quelle="manuell", manuell_text=True, an=True, unsicher=False)
    f.write_text(json.dumps(sp, ensure_ascii=False, indent=0), encoding="utf-8")
    R.LAYOUT["hook_bis_s"] = 10 ** 4
    R.LAYOUT["hook_px"] = 66
    F.bearbeite(clip, {})
    print("FERTIG", clip.name)


if __name__ == "__main__":
    main(sys.argv[1], json.loads(pathlib.Path(sys.argv[2]).read_text(encoding="utf-8")))
