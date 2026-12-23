"""FeatureMaps: a traced layer's channels as one picture (ADR-0056, IND-307)."""

from __future__ import annotations

from typing import Any

from .png import TileUrls, auto_scale, layer_png, mosaic
from .tracing import Trace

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
    from .. import components as c
    from ..reactive import Signal, computed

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
