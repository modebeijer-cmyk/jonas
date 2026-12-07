// Live spraakherkenning: terwijl je praat gaat je stem al naar ElevenLabs (Scribe realtime),
// zodat de tekst er bijna is zodra je stopt. Dat scheelt de upload en de hele herkenning na je zin.
//
// Veilig ingebouwd: lukt de verbinding of de tekst niet binnen een seconde, dan gebruikt de pagina
// gewoon het oude pad (de hele zin als WAV naar /api/stt). Er gaat dus nooit een zin verloren.
// De sleutel blijft op de server; de browser krijgt alleen een token dat 15 minuten geldig is.
(() => {
  const Live = {aan: false, bezig: false, uit: 0};   // uit: tot wanneer we het niet opnieuw proberen
  const WACHT_MS = 1200;                             // zo lang wachten we na je laatste woord op de live tekst
  let ws = null, model = '', basis = '', wachtend = null, laatste = '', sessieTot = 0;

  function log(wat) { try { fetch('/api/meting', {method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify({fout: 'live-stt: ' + wat})}); } catch (e) {} }

  function sluitSok() {          // alleen de verbinding; of er een uiting loopt staat los
    try { ws && ws.close(); } catch (e) {}
    ws = null;
    if (wachtend) { wachtend.klaar(null); wachtend = null; }
  }

  function dicht() {
    sluitSok();
    Live.bezig = false;
  }

  async function verbind() {
    if (ws && ws.readyState === 1 && Date.now() < sessieTot) return true;
    if (Date.now() < Live.uit) return false;
    sluitSok();
    let t;
    try {
      const r = await fetch('/api/stt/token', {method: 'POST'});
      if (!r.ok) { Live.uit = Date.now() + 600000; return false; }       // geen sleutel of geen recht: tien minuten niet proberen
      t = await r.json();
    } catch (e) { Live.uit = Date.now() + 120000; return false; }
    model = t.model; basis = t.ws;
    const p = new URLSearchParams({model_id: model, language_code: t.taal || 'nld', commit_strategy: 'manual',
                                   audio_format: 'pcm_16000', no_verbatim: 'true', token: t.token, keepalive_interval_ms: '5000'});
    (t.termen || []).forEach(k => p.append('keyterms', k));
    return await new Promise(res => {
      let s;
      try { s = new WebSocket(basis + '?' + p.toString()); } catch (e) { Live.uit = Date.now() + 120000; return res(false); }
      const to = setTimeout(() => { try { s.close(); } catch (e) {} res(false); }, 3000);
      s.onopen = () => { clearTimeout(to); ws = s; sessieTot = Date.now() + (t.seconden || 900) * 1000 - 15000; res(true); };
      s.onerror = () => { clearTimeout(to); Live.uit = Date.now() + 120000; res(false); };   // netwerk of token stuk: even niet opnieuw
      s.onclose = () => { if (ws === s) { ws = null; Live.bezig = false; if (wachtend) { wachtend.klaar(null); wachtend = null; } } };
      s.onmessage = ev => {
        let m; try { m = JSON.parse(ev.data); } catch (e) { return; }
        if (m.message_type === 'partial_transcript') { laatste = m.text || laatste; Live.partieel && Live.partieel(m.text || ''); return; }
        if (m.message_type === 'committed_transcript') {
          const tekst = (m.text || '').trim();
          if (wachtend) { wachtend.klaar(tekst); wachtend = null; }
          laatste = '';
          return;
        }
        if (m.message_type && m.message_type.indexOf('error') >= 0) {
          log((m.error || m.message_type) + ' (' + model + ')');
          Live.uit = Date.now() + 600000; dicht();
        }
      };
    });
  }

  function stuurStuk(pcm, commit) {
    if (!ws || ws.readyState !== 1) return;
    let bin = '';
    const b = new Uint8Array(pcm.buffer, pcm.byteOffset, pcm.byteLength);
    for (let i = 0; i < b.length; i += 8192) bin += String.fromCharCode.apply(null, b.subarray(i, i + 8192));
    try {
      ws.send(JSON.stringify({message_type: 'input_audio_chunk', audio_base_64: btoa(bin), commit: !!commit, sample_rate: 16000}));
    } catch (e) { dicht(); }
  }

  // Een nieuwe uiting begint: verbinden (mag even duren) en het terugkijkgeheugen meesturen.
  Live.begin = async function (delen, sr) {
    if (!Live.aan || Live.bezig) return;
    Live.bezig = true;
    if (!await verbind()) { Live.bezig = false; return; }
    if (delen && delen.length) stuurStuk(Oor.naarPcm16(delen, sr), false);
  };
  Live.stuur = function (deel, sr) {
    if (!Live.aan || !Live.bezig || !ws) return;
    stuurStuk(Oor.naarPcm16([deel], sr), false);
  };
  // De uiting is afgelopen: afsluiten en kort wachten op de definitieve tekst.
  Live.eind = function () {
    if (!Live.aan || !Live.bezig || !ws) { Live.bezig = false; return null; }
    Live.bezig = false;
    stuurStuk(new Int16Array(160), true);        // laatste stukje met commit: hiermee sluit de zin
    return new Promise(res => {
      const t = setTimeout(() => { if (wachtend) { wachtend = null; res(laatste.trim() || null); } }, WACHT_MS);
      wachtend = {klaar: tekst => { clearTimeout(t); res(tekst || null); }};
    });
  };
  Live.stop = dicht;
  window.Live = Live;
})();
