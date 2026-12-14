"""indah-modelviz in a real browser under csp="strict" (ADR-0056, IND-314).

The package module is loaded through the component bridge, so the strict-CSP conftest fails this
on any violation: the stylesheet is adopted (no inline style), the module is same-origin and
the list is built with textContent. A click reaches Python as the ``select`` event.
"""

import os
import sys
from pathlib import Path

import pytest

playwright_sync = pytest.importorskip("playwright.sync_api")
expect = playwright_sync.expect

PKG = Path(__file__).resolve().parents[2] / "packages" / "modelviz"
pytestmark = pytest.mark.skipif(not PKG.is_dir(), reason="packages/ is not in this tree")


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


def test_layer_stack_renders_selects_and_follows_a_signal(mv):
    import indah
    from indah import Column, Session, Signal, Text
    from indah.launch import launch

    mv.register()
    slabs = Signal(
        [
            {"name": "conv1", "kind": "conv", "c": 8, "h": 28, "w": 28},
            {"name": "pool1", "kind": "pool", "c": 8, "h": 14, "w": 14},
        ]
    )
    chosen = Signal(None)

    def build(ctx) -> Session:
        return Session(
            Column(
                children=[
                    mv.LayerStack(slabs, selected=chosen),
                    Text(lambda: f"picked {chosen.value}"),
                ]
            )
        )

    handle = launch(indah.create_app(session_factory=build), block=False, open_inline=False)
    try:
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page()
                page.goto(handle.url)
                canvas = page.locator("indah-x-layer-stack canvas")
                expect(canvas).to_be_visible()
                expect(canvas).to_have_attribute(
                    "aria-label", "Network with 2 layers: conv1, pool1"
                )
                # the geometry is plain boxes: a bigger map gets a bigger face
                boxes = page.evaluate(
                    "(s) => customElements.get('indah-x-layer-stack').layout(s)",
                    slabs.value,
                )
                assert (
                    boxes[0]["width"] > boxes[1]["width"]
                    and boxes[0]["height"] > boxes[1]["height"]
                )
                assert boxes[1]["x"] > boxes[0]["x"] + boxes[0]["width"]  # no overlap
                # keyboard: focus the canvas, arrow to the second slab
                canvas.focus()
                page.keyboard.press("ArrowRight")
                expect(page.get_by_text("picked 0")).to_be_visible()
                page.keyboard.press("ArrowRight")
                expect(page.get_by_text("picked 1")).to_be_visible()
                # a click on the first slab's front face selects it
                shot = page.locator("indah-x-layer-stack").bounding_box()
                shift = page.evaluate("document.querySelector('indah-x-layer-stack')._shift")
                canvas.click(position={"x": boxes[0]["x"] + shift + 10, "y": 100})
                expect(page.get_by_text("picked 0")).to_be_visible()
                # the text list is the alternative: same selection, same event
                page.get_by_text("Layers as a list").click()
                page.get_by_role("button", name="pool1").click()
                expect(page.get_by_text("picked 1")).to_be_visible()
                expect(page.get_by_role("button", name="pool1")).to_have_attribute(
                    "aria-pressed", "true"
                )
                assert shot and shot["height"] > 200
                if shot_path := os.environ.get("LAYERSTACK_SHOT"):
                    page.screenshot(path=shot_path)
                slabs.set([{"name": "fc", "kind": "dense", "c": 10, "h": 1, "w": 1}])
                expect(page.get_by_role("button", name="fc")).to_be_visible()
                expect(page.get_by_role("button", name="conv1")).to_have_count(0)
            finally:
                browser.close()
    finally:
        handle.stop()


