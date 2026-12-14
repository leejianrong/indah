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


def _picture(side=56):
    """A colourful gradient PNG (RGB), made with the zlib the core already uses."""
    import struct
    import zlib

    rows = b"".join(
        b"\x00" + b"".join(bytes((x * 255 // side, y * 255 // side, 128)) for x in range(side))
        for y in range(side)
    )

    def chunk(kind, data):
        return (
            struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        )

    header = struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def _patch_app(mv, grid=(4, 4)):
    import indah
    from indah import Column, Session, Signal, Text

    picked = Signal(None)

    def build(ctx) -> Session:
        return Session(
            Column(
                children=[
                    mv.PatchView(_picture(), grid=grid, patch_px=14, dim=64, selected=picked),
                    Text(lambda: f"picked {picked.value}"),
                ]
            )
        )

    return indah.create_app(session_factory=build)


LANDED = "() => document.querySelector('indah-x-patch-view')._landed()"


def test_patch_view_cuts_the_picture_samples_colours_and_selects(mv):
    from indah.launch import launch

    mv.register()
    handle = launch(_patch_app(mv), block=False, open_inline=False)
    try:
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 1100, "height": 700})
                page.goto(handle.url)
                host = page.locator("indah-x-patch-view")
                canvas = host.locator("canvas")
                expect(canvas).to_be_visible()
                expect(canvas).to_have_attribute(
                    "aria-label", "A picture cut into 4 by 4 patches, 17 tokens in all"
                )
                page.wait_for_function(
                    "() => document.querySelector('indah-x-patch-view')._colors.length === 16"
                )
                colors = page.evaluate("document.querySelector('indah-x-patch-view')._colors")
                assert len(set(colors)) > 8, "patches of a gradient differ in colour"
                assert colors[0] != colors[15]
                assert page.evaluate(LANDED) == 17  # at rest every token is in the strip
                # click the picture's patch at row 1, column 2: token 1*4+2+1 = 7
                geo = page.evaluate("document.querySelector('indah-x-patch-view')._geo")
                pic = geo["picture"]
                canvas.click(
                    position={
                        "x": pic["x"] + 2.5 * pic["cell"],
                        "y": pic["y"] + 1.5 * pic["cell"],
                    }
                )
                expect(page.get_by_text("picked 7")).to_be_visible()
                expect(host.get_by_role("status")).to_contain_text("patch row 1, column 2")
                # click a token in the strip: the class token is the first slot
                slot = page.evaluate("document.querySelector('indah-x-patch-view')._geo.slot(0)")
                canvas.click(position={"x": slot["x"] + 4, "y": slot["y"] + 4})
                expect(page.get_by_text("picked 0")).to_be_visible()
                expect(host.get_by_role("status")).to_contain_text("class token")
                # keyboard: from the class token, right goes to patch 0, down moves a row
                canvas.focus()
                page.keyboard.press("ArrowRight")
                expect(page.get_by_text("picked 1")).to_be_visible()
                page.keyboard.press("ArrowDown")
                expect(page.get_by_text("picked 5")).to_be_visible()
                page.keyboard.press("End")
                expect(page.get_by_text("picked 16")).to_be_visible()
                if shot := os.environ.get("PATCHVIEW_SHOT"):
                    page.screenshot(path=shot)
            finally:
                browser.close()
    finally:
        handle.stop()


def test_patch_view_play_drops_tokens_in_and_sends_nothing(mv):
    from indah.launch import launch

    mv.register()
    handle = launch(_patch_app(mv), block=False, open_inline=False)
    try:
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 1100, "height": 700})
                posts = []
                page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
                page.goto(handle.url)
                host = page.locator("indah-x-patch-view")
                page.wait_for_function(
                    "() => document.querySelector('indah-x-patch-view')._colors.length === 16"
                )
                host.get_by_label("Speed").select_option("4")
                before = len(posts)
                host.get_by_role("button", name="Play").click()
                expect(host.get_by_role("button", name="Pause")).to_be_visible()
                assert page.evaluate(LANDED) < 17  # it starts from an empty strip
                page.wait_for_function(
                    "() => document.querySelector('indah-x-patch-view')._landed() === 17"
                )
                expect(host.get_by_role("button", name="Play")).to_be_visible()  # stopped itself
                assert len(posts) == before, "the animation must not post events"
                # scrub back to five tokens: paused, and exactly five are in the strip
                host.get_by_role("slider", name="Tokens in the strip").fill("5")
                assert page.evaluate(LANDED) == 5
                # a token that has not landed cannot be selected from the strip
                slot = page.evaluate("document.querySelector('indah-x-patch-view')._geo.slot(9)")
                host.locator("canvas").click(position={"x": slot["x"] + 4, "y": slot["y"] + 4})
                page.wait_for_timeout(300)
                expect(page.get_by_text("picked None")).to_be_visible()
            finally:
                browser.close()
    finally:
        handle.stop()


