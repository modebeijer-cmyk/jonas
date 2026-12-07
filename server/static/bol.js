// De Jonas-bol: een glazen ring met twee LED-bogen en een glazen bol met een puntjes-golfvorm.
// Alles is canvas, gestuurd door één getal (niveau 0..1): jouw echte stem, of die van Jonas.
(() => {
  const cv = document.getElementById('bol'), g = cv.getContext('2d');
  let W = 0, H = 0, cx = 0, cy = 0, R = 0;
  const KOL = 35, kol = new Float32Array(KOL), BALKEN = 10;
  let balkenNiveau = 0;

  function maat() {
    const dpr = Math.min(2, window.devicePixelRatio || 1), s = cv.clientWidth || 360;
    cv.width = Math.round(s * dpr); cv.height = Math.round(s * 0.96 * dpr);
    W = cv.width; H = cv.height; cx = W / 2; cy = H * 0.46; R = W * 0.43;
  }
  window.addEventListener('resize', maat); maat();

  const hex = h => [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];
  const mix = (a, b, t) => { const A = hex(a), B = hex(b); return 'rgb(' + A.map((v, i) => Math.round(v + (B[i] - v) * t)).join(',') + ')'; };
  const bar = i => mix('#ffb62e', '#ff3fa4', i / (BALKEN - 1));     // boven oranje, onder roze

  function ring(grijs) {
    // donkere binnenkant
    let f = g.createRadialGradient(cx, cy - R * 0.25, R * 0.1, cx, cy, R);
    f.addColorStop(0, '#1b0d36'); f.addColorStop(1, '#09040f');
    g.fillStyle = f; g.beginPath(); g.arc(cx, cy, R, 0, 7); g.fill();
    // glazen rand
    const breed = R * 0.085;
    let k;
    if (g.createConicGradient) {
      k = g.createConicGradient(-Math.PI * 0.2, cx, cy);
      const c = grijs ? ['#8a8a96', '#5b5b66', '#9a9aa6', '#5b5b66', '#8a8a96'] : ['#ff8ae0', '#7b5cff', '#46d3ff', '#c76bff', '#ff8ae0'];
      c.forEach((col, i) => k.addColorStop(i / 4, col));
    } else { k = g.createLinearGradient(cx - R, cy - R, cx + R, cy + R); k.addColorStop(0, '#ff8ae0'); k.addColorStop(.5, '#46d3ff'); k.addColorStop(1, '#c76bff'); }
    g.lineWidth = breed; g.strokeStyle = k; g.globalAlpha = 0.9; g.beginPath(); g.arc(cx, cy, R - breed / 2, 0, 7); g.stroke(); g.globalAlpha = 1;
    g.lineWidth = Math.max(1, R * 0.012); g.strokeStyle = 'rgba(255,255,255,.55)'; g.beginPath(); g.arc(cx, cy, R * 0.995, 0, 7); g.stroke();
    g.strokeStyle = 'rgba(20,8,40,.8)'; g.beginPath(); g.arc(cx, cy, R - breed, 0, 7); g.stroke();
    // weerspiegeling linksboven
    g.lineWidth = R * 0.02; g.strokeStyle = 'rgba(255,255,255,.28)'; g.beginPath(); g.arc(cx, cy, R * 0.9, Math.PI * 1.08, Math.PI * 1.38); g.stroke();
  }

  function bogen(lit, grijs) {
    const r1 = R * 0.68, r2 = R * 0.89, deel = (Math.PI / 180) * 6.2, gat = (Math.PI / 180) * 1.1, start = (Math.PI / 180) * 9;
    g.lineJoin = 'round';
    for (let kant = 0; kant < 2; kant++) {
      for (let i = 0; i < BALKEN; i++) {
        const a0 = kant === 0 ? -Math.PI / 2 - start - i * deel - deel + gat : -Math.PI / 2 + start + i * deel + gat / 1;
        const a1 = a0 + deel - gat;
        const aan = i < lit;
        g.beginPath(); g.arc(cx, cy, r2, a0, a1); g.arc(cx, cy, r1, a1, a0, true); g.closePath();
        g.fillStyle = grijs ? '#555560' : bar(i);
        g.globalAlpha = aan ? 1 : 0.13;
        if (aan && !grijs) { g.shadowColor = bar(i); g.shadowBlur = R * 0.05; }
        g.fill(); g.shadowBlur = 0;
        g.lineWidth = R * 0.006; g.strokeStyle = 'rgba(255,255,255,.35)'; g.globalAlpha = aan ? 0.6 : 0.1; g.stroke();
      }
    }
    g.globalAlpha = 1;
  }

  function bol(t, st, niveau, grijs) {
    const Rs = R * 0.6;
    let f = g.createRadialGradient(cx - Rs * 0.25, cy - Rs * 0.35, Rs * 0.05, cx, cy, Rs);
    f.addColorStop(0, '#46338f'); f.addColorStop(0.55, '#1c0f40'); f.addColorStop(1, '#0c0620');
    g.fillStyle = f; g.beginPath(); g.arc(cx, cy, Rs, 0, 7); g.fill();
    // puntjes-golfvorm, binnen de bol
    g.save(); g.beginPath(); g.arc(cx, cy, Rs * 0.985, 0, 7); g.clip();
    const span = Rs * 1.78, dx = span / (KOL - 1), vstap = Rs * 0.072, dot = Rs * 0.027, maxRij = Math.floor(Rs * 0.78 / vstap);
    for (let i = 0; i < KOL; i++) {
      const u = (i - (KOL - 1) / 2) / ((KOL - 1) / 2), klok = Math.exp(-u * u * 2.4);
      const ruis = 0.5 + 0.5 * Math.sin(t * 0.0113 * (1 + i * 0.29) + i * 1.9) * Math.sin(t * 0.0071 + i * 0.83);
      let doel;
      if (st === 'denkt') doel = 0.55 * klok * (0.5 + 0.5 * Math.sin(t * 0.007 - i * 0.55));
      else if (st === 'uit') doel = 0;
      else doel = niveau * klok * (0.35 + 0.65 * Math.abs(ruis * 1.3 - 0.15));
      if (st === 'wacht' || st === 'luistert' || st === 'spreekt') doel += 0.03 * klok * (0.5 + 0.5 * Math.sin(t * 0.0025 + i * 0.6));
      kol[i] += (doel - kol[i]) * (doel > kol[i] ? 0.55 : 0.2);
      const rijen = Math.round(Math.min(1, kol[i]) * maxRij), x = cx - span / 2 + i * dx;
      for (let k = -rijen; k <= rijen; k++) {
        const y = cy + k * vstap, v = Math.abs(k) / (maxRij + 1);
        let kleur = mix(st === 'denkt' ? '#46d3ff' : '#ffa02e', st === 'denkt' ? '#a96bff' : '#ff3fb0', klok);
        if (!grijs) { if (v > 0.5) kleur = mix('#ff3fb0', '#8a5bff', (v - 0.5) * 2); } else kleur = '#6b6b78';
        g.fillStyle = kleur; g.globalAlpha = 0.45 + 0.55 * (1 - v * 0.6);
        g.beginPath(); g.arc(x, y, dot * (k === 0 ? 0.95 : 1 - v * 0.3), 0, 7); g.fill();
        if (!grijs && klok > 0.25 && Math.abs(k) < 2) { g.globalAlpha = 0.18; g.beginPath(); g.arc(x, y, dot * 2.4, 0, 7); g.fill(); }
      }
    }
    g.globalAlpha = 1; g.restore();
    // glas: rand en glans
    let r = g.createLinearGradient(cx - Rs, cy - Rs, cx + Rs, cy + Rs);
    r.addColorStop(0, grijs ? '#8a8a96' : '#ff8ae0'); r.addColorStop(0.5, grijs ? '#5b5b66' : '#6b6bff'); r.addColorStop(1, grijs ? '#8a8a96' : '#ff6ad0');
    g.lineWidth = R * 0.03; g.strokeStyle = r; g.beginPath(); g.arc(cx, cy, Rs, 0, 7); g.stroke();
    const gl = g.createLinearGradient(0, cy - Rs, 0, cy - Rs * 0.35);
    gl.addColorStop(0, 'rgba(255,255,255,.38)'); gl.addColorStop(1, 'rgba(255,255,255,0)');
    g.fillStyle = gl; g.beginPath(); g.ellipse(cx, cy - Rs * 0.62, Rs * 0.62, Rs * 0.3, 0, 0, 7); g.fill();
    g.fillStyle = 'rgba(255,255,255,.5)'; g.fillRect(cx - Rs * 0.28, cy - Rs * 0.84, Rs * 0.2, Rs * 0.05); g.fillRect(cx + Rs * 0.04, cy - Rs * 0.84, Rs * 0.22, Rs * 0.05);
  }

  function voet(niveau, grijs) {
    const y = cy + R * 1.04;
    const f = g.createRadialGradient(cx, y, 0, cx, y, R * 0.95);
    f.addColorStop(0, grijs ? 'rgba(120,120,130,.35)' : 'rgba(255,70,190,' + (0.45 + niveau * 0.4) + ')'); f.addColorStop(0.5, grijs ? 'rgba(80,80,90,.15)' : 'rgba(110,80,255,.2)'); f.addColorStop(1, 'rgba(0,0,0,0)');
    g.save(); g.translate(0, 0); g.fillStyle = f; g.beginPath(); g.ellipse(cx, y, R * 0.95, R * 0.12, 0, 0, 7); g.fill(); g.restore();
    g.fillStyle = grijs ? '#777' : '#ff7ad9'; g.globalAlpha = 0.8; g.fillRect(cx - R * 0.5, y - R * 0.012, R, R * 0.016); g.globalAlpha = 1;
  }

  // st: uit | wacht | luistert | denkt | spreekt. niveau: 0..1.
  window.Bol = {frame(t, st, niveau) {
    const grijs = st === 'uit';
    g.clearRect(0, 0, W, H);
    const gloed = g.createRadialGradient(cx, cy, R * 0.4, cx, cy, R * 1.5);
    gloed.addColorStop(0, grijs ? 'rgba(90,90,100,.0)' : 'rgba(255,70,190,' + (0.1 + niveau * 0.22) + ')'); gloed.addColorStop(1, 'rgba(0,0,0,0)');
    g.fillStyle = gloed; g.fillRect(0, 0, W, H);
    balkenNiveau += (niveau - balkenNiveau) * 0.4;
    voet(niveau, grijs); ring(grijs);
    bogen(Math.round(Math.min(1, balkenNiveau * 1.15) * BALKEN) + (st === 'denkt' ? 0 : 0), grijs);
    bol(t, st, niveau, grijs);
  }};
})();
