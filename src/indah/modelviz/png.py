"""PNG tiles: a channel mosaic per layer, no Pillow (ADR-0056, IND-306)."""

from __future__ import annotations

import math
import struct
import zlib
from typing import Any

from .tracing import Trace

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
