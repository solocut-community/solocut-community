# -*- coding: utf-8 -*-
"""Mehrstufige Spracherkennung für Untertitel (28.11., Runde 4).
Stufe 2  Primärmodell transkribiert (wortgetreu, kein Verschönern)
Stufe 3  Zweites, unabhängiges Modell transkribiert dieselbe Stelle
Stufe 4  Abgleich: wo beide übereinstimmen -> sicher; wo sie abweichen, entscheidet das AUDIO (akustisches CTC-Modell
         bewertet, welche Lesart besser zum Signal passt); ist keine klar besser -> Wort wird als unsicher markiert
Stufe 5  Forced Alignment (ausrichtung.py) legt die Wortzeiten ans Audio
Stufe 6  Plausibilität: Überlappungen, zu kurze/lange Wörter, Lachen/Geräusche als Text -> korrigieren bzw. unsicher
Kontext/Lexikon hilft nur beim Erkennen (Prompt), setzt aber nie selbst ein Wort ein."""
import difflib, re, subprocess
import numpy as np

import clipper as C

LACHEN = re.compile(r"^(h[aeiu]){2,}h?[!.?…]*$|^(ha|he|hi)[!.?…]*$|^\*.*\*$|^\[.*\]$|^\(.*\)$", re.I)
_MODELLE = {}


def modell(name):
    from faster_whisper import WhisperModel
    if name not in _MODELLE:
        if len(_MODELLE) >= 2:  # RAM: höchstens zwei große Modelle gleichzeitig
            _MODELLE.pop(next(iter(_MODELLE)))
        _MODELLE[name] = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=C.THREADS)
    return _MODELLE[name]


def german_turbo():
    from huggingface_hub import snapshot_download
    return snapshot_download("jimmymeister/whisper-large-v3-turbo-german-ct2", local_files_only=True)


def audio_np(video, a, b):
    return C.ton(video, a, b)  # 01.12.: exakt (ffmpeg -ss sprang bis 1,5 s daneben, siehe clipper.ton)


def transkribiere(name, x, a, prompt=None, sprache="de"):
    segs, _ = modell(name).transcribe(x, language=sprache, beam_size=5, word_timestamps=True, vad_filter=True,
                                      condition_on_previous_text=False, initial_prompt=prompt)
    return [dict(w=w.word.strip(), s=round(a + w.start, 3), e=round(a + w.end, 3), p=round(w.probability, 3))
            for sg in segs for w in (sg.words or []) if w.word.strip() and not re.fullmatch(r"[.…\-]+", w.word.strip())]


def _n(w):
    """Vergleichsform: Kleinschrift, ohne Satzzeichen, Zahlen ausgeschrieben ('10' == 'zehn')."""
    import ausrichtung as A
    return re.sub(r"[^\wäöüß]", "", A._zahl_wort(w).lower())


def akustik_score(video, words, a, b):
    """Mittlere akustische Bestätigung (MMS-CTC) einer Wortfolge im Zeitfenster a-b."""
    import ausrichtung as A
    if not words:
        return 0.0
    ww = [dict(w=x["w"], s=max(a, x.get("s", a)), e=x.get("e", b)) for x in words]
    for x in ww:
        x["s"] = min(max(x["s"], a), b - 0.01)
    neu, _ = A.richte_aus(video, ww, a - 0.01, b + 0.01)
    sc = [x.get("sicher", 0.0) or 0.0 for x in neu]
    return float(np.mean(sc)) if sc else 0.0


