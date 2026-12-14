"""Model visualisation data (ADR-0055, IND-293).

``ModelInfo`` is a plain-data description of a neural network: a tree of modules with
parameter counts and shapes. It never imports torch, so everything built on it runs and
is tested without torch, and in Pyodide. Only the reader added later (``inspect_model``)
touches a live model.

``ModelInfo.from_json`` is the one file-shaped input. It parses JSON (never pickle),
checks the schema and enforces hard limits, raising ``ValueError`` like ``parse_svg``.
"""

from __future__ import annotations

import asyncio
import base64
import json
import math
import struct
import sys
import threading
import zlib
from collections.abc import Iterator
from contextlib import nullcontext
from typing import Any
from xml.sax.saxutils import escape

MAX_MODULES = 20_000
MAX_DEPTH = 64
MAX_NAME_CHARS = 200
MAX_JSON_BYTES = 2_000_000
MAX_SHAPES = 64  # shapes listed per module, and parameters listed per module
MAX_DIMS = 16
MAX_FLOW_NODES = 5_000
MAX_FLOW_EDGES = 20_000
FLOW_OPS = ("placeholder", "get_attr", "call_function", "call_method", "call_module", "output")
FORMAT = "indah.modelinfo"
VERSION = 1

_REQUIRED = {"name", "type", "params", "trainable", "param_shapes", "children"}
_OPTIONAL = {"in_shapes", "out_shapes", "call"}


def _bad(path: str, why: str) -> ValueError:
    return ValueError(f"model info {path}: {why}")


def _text(value: Any, path: str) -> None:
    if not isinstance(value, str):
        raise _bad(path, "must be a string")
    if len(value) > MAX_NAME_CHARS:
        raise _bad(path, f"is longer than {MAX_NAME_CHARS} characters")


def _count(value: Any, path: str) -> None:
    if type(value) is not int or value < 0:
        raise _bad(path, "must be a non-negative integer")


def _shape(value: Any, path: str) -> None:
    if not isinstance(value, list) or len(value) > MAX_DIMS:
        raise _bad(path, f"must be a list of at most {MAX_DIMS} integers")
    for d in value:
        if type(d) is not int or d < 0:
            raise _bad(path, "must hold non-negative integers")


def _check_node(node: Any, path: str) -> None:
    """Check one module's own fields (not its children)."""
    if not isinstance(node, dict):
        raise _bad(path, "must be an object")
    keys = set(node)
    if keys - _REQUIRED - _OPTIONAL:
        raise _bad(path, f"has unknown keys {sorted(keys - _REQUIRED - _OPTIONAL)}")
    if _REQUIRED - keys:
        raise _bad(path, f"is missing {sorted(_REQUIRED - keys)}")
    _text(node["name"], f"{path}.name")
    _text(node["type"], f"{path}.type")
    _count(node["params"], f"{path}.params")
    _count(node["trainable"], f"{path}.trainable")
    if node["trainable"] > node["params"]:
        raise _bad(path, "has more trainable parameters than parameters")
    shapes = node["param_shapes"]
    if not isinstance(shapes, dict) or len(shapes) > MAX_SHAPES:
        raise _bad(f"{path}.param_shapes", f"must be an object of at most {MAX_SHAPES} entries")
    for key, shape in shapes.items():
        _text(key, f"{path}.param_shapes key")
        _shape(shape, f"{path}.param_shapes.{key}")
    if "call" in keys:
        _count(node["call"], f"{path}.call")
    for field in {"in_shapes", "out_shapes"} & keys:
        listed = node[field]
        if not isinstance(listed, list) or len(listed) > MAX_SHAPES:
            raise _bad(f"{path}.{field}", f"must be a list of at most {MAX_SHAPES} shapes")
        for s in listed:
            _shape(s, f"{path}.{field}")
    if not isinstance(node["children"], list):
        raise _bad(f"{path}.children", "must be a list")


def _validate(root: Any) -> int:
    """Check the whole tree iteratively; return the module count."""
    count = 0
    stack: list[tuple[Any, int, str]] = [(root, 1, "root")]
    while stack:
        node, depth, path = stack.pop()
        count += 1
        if count > MAX_MODULES:
            raise _bad(path, f"has more than {MAX_MODULES} modules")
        if depth > MAX_DEPTH:
            raise _bad(path, f"is deeper than {MAX_DEPTH} levels")
        _check_node(node, path)
        for i, child in enumerate(node["children"]):
            stack.append((child, depth + 1, f"{path}.children[{i}]"))
    return count


def _check_flow(flow: Any) -> None:
    """The dataflow: ``{"nodes": [{"op", "name", "target"}], "edges": [[from, to], ...]}``."""
    if not isinstance(flow, dict) or set(flow) != {"nodes", "edges"}:
        raise _bad("flow", "must be an object with nodes and edges")
    nodes, edges = flow["nodes"], flow["edges"]
    if not isinstance(nodes, list) or len(nodes) > MAX_FLOW_NODES:
        raise _bad("flow.nodes", f"must be a list of at most {MAX_FLOW_NODES}")
    if not isinstance(edges, list) or len(edges) > MAX_FLOW_EDGES:
        raise _bad("flow.edges", f"must be a list of at most {MAX_FLOW_EDGES}")
    for i, node in enumerate(nodes):
        if not isinstance(node, dict) or set(node) != {"op", "name", "target"}:
            raise _bad(f"flow.nodes[{i}]", "must be {op, name, target}")
        if node["op"] not in FLOW_OPS:
            raise _bad(f"flow.nodes[{i}].op", f"must be one of {FLOW_OPS}")
        _text(node["name"], f"flow.nodes[{i}].name")
        _text(node["target"], f"flow.nodes[{i}].target")
    for i, edge in enumerate(edges):
        ok = isinstance(edge, list) and len(edge) == 2
        if not ok or any(type(v) is not int or not 0 <= v < len(nodes) for v in edge):
            raise _bad(f"flow.edges[{i}]", "must be two node indexes")


class ModelInfo:
    """A validated tree of modules. ``root`` is the plain dict tree; do not mutate it.

    ``flow`` is the optional dataflow (``inspect_model(..., graph="fx")``): the operations the
    model performs and which result feeds which, so a skip connection is an edge that jumps over
    layers. When it could not be built, ``flow_note`` says why and the tree is all there is."""

    def __init__(
        self, root: dict[str, Any], flow: dict[str, Any] | None = None, flow_note: str = ""
    ) -> None:
        self.count = _validate(root)
        if flow is not None:
            _check_flow(flow)
        _text(flow_note, "flow_note")
        self.root = root
        self.flow = flow
        self.flow_note = flow_note

    def walk(self) -> Iterator[dict[str, Any]]:
        """Every module, parents before children, in declaration order."""
        stack = [self.root]
        while stack:
            node = stack.pop()
            yield node
            stack.extend(reversed(node["children"]))

    def to_json(self) -> str:
        doc: dict[str, Any] = {"format": FORMAT, "version": VERSION, "root": self.root}
        if self.flow is not None:
            doc["flow"] = self.flow
        if self.flow_note:
            doc["flow_note"] = self.flow_note
        text = json.dumps(doc, separators=(",", ":"))
        if len(text.encode()) > MAX_JSON_BYTES:
            raise ValueError(f"model info is larger than {MAX_JSON_BYTES} bytes")
        return text

    @classmethod
    def from_json(cls, text: str | bytes) -> ModelInfo:
        raw = text if isinstance(text, bytes) else text.encode()
        if len(raw) > MAX_JSON_BYTES:
            raise ValueError(f"model info is larger than {MAX_JSON_BYTES} bytes")
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError) as e:
            raise ValueError(f"model info is not valid JSON: {e.__class__.__name__}") from None
        if not isinstance(data, dict) or data.get("format") != FORMAT:
            raise ValueError(f"model info: not an {FORMAT} document")
        if data.get("version") != VERSION:
            raise ValueError(f"model info: unsupported version {data.get('version')!r}")
        if set(data) - {"format", "version", "root", "flow", "flow_note"} or "root" not in data:
            raise ValueError("model info: unknown top-level keys")
        return cls(data["root"], data.get("flow"), data.get("flow_note", ""))


def _shapes(value: Any) -> list[list[int]]:
    """Shapes of the tensors in a hook argument or output (duck-typed on ``.shape``)."""
    if isinstance(value, (list, tuple)):
        found: list[list[int]] = []
        for item in value:
            found.extend(_shapes(item))
        return found[:MAX_SHAPES]
    shape = getattr(value, "shape", None)
    try:
        dims = [int(d) for d in shape]  # type: ignore[union-attr]
    except TypeError:
        return []
    return [dims] if len(dims) <= MAX_DIMS else []


def _read(model: Any) -> dict[str, Any]:
    """The module tree of ``model`` as ModelInfo nodes, without shapes. Iterative."""
    root = _node(model, "")
    seen = 1
    stack = [(model, root)]
    while stack:
        module, node = stack.pop()
        for child_name, child in module.named_children():
            seen += 1
            if seen > MAX_MODULES:
                raise ValueError(f"model has more than {MAX_MODULES} modules")
            path = f"{node['name']}.{child_name}" if node["name"] else str(child_name)
            sub = _node(child, path)
            node["children"].append(sub)
            stack.append((child, sub))
    return root


def _node(module: Any, path: str) -> dict[str, Any]:
    params = list(module.parameters())
    return {
        "name": path,
        "type": type(module).__name__,
        "params": sum(int(p.numel()) for p in params),
        "trainable": sum(int(p.numel()) for p in params if p.requires_grad),
        "param_shapes": {
            str(n): [int(d) for d in p.shape] for n, p in module.named_parameters(recurse=False)
        },
        "children": [],
    }


def inspect_model(model: Any, example_input: Any = None, *, graph: str = "modules") -> ModelInfo:
    """Describe a live model, duck-typed; torch is imported only if it is needed.

    The model must be a module object from your own code; never load one from a file a visitor
    sent (``torch.load`` runs arbitrary code). With ``example_input`` one forward pass runs under
    ``no_grad`` in eval mode and records each module's input and output shapes and the order in
    which modules were first called. Hooks are removed and the training flags restored afterwards.

    ``graph="fx"`` also builds the dataflow with ``torch.fx.symbolic_trace``, so a skip connection
    shows as an edge that jumps over layers. Symbolic tracing runs your model's own ``forward`` on
    placeholders (no data, no weights read). Models it cannot trace (data-dependent control flow,
    most Hugging Face models without their own tracer) keep the plain tree, and ``flow_note`` says
    why.
    """
    if graph not in ("modules", "fx"):
        raise ValueError("graph must be 'modules' or 'fx'")
    root = _read(model)
    if example_input is not None:
        _trace_shapes(model, root, example_input)
    flow, note = _fx_flow(model) if graph == "fx" else (None, "")
    return ModelInfo(root, flow, note)


