/** The shape in the middle of a call. Its color shows who has the floor, and it moves with their voice. */

const POINTS = 90;
const LAYERS = [
  { size: 0.98, alpha: 0.2, speed: 0.5, sway: 1.5 },
  { size: 0.88, alpha: 0.36, speed: -0.75, sway: 1.1 },
  { size: 0.76, alpha: 1, speed: 0.35, sway: 0.55 },
];

const rgb = (hex) => [1, 3, 5].map((at) => parseInt(hex.slice(at, at + 2), 16));

export class Orb {
  /** `level` is asked for every frame, and returns how loud the current speaker is, from 0 to 1. */
  constructor(canvas, level) {
    this.canvas = canvas;
    this.level = level;
    this.mood = "idle";
    this.energy = 0;
    this.still = matchMedia("(prefers-reduced-motion: reduce)");
    this.colors = this.wanted();
    requestAnimationFrame((now) => this.draw(now));
  }

  wanted() {
    const style = getComputedStyle(document.documentElement);
    return ["", "-2"].map((suffix) => rgb(style.getPropertyValue(`--orb-${this.mood}${suffix}`).trim()));
  }

  draw(now) {
    requestAnimationFrame((next) => this.draw(next));
    const { canvas } = this, size = canvas.clientWidth, scale = devicePixelRatio;
    if (!size) return;
    if (canvas.width !== Math.round(size * scale)) canvas.width = canvas.height = Math.round(size * scale);
    const wanted = this.wanted(), loud = this.level();
    this.colors = this.colors.map((color, i) => color.map((part, j) => part + (wanted[i][j] - part) * 0.08));
    this.energy += (loud - this.energy) * (loud > this.energy ? 0.35 : 0.08);

    const pen = canvas.getContext("2d"), time = this.still.matches ? 0 : now / 1000;
    pen.setTransform(scale, 0, 0, scale, size * scale / 2, size * scale / 2);
    pen.clearRect(-size, -size, 2 * size, 2 * size);
    for (const layer of LAYERS) this.blob(pen, size / 2, time, layer);
    this.shine(pen, size / 2);
  }

  blob(pen, radius, time, { size, alpha, speed, sway }) {
    const breath = this.still.matches ? 0 : Math.sin(time * 1.3) * 0.012;
    const base = radius * size * (0.8 + breath + this.energy * 0.12), wave = radius * sway * (0.018 + this.energy * 0.1);
    pen.beginPath();
    for (let i = 0; i <= POINTS; i++) {
      const angle = (i / POINTS) * 2 * Math.PI, t = time * speed * 2;
      const bend = Math.sin(angle * 2 + t) * 0.5 + Math.sin(angle * 3 - t * 1.4) * 0.32 + Math.sin(angle * 5 + t * 2.1) * 0.18;
      const reach = Math.min(radius, base + wave * bend);
      pen.lineTo(Math.cos(angle) * reach, Math.sin(angle) * reach);
    }
    const [from, to] = this.colors.map((color) => `rgb(${color.map(Math.round).join(" ")} / ${alpha})`);
    const x = Math.cos(time * speed) * radius, y = Math.sin(time * speed) * radius;
    const fill = pen.createLinearGradient(-x, -y, x, y);
    fill.addColorStop(0, from);
    fill.addColorStop(1, to);
    pen.fillStyle = fill;
    pen.fill();
  }

  shine(pen, radius) {
    const light = pen.createRadialGradient(-radius * 0.25, -radius * 0.3, 0, -radius * 0.2, -radius * 0.22, radius * 0.6);
    light.addColorStop(0, "rgb(255 255 255 / .42)");
    light.addColorStop(1, "rgb(255 255 255 / 0)");
    pen.beginPath();
    pen.arc(0, 0, radius * 0.6, 0, 2 * Math.PI);
    pen.fillStyle = light;
    pen.fill();
  }
}
