"""Attention: weights per layer and head, three ways to get them (ADR-0056, IND-310)."""

from __future__ import annotations

import asyncio
import base64
import json
from typing import Any

from .info import _bad, _text
from .tracing import TRACE_MAX_JSON_BYTES, _run_limited
from .training import _ceiling, _to_host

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
    from ..reactive import Signal

    return (lambda: attn.value) if isinstance(attn, Signal) else (lambda: attn)
