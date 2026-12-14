// patch-view: a picture cut into patches and turned into a strip of tokens, as a vision
// transformer does (ADR-0056, IND-320). Left: the picture with its patch grid. Right: the token
// strip, the class token first, then one token per patch in reading order, each coloured by its
// patch and numbered by its position. Play drops the tokens into the strip one by one; the whole
// animation runs in the browser and sends nothing. prefers-reduced-motion turns Play into a jump to
// the end. Props are data: text is drawn with fillText, the stylesheet is adopted, and the picture is
// accepted only as a relative api/file/ link, so this runs under csp="strict".
const sheet = new CSSStyleSheet();
sheet.replaceSync(`
:host { display: block; font-family: var(--font-body, system-ui); color: var(--text, #222); }
.scroll { overflow-x: auto; border: 1px solid var(--outline, #ccc); border-radius: var(--radius, 6px);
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

const PAD = 16;
const TOP = 34;            // room for the column titles
const TOKEN = 16;          // token box size in the strip
const TOKEN_GAP = 3;
const MIDDLE = 150;        // the gap between the picture and the strip, for the caption and arrow
const STEP_MS = 28;        // one token launches this often at 1x
const FLIGHT_MS = 320;     // how long one token takes to fly from its patch to its slot
const URL_OK = /^api\/file\/[\w-]+\/[\w-]+(\?r=[\w.-]+)?$/;

const hex = (r, g, b) => "#" + [r, g, b].map((v) => v.toString(16).padStart(2, "0")).join("");
const ease = (t) => 1 - (1 - t) * (1 - t) * (1 - t);

export default class PatchView extends HTMLElement {
  // Pure geometry: where each patch and token sits. No DOM, so it can be checked on its own.
  static layout(rows, cols, width) {
    const cell = Math.max(8, Math.min(24, Math.floor(260 / Math.max(rows, cols))));
    const picture = { x: PAD, y: TOP, w: cols * cell, h: rows * cell, cell };
    const stripX = picture.x + picture.w + MIDDLE;
    const perRow = Math.max(8, Math.min(28, Math.floor((width - stripX - PAD) / (TOKEN + TOKEN_GAP))));
    const count = rows * cols + 1;
    const slot = (k) => ({
      x: stripX + (k % perRow) * (TOKEN + TOKEN_GAP),
      y: TOP + Math.floor(k / perRow) * (TOKEN + TOKEN_GAP),
    });
    const patch = (p) => ({
      x: picture.x + (p % cols) * cell,
      y: picture.y + Math.floor(p / cols) * cell,
    });
    const stripH = Math.ceil(count / perRow) * (TOKEN + TOKEN_GAP);
    return { picture, stripX, perRow, count, slot, patch, height: Math.max(230, TOP + Math.max(picture.h, stripH) + 30) };
  }

  constructor() {
    super();
    this._grid = [14, 14];
    this._patchPx = 16;
    this._dim = 768;
    this._url = "";
    this._image = null;
    this._colors = [];          // one "#rrggbb" per patch, sampled from the picture
    this._weights = [];         // attention of the selected token, one 0..1 per token (optional)
    this._selected = null;      // a token index; 0 is the class token
    this._elapsed = Infinity;   // ms of the animation played; Infinity: every token is in the strip
    this._playing = false;
    this._frame = 0;
    this._last = 0;
    this._geo = PatchView.layout(14, 14, 600);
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
    this._resize = new ResizeObserver(() => this._draw());
  }

  set grid(value) {
    if (Array.isArray(value) && value.length === 2 && value.every((v) => Number.isInteger(v) && v > 0 && v <= 16)) {
      this._grid = value;
      this._sample();
      this._syncTransport();
      this._draw();
    }
  }
  set patch_px(value) { if (Number.isInteger(value)) { this._patchPx = value; this._draw(); } }
  set dim(value) { if (Number.isInteger(value)) { this._dim = value; this._draw(); } }
  set weights(value) {
    this._weights = Array.isArray(value) ? value.map((v) => (typeof v === "number" && v > 0 ? Math.min(1, v) : 0)) : [];
    this._draw();
  }
  set summary(value) { this._canvas.setAttribute("aria-label", String(value)); }
  set picture(value) {
    if (typeof value !== "string" || !URL_OK.test(value) || value === this._url) return;
    this._url = value;
    const image = new Image();
    image.addEventListener("load", () => { this._image = image; this._sample(); this._draw(); });
    image.src = value;
  }
  set selected(value) {
    this._selected = Number.isInteger(value) ? value : null;
    this._announce();
    this._draw();
  }

  connectedCallback() { this._resize.observe(this._scroll); this._draw(); }
  disconnectedCallback() {
    cancelAnimationFrame(this._frame);
    this._playing = false;
    this._resize.disconnect();
  }

  _count() { return this._grid[0] * this._grid[1] + 1; }

  // One colour per patch: shrink the picture to the grid and read the pixels back.
  _sample() {
    this._colors = [];
    if (!this._image) return;
    const [rows, cols] = this._grid;
    const small = document.createElement("canvas");
    small.width = cols;
    small.height = rows;
    const ctx = small.getContext("2d", { willReadFrequently: true });
    ctx.drawImage(this._image, 0, 0, cols, rows);
    try {
      const d = ctx.getImageData(0, 0, cols, rows).data;
      for (let p = 0; p < rows * cols; p++) this._colors.push(hex(d[p * 4], d[p * 4 + 1], d[p * 4 + 2]));
    } catch { /* an unreadable picture leaves the tokens grey */ }
  }

  _color(token) { return token === 0 ? null : this._colors[token - 1] || "#9ca3af"; }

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
    this._scrub.setAttribute("aria-label", "Tokens in the strip");
    this._scrub.addEventListener("input", () => {
      const v = Number(this._scrub.value);  // read first: pausing re-syncs the slider
      this._pause();
      this._elapsed = v >= this._count() ? Infinity : v === 0 ? 0 : FLIGHT_MS + (v - 1) * this._dt() + 0.5;
      this._draw();
      this._syncTransport();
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

  _dt() { return STEP_MS / Number(this._speed?.value || 1); }
  _total() { return this._count() * this._dt() + FLIGHT_MS; }
  _reduced() { return window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches; }

  _landed() {  // how many tokens are already in the strip
    if (!Number.isFinite(this._elapsed)) return this._count();
    return Math.max(0, Math.min(this._count(), Math.floor((this._elapsed - FLIGHT_MS) / this._dt()) + 1));
  }

  _start() {
    if (this._reduced()) {  // no animation: show every token, the scrubber still works
      this._elapsed = Infinity;
      this._draw();
      this._syncTransport();
      return;
    }
    this._elapsed = 0;
    this._playing = true;
    this._last = performance.now();
    const tick = (now) => {
      if (!this._playing) return;
      this._elapsed += (now - this._last) * 1;
      this._last = now;
      if (this._elapsed >= this._total()) { this._elapsed = Infinity; this._playing = false; }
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

  _syncTransport() {
    this._play.textContent = this._playing ? "Pause" : "Play";
    this._scrub.max = String(this._count());
    this._scrub.value = String(this._landed());
    this._scrub.setAttribute("aria-valuetext", `${this._landed()} of ${this._count()} tokens`);
  }

  // ---- selection ----
  _select(token) {
    const last = this._count() - 1;
    this._selected = Math.max(0, Math.min(last, token));  // optimistic, so a fast second key starts here
    this._announce();
    this._draw();
    this.dispatchEvent(new CustomEvent("select", { detail: { index: this._selected } }));
  }

  _announce() {
    const t = this._selected;
    if (t === null) { this._status.textContent = ""; return; }
    if (t === 0) { this._status.textContent = "Token 0: the class token (a learned vector, not a patch)"; return; }
    const [, cols] = this._grid;
    const p = t - 1;
    this._status.textContent =
      `Token ${t}: patch row ${Math.floor(p / cols)}, column ${p % cols}, average colour ${this._color(t)}`;
  }

  _point(event) {
    const rect = this._canvas.getBoundingClientRect();
    return [event.clientX - rect.left, event.clientY - rect.top];
  }

  _onClick(event) {
    const [x, y] = this._point(event);
    const g = this._geo, [rows, cols] = this._grid, pic = g.picture;
    if (x >= pic.x && x < pic.x + pic.w && y >= pic.y && y < pic.y + pic.h) {
      const col = Math.floor((x - pic.x) / pic.cell), row = Math.floor((y - pic.y) / pic.cell);
      this._select(row * cols + col + 1);
      return;
    }
    for (let k = 0; k < this._landed(); k++) {  // only tokens already in the strip can be picked
      const s = g.slot(k);
      if (x >= s.x && x < s.x + TOKEN && y >= s.y && y < s.y + TOKEN) { this._select(k); return; }
    }
  }

  _onKey(event) {
    const [, cols] = this._grid;
    const now = this._selected ?? 0;
    const next = {
      ArrowRight: now + 1, ArrowLeft: now - 1, ArrowDown: now === 0 ? 1 : now + cols,
      ArrowUp: now <= cols ? 0 : now - cols, Home: 0, End: this._count() - 1,
    }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    this._select(next);
  }

  // ---- drawing ----
  _draw() {
    const canvas = this._canvas;
    const [rows, cols] = this._grid;
    const width = Math.max(this._scroll.clientWidth || 700, 560);
    const g = PatchView.layout(rows, cols, width);
    this._geo = g;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * dpr);
    canvas.height = Math.round(g.height * dpr);
    canvas.style.width = `${width}px`;   // a CSSOM write, allowed under style-src-attr
    canvas.style.height = `${g.height}px`;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, g.height);
    const css = getComputedStyle(this);
    const ink = css.getPropertyValue("--text").trim() || "#222";
    const muted = css.getPropertyValue("--muted").trim() || "#666";
    const primary = css.getPropertyValue("--primary").trim() || "#4f46e5";
    const body = css.getPropertyValue("--font-body").trim() || "sans-serif";
    const mono = css.getPropertyValue("--font-mono").trim() || "monospace";
    const pic = g.picture;

    // the picture and its grid
    if (this._image) {
      ctx.drawImage(this._image, pic.x, pic.y, pic.w, pic.h);
    } else {
      ctx.fillStyle = muted;
      ctx.globalAlpha = 0.15;
      ctx.fillRect(pic.x, pic.y, pic.w, pic.h);
      ctx.globalAlpha = 1;
    }
    ctx.strokeStyle = ink;
    ctx.globalAlpha = 0.35;
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let c = 0; c <= cols; c++) { ctx.moveTo(pic.x + c * pic.cell + 0.5, pic.y); ctx.lineTo(pic.x + c * pic.cell + 0.5, pic.y + pic.h); }
    for (let r = 0; r <= rows; r++) { ctx.moveTo(pic.x, pic.y + r * pic.cell + 0.5); ctx.lineTo(pic.x + pic.w, pic.y + r * pic.cell + 0.5); }
    ctx.stroke();
    ctx.globalAlpha = 1;

    // attention of the selected token over the patches: colour and a percentage
    const w = this._weights;
    if (w.length === this._count()) {
      const peak = Math.max(...w, 1e-9);
      ctx.textAlign = "center";
      ctx.font = `700 ${Math.min(11, pic.cell - 8)}px ${mono}`;
      for (let p = 0; p < rows * cols; p++) {
        const v = w[p + 1];
        if (v <= 0) continue;
        const at = g.patch(p);
        ctx.fillStyle = primary;
        ctx.globalAlpha = 0.15 + 0.7 * (v / peak);
        ctx.fillRect(at.x, at.y, pic.cell, pic.cell);
        ctx.globalAlpha = 1;
        if (pic.cell >= 18 && v >= 0.01) {
          ctx.lineWidth = 3;
          ctx.strokeStyle = "rgba(0, 0, 0, 0.55)";
          const label = `${Math.round(v * 100)}%`;
          ctx.strokeText(label, at.x + pic.cell / 2, at.y + pic.cell / 2 + 3);
          ctx.fillStyle = "#fff";
          ctx.fillText(label, at.x + pic.cell / 2, at.y + pic.cell / 2 + 3);
        }
      }
      ctx.textAlign = "left";
    }

    // titles and the caption between the two
    ctx.textAlign = "left";
    ctx.fillStyle = ink;
    ctx.font = `600 13px ${body}`;
    ctx.fillText(`The picture, ${rows} x ${cols} patches`, pic.x, 20);
    ctx.fillText(`${this._count()} tokens: class token + ${rows * cols} patches`, g.stripX, 20);
    ctx.fillStyle = muted;
    ctx.font = `12px ${body}`;
    const mid = pic.x + pic.w + 14;
    const lines = [
      "each patch:", `${this._patchPx} x ${this._patchPx} x 3`, `= ${this._patchPx * this._patchPx * 3} numbers`,
      "a linear layer", `turns it into`, `${this._dim} numbers:`, "one token",
    ];
    lines.forEach((text, i) => ctx.fillText(text, mid, pic.y + 30 + i * 16));
    ctx.strokeStyle = muted;
    ctx.lineWidth = 1.5;
    const ay = pic.y + 30 + lines.length * 16 + 8, ax = g.stripX - 22;
    ctx.beginPath();
    ctx.moveTo(mid, ay); ctx.lineTo(ax, ay);
    ctx.moveTo(ax - 6, ay - 4); ctx.lineTo(ax, ay); ctx.lineTo(ax - 6, ay + 4);
    ctx.stroke();

    // the tokens: landed ones in their slots, flying ones in between
    const dt = this._dt(), total = this._count();
    const landed = this._landed();
    ctx.font = `10px ${mono}`;
    ctx.textAlign = "center";
    const box = (k, x, y, alpha) => {
      ctx.globalAlpha = alpha;
      if (k === 0) {
        ctx.fillStyle = primary;
        ctx.fillRect(x, y, TOKEN, TOKEN);
        ctx.fillStyle = "#fff";
        ctx.font = `700 9px ${mono}`;
        ctx.fillText("C", x + TOKEN / 2, y + TOKEN - 5);
        ctx.font = `10px ${mono}`;
      } else {
        ctx.fillStyle = this._color(k);
        ctx.fillRect(x, y, TOKEN, TOKEN);
      }
      ctx.globalAlpha = 1;
    };
    for (let k = 0; k < landed; k++) {
      const s = g.slot(k);
      box(k, s.x, s.y, 1);
    }
    if (Number.isFinite(this._elapsed)) {
      for (let k = landed; k < total; k++) {
        const launch = k * dt, age = this._elapsed - launch;
        if (age < 0) break;
        const t = ease(Math.min(1, age / FLIGHT_MS));
        const from = k === 0 ? { x: pic.x - 2, y: pic.y - 2 } : g.patch(k - 1), to = g.slot(k);
        box(k, from.x + (to.x - from.x) * t, from.y + (to.y - from.y) * t, 1);
      }
    }
    // the position numbers: every 10th token carries its index, so the strip reads as an index
    ctx.font = `700 9px ${mono}`;
    for (let k = 10; k < landed; k += 10) {
      const s = g.slot(k);
      ctx.fillStyle = "rgba(0, 0, 0, 0.72)";
      ctx.fillText(String(k), s.x + TOKEN / 2, s.y + TOKEN - 5);
    }
    // the selection, in both places
    const chosen = this._selected;
    if (chosen !== null && chosen < total) {
      ctx.strokeStyle = primary;
      ctx.lineWidth = 3;
      if (chosen > 0) {
        const p = g.patch(chosen - 1);
        ctx.strokeRect(p.x + 1, p.y + 1, pic.cell - 2, pic.cell - 2);
      }
      if (chosen < landed) {
        const s = g.slot(chosen);
        ctx.strokeRect(s.x - 1.5, s.y - 1.5, TOKEN + 3, TOKEN + 3);
      }
    }
  }
}