def abgleich(video, prim, zweit, protokoll=None):
    """Stufe 3+4: zwei unabhängige Erkennungen abgleichen; Abweichungen entscheidet das Audio."""
    A_, B_ = [_n(x["w"]) for x in prim], [_n(x["w"]) for x in zweit]
    sm = difflib.SequenceMatcher(a=A_, b=B_, autojunk=False)
    out = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        pa, za = prim[i1:i2], zweit[j1:j2]
        if op == "equal":
            for x in pa:
                out.append(dict(x, quelle="beide"))
            continue
        # Abweichung: Zeitfenster der Stelle, beide Lesarten akustisch bewerten
        ts = [x["s"] for x in pa + za] + [x["e"] for x in pa + za]
        if not ts:
            continue
        a, b = min(ts) - 0.15, max(ts) + 0.15
        sa = akustik_score(video, pa, a, b) if pa else 0.0
        sb = akustik_score(video, za, a, b) if za else 0.0
        if pa and (sa >= sb + 0.04 or not za):
            wahl, sicher = pa, sa >= sb + 0.04 and sa >= 0.12
        elif za and sb >= sa + 0.04:
            wahl, sicher = za, sb >= 0.12
        else:
            wahl, sicher = (pa or za), False
        if protokoll is not None:
            protokoll.append(dict(zeit=round(a, 2), primaer=" ".join(x["w"] for x in pa), zweit=" ".join(x["w"] for x in za),
                                  akustik_p=round(sa, 3), akustik_z=round(sb, 3), wahl=" ".join(x["w"] for x in wahl),
                                  sicher=bool(sicher)))
        for x in wahl:
            out.append(dict(x, quelle="audio-entschieden" if sicher else "strittig", unsicher=not sicher))
    return sorted(out, key=lambda x: x["s"])


HALLU = re.compile(r"vielen ?dank ?f[uü]rs? ?(zu)?(schauen|sehen|zuhören)|untertitel(ung)? (im auftrag|des|der|von)|"
                   r"abonnier|bis zum n[aä]chsten mal|danke f[uü]rs (zu)?schauen|copyright|amara ?org|swr ?20\d\d|zdf ?20\d\d")
AKUSTIK_NUR_ZWEIT = 0.12  # Mindest-Akustik, damit ein nur von Parakeet gehörtes Wort angezeigt wird
LAG_ZWEIT = 0.17  # Parakeet-Wortzeiten liegen im Median 170 ms hinter dem Audio-Einsatz (gemessen 29.11.)
ZWEIT = "parakeet-de-primeline"  # Prüfstand 28.11.: robustes Zweitmodell (andere Architektur: TDT statt Attention), 25x schneller


def whisper_woerter(x, a, sprache="de", name="large-v3"):
    """Primärmodell. vad_filter AUS (VAD verschluckte bei Straßenlärm ganze Passagen: 86 -> 0 Wörter, Clown-Clip 28.11.),
    hallucination_silence_threshold gegen erfundenen Text in Pausen, kein Kontext-Prompt (der Lexikon-Prompt hat im Test
    Namen wie 'Achmed!' eingefügt, die nicht gesagt wurden)."""
    segs, _ = modell(name).transcribe(x, language=sprache, beam_size=5, word_timestamps=True, vad_filter=False,
                                      condition_on_previous_text=False, hallucination_silence_threshold=2.0)
    return [dict(w=w.word.strip(), s=round(a + w.start, 3), e=round(a + w.end, 3), p=round(w.probability, 3))
            for sg in segs for w in (sg.words or []) if w.word.strip() and not re.fullmatch(r"[.…\-]+", w.word.strip())]


def zweit_woerter(x, a):
    import asr_onnx as O
    ws, _, _ = O.transkribiere(ZWEIT, x, offset=a)
    return ws


DRITT = "cohere-2b"  # Prüfstand 29.11.: Cohere Transcribe (Apache-2.0) als dritte Stimme bei Uneinigkeit


def dritt_woerter(x, a):
    import asr_onnx as O
    ws, _, _ = O.transkribiere(DRITT, x, offset=a)
    return ws


# ---------------------------------------------------------------- Qwen3-ASR als Schiedsrichter (01.12. abends)
# Prüfstand 01.12. (5 Clips mit manueller Korrektur): Wo Whisper und Parakeet sich widersprechen, hat bisher der Ton (MMS)
# entschieden – davon waren nur 37-39 % richtig (audio-whisper 12/31, audio-zweit 6/16). Qwen3-ASR-1.7B (Platz 1 Deutsch im
# Open-ASR-Leaderboard, andere Architektur: LLM-Decoder) hört NUR diese strittigen Stellen (+ Kontext) noch einmal und
# entscheidet, welche Lesart es gehört hat. Eindeutige Stellen kosten nichts extra. Qwen setzt nie selbst Wörter ein.
QWEN_SCHIEDS = False  # Prüfstand 02.12.: als Schiedsrichter kein Netto-Gewinn (81,0 % vs. 81,5 % ohne), ~20 min/5 Clips
QWEN_MARGE = 0.04
AUSLASS_REGEL = True


