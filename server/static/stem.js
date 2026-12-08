// Jonas' oor: een Siri-achtige luisterlus die niet op Safari's spraakherkenning leunt.
//
// Eén doorlopende microfoonstroom (getUserMedia) blijft openstaan. Op het apparaat doet een stilte-detector
// (VAD) het werk dat bij Siri de lichte "Hey Siri"-detector doet: een terugkijkgeheugen (ring buffer) bewaart
// het laatste halve seconde, zodat het begin van een zin niet verloren gaat; zodra je praat wordt de uiting
// opgenomen, en na een korte stilte (endpointing) wordt hij als WAV naar de server gestuurd (/api/stt).
// De woordcontrole ("Jonas") gebeurt op de tekst, het gesprek-venster en het afsluiten in index.html.
(() => {
  const CFG = {
    PREROLL_MS: 650,        // zoveel geluid van vóór het spreken wordt meegenomen
    MIN_SPRAAK_MS: 320,     // korter dan dit is een klik of kuch, geen uiting
    MAX_UITING_MS: 40000,   // harde bovengrens per uiting (Mo praat graag lang door)
    STIL_WACHT_MS: 2400,    // stilte die een uiting afsluit zolang je Jonas nog moet wekken
    STIL_GESPREK_MS: 3000,  // in een lopend gesprek: Jonas reageert pas als Mo echt klaar is
    DREMPEL_MIN: 0.013,     // ondergrens voor "dit is spraak"
    DREMPEL_FACTOR: 2.6,    // spraak moet zoveel keer boven de achtergrondruis uitkomen
    BARGE_MS: 300,          // zo lang moet je boven Jonas' eigen geluid uitkomen om hem te onderbreken
  };

  const Oor = {
    level: 0,               // 0..1, voor de bol: hoe hard praat je nu
    stem: false,            // is er nu spraak
    gesprek: false,         // staat het gesprek-venster open (andere stilte-tijd)
    spreekt: false,         // praat Jonas nu (dan doet het oor aan onderbreken-detectie)
    actief: false,
    laatsteFrame: 0,
    onUiting: null,         // (wav Blob, seconden) => void
    onBarge: null,          // () => void
    onFout: null,           // (tekst) => void
  };

  let ctx = null, stream = null, bron = null, proc = null, stil = null;
  let ring = [], ringMs = 0;           // [{d: Float32Array, ms}]
  let buf = null, bufMs = 0, spraakMs = 0, laatsteStem = 0, stemFrames = 0;
  let ruis = 0, echo = 0, bargeMs = 0;

  // Zelflerende stiltetijd: begin je binnen vier seconden na een uiting opnieuw (je werd dus afgekapt),
  // dan komt er 300 ms bij (max 2 s). Na vijf nette uitingen achter elkaar gaat er weer 150 ms af.
  const EXTRA_MAX = 2000, EXTRA_STAP = 300, EXTRA_AF = 150, AFKAP_VENSTER_MS = 4000, NET_NODIG = 5;
  let laatsteEind = 0, netAchtereen = 0;
  Oor.extraMs = 0;
  try { Oor.extraMs = Math.max(0, Math.min(EXTRA_MAX, parseInt(localStorage.getItem('jonas_stil_extra') || '0', 10) || 0)); } catch (e) {}
  function bewaarExtra() { try { localStorage.setItem('jonas_stil_extra', String(Oor.extraMs)); } catch (e) {} }
  function leerAfkap(doorBarge) {
    if (doorBarge || !laatsteEind) return;
    if (performance.now() - laatsteEind < AFKAP_VENSTER_MS) {
      Oor.extraMs = Math.min(EXTRA_MAX, Oor.extraMs + EXTRA_STAP); netAchtereen = 0; bewaarExtra();
    } else if (Oor.extraMs > 0 && ++netAchtereen >= NET_NODIG) {
      Oor.extraMs = Math.max(0, Oor.extraMs - EXTRA_AF); netAchtereen = 0; bewaarExtra();
    }
  }

  function drempel() { return Math.max(CFG.DREMPEL_MIN, ruis * CFG.DREMPEL_FACTOR); }

  function frame(e) {
    const x = e.inputBuffer.getChannelData(0), n = x.length, ms = n / ctx.sampleRate * 1000, nu = performance.now();
    Oor.laatsteFrame = nu;
    let s = 0; for (let i = 0; i < n; i++) s += x[i] * x[i];
    const rms = Math.sqrt(s / n), thr = drempel(), kopie = new Float32Array(x);

    // Gelijk aan de netjes-stille uitvoer houden: niets terugspelen via de luidspreker.
    e.outputBuffer.getChannelData(0).fill(0);

    if (Oor.spreekt) {                                  // Jonas praat: alleen onderbreken-detectie
      if (buf) eind();                                  // een nog lopende opname van jou niet kwijtraken
      echo = echo === 0 ? rms : echo * 0.97 + rms * 0.03;
      const hard = rms > Math.max(0.018, echo * 2.4);
      bargeMs = hard ? bargeMs + ms : Math.max(0, bargeMs - ms * 0.5);   // korte pauzes tussen lettergrepen breken het niet af
      Oor.level = 0; Oor.stem = false;
      if (bargeMs >= CFG.BARGE_MS) {
        bargeMs = 0; echo = 0;
        Oor.spreekt = false;                           // de aanroeper stopt het afspelen
        begin(kopie, ms, true);
        Oor.onBarge && Oor.onBarge();
      } else ringAdd(kopie, ms);
      return;
    }
    echo = 0; bargeMs = 0;

    if (!buf) {                                          // wachten op spraak
      // Ruisvloer: zakt snel mee met stilte, stijgt alleen langzaam (zo went hij ook aan een ventilator of straatgeluid).
      if (ruis === 0 || rms < ruis) ruis = ruis === 0 ? rms : ruis * 0.7 + rms * 0.3;
      else ruis = Math.min(0.04, ruis + (rms - ruis) * 0.004);
      ringAdd(kopie, ms);
      stemFrames = rms > thr ? stemFrames + 1 : 0;
      Oor.stem = stemFrames > 0;
      Oor.level = Oor.stem ? Math.min(1, (rms - thr * 0.6) / 0.1) : 0;
      if (stemFrames >= 2) begin(null, 0);
      return;
    }
    // Aan het opnemen
    buf.push(kopie); bufMs += ms;
    if (window.Live && Live.aan) Live.stuur(kopie, ctx.sampleRate);   // live meesturen: de tekst is er dan vrijwel direct
    if (rms > thr * 0.7) { laatsteStem = nu; if (rms > thr) spraakMs += ms; }   // lage drempel om te blijven opnemen: zachte woordeinden
    Oor.stem = rms > thr; Oor.level = Oor.stem ? Math.min(1, (rms - thr * 0.6) / 0.1) : 0;
    const stilte = nu - laatsteStem, grens = (Oor.gesprek ? CFG.STIL_GESPREK_MS : CFG.STIL_WACHT_MS) + Oor.extraMs;
    if (stilte > grens || bufMs > CFG.MAX_UITING_MS) eind();
  }

  function ringAdd(d, ms) {
    ring.push({d, ms}); ringMs += ms;
    while (ringMs > CFG.PREROLL_MS && ring.length > 1) ringMs -= ring.shift().ms;
  }
  function begin(extra, extraMs, doorBarge) {
    leerAfkap(doorBarge);
    buf = ring.map(r => r.d); bufMs = ringMs; ring = []; ringMs = 0;
    if (extra) { buf.push(extra); bufMs += extraMs; }
    spraakMs = extraMs; laatsteStem = performance.now(); stemFrames = 0;
    if (window.Live && Live.aan) Live.begin(buf.slice(), ctx.sampleRate);
  }
  function eind() {
    const delen = buf, lengte = bufMs, spraak = spraakMs; buf = null; bufMs = 0; spraakMs = 0; stemFrames = 0; Oor.stem = false; Oor.level = 0;
    const live = (window.Live && Live.aan) ? Live.eind() : null;
    if (spraak < CFG.MIN_SPRAAK_MS) return;
    laatsteEind = performance.now();
    const wav = naarWav(delen, ctx.sampleRate);
    Oor.onUiting && Oor.onUiting(wav, lengte / 1000, live);
  }

  // 16 kHz mono PCM: wat elke spraakdienst wil, en klein genoeg om live te versturen.
  function naarPcm16(delen, sr, versterken) {
    let n = 0; delen.forEach(d => n += d.length);
    const x = new Float32Array(n); let o = 0; delen.forEach(d => { x.set(d, o); o += d.length; });
    let versterk = 1;
    if (versterken) {
      let piek = 0; for (let i = 0; i < n; i++) { const a = Math.abs(x[i]); if (a > piek) piek = a; }
      versterk = piek > 0.004 ? Math.min(8, 0.85 / piek) : 1;       // zacht gesproken zinnen luider maken voor de herkenning
    }
    const doel = 16000, ratio = sr / doel, m = Math.floor(n / ratio), pcm = new Int16Array(m);
    for (let i = 0; i < m; i++) {
      const a = Math.floor(i * ratio), b = Math.min(n, Math.floor((i + 1) * ratio)); let s = 0;
      for (let j = a; j < b; j++) s += x[j];
      const v = Math.max(-1, Math.min(1, versterk * s / Math.max(1, b - a))); pcm[i] = v < 0 ? v * 0x8000 : v * 0x7fff;
    }
    return pcm;
  }
  Oor.naarPcm16 = (delen, sr) => naarPcm16(delen, sr, false);

  // 16 kHz mono WAV: klein genoeg om snel te uploaden en door elke spraakdienst gelezen.
  function naarWav(delen, sr) {
    const pcm = naarPcm16(delen, sr, true), m = pcm.length, doel = 16000;
    const h = new DataView(new ArrayBuffer(44)), w = (p, t) => [...t].forEach((c, i) => h.setUint8(p + i, c.charCodeAt(0)));
    w(0, 'RIFF'); h.setUint32(4, 36 + m * 2, true); w(8, 'WAVEfmt '); h.setUint32(16, 16, true); h.setUint16(20, 1, true); h.setUint16(22, 1, true);
    h.setUint32(24, doel, true); h.setUint32(28, doel * 2, true); h.setUint16(32, 2, true); h.setUint16(34, 16, true); w(36, 'data'); h.setUint32(40, m * 2, true);
    return new Blob([h, pcm], {type: 'audio/wav'});
  }

  async function open() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw new Error('geen microfoon-toegang in deze weergave (https nodig)');
    stream = await navigator.mediaDevices.getUserMedia({audio: {echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1}});
    const AC = window.AudioContext || window.webkitAudioContext;
    ctx = new AC({latencyHint: 'interactive'});
    bron = ctx.createMediaStreamSource(stream);
    proc = ctx.createScriptProcessor(2048, 1, 1);
    proc.onaudioprocess = frame;
    stil = ctx.createGain(); stil.gain.value = 0;     // de processor moet aan de uitgang hangen om te draaien
    bron.connect(proc); proc.connect(stil); stil.connect(ctx.destination);
    const t = stream.getAudioTracks()[0];
    t.onended = () => { if (Oor.actief) herstart(); };
    t.onmute = () => {}; t.onunmute = () => { if (Oor.actief) ctx.resume().catch(() => {}); };
    ctx.onstatechange = () => { if (Oor.actief && ctx.state !== 'running') ctx.resume().catch(() => {}); };
    await Promise.race([ctx.resume(), new Promise(r => setTimeout(r, 1500))]);   // zonder tik blijft resume() op iOS soms hangen
    Oor.laatsteFrame = performance.now();
  }
  function sluit() {
    try { proc && (proc.onaudioprocess = null, proc.disconnect()); } catch (e) {}
    try { bron && bron.disconnect(); } catch (e) {}
    try { stream && stream.getTracks().forEach(t => { t.onended = null; t.stop(); }); } catch (e) {}
    try { ctx && ctx.close(); } catch (e) {}
    ctx = stream = bron = proc = stil = null; buf = null; ring = []; ringMs = 0; Oor.stem = false; Oor.level = 0;
  }
  async function herstart() {
    sluit();
    try { await open(); } catch (e) { Oor.onFout && Oor.onFout('mic-fout: ' + (e.name || e.message)); }
  }

  // Jonas' stem via dezelfde AudioContext als de microfoon: één audiosessie, dus de iPhone zet de microfoon niet stil of zachter.
  let spel = null, an = null;
  Oor.kanSpelen = () => !!ctx && ctx.state === 'running';
  Oor.speelt = () => !!spel;
  Oor.speel = async function (arrayBuf, geldig) {
    if (!Oor.kanSpelen()) throw new Error('geen audio-context');
    const ab = await new Promise((res, rej) => { const p = ctx.decodeAudioData(arrayBuf.slice(0), res, rej); if (p && p.catch) p.catch(rej); });
    if (geldig && !geldig()) return;                    // intussen onderbroken: niet alsnog gaan praten
    Oor.stopSpel();
    const src = ctx.createBufferSource(); src.buffer = ab;
    an = ctx.createAnalyser(); an.fftSize = 512; src.connect(an); an.connect(ctx.destination);
    return new Promise(res => {
      const mijn = {src, res}; spel = mijn;
      const klaar = () => { clearTimeout(vangnet); if (spel === mijn) spel = null; res(); };
      src.onended = klaar; src.start();
      // Vangnet: komt het einde-signaal nooit (browserfout), dan niet eeuwig "praten" en doof blijven.
      const vangnet = setTimeout(() => { if (spel === mijn) { try { src.onended = null; src.stop(); } catch (e) {} klaar(); } }, (ab.duration + 2) * 1000);
    });
  };
  Oor.stopSpel = function () { if (!spel) return; const s = spel; spel = null; try { s.src.onended = null; s.src.stop(); } catch (e) {} s.res(); };
  Oor.uitLevel = function () {
    if (!an || !spel) return 0;
    const d = new Uint8Array(an.fftSize); an.getByteTimeDomainData(d); let s = 0;
    for (let i = 0; i < d.length; i++) { const v = (d[i] - 128) / 128; s += v * v; }
    return Math.min(1, Math.sqrt(s / d.length) * 3.2);
  };
  // Korte tik-klank (zoals Siri): direct hoorbaar dat Jonas je gehoord heeft, nog voor het antwoord er is.
  Oor.ding = function (hoog) {
    if (!Oor.kanSpelen()) return;
    try {
      const o = ctx.createOscillator(), v = ctx.createGain(), t = ctx.currentTime;
      o.type = 'sine'; o.frequency.setValueAtTime(hoog ? 1175 : 880, t); o.frequency.exponentialRampToValueAtTime(hoog ? 1568 : 1175, t + 0.09);
      v.gain.setValueAtTime(0.0001, t); v.gain.exponentialRampToValueAtTime(0.18, t + 0.015); v.gain.exponentialRampToValueAtTime(0.0001, t + 0.22);
      o.connect(v); v.connect(ctx.destination); o.start(t); o.stop(t + 0.25);
    } catch (e) {}
  };
  Oor.ontgrendel = () => { try { ctx && ctx.resume(); } catch (e) {} };

  Oor.start = async function () {
    if (Oor.actief) return;
    try { await open(); Oor.actief = true; } catch (e) { sluit(); throw e; }
  };
  Oor.stop = function () { Oor.actief = false; sluit(); try { window.Live && Live.stop(); } catch (e) {} };

  // Waakhond: iOS pauzeert de microfoon bij een gesprek, een melding of het wegzetten van de app.
  setInterval(() => {
    if (!Oor.actief) return;
    if (!ctx || (stream && stream.getAudioTracks()[0].readyState !== 'live') || performance.now() - Oor.laatsteFrame > 3500) herstart();
    else if (ctx.state !== 'running') ctx.resume().catch(() => {});
  }, 2000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden && Oor.actief) herstart(); });

  window.Oor = Oor;
})();
