# ADR-0057: Replicas without Redis, and the gaps the guestbook hit

- Status: **Proposed** 2026-12-31 (plan only; nothing is built; the questions at the end are the owner's)
- Date: 2026-12-31
- Deciders: Jian (owner)
- Builds on: ADR-0043 (running more than one replica), ADR-0026 (`Topic`, `Stream`), ADR-0037 (limits)
- Evidence: the homelab "guestbook" app moved from indah 0.24.0 to plain HTML and JS so it could run three replicas on K3s behind Traefik with rolling updates that drop nothing. Its reasons, checked here against the code and docs.

## What was reported, and what is true

| Report | Verdict | Where it stands |
|--------|---------|-----------------|
| Tab state is in one process, so replicas need affinity; a rollout ends sessions and half-typed input can be lost | **True, by design** (ADR-0043 Q2, accepted). Cookie affinity (Traefik) and peer forwarding (no affinity, no service) both exist. Restore after a rollout needs a shared state store. | A rollout is a reconnect, not an error; state the app persists comes back; live handler state does not. |
| `Topic` and `Stream` reach only tabs on the same process | **True.** ADR-0043 decided "producer per replica, no bus now; a Redis-backed Topic is a later card if a user needs it". A user now does. | No bus exists. |
| Rate limits are per process | **True.** `limits_shared="redis"` covers the per-address token bucket on `api/event`, `api/upload` and `api/stream`, and the open-stream cap. There is no non-Redis option. | Redis only. |
| The documented drain of a mounted app hangs under uvicorn | **True** (IND-328). | Docs say the parent drains from its shutdown hook; uvicorn runs that only after connections close, and the SSE stream never closes. |
| `TextInput` loses text when `/api/event` is rate limited | **True, fixed** (IND-329, PR 412): the shell retries a `429` after `Retry-After`, in order. | Done. |
| `TextInput(password=True)` is unstyled | **True** (IND-330). | Open. |

One more finding while checking: `website/docs/hosting-scale.md` says `peers` "is not built" in the Fly route-hint section while the same page documents working peer forwarding for Kubernetes. The two are different things (a hint value versus the forwarder); the first sentence should say so. Card below.

## What works with nothing extra

| Need | No affinity, no service | Notes |
|------|-------------------------|-------|
| Every click and keystroke reaches the tab's pod | **Yes**: peer forwarding (`INDAH_CLUSTER_SECRET` plus a headless Service). | Built (ADR-0043, IND-209); tested on k3s. The guestbook did not use it; the Traefik overlay needs no setting. |
| A rollout without errors | **Yes**: readiness turns 503, drain, the tab reconnects. | The tab starts a **fresh** session on another pod. |
| Half-typed form text survives a rollout | **Only if the app persists it** (`ctx.persist`) in a store another pod can read. | Needs Redis today; see Q1. |
| Live updates to every tab | **Only per pod**: run the producer in every replica and read the source in each. | Works for a poll or a database change feed; fails for "one writer posts, all tabs see it". |
| A shared rate limit | **No.** Per pod. | Q3. |

## Plan

1. **Fix what is plainly broken** (small cards, no decision needed): the drain hang (IND-328), the password style (IND-330), the stale `peers` sentence, and a real-cluster check of a rollout during typing.
2. **A Postgres state store** for `ctx.persist`. The `StateStore` interface is five methods and was designed for this; ADR-0043 already named Postgres a "good second state store". It would be an optional extra (`indah[postgres]`), never a required dependency, with the same failure rules as Redis (never hold a tab; a dead database starts a tab from defaults).
3. **A small `Bus` seam for `Topic`**: `publish(topic, json)` and `subscribe(topic)`, with the in-process bus as the default. Backends: Redis pub/sub (extra) and Postgres `LISTEN/NOTIFY` (the same extra as the store). Messages are small JSON, capped (NOTIFY allows about 8 KB; larger payloads are an id plus a read from the store). Delivery is at most once, no history across a restart, and the doc says so. A bounded recent history stays per replica as today.
4. **Rate limits without Redis**: do not build a Postgres limiter (a database round trip per request is the wrong cost). Document the two honest options: divide the rate by the replica count, or limit at the ingress (a Traefik `rateLimit` middleware), and keep `limits_shared="redis"` for those who want one budget. Keep the limiter behind a small interface only if a second backend is ever asked for.
5. **The Kubernetes recipe says plainly**: Traefik with the cookie is the supported path; without a cookie use peer forwarding; neither keeps a session across a rollout, so put anything you cannot lose in your own database (the guestbook's case: its data was in Postgres, and indah's per-tab state was the only thing at risk). Add a table "what survives a rollout" and an overlay for peer forwarding.

## Is it worth it

For a tiny form-and-list app the plain HTML and JS the guestbook chose is a fair answer: indah's value is a server-driven live UI, and with no live state the cost of replicas outweighs it. The plan above is for apps that do have live state. Steps 1, 4 and 5 are cheap and worth doing regardless. Steps 2 and 3 add real surface (two backends to test against a real database) and should wait for the owner's yes.

## Questions for the owner

1. **Postgres store as an extra?** Recommended: yes, `indah[postgres]` (psycopg 3, async), because most apps already run Postgres and Redis is a new service. Alternative: document how to write one (a recipe) and ship nothing.
2. **A `Bus` seam for `Topic`, with Redis and Postgres backends?** Recommended: yes, but after step 1, and only the Postgres side if Q1 is yes (one extra, one database). Alternative: keep "producer per replica" as the only answer.
3. **A non-Redis shared rate limit?** Recommended: no. Document ingress limits and dividing the rate.
4. **Close ADR-0043 Q1.** The guestbook runs on K3s behind Traefik, which is evidence that the owner's cluster uses cookie affinity (so the forwarder is not needed there). Only the owner can close that question.