def qwen_text(x, a):
    import qwen_asr_client as Q
    return Q.text(x)


def qwen_woerter(x, a):
    """Qwen als vollständige Erkennung (Wörter mit groben, gleichmäßig verteilten Zeiten; die echten setzt MMS)."""
    import qwen_asr_client as Q
    out = []
    for k0 in range(0, len(x), 16000 * 25):  # in 25-s-Stücken (Speicher, Stabilität)
        out += Q.woerter(x[k0:k0 + 16000 * 25], a + k0 / 16000)
    return out


def _qwen_schied(video, prim, i1, i2, pa, za, protokoll=None):
    """Gibt 'p' (Whisper-Lesart), 'z' (Zweitmodell-Lesart), 'leer' (keine von beiden, Qwen hört dort nichts) oder None."""
    import qwen_asr_client as Q
    if not QWEN_SCHIEDS or not Q.verfuegbar():
        return None
    L, R = prim[max(0, i1 - 3):i1], prim[i2:i2 + 3]
    ts = [x["s"] for x in pa + za + L + R] + [x["e"] for x in pa + za + L + R]
    a, b = min(ts) - 0.3, max(ts) + 0.3
    if b - a > 14 or b - a < 0.4:
        return None
    try:
        q = [t for t in (_n(w) for w in qwen_text(audio_np(video, a, b), a).split()) if t]
    except Exception:  # noqa
        return None
    if not q:
        return None
    nl, nr = [_n(x["w"]) for x in L], [_n(x["w"]) for x in R]
    ziel = " ".join(q)
    kand = {"p": nl + [_n(x["w"]) for x in pa] + nr, "z": nl + [_n(x["w"]) for x in za] + nr}
    if not pa or not za:
        kand["leer"] = nl + nr
    sc = {k: difflib.SequenceMatcher(None, " ".join(t for t in v if t), ziel, autojunk=False).ratio() for k, v in kand.items()}
    best = sorted(sc, key=lambda k: -sc[k])
    if protokoll is not None:
        protokoll.append(dict(op="qwen", zeit=round(a, 2), whisper=" ".join(x["w"] for x in pa), zweit=" ".join(x["w"] for x in za),
                              qwen=" ".join(q), scores={k: round(v, 3) for k, v in sc.items()}))
    if sc[best[0]] < 0.45 or sc[best[0]] - sc[best[1]] < QWEN_MARGE:
        return None
    return best[0]


def _ausgelassen(kurz, lang):
    """Hat die kürzere Lesart Wörter AUSGELASSEN? (Bodycount: Whisper 'Ich habe es verstanden' gegen Parakeet 'Ich glaube, sie
    hat dich schon verstanden. Ich hab's' – der Mittelwert der Akustik bevorzugte die kürzere Lesart). Ja, wenn die längere
    mind. 2 Wörter mehr hat und die kürzere (klangähnlich) fast vollständig in ihr enthalten ist."""
    if len(lang) < len(kurz) + 2 or not kurz:
        return False
    k, l_ = [_n(x["w"]) for x in kurz], [_n(x["w"]) for x in lang]
    treffer, j = 0, 0
    for t in k:
        for jj in range(j, len(l_)):
            if difflib.SequenceMatcher(None, t, l_[jj]).ratio() >= 0.6:
                treffer += 1; j = jj + 1; break
    return treffer >= max(1, round(0.7 * len(k)))


def _dritt_regionen(A_, D_):
    """Für jede Whisper-Position: welche Wörter der dritten Erkennung liegen zwischen zwei sicheren Ankern?
    Anker = Wörter, die Whisper und Drittmodell gleich erkannt haben (Textausrichtung, Zeiten des Drittmodells sind grob)."""
    anker = {}
    for blk in difflib.SequenceMatcher(a=A_, b=D_, autojunk=False).get_matching_blocks():
        for k in range(blk.size):
            anker[blk.a + k] = blk.b + k

    def region(i1, i2):
        li = max((i for i in anker if i < i1), default=None)
        ri = min((i for i in anker if i >= i2), default=None)
        d1 = anker[li] + 1 if li is not None else 0
        d2 = anker[ri] if ri is not None else len(D_)
        return D_[d1:d2] if d2 >= d1 else []
    return region


