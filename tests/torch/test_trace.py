"""trace() against real torch on CPU: shapes, normalisation, caps, state, and no stored tensor."""

import pytest

torch = pytest.importorskip("torch")
nn = torch.nn

from indah.modelviz import Trace, trace  # noqa: E402

pytestmark = pytest.mark.torch


def cnn():
    torch.manual_seed(0)
    return nn.Sequential(
        nn.Conv2d(3, 8, 3, padding=1),
        nn.ReLU(),
        nn.MaxPool2d(2),
        nn.Flatten(),
        nn.Linear(8 * 16 * 16, 10),
    )


def test_cnn_layers_have_tiles_values_and_true_stats():
    model = cnn()
    x = torch.rand(1, 3, 32, 32)
    t = trace(model, x)
    assert [layer["name"] for layer in t.layers] == ["0", "1", "2", "3", "4"]
    conv, relu, pool, flat, fc = t.layers
    assert conv["kind"] == "map" and conv["shape"] == [1, 8, 32, 32]
    assert conv["tiles"]["c"] == 8 and conv["tiles"]["h"] == 32
    out = model[0](x)
    assert conv["min"] == pytest.approx(out.min().item(), rel=1e-5)
    assert conv["mean"] == pytest.approx(out.mean().item(), rel=1e-4)
    data = t.tile_bytes(0)
    assert len(data) == 8 * 32 * 32 and min(data) == 0 and max(data) == 255  # normalised per layer
    assert relu["min"] == 0.0  # ReLU output has no negatives
    assert flat["kind"] == "vector" and len(flat["values"]) == 64  # capped at max_values
    assert fc["kind"] == "vector" and fc["shape"] == [1, 10] and len(fc["values"]) == 10
    assert Trace.from_json(t.to_json()).layers == t.layers


def test_caps_downsample_channels_and_size():
    model = nn.Sequential(nn.Conv2d(3, 16, 3, padding=1))
    t = trace(model, torch.rand(1, 3, 100, 100), max_channels=4, max_side=20)
    tiles = t.layers[0]["tiles"]
    assert (tiles["c"], tiles["h"], tiles["w"]) == (4, 20, 20)
    assert t.layers[0]["shape"] == [1, 16, 100, 100]  # the real shape is still reported


def test_token_grid_and_state_and_no_grad():
    model = nn.Sequential(nn.Linear(8, 8), nn.Dropout(0.5))
    model.train()
    t = trace(model, torch.rand(1, 5, 8))
    assert t.layers[0]["kind"] == "grid" and t.layers[0]["tiles"]["h"] == 5
    assert all(m.training for m in model.modules())  # restored
    assert all(not m._forward_hooks for m in model.modules())
    assert all(p.grad is None for p in model.parameters())


def test_dropout_is_off_during_the_trace_and_errors_clean_up():
    model = nn.Sequential(nn.Dropout(0.9), nn.Linear(4, 4))
    x = torch.ones(1, 4)
    a, b = trace(model, x), trace(model, x)
    assert a.layers[0]["values"] == b.layers[0]["values"]  # eval mode: deterministic
    with pytest.raises(RuntimeError):
        trace(model, torch.ones(1, 7))
    assert all(not m._forward_hooks for m in model.modules())


def test_nan_activations_do_not_break_the_trace():
    model = nn.Sequential(nn.Linear(2, 2))
    x = torch.tensor([[float("nan"), 1.0]])
    t = trace(model, x)
    assert t.layers[0]["mean"] == 0.0 and Trace.from_json(t.to_json())


def test_linear_layers_keep_sampled_weights_and_mlp_view_builds():
    from indah.modelviz import MLPView, mlp_graph

    torch.manual_seed(0)
    model = nn.Sequential(nn.Flatten(), nn.Linear(784, 100), nn.ReLU(), nn.Linear(100, 10))
    t = trace(model, torch.rand(1, 1, 28, 28))
    fc1 = next(layer for layer in t.layers if layer["name"] == "1")
    assert (
        len(fc1["weights"]) == 64 and len(fc1["weights"][0]) == 64
    )  # 100 x 784 sampled to 64 x 64
    assert len(fc1["values"]) == 64
    nodes, edges, stages = mlp_graph(t)
    assert [s["size"] for s in stages] == [784, 100, 10]
    assert any(n["label"] == "+ 720 more" for n in nodes) and edges
    MLPView(t)
    from indah.modelviz import Trace

    assert Trace.from_json(t.to_json()).layers == t.layers
