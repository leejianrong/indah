"""ModelInfo (IND-293, ADR-0055): a torch-free model description with limits."""

import asyncio
import base64
import contextlib
import copy
import json
import math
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
    monkeypatch.setattr(modelviz.info, "MAX_MODULES", 3)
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
    monkeypatch.setattr(modelviz.info, "MAX_MODULES", 3)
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


def deep_info():
    """Net(features=Seq(conv, relu), head=Seq(fc, out)): 7 modules, one layer of nesting."""

    def n(name, type_="Linear", params=0, kids=(), **extra):
        return {
            "name": name,
            "type": type_,
            "params": params,
            "trainable": params,
            "param_shapes": {},
            "children": list(kids),
            **extra,
        }

    feats = n(
        "features",
        "Sequential",
        20,
        [
            n("features.0", "Conv2d", 20, call=0, out_shapes=[[1, 4, 8]], in_shapes=[[1, 3, 8]]),
            n("features.1", "ReLU", call=1, out_shapes=[[1, 4, 8]], in_shapes=[[1, 4, 8]]),
        ],
    )
    head = n(
        "head",
        "Sequential",
        12,
        [n("head.0", "Linear", 12, call=2, out_shapes=[[1, 3]], in_shapes=[[1, 4, 8]])],
    )
    return ModelInfo(n("", "Net", 32, [feats, head]))


@pytest.mark.unit
def test_model_graph_collapses_by_depth_and_expands_on_request():
    info = deep_info()
    nodes, edges = modelviz.model_graph(info, depth=1)
    ids = [x["id"] for x in nodes]
    assert ids == ["(model)", "features", "head"] and len(edges) >= 2
    assert "inside" in nodes[1]["label"] and "2 inside" in nodes[1]["label"]
    nodes2, _ = modelviz.model_graph(info, depth=1, expanded={"features"})
    assert [x["id"] for x in nodes2] == ["(model)", "features", "features.0", "features.1", "head"]
    # ids are stable: expanding keeps every earlier id
    assert set(ids) <= {x["id"] for x in nodes2}


@pytest.mark.unit
def test_model_graph_call_order_edges_follow_shapes_between_visible_nodes():
    _, edges = modelviz.model_graph(deep_info(), depth=1)
    flow = [e for e in edges if e.get("dash")]
    assert [(e["source"], e["target"]) for e in flow] == [("features", "head")]
    assert flow[0]["label"] == "1x4x8"
    _, edges3 = modelviz.model_graph(deep_info(), depth=3)
    chain = [(e["source"], e["target"]) for e in edges3 if e.get("dash")]
    assert chain == [("features.0", "features.1"), ("features.1", "head.0")]


@pytest.mark.unit
def test_model_graph_styles_and_hostile_names_build_a_real_graph():
    from indah.components import Graph

    t = json.loads(deep_info().to_json())["root"]
    t["children"][0]["name"] = '<script>"&'
    t["children"][0]["children"] = []
    t["children"][1]["trainable"] = 0
    info = ModelInfo(t)
    nodes, edges = modelviz.model_graph(info)
    Graph(nodes, edges, layout="layered", directed=True)  # raises on a bad id or edge
    assert any(x["id"] == '<script>"&' for x in nodes)
    assert [x for x in nodes if x["id"] == "head"][0]["dash"] is True
    sizes = [x["size"] for x in nodes]
    assert min(sizes) >= 5 and max(sizes) <= 17.5


@pytest.mark.unit
def test_describe_selected_module():
    text, table = modelviz.describe(deep_info(), "head.0")
    assert "12 parameters" in text and "in: 1x4x8" in text and "out: 1x3" in text
    assert modelviz.describe(deep_info(), None)[1]["rows"] == []
    assert table["columns"] == ["parameter", "shape"]


@pytest.mark.unit
def test_model_view_selecting_a_collapsed_block_expands_it():
    view = modelviz.ModelView(deep_info(), depth=1)
    assert len(view.children) == 4
    graph = view.children[0]
    before = graph._cols()["nodes"]["id"]
    assert "features.0" not in before
    graph._selected.value = "features"
    after = graph._cols()["nodes"]["id"]
    assert set(before) <= set(after) and "features.0" in after


@pytest.mark.unit
@pytest.mark.parametrize("themed", [True, False])
def test_model_svg_passes_the_svg_sanitiser_and_shows_structure(themed):
    from indah.svg import parse_svg

    text = modelviz.model_svg(deep_info(), depth=3, themed=themed)
    parse_svg(text)
    assert ("var(--" in text) is themed
    for name in ("features", "Conv2d", "head", "1x4x8"):
        assert name in text
    collapsed = modelviz.model_svg(deep_info(), depth=1)
    assert "(2 inside)" in collapsed and "Conv2d" not in collapsed


@pytest.mark.unit
def test_model_svg_escapes_hostile_names_and_respects_limits(monkeypatch):
    from indah.svg import parse_svg

    t = json.loads(deep_info().to_json())["root"]
    t["children"][0]["name"] = '<script>alert("x")</script>&'
    text = modelviz.model_svg(ModelInfo(t), depth=1)
    parse_svg(text)
    assert "<script>" not in text and "&lt;script&gt;" in text
    with pytest.raises(ValueError, match="depth"):
        modelviz.model_svg(deep_info(), depth=99)
    monkeypatch.setattr(modelviz.svg, "SVG_MAX_NODES", 2)
    with pytest.raises(ValueError, match="smaller depth"):
        modelviz.model_svg(deep_info(), depth=3)


@pytest.mark.unit
def test_model_svg_works_in_an_svg_component_and_as_a_download():
    from indah.components import Download, DownloadFile, Svg

    Svg(modelviz.model_svg(deep_info()), label="Model diagram")
    file = DownloadFile(
        modelviz.model_svg(deep_info(), themed=False).encode(), "model.svg", "image/svg+xml"
    )
    Download(file)


# ---- TrainingProbe, with the tensor maths replaced by fakes (the real maths: tests/torch) ----


class FakeParam(Param):
    def __init__(self, *shape, grad=True):
        super().__init__(*shape)
        self.grad = Tensor(*shape) if grad else None


class ProbeMod(Mod):
    """Mod plus the pieces TrainingProbe needs: named_modules, children and pre-hooks."""

    def __init__(self, params=None, children=None):
        super().__init__(params, children)
        self._pre = []

    def children(self):
        return iter(self._children.values())

    def named_modules(self, prefix=""):
        yield prefix, self
        for n, c in self._children.items():
            yield from c.named_modules(f"{prefix}.{n}" if prefix else n)

    def register_forward_pre_hook(self, fn):
        self._pre.append(fn)
        pre = self._pre

        class Handle:
            def remove(self):
                pre.remove(fn)

        return Handle()

    def parameters(self, recurse=True):
        return (p for _, p in self.named_parameters(recurse))

    def __call__(self, x):
        for h in list(self._pre):
            h(self, (x,))
        return super().__call__(x)


