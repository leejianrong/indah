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
                expect(page.get_by_role("button", name="conv1")).to_be_visible()
                page.get_by_role("button", name="pool1").click()
                expect(page.get_by_text("picked 1")).to_be_visible()
                expect(page.get_by_role("button", name="pool1")).to_have_attribute(
                    "aria-pressed", "true"
                )
                slabs.set([{"name": "fc", "kind": "dense", "c": 10, "h": 1, "w": 1}])
                expect(page.get_by_role("button", name="fc")).to_be_visible()
                expect(page.get_by_role("button", name="conv1")).to_have_count(0)
            finally:
                browser.close()
    finally:
        handle.stop()
