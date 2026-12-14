# See how a model is built

This guide shows you how to draw the structure of a PyTorch model as a graph you can click and as a diagram you can save. It assumes you have read the [Quickstart](quickstart.md). torch is your own dependency: indah never installs it, and a description of a model is plain data that needs no torch to show.

## Describe a model, then draw it

```python
import indah
from indah import modelviz

model = build_my_model()  # your own torch module
info = modelviz.inspect_model(model, example_input=sample_batch)  # one forward pass, no gradients

app = modelviz.ModelView(info, depth=3)

if __name__ == "__main__":
    indah.launch(indah.create_app(session=indah.Session(app)))
```

`inspect_model` reads the module tree and parameter counts. Pass `example_input` and it also runs one forward pass under `no_grad` in eval mode, so every module knows its input and output shapes and the order it ran in. Hooks are removed and training flags restored afterwards.

**Pass a module from your own code. Never `torch.load` a file a visitor uploaded:** that runs arbitrary code. `ModelInfo.from_json` is the only file-shaped input, and it reads plain JSON with hard limits.

<indah-live page="models/architecture"></indah-live>

Click a block to see its shapes and parameters. A block folded by `depth` opens when you select it, and the rest of the graph keeps its place. Dashed outlines are frozen modules; dashed arrows show the order the modules ran.

<indah-live page="models/transformer"></indah-live>

## Follow one input through the network

