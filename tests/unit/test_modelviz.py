"""ModelInfo (IND-293, ADR-0055): a torch-free model description with limits."""

import contextlib
import copy
import json
import subprocess
import sys
import types

import pytest

from indah import modelviz
from indah.modelviz import ModelInfo


def leaf(name, type_="Linear", params=10, **extra):
    return {
        "name": name,
        "type": type_,
        "params": params,
        "trainable": params,
        "param_shapes": {"weight": [2, 5]},
        "children": [],
        **extra,
    }


def tree():
    return {
        "name": "",
        "type": "Net",
        "params": 20,
        "trainable": 20,
        "param_shapes": {},
        "children": [leaf("fc1", in_shapes=[[1, 5]], out_shapes=[[1, 2]]), leaf("fc2")],
    }


@pytest.mark.unit
def test_round_trip_and_walk_order():
    info = ModelInfo(tree())
    again = ModelInfo.from_json(info.to_json())
    assert again.root == info.root and again.count == 3
    assert [n["name"] for n in again.walk()] == ["", "fc1", "fc2"]


@pytest.mark.unit
def test_hostile_names_survive_as_text():
    t = tree()
    t["children"][0]["name"] = '<script>alert(1)</script>&"'
    assert (
        ModelInfo.from_json(ModelInfo(t).to_json()).root["children"][0]["name"]
        == '<script>alert(1)</script>&"'
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    "mutate",
    [
        lambda t: t["children"][0].update(name="x" * 201),
        lambda t: t["children"][0].update(name=5),
        lambda t: t["children"][0].update(params=-1),
        lambda t: t["children"][0].update(params=True),
        lambda t: t["children"][0].update(trainable=99),
        lambda t: t["children"][0].update(extra=1),
        lambda t: t["children"][0].pop("type"),
        lambda t: t["children"][0].update(param_shapes={"w": [1, "a"]}),
        lambda t: t["children"][0].update(param_shapes={"w": [1] * 17}),
        lambda t: t["children"][0].update(in_shapes=[[1]] * 65),
        lambda t: t["children"][0].update(children="no"),
        lambda t: t.update(children=[5]),
    ],
)
def test_schema_errors_are_value_errors(mutate):
    t = tree()
    mutate(t)
    with pytest.raises(ValueError):
        ModelInfo(t)


@pytest.mark.unit
def test_module_count_limit(monkeypatch):
    monkeypatch.setattr(modelviz, "MAX_MODULES", 3)
    ModelInfo(tree())
    t = tree()
    t["children"].append(leaf("fc3"))
    with pytest.raises(ValueError, match="modules"):
        ModelInfo(t)


@pytest.mark.unit
def test_depth_limit_and_deep_json_do_not_recurse():
    def nest(n):
        node = leaf("n")
        for _ in range(n - 1):
            node = {**leaf("n"), "children": [node]}
        return node

    ModelInfo(nest(64))
    with pytest.raises(ValueError, match="deeper"):
        ModelInfo(nest(65))
    deep = (
        '{"format":"indah.modelinfo","version":1,"root":'
        + '{"children":[' * 100_000
        + "]}" * 100_000
        + "}"
    )
    with pytest.raises(ValueError):
        ModelInfo.from_json(deep)


@pytest.mark.unit
def test_from_json_rejects_bad_documents():
    good = json.loads(ModelInfo(tree()).to_json())
    for doc in (
        "not json",
        "[]",
        json.dumps({**good, "format": "x"}),
        json.dumps({**good, "version": 2}),
        json.dumps({**good, "more": 1}),
    ):
        with pytest.raises(ValueError):
            ModelInfo.from_json(doc)
    with pytest.raises(ValueError, match="larger"):
        ModelInfo.from_json("x" * (modelviz.MAX_JSON_BYTES + 1))
    big = copy.deepcopy(good)
    big["root"]["name"] = "ok"
    assert ModelInfo.from_json(json.dumps(big).encode()).root["name"] == "ok"


@pytest.mark.unit
def test_importing_modelviz_does_not_import_torch():
    code = "import sys, indah, indah.modelviz; assert 'torch' not in sys.modules"
    subprocess.run([sys.executable, "-c", code], check=True)


class Tensor:
    def __init__(self, *shape):
        self.shape = shape


class Param(Tensor):
    def __init__(self, *shape, grad=True):
        super().__init__(*shape)
        self.requires_grad = grad

    def numel(self):
        n = 1
        for d in self.shape:
            n *= d
        return n


