"""The indah-modelviz distribution (ADR-0056, IND-314): its Python side, against the repo's indah.

The package lives in packages/modelviz and is its own wheel. Here it is imported from the source
tree, so the fast gate covers it without installing it; the CI job builds and installs the wheel.
"""

import ast
import sys
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[2] / "packages" / "modelviz"
pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(not PKG.is_dir(), reason="packages/ is not in this tree (an sdist)"),
]


@pytest.fixture
def mv(monkeypatch):
    monkeypatch.syspath_prepend(str(PKG / "src"))
    sys.modules.pop("indah_modelviz", None)
    import indah_modelviz

    from indah.custom import _REGISTRY, clear_registry

    saved = dict(_REGISTRY)
    clear_registry()
    yield indah_modelviz
    clear_registry()
    _REGISTRY.update(saved)
    sys.modules.pop("indah_modelviz", None)


def slab(**kw):
    return {"name": "conv1", "kind": "conv", "c": 8, "h": 28, "w": 28, **kw}


@pytest.mark.skipif(sys.version_info < (3, 11), reason="tomllib is 3.11+; other jobs cover it")
def test_distribution_depends_on_indah_only_and_never_imports_torch():
    import tomllib

    meta = tomllib.loads((PKG / "pyproject.toml").read_text())["project"]
    assert [d.split(">")[0] for d in meta["dependencies"]] == ["indah"]
    for path in (PKG / "src" / "indah_modelviz").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            assert not any(n.split(".")[0] == "torch" for n in names), path


def test_register_adds_the_module_once_and_is_repeatable(mv):
    from indah.custom import _REGISTRY

    mv.register()
    mv.register()
    reg = _REGISTRY[mv.LAYER_STACK_TYPE]
    assert reg.forward == ("select",) and reg.fallback == "summary" and reg.module
    assert set(_REGISTRY) == {mv.LAYER_STACK_TYPE, mv.PATCH_VIEW_TYPE}


def test_validate_slabs_refuses_hostile_input(mv):
    assert mv.validate_slabs([slab()])[0]["name"] == "conv1"
    for bad in (
        [],
        "conv",
        [slab()] * 257,
        [{**slab(), "extra": 1}],
        [slab(name="x" * 81)],
        [slab(name=3)],
        [slab(kind="<script>")],
        [slab(c=0)],
        [slab(h=True)],
        [slab(w=1.5)],
        [slab(c=100_001)],
    ):
        with pytest.raises(ValueError):
            mv.validate_slabs(bad)


def test_layer_stack_select_ignores_what_is_not_a_slab(mv):
    from indah.reactive import Signal

    mv.register()
    chosen, calls = Signal(None), []
    node = mv.LayerStack(
        [slab(), slab(name="pool1", kind="pool")], selected=chosen, on_select=calls.append
    )
    pick = node._handlers["select"]
    for junk in (None, {}, {"index": "1"}, {"index": -1}, {"index": 2}, {"index": True}, [1]):
        pick(junk)
    assert chosen.value is None and calls == []
    pick({"index": 1})
    assert chosen.value == 1 and calls == [1]


def test_slabs_from_trace_reads_shapes_and_guesses_types(mv):
    from types import SimpleNamespace

    layers = [
        {"name": "conv1", "shape": [1, 8, 28, 28]},
        {"name": "pool1", "shape": [1, 8, 14, 14]},
        {"name": "3", "shape": [1, 16, 7, 7]},
        {"name": "block", "shape": [1, 10, 32]},
        {"name": "fc", "shape": [1, 10]},
    ]
    got = mv.slabs_from_trace(SimpleNamespace(layers=layers), kinds={"3": "features"})
    assert [(s["kind"], s["c"], s["h"], s["w"]) for s in got] == [
        ("conv", 8, 28, 28),
        ("pool", 8, 14, 14),
        ("features", 16, 7, 7),
        ("features", 32, 10, 1),
        ("dense", 10, 1, 1),
    ]
    assert mv.validate_slabs(got)  # always valid for LayerStack
    hostile = SimpleNamespace(layers=[{"name": "x" * 500, "shape": [1, 0, 0, 0]}])
    assert mv.validate_slabs(mv.slabs_from_trace(hostile, kinds={"x" * 80: "<b>"}))


class FakeSession:
    def __init__(self):
        self.files = []

    def serve_file(self, data, *, filename, media_type):
        assert data[:8] == b"\x89PNG\r\n\x1a\n" and media_type == "image/png"
        self.files.append(filename)
        return f"api/file/s/{len(self.files)}"