class Host:
    def __init__(self, values):
        self.values = values

    def tolist(self):
        return self.values


def probe_model():
    a = ProbeMod({"w": FakeParam(2, 2)})
    b = ProbeMod({"w": FakeParam(2, 2)})
    a._out = b._out = lambda x: Tensor(1, 2)
    a.detach = b.detach = None
    return ProbeMod(children={"a": a, "b": b})


@pytest.fixture
def probe_env(monkeypatch):
    """Fake torch maths: a 'summary' is a marker; the one host transfer returns known numbers."""
    transfers = []
    bins = 4
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(no_grad=contextlib.nullcontext))
    monkeypatch.setattr(modelviz.training, "_summarise", lambda torch, out, b: f"summary-{b}")
    monkeypatch.setattr(modelviz.training, "_grad_norm", lambda torch, params: "grad")

    def to_host(torch, tensors):
        transfers.append(list(tensors))
        # 2 layers: width 7 + bins values each, then two gradient norms
        return [float(i) for i in range(2 * (7 + bins))] + [0.5, 0.25]

    monkeypatch.setattr(modelviz.training, "_to_host", to_host)
    # the hook needs tensors that have .detach
    monkeypatch.setattr(Tensor, "detach", lambda self: self, raising=False)
    return transfers, bins


def run_steps(model, probe, n):
    results = []
    for i in range(n):
        model(Tensor(1, 2))
        results.append(probe.step(i, loss=1.5, lr=0.1))
    return results


@pytest.mark.unit
def test_probe_samples_every_n_with_one_transfer_per_sampled_step(probe_env):
    transfers, bins = probe_env
    model = probe_model()
    probe = modelviz.TrainingProbe(model, every=3, bins=bins)
    assert run_steps(model, probe, 7) == [True, False, False, True, False, False, True]
    assert len(transfers) == 3  # one host transfer per sampled step, never one per layer
    record = probe.topic.recent()[0]
    assert record["step"] == 0 and record["loss"] == 1.5 and record["lr"] == 0.1
    assert set(record["layers"]) == {"a", "b"}
    first = record["layers"]["a"]
    assert (first["mean"], first["dead"], first["hist"]) == (0.0, 6.0, [7.0, 8.0, 9.0, 10.0])
    assert (first["grad"], record["layers"]["b"]["grad"]) == (0.5, 0.25)


@pytest.mark.unit
def test_probe_keeps_no_tensor_and_detaches_cleanly(probe_env):
    model = probe_model()
    probe = modelviz.TrainingProbe(model, every=1, bins=4)
    run_steps(model, probe, 2)
    assert probe._pending == {}
    assert all(
        not isinstance(v, Tensor) for r in probe.topic.recent() for v in r["layers"].values()
    )
    probe.remove()
    probe.remove()  # twice is fine
    assert all(m._hooks == [] and m._pre == [] for m in model.modules())
    model(Tensor(1, 2))
    assert probe.step(9) is False


@pytest.mark.unit
def test_probe_skips_eval_passes_and_stops_at_max_steps(probe_env):
    model = probe_model()
    with modelviz.TrainingProbe(model, every=1, bins=4, max_steps=2) as probe:
        model.eval()
        model(Tensor(1, 2))
        assert probe.step(0) is False
        model.training = True
        assert run_steps(model, probe, 4) == [True, True, False, False]


@pytest.mark.unit
def test_probe_ceilings_and_layer_limits(probe_env):
    model = probe_model()
    for kwargs in (
        {"every": 0},
        {"every": 10_001},
        {"bins": 3},
        {"bins": 999},
        {"max_steps": 0},
        {"keep_hists": 501},
        {"max_layers": 1},
        {"layers": ["nope"]},
    ):
        with pytest.raises(ValueError):
            modelviz.TrainingProbe(model, **kwargs)
    only = modelviz.TrainingProbe(model, layers=["a"], every=1, bins=4)
    assert list(only._owners) == ["a"]


@pytest.mark.unit
def test_probe_publishes_from_another_thread_through_the_topic(probe_env):
    import threading

    model = probe_model()
    probe = modelviz.TrainingProbe(model, every=1, bins=4)
    model(Tensor(1, 2))
    t = threading.Thread(target=lambda: probe.step(5, loss=2.0))
    t.start()
    t.join()
    assert [r["step"] for r in probe.topic.recent()] == [5]


def record(step, layers=("a", "b"), grad=0.1):
    return {
        "step": step,
        "loss": 1.0 / (1 + step),
        "lr": 0.01,
        "bins": 4,
        "layers": {
            n: {"grad": grad * (i + 1), "dead": 0.25 * i, "std": 1.0 + i, "hist": [1, 2, 3, 4]}
            for i, n in enumerate(layers)
        },
    }


@pytest.mark.unit
def test_training_view_draws_every_record_into_charts_and_heatmaps():
    from indah.stream import Stream

    stream = Stream([record(0)])
    view = modelviz.TrainingView(stream, chart_layers=2)
    loss, lr, grads, g_map, dead, std = view.children
    assert loss._buffer == [[0, 1.0]] and lr._buffer == [[0, 0.01]]
    stream.append(record(10), record(20))
    assert [row[0] for row in loss._buffer] == [0, 10, 20]
    assert grads._buffer[1] == [10, 0.1, 0.2]  # one line per charted layer
    assert dead._buffer[1] == [0.0, 0.25] and std._buffer[0] == [1.0, 2.0]
    assert g_map._buffer[0] == [pytest.approx(-1.0), pytest.approx(math.log10(0.2))]
    stream.set([record(5)])  # a replace starts over
    assert [row[0] for row in loss._buffer] == [5]


@pytest.mark.unit
def test_training_view_bounds_steps_layers_and_needs_layers_when_empty():
    from indah.stream import Stream

    stream = Stream()
    with pytest.raises(ValueError, match="layers="):
        modelviz.TrainingView(stream)
    many = [f"l{i}" for i in range(65)]
    with pytest.raises(ValueError, match="at most 64"):
        modelviz.TrainingView(stream, layers=many)
    view = modelviz.TrainingView(stream, layers=["a", "b"], max_steps=2)
    stream.append(*[record(i) for i in range(5)])
    assert len(view.children[0]._buffer) == 2
    for kwargs in ({"max_steps": 0}, {"chart_layers": 13}):
        with pytest.raises(ValueError):
            modelviz.TrainingView(stream, layers=["a"], **kwargs)


