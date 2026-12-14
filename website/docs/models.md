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

## Keep a description

`info.to_json()` gives plain JSON, and `ModelInfo.from_json(text)` reads it back. Store it next to your results to show a model later, in a notebook or on a machine with no torch. More than 20,000 modules, a depth over 64, names over 200 characters or a text over 2 MB raise `ValueError`.
