# Changelog

All notable changes to indah are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/) (indah is 0.x, so a minor release may change
behaviour; each such change is listed under "Changed"). The wire protocol has its own
version, `protocol_version`, and it is still **1**: every change below is additive.

Earlier releases (0.1.0 to 0.2.2) are described on the
[GitHub Releases page](https://github.com/leejianrong/indah/releases).

## [Unreleased]

### Fixed
- **A mounted indah app can drain under uvicorn** (IND-328): the documented drain from the parent's shutdown hook never ran, because uvicorn waits for open streams first and a stream never ends by itself. New `app.state.drain.install_sigterm()`, called from the parent's startup, chains SIGTERM like `launch()` does; the docs now say so.
- **`TextInput(password=True)` is styled like the other text fields** (IND-330): the shell's input rules listed text, number, date and search but not password, so the field showed the browser default.
- **Typed text is no longer lost when `/api/event` is rate limited** (IND-329): the shell now retries an event answered `429`, after `Retry-After` and in order, up to six times. Before, a fast typist under `Limits(rate={"/api/event": ...})` ended with only the first few characters on the server and no message.

### Changed
- **`indah.modelviz` is now a package** (no behaviour change): the 2,249-line module became ten files by concern (`info`, `graph`, `svg`, `training`, `tracing`, `png`, `featuremaps`, `mlp`, `attn`, `attn_views`). Every name that was importable from `indah.modelviz` still is, so `from indah import modelviz` and `modelviz.X` work as before. Code that patched a private name on the module now patches it where it is used (the tests did).

### Docs
- **ADR-0057 (proposed): running replicas without Redis**, from the homelab guestbook report. Plan and cards only (epic IND-E36); nothing is built.
- **The size numbers in `docs/RELEASING.md` are current** (0.24.0): the snapshot was from 2026-10-24.

## [0.24.0] - 2026-12-21

Model visualisation for PyTorch: see a network's architecture, its training, and an input (a picture, a drawn digit, a sentence) moving through it, as feature maps, neurons, attention heads, skip connections and a vision transformer's patches. torch is your dependency, never indah's: nothing here imports it at install time or adds a required package, and nothing loads a model from a file a visitor sent. The animated views (slabs, patches, the encoder block) live in a separate distribution, `indah-modelviz`, which is not part of this release. All of it is additive and off unless you import `indah.modelviz`. This release also takes the numbers 0.20.0 to 0.23.0, which were planned as steps (architecture, training, trace and attention, slabs) but are all in this one.

### Changed
- **Size limits raised for model visualisation** (`docs/size-budget.json`): the wheel limit is 790,000 bytes (684,955 measured) and the sdist limit 2,340,000 (2,039,180 measured), for `indah.modelviz` (about 94 KB of source, 28 KB compressed). The shell, the lazy modules and the dependency count did not move.
- **The Python-source size cap is gone** (`docs/size-budget.json`): it measured lines written, not what an install costs. The wheel, sdist, shell, lazy-module and dependency-count limits still gate, and the source size is still measured and printed.

### Added
- **`indah.modelviz.ModelInfo`** (IND-293, ADR-0055): a torch-free description of a neural network as a tree of modules with parameter counts and shapes. `to_json` and `from_json` round-trip it as plain JSON (never pickle), and `from_json` rejects more than 20,000 modules, depth over 64, names over 200 characters and a text over 2 MB with `ValueError`. Not in `indah.__all__`; the reader for live models comes next.
- **`indah.modelviz.inspect_model(model, example_input=None)`** (IND-294, ADR-0055): reads a model's module tree, parameter counts and parameter shapes into a `ModelInfo`, duck-typed so indah never imports torch. With an `example_input` it runs one `no_grad` forward pass in eval mode and records each module's input and output shapes and call order; hooks are removed and training flags restored afterwards, even on error. Pass a module from your own code, never one loaded from a file a visitor sent.
- **A real-torch CI workflow** (IND-295, ADR-0055): `.github/workflows/torch.yml` installs the CPU torch wheel in its own job and runs `tests/torch` (marker `torch`) against small config-built models. Informational, not a required check; torch is still not in `dev`, `e2e` or any extra.
- **`indah.modelviz.model_graph` and `ModelView`** (IND-296, ADR-0055): the architecture of a `ModelInfo` as a directed, layered `Graph` (radius from parameter count, group from class, dashed outline for a frozen module, dashed call-order edges labelled with shapes) collapsed to a depth, with a detail panel, a parameter table and a text outline. Selecting a collapsed block opens it and the rest of the graph keeps its place. Uses the existing `Graph`; no frontend change.
- **`indah.modelviz.model_svg(info, depth=3, themed=True)`** (IND-297, ADR-0055): a static top-to-bottom block diagram of a model as SVG text, with nested boxes, arrows and the shape that flows between siblings. It passes the `Svg` sanitiser, so the same string works in an `Svg` component (theme colours) or as a `Download` file (`themed=False`, fixed colours). Names are XML-escaped; more than 600 modules or a depth over 8 raises `ValueError`.
- **A Models chapter in the Studio, a guide and an example** (IND-298, ADR-0055): three runnable pages (a CNN and a transformer block in `ModelView`, and a `model_svg` diagram with a depth slider) built from stored `ModelInfo` data, so they need no torch and run in the docs; `website/docs/models.md` (with the bold warning never to `torch.load` a visitor's file) and `examples/model_explorer.py`.
- **`indah.modelviz.TrainingProbe`** (IND-299, ADR-0055): cheap training diagnostics for a PyTorch model. Gradient norms are read from `p.grad` (no backward hooks); every `every`-th training forward pass the leaf modules reduce their outputs on the device (mean, std, absolute max, zero and dead-channel fraction, a fixed-bin histogram) and `probe.step(step, loss=, lr=)` makes one host transfer and publishes a plain dict to `probe.topic` with `publish_threadsafe`, so it works from a worker thread. Nothing keeps a tensor, `remove()` or `with probe:` detaches every hook, and `every`, `bins`, `max_steps`, `keep_hists` and `max_layers` have hard ceilings. torch stays your own dependency.
- **`indah.modelviz.TrainingView`** (IND-300, ADR-0055): draws a `Stream` of `TrainingProbe` records as a loss chart, a learning-rate chart, a gradient-norm line chart for a few layers and layer-by-step heatmaps of gradient norm (log10), dead channels and activation spread. It never touches torch, so a Studio page feeds it an invented seeded run and it runs in the docs. At most 64 layers and `max_steps` records are drawn. A Studio page and a docs section show it.
- **`indah.modelviz.HistogramView`, and `ModelView(selected=)`** (IND-301, ADR-0055): a layer's activation histogram (a bar `Chart`) and a `Timeline` to scrub back through the last `keep_hists` sampled steps (at most 500). Share a `selected` signal with `ModelView` and a click on the architecture picks the layer; with none given it shows a `Select`. The Studio training page now links the architecture, the histogram and the scrub.
- **A training diagnostics example and a cost note** (IND-302, ADR-0055): `examples/train_diagnostics.py` trains a small model on synthetic tensors in a worker thread with a `TrainingProbe`, `TrainingView`, `ModelView` and `HistogramView` on the page (torch is your own dependency; nothing is downloaded). The Models guide gains a table of what the probe costs and a warning that a `Topic` is shared by every session, so a hosted multi-user app needs a probe per user.
- **`indah.modelviz.trace` and `Trace`** (IND-305, ADR-0056, epic IND-E35): run one input through a model and capture every leaf layer's activations. Each layer is reduced on the device (a tile set normalised to 0..255 and capped at 64 channels and 64 pixels, a token grid, or up to 64 raw values) and moved to the host once; hooks are removed and training flags restored even on error, and no tensor is kept. `Trace.to_json` and `from_json` are plain, validated and size-limited, never pickle. `atrace` runs the pass in an executor thread, one at a time (`set_trace_limit`), and raises `TraceBusy` instead of stacking passes. torch stays your own dependency.
- **Tile mosaics and a PNG encoder** (IND-306, ADR-0056): `modelviz.mosaic` lays a traced layer's channels out in a near-square grid and `png_gray` writes it as an 8-bit PNG with only `zlib` and `struct` (no Pillow, nothing new to install). `TileUrls(session.serve_file)` serves one mosaic per layer when it is asked for, so the page carries names, shapes, stats and a link instead of every tile. Sides are capped at 2,048 pixels.
- **`indah.modelviz.FeatureMaps`** (IND-307, ADR-0056): a traced layer's channels as one picture (a served PNG, or embedded with `inline=True`), one channel enlarged with a slider, and a table of the layer's numbers including the share of dead channels. The layer follows a `selected` signal shared with `ModelView`. A Studio page (a drawn 7 through a small CNN, no torch needed) and a docs section show it.
- **`indah.modelviz.MLPView`** (IND-308, ADR-0056): a fully connected network as neurons in columns coloured by activation, each neuron's `k` strongest incoming connections (width and opacity from `|weight x input|`, teal or magenta by sign), at most 64 neurons per layer with a node saying how many more exist, a slider that lights up one layer and a heatmap of its weights. It uses the existing `Graph`. `trace` now keeps a sampled weight matrix (at most 64 by 64) for each `nn.Linear`; older trace files without weights still load. A Studio page shows a small trained network answering 7.
- **Trace examples and input-safety notes** (IND-309, ADR-0056): `examples/trace_cnn.py` (upload a picture, with size, type and pixel-count checks) and `examples/trace_mlp.py` (type a digit, length-capped) follow an input through a CNN and a trained fully connected network, built from config with no download; the Models guide gains a section on keeping a visitor's input safe. `MLPView` now also takes a `Signal` of traces and updates its colours and edges in place.
- **`indah.modelviz.attention`** (IND-310, ADR-0056): captures the attention weights of one input per layer and head, three ways: Hugging Face `output_attentions` (eager attention), `nn.MultiheadAttention` (forced to return per-head weights for one ordinary pass) and your own callable, with `softmax_attention(q, k)` for recomputing fused attention from hooked queries and keys. At most 128 tokens and 64 heads, weights quantised to bytes on the device and moved to the host once per layer. `AttentionTrace` has a validated, size-limited JSON form. `aattention` runs it off the event loop and shares `atrace`'s one-at-a-time slot. The torch workflow also installs `transformers` for the real adapter test.
- **`indah.modelviz.AttentionMap`** (IND-311, ADR-0056): one attention head as a heatmap (columns are query tokens, rows the tokens they look at, labelled when there are at most 64), sliders for layer, head and query token with the token's column outlined, a text summary that notes a causal mask, and a table of the strongest links for readers who cannot use the colours. Built from the existing `Heatmap`. A Studio page shows a small causal model whose heads each have a distinct habit.
- **`indah.modelviz.AttentionArcs`** (IND-312, ADR-0056): token-to-token attention as lines between two columns of tokens (the bertviz head view), with width and opacity from the weight, the four strongest lines per token, click a token to keep only its lines (or the lines into it), and layer and head sliders. Built from `Graph`, so it adds no bytes to the shell and no new script; the question of a dedicated canvas module is closed, and nothing was added to the core size budget.
- **Text-model example and fused-attention recipe** (IND-313, ADR-0056): `examples/trace_text.py` (a tiny random-weight GPT-2 built from config with no download, a length-capped and vocabulary-limited sentence input), a documented and tested recipe for models with fused attention, and `AttentionMap` and `AttentionArcs` now also take a `Signal` of traces and update in place (with a Signal, `AttentionMap` shows no row labels, since a heatmap's labels are fixed when it is built). Closes P2.
- **`indah-modelviz`, a separate distribution** (IND-314, ADR-0056): `packages/modelviz` is its own wheel (depends on `indah` and nothing else, never torch) that ships an ES module through the component bridge, so frontend-heavy views do not enlarge the core wheel. This first version has `register()` and `LayerStack(slabs, selected=, on_select=)`, an accessible list of layers that reports a click to Python; the canvas slabs follow in IND-315. It runs under `csp="strict"` (a browser test) and has its own CI job that builds and installs the wheel. The core sdist leaves `packages/` out. Nothing is published to PyPI.
- **`indah_modelviz.LayerStack` slabs** (IND-315, ADR-0056): each layer is an oblique slab on a canvas (face from the spatial size, depth from the channels, colour from the layer type), with arrows between slabs, a thicker outline for the selected one, click and arrow-key selection that reports the index to Python, and a collapsible list as the text alternative. The geometry is computed as plain 3D boxes and projected only when drawing, so an orbit camera can reuse it. `slabs_from_trace(trace)` builds the slabs from a `Trace`. Runs under `csp="strict"`.
- **`LayerStack` textures and ghosts** (IND-316, ADR-0056): `TraceTextures(trace, channel)` puts a real feature map (the chosen channel, as a PNG indah draws and serves through the session) on the front face of each map slab, `TraceStack(trace)` adds a channel slider, and `reached=` draws the layers a sweep has not reached yet as dashed ghost outlines. The browser accepts only relative `api/file/` links as textures, and at most 32 slabs are textured. `FeatureMaps`' non-inline mode is fixed along the way (see Fixed).
- **`LayerStack` sweep transport** (IND-317, ADR-0056): `sweep=True` (the default in `TraceStack`) adds Play and Pause, a scrubber over the layers and a speed (0.5x to 4x). Playback runs in the browser from data it already has and posts nothing while it plays; with `prefers-reduced-motion` Play jumps to the end and the scrubber still works. It does not use `Timeline(link=graph)`, so the open ADR-0053 question is neither decided nor depended on.
- **P3 docs, Studio page and the animated CNN example** (IND-318, ADR-0056): a Models guide section and a local-only Studio page ("A picture through the layers") for `indah-modelviz`, `examples/trace_cnn_slabs.py` (upload a picture, press Play), `TraceStack` now takes a `Signal` of traces, and `packages/modelviz/CHANGELOG.md`. Closes P3.
- **`inspect_model(graph="fx")` and `ModelView(flow=True)`** (IND-319, ADR-0055 and ADR-0056 amendments): the model's real dataflow from `torch.fx` (opt in, lazy import, validated and size-limited JSON), drawn with the layers, the operations between them and the input and output; a skip connection is a thick coloured edge. A model fx cannot trace keeps the tree and says why in `flow_note`. A Studio page ("Skip connections") shows a small residual network. Also: in flow mode a module's label is its full path.
- **`indah_modelviz.PatchView`** (IND-320, ADR-0056): a picture cut into patches and turned into a strip of tokens as a vision transformer does: the picture with its grid, the class token and one token per patch (coloured by its patch, numbered by position), a caption of what a patch becomes, Play to drop the tokens into the strip (browser-only, nothing sent, a jump to the end with `prefers-reduced-motion`), and click or arrow-key selection written to a `Signal`. The picture is PNG or JPEG bytes served through the session and only a relative `api/file/` link is accepted in the browser; a bad picture shows nothing and does not break the code that set it. A local Studio page ("A picture as tokens").
- **`indah_modelviz.PatchAttention`** (IND-321, ADR-0056): a `PatchView` shaded by one head's attention from the selected token (the class token or any patch), with each patch's share printed in it, layer and head sliders and a sentence naming the strongest links. `PatchView` gains `weights=` (a number from 0 to 1 per token). A local Studio page ("Where a patch looks") shows a tiny invented ViT with four heads that each have a habit.
- **`indah_modelviz.EncoderBlock`** (IND-322, ADR-0056): one transformer encoder block as a flow chart with its residual connections as arcs. It follows the real `torch.fx` dataflow from `inspect_model(graph="fx")` (neighbouring operations of one kind fold into one box, every skipping edge is an arc) and falls back to the standard pre-norm block when there is no flow. Play sends a pulse down the column and a second along each arc, in the browser only (nothing sent, a jump to the end with `prefers-reduced-motion`). `class_scores(logits, labels)` gives the head's top classes for the bars; click or arrow keys select a box. `encoder_block_spec` is the pure part. A local Studio page ("An encoder block").
- **ViT example and P4 docs** (IND-323, ADR-0056): `examples/trace_vit.py`, a tiny Hugging Face ViT built from a config with random weights (no download): upload a picture, watch it become tokens, click a patch to see where it looks, with the encoder block below. The picture is checked for size, type and pixel count before it is decoded. A real-torch test (`tests/torch`) checks a ViT's attention has one row per patch plus the class token. The models guide covers `PatchView`, `PatchAttention` and `EncoderBlock`.

### Fixed

- **The CI size gate could not fail**: `size_report.py` was piped to `tee` without `pipefail`, so an over-budget wheel still passed. It now fails the job.
- **`FeatureMaps` served no image outside `inline=True`**: a session bound only four component classes to itself, so the mosaic never got its per-session file URL and showed nothing (the Studio page used `inline=True` and did not notice). Every component with a `bind` method is now bound, and `CustomComponent.session` exposes the session to a module component's props. Related: a file served while the factory wires the tree (a `Download` of bytes, a mosaic) was minted as `api/file/default/...`, which a per-session app could not resolve (a 404); the store now tells `Session` its id before the factory runs.

### Docs
- **ADR-0053 accepted**: the owner accepted the recommendations on its three open questions (keep the 4 steps a second cap, keep `layout="auto"` as the default, accept `Timeline(link=graph)`).
- **ADR-0056 questions answered** (IND-E35): the owner accepted all five recommendations (separate package under `packages/modelviz`, config-built random-weight models in real-torch tests, MLP caps of 64 neurons and 8 edges, `Upload` and `TextInput` first). The Python-source size cap is still under review.
- **ADR-0055 (Accepted): model visualisation for PyTorch** (IND-282, epic IND-E34): a plan for an architecture view and training diagnostics built from the existing `Graph`, `Svg`, `Chart`, `Heatmap` and `Timeline`. torch stays the user's own dependency; nothing is built yet.
- **ADR-0056 (Accepted): model explorer** (IND-E35): a plan for watching an input (a picture, a drawn digit, a text prompt) flow through fully connected networks, CNNs, vision transformers and text models, with feature maps, attention and animation. Python-only pieces first, the heavy renderer in a separate package; nothing is built yet.

### Known limitations
- The views are checked against fakes in the fast tests and against real torch (and a tiny Hugging Face model) in an informational CI workflow, not in `make check`.
- `inspect_model(graph="fx")` needs a model `torch.fx` can trace; one with data-dependent control flow falls back to the module hierarchy with a note.
- Attention capture needs a model built with eager attention (`attn_implementation="eager"`); fused attention never builds the weights (the guide has a recipe).
- The picture views (`PatchView`, `PatchAttention`) and `LayerStack` are in `indah-modelviz`, installed separately, and are not in the docs site's browser runtime, so their Studio pages are local only.

### Upgrading
Nothing to do: no existing component or setting changes. The one behaviour change is internal and a fix: a component with a `bind` method (such as `FeatureMaps`) is now bound to its session, and a file served while the session is being built gets the right session id.

## [0.19.0] - 2026-12-08

File downloads now work with peer forwarding, so a Kubernetes deployment without cookie affinity no longer loses them. Off unless peer forwarding is on, no new setting, and additive on the wire, so `protocol_version` stays 1.

### Known limitations
- A forwarded download is buffered and capped at 32 MB (`413` above it); use cookie affinity for larger files.
- Peer forwarding, shared limits and forwarded downloads were run on one k3s node with a synthetic client, not on the owner's cluster, behind a real ingress or through a Cloudflare Tunnel (ADR-0043 question 1 is still open).
- An upload carrying a stale route hint still ends in a `409` that the shell recovers from.

### Upgrading
- Only if you wrote your own `Forwarder` for `PeerConfig(forwarder=...)`: `forward()` now returns `(status, body, headers)` instead of `(status, body)` and accepts the keywords `max_reply` and `timeout`; raise `indah.forward.ReplyTooLarge` for a reply over `max_reply`. The built-in `HttpForwarder` already does.

### Fixed
- **A download's filename can no longer break its header** (IND-292): the name went into `Content-Disposition`
  as given, so a quote or a line break changed the header, and a name with a character outside latin-1
  failed the response. Control characters are dropped, a quote or backslash becomes `_`, and a name with
  non-ASCII letters gets a plain fallback plus a `filename*` so the browser still saves the real name.
  An ordinary name is unchanged.

### Added
- **File downloads are forwarded between replicas** (ADR-0054): with peer forwarding on, a download link
  that reaches a pod that does not hold the session is fetched from the pod that does, which checks the
  caller again, and relayed with its filename and type. A file over 32 MB answers `413`, an unreachable
  owner `409 owner_unreachable`, a lost session `404`. The wait is up to 30 seconds (an event keeps 2).
  No new setting; `protocol_version` stays 1. **Changed for custom forwarders:** `Forwarder.forward` now
  returns `(status, body, headers)` and accepts `max_reply` and `timeout`; `HttpForwarder` does both.
  Run on a three-replica k3s: 30 of 30 downloads served through any pod (the control, with no hint, lost 18),
  and an owner killed mid-session gave `409` in 2 seconds. That run found that connecting shared the 30 second
  budget (the first request after the kill took 14 s); connecting is now limited to 2 seconds.

## [0.18.1] - 2026-12-07

A patch for peer forwarding, plus docs and doctor improvements. Nothing new is required; `protocol_version` stays 1.

### Known limitations
- File downloads are still not forwarded: a download link that reaches the wrong pod answers 404.
- Peer forwarding and shared limits were run on one k3s node, not on the owner's cluster (ADR-0043 question 1 is still open).
- An upload carrying a stale route hint still ends in a `409` that the shell recovers from.

### Fixed
- **Peer forwarding: a stale hint on the pod that now owns the tab** (IND-291): after a rollout the tab
  reconnects to a new pod, and an event still carrying the old pod's hint that landed on that new pod was
  sent to the old address and answered `409 owner_unreachable`, losing the click. A pod that already holds
  the tab's session with its stream open now runs the event itself, as it would with no hint (a signed
  session id on a secure app must verify for the caller). Uploads are unchanged: their session id is inside
  the form, so a stale hint there still ends in a `409` the shell recovers from. New tests cover a whole
  rollout (owner replaced, loud failure, reconnect, new hint) and an address reused by another pod.

### Changed
- **The doctor page shows more about shared limits** (IND-290): the live round trip to Redis in milliseconds,
  and a count of fallbacks (calls that the per-process limit decided because Redis failed or was paused).
  After any fallback, or when Redis does not answer a ping, it warns that each replica is counting on its
  own, with the last error's class name (never its message or the URL). `SharedLimits` gains `ping()`,
  `fallbacks` and `last_error`. No new setting.
- **Eleven more live examples in the docs** (IND-289): `start/form`, `start/reactive`, the category and time
  chart axes, choice cards, the timeline, the live slider range, image annotation and the three graph pages
  (styles, keep, frames) now have a "Run it" embed next to the text that explains them. `uv run python
  scripts/export_studio_pages.py --unembedded` is empty. Docs only; no code change.
- `docs/ROADMAP.md`: status after 0.18.0 (IND-288). The docs site and its live examples were checked after
  0.17.0 and 0.18.0.
- **Peer forwarding and shared limits were run on a real cluster** (IND-283): three replicas on k3s with
  Redis 7, no cookie affinity. Peer forwarding delivered 30 of 30 events where the control lost 18; the
  shared bucket held one budget across pods; Redis down and the owner killed failed as documented. Results
  and their limits (one node, no ingress, not the owner's cluster) are in ADR-0043 and `hosting-scale`. A new
  real-Redis test file covers the shared bucket and stream cap (run with `INDAH_TEST_REDIS_URL`; the CI
  `redis` job runs it). No code change.

## [0.18.0] - 2026-11-28

Hosting at scale. Two opt-in pieces for running several replicas: rate limits and stream caps shared through Redis, and peer forwarding so Kubernetes works without cookie affinity. Both are off by default, add no required dependency, and are additive, so `protocol_version` stays 1.

### Known limitations
- Peer forwarding has been tested with in-process apps and real loopback servers, not on a live cluster.
- File downloads are not forwarded: a download link that reaches the wrong pod answers 404.
- Shared limits have been tested against fakeredis (with Lua), not a live Redis.
- ADR-0043 question 1 (what fronts the owner's cluster) is still open; where the ingress supports cookie affinity, that remains the simpler choice.
- ADR-0053 (Timeline, graph styles, frames) is still Proposed.

### Added
- **Peer forwarding for Kubernetes without cookie affinity** (IND-209, ADR-0043 Tier C): with
  `INDAH_PEERS` and `INDAH_CLUSTER_SECRET` (or `create_app(peers=PeerConfig(...), cluster_secret=)`) `init`
  carries a signed route hint (`transport: "peers"`), the shell sends it back as `X-Indah-Route`, and a pod
  that receives an event or upload for another pod passes it on with one signed `POST /_indah/forward`. The
  owner runs it as the principal the receiving pod authenticated and publishes to its own stream, so no
  session state moves. The hint holds only a private address and this app's port; a forward is signed over
  a timestamp, a nonce, the body and the caller, accepted within 30 seconds and once. Rate limits count at
  the receiver. A failure is `409 owner_unreachable` (2 s, no retry) and the tab reconnects. The audit record
  gains `forwarded_by`; the doctor page shows peers and forward counts. Off by default, no new dependency.
  Not forwarded: file downloads. `protocol_version` stays 1. Docs: `hosting-scale`. The size budgets rose for it (Python source to 725,000, wheel to 672,000, sdist to 1,985,000): the forwarder is 14.5 KB of source, and shared limits had used the last of the room.
- **Shared rate limits across replicas** (IND-213, ADR-0043): `create_app(limits_shared="redis")` or
  `INDAH_LIMITS_SHARED=redis` (with `INDAH_REDIS_URL`, `indah[redis]`) keeps the `Limits` token buckets and
  the per-address stream cap in Redis, so N replicas give a visitor one budget, not N. Opt-in: it costs one
  Redis round trip per limited request. A Redis failure falls back to the per-process limit for that request
  (250 ms timeout, a 5 second pause before asking again, one warning a minute), so Redis being down never
  refuses a visitor. The bucket is one Lua script on Redis's own clock (Redis 5 or later); a crashed
  replica's stream slots expire after 60 seconds. The doctor page shows the state. Docs: `hosting-scale`.
  The dev extra gains `lupa` (fakeredis needs it to run the script in tests).

## [0.17.0] - 2026-11-25

Image work and demos. `ImageOverlay` gains a draw mode (drag a box or click a point) and a reactive `size`, and four new gallery demos use them: click-to-segment, a language-model comparison, a RAG chat with citations and a multi-page support desk. Everything is additive, so `protocol_version` stays 1.

### Known limitations
- The segmentation demo uses a colour-based region grower, not a neural model.
- The language-model comparison uses illustrative figures for made-up models.
- The RAG demo has no language model: answers are sentences copied from the best-matching passages.
- ADR-0053 (Timeline, graph styles, frames) is still Proposed; its open questions do not block this release.

### Added
- **Support desk** gallery demo (IND-66, `examples/support_desk.py`): a small internal tool with an inbox,
  a ticket page, reports and settings, each at its own address (`Router`, `Link`, `ctx.params`,
  `ctx.navigate`, `spa=True`). One ticket list is read by every page, so an edit shows up everywhere at
  once. The tickets are made up and live in the visitor's session only.
- **Ask the documents** gallery demo (IND-57, `examples/rag_chat.py`): chat with bundled notes or uploaded
  `.txt` / `.md` files. BM25 retrieval picks the best passages and an answer is the best-matching sentences
  copied out of them, each followed by a `[n]` citation, with the cited passages in a Sources panel. No
  language model, so it can only say what the documents say. Uploads are limited by type, size and count.
- **Compare language models** gallery demo (IND-81, `examples/llm_compare.py`): tick models and pick a metric
  and the page redraws a horizontal bar chart, grouped benchmark bars, a price-against-score scatter, a box
  series for run-to-run spread, three `Stat` cards and a `Table`. The figures are illustrative, for made-up
  models, and nothing is fetched.
- **Click to segment** gallery demo (IND-56, `examples/segment.py`): click a spot or drag a box on a sample
  or uploaded picture and a colour-based region grower returns the region as an `ImageOverlay` mask. No
  model, so nothing to download; the picture is shrunk to 320 px first. It uses the new draw mode.
- `ImageOverlay(size=)` may now be a Signal or callable, for a picture whose pixel size changes (an upload).
- `ImageOverlay(draw="box"|"point", on_draw=)` (IND-71, ADR-0020 step 2): the user drags a box or clicks
  a point on the picture and `on_draw` gets `{"kind", "box"|"point"}` in raster pixels, clamped into the
  picture with corners ordered (a drag under 2 px is dropped). `draw` is reactive (`None` is off). indah
  keeps no list: the app shows what was drawn back through `shapes`, which now also takes a `point` dot.
  Needs `size=`. Additive, `protocol_version` stays 1. Studio page `media/annotate`.

## [0.16.0] - 2026-11-24

Time and graphs. A `Timeline` steps through irregular moments and can drive a `Graph`'s frames, a `Graph` gains element styles, a stable layout, keep-on-update, arrows and a layered layout for a DAG, and `Chart` gains hover and click signals, stacked and horizontal bars and a box series. `Sparkline`, `TickStrip`, `Svg`, `Spans` and `ChoiceCards` are new components. Everything is opt-in and additive, so `protocol_version` stays 1 (ADR-0053 is still Proposed; its open questions do not block this release).

### Added
- `Graph(directed=True, layout="layered")` and node `shape` / `dash` (IND-264): an arrowhead at each edge's
  target; a top-to-bottom layout for a DAG (longest-path layers, a cycle broken at its first node,
  crossings reduced by a few barycentre sweeps, no simulation); a node `shape` (`"circle"`, `"square"`,
  `"diamond"`) and a dashed outline with a faint fill, so a state does not rest on colour. All opt-in. The
  lazy graph module grows by about 2.3 KB raw. Studio page `media/graph-dag`. With update=keep, frames and this, the lazy graph module is 23.1 KB raw / 9.6 KB
  gzip, so its limits rose to 25,000 and 10,300 (and Python source to 690,000).
- `Spans(spans, layout=, unit=, selected=, view=)` (IND-268): nested labelled intervals as a flame chart, an
  icicle chart or a timeline. Python decides each span's row (from containment or an explicit `depth`; for a
  timeline from its `lane` or a first-fit packing) and checks every span (finite numbers, end not before
  start, unique ids, theme-safe colours, at most 5,000). A click selects a span through a two-way signal,
  `view=` zooms, and every span is a button named by its label, length and place. It is drawn in the shell
  with plain elements, not in a lazily loaded module (that would have cost a sixth build target for no gain
  at this size). Studio page `media/spans`. The Python source budget rose to 690,000 (Svg, Spans and the
  sparkline helpers).
- `Svg(markup, label=)` (IND-275): an inline SVG drawing for generated flame charts and diagrams. Python
  parses it with an allowlist (drawing elements and geometry and presentation attributes only; no script,
  event handler, style, class, link, image, `use`, DOCTYPE or outside reference; at most 200 KB, 5,000
  elements and 32 levels) and sends a tree that the shell builds with `createElementNS`, so nothing is
  parsed in the browser and it holds under the strict CSP. Colours may be `var(--token)`; ids are
  prefixed per drawing. A label (or `decorative=True`) is required. Studio page `media/svg`. The wheel budget
  rose to 645,000 and the shell's to 510,000 (see the chart bars and sparklines).
- `Sparkline`, `TickStrip`, and `Stat(delta_good=, tone=, spark=)` (IND-263): a tiny trend line with no axes
  and a row of pass/fail ticks (a failed tick is taller, so it does not rest on colour; the screen reader
  hears the counts). Both bind from a table cell as render-spec components (`"sparkline"` with `values`
  and `tone`, `"ticks"` with `states`), with `spark_values()` and `tick_states()` for the row field. `Stat`
  colours the delta by `delta_good` instead of its sign, colours the value by `tone`, and draws a `spark`.
  Studio page `data/sparklines`. The shell grew by about 3 KB with the chart bars (IND-265), hover and
  click (IND-266) and these, so the size budgets rose to 510,000 raw for the shell and 645,000 for the wheel (the sdist's to 1,920,000).
- `Chart` stacked and horizontal bars and a box series (IND-265): `stack=True` stacks `kind="bars"` series
  (the legend still shows each series' own value); `orientation="horizontal"` draws bars sideways, first
  category on top (category axis and bars only, no overlays); `kind="box"` draws a box and whiskers from
  five columns, and `indah.box_rows(samples)` summarises raw samples into those rows. Time and category
  axes were already in (IND-269, IND-273). Studio page `media/chart-bars`. The shell grew past two budgets (hover and click, bars), so they rose to
  510,000 raw for the shell and 645,000 for the wheel.
- `Graph(frames=, frame=)` and `Timeline(link=graph)` (IND-280, ADR-0053 part 3): a base graph plus a few
  style patches per frame (`nodes`, `edges`, `hide`), applied in the browser. A linked `Timeline` steps the
  frames locally, so playing sends no events; the index is reported once on a pause, at the end or on a
  manual step. At most 400 frames and 60,000 patch entries; unknown ids and bad styles raise `ValueError`.
  Studio page `media/graph-frames`.
- `Chart(hovered=, clicked=)` (IND-266): two `Signal`s that report the point or bar under the pointer as
  `{"series", "index", "x", "y"}`. Hover is a trailing 250 ms debounce and goes back to `None` when the
  pointer leaves; a click posts at once and is not cleared by leaving. Python reads the value from its own
  data, so only a row and a series index go on the wire and an index the data does not have is refused.
  Nothing is posted unless a signal is bound. Studio page `media/chart-events` (a click selects a table row).
- `Graph(update="keep", transition_ms=)` (IND-278 second half, ADR-0053): a replaced graph keeps the
  position of every id it already had and the viewer's pan and zoom; new ids are placed near their placed
  neighbours. `transition_ms` (0 to 2,000, off under `prefers-reduced-motion`) fades new nodes in and eases
  opacity and edge width changes. Position easing is not included: kept ids do not move and new ones appear
  already placed. Studio page `media/graph-keep`.
- `Graph` element styles and `layout="stable"` (IND-278, ADR-0053 part 2): a node takes `ring`
  (`True` or a colour), `opacity` and `label_style` (`"strike"` or `"bold"`); an edge takes `dash`
  (`True` or `[dash, gap]`), `opacity` and `width`. All are drawn the same inside and outside the focus
  window (a styled edge is drawn wherever it is, a styled node far away is a dot that keeps its opacity and
  ring). `layout="stable"` seeds the layout from node ids and edges only, never `group`, a style or the
  order of the nodes, so stepping a year changes styles without moving a node. It is opt-in: `"auto"` still
  clusters by group. The lazy graph module grows by about 1.8 KB raw (limits raised to 21,000 raw and 8,800
  gzip for the parts that follow). Studio page `media/graph-styles`.
- `Timeline(value, points, labels=, density=, unit=, playing=, speed=)` (IND-277, ADR-0053): step through
  the moments that exist, however irregular (years now, days later). Buttons for the previous and next
  point or event (a point with density above zero), play and pause at 0.5, 1, 2 or 4 steps a second (4 is
  the cap, so a hosted app on `Rate(per_second=5)` keeps working controls), a native range track (arrow
  keys, Home, End) with density bars behind it, space to play, and "year 2003, step 4 of 11" for a screen
  reader. The wire carries the point's index and Python refuses one out of range. New public name
  `indah.Timeline`, node type `timeline`; additive. Studio page `media/timeline`.
- `ChoiceCards(columns=, options=[{"badge": ...}])` and a check on the chosen card (IND-279 follow-up):
  `columns` fixes 1 to 6 columns (one on a phone), `badge` is a short tag beside a title, and the chosen
  card carries a check mark as well as its border, so colour is not the only cue.
- `Text(size="display" | "title" | "label")` (IND-281 follow-up) is accepted as the older spelling of
  `variant=`, and `display` now uses the theme's display font.
- `ChoiceCards(value, options=[(value, title, body), ...], label=)` (IND-279): a radio group where each
  option is a card with a title and a sentence of explanation, for a preset, a difficulty or a persona.
  A native radio group underneath (arrow keys, screen readers), in a responsive grid that stacks on a
  phone; options may be live, `disabled=` works, and the server refuses a value that is not offered.
  New public name `indah.ChoiceCards`, node type `choicecards`; additive, `protocol_version` stays 1.
  Studio page `media/choice-cards`.
- `Chart` category axis and live annotations (IND-273, IND-272): `x_scale="category"` writes a text
  label under each bar or point (the first column of `data` is the label, in order of first
  appearance; rules, bands and markers place by position, 0 for the first). It needs `data=`, not
  `push`. `rules`, `bands` and `markers` take a callable or `Signal` returning the list, so a
  threshold follows a slider or a model's output; a live list is checked on every read. All
  optional and additive. Studio page `media/chart-category`.
- `Text(variant="display")` (IND-281, ADR-0040 amendment): the biggest type on the screen, 2.6rem
  semi-bold with tabular numbers on one line, for the one figure a page is about (a year being stepped
  through). `title` and `label` already existed. Shell CSS only; `protocol_version` stays 1.
- `Chart` time axis, whole-number ticks and a labelled playhead (IND-269, IND-270, IND-274):
  `x_scale="time"` reads x as Unix seconds and draws date ticks in UTC; a `datetime` in the data is
  converted (a naive one is UTC), also through `push` and `extend`. Ranges, rules, bands, markers and
  the playhead stay in seconds. `x_integer=True` hides every fractional x tick, label and grid line, for
  counts such as a bit width (linear x only). `playhead_label` (a string, signal or callable, 40 characters)
  is written beside the playhead line, on the side that has room. All optional and additive; the
  shell grows by under 1 KB raw. Studio page `media/chart-axes`.
- `Slider(min=, max=, step=)` take a `Signal`, `Computed` or callable (IND-276), so a track can follow
  data that arrives later instead of padding it. A number stays on the wire as before; a live bound
  becomes a reactive prop. The value signal is not clamped when the range moves, a live log range
  that is not `0 < min < max` keeps the last good one, and marks outside the range are not drawn.
  Studio page `media/slider-range`.
- `Badge(tone=)` takes a `Signal`, `Computed` or callable (IND-271), so a pass/fail chip changes colour
  with state. A plain string is checked at once and stays on the wire as before; a live value that is
  not a tone shows as `neutral`. Shown on the Studio badges page.

### Changed
- `Slider` with a live range now clamps its value (IND-276, from the request): when `min` or `max`
  moves past the value, the signal is set to the nearest end. 0.15.x left it alone, so the thumb
  showed one value and the signal held another.
- The size budget's `python_source_bytes` is raised from 630,000 to 660,000 for `Timeline` and the two
  Graph parts that follow it (ADR-0053). The wheel has 7 KB left of its 630,000.
- A `Chart` no longer rebuilds its plot on every patch. The shell compared nothing before, so a moved
  playhead, threshold or highlight tore the plot down and drew it again (losing a zoom); it now
  rebuilds only when the series, labels, ranges, scales, height or legend change, and repaints
  the overlay otherwise.

### Upgrading
- A `Slider` whose `min` or `max` is live now clamps its value signal when the range moves past it (IND-276).
  0.15.x left the signal alone. A fixed range behaves as before.
- Nothing else changes for existing apps: every new option defaults to the old behaviour, including
  `layout="auto"` for `Graph`.

### Known limitations
- `Graph(update="keep")` does not ease positions: kept ids do not move and new ones appear already placed.
- `Chart(orientation="horizontal")` supports a category axis and bars only, with no overlays.
- `Spans` is drawn in the shell with plain elements, so it is fine to about 5,000 spans and not beyond.
- `Timeline` play is capped at 4 steps a second; `layout="stable"` is opt-in, not the default. Both are
  open questions in ADR-0053.

## [0.15.0] - 2026-11-16

`ImageOverlay` gains shapes in raster pixels, picking and a cropped view, and `Steps` can be a stepper (ADR-0052). Both are additive, so `protocol_version` stays 1.

### Added
- `ImageOverlay(size=(w, h), shapes=[...], selected=..., view=[x, y, w, h], on_pick=fn)`: rectangles and
  polygons in the picture's own pixels (stroke, dash, fill, hover label), clickable and keyboard
  reachable when marked `pick`, with the picked one drawn thicker, and a cropped view for close-ups.
- `Steps(on_select=fn)`: a stepper with arrow-key movement; an `off` step is disabled.
- Studio: the `overlay` page shows both.

### Changed
- The size budget's `python_source_bytes` is raised from 612,000 to 630,000 for the above (ADR-0052).

## [0.14.0] - 2026-11-15

`DirectUpload` (a browser PUT to a presigned URL with progress), plus the Slider, Chart, Table and input work merged since 0.13.0. Every change is additive, so `protocol_version` stays 1.

### Added
- `DirectUpload` (ADR-0051): a file input that sends the file from the browser straight to a URL
  your app returns (a presigned PUT), with a progress bar, so the indah server never holds the bytes
  and there is no size cap in indah. `get_target(info)` returns `{"url", "headers"?}`; `on_done`
  receives the outcome. Under `csp="strict"` list the store with the new
  `create_app(csp_connect_hosts=[...])`. Studio page `media/direct-upload`.
- `Slider` readout, marks, log scale and commit on release (IND-267, ADR-0050): `show_value=True`
  shows the value (and follows the thumb while it is dragged); `marks=[{"value", "label"?}]` draws up
  to 12 ticks; `scale="log"` spaces the track by powers (needs `min` above zero, the value is rounded
  to a multiple of `step`); `commit="release"` sends the value when the thumb is released instead of
  on every move, so a costly recompute runs once per drag and the shared `/api/event` bucket is not
  spent per pixel. All off by default, so an existing slider is unchanged and the wire form only
  gains optional props. Studio page `media/slider-release`.
- `Chart` steps, log scales and annotations (IND-262, ADR-0049): `kind="step"` series draw a
  staircase (`align` `"after"` by default, or `"before"`); `x_scale` and `y_scale` take `"log"`
  (decade grid and compact labels; Python refuses a non-positive range, rule, band or marker, and a
  non-positive data point is a gap); `rules` take `x` for a vertical line; new `bands` (`x0`/`x1` or
  `y0`/`y1`) and `markers` (`x`, `y`, `label`) draw in the overlay hook, 12 of each at most. New
  `indah.chart_rows({"name": [(x, y), ...]})` lines up series with different x values (sorted union
  of x, `None` for gaps, NaN and infinity become `None`). All optional and additive; the shell grows
  by about 1.9 KB raw. Studio page `media/chart-steps`.
- `disabled=` on every value-bearing input (IND-243): `Slider`, `TextInput`, `TextArea`, `Checkbox`,
  `Switch`, `Number`, `Date`, `Select`, `Radio`, `MultiSelect`, `Chips` and `Segmented` take a bool,
  `Signal` or callable, as `Button` does. A disabled control keeps showing its value, greys out and
  ignores keyboard and pointer even while focused (the shell no longer holds back a server value
  for it), sends no events, and the server drops any event for it. Flipping the signal locks and
  unlocks it live. Implemented once on `Component`; the wire prop is an optional `disabled` bool.
- `Table(narrow="cards")` (IND-258): below 560 px the header is hidden and each row is a bordered
  card, with the first column as the heading, every other cell labelled with its column title
  (a `data-label` the shell sets, no script, so it works under `csp="strict"`), the actions
  wrapping, and the selected and keyboard-active rings kept. Rich and remote forms, not
  `virtual`. Off by default, so existing tables are unchanged.
- Phone fit (IND-259): under 560 px, or on a coarse pointer, every control (buttons, text boxes,
  selects, checkbox and radio rows, segmented options, the theme switch) is at least 44 by 44 px.
  `Diff(mode="auto")` opens unified below 560 px and split above it (the viewer can still switch),
  and diff cells wrap with `overflow-wrap: anywhere` instead of breaking mid-word. CSS only, no
  new public name.

- `error=` on `CodeEditor` and `TextArea` (IND-260), drawn and announced like `TextInput`'s (red line under the
  field, `aria-invalid`, `aria-describedby`, `role=alert`; `None` or an empty string shows nothing), and
  `Text(tone="err")`: a plain sentence in the error colour that disappears while its text is empty, for a
  refusal that belongs to no field. `tone` is an optional `text` prop, `error` an optional prop on `textarea`
  and `codeeditor`; the protocol stays at version 1. No new public name.

- `Theme(css=)` (IND-257): the app's own stylesheet, a `Path` (read once) or a `str`. It is emitted
  after the token overrides in the same nonced `<style>`, so a `@media` rule (a phone layout, say)
  works under `csp="strict"` with no custom component and no `unsafe-inline`. A `</style` tag is
  refused and the sheet is capped at 256 KiB. No new public name.

- `Show(when, children)` (IND-253): a container that mounts its children only while `when` (a signal,
  computed, callable or bool) is true. While false the subtree is not in the DOM at all, so it takes no
  space and is not in the accessibility tree. It adds no wrapper element. The children stay in the
  snapshot while hidden (layout, not authorization). New public name `indah.Show`, node type `show`.
- `Graph(hovered=Signal)` (IND-249): a one-way signal that follows the node under the pointer
  (`None` over none). The viewer posts a `hover` event only when the hovered id changes and has rested
  for about 250 ms, sends nothing when no signal is bound, and drops a 429 without a message. Each
  post spends one token of the `/api/event` rate bucket shared with clicks, so a hosted app on
  `Rate(per_second=5, burst=30)` keeps working controls. Additive, `protocol_version` is still 1: a
  new `hoverable` prop and `hover` event on `graph`. The lazy graph module grows by about 0.3 KB raw.

### Fixed

- The shell sends events one at a time, in order. A click right after typing in a `TextArea` or
  `CodeEditor` could be handled before the typed text arrived, so the handler read stale state.

## [0.13.0] - 2026-11-05

Theme fonts you ship with the app (`Font`, font slots), a newest-first streamed `Table`, a quiet connection status, and a `danger` button (IND-251 to IND-256). Every change is additive, so `protocol_version` is still 1 and nothing needs migrating.

### Added
- `Theme(fonts=[Font(family, src, weight=, style=)])` (IND-256): ship typefaces with the app. `src` is
  woff2 bytes or a path, read once at app creation (a URL is refused); indah serves each file from the
  app's own origin at `api/fonts/<hash>.woff2` with a one-year immutable cache and writes the
  `@font-face` (`font-display: swap`). The page never asks another host for a font, and the CSP is
  unchanged. Limits: woff2 only, 2 MiB a file, 8 fonts. New public name `indah.Font`.
- `Theme(font_display=, font_body=, font_mono=)` (IND-255): a font stack for each of the three
  slots (`--font-display`, `--font-body`, `--font-mono`). `font=` still sets display and body together
  and a slot wins over it for its own token; with none of them set nothing changes. Values are checked
  like any other theme value.
- `Table(newest_first=True)` (IND-254): a streamed table shows its newest row at the top, as a log
  reads; with `follow` it keeps the top in view and pauses when the viewer scrolls down. Off by default.
- `create_app(quiet_status=True)` (IND-251): the connection status is silent while connected, and
  when the connection is lost the dot and its words (`reconnecting...`) appear in the header beside
  the theme toggle. Off by default; the footer's `live` line is unchanged for every other app.
- `Button(variant="danger")` (IND-252): outlined in the error colour, for an action that deletes or
  rejects, so it reads as set apart from the primary one. No wire change beyond the new value.

### Known limitations

- `Font` accepts woff2 only, at most 2 MiB a file and 8 fonts; a URL source is refused.
- `quiet_status` and `Table(newest_first=)` are off by default.

## [0.12.0] - 2026-11-04

An interactive `Graph` component for node-link data (ADR-0048, IND-244 to IND-250): pan, zoom, a force layout in the browser, a focus window so a graph of thousands of nodes stays readable and fast, selection, a highlighted path, and keyboard control. It is a lazy module, so apps without a graph download nothing extra. There is also a new gallery demo, a quantized object detector on a traffic clip. The wire changes are additive, so `protocol_version` is still 1.

### Added
- `Graph`, an interactive node-link graph (ADR-0048, IND-245): drag to pan, wheel or pinch to zoom,
  a force layout computed in the browser (clustered by `group`, deterministic, time-sliced), a legend,
  and columnar wire data with edges as integer indexes. Every mistake (a duplicate id, an edge to a
  node that is not there, more than `max_nodes`) raises `ValueError` in Python. The renderer is a lazy
  module (`api/graph.js`, 9.9 KB, 4.5 KB gzip), so apps without a graph do not download it. A
  5,000-node, 12,000-edge graph settles in about a second in the e2e suite. Size limits: new
  `graph_*` budgets, and `python_source_bytes` raised to 600000 for the component.
- `Graph` focus window (IND-246): only the `focus_size` nodes nearest the viewport centre (default
  300, at most 5,000) are drawn in full, with labels and the edges between them; every other node is a
  batched dot, found through a uniform-grid index. Panning moves the focus. A click on a node or dot
  selects it, centres on it, draws all its edges and promotes its nearest neighbours into the window
  (at most 100). `highlight={"nodes": [...], "edges": [...]}` is always drawn in full, however far
  outside the window, and dims the rest; unknown ids raise `ValueError`. At the 20,000-node ceiling a
  frame draws in about 2 ms. The lazy module is now 14.7 KB (6.3 KB gzip); the `graph_*` limits are
  re-set from that measurement.
- `Graph` selection and focus (IND-247): bind `selected` to a `Signal[str | None]` and a click sets it
  to the node's id (empty canvas sets `None`); set it from Python and the viewer selects and centres
  that node. `focus` centres a node without selecting it. The server refuses a `select` event whose id
  is not a node, or that has no `id`. A graph with no signal bound sends no events.
- `Graph` keyboard, docs and Studio page (IND-248): Tab focuses the canvas, arrow keys pan, `+` and `-`
  zoom, Escape clears the selection (and tells Python). A "How to draw a graph" guide, a Studio page
  (`media/graph`, runnable in the docs), and the graph module is now copied into the docs build.
- `Graph` lays out a hard graph more readably (IND-250): group centres sit closer together and nodes
  with no or one edge are pulled harder toward their group, so they no longer drift far out and shrink
  the picture. Measured over eight seeds on cross-linked graphs, the middle of the graph fills 2.6 times
  more of the fitted view on a realistic 1,000-entity world (9.6 to 24.8 percent) and 5 times more on a
  harder synthetic one, and group centres stay further apart than a group is wide. The spacing is the
  tightest that keeps that true. Layout and spatial-index tests now run under Node in the unit suite.
- A gallery demo, `examples/yolox_traffic.py`: a quantized YOLOX-Tiny on a bundled traffic clip, as a replay of recorded detections by default and a live run (one visitor at a time, up to 30 s) on request.

### Fixed
- `Graph` no longer restarts its layout, or resets the viewer's pan and zoom, when a prop other than
  `nodes` or `edges` changes (a highlight, the selection, the focus size). The shell now loads the data
  only when the data itself is new.

### Known limitations

- `Graph` has no `hovered` signal yet (IND-249): hovering a node shows a tooltip in the browser and sends nothing to Python.
- A graph is capped at `max_nodes` (default 10,000, at most 20,000 nodes and 60,000 edges); sample larger graphs before drawing them.
- The Python source size budget (600000 bytes) has little room left.

## [0.11.0] - 2026-11-01

The requests from semula's security review of its public hosted dashboard (IND-237 to IND-242). The session id leaves the stream URL, the strict CSP stops allowing a map host the app never uses, and a crafted address can no longer fail a stream or log a traceback. There is also a form helper (`Form`, `validators`) and per-row table actions that depend on the row. The wire changes are additive, so `protocol_version` is still 1; two defaults change, both for apps that opt into hardening, and are listed under "Upgrading".

### Changed

- The strict CSP no longer allows `https://tile.openstreetmap.org` in `img-src` by default. A `Map` registers its tile host (the OpenStreetMap default included) when it is built, so an app with no `Map` sends `img-src 'self' data: blob:`. In a per-session app a `Map` is built after the page is served, so its tiles are allowed from the next load and indah logs a warning naming the host; declare it up front with `create_app(csp_media_hosts=[...])` for a map on the first load. The `gpx_viewer` example and the Studio media chapter do (IND-239).

- The session id is no longer in the stream URL. The shell sets a short-lived per-tab cookie `indah_sid_<key>` and opens `api/stream?k=<key>`, so the id stays out of access logs, proxy logs and browser history; another person's cookie is still `403`. **Migration:** nothing to do for most apps. `?sid=` still works for one release, except on an app that sets `limits` or `security_headers`, which now answers `400` to it; pass `create_app(allow_sid_in_url=True)` to accept it there (a shell cached from before this change, or a hardened app framed by another site) or `False` to refuse it everywhere. A custom client that opens `api/stream?sid=` should move to the cookie. File download URLs still carry the id in their path (IND-238).

- `RowAction` takes `label` as a function of the row and a new `when` (a bool or a function of the row), so a members table can show "Make editor" on a viewer and "Make viewer" on an editor and hide the button on the last admin. The resolved label and visibility travel with each row; a string label behaves exactly as before. `when` only hides the button, so keep the real check in the handler. Additive on the wire (IND-240).

- A form helper (ADR-0047, IND-241): `indah.Form` groups text boxes and selects with a validator each (`indah.validators`: `required`, `min_length`, `max_length`, `pattern`, `email`), exposes `valid`, `values`, `errors` and `submitting`, shows an error beside a field once it has been touched, takes a server-side error back from `on_submit`, and builds one submit button that is disabled while the form is invalid. To support it, `TextInput` and `Select` take `error=` and `Button` takes `disabled=`; all three are optional reactive props, sent only when given, so standalone inputs and buttons are unchanged. A Studio page shows the invalid, valid and server-error states.

### Fixed

- A `Link` whose callable `to=` returns something that is not an in-app path (a route param holding a newline, space or backslash) no longer raises while the tree is built, which made `/api/stream` answer 500. It points at `/` and is never active; `normalize_path` and `ctx.navigate` still raise (IND-237).
- A browser that leaves in the middle of `POST /api/session`, `/api/event` or `/api/csp-report` no longer logs a `ClientDisconnect` traceback (IND-242).
- The `python_source_bytes` size budget goes from 560000 to 580000 (ADR-0042).

### Upgrading

- **`?sid=` on the stream is refused on a hardened app.** An app that sets `limits` or `security_headers` now answers `GET api/stream?sid=...` with 400. The shell no longer sends it (it uses the cookie `indah_sid_<key>` and `api/stream?k=<key>`). A custom client or test helper that opens the stream with `?sid=` should send `Cookie: indah_sid_<k>=<sid>` with `?k=<k>` (8 to 64 characters of `A-Za-z0-9_-`), or the app can pass `create_app(allow_sid_in_url=True)` for one more release; a shell cached from before this release also needs it. `?sid=` stays accepted on every other app, and it will not be removed in this release.
- **The strict CSP has no map host unless a `Map` is built.** `img-src` was `'self' data: blob: https://tile.openstreetmap.org`; with no `Map` it is now `'self' data: blob:`. In a per-session app a `Map` is built after the page is served, so its tiles are blocked on the first load of a fresh process and indah logs a warning naming the host. Declare the host with `create_app(csp_media_hosts=[...])` to avoid that.
- `RowAction.label` may now be a function and `RowAction` has a new `when`; a string label and no `when` behave exactly as before.

### Known limitations

- File download URLs (`api/file/<sid>/<token>`) still carry the session id in their path; only the stream URL is covered.
- `RowAction(when=)` and `Button(disabled=)` hide or grey a button but are not authorization: keep the real check in the handler.
- A `Form` validates text boxes and selects only, on the server, on every change. Other controls can sit beside it but are not part of it.
- The Python source size budget (580000 bytes) has about 5 KB left.

## [0.10.2] - 2026-10-30

A gallery patch. The audio-analysis demo now plays real recordings (instruments from the University of Iowa Musical Instrument Samples, a spoken phrase from LibriVox) instead of synthesised sounds. The `indah` package itself is unchanged since 0.10.1 (no change under `src/`); the new version number lets the gallery deploy pin a release that matches the demos it serves. `protocol_version` is still 1.

### Changed

- The audio-analysis demo uses real recordings: violin, piano and alto saxophone notes from the University of Iowa Musical Instrument Samples and a spoken phrase from LibriVox (public domain), about 500 KB under `examples/audio_samples/`, each credited in the app and in `ATTRIBUTION.txt`. The vowels stay synthesised and are labelled as a textbook model (IND-229).

## [0.10.1] - 2026-10-30

A patch for shell fixes found after 0.10.0 (a stream-reconnect bug behind a flaky failover test, and three small UI problems). The library API is unchanged and `protocol_version` is still 1.

### Fixed

- The shell keeps retrying a refused stream open (a gateway answering 502 or 503 while it still names a gone machine) with a growing delay, instead of giving up after two quick retries and leaving the tab on a dead page (IND-236).
- Shell: a long `Select` label wraps in the closed control instead of clipping to "a serene mou..." (Chromium;
  other browsers keep the native select), an empty `Chat` shows "No messages yet." again, and the gpx-viewer
  elevation trace is a clean line with one position dot instead of a hollow marker on every point (IND-233).

## [0.10.0] - 2026-10-29

Live media and dashboards. indah can now take a webcam or a microphone as input over an opt-in WebSocket
(`create_app(live=True)`, `pip install "indah[live]"`), with a `Camera` and a `Microphone` component. It also
gains the primitives for a dashboard that fits one screen: `Frame`, `Cell`, track-list grids, new chart kinds,
richer heatmaps and `Pie`. Everything new is additive and off by default; a phone-width overflow in `Chart`
is fixed. `protocol_version` is still 1.

### Added

- `Frame`: a fixed design-size stage (default 1920 by 1080) that scales to fit the window, so a
  dashboard has no scrollbar at any window size; `fit="width"` for a compact one inside a card and
  `kiosk=True` for a full-window recording. `Grid` takes a track list (`columns="760px 1fr"`) and
  `rows`, the new `Cell` spans columns or rows, and `Chart` and `Heatmap` accept `height="fill"` to
  take the height their card gives them (ADR-0046).
- `Chart` series can be `kind="bars"` or `"scatter"` (dots only), with `width`, `dash`, `alpha` and `size`; and
  a chart takes fixed `x_range` / `y_range`, a reactive `playhead` (a vertical line, with `shade_after` dimming
  what comes after it), a reactive `highlight` bar, horizontal `rules`, and `legend="labels"`. Colours written
  as `var(--token)` follow the light and dark switch (ADR-0046).
- `Heatmap` takes its own colour stops (`colormap=[...]`, hex or `var(--token)`), `null_color` so a cell with
  no value is blank instead of the lowest colour, `origin="top"`, `row_labels`, `col_groups` (labelled
  brackets over runs of columns), and a spotlit column with a ringed cell (`mark_x`, `mark_y`, reactive)
  (ADR-0046).
- `Pie`: a pie chart with one slice lit (`active=`): pulled out and glowing while the others dim, with the
  slices and the lit one reactive and colours that may be `var(--token)` (ADR-0046).
- A stepped video detection example, `examples/video_detect.py` (IND-62): upload a short video (decoded
  with `av`, the demo's own dependency) or images, the same SSD-MobileNetV1 detector boxes up to 24
  frames up front, and a `Slider` scrubs through them. Plain Tier 0, so it works on Colab as it is.
- A `Microphone` component and `AudioChunk` (ADR-0045, IND-65): the live socket now also carries 16-bit
  mono PCM from an AudioWorklet to an `on_audio` handler, in order, with a bounded queue that drops the
  oldest audio past `Live.audio_buffer_seconds` and reports `dropped_before`. The worklet is served from
  `/api/live-audio.js` only when `live=True`. Without a socket (Colab) it records and sends one WAV take on
  Stop. Opt-in, off by default, no change to the default CSP or routes. A live transcription example,
  `examples/mic_transcribe.py`, streams the mic through Whisper. The Python source size limit in
  `docs/size-budget.json` goes from 540000 to 560000 bytes to make room for it (the live layer is ordinary
  Python source, not a new dependency).
- A live webcam detection example, `examples/webcam_detect.py` (IND-64): the Tier 1 `Camera` feeding the
  same SSD-MobileNetV1 detector as the object detection demo, with each frame shown with its boxes. It runs on
  a laptop or your own server; on Colab it falls back to snapshots.
- Tier 1 live media transport (ADR-0045, IND-74): `create_app(live=True)` (or `live=Live(...)`, with
  `pip install "indah[live]"`) serves an opt-in `WebSocket /api/live` that carries binary frames from the
  browser, and a `Camera` component whose handler receives each JPEG as a `CameraFrame`. Latest frame wins at
  both ends, so a slow model sees a lower rate and never a growing delay. The upgrade checks `Origin` on
  every app, goes through the same session identity checks as an event, honours trusted proxies, and adds
  the socket origin to the strict CSP `connect-src` only when live is on. Off by default, never offered on
  Colab, where `Camera` falls back to one snapshot a second over the upload route. `protocol_version` stays 1.
- A Studio page for `Camera` (Media and files chapter), covering `Camera`, `CameraFrame` and `Live` (IND-235).

### Changed

- Shell: on a phone-width screen a `Chart` (and anything in a `Grid` or `Sidebar`) no longer pushes the
  page wider than the screen (IND-221).
- Shell: `Image` and `Plot` are capped at 70% of the viewport height and centred, so a square poster no
  longer runs below the fold (IND-222). The poster and map-poster demos gain a caption.
- Shell: a `Chart` legend shows values only while the pointer is over the plot (no more `Value: --`), and
  an empty `Heatmap` says "Nothing to show yet." (IND-227).
- Gallery apps: the sorting visualiser fills its card, with a visible unsorted colour and
  phone-width stat tiles; the expense tracker shows a currency and a labelled category table
  instead of unlabelled bars; the cellular automaton opens on a busier "garden" with square
  cells on desktop; the Markov poet ends on a full stop and keeps its notes in the poem card.
- GRC map demo: the colourbar ticks read "50k, 100k, 150k" instead of running together, the ramp has
  mid stops so the middle is no longer muddy, divisions with no data are hatched and named in a legend
  (they used to read as the lowest count), and the outlines are pale hairlines (IND-231).

### Removed

- The "Pretty map" gallery demo (`examples/prettymap.py`, its Colab notebook and thumbnail); the Map poster demo supersedes it (IND-230).

### Fixed

- `launch()` (blocking) now installs its SIGTERM drain handler before the server starts answering, so a
  SIGTERM right after startup drains instead of killing the process (IND-232).
- The Markov poet streaming test no longer depends on an unseeded random poem length (IND-234).

### Upgrading

- The live-media frame object is named `CameraFrame`, not `Frame`: `indah.Frame` is the dashboard stage. Both
  are new in this release, so no existing code changes.
- Gallery: the "Pretty map" demo is gone (Map poster replaces it). Anyone linking to `/prettymap` on the
  public gallery gets a not-found.

### Known limitations

- The live socket is not yet routed to the replica that owns the session when you run several replicas
  (ADR-0045 "As built"); use one replica, or session affinity, for `live=True`.
- The webcam, microphone and video demos were tested with stub models and a fake camera and microphone; they
  are not in the public gallery.
- On a phone the cellular automaton's cells are not square (the heatmap height is fixed).

## [0.9.1] - 2026-10-26

A gallery patch. The public gallery has four new demos, its cards come from one catalog file, and the
Colab notebooks are current again. The `indah` package itself is unchanged since 0.9.0 (no change under
`src/`), so there is nothing to upgrade; the new version number lets the gallery deploy pin a release that
matches the demos it serves. `protocol_version` is still 1.

### Fixed

- The Colab notebooks in `examples/colab/` had drifted from the demo sources (ten of fourteen embedded old
  code). They are regenerated, `make colab` rebuilds them, and a fast-layer test now fails whenever a
  committed notebook differs from what the generator produces, or the demo list and the gallery catalog
  disagree (IND-196).

### Added

- An "Expense tracker" demo in the public gallery (`examples/expenses.py`): add expenses, see a table with
  delete, the total, a per-category bar strip and a running-total chart, and clear all behind a confirm
  dialog. The list is kept with `ctx.persist`, so it comes back after a reload; in the gallery the state
  lives in memory for the visit only. The data is bounded to 50 rows (IND-220).

- A "Markov poet" demo in the public gallery (`examples/markov_poet.py`): a word-level Markov chain
  trained on small public-domain sources (Shakespeare's sonnets, Emily Dickinson, Lewis Carroll's verse),
  streaming each word into a `StreamText` as it is chosen. It has a chain order from 1 to 3, a length, a
  randomness control, an optional start word and a fixed-seed switch for repeatable poems (IND-219).

- A sorting visualiser for the public gallery (`examples/sorting.py`): pick bubble, insertion, selection,
  merge or quick sort, an array size from 10 to 100 and a speed, and watch the bars rearrange with live
  comparison and swap counts. The algorithms are plain generators that yield one step at a time, and each
  run stops at a fixed step limit. It uses `BarStrip`, with a bar's colour showing whether it is being
  compared, swapped or sorted.

- A cellular automata demo for the gallery (`examples/automaton.py`): Conway's Game of Life and the
  one-dimensional rules (30, 90, 110, or any rule number), streamed generation by generation onto a
  `Heatmap`. It has pattern, rule, speed and grid-size controls (up to 64 x 64), play, pause, step and
  reset, a generation counter, and a cap of 600 generations per run. Pure Python, no extra dependency
  (IND-217).

- A gallery policy page on the docs site (`website/docs/gallery-policy.md`), linked from the gallery's
  footer: what is listed, what an entry needs, what listing does and does not mean, and how to report or
  ask for removal. No community submissions are open yet (IND-193).

- A weekly link check for apps listed in the public gallery (`.github/workflows/gallery-links.yml`,
  not run at deploy). It requests each listed URL (https only, HEAD then GET, a few redirects),
  writes a step summary and records the result on a `gallery-status` branch. After 3 failed checks in
  a row the card says "Not responding"; after 8 it is left out; one success brings it back with no
  code change. The status reaches the live page with the next gallery deploy (IND-192).

### Changed

- The public gallery's cards now come from one catalog file, `deploy/fly/gallery.toml`, instead of
  `MANIFEST` and `BLURBS` in code. A `listed` entry shows a card that links to an app hosted elsewhere
  (opens with `rel="noopener noreferrer"`, never an iframe). A fast-layer test checks the file: unique
  slugs, https only, plain text, blurb length, and that each thumbnail exists and is small. The
  gallery looks as before (IND-191).

### Known limitations

- The link check has not run on GitHub yet and has only seen an empty catalog, so no real URL has been
  fetched. The status it records reaches the live gallery only on the next deploy.
- The Markov poet's verses were typed from memory, not diffed against Project Gutenberg, so a word or two may
  differ from the standard text.

## [0.9.0] - 2026-10-25

The multi-replica release. indah can now run on more than one machine or pod: on Fly the shell tells the proxy
which machine owns the tab, a tab's small state survives a restart or a move through a state store (memory,
SQLite or Redis), and an opt-in `/metrics` endpoint feeds a scraper or an autoscaler. A three-replica test
runs in CI, and the route hint was checked on three real Fly machines. Nothing changes unless you turn it on.
`protocol_version` is still 1.

### Added

- A `/metrics` endpoint (IND-212): `create_app(metrics="a-long-token")` (or `INDAH_METRICS_TOKEN`) mounts
  `GET /metrics` in Prometheus text format, hand-written with no new dependency. Series: open sessions
  and streams, events, handler errors, drain state, forwards and forward failures, and a build-info label.
  It is off by default and gated like the deploy doctor (a bearer token, or `metrics=True` for a principal
  holding the `metrics` permission); everyone else gets a plain 404. `hosting.md` has a scrape example and
  an HPA on open streams. No new public name.
- Restorable sessions (IND-208, ADR-0043 Tier B). `ctx.persist(name, signal)` saves a signal's JSON value
  into a state store, keyed by user and session id, and restores it inside the session factory when the tab's
  session is built again (after a restart, a rollout, an idle session reaped or a move to another replica).
  Options: `version=`, `ttl=`, `max_bytes=`, `validate=`. Writes are coalesced and flushed when the session
  ends. New public names `StateStore`, `MemoryStateStore` (the default) and `SqliteStateStore` (standard
  library, one file), plus `create_app(state_store=, state_namespace=, persist_ttl=, persist_max_bytes=)` and
  `INDAH_STATE_STORE`, `INDAH_STATE_NAMESPACE`, `INDAH_PERSIST_TTL`, `INDAH_PERSIST_MAX_BYTES`. Values must be
  plain JSON; defaults are 16 KB per value, 128 KB per session and 24 hours; a signal shown in an ephemeral
  prop (`SecretReveal`) is never stored and anything stored for it is deleted; a value saved for another
  user is ignored. A store that fails never breaks a tab. A store method may be `async def`. No wire change,
  `protocol_version` stays 1. The deploy doctor shows the store kind. Not yet shared between replicas (a Redis
  store is IND-210) and a store shared over a network file system is not tested.
- A Redis state store (IND-210, ADR-0043). `INDAH_STATE_STORE=redis://host:6379/0` (or `rediss://` for TLS,
  or `redis` with the URL in the new `INDAH_REDIS_URL`) and `create_app(state_store="redis://...")` keep
  `ctx.persist` state in a Redis you provide, so a rebuilt session on another replica finds it. New extra
  `indah[redis]` (`redis>=5`), imported on use: the base install is unchanged, and a missing package says
  how to install it. New public name `indah.redis_store.RedisStateStore`. Expiry is Redis's own; timeouts
  are one second and a Redis that is down makes `ctx.persist` start from defaults and drop writes, with one
  log line a minute. The deploy doctor shows the store kind and, for Redis, `ok` or `unreachable`. The
  hosting guide has the ACL, a Kubernetes Redis and the Fly setup. Not included: a registry and pub/sub.
  `RedisStateStore` is importable from `indah.redis_store` and is not in `indah.__all__`, so it is not imported with `indah`. Previously `redis://` was refused with a message.
- The hosting guide says that `Topic` and `Stream` are per replica (IND-216): run the producer in every
  replica.
- The route hint for several Fly machines (IND-197, ADR-0043). With `INDAH_CLUSTER_SECRET` (or
  `create_app(cluster_secret=)`) set on Fly, `init` carries `route: {hint, node, transport}`; the shell sends
  the machine id as `fly-force-instance-id` and `X-Indah-Route` on every event and upload, and file URLs carry
  `?r=<machine id>`, which a machine that does not hold the session answers with `fly-replay`. A gone machine
  (Fly's `400`, or a `409`) re-opens the stream. `INDAH_ROUTE_HINT` / `route_hint=` is `auto`, `fly` or `off`;
  `auto` is on only on Fly with a cluster secret, and the secret is never taken from `secret=`. Off by default
  elsewhere, additive, `protocol_version` stays 1; an older shell ignores the field. The deploy doctor shows the
  setting, and `deploy/probe/sticky_check.py --follow-route` acts like the shell. Run on a real three-machine
  Fly app: 20 of 20 events and patches with the hint, 2 of 20 without (`docs/spikes/multi-replica-e2e.md`).

### Known limitations

- Live handler state (a running task, a stream in progress) is lost when the machine that owns a tab dies;
  the tab recovers its `ctx.persist` state and carries on (ADR-0043).
- Only Fly has a route hint. On Kubernetes, use cookie affinity on the ingress (verified with Traefik on k3d);
  the in-cluster forwarder (IND-209) is not built.
- `INDAH_CLUSTER_SECRET` only switches the hint on; nothing is signed with it yet, so a secret mismatch between
  replicas is not detected.
- `Topic` and `Stream` are per replica: run the producer in every replica. Rate limits are per process too.
- The Redis store, the Kubernetes and Fly snippets in the hosting guide and the `/metrics` HPA example were
  not run against a real Upstash, cluster or Prometheus. The browser rolling-deploy check was run against a
  simulated Fly, not on Fly.

## [0.8.0] - 2026-10-24

The deployment release, plus live docs. This release makes indah easier to run for real on Fly and on your
own Kubernetes (k3s): a readiness endpoint and a graceful drain, configuration from the environment,
`trusted_proxies` presets, a startup warning for the commonest proxy mistake, an opt-in deploy doctor page and
tested recipes for both. The shell is smaller (Leaflet is now a lazily loaded module, and the page and the
editor are served compressed), the docs gain a Playground and live examples that run in your browser, and
`InfoTip` joins the components. **Read "Upgrading" first:** an event for a session the server does not hold is
now a `409`, not a silent `200`. `protocol_version` is still 1.

### Added

- Deploy recipes (`deploy/recipes/`) and two guides, "Run on Fly" and "Run on Kubernetes". Fly: a
  `fly.toml` for one machine (`/ready` check, `kill_signal = "SIGTERM"`, `INDAH_TRUSTED_PROXIES=fly`) and a
  deploy script. Kubernetes: a kustomize base (readiness and liveness probes, `preStop`, grace period,
  ConfigMap, PodDisruptionBudget) with overlays for Traefik (k3s's default ingress), ingress-nginx and
  plain. They were run on k3s v1.35 with Traefik in k3d and on a throwaway Fly app; with two replicas the
  Traefik cookie kept 20 of 20 events on the tab's pod and without it only 10 of 20 took effect. The guides
  list what was and was not checked: ingress-nginx (retired upstream in March 2026), a Traefik
  `IngressRoute`, and the real visitor address on a real k3s were not tested.
- `deploy/probe/sticky_check.py` takes `--cookies` (act like a browser: send the cookies from the page load
  on the stream and every event) and `--machine-header` (read the answering process from any header).

- The deploy doctor (IND-205): `create_app(doctor="a-long-token")` (or `INDAH_DOCTOR_TOKEN`) mounts
  `GET /_indah/doctor`, a page and `?format=json`, showing what a gateway did to one request and what
  indah made of it: the resolved client next to the real socket peer, the scheme, host and prefix, the
  forwarded headers from a fixed allowlist of names (never cookies or credentials), `trusted_proxies`, the
  node, the process age and request count, the Fly region and machine or pod name, open sessions and
  streams, the drain state, the settings in force (never a secret) and plain-language findings (the default
  Fly mistake among them). `doctor=True` admits a logged-in principal holding the `doctor` permission
  instead. Anyone else gets a plain `404`; ten wrong tokens lock an address out for a minute; the page is
  never cached, sets its own strict Content-Security-Policy and never contains the token. Off by default;
  no wire change and `protocol_version` stays 1. `deploy/probe` now runs on it.
- `create_app(node_header=True)` (or `INDAH_NODE_HEADER=1`) adds `X-Indah-Node: <id>` to every response,
  the event stream's included, so you can see which replica answered (IND-203). The id is `INDAH_NODE`, else
  `FLY_MACHINE_ID`, else `HOSTNAME`, else a random per-process id, and it is opaque: an IP address or an odd
  value becomes a short hash, so the header never carries an internal address. `ctx.conn.node` and
  `app.state.node` hold the id with the header on or off. Off by default; nothing else changes and
  `protocol_version` stays 1.
- `trusted_proxies` presets (IND-204): `"fly"`, `"cloudflare"`, `"k8s"` and `"private"` expand to explicit
  lists before the proxy rules see them, compose with plain entries (`["cloudflare", "203.0.113.7"]`)
  and also work in `INDAH_TRUSTED_PROXIES`. `fly` is `172.16.0.0/12` plus the app's public ingress IPs,
  from `INDAH_FLY_IPS` or a DNS lookup of `<FLY_APP_NAME>.fly.dev` at start (it stops with what to run
  if it cannot find them); `cloudflare` is Cloudflare's published ranges, vendored and dated
  (`scripts/refresh_cloudflare_ips.py`, with a test that fails after a year); `k8s` and `private` are
  the private ranges. A preset trusts every address in it. `"auto"`, `"*"` and unknown names are
  refused, and `app.state.trusted_proxies_presets` names the presets in use. Nothing is on by default.
- On Fly, listing only the private range in `trusted_proxies` (so every visitor shares one address and
  one rate-limit bucket) now logs a warning at start naming the missing public IPs and `["fly"]`; the
  forwarded-header warning (IND-200) names the presets and, on Fly, the Fly fix (IND-198).
- Configuration from the environment (IND-202). `create_app` reads `INDAH_SECRET`/`INDAH_SECRETS`,
  `INDAH_TRUSTED_PROXIES`, `INDAH_ALLOWED_ORIGINS`, `INDAH_CSP` (`strict` or `off`), `INDAH_LIMITS`
  (`public` or `none`), `INDAH_DRAIN_SECONDS`, `INDAH_FACTORY_TIMEOUT`, `INDAH_COMPRESS` and
  `INDAH_WARN_UNTRUSTED_FORWARDING` when the matching argument is not passed, so a ConfigMap, a
  Kubernetes Secret or `fly secrets` can configure an app with no code change. An explicit argument always
  wins (even an empty list or `None`), a blank variable counts as unset, a bad value stops the app at start
  with a message that names the variable, `*` is refused for the proxy list, and secret values are never
  logged (one INFO line names the variables used). `app.state.trusted_proxies`, `allowed_origins` and
  `env_used` expose the result. With no variable set nothing changes, and `protocol_version` stays 1. The
  table is in the hosting guide.

- Readiness and a graceful drain for rollouts (IND-201). `GET /ready` answers `200` while the process
  takes new tabs and `503` once it drains (`GET /health` stays the liveness check). On SIGTERM, under
  `launch()` or `uvicorn app:app`, the process stops taking new streams and sessions (`503` with
  `Retry-After`), sends every open stream a `reconnect` message with a spread-out delay, keeps answering
  the sessions it holds, and exits when the last stream has gone or after
  `create_app(drain_seconds=10)`. The shell moves to the next process without an error, retrying while the
  old one still refuses it. `LaunchHandle.drain()` does the same from code, `drain_on_sigterm=False` leaves
  SIGTERM alone, and `await app.state.drain.run()` is the hook for gunicorn, a parent app or anything else.
  With no stream open the drain is over at once, so a quiet process exits as quickly as before. A new
  additive message type and route (`protocol_version` stays 1); an older shell ignores `reconnect` and
  reconnects as for any dropped stream. `hosting.md` has a readiness, `preStop` and Fly `kill_signal`
  recipe. The Fly and Kubernetes settings follow their documentation and have not been run on a real
  cluster; the drain is tested with real processes and a real browser.
- A startup warning for the commonest proxy mistake: when a request carries `X-Forwarded-For`,
  `Forwarded`, `X-Forwarded-Proto`, `Fly-Client-IP` or `CF-Connecting-IP` and `trusted_proxies` is
  empty, indah logs one warning per process naming the header and the socket peer (never a value) and
  sets `app.state.proxy_warning_issued`. `create_app(warn_untrusted_forwarding=False)` silences it for
  an app with no proxy in front, and `launch()` does so in Colab and Runpod. Nothing else changes:
  addresses are still believed only from `trusted_proxies`.

- Compression for what indah serves (ADR-0042, IND-189): the page, `api/editor.js` and the files of a
  module component go out gzipped when the client sends `Accept-Encoding: gzip`, with `Vary:
  Accept-Encoding` and a separate `ETag` per form (`304` still works). The page goes from 581,178 to
  243,716 bytes and `editor.js` from 633,404 to 177,815, so a client behind a proxy that does not
  compress sends a quarter to a third as much. The event stream and JSON routes are never compressed.
  The static pieces of the page are compressed once and the CSP nonce is added around them, so a page
  load costs about 1 ms more rather than 35. `create_app(compress=False)` turns it off. No wire change
  (`protocol_version` stays 1).

- Optional extras (ADR-0042): `pip install "indah[plot]"` (matplotlib), `"indah[data]"` (pandas,
  numpy), `"indah[all]"` (both) and `"indah[demos]"` (the libraries the gallery demos and examples
  use). indah duck-types these libraries, so none is required and the base install is unchanged
  (four direct dependencies); an extra documents a tested version floor. A `DataFrame` or `Table`
  given something it cannot read now says to use a pandas frame (`indah[data]`), a dict or a list
  of row dicts.
- A size budget in CI (ADR-0042): `docs/size-budget.json` limits the wheel, the shell, `editor.js`,
  the direct dependencies and the base install, and the build job fails when one goes over. `make size`
  runs it locally.

- The docs have a **Playground** (`playground.md`): edit an indah app and run it in your own browser with
  Pyodide, with no install and no server (ADR-0041). Write `def build()` returning a component, the same
  contract as the Studio's local playground, so snippets move between them. Nothing loads until you press
  Run (about 9 MB compressed the first time), a run starts in about 4 seconds once cached, your code is sent
  nowhere, an endless loop is stopped after 5 seconds (and Stop works at any time), and a syntax error or
  an exception is shown under the editor as a traceback from your own lines. It starts from the Studio
  playground's examples and the quickstart. With JavaScript off the editor and the examples still read. The
  page lists what cannot work without a server. The Studio's own playground still runs only on your
  machine. Docs only: `src/indah` does not change.

- `InfoTip(text, label=)`: a small focusable info icon that shows a short note (the design's "i" beside a
  label). It opens on hover and keyboard focus, a click or tap pins it open, and Escape, blur or a press
  outside closes it; Escape closes only the note, so a modal behind it stays open. It is one tab stop, a
  real button named by `label` and described by the note (`aria-describedby`, `role="tooltip"`), the note
  stays inside the screen at 390px, and `text` may be a `Signal`, `Computed` or function. A render spec can
  name it (`{"component": "infotip", "bind": {"text": ...}}`) for a `List` item or a table cell. A new
  component type and spec component, so `protocol_version` stays 1 and nothing existing changes.

### Changed

- The size budget (`docs/size-budget.json`) now sits about 15 percent above today's numbers instead of far
  above them, and also covers the sdist, `editor.js` and `map.js` raw size and the Python source size
  (`make size`, the CI `build` job summary). Raising a limit is still a reviewed change (IND-215).

- `editor.js` (the lazily loaded code editor) is minified like `map.js`: 633,404 to 409,775 bytes raw and
  177,816 to 134,243 gzip (-35% raw, -24% gzip). The editor behaves the same; the wheel is 17 KB smaller and the
  docs' Pyodide bundle carries the smaller file (IND-214).

- Leaflet moved out of the shell into a lazily loaded module (ADR-0042, IND-186). The shell shrinks from
  581,046 to 428,605 bytes (243,354 to 199,839 gzip, 18 percent), so every page without a map loads
  about 44 KB less compressed. A page with a `Map` makes one more request, `api/map.js?v=<hash>` (about
  43 KB compressed, cached for good because the URL carries the file's hash), the first time a map
  appears; on a throttled slow-4G profile that cost 0.2 s on a map page and saved 0.9 s on a page
  without one. A map looks and behaves as before (screenshots at desktop and phone width are identical
  in light and dark). If the module cannot load, the map area says so and the rest of the page
  works. No Python API and no wire change, so `protocol_version` stays 1.
- An event or an upload for a session the process does not hold is now `409` with
  `{"ok": false, "error": "unknown_session"}` and creates nothing (IND-199). It used to build a new,
  empty session and answer `200`, so after a restart, an eviction or a misrouted click (two
  processes, no affinity) the click silently did nothing. The shell opens its stream again for a
  fresh page and shows one toast, "Reconnected. Your last action was not applied, please try it
  again.", at most once every few seconds. Secure apps keep their `401` and `403` first, and an app
  built on one shared `Session` is unchanged. A new status on an existing route, so
  `protocol_version` stays 1. The stream is what makes a session: a script or a test that posts
  events directly must open `api/stream` with the same `sid` first (see Upgrading).
- The source distribution (sdist) no longer carries `examples/` or the gallery thumbnails: it drops from
  6.5 MB to 1.5 MB. The wheel (what `pip install` uses) is unchanged. Tests that read `examples/` are
  skipped when you run the suite from an sdist; clone the repository to run all of them.

- The docs show a live example next to each documented component: 73 `<indah-live>` embeds across the
  components, dashboard, quickstart, chatbot, custom components, design system and hosting pages. Nothing
  downloads until a reader presses **Run it**, and one example runs at a time; the 10 pages that need a
  server show their source and say why they cannot run. A new `unembedded_pages()` check (a warning in
  `tests/unit/test_docs_embeds.py`, or `scripts/export_studio_pages.py --unembedded`) names any runnable
  Studio page with a docs target that no docs page embeds. No library change.

- Hosting guide: what Fly sends to an app (measured, IND-170) and the `trusted_proxies` value that
  works there (the private range plus the app's own public IPs; the private range alone resolves every
  visitor to the app's address), and what sticky sessions need (IND-171: a stray event to the wrong
  process builds a new session and is silently lost; indah finds a session by `sid`, not a cookie or
  header, so gateway cookie affinity has nothing to key on). Docs only.

### Fixed

- Docs: the summary line of a live example now shows `code` spans as code instead of with literal
  backticks (the page's source and the rest of the summary stay escaped).

### Known limitations

- Run one indah process per app on Fly: a gateway that cannot set its own cookie cannot pin a tab to a machine,
  and indah does not yet route an event to the machine that holds the session (ADR-0043, proposed).
  Cookie affinity at a Traefik ingress was measured on k3d (20 of 20 events); ingress-nginx and a Traefik
  `IngressRoute` were not run.
- `trusted_proxies` is verified on the direct Fly path only. The Cloudflare Worker hop (IND-170), IPv6 clients
  and a real k3s cluster's visitor address are not yet measured.
- A `Topic` or `Stream` reaches only the tabs on the process that produced it (IND-216).
- `Marked` does not draw inside a `Diff` pane. A `Menu` and a module component cannot sit in a table cell.
- The live docs examples have been tried in Chromium only; Safari, Firefox and phones are not checked.

### Upgrading

- **Events need a stream first.** `POST api/event` and `POST api/upload` for a `sid` the server
  does not hold now answer `409` instead of creating a session. A browser always opens the stream
  first, so nothing changes there. A script or an in-process test that posts events directly must
  first open `GET api/stream?sid=<sid>` (and let go: the session stays) or create the session
  through the store; see `tests/integration/conftest.py` for a test fixture that does it.
- **Compression is on by default.** The page, `api/editor.js`, `api/map.js` and module files are gzipped for
  clients that ask. `create_app(compress=False)` (or `INDAH_COMPRESS=0`) turns it off. The event stream is
  never compressed.
- **SIGTERM now drains.** With open tabs, a SIGTERM keeps serving them for up to `drain_seconds` (10 by
  default) and tells them to reconnect, instead of dropping them at once. With no open stream the process
  still exits straight away. On Fly set `kill_signal = "SIGTERM"` (its default is SIGINT, which does not
  drain), and give Kubernetes a `terminationGracePeriodSeconds` longer than the drain.

## [0.7.0] - 2026-10-24

More building blocks, and the start of live docs. This release adds the last of the dashboard pieces as
built-ins (`CommandPalette`, `Marked`, `BarStrip`, `Steps`), and the machinery that lets the docs site run
Studio pages in the reader's browser with Pyodide. Everything is new API: nothing existing changes, and
`protocol_version` is still 1.

### Added

- The docs can run Studio pages in the reader's browser (ADR-0041): `<indah-live page="...">` shows a page's
  source and a **Run it** button that starts a Pyodide worker running the real indah `Session`, with no
  server. Nothing loads until the button is pressed. Built by `make docs`; see `docs/STUDIO.md`. No change
  to the library.
- `BarStrip(series, height=, tones=, names=, labels=, max=, label=)`: a small activity strip with one
  bar per interval (calls per minute, hits and misses stacked), for a dashboard header rather than a
  chart. `series` is a list, `Signal`, `Computed` or function; a bar is a number or a tuple of segment
  values. It updates in place (the bars are not remounted) and takes its tones from the theme. A tooltip
  names each bar and its segments ("12:03: 4 (hit 3, miss 1)"), the strip is one tab stop whose arrow keys,
  Home and End read each bar, and a live region says the same, so colour is not the only cue. It
  respects reduced motion and works under `csp="strict"`. A new component type (`barstrip`), so
  `protocol_version` stays 1 and nothing existing changes.
- `Steps(items, orientation=, size=)` and `steps_items(items)`: a timeline of steps (a pipeline, a checklist, the
  tiers a request went through), vertical or horizontal. A step is `done`, `current`, `skipped`, `off` or
  `pending`, each with its own drawing (a check, a ring with a dot, a barred ring, a dashed ring, an empty
  ring) as well as its theme colour, a skipped label is struck through, and a screen reader hears "step 2 of 5,
  done" with the step's `detail`. The current step is `aria-current="step"`. Display only, so not a tab stop.
  `size="compact"` is one tight line with the detail as hover text. `items` may be a `Signal`, `Computed` or
  function and updates in place. A render spec may name it, `{"component": "steps", "bind": {"items": "tiers"}}`,
  so a `List` item or a table cell (a `Stream`-fed table too) can draw it from a `steps_items` field; there it is
  compact and horizontal unless `orientation` or `size` are bound too (ADR-0016 amendment). A new component type
  and a new spec component (additive, `protocol_version` stays 1); nothing existing changes.
- `Marked(text, marks)` and `marked_runs(text, marks)`: text with shaded spans, for the part of a request
  that was ignored when matching or the words a check flagged. A mark is `(start, end, tone)` or
  `(start, end, tone, label)`; offsets are Unicode code points, a range is clamped, an empty one dropped,
  and an overlap is cut to begin where the earlier mark ends, so the same input always draws the same
  runs. The tones are the theme's (`ok`, `warn`, `err`, `info`, `neutral`), each with its own underline as
  well as its colour, and the label is hover text. The spans are real elements that add no characters, so
  copying gives back the plain text. A render spec may now name a built-in leaf component,
  `{"component": "marked", "bind": {"runs": "runs"}}`, so a `List` item or a table cell can show it from a
  `marked_runs` field (ADR-0016 amendment). A new component type and an optional spec field (additive,
  `protocol_version` stays 1); nothing existing changes.
- `CommandPalette(commands, shortcut="mod+k")` and `Command(label, on_run | to=, group=, shortcut=, keywords=,
  confirm=, key=)`: the dashboard driven like a terminal. Ctrl or Cmd+K opens a dialog; type to filter, arrows
  move, Enter runs, Escape closes and gives focus back. A command runs a function (sync or `async`) or jumps
  to an in-app page (`to=`, with `CommandPalette(..., ctx=ctx)`), and may ask to `confirm`. The filter runs in
  the browser in a fixed order: label prefix, then a word prefix, a substring, a subsequence (`gl` finds
  "Go to log"), then keywords and group, ties in the order given. `commands` may be a `Signal`, `Computed`
  or function, so a page adds its own commands while it shows. It follows the key-routing rule of ADR-0030:
  never opens over another dialog, ignores a bare key typed in a field, and the shortcut is listed in the `?`
  help. To omit a command for someone who may not use it, build the list with `ctx.only` and wrap the handler
  in `guard`. A new component type (`commandpalette`, event `run`), so `protocol_version` stays 1 and nothing
  existing changes.

### Known limitations

- `trusted_proxies` has still not been checked against the real Cloudflare and Fly path (IND-170), and
  sticky sessions are unverified (IND-171).
- `Marked` does not draw inside a `Diff` pane (the `Diff` draws its own changes); show it beside one.
- A `Menu` and a module component cannot sit in a table cell: a cell spec is display only.
- The live docs examples load Pyodide on demand (about 9 MB compressed) and have been tried in Chromium
  only, with a self-hosted runtime; the jsDelivr path, Safari, Firefox and phones are not yet checked.

## [0.6.0] - 2026-10-23

Tables, text and small controls. This release makes plain `Text` look like normal body text, adds
rich table cells and keyboard navigation, an async session factory with a `Skeleton`, a `Menu`, an
empty state, a copyable code block, toast actions, `ctx.every` and `ctx.spawn`, and a title and
favicon the server can change. **Read "Upgrading" first: plain `Text` now looks smaller in every app.**
`protocol_version` is still 1; every wire change is additive.

### Added

- `Menu(trigger, items)` and `MenuItem(label, on_click, danger=, shortcut=, confirm=, disabled=, key=)`: a menu
  button that follows the ARIA menu pattern. It opens on click, Enter, Space or the arrow keys; Up and Down
  move and wrap, Home and End jump, a letter jumps to the next item that starts with it, Escape closes and
  returns focus to the trigger, and Tab closes and moves on (no keyboard trap). `confirm=` asks first like
  `Button`, `danger` uses the theme's error tone, a `disabled` item is shown but cannot be chosen, and
  `shortcut=` is display text only. `items` may be a `Signal`, `Computed` or function, so the menu follows
  the data; a click is matched to the current items by id, so a stale one does nothing. To omit an item for
  someone who may not use it, build the list with `ctx.only` and wrap the handler in `guard`. A new component
  type (`menu`, event `select`), so `protocol_version` stays 1 and nothing existing changes.
- In an `AppShell` on a narrow screen, a button that only opens something (it has `aria-haspopup`, like a
  `Menu` trigger) no longer closes the drawer; choosing a link or an ordinary button still does.

- `ctx.title` and `ctx.favicon`: set the tab's title and icon from the server, with no reload, for an
  attention cue like "(2) semula" with a red dot. Icons are registered with
  `create_app(favicons={name: path-or-bytes})` (PNG, SVG, ICO, JPEG or WebP, up to 64 KB, at most 16) and
  served by the app (`GET api/brand/favicon/<name>`), so they work under `csp="strict"`. `None` puts the
  app's own back. A change reaches that session only; a reload or a reconnect keeps it, and a new session
  starts with the defaults. A new `chrome` message and an optional `chrome` key on `init` (additive,
  `protocol_version` stays 1); apps that do not use them are unchanged.
- `Empty(title, body, action=, children=)` and `Code(text, language=, copy=True)`. `Empty` is a centred
  empty state (the one command that fills a log, with a button); `Code` is a read-only monospace block
  that keeps newlines and indentation, with a Copy button that puts the plain text on the clipboard and
  shows a "Copied" toast in that tab (no server round trip). Where the browser blocks the clipboard the
  text is selected and the toast asks for Ctrl+C. Both are new component types (additive,
  `protocol_version` stays 1) and nothing existing changes.
- Table keyboard navigation: `Table(on_open=fn)` (or `keyboard=True`) makes a rich or remote table one
  tab stop (`role=grid`) that `j`/`k` and the arrows, `Home`/`End`, `PageUp`/`PageDown`, Space (ticks a
  `checked=` row) and Enter drive; Enter calls `fn(key)` (sync or `async`), or selects like a click
  when there is no `on_open`. The active row is held by key, so streamed rows, sorting and `follow=` do
  not move it, it scrolls into view under the sticky header (also in a 20,000-row `virtual` table), and
  an arrow past the end of a paged or remote table turns the page. A focused table takes its keys first
  and `Shortcuts` yields; modifier combos and typing in an input are never the table's; Tab and Escape
  leave. Off by default, so no existing table changes. New optional props `keyboard` and `openable`
  and an `open` event (additive, `protocol_version` stays 1). The key-routing rule is in ADR-0030.
- Async session factory (IND-153, ADR-0025 amendment): `session_factory` may be `async def`. It is awaited
  for up to `create_app(factory_timeout=1.0)` seconds, so its data is in the first snapshot (no dash,
  then the number). A slower factory lets the tab start on `factory_placeholder()` (a `Skeleton` by
  default) and the real page replaces it on the same stream when the factory finishes; a factory that
  raises shows the error and the next connection retries, and closing the tab cancels it. Sync factories are
  unchanged. A custom `SessionStore` may add `aget_or_create`; one without it is untouched.
- `Skeleton(lines=3, height=)`: grey placeholder bars that pulse (not for a viewer who prefers reduced
  motion). A new component type (additive; a second `init` mid-stream is documented in
  `docs/protocol.md`, `protocol_version` stays 1).


- `ctx.toast(message, action=("Undo", fn), ttl=)`: a toast with a button. Clicking it runs `fn` once
  (a plain function or `async def`, checked by `guard()` at the click) and dismisses the toast. It goes to
  this tab only; a second click or a stale toast does nothing. The pending handlers are held per session
  and bounded. The toast message gains an optional `action` and the click posts the reserved target
  `__toast__` (additive, `protocol_version` stays 1; a toast without `action` is unchanged).

- `ctx.every(seconds, fn, immediately=False)` and `ctx.spawn(coro)`: background work for the life of a
  session. `every` calls a plain or `async` function on a timer; both are cancelled when the session
  ends (discard, eviction, idle reaping), and an exception is logged once and does not stop the loop.
  It replaces a hand-rolled task cancelled from `on_close`. No wire change.
- Rich table cells and truncation (IND-148): `Col(kind="cell", render=<spec>, sort_key=)` draws a
  composite cell (a meter, a two-line caller, a tier rail) from the row's fields, using the same spec
  vocabulary and tag allowlist as a `List` item; it is display only. The spec travels once in the
  column, so a `Stream`-fed table sends nothing extra per row. A cell column sorts and is searched by
  `sort_key`. `Col(truncate=True, max_width=)` clips a long text value with an ellipsis and a tooltip,
  and `wrap=True` wraps it (refused with `virtual=True`). All optional and off by default, so a table
  that does not use them is unchanged, and virtual scroll is as fast as before (additive,
  `protocol_version` stays 1).

### Changed

- **Plain `Text` is now body text** (ADR-0040, IND-166). It was a 1.4rem semi-bold readout, so every
  label and status line looked like a title. The default is now 0.95rem regular text with line breaks
  kept. `Text(source, variant=)` picks a role: `body` (default), `title`, `label`, `caption`, `mono`
  and `readout`, the old large look. `size="body"` and `size="readout"` from 0.4.0 still work. A text
  that is `markdown=True` is unchanged and takes no `variant`. The wire format only gains an optional
  `variant` prop (absent means body), so `protocol_version` stays 1.

### Upgrading

- **Plain `Text` looks smaller.** If a `Text` shows a number or a figure (a counter, a metric, a KPI),
  add `variant="readout"` to get the old look back. Search your code for `Text(` whose source is a
  count or a short value. A `Text` used as a heading can use `variant="title"`.

### Known limitations

- `trusted_proxies` has still not been checked against the real Cloudflare and Fly path (IND-170), and
  sticky sessions are unverified (IND-171).
- A `Menu` and a module component cannot sit in a table cell: a cell spec is display only.
- `factory_timeout` and `factory_placeholder` apply to the built-in session store, not to a `store=` you
  pass.

## [0.5.0] - 2026-10-22

The building blocks of an app screen. This release adds a frame (`AppShell`), the controls and layout
pieces a dashboard header needs, and a way to ship your own element: a module component that the
shell loads as a web component (ADR-0039). Everything is new API; no existing app looks or behaves
differently, and `protocol_version` is still 1.

### Added

- Module components (ADR-0039): `register_component(type, module=, events=, two_way=, fallback=)` ships an
  ES module (a file or bytes, read once; never a URL; up to 1 MB) whose default export is an `HTMLElement`.
  The shell loads it from the app itself (`GET api/components/<type>.js`, content-hashed and cached for good),
  defines it as `indah-x-<type>`, sets the props as properties, forwards the declared CustomEvents to
  `custom(..., on_<event>=handler)` and writes a two-way prop from `detail.value`. A module that fails
  shows its `fallback` text and the page keeps working. It works under `csp="strict"`, `secure=True`,
  `guard()` and the audit hook. A new reserved prop and route, so `protocol_version` stays 1; spec
  components and every default are unchanged.
- Reactive options: `Select`, `Radio`, `MultiSelect`, `Chips` and `Segmented` take `options=` as a
  list, or a `Signal`, `Computed` or callable returning one, and follow it with no reload (a project
  created after the page loads appears in the switcher). A selection whose value is still offered is kept;
  a multi-value control (`MultiSelect`, `Chips(multi=True)`) drops values that are no longer offered, and a
  single-value control leaves its signal alone. A list works exactly as before and stays static on the wire;
  a live source sends `options` as a patch (additive, `protocol_version` stays 1).
- `AppShell(rail=, main=, top=, rail_width=)`: the frame of an app, with a rail that stays put while
  main scrolls, an optional top bar, main keeping `create_app(max_width=)`, and on a narrow screen a
  drawer behind a menu button (Escape, the backdrop or choosing a link closes it). It works inside a
  `Router` page and with `spa=True`. A new component type with optional props, so `protocol_version`
  stays 1 and no existing app changes (ADR-0014 amendment).
- `Chips(value, options=, multi=)` and `Segmented(value, options=, tones=)`: filter chips and a segmented
  control, two-way bound to a signal (a `Signal[str]`, or a `Signal[list]` for `multi=True`). An option may
  be `"a"`, `(value, label)` or `{value, label, count, tone}`; a count shows beside the label and a tone
  (`ok`, `warn`, `err`, `info`) tints it. A single choice is a radio group (arrow keys move and select, with a
  roving tab stop); multi chips are toggle buttons. New component types, nothing existing changes
  (additive, `protocol_version` stays 1).
- `create_app(logo=(light, dark))`: a mark per colour scheme, chosen by indah's own light/dark toggle, so a
  dark mark no longer vanishes on the dark page. A single `logo=` is unchanged (`protocol_version` stays 1).
- `NavItem(ctx, label, to=, badge=, icon=, match=)`: a `Link` for a rail or sidebar with a live count badge
  that hides when it is empty or zero. A new component type (additive, `protocol_version` stays 1).
- Layout primitives: `Row(justify=)` (`start`, `center`, `end`, `between`, `around`), `Column(gap=)`,
  `Spacer` (grows to fill a row, or `size=` for a fixed gap), `Divider` (`vertical=` for a column rule)
  and `Card(variant=, padding=)` with `"outlined"` (the default and the current look), `"flat"` and
  `"tonal"`. A title on the left and actions on the right is now `Row(justify="between")`. Every new
  prop is optional and left off the wire at its default, so an app that does not use them sends and
  looks as before; `spacer` and `divider` are new component types (additive, `protocol_version` stays 1).

### Known limitations

- `trusted_proxies` has still not been checked against the real Cloudflare and Fly path (IND-170), and
  sticky sessions are unverified (IND-171).
- A module component cannot yet sit inside a `List` row or a table cell; that needs the table cell
  spec (IND-148). A module is code that runs in the page with the app's privileges, so register only
  files you wrote or vendored, and never one a user supplies (see ADR-0039).
- A logo pair (`logo=(light, dark)`) takes two images; an SVG that uses `currentColor` does not follow
  the page colour because the logo is shown in an `<img>`.

## [0.4.0] - 2026-10-22

Hosted use. This release adds what an app needs to run for real users behind a login: identity,
signed per-user sessions, roles, one-time secrets, rate limits and a strict Content-Security-Policy,
plus a code editor and a round of small requests from the first dashboard built on indah. Nothing
is on by default: an app that worked on 0.3.0 behaves as before, with two small exceptions listed
under "Upgrading". Start with the new guide, "Host an app for real users", on the docs site.

### Added

**Identity and sessions** (ADR-0033, ADR-0034)

- `Principal` and an `Authenticator` (`create_app(auth=)`): a function from the request to who
  the caller is. `ctx.user` carries it into the session factory, and each session is owned by it.
  With `secure=True` and no `auth=`, Starlette's `scope["user"]` is used.
- `create_app(secure=True)` makes identity a rule on every route that reaches a session: no
  principal is `401`, no session id is `401`, another person's session is `403` (their file
  download `404`), and a refused request creates no session. It needs a per-viewer
  `session_factory` and a `secret` (16 bytes or more; a list rotates).
- Signed session tokens: the shell trades its login for `<sid>.<signature>` with
  `POST api/session`, and a reload keeps its session. The signature covers the principal and the
  workspace, so ids cannot be chosen, replayed or moved.
- An origin guard on a secure app (`allowed_origins=`), so a cross-site form or multipart POST
  is refused before it is parsed. `ctx.sign_out()` ends every tab of a user and shows a
  signed-out page; an open stream also ends when `Principal.expires_at` passes.
- `trusted_proxies=`: `X-Forwarded-For`, `-Proto`, `-Host` and `-Prefix` are believed only from
  the proxies you list (default none; `*` is refused). `ctx.conn.prefix` holds the forwarded
  prefix.
- `audit=` and `audit_payloads=`: a hook called after each UI event and upload with who, which
  component, which event and the payload keys. Values are included only on request, and never
  from a sensitive component.

**Authorization and secrets** (ADR-0035, ADR-0036)

- `Policy` (roles to permissions, with `*` and `prefix:*`), `ctx.can`, `ctx.require`, `ctx.only`
  and `guard(perm)(handler)`. Restricted components are omitted when the tree is built for the
  principal, because hidden components are still in the page. `guard` checks again when the
  event arrives, against the person making that request, so a role revoked mid-session fails the
  next action (`403`, a "not allowed" toast, not audited). `ctx.workspace` exposes the workspace
  a session is bound to.
- `SecretReveal`: shows a new API token once, with Copy and "I have saved it". The value is an
  *ephemeral prop*: sent to the open tab only, never put in the `init` snapshot or the replay
  history, and cleared on dismiss, on a fresh `init` and when the session closes. It is marked
  sensitive for the audit hook. `Component.ephemeral`, `Component.forget()` and
  `Hub.publish(record=False)` are the mechanism.

**Hardening** (ADR-0037, ADR-0038)

- `indah.hardening`: `Limits` (every bound optional; unset means as before), `Rate`,
  `Limits.public()`, and the rate-limit and security-header middleware that used to live in the
  public gallery's deploy code. `create_app(limits=, security_headers=)` adds a per-address,
  per-route token bucket (`429` with `Retry-After`), a cap on open streams per address (`429`),
  event and upload body caps (`413`), session count and idle bounds, and the headers
  `X-Content-Type-Options`, `Referrer-Policy` and `X-Frame-Options`.
- `create_app(csp="strict")`: a Content-Security-Policy with a fresh nonce on the shell's inline
  tags, no inline script or `eval`, same-origin connections only, and a violation report
  collector (`POST api/csp-report`, `app.state.csp_violations`). `csp_media_hosts=` lists extra
  image and audio hosts; a `Map` registers its tile host. Off by default and in `launch()`. The
  whole browser test suite now runs under it and fails on any violation.

**The Studio** (`make demo`)

- `make demo` is now the **indah Studio**: one app with a chapter per area (start, layout, overlays,
  routing, data, live, media, extend, hosting), 53 feature pages that each show a live demo, its
  source and its docs links, 9 full example apps (live log, pending queue, 20,000-row table, routed
  dashboard, editor, hosted roles and tokens, component showcase, themed app, params and deep
  links), and a playground that runs a few lines of indah you type. The per-feature `make demo-*`
  targets and the review server are gone; the full apps are still files in `examples/`.
- A test fails when a public name in `indah.__all__` has no Studio page, and the browser suite opens
  every page (under `csp="strict"`) and fails on console errors, failed requests and CSP violations.
  See `docs/STUDIO.md` to add a page.

**Editor and recipes**

- `CodeEditor`: a JSON, YAML and plain-text editor (CodeMirror 6) with highlighting,
  auto-indent, auto-closing brackets and quotes, bracket matching, folding, search, line
  numbers, JSON lint with the error position, a read-only mode, a Format button that keeps key
  order, a Ctrl/Cmd-S save hook and `{{placeholder}}` highlighting. It loads lazily from
  `GET /api/editor.js` the first time one renders (about 180 KB compressed, only for apps that
  use it), follows the app theme, and falls back to a text area if it cannot load. ADR-0032.
- `examples/oidc_login.py`: a recipe for OpenID Connect login in the parent app with authlib
  (PKCE, state, nonce, full ID-token verification), handing a `Principal` to indah. It fails
  closed on any token that does not verify and is tested against an in-process provider. indah
  itself has no authlib dependency, and there is no `indah[auth]`.
- `make demo-hosted` now shows three roles (viewer, editor, admin), an admin-only API-token
  screen (create with reveal-once, list, revoke with a confirm) and every hardening switch on.

**Small requests from the first dashboard** (ADR-0031 amendment)

- `py.typed`: the package ships type information.
- `create_app(title_suffix=)` sets the page title's suffix (`""` gives the exact title) and
  `create_app(max_width=)` sets the page frame's widest size (`"none"` fills the window).
- `Theme(extra_light=, extra_dark=)`: an app's own `x-<name>` tokens, emitted as `--x-<name>`.
- `Col(time_format="clock" | "datetime")`: absolute times in a table's time column.
- Docs: a synchronous handler runs on the event loop (use `async def` for long work). The wire
  protocol is published in full on the docs site, with a test that keeps the two copies equal.
- `scripts/latency_probe.py` times an event round trip against a deployed app. On the public
  gallery from Singapore, indah adds a few milliseconds, a hop to Fly about 16 ms, and the
  Cloudflare path 100 to 200 ms per interaction, which is why checks run in the process rather
  than calling an outside service per event.

### Changed

- A link in `Text(markdown=True)` that points within the site (`/path`, `#anchor`, `./x`, `../x`)
  now opens in the same tab; links to other sites (`http(s)`, `mailto`) still open in a new tab.
- `POST /api/event` requires `Content-Type: application/json` (`415` otherwise, before the body
  is read), so a cross-site "simple" request cannot reach the handler.
- An event with no session id is `400`, unless the app is one explicit shared `Session`
  (`create_app(session=)`). Nothing falls back to a shared `default` session any more.
- The public gallery no longer trusts a client-supplied `X-Forwarded-For` for rate limiting; it
  uses Fly's `Fly-Client-IP`, else the socket peer. Its three routes now have a bucket each
  rather than sharing one. In core, the client address is the socket peer, or the forwarded
  address from a trusted proxy.
- `authlib`, `itsdangerous` and `cryptography` joined the `dev` extra for the recipe's test.
  They are not dependencies of indah.

### Fixed

- `MultiSelect` is now a list of checkboxes (a labelled group, operable with the keyboard)
  instead of a native `<select multiple>`. The wire format and events are unchanged, so
  `protocol_version` stays 1.
- `Text(size="body")`: plain `Text` is a large readout by design, which made status lines and
  notes look like headings. `size="body"` renders normal body text with newlines kept; the
  default is unchanged. It is an additive optional prop (`protocol_version` stays 1). Plain text
  still shows backticks literally: use `markdown=True` for markup.
- `UploadedFile.text()` takes `errors=` (`"strict"` by default, as before), so a file that is not
  clean UTF-8 can be read with `"replace"` or `"ignore"` instead of raising.
- The "only one Router per session" error now explains the limit and what to do instead.
- A custom component's nested `on` now round-trips. `register_component` built its event map from
  the top-level spec only, so an `input` inside a `children` tree changed nothing on the server.
- A render spec takes `"literal"` for fixed text, so a `List` row button reads `"Remove"` without a
  `"Remove"` field on every item (`text` still names a prop or item field). The spec field is
  additive and `protocol_version` stays 1.
- `Row(align=...)` is honoured for buttons and badges: with any `align` other than the default
  `"stretch"` they size to their content instead of growing to share the row (a Badge beside two
  Buttons no longer stretches). The default row is unchanged.
- `Theme(radius=)` now reaches buttons and badges, which were always pill-shaped. They use a new
  `--radius-control` token that defaults to `--radius-pill`, so apps without a theme look as before.

### Known limitations

- A session can have only one `Router`, because the address bar is one path per tab. A second
  one raises an error that says so and what to use instead (`Tabs`, or a `Signal`); a Router
  cannot be demonstrated inside a page of another routed app. Nested routers are not planned.
- Sessions are in memory. With more than one process, use sticky sessions at the gateway. There
  is no external session store.
- `trusted_proxies` is tested with simulated headers; it has not yet been checked against the
  real Cloudflare and Fly path.
- A role revoked mid-session stops actions at once, but components already sent stay on screen
  until the session is rebuilt; a role added shows its components after a rebuild.
- A `Map` with a custom tile host built after the first page load is allowed under a strict CSP
  from the next load. Declare it with `csp_media_hosts=` to avoid that.
- Limits are per process; several replicas multiply them.

### Upgrading from 0.3.x

No code changes are needed unless your code or a script posts events by hand:

1. `POST /api/event` must send `Content-Type: application/json`. Anything else is now `415`.
2. A `POST /api/event` with no `sid` is now `400` for an app built with `session_factory=` (the
   shell always sends one). An app built with `session=` still accepts it. Tests that post
   events directly should pass a `sid`, and open the stream with the same `?sid=`.
3. If you copied the gallery's rate-limit or security-header middleware, import
   `RateLimitMiddleware` and `SecurityHeadersMiddleware` from `indah.hardening` instead.

Two things look different without any code change: `MultiSelect` is now a list of checkboxes
(same value, same events), and an app that sets `Theme(radius=)` now gets that radius on its
buttons and badges too (they were always pill-shaped). Neither changes the wire protocol.

To host an app for real users, follow "Host an app for real users" on the docs site. The new
options (`auth`, `secure`, `limits`, `security_headers`, `csp`, `trusted_proxies`, `audit`, `policy`)
are all off or unset by default.

## [0.3.0] - 2026-10-21

Dashboard support. This release adds what an app needs when indah lives inside a larger
service: live push to every tab, big tables, overlays, routing, editors and a documented
design system. Start with the new guide, "Build a dashboard", on the docs site.

### Added

- **Mounting.** The shell works under any mount prefix (a relative `<base href>`), and
  `create_app(spa=True)` serves the shell for deep links such as `/ui/projects/auth`.
- **`Context`.** A session factory may take a `Context`: `ctx.toast`, `ctx.path`,
  `ctx.params`, `ctx.navigate`, `ctx.latest`, `ctx.tail` and `ctx.on_close`.
- **Live push.** `Topic` (app-level channel), `Stream` (append-only, bounded list, sent as
  small `append` patches with a `trim`), and the 100 ms append coalescer.
- **Theming.** `Theme(light=, dark=, radius=, font=)`, a custom `logo=`, and
  `create_app(density="comfortable" | "compact")`. New tokens `on-primary-container` and
  `on-secondary-container`.
- **Design system.** A published "Design system" page and ADR-0031 record the token
  contract; a unit test keeps the shell, `Theme` and the page in step.
- **Table v2.** Keyed rows, typed columns (`Col`: text, mono, badge, time, number), a sticky
  header, `Stream` rows, client-side search, column toggle and follow-tail, row actions
  (`RowAction`), multi-select (`checked=`), `density=`, a remote mode (`remote=` with a
  `TableQuery` loader, `reload_on=`, `query=`) and virtual scroll (`virtual=`), tested with
  20,000 rows. On a remote table, "N of M selected" and **Select all M** gather every
  matching row (up to 10,000).
- **Overlays and feedback.** `Modal`, `Drawer`, `Button(confirm=)`, toasts, `Badge`,
  `Switch`, a `tooltip=` prop on every component, and `Shortcuts` with a `?` help overlay.
- **Inputs.** `TextArea`, with the same typing-safe behaviour as the other inputs.
- **Panes and routing.** `SplitPane`, `MasterDetail`, `Router`, `Link` (with active state),
  route params as signals, and `not_found`.
- **Viewers.** `JsonTree` (search, collapse, copy path) and a server-side `Diff` (split or
  unified, with word-level highlights).
- **Editable lists.** `List(key=, on_item=)`: keyed rows, row events carrying the row key,
  and in-row inputs that keep focus and text while updates arrive.
- **Demos.** `make demo-review` serves every semula demo behind one index page; the single
  demos are `make demo-semula`, `demo-pending`, `demo-entries`, `demo-routes` and
  `demo-editor`.

### Changed

- `POST /api/event` bodies are capped (`create_app(max_event_bytes=)`, default 1 MiB); a
  larger one is rejected with `413`. A text area holding a very large document may need a
  higher cap.
- A rich `Table` now draws row separators only (no vertical cell lines), and its sticky
  header is opaque with a drawn bottom edge. Search boxes are rounded like other inputs.
- The tonal button and the info badge take their text colour from the new `on-*-container`
  roles, so it shifts slightly.
- The default Bunga logo no longer follows an app theme's `primary`; it keeps its brand
  colours. Use `logo=` for your own mark.
- Tooltips open at the pointer (on keyboard focus: under the control), flip above near the
  bottom edge and stay inside the window.

### Fixed

- After a server restart, an open tab is sent a fresh `init` instead of staying on a stale
  tree, and it reopens on the page it is on now rather than the one it started on.
- `LaunchHandle.stop()` now ends the server even while a browser tab holds an SSE stream
  open.

### Known limitations

- Every `Router` page runs its reactive code even when it is not showing, with empty
  params. Read params with `ctx.params.value.get(...)`, never `[...]`. Do not put
  role-restricted content in a page: hidden pages are in the snapshot.
- `Table(follow=True)` is not available with `remote=` and raises `ValueError`.
- A keyed `List` takes a signal or a callable, not a `Stream`.
- `Modal` has no position option, and `Button` has no disabled state.
- indah keeps sessions in memory and does not authenticate users. Authentication,
  authorization and rate limiting belong in the app that mounts it.

### Upgrading from 0.2.x

No code changes are required for an app that worked on 0.2.2. Check three things:

1. If you POST very large values (for example a big `TextArea`), raise
   `max_event_bytes`.
2. If you override colours with CSS of your own, check the tonal button and the info badge.
3. If you use `Theme`, you may now set `on-primary-container` and `on-secondary-container`;
   set them whenever you override the matching `*-container` role.

[0.4.0]: https://github.com/leejianrong/indah/releases/tag/v0.4.0
[0.3.0]: https://github.com/leejianrong/indah/releases/tag/v0.3.0