@pytest.mark.unit
def test_training_view_tolerates_missing_layers_and_hostile_names():
    from indah.stream import Stream

    stream = Stream()
    view = modelviz.TrainingView(stream, layers=["<b>x</b>", "gone"])
    stream.append(record(0, layers=("<b>x</b>",)), {"not": "a record"})
    _, _, grads, g_map, dead, _ = view.children
    assert grads._buffer == [[0, 0.1, None]] and dead._buffer == [[0.0, None]]
    assert g_map._buffer[0][1] is None


def hist_stream(n=3):
    from indah.stream import Stream

    recs = [record(i * 10) for i in range(n)]
    for i, r in enumerate(recs):
        r["layers"]["a"].update(hist=[i, 2, 3, 4], min=0.0, max=4.0)
    return Stream(recs)


def chart_rows_of(view):
    chart = next(c for c in view.children if c.type == "chart")
    return chart.reactive_props()["data"]()


@pytest.mark.unit
def test_histogram_view_follows_the_selected_layer_and_the_timeline():
    from indah.reactive import Signal

    stream = hist_stream()
    pick = Signal("a")
    view = modelviz.HistogramView(stream, selected=pick, keep_hists=3)
    text, chart, scrub = view.children
    assert chart_rows_of(view) == [[0, 2], [1, 2], [2, 3], [3, 4]]  # newest: i=2
    assert chart.reactive_props()["xCategories"]() == ["0", "1", "2", "3"]
    scrub._value.value = 2  # two back
    assert chart_rows_of(view)[0][1] == 0
    scrub._value.value = 9  # no such record: the oldest shown, not an error
    assert chart_rows_of(view)[0][1] == 0
    pick.value = "b"
    assert "b: activations at step 0" in text._source.value
    pick.value = "elsewhere"
    assert chart_rows_of(view) == []
    stream.append(record(30))
    scrub._value.value = 0
    assert "step 30" in text._source.value


@pytest.mark.unit
def test_histogram_view_picks_its_own_layer_and_validates():
    from indah.stream import Stream

    view = modelviz.HistogramView(hist_stream())
    assert view.children[0].type == "select"
    with pytest.raises(ValueError, match="layers="):
        modelviz.HistogramView(Stream())
    with pytest.raises(ValueError):
        modelviz.HistogramView(hist_stream(), keep_hists=501)
    empty = modelviz.HistogramView(Stream(), layers=["a"])
    assert chart_rows_of(empty) == []


@pytest.mark.unit
def test_model_view_can_share_its_selection():
    from indah.reactive import Signal

    sel = Signal(None)
    view = modelviz.ModelView(deep_info(), selected=sel)
    assert view.children[0]._selected is sel


@pytest.mark.unit
def test_histogram_bin_labels_stay_unique():
    assert modelviz._bin_edges(0.0, 4.0, 4) == ["0", "1", "2", "3"]
    assert modelviz._bin_edges(1.0, 1.0, 3) == ["0: 1", "1: 1", "2: 1"]


# ---- Trace, with the tensor maths replaced by fakes (the real maths: tests/torch) ----------


class Out(Tensor):
    def detach(self):
        return self


def trace_model():
    a = ProbeMod({"w": FakeParam(2, 2)})
    b = ProbeMod({"w": FakeParam(2, 2)})
    a._out = lambda x: Out(1, 2, 2, 2)
    b._out = lambda x: Out(1, 3)
    return ProbeMod(children={"a": a, "b": b})


@pytest.fixture
def trace_env(monkeypatch):
    transfers = []
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(no_grad=contextlib.nullcontext))

    def reduce(torch, out, max_channels, max_side, max_values, weight=None):
        if len(out.shape) == 4:
            return "map", (2, 2, 2), "device-map"
        return "vector", (3,), "device-vec"

    def to_host(torch, tensors):
        transfers.append(list(tensors))
        if tensors == ["device-map"]:
            return [0.0, 1.0, 0.5, 0.25, 0, 64, 128, 255, 300, -5, 7, 9]  # 8 payload bytes
        return [0.0, 1.0, 0.5, float("nan"), 0.1, 0.2, 0.3]

    monkeypatch.setattr(modelviz.tracing, "_reduce", reduce)
    monkeypatch.setattr(modelviz.tracing, "_to_host", to_host)
    return transfers


@pytest.mark.unit
def test_trace_captures_each_leaf_once_with_one_transfer_per_layer(trace_env):
    model = trace_model()
    model.training = True
    t = modelviz.trace(model, Out(1, 3), max_channels=8)
    assert [layer["name"] for layer in t.layers] == ["a", "b"]
    assert len(trace_env) == 2  # one host transfer per layer, never one per value
    a, b = t.layers
    assert (a["kind"], a["shape"], a["min"], a["max"]) == ("map", [1, 2, 2, 2], 0.0, 1.0)
    assert t.tile_bytes(0) == bytes([0, 64, 128, 255, 255, 0, 7, 9])  # values clamped to a byte
    assert (b["kind"], b["values"], b["std"]) == ("vector", [0.1, 0.2, 0.3], 0.0)  # nan -> 0
    assert t.input_shape == [1, 3]
    assert model.training is True and all(m._hooks == [] for m in model.modules())


@pytest.mark.unit
def test_trace_removes_hooks_and_restores_training_on_error(trace_env):
    model = trace_model()
    model._children["a"].training = False
    model._children["b"]._out = lambda x: (_ for _ in ()).throw(RuntimeError("bad input"))
    with pytest.raises(RuntimeError):
        modelviz.trace(model, Out(1, 3))
    assert all(m._hooks == [] for m in model.modules())
    assert [m.training for m in model.modules()] == [True, False, True]


@pytest.mark.unit
def test_trace_uses_preprocess_and_checks_ceilings(trace_env):
    model = trace_model()
    seen = []
    t = modelviz.trace(model, "raw", preprocess=lambda raw: seen.append(raw) or Out(2, 3))
    assert seen == ["raw"] and t.input_shape == [2, 3]
    for kwargs in (
        {"max_channels": 0},
        {"max_channels": 129},
        {"max_side": 129},
        {"max_values": 0},
    ):
        with pytest.raises(ValueError):
            modelviz.trace(model, Out(1, 3), **kwargs)


def sample_trace():
    layers = [
        {
            "name": "<script>&",
            "kind": "map",
            "shape": [1, 1, 2, 2],
            "min": 0.0,
            "max": 1.0,
            "mean": 0.5,
            "std": 0.1,
            "tiles": {"c": 1, "h": 2, "w": 2, "data": "AECA/w=="},
            "values": None,
        },
        {
            "name": "fc",
            "kind": "vector",
            "shape": [1, 3],
            "min": 0.0,
            "max": 1.0,
            "mean": 0.5,
            "std": 0.1,
            "tiles": None,
            "values": [0.1, 0.2, 0.3],
        },
    ]
    return modelviz.Trace([1, 1, 2, 2], layers)


