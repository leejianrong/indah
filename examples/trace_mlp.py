"""Follow a digit through a small fully connected network.

Run it with:  python examples/trace_mlp.py
torch is your own dependency (indah never installs it). The network trains for a few seconds on
ten invented 28 x 28 patterns when the app starts (no download), then you type a digit, the app
makes a noisy pattern for it, and you watch which neurons light up and where the answer comes out.

A visitor's text is untrusted data: it is length-capped and must be a single digit before the
model sees anything.
"""

import indah
from indah import modelviz

MAX_CHARS = 8


def build_model():
    import torch
    import torch.nn as nn

    torch.manual_seed(3)
    patterns = nn.functional.avg_pool2d((torch.rand(10, 1, 28, 28) > 0.6).float(), 5, 1, 2)
    patterns = (patterns - patterns.mean()) / patterns.std()
    model = nn.Sequential(
        nn.Flatten(), nn.Linear(784, 32), nn.ReLU(), nn.Linear(32, 16), nn.ReLU(), nn.Linear(16, 10)
    )
    opt = torch.optim.Adam(model.parameters(), 3e-3)
    for _ in range(300):
        y = torch.randint(0, 10, (128,))
        x = patterns[y] + 0.5 * torch.randn(128, 1, 28, 28)
        opt.zero_grad()
        nn.functional.cross_entropy(model(x), y).backward()
        opt.step()
    return model, patterns


def digit_input(patterns):
    """Text to a 1x1x28x28 noisy pattern, refusing anything but one digit."""
    import torch

    def preprocess(text: str):
        text = text.strip()
        if len(text) > MAX_CHARS or not (len(text) == 1 and text.isdigit()):
            raise ValueError("type a single digit, 0 to 9")
        return patterns[int(text) : int(text) + 1] + 0.3 * torch.randn(1, 1, 28, 28)

    return preprocess


def build_app():
    model, patterns = build_model()
    preprocess = digit_input(patterns)
    first = modelviz.trace(model, preprocess("7"))

    def build(ctx: indah.Context) -> indah.Session:
        current = indah.Signal(first)
        text = indah.Signal("7")
        status = indah.Signal("Showing a 7.")

        async def run() -> None:
            try:
                current.set(await modelviz.atrace(model, text.value, preprocess=preprocess))
                status.set(f"Showing a {text.value.strip()}.")
            except modelviz.TraceBusy:
                status.set("Busy; try again in a moment.")
            except ValueError as e:
                status.set(str(e))

        return indah.Session(
            indah.Column(
                children=[
                    indah.Text("# Follow a digit through an MLP", markdown=True),
                    indah.Row(
                        children=[
                            indah.TextInput(text, label="A digit"),
                            indah.Button("Trace it", run),
                        ],
                        align="end",
                    ),
                    indah.Text(lambda: status.value),
                    modelviz.MLPView(first),
                ]
            )
        )

    return indah.create_app(session_factory=build, title="Trace an MLP")


if __name__ == "__main__":
    indah.launch(build_app())
