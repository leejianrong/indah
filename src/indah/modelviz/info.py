"""ModelInfo: a torch-free description of a network, its JSON form and its reader (ADR-0055)."""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from contextlib import nullcontext
from typing import Any

MAX_MODULES = 20_000
MAX_DEPTH = 64
MAX_NAME_CHARS = 200
MAX_JSON_BYTES = 2_000_000
MAX_SHAPES = 64  # shapes listed per module, and parameters listed per module
MAX_DIMS = 16
MAX_FLOW_NODES = 5_000
MAX_FLOW_EDGES = 20_000
FLOW_OPS = ("placeholder", "get_attr", "call_function", "call_method", "call_module", "output")
FORMAT = "indah.modelinfo"
VERSION = 1

_REQUIRED = {"name", "type", "params", "trainable", "param_shapes", "children"}
_OPTIONAL = {"in_shapes", "out_shapes", "call"}


def _bad(path: str, why: str) -> ValueError:
    return ValueError(f"model info {path}: {why}")


def _text(value: Any, path: str) -> None:
    if not isinstance(value, str):
        raise _bad(path, "must be a string")
    if len(value) > MAX_NAME_CHARS:
        raise _bad(path, f"is longer than {MAX_NAME_CHARS} characters")


def _count(value: Any, path: str) -> None:
    if type(value) is not int or value < 0:
        raise _bad(path, "must be a non-negative integer")


def _shape(value: Any, path: str) -> None:
    if not isinstance(value, list) or len(value) > MAX_DIMS:
        raise _bad(path, f"must be a list of at most {MAX_DIMS} integers")
    for d in value:
        if type(d) is not int or d < 0:
            raise _bad(path, "must hold non-negative integers")


def _check_node(node: Any, path: str) -> None:
    """Check one module's own fields (not its children)."""
    if not isinstance(node, dict):
        raise _bad(path, "must be an object")
    keys = set(node)
    if keys - _REQUIRED - _OPTIONAL:
        raise _bad(path, f"has unknown keys {sorted(keys - _REQUIRED - _OPTIONAL)}")
    if _REQUIRED - keys:
        raise _bad(path, f"is missing {sorted(_REQUIRED - keys)}")
    _text(node["name"], f"{path}.name")
    _text(node["type"], f"{path}.type")
    _count(node["params"], f"{path}.params")
    _count(node["trainable"], f"{path}.trainable")
    if node["trainable"] > node["params"]:
        raise _bad(path, "has more trainable parameters than parameters")
    shapes = node["param_shapes"]
    if not isinstance(shapes, dict) or len(shapes) > MAX_SHAPES:
        raise _bad(f"{path}.param_shapes", f"must be an object of at most {MAX_SHAPES} entries")
    for key, shape in shapes.items():
        _text(key, f"{path}.param_shapes key")
        _shape(shape, f"{path}.param_shapes.{key}")
    if "call" in keys:
        _count(node["call"], f"{path}.call")
    for field in {"in_shapes", "out_shapes"} & keys:
        listed = node[field]
        if not isinstance(listed, list) or len(listed) > MAX_SHAPES:
            raise _bad(f"{path}.{field}", f"must be a list of at most {MAX_SHAPES} shapes")
        for s in listed:
            _shape(s, f"{path}.{field}")
    if not isinstance(node["children"], list):
        raise _bad(f"{path}.children", "must be a list")


def _validate(root: Any) -> int:
    """Check the whole tree iteratively; return the module count."""
    count = 0
    stack: list[tuple[Any, int, str]] = [(root, 1, "root")]
    while stack:
        node, depth, path = stack.pop()
        count += 1
        if count > MAX_MODULES:
            raise _bad(path, f"has more than {MAX_MODULES} modules")
        if depth > MAX_DEPTH:
            raise _bad(path, f"is deeper than {MAX_DEPTH} levels")
        _check_node(node, path)
        for i, child in enumerate(node["children"]):
            stack.append((child, depth + 1, f"{path}.children[{i}]"))
    return count


