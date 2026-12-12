"""ModelInfo (IND-293, ADR-0055): a torch-free model description with limits."""

import copy
import json
import subprocess
import sys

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
