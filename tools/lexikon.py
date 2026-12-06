# -*- coding: utf-8 -*-
"""Projekt-Lexikon (config/lexikon.json) als reine PRÜFHILFE: markiert erkannte Wörter, die einer bekannten
Fehlschreibung entsprechen, mit einem Hinweis für den Untertitel-Editor. Es ändert NIE den Text, fügt NIE Wörter ein und
schaltet nichts an oder aus – die Entscheidung trifft ein Mensch nach dem Anhören (Master-Prompt 29.11., §6)."""
import json, pathlib, re

LEX = pathlib.Path(__file__).resolve().parent.parent / "config" / "lexikon.json"  # Community: pro Projekt


def _n(t):
    return re.sub(r"[^a-zäöüß0-9]", "", str(t).lower())


def lade():
    try:
        d = json.loads(LEX.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    m = {}
    for v in d.get("varianten") or []:
        for e in v.get("erkannt") or []:
            if " " not in e:
                m[_n(e)] = v
    return m


def markiere(ws, m=None):
    """Setzt w['hinweis'] für Wörter, die im Lexikon als mögliche Fehlschreibung stehen. Gibt die Anzahl zurück."""
    m = lade() if m is None else m
    n = 0
    for w in ws:
        v = m.get(_n(w.get("w", "")))
        if v and _n(w.get("w", "")) != _n(v.get("vermutlich", "")):
            w["hinweis"] = f"Lexikon: vermutlich „{v['vermutlich']}“ (Sicherheit {v.get('sicherheit', '?')}) – bitte anhören"
            n += 1
    return n
