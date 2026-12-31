"""A password TextInput is styled like the other text fields (IND-330)."""

import pytest

import indah
from indah.launch import launch

playwright_sync = pytest.importorskip("playwright.sync_api")


@pytest.mark.e2e
def test_a_password_input_has_the_same_box_as_a_text_input():
    app = indah.Card(
        children=[
            indah.TextInput(value=indah.Signal(""), label="Name"),
            indah.TextInput(value=indah.Signal(""), label="Secret", password=True),
        ]
    )
    handle = launch(indah.create_app(session=indah.Session(app)), block=False, open_inline=False)
    try:
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(handle.url)
            page.wait_for_selector("input[type=password]")
            js = (
                "(s) => { const c = getComputedStyle(document.querySelector(s));"
                " return [c.borderTopWidth, c.borderTopLeftRadius, c.paddingLeft,"
                " c.backgroundColor].join('|'); }"
            )
            text = page.evaluate(js, "input[type=text]")
            secret = page.evaluate(js, "input[type=password]")
            assert secret == text
            browser.close()
    finally:
        handle.stop()