def test_textures_load_from_the_session_and_unreached_slabs_are_ghosts(mv):
    import indah
    from indah import Column, Session, Signal, Text
    from indah.launch import launch

    sys.path.insert(0, str(PKG.parent.parent / "tests" / "unit"))
    root = str(PKG.parent.parent / "examples")
    sys.path.insert(0, root)
    try:
        from studio.model_samples import TRACE_CNN  # a real CNN trace: its maps are not flat
    except ImportError:
        pytest.skip("examples/ is not in this tree")
    from indah.modelviz import Trace

    mv.register()
    trace = Trace.from_json(TRACE_CNN)
    reached = Signal(None)

    def build(ctx) -> Session:
        stack = mv.LayerStack(
            mv.slabs_from_trace(trace),
            textures=mv.TraceTextures(trace, 0),
            reached=reached,
        )
        return Session(Column(children=[stack, Text("ready")]))

    handle = launch(indah.create_app(session_factory=build), block=False, open_inline=False)
    try:
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page()
                page.goto(handle.url)
                expect(page.get_by_text("ready")).to_be_visible()
                loaded = (
                    "() => { const el = document.querySelector('indah-x-layer-stack');"
                    " const imgs = [...el._images.values()];"
                    " return imgs.length > 0 && imgs.every((i) => i.complete && i.naturalWidth); }"
                )
                page.wait_for_function(loaded)
                urls = page.evaluate(
                    "[...document.querySelector('indah-x-layer-stack')._images.keys()]"
                )
                assert urls and all(u.startswith("api/file/") for u in urls)
                # a front face now carries the feature map, not the flat type colour
                face = page.evaluate(
                    """() => {
                      const el = document.querySelector('indah-x-layer-stack');
                      const b = el._boxes[0], top = el._top(b), dpr = devicePixelRatio;
                      const ctx = el._canvas.getContext('2d');
                      const d = ctx.getImageData((b.x + el._shift + 2) * dpr, (top + 2) * dpr,
                        Math.max(1, (b.width - 4) * dpr), Math.max(1, (b.height - 4) * dpr)).data;
                      const seen = new Set();
                      for (let i = 0; i < d.length; i += 4) {
                        seen.add(d[i] * 65536 + d[i + 1] * 256 + d[i + 2]);
                      }
                      return seen.size;
                    }"""
                )
                assert face > 3, face  # a picture has many colours; a flat face has one
                # a malformed texture URL is ignored, never loaded
                page.evaluate(
                    "document.querySelector('indah-x-layer-stack').textures = "
                    "['https://example.invalid/x.png', 'javascript:alert(1)', 'data:image/png,A']"
                )
                assert page.evaluate(
                    "[...document.querySelector('indah-x-layer-stack')._images.keys()]"
                    ".every((u) => u.startsWith('api/file/'))"
                )
                reached.set(0)
                page.wait_for_function(
                    "() => document.querySelector('indah-x-layer-stack')._reached === 0"
                )
                if shot_path := os.environ.get("LAYERSTACK_SHOT_TEXTURES"):
                    page.screenshot(path=shot_path)
            finally:
                browser.close()
    finally:
        handle.stop()


def _sweep_app(mv, n=4):
    import indah
    from indah import Column, Session, Signal, Text

    slabs = [
        {"name": f"layer{i}", "kind": "conv", "c": 4 + i, "h": 28 // (i + 1), "w": 28 // (i + 1)}
        for i in range(n)
    ]
    picked = Signal(None)

    def build(ctx) -> Session:
        return Session(
            Column(
                children=[
                    mv.LayerStack(slabs, selected=picked, sweep=True),
                    Text(lambda: f"picked {picked.value}"),
                ]
            )
        )

    return indah.create_app(session_factory=build)


STEP = "() => document.querySelector('indah-x-layer-stack')._step"
PLAYING = "() => document.querySelector('indah-x-layer-stack')._playing"


def test_sweep_plays_pauses_scrubs_and_sends_nothing_while_playing(mv):
    from indah.launch import launch

    mv.register()
    handle = launch(_sweep_app(mv), block=False, open_inline=False)
    try:
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page()
                posts = []
                page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
                page.goto(handle.url)
                host = page.locator("indah-x-layer-stack")
                play = host.get_by_role("button", name="Play")
                expect(play).to_be_visible()
                assert page.evaluate(STEP) is None  # nothing is hidden until a sweep starts
                scrub = host.get_by_role("slider", name="Layer reached")
                expect(scrub).to_have_value("3")  # everything reached at rest
                host.get_by_label("Speed").select_option("4")
                before = len(posts)
                play.click()
                expect(host.get_by_role("button", name="Pause")).to_be_visible()
                page.wait_for_function(
                    "() => document.querySelector('indah-x-layer-stack')._step === 3"
                )
                expect(host.get_by_role("button", name="Play")).to_be_visible()  # stopped itself
                assert page.evaluate(PLAYING) is False
                assert len(posts) == before, "the sweep must not post events while it plays"
                # pause part-way: slow down, play, pause on the first step
                host.get_by_label("Speed").select_option("0.5")
                play.click()
                host.get_by_role("button", name="Pause").click()
                assert page.evaluate(PLAYING) is False
                held = page.evaluate(STEP)
                page.wait_for_timeout(900)
                assert page.evaluate(STEP) == held  # paused means paused
                # scrub to the second layer: playback stops and the ghosts follow
                scrub.fill("1")
                assert page.evaluate(STEP) == 1 and page.evaluate(PLAYING) is False
                # the sweep leaves selection alone: the click still works
                host.locator("canvas").focus()
                page.keyboard.press("Home")
                expect(page.get_by_text("picked 0")).to_be_visible()
            finally:
                browser.close()
    finally:
        handle.stop()


def test_reduced_motion_turns_play_into_a_jump_to_the_end(mv):
    from indah.launch import launch

    mv.register()
    handle = launch(_sweep_app(mv), block=False, open_inline=False)
    try:
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_context(reduced_motion="reduce").new_page()
                page.goto(handle.url)
                host = page.locator("indah-x-layer-stack")
                scrub = host.get_by_role("slider", name="Layer reached")
                scrub.fill("0")  # the scrubber still works
                assert page.evaluate(STEP) == 0
                host.get_by_role("button", name="Play").click()
                assert page.evaluate(STEP) == 3, "Play jumps straight to the last layer"
                assert page.evaluate(PLAYING) is False  # no timer ran
                expect(host.get_by_role("button", name="Play")).to_be_visible()
            finally:
                browser.close()
    finally:
        handle.stop()
