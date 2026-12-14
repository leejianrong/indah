// encoder-block: one transformer encoder block as a flow chart (ADR-0056, IND-322). The token vector
// enters at the top and runs down through the layers (norm, attention, add, norm, MLP, add); the
// residual connections are the arcs on the right that carry it around a sub-layer and join at the add.
// Play sends a pulse through the real structure: the main pulse goes down the column while a second
// pulse takes each residual arc and arrives at its add at the same moment. An optional head at the
// bottom shows the class scores as bars. The animation is browser-only (nothing is sent), and
// prefers-reduced-motion turns Play into a jump to the end. Props are data, drawn with fillText, the
// stylesheet is adopted, so this runs under csp="strict".
const sheet = new CSSStyleSheet();
sheet.replaceSync(`
:host { display: block; font-family: var(--font-body, system-ui); color: var(--text, #222); }
.scroll { overflow: auto; border: 1px solid var(--outline, #ccc); border-radius: var(--radius, 6px);
  background: var(--surface, #fff); }
canvas { display: block; }
canvas:focus-visible { outline: 2px solid var(--primary, #4f46e5); outline-offset: -2px; }
.transport { display: flex; align-items: center; gap: 10px; margin-top: 6px; }
.transport button { font: inherit; color: inherit; cursor: pointer; padding: 4px 12px;
  border: 1px solid var(--outline, #ccc); border-radius: var(--radius, 6px);
  background: var(--surface, #fff); }
.transport button:focus-visible { outline: 2px solid var(--primary, #4f46e5); outline-offset: 1px; }
.transport input[type="range"] { flex: 1; accent-color: var(--primary, #4f46e5); }
.transport select { font: inherit; color: inherit; background: var(--surface, #fff);
  border: 1px solid var(--outline, #ccc); border-radius: var(--radius, 6px); padding: 3px 6px; }
.status { color: var(--muted, #666); font-family: var(--font-mono, monospace); font-size: 12px;
  margin-top: 6px; min-height: 1.3em; }
`);

const COLORS = {
  input: "#6b7280", norm: "#64748b", attn: "#4f46e5", mlp: "#0d9488",
  add: "#d97706", head: "#be185d", other: "#7c3aed",
};
const PAD = 20;
const BOX_W = 210;
const BOX_H = 34;
const GAP = 30;
const ARC_X = 70;          // how far right of the column the residual arcs bulge
const STEP_MS = 650;       // one layer takes this long at 1x
const HEAD_BAR = 150;      // the longest class-score bar

export default class EncoderBlock extends HTMLElement {
  // Pure geometry: box positions and the path of every residual arc. No DOM.
  static layout(nodes, arcs, scoreCount = 0) {
    const x = PAD + 30;
    const boxes = nodes.map((_, i) => ({ x, y: PAD + i * (BOX_H + GAP), w: BOX_W, h: BOX_H }));
    const right = x + BOX_W;
    const paths = arcs.map(([from, to]) => {
      const a = boxes[from], b = boxes[to];
      const lift = ARC_X + 8 * (to - from);
      return {
        from, to,
        start: { x: right, y: a.y + a.h / 2 },
        c1: { x: right + lift, y: a.y + a.h / 2 },
        c2: { x: right + lift, y: b.y + b.h / 2 },
        end: { x: right, y: b.y + b.h / 2 },
      };
    });
    const last = boxes[boxes.length - 1];
    const headY = last ? last.y + last.h + GAP : PAD;
    const height = headY + (scoreCount ? scoreCount * 22 + 30 : 0) + PAD;
    const width = right + ARC_X + 8 * Math.max(1, ...arcs.map(([f, t]) => t - f)) + PAD + 40;
    return { boxes, paths, headY, height, width };
  }

  static bezier(p, t) {
    const u = 1 - t;
    const mix = (a, b, c, d) => u * u * u * a + 3 * u * u * t * b + 3 * u * t * t * c + t * t * t * d;
    return { x: mix(p.start.x, p.c1.x, p.c2.x, p.end.x), y: mix(p.start.y, p.c1.y, p.c2.y, p.end.y) };
  }

  constructor() {
    super();
    this._nodes = [];
    this._arcs = [];
    this._scores = [];
    this._selected = null;
    this._time = Infinity;      // in layer steps; Infinity: the pulse has passed everywhere
    this._playing = false;
    this._frame = 0;
    this._last = 0;
    this.attachShadow({ mode: "open" }).adoptedStyleSheets = [sheet];
    this._scroll = document.createElement("div");
    this._scroll.className = "scroll";
    this._canvas = document.createElement("canvas");
    this._canvas.tabIndex = 0;
    this._canvas.setAttribute("role", "img");
    this._scroll.append(this._canvas);
    this._status = document.createElement("div");
    this._status.className = "status";
    this._status.setAttribute("role", "status");
    this._transport = this._buildTransport();
    this.shadowRoot.append(this._scroll, this._transport, this._status);
    this._canvas.addEventListener("click", (e) => this._onClick(e));
    this._canvas.addEventListener("keydown", (e) => this._onKey(e));
  }

