"""AttentionMap and AttentionArcs, built from Heatmap and Graph (ADR-0056, IND-311, IND-312)."""

from __future__ import annotations

from typing import Any

from .attn import _follow, attention_is_causal, attention_links


def AttentionMap(attn: Any, *, layer: int = 0, head: int = 0, token: int = 0) -> Any:
    """Attention of one head as a heatmap, with pickers and a table.

    ``attn`` is an ``AttentionTrace`` or a ``Signal`` of one (a new input updates the view in
    place; the rows then carry no token labels, because a heatmap's labels are fixed when it is
    built, so read the tokens from the summary and the table). Each column is a query token and
    each row a token it may attend to (rows are labelled with the tokens for a fixed trace of at
    most 64 tokens), so a column shows where that token looks. Sliders choose the layer, the head
    and the query token (whose column is outlined); a table lists the tokens it attends to most,
    with their weights, for anyone who cannot read the colours. A decoder's causal mask is noted
    in the text. Labels are escaped as data, never as markup."""
    from .. import components as c
    from ..reactive import Signal, computed

    current = _follow(attn)
    first = current()
    layer_sig = Signal(max(0, min(layer, len(first.layers) - 1)))
    head_sig = Signal(max(0, head))
    token_sig = Signal(max(0, min(token, len(first.tokens) - 1)))

    def at_layer() -> int:
        return max(0, min(int(layer_sig.value), len(current().layers) - 1))

    def at_head() -> int:
        return max(0, min(int(head_sig.value), current().layers[at_layer()]["heads"] - 1))

    def at_token() -> int:
        return max(0, min(int(token_sig.value), len(current().tokens) - 1))

    matrix = computed(lambda: current().matrix(at_layer(), at_head()))

    def z() -> list[list[float]]:
        m = matrix.value  # m[i][j]: token i attends to j -> column i (x), row j (y)
        n = len(m)
        return [[round(m[i][j] / 255, 3) for j in range(n)] for i in range(n)]

    def links() -> list[dict[str, Any]]:
        return attention_links(current().tokens, matrix.value, at_token())

    def summary() -> str:
        found = links()
        causal = (
            " Causal: a token sees only the ones before it."
            if attention_is_causal(matrix.value)
            else ""
        )
        look = ", ".join(f"{x['token']} ({x['weight']:.2f})" for x in found[:3]) or "nothing"
        name = current().layers[at_layer()]["name"]
        heads = current().layers[at_layer()]["heads"]
        return (
            f"{name[:1].upper()}{name[1:]}, head {at_head()} of {heads}. "
            f"Token {at_token()} ({current().tokens[at_token()]}) looks most at {look}.{causal}"
        )

    def mark() -> int:
        found = links()
        return found[0]["position"] if found else -1

    fixed = not isinstance(attn, Signal)
    return c.Column(
        [
            c.Heatmap(
                z,
                colormap="magma",
                zmin=0,
                zmax=1,
                origin="top",
                height=360,
                title="Attention",
                x_label="query token",
                y_label="attended token",
                row_labels=first.tokens if fixed and len(first.tokens) <= 64 else None,
                mark_x=at_token,
                mark_y=mark,
            ),
            c.Slider(
                layer_sig, min=0, max=lambda: len(current().layers) - 1, step=1, label="Layer"
            ),
            c.Slider(
                head_sig,
                min=0,
                max=lambda: current().layers[at_layer()]["heads"] - 1,
                step=1,
                label="Head",
            ),
            c.Slider(
                token_sig, min=0, max=lambda: len(current().tokens) - 1, step=1, label="Query token"
            ),
            c.Text(computed(summary), variant="label"),
            c.DataFrame(links, label="Strongest links"),
        ]
    )


# ---- AttentionArcs: the bertviz head view, built from Graph (ADR-0056, IND-312) ----------------

ARC_MIN_WEIGHT = 0.04
ARC_PER_QUERY = 4
ARC_Y_GAP = 24
ARC_X_GAP = 240


