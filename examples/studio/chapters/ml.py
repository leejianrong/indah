"""Chapter: machine-learning models (ADR-0055): see a network's structure, no torch needed here."""

from __future__ import annotations

import indah
from indah import modelviz

from ..core import Chapter, Page
from ..model_samples import (
    ATTENTION,
    CNN,
    ENCODER_FLOW,
    RESIDUAL,
    SYNTHETIC_LAYERS,
    TRACE_CNN,
    TRACE_MLP,
    TRANSFORMER_BLOCK,
    sample_patch_attention,
    sample_picture,
    synthetic_info,
    synthetic_record,
)


def architecture(ctx: indah.Context) -> indah.Component:
    info = modelviz.ModelInfo.from_json(CNN)
    return modelviz.ModelView(info, depth=2, height=420)


def architecture_check(pw) -> None:
    from playwright.sync_api import expect

    page = pw.page
    expect(page.get_by_text("Select a module to see its shapes and parameters.")).to_be_visible()
    expect(page.get_by_role("button", name="Outline")).to_be_visible()


def transformer(ctx: indah.Context) -> indah.Component:
    info = modelviz.ModelInfo.from_json(TRANSFORMER_BLOCK)
    return modelviz.ModelView(info, depth=1, height=420)


def transformer_check(pw) -> None:
    from playwright.sync_api import expect

    expect(pw.page.get_by_text("Select a module to see its shapes and parameters.")).to_be_visible()


def diagram(ctx: indah.Context) -> indah.Component:
    info = modelviz.ModelInfo.from_json(CNN)
    depth = indah.Signal(0.0)
    return indah.Column(
        children=[
            indah.Slider(depth, min=0, max=3, step=1, label="Depth"),
            indah.Svg(
                lambda: modelviz.model_svg(info, depth=int(depth.value)),
                label="Block diagram of the model",
            ),
        ]
    )


def diagram_check(pw) -> None:
    from playwright.sync_api import expect

    page = pw.page
    expect(page.get_by_text("(8 inside)")).to_be_visible()
    expect(page.get_by_text("Conv2d")).to_have_count(0)  # depth 0 folds the layers
    slider = page.get_by_role("slider")
    slider.focus()
    slider.press("ArrowRight")
    expect(page.get_by_text("0: Conv2d").first).to_be_visible()


def training(ctx: indah.Context) -> indah.Component:
    stream = indah.Stream([synthetic_record(i) for i in range(30)], limit=2000)
    selected = indah.Signal(None)

    def more() -> None:
        n = len(stream.value)
        stream.append(*[synthetic_record(n + i) for i in range(10)])

    return indah.Column(
        children=[
            indah.Row(
                children=[
                    indah.Button("Train 10 more sampled steps", more),
                    indah.Text(lambda: f"{len(stream.value)} sampled steps"),
                ],
                align="center",
            ),
            modelviz.TrainingView(stream, layers=SYNTHETIC_LAYERS),
            indah.Text("Click a layer to see its activation histogram, then scrub back in time."),
            modelviz.ModelView(synthetic_info(), depth=1, height=360, selected=selected),
            modelviz.HistogramView(stream, selected=selected),
        ]
    )


def training_check(pw) -> None:
    from playwright.sync_api import expect

    page = pw.page
    expect(page.get_by_text("30 sampled steps")).to_be_visible()
    page.get_by_role("button", name="Train 10 more sampled steps").click()
    expect(page.get_by_text("40 sampled steps")).to_be_visible()
    expect(page.get_by_text("Select a layer in the architecture")).to_be_visible()
    x, y = page.evaluate("() => document.querySelector('.graph-stage').__graph.screenOf('fc1')")
    page.locator(".graph-canvas").click(position={"x": x, "y": y})  # scrolls it into view first
    expect(page.get_by_text("fc1: activations at step 390")).to_be_visible()


def feature_maps(ctx: indah.Context) -> indah.Component:
    info = modelviz.ModelInfo.from_json(CNN)
    trace = modelviz.Trace.from_json(TRACE_CNN)
    selected = indah.Signal("0")
    return indah.Column(
        children=[
            modelviz.ModelView(info, depth=2, height=360, selected=selected),
            modelviz.FeatureMaps(trace, selected=selected, inline=True),
        ]
    )


