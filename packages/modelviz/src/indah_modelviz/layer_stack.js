// layer-stack: the layers of a network as an accessible list of slabs.
// This is the scaffold of IND-314: a real element with props in, a select event out, theme tokens
// and no inline code. The canvas slabs arrive in IND-315; the list stays as the text alternative.
// Props are data, never markup: everything is written with textContent.
const sheet = new CSSStyleSheet();
sheet.replaceSync(`
:host { display: block; font-family: var(--font-body, system-ui); color: var(--text, #222); }
ol { list-style: none; margin: 0; padding: 0; display: grid; gap: 4px; }
button { all: unset; display: flex; gap: 12px; width: 100%; box-sizing: border-box;
  padding: 6px 10px; border: 1px solid var(--outline, #ccc); border-radius: var(--radius, 6px);
  cursor: pointer; background: var(--surface, #fff); }
button:focus-visible { outline: 2px solid var(--primary, #4f46e5); outline-offset: 1px; }
button[aria-pressed="true"] { border-color: var(--primary, #4f46e5); font-weight: 600; }
.kind { color: var(--muted, #666); font-family: var(--font-mono, monospace); }
`);

export default class LayerStack extends HTMLElement {
  constructor() {
    super();
    this._slabs = [];
    this._selected = null;
    this.attachShadow({ mode: "open" }).adoptedStyleSheets = [sheet];
    this._list = document.createElement("ol");
    this._list.setAttribute("aria-label", "Layers");
    this.shadowRoot.append(this._list);
  }
  set slabs(value) { this._slabs = Array.isArray(value) ? value : []; this._render(); }
  set selected(value) { this._selected = typeof value === "number" ? value : null; this._render(); }
  _render() {
    const items = this._slabs.map((slab, index) => {
      const li = document.createElement("li");
      const button = document.createElement("button");
      button.setAttribute("aria-pressed", String(index === this._selected));
      const name = document.createElement("span");
      name.textContent = String(slab.name);
      const kind = document.createElement("span");
      kind.className = "kind";
      kind.textContent = `${slab.kind} ${slab.c} x ${slab.h} x ${slab.w}`;
      button.append(name, kind);
      button.addEventListener("click", () =>
        this.dispatchEvent(new CustomEvent("select", { detail: { index } })));
      li.append(button);
      return li;
    });
    this._list.replaceChildren(...items);
  }
  disconnectedCallback() { this._list.replaceChildren(); }
}
