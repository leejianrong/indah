"""Watch a picture become tokens in a tiny vision transformer, and see where each patch looks.

Run it with:  pip install indah-modelviz  then  python examples/trace_vit.py
torch and transformers are your own dependencies (indah installs neither). The ViT is built from a
config with random weights, so nothing is downloaded; random weights give soft patterns, but the
patches, the class token, the heads and the layers are all real. Swap in your own model loaded with
attn_implementation="eager" (fused attention never builds the weights).

Upload a picture (a PNG or JPEG under 2 MB): it is cut into 4 x 4 patches, Play drops the tokens
into the strip, and clicking a patch shades every patch by how much attention it gets from the one
you picked. The encoder block below is the standard one; pass it the flow of
inspect_model(model, x, graph="fx") to draw your own model's dataflow instead.

A visitor's picture is untrusted data: it is checked for size, type and pixel count before it is
decoded, and no model is ever loaded from a file a visitor sent.
"""

import io

import trace_cnn  # the same size and pixel limits

import indah
from indah import modelviz

SIDE = 64
PATCH = 16
GRID = SIDE // PATCH


def build_model():
    import torch
    import transformers

    torch.manual_seed(0)
    config = transformers.ViTConfig(
        image_size=SIDE,
        patch_size=PATCH,
        hidden_size=32,
        num_hidden_layers=2,
        num_attention_heads=4,
        intermediate_size=64,
        attn_implementation="eager",
    )
    return transformers.ViTModel(config).eval()


def preprocess(upload):
    """An UploadedFile to a 1x3x64x64 tensor, with the checks a visitor's file needs."""
    import torch
    from PIL import Image

    if upload.size > trace_cnn.MAX_BYTES:
        raise ValueError("that picture is over 2 MB")
    image = Image.open(io.BytesIO(upload.data))  # reads the header only
    if image.format not in ("PNG", "JPEG"):
        raise ValueError("use a PNG or a JPEG")
    if image.width * image.height > trace_cnn.MAX_PIXELS:
        raise ValueError("that picture has too many pixels")
    rgb = image.convert("RGB").resize((SIDE, SIDE))
    pixels = torch.tensor(list(rgb.getdata()), dtype=torch.float32) / 255.0
    return {"pixel_values": pixels.reshape(SIDE, SIDE, 3).permute(2, 0, 1).unsqueeze(0)}


TOKENS = ["CLS"] + [f"r{p // GRID}c{p % GRID}" for p in range(GRID * GRID)]


def build_app():
    import indah_modelviz
    import torch

    indah_modelviz.register()
    model = build_model()
    blank = {"pixel_values": torch.rand(1, 3, SIDE, SIDE)}
    first = modelviz.attention(model, blank, tokens=TOKENS)
    starter = _starter_picture()

    def build(ctx: indah.Context) -> indah.Session:
        attn = indah.Signal(first)
        picture = indah.Signal(starter)
        status = indah.Signal("Showing a random picture. Upload your own.")

        async def on_upload(file) -> None:
            try:
                got = await modelviz.aattention(model, file, preprocess=preprocess, tokens=TOKENS)
            except modelviz.TraceBusy:
                status.set("Busy with another picture; try again in a moment.")
                return
            except (ValueError, OSError) as e:
                status.set(f"Could not use that picture: {e}")
                return
            picture.set(file.data)
            attn.set(got)
            status.set(f"Showing {file.filename}.")

        return indah.Session(
            indah.Column(
                children=[
                    indah.Text("# A picture as tokens", markdown=True),
                    indah.Upload(on_upload, accept="image/png,image/jpeg", label="A picture"),
                    indah.Text(lambda: status.value),
                    indah_modelviz.PatchAttention(
                        picture, attn, grid=(GRID, GRID), patch_px=PATCH, dim=32
                    ),
                    indah_modelviz.EncoderBlock(),
                ]
            )
        )

    return indah.create_app(session_factory=build, title="A picture as tokens")


def _starter_picture() -> bytes:
    """A small gradient PNG, so the page has something to show before an upload."""
    import struct
    import zlib

    rows = b"".join(
        b"\x00" + b"".join(bytes((x * 4, y * 4, 160)) for x in range(SIDE)) for y in range(SIDE)
    )

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    header = struct.pack(">IIBBBBB", SIDE, SIDE, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


if __name__ == "__main__":
    indah.launch(build_app())