def test_patch_view_reduced_motion_jumps_to_the_end(mv):
    from indah.launch import launch

    mv.register()
    handle = launch(_patch_app(mv), block=False, open_inline=False)
    try:
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_context(reduced_motion="reduce").new_page()
                page.goto(handle.url)
                host = page.locator("indah-x-patch-view")
                host.get_by_role("slider", name="Tokens in the strip").fill("3")
                assert page.evaluate(LANDED) == 3  # the scrubber still works
                host.get_by_role("button", name="Play").click()
                assert page.evaluate(LANDED) == 17, "Play jumps straight to every token"
                assert (
                    page.evaluate("document.querySelector('indah-x-patch-view')._playing") is False
                )
            finally:
                browser.close()
    finally:
        handle.stop()


def test_patch_view_refuses_a_hostile_picture_link(mv):
    from indah.launch import launch

    mv.register()
    handle = launch(_patch_app(mv), block=False, open_inline=False)
    try:
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page()
                page.goto(handle.url)
                page.wait_for_function(
                    "() => document.querySelector('indah-x-patch-view')._colors.length === 16"
                )
                for bad in (
                    "https://example.invalid/p.png",
                    "javascript:alert(1)",
                    "data:image/png;base64,AA",
                    "api/file/../x",
                ):
                    page.evaluate(
                        "(u) => { document.querySelector('indah-x-patch-view').picture = u; }", bad
                    )
                    assert page.evaluate(
                        "document.querySelector('indah-x-patch-view')._url"
                    ).startswith("api/file/")
                    assert "invalid" not in page.evaluate(
                        "document.querySelector('indah-x-patch-view')._url"
                    )
            finally:
                browser.close()
    finally:
        handle.stop()