def test_trace_textures_serve_the_chosen_channel_and_start_fresh_on_a_new_one(mv):
    from indah.reactive import Signal

    sys.path.insert(0, str(PKG.parent.parent / "tests" / "unit"))
    import test_modelviz as t

    trace = t.maps_trace()
    channel = Signal(0)
    textures = mv.TraceTextures(trace, channel)
    session = FakeSession()
    urls = textures.urls(session)
    assert len(urls) == len(trace.layers)
    assert sum(u is not None for u in urls) == sum(1 for layer in trace.layers if layer["tiles"])
    assert textures.urls(session) == urls and len(session.files) == sum(u is not None for u in urls)
    channel.set(1)
    again = textures.urls(session)
    assert again != urls  # new files for the new channel
    channel.set(9999)  # clamped to each layer's last channel, never an error
    assert all(u is None or u.startswith("api/file/") for u in textures.urls(session))
    assert textures.channels >= 1


def test_layer_stack_textures_read_the_session_after_wiring(mv):
    import indah
    from indah import Session
    from indah.session import walk

    sys.path.insert(0, str(PKG.parent.parent / "tests" / "unit"))
    import test_modelviz as t

    mv.register()
    trace = t.maps_trace()
    view = mv.TraceStack(trace)
    session = Session(view)
    node = next(n for n in walk(session.root) if getattr(n, "type", "") == mv.LAYER_STACK_TYPE)
    urls = node.reactive_props()["textures"]()
    assert any(u and u.startswith("api/file/") for u in urls)
    assert isinstance(node.session, indah.Session)


def test_layer_stack_sweep_is_an_opt_in_static_prop(mv):
    mv.register()
    on = mv.LayerStack([slab()], sweep=True)
    off = mv.LayerStack([slab()])
    assert on.static_props()["sweep"] is True and "sweep" not in off.static_props()


def test_trace_stack_follows_a_signal_of_traces(mv):
    from indah import Session
    from indah.reactive import Signal
    from indah.session import walk

    sys.path.insert(0, str(PKG.parent.parent / "tests" / "unit"))
    import test_modelviz as t

    mv.register()
    sig = Signal(t.maps_trace())
    session = Session(mv.TraceStack(sig))
    node = next(n for n in walk(session.root) if getattr(n, "type", "") == mv.LAYER_STACK_TYPE)
    first = node.reactive_props()["slabs"]()
    sig.set(t.sample_trace())  # another trace, other layers: the same component updates
    assert node.reactive_props()["slabs"]() != first
    assert len(node.reactive_props()["textures"]()) == len(node.reactive_props()["slabs"]())


def png_bytes(w=8, h=8):
    from indah.modelviz import png_gray

    return png_gray(w, h, bytes(range(w * h)))


def test_picture_type_reads_the_first_bytes_and_refuses_the_rest(mv):
    assert mv._picture_type(png_bytes()) == "image/png"
    assert mv._picture_type(b"\xff\xd8\xff\xe0" + bytes(20)) == "image/jpeg"
    for bad in (b"", b"GIF89a....", b"<svg onload=alert(1)>", "text", None, bytes(8_000_001)):
        with pytest.raises(ValueError):
            mv._picture_type(bad)


def test_patch_view_checks_its_arguments_and_ignores_events_that_are_not_tokens(mv):
    from indah.reactive import Signal

    mv.register()
    chosen, calls = Signal(None), []
    node = mv.PatchView(png_bytes(), grid=(2, 3), selected=chosen, on_select=calls.append)
    pick = node._handlers["select"]
    for junk in (None, {}, {"index": "1"}, {"index": -1}, {"index": 7}, {"index": True}, [1]):
        pick(junk)
    assert chosen.value is None and calls == []
    pick({"index": 6})  # 2 x 3 patches + the class token: 0..6
    assert chosen.value == 6 and calls == [6]
    props = node.static_props()
    assert (
        props["grid"] == [2, 3]
        and "7 tokens" in props["summary"]
        or "7 tokens in all" in props["summary"]
    )
    for bad in ((0, 4), (17, 4), (4, True), (3,), "ab"):
        with pytest.raises((ValueError, TypeError)):
            mv.PatchView(png_bytes(), grid=bad)
    with pytest.raises(ValueError):
        mv.PatchView(png_bytes(), dim=0)


def test_patch_view_serves_the_picture_through_the_session_once(mv):
    from indah import Session
    from indah.reactive import Signal
    from indah.session import walk

    mv.register()
    first, second = png_bytes(8, 8), png_bytes(16, 16)
    picture = Signal(first)
    session = Session(mv.PatchView(picture, grid=(2, 2)))
    node = next(n for n in walk(session.root) if getattr(n, "type", "") == mv.PATCH_VIEW_TYPE)
    url = node.reactive_props()["picture"]()
    assert url.startswith("api/file/") and node.reactive_props()["picture"]() == url
    picture.set(second)
    assert node.reactive_props()["picture"]() != url  # a new picture: a new file
    picture.set(b"not a picture at all")  # refused, not served, and the setter does not raise
    assert node.reactive_props()["picture"]() == ""
    with pytest.raises(ValueError):
        mv.PatchView(b"not a picture at all")  # a fixed one is refused up front