def feature_maps_check(pw) -> None:
    from playwright.sync_api import expect

    page = pw.page
    expect(page.get_by_text("0: feature maps")).to_be_visible()
    page.wait_for_selector('.graph-stage[data-settled="true"]')
    x, y = page.evaluate("() => document.querySelector('.graph-stage').__graph.screenOf('3')")
    page.locator(".graph-canvas").click(position={"x": x, "y": y})
    expect(page.get_by_text("3: feature maps")).to_be_visible()
    expect(page.get_by_text("dead channels")).to_be_visible()


def mlp(ctx: indah.Context) -> indah.Component:
    return modelviz.MLPView(modelviz.Trace.from_json(TRACE_MLP))


def mlp_check(pw) -> None:
    from playwright.sync_api import expect

    page = pw.page
    expect(page.get_by_text("1: 32 neurons (32 listed)")).to_be_visible()
    slider = page.get_by_role("slider")
    slider.focus()
    slider.press("ArrowRight")
    expect(page.get_by_text("3: 16 neurons (16 listed)")).to_be_visible()


def attention_page(ctx: indah.Context) -> indah.Component:
    return modelviz.AttentionMap(modelviz.AttentionTrace.from_json(ATTENTION), token=4)


def attention_check(pw) -> None:
    from playwright.sync_api import expect

    page = pw.page
    expect(page.get_by_text("Token 4 (the) looks most at")).to_be_visible()
    sliders = page.get_by_role("slider")
    sliders.nth(2).focus()
    sliders.nth(2).press("ArrowRight")
    expect(page.get_by_text("Token 5 (mat) looks most at")).to_be_visible()


def arcs(ctx: indah.Context) -> indah.Component:
    return modelviz.AttentionArcs(modelviz.AttentionTrace.from_json(ATTENTION), head=1)


def arcs_check(pw) -> None:
    from playwright.sync_api import expect

    page = pw.page
    expect(page.locator(".graph-canvas")).to_be_visible()
    slider = page.get_by_role("slider").nth(1)
    slider.focus()
    slider.press("ArrowRight")
    slider.press("ArrowRight")  # the noun head: lines fan out to "cat" and "mat"
    expect(page.locator(".graph-canvas")).to_be_visible()


def _modelviz_package():
    """The separate indah-modelviz distribution, from the repo tree when it is not installed."""
    import sys
    from pathlib import Path

    try:
        import indah_modelviz
    except ImportError:
        src = Path(__file__).resolve().parents[3] / "packages" / "modelviz" / "src"
        if not src.is_dir():
            return None
        sys.path.insert(0, str(src))
        import indah_modelviz
    indah_modelviz.register()
    return indah_modelviz


def slabs(ctx: indah.Context) -> indah.Component:
    package = _modelviz_package()
    if package is None:
        return indah.Text("This page needs the separate package: pip install indah-modelviz")
    return package.TraceStack(modelviz.Trace.from_json(TRACE_CNN))


def slabs_check(pw) -> None:
    from playwright.sync_api import expect

    page = pw.page
    host = page.locator("indah-x-layer-stack")
    expect(host.locator("canvas")).to_be_visible()
    page.wait_for_function(
        "() => { const e = document.querySelector('indah-x-layer-stack');"
        " return e._images.size > 0 && [...e._images.values()].every((i) => i.naturalWidth); }"
    )
    host.get_by_label("Speed").select_option("4")
    host.get_by_role("button", name="Play").click()
    page.wait_for_function("() => document.querySelector('indah-x-layer-stack')._step === 7")


def dataflow(ctx: indah.Context) -> indah.Component:
    return modelviz.ModelView(modelviz.ModelInfo.from_json(RESIDUAL), depth=2, flow=True)


def dataflow_check(pw) -> None:
    from playwright.sync_api import expect

    page = pw.page
    expect(page.locator(".graph-canvas")).to_be_visible()
    expect(page.get_by_text("Model architecture")).to_be_visible()


def patches(ctx: indah.Context) -> indah.Component:
    package = _modelviz_package()
    if package is None:
        return indah.Text("This page needs the separate package: pip install indah-modelviz")
    return package.PatchView(sample_picture(), grid=(8, 8), patch_px=14, dim=192)