def _check_flow(flow: Any) -> None:
    """The dataflow: ``{"nodes": [{"op", "name", "target"}], "edges": [[from, to], ...]}``."""
    if not isinstance(flow, dict) or set(flow) != {"nodes", "edges"}:
        raise _bad("flow", "must be an object with nodes and edges")
    nodes, edges = flow["nodes"], flow["edges"]
    if not isinstance(nodes, list) or len(nodes) > MAX_FLOW_NODES:
        raise _bad("flow.nodes", f"must be a list of at most {MAX_FLOW_NODES}")
    if not isinstance(edges, list) or len(edges) > MAX_FLOW_EDGES:
        raise _bad("flow.edges", f"must be a list of at most {MAX_FLOW_EDGES}")
    for i, node in enumerate(nodes):
        if not isinstance(node, dict) or set(node) != {"op", "name", "target"}:
            raise _bad(f"flow.nodes[{i}]", "must be {op, name, target}")
        if node["op"] not in FLOW_OPS:
            raise _bad(f"flow.nodes[{i}].op", f"must be one of {FLOW_OPS}")
        _text(node["name"], f"flow.nodes[{i}].name")
        _text(node["target"], f"flow.nodes[{i}].target")
    for i, edge in enumerate(edges):
        ok = isinstance(edge, list) and len(edge) == 2
        if not ok or any(type(v) is not int or not 0 <= v < len(nodes) for v in edge):
            raise _bad(f"flow.edges[{i}]", "must be two node indexes")


class ModelInfo:
    """A validated tree of modules. ``root`` is the plain dict tree; do not mutate it.

    ``flow`` is the optional dataflow (``inspect_model(..., graph="fx")``): the operations the
    model performs and which result feeds which, so a skip connection is an edge that jumps over
    layers. When it could not be built, ``flow_note`` says why and the tree is all there is."""

    def __init__(
        self, root: dict[str, Any], flow: dict[str, Any] | None = None, flow_note: str = ""
    ) -> None:
        self.count = _validate(root)
        if flow is not None:
            _check_flow(flow)
        _text(flow_note, "flow_note")
        self.root = root
        self.flow = flow
        self.flow_note = flow_note

    def walk(self) -> Iterator[dict[str, Any]]:
        """Every module, parents before children, in declaration order."""
        stack = [self.root]
        while stack:
            node = stack.pop()
            yield node
            stack.extend(reversed(node["children"]))

    def to_json(self) -> str:
        doc: dict[str, Any] = {"format": FORMAT, "version": VERSION, "root": self.root}
        if self.flow is not None:
            doc["flow"] = self.flow
        if self.flow_note:
            doc["flow_note"] = self.flow_note
        text = json.dumps(doc, separators=(",", ":"))
        if len(text.encode()) > MAX_JSON_BYTES:
            raise ValueError(f"model info is larger than {MAX_JSON_BYTES} bytes")
        return text

    @classmethod
    def from_json(cls, text: str | bytes) -> ModelInfo:
        raw = text if isinstance(text, bytes) else text.encode()
        if len(raw) > MAX_JSON_BYTES:
            raise ValueError(f"model info is larger than {MAX_JSON_BYTES} bytes")
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError) as e:
            raise ValueError(f"model info is not valid JSON: {e.__class__.__name__}") from None
        if not isinstance(data, dict) or data.get("format") != FORMAT:
            raise ValueError(f"model info: not an {FORMAT} document")
        if data.get("version") != VERSION:
            raise ValueError(f"model info: unsupported version {data.get('version')!r}")
        if set(data) - {"format", "version", "root", "flow", "flow_note"} or "root" not in data:
            raise ValueError("model info: unknown top-level keys")
        return cls(data["root"], data.get("flow"), data.get("flow_note", ""))


def _shapes(value: Any) -> list[list[int]]:
    """Shapes of the tensors in a hook argument or output (duck-typed on ``.shape``)."""
    if isinstance(value, (list, tuple)):
        found: list[list[int]] = []
        for item in value:
            found.extend(_shapes(item))
        return found[:MAX_SHAPES]
    shape = getattr(value, "shape", None)
    try:
        dims = [int(d) for d in shape]  # type: ignore[union-attr]
    except TypeError:
        return []
    return [dims] if len(dims) <= MAX_DIMS else []


def _read(model: Any) -> dict[str, Any]:
    """The module tree of ``model`` as ModelInfo nodes, without shapes. Iterative."""
    root = _node(model, "")
    seen = 1
    stack = [(model, root)]
    while stack:
        module, node = stack.pop()
        for child_name, child in module.named_children():
            seen += 1
            if seen > MAX_MODULES:
                raise ValueError(f"model has more than {MAX_MODULES} modules")
            path = f"{node['name']}.{child_name}" if node["name"] else str(child_name)
            sub = _node(child, path)
            node["children"].append(sub)
            stack.append((child, sub))
    return root


