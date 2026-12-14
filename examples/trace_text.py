"""Follow a sentence through a tiny GPT-2 and see which words each head looks at.

Run it with:  python examples/trace_text.py
torch and transformers are your own dependencies (indah installs neither). The model is built
from a config with random weights and a word-level vocabulary made on the spot, so nothing is
downloaded; random weights give soft, mostly local patterns, but the causal mask, the heads and
the layers are all real. Swap in your own model loaded with attn_implementation="eager".

A visitor's text is untrusted data: it is length-capped, split on spaces and limited to the words
in the vocabulary (anything else becomes <unk>) before the model sees it.
"""

import indah
from indah import modelviz

MAX_CHARS = 200
MAX_WORDS = 24
WORDS = (
    "the a cat dog bird sat ran slept on under near mat log roof and then purred barked sang "
    "quietly loudly warm cold small big red blue ."
).split()
VOCAB = {w: i + 1 for i, w in enumerate(WORDS)}  # 0 is <unk>
START = "the cat sat on the mat and purred ."


def words(text: str) -> list[str]:
    """At most MAX_WORDS lower-case words from a length-capped string."""
    if len(text) > MAX_CHARS:
        raise ValueError(f"keep it under {MAX_CHARS} characters")
    found = text.lower().split()[:MAX_WORDS]
    if not found:
        raise ValueError("type a few words")
    return found


def build_model():
    import torch
    import transformers

    torch.manual_seed(0)
    config = transformers.GPT2Config(
        vocab_size=len(WORDS) + 1,
        n_positions=MAX_WORDS,
        n_embd=32,
        n_layer=2,
        n_head=4,
        bos_token_id=0,
        eos_token_id=0,
        attn_implementation="eager",  # fused attention never builds the weights
    )
    return transformers.GPT2LMHeadModel(config)


def build_app():
    import torch

    model = build_model()

    def preprocess(text: str):
        ids = [VOCAB.get(w, 0) for w in words(text)]
        return {"input_ids": torch.tensor([ids])}

    def labels(text: str) -> list[str]:
        return words(text)

    first = modelviz.attention(model, preprocess(START), tokens=labels(START))

    def build(ctx: indah.Context) -> indah.Session:
        text = indah.Signal(START)
        status = indah.Signal("Showing the starter sentence.")
        shown = indah.Signal(first)

        async def run() -> None:
            try:
                got = await modelviz.aattention(
                    model, text.value, preprocess=preprocess, tokens=labels(text.value)
                )
            except modelviz.TraceBusy:
                status.set("Busy; try again in a moment.")
                return
            except ValueError as e:
                status.set(str(e))
                return
            shown.set(got)
            status.set(f"Showing {len(got.tokens)} words.")

        return indah.Session(
            indah.Column(
                children=[
                    indah.Text("# Follow a sentence through attention", markdown=True),
                    indah.Row(
                        children=[
                            indah.TextInput(text, label="A sentence"),
                            indah.Button("Show attention", run),
                        ],
                        align="end",
                    ),
                    indah.Text(lambda: status.value),
                    modelviz.AttentionMap(shown),
                    modelviz.AttentionArcs(shown),
                ]
            )
        )

    return indah.create_app(session_factory=build, title="Trace a sentence")


if __name__ == "__main__":
    indah.launch(build_app())
