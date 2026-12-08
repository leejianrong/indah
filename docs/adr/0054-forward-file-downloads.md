# ADR-0054: Forwarding file downloads between replicas

- Status: **Accepted** 2026-12-08 (owner: build it, with the answers below)
- Date: 2026-12-08
- Deciders: Jian (owner)
- Builds on: ADR-0017 (file-out), ADR-0043 (multi-replica, Tier C), IND-209 (peer forwarding)
- Closes: the known gap "file downloads are not forwarded" in 0.18.0 and 0.18.1

## Problem

`Session.serve_file(data, filename=, media_type=)` keeps the bytes in the owning pod's memory and returns
`api/file/<sid>/<token>`. A browser opens that link as a navigation (an `<a download>` or a new tab), so it
carries cookies but cannot set a header. With peer forwarding on a ClusterIP Service (no affinity) the link
can reach any pod. A pod that does not hold the session answers `404`, so the download fails even though the
tab works.

Events and uploads do not have this problem: the shell sends the route hint as `X-Indah-Route` and the
receiving pod passes the request on (IND-209).

## What already exists

- **The link already carries the hint.** `Session.serve_file` appends `?r=<route_hint>` whenever a route
  hint is set, for any transport. In `transport: "peers"` that is the signed `addr|port|issued_at` hint. So
  the receiving pod sees the owner's address in the query string today and does nothing with it
  (`_file` only calls `_replay_file`, which is Fly only).
- **The forward channel** (`POST /_indah/forward`) already verifies a MAC over a timestamp, a nonce, the
  sender, a kind, a content type, the body hash and the caller's principal, accepts it within 30 seconds and
  once, and runs the ordinary handler as that principal. `HttpForwarder` is a stdlib socket call with a
  2 second timeout and a 1 MB reply cap.
- **A holder serves its own files.** If the pod that receives the link holds the session, it serves it
  directly, as now. Only a miss needs a forward.

## Decision (proposed)

Add one forward kind, `file`, and reuse everything else.

1. **Receiver.** In `_file`, when the session is not held here, peer forwarding is on, and `?r=` verifies as
   a peer hint naming another pod: authenticate the caller (cookies are present on a navigation), then send
   a forward of kind `file` whose body is `<sid>/<token>`. No new signature function: `forward_signature`
   already covers kind, body and principal, so a captured forward cannot be turned into a different
   download, and the nonce and 30 second window stop a replay.
2. **Owner.** `_forward` accepts kind `file`, rebuilds the principal from the blob, and runs the same
   lookup `_file` does: `handle.owner == principal.id` on a secure app, token must be in that session's
   store, otherwise `404` (not yours looks the same as absent). It answers with the bytes, `Content-Type` and
   `Content-Disposition`.
3. **Relay.** The receiver returns the owner's status, body, media type and `Content-Disposition` to the
   browser. The link is unchanged, so the shell, the Studio and `serve_file` callers need no change and
   `protocol_version` stays 1.
4. **Failure.** The owner is unreachable or the hint is bad: the same JSON `409 owner_unreachable` the
   Fly path and the event path use. The owner no longer holds the session (rolled, or the address was
   reused): `404`. A download is a navigation, so there is no stream to reopen; the tab shows the failure
   and the user asks for the file again, and the new link carries the new owner's hint.
5. **Counters and audit.** The doctor's forwarded, ok, failed, received and refused counts include it. The
   audit record keeps `forwarded_by` for a file request on the owner.

## Two things the existing forwarder cannot do, and the choice

| Gap | Today | Proposal |
|---|---|---|
| Reply size | `MAX_REPLY` is 1,000,000 bytes: a reply is a few bytes of JSON | For kind `file`, buffer up to a larger cap (see Q1) and answer `413` beyond it |
| Reply headers | `forward()` returns `(status, body)` | Return the two headers a download needs. `Forwarder` is a `Protocol`, so the test `Loopback` and `HttpForwarder` both change |
| Timeout | 2 seconds for the whole call | A longer budget for kind `file` only (see Q1). An event keeps 2 s: it is not idempotent and a slow owner is a failure |

Buffering is the smallest thing that works. The owner already holds the whole file as `bytes`, so a relay
costs the receiver one transient copy per download in flight. Streaming the body in chunks would avoid that
copy but needs a response-streaming forwarder and backpressure handling; it can come later behind the same
`Forwarder` seam if a deployment serves very large files.

## Alternatives considered

- **Redirect the browser to the owner.** Not possible: the owner's address is a private pod IP.
- **Put file bytes in the shared `StateStore` (Redis).** Any pod could serve any link, but it moves
  megabytes into Redis, needs a lifetime and cleanup rule the session store does not have, and breaks the
  rule that peer forwarding moves no session state. It would also make downloads depend on Redis.