def _fx_flow(model: Any) -> tuple[dict[str, Any] | None, str]:
    """``(flow, "")`` from torch.fx, or ``(None, why)`` when the model cannot be traced."""
    try:
        import torch.fx as fx  # the user's own dependency; indah never installs it
    except ImportError:
        return None, "torch.fx is not available, so only the module tree is shown"
    try:
        gm = fx.symbolic_trace(model)
        nodes = list(gm.graph.nodes)
        if len(nodes) > MAX_FLOW_NODES:
            return None, f"the model has more than {MAX_FLOW_NODES} operations; showing the tree"
        index = {id(n): i for i, n in enumerate(nodes)}
        flow_nodes = [
            {
                "op": str(n.op),
                "name": str(n.name)[:MAX_NAME_CHARS],
                "target": str(getattr(n.target, "__name__", n.target))[:MAX_NAME_CHARS],
            }
            for n in nodes
        ]
        edges = [[index[id(a)], i] for i, n in enumerate(nodes) for a in n.all_input_nodes]
    except Exception as e:  # tracing runs the user's forward: any error means "cannot trace"
        why = str(e).strip().splitlines()[0][:160] if str(e).strip() else ""
        return (
            None,
            f"torch.fx could not trace this model ({type(e).__name__}: {why}); showing the tree",
        )
    if len(edges) > MAX_FLOW_EDGES:
        return None, f"the model has more than {MAX_FLOW_EDGES} connections; showing the tree"
    return {"nodes": flow_nodes, "edges": edges}, ""


def _trace_shapes(model: Any, root: dict[str, Any], example_input: Any) -> None:
    by_path: dict[str, tuple[Any, dict[str, Any]]] = {}
    stack = [(model, root)]
    while stack:
        module, node = stack.pop()
        by_path[node["name"]] = (module, node)
        kids = [c for _, c in module.named_children()]
        stack.extend(zip(kids, node["children"], strict=True))
    calls = [0]
    handles = []

    def hook_for(node: dict[str, Any]) -> Any:
        def hook(_module: Any, args: Any, output: Any) -> None:
            if "call" in node:
                return
            node["call"] = calls[0]
            calls[0] += 1
            node["in_shapes"] = _shapes(args)
            node["out_shapes"] = _shapes(output)

        return hook

    flags = [(m, m.training) for m in model.modules()]
    no_grad = sys.modules["torch"].no_grad() if "torch" in sys.modules else nullcontext()
    try:
        for module, node in by_path.values():
            handles.append(module.register_forward_hook(hook_for(node)))
        model.eval()
        with no_grad:
            model(*example_input) if isinstance(example_input, tuple) else model(example_input)
    finally:
        for h in handles:
            h.remove()
        for m, flag in flags:
            m.training = flag


ROOT_ID = "(model)"  # parentheses cannot occur in an attribute path, so it never collides


def _id(node: dict[str, Any]) -> str:
    return node["name"] or ROOT_ID


def _short(n: int) -> str:
    for unit, size in (("B", 1_000_000_000), ("M", 1_000_000), ("K", 1_000)):
        if n >= size:
            return f"{n / size:.1f}{unit}".replace(".0", "")
    return str(n)


def _dims(shapes: list[list[int]]) -> str:
    return " and ".join("x".join(map(str, s)) for s in shapes[:2])


def _visible(info: ModelInfo, depth: int, expanded: frozenset[str]) -> dict[str, dict[str, Any]]:
    """The modules shown, by id, mapped to the module (or collapsed block) that stands for them."""
    shown: dict[str, dict[str, Any]] = {}
    stack = [(info.root, 0)]
    while stack:
        node, level = stack.pop()
        shown[_id(node)] = node
        if level < depth or _id(node) in expanded:
            stack.extend((c, level + 1) for c in reversed(node["children"]))
    return shown


