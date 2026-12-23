"""MLPView: a fully connected network, neurons and strongest connections (ADR-0056, IND-308)."""

from __future__ import annotations

from typing import Any

from .tracing import TRACE_MAX_VALUES, Trace
from .training import _ceiling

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
    from .. import components as c
    from ..reactive import Signal, computed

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
