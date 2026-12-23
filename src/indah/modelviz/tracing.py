"""Trace: one input's activations, reduced on the device (ADR-0056, IND-305)."""

from __future__ import annotations

import asyncio
import base64
import json
import math
import threading
from typing import Any

from .info import MAX_DIMS, _bad, _shape, _text
from .training import _ceiling, _to_host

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
