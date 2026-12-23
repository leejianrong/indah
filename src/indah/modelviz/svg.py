"""A static block diagram of a ModelInfo (ADR-0055)."""

from __future__ import annotations

from typing import Any
from xml.sax.saxutils import escape

from .graph import _dims, _id, _short, _subtree, _visible
from .info import ModelInfo

_FIXED = {
    "var(--text)": "#1f2328",
    "var(--muted)": "#6b7280",
    "var(--outline)": "#c9ccd1",
    "var(--surface)": "#ffffff",
    "var(--surface-2)": "#f4f5f7",
    "var(--primary)": "#4f46e5",
    "var(--font-mono)": "monospace",
}
SVG_MAX_DEPTH = 8
SVG_MAX_NODES = 600
_W, _ROW, _GAP, _STEP = 460, 26, 18, 16


def _clip(text: str, n: int = 44) -> str:
    return text if len(text) <= n else text[: n - 1] + "\u2026"


def model_svg(info: ModelInfo, depth: int = 3, *, themed: bool = True) -> str:
    """A static top-to-bottom block diagram of the model as SVG text.

    Modules are boxes nested by indentation inside their parent, in declaration order, with an
    arrow (and the shape that flows along it, when ``info`` has shapes) between siblings. Deeper
    than ``depth`` a module is one box that says how many modules it holds. The same string
    works in an ``Svg`` component (``themed=True``: colours are ``var(--token)`` so it follows
    light and dark) and as a ``Download`` file (``themed=False``: fixed colours, readable
    anywhere). Only what the ``Svg`` sanitiser allows is used, and every name is XML-escaped.
    """
    if not 0 <= depth <= SVG_MAX_DEPTH:
        raise ValueError(f"depth must be between 0 and {SVG_MAX_DEPTH}")
    shown = _visible(info, depth, frozenset())
    if len(shown) > SVG_MAX_NODES:
        raise ValueError(f"{len(shown)} modules at depth {depth}; use a smaller depth")
    parts: list[str] = []

    def col(token: str) -> str:
        return token if themed else _FIXED[token]

    font = col("var(--font-mono)")
    text_attrs = f'font-family="{font}" font-size="12" fill="{col("var(--text)")}"'

    def label(node: dict[str, Any]) -> str:
        held = sum(1 for _ in _subtree(node)) - 1
        folded = bool(node["children"]) and _id(node["children"][0]) not in shown
        name = node["name"].rsplit(".", 1)[-1] or "model"
        out = f"{name}: {node['type']}"
        if folded:
            out += f" ({held} inside)"
        if node["params"]:
            out += f", {_short(node['params'])}"
        return _clip(out)

    def arrow(x: float, y: float, text: str) -> None:
        """A downward arrow ending at (x, y + _GAP), with the shape beside it."""
        c = col("var(--muted)")
        parts.append(f'<line x1="{x}" y1="{y}" x2="{x}" y2="{y + _GAP - 5}" stroke="{c}"/>')
        tip = f"{x - 4},{y + _GAP - 6} {x + 4},{y + _GAP - 6} {x},{y + _GAP}"
        parts.append(f'<polygon points="{tip}" fill="{c}"/>')
        if text:
            parts.append(
                f'<text x="{x + 8}" y="{y + _GAP - 4}" font-family="{font}" font-size="10" '
                f'fill="{c}">{escape(_clip(text, 30))}</text>'
            )

    def place(node: dict[str, Any], level: int, y: float) -> float:
        """Draw ``node`` with its top at ``y``; return the y just below it."""
        x = 8 + level * _STEP
        w = _W - 2 * x
        kids = [c for c in node["children"] if _id(c) in shown]
        index = len(parts)
        parts.append("")  # the box goes behind its children: filled in below
        label_y = y + 17
        parts.append(f'<text x="{x + 8}" y="{label_y}" {text_attrs}>{escape(label(node))}</text>')
        bottom = y + _ROW
        prev: dict[str, Any] | None = None
        for kid in kids:
            if prev is not None:
                arrow(x + w / 2, bottom, _dims(_last_out(prev)))
                bottom += _GAP
            bottom = place(kid, level + 1, bottom + (0 if prev is not None else 6)) + 0
            prev = kid
        if kids:
            bottom += 6
        fill = col("var(--surface-2)") if kids else col("var(--surface)")
        dash = ' stroke-dasharray="4 3"' if node["params"] and not node["trainable"] else ""
        parts[index] = (
            f'<rect x="{x}" y="{y}" width="{w}" height="{bottom - y}" rx="5" fill="{fill}" '
            f'stroke="{col("var(--outline)")}"{dash}/>'
        )
        return bottom

    height = place(info.root, 0, 8) + 8
    body = "\n".join(parts)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_W} {height}" width="{_W}" '
        f'height="{height}"><title>Model diagram</title>\n{body}\n</svg>'
    )


def _last_out(node: dict[str, Any]) -> list[list[int]]:
    """The output shapes of a module, or of the last call inside it."""
    if node.get("out_shapes"):
        return node["out_shapes"]
    best = max((n for n in _subtree(node) if "call" in n), key=lambda n: n["call"], default=None)
    return best["out_shapes"] if best and "out_shapes" in best else []
