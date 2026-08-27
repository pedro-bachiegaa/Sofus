// ══════════════ núcleo holográfico do Sofos (motor compartilhado) ══════
// Usado pelo widget (janela pywebview) e pela página mobile — mesma
// esfera de energia densa, só o tamanho do canvas muda. Calibrado contra
// o vídeo de referência do JARVIS (rings, faixa de circuito, faíscas,
// labaredas, aperture central) — não mexer nas contas sem motivo visual
// real. Ver a conversa que gerou isso pra entender cada camada.
//
// Uso: createSofosCore(canvasEl, tamanhoEmPx) — começa a desenhar
// sozinho (requestAnimationFrame próprio). O estado "falando" é lido via
// a custom property CSS --amp no documentElement da página que chamou
// (cada página controla a própria animação de amplitude, ver
// startAmp/stopAmp em cada main.js).
function createSofosCore(canvas, sizePx) {
  const ctx = canvas.getContext('2d');
  const DPR = Math.min(window.devicePixelRatio || 1, 2);
  const SIZE = sizePx;
  canvas.width = SIZE * DPR;
  canvas.height = SIZE * DPR;
  ctx.scale(DPR, DPR);
  const CX = SIZE / 2, CY = SIZE / 2;

  const sceneCanvas = document.createElement('canvas');
  sceneCanvas.width = SIZE * DPR;
  sceneCanvas.height = SIZE * DPR;
  const sctx = sceneCanvas.getContext('2d');
  sctx.scale(DPR, DPR);

  const textureCanvas = document.createElement('canvas');
  textureCanvas.width = SIZE * DPR;
  textureCanvas.height = SIZE * DPR;
  const tctx = textureCanvas.getContext('2d');
  tctx.scale(DPR, DPR);

  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  const SQUASH = 0.86;
  const PERSP = 3.0;

  const COLORS = { white: '240, 200, 158', hot: '224, 100, 28', mid: '198, 78, 22', dim: '158, 56, 18' };

  function randSpherePoint(phiMin = 0, phiMax = Math.PI) {
    const v = Math.random();
    const phiFull = Math.acos(2 * v - 1);
    return { theta: Math.random() * Math.PI * 2, phi: Math.min(Math.max(phiFull, phiMin), phiMax) };
  }

  const scale = SIZE / 246; // camadas calibradas pros 246px do widget — escala proporcional pra outros tamanhos

  const BAND_LAYERS = [
    { R: 44 * scale, count: 260, speed: 0.11, hue: 'hot' },
    { R: 60 * scale, count: 320, speed: -0.08, hue: 'mid' },
    { R: 76 * scale, count: 300, speed: 0.06, hue: 'mid' },
    { R: 92 * scale, count: 220, speed: -0.045, hue: 'dim' },
  ];
  let bandPoints = [];
  BAND_LAYERS.forEach((layer, li) => {
    for (let i = 0; i < layer.count; i++) {
      const { theta, phi } = randSpherePoint();
      bandPoints.push({
        li, theta, phi,
        gridBias: Math.random() < 0.72,
        dTheta: 0.09 + Math.random() * 0.08,
        dPhi: 0.09 + Math.random() * 0.08,
        sign: Math.random() < 0.5 ? 1 : -1,
        phase: Math.random() * Math.PI * 2,
        flick: 0.5 + Math.random() * 0.7,
      });
    }
  });

  const RIM_R = 104 * scale;
  const SPIKES = Array.from({ length: 46 }, () => {
    const { theta, phi } = randSpherePoint(0.6, Math.PI - 0.6);
    return {
      theta, phi, len: (2 + Math.random() * 10) * scale,
      bendTheta: (Math.random() - 0.5) * 0.4,
      phase: Math.random() * Math.PI * 2, flick: 0.6 + Math.random() * 0.8,
    };
  });

  const SPARKS = Array.from({ length: 900 }, () => {
    const { theta, phi } = randSpherePoint();
    const hot = Math.random();
    const escaped = Math.random() < 0.08;
    const R = (escaped ? RIM_R / scale + 6 + Math.random() * 34 : 8 + Math.pow(Math.random(), 1.9) * 106) * scale;
    return {
      theta, phi, R,
      hue: hot > 0.94 ? 'white' : hot > 0.5 ? 'hot' : hot > 0.18 ? 'mid' : 'dim',
      size: ((escaped ? 0.7 : 0.5) + Math.random() * 1.1) * scale,
      phase: Math.random() * Math.PI * 2,
      flick: 0.4 + Math.random() * 1.4,
      speed: (Math.random() - 0.5) * (escaped ? 0.09 : 0.05),
    };
  });

  const RIBBONS = [
    { R: 40 * scale, tiltX: 0.35, start: 0.2, sweep: 2.1, dir: 1 },
    { R: 46 * scale, tiltX: -0.5, start: 2.6, sweep: 1.7, dir: -1 },
    { R: 34 * scale, tiltX: 0.15, start: 4.0, sweep: 2.4, dir: 1 },
  ];

  const FLARES = Array.from({ length: 5 }, () => ({
    theta: Math.random() * Math.PI * 2,
    phi: Math.acos(2 * Math.random() - 1),
    reach: 1.3 + Math.random() * 0.5,
    speed: 0.15 + Math.random() * 0.25,
    phase: Math.random() * Math.PI * 2,
  }));

  const RINGS = [
    { R: 94 * scale, tiltX: 0.24, dir: 1, width: 2.6 * scale },
    { R: 112 * scale, tiltX: -0.36, dir: -1, width: 2.0 * scale },
  ];

  let rot = 0, t = 0, stateMult = 1, hotShift = 0;

  function colorFor(hue) {
    if (hotShift > 0.02) {
      const g = hue === 'dim' ? 132 - hotShift * 55 : hue === 'mid' ? 176 - hotShift * 70 : 224 - hotShift * 70;
      const b = hue === 'dim' ? 56 - hotShift * 30 : hue === 'mid' ? 74 - hotShift * 40 : 178 - hotShift * 110;
      return `255, ${Math.round(g)}, ${Math.round(Math.max(b, 20))}`;
    }
    return COLORS[hue];
  }

  function project(R, theta, phi, spin) {
    const sx = R * Math.sin(phi) * Math.cos(theta + spin);
    const sy = R * Math.cos(phi);
    const sz = R * Math.sin(phi) * Math.sin(theta + spin);
    const sc = 1 + sz / (R * PERSP || 1);
    return { x: CX + sx * sc, y: CY + sy * SQUASH * sc, depth: 0.3 + 0.7 * ((sz / R + 1) / 2) };
  }

  function ringPoint(R, tiltX, frac, spin, dir) {
    const a = frac * Math.PI * 2 + spin * dir;
    const x = R * Math.cos(a), z0 = R * Math.sin(a);
    const y1 = -z0 * Math.sin(tiltX);
    const z1 = z0 * Math.cos(tiltX);
    const sc = 1 + z1 / (R * PERSP);
    return { x: CX + x * sc, y: CY + y1 * SQUASH * sc, depth: 0.3 + 0.7 * ((z1 / R + 1) / 2) };
  }

  function drawRing(ring, spin, amp) {
    const N = 96;
    let prev = null;
    for (let i = 0; i <= N; i++) {
      const pt = ringPoint(ring.R, ring.tiltX, i / N, spin, ring.dir);
      if (prev) {
        const flicker = 0.82 + 0.18 * Math.sin(t * 1.3 + i * 0.4);
        sctx.strokeStyle = `rgba(${colorFor('hot')}, ${(pt.depth * flicker * (0.85 + amp * 0.15)).toFixed(3)})`;
        sctx.lineWidth = ring.width;
        sctx.beginPath();
        sctx.moveTo(prev.x, prev.y);
        sctx.lineTo(pt.x, pt.y);
        sctx.stroke();
      }
      prev = pt;
    }
  }

  function drawRibbon(rb, spin, amp) {
    const N = 40;
    let prev = null;
    for (let i = 0; i <= N; i++) {
      const frac = (rb.start + (i / N) * rb.sweep) / (Math.PI * 2);
      const pt = ringPoint(rb.R, rb.tiltX, frac, spin, rb.dir);
      if (prev) {
        sctx.strokeStyle = `rgba(${colorFor('hot')}, ${(pt.depth * (0.6 + amp * 0.3)).toFixed(3)})`;
        sctx.lineWidth = 2.2 * scale;
        sctx.beginPath(); sctx.moveTo(prev.x, prev.y); sctx.lineTo(pt.x, pt.y); sctx.stroke();
      }
      prev = pt;
    }
  }

  function draw() {
    t += 0.016;
    rot += 0.0022 * stateMult * (reduceMotion ? 0 : 1);

    const amp = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--amp')) || 0;

    sctx.clearRect(0, 0, SIZE, SIZE);
    sctx.globalCompositeOperation = 'lighter';

    for (const s of SPIKES) {
      const flicker = 0.4 + 0.6 * Math.max(0, Math.sin(t * s.flick + s.phase));
      const inner = project(RIM_R, s.theta, s.phi, rot * 1.02);
      const outer = project(RIM_R + s.len, s.theta + s.bendTheta, s.phi, rot * 1.02);
      sctx.strokeStyle = `rgba(${colorFor('mid')}, ${(0.5 * flicker * inner.depth).toFixed(3)})`;
      sctx.lineWidth = 0.9 * scale;
      sctx.beginPath(); sctx.moveTo(inner.x, inner.y); sctx.lineTo(outer.x, outer.y); sctx.stroke();
    }

    RINGS.forEach((ring) => drawRing(ring, rot, amp));
    RIBBONS.forEach((rb) => drawRibbon(rb, rot * 1.4, amp));

    tctx.clearRect(0, 0, SIZE, SIZE);
    tctx.globalCompositeOperation = 'lighter';

    for (const p of bandPoints) {
      const layer = BAND_LAYERS[p.li];
      const spin = rot * (1 + layer.speed);
      const flicker = 0.65 + 0.35 * Math.sin(t * p.flick + p.phase);
      const A = project(layer.R + amp * 6 * scale, p.theta, p.phi, spin);

      let theta2 = p.theta, phi2 = p.phi;
      if (p.gridBias) theta2 += p.dTheta * p.sign; else phi2 += p.dPhi * p.sign;
      phi2 = Math.min(Math.max(phi2, 0.08), Math.PI - 0.08);
      const B = project(layer.R + amp * 6 * scale, theta2, phi2, spin);

      const alpha = (0.55 + A.depth * 0.45) * flicker * (0.75 + amp * 0.25);
      tctx.strokeStyle = `rgba(${colorFor(layer.hue)}, ${alpha.toFixed(3)})`;
      tctx.lineWidth = (layer.hue === 'hot' ? 1.7 : 1.3) * scale;
      tctx.beginPath();
      tctx.moveTo(A.x, A.y);
      tctx.lineTo(B.x, B.y);
      tctx.stroke();
    }

    for (const s of SPARKS) {
      const spin = rot * (1 + s.speed);
      const flicker = 0.5 + 0.5 * Math.sin(t * s.flick + s.phase);
      const pt = project(s.R + amp * 5 * scale, s.theta, s.phi, spin);
      const alpha = (0.5 + pt.depth * 0.5) * flicker * (s.hue === 'white' ? 1 : s.hue === 'hot' ? 0.95 : s.hue === 'mid' ? 0.8 : 0.6) * (0.75 + amp * 0.25);
      tctx.fillStyle = `rgba(${colorFor(s.hue)}, ${alpha.toFixed(3)})`;
      tctx.beginPath();
      tctx.arc(pt.x, pt.y, (s.size + 0.4 * scale) * (0.7 + pt.depth * 0.3), 0, Math.PI * 2);
      tctx.fill();
    }

    for (const f of FLARES) {
      const pulse = Math.max(0, Math.sin(t * f.speed + f.phase));
      if (pulse < 0.15) continue;
      const inner = project(30 * scale, f.theta, f.phi, rot);
      const outer = project(112 * scale * f.reach * (0.7 + pulse * 0.3), f.theta, f.phi, rot);
      const grad = sctx.createLinearGradient(inner.x, inner.y, outer.x, outer.y);
      grad.addColorStop(0, `rgba(${colorFor('hot')}, ${(0.6 * pulse * inner.depth).toFixed(3)})`);
      grad.addColorStop(1, `rgba(${colorFor('mid')}, 0)`);
      sctx.strokeStyle = grad;
      sctx.lineWidth = 0.8 * scale;
      sctx.beginPath();
      sctx.moveTo(inner.x, inner.y);
      sctx.lineTo(outer.x, outer.y);
      sctx.stroke();
    }

    sctx.strokeStyle = `rgba(${colorFor('white')}, ${(0.8 + amp * 0.2).toFixed(3)})`;
    sctx.lineWidth = 1 * scale;
    [10, 16, 23].forEach((r) => {
      sctx.beginPath();
      sctx.arc(CX, CY, r * scale + amp * 3 * scale, 0, Math.PI * 2);
      sctx.stroke();
    });

    ctx.globalCompositeOperation = 'destination-out';
    ctx.fillStyle = 'rgba(0, 0, 0, 0.30)';
    ctx.fillRect(0, 0, SIZE, SIZE);

    ctx.globalCompositeOperation = 'lighter';
    ctx.filter = 'blur(3px)';
    ctx.globalAlpha = 0.8;
    ctx.drawImage(sceneCanvas, 0, 0, SIZE, SIZE);
    ctx.filter = 'none';
    ctx.globalAlpha = 1;
    ctx.drawImage(sceneCanvas, 0, 0, SIZE, SIZE);

    ctx.filter = 'blur(0.6px)';
    ctx.globalAlpha = 0.9;
    ctx.drawImage(textureCanvas, 0, 0, SIZE, SIZE);
    ctx.filter = 'none';
    ctx.globalAlpha = 1;
    ctx.drawImage(textureCanvas, 0, 0, SIZE, SIZE);

    requestAnimationFrame(draw);
  }
  requestAnimationFrame(draw);

  return {
    setStateMult(v) { stateMult = v; },
    setHotShift(v) { hotShift = v; },
  };
}

window.createSofosCore = createSofosCore;