@pytest.mark.unit
def test_trace_json_round_trip_and_hostile_names():
    t = sample_trace()
    again = modelviz.Trace.from_json(t.to_json())
    assert again.layers == t.layers and again.layers[0]["name"] == "<script>&"
    assert len(again.tile_bytes(0)) == 4 and again.tile_bytes(1) == b""


@pytest.mark.unit
@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d["layers"][0].update(kind="pie"),
        lambda d: d["layers"][0].update(name="x" * 201),
        lambda d: d["layers"][0].update(min=float("inf")),
        lambda d: d["layers"][0].update(extra=1),
        lambda d: d["layers"][0]["tiles"].update(data="not base64!"),
        lambda d: d["layers"][0]["tiles"].update(data="AAAA"),  # 3 bytes, not c*h*w = 4
        lambda d: d["layers"][0]["tiles"].update(c=129),
        lambda d: d["layers"][0].update(tiles=None),
        lambda d: d["layers"][1].update(values=[0.1] * 257),
        lambda d: d["layers"][1].update(values=None),
        lambda d: d.update(version=2),
        lambda d: d.update(more=1),
        lambda d: d.update(layers="no"),
    ],
)
def test_trace_from_json_rejects_bad_documents(mutate):
    doc = json.loads(sample_trace().to_json())
    mutate(doc)
    with pytest.raises(ValueError):
        modelviz.Trace.from_json(json.dumps(doc, allow_nan=True))


@pytest.mark.unit
def test_trace_limits(monkeypatch):
    with pytest.raises(ValueError, match="larger"):
        modelviz.Trace.from_json("x" * (modelviz.TRACE_MAX_JSON_BYTES + 1))
    monkeypatch.setattr(modelviz.tracing, "TRACE_MAX_LAYERS", 1)
    with pytest.raises(ValueError, match="at most 1 layers"):
        modelviz.Trace([1], sample_trace().layers)
    assert modelviz._evenly(5, 10) == [0, 1, 2, 3, 4]
    assert modelviz._evenly(100, 4) == [0, 33, 66, 99]


@pytest.mark.unit
def test_atrace_runs_off_the_loop_one_at_a_time(monkeypatch):
    import asyncio
    import time

    monkeypatch.setattr(modelviz.tracing, "TRACE_QUEUE_SECONDS", 0.05)
    monkeypatch.setattr(
        modelviz.tracing, "trace", lambda *a, **k: time.sleep(0.3) or sample_trace()
    )
    modelviz.set_trace_limit(1)

    async def go():
        return await asyncio.gather(
            modelviz.atrace(None, None), modelviz.atrace(None, None), return_exceptions=True
        )

    results = asyncio.run(go())
    assert sum(isinstance(r, modelviz.Trace) for r in results) == 1
    assert sum(isinstance(r, modelviz.TraceBusy) for r in results) == 1
    with pytest.raises(ValueError):
        modelviz.set_trace_limit(9)
    modelviz.set_trace_limit(1)


# ---- PNG tiles -------------------------------------------------------------------------------


def decode_png(data):
    """A reference decoder for the PNGs we make: 8-bit gray, no interlace, filter 0."""
    import struct
    import zlib

    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, chunks = 8, []
    while pos < len(data):
        (n,) = struct.unpack(">I", data[pos : pos + 4])
        kind, body = data[pos + 4 : pos + 8], data[pos + 8 : pos + 8 + n]
        (crc,) = struct.unpack(">I", data[pos + 8 + n : pos + 12 + n])
        assert crc == zlib.crc32(kind + body) & 0xFFFFFFFF, kind
        chunks.append((kind, body))
        pos += 12 + n
    assert [k for k, _ in chunks] == [b"IHDR", b"IDAT", b"IEND"]
    width, height, depth, color, comp, filt, inter = struct.unpack(">IIBBBBB", chunks[0][1])
    assert (depth, color, comp, filt, inter) == (8, 0, 0, 0, 0)
    raw = zlib.decompress(chunks[1][1])
    assert len(raw) == height * (width + 1)
    rows = [raw[y * (width + 1) + 1 : (y + 1) * (width + 1)] for y in range(height)]
    assert all(raw[y * (width + 1)] == 0 for y in range(height))
    return width, height, b"".join(rows)


@pytest.mark.unit
def test_png_round_trips_through_a_reference_decoder():
    pixels = bytes(range(12))
    assert decode_png(modelviz.png_gray(4, 3, pixels)) == (4, 3, pixels)
    assert decode_png(modelviz.png_gray(1, 1, b"\xff")) == (1, 1, b"\xff")
    for bad in ((0, 1, b""), (4, 3, b"short"), (2049, 1, bytes(2049))):
        with pytest.raises(ValueError):
            modelviz.png_gray(*bad)


@pytest.mark.unit
def test_mosaic_places_each_channel_in_a_near_square_grid():
    tiles = {"c": 3, "h": 2, "w": 2}
    raw = bytes([1] * 4 + [2] * 4 + [3] * 4)
    png, layout = modelviz.mosaic(tiles, raw)
    assert (layout["cols"], layout["rows"], layout["width"], layout["height"]) == (2, 2, 5, 5)
    width, height, pixels = decode_png(png)
    assert (width, height) == (5, 5)

    def at(x, y):
        return pixels[y * width + x]

    assert (at(0, 0), at(3, 0), at(0, 3), at(3, 3)) == (1, 2, 3, 0)  # 4th cell empty
    assert at(2, 0) == 0 and at(0, 2) == 0  # the gap is black
    with pytest.raises(ValueError):
        modelviz.mosaic(tiles, b"short")
    big = {"c": 128, "h": 128, "w": 128}
    _, layout = modelviz.mosaic(big, bytes(128 * 128 * 128))
    assert layout["width"] <= modelviz.PNG_MAX_SIDE and layout["height"] <= modelviz.PNG_MAX_SIDE


@pytest.mark.unit
def test_layer_png_and_tile_urls_are_per_layer_and_cached():
    t = sample_trace()
    assert modelviz.layer_png(t, 1) is None  # a vector layer has no tiles
    with pytest.raises(IndexError):
        modelviz.layer_png(t, 5)
    served = []

    def serve(data, *, filename, media_type):
        served.append((len(data), filename, media_type))
        return f"api/file/s/{len(served)}"

    urls = modelviz.TileUrls(serve)
    assert urls.url(t, 0) == "api/file/s/1" and urls.url(t, 0) == "api/file/s/1"  # made once
    assert urls.url(t, 1) is None
    assert served[0][1:] == ("layer-0.png", "image/png")  # the hostile layer name is not a filename
    alive = [sample_trace() for _ in range(modelviz.TileUrls.KEEP + 5)]
    for other in alive:
        urls.url(other, 0)
    assert len(urls._urls) == modelviz.TileUrls.KEEP


