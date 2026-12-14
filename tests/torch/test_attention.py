"""Attention extraction on tiny random-weight models (IND-310). Runs in the torch workflow."""

import pytest

torch = pytest.importorskip("torch")
nn = torch.nn

from indah.modelviz import AttentionTrace, attention, softmax_attention  # noqa: E402

pytestmark = pytest.mark.torch


def rows_sum_to_one(got: AttentionTrace) -> None:
    for li, layer in enumerate(got.layers):
        for h in range(layer["heads"]):
            for row in got.matrix(li, h):
                assert abs(sum(row) / 255 - 1) <= len(row) * 0.5 / 255 + 1e-6, (
                    li,
                    h,
                    row,
                )  # rounding only


def test_mha_adapter_gives_per_head_weights():
    torch.manual_seed(0)

    class Block(nn.Module):
        def __init__(self):
            super().__init__()
            self.attn = nn.MultiheadAttention(16, 4, batch_first=True)

        def forward(self, x):
            return self.attn(x, x, x)[0]  # the model asks for no weights itself

    model = Block()
    got = attention(model, torch.randn(1, 6, 16), tokens=list("abcdef"))
    assert [layer["heads"] for layer in got.layers] == [4]
    assert got.tokens == list("abcdef")
    rows_sum_to_one(got)
    assert model.training is True


def test_callable_adapter_recomputes_fused_attention():
    torch.manual_seed(1)
    q = torch.randn(1, 3, 5, 8)
    k = torch.randn(1, 3, 5, 8)
    got = attention(nn.Identity(), None, extract=lambda m, x: softmax_attention(q, k, causal=True))
    rows_sum_to_one(got)
    first = got.matrix(0, 0)
    assert first[0][1:] == [0, 0, 0, 0]  # causal: token 0 sees only itself
    assert AttentionTrace.from_json(got.to_json()).layers == got.layers


def test_hf_adapter_on_a_tiny_random_config():
    transformers = pytest.importorskip("transformers")
    config = transformers.BertConfig(
        hidden_size=32, num_hidden_layers=2, num_attention_heads=4, intermediate_size=64,
        vocab_size=50, attn_implementation="eager",
    )  # fmt: skip
    model = transformers.BertModel(config)
    ids = {"input_ids": torch.randint(0, 50, (1, 7))}
    got = attention(model, ids)
    assert len(got.layers) == 2 and got.layers[0]["heads"] == 4 and len(got.tokens) == 7
    rows_sum_to_one(got)