def patches_check(pw) -> None:
    from playwright.sync_api import expect

    page = pw.page
    host = page.locator("indah-x-patch-view")
    expect(host.locator("canvas")).to_be_visible()
    page.wait_for_function(
        "() => document.querySelector('indah-x-patch-view')._colors.length === 64"
    )
    host.get_by_label("Speed").select_option("4")
    host.get_by_role("button", name="Play").click()
    page.wait_for_function("() => document.querySelector('indah-x-patch-view')._landed() === 65")


def patch_attention(ctx: indah.Context) -> indah.Component:
    package = _modelviz_package()
    if package is None:
        return indah.Text("This page needs the separate package: pip install indah-modelviz")
    return package.PatchAttention(
        sample_picture(),
        modelviz.AttentionTrace.from_json(sample_patch_attention()),
        grid=(8, 8),
        patch_px=14,
        dim=192,
        head=1,
    )


def patch_attention_check(pw) -> None:
    from playwright.sync_api import expect

    page = pw.page
    host = page.locator("indah-x-patch-view")
    expect(host.locator("canvas")).to_be_visible()
    page.wait_for_function(
        "() => { const e = document.querySelector('indah-x-patch-view');"
        " return e._colors.length === 64 && e._weights.length === 65; }"
    )
    expect(page.get_by_text("The class token looks most at")).to_be_visible()
    pic = page.evaluate("document.querySelector('indah-x-patch-view')._geo.picture")
    host.locator("canvas").click(
        position={"x": pic["x"] + 5.5 * pic["cell"], "y": pic["y"] + 2.5 * pic["cell"]}
    )
    expect(page.get_by_text("Patch 21 (row 2, column 5) looks most at")).to_be_visible()


def encoder(ctx: indah.Context) -> indah.Component:
    package = _modelviz_package()
    if package is None:
        return indah.Text("This page needs the separate package: pip install indah-modelviz")
    scores = package.class_scores(
        [0.2, 3.1, 1.4, -0.5, 0.9, 2.2], ["cat", "dog", "fox", "owl", "bee", "elk"]
    )
    return package.EncoderBlock(ENCODER_FLOW, scores=scores)


def encoder_check(pw) -> None:
    from playwright.sync_api import expect

    page = pw.page
    host = page.locator("indah-x-encoder-block")
    expect(host.locator("canvas")).to_be_visible()
    host.get_by_label("Speed").select_option("4")
    host.get_by_role("button", name="Play").click()
    page.wait_for_function("() => !document.querySelector('indah-x-encoder-block')._playing")
    expect(host.get_by_role("status")).to_contain_text("The pulse has reached")