- **Cookie affinity (Tier A) or one replica.** Still correct and simpler where the ingress supports it
  (Traefik does). It stays the recommendation until ADR-0043 question 1 is answered. This ADR is for
  deployments that chose peer forwarding and do not want downloads to be the one thing that breaks.
- **Do nothing.** Valid. The cost is that `hosting-scale` keeps a known gap.

## Security

- **The URL now carries a working signed hint.** It already does today. It holds a private address and the
  app's port, signed, valid for 24 hours, and it opens nothing by itself: a forward also needs the caller's
  cookie and the unguessable file token. It does reach browser history, access logs and `Referer`; that is
  the same exposure as Fly's `?r=` and is no worse than the existing `sid` in the path.
- **The owner re-checks ownership.** The receiver authenticating is not enough. The owner compares the
  forwarded principal with the session owner, so a pod cannot be used to read another user's file.
- **No open relay.** The target comes only from a hint that verifies (signature, 24 hour age, private
  address, this app's port), never from a free `r=` value, so the SSRF rule from IND-209 holds.
- **Content.** `Content-Disposition: attachment` and the media type are the owner's, passed through; the
  receiver adds nothing the owner did not set. Note that `serve_file` does not sanitise `filename` today (a
  quote or line break goes into the header as given); the filename comes from the app author, but if it ever
  holds visitor input that is a separate bug, and the relay must not make it worse (it would copy the header
  as the owner sent it, so a card for it is cheap to add).

## Tests (failing first)

1. Two apps on the `Loopback` forwarder: a file made on pod A downloads through pod B with the same bytes,
   media type and filename.
2. Secure app: a different user's cookie through pod B gets `404`, and nothing is read on the owner.
3. A tampered or expired hint, a public address and a wrong port are not forwarded.
4. A forward for kind `file` replayed, or with a changed body, is refused.
5. Over the cap: `413`. Owner down: `409 owner_unreachable`. Owner replaced: `404`.
6. Real sockets on `127.0.0.1` and `127.0.0.2`, as the event tests do. Then a re-run on the k3s from IND-283
   with a download that lands on a non-owner pod (the control, today, is `404`).

## Decisions (owner, 2026-12-08)

1. **Build it.** The owner accepted the recommendation.
2. **Size and time: 32 MB and 30 seconds**, fixed constants for kind `file` only (`MAX_FILE_REPLY`,
   `FILE_TIMEOUT` in `forward.py`), not settings. It is a little above the 25 MB upload default, and the
   receiver holds one copy per download in flight, so a lower cap than the 64 MB first proposed. Above it:
   `413` and a message; streaming is the next step if larger files are needed.
3. **A session the owner lost answers `404`**, not the Fly path's JSON `409`. `409` is kept for an owner
   that cannot be reached.

Built as proposed. `Forwarder.forward` now returns `(status, body, headers)` and takes optional `max_reply`
and `timeout`; a reply over the limit raises `ReplyTooLarge`. `_file` splits into a lookup, `_serve_file`
(shared by the local and the forwarded path), and `_forward_file`.

## Effect on size and compatibility

Wire protocol unchanged, no new setting, no new dependency, off unless peer forwarding is on. The Python
source budget is checked in the PR (`make size`).

## Amendment (2026-12-08): the run on a real cluster

The build from `main` (0.18.1 plus this change) ran on the single-node k3s, 3 replicas, a ClusterIP Service
(no affinity), no Redis. A client in the cluster opened a stream, clicked a button that made a 4.6 MB file,
then fetched the download link 30 times through the Service, so each request could reach any pod.

| Check | Result |
|---|---|
| link with the `?r=` hint removed (control) | 18 of 30 `404` (the pods that do not hold the session), 12 `200` |
| link as served (with the hint) | 30 of 30 `200`, 4.6 MB each, `Content-Disposition: attachment; filename="report.txt"` |
| owner pod force-deleted, then 8 requests | 8 of 8 `409 owner_unreachable` |

**A bug the kill found, fixed before release.** The first run of the kill test took **14.3 s** for the first
request (then 3.1 s). A dead pod's address can swallow the connection attempt, and the file's 30 second
budget applied to connecting as well, so an unreachable owner cost a download far more than the 2 seconds an
event costs. `HttpForwarder` now limits connecting to `CONNECT_TIMEOUT` (2 s) whatever the call's total
budget is; the 30 seconds is for the transfer. After the fix every request answered `409` in 2.0 s. A
real-socket test with a connect that never completes covers it (red before the fix).

What the run does not show: one node, no ingress or Tunnel, a synthetic client, and files of 4.6 MB (the 32
MB cap is tested with the loopback and real-socket tests, not on the cluster). The owner's own cluster and a
real browser download are still to do.
