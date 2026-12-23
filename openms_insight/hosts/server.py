"""A host without Streamlit: views in a plain web page, linked over WebSockets.

The proof for ADR 0002 that the engine and the views run without Streamlit.
Each view is the same bundle Streamlit uses, in its own iframe or as an
``<openms-insight-view>`` element, talking to this server over a WebSocket; the
server keeps one session store per page and answers every message directly,
with no script rerun.

    server = InsightServer(title="Spectra")
    server.add("spectra", spectra_table, height=300)
    server.add("spectrum", spectrum_plot)
    server.run(port=8000)

Needs the ``server`` extra (Starlette and Uvicorn). Views and server exchange
the messages of the view protocol (``openms_insight.contracts``,
docs/view-protocol.md): ``render``, ``selection`` and ``error`` to a view,
``select``, ``request``, ``event`` and ``annotate`` from it. A view is sent only what it does
not hold: data it was sent last is ``unchanged``, a table a component lists in
``_delta_tables`` goes as the rows that are new.

Data a view's component prepared is kept per session and view, by what it
depends on (``core.payload.payload_key``): a selection that leaves a view's
filters as they were costs that view no recomputation. A view that connects
with ``tables=binary`` is sent a render with tables as one binary frame, the
tables' Arrow bytes beside the message (``binary_frame``), a quarter
smaller than base64 and not decoded from text in the browser.
"""

from __future__ import annotations

import asyncio
import hashlib
import html
import json
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..contracts import ProtocolError, validate_to_engine, validate_to_view
from ..core.annotations import _store_component_annotations, decode_annotations
from ..core.messages import (
    arrow_ipc,
    is_frame,
    jsonable,
    selection_state,
    view_args,
    view_data,
)
from ..core.panel import panel_args
from ..core.payload import as_delta, hash_data, payload_key
from ..core.session import get_session_store, use_session_store
from ..core.state import StateManager
from ..core.user_annotations import ANNOTATION_EVENT, annotation_args, dispatch_event

if TYPE_CHECKING:
    from starlette.applications import Starlette
    from starlette.websockets import WebSocket

    from ..core.base import BaseComponent

DIST = Path(__file__).resolve().parent.parent / "js-component" / "dist"


def _install_hint() -> ImportError:
    return ImportError(
        "The server host needs Starlette and Uvicorn: "
        'pip install "openms-insight[server]"'
    )


# --- Payload encoding ----------------------------------------------------------


def _data_hash(data: dict[str, Any]) -> str:
    """Hash of a view's data: its tables and every other value it is sent.

    ``hash_data`` leaves out most ``_`` keys (e.g. the plot configuration),
    which the Streamlit bridge sends with every render; this host sends a
    view nothing when the hash is the one it holds, so they count here.
    """
    others = {k: v for k, v in data.items() if k.startswith("_") and not is_frame(v)}
    extra = json.dumps(jsonable(others), sort_keys=True, default=str)
    return hashlib.sha256(f"{hash_data(data)}|{extra}".encode()).hexdigest()


# Session store key: per view, (payload_key, prepared data, data hash) of the
# data its component prepared last
_PREPARED_KEY = "_srv_prepared"

# Tables in a binary frame start at multiples of this, so the browser reads
# their columns in place (Arrow buffers are 8-byte aligned)
_ALIGN = 8


