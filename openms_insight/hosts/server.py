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
``select``, ``request`` and ``event`` from it. A view is sent only what it does
not hold: data it was sent last is ``unchanged``, a table a component lists in
``_delta_tables`` goes as the rows that are new.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..contracts import ProtocolError, validate_to_engine, validate_to_view
from ..core.panel import panel_args
from ..core.payload import as_delta, hash_data
from ..core.session import use_session_store
from ..core.state import StateManager

if TYPE_CHECKING:
    from starlette.applications import Starlette
    from starlette.websockets import WebSocket

    from ..core.base import BaseComponent

DIST = Path(__file__).resolve().parent.parent / "js-component" / "dist"

# Keys of the selection state that are not selections
_STATE_META = frozenset({"id", "counter", "selection_counter", "pagination_counter"})


def _install_hint() -> ImportError:
    return ImportError(
        "The server host needs Starlette and Uvicorn: "
        'pip install "openms-insight[server]"'
    )


# --- Payload encoding ----------------------------------------------------------


def _is_frame(value: Any) -> bool:
    return hasattr(value, "to_arrow") or type(value).__name__ == "DataFrame"


def _encode_table(frame: Any) -> dict[str, str]:
    """A pandas or polars DataFrame as {"arrow": base64 Arrow IPC stream}."""
    import pyarrow as pa

    if hasattr(frame, "to_arrow"):  # polars
        table = frame.to_arrow()
    else:
        table = pa.Table.from_pandas(frame, preserve_index=False)
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    return {"arrow": base64.b64encode(sink.getvalue().to_pybytes()).decode()}


def _jsonable(value: Any) -> Any:
    """Plain JSON: numpy scalars and arrays unwrapped, NaN and inf as null."""
    if _is_frame(value):
        return _encode_table(value)
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if hasattr(value, "tolist") and not isinstance(value, (str, bytes)):
        return _jsonable(value.tolist())  # numpy arrays and scalars
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _data_hash(data: dict[str, Any]) -> str:
    """Hash of a view's data: its tables and every other value it is sent.

    ``hash_data`` leaves out most ``_`` keys (e.g. the plot configuration),
    which the Streamlit bridge sends with every render; this host sends a
    view nothing when the hash is the one it holds, so they count here.
    """
    others = {k: v for k, v in data.items() if k.startswith("_") and not _is_frame(v)}
    extra = json.dumps(_jsonable(others), sort_keys=True, default=str)
    return hashlib.sha256(f"{hash_data(data)}|{extra}".encode()).hexdigest()


def _view_data(payload: dict[str, Any], data_hash: str) -> dict[str, Any]:
    """A view's data payload as the protocol's ViewData."""
    delta = payload.get("_delta")
    sources: dict[str, Any] = {}
    tables: dict[str, Any] = {}
    values: dict[str, Any] = {}
    for key, value in payload.items():
        if key in ("_delta", "_hash"):
            continue
        name = key.removesuffix("__src").removesuffix("__add")
        if delta and name in delta["tables"] and key != name:
            target = sources if key.endswith("__src") else tables
            target[name] = _encode_table(value)
        elif _is_frame(value):
            tables[key] = _encode_table(value)
        else:
            values[key] = _jsonable(value)
    data: dict[str, Any] = {"hash": data_hash, "tables": tables}
    if values:
        data["values"] = values
    if delta:
        data["delta"] = {"base": delta["base"], "sources": sources}
    return data


def _selection(session_id: str, state: dict[str, Any]) -> dict[str, Any]:
    """The protocol's SelectionState of a StateManager state."""
    return {
        "session": session_id,
        "revision": int(state.get("counter", 0)),
        "values": {
            key: _jsonable(value)
            for key, value in state.items()
            if key not in _STATE_META and value is not None
        },
    }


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

    def _render(self, session_id: str, view_id: str, link: _Link) -> dict[str, Any]:
        """The message a view is sent: a render, or only the selection when its
        arguments and data are the ones it holds."""
        view = self._views[view_id]
        component = view.component
        manager = StateManager()
        state = manager.get_state_for_vue()

        initial = component.get_initial_selection(state) or {}
        for identifier, value in initial.items():
            if manager.get_selection(identifier) is None:
                manager.set_selection(identifier, value)
        state = manager.get_state_for_vue()
        selection = _selection(session_id, state)

        args = component._get_component_args()
        args["height"] = view.height
        if getattr(component, "_help", None):
            args["help"] = component._help
        if getattr(component, "_toolbar_settings", None):
            args["toolbarSettings"] = component._toolbar_settings
        # Which views full screen can show beside this one (core/panel.py)
        args["panel"] = panel_args(component, view_id)
        args.update(component._state_args(state))
        filters = getattr(component, "_filters", None) or {}
        kind = args.pop("componentType", type(component).__name__)
        view_args = _jsonable(
            {
                **args,
                "component": kind,
                "interactivity": getattr(component, "_interactivity", None) or {},
                "filters": filters,
            }
        )
        args_json = json.dumps(view_args, sort_keys=True)

        defaults = getattr(component, "_filter_defaults", None) or {}
        awaiting = any(
            state.get(identifier) is None and identifier not in defaults
            for identifier in filters
        )
        if awaiting:
            data: dict[str, Any] = {"status": "awaitingFilter"}
            link.sent = None
        else:
            payload = component._prepare_vue_data(state)
            data_hash = _data_hash(payload)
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
                data = _view_data(payload, data_hash)
                link.sent = data_hash
        link.args = args_json
        return {
            "type": "render",
            "view": view_id,
            "args": view_args,
            "selection": selection,
            "data": data,
        }

    def _apply(self, view_id: str, message: dict[str, Any]) -> bool:
        """Apply a select or event message; return whether views must redraw."""
        if message["type"] == "select":
            return StateManager().apply_changes(message["changes"], message["base"])
        if message["type"] == "event":
            return bool(self._views[view_id].component._handle_event(message["event"]))
        return False

    # --- Transport ---------------------------------------------------------------

    async def _send(self, session_id: str, session: _Session, view_id: str) -> None:
        link = session.links.get(view_id)
        if link is None:
            return

        def render() -> dict[str, Any]:
            with use_session_store(session.store):
                return validate_to_view(self._render(session_id, view_id, link))

        message = await asyncio.to_thread(render)
        await link.socket.send_text(json.dumps(message))

    async def _connect(self, socket: WebSocket) -> None:
        view_id = socket.query_params.get("view", "")
        session_id = socket.query_params.get("session", "")
        if view_id not in self._views or not session_id:
            await socket.close(code=1008)
            return
        await socket.accept()
        session = self._sessions.setdefault(session_id, _Session())
        link = session.links[view_id] = _Link(socket)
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
                            return self._apply(view_id, message)

                    if await asyncio.to_thread(apply):
                        for other in list(session.links):
                            await self._send(session_id, session, other)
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
                js-component, its ``lib/`` folder). Given, the app also serves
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
            raise FileNotFoundError(f"No built views at {DIST}: build js-component")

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