CHAPTER = Chapter(
    slug="models",
    title="Models",
    blurb=(
        "See a neural network's structure: a graph you can click, a diagram you can save. The "
        "pages here read a stored description of a model, so they need no torch; on your own "
        "machine `modelviz.inspect_model(model, example_input)` makes one from a live model."
    ),
    order=65,
    pages=[
        Page(
            slug="architecture",
            title="Architecture of a CNN",
            summary=(
                "`ModelView` draws the module tree as a graph. Click a block to see its shapes "
                "and parameters; a folded block opens when selected. The outline below is the "
                "keyboard path."
            ),
            build=architecture,
            docs="models.md",
            adr=(55,),
            check=architecture_check,
        ),
        Page(
            slug="transformer",
            title="A transformer block",
            summary="The same view on one transformer block: attention, two norms and an MLP.",
            build=transformer,
            docs="models.md",
            adr=(55,),
            check=transformer_check,
        ),
        Page(
            slug="training",
            title="Training diagnostics",
            summary=(
                "`TrainingView` draws a stream of `TrainingProbe` records: the loss, a few layers' "
                "gradient norms, and layer-by-step heatmaps of gradient norm, dead channels and "
                "activation spread. Click a layer in the architecture for its histogram. This run is invented (the same every time) so the page needs "
                "no torch; hold a real probe's records with `ctx.tail(probe.topic)`."
            ),
            build=training,
            docs="models.md",
            adr=(55,),
            check=training_check,
        ),
        Page(
            slug="feature-maps",
            title="Feature maps of one image",
            summary=(
                "A drawn 7 was traced through a small CNN once; `FeatureMaps` shows every channel "
                "of the selected layer, one enlarged with the slider, and the layer's numbers. "
                "Click a layer in the architecture."
            ),
            build=feature_maps,
            docs="models.md",
            adr=(56,),
            check=feature_maps_check,
        ),
        Page(
            slug="mlp",
            title="A fully connected network",
            summary=(
                "A noisy 7 went through a small trained network (784, 32, 16 and 10 neurons). "
                "Colour is activation; the strongest connections into the chosen layer are drawn "
                "with their strength, teal for a push up and magenta for a push down. The last "
                "layer's brightest neuron is the answer."
            ),
            build=mlp,
            docs="models.md",
            adr=(56,),
            check=mlp_check,
        ),
        Page(
            slug="attention",
            title="Attention heads",
            summary=(
                "Eight tokens through two layers of four heads (a tiny causal model with a "
                "different habit per head: the previous word, the first word, itself, the "
                "nouns). Each column is a query token and shows where it looks; pick the layer, "
                "head and token, and the table lists the strongest links."
            ),
            build=attention_page,
            docs="models.md",
            adr=(56,),
            check=attention_check,
        ),
        Page(
            slug="attention-arcs",
            title="Attention between words",
            summary=(
                "The same eight tokens as lines: queries on the left, the tokens they look at on "
                "the right, line width for weight. Click a token to keep only its lines, and "
                "change the head to see the previous-word, first-word, self and noun habits."
            ),
            build=arcs,
            docs="models.md",
            adr=(56,),
            check=arcs_check,
        ),
        Page(
            slug="slabs",
            title="A picture through the layers",
            summary=(
                "The same traced 7 as slabs: the front face is each layer's real feature map, the "
                "depth is the channel count. Press Play to sweep through the network, scrub to "
                "stop on a layer, click a slab to select it, and pick which channel the faces show."
            ),
            build=slabs,
            docs="models.md",
            adr=(56,),
            check=slabs_check,
            local_only=(
                "it needs the separate indah-modelviz package (a browser module), which the "
                "docs' browser runtime does not install"
            ),
        ),
        Page(
            slug="dataflow",
            title="Skip connections",
            summary=(
                "A small residual network drawn by what feeds what, not by how it is nested: the "
                "operations between layers (add, relu, flatten) are nodes, and a skip connection "
                "is the thick pink line that jumps over a block. Built with torch.fx; a model it "
                "cannot trace keeps the tree and says why."
            ),
            build=dataflow,
            docs="models.md",
            adr=(55, 56),
            check=dataflow_check,
        ),
        Page(
            slug="patches",
            title="A picture as tokens",
            summary=(
                "How a vision transformer reads a picture: it is cut into patches, each patch "
                "becomes one token, and a class token goes first. Press Play to watch the tokens "
                "drop into the strip, click a patch or a token (or use the arrow keys) to find "
                "its twin on the other side."
            ),
            build=patches,
            docs="models.md",
            adr=(56,),
            check=patches_check,
            local_only=(
                "it needs the separate indah-modelviz package (a browser module), which the "
                "docs' browser runtime does not install"
            ),
        ),
        Page(
            slug="patch-attention",
            title="Where a patch looks",
            summary=(
                "Attention from one token over the picture's patches: click any patch (or the "
                "class token) to see where it looks, with each patch's share printed in it. "
                "Four heads with a habit each: nearby patches, the sun, the hill, and the "
                "class token."
            ),
            build=patch_attention,
            docs="models.md",
            adr=(56,),
            check=patch_attention_check,
            local_only=(
                "it needs the separate indah-modelviz package (a browser module), which the "
                "docs' browser runtime does not install"
            ),
        ),
        Page(
            slug="encoder-block",
            title="An encoder block",
            summary=(
                "One transformer block as a flow chart, drawn from the real dataflow of a model "
                "(the demo uses a stored dataflow; with none it draws the standard block). "
                "The pink arcs are the residual connections. Press Play: one pulse goes down the "
                "column, another takes each arc and meets it at the add."
            ),
            build=encoder,
            docs="models.md",
            adr=(56,),
            check=encoder_check,
            local_only=(
                "it needs the separate indah-modelviz package (a browser module), which the "
                "docs' browser runtime does not install"
            ),
        ),
        Page(
            slug="diagram",
            title="A diagram you can save",
            summary=(
                "`model_svg` returns SVG text, drawn here by an `Svg`. Pass `themed=False` for a "
                "file with fixed colours to hand to a `Download`."
            ),
            build=diagram,
            docs="models.md",
            adr=(55,),
            check=diagram_check,
        ),
    ],
)
