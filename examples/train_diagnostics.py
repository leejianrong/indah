"""Watch a small model train: loss, gradient norms, dead channels and a layer histogram, live.

Run it with:  python examples/train_diagnostics.py
torch is your own dependency (indah never installs it). The model trains on synthetic tensors on
the CPU in a few seconds, so nothing is downloaded. The training loop runs in a worker thread and
the probe publishes to a Topic from it, so the page never blocks the loop.

A Topic is shared by every session, so each tab sees the same run. A hosted multi-user app needs
one probe (and one thread) per user.
"""

import threading
import time

import indah
from indah import modelviz

STEPS = 300
EVERY = 10


def build_model():
    import torch.nn as nn

    return nn.Sequential(
        nn.Linear(16, 64), nn.ReLU(), nn.Linear(64, 64), nn.ReLU(), nn.Linear(64, 4)
    )


def train(model, probe, steps: int = STEPS, pause: float = 0.01) -> None:
    import torch

    torch.manual_seed(0)
    opt = torch.optim.SGD(model.parameters(), lr=0.05)
    x = torch.randn(256, 16)
    y = (x[:, :4] * 2).tanh()  # a target the model can learn
    for step in range(steps):
        opt.zero_grad()
        loss = torch.nn.functional.mse_loss(model(x), y)
        loss.backward()
        probe.step(step, loss=loss.item(), lr=opt.param_groups[0]["lr"])
        opt.step()
        time.sleep(pause)


def build_app():
    import torch

    model = build_model()
    info = modelviz.inspect_model(model, example_input=torch.zeros(1, 16))
    names = [n["name"] for n in info.walk() if n["name"] and not n["children"]]
    probe = modelviz.TrainingProbe(model, every=EVERY, keep_hists=500, layers=names)
    threading.Thread(target=train, args=(model, probe), daemon=True).start()

    def build(ctx: indah.Context) -> indah.Session:
        records = ctx.tail(probe.topic, limit=500)
        picked = indah.Signal(None)
        return indah.Session(
            indah.Column(
                children=[
                    indah.Text("# Training diagnostics", markdown=True),
                    modelviz.TrainingView(records, layers=names, max_steps=STEPS // EVERY + 1),
                    modelviz.ModelView(info, depth=2, height=320, selected=picked),
                    modelviz.HistogramView(records, selected=picked),
                ]
            )
        )

    return indah.create_app(session_factory=build, title="Training diagnostics")


if __name__ == "__main__":
    indah.launch(build_app())