  set nodes(value) { this._nodes = Array.isArray(value) ? value : []; this._syncTransport(); this._draw(); }
  set arcs(value) {
    this._arcs = Array.isArray(value)
      ? value.filter((a) => Array.isArray(a) && a.length === 2 && Number.isInteger(a[0]) && Number.isInteger(a[1]))
      : [];
    this._draw();
  }
  set scores(value) { this._scores = Array.isArray(value) ? value : []; this._draw(); }
  set summary(value) { this._canvas.setAttribute("aria-label", String(value)); }
  set selected(value) {
    this._selected = Number.isInteger(value) ? value : null;
    this._announce();
    this._draw();
  }

  connectedCallback() { this._draw(); }
  disconnectedCallback() { cancelAnimationFrame(this._frame); this._playing = false; }

  // ---- transport (browser only: no events) ----
  _buildTransport() {
    const bar = document.createElement("div");
    bar.className = "transport";
    this._play = document.createElement("button");
    this._play.addEventListener("click", () => (this._playing ? this._pause() : this._start()));
    this._scrub = document.createElement("input");
    this._scrub.type = "range";
    this._scrub.min = "0";
    this._scrub.step = "1";
    this._scrub.setAttribute("aria-label", "Layer the pulse has reached");
    this._scrub.addEventListener("input", () => {
      const v = Number(this._scrub.value);  // read first: pausing re-syncs the slider
      this._pause();
      this._time = v >= this._last_index() ? Infinity : v;
      this._announceReached();
      this._draw();
    });
    this._speed = document.createElement("select");
    this._speed.setAttribute("aria-label", "Speed");
    for (const x of [0.5, 1, 2, 4]) {
      const option = document.createElement("option");
      option.value = String(x);
      option.textContent = `${x}x`;
      if (x === 1) option.selected = true;
      this._speed.append(option);
    }
    bar.append(this._play, this._scrub, this._speed);
    this._syncTransport();
    return bar;
  }

  _last_index() { return Math.max(0, this._nodes.length - 1); }
  _reduced() { return window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches; }

  _start() {
    if (this._reduced()) {  // no animation: the pulse has been everywhere, the scrubber still works
      this._time = Infinity;
      this._announceReached();
      this._syncTransport();
      this._draw();
      return;
    }
    this._time = 0;
    this._playing = true;
    this._last = performance.now();
    const tick = (now) => {
      if (!this._playing) return;
      this._time += ((now - this._last) / STEP_MS) * Number(this._speed.value);
      this._last = now;
      if (this._time >= this._last_index()) { this._time = Infinity; this._playing = false; this._announceReached(); }
      this._draw();
      this._syncTransport();
      if (this._playing) this._frame = requestAnimationFrame(tick);
    };
    this._frame = requestAnimationFrame(tick);
    this._syncTransport();
  }

  _pause() {
    cancelAnimationFrame(this._frame);
    this._playing = false;
    this._syncTransport();
  }

  _reached() { return Number.isFinite(this._time) ? Math.floor(this._time) : this._last_index(); }

  _syncTransport() {
    this._play.textContent = this._playing ? "Pause" : "Play";
    this._scrub.max = String(this._last_index());
    this._scrub.value = String(this._reached());
    this._scrub.setAttribute("aria-valuetext", this._nodes[this._reached()]?.name ?? "");
  }

  _announceReached() {
    const node = this._nodes[this._reached()];
    if (node) this._status.textContent = `The pulse has reached ${node.name}`;
  }

  // ---- selection ----
  _select(index) {
    this._selected = Math.max(0, Math.min(this._last_index(), index));  // optimistic
    this._announce();
    this._draw();
    this.dispatchEvent(new CustomEvent("select", { detail: { index: this._selected } }));
  }

  _announce() {
    const node = this._nodes[this._selected];
    if (node) this._status.textContent = `${node.name} (${node.kind})`;
  }

  _onClick(event) {
    const rect = this._canvas.getBoundingClientRect();
    const x = event.clientX - rect.left, y = event.clientY - rect.top;
    const { boxes } = EncoderBlock.layout(this._nodes, this._arcs, this._scores.length);
    const index = boxes.findIndex((b) => x >= b.x && x <= b.x + b.w && y >= b.y && y <= b.y + b.h);
    if (index >= 0) this._select(index);
  }

  _onKey(event) {
    const now = this._selected ?? -1;
    const next = { ArrowDown: now + 1, ArrowRight: now + 1, ArrowUp: now - 1, ArrowLeft: now - 1, Home: 0, End: this._last_index() }[event.key];
    if (next === undefined || this._nodes.length === 0) return;
    event.preventDefault();
    this._select(next);
  }