def abgleich2(video, prim, zweit, protokoll=None, dritt=None):
    """Zwei unabhängige Erkennungen zusammenführen (ROVER-Prinzip mit 2 Systemen + Audio als Schiedsrichter).
    - gleich           -> quelle 'beide' (sicher), Zeit des Zweitmodells als s2 für die Zeitprüfung
    - abweichend       -> Audio (CTC) bewertet beide Lesarten RELATIV zueinander; klar besser -> diese
    - nur ein Modell   -> übernehmen, wenn Whisper-Wahrscheinlichkeit hoch oder Audio es stützt, sonst unsicher
    Erfundene Wörter gibt es nicht: jedes Wort stammt aus mindestens einem Modell, Kontext entscheidet nie allein."""
    A_, B_ = [_n(x["w"]) for x in prim], [_n(x["w"]) for x in zweit]
    sm = difflib.SequenceMatcher(a=A_, b=B_, autojunk=False)
    region = _dritt_regionen(A_, [t for t in (_n(x["w"]) for x in dritt)]) if dritt else None
    out = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        pa, za = prim[i1:i2], zweit[j1:j2]
        if op == "equal":
            for x, z in zip(pa, za):
                out.append(dict(x, quelle="beide", s2=z["s"]))
            continue
        # Dritte Stimme (Mehrheit 2 von 3): hört das Drittmodell an dieser Stelle genau eine der beiden Lesarten, gewinnt
        # diese – auch wenn ein Modell hier gar nichts gehört hat (genau dort fehlten bisher Wörter im Untertitel).
        if region is not None:
            dr = [t for t in region(i1, i2) if t]
            dj, pj, zj = "".join(dr), "".join(A_[i1:i2]), "".join(B_[j1:j2])
            wahl = None
            if pj and dj == pj and dj != zj:
                wahl, q = pa, "mehrheit-whisper"
            elif zj and dj == zj and dj != pj and not pj:
                # Parakeet + Cohere GEGEN eine Whisper-Lesart: nicht per Mehrheit (beide Conformer-Familie, gleiche Fehler –
                # Prüfstand 29.11.: 2 von 7 richtig, z. B. 'Hat er' statt 'kann er'); dann entscheidet unten das Audio
                wahl, q = za, "mehrheit-zweit"
            elif dj and pj and not zj and pj in dj:   # Parakeet hat ausgelassen, Whisper + Drittmodell haben es
                wahl, q = pa, "mehrheit-whisper"
            elif dj and zj and not pj and zj in dj:   # Whisper hat ausgelassen, Parakeet + Drittmodell haben es
                wahl, q = za, "mehrheit-zweit"
            if wahl is not None and not (q == "mehrheit-whisper" and HALLU.search(pj)):
                alt = " ".join(x["w"] for x in (za if wahl is pa else pa))
                if protokoll is not None:
                    protokoll.append(dict(op="mehrheit", whisper=" ".join(x["w"] for x in pa), zweit=" ".join(x["w"] for x in za),
                                          dritt=" ".join(dr), wahl=" ".join(x["w"] for x in wahl), quelle=q))
                for x in wahl:
                    out.append(dict(x, quelle=q, unsicher=False, alternativ=alt, dritt=" ".join(dr)))
                continue
            # Wortweise: bestätigt das Drittmodell mindestens die Hälfte der Whisper-Wörter dieser Stelle, gilt die
            # Whisper-Lesart; bestätigte Wörter sind sicher, die übrigen nur bei hoher Whisper-Wahrscheinlichkeit
            # (fuffi_kern: 'Gib mir Fuffi. Digga, wir gehen vorbei' ging bisher als ganzer Block an Parakeets 'rausweise' verloren)
            # AUS: gemessen schlechter (Prüfstand 29.11.: 87,2 % -> 80,5 %, +16 zusätzliche Wörter) – bleibt zum Nachtesten
            if False and pa and dr and not HALLU.search(pj):
                ok = set()
                for blk in difflib.SequenceMatcher(a=A_[i1:i2], b=dr, autojunk=False).get_matching_blocks():
                    ok.update(range(blk.a, blk.a + blk.size))
                if len(ok) >= max(1, (len(pa) + 1) // 2):
                    alt = " ".join(x["w"] for x in za)
                    if protokoll is not None:
                        protokoll.append(dict(op="mehrheit-wortweise", whisper=" ".join(x["w"] for x in pa), zweit=alt,
                                              dritt=" ".join(dr), bestaetigt=len(ok), von=len(pa)))
                    for k, x in enumerate(pa):
                        if k in ok:
                            out.append(dict(x, quelle="mehrheit-whisper", unsicher=False, alternativ=alt))
                        else:
                            out.append(dict(x, quelle="nur-whisper", unsicher=(x.get("p") or 0) < 0.6, alternativ=alt))
                    continue
        # Gleiche Laute, nur anders getrennt ("Polo Team" / "Poloteam"): beide Modelle haben dasselbe gehört -> sicher;
        # deutsche Rechtschreibung = zusammengeschrieben (Messung FLEURS 29.11.: Whisper trennte Komposita, 6 von 26 Fehlern)
        if pa and za and "".join(A_[i1:i2]) == "".join(B_[j1:j2]):
            if len(za) <= len(pa):
                for z in za:
                    ab = [x for x in pa if z["s"] - 0.3 <= x["s"] <= z["e"] + 0.1] or pa
                    out.append(dict(ab[0], w=z["w"], e=ab[-1]["e"], quelle="beide", s2=z["s"], p=max(x.get("p") or 0 for x in ab)))
            else:
                for x in pa:
                    out.append(dict(x, quelle="beide"))
            continue
        # Bekannte Whisper-Halluzinationen (Abspann-Floskeln aus YouTube-Trainingsdaten) nie übernehmen, wenn das
        # Zweitmodell sie nicht auch gehört hat (FLEURS 29.11.: "Vielen Dank fürs Zuschauen" an einen Satz angehängt)
        if pa and not za and HALLU.search(" ".join(A_[i1:i2])):
            if protokoll is not None:
                protokoll.append(dict(op="halluzination", whisper=" ".join(x["w"] for x in pa), wahl="", quelle="verworfen"))
            continue
        # Dritte Meinung: Qwen3-ASR hört die strittige Stelle (nur hier, eindeutige Stellen kosten nichts)
        qs = _qwen_schied(video, prim, i1, i2, pa, za, protokoll)
        if qs in ("p", "z"):
            wahl = pa if qs == "p" else za
            alt = " ".join(x["w"] for x in (za if qs == "p" else pa))
            for x in wahl:
                out.append(dict(x, quelle="qwen-whisper" if qs == "p" else "qwen-zweit", unsicher=False, alternativ=alt))
            continue
        if qs == "leer":  # nur EIN Modell hat hier etwas gehört, Qwen nicht -> Kategorie D (vermutlich erfunden)
            for x in (pa or za):
                out.append(dict(x, quelle="qwen-leer", unsicher=True, alternativ=""))
            continue
        # Auslassung: eine Lesart enthält die andere fast vollständig plus mind. 2 Wörter -> die vollständige gewinnt
        if AUSLASS_REGEL and pa and za and (_ausgelassen(pa, za) or _ausgelassen(za, pa)):
            lang, kurz = (za, pa) if len(za) > len(pa) else (pa, za)
            if protokoll is not None:
                protokoll.append(dict(op="auslassung", whisper=" ".join(x["w"] for x in pa), zweit=" ".join(x["w"] for x in za),
                                      wahl=" ".join(x["w"] for x in lang)))
            for x in lang:
                out.append(dict(x, quelle="vollstaendig-" + ("zweit" if lang is za else "whisper"), unsicher=False,
                                alternativ=" ".join(x["w"] for x in kurz)))
            continue
        ts = [x["s"] for x in pa + za] + [x["e"] for x in pa + za]
        a, b = min(ts) - 0.15, max(ts) + 0.15
        sa = akustik_score(video, pa, a, b) if pa else 0.0
        sb = akustik_score(video, za, a, b) if za else 0.0
        p_mittel = float(np.mean([x.get("p") or 0 for x in pa])) if pa else 0.0
        if pa and za:
            if sa >= sb + 0.04:
                wahl, q, uns = pa, "audio-whisper", False
            elif sb >= sa + 0.04:
                wahl, q, uns = za, "audio-zweit", False
            else:  # Audio unentschieden: Whisper nur bei hoher Wahrscheinlichkeit, sonst unsicher (KI darf wählen)
                wahl, q, uns = pa, "strittig", p_mittel < 0.7
        elif pa:  # nur Whisper hat hier etwas gehört
            wahl, q, uns = pa, "nur-whisper", not (p_mittel >= 0.6 or sa >= 0.12)
        else:  # nur das Zweitmodell (Whisper hat etwas ausgelassen)
            wahl, q, uns = za, "nur-zweit", sb < AKUSTIK_NUR_ZWEIT
        if protokoll is not None:
            protokoll.append(dict(zeit=round(a, 2), op=op, whisper=" ".join(x["w"] for x in pa), zweit=" ".join(x["w"] for x in za),
                                  akustik_w=round(sa, 3), akustik_z=round(sb, 3), p_w=round(p_mittel, 2),
                                  wahl=" ".join(x["w"] for x in wahl), quelle=q, unsicher=uns,
                                  alternativ=" ".join(x["w"] for x in (za if wahl is pa else pa))))
        alt = " ".join(x["w"] for x in (za if wahl is pa else pa))
        for x in wahl:
            out.append(dict(x, quelle=q, unsicher=uns, alternativ=alt))
    return out  # Reihenfolge = Sprechfolge aus dem Abgleich (NICHT nach Zeit sortieren: Zeiten zweier Modelle mischen sich)


def zeiten_monoton(ws):
    """Nach der Ausrichtung: Wörter ohne akustische Zeit zwischen ihre Nachbarn legen (statt der alten Modellzeit, die
    sie zwischen andere Wörter rutschen ließ). Reihenfolge bleibt die Sprechfolge."""
    n = len(ws)
    for i, w in enumerate(ws):
        if w.get("zeit_ok"):
            continue
        lo = next((ws[j]["e"] for j in range(i - 1, -1, -1) if ws[j].get("zeit_ok")), None)
        hi = next((ws[j]["s"] for j in range(i + 1, n) if ws[j].get("zeit_ok")), None)
        if lo is not None and w["s"] < lo:
            w["s"] = lo
        if hi is not None and w["s"] >= hi:
            w["s"] = max(lo if lo is not None else hi - 0.3, hi - 0.25)
        w["e"] = max(w["s"] + 0.1, min(w["e"], hi if hi is not None else w["e"]))
    for i in range(1, n):  # streng monoton
        if ws[i]["s"] < ws[i - 1]["s"]:
            ws[i]["s"] = ws[i - 1]["s"] + 0.02
            ws[i]["e"] = max(ws[i]["e"], ws[i]["s"] + 0.08)
    return ws


def erkenne(video, spannen, sprache="de", rand=2.0, protokoll=None, log=print):
    """Stufe 1-6 für die Clip-Passagen. Jede Spanne wird mit `rand` s Vorlauf/Nachlauf transkribiert (Kontext an den
    Kanten), übernommen werden nur Wörter mit Start IN der Spanne -> an Abschnittsgrenzen geht nichts verloren und
    nichts wird doppelt. Gibt (Wörter, Statistik) zurück."""
    import ausrichtung as A
    alle, st = [], dict(beide=0, abweichend=0, unsicher=0, n=0)
    for a, b in spannen:
        a0 = max(0.0, a - rand)
        x = audio_np(video, a0, b + rand)
        if len(x) < 8000:
            continue
        prim = [w for w in whisper_woerter(x, a0, sprache) if a <= w["s"] < b]
        try:
            zweit = [w for w in zweit_woerter(x, a0) if a <= w["s"] < b]
        except Exception as e:  # noqa
            log(f"Zweitmodell nicht verfügbar ({str(e)[:80]}) – nur Whisper")
            zweit = []
        try:  # dritte Stimme (Cohere) nur für Mehrheitsentscheide bei Uneinigkeit; Ausfall = wie bisher mit zwei Modellen
            dritt = [w for w in dritt_woerter(x, a0) if a - 0.5 <= w["s"] < b + 0.5] if zweit else None
        except Exception as e:  # noqa
            log(f"Drittmodell nicht verfügbar ({str(e)[:80]}) – Abgleich mit zwei Modellen")
            dritt = None
        ws = abgleich2(video, prim, zweit, protokoll, dritt=dritt) if zweit else [dict(w, quelle="nur-whisper", unsicher=(w["p"] < 0.4)) for w in prim]
        ws, _ = A.richte_aus(video, ws, a, b)
        for w in ws:  # Zeitprüfung: CTC-Zeit gegen die akustische TDT-Zeit des Zweitmodells
            # Messung 29.11. (zeit_pruefung.py, Einsätze nach Pausen): MMS-Start ~ -60 ms zum echten Einsatz, Parakeet ~ +170 ms
            # (Transducer-Verzögerung) -> Parakeet nur mit Korrektur als Ersatz, Widerspruch erst ab 0,7 s
            s2 = (w["s2"] - LAG_ZWEIT - A.VORLAUF) if w.get("s2") is not None else None
            if not w.get("zeit_ok") and s2 is not None:
                d = w["e"] - w["s"]
                w["s"], w["e"], w["zeit_ok"], w["zeit_quelle"] = round(s2, 3), round(s2 + max(0.12, min(d, 0.8)), 3), True, "zweitmodell"
            elif w.get("zeit_ok") and s2 is not None and abs(w["s"] - s2) > 0.7:
                w["zeit_ok"], w["zeit_quelle"] = False, "widerspruch"
        alle += zeiten_monoton(ws)
    alle, n_fix = plausibel(alle)
    alle = qualitaet(alle)
    st.update(n=len(alle), beide=sum(1 for w in alle if w.get("quelle") == "beide"), unsicher=sum(1 for w in alle if w.get("unsicher")),
              zeit_unsicher=sum(1 for w in alle if not w.get("zeit_ok")), korrigiert=n_fix)
    st["abweichend"] = st["n"] - st["beide"]
    return alle, st


EINZEL = ("nur-whisper", "nur-zweit", "audio-whisper", "audio-zweit", "strittig", "qwen-leer")


def qualitaet(words):
    """Qualitätskontrolle vor der Ausgabe (02.12., Auftrag Punkt 9). Ändert keinen Text, setzt nur:
    - Doppelwort: dasselbe Wort direkt hintereinander, eine Kopie nur von EINEM Modell gehört -> diese ausblenden
      (L01: 'Ausweis. Ausweis.'). Echte Wiederholungen ('zeig mal, zeig mal' – bleiben stehen) hören beide Modelle.
    - pruefen: Prüfpriorität für den Editor (strittige Stelle, nur ein Modell, Zeit unsicher) – höher = zuerst ansehen."""
    out = [dict(w) for w in words]
    for i in range(1, len(out)):
        a, b = out[i - 1], out[i]
        if _n(a["w"]) and _n(a["w"]) == _n(b["w"]) and b["s"] - a["e"] < 0.6:
            einzel = [x for x in (a, b) if x.get("quelle") in EINZEL]
            if len(einzel) == 1 and not einzel[0].get("manuell"):
                einzel[0]["unsicher"] = True
                einzel[0]["hinweis"] = "Doppelwort, nur ein Modell"
    for w in out:
        p = 0
        if w.get("quelle") in ("strittig", "audio-whisper", "audio-zweit"):
            p += 2  # Modelle uneinig, Ton hat entschieden (Prüfstand: nur 37 % richtig)
        if w.get("quelle") in ("nur-whisper", "nur-zweit"):
            p += 1
        if not w.get("zeit_ok"):
            p += 1
        if p:
            w["pruefen"] = p
    return out


def plausibel(words):
    """Stufe 6: Plausibilitätsprüfung der (ausgerichteten) Wortzeiten."""
    out, n_fix = [], 0
    for x in words:  # Sprechfolge beibehalten (Zeiten sind nach zeiten_monoton bereits monoton)
        x = dict(x)
        if LACHEN.match(x["w"]):  # Lachen/Geräusch ist kein gesprochenes Wort
            x["geraeusch"] = True; x["unsicher"] = True
        d = x["e"] - x["s"]
        if d < 0.05:  # unrealistisch kurz
            x["e"] = x["s"] + 0.12; n_fix += 1
        elif d > 1.6 and len(x["w"]) < 12:  # unrealistisch lang -> Anzeige begrenzen, Zeit unsicher
            x["e"] = x["s"] + 0.9; n_fix += 1
        if out and x["s"] < out[-1]["e"]:  # Überlappung
            if x["s"] < out[-1]["s"] + 0.05:
                x["s"] = out[-1]["s"] + 0.05; n_fix += 1
            out[-1]["e"] = max(out[-1]["s"] + 0.05, x["s"])
        out.append(x)
    return out, n_fix