def test_patch_attention_overlay_follows_the_selected_token_and_head(mv):
    import base64

    import indah
    from indah import Session
    from indah.launch import launch
    from indah.modelviz import AttentionTrace

    mv.register()
    n = 5  # a 2 x 2 grid and the class token

    def head(rule):
        return b"".join(bytes(255 if j == rule(i) else 0 for j in range(n)) for i in range(n))

    raw = head(lambda i: 1) + head(lambda i: 4)  # head 0 looks at patch 0, head 1 at patch 3
    attn = AttentionTrace(
        ["CLS", "a", "b", "c", "d"],
        [{"name": "layer 0", "heads": 2, "data": base64.b64encode(raw).decode()}],
    )

    def build(ctx) -> Session:
        return Session(mv.PatchAttention(_picture(), attn, grid=(2, 2)))

    handle = launch(indah.create_app(session_factory=build), block=False, open_inline=False)
    try:
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 1100, "height": 700})
                page.goto(handle.url)
                weights = "() => document.querySelector('indah-x-patch-view')._weights"
                page.wait_for_function(
                    "() => document.querySelector('indah-x-patch-view')._weights.length === 5"
                )
                assert page.evaluate(weights) == [0, 1, 0, 0, 0]  # the class token, head 0
                expect(page.get_by_text("The class token looks most at a 100%")).to_be_visible()
                page.get_by_role("slider", name="Head").focus()
                page.keyboard.press("ArrowRight")
                page.wait_for_function(
                    "() => document.querySelector('indah-x-patch-view')._weights[4] === 1"
                )
                # the overlay is drawn: a patch with weight 1 is tinted, one with 0 is not
                tinted = page.evaluate(
                    """() => {
                      const el = document.querySelector('indah-x-patch-view');
                      const g = el._geo, dpr = devicePixelRatio, ctx = el._canvas.getContext('2d');
                      const at = (p) => ctx.getImageData(
                        (g.patch(p).x + 3) * dpr, (g.patch(p).y + 3) * dpr, 1, 1).data.join(',');
                      return [at(3), at(0)];
                    }"""
                )
                assert tinted[0] != tinted[1]
                # choose another query token: patch 0 (token 1) also looks at patch 3 in head 1
                geo = page.evaluate("document.querySelector('indah-x-patch-view')._geo.picture")
                page.locator("indah-x-patch-view canvas").click(
                    position={"x": geo["x"] + 5, "y": geo["y"] + 5}
                )
                expect(
                    page.get_by_text("Patch 0 (row 0, column 0) looks most at d 100%")
                ).to_be_visible()
            finally:
                browser.close()
    finally:
        handle.stop()


def test_encoder_block_pulse_runs_in_the_browser_and_boxes_select(mv):
    import indah
    from indah import Column, Session, Signal, Text
    from indah.launch import launch

    mv.register()
    picked = Signal(None)

    def build(ctx) -> Session:
        return Session(
            Column(
                children=[
                    mv.EncoderBlock(None, selected=picked),
                    Text(lambda: f"picked {picked.value}"),
                ]
            )
        )

    handle = launch(indah.create_app(session_factory=build), block=False, open_inline=False)
    try:
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": 900, "height": 900})
                posts = []
                page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
                page.goto(handle.url)
                host = page.locator("indah-x-encoder-block")
                expect(host.locator("canvas")).to_be_visible()
                before = len(posts)
                host.get_by_label("Speed").select_option("4")
                host.get_by_role("button", name="Play").click()
                expect(host.get_by_role("button", name="Pause")).to_be_visible()
                page.wait_for_function(
                    "() => !document.querySelector('indah-x-encoder-block')._playing"
                )
                expect(host.get_by_role("status")).to_contain_text("The pulse has reached add")
                assert len(posts) == before, "the pulse must not post events"
                # click the attention box (index 2), then the keyboard moves on
                box = page.evaluate(
                    "() => { const e = document.querySelector('indah-x-encoder-block');"
                    " const C = customElements.get('indah-x-encoder-block');"
                    " return C.layout(e._nodes, e._arcs, 0).boxes[2]; }"
                )
                host.locator("canvas").click(position={"x": box["x"] + 10, "y": box["y"] + 10})
                expect(page.get_by_text("picked 2")).to_be_visible()
                expect(host.get_by_role("status")).to_contain_text("multi-head attention (attn)")
                host.locator("canvas").focus()
                page.keyboard.press("ArrowDown")
                expect(page.get_by_text("picked 3")).to_be_visible()
                # reduced motion: Play jumps to the end
                page2 = browser.new_context(reduced_motion="reduce").new_page()
                page2.goto(handle.url)
                h2 = page2.locator("indah-x-encoder-block")
                h2.get_by_role("button", name="Play").click()
                assert (
                    page2.evaluate("document.querySelector('indah-x-encoder-block')._playing")
                    is False
                )
                expect(h2.get_by_role("status")).to_contain_text("The pulse has reached add")
            finally:
                browser.close()
    finally:
        handle.stop()
