# -*- coding: utf-8 -*-
"""Echte WER/CER-Messung der Spracherkennung gegen menschliche Referenzen (Google FLEURS, Deutsch, Validierungs-Split,
Lizenz CC-BY-4.0). Gemessen werden: Whisper large-v3 allein, Parakeet-de allein, die Kombination (sprache.abgleich2),
und die Kombination so, wie sie im Video angezeigt wird (unsichere Wörter ausgeblendet).
WICHTIG: FLEURS ist vorgelesene Sprache (sauber, ein Sprecher) – das ist eine Obergrenze, NICHT die Genauigkeit auf
lautem Straßenmaterial. Dafür braucht es geprüfte Referenzen (asr_test/referenz.txt / Editor).
Aufruf: python tools/asr_wer_fleurs.py [anzahl=60]"""
import io, json, pathlib, random, sys, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import sprache as S  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
D = ROOT / "asr_test" / "fleurs_de"


def norm(text):
    return [t for t in (S._n(w) for w in str(text).split()) if t]


def ausrichtung_fehler(ref, hyp):
    """Levenshtein auf Wortebene -> (Ersetzungen, Auslassungen, Einfügungen)."""
    n, m = len(ref), len(hyp)
    d = [[(0, 0, 0, 0)] * (m + 1) for _ in range(n + 1)]  # (kosten, sub, del, ins)
    for i in range(1, n + 1):
        d[i][0] = (i, 0, i, 0)
    for j in range(1, m + 1):
        d[0][j] = (j, 0, 0, j)
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            if ref[i - 1] == hyp[j - 1]:
                d[i][j] = d[i - 1][j - 1]
                continue
            s, dl, ins = d[i - 1][j - 1], d[i - 1][j], d[i][j - 1]
            d[i][j] = min((s[0] + 1, s[1] + 1, s[2], s[3]), (dl[0] + 1, dl[1], dl[2] + 1, dl[3]),
                          (ins[0] + 1, ins[1], ins[2], ins[3] + 1))
    return d[n][m][1:]


