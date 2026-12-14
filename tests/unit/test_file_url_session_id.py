"""A file served while a session is being built carries that session's id (not "default").

The factory wires the tree inside ``Session(...)``, before the store stamps the id; a Download or
a component that serves a file during wiring minted ``api/file/default/<token>``, which the file
route could not resolve for a per-session app."""

import asyncio

import pytest

import indah
from indah.session_store import InMemorySessionStore

pytestmark = pytest.mark.unit


class Serving(indah.Text):
    """A component that serves a file as soon as it is wired."""

    def __init__(self):
        super().__init__("x")
        self.url = None

    def bind(self, session):
        self.url = session.serve_file(b"data", filename="a.txt", media_type="text/plain")


def test_a_file_served_during_wiring_routes_to_its_own_session():
    made = []

    def factory(ctx):
        component = Serving()
        made.append(component)
        return indah.Session(component)

    store = InMemorySessionStore(factory)
    store.get_or_create("abc123")
    assert made[0].url.startswith("api/file/abc123/")


def test_the_same_holds_for_an_async_factory():
    made = []

    async def factory(ctx):
        component = Serving()
        made.append(component)
        return indah.Session(component)

    async def go():
        store = InMemorySessionStore(factory)
        await store.aget_or_create("xyz789")

    asyncio.run(go())
    assert made[0].url.startswith("api/file/xyz789/")
