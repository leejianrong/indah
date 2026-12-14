# ADR-0055: Model visualisation, architecture and training diagnostics for PyTorch

- Status: **Accepted** 2026-12-12 (owner took all seven recommendations; nothing here is built yet)
- Date: 2026-12-12
- Deciders: Jian (owner)
- Builds on: ADR-0048 and ADR-0053 (Graph, Timeline), ADR-0049 (Chart), ADR-0019 (Heatmap), ADR-0042 (extras
  and size), ADR-0036 and ADR-0037 (limits), ADR-0041 (docs run Studio pages in the browser)
- Epic: IND-E34. Planning card: IND-282.
- Does not touch: the open ADR-0053 questions (Timeline step cap, `layout="stable"` default,
  `Timeline(link=graph)`) and ADR-0043 question 1. This plan uses `Timeline` and `Graph` as they are.

## Problem

People who train models in Colab or Runpod want to see two things without leaving the notebook:

1. **What the model is.** Its layers, how they nest, where the parameters are, what shape flows through.
   Today that is `print(model)` (a wall of text) or a separate tool (Netron, torchview, TensorBoard) that needs
   an export step, a second port or a Graphviz binary.
2. **What it is doing while it trains.** Loss, per-layer gradient norms, activation statistics, dead units.
   Today that is TensorBoard (a second server) or hand-written logging.

indah already has the pieces to draw both: a directed, layered `Graph`, an `Svg` component, a streaming
`Chart` and `Heatmap`, a `Timeline`, and a `Topic` that a training thread can publish to. What is missing is
the part that **reads a model** and the part that **collects numbers cheaply from a running loop**.

## What already exists (and is reused as is)

| Need | Reused | Note |
|---|---|---|
| Node-link view, directed, top to bottom | `Graph(directed=True, layout="layered")` (ADR-0048, IND-264) | Click sets `selected`; `shape`, `dash`, `ring`, `opacity`, `group`, `size` styles exist (ADR-0053). No frontend change needed. |
| Replace a graph and keep positions | `Graph(update="keep")` (ADR-0053) | Expanding a collapsed block does not move the rest. |
| Static, sanitised drawing | `Svg` and `parse_svg` (IND-275) | Only drawing elements; no `marker`, `use`, `style`, `class`. Arrowheads must be polygons. |
| Loss and norm curves, histograms | `Chart` with `push`/`extend` (O(point) on the wire) and `kind="bars"` | A histogram is a bars chart with `x_scale="category"`. |
| Layer by step field | `Heatmap` with `push_column` and `row_labels` | Column-major, so one new column per sampled step. |
| Replay recorded steps | `Timeline(value, points, density=...)` | `density` can mark steps with a gradient spike. |
| Thread to UI | `Topic.publish_threadsafe`, `ctx.tail(topic)` (a bounded `Stream`) | The reactive core is single-threaded (`reactive.py`); a training loop in the notebook's main thread must not touch a `Signal`. |
| Text outline | `JsonTree`, `Expander`, `Table` | A module tree as a collapsible outline needs no new component. |
| Download a file | `Download`, `Session.serve_file` | For the SVG export. |

**Genuinely new** is Python only: a torch-free `ModelInfo` data model, a duck-typed reader that fills it from a
model, a layout and drawing function, and a recorder that collects statistics from hooks. **No new
component, no new wire type, no frontend change, no `protocol_version` bump** (ADR-0005). The lazy `graph.js`
module has 1.9 KB of budget left (23,136 of 25,000 raw), so a plan that needed Graph changes would cost a limit
raise; this one does not.

## Decision

### 1. One torch-free data model, one torch-touching reader

```python
# inspect_model is the only function that reads torch objects
info = indah.modelviz.inspect_model(model, example_input=None)
text = info.to_json()  # plain data, validated, size-limited
info = indah.modelviz.ModelInfo.from_json(text)
```

`ModelInfo` is a tree of plain dicts: per module `name` (dotted path), `type` (class name), `params`,
`trainable`, `param_shapes`, `children`, and, when a forward pass was run, `in_shapes` and `out_shapes`.
Everything else (the Graph, the SVG, the outline, the Studio and docs examples) is a pure function of
`ModelInfo`. This split is the point of the design:

- Nearly all of it is **tested without torch** (CI has no torch, and the base install must not gain one).
- The Studio page and the docs embed run in Pyodide from a stored `ModelInfo`, with no torch, so every reader
  of the docs sees a real model explorer (ADR-0041).
