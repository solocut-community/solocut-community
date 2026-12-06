/* Untertitel-Editor der Schnittzentrale (29.11.2026)
   Datenquelle: <clip>.untertitel.json (Spur) – jedes Wort mit Quellzeit s/e (Sekunden des Quellvideos), an/aus, Herkunft.
   Die Clip-Zeit t ergibt sich aus den Clip-Stücken (stuecke/starts) – genau wie beim Rendern (reel.ass_events).
   Vorschau: <tag>/_roh/<clip>.mp4 (gleiche Bilder/Zeiten, ohne eingebrannte Untertitel) + Live-Overlay. */
(function () {
  "use strict";
  const E = window.UTE = { open: false };
  const q = s => document.querySelector(s);
  const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const ZENSUR = /\b(fuck\w*|shit\w*|bitch\w*|nigg\w*|fick\w*|hurensohn\w*|wichser\w*|fotze\w*)\b/gi;
  const FUELL = /^(ä+h+m*|ö+h+m*|e+h+m*|u+h+m*|u+m+|hm+|mhm)[.,!?…]*$/i;

  // ---------------------------------------------------------------- Zeit-Abbildung Quelle <-> Clip (wie reel.py)
  function src2t(s) {
    const P = E.spur.stuecke, S = E.spur.starts;
    for (let k = 0; k < P.length; k++) if (P[k][0] <= s && s < P[k][1]) return S[k] + s - P[k][0];
    return null;
  }
  function t2src(t) {
    const P = E.spur.stuecke, S = E.spur.starts;
    for (let k = 0; k < P.length; k++) { const L = P[k][1] - P[k][0]; if (S[k] <= t && t < S[k] + L + 1e-6) return P[k][0] + Math.min(t - S[k], L - 1e-3); }
    return t < 0 ? P[0][0] : P[P.length - 1][1] - 1e-3;
  }
  function stueckEnde(s) { for (const [a, b] of E.spur.stuecke) if (a <= s && s < b) return b; return s + 0.5; }
  const fps = () => E.spur.fps || 30;
  const fr = t => Math.round(t * fps());
  // Zeitangaben millisekundengenau (29.11. Master-Prompt): mm:ss.mmm in der Liste, hh:mm:ss.mmm im Zeitfeld.
  // Eingabe: 00:00:12.450 · 00:12.450 · 12.450 · 12,45 (Nachkommastellen = Sekundenbruchteile) · 12450ms · f372 (Frame)
  function tc(t, lang) { if (t == null) return "–"; const ms = Math.round(t * 1000), h = Math.floor(ms / 3600000), m = Math.floor(ms / 60000) % 60,
      s = Math.floor(ms / 1000) % 60, r = ms % 1000, p = (x, n) => String(x).padStart(n, "0");
    return (lang || h ? p(h, 2) + ":" : "") + `${p(m, 2)}:${p(s, 2)}.${p(r, 3)}`; }
  function parseTc(x) { x = String(x).trim().replace(",", ".").toLowerCase(); let m;
    if ((m = x.match(/^f(\d+)$/))) return (+m[1]) / fps();
    if ((m = x.match(/^(\d+(?:\.\d+)?)\s*ms$/))) return (+m[1]) / 1000;
    if ((m = x.match(/^(\d+):(\d+):(\d+(?:\.\d+)?)$/))) return (+m[1]) * 3600 + (+m[2]) * 60 + (+m[3]);
    if ((m = x.match(/^(\d+):(\d+(?:\.\d+)?)$/))) return (+m[1]) * 60 + (+m[2]);
    if (/^\d+(?:\.\d+)?$/.test(x)) return parseFloat(x);
    return null; }

  // ---------------------------------------------------------------- Wörter mit Clip-Zeit
  function zeilen() {
    return E.w.map(w => { const t = src2t(w.s); return Object.assign(w, { _t: t, _te: t == null ? null : t + Math.min(w.e, stueckEnde(w.s)) - w.s }); })
      .sort((a, b) => (a._t ?? 1e9) - (b._t ?? 1e9));
  }
  // Gruppierung exakt wie reel.ass_events: 1..wpg Wörter, < 11 Zeichen, Lücke < 0,25 s; Ende = min(max(e, s+0,35), nächstes)
  function gruppen() {
    const tl = zeilen().filter(w => w.an && w._t != null && w.w.trim()).map(w => ({ w: w.w.replace(/^["'„“”«»(\[]+|["'„“”«»)\].,;:…]+$/g, ""), s: w._t, e: w._te, id: w.id }))
      .filter(x => x.w);
    const G = [], wpg = E.spur.wpg || 3;
    for (let i = 0; i < tl.length;) {
      const g = [tl[i]];
      while (g.length < wpg && i + g.length < tl.length && g.reduce((n, x) => n + x.w.length, 0) < 11 && tl[i + g.length].s - g[g.length - 1].e < 0.25) g.push(tl[i + g.length]);
      const nxt = i + g.length < tl.length ? tl[i + g.length].s : E.spur.laenge;
      G.push({ g, s: g[0].s, e: Math.min(Math.max(g[g.length - 1].e, g[0].s + 0.35), nxt) });
      i += g.length;
    }
    return G;
  }
  function capY(t) { for (const [a, b, y] of E.spur.cap_y || []) if (a <= t && t < b) return y; return E.spur.cap_y_std || 1180; }
  const KW = () => new Set((E.spur.keywords || []).flatMap(k => String(k).toLowerCase().split(/\s+/)).map(t => t.replace(/\W/g, "")).filter(t => t.length >= 4 || /\d/.test(t)));
  function zensiere(w) { return w.replace(ZENSUR, s => { let i = 1; for (let k = 1; k < s.length; k++) if ("aeiouäöü".includes(s[k].toLowerCase())) { i = k; break; } return s.slice(0, i) + "*" + s.slice(i + 1); }); }

  // ---------------------------------------------------------------- Laden / Speichern / Verlauf
  E.oeffne = async function (path) {
    E.open = true; E.path = path; E.sel = new Set(); E.undo = []; E.redo = []; E.dirty = false; E.zoom = 120; E.rate = 1; E.loop = false;
    let d = q("#ute"); if (!d) { d = document.createElement("div"); d.id = "ute"; document.body.appendChild(d); }
    d.innerHTML = `<div class="ute-wait"><span class="spin"></span> Untertitel-Spur wird geladen (bei älteren Clips: wird einmalig am Audio ausgerichtet, ca. 30 s) …</div>`;
    try {
      const r = await fetch("/api/spur?path=" + encodeURIComponent(path)); const j = await r.json();
      if (j.error) throw new Error(j.error);
      E.spur = j; E.w = j.woerter.map(w => Object.assign({}, w)); E.version = j.version;
    } catch (e) { d.innerHTML = `<div class="ute-wait">⚠ ${esc(e.message)} <button class="btn sm" onclick="UTE.zu()">Schließen</button></div>`; return; }
    aufbauen();
  };
  function snap() { E.undo.push(JSON.stringify(E.w)); if (E.undo.length > 300) E.undo.shift(); E.redo = []; }
  function geaendert() { E.dirty = true; status(); clearTimeout(E._as); E._as = setTimeout(() => E.speichern(true), 2500); liste(); zeitleiste(); overlay(); }
  E.undoF = function () { if (!E.undo.length) return; E.redo.push(JSON.stringify(E.w)); E.w = JSON.parse(E.undo.pop()); geaendert(); };
  E.redoF = function () { if (!E.redo.length) return; E.undo.push(JSON.stringify(E.w)); E.w = JSON.parse(E.redo.pop()); geaendert(); };
  E.speichern = async function (auto) {
    clearTimeout(E._as);
    if (!E.dirty && auto) return true;
    const body = { path: E.path, version: E.version, geprueft: !!E.spur.geprueft,
      woerter: [...E.w].sort((a, b) => a.s - b.s).map(w => { const o = { id: w.id, w: w.w, s: w.s, e: w.e, an: w.an, quelle: w.quelle, unsicher: w.unsicher, zeit_ok: w.zeit_ok, alternativ: w.alternativ, p: w.p, hinweis: w.hinweis };
        for (const k of ["manuell_text", "manuell_neu", "manuell_zeit", "quelle_alt", "text_auto"]) if (w[k] != null && w[k] !== false) o[k] = w[k]; return o; }) };
    try {
      E._busy = true; status();
      const r = await fetch("/api/spur/speichern", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const j = await r.json(); if (j.error) throw new Error(j.error);
      E.version = j.version; E.dirty = false; E._busy = false; E._fehler = null; status();
      if (j.repariert && !auto && window.toast) toast(`Gespeichert · ${j.repariert} Wortzeit(en) automatisch korrigiert (Ende lag vor dem Start)`);
      return true;
    } catch (e) { E._busy = false; E._fehler = e.message; status(); return false; }
  };
  E.zu = async function () {
    if (E.dirty && !(await E.speichern()) && !E._zuTrotzdem) {  // kein Browser-Dialog: zweites Schließen verwirft bewusst
      E._zuTrotzdem = true; hinweis("Speichern fehlgeschlagen – nochmal schließen verwirft die Änderungen"); return; }
    E._zuTrotzdem = false;
    E.open = false; const d = q("#ute"); if (d) d.innerHTML = ""; const v = q("#ute-v"); if (v) v.pause();
  };
  E.export = async function () {
    if (!(await E.speichern())) return;
    try {
      const r = await fetch("/api/fabrik/edit", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ path: E.path }) });
      const j = await r.json(); if (j.error) throw new Error(j.error);
      E._export = "läuft"; status();
      if (window.toast) toast("Export läuft: der Clip wird mit den neuen Untertiteln gerendert …");
      const pfad = E.path, v0 = E.version, t0 = Date.now();
      const warte = async () => {  // fertig = der Render hat die Spur neu geschrieben (Version steigt)
        if (E.path !== pfad || Date.now() - t0 > 15 * 60e3) return;
        try {
          const sp = await fetch("/api/spur?path=" + encodeURIComponent(pfad)).then(r => r.json());
          if (sp && sp.version > v0) {
            E._export = "fertig"; if (window.toast) toast("Export fertig – Clip und Spur neu geladen");
            if (!E.dirty) { const t = q("#ute-v") ? q("#ute-v").currentTime : 0; await E.oeffne(pfad); E.geh(t); E._export = "fertig"; }
            status(); return;
          }
        } catch (e) { /* weiter warten */ }
        setTimeout(warte, 4000);
      };
      setTimeout(warte, 4000);
    } catch (e) { E._fehler = e.message; status(); }
  };

  // ---------------------------------------------------------------- Oberfläche
  function aufbauen() {
    const s = E.spur, d = q("#ute");
    d.innerHTML = `<div class="ute ${E.experte ? "" : "einfach"}">
     <div class="ute-top"><b>Untertitel-Editor</b><span class="dim small">${esc(E.path.split("/").pop())}</span>
      <span id="ute-st" class="tag"></span><div class="grow"></div>
      <label class="small dim x" title="Alle Wörter angehört und korrigiert – wird als Referenz für die Erkennungs-Messung verwendet"><input type="checkbox" id="ute-gp" ${s.geprueft ? "checked" : ""} onchange="UTE.spur.geprueft=this.checked;UTE.dirtyF()"> vollständig geprüft</label>
      <button class="btn sm" onclick="UTE.experteF()" title="Feinwerkzeuge ein-/ausblenden: Frame-Schritte, ms-Verschiebung, Zeitcode, Schleife, Dauer und Herkunft">${E.experte ? "Einfache Ansicht" : "Profi-Werkzeuge"}</button><button class="btn sm" onclick="UTE.undoF()" title="Rückgängig (Strg+Z)">↶</button><button class="btn sm" onclick="UTE.redoF()" title="Wiederholen (Strg+Y)">↷</button>
      <button class="btn sm" onclick="UTE.speichern()" title="Speichern (Strg+S) – speichert auch automatisch">Speichern</button>
      <button class="btn sm primary" onclick="UTE.export()" title="Clip mit diesen Untertiteln neu rendern">Exportieren</button>
      <button class="btn sm" onclick="UTE.zu()" title="Schließen (Esc)">✕</button></div>
     <div class="ute-main">
      <div class="ute-left">
       <div class="ute-vid" id="ute-vw">${s.roh ? `<video id="ute-v" src="/media/${encodeURI(s.roh)}?v=${E.version}" preload="auto"></video>`
        : `<video id="ute-v" src="/media/${encodeURI(E.path)}" preload="auto"></video><div class="ute-hint">Für diesen Clip gibt es noch keine Vorschau ohne Untertitel – nach dem ersten Export ist sie da.</div>`}
        <div id="ute-ov" class="ute-ov"></div></div>
       <div class="ute-ctl">
        <button class="btn sm x" onclick="UTE.schritt(-1)" title="1 Frame zurück (←)">◀|</button>
        <button class="btn sm" onclick="UTE.sek(-1)" title="1 s zurück (Umschalt+←)">«1s</button>
        <button class="btn sm" id="ute-pp" onclick="UTE.pp()" title="Abspielen/Pause (Leertaste)">▶</button>
        <button class="btn sm" onclick="UTE.sek(1)" title="1 s vor (Umschalt+→)">1s»</button>
        <button class="btn sm x" onclick="UTE.schritt(1)" title="1 Frame vor (→)">|▶</button>
        <input id="ute-tc" class="ute-tc x" title="Zeitposition hh:mm:ss.mmm – z. B. 00:00:12.450, 12.45, 12450ms oder f372 (Frame); Enter springt" onkeydown="if(event.key==='Enter'){UTE.geh(this.value);this.blur()}">
        <span class="dim small x" id="ute-fr"></span>
        <select id="ute-rate" onchange="UTE.tempo(this.value)" title="Wiedergabe-Tempo"><option value="1">1×</option><option value="0.5">0,5×</option><option value="0.25">0,25×</option></select>
        <button class="btn sm" onclick="UTE.anhoeren()" title="Gewähltes Wort mit 0,5 s davor und danach einmal anhören (A)">🔊 Anhören</button>
        <label class="small x" title="Gewähltes Wort mit 0,5 s Rand in Schleife abspielen (L)"><input type="checkbox" id="ute-loop" onchange="UTE.loop=this.checked"> Schleife</label>
       </div>
       <div class="ute-tools">
        <input id="ute-neu" class="ute-neu" placeholder="neues Wort …" title="Fehlendes Wort eintippen, Enter = an der Abspielposition einfügen (N)" onkeydown="if(event.key==='Enter'){UTE.neu(this.value);this.value='';this.blur()}">
        <button class="btn sm" onclick="const f=document.querySelector('#ute-neu');UTE.neu(f.value);f.value=''" title="Neues Wort an der Abspielposition (N)">+ Wort hier</button>
        <button class="btn sm" onclick="UTE.setze('s')" title="Start = Abspielposition (I)">Start ⇤ hier</button>
        <button class="btn sm" onclick="UTE.setze('e')" title="Ende = Abspielposition (O)">Ende ⇥ hier</button>
        <button class="btn sm x" onclick="UTE.schiebe(-1)" title="Auswahl 1 Frame früher (Alt+←)">⟵ 1 F</button>
        <button class="btn sm x" onclick="UTE.schiebe(1)" title="Auswahl 1 Frame später (Alt+→)">1 F ⟶</button>
        <span class="ute-ms x" title="Auswahl um genau so viele Millisekunden verschieben (negativ = früher)"><input id="ute-ms" class="ute-n" value="-50" onkeydown="if(event.key==='Enter'){UTE.schiebeMs(this.value);this.blur()}"> ms <button class="btn sm" onclick="UTE.schiebeMs(document.querySelector('#ute-ms').value)">verschieben</button></span>
        <button class="btn sm" onclick="UTE.umschalten()" title="Wort im Video anzeigen / ausblenden (H)">Ein-/Ausblenden</button>
        <button class="btn sm danger" onclick="UTE.loesche()" title="Löschen (Entf)">Löschen</button>
       </div>
       <div class="ute-help small dim">Wort anklicken = hinspringen · Text in der Liste ändern (leeren = löschen) · in der Zeitleiste Blöcke ziehen (Mitte = verschieben, Rand = Start/Ende), Mausrad = scrollen · <b>?</b> Tastenkürzel</div>
       <div id="ute-keys" class="ute-keys small" hidden>Leertaste Abspielen/Pause · ←/→ 1 Frame · Umschalt+←/→ 1 s · Alt+←/→ Auswahl 1 Frame verschieben · I/O Start/Ende auf Abspielposition · A Wort anhören (±0,5 s) · N neues Wort · H an/aus · Entf löschen · L Schleife · Strg+Z/Y Rückgängig/Wiederholen · Strg+S Speichern · +/− Zoom · Esc Schließen (speichert)</div>
      </div>
      <div class="ute-right"><div class="ute-lh"><span>#</span><span>Wort</span><span>Start</span><span>Ende</span><span class="x">Dauer</span><span>an</span><span class="x">Herkunft</span></div><div id="ute-list" class="ute-list"></div></div>
     </div>
     <div class="ute-tlbar"><span class="small dim">Zeitleiste</span><button class="btn sm" onclick="UTE.zoomF(0.7)">−</button><button class="btn sm" onclick="UTE.zoomF(1.4)">+</button><span class="small dim" id="ute-zm"></span></div>
     <div class="ute-tl" id="ute-tl"><div id="ute-tli" class="ute-tli"></div></div>
    </div>`;
    const v = q("#ute-v");
    v.addEventListener("loadedmetadata", () => { overlay(); zeitleiste(); });
    v.addEventListener("play", () => { q("#ute-pp").textContent = "❚❚"; tick(); });
    v.addEventListener("pause", () => { q("#ute-pp").textContent = "▶"; pos(); });
    v.addEventListener("seeked", pos);
    window.addEventListener("resize", overlay);
    liste(); zeitleiste(); status(); pos();
  }
  E.experte = localStorage.getItem("ute_experte") === "1";
  E.experteF = () => { E.experte = !E.experte; localStorage.setItem("ute_experte", E.experte ? "1" : "0");
    const u = q("#ute .ute"); if (u) u.classList.toggle("einfach", !E.experte);
    const b = [...document.querySelectorAll("#ute .ute-top button")].find(x => /Profi|Einfache/.test(x.textContent)); if (b) b.textContent = E.experte ? "Einfache Ansicht" : "Profi-Werkzeuge"; };
  E.dirtyF = () => { E.dirty = true; status(); clearTimeout(E._as); E._as = setTimeout(() => E.speichern(true), 2500); };
  function status() {
    const el = q("#ute-st"); if (!el) return;
    const n = E.w.length, an = E.w.filter(w => w.an).length, man = E.w.filter(w => w.quelle === "manuell" || w.manuell_neu || w.manuell_text || w.manuell_zeit).length;
    el.textContent = (E._fehler ? "⚠ " + E._fehler : E._busy ? "speichert …" : E.dirty ? "ungespeichert" : "gespeichert · v" + E.version)
      + ` · ${an}/${n} angezeigt · ${man} manuell` + (E._export ? " · Export " + E._export : "");
    el.className = "tag " + (E._fehler ? "er" : E.dirty ? "wa" : "ok");
  }
  // Liste
  function liste() {
    const L = q("#ute-list"); if (!L) return;
    const z = zeilen();
    L.innerHTML = z.map((w, i) => `<div class="ute-row ${E.sel.has(w.id) ? "sel" : ""} ${w.an ? "" : "aus"} ${w.quelle === "manuell" ? "man" : ""}" data-id="${esc(w.id)}" onclick="UTE.klick(event,'${esc(w.id)}')">
      <span class="dim">${i + 1}</span><input class="ute-w" value="${esc(w.w)}" onfocus="UTE.klick(event,'${esc(w.id)}',1)" onchange="UTE.text('${esc(w.id)}',this.value)" title="${esc([w.alternativ ? "Alternative des anderen Modells: " + w.alternativ : "", w.hinweis || ""].filter(Boolean).join(" · "))}"${w.hinweis ? ' style="border-color:#f59e0b"' : ""}>
      <input class="ute-n" value="${tc(w._t)}" onchange="UTE.zeit('${esc(w.id)}','s',this.value)" title="Start (mm:ss.mmm, millisekundengenau)">
      <input class="ute-n" value="${tc(w._te)}" onchange="UTE.zeit('${esc(w.id)}','e',this.value)" title="Ende (mm:ss.mmm, millisekundengenau)">
      <input class="ute-d x" value="${w._t == null ? "" : Math.round((w._te - w._t) * 1000)}" onchange="UTE.dauer('${esc(w.id)}',this.value)" title="Dauer in ms (Ende = Start + Dauer)">
      <input type="checkbox" ${w.an ? "checked" : ""} onclick="event.stopPropagation()" onchange="UTE.an('${esc(w.id)}',this.checked)" title="im Video anzeigen">
      <span class="small x ${w.unsicher ? "wa" : "dim"}" title="${esc(herkunftText(w))}">${esc(herkunftKurz(w))}</span></div>`).join("");
  }
  function herkunftKurz(w) { return w.manuell_neu ? "von Hand neu" : (w.manuell_text || w.quelle === "manuell") ? "Text von Hand" + (w.manuell_zeit ? " + Zeit" : "")
    : w.manuell_zeit ? "Zeit von Hand" : w.quelle === "beide" ? "2 Modelle" : w.unsicher ? "unsicher" : (w.quelle || "auto"); }
  function herkunftText(w) {
    return ({ beide: "Beide Modelle haben dieses Wort gehört", manuell: "Von Hand eingetragen/geändert", "nur-zweit": "Nur das Zweitmodell (Parakeet) hat es gehört", "nur-whisper": "Nur Whisper hat es gehört",
      strittig: "Die Modelle waren sich uneinig", "audio-whisper": "Uneinig – Audio sprach für Whisper", "audio-zweit": "Uneinig – Audio sprach für Parakeet", "ki-wahl": "Uneinig – KI hat zwischen beiden Lesarten gewählt" }[w.quelle] || "automatisch")
      + (w.text_auto && w.text_auto !== w.w ? ` · automatisch erkannt war: „${w.text_auto}“` : "") + (w.manuell_zeit ? " · Zeit von Hand angepasst" : "")
      + (w.unsicher ? " · als unsicher ausgeblendet" : "") + (w.zeit_ok === false ? " · Zeit nicht akustisch bestätigt" : "");
  }
  // Zeitleiste
  function zeitleiste() {
    const T = q("#ute-tli"); if (!T) return;
    // Länge: aus der Spur, sonst Video-Dauer, sonst letztes Wort (fehlte sie, war die Zeitleiste "NaN px" breit = nicht scrollbar)
    const v0 = q("#ute-v"), Z = E.zoom;
    const L = +E.spur.laenge || (v0 && isFinite(v0.duration) ? v0.duration : 0) || Math.max(1, ...zeilen().map(w => w._te || 0)) + 1;
    q("#ute-zm").textContent = Math.round(Z) + " px/s";
    let h = `<div class="ute-ruler" style="width:${L * Z}px">`;
    const step = Z > 200 ? 0.5 : Z > 60 ? 1 : 5;
    for (let t = 0; t <= L; t += step) h += `<span style="left:${t * Z}px">${t % 1 ? "" : tc(t).slice(0, 5)}</span>`;
    h += `</div>`;
    for (const x of E.spur.starts.slice(1)) h += `<div class="ute-cut" style="left:${x * Z}px" title="Schnitt"></div>`;
    let reihe = 0;
    for (const w of zeilen()) if (w._t != null)
      h += `<div class="ute-blk ${reihe++ % 2 ? "r2" : ""} ${E.sel.has(w.id) ? "sel" : ""} ${w.an ? "" : "aus"} ${w.quelle === "manuell" ? "man" : ""}" data-id="${esc(w.id)}" style="left:${w._t * Z}px;width:${Math.max(4, (w._te - w._t) * Z)}px" title="${esc(w.w)} ${tc(w._t)}–${tc(w._te)}"><i class="l"></i>${esc(w.w)}<i class="r"></i></div>`;
    h += `<div id="ute-ph" class="ute-ph"></div>`;
    T.style.width = (L * Z + 40) + "px"; T.innerHTML = h;
    T.onmousedown = ziehStart;
    const tl = q("#ute-tl");
    if (tl && !tl._rad) {  // Mausrad scrollt die Zeitleiste waagerecht, Strg+Rad zoomt
      tl._rad = true;
      tl.addEventListener("wheel", e => { e.preventDefault(); E._scrollHand = Date.now();
        if (e.ctrlKey) E.zoomF(e.deltaY < 0 ? 1.25 : 0.8); else tl.scrollLeft += (Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY); }, { passive: false });
      tl.addEventListener("pointerdown", e => { if (e.target === tl) E._scrollHand = Date.now(); });  // Klick auf die Scrollbar
      tl.addEventListener("scroll", () => { if (tl._prog) { tl._prog = false; return; } E._scrollHand = Date.now(); });
    }
    pos();
  }
  E.zoomF = f => { E.zoom = Math.min(1200, Math.max(20, E.zoom * f)); zeitleiste(); };
  function ziehStart(ev) {
    const b = ev.target.closest(".ute-blk"), T = q("#ute-tli"), r = T.getBoundingClientRect(), Z = E.zoom;
    if (!b) { E.geh((ev.clientX - r.left) / Z); return; }
    const id = b.dataset.id, art = ev.target.classList.contains("l") ? "s" : ev.target.classList.contains("r") ? "e" : "m";
    if (!E.sel.has(id)) { if (!(ev.ctrlKey || ev.shiftKey)) E.sel.clear(); E.sel.add(id); }
    const x0 = ev.clientX, start = E.w.filter(w => E.sel.has(w.id)).map(w => ({ w, t: src2t(w.s), d: w.e - w.s }));
    let bewegt = false;
    const mv = e => {
      const dt = Math.round((e.clientX - x0) / Z * fps()) / fps(); if (!dt && !bewegt) return;
      if (!bewegt) { snap(); bewegt = true; }
      for (const o of start) {
        if (o.t == null) continue;
        if (art === "m") { o.w.s = t2src(Math.max(0, o.t + dt)); o.w.e = o.w.s + o.d; }
        else if (art === "s") { const ns = t2src(Math.max(0, o.t + dt)); if (ns < o.w.e - 1 / fps()) o.w.s = ns; }
        else { const ne = o.w.s + Math.max(1 / fps(), o.d + dt); o.w.e = ne; }
        zeitVonHand(o.w);
      }
      zeitleiste(); overlay();
    };
    const up = () => { document.removeEventListener("mousemove", mv); document.removeEventListener("mouseup", up); if (bewegt) geaendert(); else { E.geh(src2t(E.w.find(w => w.id === id).s)); liste(); zeitleiste(); } };
    document.addEventListener("mousemove", mv); document.addEventListener("mouseup", up); ev.preventDefault();
  }
  // Overlay: echte Untertitel-Darstellung (Impact, Großbuchstaben, Kontur, Pop 80->110->100 % in 120 ms)
  function overlay() {
    const v = q("#ute-v"), o = q("#ute-ov"); if (!v || !o || !E.spur) return;
    const t = v.currentTime, sc = v.clientHeight / 1920;
    const g = gruppen().find(x => x.s <= t && t < x.e);
    if (!g) { o.innerHTML = ""; o.dataset.k = ""; return; }
    const key = g.g.map(x => x.id + x.w).join("|");
    if (o.dataset.k === key && o.dataset.sc === String(sc)) return;
    const kw = KW(); let farbig = false;
    const html = g.g.map(x => { const W = esc(zensiere(x.w).toUpperCase()); const n = x.w.toLowerCase().replace(/\W/g, "");
      if (!farbig && (kw.size ? kw.has(n) : /\d/.test(x.w))) { farbig = true; return `<span style="color:${/\d/.test(x.w) ? "#FFE600" : esc(E.spur.hl)}">${W}</span>`; } return W; }).join(" ");
    const px = (E.spur.cap_px || 96) * sc;
    o.innerHTML = `<div class="ute-cap pop" style="top:${capY(g.s) * sc}px;font-size:${px}px;-webkit-text-stroke:${Math.max(1, 8 * sc)}px #000">${html}</div>`;
    o.dataset.k = key; o.dataset.sc = String(sc);
  }
  function pos() {
    const v = q("#ute-v"); if (!v) return;
    const t = v.currentTime, ph = q("#ute-ph");
    if (ph) ph.style.left = (t * E.zoom) + "px";
    const tcEl = q("#ute-tc"); if (tcEl && document.activeElement !== tcEl) tcEl.value = tc(t, true);
    const f = q("#ute-fr"); if (f) f.textContent = `Frame ${fr(t)} · ${fps()} fps`;
    overlay();
    // beim Abspielen mitlaufen – aber nicht, wenn gerade selbst gescrollt wurde (sonst "klebt" die Scrollbar)
    if (!v.paused && Date.now() - (E._scrollHand || 0) > 2500) { const tl = q("#ute-tl"); if (tl && (t * E.zoom < tl.scrollLeft || t * E.zoom > tl.scrollLeft + tl.clientWidth - 60)) { tl._prog = true; tl.scrollLeft = t * E.zoom - 80; } }
  }
  function tick() {
    const v = q("#ute-v"); if (!v || v.paused || !E.open) return;
    if (E._bis != null && v.currentTime >= E._bis) { E._bis = null; v.pause(); pos(); return; }
    if (E.loop && E.sel.size) { const ws = E.w.filter(w => E.sel.has(w.id)); const a = Math.min(...ws.map(w => src2t(w.s))) - 0.5, b = Math.max(...ws.map(w => src2t(w.s) + w.e - w.s)) + 0.5;
      if (v.currentTime > b || v.currentTime < a - 0.05) {
        // Springen direkt aus dem Frame-Callback während der Wiedergabe blockierte Chrome (gemessen 29.11.: Video stand still)
        // -> anhalten, springen, nach dem Sprung weiter (das play-Ereignis startet tick neu)
        v.pause(); v.addEventListener("seeked", () => { if (E.loop && E.open) v.play(); }, { once: true });
        v.currentTime = Math.max(0, a); pos(); return;
      } }
    pos();
    if (v.requestVideoFrameCallback) v.requestVideoFrameCallback(tick); else requestAnimationFrame(tick);
  }
  // ---------------------------------------------------------------- Bedienung
  E.pp = () => { const v = q("#ute-v"); v.paused ? v.play() : v.pause(); };
  E.geh = t => { const v = q("#ute-v"); if (typeof t === "string") t = parseTc(t); if (t == null) return; v.currentTime = Math.max(0, Math.min(t, E.spur.laenge - 1e-3)) + 0.0005; pos(); };
  E.schritt = n => { const v = q("#ute-v"); v.pause(); E.geh((fr(v.currentTime) + n) / fps()); };
  E.sek = n => E.geh(q("#ute-v").currentTime + n);
  E.tempo = r => { E.rate = +r; q("#ute-v").playbackRate = E.rate; };
  E.klick = (ev, id, nurWahl) => {
    if (ev.ctrlKey || ev.shiftKey) { E.sel.has(id) ? E.sel.delete(id) : E.sel.add(id); }
    else { E.sel = new Set([id]); }
    const w = E.w.find(x => x.id === id); if (w && !nurWahl) E.geh(src2t(w.s));
    // Klick in ein Eingabefeld der Liste: NICHT neu zeichnen (sonst wird das Feld zerstört, in das gerade getippt wird)
    if (ev.target && ev.target.tagName === "INPUT" && ev.target.closest && ev.target.closest(".ute-row")) {
      document.querySelectorAll(".ute-row").forEach(r => r.classList.toggle("sel", E.sel.has(r.dataset.id)));
    } else liste();
    zeitleiste();
  };
  function gewaehlt() { return E.w.filter(w => E.sel.has(w.id)); }
  // Herkunft getrennt festhalten (automatisch / Text von Hand / von Hand neu / Zeit von Hand) – manuelle Wörter haben beim
  // nächsten automatischen Lauf Vorrang (reel.schreibe_spur übernimmt sie unverändert)
  function zeitVonHand(w) { w.zeit_ok = true; w.manuell_zeit = true; if (w.quelle !== "manuell") w.quelle_alt = w.quelle_alt || w.quelle; }
  const R3 = x => Math.round(x * 1000) / 1000;
  E.text = (id, v) => { const w = E.w.find(x => x.id === id); v = v.trim(); if (!w || v === w.w) return; snap();
    if (!v) { E.w = E.w.filter(x => x.id !== id); E.sel.delete(id); }
    else { if (!w.manuell_neu && w.text_auto == null) w.text_auto = w.w; if (w.quelle !== "manuell") w.quelle_alt = w.quelle_alt || w.quelle;
      w.w = v; w.quelle = "manuell"; w.manuell_text = true; w.an = true; w.unsicher = false; } geaendert(); };
  E.an = (id, an) => { const w = E.w.find(x => x.id === id); if (!w) return; snap(); w.an = an; geaendert(); };
  E.zeit = (id, k, val) => { const w = E.w.find(x => x.id === id); const t = parseTc(val); if (!w || t == null) return liste(); snap();
    if (k === "s") { const d = w.e - w.s, ns = t2src(t); w.s = R3(ns); if (w.e <= w.s) w.e = R3(w.s + Math.max(d, 0.001)); }
    else { const ne = R3(w.s + (t - src2t(w.s))); if (ne > w.s) w.e = ne; }
    zeitVonHand(w); geaendert(); };
  E.dauer = (id, val) => { const w = E.w.find(x => x.id === id), d = parseFloat(String(val).replace(",", ".")); if (!w || !(d >= 1)) return liste(); snap();
    w.e = R3(w.s + d / 1000); zeitVonHand(w); geaendert(); };
  E.setze = k => { const ws = gewaehlt(); if (!ws.length) return hinweis("Erst ein Wort auswählen"); const t = q("#ute-v").currentTime; snap();
    for (const w of ws) { if (k === "s") { const ns = t2src(t); if (ns < w.e) w.s = ns; else { const d = w.e - w.s; w.s = ns; w.e = ns + d; } } else { const ne = w.s + (t - src2t(w.s)); if (ne > w.s) w.e = ne; } zeitVonHand(w); }
    geaendert(); };
  E.schiebe = n => { const ws = gewaehlt(); if (!ws.length) return; snap(); for (const w of ws) { const t = src2t(w.s) + n / fps(), d = w.e - w.s; w.s = t2src(Math.max(0, t)); w.e = w.s + d; zeitVonHand(w); } geaendert(); };
  E.schiebeMs = val => { const ms = parseFloat(String(val).replace(",", ".")); const ws = gewaehlt(); if (!ws.length) return hinweis("Erst Wörter auswählen (Strg+Klick = mehrere)");
    if (!ms) return; snap(); for (const w of ws) { const d = w.e - w.s; w.s = R3(Math.max(0, w.s + ms / 1000)); w.e = R3(w.s + d); zeitVonHand(w); } geaendert(); };
  // Anhören: gewählte Wörter mit 0,5 s davor/danach einmal abspielen, dann anhalten
  E.anhoeren = () => { const ws = gewaehlt().filter(w => src2t(w.s) != null); if (!ws.length) return hinweis("Erst ein Wort auswählen");
    const v = q("#ute-v"), a = Math.max(0, Math.min(...ws.map(w => src2t(w.s))) - 0.5), b = Math.max(...ws.map(w => src2t(w.s) + w.e - w.s)) + 0.5;
    // eigener 15-ms-Takt statt nur Frame-Callback: unter Last kamen die Frame-Callbacks zu spät (gemessen 0,9 s zu weit)
    E._bis = b; clearInterval(E._bisT); v.pause();
    v.addEventListener("seeked", () => { v.play(); E._bisT = setInterval(() => {
      if (E._bis == null || v.paused) { clearInterval(E._bisT); return; }
      if (v.currentTime >= E._bis) { E._bis = null; clearInterval(E._bisT); v.pause(); pos(); } }, 15); }, { once: true });
    v.currentTime = a; };
  E.umschalten = () => { const ws = gewaehlt(); if (!ws.length) return; snap(); const an = !ws.every(w => w.an); for (const w of ws) w.an = an; geaendert(); };
  E.loesche = () => { const ws = gewaehlt(); if (!ws.length) return; snap(); E.w = E.w.filter(w => !E.sel.has(w.id)); E.sel.clear(); geaendert(); };
  E.neu = (text) => {
    if (!text || !String(text).trim()) { const f = q("#ute-neu"); if (f) f.focus(); return hinweis("Wort eintippen und Enter drücken – es wird an der Abspielposition eingefügt"); }
    const t = q("#ute-v").currentTime, s = t2src(t);
    const nach = zeilen().find(w => w._t != null && w._t > t + 0.02);
    const e = Math.min(s + 0.3, nach ? s + Math.max(1 / fps(), nach._t - t) : s + 0.3, stueckEnde(s) - 1e-3);
    text = String(text);
    snap(); let n = 0; while (E.w.some(w => w.id === "m" + n)) n++;
    const neu = { id: "m" + n, w: text.trim(), s, e: Math.max(e, s + 1 / fps()), an: true, quelle: "manuell", unsicher: false, zeit_ok: true, manuell_neu: true };
    E.w.push(neu); E.sel = new Set([neu.id]); geaendert();
  };
  function hinweis(t) { if (window.toast) toast(t); }
  function tippt() { const a = document.activeElement; return a && (a.tagName === "INPUT" && a.type !== "checkbox" || a.tagName === "TEXTAREA" || a.tagName === "SELECT"); }
  document.addEventListener("keydown", e => {
    if (!E.open || !E.spur) return;
    const k = e.key, strg = e.ctrlKey || e.metaKey;
    if (strg && k.toLowerCase() === "s") { e.preventDefault(); e.stopImmediatePropagation(); E.speichern(); return; }
    if (k === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); if (tippt()) document.activeElement.blur(); else E.zu(); return; }
    if (tippt()) { e.stopImmediatePropagation(); return; }
    e.stopImmediatePropagation();
    if (strg && k.toLowerCase() === "z") { e.preventDefault(); e.shiftKey ? E.redoF() : E.undoF(); }
    else if (strg && k.toLowerCase() === "y") { e.preventDefault(); E.redoF(); }
    else if (k === " ") { e.preventDefault(); E.pp(); }
    else if (k === "ArrowLeft" || k === "ArrowRight") { e.preventDefault(); const d = k === "ArrowLeft" ? -1 : 1; e.altKey ? E.schiebe(d) : e.shiftKey ? E.sek(d) : E.schritt(d); }
    else if (k.toLowerCase() === "i") E.setze("s");
    else if (k.toLowerCase() === "o") E.setze("e");
    else if (k.toLowerCase() === "n") { e.preventDefault(); const f = q("#ute-neu"); if (f) f.focus(); }
    else if (k.toLowerCase() === "h") E.umschalten();
    else if (k.toLowerCase() === "a") E.anhoeren();
    else if (k.toLowerCase() === "l") { E.loop = !E.loop; const c = q("#ute-loop"); if (c) c.checked = E.loop; }
    else if (k === "Delete" || k === "Backspace") { e.preventDefault(); E.loesche(); }
    else if (k === "+") E.zoomF(1.4); else if (k === "-") E.zoomF(0.7);
    else if (k === "?") { const h = q("#ute-keys"); if (h) h.hidden = !h.hidden; }
  }, true);
  window.addEventListener("beforeunload", e => { if (E.open && E.dirty) { E.speichern(); e.preventDefault(); e.returnValue = ""; } });
  // Test-Schnittstelle (für automatische Tests): reine Daten-Funktionen
  E._intern = { src2t, t2src, gruppen, zeilen, tc, parseTc };
})();
