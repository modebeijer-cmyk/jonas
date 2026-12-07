// De Jonas-bol: een rustig instrument. Een gloeiende kern die ademt, een ring van dunne staafjes
// die jouw stem (of die van Jonas) laat zien, een haarfijne buitenring met streepjes en,
// tijdens het denken, een lichtboog met staart. Alles is canvas, gestuurd door één getal (niveau 0..1).
(() => {
  const cv = document.getElementById('bol'), g = cv.getContext('2d');
  const N = 120;                         // aantal staafjes in de ring
  const staaf = new Float32Array(N);     // huidige hoogte per staafje (0..1)
  const bron = new Float32Array(N);      // vaste "persoonlijkheid" per staafje zodat het niet synchroon beweegt
  for (let i = 0; i < N; i++) bron[i] = 0.55 + 0.45 * Math.abs(Math.sin(i * 12.9898) * Math.cos(i * 4.1414));
  let W = 0, H = 0, cx = 0, cy = 0, R = 0;

  function maat() {
    const dpr = Math.min(2, window.devicePixelRatio || 1), s = cv.clientWidth || 360;
    cv.width = Math.round(s * dpr); cv.height = Math.round(s * dpr);
    W = cv.width; H = cv.height; cx = W / 2; cy = H / 2; R = W * 0.5;
  }
  window.addEventListener('resize', maat); maat();

  // kleur per toestand: [accent, kern-licht, intensiteit van de gloed]
  const KLEUR = {
    uit:      { c: [107, 114, 128], k: [150, 156, 170], gloed: 0.10 },
    wacht:    { c: [159, 184, 216], k: [190, 208, 232], gloed: 0.30 },
    luistert: { c: [127, 212, 255], k: [200, 240, 255], gloed: 0.55 },
    denkt:    { c: [255, 196, 107], k: [255, 226, 168], gloed: 0.55 },
    spreekt:  { c: [255, 226, 168], k: [255, 244, 220], gloed: 0.75 },
  };
  let nu = { c: [159, 184, 216], k: [190, 208, 232], gloed: 0.3 };
  const lerp = (a, b, t) => a + (b - a) * t;
  const rgba = (c, a) => 'rgba(' + Math.round(c[0]) + ',' + Math.round(c[1]) + ',' + Math.round(c[2]) + ',' + a + ')';

  let draai = 0, boog = 0, vorigT = 0, adem = 0;

  function frame(t, st, niveau) {
    const dt = vorigT ? Math.min(0.1, (t - vorigT) / 1000) : 0.016; vorigT = t;
    const doel = KLEUR[st] || KLEUR.wacht;
    const f = 1 - Math.pow(0.001, dt);   // zachte overgang tussen toestanden (~1 s)
    for (let i = 0; i < 3; i++) { nu.c[i] = lerp(nu.c[i], doel.c[i], f); nu.k[i] = lerp(nu.k[i], doel.k[i], f); }
    nu.gloed = lerp(nu.gloed, doel.gloed, f);

    g.clearRect(0, 0, W, H);
    const rust = st === 'uit' ? 0.2 : 1;
    adem += dt * (st === 'denkt' ? 1.6 : st === 'uit' ? 0.5 : 0.9);
    const ademhaling = 0.5 + 0.5 * Math.sin(adem * 2);               // 0..1
    const n = Math.max(0, Math.min(1, niveau));

    // --- gloed achter alles
    const gl = R * (0.62 + 0.10 * ademhaling + 0.22 * n);
    let rg = g.createRadialGradient(cx, cy, 0, cx, cy, gl);
    rg.addColorStop(0, rgba(nu.k, 0.22 * nu.gloed + 0.25 * n));
    rg.addColorStop(0.5, rgba(nu.c, 0.08 * nu.gloed + 0.10 * n));
    rg.addColorStop(1, rgba(nu.c, 0));
    g.fillStyle = rg; g.beginPath(); g.arc(cx, cy, gl, 0, 7); g.fill();

    // --- buitenring (haarlijn) met langzaam draaiende streepjes
    draai += dt * (st === 'denkt' ? 0.5 : 0.07) * rust;
    const rBuiten = R * 0.93;
    g.lineWidth = Math.max(1, W / 480);
    g.strokeStyle = rgba(nu.c, 0.22); g.beginPath(); g.arc(cx, cy, rBuiten, 0, 7); g.stroke();
    const TICKS = 72;
    for (let i = 0; i < TICKS; i++) {
      const a = draai + (i / TICKS) * Math.PI * 2, groot = i % 6 === 0;
      const r1 = rBuiten - R * (groot ? 0.035 : 0.018), r2 = rBuiten;
      g.strokeStyle = rgba(nu.c, groot ? 0.5 : 0.2);
      g.beginPath(); g.moveTo(cx + Math.cos(a) * r1, cy + Math.sin(a) * r1); g.lineTo(cx + Math.cos(a) * r2, cy + Math.sin(a) * r2); g.stroke();
    }

    // --- denken: boog met lichtstaart
    if (st === 'denkt') {
      boog += dt * 2.4;
      const staart = 1.5, stappen = 28;
      g.lineCap = 'round';
      for (let i = 0; i < stappen; i++) {
        const a0 = boog - (i / stappen) * staart, a1 = boog - ((i + 1) / stappen) * staart;
        g.strokeStyle = rgba(nu.k, (1 - i / stappen) * 0.9); g.lineWidth = Math.max(1.5, W / 190) * (1 - i / stappen * 0.6);
        g.beginPath(); g.arc(cx, cy, rBuiten - R * 0.07, a1, a0); g.stroke();
      }
      g.lineCap = 'butt';
    }

    // --- staafjes-ring: reageren op volume, met buren die meebewegen
    const r0 = R * 0.50, maxLen = R * 0.30;
    const actief = st === 'luistert' || st === 'wacht' || st === 'spreekt';
    for (let i = 0; i < N; i++) {
      const golf = 0.5 + 0.5 * Math.sin(t / 380 + i * 0.35) * Math.sin(t / 910 - i * 0.12);
      let streef = 0.04 + (actief ? n * (0.25 + 0.75 * bron[i]) * (0.55 + 0.45 * golf) : 0);
      if (st === 'denkt') streef = 0.05 + 0.10 * (0.5 + 0.5 * Math.sin(t / 600 + i * 0.4));
      staaf[i] += (streef - staaf[i]) * (streef > staaf[i] ? 0.5 : 0.14);
    }
    g.lineWidth = Math.max(1.5, W / 230); g.lineCap = 'round';
    for (let i = 0; i < N; i++) {
      const buur = (staaf[(i + N - 1) % N] + staaf[(i + 1) % N]) / 2, h = (staaf[i] * 0.6 + buur * 0.4);
      const a = (i / N) * Math.PI * 2 - Math.PI / 2, len = R * 0.025 + h * maxLen;
      g.strokeStyle = rgba(nu.c, 0.35 + 0.65 * Math.min(1, h * 1.8));
      g.beginPath(); g.moveTo(cx + Math.cos(a) * r0, cy + Math.sin(a) * r0); g.lineTo(cx + Math.cos(a) * (r0 + len), cy + Math.sin(a) * (r0 + len)); g.stroke();
    }
    g.lineCap = 'butt';

    // --- kern: gloeiende bol die ademt en met het volume mee zwelt
    const rk = R * (0.30 + 0.015 * ademhaling + 0.07 * n);
    let kg = g.createRadialGradient(cx - rk * 0.25, cy - rk * 0.3, rk * 0.05, cx, cy, rk);
    kg.addColorStop(0, rgba(nu.k, 0.95)); kg.addColorStop(0.55, rgba(nu.c, 0.55)); kg.addColorStop(1, rgba(nu.c, 0.06));
    g.fillStyle = kg; g.beginPath(); g.arc(cx, cy, rk, 0, 7); g.fill();
    g.strokeStyle = rgba(nu.k, 0.35); g.lineWidth = Math.max(1, W / 480); g.beginPath(); g.arc(cx, cy, rk, 0, 7); g.stroke();
  }

  window.Bol = { frame };
})();
