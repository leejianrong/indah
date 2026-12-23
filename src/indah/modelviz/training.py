"""Training diagnostics: TrainingProbe, TrainingView, HistogramView (ADR-0055)."""

from __future__ import annotations

import math
from typing import Any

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
        from ..push import Topic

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
    from .. import components as c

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
    from .. import components as c
    from ..reactive import Signal, computed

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