- `inspect_model` is **duck-typed** like indah's pandas support: it calls `named_children()`, `parameters(recurse=False)`, `register_forward_hook` and reads `.shape` and `.dtype`. It never `import torch` at module
  level, and a test asserts that importing `indah` and `indah.modelviz` leaves `"torch"` out of `sys.modules`.

### 2. What to read from the model: tree always, shapes on request, fx later

| Source | Gives | Cost and failure | Verdict |
|---|---|---|---|
| **Module tree** (`named_children`) | Nesting, class, parameter counts, frozen or not | Free. Works on any `nn.Module`, on the `meta` device, before any data exists. Shows no dataflow, so residual connections are invisible. | **Always.** The base of everything. |
| **One hooked forward pass** with an example input under `no_grad` | Input and output shapes per module, call order, which modules actually ran | One forward on a batch of 1. Hooks removed in a `finally`; the model's `training` flag restored. Dynamic control flow is fine (it records what ran). Shapes are of tensors, tuples and dicts of tensors, anything else is `"?"`. | **Yes, optional** (`example_input=`). |
| **`torch.fx.symbolic_trace`** | True dataflow including skip connections | Fails on data-dependent control flow and on most Hugging Face models without their own tracer; the graph is of functions and methods, not modules, and is far larger. | **Later, opt-in** (`graph="fx"`, falls back to the tree with a message). Not in the first release. |
| `torch.export` | Exact program | Version-sensitive, heavy, restricts the model. | Not planned. |

**Nested tree, Graph, or both: both, from the same `ModelInfo`.**
The tree is the truth (modules nest). The first-cut `Graph` is **the module hierarchy drawn top to bottom**
(parent to child, directed), collapsed to a chosen depth (default 3) with a node's `size` set from its
parameter count, `group` from its class name, `dash` for a frozen module and `ring` for the selected path.
A model with thousands of modules (a transformer) stays readable because deep blocks are collapsed into one
node ("12 x TransformerBlock, 7.1M params"), and **selecting a collapsed node expands it**: Python rebuilds the
graph with `update="keep"` so the rest does not move. With the forward pass, `dashed` edges join modules in call
order, so a `Sequential` reads as a chain. A detail panel (shapes, parameter table) follows `selected`, which
is what ADR-0048 intended `selected` for. The outline (`JsonTree` or `Expander`) is the keyboard and
screen-reader path, because a canvas graph is not a text equivalent.

### 3. The generated diagram: SVG yes, PNG no

`model_svg(info, depth=3)` returns SVG text: a left-to-right or top-to-bottom block diagram laid out in
Python (layers in boxes, arrows as polygons, shape labels on the edges). It uses only what the `Svg`
sanitiser accepts, so the **same string** works in an `Svg` component (a static, no-JS, themed view that
also prints well) and as a file for `Download` (the export). Colours are `var(--token)` in the component and
resolved to fixed colours when saving to a file. All text is escaped by the XML writer, never by string
formatting.

PNG is left out: it needs a rasteriser (cairosvg, or matplotlib which `indah[plot]` already uses for
`Plot`) and a user can open the SVG anywhere. If wanted later, `matplotlib` is already an optional extra.

Why not make the export a separate, richer renderer? Two renderers drift. The SVG layout is one small
layered layout (about 150 lines) and the live `Graph` keeps its own, so the cost is one extra code path, not
two feature sets.

### 4. Training diagnostics: gradients without hooks, activations by sampling, one host sync

```python
# attaches forward hooks, which do nothing until a sampled step
probe = indah.modelviz.TrainingProbe(model, every=10, bins=32)
...
loss.backward()
# once per iteration, before opt.step()
probe.step(step, loss=loss.item(), lr=opt.param_groups[0]["lr"])
...
probe.remove()  # or `with probe:`; detaches every hook
```

- **Gradients need no hooks.** After `backward()` each `p.grad` already exists; `probe.step` reads the norm
  of each parameter group per layer. No backward hook, none of their known pitfalls (in-place ops, the
  full-backward-hook restrictions), nothing registered on the autograd graph.
