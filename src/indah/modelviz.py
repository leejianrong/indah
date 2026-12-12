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
from collections.abc import Iterator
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
_OPTIONAL = {"in_shapes", "out_shapes"}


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
    for field in _OPTIONAL & keys:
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
