# -*- coding: utf-8 -*-
"""Kontext-Korrektur der Untertitel (29.11., abgeleitet aus manuellen Korrekturen an 3 Clips):
Die Erkennungsmodelle verwechseln vor allem Namen und Begriffe, die man nur aus dem Zusammenhang kennt
('Robertson' statt 'Roboter', 'laminia Mall' statt 'Lamine Yamal', 'Christian' statt 'Cristiano Ronaldo'), und
blenden richtig erkannte Wörter aus. Claude sieht den ganzen Clip-Text mit allen Lesarten und schlägt Korrekturen vor.

Schutz gegen erfundenen Text (jede Änderung wird geprüft, sonst verworfen):
- Ersetzen nur, wenn der neue Text GLEICH KLINGT (Kölner Phonetik, Ähnlichkeit >= SCHWELLE) oder genau die Lesart
  eines anderen Modells ist,
- höchstens 3 Wörter mehr als ersetzt werden,
- optional akustisch: das Audio (MMS-CTC) darf den neuen Text nicht deutlich schlechter stützen als den alten.
Einblenden: nur ausgeblendete Wörter. Ausblenden: Unsinn erlaubt.
Ergebnis-Wörter: quelle 'kontext-ki', text_auto = alter Text (im Editor sichtbar, jederzeit rückgängig)."""
import difflib, json, pathlib, re, sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCHWELLE = 0.6

_KP = {**{c: "0" for c in "aeijouyäöü"}, "h": "", "b": "1", "f": "3", "v": "3", "w": "3", "g": "4", "k": "4", "q": "4",
       "l": "5", "m": "6", "n": "6", "r": "7", "s": "8", "z": "8", "ß": "8"}


def koelner(wort):
    """Kölner Phonetik (Postel 1969) – Lautcode für deutsche Wörter."""
    w = re.sub(r"[^a-zäöüß]", "", wort.lower())
    out = []
    for i, c in enumerate(w):
        v = w[i - 1] if i else ""
        n = w[i + 1] if i + 1 < len(w) else ""
        if c in "dt":
            code = "8" if n in "csz" else "2"
        elif c == "p":
            code = "3" if n == "h" else "1"
        elif c == "c":
            if i == 0:
                code = "4" if n in "ahkloqrux" else "8"
            else:
                code = "8" if v in "sz" or n not in "ahkoqux" else "4"
        elif c == "x":
            code = "8" if v in "ckq" else "48"
        else:
            code = _KP.get(c, "")
        out.append(code)
    s = "".join(out)
    s = re.sub(r"(.)\1+", r"\1", s)
    return s[:1] + s[1:].replace("0", "") if s else ""


def klangaehnlich(alt, neu):
    a = "".join(koelner(t) for t in alt.split())
    b = "".join(koelner(t) for t in neu.split())
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(a=a, b=b).ratio()


def _kontext():
    # Community: Lexikon pro Projekt in config/lexikon.json (Beispiel: config/lexikon.beispiel.json)
    try:
        lx = json.loads((ROOT / "config" / "lexikon.json").read_text(encoding="utf-8"))
        namen = [x["name"] for x in lx.get("bestaetigt", [])]
        return (f"Bekannte Namen im Stream: {', '.join(namen)}. Slang: {', '.join(lx.get('slang', []))}. "
                + lx.get("beschreibung", ""))
    except Exception:  # noqa
        return ""


PROMPT = """Du korrigierst automatische deutsche Untertitel eines Twitch-IRL-Clips (Straßenaufnahme, Jugendsprache, Slang).
{kontext}
Clip: {info}

Unten steht jedes erkannte Wort mit Nummer. [AUS] = von der Automatik ausgeblendet (unsicher). {{alt: …}} = was ein
anderes Erkennungsmodell an dieser Stelle gehört hat.

{woerter}

Aufgabe: Finde Wörter, die eindeutig FALSCH erkannt sind und deren richtige Form du aus dem Zusammenhang sicher kennst
(typisch: Namen, Fußballer/Promis, Gegenstände im Gespräch, verschluckte Endungen, falsch zusammengeschriebene Wörter).
Regeln:
- Der neue Text muss GLEICH KLINGEN wie der erkannte (oder genau die {{alt}}-Lesart sein). Nichts dazudichten, keinen
  Satz umformulieren, keine Grammatik glätten – Umgangssprache bleibt Umgangssprache.
- Im Zweifel NICHT ändern.
- [AUS]-Wörter, die im Zusammenhang offensichtlich richtig sind, kannst du einblenden.
- Offensichtlicher Unsinn ohne passende Korrektur (z. B. ein Fantasiewort) wird ausgeblendet.
Antworte NUR mit JSON:
{{"aendern":[{{"von":12,"bis":13,"neu":"Lamine Yamal","grund":"Fußballer, klingt gleich"}}],"einblenden":[5,6],"ausblenden":[40]}}
("von"/"bis" = Wortnummern, beide einschließlich)"""


