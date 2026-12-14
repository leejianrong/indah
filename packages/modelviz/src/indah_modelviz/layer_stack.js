// layer-stack: the layers of a network as oblique slabs on a canvas, with a text list as the
// accessible alternative (ADR-0056, IND-315).
//
// A slab is a box: its front face shows the spatial size (width from w, height from h, both on a
// log scale so a 224 x 224 input does not swallow a 7 x 7 map) and its depth shows the channel
// count. The geometry is computed by LayerStack.layout() as plain 3D boxes (x, y, width, height,
// depth), and the oblique projection happens only when drawing, so an orbit camera can reuse the
// boxes later. Props are data, never markup: text goes in with textContent or fillText, and the
// stylesheet is adopted (no inline style), so this runs under csp="strict".
const sheet = new CSSStyleSheet();
sheet.replaceSync(`
:host { display: block; font-family: var(--font-body, system-ui); color: var(--text, #222); }
.scroll { overflow-x: auto; border: 1px solid var(--outline, #ccc); border-radius: var(--radius, 6px);
  background: var(--surface, #fff); }
canvas { display: block; }
canvas:focus-visible { outline: 2px solid var(--primary, #4f46e5); outline-offset: -2px; }
.transport { display: flex; align-items: center; gap: 10px; margin-top: 6px; }
.transport button { width: auto; padding: 4px 12px; justify-content: center; }
.transport input[type="range"] { flex: 1; accent-color: var(--primary, #4f46e5); }
.transport select { font: inherit; color: inherit; background: var(--surface, #fff);
  border: 1px solid var(--outline, #ccc); border-radius: var(--radius, 6px); padding: 3px 6px; }
details { margin-top: 6px; }
summary { cursor: pointer; color: var(--muted, #666); }
ol { list-style: none; margin: 6px 0 0; padding: 0; display: grid; gap: 4px; }
button { all: unset; display: flex; gap: 12px; width: 100%; box-sizing: border-box;
  padding: 6px 10px; border: 1px solid var(--outline, #ccc); border-radius: var(--radius, 6px);
  cursor: pointer; background: var(--surface, #fff); }
button:focus-visible { outline: 2px solid var(--primary, #4f46e5); outline-offset: 1px; }
button[aria-pressed="true"] { border-color: var(--primary, #4f46e5); font-weight: 600; }
.kind { color: var(--muted, #666); font-family: var(--font-mono, monospace); }
.status { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
`);

// Semantic colours by layer type; they read on a light and a dark surface.
const COLORS = {
  input: "#6b7280", conv: "#4f46e5", pool: "#d97706", features: "#0d9488",
  dense: "#be185d", norm: "#64748b", other: "#7c3aed",
};
const GAP = 34;          // space between slabs
const PAD = 16;          // canvas margin
const HEIGHT = 250;      // canvas height in CSS pixels
const SKEW_X = 0.6;      // oblique projection: depth d moves right by 0.6 d ...
const SKEW_Y = 0.4;      // ... and up by 0.4 d

export default class LayerStack extends HTMLElement {
  // Pure geometry: slabs in, boxes out. No DOM, so it can be checked on its own.
  static layout(slabs) {
    const norm = (key) => {
      const peak = Math.max(...slabs.map((s) => Math.log1p(s[key])), 1);
      return (value) => Math.log1p(value) / peak;
    };
    const nw = norm("w"), nh = norm("h"), nc = norm("c");
    let x = PAD;
    return slabs.map((slab) => {
      const width = 18 + 92 * nw(slab.w);
      const height = 18 + 118 * nh(slab.h);
      const depth = 6 + 64 * nc(slab.c);
      const box = { x, width, height, depth, dx: depth * SKEW_X, dy: depth * SKEW_Y };
      x += width + box.dx + GAP;
      return box;
    });
  }