def model_graph(
    info: ModelInfo,
    depth: int = 3,
    expanded: frozenset[str] | set[str] = frozenset(),
    flow: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``(nodes, edges)`` for a ``Graph(layout="layered", directed=True)``.

    The module tree drawn parent to child down to ``depth`` levels; a module deeper than that
    collapses into its ancestor, whose label says how many modules it holds. Ids in ``expanded``
    show their children. A node's radius follows its parameter count, ``group`` is its class,
    and a frozen module has a dashed outline. When ``info`` has shapes, dashed edges join the
    modules in the order they were first called, labelled with the shape that flows along.

    With ``flow=True`` and a dataflow in ``info`` (``inspect_model(..., graph="fx")``), the edges
    are the real data connections instead: modules (collapsed as above), the operations between
    them (``add``, ``flatten``...) and the input and output, so a skip connection is an edge that
    jumps over layers (drawn thicker and in colour when it spans more than three operations).
    Without a dataflow this is the plain tree.
    """
    shown = _visible(info, depth, frozenset(expanded))
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    rep: dict[str, str] = {}  # every module name -> the shown node standing for it
    stack = [(info.root, _id(info.root))]
    while stack:
        node, shown_as = stack.pop()
        node_id = _id(node)
        if node_id in shown:
            shown_as = node_id
        rep[node["name"]] = shown_as
        stack.extend((c, shown_as) for c in node["children"])
    for node_id, node in shown.items():
        held = sum(1 for _ in _subtree(node)) - 1
        folded = bool(node["children"]) and not any(_id(c) in shown for c in node["children"])
        leaf_name = (
            node["name"] if flow and info.flow is not None else node["name"].rsplit(".", 1)[-1]
        )
        text = f"{leaf_name}: {node['type']}" if leaf_name else node["type"]
        if folded:
            text += f" ({held} inside)"
        if node["params"]:
            text += f", {_short(node['params'])} params"
        spec: dict[str, Any] = {
            "id": node_id,
            "label": text,
            "group": node["type"],
            "size": round(5 + 2.5 * min(5.0, math.log10(1 + node["params"])), 1),
        }
        if node["params"] and not node["trainable"]:
            spec["dash"] = True
        nodes.append(spec)
        for child in node["children"]:
            if _id(child) in shown:
                edges.append({"source": node_id, "target": _id(child), "id": f"c:{_id(child)}"})
    if flow and info.flow is not None:
        return _flow_graph(info.flow, {n["id"]: n for n in nodes}, rep)
    order = sorted(
        (n for n in info.walk() if "call" in n and not n["children"]), key=lambda n: n["call"]
    )
    last: dict[str, Any] | None = None
    seen: set[tuple[str, str]] = set()
    for node in order:
        here = rep[node["name"]]
        if last is not None and rep[last["name"]] != here:
            pair = (rep[last["name"]], here)
            if pair not in seen:
                seen.add(pair)
                edge = {
                    "source": pair[0],
                    "target": pair[1],
                    "id": f"f:{pair[0]}>{pair[1]}",
                    "dash": True,
                }
                if last["out_shapes"]:
                    edge["label"] = _dims(last["out_shapes"])
                edges.append(edge)
        last = node
    return nodes, edges


FLOW_SKIP_SPAN = 3


def _flow_graph(
    flow: dict[str, Any], specs: dict[str, dict[str, Any]], rep: dict[str, str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The dataflow projected onto the modules that are shown (see ``model_graph``)."""
    ids: list[str | None] = []
    extra: dict[str, dict[str, Any]] = {}
    for i, n in enumerate(flow["nodes"]):
        if n["op"] == "call_module":
            ids.append(rep.get(n["target"]))
        elif n["op"] == "get_attr":
            ids.append(None)  # a parameter or buffer read: not a connection between layers
        elif n["op"] in ("placeholder", "output"):
            node_id = f"flow:{n['op']}:{i}"
            extra[node_id] = {"id": node_id, "label": n["name"], "group": n["op"], "size": 4}
            ids.append(node_id)
        else:
            node_id = f"flow:{i}"
            extra[node_id] = {"id": node_id, "label": n["target"], "group": "op", "size": 3.5}
            ids.append(node_id)
    edges: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    used: list[str] = []
    for a, b in flow["edges"]:
        src, dst = ids[a], ids[b]
        if src is None or dst is None or src == dst or (src, dst) in seen:
            continue
        seen.add((src, dst))
        edge: dict[str, Any] = {"source": src, "target": dst, "id": f"d:{src}>{dst}"}
        if b - a > FLOW_SKIP_SPAN:
            edge.update(color="#be185d", width=2.5, opacity=0.9)
        edges.append(edge)
        used += [src, dst]
    keep = dict.fromkeys(used)
    nodes = [specs[i] if i in specs else extra[i] for i in keep]
    return nodes, edges


def _subtree(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(n["children"])


def describe(info: ModelInfo, node_id: str | None) -> tuple[str, dict[str, list[Any]]]:
    """Plain text and a parameter table (a ``DataFrame`` source) for the selected module."""
    node = next((n for n in info.walk() if _id(n) == node_id), None)
    if node is None:
        return "Select a module to see its shapes and parameters.", {"columns": [], "rows": []}
    lines = [
        f"{node['name'] or 'model'}: {node['type']}",
        f"{node['params']:,} parameters, {node['trainable']:,} trainable",
    ]
    if node.get("in_shapes"):
        lines.append(f"in: {_dims(node['in_shapes'])}")
    if node.get("out_shapes"):
        lines.append(f"out: {_dims(node['out_shapes'])}")
    rows = [[k, "x".join(map(str, v))] for k, v in node["param_shapes"].items()]
    return "\n".join(lines), {"columns": ["parameter", "shape"], "rows": rows}


def ModelView(
    info: ModelInfo,
    *,
    depth: int = 3,
    height: int = 480,
    selected: Any = None,
    flow: bool = False,
) -> Any:
    """The architecture as a ``Graph`` with a detail panel and a text outline.

    Select a module to see its shapes and parameters; selecting a block that was collapsed opens
    it (the rest of the graph keeps its place). The outline below is the keyboard and screen
    reader path. Pass ``selected`` (a ``Signal[str | None]``) to share the selected module with
    another view, such as ``HistogramView``. Build it inside a per-session builder if the app
    serves more than one person. ``flow=True`` draws the dataflow (``inspect_model(...,
    graph="fx")``) instead of the module tree; if it could not be built, the tree is shown and
    the first line of the detail panel says why.
    """
    from . import components as c
    from .reactive import Signal, batch, computed, effect

    selected = selected if selected is not None else Signal(None)
    expanded: Signal[frozenset[str]] = Signal(frozenset())

    def open_selected() -> None:
        sel = selected.value
        if sel and sel not in expanded.peek():
            batch(lambda: expanded.set(expanded.peek() | {sel}))

    effect(open_selected)
    graph_data = computed(lambda: model_graph(info, depth, expanded.value, flow))
    note = f"{info.flow_note}\n" if flow and info.flow is None and info.flow_note else ""
    detail = computed(lambda: describe(info, selected.value))
    graph = c.Graph(
        lambda: graph_data.value[0],
        lambda: graph_data.value[1],
        layout="layered",
        directed=True,
        update="keep",
        height=height,
        selected=selected,
        label="Model architecture",
    )
    return c.Column(
        [
            graph,
            c.Text(lambda: note + detail.value[0], variant="mono"),
            c.DataFrame(lambda: detail.value[1], label="Parameters"),
            c.Expander([c.JsonTree(info.root, expanded=2)], label="Outline"),
        ]
    )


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


PROBE_MAX_EVERY = 10_000
PROBE_MAX_BINS = 256
PROBE_MAX_STEPS = 100_000
PROBE_MAX_HISTS = 500
PROBE_MAX_LAYERS = 256


def _ceiling(name: str, value: int, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{name} must be an integer from {low} to {high}, got {value!r}")
    return value


def _summarise(torch: Any, out: Any, bins: int) -> Any:
    """One 1-D tensor on the output's device: mean, std, absmax, zero fraction, min, max, dead
    fraction, then ``bins`` histogram counts. Nothing leaves the device."""
    x = out.detach().float()
    flat = x.reshape(-1)
    lo, hi = flat.min(), flat.max()
    chans = x.abs().amax(dim=[d for d in range(x.dim()) if d != 1]) if x.dim() > 1 else flat.abs()
    head = torch.stack(
        [
            flat.mean(),
            flat.std() if flat.numel() > 1 else flat.new_zeros(()),
            flat.abs().max(),
            (flat == 0).float().mean(),
            lo,
            hi,
            (chans == 0).float().mean(),
        ]
    )
    return torch.cat([head, torch.histc(flat, bins=bins, min=0, max=0)])


def _grad_norm(torch: Any, params: list[Any]) -> Any:
    return torch.stack([p.grad.detach().float().norm() for p in params]).norm().reshape(1)


def _to_host(torch: Any, tensors: list[Any]) -> list[float]:
    """The single device-to-host transfer of a sampled step."""
    return torch.cat(tensors).tolist()


class TrainingProbe:
    """Cheap training diagnostics for a PyTorch model (ADR-0055).

    Attach it, then call ``probe.step(step, loss=..., lr=...)`` once per iteration after
    ``loss.backward()``. Every ``every``-th training forward pass the leaf modules reduce their
    outputs on the device (mean, std, absolute max, zero fraction, dead-channel fraction and a
    fixed-bin histogram); ``step`` adds the gradient norm of each layer, makes **one** host
    transfer and publishes one plain dict to ``probe.topic`` with ``publish_threadsafe``, so it
    works from a worker thread. Gradients are read from ``p.grad``: no backward hooks. A hook
    stores only small reduced tensors and the probe keeps none after ``step``. ``remove()`` (or
    ``with probe:``) detaches every hook.

    ``every`` is 1 to 10,000, ``bins`` 4 to 256, ``max_steps`` (sampled records before the probe
    goes quiet) up to 100,000, ``keep_hists`` (records replayed to a late subscriber) up to 500
    and ``max_layers`` up to 256; more leaf modules than ``max_layers`` raises ``ValueError``
    unless ``layers=`` names the ones to watch. The dead fraction is the share of channels
    (dimension 1) that are zero for the whole batch; it is only meaningful after a ReLU-family
    activation. Use it from your own training code on a module you built yourself.
    """

    def __init__(
        self,
        model: Any,
        *,
        every: int = 10,
        bins: int = 32,
        max_steps: int = 5000,
        keep_hists: int = 50,
        max_layers: int = 64,
        layers: list[str] | None = None,
    ) -> None:
        import torch  # the user's own dependency; indah never installs it

        self._torch = torch
        self.every = _ceiling("every", every, 1, PROBE_MAX_EVERY)
        self.bins = _ceiling("bins", bins, 4, PROBE_MAX_BINS)
        self.max_steps = _ceiling("max_steps", max_steps, 1, PROBE_MAX_STEPS)
        keep = _ceiling("keep_hists", keep_hists, 1, PROBE_MAX_HISTS)
        max_layers = _ceiling("max_layers", max_layers, 1, PROBE_MAX_LAYERS)
        from .push import Topic

        self.topic: Topic[dict[str, Any]] = Topic("modelviz.training", replay=keep)
        self.records = 0
        self._model = model
        self._seen = 0  # training forward passes of the root module
        self._sampling = False
        self._pending: dict[str, Any] = {}  # layer name -> a small reduced tensor on the device
        self._handles: list[Any] = []
        self._owners: dict[str, Any] = {}  # layer name -> module, for the gradient norms
        leaves = [(n, m) for n, m in model.named_modules() if n and not list(m.children())]
        if layers is not None:
            wanted = set(layers)
            unknown = wanted - {n for n, _ in leaves}
            if unknown:
                raise ValueError(f"unknown layer names {sorted(unknown)[:5]}")
            leaves = [(n, m) for n, m in leaves if n in wanted]
        if len(leaves) > max_layers:
            raise ValueError(
                f"{len(leaves)} leaf modules; pass layers=[...] or raise max_layers (at most "
                f"{PROBE_MAX_LAYERS})"
            )
        self._handles.append(model.register_forward_pre_hook(self._begin))
        for name, module in leaves:
            self._owners[name] = module
            self._handles.append(module.register_forward_hook(self._hook(name)))

    def _begin(self, module: Any, args: Any) -> None:
        if module.training:
            self._sampling = self.records < self.max_steps and self._seen % self.every == 0
            self._seen += 1
        else:
            self._sampling = False

    def _hook(self, name: str) -> Any:
        def hook(_module: Any, _args: Any, output: Any) -> None:
            if not self._sampling:
                return
            tensor = output[0] if isinstance(output, (tuple, list)) and output else output
            if hasattr(tensor, "detach"):
                self._pending[name] = _summarise(self._torch, tensor, self.bins)

        return hook

    def step(self, step: int, *, loss: float | None = None, lr: float | None = None) -> bool:
        """Publish this iteration's record if it was sampled; return whether it was."""
        if not self._pending:
            return False
        torch = self._torch
        acts = self._pending
        self._pending = {}
        self._sampling = False
        grads: dict[str, Any] = {}
        for name, module in self._owners.items():
            own = [p for p in module.parameters(recurse=False) if p.grad is not None]
            if own:
                grads[name] = _grad_norm(torch, own)
        names = list(acts)
        flat = _to_host(torch, [*acts.values(), *grads.values()])
        width = 7 + self.bins
        layers: dict[str, dict[str, Any]] = {}
        for i, name in enumerate(names):
            v = flat[i * width : (i + 1) * width]
            layers[name] = {
                "mean": v[0],
                "std": v[1],
                "absmax": v[2],
                "zero": v[3],
                "min": v[4],
                "max": v[5],
                "dead": v[6],
                "hist": v[7:],
                "grad": None,
            }
        for j, name in enumerate(grads):
            if name in layers:
                layers[name]["grad"] = flat[len(names) * width + j]
        self.records += 1
        self.topic.publish_threadsafe(
            {"step": int(step), "loss": loss, "lr": lr, "layers": layers, "bins": self.bins}
        )
        return True

    def remove(self) -> None:
        """Detach every hook. Safe to call twice."""
        for handle in self._handles:
            handle.remove()
        self._handles = []
        self._pending = {}

    def __enter__(self) -> TrainingProbe:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.remove()


def _log10(value: Any) -> float | None:
    if not isinstance(value, (int, float)) or value != value:
        return None
    return math.log10(max(float(value), 1e-12))


def TrainingView(
    stream: Any,
    *,
    layers: list[str] | None = None,
    max_steps: int = 5000,
    max_layers: int = 64,
    chart_layers: int = 6,
) -> Any:
    """Live training diagnostics from a ``Stream`` of ``TrainingProbe`` records.

    Draws the loss and the learning rate, the gradient norm of a few layers over steps, and
    three layer-by-step heatmaps: gradient norm (as log10), the share of dead channels and the
    activation standard deviation. Hold the stream with ``ctx.tail(probe.topic)``. ``layers``
    names the rows (default: the layers of the first record, so pass it if the stream starts
    empty); more than ``max_layers`` (at most 64) raises ``ValueError``. ``chart_layers`` layers,
    evenly spaced, get a line each. Records past ``max_steps`` are not drawn.
    """
    from . import components as c

    max_steps = _ceiling("max_steps", max_steps, 1, PROBE_MAX_STEPS)
    max_layers = _ceiling("max_layers", max_layers, 1, 64)
    chart_layers = _ceiling("chart_layers", chart_layers, 1, 12)
    names = list(layers) if layers is not None else None
    if names is None:
        first = next((r for r in stream.value if isinstance(r, dict) and r.get("layers")), None)
        if first is None:
            raise ValueError("TrainingView needs layers=[...] when its stream has no record yet")
        names = list(first["layers"])
    if len(names) > max_layers:
        raise ValueError(f"{len(names)} layers; pass layers=[...] of at most {max_layers}")
    step = max(1, len(names) // chart_layers)
    shown = names[::step][:chart_layers]
    loss = c.Chart(series=["loss"], title="Loss", x_label="step", height=200)
    lr = c.Chart(series=["learning rate"], title="Learning rate", x_label="step", height=140)
    grad_lines = c.Chart(
        series=[{"label": n} for n in shown], title="Gradient norm", x_label="step", height=220
    )
    maps = {
        "grad": c.Heatmap(title="Gradient norm (log10)", row_labels=names, origin="top"),
        "dead": c.Heatmap(title="Dead channels", row_labels=names, origin="top", zmin=0, zmax=1),
        "std": c.Heatmap(title="Activation std", row_labels=names, origin="top"),
    }
    seen = [0]

    def draw(record: Any) -> None:
        if seen[0] >= max_steps or not isinstance(record, dict) or "layers" not in record:
            return
        rows = record.get("layers") or {}
        x = record.get("step", seen[0])
        seen[0] += 1
        loss.push(x, record.get("loss"))
        lr.push(x, record.get("lr"))
        grad_lines.push(x, *[(rows.get(n) or {}).get("grad") for n in shown])
        maps["grad"].push_column([_log10((rows.get(n) or {}).get("grad")) for n in names])
        maps["dead"].push_column([(rows.get(n) or {}).get("dead") for n in names])
        maps["std"].push_column([(rows.get(n) or {}).get("std") for n in names])

    def clear() -> None:
        seen[0] = 0
        for comp in (loss, lr, grad_lines, *maps.values()):
            comp.clear()

    def on_change(kind: str, rows: list[Any]) -> None:
        if kind == "replace":
            clear()
        for record in rows:
            draw(record)

    for record in stream.value:
        draw(record)
    stream.listen(on_change)
    return c.Column(
        [loss, lr, grad_lines, maps["grad"], maps["dead"], maps["std"]],
    )


def _bin_edges(lo: float, hi: float, bins: int) -> list[str]:
    step = (hi - lo) / bins if bins else 0.0
    edges = [f"{lo + step * i:.3g}" for i in range(bins)]
    # a category axis merges equal labels, which would merge bins: keep every label unique
    return edges if len(set(edges)) == len(edges) else [f"{i}: {e}" for i, e in enumerate(edges)]


def HistogramView(
    stream: Any,
    *,
    selected: Any = None,
    layers: list[str] | None = None,
    keep_hists: int = 50,
) -> Any:
    """A layer's activation histogram, and a ``Timeline`` to scrub back through sampled steps.

    The layer is ``selected`` (share ``ModelView(..., selected=sel)`` and a click on the
    architecture picks it) or, with no signal given, a ``Select`` of ``layers``. The timeline
    spans the last ``keep_hists`` records (at most 500) as "latest", "1 back" and so on, because a
    ``Timeline`` has a fixed set of points; a slot with no record yet shows the oldest one.
    """
    from . import components as c
    from .reactive import Signal, computed

    keep = _ceiling("keep_hists", keep_hists, 1, PROBE_MAX_HISTS)
    names = list(layers) if layers is not None else []
    if not names:
        first = next((r for r in stream.value if isinstance(r, dict) and r.get("layers")), None)
        names = list(first["layers"]) if first else []
    own = selected is None
    if own and not names:
        raise ValueError("HistogramView needs layers=[...] when its stream has no record yet")
    pick: Signal[str | None] = Signal(names[0] if names else None) if own else selected
    age = Signal(0)

    def current() -> tuple[str | None, Any]:
        records = [r for r in stream.value if isinstance(r, dict) and "layers" in r][-keep:]
        if not records:
            return pick.value, None
        record = records[max(0, len(records) - 1 - age.value)]
        return pick.value, record

    def rows() -> list[list[Any]]:
        layer, record = current()
        entry = (record or {}).get("layers", {}).get(layer) if layer else None
        hist = (entry or {}).get("hist") or []
        if not hist:
            return []
        edges = _bin_edges(float(entry.get("min", 0.0)), float(entry.get("max", 1.0)), len(hist))
        return [[e, h] for e, h in zip(edges, hist, strict=True)]

    def title() -> str:
        layer, record = current()
        if not layer:
            return "Select a layer in the architecture to see its histogram."
        if record is None:
            return f"{layer}: no samples yet"
        return f"{layer}: activations at step {record.get('step')}"

    chart = c.Chart(
        rows,
        series=[{"label": "count", "kind": "bars"}],
        x_scale="category",
        title="Activation histogram",
        height=220,
    )
    scrub = c.Timeline(
        age,
        list(range(keep)),
        labels=lambda a: "latest" if a == 0 else f"{a} back",
        label="Sampled step",
    )
    children: list[Any] = []
    if own:
        children.append(c.Select(pick, options=names, label="Layer"))
    children += [c.Text(computed(title), variant="label"), chart, scrub]
    return c.Column(children)


# ---- Trace: one input's activations, reduced on the device (ADR-0056, IND-305) ----------

TRACE_MAX_CHANNELS = 128
TRACE_MAX_SIDE = 128
TRACE_MAX_VALUES = 256
TRACE_MAX_LAYERS = 512
TRACE_MAX_JSON_BYTES = 32_000_000
TRACE_FORMAT = "indah.trace"
TRACE_VERSION = 1
TRACE_QUEUE_SECONDS = 30.0

_trace_slots = threading.BoundedSemaphore(1)


class TraceBusy(RuntimeError):
    """Another trace holds the only slot and did not finish in time."""


def set_trace_limit(limit: int) -> None:
    """How many forward passes ``atrace`` may run at once (default 1; at most 8)."""
    global _trace_slots
    _trace_slots = threading.BoundedSemaphore(_ceiling("limit", limit, 1, 8))


def _evenly(n: int, keep: int) -> list[int]:
    if n <= keep:
        return list(range(n))
    return [round(i * (n - 1) / (keep - 1)) for i in range(keep)] if keep > 1 else [0]


def _reduce(
    torch: Any, out: Any, max_channels: int, max_side: int, max_values: int, weight: Any = None
) -> Any:
    """``(kind, dims, tensor)``: a 1-D device tensor of 4 stats then the reduced payload.

    ``map`` (4-D, the first item's channels as 0..255 tiles), ``grid`` (3-D, tokens by width as
    one tile) or ``vector`` (2-D, up to ``max_values`` raw values; when ``weight`` is a 2-D matrix
    its rows and columns are sampled the same way and appended, ``dims`` is then ``(n, rows,
    cols)``). Nothing leaves the device.
    """
    x = out.detach().float()
    spread = x.std() if x.numel() > 1 else x.new_zeros(())
    stats = torch.stack([x.min(), x.max(), x.mean(), spread])
    if x.dim() == 2:
        item = x[0]
        keep = _evenly(item.shape[0], max_values)
        if weight is not None and getattr(weight, "dim", lambda: 0)() == 2:
            w = weight.detach().float()
            rows, cols = _evenly(w.shape[0], max_values), _evenly(w.shape[1], max_values)
            return (
                "vector",
                (len(keep), len(rows), len(cols)),
                torch.cat([stats, item[keep], w[rows][:, cols].reshape(-1)]),
            )
        return "vector", (len(keep),), torch.cat([stats, item[keep]])
    if x.dim() not in (3, 4):
        return "none", (), stats
    if x.dim() == 4:
        item = x[0]
        item = item[_evenly(item.shape[0], max_channels)]
    else:
        item = x[0].unsqueeze(0)
    h, w = item.shape[-2:]
    if h > max_side or w > max_side:
        pool = torch.nn.functional.adaptive_avg_pool2d
        item = pool(item.unsqueeze(0), (min(h, max_side), min(w, max_side)))[0]
    lo, hi = item.min(), item.max()
    tile = ((item - lo) / (hi - lo + 1e-12) * 255).round().clamp(0, 255)
    c, th, tw = item.shape
    return (
        ("map" if x.dim() == 4 else "grid"),
        (int(c), int(th), int(tw)),
        torch.cat([stats, tile.reshape(-1)]),
    )


def _finite(v: Any) -> float:
    return float(v) if isinstance(v, (int, float)) and math.isfinite(v) else 0.0


class Trace:
    """One input's journey through a model: per layer a shape, stats and a reduced tile set.

    ``layers`` is a list of plain dicts in call order: ``name``, ``kind`` (``map``, ``grid``,
    ``vector`` or ``none``), ``shape`` (the full output), ``min``, ``max``, ``mean``, ``std``,
    ``tiles`` (``{"c", "h", "w", "data"}`` with ``data`` a base64 string of ``c*h*w`` bytes, a
    layer's channels or a token grid normalised to 0..255 per layer) and ``values`` (a vector
    layer's raw numbers). ``to_json`` and ``from_json`` use plain JSON, never pickle, and check
    every limit.
    """

    def __init__(self, input_shape: list[int], layers: list[dict[str, Any]]) -> None:
        _shape(input_shape, "trace.input_shape")
        if len(layers) > TRACE_MAX_LAYERS:
            raise ValueError(f"a trace has at most {TRACE_MAX_LAYERS} layers")
        for i, layer in enumerate(layers):
            self._check(layer, f"trace.layers[{i}]")
        self.input_shape, self.layers = input_shape, layers

    @staticmethod
    def _check(layer: Any, path: str) -> None:
        keys = {"name", "kind", "shape", "min", "max", "mean", "std", "tiles", "values"}
        if not isinstance(layer, dict) or not keys <= set(layer) <= keys | {"weights"}:
            raise _bad(path, f"must be an object with {sorted(keys)} and optionally weights")
        _text(layer["name"], f"{path}.name")
        if layer["kind"] not in ("map", "grid", "vector", "none"):
            raise _bad(f"{path}.kind", "must be map, grid, vector or none")
        _shape(layer["shape"], f"{path}.shape")
        for stat in ("min", "max", "mean", "std"):
            if not isinstance(layer[stat], (int, float)) or isinstance(layer[stat], bool):
                raise _bad(f"{path}.{stat}", "must be a number")
            if not math.isfinite(layer[stat]):
                raise _bad(f"{path}.{stat}", "must be finite")
        tiles, values = layer["tiles"], layer["values"]
        if (layer["kind"] in ("map", "grid")) != (tiles is not None):
            raise _bad(f"{path}.tiles", "must be present exactly for map and grid layers")
        if (layer["kind"] == "vector") != (values is not None):
            raise _bad(f"{path}.values", "must be present exactly for vector layers")
        if tiles is not None:
            if not isinstance(tiles, dict) or set(tiles) != {"c", "h", "w", "data"}:
                raise _bad(f"{path}.tiles", "must be {c, h, w, data}")
            c, h, w = tiles["c"], tiles["h"], tiles["w"]
            for n, hi in ((c, TRACE_MAX_CHANNELS), (h, TRACE_MAX_SIDE), (w, TRACE_MAX_SIDE)):
                if type(n) is not int or not 1 <= n <= hi:
                    raise _bad(f"{path}.tiles", "has a size outside the limits")
            try:
                raw = base64.b64decode(tiles["data"], validate=True)
            except (ValueError, TypeError):
                raise _bad(f"{path}.tiles.data", "is not base64") from None
            if len(raw) != c * h * w:
                raise _bad(f"{path}.tiles.data", "does not match c * h * w bytes")
        if values is not None:
            if not isinstance(values, list) or len(values) > TRACE_MAX_VALUES:
                raise _bad(f"{path}.values", f"must be a list of at most {TRACE_MAX_VALUES}")
            if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in values):
                raise _bad(f"{path}.values", "must hold finite numbers")
        weights = layer.get("weights")
        if weights is not None:
            if layer["kind"] != "vector" or not isinstance(weights, list):
                raise _bad(f"{path}.weights", "is only for a vector layer, as a list of rows")
            if not 1 <= len(weights) <= TRACE_MAX_VALUES:
                raise _bad(f"{path}.weights", f"must have 1 to {TRACE_MAX_VALUES} rows")
            for row in weights:
                ok = isinstance(row, list) and 1 <= len(row) <= TRACE_MAX_VALUES
                if not ok or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in row):
                    raise _bad(f"{path}.weights", "must be rows of finite numbers")
            if len({len(r) for r in weights}) != 1:
                raise _bad(f"{path}.weights", "rows must all be the same length")

    def to_json(self) -> str:
        text = json.dumps(
            {
                "format": TRACE_FORMAT,
                "version": TRACE_VERSION,
                "input_shape": self.input_shape,
                "layers": self.layers,
            },
            separators=(",", ":"),
        )
        if len(text.encode()) > TRACE_MAX_JSON_BYTES:
            raise ValueError(f"trace is larger than {TRACE_MAX_JSON_BYTES} bytes")
        return text

    @classmethod
    def from_json(cls, text: str | bytes) -> Trace:
        raw = text if isinstance(text, bytes) else text.encode()
        if len(raw) > TRACE_MAX_JSON_BYTES:
            raise ValueError(f"trace is larger than {TRACE_MAX_JSON_BYTES} bytes")
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError) as e:
            raise ValueError(f"trace is not valid JSON: {e.__class__.__name__}") from None
        if not isinstance(data, dict) or data.get("format") != TRACE_FORMAT:
            raise ValueError(f"trace: not an {TRACE_FORMAT} document")
        if data.get("version") != TRACE_VERSION:
            raise ValueError(f"trace: unsupported version {data.get('version')!r}")
        if set(data) != {"format", "version", "input_shape", "layers"}:
            raise ValueError("trace: unknown top-level keys")
        if not isinstance(data["layers"], list):
            raise ValueError("trace: layers must be a list")
        return cls(data["input_shape"], data["layers"])

    def tile_bytes(self, index: int) -> bytes:
        """The raw ``c * h * w`` tile bytes of layer ``index`` (empty for a layer with none)."""
        tiles = self.layers[index]["tiles"]
        return base64.b64decode(tiles["data"]) if tiles else b""


def _first_shape(output: Any) -> Any:
    if isinstance(output, (list, tuple)):
        return next((t for t in map(_first_shape, output) if t is not None), None)
    return output if hasattr(output, "detach") and hasattr(output, "shape") else None


def trace(
    model: Any,
    x: Any,
    *,
    preprocess: Any = None,
    max_channels: int = 64,
    max_side: int = 64,
    max_values: int = 64,
) -> Trace:
    """Run one forward pass of ``model`` on ``x`` and capture every leaf layer's activations.

    ``preprocess`` (optional) turns the raw input into the tensor the model takes; decode and
    size-check a visitor's picture or prompt there. The pass runs under ``no_grad`` in eval mode;
    each leaf module's output is reduced on the device (a normalised tile set capped at
    ``max_channels`` channels and ``max_side`` pixels, or up to ``max_values`` values) and moved
    to the host once per layer. Hooks are removed and training flags restored even on error, and
    no tensor is kept. Pass a module from your own code, never one loaded from a visitor's file.
    """
    import torch  # the user's own dependency; indah never installs it

    max_channels = _ceiling("max_channels", max_channels, 1, TRACE_MAX_CHANNELS)
    max_side = _ceiling("max_side", max_side, 1, TRACE_MAX_SIDE)
    max_values = _ceiling("max_values", max_values, 1, TRACE_MAX_VALUES)
    tensor = preprocess(x) if preprocess is not None else x
    layers: list[dict[str, Any]] = []
    handles = []

    def hook_for(name: str) -> Any:
        def hook(module: Any, _args: Any, output: Any) -> None:
            out = _first_shape(output)
            if out is None or len(layers) >= TRACE_MAX_LAYERS:
                return
            kind, dims, reduced = _reduce(
                torch, out, max_channels, max_side, max_values, getattr(module, "weight", None)
            )
            flat = _to_host(torch, [reduced])  # one transfer for this layer
            lo, hi, mean, std = (_finite(v) for v in flat[:4])
            payload = flat[4:]
            tiles = values = weights = None
            if kind in ("map", "grid"):
                c, h, w = dims
                data = bytes(max(0, min(255, int(v))) for v in payload)
                tiles = {"c": c, "h": h, "w": w, "data": base64.b64encode(data).decode()}
            elif kind == "vector":
                values = [_finite(v) for v in payload[: dims[0]]]
                if len(dims) == 3:
                    flat_w = [_finite(v) for v in payload[dims[0] :]]
                    weights = [flat_w[r * dims[2] : (r + 1) * dims[2]] for r in range(dims[1])]
            entry: dict[str, Any] = {
                "name": name,
                "kind": kind,
                "shape": [int(d) for d in out.shape][:MAX_DIMS],
                "min": lo,
                "max": hi,
                "mean": mean,
                "std": std,
                "tiles": tiles,
                "values": values,
            }
            if weights is not None:
                entry["weights"] = weights
            layers.append(entry)

        return hook

    flags = [(m, m.training) for m in model.modules()]
    try:
        for name, module in model.named_modules():
            if name and not list(module.children()):
                handles.append(module.register_forward_hook(hook_for(name)))
        model.eval()
        with torch.no_grad():
            model(tensor)
    finally:
        for h in handles:
            h.remove()
        for m, flag in flags:
            m.training = flag
    return Trace([int(d) for d in tensor.shape][:MAX_DIMS], layers)


def _run_limited(fn: Any) -> Any:
    if not _trace_slots.acquire(timeout=TRACE_QUEUE_SECONDS):
        raise TraceBusy("another trace is still running; try again shortly")
    try:
        return fn()
    finally:
        _trace_slots.release()


async def atrace(model: Any, x: Any, **kwargs: Any) -> Trace:
    """``trace`` off the event loop, one at a time (see ``set_trace_limit``).

    A second call waits up to 30 seconds for the slot and then raises ``TraceBusy``, so two
    visitors cannot stack forward passes on one model or GPU."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, lambda: _run_limited(lambda: trace(model, x, **kwargs)))


# ---- PNG tiles (ADR-0056, IND-306): a channel mosaic per layer, no Pillow --------------------

PNG_MAX_SIDE = 2048
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _chunk(kind: bytes, data: bytes) -> bytes:
    body = kind + data
    return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)


def png_gray(width: int, height: int, pixels: bytes) -> bytes:
    """An 8-bit grayscale PNG from ``width * height`` bytes (row by row). Pure zlib and struct."""
    if not (1 <= width <= PNG_MAX_SIDE and 1 <= height <= PNG_MAX_SIDE):
        raise ValueError(f"a PNG side must be 1 to {PNG_MAX_SIDE} pixels")
    if len(pixels) != width * height:
        raise ValueError("pixels must be width * height bytes")
    rows = b"".join(b"\x00" + pixels[y * width : (y + 1) * width] for y in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        _PNG_SIGNATURE
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(rows, 6))
        + _chunk(b"IEND", b"")
    )


def mosaic(
    tiles: dict[str, Any], raw: bytes, gap: int = 1, scale: int = 1
) -> tuple[bytes, dict[str, int]]:
    """Lay a layer's ``c`` tiles of ``h`` by ``w`` bytes out in a near-square grid, ``gap``
    pixels apart, and return ``(png, layout)`` where layout has ``cols``, ``rows``, ``w``, ``h``,
    ``gap``, ``width`` and ``height`` so a viewer can find channel ``k`` at column ``k % cols``.
    ``scale`` repeats every pixel that many times each way, so a small map is not drawn tiny."""
    c, h, w = tiles["c"], tiles["h"], tiles["w"]
    if len(raw) != c * h * w:
        raise ValueError("raw must be c * h * w bytes")
    cols = max(1, math.ceil(math.sqrt(c)))
    rows = math.ceil(c / cols)
    width, height = cols * w + (cols - 1) * gap, rows * h + (rows - 1) * gap
    canvas = bytearray(width * height)  # black, so the gaps read as a thin dark rule
    for k in range(c):
        left, top = (k % cols) * (w + gap), (k // cols) * (h + gap)
        for y in range(h):
            start = (top + y) * width + left
            canvas[start : start + w] = raw[(k * h + y) * w : (k * h + y + 1) * w]
    if scale > 1:
        if width * scale > PNG_MAX_SIDE or height * scale > PNG_MAX_SIDE:
            raise ValueError(f"a scaled mosaic is at most {PNG_MAX_SIDE} pixels a side")
        wide = [
            b"".join(bytes([px]) * scale for px in canvas[y * width : (y + 1) * width])
            for y in range(height)
        ]
        canvas = bytearray(b"".join(row for row in wide for _ in range(scale)))
        width, height, w, h, gap = width * scale, height * scale, w * scale, h * scale, gap * scale
    layout = {
        "cols": cols,
        "rows": rows,
        "w": w,
        "h": h,
        "gap": gap,
        "width": width,
        "height": height,
        "scale": scale,
    }
    return png_gray(width, height, bytes(canvas)), layout


def auto_scale(width: int, height: int, target: int = 320) -> int:
    """A whole-number zoom that brings the larger side near ``target`` pixels (1 to 16)."""
    return max(1, min(16, target // max(width, height, 1), PNG_MAX_SIDE // max(width, height, 1)))


def layer_png(trace: Trace, index: int) -> tuple[bytes, dict[str, int]] | None:
    """The mosaic PNG and layout of layer ``index``, or ``None`` for a layer with no tiles."""
    if not 0 <= index < len(trace.layers):
        raise IndexError(f"no layer {index} in a trace of {len(trace.layers)}")
    tiles = trace.layers[index]["tiles"]
    if not tiles:
        return None
    cols = max(1, math.ceil(math.sqrt(tiles["c"])))
    rows = math.ceil(tiles["c"] / cols)
    flat = (cols * tiles["w"] + cols - 1, rows * tiles["h"] + rows - 1)
    return mosaic(tiles, trace.tile_bytes(index), scale=auto_scale(*flat))


class TileUrls:
    """Serve a trace's layer mosaics through a session, fetched when a layer is selected.

    ``serve`` is ``session.serve_file``. A URL is made on first request and remembered for the
    last 32 layers, fewer than the session keeps, so a remembered URL is never stale. The file
    name carries no layer name."""

    KEEP = 32

    def __init__(self, serve: Any) -> None:
        self._serve = serve
        self._urls: dict[tuple[int, int], str] = {}

    def url(self, trace: Trace, index: int) -> str | None:
        key = (id(trace), index)
        if key in self._urls:
            return self._urls[key]
        made = layer_png(trace, index)
        if made is None:
            return None
        url = self._serve(made[0], filename=f"layer-{index}.png", media_type="image/png")
        self._urls[key] = url
        while len(self._urls) > self.KEEP:
            del self._urls[next(iter(self._urls))]
        return url


# ---- FeatureMaps (ADR-0056, IND-307) ----------------------------------------------------------


def _map_layers(trace: Trace) -> list[int]:
    return [i for i, layer in enumerate(trace.layers) if layer["kind"] in ("map", "grid")]


def channel_png(trace: Trace, index: int, channel: int) -> bytes:
    """One channel of a map layer as a zoomed PNG."""
    tiles = trace.layers[index]["tiles"]
    if not tiles or not 0 <= channel < tiles["c"]:
        raise IndexError("no such channel")
    size = tiles["h"] * tiles["w"]
    one = {"c": 1, "h": tiles["h"], "w": tiles["w"]}
    raw = trace.tile_bytes(index)[channel * size : (channel + 1) * size]
    return mosaic(one, raw, scale=auto_scale(tiles["w"], tiles["h"], 256))[0]


def layer_stats(trace: Trace, index: int) -> dict[str, Any]:
    """Numbers about a layer: its full shape, min, max, mean, std and, for a map, how many
    channels there are and the share that sit at the layer's minimum everywhere (dead)."""
    layer = trace.layers[index]
    out: dict[str, Any] = {
        "shape": "x".join(map(str, layer["shape"])),
        **{k: float(f"{layer[k]:.4g}") for k in ("min", "max", "mean", "std")},
    }
    tiles = layer["tiles"]
    if tiles:
        size = tiles["h"] * tiles["w"]
        raw = trace.tile_bytes(index)
        dead = sum(1 for k in range(tiles["c"]) if not any(raw[k * size : (k + 1) * size]))
        out["channels shown"] = tiles["c"]
        out["dead channels"] = round(dead / tiles["c"], 3)
    return out


def FeatureMaps(trace: Any, *, selected: Any = None, inline: bool = False) -> Any:
    """A layer's feature maps: every channel as one picture, one channel enlarged with a slider,
    and the layer's numbers in a table (the text equivalent of the picture).

    ``trace`` is a ``Trace`` or a ``Signal`` of one. The layer is ``selected`` (a
    ``Signal[str | None]`` shared with ``ModelView``) or the first layer with tiles. Dead channels
    are those that stay at the layer's minimum everywhere, which is what a ReLU leaves. The mosaic
    is a file served by the session; ``inline=True`` embeds it in the page instead (a few tens of
    kilobytes), for a page that runs where there is no file route, such as the docs.
    """
    from . import components as c
    from .reactive import Signal, computed

    channel = Signal(0)

    def now() -> Trace:
        return trace.value if isinstance(trace, Signal) else trace

    def index() -> int | None:
        t = now()
        shown = _map_layers(t)
        if selected is not None and selected.value is not None:
            for i in shown:
                if t.layers[i]["name"] == selected.value:
                    return i
        return shown[0] if shown else None

    def clamp() -> int:
        i = index()
        tiles = None if i is None else now().layers[i]["tiles"]
        return 0 if not tiles else max(0, min(int(channel.value), tiles["c"] - 1))

    class _Mosaic(c.Image):
        """The mosaic, served as a file when this component is wired to a session."""

        _urls: TileUrls | None = None

        def bind(self, session: Any) -> None:
            self._urls = TileUrls(session.serve_file)

        def reactive_props(self) -> dict[str, Any]:
            def src() -> str:
                i = index()
                if i is None:
                    return ""
                if inline:
                    made = layer_png(now(), i)
                    return "" if made is None else c._image_src(made[0])
                return "" if self._urls is None else self._urls.url(now(), i) or ""

            return {"src": src}

    title = computed(
        lambda: (
            "No layer with feature maps in this trace."
            if index() is None
            else f"{now().layers[index()]['name']}: feature maps"
        )  # type: ignore[index]
    )
    big = c.Image(
        lambda: b"" if index() is None else channel_png(now(), index(), clamp()),  # type: ignore[arg-type]
        alt="One channel, enlarged",
    )
    last = computed(
        lambda: (
            0
            if index() is None or not now().layers[index()]["tiles"]  # type: ignore[index]
            else now().layers[index()]["tiles"]["c"] - 1
        )  # type: ignore[index]
    )
    stats = computed(
        lambda: (
            {"columns": ["measure", "value"], "rows": []}
            if index() is None
            else {
                "columns": ["measure", "value"],
                "rows": [[k, v] for k, v in layer_stats(now(), index()).items()],  # type: ignore[arg-type]
            }
        )
    )
    return c.Column(
        [
            c.Text(title, variant="label"),
            c.Row(
                [_Mosaic("", alt="Every channel of the layer, one tile each"), big],
                align="start",
            ),
            c.Slider(channel, min=0, max=last, step=1, label="Channel"),
            c.DataFrame(stats, label="Layer numbers"),
        ]
    )


# ---- MLPView: a fully connected network, neurons and strongest connections (IND-308) ----------

MLP_X_GAP = 300
MLP_Y_GAP = 18
MLP_LABEL_MAX = 16  # label neurons only in small layers: a big column would be unreadable
_POS, _NEG, _OFF, _ON = "#2e6d62", "#b5296b", (229, 231, 235), (79, 70, 229)


def _ramp(t: float) -> str:
    t = max(0.0, min(1.0, t))
    return "#" + "".join(f"{round(a + (b - a) * t):02x}" for a, b in zip(_OFF, _ON, strict=True))


def _unit(v: float, lo: float, hi: float) -> float:
    return 0.0 if hi <= lo else (v - lo) / (hi - lo)


def mlp_stages(trace: Trace) -> list[dict[str, Any]]:
    """The fully connected stages of a trace, input first.

    A stage is one column of neurons: ``name``, ``values`` (activations, after the activation
    function that follows a linear layer when there is one), ``weights`` (rows = this column's
    neurons, columns = the previous column's) or ``None`` for the input column, and ``size``
    (the real layer width, which can be larger than the neurons listed)."""
    stages: list[dict[str, Any]] = []
    for layer in trace.layers:
        if layer["kind"] != "vector":
            continue
        values = layer["values"]
        weights = layer.get("weights")
        if weights is not None:
            stages.append(
                {
                    "name": layer["name"],
                    "values": values,
                    "weights": weights,
                    "size": layer["shape"][-1],
                    "lo": layer["min"],
                    "hi": layer["max"],
                }
            )
        elif (
            stages
            and stages[-1]["weights"] is not None
            and len(values) == len(stages[-1]["values"])
        ):
            # an activation after a linear layer: its output is what the next layer sees
            stages[-1].update(values=values, lo=layer["min"], hi=layer["max"])
        elif not stages:
            stages.append(
                {
                    "name": layer["name"],
                    "values": values,
                    "weights": None,
                    "size": layer["shape"][-1],
                    "lo": layer["min"],
                    "hi": layer["max"],
                }
            )
    return stages


def mlp_graph(
    trace: Trace, max_neurons: int = 64, k: int = 8
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """``(nodes, edges, stages)`` for ``Graph(layout="given")``: neurons in columns, colour from
    activation, the ``k`` strongest incoming connections per neuron (``|weight * input|``, teal
    when positive, magenta when negative) with width and opacity from their strength, and a
    node saying how many neurons of a wide layer are not listed. Ids are stable (``s<stage>n<i>``,
    ``e<stage>_<i>_<j>``), so ``update="keep"`` holds."""
    max_neurons = _ceiling("max_neurons", max_neurons, 1, TRACE_MAX_VALUES)
    k = _ceiling("k", k, 1, TRACE_MAX_VALUES)
    stages = mlp_stages(trace)
    if not stages:
        raise ValueError("this trace has no fully connected layers (it needs vector layers)")
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    shown: list[list[int]] = []  # per stage, the positions in values that are drawn
    for s, stage in enumerate(stages):
        vals = stage["values"]
        order = sorted(range(len(vals)), key=lambda i: -abs(vals[i]))[:max_neurons]
        keep = sorted(order)
        shown.append(keep)
        top = -(len(keep) - 1) * MLP_Y_GAP / 2
        for slot, i in enumerate(keep):
            nodes.append(
                {
                    "id": f"s{s}n{i}",
                    "label": f"{i}: {vals[i]:.2g}" if len(keep) <= MLP_LABEL_MAX else "",
                    "color": _ramp(_unit(vals[i], stage["lo"], stage["hi"])),
                    "size": 7,
                    "group": stage["name"][:40],
                    "x": s * MLP_X_GAP,
                    "y": top + slot * MLP_Y_GAP,
                }
            )
        hidden = stage["size"] - len(keep)
        if hidden > 0:
            nodes.append(
                {
                    "id": f"s{s}more",
                    "label": f"+ {hidden} more",
                    "color": "#9ca3af",
                    "size": 4,
                    "group": stage["name"][:40],
                    "x": s * MLP_X_GAP,
                    "y": top + len(keep) * MLP_Y_GAP,
                }
            )
    for s in range(1, len(stages)):
        w, before = stages[s]["weights"], stages[s - 1]
        if w is None:
            continue
        for i in shown[s]:
            if i >= len(w):
                continue
            row = w[i]  # the weights of neuron i: one per listed neuron of the previous column
            strength = {
                j: row[j] * before["values"][j]
                for j in shown[s - 1]
                if j < len(row) and j < len(before["values"])
            }
            top = sorted(strength, key=lambda j: -abs(strength[j]))[:k]
            peak = max((abs(strength[j]) for j in top), default=0.0) or 1.0
            for j in sorted(top):
                v = strength[j]
                edges.append(
                    {
                        "source": f"s{s - 1}n{j}",
                        "target": f"s{s}n{i}",
                        "id": f"e{s}_{j}_{i}",
                        "color": _POS if v >= 0 else _NEG,
                        "width": round(0.5 + 2.5 * abs(v) / peak, 2),
                        "opacity": round(0.2 + 0.7 * abs(v) / peak, 2),
                    }
                )
    return nodes, edges, stages


def MLPView(trace: Any, *, max_neurons: int = 64, k: int = 8, height: int = 560) -> Any:
    """A fully connected network as neurons in columns with their strongest connections.

    Node colour is the neuron's activation for the traced input; an edge's width and opacity are
    ``|weight * input|`` (teal for a positive contribution, magenta for a negative one). Wide
    layers list at most ``max_neurons`` neurons (a node says how many more exist) and each neuron
    its ``k`` strongest incoming edges. A slider steps through the layers, lighting up the edges
    into the chosen layer, and a heatmap shows that layer's weight matrix. ``trace`` is a
    ``Trace`` or a ``Signal`` of one: a new trace for the same network updates the colours and
    edges in place. Needs a model whose linear layers have a 2-D ``weight`` (``nn.Linear``).
    """
    from . import components as c
    from .reactive import Signal, computed

    def current() -> Trace:
        return trace.value if isinstance(trace, Signal) else trace

    built = computed(lambda: mlp_graph(current(), max_neurons, k))
    if len(built.value[2]) < 2:
        raise ValueError("an MLP view needs an input and at least one linear layer")
    stage = Signal(1)

    def at() -> int:
        return max(1, min(int(stage.value), len(built.value[2]) - 1))

    def highlight() -> dict[str, list[str]]:
        nodes, edges, _ = built.value
        s = at()
        near = (f"s{s - 1}n", f"s{s}n", f"s{s - 1}more", f"s{s}more")
        return {
            "nodes": [n["id"] for n in nodes if n["id"].startswith(near)],
            "edges": [e["id"] for e in edges if e["id"].startswith(f"e{s}_")],
        }

    def weights_z() -> list[list[float]]:
        w = built.value[2][at()]["weights"]
        return [[row[x] for row in w] for x in range(len(w[0]))] if w else []

    def detail() -> str:
        nodes, edges, stages = built.value
        s = at()
        shown = sum(1 for n in nodes if n["id"].startswith(f"s{s}n"))
        into = sum(1 for e in edges if e["id"].startswith(f"e{s}_"))
        return (
            f"{stages[s]['name']}: {stages[s]['size']} neurons ({shown} listed), "
            f"{into} strongest connections shown from {stages[s - 1]['name']}"
        )

    graph = c.Graph(
        lambda: built.value[0],
        lambda: built.value[1],
        layout="given",
        directed=True,
        update="keep",
        legend=False,
        height=height,
        highlight=highlight,
        label="Fully connected network",
    )
    return c.Column(
        [
            graph,
            c.Slider(stage, min=1, max=lambda: len(built.value[2]) - 1, step=1, label="Layer"),
            c.Text(computed(detail), variant="label"),
            c.Heatmap(weights_z, title="Weights (columns: previous layer, rows: this layer)"),
        ]
    )


# ---- Attention: weights per layer and head, three ways to get them (ADR-0056, IND-310) -------

ATTN_MAX_TOKENS = 128
ATTN_MAX_HEADS = 64
ATTN_MAX_LAYERS = 64
ATTN_TOKEN_CHARS = 40
ATTN_FORMAT = "indah.attention"


def _attn_reduce(torch: Any, weights: Any, max_tokens: int) -> Any:
    """One flat device tensor of 0..255 values: the first item's ``heads x T x T`` weights,
    cropped to ``max_tokens`` tokens and quantised. Nothing leaves the device."""
    w = weights.detach().float()
    item = w[0] if w.dim() == 4 else w
    item = item[:, :max_tokens, :max_tokens]
    return (item.clamp(0, 1) * 255).round().reshape(-1)


class AttentionTrace:
    """Attention weights of one input: for each layer ``heads x T x T`` bytes (weight * 255).

    ``tokens`` are the labels (at most 40 characters each) and ``layers`` is a list of
    ``{"name", "heads", "data"}`` with ``data`` base64 of ``heads * T * T`` bytes, row ``i`` being
    how much token ``i`` attends to each token. ``to_json`` and ``from_json`` are plain, validated
    and size-limited."""

    def __init__(self, tokens: list[str], layers: list[dict[str, Any]]) -> None:
        if not isinstance(tokens, list) or not 1 <= len(tokens) <= ATTN_MAX_TOKENS:
            raise ValueError(f"attention needs 1 to {ATTN_MAX_TOKENS} tokens")
        for i, t in enumerate(tokens):
            if not isinstance(t, str) or len(t) > ATTN_TOKEN_CHARS:
                raise _bad(
                    f"attention.tokens[{i}]", f"must be a string of at most {ATTN_TOKEN_CHARS}"
                )
        if not isinstance(layers, list) or len(layers) > ATTN_MAX_LAYERS:
            raise ValueError(f"attention has at most {ATTN_MAX_LAYERS} layers")
        for i, layer in enumerate(layers):
            path = f"attention.layers[{i}]"
            if not isinstance(layer, dict) or set(layer) != {"name", "heads", "data"}:
                raise _bad(path, "must be {name, heads, data}")
            _text(layer["name"], f"{path}.name")
            if type(layer["heads"]) is not int or not 1 <= layer["heads"] <= ATTN_MAX_HEADS:
                raise _bad(f"{path}.heads", f"must be 1 to {ATTN_MAX_HEADS}")
            try:
                raw = base64.b64decode(layer["data"], validate=True)
            except (ValueError, TypeError):
                raise _bad(f"{path}.data", "is not base64") from None
            if len(raw) != layer["heads"] * len(tokens) ** 2:
                raise _bad(f"{path}.data", "does not match heads * tokens * tokens bytes")
        self.tokens, self.layers = tokens, layers

    def matrix(self, layer: int, head: int) -> list[list[int]]:
        """The ``T x T`` bytes of one head: ``matrix(l, h)[i][j]`` is token i attending to j."""
        entry, n = self.layers[layer], len(self.tokens)
        if not 0 <= head < entry["heads"]:
            raise IndexError(f"no head {head} in layer {layer}")
        raw = base64.b64decode(entry["data"])[head * n * n : (head + 1) * n * n]
        return [list(raw[i * n : (i + 1) * n]) for i in range(n)]

    def to_json(self) -> str:
        text = json.dumps(
            {"format": ATTN_FORMAT, "version": 1, "tokens": self.tokens, "layers": self.layers},
            separators=(",", ":"),
        )
        if len(text.encode()) > TRACE_MAX_JSON_BYTES:
            raise ValueError(f"attention is larger than {TRACE_MAX_JSON_BYTES} bytes")
        return text

    @classmethod
    def from_json(cls, text: str | bytes) -> AttentionTrace:
        raw = text if isinstance(text, bytes) else text.encode()
        if len(raw) > TRACE_MAX_JSON_BYTES:
            raise ValueError(f"attention is larger than {TRACE_MAX_JSON_BYTES} bytes")
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError) as e:
            raise ValueError(f"attention is not valid JSON: {e.__class__.__name__}") from None
        if (
            not isinstance(data, dict)
            or data.get("format") != ATTN_FORMAT
            or data.get("version") != 1
        ):
            raise ValueError(f"attention: not an {ATTN_FORMAT} version 1 document")
        if set(data) != {"format", "version", "tokens", "layers"}:
            raise ValueError("attention: unknown top-level keys")
        return cls(data["tokens"], data["layers"])


def softmax_attention(q: Any, k: Any, causal: bool = False) -> Any:
    """``softmax(q @ k^T / sqrt(d))`` for ``(batch, heads, T, d)`` queries and keys: the weights
    a fused attention kernel never builds. Use it in the callable adapter (see ``attention``)."""
    import torch

    scores = q @ k.transpose(-2, -1) / (q.shape[-1] ** 0.5)
    if causal:
        t = scores.shape[-1]
        mask = torch.ones(t, t, dtype=torch.bool, device=scores.device).triu(1)
        scores = scores.masked_fill(mask, float("-inf"))
    return scores.softmax(-1)


def _collect_hf(model: Any, x: Any) -> list[tuple[str, Any]]:
    out = (
        model(**x, output_attentions=True)
        if isinstance(x, dict)
        else model(x, output_attentions=True)
    )
    found = getattr(out, "attentions", None)
    if not found:
        raise ValueError(
            "the model returned no attentions; load it with attn_implementation='eager' "
            "(fused attention never builds the weights), or use extract=..."
        )
    return [(f"layer {i}", a) for i, a in enumerate(found) if a is not None]


def _collect_mha(model: Any, x: Any, run: Any) -> list[tuple[str, Any]]:
    """Force ``need_weights=True, average_attn_weights=False`` on every MultiheadAttention."""
    found: list[tuple[str, Any]] = []
    handles = []

    def pre_for(_name: str) -> Any:
        def pre(_module: Any, args: tuple, kwargs: dict) -> tuple[tuple, dict]:
            args = list(args)
            for position, name, value in (
                (4, "need_weights", True),
                (6, "average_attn_weights", False),
            ):
                if len(args) > position:
                    args[position] = value
                else:
                    kwargs[name] = value
            return tuple(args), kwargs

        return pre

    def post_for(name: str) -> Any:
        def post(_module: Any, _args: Any, output: Any) -> None:
            if isinstance(output, (tuple, list)) and len(output) > 1 and output[1] is not None:
                found.append((name, output[1]))

        return post

    for name, module in model.named_modules():
        if type(module).__name__ == "MultiheadAttention":
            handles.append(module.register_forward_pre_hook(pre_for(name), with_kwargs=True))
            handles.append(module.register_forward_hook(post_for(name or "attention")))
    try:
        run()
    finally:
        for h in handles:
            h.remove()
    if not found:
        raise ValueError("no nn.MultiheadAttention was called; use extract=... for other attention")
    return found


def attention(
    model: Any,
    x: Any,
    *,
    adapter: str = "auto",
    extract: Any = None,
    tokens: list[str] | None = None,
    preprocess: Any = None,
    max_tokens: int = ATTN_MAX_TOKENS,
) -> AttentionTrace:
    """Capture the attention weights of one input, per layer and head.

    ``adapter="hf"`` calls ``model(**x, output_attentions=True)`` (``x`` a dict of tensors) or
    ``model(x, output_attentions=True)``: Hugging Face models, loaded with
    ``attn_implementation="eager"``. ``"mha"`` forces ``need_weights=True`` and
    ``average_attn_weights=False`` on every ``nn.MultiheadAttention`` for one ordinary forward
    pass. ``"callable"`` (or passing ``extract``) calls ``extract(model, x)``, which returns a
    tensor of shape ``(heads, T, T)`` or ``(layers, heads, T, T)``, or a list of per-layer
    tensors: write it for fused attention, hooking each layer's query and key and returning
    ``softmax_attention(q, k)``. ``"auto"`` picks ``callable`` if ``extract`` is given, else ``hf``
    when the input (after ``preprocess``) is a dict and ``mha`` otherwise. ``tokens`` labels the
    rows and columns (``t0``, ``t1`` ... by default); at most ``max_tokens`` (128) are kept and
    the weights are quantised to bytes on the device and moved to the host once per layer. Runs
    under ``no_grad`` in eval mode; hooks are removed and training flags restored even on error.
    """
    import torch  # the user's own dependency; indah never installs it

    max_tokens = _ceiling("max_tokens", max_tokens, 1, ATTN_MAX_TOKENS)
    if adapter not in ("auto", "hf", "mha", "callable"):
        raise ValueError("adapter must be 'auto', 'hf', 'mha' or 'callable'")
    if adapter == "callable" and extract is None:
        raise ValueError("the callable adapter needs extract=(model, x) -> attention tensor")
    data = preprocess(x) if preprocess is not None else x
    if adapter == "auto":  # decided on what the model will receive, after preprocess
        adapter = "callable" if extract is not None else "hf" if isinstance(data, dict) else "mha"
    flags = [(m, m.training) for m in model.modules()]
    try:
        model.eval()
        with torch.no_grad():
            if adapter == "hf":
                raw = _collect_hf(model, data)
            elif adapter == "mha":
                raw = _collect_mha(
                    model, data, lambda: model(**data) if isinstance(data, dict) else model(data)
                )
            else:
                got = extract(model, data)
                if hasattr(got, "dim"):
                    got = [got[i] for i in range(got.shape[0])] if got.dim() == 4 else [got]
                raw = [(f"layer {i}", a) for i, a in enumerate(got)]
            layers: list[dict[str, Any]] = []
            size = 0
            for name, weights in raw[:ATTN_MAX_LAYERS]:
                shape = [int(d) for d in weights.shape]
                heads, t = shape[-3], min(shape[-1], max_tokens)
                if heads > ATTN_MAX_HEADS or len(shape) < 3:
                    raise ValueError(f"layer {name!r} has {heads} heads; at most {ATTN_MAX_HEADS}")
                size = t if not size else min(size, t)
                flat = _to_host(torch, [_attn_reduce(torch, weights, max_tokens)])
                layers.append({"name": name[:200], "heads": heads, "t": t, "flat": flat})
    finally:
        for m, flag in flags:
            m.training = flag
    if not layers:
        raise ValueError("no attention weights were captured")
    labels = [str(t)[:ATTN_TOKEN_CHARS] for t in (tokens or [])][:size] or [
        f"t{i}" for i in range(size)
    ]
    labels += [f"t{i}" for i in range(len(labels), size)]
    out = []
    for layer in layers:
        t, heads, flat = layer["t"], layer["heads"], layer["flat"]
        if t != size:  # layers differ in length: crop every head to the common size
            flat = [
                flat[(h * t + i) * t + j]
                for h in range(heads)
                for i in range(size)
                for j in range(size)
            ]
        data_bytes = bytes(max(0, min(255, int(v))) for v in flat)
        out.append(
            {
                "name": layer["name"],
                "heads": heads,
                "data": base64.b64encode(data_bytes).decode(),
            }
        )
    return AttentionTrace(labels, out)


async def aattention(model: Any, x: Any, **kwargs: Any) -> AttentionTrace:
    """``attention`` off the event loop, one at a time (shares ``atrace``'s slot)."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(
        None, lambda: _run_limited(lambda: attention(model, x, **kwargs))
    )


# ---- AttentionMap: heads as heatmaps with a token picker and a table (ADR-0056, IND-311) -------

ATTN_LINKS = 6


def attention_is_causal(matrix: list[list[int]]) -> bool:
    """True when no token attends to a later one (a decoder's mask)."""
    n = len(matrix)
    return n > 1 and all(matrix[i][j] == 0 for i in range(n) for j in range(i + 1, n))


def attention_links(
    tokens: list[str], matrix: list[list[int]], query: int, top: int = ATTN_LINKS
) -> list[dict[str, Any]]:
    """The tokens ``query`` attends to most, strongest first: ``rank``, ``token``, ``position``
    and ``weight`` (0 to 1). Zero weights are left out."""
    row = matrix[query]
    order = sorted(range(len(row)), key=lambda j: (-row[j], j))[:top]
    return [
        {"rank": r + 1, "token": tokens[j], "position": j, "weight": round(row[j] / 255, 3)}
        for r, j in enumerate(order)
        if row[j] > 0
    ]


def _follow(attn: Any) -> Any:
    """``attn`` as a zero-argument reader: an ``AttentionTrace`` or a ``Signal`` of one."""
    from .reactive import Signal

    return (lambda: attn.value) if isinstance(attn, Signal) else (lambda: attn)


def AttentionMap(attn: Any, *, layer: int = 0, head: int = 0, token: int = 0) -> Any:
    """Attention of one head as a heatmap, with pickers and a table.

    ``attn`` is an ``AttentionTrace`` or a ``Signal`` of one (a new input updates the view in
    place; the rows then carry no token labels, because a heatmap's labels are fixed when it is
    built, so read the tokens from the summary and the table). Each column is a query token and
    each row a token it may attend to (rows are labelled with the tokens for a fixed trace of at
    most 64 tokens), so a column shows where that token looks. Sliders choose the layer, the head
    and the query token (whose column is outlined); a table lists the tokens it attends to most,
    with their weights, for anyone who cannot read the colours. A decoder's causal mask is noted
    in the text. Labels are escaped as data, never as markup."""
    from . import components as c
    from .reactive import Signal, computed

    current = _follow(attn)
    first = current()
    layer_sig = Signal(max(0, min(layer, len(first.layers) - 1)))
    head_sig = Signal(max(0, head))
    token_sig = Signal(max(0, min(token, len(first.tokens) - 1)))

    def at_layer() -> int:
        return max(0, min(int(layer_sig.value), len(current().layers) - 1))

    def at_head() -> int:
        return max(0, min(int(head_sig.value), current().layers[at_layer()]["heads"] - 1))

    def at_token() -> int:
        return max(0, min(int(token_sig.value), len(current().tokens) - 1))

    matrix = computed(lambda: current().matrix(at_layer(), at_head()))

    def z() -> list[list[float]]:
        m = matrix.value  # m[i][j]: token i attends to j -> column i (x), row j (y)
        n = len(m)
        return [[round(m[i][j] / 255, 3) for j in range(n)] for i in range(n)]

    def links() -> list[dict[str, Any]]:
        return attention_links(current().tokens, matrix.value, at_token())

    def summary() -> str:
        found = links()
        causal = (
            " Causal: a token sees only the ones before it."
            if attention_is_causal(matrix.value)
            else ""
        )
        look = ", ".join(f"{x['token']} ({x['weight']:.2f})" for x in found[:3]) or "nothing"
        name = current().layers[at_layer()]["name"]
        heads = current().layers[at_layer()]["heads"]
        return (
            f"{name[:1].upper()}{name[1:]}, head {at_head()} of {heads}. "
            f"Token {at_token()} ({current().tokens[at_token()]}) looks most at {look}.{causal}"
        )

    def mark() -> int:
        found = links()
        return found[0]["position"] if found else -1

    fixed = not isinstance(attn, Signal)
    return c.Column(
        [
            c.Heatmap(
                z,
                colormap="magma",
                zmin=0,
                zmax=1,
                origin="top",
                height=360,
                title="Attention",
                x_label="query token",
                y_label="attended token",
                row_labels=first.tokens if fixed and len(first.tokens) <= 64 else None,
                mark_x=at_token,
                mark_y=mark,
            ),
            c.Slider(
                layer_sig, min=0, max=lambda: len(current().layers) - 1, step=1, label="Layer"
            ),
            c.Slider(
                head_sig,
                min=0,
                max=lambda: current().layers[at_layer()]["heads"] - 1,
                step=1,
                label="Head",
            ),
            c.Slider(
                token_sig, min=0, max=lambda: len(current().tokens) - 1, step=1, label="Query token"
            ),
            c.Text(computed(summary), variant="label"),
            c.DataFrame(links, label="Strongest links"),
        ]
    )


# ---- AttentionArcs: the bertviz head view, built from Graph (ADR-0056, IND-312) ----------------

ARC_MIN_WEIGHT = 0.04
ARC_PER_QUERY = 4
ARC_Y_GAP = 24
ARC_X_GAP = 240


def attention_arcs(
    tokens: list[str], matrix: list[list[int]], per_query: int = ARC_PER_QUERY
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``(nodes, edges)`` for ``Graph(layout="given")``: the query tokens in a left column, the
    tokens they attend to in a right column, and a line per strong link whose width and opacity
    follow the weight. Each query keeps its ``per_query`` strongest links above 4 percent. Ids are
    ``q<i>``, ``k<j>`` and ``a<i>_<j>``."""
    n = len(tokens)
    top = -(n - 1) * ARC_Y_GAP / 2
    nodes = [
        {"id": f"{side}{i}", "label": tokens[i], "size": 6, "color": colour,
         "x": x, "y": top + i * ARC_Y_GAP, "group": "query" if side == "q" else "attended"}
        for side, x, colour in (("q", 0, "#4f46e5"), ("k", ARC_X_GAP, "#6b7280"))
        for i in range(n)
    ]  # fmt: skip
    edges = []
    for i, row in enumerate(matrix):
        for j in sorted(sorted(range(n), key=lambda j: (-row[j], j))[:per_query]):
            weight = row[j] / 255
            if weight < ARC_MIN_WEIGHT:
                continue
            edges.append(
                {
                    "id": f"a{i}_{j}",
                    "source": f"q{i}",
                    "target": f"k{j}",
                    "color": "#4f46e5",
                    "width": round(0.5 + 3.5 * weight, 2),
                    "opacity": round(0.15 + 0.8 * weight, 2),
                }
            )
    return nodes, edges


def AttentionArcs(attn: Any, *, layer: int = 0, head: int = 0, height: int = 0) -> Any:
    """Token-to-token attention as lines between two columns of tokens (the head view of bertviz).

    ``attn`` is an ``AttentionTrace`` or a ``Signal`` of one. Click a token on the left to keep
    only the lines from it, or one on the right to keep only the lines into it. Sliders choose the
    layer and head. Built from ``Graph``, so it needs no extra script and follows the app's
    theme; the table in ``AttentionMap`` is the text alternative. ``height`` defaults to fit the
    tokens of the first trace."""
    from . import components as c
    from .reactive import Signal, computed

    current = _follow(attn)
    first = current()
    layer_sig = Signal(max(0, min(layer, len(first.layers) - 1)))
    head_sig = Signal(max(0, head))
    picked = Signal(None)  # a node id once a token is clicked

    def at_layer() -> int:
        return max(0, min(int(layer_sig.value), len(current().layers) - 1))

    def at_head() -> int:
        return max(0, min(int(head_sig.value), current().layers[at_layer()]["heads"] - 1))

    built = computed(
        lambda: attention_arcs(current().tokens, current().matrix(at_layer(), at_head()))
    )

    class Pick:
        """The clicked node, or None when a new trace no longer has it (Graph refuses stale ids)."""

        @property
        def value(self) -> str | None:
            who = picked.value
            return who if who in {n["id"] for n in built.value[0]} else None

        def set(self, node: str | None) -> None:
            picked.set(node)

    pick = Pick()

    def highlight() -> dict[str, list[str]] | None:
        who = pick.value
        if not isinstance(who, str) or who[:1] not in ("q", "k"):
            return None
        want = (lambda e: e["source"] == who) if who[0] == "q" else (lambda e: e["target"] == who)
        edges = [e for e in built.value[1] if want(e)]
        ends = {who} | {e["source"] for e in edges} | {e["target"] for e in edges}
        return {"nodes": sorted(ends), "edges": [e["id"] for e in edges]}

    return c.Column(
        [
            c.Graph(
                lambda: built.value[0],
                lambda: built.value[1],
                layout="given",
                directed=False,
                update="keep",
                legend=False,
                height=height or max(200, len(first.tokens) * ARC_Y_GAP + 60),
                selected=pick,
                highlight=highlight,
                label="Attention between tokens",
            ),
            c.Slider(
                layer_sig, min=0, max=lambda: len(current().layers) - 1, step=1, label="Layer"
            ),
            c.Slider(
                head_sig,
                min=0,
                max=lambda: current().layers[at_layer()]["heads"] - 1,
                step=1,
                label="Head",
            ),
        ]
    )
