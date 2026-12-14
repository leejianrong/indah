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

It depends on `indah` and on nothing else. It never imports torch; the data comes from
`indah.modelviz` (`trace`, `inspect_model`), which duck-types the user's own torch.

The browser module is one same-origin ES file served through indah's component bridge
(`register_component(module=...)`, at most 1 MB), so it runs under `csp="strict"` with no policy
change. Treat the module as public: it holds no secret and reads only the props it is given.