  constructor() {
    super();
    this._slabs = [];
    this._selected = null;
    this._boxes = [];
    this._textures = [];
    this._reached = null;
    this._sweep = false;      // transport on: playback is local to the browser, no events
    this._step = null;        // the last slab the sweep has reached (null: everything is shown)
    this._playing = false;
    this._timer = null;
    this._images = new Map();  // url -> HTMLImageElement, kept while the url is in use
    this.attachShadow({ mode: "open" }).adoptedStyleSheets = [sheet];
    this._scroll = document.createElement("div");
    this._scroll.className = "scroll";
    this._canvas = document.createElement("canvas");
    this._canvas.tabIndex = 0;
    this._canvas.setAttribute("role", "img");
    this._status = document.createElement("div");
    this._status.className = "status";
    this._status.setAttribute("role", "status");
    this._scroll.append(this._canvas);
    this._details = document.createElement("details");
    const summary = document.createElement("summary");
    summary.textContent = "Layers as a list";
    this._list = document.createElement("ol");
    this._details.append(summary, this._list);
    this._transport = this._buildTransport();
    this.shadowRoot.append(this._scroll, this._transport, this._status, this._details);
    this._canvas.addEventListener("click", (e) => this._onClick(e));
    this._canvas.addEventListener("keydown", (e) => this._onKey(e));
    this._resize = new ResizeObserver(() => this._draw());
  }

  set slabs(value) {
    this._slabs = Array.isArray(value) ? value : [];
    this._boxes = this._slabs.length ? LayerStack.layout(this._slabs) : [];
    this._canvas.setAttribute(
      "aria-label",
      `Network with ${this._slabs.length} layers: ${this._slabs.map((s) => s.name).join(", ")}`,
    );
    this._renderList();
    if (this._step !== null && this._step > this._last()) this._step = null;
    this._syncTransport();
    this._draw();
  }
  set selected(value) {
    this._selected = typeof value === "number" ? value : null;
    this._renderList();
    this._draw();
    const slab = this._slabs[this._selected];
    this._status.textContent = slab ? `${slab.name}, ${slab.kind} ${slab.c} by ${slab.h} by ${slab.w}` : "";
  }

  set sweep(value) {
    this._sweep = value === true;
    this._transport.hidden = !this._sweep;
    if (!this._sweep) this._stop();
    this._syncTransport();
    this._draw();
  }