def maps_trace():
    def layer(name, c, data, kind="map"):
        tiles = {"c": c, "h": 2, "w": 2, "data": base64.b64encode(data).decode()}
        return {
            "name": name, "kind": kind, "shape": [1, c, 2, 2], "min": -1.0, "max": 2.0,
            "mean": 0.5, "std": 0.25, "tiles": tiles, "values": None,
        }  # fmt: skip

    fc = sample_trace().layers[1]
    conv = layer("conv", 3, bytes([0] * 4 + [10, 20, 30, 40] + [255] * 4))
    relu = layer("relu", 2, bytes([5] * 4 + [0] * 4))
    return modelviz.Trace([1, 3, 2, 2], [conv, fc, relu])


@pytest.mark.unit
def test_layer_stats_counts_dead_channels():
    t = maps_trace()
    stats = modelviz.layer_stats(t, 0)
    assert stats["shape"] == "1x3x2x2" and stats["channels shown"] == 3
    assert stats["dead channels"] == pytest.approx(0.333, abs=1e-3)
    assert "dead channels" not in modelviz.layer_stats(t, 1)  # a vector layer has no channels
    png = modelviz.channel_png(t, 0, 1)
    width, height, pixels = decode_png(png)
    assert (width, height) == (2 * 16, 2 * 16) and pixels[0] == 10 and pixels[-1] == 40
    with pytest.raises(IndexError):
        modelviz.channel_png(t, 0, 3)
    assert modelviz.auto_scale(10, 10) == 16 and modelviz.auto_scale(400, 100) == 1


@pytest.mark.unit
def test_feature_maps_follow_the_selected_layer_and_clamp_the_channel():
    from indah.reactive import Signal

    t, picked = maps_trace(), Signal(None)
    view = modelviz.FeatureMaps(t, selected=picked)
    title, row, slider, table = view.children
    mosaic_img, big = row.children
    served = []
    mosaic_img.bind(
        types.SimpleNamespace(
            serve_file=lambda d, **k: served.append(k["filename"]) or "api/file/s/1"
        )
    )
    assert title._source.value == "conv: feature maps"
    assert mosaic_img.reactive_props()["src"]() == "api/file/s/1" and served == ["layer-0.png"]
    assert slider._max.value == 2
    picked.value = "relu"
    assert title._source.value == "relu: feature maps" and slider._max.value == 1
    slider._value.value = 9  # beyond the last channel: clamped, not an error
    assert big.reactive_props()["src"]().startswith("data:image/png;base64,")
    picked.value = "fc"  # not a map layer: falls back to the first one
    assert title._source.value == "conv: feature maps"
    rows = dict(table._source.value["rows"])
    assert rows["dead channels"] == pytest.approx(0.333, abs=1e-3)


@pytest.mark.unit
def test_feature_maps_without_a_map_layer_and_with_a_signal_trace():
    from indah.reactive import Signal

    only_vector = modelviz.Trace([1, 3], [sample_trace().layers[1]])
    view = modelviz.FeatureMaps(only_vector)
    assert view.children[0]._source.value.startswith("No layer")
    assert view.children[1].children[1].reactive_props()["src"]() == "data:image/png;base64,"
    sig = Signal(only_vector)
    live = modelviz.FeatureMaps(sig)
    sig.value = maps_trace()
    assert live.children[0]._source.value == "conv: feature maps"


@pytest.mark.unit
def test_feature_maps_inline_needs_no_session():
    view = modelviz.FeatureMaps(maps_trace(), inline=True)
    src = view.children[1].children[0].reactive_props()["src"]()
    assert src.startswith("data:image/png;base64,") and len(src) > 40


def mlp_trace():
    """input(4) -> fc1(3) -> relu(3) -> fc2(2); weights are the sampled matrices."""

    def vec(name, values, weights=None):
        layer = {
            "name": name, "kind": "vector", "shape": [1, len(values)], "min": -1.0, "max": 2.0,
            "mean": 0.0, "std": 1.0, "tiles": None, "values": values,
        }  # fmt: skip
        if weights is not None:
            layer["weights"] = weights
        return layer

    flat = vec("flatten", [1.0, 0.0, 2.0, 0.5])
    fc1 = vec("fc1", [-1.0, 0.5, 2.0], [[0.1, 0.2, 0.3, 0.4], [1, 0, -1, 0], [0.5, 0.5, 0.5, 0.5]])
    relu = vec("relu", [0.0, 0.5, 2.0])
    fc2 = vec("fc2", [1.0, -1.0], [[1, 0, 2], [0, -1, 0.5]])
    return modelviz.Trace([1, 4], [flat, fc1, relu, fc2])


@pytest.mark.unit
def test_mlp_stages_merge_activations_and_find_the_input():
    stages = modelviz.mlp_stages(mlp_trace())
    assert [s["name"] for s in stages] == ["flatten", "fc1", "fc2"]
    assert stages[1]["values"] == [0.0, 0.5, 2.0]  # the relu output, not the pre-activation
    assert stages[0]["weights"] is None and stages[2]["weights"] is not None


@pytest.mark.unit
def test_mlp_graph_columns_colours_and_strongest_edges():
    from indah.components import Graph

    nodes, edges, _ = modelviz.mlp_graph(mlp_trace(), max_neurons=64, k=2)
    Graph(nodes, edges, layout="given", directed=True)  # a real Graph accepts it (ids, positions)
    by_id = {n["id"]: n for n in nodes}
    assert by_id["s0n0"]["x"] == 0 and by_id["s2n0"]["x"] == 2 * modelviz.MLP_X_GAP
    assert by_id["s1n2"]["color"] != by_id["s1n0"]["color"]  # activation drives colour
    into_fc2_0 = [e for e in edges if e["target"] == "s2n0"]
    assert len(into_fc2_0) == 2  # only the k strongest of three
    assert all(e["id"].startswith("e2_") for e in into_fc2_0)
    # neuron 0 of fc2: weights [1, 0, 2] times inputs [0, .5, 2] -> strengths [0, 0, 4]
    assert [e["source"] for e in into_fc2_0][-1] == "s1n2" and into_fc2_0[-1]["color"] == "#2e6d62"
    negative = [e for e in edges if e["target"] == "s2n1"]
    assert any(e["color"] == "#b5296b" for e in negative)


@pytest.mark.unit
def test_mlp_graph_caps_neurons_and_folds_the_rest():
    nodes, _, _ = modelviz.mlp_graph(mlp_trace(), max_neurons=2)
    ids = [n["id"] for n in nodes]
    assert sum(i.startswith("s1n") for i in ids) == 2
    more = [n for n in nodes if n["id"] == "s1more"]
    assert more and more[0]["label"] == "+ 1 more"
    with pytest.raises(ValueError):
        modelviz.mlp_graph(mlp_trace(), max_neurons=0)
    with pytest.raises(ValueError, match="no fully connected"):
        modelviz.mlp_graph(modelviz.Trace([1], []))