class Mod:
    """A tiny stand-in for torch.nn.Module: just the duck-typed surface inspect_model uses."""

    def __init__(self, params=None, children=None, out=None):
        self._params, self._children, self._out = params or {}, children or {}, out
        self._hooks, self.training = [], True
        self.calls = 0

    def named_children(self):
        return list(self._children.items())

    def named_parameters(self, recurse=True):
        yield from self._params.items()
        if recurse:
            for c in self._children.values():
                yield from c.named_parameters()

    def parameters(self, recurse=True):
        return (p for _, p in self.named_parameters(recurse))

    def modules(self):
        yield self
        for c in self._children.values():
            yield from c.modules()

    def eval(self):
        for m in self.modules():
            m.training = False

    def register_forward_hook(self, fn):
        self._hooks.append(fn)
        hooks = self._hooks

        class Handle:
            def remove(self):
                hooks.remove(fn)

        return Handle()

    def __call__(self, x):
        self.calls += 1
        out = x
        for c in self._children.values():
            out = c(out)
        out = self._out(x) if self._out else out
        for h in list(self._hooks):
            h(self, (x,), out)
        return out


def net():
    fc1 = Mod({"weight": Param(4, 3), "bias": Param(4)}, out=lambda x: Tensor(x.shape[0], 4))
    frozen = Mod({"weight": Param(2, 4, grad=False)}, out=lambda x: Tensor(x.shape[0], 2))
    return Mod(children={"fc1": fc1, "head": Mod(children={"out": frozen})})


def fake_torch(monkeypatch):
    stub = types.SimpleNamespace(no_grad=contextlib.nullcontext)
    monkeypatch.setitem(sys.modules, "torch", stub)


@pytest.mark.unit
def test_inspect_reads_tree_counts_and_shapes_without_a_forward():
    info = modelviz.inspect_model(net())
    assert [n["name"] for n in info.walk()] == ["", "fc1", "head", "head.out"]
    fc1, head = info.root["children"]
    assert (fc1["type"], fc1["params"], fc1["trainable"]) == ("Mod", 16, 16)
    assert fc1["param_shapes"] == {"weight": [4, 3], "bias": [4]}
    assert (head["params"], head["trainable"]) == (8, 0)
    assert info.root["params"] == 24 and "in_shapes" not in fc1 and "call" not in fc1


@pytest.mark.unit
def test_inspect_with_example_input_records_shapes_and_call_order(monkeypatch):
    monkeypatch.setitem(
        sys.modules, "torch", types.SimpleNamespace(no_grad=lambda: contextlib.nullcontext())
    )
    model = net()
    info = modelviz.inspect_model(model, example_input=Tensor(2, 3))
    nodes = {n["name"]: n for n in info.walk()}
    assert nodes["fc1"]["in_shapes"] == [[2, 3]] and nodes["fc1"]["out_shapes"] == [[2, 4]]
    assert nodes["head.out"]["out_shapes"] == [[2, 2]]
    assert [nodes[k]["call"] for k in ("fc1", "head.out", "head", "")] == [0, 1, 2, 3]


@pytest.mark.unit
def test_inspect_removes_hooks_and_restores_training_even_on_error(monkeypatch):
    monkeypatch.setitem(
        sys.modules, "torch", types.SimpleNamespace(no_grad=lambda: contextlib.nullcontext())
    )
    model = net()
    model._children["fc1"].training = False
    modelviz.inspect_model(model, example_input=Tensor(1, 3))
    assert all(m._hooks == [] for m in model.modules())
    assert [m.training for m in model.modules()] == [True, False, True, True]

    def boom(x):
        raise RuntimeError("bad input")

    model._children["fc1"]._out = boom
    with pytest.raises(RuntimeError):
        modelviz.inspect_model(model, example_input=Tensor(1, 3))
    assert all(m._hooks == [] for m in model.modules())
    assert [m.training for m in model.modules()] == [True, False, True, True]


@pytest.mark.unit
def test_inspect_enforces_module_limit(monkeypatch):
    monkeypatch.setattr(modelviz, "MAX_MODULES", 3)
    with pytest.raises(ValueError, match="modules"):
        modelviz.inspect_model(net())


@pytest.mark.unit
@pytest.mark.skipif(sys.version_info < (3, 11), reason="tomllib needs Python 3.11+")
def test_no_new_required_or_optional_dependencies():
    from pathlib import Path

    import tomllib

    data = tomllib.loads((Path(__file__).parents[2] / "pyproject.toml").read_text())
    extras = data["project"]["optional-dependencies"].values()
    everything = list(data["project"]["dependencies"]) + [d for ds in extras for d in ds]
    assert not [d for d in everything if d.lower().startswith("torch")]
