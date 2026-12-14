"""TrainingProbe against real torch on CPU: the numbers are right and nothing is kept."""

import time

import pytest

torch = pytest.importorskip("torch")
nn = torch.nn

from indah.modelviz import TrainingProbe  # noqa: E402

pytestmark = pytest.mark.torch


def tiny():
    torch.manual_seed(0)
    return nn.Sequential(nn.Linear(4, 6), nn.ReLU(), nn.Linear(6, 2))


def train_step(model, x, y):
    model.zero_grad()
    loss = nn.functional.mse_loss(model(x), y)
    loss.backward()
    return loss


def test_stats_match_a_direct_computation_and_histogram_counts():
    model = tiny()
    x, y = torch.randn(8, 4), torch.randn(8, 2)
    with TrainingProbe(model, every=1, bins=8) as probe:
        loss = train_step(model, x, y)
        assert probe.step(0, loss=loss.item(), lr=0.1)
    (record,) = probe.topic.recent()
    first = record["layers"]["0"]
    out = model[0](x)
    assert first["mean"] == pytest.approx(out.mean().item(), rel=1e-4)
    assert first["std"] == pytest.approx(out.std().item(), rel=1e-4)
    assert sum(first["hist"]) == out.numel() and len(first["hist"]) == 8
    assert record["layers"]["1"]["zero"] == pytest.approx(
        (model[1](out) == 0).float().mean().item()
    )
    grad = model[0].weight.grad.norm() ** 2 + model[0].bias.grad.norm() ** 2
    assert first["grad"] == pytest.approx(grad.sqrt().item(), rel=1e-4)
    assert record["loss"] == pytest.approx(loss.item()) and record["lr"] == 0.1


def test_cadence_eval_passes_and_detach():
    model = tiny()
    x, y = torch.randn(8, 4), torch.randn(8, 2)
    probe = TrainingProbe(model, every=3)
    published = [probe.step(i, loss=train_step(model, x, y).item()) for i in range(7)]
    assert published == [True, False, False, True, False, False, True]
    model.eval()
    with torch.no_grad():
        model(x)
    assert probe.step(99) is False
    probe.remove()
    model.train()
    train_step(model, x, y)
    assert probe.step(100) is False
    assert all(not m._forward_hooks and not m._forward_pre_hooks for m in model.modules())


def test_nothing_keeps_a_tensor_and_records_are_plain():
    model = tiny()
    probe = TrainingProbe(model, every=1)
    train_step(model, torch.randn(8, 4), torch.randn(8, 2))
    probe.step(0, loss=1.0)
    assert probe._pending == {}

    def plain(v):
        if isinstance(v, dict):
            return all(plain(x) for x in v.values())
        if isinstance(v, list):
            return all(plain(x) for x in v)
        return v is None or isinstance(v, (int, float, str))

    assert plain(probe.topic.recent()[0])


def test_overhead_is_reported_not_gated():
    model = tiny()
    x, y = torch.randn(64, 4), torch.randn(64, 2)

    def run(probe):
        t = time.perf_counter()
        for i in range(200):
            train_step(model, x, y)
            if probe:
                probe.step(i)
        return time.perf_counter() - t

    run(None)  # warm up the allocator and kernels before timing
    base = run(None)
    with TrainingProbe(model, every=10) as probe:
        run(probe)
        sampled = run(probe)
    print(f"probe overhead: {100 * (sampled / base - 1):.0f}% over {base * 1000:.0f} ms (every=10)")
    # Informational only: a toy model on a CPU is dominated by fixed per-op costs, so a ratio
    # here says little about a real model. A per-step sync storm would show as 50x or more.
    assert sampled < base * 50
