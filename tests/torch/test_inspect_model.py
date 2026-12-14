"""inspect_model against real torch modules, config-built with random weights."""

import pytest

torch = pytest.importorskip("torch")
nn = torch.nn

from indah.modelviz import ModelInfo, inspect_model  # noqa: E402

pytestmark = pytest.mark.torch


def cnn():
    return nn.Sequential(
        nn.Conv2d(3, 8, 3, padding=1),
        nn.ReLU(),
        nn.MaxPool2d(2),
        nn.Flatten(),
        nn.Linear(8 * 16 * 16, 10),
    )


class Block(nn.Module):
    def __init__(self):
        super().__init__()
        self.norm = nn.LayerNorm(32)
        self.attn = nn.MultiheadAttention(32, 4, batch_first=True)
        self.mlp = nn.Sequential(nn.Linear(32, 64), nn.GELU(), nn.Linear(64, 32))

    def forward(self, x):
        h = self.norm(x)
        x = x + self.attn(h, h, h, need_weights=False)[0]
        return x + self.mlp(x)


def test_counts_match_torch_for_a_cnn():
    model = cnn()
    info = inspect_model(model)
    assert info.root["params"] == sum(p.numel() for p in model.parameters())
    names = [n["name"] for n in info.walk()]
    assert names == ["", "0", "1", "2", "3", "4"]
    assert info.root["children"][0]["param_shapes"]["weight"] == [8, 3, 3, 3]
    assert ModelInfo.from_json(info.to_json()).root == info.root


def test_forward_records_shapes_and_order_and_restores_state():
    model = cnn()
    model.train()
    info = inspect_model(model, example_input=torch.zeros(2, 3, 32, 32))
    nodes = {n["name"]: n for n in info.walk()}
    assert nodes["0"]["out_shapes"] == [[2, 8, 32, 32]]
    assert nodes["2"]["out_shapes"] == [[2, 8, 16, 16]]
    assert nodes["4"]["out_shapes"] == [[2, 10]]
    assert [nodes[k]["call"] for k in "01234"] == [0, 1, 2, 3, 4]
    assert all(m.training for m in model.modules())
    assert all(not m._forward_hooks for m in model.modules())


def test_transformer_block_and_frozen_params():
    model = Block()
    for p in model.norm.parameters():
        p.requires_grad = False
    info = inspect_model(model, example_input=torch.zeros(1, 5, 32))
    nodes = {n["name"]: n for n in info.walk()}
    assert nodes["norm"]["trainable"] == 0 and nodes["norm"]["params"] == 64
    assert nodes["attn"]["out_shapes"][0] == [1, 5, 32]
    assert nodes["mlp.0"]["in_shapes"] == [[1, 5, 32]]
    assert info.root["trainable"] == info.root["params"] - 64


def test_no_grad_is_used_and_hooks_removed_after_error():
    model = cnn()
    with pytest.raises(RuntimeError):
        inspect_model(model, example_input=torch.zeros(2, 3, 8, 8))  # wrong size for the Linear
    assert all(not m._forward_hooks for m in model.modules())
    assert all(p.grad is None for p in model.parameters())


def test_fx_dataflow_shows_the_residual_skip_and_falls_back_when_untraceable():
    from indah.modelviz import inspect_model, model_graph

    class Block(nn.Module):
        def __init__(self):
            super().__init__()
            self.conv1 = nn.Conv2d(4, 4, 3, padding=1)
            self.conv2 = nn.Conv2d(4, 4, 3, padding=1)
            self.act = nn.ReLU()

        def forward(self, x):
            y = self.conv2(self.act(self.conv1(x)))
            return self.act(y + x)  # the skip connection

    info = inspect_model(Block(), graph="fx")
    assert info.flow is not None and info.flow_note == ""
    ops = [(n["op"], n["target"]) for n in info.flow["nodes"]]
    add = next(i for i, (op, t) in enumerate(ops) if op == "call_function" and t == "add")
    inputs = [a for a, b in info.flow["edges"] if b == add]
    assert len(inputs) == 2 and ops[min(inputs)][0] == "placeholder"  # input feeds the add
    nodes, edges = model_graph(info, depth=3, flow=True)
    assert any(e.get("color") for e in edges) and "conv1" in [n["id"] for n in nodes]

    class Branchy(nn.Module):
        def forward(self, x):
            if x.sum() > 0:  # data-dependent control flow: fx cannot trace it
                return x
            return -x

    plain = inspect_model(Branchy(), graph="fx")
    assert plain.flow is None and "could not trace" in plain.flow_note