  // ---- drawing ----
  _draw() {
    const canvas = this._canvas;
    const g = EncoderBlock.layout(this._nodes, this._arcs, this._scores.length);
    const width = Math.max(g.width, 360), height = Math.max(g.height, 120);
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(height * dpr);
    canvas.style.width = `${width}px`;   // a CSSOM write, allowed under style-src-attr
    canvas.style.height = `${height}px`;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);
    const css = getComputedStyle(this);
    const ink = css.getPropertyValue("--text").trim() || "#222";
    const muted = css.getPropertyValue("--muted").trim() || "#666";
    const primary = css.getPropertyValue("--primary").trim() || "#4f46e5";
    const body = css.getPropertyValue("--font-body").trim() || "sans-serif";
    const mono = css.getPropertyValue("--font-mono").trim() || "monospace";
    const reached = this._time;
    const lit = (i) => i <= (Number.isFinite(reached) ? reached : Infinity);

    // the main flow: arrows between boxes
    ctx.lineWidth = 1.5;
    ctx.strokeStyle = muted;
    g.boxes.forEach((b, i) => {
      const next = g.boxes[i + 1];
      if (!next) return;
      const x = b.x + b.w / 2;
      ctx.beginPath();
      ctx.moveTo(x, b.y + b.h); ctx.lineTo(x, next.y - 2);
      ctx.moveTo(x - 4, next.y - 7); ctx.lineTo(x, next.y - 2); ctx.lineTo(x + 4, next.y - 7);
      ctx.stroke();
    });
    // the residual arcs
    g.paths.forEach((p) => {
      const on = lit(p.to);
      ctx.strokeStyle = on ? "#be185d" : muted;
      ctx.globalAlpha = on ? 0.95 : 0.55;
      ctx.lineWidth = on ? 2.5 : 1.5;
      ctx.setLineDash(on ? [] : [5, 4]);
      ctx.beginPath();
      ctx.moveTo(p.start.x, p.start.y);
      ctx.bezierCurveTo(p.c1.x, p.c1.y, p.c2.x, p.c2.y, p.end.x, p.end.y);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.globalAlpha = 1;
      ctx.fillStyle = on ? "#be185d" : muted;
      ctx.beginPath();  // the arrowhead where the arc joins the add
      ctx.moveTo(p.end.x, p.end.y); ctx.lineTo(p.end.x + 8, p.end.y - 5); ctx.lineTo(p.end.x + 8, p.end.y + 5);
      ctx.closePath();
      ctx.fill();
    });
    // the boxes
    ctx.textAlign = "center";
    g.boxes.forEach((b, i) => {
      const node = this._nodes[i];
      const color = COLORS[node.kind] || COLORS.other;
      const on = lit(i);
      ctx.fillStyle = color;
      ctx.globalAlpha = on ? 0.9 : 0.25;
      ctx.beginPath();
      ctx.roundRect(b.x, b.y, b.w, b.h, 6);
      ctx.fill();
      ctx.globalAlpha = 1;
      ctx.lineWidth = i === this._selected ? 3 : 1;
      ctx.strokeStyle = i === this._selected ? primary : ink;
      ctx.stroke();
      ctx.fillStyle = on ? "#fff" : ink;
      ctx.font = `600 12px ${body}`;
      ctx.fillText(String(node.name).slice(0, 30), b.x + b.w / 2, b.y + b.h / 2 + 4);
    });
    // the pulses
    if (Number.isFinite(reached) && this._nodes.length) {
      const at = Math.min(reached, this._last_index());
      const i = Math.floor(at), frac = at - i;
      const a = g.boxes[i], b = g.boxes[Math.min(i + 1, g.boxes.length - 1)];
      const px = a.x + a.w / 2, py = a.y + a.h / 2 + (b.y - a.y) * frac;
      ctx.fillStyle = primary;
      ctx.beginPath(); ctx.arc(px, py, 6, 0, 2 * Math.PI); ctx.fill();
      g.paths.forEach((p) => {
        if (at >= p.from && at <= p.to) {
          const t = (at - p.from) / Math.max(1, p.to - p.from);
          const q = EncoderBlock.bezier(p, t);
          ctx.fillStyle = "#be185d";
          ctx.beginPath(); ctx.arc(q.x, q.y, 5, 0, 2 * Math.PI); ctx.fill();
        }
      });
    }
    // the head: class scores as bars
    if (this._scores.length) {
      const x = PAD + 30;
      ctx.textAlign = "left";
      ctx.fillStyle = ink;
      ctx.font = `600 12px ${body}`;
      ctx.fillText("Class scores", x, g.headY + 4);
      this._scores.slice(0, 10).forEach((s, i) => {
        const y = g.headY + 14 + i * 22;
        const value = Math.max(0, Math.min(1, Number(s.value) || 0));
        ctx.fillStyle = muted;
        ctx.font = `11px ${mono}`;
        ctx.fillText(String(s.label).slice(0, 18), x, y + 11);
        ctx.fillStyle = COLORS.head;
        ctx.fillRect(x + 130, y, Math.max(1, HEAD_BAR * value), 14);
        ctx.fillStyle = ink;
        ctx.fillText(`${(value * 100).toFixed(1)}%`, x + 130 + HEAD_BAR + 8, y + 11);
      });
    }
  }
}
