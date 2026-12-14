"""Model visualisation data (ADR-0055, IND-293).

``ModelInfo`` is a plain-data description of a neural network: a tree of modules with
parameter counts and shapes. It never imports torch, so everything built on it runs and
is tested without torch, and in Pyodide. Only the reader added later (``inspect_model``)
touches a live model.

``ModelInfo.from_json`` is the one file-shaped input. It parses JSON (never pickle),
checks the schema and enforces hard limits, raising ``ValueError`` like ``parse_svg``.
"""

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


class ModelInfo:
    """A validated tree of modules. ``root`` is the plain dict tree; do not mutate it."""

    def __init__(self, root: dict[str, Any]) -> None:
        self.count = _validate(root)
        self.root = root

    def walk(self) -> Iterator[dict[str, Any]]:
        """Every module, parents before children, in declaration order."""
        stack = [self.root]
        while stack:
            node = stack.pop()
            yield node
            stack.extend(reversed(node["children"]))

    def to_json(self) -> str:
        text = json.dumps(
            {"format": FORMAT, "version": VERSION, "root": self.root}, separators=(",", ":")
        )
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
        if set(data) != {"format", "version", "root"}:
            raise ValueError("model info: unknown top-level keys")
        return cls(data["root"])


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


def inspect_model(model: Any, example_input: Any = None) -> ModelInfo:
    """Describe a live model, duck-typed; torch is imported only if ``example_input`` is given.

    The model must be a module object from your own code; never load one from a file a visitor
    sent (``torch.load`` runs arbitrary code). With ``example_input`` one forward pass runs under
    ``no_grad`` in eval mode and records each module's input and output shapes and the order in
    which modules were first called. Hooks are removed and the training flags restored afterwards.
    """
    root = _read(model)
    if example_input is not None:
        _trace_shapes(model, root, example_input)
    return ModelInfo(root)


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
