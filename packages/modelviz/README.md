# indah-modelviz

Model visualisations for [indah](https://github.com/leejianrong/indah) that need a browser-side
renderer, shipped as a separate distribution so the core wheel stays small (ADR-0056).

```python
import indah
import indah_modelviz

indah_modelviz.register()  # once, before building the app
rows = [{"name": "conv1", "kind": "conv", "c": 8, "h": 28, "w": 28}]
view = indah_modelviz.LayerStack(rows, on_select=print)
```

`LayerStack` draws each layer as an oblique slab on a canvas: the front face is the spatial size
(width and height, log scaled), the depth is the channel count, and the colour is the layer type
(`input`, `conv`, `pool`, `features`, `dense`, `norm`, `other`). Click a slab, or focus the canvas and
use the arrow keys, Home and End; the choice is written to `selected` and passed to `on_select`. A
collapsible list of the same layers is the text alternative. A trace feeds it directly:

```python
from indah.modelviz import trace

slabs = indah_modelviz.slabs_from_trace(trace(model, x))  # types guessed from layer names
```

`LayerStack(..., sweep=True)` (and `TraceStack`, by default) adds a Play button, a scrubber and a
speed. The sweep runs in the browser from the data it already has: it sends nothing to the server
while it plays, and with `prefers-reduced-motion` Play jumps to the end while the scrubber still steps
through the layers.

It depends on `indah` and on nothing else. It never imports torch; the data comes from
`indah.modelviz` (`trace`, `inspect_model`), which duck-types the user's own torch.

The browser module is one same-origin ES file served through indah's component bridge
(`register_component(module=...)`, at most 1 MB), so it runs under `csp="strict"` with no policy
change. Treat the module as public: it holds no secret and reads only the props it is given.