`modelviz.trace(model, x)` runs one input through the model and keeps, for every layer, a small reduced picture of what it computed (the first item's channels, at most 64 channels and 64 pixels by default, normalised per layer). A `Trace` is plain data: `to_json()` and `Trace.from_json(text)` keep it. `FeatureMaps(trace, selected=sel)` shows the selected layer's channels as one picture, one channel enlarged with a slider, and a table of the layer's numbers (the text version of the picture). Dead channels are those that stay at the layer's minimum, which is what a ReLU leaves.

<indah-live page="models/feature-maps"></indah-live>

### A fully connected network

For an MLP, `MLPView(trace)` draws the neurons in columns, coloured by their activation for the traced input, with each neuron's strongest incoming connections (width and opacity are `|weight x input|`; teal pushes up, magenta pushes down). A layer wider than 64 neurons lists the most active ones and says how many more exist. A slider steps through the layers, and a heatmap shows the weights into the chosen layer. `trace` keeps a sampled weight matrix for every `nn.Linear` for this.

<indah-live page="models/mlp"></indah-live>

In your own app, call `await modelviz.atrace(model, x)` from a handler: it runs the pass off the event loop, one at a time, and raises `TraceBusy` rather than stacking passes on one model or GPU. Decode and size-check a visitor's picture in your own `preprocess`; a visitor's input is untrusted data.

### Attention heads

`attention(model, x)` captures the attention weights of one input: from a Hugging Face model with `output_attentions` (load it with `attn_implementation="eager"`, because fused attention never builds the weights), from `nn.MultiheadAttention`, or from a function you write (`softmax_attention(q, k)` recomputes the weights from hooked queries and keys). `AttentionMap(trace)` shows one head as a heatmap: each column is a query token, each row a token it may look at, with sliders for the layer, the head and the token, and a table of that token's strongest links. A decoder's causal mask is noted for you. At most 128 tokens and 64 heads are kept, as bytes.

<indah-live page="models/attention"></indah-live>

`AttentionArcs(trace)` draws the same weights as lines between two columns of tokens (the look of bertviz's head view): click a token on the left to keep its lines, or one on the right to keep the lines into it. It is built from `Graph`, so it adds no script to the page and follows the app's theme.

<indah-live page="models/attention-arcs"></indah-live>

### Fused attention: recompute the weights

Modern models call `scaled_dot_product_attention`, which never builds the weights, so there is nothing to hook. Hook the query and key projections instead and let `softmax_attention` rebuild what the kernel computed:

```python
def extract(model, x):
    seen = {}
    hooks = [
        model.q_proj.register_forward_hook(lambda _m, _i, out: seen.update(q=out)),
        model.k_proj.register_forward_hook(lambda _m, _i, out: seen.update(k=out)),
    ]
    try:
        model(x)
    finally:
        for h in hooks:
            h.remove()
    split = lambda t: t.view(1, -1, HEADS, HEAD_DIM).transpose(1, 2)
    return softmax_attention(split(seen["q"]), split(seen["k"]), causal=True)


trace = attention(model, x, extract=extract, tokens=words)
```

The names and the head split depend on your model; the test in `tests/torch/test_attention.py` runs this exact recipe.

`examples/trace_text.py` is a complete app: it builds a tiny random-weight GPT-2 from a config (no download), lets a visitor type a sentence, and shows `AttentionMap` and `AttentionArcs` for it. The text is length-capped and limited to the words in a small vocabulary before the model sees it.

### A picture through the layers, as slabs

The separate package `indah-modelviz` (`pip install indah-modelviz`; it depends on indah and never on torch) draws a traced picture as slabs: the front face of each layer is its real feature map, the depth is the channel count, and the colour is the layer type.

```python
import indah_modelviz
from indah.modelviz import trace

indah_modelviz.register()
view = indah_modelviz.TraceStack(trace(model, x))  # a Trace, or a Signal of one
```

Press **Play** to sweep the input through the network, drag the scrubber to stop on a layer, click a slab (or use the arrow keys) to select it, and move the **Channel** slider to change which channel the faces show. The sweep runs in the browser and sends nothing while it plays; with `prefers-reduced-motion` Play jumps to the end and the scrubber still steps through the layers. A collapsible list of the same layers is the text alternative. It is a single same-origin script served through indah's component bridge, so it runs under `csp="strict"`, and it is only the package you install: nothing is added to indah itself.

`PatchView(picture_bytes, grid=(14, 14))` from the same package shows how a vision transformer reads a picture: the picture cut into patches, a strip of tokens (the class token first, then one per patch, coloured by its patch and numbered by position), and a caption of what a patch becomes. **Play** drops the tokens into the strip; click a patch or a token, or use the arrow keys, to select it (`selected` gets the token index, 0 for the class token). Like the sweep it runs in the browser and sends nothing, and `prefers-reduced-motion` turns Play into a jump to the end. The picture must be PNG or JPEG bytes your code already checked.

`PatchAttention(picture_bytes, attention_trace, grid=(14, 14))` adds the attention: click a patch (or the class token) and every patch is shaded by how much attention it gets from that token, with its share printed in it; sliders pick the layer and the head, and a sentence names the strongest links. The attention trace has the class token first and then the patches in reading order (`indah.modelviz.attention` of a Hugging Face ViT gives exactly that).

`EncoderBlock(flow)` draws one transformer encoder block as a flow chart: norm, attention, add, norm, MLP, add, with the residual connections as arcs on the side. Give it the `flow` of `inspect_model(block, x, graph="fx")` and it follows your model's real dataflow (neighbouring operations of one kind fold into one box, and every edge that skips a box is a residual arc); with no flow it draws the standard pre-norm block. **Play** sends a pulse down the column while a second pulse takes each arc and meets it at the add; it runs in the browser, sends nothing, and jumps to the end under `prefers-reduced-motion`. `scores=class_scores(logits, labels)` adds the head's top classes as bars. Click a box or use the arrow keys to select it.

`examples/trace_vit.py` puts the three together for a tiny Hugging Face ViT built from a config (no download): upload a picture, press Play to watch it become tokens, click a patch to see where it looks, with the encoder block below. It needs `pip install indah-modelviz`; torch, transformers and Pillow are yours.

`examples/trace_cnn_slabs.py` is a complete app: upload a picture and watch it sweep through a small CNN. The Studio has the same page (Models, "A picture through the layers") when you run it locally; the docs' browser runtime cannot install the package, so there is no live embed here.

### Try it on your own pictures and digits

Two complete apps in `examples/` do this with torch (your own dependency; the models are built from config, so nothing is downloaded):

- `examples/trace_cnn.py`: upload a picture and click a layer of a small CNN to see its channels. It checks the size, the type and the pixel count of the file before it decodes anything.
- `examples/trace_mlp.py`: type a digit and watch a small trained fully connected network answer. The text is length-capped and must be a single digit.

### Keep a visitor's input safe

A picture or a prompt a visitor sends is untrusted data, and a forward pass is work they can trigger.

- **Never `torch.load` (or unpickle) a file a visitor uploaded.** It runs arbitrary code. Load your model from your own code, and let visitors send only pictures or text.
- **Cap the input before you decode it:** file size, pixel count (a decompression bomb is refused from its header), allowed types, and for text a length. Do it in your `preprocess`, in Python; the browser's `accept` is only a hint.
- **Limit the work.** `atrace` runs one pass at a time and answers `TraceBusy` otherwise. A hosted app with many users should add its own limits and a queue in front of a shared model, and does not get a shared GPU from indah.
- **A trace is cached per session** (it is a value in your own `Signal`); a `Topic` or a module-level variable is shared by everyone.

### Skip connections and the real dataflow

The module tree shows how a model is nested, not what feeds what. `inspect_model(model, graph="fx")` also runs `torch.fx.symbolic_trace` (on your own model: it runs your `forward` on placeholders, with no data) and keeps the dataflow, and `ModelView(info, flow=True)` draws it: the layers, the operations between them (`add`, `relu`, `flatten`) and the input and output. A skip connection is the thick pink line that jumps over a block.

```python
info = inspect_model(model, example_input=x, graph="fx")
view = ModelView(info, flow=True, depth=2)
```

Some models cannot be traced this way (data-dependent control flow, and most Hugging Face models, which need their own tracer). Then the module tree is shown and the first line of the detail panel says why; nothing fails.

<indah-live page="models/dataflow"></indah-live>

## Save a diagram

`model_svg(info, depth=3)` returns SVG text. Draw it with an `Svg`, or pass `themed=False` for fixed colours and hand it to a `Download`.

<indah-live page="models/diagram"></indah-live>

```python
file = indah.DownloadFile(
    modelviz.model_svg(info, themed=False).encode(), "model.svg", "image/svg+xml"
)
```

## Watch training

`TrainingProbe` attaches to your model and costs almost nothing between samples. Every tenth training step (set with `every`) it reduces each layer's output on the device and makes one transfer to the host. It reads gradients from `p.grad`, so there are no backward hooks. Call it once per step, after `backward()`:

```python
probe = modelviz.TrainingProbe(model, every=10)
...
loss.backward()
probe.step(step, loss=loss.item(), lr=opt.param_groups[0]["lr"])
```

It publishes to `probe.topic` from any thread, so training can run in a worker. In the page, hold it with `records = ctx.tail(probe.topic)` and draw it with `modelviz.TrainingView(records, layers=[...])`. `modelviz.HistogramView(records, selected=sel)` adds a layer's activation histogram and a timeline to scrub back through the last sampled steps; share `sel` with `ModelView(info, selected=sel)` and a click on the architecture picks the layer. The timeline has a fixed set of points ("latest", "1 back", ...), because a `Timeline` cannot grow as records arrive. The page below feeds both an invented run.

<indah-live page="models/training"></indah-live>

### What the probe costs

| When | What runs | Cost |
|---|---|---|
| Every step that is not sampled | one yes-or-no check in each hooked layer | negligible |
| A sampled step (every `every`-th) | about ten small tensor operations per layer on the device, then each layer's gradient norm | a few small kernels per layer |
| End of a sampled step | one transfer of all the numbers to the host, one dict published | one device sync |
| Memory | small reduced tensors until `step()`; nothing is kept after it | a few kilobytes per layer |

Raise `every` to sample less often. On a CPU the histogram is the largest part (in a toy run, `torch.histc` took about 10 ms per layer), and a GPU makes it a kernel launch. Records stop after `max_steps`, and `layers=[...]` limits which layers are watched (more than 64 leaf modules asks you to choose).

**A `Topic` is shared by every session.** The probe publishes to one `Topic`, so every open tab shows the same run. That is right for your own notebook. A hosted app with several users needs one model, one probe and one training thread per user, because their runs are different. Never share one probe between users.

The complete app is `examples/train_diagnostics.py`: a small model on synthetic tensors, trained in a worker thread on the CPU in seconds, with nothing to download.

## Keep a description

`info.to_json()` gives plain JSON, and `ModelInfo.from_json(text)` reads it back. Store it next to your results to show a model later, in a notebook or on a machine with no torch. More than 20,000 modules, a depth over 64, names over 200 characters or a text over 2 MB raise `ValueError`.
