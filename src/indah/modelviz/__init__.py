"""Model visualisation data (ADR-0055, IND-293).

``ModelInfo`` is a plain-data description of a neural network: a tree of modules with
parameter counts and shapes. It never imports torch, so everything built on it runs and
is tested without torch, and in Pyodide. Only the reader added later (``inspect_model``)
touches a live model.

``ModelInfo.from_json`` is the one file-shaped input. It parses JSON (never pickle),
checks the schema and enforces hard limits, raising ``ValueError`` like ``parse_svg``.
"""

from __future__ import annotations

from .attn import (  # noqa: F401
    ATTN_FORMAT,
    ATTN_LINKS,
    ATTN_MAX_HEADS,
    ATTN_MAX_LAYERS,
    ATTN_MAX_TOKENS,
    ATTN_TOKEN_CHARS,
    AttentionTrace,
    _attn_reduce,
    _collect_hf,
    _collect_mha,
    _follow,
    aattention,
    attention,
    attention_is_causal,
    attention_links,
    softmax_attention,
)
from .attn_views import (  # noqa: F401
    ARC_MIN_WEIGHT,
    ARC_PER_QUERY,
    ARC_X_GAP,
    ARC_Y_GAP,
    AttentionArcs,
    AttentionMap,
    attention_arcs,
)
from .featuremaps import (  # noqa: F401
    FeatureMaps,
    _map_layers,
    channel_png,
    layer_stats,
)
from .graph import (  # noqa: F401
    FLOW_SKIP_SPAN,
    ROOT_ID,
    ModelView,
    _dims,
    _flow_graph,
    _id,
    _short,
    _subtree,
    _visible,
    describe,
    model_graph,
)
from .info import (  # noqa: F401
    _OPTIONAL,
    _REQUIRED,
    FLOW_OPS,
    FORMAT,
    MAX_DEPTH,
    MAX_DIMS,
    MAX_FLOW_EDGES,
    MAX_FLOW_NODES,
    MAX_JSON_BYTES,
    MAX_MODULES,
    MAX_NAME_CHARS,
    MAX_SHAPES,
    VERSION,
    ModelInfo,
    _bad,
    _check_flow,
    _check_node,
    _count,
    _fx_flow,
    _node,
    _read,
    _shape,
    _shapes,
    _text,
    _trace_shapes,
    _validate,
    inspect_model,
)
from .mlp import (  # noqa: F401
    MLP_LABEL_MAX,
    MLP_X_GAP,
    MLP_Y_GAP,
    MLPView,
    _ramp,
    _unit,
    mlp_graph,
    mlp_stages,
)
from .png import (  # noqa: F401
    _PNG_SIGNATURE,
    PNG_MAX_SIDE,
    TileUrls,
    _chunk,
    auto_scale,
    layer_png,
    mosaic,
    png_gray,
)
from .svg import (  # noqa: F401
    _FIXED,
    SVG_MAX_DEPTH,
    SVG_MAX_NODES,
    _clip,
    _last_out,
    model_svg,
)
from .tracing import (  # noqa: F401
    TRACE_FORMAT,
    TRACE_MAX_CHANNELS,
    TRACE_MAX_JSON_BYTES,
    TRACE_MAX_LAYERS,
    TRACE_MAX_SIDE,
    TRACE_MAX_VALUES,
    TRACE_QUEUE_SECONDS,
    TRACE_VERSION,
    Trace,
    TraceBusy,
    _evenly,
    _finite,
    _first_shape,
    _reduce,
    _run_limited,
    _trace_slots,
    atrace,
    set_trace_limit,
    trace,
)
from .training import (  # noqa: F401
    PROBE_MAX_BINS,
    PROBE_MAX_EVERY,
    PROBE_MAX_HISTS,
    PROBE_MAX_LAYERS,
    PROBE_MAX_STEPS,
    HistogramView,
    TrainingProbe,
    TrainingView,
    _bin_edges,
    _ceiling,
    _grad_norm,
    _log10,
    _summarise,
    _to_host,
)