def binary_frame(
    message: dict[str, Any], tables: list[tuple[str, str, bytes]]
) -> bytes:
    """A render whose tables travel beside it, as one binary WebSocket frame.

    ``message`` has ``{"arrow": ""}`` for each table; ``tables`` holds
    (kind, name, Arrow IPC bytes) for each, kind ``table`` or ``source`` as
    in ``core.messages.Encode``. The frame is a little-endian uint32, the
    length of a UTF-8 JSON header ``{"message": ..., "tables": [{"kind",
    "name", "offset", "length"}, ...]}``, the header, then the tables, each at
    its ``offset`` from the frame's start (docs/view-protocol.md).
    """

    def header(start: int) -> bytes:
        entries, offset = [], start
        for kind, name, raw in tables:
            entries.append(
                {"kind": kind, "name": name, "offset": offset, "length": len(raw)}
            )
            offset += -(-len(raw) // _ALIGN) * _ALIGN
        return json.dumps({"message": message, "tables": entries}).encode()

    # The header holds the offsets, which depend on the header's length
    start = 0
    while True:
        head = header(start)
        aligned = -(-(4 + len(head)) // _ALIGN) * _ALIGN
        if aligned == start:
            break
        start = aligned
    parts = [struct.pack("<I", len(head)), head, b"\0" * (start - 4 - len(head))]
    for _kind, _name, raw in tables:
        parts += [raw, b"\0" * (-len(raw) % _ALIGN)]
    return b"".join(parts)


# --- Sessions ------------------------------------------------------------------


@dataclass
class _View:
    component: BaseComponent
    height: int


@dataclass
class _Link:
    """One view's connection, and what it was sent."""

    socket: WebSocket
    # The data hash sent last; data of this hash goes as "unchanged"
    sent: str | None = None
    # The arguments sent last (JSON); unchanged with the data, the view is only
    # sent the selection
    args: str | None = None
    # Row hashes of the delta tables sent, by data hash (core.payload.as_delta)
    versions: dict[str, Any] = field(default_factory=dict)
    # Whether the view takes tables in binary frames (binary_frame)
    binary: bool = False
    # Which of the view's annotation changes were handled
    # (core.user_annotations.apply_annotation_event)
    annotations: dict[str, Any] = field(default_factory=dict)


@dataclass
class _Session:
    store: dict[str, Any] = field(default_factory=dict)
    links: dict[str, _Link] = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class InsightServer:
    """Serve components as linked views on one page, without Streamlit."""

    def __init__(self, title: str = "OpenMS-Insight"):
        self.title = title
        self._views: dict[str, _View] = {}
        self._sessions: dict[str, _Session] = {}

    def add(self, view_id: str, component: BaseComponent, height: int = 400) -> None:
        """Show ``component`` on the page, below the views added before it."""
        if not view_id or not view_id.replace("_", "").replace("-", "").isalnum():
            raise ValueError("view_id: letters, digits, '-' and '_' only")
        self._views[view_id] = _View(component, height)

    # --- Rendering (runs in a worker thread, inside the session's store) -------

    def _prepared(
        self, view_id: str, component: BaseComponent, manager: StateManager
    ) -> tuple[dict[str, Any], str]:
        """The data the component prepares for the state, and its hash; the
        data prepared last when what it depends on is as it was."""
        state = manager.get_state_for_vue()
        key = payload_key(component, state)
        held = get_session_store().setdefault(_PREPARED_KEY, {})
        entry = held.get(view_id)
        if entry is not None and entry[0] == key:
            return entry[1], entry[2]
        # Only what the key holds, as the Streamlit bridge passes it: data
        # read from other state would be kept past a change of it
        dependencies = component.get_state_dependencies()
        payload = component._prepare_vue_data({k: state.get(k) for k in dependencies})
        data_hash = _data_hash(payload)
        # Preparing may move the state it depends on (a table paging to the
        # selected row); the data is then the one for neither key
        if payload_key(component, manager.get_state_for_vue()) == key:
            held[view_id] = (key, payload, data_hash)
        else:
            held.pop(view_id, None)
        return payload, data_hash

    def _render(
        self,
        session_id: str,
        view_id: str,
        link: _Link,
        tables: list[tuple[str, str, bytes]] | None = None,
    ) -> dict[str, Any]:
        """The message a view is sent: a render, or only the selection when its
        arguments and data are the ones it holds.

        Given ``tables``, a list, the render's tables are appended to it as
        (kind, name, Arrow IPC bytes) and left empty in the message, for
        ``binary_frame``.
        """
        view = self._views[view_id]
        component = view.component
        manager = StateManager()
        state = manager.get_state_for_vue()

        initial_selection = getattr(component, "get_initial_selection", None)
        initial = (initial_selection(state) if initial_selection else None) or {}
        for identifier, value in initial.items():
            if manager.get_selection(identifier) is None:
                manager.set_selection(identifier, value)
        state = manager.get_state_for_vue()
        selection = selection_state(session_id, state)

        args = component._get_component_args()
        args["height"] = view.height
        if getattr(component, "_help", None):
            args["help"] = component._help
        if getattr(component, "_toolbar_settings", None):
            args["toolbarSettings"] = component._toolbar_settings
        # Which views full screen can show beside this one (core/panel.py)
        args["panel"] = panel_args(component, view_id)
        # Arguments that follow the state (e.g. the stepper's neighbours)
        state_args = getattr(component, "_state_args", None)
        if callable(state_args):
            args.update(state_args(state))
        # What people marked on the data the view shows, and which of the view's
        # own changes are kept
        args.update(annotation_args(component, state, link.annotations))
        filters = getattr(component, "_filters", None) or {}
        args = view_args(component, args)
        args_json = json.dumps(args, sort_keys=True)

        defaults = getattr(component, "_filter_defaults", None) or {}
        awaiting = any(
            state.get(identifier) is None and identifier not in defaults
            for identifier in filters
        )
        if awaiting:
            data: dict[str, Any] = {"status": "awaitingFilter"}
            link.sent = None
        else:
            payload, data_hash = self._prepared(view_id, component, manager)
            if data_hash == link.sent:
                if args_json == link.args:
                    return {"type": "selection", "selection": selection}
                data = {"status": "unchanged", "hash": data_hash}
            else:
                names = getattr(component, "_delta_tables", ())
                if names:
                    payload, link.versions = as_delta(
                        payload, names, link.versions, link.sent, data_hash
                    )
                if tables is None:
                    data = view_data(payload, data_hash)
                else:

                    def beside(kind: str, name: str, frame: Any) -> dict[str, str]:
                        tables.append((kind, name, arrow_ipc(frame)))
                        return {"arrow": ""}

                    data = view_data(payload, data_hash, encode=beside)
                link.sent = data_hash
        link.args = args_json
        return {
            "type": "render",
            "view": view_id,
            "args": args,
            "selection": selection,
            "data": data,
        }

    def _apply(self, view_id: str, message: dict[str, Any], link: _Link) -> bool:
        """Apply a select, event or annotate message of the view on ``link``;
        return whether views must redraw."""
        if message["type"] == "select":
            return StateManager().apply_changes(message["changes"], message["base"])
        # An event or annotations may change data beyond the state (a
        # component's own settings, annotations another view reads)
        get_session_store().pop(_PREPARED_KEY, None)
        if message["type"] == "event":
            return dispatch_event(
                self._views[view_id].component, message["event"], link.annotations
            )
        if message["type"] == "annotate":
            annotations = decode_annotations(message["annotations"])
            return _store_component_annotations(view_id, annotations)
        return False

    # --- Transport ---------------------------------------------------------------

    async def _send(
        self,
        session_id: str,
        session: _Session,
        view_id: str,
        only_new: bool = False,
    ) -> None:
        """Send a view its render, or the selection if it holds the rest.

        ``only_new``: nothing is sent to a view that would only get the
        selection, for a change that altered none.
        """
        link = session.links.get(view_id)
        if link is None:
            return

        def render() -> tuple[str, str | bytes]:
            tables: list[tuple[str, str, bytes]] | None = [] if link.binary else None
            with use_session_store(session.store):
                message = self._render(session_id, view_id, link, tables)
            validate_to_view(message)
            if tables:
                return message["type"], binary_frame(message, tables)
            return message["type"], json.dumps(message)

        kind, frame = await asyncio.to_thread(render)
        if only_new and kind == "selection":
            return
        if isinstance(frame, bytes):
            await link.socket.send_bytes(frame)
        else:
            await link.socket.send_text(frame)

    async def _connect(self, socket: WebSocket) -> None:
        view_id = socket.query_params.get("view", "")
        session_id = socket.query_params.get("session", "")
        if view_id not in self._views or not session_id:
            await socket.close(code=1008)
            return
        await socket.accept()
        session = self._sessions.setdefault(session_id, _Session())
        binary = socket.query_params.get("tables") == "binary"
        link = session.links[view_id] = _Link(socket, binary=binary)
        try:
            async with session.lock:
                await self._send(session_id, session, view_id)
            while True:
                text = await socket.receive_text()
                try:
                    message = validate_to_engine(json.loads(text))
                    if message["view"] != view_id:
                        raise ProtocolError(f"message.view: this is {view_id!r}")
                except (ValueError, ProtocolError) as err:
                    error = {"type": "error", "view": view_id, "message": str(err)}
                    await socket.send_text(json.dumps(error))
                    continue
                async with session.lock:
                    if message["type"] == "request":
                        # The view lacks data: send it in full
                        link.sent, link.args, link.versions = None, None, {}
                        await self._send(session_id, session, view_id)
                        continue

                    def apply(message: dict[str, Any] = message) -> bool:
                        with use_session_store(session.store):
                            return self._apply(view_id, message, link)

                    if await asyncio.to_thread(apply):
                        # What a view marked alters no selection: only the views
                        # it changes the arguments of are sent anything (the
                        # view itself, which is told what is kept, and views
                        # that show the same annotations)
                        marked = (
                            message["type"] == "event"
                            and message["event"].get("type") == ANNOTATION_EVENT
                        )
                        for other in list(session.links):
                            await self._send(session_id, session, other, marked)
        except Exception as err:  # disconnect or a closed socket
            if type(err).__name__ != "WebSocketDisconnect":
                raise
        finally:
            if session.links.get(view_id) is link:
                del session.links[view_id]
            if not session.links:
                self._sessions.pop(session_id, None)

    def _page(self) -> str:
        frames = "\n".join(
            f'<iframe data-view="{view_id}" style="height:{view.height}px"></iframe>'
            for view_id, view in self._views.items()
        )
        return _PAGE.format(title=html.escape(self.title), frames=frames)

    def _elements_page(self) -> str:
        elements = "\n".join(
            f'<openms-insight-view view="{view_id}" style="height:{view.height}px">'
            "</openms-insight-view>"
            for view_id, view in self._views.items()
        )
        return _ELEMENTS_PAGE.format(title=html.escape(self.title), elements=elements)

    def app(self, lib_dir: str | Path | None = None) -> Starlette:
        """The ASGI app: the page, the views' bundle and their WebSocket.

        Args:
            lib_dir: The views built as a library (``npm run build-lib`` in
                js/packages/views, its ``lib/`` folder). Given, the app also serves
                it at ``/lib/`` and a page at ``/elements`` that shows the
                views as ``<openms-insight-view>`` custom elements in one
                document instead of iframes.
        """
        try:
            from starlette.applications import Starlette
            from starlette.responses import HTMLResponse
            from starlette.routing import Mount, Route, WebSocketRoute
            from starlette.staticfiles import StaticFiles
        except ImportError as err:
            raise _install_hint() from err
        if not (DIST / "index.html").exists():
            raise FileNotFoundError(
                f"No built views at {DIST}: build js/packages/views"
            )

        async def page(request: Any) -> HTMLResponse:
            return HTMLResponse(self._page())

        async def elements_page(request: Any) -> HTMLResponse:
            return HTMLResponse(self._elements_page())

        routes = [
            Route("/", page),
            WebSocketRoute("/ws", self._connect),
            Mount("/view", StaticFiles(directory=DIST, html=True)),
        ]
        if lib_dir is not None:
            lib = Path(lib_dir)
            if not (lib / "openms-insight-views.js").exists():
                raise FileNotFoundError(f"No views library at {lib}: npm run build-lib")
            routes += [
                Route("/elements", elements_page),
                Mount("/lib", StaticFiles(directory=lib)),
            ]
        return Starlette(routes=routes)

    def run(
        self,
        host: str = "127.0.0.1",
        port: int = 8000,
        lib_dir: str | Path | None = None,
    ) -> None:
        """Serve until interrupted (``lib_dir``: see ``app``)."""
        try:
            import uvicorn
        except ImportError as err:
            raise _install_hint() from err
        uvicorn.run(self.app(lib_dir), host=host, port=port)


_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
<style>
  body {{ margin: 0 auto; max-width: 1100px; padding: 16px; font-family: sans-serif; }}
  iframe {{ display: block; width: 100%; border: 0; margin-bottom: 16px; }}
</style>
</head>
<body>
<h1>{title}</h1>
{frames}
<script>
  // One session per page load; every view of the page shares its selections
  const session = crypto.randomUUID()
  for (const frame of document.querySelectorAll('iframe[data-view]')) {{
    const view = encodeURIComponent(frame.dataset.view)
    frame.src = `view/index.html?host=ws&session=${{session}}&view=${{view}}`
  }}
  // A view reports the height it needs
  window.addEventListener('message', (event) => {{
    const data = event.data
    if (!data || data.type !== 'openms-insight:height') return
    const frame = document.querySelector(`iframe[data-view="${{CSS.escape(data.view)}}"]`)
    if (frame && data.height > 0) frame.style.height = `${{data.height}}px`
  }})
</script>
</body>
</html>
"""


_ELEMENTS_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{title}</title>
<link rel="stylesheet" href="lib/openms-insight-views.css">
<style>
  body {{ margin: 0 auto; max-width: 1100px; padding: 16px; font-family: sans-serif; }}
  openms-insight-view {{ margin-bottom: 16px; }}
</style>
</head>
<body>
<h1>{title}</h1>
{elements}
<script type="module">
  // One session per page load, for every view on it, set before the views load
  const session = crypto.randomUUID()
  const server = new URL('ws', location.href)
  server.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
  for (const element of document.querySelectorAll('openms-insight-view')) {{
    element.setAttribute('server', server.toString())
    element.setAttribute('session', session)
  }}
  await import('./lib/openms-insight-views.js')
</script>
</body>
</html>
"""
