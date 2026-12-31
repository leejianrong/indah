"""Typed text survives a rate-limited /api/event (IND-329).

TextInput posts one event per key. A hosted app that rate limits ``/api/event`` answers some of
them ``429`` with ``Retry-After``; the shell retries those, in order, so the server ends up with
the full text instead of the first few characters.
"""

import time

import pytest

import indah
from indah.launch import launch

playwright_sync = pytest.importorskip("playwright.sync_api")


@pytest.mark.e2e
def test_fast_typing_over_a_rate_limit_still_delivers_every_character():
    from indah import Limits, Rate

    text = indah.Signal("")
    app = indah.Card(children=[indah.TextInput(value=text, label="Name")])
    limits = Limits(rate={"/api/event": Rate(per_second=4, burst=5)})
    handle = launch(
        indah.create_app(session=indah.Session(app), limits=limits), block=False, open_inline=False
    )
    try:
        with playwright_sync.sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            codes = []
            page.on(
                "response",
                lambda r: codes.append(r.status) if r.url.endswith("api/event") else None,
            )
            page.goto(handle.url)
            box = page.locator("input").first
            box.click()
            wanted = "abcdefghijklmnopqrst"
            box.press_sequentially(wanted, delay=20)
            deadline = time.time() + 15
            while time.time() < deadline and text.value != wanted:
                time.sleep(0.1)
            assert 429 in codes, "the test never hit the limit"
            assert text.value == wanted
            browser.close()
    finally:
        handle.stop()
