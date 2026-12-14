"""Model visualisations that need a browser-side renderer (ADR-0056).

``register()`` adds the ES modules to indah's component registry once; ``LayerStack`` builds the
component. Nothing here imports torch or reads a file a visitor sent.
"""

from __future__ import annotations

from collections.abc import Callable
from importlib import resources
from typing import Any

__all__ = ["LAYER_STACK_TYPE", "LayerStack", "register", "slabs_from_trace", "validate_slabs"]

LAYER_STACK_TYPE = "layer-stack"
MAX_SLABS = 256
MAX_DIM = 100_000
KINDS = ("input", "conv", "pool", "features", "dense", "norm", "other")


def register() -> None:
    """Register the module components with indah. Safe to call again."""
    import indah

    source = resources.files("indah_modelviz").joinpath("layer_stack.js").read_bytes()
    indah.register_component(
        LAYER_STACK_TYPE,
        module=source,
        events=["select"],
        fallback="summary",
    )


def validate_slabs(slabs: Any) -> list[dict[str, Any]]:
    """The slabs as plain checked data: at most 256, each ``name`` (text), ``kind`` (one of
    ``KINDS``) and positive integer ``c``, ``h`` and ``w`` (channels, height, width)."""
    if not isinstance(slabs, (list, tuple)) or not 1 <= len(slabs) <= MAX_SLABS:
        raise ValueError(f"a layer stack takes 1 to {MAX_SLABS} slabs")
    out = []
    for i, slab in enumerate(slabs):
        if not isinstance(slab, dict) or set(slab) != {"name", "kind", "c", "h", "w"}:
            raise ValueError(f"slab {i} must be a dict with name, kind, c, h and w")
        if not isinstance(slab["name"], str) or len(slab["name"]) > 80:
            raise ValueError(f"slab {i}: name must be text of at most 80 characters")
        if slab["kind"] not in KINDS:
            raise ValueError(f"slab {i}: kind must be one of {KINDS}")
        for key in ("c", "h", "w"):
            v = slab[key]
            if type(v) is not int or not 1 <= v <= MAX_DIM:
                raise ValueError(f"slab {i}: {key} must be an integer from 1 to {MAX_DIM}")
        out.append(dict(slab))
    return out


_NAME_KINDS = (
    ("pool", "pool"),
    ("norm", "norm"),
    ("conv", "conv"),
    ("fc", "dense"),
    ("linear", "dense"),
    ("dense", "dense"),
    ("head", "dense"),
)


def slabs_from_trace(trace: Any, kinds: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Slabs for a ``LayerStack`` from an ``indah.modelviz.Trace`` (or anything with ``layers``).

    A 4-D layer (``1 x C x H x W``) becomes ``c, h, w``, a 3-D one (tokens by width) ``features``,
    a 2-D one a ``dense`` slab of ``c`` neurons. The type comes from ``kinds`` (layer name to type)
    if it names the layer, else from the name (``pool``, ``norm``, ``conv``, ``fc``...), else from
    the layer's shape. Layers past the 256-slab limit are dropped."""
    kinds = kinds or {}
    out: list[dict[str, Any]] = []
    for layer in list(trace.layers)[:MAX_SLABS]:
        shape = [max(1, int(d)) for d in layer["shape"]]
        name = str(layer["name"])[:80]
        if len(shape) >= 4:
            c, h, w = shape[1], shape[2], shape[3]
            fallback = "conv"
        elif len(shape) == 3:
            c, h, w = shape[2], shape[1], 1
            fallback = "features"
        else:
            c, h, w = shape[-1], 1, 1
            fallback = "dense"
        kind = kinds.get(name) or next(
            (k for key, k in _NAME_KINDS if key in name.lower()), fallback
        )
        out.append(
            {"name": name, "kind": kind if kind in KINDS else "other", "c": c, "h": h, "w": w}
        )
    return out


def LayerStack(
    slabs: Any, *, selected: Any = None, on_select: Callable[[int], Any] | None = None
) -> Any:
    """Layers of a network as a row of slabs: width from resolution, depth from channels.

    ``slabs`` is a list of dicts (``name``, ``kind``, ``c``, ``h``, ``w``), or a ``Signal`` of
    one. ``selected`` is a ``Signal`` of the chosen slab's index, written when one is clicked.
    ``on_select`` is called with that index. ``register()`` must have run."""
    import indah
    from indah.reactive import Signal, computed

    if isinstance(slabs, Signal):
        shown: Any = computed(lambda: validate_slabs(slabs.value))
    else:
        shown = validate_slabs(slabs)

    def pick(detail: Any) -> None:
        index = detail.get("index") if isinstance(detail, dict) else None
        if type(index) is not int or not 0 <= index < len(_read(shown)):
            return  # a viewer can post anything to the event route: ignore what is not a slab
        if selected is not None:
            selected.set(index)
        if on_select is not None:
            on_select(index)

    def summary() -> str:
        return ", ".join(s["name"] for s in _read(shown))

    props: dict[str, Any] = {"slabs": shown, "summary": computed(summary), "on_select": pick}
    if selected is not None:
        props["selected"] = selected
    return indah.custom(LAYER_STACK_TYPE, **props)


def _read(value: Any) -> Any:
    return value.value if hasattr(value, "value") else value
