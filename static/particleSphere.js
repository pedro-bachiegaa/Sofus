// A rotating "AI core" — a sphere of points (Fibonacci sphere sampling,
// evenly distributed) connected by faint lines when close in projected
// screen space. Plain Canvas2D, no WebGL: a few hundred points is cheap
// enough at 60fps without it. `setIntensity` drives both rotation speed
// and glow — the caller feeds it 0 (idle) to 1 (thinking/speaking) so the
// core visibly reacts instead of just spinning at a constant rate.
export class ParticleSphere {
  constructor(canvas, { pointCount = 170, connectionDistance = 0.32 } = {}) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.connectionDistance = connectionDistance;
    this.points = this._generatePoints(pointCount);
    this.rotationY = 0;
    this.rotationX = 0.35;
    this.intensity = 0.3;
    this._targetIntensity = 0.3;
    this.width = 0;
    this.height = 0;
  }

  _generatePoints(count) {
    const points = [];
    const goldenAngle = Math.PI * (3 - Math.sqrt(5));
    for (let i = 0; i < count; i++) {
      const y = 1 - (i / (count - 1)) * 2;
      const r = Math.sqrt(Math.max(0, 1 - y * y));
      const theta = goldenAngle * i;
      points.push({ x: Math.cos(theta) * r, y, z: Math.sin(theta) * r });
    }
    return points;
  }

  setIntensity(value) {
    this._targetIntensity = Math.min(1, Math.max(0, value));
  }

  resize() {
    const rect = this.canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    this.canvas.width = rect.width * dpr;
    this.canvas.height = rect.height * dpr;
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.width = rect.width;
    this.height = rect.height;
  }

  step(dtSeconds) {
    this.intensity += (this._targetIntensity - this.intensity) * Math.min(1, dtSeconds * 3);
    const speed = 0.12 + this.intensity * 0.45;
    this.rotationY += dtSeconds * speed;
  }

  draw() {
    const { ctx, width, height } = this;
    if (!width || !height) return;
    ctx.clearRect(0, 0, width, height);

    const cx = width / 2;
    const cy = height / 2;
    const scale = Math.min(width, height) * 0.38;

    const cosY = Math.cos(this.rotationY);
    const sinY = Math.sin(this.rotationY);
    const cosX = Math.cos(this.rotationX);
    const sinX = Math.sin(this.rotationX);

    const projected = this.points.map((p) => {
      const x = p.x * cosY - p.z * sinY;
      const zRotY = p.x * sinY + p.z * cosY;
      const y = p.y * cosX - zRotY * sinX;
      const z = p.y * sinX + zRotY * cosX;
      const perspective = 2.2 / (2.2 + z);
      return { sx: cx + x * scale * perspective, sy: cy + y * scale * perspective, perspective };
    });

    const maxDist = scale * this.connectionDistance;
    ctx.lineWidth = 1;
    for (let i = 0; i < projected.length; i++) {
      for (let j = i + 1; j < projected.length; j++) {
        const a = projected[i];
        const b = projected[j];
        const dist = Math.hypot(a.sx - b.sx, a.sy - b.sy);
        if (dist >= maxDist) continue;
        const alpha = (1 - dist / maxDist) * 0.25 * ((a.perspective + b.perspective) / 2);
        ctx.strokeStyle = `rgba(120, 200, 255, ${alpha * (0.4 + this.intensity * 0.6)})`;
        ctx.beginPath();
        ctx.moveTo(a.sx, a.sy);
        ctx.lineTo(b.sx, b.sy);
        ctx.stroke();
      }
    }

    for (const p of projected) {
      const size = 1.3 * p.perspective + this.intensity * 1.1;
      ctx.fillStyle = `rgba(180, 230, 255, ${0.5 + p.perspective * 0.5})`;
      ctx.beginPath();
      ctx.arc(p.sx, p.sy, size, 0, Math.PI * 2);
      ctx.fill();
    }

    const glowRadius = scale * (0.3 + this.intensity * 0.25);
    const gradient = ctx.createRadialGradient(cx, cy, 0, cx, cy, glowRadius);
    gradient.addColorStop(0, `rgba(100, 180, 255, ${0.15 + this.intensity * 0.25})`);
    gradient.addColorStop(1, "rgba(100, 180, 255, 0)");
    ctx.fillStyle = gradient;
    ctx.beginPath();
    ctx.arc(cx, cy, glowRadius, 0, Math.PI * 2);
    ctx.fill();
  }
}