def korrigiere(words, info="", video=None, log=print, einblenden=False):
    """words: Liste {w,s,e,unsicher,alternativ,...} in Sprechfolge. Gibt (neue Liste, Protokoll) zurück."""
    import reel as R
    if not words:
        return words, []
    zeilen = []
    for i, w in enumerate(words):
        z = f"{i}: {w['w']}"
        if w.get("unsicher") or w.get("an") is False:
            z += " [AUS]"
        if w.get("alternativ"):
            z += f" {{alt: {w['alternativ']}}}"
        zeilen.append(z)
    j = R.claude_json(PROMPT.format(kontext=_kontext(), info=info or "-", woerter="\n".join(zeilen)), timeout=600)
    prot, out = [], [dict(w) for w in words]
    # Einblenden gemessen schädlich (der Referenz 29.11.: 85,8 % ohne, 83,9 % mit – 4 richtig, 9 falsch) -> standardmäßig aus
    for i in (j.get("einblenden") or []) if einblenden else []:
        if isinstance(i, int) and 0 <= i < len(out) and (out[i].get("unsicher") or out[i].get("an") is False):
            out[i].update(unsicher=False, an=True, quelle_alt=out[i].get("quelle"), quelle="kontext-ki")
            prot.append(dict(art="einblenden", wort=out[i]["w"]))
    for i in j.get("ausblenden") or []:
        if isinstance(i, int) and 0 <= i < len(out):
            out[i].update(unsicher=True, an=False, hinweis="Kontext-KI: vermutlich Fehlerkennung")
            prot.append(dict(art="ausblenden", wort=out[i]["w"]))
    ersetz = {}
    for a in j.get("aendern") or []:
        try:
            v, b, neu = int(a["von"]), int(a["bis"]), str(a["neu"]).strip()
        except (KeyError, TypeError, ValueError):
            continue
        if not (0 <= v <= b < len(out)) or not neu or b - v > 8:
            continue
        alt = " ".join(out[k]["w"] for k in range(v, b + 1))
        alt_lesart = " ".join(str(out[k].get("alternativ") or "") for k in range(v, b + 1)).lower()
        sim = klangaehnlich(alt, neu)
        in_alt = all(re.sub(r"\W", "", t.lower()) in re.sub(r"[^\w\s]", " ", alt_lesart).split() for t in neu.split())
        zu_lang = len(neu.split()) > (b - v + 1) + 3
        # Begriff aus Clip-Titel/Zusammenfassung (Thema des Clips): etwas lockerere Klangschwelle ('Tücher' -> 'Türsteher' = 0,5)
        thema = all(re.sub(r"\W", "", t.lower()) in re.sub(r"[^\w\s]", " ", info.lower()).split() for t in neu.split())
        ok = (sim >= SCHWELLE or in_alt or (thema and sim >= 0.45)) and not zu_lang
        if ok and video is not None:  # Audio darf den neuen Text nicht deutlich schlechter stützen
            import sprache as S
            s0, e0 = out[v]["s"] - 0.1, out[b]["e"] + 0.1
            sa = S.akustik_score(video, [dict(w=alt, s=out[v]["s"], e=out[b]["e"])], s0, e0)
            sn = S.akustik_score(video, [dict(w=neu, s=out[v]["s"], e=out[b]["e"])], s0, e0)
            ok = sn >= sa - 0.05
        prot.append(dict(art="aendern", alt=alt, neu=neu, klang=round(sim, 2), alt_lesart=in_alt, angenommen=ok, grund=a.get("grund", "")))
        if ok and not any(k in ersetz for k in range(v, b + 1)):
            ersetz[v] = (b, neu, alt)
    res, i = [], 0
    while i < len(out):
        if i in ersetz:
            b, neu, alt = ersetz[i]
            s0, e0 = out[i]["s"], out[b]["e"]
            toks = neu.split()
            L = sum(len(t) for t in toks) or 1
            t = s0
            for tok in toks:  # Zeiten der ersetzten Stelle nach Buchstaben verteilen (danach richtet die Ausrichtung nach)
                d = (e0 - s0) * len(tok) / L
                res.append(dict(out[i], w=tok, s=round(t, 3), e=round(t + d, 3), quelle="kontext-ki", unsicher=False, an=True,
                                text_auto=alt, alternativ=alt, zeit_ok=False))
                t += d
            i = b + 1
        else:
            res.append(out[i])
            i += 1
    n_ok = sum(1 for p in prot if p.get("angenommen") or p["art"] != "aendern")
    log(f"Kontext-Korrektur: {n_ok} angenommen, {sum(1 for p in prot if p['art'] == 'aendern' and not p['angenommen'])} verworfen")
    return res, prot


if __name__ == "__main__":
    print(koelner("Robertson"), koelner("Roboter"), klangaehnlich("Robertson,", "Roboter"))
    print(klangaehnlich("laminia Mall.", "Lamine Yamal?"), klangaehnlich("christian also", "Cristiano Ronaldo"))
    print(klangaehnlich("Stütze,", "Ausweis"), klangaehnlich("Tücher?", "Türsteher?"))