def zeichen_dist(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def main(anzahl):
    import pyarrow.parquet as pq
    import soundfile as sf
    t = pq.read_table(D / "validation.parquet", columns=["id", "audio", "raw_transcription"]).to_pylist()
    random.Random(29).shuffle(t)  # feste Auswahl (reproduzierbar)
    t = t[:anzahl]
    wd = D / "wav"
    wd.mkdir(exist_ok=True)
    erg_f = D / "ergebnis.json"
    erg = json.loads(erg_f.read_text(encoding="utf-8")) if erg_f.exists() else {}
    for k, row in enumerate(t):
        key = str(row["id"]) + "_" + str(k)
        if key in erg:
            continue
        x, sr = sf.read(io.BytesIO(row["audio"]["bytes"]), dtype="float32")
        if x.ndim > 1:
            x = x.mean(axis=1)
        wav = wd / f"{key}.wav"
        sf.write(wav, x, sr)
        x16 = S.audio_np(wav, 0, len(x) / sr + 0.1)
        t0 = time.time()
        W = S.whisper_woerter(x16, 0.0)
        t1 = time.time()
        P = S.zweit_woerter(x16, 0.0)
        t2 = time.time()
        F = S.abgleich2(wav, W, P)
        t3 = time.time()
        ref = norm(row["raw_transcription"])
        hyps = {"whisper": [w["w"] for w in W], "parakeet": [w["w"] for w in P], "kombi": [w["w"] for w in F],
                "kombi_angezeigt": [w["w"] for w in F if not w.get("unsicher")]}
        r = dict(ref=" ".join(ref), dauer=round(len(x) / sr, 2), zeit=dict(whisper=round(t1 - t0, 1), parakeet=round(t2 - t1, 1),
                                                                          abgleich=round(t3 - t2, 1)))
        for name, h in hyps.items():
            hn = [y for y in (S._n(w) for w in h) if y]
            sub, dl, ins = ausrichtung_fehler(ref, hn)
            r[name] = dict(text=" ".join(hn), sub=sub, dele=dl, ins=ins, n=len(ref),
                           cer_d=zeichen_dist(" ".join(ref), " ".join(hn)), cer_n=len(" ".join(ref)))
        r["unsicher_markiert"] = sum(1 for w in F if w.get("unsicher"))
        r["roh"] = dict(whisper=W, parakeet=P, wav=str(wav))  # damit spätere Änderungen am Abgleich ohne neue Erkennung messbar sind
        erg[key] = r
        erg_f.write_text(json.dumps(erg, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{k + 1}/{len(t)} {key}: " + " | ".join(f"{n} WER {100 * (r[n]['sub'] + r[n]['dele'] + r[n]['ins']) / max(1, r[n]['n']):.0f}%"
                                                     for n in hyps), flush=True)
    bericht(erg)


def bericht(erg):
    rows = list(erg.values())
    out = [f"# WER-Messung FLEURS Deutsch ({len(rows)} Sätze, {sum(r['dauer'] for r in rows) / 60:.1f} min, "
           f"{sum(r['whisper']['n'] for r in rows)} Referenzwörter)", "",
           "Vorgelesene Sprache, ein Sprecher, sauberer Ton – eine OBERGRENZE, nicht die Genauigkeit auf Straßen-Streams.", "",
           "| System | WER | Wortgenauigkeit | ersetzt | ausgelassen | eingefügt (erfunden/zusätzlich) | CER |", "|---|---|---|---|---|---|---|"]
    for name in ("whisper", "parakeet", "kombi", "kombi_angezeigt"):
        n = sum(r[name]["n"] for r in rows)
        s, d, i = (sum(r[name][k] for r in rows) for k in ("sub", "dele", "ins"))
        cer = sum(r[name]["cer_d"] for r in rows) / max(1, sum(r[name]["cer_n"] for r in rows))
        wer = (s + d + i) / max(1, n)
        out.append(f"| {name} | {100 * wer:.1f} % | {100 * (1 - wer):.1f} % | {s} | {d} | {i} | {100 * cer:.1f} % |")
    out += ["", f"Als unsicher markiert (in der Kombination ausgeblendet): {sum(r['unsicher_markiert'] for r in rows)} Wörter",
            f"Rechenzeit gesamt: Whisper {sum(r['zeit']['whisper'] for r in rows):.0f} s, Parakeet {sum(r['zeit']['parakeet'] for r in rows):.0f} s, "
            f"Abgleich {sum(r['zeit']['abgleich'] for r in rows):.0f} s"]
    (D / "bericht.md").write_text("\n".join(out), encoding="utf-8")
    print("\n".join(out))


def neu_kombi():
    """Nur den Abgleich neu rechnen (gespeicherte Whisper-/Parakeet-Ergebnisse) – z. B. nach einer Änderung an abgleich2."""
    erg_f = D / "ergebnis.json"
    erg = json.loads(erg_f.read_text(encoding="utf-8"))
    for r in erg.values():
        if "roh" not in r:
            continue
        F = S.abgleich2(r["roh"]["wav"], r["roh"]["whisper"], r["roh"]["parakeet"])
        ref = r["ref"].split()
        for name, h in (("kombi", [w["w"] for w in F]), ("kombi_angezeigt", [w["w"] for w in F if not w.get("unsicher")])):
            hn = [y for y in (S._n(w) for w in h) if y]
            sub, dl, ins = ausrichtung_fehler(ref, hn)
            r[name] = dict(text=" ".join(hn), sub=sub, dele=dl, ins=ins, n=len(ref), cer_d=zeichen_dist(" ".join(ref), " ".join(hn)),
                           cer_n=len(" ".join(ref)))
        r["unsicher_markiert"] = sum(1 for w in F if w.get("unsicher"))
    erg_f.write_text(json.dumps(erg, ensure_ascii=False, indent=1), encoding="utf-8")
    bericht(erg)


if __name__ == "__main__":
    if "--neu-kombi" in sys.argv:
        neu_kombi()
    else:
        main(int(sys.argv[1]) if len(sys.argv) > 1 else 60)