@pytest.mark.unit
def test_mlp_graph_ids_are_stable_and_hostile_names_are_data():
    t = mlp_trace()
    t.layers[1]["name"] = "<script>"
    nodes, edges, _ = modelviz.mlp_graph(t)
    again, edges2, _ = modelviz.mlp_graph(t)
    assert [n["id"] for n in nodes] == [n["id"] for n in again]
    assert [e["id"] for e in edges] == [e["id"] for e in edges2]
    assert any(n["group"] == "<script>" for n in nodes)


@pytest.mark.unit
def test_mlp_view_slider_lights_the_chosen_layer_and_shows_its_weights():
    view = modelviz.MLPView(mlp_trace(), k=2)
    graph, slider, text, heat = view.children
    assert slider._max() == 2
    assert "fc1: 3 neurons" in text._source.value
    first = graph._highlight()
    assert all(e.startswith("e1_") for e in first["edges"])
    slider._value.value = 2
    assert all(e.startswith("e2_") for e in graph._highlight()["edges"])
    assert "fc2: 2 neurons" in text._source.value
    z = heat.reactive_props()["z"]()
    assert len(z) == 3 and len(z[0]) == 2 and z[2] == [2, 0.5]  # column-major: z[x][y]
    slider._value.value = 99  # clamped to the last layer
    assert "fc2" in text._source.value
    with pytest.raises(ValueError):
        modelviz.MLPView(modelviz.Trace([1, 4], [mlp_trace().layers[0]]))


@pytest.mark.unit
def test_mlp_view_follows_a_signal_of_traces_in_place():
    from indah.reactive import Signal

    first = mlp_trace()
    sig = Signal(first)
    view = modelviz.MLPView(sig, k=2)
    graph = view.children[0]
    before = {k: list(v) for k, v in graph._cols()["nodes"].items()}
    second = mlp_trace()
    second.layers[2]["values"] = [2.0, 0.5, 0.0]  # a different input excites different neurons
    sig.value = second
    after = graph._cols()["nodes"]
    assert after["id"] == before["id"]  # same neurons: update="keep" holds
    assert after != before  # but the colours moved with the new activations


# ---- attention (IND-310) -----------------------------------------------------------------


class FakeAttn:
    def __init__(self, heads, t):
        self.shape = (1, heads, t, t)


class AttnModel:
    """A duck-typed model: modules(), eval(), and a call returning HF-style attentions."""

    def __init__(self, layers=2, heads=2, t=3, none=False):
        self.training = True
        self._out = types.SimpleNamespace(
            attentions=None if none else tuple(FakeAttn(heads, t) for _ in range(layers))
        )

    def modules(self):
        return [self]

    def eval(self):
        self.training = False

    def __call__(self, *args, **kwargs):
        assert kwargs.get("output_attentions") is True
        return self._out


@pytest.fixture
def attn_env(monkeypatch):
    transfers = []
    monkeypatch.setitem(sys.modules, "torch", types.SimpleNamespace(no_grad=contextlib.nullcontext))
    monkeypatch.setattr(modelviz.attn, "_attn_reduce", lambda torch, w, n: ("dev", w.shape, n))

    def to_host(torch, tensors):
        transfers.append(tensors)
        _, shape, cap = tensors[0]
        heads, t = shape[1], min(shape[-1], cap)
        return [float(i % 256) for i in range(heads * t * t)]

    monkeypatch.setattr(modelviz.attn, "_to_host", to_host)
    return transfers


@pytest.mark.unit
def test_attention_hf_adapter_one_transfer_per_layer_and_restores_flags(attn_env):
    model = AttnModel(layers=2, heads=2, t=3)
    got = modelviz.attention(model, {"input_ids": 1}, tokens=["a", "b", "c"])
    assert [layer["name"] for layer in got.layers] == ["layer 0", "layer 1"]
    assert got.tokens == ["a", "b", "c"] and len(attn_env) == 2
    assert got.matrix(0, 1)[0] == [9, 10, 11]  # head 1, row 0 of the fake payload
    assert model.training is True  # restored after the eval pass
    again = modelviz.AttentionTrace.from_json(got.to_json())
    assert again.layers == got.layers and again.tokens == got.tokens


@pytest.mark.unit
def test_attention_defaults_labels_and_caps_tokens(attn_env):
    got = modelviz.attention(AttnModel(layers=1, heads=1, t=200), {"x": 1}, max_tokens=4)
    assert got.tokens == ["t0", "t1", "t2", "t3"]
    assert len(base64.b64decode(got.layers[0]["data"])) == 16
    with pytest.raises(ValueError):
        modelviz.attention(AttnModel(), {"x": 1}, max_tokens=500)


@pytest.mark.unit
def test_attention_says_what_to_do_when_the_model_returns_none(attn_env):
    with pytest.raises(ValueError, match="eager"):
        modelviz.attention(AttnModel(none=True), {"x": 1}, adapter="hf")
    with pytest.raises(ValueError, match="adapter"):
        modelviz.attention(AttnModel(), {"x": 1}, adapter="magic")
    with pytest.raises(ValueError, match="extract"):
        modelviz.attention(AttnModel(), {"x": 1}, adapter="callable")


@pytest.mark.unit
def test_attention_callable_adapter_accepts_a_stack_or_a_list(attn_env):
    class Stack:
        shape = (2, 2, 3, 3)

        def dim(self):
            return 4

        def __getitem__(self, i):
            return FakeAttn(2, 3)

    got = modelviz.attention(AttnModel(), None, extract=lambda m, x: Stack())
    assert len(got.layers) == 2 and got.layers[0]["heads"] == 2
    got = modelviz.attention(AttnModel(), None, extract=lambda m, x: [FakeAttn(1, 3)])
    assert len(got.layers) == 1


@pytest.mark.unit
def test_attention_trace_validates_hostile_documents():
    good = base64.b64encode(bytes(4)).decode()
    ok = {"name": "l", "heads": 1, "data": good}
    modelviz.AttentionTrace(["a", "b"], [ok])
    for tokens, layers in [
        ([], [ok]),
        (["a"] * 129, [ok]),
        (["a" * 41, "b"], [ok]),
        (["a", "b"], [{**ok, "heads": 0}]),
        (["a", "b"], [{**ok, "data": base64.b64encode(bytes(3)).decode()}]),
        (["a", "b"], [{**ok, "data": "!!!"}]),
        (["a", "b"], [{**ok, "extra": 1}]),
        (["a", "b"], [{"name": "l", "heads": True, "data": good}]),
    ]:
        with pytest.raises(ValueError):
            modelviz.AttentionTrace(tokens, layers)
    for text in ("[]", "{", '{"format":"x"}', "x" * (modelviz.TRACE_MAX_JSON_BYTES + 1)):
        with pytest.raises(ValueError):
            modelviz.AttentionTrace.from_json(text)
    with pytest.raises(IndexError):
        modelviz.AttentionTrace(["a", "b"], [ok]).matrix(0, 3)


