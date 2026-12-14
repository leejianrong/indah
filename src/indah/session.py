"""A session ties a component tree to the reactive graph and the wire protocol.

It assigns stable node ids, produces the ``init`` snapshot, wires one effect per
reactive prop (so a signal change emits a patch for exactly that node), and
dispatches client events back into the graph.

Slice 3 makes dispatch async-aware (ADR-0011). A handler runs in one of two emit
modes:

- **sync dispatch** (a slider drag, a synchronous button click): mutations are
  collected into a coalescing sink and returned to the caller, which broadcasts
  them as one patch.
- **live** (an async handler between its awaits, or a StreamText being fed):
  there is no sink, so each change is published to the hub immediately, in order.

Because the reactive scheduler is synchronous and never awaits mid-flush, the
event loop only interleaves handlers at quiescent points, so concurrent async
handlers need no locking. A handler that raises does not take the UI down: the
traceback is logged and a short toast message is pushed to the client (Q-fail).

A ``Session`` is one viewer's reactive graph. Slice C gives each browser tab its
own via the session-store seam (``session_store.py``, ADR-0010), so concurrent
viewers stay isolated; ``app.py`` reaches a session only through that store, keyed
by the id the shell sends. A ``Session`` binds to its own ``Hub`` there, so its
live emits reach only that viewer's stream.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import secrets
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field
from typing import Any

from .authz import Forbidden
from .components import Component, walk
from .context import Context
from .protocol import TOAST_TARGET, error_message, patch_message, toast_message
from .reactive import Computation, batch, effect
from .transport import Hub

logger = logging.getLogger("indah")

# The id of the session whose factory is running, set by the store so a file served while the tree
# is wired inside ``Session(...)`` already carries the right id (the store stamps it afterwards).
_BUILDING_ID: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "indah_building_session_id", default=None
)


@dataclass
class DispatchResult:
    """The outcome of a handled event.

    ``changes`` are the patches from synchronous mutations (broadcast by the
    caller). ``coro`` is set when the handler is async and must be awaited as a
    background task, so the POST returns immediately and the work streams over SSE.
    """

    changes: list[dict[str, Any]] = field(default_factory=list)
    coro: Coroutine[Any, Any, Any] | None = None
    transient: list[dict[str, Any]] = field(default_factory=list)  # secrets: send, never record
    forbidden: bool = False  # the handler refused the caller (guard / ctx.require): answer 403


class Session:
    def __init__(self, root: Component) -> None:
        self.root = root
        self._by_id: dict[str, Component] = {}
        self._effects: list[Computation] = []
        # When set (during sync dispatch), reactive updates collect here as
        # {node_id: {prop: value}}. When None, updates emit live to the hub.
        self._sink: dict[str, dict[str, Any]] | None = None
        self._hub: Hub | None = None
        # Strong refs to running async-handler tasks so they are not GC'd.
        self._tasks: set[asyncio.Task[Any]] = set()
        # Unsubscribe callbacks for Stream-bound props (IND-90), run on close.
        self._stream_offs: list[Callable[[], None]] = []
        # File-out (ADR-0017): bytes handed back to this viewer, keyed by an
        # unguessable token and served at api/file/<session_id>/<token>. The store
        # stamps session_id so the URL routes back to this session; "default" is the
        # id-less fallback (a single-shared app resolves any id to its one session).
        self.session_id: str = _BUILDING_ID.get() or "default"
        # The route hint (IND-197) a minted file URL carries as ``?r=``, so a misrouted GET can be
        # sent to this session's machine. Empty when the hint is off.
        self.route_hint: str = ""
        # Called once per handler exception (IND-212, the /metrics error count); set by the store.
        self.on_error: Callable[[], None] | None = None
        # The Context the store built this session with (None for a hand-built or
        # shared session); ``close`` runs its on_close callbacks.
        self.ctx: Context | None = None
        self._files: dict[str, tuple[bytes, str, str]] = {}

        self._assign_ids()
        self._wire()

    # -- setup ---------------------------------------------------------------

    def _assign_ids(self) -> None:
        for index, component in enumerate(walk(self.root)):
            component.id = f"n{index}"
            self._by_id[component.id] = component

    def _wire(self) -> None:
        for component in walk(self.root):
            bind = getattr(component, "bind", None)
            if callable(bind):  # StreamText, Download, Chart, Heatmap, FeatureMaps' mosaic, ...
                bind(self)
            streams = component.stream_props()
            for prop_name, getter in component.reactive_props().items():
                if prop_name in streams:
                    self._bind_stream(component.id, prop_name, getter, *streams[prop_name])
                else:
                    self._effects.append(self._make_effect(component.id, prop_name, getter))

    def _make_effect(self, node_id: str, prop_name: str, getter):
        state = {"initialised": False}

        def run() -> None:
            value = getter()  # reads signals -> subscribes this effect
            if state["initialised"]:
                self._emit(node_id, prop_name, value)
            else:
                state["initialised"] = True

        return effect(run)

    def _bind_stream(self, node_id: str, prop: str, getter, stream, to_wire) -> None:
        """Send a Stream-bound prop as append patches, not whole-prop replaces (IND-90).

        Inside a synchronous dispatch an append is folded into the collected sink as a
        full replace (correct, and rare); live, it is queued on the hub, which coalesces
        a burst into one patch. A ``set``/``clear`` is always a replace.
        """

        def on_change(kind: str, rows: list) -> None:
            if kind == "append" and self._sink is None:
                if self._hub is not None:
                    self._hub.queue_append(node_id, prop, to_wire(rows), trim=stream.limit)
                return
            if self._sink is not None:
                self._sink.setdefault(node_id, {})[prop] = getter()
            elif self._hub is not None:
                self._hub.flush()  # held appends first: a replace supersedes them in order
                self.emit_props(node_id, {prop: getter()})

        self._stream_offs.append(stream.listen(on_change))

    def bind_hub(self, hub: Hub) -> None:
        """Attach the hub so live (async/streaming) emits reach clients."""
        self._hub = hub

    # -- file-out (ADR-0017) -------------------------------------------------

    _MAX_FILES = 64  # bound the per-session file store (drop oldest beyond this)

    def serve_file(self, data: bytes, *, filename: str, media_type: str) -> str:
        """Register bytes for download and return the URL that serves them.

        The URL is relative (``api/file/<session_id>/<token>``) so it resolves
        behind Colab/Runpod proxy base paths. The token is unguessable, and the
        store is bounded so a long-running session does not grow without limit.
        """
        token = secrets.token_urlsafe(16)
        self._files[token] = (bytes(data), str(filename), str(media_type))
        while len(self._files) > self._MAX_FILES:
            oldest = next(iter(self._files))
            del self._files[oldest]
        url = f"api/file/{self.session_id}/{token}"
        return f"{url}?r={self.route_hint}" if self.route_hint else url

    def get_file(self, token: str) -> tuple[bytes, str, str] | None:
        """The ``(data, filename, media_type)`` for a token, or ``None``."""
        return self._files.get(token)

    # -- emit paths ----------------------------------------------------------

    def _emit(self, node_id: str, prop_name: str, value: Any) -> None:
        """A reactive effect fired. Collect it (sync dispatch) or send it live."""
        if self._sink is not None:
            self._sink.setdefault(node_id, {})[prop_name] = value
        else:
            self.emit_props(node_id, {prop_name: value})

    def _split_ephemeral(self, node_id: str, props: dict[str, Any]) -> tuple[dict, dict]:
        """``(recordable, transient)``: an ephemeral prop holding a value is transient; its
        clearing (``None``) carries no secret and stays recordable (ADR-0036)."""
        component = self._by_id.get(node_id)
        eph = component.ephemeral if component is not None else frozenset()
        if not eph:
            return props, {}
        transient = {k: v for k, v in props.items() if k in eph and v is not None}
        return {k: v for k, v in props.items() if k not in transient}, transient

    def emit_props(self, node_id: str, props: dict[str, Any]) -> None:
        """Publish a prop replace/merge for one node immediately (live path)."""
        if self._hub is None:
            return
        kept, transient = self._split_ephemeral(node_id, props)
        if kept:
            self._hub.publish(patch_message([{"target": node_id, "props": kept}]))
        if transient:
            self._hub.publish(
                patch_message([{"target": node_id, "props": transient}]), record=False
            )

    def emit_append(self, node_id: str, prop: str, delta: Any) -> None:
        """Publish an append delta for one node immediately (streaming path).

        The delta is a string for text streaming (``StreamText``) or a list of rows
        for point streaming (``Chart``); the shell concatenates by type."""
        if self._hub is not None:
            self._hub.publish(patch_message([{"target": node_id, "append": {prop: delta}}]))

    def _report_error(self, exc: BaseException) -> None:
        """Log the traceback server-side and push a toast to clients; UI stays live."""
        if isinstance(exc, Forbidden):  # a refusal, not a bug: no trace, a plain warning
            logger.warning("indah refused an event: %s", exc)
            if self._hub is not None:
                self._hub.publish(toast_message("You are not allowed to do that.", "warn", 4.0))
            return
        logger.exception("indah handler raised", exc_info=exc)
        if self.on_error is not None:
            self.on_error()
        if self._hub is not None:
            self._hub.publish(error_message(f"{type(exc).__name__}: {exc}"))

    # -- wire protocol -------------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        """The full component tree as JSON, for the ``init`` message."""
        return self.root.to_json()

    def find(self, component_id: str) -> Component | None:
        """The component with this node id, or ``None``."""
        return self._by_id.get(component_id)

    def dispatch(
        self, component_id: str, event: str, payload: dict[str, Any]
    ) -> DispatchResult | None:
        """Apply a client event.

        Returns ``None`` if the component/event is unhandled, otherwise a
        :class:`DispatchResult`. A synchronous handler's mutations come back in
        ``.changes``; an async handler comes back as ``.coro`` for the caller to
        spawn. A synchronous handler that raises is reported (toast + log) and
        returns an empty result so the UI stays live.
        """
        component = self._by_id.get(component_id)
        if component is None and component_id == TOAST_TARGET and self.ctx is not None:
            component = self.ctx._toast_actions  # a toast's action button (IND-160)  # noqa: SLF001
        if component is None:
            return None
        if getattr(
            component, "locked", bool
        )():  # a disabled control: a forged or raced event is dropped
            return DispatchResult()

        self._sink = {}
        outcome: dict[str, Any] = {"ret": False}

        def apply() -> None:
            outcome["ret"] = component.handle(event, payload or {})

        try:
            batch(apply)
        except Exception as exc:  # a synchronous handler blew up
            self._sink = None
            self._report_error(exc)
            return DispatchResult(forbidden=isinstance(exc, Forbidden))  # UI stays live
        finally:
            collected = self._sink
            self._sink = None

        ret = outcome["ret"]
        if ret is False:
            return None  # unknown event for this component

        changes: list[dict[str, Any]] = []
        transient: list[dict[str, Any]] = []
        for nid, props in collected.items():
            kept, secret = self._split_ephemeral(nid, props)
            if kept:
                changes.append({"target": nid, "props": kept})
            if secret:
                transient.append({"target": nid, "props": secret})
        coro = ret if asyncio.iscoroutine(ret) else None
        return DispatchResult(changes=changes, transient=transient, coro=coro)

    def spawn(self, coro: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
        """Run an async handler in the background; report any exception as a toast."""
        task = asyncio.create_task(self._run_handler(coro))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _run_handler(self, coro: Coroutine[Any, Any, Any]) -> None:
        try:
            await coro
        except Exception as exc:
            self._report_error(exc)

    def close(self) -> None:
        """End the session: cancel its tasks, then run ``ctx.on_close`` callbacks.

        Called by the store on discard, LRU eviction and idle reaping. Idempotent."""
        self.cancel_tasks()
        for off in self._stream_offs:
            off()
        self._stream_offs.clear()
        self.forget_ephemeral()
        if self.ctx is not None:
            self.ctx.close()

    def forget_ephemeral(self) -> None:
        """Clear every ephemeral (secret) prop: the session is ending, or a tab is about to be
        sent a fresh ``init`` that cannot carry them (ADR-0036)."""
        for component in walk(self.root):
            if component.ephemeral:
                try:
                    component.forget()
                except Exception:
                    logger.exception("indah component forget raised")

    def cancel_tasks(self) -> None:
        """Cancel every running async-handler task (ADR-0024).

        Called when a session is evicted (idle-timeout/LRU) so an abandoned
        background loop -- a chatbot generation, a diffusion/training loop --
        actually stops instead of running forever with nowhere to deliver patches.
        """
        for task in list(self._tasks):
            task.cancel()
