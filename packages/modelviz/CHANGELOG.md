# Changelog

## [Unreleased]

First version, not yet published (ADR-0056). Nothing is published to PyPI without the owner's say.

- `register()` adds the `layer-stack` browser module to indah's component registry.
- `LayerStack(slabs, selected=, on_select=, textures=, reached=, sweep=)`: layers as oblique slabs on a
  canvas (face from the spatial size, depth from the channels, colour from the layer type), arrows,
  a thicker outline for the selected slab, click and arrow-key selection, a collapsible list as the
  text alternative, ghost outlines for layers not yet reached, and a browser-side sweep transport
  (Play, scrubber, speed) that sends nothing while it plays and honours `prefers-reduced-motion`.
- `TraceTextures` and `TraceStack(trace)`: the chosen channel of each map layer as a real feature map on
  the slab face, with a channel slider; `trace` may be a `Signal` of traces.
- `slabs_from_trace(trace)` and `validate_slabs(slabs)`.
- Needs an indah that has `CustomComponent.session` and the per-session file fix (the release after
  0.19.0): raise the `indah>=` floor in `pyproject.toml` to that version when releasing.
