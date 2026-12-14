"""Watch a picture sweep through a small CNN as slabs, each showing its real feature map.

Run it with:  pip install indah-modelviz  then  python examples/trace_cnn_slabs.py
torch and Pillow are your own dependencies (indah installs neither). The network is built from
config with random weights, so nothing is downloaded. Upload a picture (a PNG or JPEG under 2 MB),
press Play, and the sweep runs in your browser through the layers; the slider picks which channel
each slab shows, and a click on a slab selects it.

A visitor's picture is untrusted data: it is checked for size, type and pixel count before it is
decoded (see trace_cnn.py, which this builds on), and no model is ever loaded from a file.
"""

import trace_cnn  # the same model, preprocessing and checks

import indah
from indah import modelviz


def build_app():
    import indah_modelviz
    import torch

    indah_modelviz.register()
    model = trace_cnn.build_model()
    placeholder = modelviz.trace(model, torch.rand(1, 1, trace_cnn.SIDE, trace_cnn.SIDE))

    def build(ctx: indah.Context) -> indah.Session:
        current = indah.Signal(placeholder)
        picked = indah.Signal(None)
        status = indah.Signal("Showing a random picture. Upload your own.")

        async def on_upload(file) -> None:
            try:
                current.set(await modelviz.atrace(model, file, preprocess=trace_cnn.preprocess))
                status.set(f"Traced {file.filename}.")
            except modelviz.TraceBusy:
                status.set("Busy with another picture; try again in a moment.")
            except (ValueError, OSError) as e:
                status.set(f"Could not use that picture: {e}")

        # The stack is built from the first trace; a new upload updates it through the Signal.
        return indah.Session(
            indah.Column(
                children=[
                    indah.Text("# A picture through the layers", markdown=True),
                    indah.Upload(on_upload, accept="image/png,image/jpeg", label="A picture"),
                    indah.Text(lambda: status.value),
                    indah_modelviz.TraceStack(current, selected=picked),
                ]
            )
        )

    return indah.create_app(session_factory=build, title="Trace a CNN as slabs")


if __name__ == "__main__":
    indah.launch(build_app())
