"""Follow a picture through a small CNN: every channel of every layer, for your own image.

Run it with:  python examples/trace_cnn.py
torch and Pillow are your own dependencies (indah installs neither). The network is built from
config with random weights, so nothing is downloaded; its filters still show edges and blobs.
Upload a picture (a PNG or JPEG, under 2 MB) and click a layer to see what it computed.

A visitor's picture is untrusted data: this example checks the size, the type and the pixel
count before it decodes anything, and never loads a model from a file a visitor sent.
"""

import io

import indah
from indah import modelviz

MAX_BYTES = 2_000_000
MAX_PIXELS = 4_000_000
SIDE = 28


def build_model():
    import torch.nn as nn

    return nn.Sequential(
        nn.Conv2d(1, 8, 3, padding=1),
        nn.ReLU(),
        nn.MaxPool2d(2),
        nn.Conv2d(8, 16, 3, padding=1),
        nn.ReLU(),
        nn.MaxPool2d(2),
    )


def preprocess(upload):
    """An UploadedFile to a 1x1x28x28 tensor, with the checks a visitor's file needs."""
    import torch
    from PIL import Image

    if upload.size > MAX_BYTES:
        raise ValueError("that picture is over 2 MB")
    image = Image.open(io.BytesIO(upload.data))  # reads the header only
    if image.format not in ("PNG", "JPEG"):
        raise ValueError("use a PNG or a JPEG")
    if image.width * image.height > MAX_PIXELS:
        raise ValueError("that picture has too many pixels")
    gray = image.convert("L").resize((SIDE, SIDE))
    pixels = torch.tensor(list(gray.getdata()), dtype=torch.float32) / 255.0
    return pixels.reshape(1, 1, SIDE, SIDE)


def build_app():
    import torch

    model = build_model()
    info = modelviz.inspect_model(model, example_input=torch.zeros(1, 1, SIDE, SIDE))
    placeholder = modelviz.trace(model, torch.rand(1, 1, SIDE, SIDE))

    def build(ctx: indah.Context) -> indah.Session:
        current = indah.Signal(placeholder)
        picked = indah.Signal("0")
        status = indah.Signal("Showing a random picture. Upload your own.")

        async def on_upload(file) -> None:
            try:
                current.set(await modelviz.atrace(model, file, preprocess=preprocess))
                status.set(f"Traced {file.filename}.")
            except modelviz.TraceBusy:
                status.set("Busy with another picture; try again in a moment.")
            except (ValueError, OSError) as e:
                status.set(f"Could not use that picture: {e}")

        return indah.Session(
            indah.Column(
                children=[
                    indah.Text("# Follow a picture through a CNN", markdown=True),
                    indah.Upload(on_upload, accept="image/png,image/jpeg", label="A picture"),
                    indah.Text(lambda: status.value),
                    modelviz.ModelView(info, depth=2, height=300, selected=picked),
                    modelviz.FeatureMaps(current, selected=picked),
                ]
            )
        )

    return indah.create_app(session_factory=build, title="Trace a CNN")


if __name__ == "__main__":
    indah.launch(build_app())
