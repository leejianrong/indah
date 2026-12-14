"""See how a PyTorch model is built: a clickable graph and a diagram you can save.

Run it with:  python examples/model_explorer.py
torch is your own dependency (indah never installs it). The model is built from config with
random weights, so nothing is downloaded. Pass a module from your own code; never load one
from a file a visitor sent.
"""

import indah
from indah import modelviz


def build_model():
    import torch.nn as nn

    return nn.Sequential(
        nn.Conv2d(1, 8, 3, padding=1),
        nn.ReLU(),
        nn.MaxPool2d(2),
        nn.Conv2d(8, 16, 3, padding=1),
        nn.ReLU(),
        nn.MaxPool2d(2),
        nn.Flatten(),
        nn.Linear(16 * 7 * 7, 10),
    )


def build_app():
    import torch

    info = modelviz.inspect_model(build_model(), example_input=torch.zeros(1, 1, 28, 28))
    return indah.Card(title="Model explorer", children=[modelviz.ModelView(info, depth=2)])


if __name__ == "__main__":
    indah.launch(indah.create_app(session=indah.Session(build_app())))
