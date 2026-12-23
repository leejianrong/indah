"""The architecture of a ModelInfo as a Graph, and ModelView (ADR-0055)."""

from __future__ import annotations

import math
from collections.abc import Iterator
from typing import Any

from .info import ModelInfo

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
    from .. import components as c
    from ..reactive import Signal, batch, computed, effect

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