@pytest.mark.unit
def test_aattention_shares_the_trace_slot(attn_env):
    async def go():
        return await modelviz.aattention(AttnModel(layers=1, heads=1, t=2), {"x": 1})

    assert len(asyncio.run(go()).layers) == 1


def sample_attention(causal=True):
    """2 layers, 2 heads, 4 tokens: head 0 looks at the previous token, head 1 at the first."""
    t = 4

    def head(rule):
        rows = []
        for i in range(t):
            row = [0] * t
            row[rule(i)] = 255
            rows.append(row)
        return rows

    def layer(name, rules):
        raw = bytes(v for rule in rules for row in head(rule) for v in row)
        return {"name": name, "heads": len(rules), "data": base64.b64encode(raw).decode()}

    prev = lambda i: max(0, i - 1)  # noqa: E731
    first = lambda i: 0  # noqa: E731
    layers = [layer("layer 0", [prev, first]), layer("layer 1", [first, prev])]
    return modelviz.AttentionTrace(["The", "cat", "sat", "down"], layers)


@pytest.mark.unit
def test_attention_links_and_causal_detection():
    m = sample_attention().matrix(0, 0)
    assert modelviz.attention_is_causal(m)
    assert not modelviz.attention_is_causal([[0, 255], [255, 0]])
    assert not modelviz.attention_is_causal([[255]])
    found = modelviz.attention_links(["The", "cat", "sat", "down"], m, 2)
    assert found == [{"rank": 1, "token": "cat", "position": 1, "weight": 1.0}]  # zeros left out
    spread = modelviz.attention_links(list("abc"), [[85, 85, 85]] * 3, 0, top=2)
    assert [x["position"] for x in spread] == [0, 1]  # ties keep position order


@pytest.mark.unit
def test_attention_map_pickers_drive_heatmap_summary_and_table():
    view = modelviz.AttentionMap(sample_attention(), token=2)
    heat, layer, head, token, text, table = view.children
    props = heat.reactive_props()
    assert props["z"]()[2][1] == 1.0  # column 2 (query "sat"), row 1 ("cat")
    assert props["markX"]() == 2 and props["markY"]() == 1
    assert "Layer 0, head 0 of 2" in text._source.value and "Causal" in text._source.value
    assert "sat" in text._source.value and "cat (1.00)" in text._source.value
    head._value.value = 1  # head 1 looks at the first token
    assert props["z"]()[2][0] == 1.0 and props["markY"]() == 0
    layer._value.value = 99  # clamped
    assert "Layer 1" in text._source.value
    token._value.value = -5
    assert props["markX"]() == 0
    rows = table.reactive_props()["data"]()
    assert rows["columns"] == ["rank", "token", "position", "weight"]
    assert rows["rows"] == [[1, "The", 0, 1.0]]


@pytest.mark.unit
def test_attention_map_handles_many_tokens_and_hostile_labels():
    t = 70
    raw = bytes(255 if j == i else 0 for i in range(t) for j in range(t))
    layers = [{"name": "<script>", "heads": 1, "data": base64.b64encode(raw).decode()}]
    attn = modelviz.AttentionTrace(["<b>x</b>"] * t, layers)
    view = modelviz.AttentionMap(attn)  # more than 64 tokens: no row labels, no error
    assert "row_labels" not in view.children[0].static_props() or not view.children[0]._row_labels
    assert "<script>" in view.children[4]._source.value  # plain text, the Text component escapes


@pytest.mark.unit
def test_attention_arcs_columns_ids_and_strength():
    from indah.components import Graph

    attn = sample_attention()
    nodes, edges = modelviz.attention_arcs(attn.tokens, attn.matrix(0, 0))
    Graph(nodes, edges, layout="given")  # a real Graph accepts the ids and positions
    assert [n["id"] for n in nodes] == [f"q{i}" for i in range(4)] + [f"k{i}" for i in range(4)]
    assert {n["x"] for n in nodes[:4]} == {0} and {n["x"] for n in nodes[4:]} == {
        modelviz.ARC_X_GAP
    }
    assert [e["id"] for e in edges] == ["a0_0", "a1_0", "a2_1", "a3_2"]  # previous-token head
    assert all(e["width"] == 4.0 and e["opacity"] == 0.95 for e in edges)
    faint = [[10, 245], [0, 255]]  # 10/255 is above the floor, 245/255 dominates
    _, edges = modelviz.attention_arcs(["a", "b"], faint, per_query=1)
    assert [e["id"] for e in edges] == ["a0_1", "a1_1"]
    _, edges = modelviz.attention_arcs(["a", "b"], [[5, 5], [0, 0]])
    assert edges == []  # below 4 percent: no lines


@pytest.mark.unit
def test_attention_arcs_click_keeps_only_that_token_and_sliders_redraw():
    view = modelviz.AttentionArcs(sample_attention())
    graph, layer, head = view.children
    props = graph.reactive_props()
    assert props["highlight"]() == {"nodes": [], "edges": []}  # nothing picked yet
    graph._selected.set("q2")
    assert props["highlight"]() == {"nodes": ["k1", "q2"], "edges": ["a2_1"]}
    graph._selected.set("k0")  # a key token: every line into it
    assert props["highlight"]()["edges"] == ["a0_0", "a1_0"]
    head._value.value = 1
    assert props["highlight"]()["edges"] == ["a0_0", "a1_0", "a2_0", "a3_0"]
    graph._selected.set("q99")  # an id the graph does not have reads as nothing picked
    assert props["selected"]() is None and props["highlight"]() == {"nodes": [], "edges": []}


@pytest.mark.unit
def test_attention_views_follow_a_signal_of_traces():
    from indah.reactive import Signal

    four = sample_attention()
    two = modelviz.AttentionTrace(
        ["a", "b"],
        [{"name": "l", "heads": 1, "data": base64.b64encode(bytes([255, 0, 0, 255])).decode()}],
    )
    sig = Signal(four)
    arcs = modelviz.AttentionArcs(sig)
    graph = arcs.children[0]
    graph._selected.set("q3")
    assert graph.reactive_props()["selected"]() == "q3"
    sig.value = two  # q3 is gone: no error, nothing picked
    assert graph.reactive_props()["selected"]() is None
    assert len(graph._cols()["nodes"]["id"]) == 4
    sig.value = four
    amap = modelviz.AttentionMap(sig, token=3)
    heat, layer, head, token, text, table = amap.children
    assert token._max() == 3 and "Token 3 (down)" in text._source.value
    sig.value = two
    assert token._max() == 1 and "Token 1 (b)" in text._source.value  # clamped to the new length
    assert len(heat.reactive_props()["z"]()) == 2


