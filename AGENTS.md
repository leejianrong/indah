# AGENTS.md

## What

indah is a Python UI framework for ephemeral cloud notebooks (Colab, Runpod):
reactive, single-port, no Node required at install or runtime.

Status: early development, MVP feature-complete. Slices 1-4 are implemented:
single-port ASGI app + SSE/POST transport (ADR-0002), the reactive core
(signals/computeds/effects, ADR-0003), a pre-built Svelte shell (ADR-0004), async
handlers + LLM token streaming (ADR-0011), the starter component set (Text, Button,
Slider, TextInput, Select, Image, Plot, DataFrame, StreamText, Column), and a
`register_component()` seam for custom components (ADR-0012). The JSON protocol is
documented as a versioned public contract (`docs/protocol.md`, ADR-0005). Post-MVP
slices are also in: per-session state (ADR-0010), layout and data-driven lists, media
upload, hybrid charting, the Studio design system, a Zensical docs site (ADR-0007) and a
public demo gallery. The **semula requests** (enhancements for the semula dashboard) are done and ship as 0.4.0: mount-safe
shell, `Context`, app theme, `Topic`/`Stream`, Table v2, overlays, routing, editors, `CodeEditor`, and
the hosted layer: identity and signed sessions (`auth.py`, ADR-0033), trusted proxies and audit
(ADR-0034), authz (`authz.py`, ADR-0035), `SecretReveal` and ephemeral props (ADR-0036), hardening
(`hardening.py`, ADR-0037) and CSP (`csp.py`, ADR-0038). All of it is off by default. The plan is
`docs/SEMULA-REQUESTS-PLAN.md`; progress is board IND (label `semula`). The user guide for hosting is
`website/docs/hosting.md`. The whole e2e suite runs under `csp="strict"` (`tests/e2e/conftest.py`) and
fails on any CSP violation.
Trust the code over any doc where they disagree, and fix the doc.

Layout:

- `src/indah/` package (src layout, hatchling build); the built shell is bundled
  at `src/indah/static/index.html`
- `frontend/` Svelte source for the shell (build-time only; not shipped, not
  needed to install or run indah)
- `examples/demo.ipynb` the notebook demo, `examples/starter_components.py` a
  ~20-line app, `examples/chatbot.py` + `examples/chatbot_colab.ipynb` the
  flagship "real LLM in Colab" chatbot (transformers is the user's dep, not
  indah's); `examples/semula_log.py` the semula-shaped live request log (the requests behind
  these demos are in `docs/SEMULA-REQUESTS-PLAN.md`),
  `examples/semula_pending.py`, `semula_entries.py`, `semula_routes.py`, `semula_editor.py`,
  `semula_hosted.py` (two users, three roles, token screen, hardening on), `semula_showcase.py`: the
  full apps, each runnable alone and mounted in the Studio;
  `examples/webcam_detect.py` the Tier 1 live webcam demo and `examples/mic_transcribe.py` the live microphone
  transcription demo (opt-in `live=True`, `indah[live]`, ADR-0045), `examples/video_detect.py` stepped video
  detection (Tier 0);
  `examples/oidc_login.py` the OIDC login recipe (authlib in the parent app; no indah dependency);
  `examples/studio/` the **indah Studio** (`make demo`): one app showing every feature, a page per
  feature with its source, plus the full apps and a playground (read `docs/STUDIO.md`; a new public
  name needs a page, enforced by `tests/unit/test_studio_coverage.py`);
  `docs/DEV-DOCKER.md` the Docker/Traefik flow
- `packages/modelviz` the separate distribution `indah-modelviz` (browser-side model views through the
  component bridge; depends on `indah` only, own CI job; ADR-0056)
- `tests/unit`, `tests/integration` (fast layer, no infra), `tests/e2e` (heavy)
- `docs/` PLAN, SLICES, QUESTIONS, RELEASING, `protocol.md` (the public wire
  contract), and `docs/adr/` for decisions (engineering docs, not the published site)
- `website/` the user-facing docs site (Zensical -> GitHub Pages, ADR-0007); its
  own `docs/` source tree, separate from the engineering `docs/` above
- `.github/workflows/` CI, docs (Pages), and PyPI publish

## Why

Streamlit reruns the whole script per interaction; Gradio is layout-rigid; Reflex
needs a Node build step that fails inside transient cloud containers. indah fills
that gap. The load-bearing decisions are in `docs/adr/` (read 0002 on transport
and 0003 on the reactive model before touching those areas).

## How

Toolchain is `uv` (not plain pip/venv). Common commands (see `make help`):

- Setup: `uv sync --extra dev`
- Try the demo: `make demo` (the Studio; prints a URL; binds the first free port from 8000);
  `make demo-notebook` (inline in JupyterLab); `make demo-docker` (Docker, free
  port); `make demo-traefik` (Docker via a machine-wide Traefik at indah.localhost)
- Fast gate (run before pushing): `make check` (ruff + `pytest -m "unit or integration"`)
- Full tests: `uv run pytest`
- Rebuild the Svelte shell after editing `frontend/`: `make frontend` (needs Node;
  commit the regenerated `src/indah/static/index.html` or CI's stale check fails)
- Docs site: `make docs` (build) / `make docs-serve` (preview); needs `--extra docs`
  (Zensical). CI build-checks it on every PR and deploys to Pages on merge.
- Build the wheel: `uv build`
- Install the pre-push hook once: `make hooks`

Conventions:

- Branch per slice off fresh `main`; land via PR with green CI; no direct pushes to `main`.
- Every bug or flake gets a failing test first, then the fix.
- Tests are marked `unit` / `integration` / `e2e`; keep infra-free tests out of the `e2e` mark.
- Never commit secrets or a PyPI token. Releasing is documented in `docs/RELEASING.md`.
- User-facing text (README, package description, release notes) uses hyphens, not em-dashes.
