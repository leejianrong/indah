# ADR-0056: Model explorer, watching an input flow through a network

- Status: **Accepted** 2026-12-12 (owner agreed the direction, the prototype and every recommendation below; nothing here is built yet; the five questions at the end were answered 2026-12-14: every recommendation accepted, except that the Python-source size cap is under review, see question 2)
- Date: 2026-12-12
- Deciders: Jian (owner)
- Builds on: ADR-0055 (ModelInfo, `inspect_model`, the probe), ADR-0039 (web-component bridge), ADR-0048 and
  ADR-0053 (Graph and its element styles), ADR-0019 (Heatmap), ADR-0017 (`serve_file`), ADR-0038 (CSP)
- Epic: IND-E35 (cards IND-305 to IND-323). Prototype: the owner approved an interactive mock (fully connected, CNN slabs, attention,
  vision transformer) on 2026-12-12; it was throwaway and is not in the repo.
- Does not touch: the open ADR-0053 questions (Timeline step cap, `layout="stable"` default,
  `Timeline(link=graph)`) and ADR-0043 question 1.

## Problem

ADR-0055 shows what a model **is** (its structure) and how it **trains** (loss, gradients, activation
statistics). It does not show what a model **does to one input**. The goal here is a dashboard builder's
experience: a person gives a sample input (a picture, a drawn digit, a text prompt), and watches it move through
the network, layer by layer, with the activations, feature maps and attention weights of that input, animated.
Four families matter: fully connected networks, CNNs, vision transformers and text models.

The four reference pictures the owner supplied are four different drawings, not one:

| Reference | What it is | Needs |
|---|---|---|
| FCN and VGG-16 | Oblique-projected slabs: width is resolution, depth is channels, skip connections | A slab renderer, and a dataflow graph for the skips |
| Multi-head attention | An isometric exploded view with the real score matrices as cell grids | Real attention weights and a grid renderer |
| ViT | A flat block diagram: patch grid, token strip, encoder with residuals | Patches of the user's picture, a block renderer |
| (a fully connected network) | Neurons as circles with weighted edges | A node-link view with per-neuron activation |

## What already exists (reused)

| Need | Reused | Gap |
|---|---|---|
| Structure, shapes, hooks | `ModelInfo`, `inspect_model`, the hook machinery of `TrainingProbe` (ADR-0055) | A hook that keeps **one input's** activations, not statistics |
| Neuron graph | `Graph(layout="given")` with node `color` and `size`, edge `width` and `opacity` (ADR-0048, ADR-0053) | Capped at a few thousand edges; no pulse animation |
| Weight matrices, per-head attention | `Heatmap` (column-major `z`, `row_labels`) | Token labels on both axes |
| A picture or a mosaic | `Image`, `Upload`, `ImageOverlay`, `serve_file` | A tile format and a PNG encoder without Pillow |
| Run in the browser for docs | The Studio and Pyodide pipeline (ADR-0041) | No torch there: a recorded trace replays instead |
| A custom module component | `register_component(module=...)` (ADR-0039): a same-origin ES module up to 1 MB, JSON props, forwarded events, strict-CSP safe | None |
| Binary data too big for a prop | `Session.serve_file` (a link the module can `fetch`) | Tile endpoint conventions |

