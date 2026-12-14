"""indah-modelviz in a real browser under csp="strict" (ADR-0056, IND-314).

The package module is loaded through the component bridge, so the strict-CSP conftest fails this
on any violation: the stylesheet is adopted (no inline style), the module is same-origin and
the list is built with textContent. A click reaches Python as the ``select`` event.
"""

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
                page.screenshot(path=__import__("os").environ.get("LAYERSTACK_SHOT", "/dev/null"))
                slabs.set([{"name": "fc", "kind": "dense", "c": 10, "h": 1, "w": 1}])
                expect(page.get_by_role("button", name="fc")).to_be_visible()
                expect(page.get_by_role("button", name="conv1")).to_have_count(0)
            finally:
                browser.close()
    finally:
        handle.stop()