def attention_arcs(
    tokens: list[str], matrix: list[list[int]], per_query: int = ARC_PER_QUERY
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``(nodes, edges)`` for ``Graph(layout="given")``: the query tokens in a left column, the
    tokens they attend to in a right column, and a line per strong link whose width and opacity
    follow the weight. Each query keeps its ``per_query`` strongest links above 4 percent. Ids are
    ``q<i>``, ``k<j>`` and ``a<i>_<j>``."""
    n = len(tokens)
    top = -(n - 1) * ARC_Y_GAP / 2
    nodes = [
        {"id": f"{side}{i}", "label": tokens[i], "size": 6, "color": colour,
         "x": x, "y": top + i * ARC_Y_GAP, "group": "query" if side == "q" else "attended"}
        for side, x, colour in (("q", 0, "#4f46e5"), ("k", ARC_X_GAP, "#6b7280"))
        for i in range(n)
    ]  # fmt: skip
    edges = []
    for i, row in enumerate(matrix):
        for j in sorted(sorted(range(n), key=lambda j: (-row[j], j))[:per_query]):
            weight = row[j] / 255
            if weight < ARC_MIN_WEIGHT:
                continue
            edges.append(
                {
                    "id": f"a{i}_{j}",
                    "source": f"q{i}",
                    "target": f"k{j}",
                    "color": "#4f46e5",
                    "width": round(0.5 + 3.5 * weight, 2),
                    "opacity": round(0.15 + 0.8 * weight, 2),
                }
            )
    return nodes, edges


def AttentionArcs(attn: Any, *, layer: int = 0, head: int = 0, height: int = 0) -> Any:
    """Token-to-token attention as lines between two columns of tokens (the head view of bertviz).

    ``attn`` is an ``AttentionTrace`` or a ``Signal`` of one. Click a token on the left to keep
    only the lines from it, or one on the right to keep only the lines into it. Sliders choose the
    layer and head. Built from ``Graph``, so it needs no extra script and follows the app's
    theme; the table in ``AttentionMap`` is the text alternative. ``height`` defaults to fit the
    tokens of the first trace."""
    from .. import components as c
    from ..reactive import Signal, computed

    current = _follow(attn)
    first = current()
    layer_sig = Signal(max(0, min(layer, len(first.layers) - 1)))
    head_sig = Signal(max(0, head))
    picked = Signal(None)  # a node id once a token is clicked

    def at_layer() -> int:
        return max(0, min(int(layer_sig.value), len(current().layers) - 1))

    def at_head() -> int:
        return max(0, min(int(head_sig.value), current().layers[at_layer()]["heads"] - 1))

    built = computed(
        lambda: attention_arcs(current().tokens, current().matrix(at_layer(), at_head()))
    )

    class Pick:
        """The clicked node, or None when a new trace no longer has it (Graph refuses stale ids)."""

        @property
        def value(self) -> str | None:
            who = picked.value
            return who if who in {n["id"] for n in built.value[0]} else None

        def set(self, node: str | None) -> None:
            picked.set(node)

    pick = Pick()

    def highlight() -> dict[str, list[str]] | None:
        who = pick.value
        if not isinstance(who, str) or who[:1] not in ("q", "k"):
            return None
        want = (lambda e: e["source"] == who) if who[0] == "q" else (lambda e: e["target"] == who)
        edges = [e for e in built.value[1] if want(e)]
        ends = {who} | {e["source"] for e in edges} | {e["target"] for e in edges}
        return {"nodes": sorted(ends), "edges": [e["id"] for e in edges]}

    return c.Column(
        [
            c.Graph(
                lambda: built.value[0],
                lambda: built.value[1],
                layout="given",
                directed=False,
                update="keep",
                legend=False,
                height=height or max(200, len(first.tokens) * ARC_Y_GAP + 60),
                selected=pick,
                highlight=highlight,
                label="Attention between tokens",
            ),
            c.Slider(
                layer_sig, min=0, max=lambda: len(current().layers) - 1, step=1, label="Layer"
            ),
            c.Slider(
                head_sig,
                min=0,
                max=lambda: current().layers[at_layer()]["heads"] - 1,
                step=1,
                label="Head",
            ),
        ]
    )