**Genuinely new:** the trace (capture one input's activations), tile mosaics, attention extraction, an MLP
view, a slab and a patch renderer, and a playback transport. **No change to the wire protocol or the shell.**
The shell has 3.3 KB of headroom (506,724 of 510,000), so anything frontend-heavy must be a lazy module and
cannot live in the core wheel.

## Decision

### 1. The trace: one input, captured once, replayed many times

```python
# one forward pass under no_grad; hooks are removed in a finally
trace = indah.modelviz.trace(model, x, preprocess=None)
trace.layers  # ordered: name, kind, shape, a reduced tile set, stats
text = trace.to_json()  # plain data, validated, size-limited; never pickle
trace = indah.modelviz.Trace.from_json(text)
```

- **Hooks, not copies.** Forward hooks on the leaf modules that `ModelInfo` already lists. Each hook reduces
  **on the device** (normalise, pick up to `max_channels` channels, downsample to at most `max_side` pixels,
  cast to uint8) and the trace does one transfer per layer. Defaults: 64 channels, 64 px, hard ceilings checked
  in Python. A tensor is never stored.
- **Tiles, not messages.** A layer's tiles are a PNG mosaic served with `serve_file` and fetched when the
  layer is selected. A layer is about 64 KB raw, so a 50-layer model would be 3 MB on the SSE stream if sent
  whole. The prop carries only names, shapes, stats and a link.
- **A PNG encoder without Pillow** (zlib and struct, about 40 lines) keeps the base install unchanged.
- **Run off the event loop.** `trace` runs in an executor thread under a concurrency limit (default 1), so a
  forward pass never blocks the UI and two visitors cannot stack passes on one GPU.
- **The model is the user's, the process is the user's.** v1 runs in the notebook or pod that holds the model.
  A shared hosted GPU serving many visitors is out of scope (see Security).

### 2. Fully connected networks

`MLPView(trace)` builds a `Graph(layout="given")` from the trace: neurons placed in columns, node colour from
activation, edge `width` and `opacity` from `weight x input` (signal) or `|weight|` (weights only). Big layers
are capped: the top `max_neurons` (default 64) by activation per layer, the top `k` (default 8) incoming edges
per neuron, and the rest folded into a "+ N more" node. Weight matrices are `Heatmap`s. Input for an MLP on
pixels is an `Upload`, a drawn grid (a small input component is a P1 sub-decision, see Q5), or any `TextInput`
that the user's `preprocess` turns into a vector.

No new frontend. The flowing pulse in the prototype is the P3 look; P1 shows the activation state statically
and lets the user step layers with a `Slider`.

### 3. CNN feature maps, then slabs

- **P1: `FeatureMaps(trace, layer)`**: a channel mosaic with a channel slider, plus per-layer stats
  (min, max, mean, dead-channel fraction). `Graph.selected` picks the layer, as in ADR-0055's histograms.
- **P3: `LayerStack`** (the oblique slabs of the references, in the separate package, section 6): width is
  resolution, depth is channels, the front face is the chosen channel's real map, the sweep animation fills
  each slab in turn. The data model keeps true depth, so an orbit camera can be added later without changing it.

### 4. Attention, with an honest extraction story

Modern models use fused `scaled_dot_product_attention`, which never builds the weights, so a hook sees
nothing. Three adapters, in order of how often they work:

| Adapter | Works for | Note |
|---|---|---|
| Hugging Face `output_attentions=True` (eager attention) | ViT, BERT, GPT-2 and most HF models | The documented default |
| `nn.MultiheadAttention` with `need_weights=True, average_attn_weights=False` | Plain PyTorch | Forward hook on the module |
| A user callable `(model, x) -> tensor[layers, heads, T, T]` | Anything else, including fused attention (recompute `softmax(QK^T)` from hooked Q and K) | A documented recipe, not magic |

Caps: tokens at most 128 by default, weights quantised to uint8 per layer and fetched on selection (12 layers x
12 heads x 128 x 128 would otherwise be 2.4 M numbers). `AttentionMap` is one `Heatmap` per head with token
labels; token-to-token arcs (the bertviz look) need a small canvas module and arrive in P2 as a lazy module of
the core wheel only if it measures under 10 KB gzipped, otherwise in the separate package.

### 5. Vision transformers

`PatchView` shows the user's picture cut into patches, the token strip and the encoder block with its residual
arcs, with attention over patches for a chosen query token and head (the prototype's fourth tab). The residuals
need dataflow, which the module tree alone cannot give, so the parked `torch.fx` card (IND-303, now folded into
IND-319) moves up into P4. A model that cannot be traced falls back to the hierarchy plus a user-declared block description.

### 6. Packaging: core stays small, the heavy renderer is a separate distribution

| Piece | Lives in | Why |
|---|---|---|
| `trace`, tiles, PNG encoder, `FeatureMaps`, `MLPView`, attention adapters, `AttentionMap` | Core, `indah.modelviz` (ADR-0055) | Python only, reuses `Graph`, `Heatmap`, `Image`; shares hooks with the probe |
| `LayerStack`, patch and token renderer, sweep transport, token arcs if over budget | A separate distribution `indah-modelviz`, shipped as an ES module through `register_component(module=...)` | Frontend code cannot fit the core wheel; the bridge allows 1 MB per module, same-origin, under `csp="strict"` |

The separate distribution depends on `indah` and on nothing else, never on torch. A module over the 1 MB cap
is a hard stop for three.js-class libraries; the plan does not need one. If an orbit camera is wanted later, a
small hand-rolled projection (depth-sorted textured quads on canvas, about +10 KB) comes before WebGL.

**Budgets** (measured 2026-12-12; ADR-0055 is not built yet, so these are before it):

| Metric | Now | Budget | After ADR-0055 (estimate) | After P1 and P2 here (estimate) |
|---|---|---|---|---|
| Python source | 715,640 | 725,000 | about 735,000 | about 760,000 (raise to about 770,000) |
| Wheel | 656,728 | 672,000 | about 663,000 | about 670,000 (raise by 8 to 10 KB) |
| Shell and lazy modules | unchanged | | unchanged | unchanged |

Each PR sets its limit from its own measurement, as the budget file's convention requires. No new dependency
of the core package, no `indah[torch]` extra, and a test keeps `import indah.modelviz` from importing torch.

### 7. Playback transport is built into the new components

Animation (the sweep through layers, the pipeline of one attention step) runs in the browser from cached data
with a play button, a speed and a scrubber, and posts nothing while it plays. It does not use
`Timeline(link=graph)`, so the open ADR-0053 question is neither decided nor depended on. `prefers-reduced-motion`
turns Play into a jump to the end, and the scrubber stays.

## Security

- **The model never loads from a visitor's file.** Same rule as ADR-0055: `torch.load` and pickle run code. A
  trace file is JSON, validated, with limits (modules, tiles, bytes), and a tile is only ever a PNG that indah
  made.
- **A visitor's input is untrusted data.** An uploaded picture is decoded in the user's `preprocess` with a
  pixel-count cap (a decompression bomb is refused before decoding), an upload size cap (the existing 25 MB
  default or lower), and an allow-list of types. A text prompt has a length cap (default 512 characters, 128
  tokens). Both caps are enforced in Python, not trusted from the browser.
- **A forward pass is work a visitor can trigger.** `trace` runs under a concurrency limit and the existing
  `Rate` limits on `/api/event` apply. A hosted multi-user app must put its own limits and a queue in front of a
  shared model; the docs say so, and v1 does not claim to support a shared GPU.
- **A `Topic` or a cache is shared by every session.** A trace is cached per session unless the app opts in to
  sharing by an explicit key; the tile links go through `serve_file`, so ADR-0054's ownership check applies.
- **Names and tokens are data.** Layer names, token strings and class labels render as text, never as markup,
  and are length-limited. A test feeds hostile strings to every output.
- **The module is trusted code of the app author**, as any bridge module is (ADR-0039); it ships as a finished
  ES module and cannot load anything cross-origin under the strict CSP.

## Tests (failing first, in card order)

1. Trace and tiles against **fake tensors** (duck-typed `.shape`, `.detach`, `.cpu`, `.numpy`): reduction,
   channel and size caps, hooks removed after an exception, `training` mode restored, no stored tensor, a count
   of transfers (one per layer). No torch in `dev`.
2. PNG encoder: round trip against a reference decoder test fixture, and sizes.
3. `MLPView`, `FeatureMaps`, `AttentionMap` as pure functions of a `Trace`: caps, folding, hostile names, stable
   node ids so `update="keep"` holds.
4. A `sys.modules` guard: importing `indah` and `indah.modelviz` leaves torch out; dependency counts unchanged.
5. **Real torch**, in the ADR-0055 torch workflow, marker `torch`: models built from **config with random
   weights, no download** (a small MLP, a torchvision `vgg11`, a tiny HF ViT and a tiny GPT-2). Check shapes,
   tile counts, and that attention rows sum to 1 for each adapter, including the user-callable recipe.
6. Browser e2e under `csp="strict"` for each Studio page and, for the module, a canvas smoke test (non-blank,
   click selects, scrubber moves, reduced motion jumps), and the Pyodide run of every page that replays a
   recorded trace.
7. Security: an oversized or decompression-bomb image, an over-long prompt, a hostile token and a second
   concurrent `trace` call each get a clean refusal or a queue, never a crash.

## Alternatives considered

| Option | Why not |
|---|---|
| One generic auto-drawn graph of the whole model | Cannot reproduce the FCN, VGG, attention and ViT pictures: they are different drawings per family. Views per family, composed in a `Grid`, are what a dashboard builder needs. |
| three.js or raw WebGL first | 400 to 700 KB, a second render model to test, and the references are oblique 2.5D anyway. Kept as a later decision after the slab view exists. |
| Put the renderer in the core wheel | Shell headroom is 3.3 KB and wheel headroom about 9 KB after ADR-0055. |
| Send all activations over SSE | 3 MB for a 50-layer model and again on every reconnect; tiles are fetched per selected layer. |
| Depend on Pillow for PNG | Adds an install dependency for 40 lines of zlib. |
| Recompute activations in the browser (ONNX runtime web) | Runs a different model than the user's, and a 10+ MB runtime. |
| Server-side Grad-CAM first | Needs backward hooks and a saliency pipeline; a stretch goal after the forward-only trace exists. |

## Not in scope (deliberately left out)

Orbit 3D and WebGL, Grad-CAM and saliency maps, embedding projectors, TensorFlow, JAX and ONNX inputs,
training-time activations (ADR-0055 covers statistics), editing the model or its weights from the UI, a shared
hosted GPU, audio and video models, multi-GPU models, and attention for fused kernels without the user callable.

## Phases and releases (proposed; the owner cuts every release)

| Phase | Release | What you can do after it |
|---|---|---|
| P1 | 0.22.0 | Pick a layer and see your picture's feature maps; draw or upload an input and see an MLP's neurons and prediction. No new frontend. |
| P2 | 0.23.0 | Type a prompt and see per-head attention. |
| P3 | 0.24.0 | The animated slab view in the separate package. |
| P4 | after 0.24.0 | The ViT view with residuals; needs `torch.fx`. |

P1 depends on the ADR-0055 cards IND-293 (ModelInfo) and IND-294 (`inspect_model`). The separate distribution
is first published only on the owner's say.

## Consequences

- indah gets a path from "bring an input" to "watch it flow" for four model families, with no wire change.
- Core Python grows about 25 KB over P1 and P2 (its budget rises twice, each from a measurement); the shell and
  the lazy modules do not grow.
- A second distribution appears in the repo, with its own tests and release step.
- Attention for fused kernels is documented as a recipe, not solved.

## Questions for the owner (answered 2026-12-14)

The owner accepted the recommendation on all five. One refinement on question 2: the owner suggested dropping the
Python-source size cap altogether. That is undecided, so budgets are left alone until it is; no card needs the room
before P1 grows the source (721,149 of 725,000 after IND-293).

1. **Where does the separate distribution live?** Recommend a subdirectory of this repo (`packages/modelviz`,
   its own `pyproject.toml`), one CI and one maintainer, published separately. Creating the PyPI project and any
   upload is yours to do or to approve; I will not publish.
2. **Raise the core Python budget by about 25 KB across P1 and P2** (to about 770,000, set from each PR's
   measurement) rather than moving all of it to the separate package? Recommend yes: it is Python only and
   shares the probe's hooks.
3. **Models in the real-torch tests:** built from config with random weights, no downloads? Recommend yes,
   so CI needs no network and no model licence.
4. **MLP view caps:** 64 neurons per layer, 8 edges per neuron, the rest folded? Recommend yes; the owner can
   move the numbers after P1.
5. **A small pixel-grid input component** (draw a digit, the prototype's input) in core in P1, or only `Upload`
   and `TextInput` first? Recommend `Upload` and `TextInput` in P1, and the grid as a P1 stretch card if wanted.

## Amendment 2026-12-15 (IND-319): size and Hugging Face tracing

- **Size.** The fx dataflow (ADR-0055 amendment of the same date) adds Python only, to `indah.modelviz`.
  No shell, wheel-module or dependency change.
- **Hugging Face.** The encoder-block view (IND-322) is driven by the fx dataflow, which plain
  `symbolic_trace` rarely produces for Hugging Face models. The decision: the encoder block takes a
  `ModelInfo` with a flow when there is one, and otherwise a user-declared block description (the fallback
  this ADR already names). indah calls no Hugging Face tracer.

## Amendment 2026-12-15 (IND-320 to IND-323): the ViT views

`indah-modelviz` gained `PatchView` (a picture as patches and a token strip), `PatchAttention`
(the patches shaded by one head's attention from the selected token) and `EncoderBlock` (an encoder
block as a flow chart with residual arcs). All three are browser-side: Play and the pulse run in the
page and send nothing, `prefers-reduced-motion` jumps to the end, and a picture is accepted only as
PNG or JPEG bytes served through the session (the browser takes only a relative `api/file/` link).
`EncoderBlock` follows the fx dataflow when given one and otherwise draws the standard pre-norm block
(the user-declared fallback this ADR planned). Nothing here changes the wire protocol, the shell or
the core install; the release is still the owner's call.