def _node(module: Any, path: str) -> dict[str, Any]:
    params = list(module.parameters())
    return {
        "name": path,
        "type": type(module).__name__,
        "params": sum(int(p.numel()) for p in params),
        "trainable": sum(int(p.numel()) for p in params if p.requires_grad),
        "param_shapes": {
            str(n): [int(d) for d in p.shape] for n, p in module.named_parameters(recurse=False)
        },
        "children": [],
    }


def inspect_model(model: Any, example_input: Any = None, *, graph: str = "modules") -> ModelInfo:
    """Describe a live model, duck-typed; torch is imported only if it is needed.

    The model must be a module object from your own code; never load one from a file a visitor
    sent (``torch.load`` runs arbitrary code). With ``example_input`` one forward pass runs under
    ``no_grad`` in eval mode and records each module's input and output shapes and the order in
    which modules were first called. Hooks are removed and the training flags restored afterwards.

    ``graph="fx"`` also builds the dataflow with ``torch.fx.symbolic_trace``, so a skip connection
    shows as an edge that jumps over layers. Symbolic tracing runs your model's own ``forward`` on
    placeholders (no data, no weights read). Models it cannot trace (data-dependent control flow,
    most Hugging Face models without their own tracer) keep the plain tree, and ``flow_note`` says
    why.
    """
    if graph not in ("modules", "fx"):
        raise ValueError("graph must be 'modules' or 'fx'")
    root = _read(model)
    if example_input is not None:
        _trace_shapes(model, root, example_input)
    flow, note = _fx_flow(model) if graph == "fx" else (None, "")
    return ModelInfo(root, flow, note)


def _fx_flow(model: Any) -> tuple[dict[str, Any] | None, str]:
    """``(flow, "")`` from torch.fx, or ``(None, why)`` when the model cannot be traced."""
    try:
        import torch.fx as fx  # the user's own dependency; indah never installs it
    except ImportError:
        return None, "torch.fx is not available, so only the module tree is shown"
    try:
        gm = fx.symbolic_trace(model)
        nodes = list(gm.graph.nodes)
        if len(nodes) > MAX_FLOW_NODES:
            return None, f"the model has more than {MAX_FLOW_NODES} operations; showing the tree"
        index = {id(n): i for i, n in enumerate(nodes)}
        flow_nodes = [
            {
                "op": str(n.op),
                "name": str(n.name)[:MAX_NAME_CHARS],
                "target": str(getattr(n.target, "__name__", n.target))[:MAX_NAME_CHARS],
            }
            for n in nodes
        ]
        edges = [[index[id(a)], i] for i, n in enumerate(nodes) for a in n.all_input_nodes]
    except Exception as e:  # tracing runs the user's forward: any error means "cannot trace"
        why = str(e).strip().splitlines()[0][:160] if str(e).strip() else ""
        return (
            None,
            f"torch.fx could not trace this model ({type(e).__name__}: {why}); showing the tree",
        )
    if len(edges) > MAX_FLOW_EDGES:
        return None, f"the model has more than {MAX_FLOW_EDGES} connections; showing the tree"
    return {"nodes": flow_nodes, "edges": edges}, ""


def _trace_shapes(model: Any, root: dict[str, Any], example_input: Any) -> None:
    by_path: dict[str, tuple[Any, dict[str, Any]]] = {}
    stack = [(model, root)]
    while stack:
        module, node = stack.pop()
        by_path[node["name"]] = (module, node)
        kids = [c for _, c in module.named_children()]
        stack.extend(zip(kids, node["children"], strict=True))
    calls = [0]
    handles = []

    def hook_for(node: dict[str, Any]) -> Any:
        def hook(_module: Any, args: Any, output: Any) -> None:
            if "call" in node:
                return
            node["call"] = calls[0]
            calls[0] += 1
            node["in_shapes"] = _shapes(args)
            node["out_shapes"] = _shapes(output)

        return hook

    flags = [(m, m.training) for m in model.modules()]
    no_grad = sys.modules["torch"].no_grad() if "torch" in sys.modules else nullcontext()
    try:
        for module, node in by_path.values():
            handles.append(module.register_forward_hook(hook_for(node)))
        model.eval()
        with no_grad:
            model(*example_input) if isinstance(example_input, tuple) else model(example_input)
    finally:
        for h in handles:
            h.remove()
        for m, flag in flags:
            m.training = flag
