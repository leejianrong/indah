"""Shared rate limits and stream caps against a real Redis (IND-283, IND-213).

``test_shared_limits.py`` runs the same code on fakeredis, a stand-in. This file runs the Lua
scripts, Redis's own clock and its key expiry on a real server. Opt-in: set INDAH_TEST_REDIS_URL
(CI runs a Redis service container; locally ``podman run --rm -p 6379:6379 redis:7``). Two
``SharedLimits`` on one URL stand for two replicas.
"""

import asyncio
import os
import uuid

import pytest

from indah.shared_limits import SharedLimits

URL = os.environ.get("INDAH_TEST_REDIS_URL")
pytestmark = [
    pytest.mark.redis,
    pytest.mark.integration,
    pytest.mark.skipif(not URL, reason="INDAH_TEST_REDIS_URL is not set"),
]


@pytest.fixture
async def replicas():
    prefix = f"test-{uuid.uuid4().hex}:"
    made: list[SharedLimits] = []

    def make(**kw) -> SharedLimits:
        s = SharedLimits(URL, key_prefix=prefix, **kw)
        made.append(s)
        return s

    make.prefix = prefix
    yield make
    cleaner = made[0] if made else SharedLimits(URL, key_prefix=prefix)
    keys = await cleaner._client.keys(prefix + "*")
    if keys:
        await cleaner._client.delete(*keys)
    for s in made:
        await s.close()


async def test_two_replicas_share_one_bucket(replicas):
    a, b = replicas(), replicas()
    got = [await (a if i % 2 else b).take("/api/event:1.2.3.4", 0.001, 5) for i in range(12)]
    assert got.count(0.0) == 5  # the burst, however it was spread over the two
    assert all(w > 0 for w in got if w != 0.0)
    assert a.failures == b.failures == 0 and a.shared_calls + b.shared_calls == 12


async def test_the_bucket_refills_on_redis_time(replicas):
    a = replicas()
    assert [await a.take("x", 10.0, 2) for _ in range(2)] == [0.0, 0.0]
    wait = await a.take("x", 10.0, 2)
    assert wait is not None and 0 < wait <= 0.1
    await asyncio.sleep(wait + 0.15)
    assert await a.take("x", 10.0, 2) == 0.0


async def test_buckets_are_per_name(replicas):
    a = replicas()
    assert await a.take("one", 0.001, 1) == 0.0
    assert await a.take("one", 0.001, 1) > 0
    assert await a.take("two", 0.001, 1) == 0.0


async def test_a_bucket_key_expires_by_itself(replicas):
    a = replicas()
    await a.take("gone", 10.0, 2)
    ttl = await a._client.pttl(replicas.prefix + "rate:gone")
    assert 0 < ttl <= 2200  # burst / rate seconds plus a second of slack


async def test_the_stream_cap_is_shared_and_release_frees_a_slot(replicas):
    a, b = replicas(), replicas()
    m1 = await a.acquire("9.9.9.9", 2)
    m2 = await b.acquire("9.9.9.9", 2)
    assert m1 and m2 and m1 != m2
    assert await a.acquire("9.9.9.9", 2) is False
    assert await b.acquire("9.9.9.9", 2) is False
    await a.release("9.9.9.9", m1)
    assert await b.acquire("9.9.9.9", 2)
    assert await b.acquire("8.8.8.8", 2)  # another address has its own count


async def test_a_dead_replicas_slots_expire_and_a_live_ones_are_renewed(replicas):
    live, dead = replicas(stream_ttl=0.6), replicas(stream_ttl=0.6)
    assert await live.acquire("7.7.7.7", 2) and await dead.acquire("7.7.7.7", 2)
    dead._renewer.cancel()  # the replica died: it never renews again
    dead._held.clear()
    await asyncio.sleep(1.4)  # past the ttl: the dead slot is gone, the renewed one is not
    assert await live.acquire("7.7.7.7", 2)
    assert await live.acquire("7.7.7.7", 2) is False


async def test_ping_times_a_real_round_trip(replicas):
    ms = await replicas().ping()
    assert ms is not None and 0 < ms < 500


async def test_health_and_a_dead_server_falls_back(replicas):
    assert await replicas().health() is True
    down = SharedLimits("redis://127.0.0.1:1/0", timeout=0.2, cooldown=30)
    try:
        assert await down.take("x", 1.0, 1) is None
        assert await down.acquire("1.1.1.1", 1) is None
        assert down.available() is False and down.failures == 1  # one failure, then paused
        assert await down.health() is False
        assert await down.ping() is None
        assert down.fallbacks == 2  # the take and the acquire; a ping is not a limited call
    finally:
        await down.close()