@pytest.mark.unit
def test_attention_auto_adapter_looks_at_the_preprocessed_input(attn_env):
    got = modelviz.attention(
        AttnModel(layers=1, heads=1, t=2), "a sentence", preprocess=lambda s: {"input_ids": s}
    )
    assert len(got.layers) == 1  # hf, because preprocess made a dict (not mha for the str)


@pytest.mark.unit
def test_feature_maps_is_bound_to_its_session_and_serves_a_file():
    """A Session binds every component that asks to be bound, so the mosaic gets a served URL
    (it was empty because only four component classes were bound)."""
    from indah import Session
    from indah.session import walk

    view = modelviz.FeatureMaps(maps_trace())
    session = Session(view)
    image = next(n for n in walk(session.root) if type(n).__name__ == "_Mosaic")
    url = image.reactive_props()["src"]()
    assert url.startswith("api/file/")


# ---- fx dataflow (IND-319) ----------------------------------------------------------------


class FxNode:
    def __init__(self, op, name, target, inputs=()):
        self.op, self.name, self.target = op, name, target
        self.all_input_nodes = list(inputs)


def residual_nodes():
    x = FxNode("placeholder", "x", "x")
    conv1 = FxNode("call_module", "conv1", "fc1", [x])
    relu = FxNode("call_function", "relu", types.SimpleNamespace(__name__="relu"), [conv1])
    conv2 = FxNode("call_module", "conv2", "head.out", [relu])
    mid = FxNode("call_function", "a", types.SimpleNamespace(__name__="a"), [conv2])
    mid2 = FxNode("call_function", "b", types.SimpleNamespace(__name__="b"), [mid])
    add = FxNode("call_function", "add", types.SimpleNamespace(__name__="add"), [mid2, x])
    out = FxNode("output", "output", "output", [add])
    weight = FxNode("get_attr", "w", "w")
    return [x, weight, conv1, relu, conv2, mid, mid2, add, out]


def fake_fx(monkeypatch, nodes=None, error=None):
    def symbolic_trace(model):
        if error:
            raise error
        return types.SimpleNamespace(graph=types.SimpleNamespace(nodes=nodes))

    torch = types.SimpleNamespace(no_grad=contextlib.nullcontext)
    fx = types.SimpleNamespace(symbolic_trace=symbolic_trace)
    torch.fx = fx
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "torch.fx", fx)


@pytest.mark.unit
def test_inspect_fx_builds_the_dataflow_with_a_skip_edge(monkeypatch):
    fake_fx(monkeypatch, residual_nodes())
    info = modelviz.inspect_model(net(), graph="fx")
    flow = info.flow
    assert [n["op"] for n in flow["nodes"]][:3] == ["placeholder", "get_attr", "call_module"]
    assert flow["nodes"][3]["target"] == "relu"  # a function's name, not its repr
    assert [0, 7] in flow["edges"]  # the skip: the input feeds the add directly
    assert info.flow_note == ""
    again = modelviz.ModelInfo.from_json(info.to_json())
    assert again.flow == flow and again.root == info.root


@pytest.mark.unit
def test_model_graph_flow_draws_connections_and_marks_the_skip(monkeypatch):
    fake_fx(monkeypatch, residual_nodes())
    info = modelviz.inspect_model(net(), graph="fx")
    nodes, edges = modelviz.model_graph(info, depth=3, flow=True)
    ids = [n["id"] for n in nodes]
    assert "fc1" in ids and "head.out" in ids and "flow:3" in ids  # modules and the relu op
    assert not any(i == "flow:1" for i in ids)  # the parameter read is not a layer
    skip = next(
        e for e in edges if e["source"].startswith("flow:placeholder") and e["target"] == "flow:7"
    )
    assert skip["color"] == "#be185d" and skip["width"] == 2.5 and skip["opacity"] == 0.9
    plain = [e for e in edges if e["source"] == "fc1"]
    assert plain and "color" not in plain[0]
    # without flow=True it is still the plain tree
    tree_nodes, _ = modelviz.model_graph(info, depth=3)
    assert "flow:3" not in [n["id"] for n in tree_nodes]
    from indah.components import Graph

    Graph(nodes, edges, layout="layered", directed=True)  # a real Graph accepts it


@pytest.mark.unit
def test_inspect_fx_falls_back_with_a_reason(monkeypatch):
    fake_fx(
        monkeypatch, error=RuntimeError("symbolically traced variables cannot be used as inputs")
    )
    info = modelviz.inspect_model(net(), graph="fx")
    assert (
        info.flow is None
        and "RuntimeError" in info.flow_note
        and "showing the tree" in info.flow_note
    )
    nodes, edges = modelviz.model_graph(info, flow=True)  # no flow: the tree, not an error
    assert nodes and any(e["id"].startswith("c:") for e in edges)
    view = modelviz.ModelView(info, flow=True)
    assert view.children[1]._source().startswith("torch.fx could not trace")
    with pytest.raises(ValueError):
        modelviz.inspect_model(net(), graph="onnx")


@pytest.mark.unit
def test_inspect_fx_without_torch_fx_keeps_the_tree(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch.fx", None)  # an import error
    info = modelviz.inspect_model(net(), graph="fx")
    assert info.flow is None and "not available" in info.flow_note


@pytest.mark.unit
def test_flow_json_is_validated():
    base = modelviz.inspect_model(net())
    good = {"nodes": [{"op": "placeholder", "name": "x", "target": "x"}], "edges": []}
    modelviz.ModelInfo(base.root, good)
    for bad in (
        {"nodes": [], "edges": [[0, 1]]},
        {"nodes": [{"op": "eval", "name": "x", "target": "x"}], "edges": []},
        {"nodes": [{"op": "output", "name": "x" * 201, "target": "x"}], "edges": []},
        {"nodes": [{"op": "output", "name": "x"}], "edges": []},
        {"nodes": good["nodes"], "edges": [[0, True]]},
        {"nodes": good["nodes"] * (modelviz.MAX_FLOW_NODES + 1), "edges": []},
        {"nodes": good["nodes"], "edges": [[0, 0]] * (modelviz.MAX_FLOW_EDGES + 1)},
        {"nodes": good["nodes"]},
        "flow",
    ):
        with pytest.raises(ValueError):
            modelviz.ModelInfo(base.root, bad)
    text = json.loads(base.to_json())
    text["surprise"] = 1
    with pytest.raises(ValueError):
        modelviz.ModelInfo.from_json(json.dumps(text))