  _buildTransport() {
    const bar = document.createElement("div");
    bar.className = "transport";
    bar.hidden = true;
    this._play = document.createElement("button");
    this._play.addEventListener("click", () => (this._playing ? this._stop() : this._start()));
    this._scrub = document.createElement("input");
    this._scrub.type = "range";
    this._scrub.min = "0";
    this._scrub.step = "1";
    this._scrub.setAttribute("aria-label", "Layer reached");
    this._scrub.addEventListener("input", () => {
      this._stop();
      this._step = Number(this._scrub.value);
      this._announce();
      this._syncTransport();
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
    this._speed.addEventListener("change", () => { if (this._playing) this._schedule(); });
    bar.append(this._play, this._scrub, this._speed);
    return bar;
  }

  _last() { return Math.max(0, this._slabs.length - 1); }

  _reducedMotion() {
    return window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  _start() {
    if (this._reducedMotion()) {  // no animation: jump to the end, the scrubber still works
      this._step = this._last();
      this._announce();
    } else {
      if (this._step === null || this._step >= this._last()) this._step = 0;
      this._playing = true;
      this._schedule();
    }
    this._syncTransport();
    this._draw();
  }

  _schedule() {
    clearInterval(this._timer);
    this._timer = setInterval(() => {
      if (this._step >= this._last()) { this._stop(); this._announce(); return; }
      this._step += 1;
      this._syncTransport();
      this._draw();
    }, 700 / Number(this._speed.value));
  }

  _stop() {
    clearInterval(this._timer);
    this._timer = null;
    const was = this._playing;
    this._playing = false;
    if (was) { this._announce(); this._syncTransport(); }
  }

  _announce() {
    const slab = this._slabs[this._step];
    if (slab) this._status.textContent = `Reached ${slab.name}`;
  }

  _syncTransport() {
    this._play.textContent = this._playing ? "Pause" : "Play";
    this._scrub.max = String(this._last());
    this._scrub.value = String(this._step === null ? this._last() : this._step);
    this._scrub.setAttribute(
      "aria-valuetext",
      this._slabs[this._step ?? this._last()]?.name ?? "",
    );
  }

  set textures(value) {
    this._textures = Array.isArray(value) ? value : [];
    this._draw();
  }
  set reached(value) {
    this._reached = typeof value === "number" ? value : null;
    this._draw();
  }

  // A texture is an image indah served: a relative api/file/ link, never anything else.
  _image(url) {
    if (typeof url !== "string" || !/^api\/file\/[\w-]+\/[\w-]+(\?r=[\w.-]+)?$/.test(url)) return null;
    let image = this._images.get(url);
    if (!image) {
      image = new Image();
      image.addEventListener("load", () => this._draw());
      image.src = url;
      this._images.set(url, image);
      for (const old of [...this._images.keys()]) {
        if (!this._textures.includes(old) && old !== url) this._images.delete(old);
      }
    }
    return image.complete && image.naturalWidth > 0 ? image : null;
  }

  connectedCallback() { this._resize.observe(this._scroll); this._draw(); }
  disconnectedCallback() {
    clearInterval(this._timer);
    this._timer = null;
    this._playing = false;
    this._resize.disconnect();
    this._list.replaceChildren();
  }

  _select(index) {
    this._selected = index;  // optimistic: a fast second key press starts from here, not the old value
    this._renderList();
    this._draw();
    this.dispatchEvent(new CustomEvent("select", { detail: { index } }));
  }

  _hit(px, y) {
    const x = px - (this._shift || 0);  // undo the centring of a short stack
    for (let i = this._boxes.length - 1; i >= 0; i--) {
      const b = this._boxes[i], top = this._top(b);
      if (x >= b.x && x <= b.x + b.width + b.dx && y >= top - b.dy && y <= top + b.height) return i;
    }
    return -1;
  }

  _top(box) { return (HEIGHT - 28 - box.height) / 2 + 6; }  // slabs centred above the labels

  _onClick(event) {
    const rect = this._canvas.getBoundingClientRect();
    const index = this._hit(event.clientX - rect.left, event.clientY - rect.top);
    if (index >= 0) this._select(index);
  }

  _onKey(event) {
    const last = this._slabs.length - 1;
    const now = this._selected ?? -1;
    const next = { ArrowRight: now + 1, ArrowLeft: now - 1, Home: 0, End: last }[event.key];
    if (next === undefined || last < 0) return;
    event.preventDefault();
    this._select(Math.max(0, Math.min(last, next)));
  }

  _renderList() {
    this._list.replaceChildren(...this._slabs.map((slab, index) => {
      const li = document.createElement("li");
      const button = document.createElement("button");
      button.setAttribute("aria-pressed", String(index === this._selected));
      const name = document.createElement("span");
      name.textContent = String(slab.name);
      const kind = document.createElement("span");
      kind.className = "kind";
      kind.textContent = `${slab.kind} ${slab.c} x ${slab.h} x ${slab.w}`;
      button.append(name, kind);
      button.addEventListener("click", () => this._select(index));
      li.append(button);
      return li;
    }));
  }

  _draw() {
    const canvas = this._canvas;
    const last = this._boxes[this._boxes.length - 1];
    const content = last ? last.x + last.width + last.dx + PAD : 120;
    const width = Math.max(content, this._scroll.clientWidth || content);
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(HEIGHT * dpr);
    canvas.style.width = `${width}px`;   // a CSSOM write, allowed under style-src-attr
    canvas.style.height = `${HEIGHT}px`;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, HEIGHT);
    const css = getComputedStyle(this);
    const ink = css.getPropertyValue("--text").trim() || "#222";
    const muted = css.getPropertyValue("--muted").trim() || "#666";
    const primary = css.getPropertyValue("--primary").trim() || "#4f46e5";
    const shift = Math.max(0, (width - content) / 2);  // centre a short stack
    this._boxes.forEach((b, i) => {
      const slab = this._slabs[i];
      const x = b.x + shift, y = this._top(b);
      const color = COLORS[slab.kind] || COLORS.other;
      const chosen = i === this._selected;
      const limit = this._sweep && this._step !== null ? this._step : this._reached;
      const ghost = limit !== null && i > limit;
      if (ghost) {  // not reached yet: an outline only, so the sweep fills the stack in
        ctx.globalAlpha = 0.07;
        ctx.fillStyle = color;
        ctx.fillRect(x, y, b.width, b.height);
        ctx.globalAlpha = 1;
        ctx.setLineDash([4, 3]);
      }
      // front, top and side faces: the oblique box
      ctx.fillStyle = color;
      const face = ghost ? 0 : 0.85;
      ctx.globalAlpha = face;
      ctx.fillRect(x, y, b.width, b.height);
      const picture = ghost ? null : this._image(this._textures[i]);
      if (picture) {  // the real feature map on the front face, crisp pixels
        ctx.globalAlpha = 1;
        ctx.imageSmoothingEnabled = false;
        ctx.drawImage(picture, x, y, b.width, b.height);
      }
      ctx.globalAlpha = ghost ? 0 : 0.55;
      ctx.beginPath();
      ctx.moveTo(x, y); ctx.lineTo(x + b.dx, y - b.dy);
      ctx.lineTo(x + b.width + b.dx, y - b.dy); ctx.lineTo(x + b.width, y); ctx.closePath();
      ctx.fill();
      ctx.globalAlpha = ghost ? 0 : 0.35;
      ctx.beginPath();
      ctx.moveTo(x + b.width, y); ctx.lineTo(x + b.width + b.dx, y - b.dy);
      ctx.lineTo(x + b.width + b.dx, y - b.dy + b.height); ctx.lineTo(x + b.width, y + b.height);
      ctx.closePath();
      ctx.fill();
      ctx.globalAlpha = 1;
      // the silhouette: one outline around the whole box
      ctx.lineJoin = "round";
      ctx.lineWidth = chosen ? 3 : 1;
      ctx.strokeStyle = chosen ? primary : ink;
      ctx.beginPath();
      ctx.moveTo(x, y); ctx.lineTo(x + b.dx, y - b.dy); ctx.lineTo(x + b.width + b.dx, y - b.dy);
      ctx.lineTo(x + b.width + b.dx, y - b.dy + b.height); ctx.lineTo(x + b.width, y + b.height);
      ctx.lineTo(x, y + b.height); ctx.closePath();
      ctx.stroke();
      // the arrow to the next slab
      const next = this._boxes[i + 1];
      if (next) {
        const from = x + b.width + b.dx + 4, to = next.x + shift - 4, mid = y + b.height / 2;
        ctx.strokeStyle = muted;
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.moveTo(from, mid); ctx.lineTo(to, mid);
        ctx.moveTo(to - 6, mid - 4); ctx.lineTo(to, mid); ctx.lineTo(to - 6, mid + 4);
        ctx.stroke();
      }
      // labels
      ctx.textAlign = "center";
      ctx.fillStyle = chosen ? primary : ghost ? muted : ink;
      ctx.font = `${chosen ? "600 " : ""}12px ${css.getPropertyValue("--font-body").trim() || "sans-serif"}`;
      const cx = x + (b.width + b.dx) / 2;
      const name = String(slab.name);
      ctx.fillText(name.length > 14 ? `${name.slice(0, 13)}…` : name, cx, HEIGHT - 20);
      ctx.fillStyle = muted;
      ctx.font = `11px ${css.getPropertyValue("--font-mono").trim() || "monospace"}`;
      ctx.fillText(`${slab.c}×${slab.h}×${slab.w}`, cx, HEIGHT - 6);
    });
    this._shift = shift;
  }
}