- **Activations are sampled.** Forward hooks are registered once on **leaf modules only** and cost one
  boolean check on a non-sampled step. On every `every`-th step each hook computes **on the device**: mean,
  std, absolute max, the fraction of exactly-zero values, and a fixed-bin histogram (`torch.histc`, with the
  range clamped to the layer's running min and max). The hook never calls `.item()` or `.cpu()`; it appends
  small tensors to a list. **`probe.step` stacks them and does one transfer** per sampled step, because a
  host sync per layer per step is what makes naive monitoring slow on a GPU.
- **Dead units.** For modules whose output follows a ReLU-family activation, the fraction of output channels
  that are zero for every item in the batch. Reported per layer as `dead_frac`; the definition is documented
  because "dead neuron" is loose.
- **Nothing keeps a tensor.** Hooks detach and reduce immediately, so the probe holds numbers, never
  activations, and adds no memory beyond one batch of reductions. A unit test checks that no stored object is a
  tensor (by duck type).
- **To the UI.** `probe.topic` is a `Topic`; `probe.step` publishes one plain dict per sampled step with
  `publish_threadsafe`, so a training loop in the notebook's main thread, or in a worker thread, never touches
  a `Signal`. The page holds `ctx.tail(probe.topic)` and a `TrainingView(stream)` builds from it:

| Shown | Component | How |
|---|---|---|
| Loss and learning rate over steps | `Chart` | `push` per record, O(point) |
| Gradient norm per layer over steps | `Chart` (top-N layers) and `Heatmap` (all layers by step) | `Heatmap.push_column`, `row_labels` = layer names |
| Dead fraction and activation std per layer | `Heatmap`, same shape | one column per sampled step |
| Histogram of a layer's activations or gradients | `Chart(kind="bars", x_scale="category")` | the layer comes from `Graph.selected`, so clicking the architecture picks it |
| Scrub back through sampled steps | `Timeline`, `density` = gradient spikes | shows the stored histogram of that step |

  `TrainingView` takes a `Stream`, not a `Topic`, so a Studio page feeds it from a seeded synthetic source and
  **runs in Pyodide**; only the real-torch example needs a server.
- **Bounded.** Scalars are kept for every sampled step up to `max_steps` (default 5,000, oldest dropped);
  histograms only for the last `keep_hists` sampled steps (default 50); layers shown at most 64 (the rest
  grouped by parent). These caps are constructor arguments with hard ceilings, checked in Python, in the
  style of `Graph(max_nodes=)`.

### 5. Packaging, dependencies and size

**torch is never an indah dependency, direct or optional.** There is **no `indah[torch]` extra** either:
an extra that names torch would invite `pip install indah[torch]` to pull a 2 GB wheel into a Colab runtime
that already has one, and the version pin would fight the user's CUDA build. The module needs no extra at all
(it duck-types), so `pyproject.toml` `dependencies` and `optional-dependencies` do not change, and
`direct_dependencies` (4 measured, budget 5) and `base_install_distributions` (14) are unchanged. A unit test
pins that.

Placement and budget, measured on 2026-12-12 against `docs/size-budget.json`:

| Metric | Now | Budget | Headroom | This plan (estimate) |
|---|---|---|---|---|
| Python source | 715,640 | 725,000 | 9.4 KB | about 20 KB: `ModelInfo` 4, reader 5, diagram 5, probe 6 |
| Wheel | 656,728 | 672,000 | 15.3 KB | about +6 KB gzipped |
| `graph.js` raw / gzip | 23,136 / 9,577 | 25,000 / 10,300 | 1.9 KB / 0.7 KB | 0 (no frontend change) |
| Shell, editor, map | unchanged | | | 0 |

So the **wheel fits and Python source does not**: the cards raise `python_source_bytes` from 725,000 to about
**745,000**, set from the measurement in each PR as the file's convention requires (the PR description and the
CHANGELOG say why). Options:

| Option | Why / why not |
|---|---|
| **In-tree `indah.modelviz`, duck-typed, lazily imported (recommended)** | Smallest friction: one install, the Studio and docs import it, tests share a tree. Cost is the 20 KB above, paid by every install including those that never train a model. |
| A separate distribution (`indah-modelviz`) | Zero core size, but a second release train, a second CI and a version matrix for a project with one maintainer. Worth it only if the budget fight recurs. |
| Examples only (no library API) | Free, but every user copies 300 lines and the docs cannot embed a working explorer. |

### 6. Where it lives and how it is shown

