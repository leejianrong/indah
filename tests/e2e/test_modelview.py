"""ModelView in a real browser (ADR-0055, IND-296): click a collapsed block, read its details,
see it open. The e2e suite runs under csp="strict" and fails on any violation."""

import pytest

import indah
from indah.launch import launch
from indah.modelviz import ModelInfo, ModelView

playwright_sync = pytest.importorskip("playwright.sync_api")


def _node(name, type_, params, kids=(), **extra):
    return {
        "name": name,
        "type": type_,
        "params": params,
        "trainable": params,
        "param_shapes": {"weight": [params, 1]} if params and not kids else {},
        "children": list(kids),
        **extra,
    }


def _info():
    conv = _node("features.0", "Conv2d", 20, call=0, in_shapes=[[1, 3, 8]], out_shapes=[[1, 4, 8]])
    relu = _node("features.1", "ReLU", 0, call=1, in_shapes=[[1, 4, 8]], out_shapes=[[1, 4, 8]])
    fc = _node("head.0", "Linear", 12, call=2, in_shapes=[[1, 4, 8]], out_shapes=[[1, 3]])
    feats = _node("features", "Sequential", 20, [conv, relu])
    head = _node("head", "Sequential", 12, [fc])
    return ModelInfo(_node("", "Net", 32, [feats, head]))


@pytest.mark.e2e
def test_clicking_a_collapsed_block_shows_details_and_opens_it():
    app = indah.Card(children=[ModelView(_info(), depth=1, height=420)])
    handle = launch(indah.create_app(session=indah.Session(app)), block=False, open_inline=False)
    try:
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_context(viewport={"width": 1100, "height": 900}).new_page()
            page.goto(handle.url)
            page.wait_for_selector('.graph-stage[data-settled="true"]', timeout=30_000)
            assert "Select a module" in page.inner_text("body")
            x, y = page.evaluate(
                "() => document.querySelector('.graph-stage').__graph.screenOf('features')"
            )
            box = page.locator(".graph-canvas").bounding_box()
            page.mouse.click(box["x"] + x, box["y"] + y)
            page.wait_for_function("() => document.body.innerText.includes('20 parameters')")
            page.wait_for_function(
                """() => {
                  try { document.querySelector('.graph-stage').__graph.screenOf('features.0'); }
                  catch (e) { return false; }
                  return true;
                }"""
            )
            assert "Outline" in page.inner_text("body")
            browser.close()
    finally:
        handle.stop()
