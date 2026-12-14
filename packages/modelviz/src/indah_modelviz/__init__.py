"""Model visualisations that need a browser-side renderer (ADR-0056).

``register()`` adds the ES modules to indah's component registry once; ``LayerStack`` builds the
component. Nothing here imports torch or reads a file a visitor sent.
"""

from __future__ import annotations

from collections.abc import Callable
from importlib import resources
from typing import Any

__all__ = [
    "LAYER_STACK_TYPE",
    "LayerStack",
    "PatchAttention",
    "PatchView",
    "TraceStack",
    "TraceTextures",
    "register",
    "slabs_from_trace",
    "validate_slabs",
]

LAYER_STACK_TYPE = "layer-stack"
PATCH_VIEW_TYPE = "patch-view"
MAX_PICTURE_BYTES = 8_000_000
MAX_GRID = 16  # patches along a side: 16 x 16 = 256 tokens (plus the class token)
MAX_SLABS = 256
MAX_DIM = 100_000
TEXTURE_MAX = 32  # textured slabs per stack: the session keeps 64 served files
KINDS = ("input", "conv", "pool", "features", "dense", "norm", "other")


def register() -> None:
    """Register the module components with indah. Safe to call again."""
    import indah

    files = resources.files("indah_modelviz")
    indah.register_component(
        LAYER_STACK_TYPE,
        module=files.joinpath("layer_stack.js").read_bytes(),
        events=["select"],
        fallback="summary",
    )
    indah.register_component(
        PATCH_VIEW_TYPE,
        module=files.joinpath("patch_view.js").read_bytes(),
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


class TraceTextures:
    """The textures of a ``LayerStack`` from a ``Trace``: each map layer's chosen channel as a
    small PNG on the front face of its slab. ``channel`` is an int or a ``Signal`` of one (clamped
    to each layer's channel count). The first 32 layers with feature maps get a texture, the rest
    a plain face. The PNGs are made by ``indah.modelviz`` and served through the session, so a
    visitor only ever fetches an image indah drew."""

    def __init__(self, trace: Any, channel: Any = 0) -> None:
        self._source = trace  # a Trace or a Signal of one
        self.channel = channel
        self._made: dict[int, str] = {}
        self._for: tuple[int, int, int] | None = None  # (channel, session, trace) of the URLs

    @property
    def trace(self) -> Any:
        return _read(self._source)

    def urls(self, session: Any) -> list[str | None]:
        """One URL (or ``None``) per layer of the trace, for ``session``."""
        from indah.modelviz import channel_png

        wanted = int(_read(self.channel))
        key = (wanted, id(session), id(self.trace))
        if self._for != key:
            self._made, self._for = {}, key  # a new channel or trace: serve fresh files
        out: list[str | None] = []
        given = 0
        for i, layer in enumerate(self.trace.layers):
            tiles = layer.get("tiles")
            if not tiles or given >= TEXTURE_MAX:
                out.append(None)
                continue
            given += 1
            pick = max(0, min(wanted, tiles["c"] - 1))
            key = (i, pick)
            if key not in self._made:
                png = channel_png(self.trace, i, pick)
                self._made[key] = session.serve_file(
                    png, filename=f"layer-{i}-{pick}.png", media_type="image/png"
                )
            out.append(self._made[key])
        keep = {
            (i, p) for (i, p) in self._made if p in {k[1] for k in list(self._made)[-TEXTURE_MAX:]}
        }
        self._made = {k: v for k, v in self._made.items() if k in keep}
        return out

    @property
    def channels(self) -> int:
        """The most channels any map layer has (the top of a channel picker)."""
        return max((t["c"] for layer in self.trace.layers if (t := layer.get("tiles"))), default=1)


def LayerStack(
    slabs: Any,
    *,
    selected: Any = None,
    on_select: Callable[[int], Any] | None = None,
    textures: Any = None,
    reached: Any = None,
    sweep: bool = False,
) -> Any:
    """Layers of a network as a row of slabs: width from resolution, depth from channels.

    ``slabs`` is a list of dicts (``name``, ``kind``, ``c``, ``h``, ``w``), or a ``Signal`` of
    one. ``selected`` is a ``Signal`` of the chosen slab's index, written when one is clicked.
    ``on_select`` is called with that index. ``textures`` puts an image on a slab's front face: a
    ``TraceTextures``, or a list (or ``Signal``) with one entry per slab, each ``None`` or a URL
    served by the session. ``reached`` (an int or a ``Signal``) is the last slab that has been
    reached: later ones are drawn as ghost outlines. ``sweep=True`` adds a transport (Play, a
    scrubber and a speed) that runs in the browser alone: it sends nothing to the server while it
    plays, and with ``prefers-reduced-motion`` Play jumps to the end while the scrubber still
    steps through the layers. ``register()`` must have run."""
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
    if reached is not None:
        props["reached"] = reached
    if sweep:
        props["sweep"] = True
    node = indah.custom(LAYER_STACK_TYPE, **props)
    if isinstance(textures, TraceTextures):
        # the session is known only once the node is wired; the prop is read after that
        props_textures = computed(
            lambda: textures.urls(node.session) if node.session is not None else []
        )
        node._bindings["textures"] = props_textures
    elif textures is not None:
        node._bindings["textures"] = textures
    return node


def TraceStack(trace: Any, *, selected: Any = None, channel: int = 0, sweep: bool = True) -> Any:
    """A ``LayerStack`` of a ``Trace`` (or a ``Signal`` of one, which updates it in place) with a
    real feature map on every slab and a slider that picks which channel the faces show, and
    (``sweep=True``) a Play button that sweeps the input through the layers. ``selected`` is a
    ``Signal`` of the chosen slab."""
    from indah import Column, Slider
    from indah.reactive import Signal, computed

    chosen = Signal(max(0, int(channel)))
    textures = TraceTextures(trace, chosen)
    slabs = computed(lambda: slabs_from_trace(textures.trace))
    stack = LayerStack(slabs, selected=selected, textures=textures, sweep=sweep)
    top = computed(lambda: max(1, textures.channels) - 1)
    return Column([stack, Slider(chosen, min=0, max=lambda: top.value, step=1, label="Channel")])


def _picture_type(data: Any) -> str:
    """The media type of PNG or JPEG bytes (checked by their first bytes), else a ValueError."""
    if not isinstance(data, (bytes, bytearray)) or not 8 <= len(data) <= MAX_PICTURE_BYTES:
        raise ValueError(f"a picture is PNG or JPEG bytes of at most {MAX_PICTURE_BYTES} bytes")
    if bytes(data[:8]) == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if bytes(data[:3]) == b"\xff\xd8\xff":
        return "image/jpeg"
    raise ValueError("a picture must be a PNG or a JPEG")


def PatchView(
    picture: Any,
    *,
    grid: tuple[int, int] = (14, 14),
    patch_px: int = 16,
    dim: int = 768,
    selected: Any = None,
    on_select: Callable[[int], Any] | None = None,
    weights: Any = None,
) -> Any:
    """A picture cut into patches and turned into a strip of tokens, as a vision transformer does.

    ``picture`` is PNG or JPEG bytes (or a ``Signal`` of them): the picture the model saw, which
    your code already checked. ``grid`` is the number of patches down and across (14 by 14 for a
    ViT-B/16 on 224 by 224 pixels; at most 16 by 16), ``patch_px`` the patch size in the model's
    pixels and ``dim`` the token width, both only for the captions. The picture is stretched to
    the grid, as the model's resize does. Play drops the patches into the token strip one by one
    (a jump to the end with ``prefers-reduced-motion``), each token is coloured by its patch, the
    class token comes first and the numbers are the position indices. Click a patch or a token, or
    use the arrow keys on the picture, to select it: ``selected`` (a ``Signal``) gets the token
    index (0 is the class token, patch ``p`` is token ``p + 1``) and ``on_select`` is called with
    it. Nothing is sent to the server while Play runs. ``weights`` (a list or a ``Signal`` of one:
    a number from 0 to 1 per token, class token first) shades each patch by how much attention it
    gets and prints the percentage in it; ``PatchAttention`` computes them from an attention
    trace. ``register()`` must have run."""
    import indah
    from indah.reactive import computed

    rows, cols = grid
    for name, v in (("rows", rows), ("cols", cols)):
        if type(v) is not int or not 1 <= v <= MAX_GRID:
            raise ValueError(f"grid {name} must be an integer from 1 to {MAX_GRID}")
    for name, v in (("patch_px", patch_px), ("dim", dim)):
        if type(v) is not int or not 1 <= v <= MAX_DIM:
            raise ValueError(f"{name} must be an integer from 1 to {MAX_DIM}")
    tokens = rows * cols + 1
    if not hasattr(picture, "value"):
        _picture_type(picture)  # a fixed picture is checked now; a Signal's value, when it changes

    def pick(detail: Any) -> None:
        index = detail.get("index") if isinstance(detail, dict) else None
        if type(index) is not int or not 0 <= index < tokens:
            return  # a viewer can post anything to the event route: ignore what is not a token
        if selected is not None:
            selected.set(index)
        if on_select is not None:
            on_select(index)

    props: dict[str, Any] = {
        "grid": [rows, cols],
        "patch_px": patch_px,
        "dim": dim,
        "summary": f"A picture cut into {rows} by {cols} patches, {tokens} tokens in all",
        "on_select": pick,
    }
    if selected is not None:
        props["selected"] = selected
    node = indah.custom(PATCH_VIEW_TYPE, **props)
    served: dict[str, Any] = {}

    def url() -> str:
        session = node.session  # known once wired; reading it makes this follow the wiring
        data = _read(picture)
        try:
            media = _picture_type(data)
        except ValueError:
            return ""  # not a picture: show nothing, and do not break the code that set it
        if session is None:
            return ""
        key = (id(session), hash(bytes(data)))
        if served.get("key") != key:
            served["key"] = key
            served["url"] = session.serve_file(bytes(data), filename="picture", media_type=media)
        return served["url"]

    node._bindings["picture"] = computed(url)
    if weights is not None:

        def shaded() -> list[float]:
            got = _read(weights)
            ok = isinstance(got, (list, tuple)) and len(got) == tokens
            if not ok or not all(isinstance(v, (int, float)) and v == v for v in got):
                return []  # not one number per token: show no shading rather than a wrong one
            return [round(min(1.0, max(0.0, float(v))), 3) for v in got]

        node._bindings["weights"] = computed(shaded)
    return node


def PatchAttention(
    picture: Any,
    attn: Any,
    *,
    grid: tuple[int, int] = (14, 14),
    patch_px: int = 16,
    dim: int = 768,
    layer: int = 0,
    head: int = 0,
    selected: Any = None,
) -> Any:
    """A ``PatchView`` shaded by one head's attention from the selected token, with a layer and
    head slider and a sentence naming the strongest links.

    ``attn`` is an ``indah.modelviz.AttentionTrace`` (or a ``Signal`` of one) whose tokens are the
    class token followed by the patches in reading order, so it has ``rows * cols + 1`` tokens
    (``attention`` of a Hugging Face ViT gives exactly that). Click a patch or the class token
    to choose whose attention is shown; each patch's share is printed in it. ``selected`` is a
    ``Signal`` of the chosen token index (0 is the class token)."""
    from indah import Column, Slider, Text
    from indah.modelviz import attention_links
    from indah.reactive import Signal, computed

    chosen = selected if selected is not None else Signal(0)
    rows, cols = grid
    tokens = rows * cols + 1
    first = _read(attn)
    if len(first.tokens) != tokens:
        raise ValueError(
            f"the attention has {len(first.tokens)} tokens; a {rows}x{cols} grid needs {tokens}"
        )
    layer_sig = Signal(max(0, min(layer, len(first.layers) - 1)))
    head_sig = Signal(max(0, head))

    def at_layer() -> int:
        return max(0, min(int(layer_sig.value), len(_read(attn).layers) - 1))

    def at_head() -> int:
        return max(0, min(int(head_sig.value), _read(attn).layers[at_layer()]["heads"] - 1))

    def row() -> list[int]:
        trace = _read(attn)
        query = max(0, min(int(chosen.value or 0), len(trace.tokens) - 1))
        return trace.matrix(at_layer(), at_head())[query]

    shares = computed(lambda: [v / 255 for v in row()])

    def sentence() -> str:
        trace = _read(attn)
        query = max(0, min(int(chosen.value or 0), len(trace.tokens) - 1))
        who = (
            "The class token"
            if query == 0
            else f"Patch {query - 1} (row {(query - 1) // cols}, column {(query - 1) % cols})"
        )
        found = attention_links(trace.tokens, [row()], 0, top=3)
        look = ", ".join(f"{x['token']} {round(x['weight'] * 100)}%" for x in found) or "nothing"
        name = trace.layers[at_layer()]["name"]
        return f"{name[:1].upper()}{name[1:]}, head {at_head()}: {who} looks most at {look}."

    return Column(
        [
            PatchView(
                picture,
                grid=grid,
                patch_px=patch_px,
                dim=dim,
                selected=chosen,
                weights=shares,
            ),
            Slider(
                layer_sig, min=0, max=lambda: len(_read(attn).layers) - 1, step=1, label="Layer"
            ),
            Slider(
                head_sig,
                min=0,
                max=lambda: _read(attn).layers[at_layer()]["heads"] - 1,
                step=1,
                label="Head",
            ),
            Text(computed(sentence), variant="label"),
        ]
    )


def _read(value: Any) -> Any:
    return value.value if hasattr(value, "value") else value