- **Module** `src/indah/modelviz.py` (split to a package only if it passes about 25 KB). Public names:
  `inspect_model`, `ModelInfo`, `model_graph`, `model_svg`, `ModelView`, `TrainingProbe`, `TrainingView`. They
  live under `indah.modelviz` and are not added to `indah.__all__`, so the top-level namespace stays small.
  Each still gets a Studio page and a docs section, because the project rule is that a documented name is shown
  live (`tests/unit/test_docs_embeds.py`); a unit test lists them so a new one cannot skip a page.
- **Studio** gains a chapter, "Models" (`examples/studio/chapters/ml.py`): `architecture` (a stored
  `ModelInfo` of a small CNN and a small transformer block, Pyodide-runnable) and `training` (the synthetic
  feed above). `docs=` points at a new `website/docs/models.md` with `<indah-live>` embeds.
- **Examples** (torch is the user's dependency, as transformers is in `examples/chatbot.py`):
  `examples/model_explorer.py` builds a small CNN and a tiny transformer block, and
  `examples/train_diagnostics.py` trains a small model on **synthetic tensors** (no dataset download, runs in
  seconds on CPU) with the probe attached. A Colab notebook can follow; it is not in the first release.
- **Docs**: one new page, `models.md`, with a "bring your own model" recipe and the cost table of the probe.

## Security

- **Never load a model from a file the visitor sent.** `torch.load` and pickle execute arbitrary code, so an
  `Upload` feeding `torch.load` is remote code execution. `inspect_model` takes a **live module object** from
  the app's own code, and the docs say so in bold. The only file input is `ModelInfo.from_json`, which parses
  JSON, checks the schema, and rejects more than 20,000 modules, depth over 64, names over 200 characters and
  a text over 2 MB (`ValueError`, as `parse_svg` does).
- **Names are data, not markup.** Layer names, class names and shapes reach the UI as text props and the
  SVG through the XML writer; a layer named `<script>&"` renders as text and the SVG still passes `parse_svg`.
  A test feeds hostile names to every output.
- **Under `csp="strict"` nothing changes** (no new script, no `style`, no inline handler). The e2e suite already
  fails on a violation and covers the new pages.
- **A `Topic` is shared by every session of an app.** A hosted multi-user app that trains per user must create a
  probe and topic per user, or every viewer sees every run; the docs say so and the Studio page does not use
  `/apps/hosted/`. The probe is only ever created by app code, so a visitor cannot attach hooks to a model.
- **Cost is bounded in Python**, not trusted from the browser: `every`, `bins`, `max_steps` and `keep_hists`
  have hard ceilings, so a bad value cannot make the training loop pay for a histogram per layer per step.

## Tests (failing first, in the order of the cards)

1. `ModelInfo` round trip, limits, hostile names, schema errors: pure Python, fast gate.
2. `inspect_model` against **fake modules** that implement the duck-typed surface (`named_children`,
   `parameters`, `register_forward_hook`, objects with `.shape`): tree, counts, frozen, hooks removed after an
   exception, `training` restored. No torch in `dev`.
3. `sys.modules` guard: importing `indah` and `indah.modelviz` imports no `torch`; the dependency counts in
   `size-budget.json` are unchanged.
4. `model_graph` and `model_svg` as pure functions: depth collapse, expansion keeps ids stable, every SVG
   passes `parse_svg`, an unknown or hostile name is escaped.
5. `TrainingProbe` against fakes: sampling cadence (no work off the sampled step), one transfer per sampled step
   (a counting fake), no stored tensor, thread-safe publish from another thread, `remove()` detaches all.
6. **Real torch**, in its own workflow (`.github/workflows/torch.yml`, the CPU wheel, marker `torch`, like
   `studio-pyodide.yml`): a CNN and a transformer block through `inspect_model` and the probe for 20 steps, and
   a measured overhead of the probe against a bare loop (recorded, informational, as ADR-0048 treats frame rate).
   Never part of `make check` or `dev`.
7. Browser e2e under `csp="strict"` for both Studio pages (click a node, expand a block, scrub the timeline),
   and `tests/e2e/test_studio_pyodide.py` runs them in Pyodide.

## Alternatives considered

| Option | Why not |
|---|---|
| Wrap TensorBoard or Netron | A second server and a second port, which is what indah removes; neither works in Studio or Pyodide. |
| Depend on `torchview`, `torchinfo` or `hiddenlayer` | They pull Graphviz or torch-version constraints into the install, and we need data, not their pictures. `torchinfo`-style summaries are cheap to write against the duck-typed surface. |
| Full `torch.fx` graph in the first cut | Breaks on data-dependent models, is huge, and is not needed for a useful first view. Kept as an opt-in follow-up. |
| Backward hooks for gradients | More overhead and more pitfalls than reading `p.grad` after `backward()`. Per-activation gradients (rarely wanted) can be a later opt-in. |
| Stream every step | Pays a host sync and a wire message per step. Sampling every 10th by default is a documented, adjustable cost. |
| A new `ModelGraph` or `Histogram` component | The existing `Graph` and `Chart` already carry it; a new type would need a frontend change against 1.9 KB of lazy-module headroom. |
| Put the reader in `examples/` | It would be untested and could not be embedded in the docs. |

## Not in scope (deliberately left out)

`torch.fx` and `torch.export` graphs, attention-map and embedding visualisation, TensorFlow, JAX and ONNX
inputs, loading a model or checkpoint from a file, per-activation gradients, FLOPs and memory estimates,
distributed or multi-GPU aggregation (rank 0 only), a PNG export, saving a run to disk for later comparison,
editing the model from the UI, and a Colab notebook.

## Consequences

- indah can draw a model's architecture and a live view of its training from a notebook cell, with no second
  server and no change to the wire protocol or the shell.
- Python source grows about 20 KB and its budget rises to about 745,000; the shell, the lazy modules and the
  dependency list do not change.
- `indah.modelviz` becomes public API in 0.x, so its names are listed in the CHANGELOG as `Added`.
- The reader is duck-typed, so a torch release that renames a hook method breaks it only at run time; the
  real-torch workflow is the guard, and it must run before a release that touches `modelviz`.

## Decisions (owner, 2026-12-12)

The owner accepted the recommendation on every question below. Cutting a release is still the owner's call.

## The questions, as asked

1. **In-tree, with a Python source budget raise to about 745,000 (+20 KB)?** Recommend yes. The alternative is
   a separate package, which I would take only if you expect more budget fights.
2. **Is the first cut the module hierarchy plus call-order edges, with `torch.fx` dataflow later?** Recommend
   yes: the hierarchy is useful alone and never fails.
3. **SVG export only, no PNG?** Recommend SVG only.
4. **Names under `indah.modelviz` and out of `indah.__all__`?** Recommend yes: it keeps the top level small and
   marks the area as new. (If you prefer top-level names, `test_studio_coverage.py` then enforces a page for each.)
5. **A torch CPU workflow that runs on PRs touching `modelviz`, informational at first and required once it is
   stable?** Recommend yes; without it the duck-typed reader is tested only against fakes.
6. **Defaults: sample every 10 steps, 32 bins, scalars for 5,000 steps, histograms for the last 50?**
   Recommend yes; the real-torch job reports the overhead so the numbers can move.
7. **Release split: 0.20.0 is the architecture view (useful alone), 0.21.0 adds training diagnostics?**
   Recommend yes. Cutting either release is your call, not part of this plan.

## Amendment 2026-12-15 (IND-319): the dataflow comes from torch.fx, opt in

ADR-0055 left dataflow out ("the module tree cannot show a skip connection") and parked it as IND-303. It
is now in, small and opt in:

- `inspect_model(model, graph="fx")` calls `torch.fx.symbolic_trace` (imported lazily; torch stays the
  user's dependency) and keeps `flow = {nodes: [{op, name, target}], edges: [[from, to]]}` beside the tree,
  with limits (5,000 nodes, 20,000 edges, names 200 characters) and the same validated JSON. `ModelView(...,
  flow=True)` and `model_graph(..., flow=True)` draw modules, the operations between them and the input and
  output; an edge that spans more than three operations (a skip connection) is thick and coloured.
- **When it cannot trace** (data-dependent control flow, most Hugging Face models, which need their own
  tracer) the plain tree is shown and `flow_note` says why. indah does not call `transformers`' tracer and
  does not try custom tracers; that is the user's choice and a later card if wanted.
- **Size:** the code is Python in `indah.modelviz`, about 120 lines. The Python-source cap was dropped
  (ADR-0056 answers); the wheel, shell and dependency-count limits are unchanged and still gate.
- **Security:** symbolic tracing runs the model's own `forward` on placeholders, so the rule is the rule of
  every other reader here: the model comes from the user's code, never from a file a visitor sent.
