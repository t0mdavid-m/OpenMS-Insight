"""A host without Streamlit: views in a plain web page, linked over WebSockets.

The proof for ADR 0002 that the engine and the views run without Streamlit.
Each view is the same bundle Streamlit uses, in its own iframe, talking to this
server over a WebSocket; the server keeps one session store per page and
answers every message directly, with no script rerun.

    server = InsightServer(title="Spectra")
    server.add("spectra", spectra_table, height=300)
    server.add("spectrum", spectrum_plot)
    server.run(port=8000)

Needs the ``server`` extra (Starlette and Uvicorn). The payload a view receives
is the one ``rendering/bridge.py`` sends to Streamlit, with tables as Arrow IPC;
moving both hosts to the protocol messages of ``openms_insight.contracts`` is a
later step.
"""

from __future__ import annotations

import asyncio
import base64
import html
import json
import math
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..core.session import use_session_store
from ..core.state import StateManager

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


def _encode_table(frame: Any) -> dict[str, str]:
    """A pandas or polars DataFrame as {"__arrow__": base64 Arrow IPC stream}."""
    import pyarrow as pa

    if hasattr(frame, "to_arrow"):  # polars
        table = frame.to_arrow()
    else:
        table = pa.Table.from_pandas(frame, preserve_index=False)
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    return {"__arrow__": base64.b64encode(sink.getvalue().to_pybytes()).decode()}


def _jsonable(value: Any) -> Any:
    """Plain JSON: tables encoded, numpy scalars unwrapped, NaN and inf as null."""
    if hasattr(value, "to_arrow") or type(value).__name__ == "DataFrame":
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


# --- Sessions ------------------------------------------------------------------


@dataclass
class _View:
    component: BaseComponent
    height: int


@dataclass
class _Session:
    store: dict[str, Any] = field(default_factory=dict)
    sockets: dict[str, WebSocket] = field(default_factory=dict)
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

    def _render(self, view_id: str) -> dict[str, Any]:
        """The render a view receives: its arguments, data and the selection."""
        view = self._views[view_id]
        component = view.component
        manager = StateManager()
        state = manager.get_state_for_vue()

        initial = component.get_initial_selection(state) or {}
        for identifier, value in initial.items():
            if manager.get_selection(identifier) is None:
                manager.set_selection(identifier, value)
        state = manager.get_state_for_vue()

        args = component._get_component_args()
        args["height"] = view.height
        if getattr(component, "_help", None):
            args["help"] = component._help
        if getattr(component, "_toolbar_settings", None):
            args["toolbarSettings"] = component._toolbar_settings
        args.update(component._state_args(state))

        filters = getattr(component, "_filters", None) or {}
        defaults = getattr(component, "_filter_defaults", None) or {}
        awaiting = any(
            state.get(identifier) is None and identifier not in defaults
            for identifier in filters
        )
        payload: dict[str, Any] = {
            "components": [[{"componentArgs": args}]],
            "selection_store": state,
            "awaitingFilter": awaiting,
        }
        if awaiting:
            payload.update(hash="awaiting_filter", dataChanged=False)
        else:
            data = component._prepare_vue_data(state)
            payload.update(data)
            payload.update(
                hash=str(data.get("_hash") or uuid.uuid4().hex), dataChanged=True
            )
        return {"type": "render", "args": _jsonable(payload)}

    def _apply(self, view_id: str, state: dict[str, Any]) -> bool:
        """Apply what a view sent; return whether other views must redraw."""
        manager = StateManager()
        changed = manager.update_from_vue(
            {k: v for k, v in state.items() if not k.startswith("_")}
        )
        event = state.get("_event")
        if isinstance(event, dict):
            changed = self._views[view_id].component._handle_event(event) or changed
        return changed

    # --- Transport ---------------------------------------------------------------

    async def _send(self, session: _Session, view_id: str) -> None:
        socket = session.sockets.get(view_id)
        if socket is None:
            return

        def render() -> dict[str, Any]:
            with use_session_store(session.store):
                return self._render(view_id)

        message = await asyncio.to_thread(render)
        await socket.send_text(json.dumps(message))

    async def _connect(self, socket: WebSocket) -> None:
        view_id = socket.query_params.get("view", "")
        session_id = socket.query_params.get("session", "")
        if view_id not in self._views or not session_id:
            await socket.close(code=1008)
            return
        await socket.accept()
        session = self._sessions.setdefault(session_id, _Session())
        session.sockets[view_id] = socket
        try:
            async with session.lock:
                await self._send(session, view_id)
            while True:
                state = json.loads(await socket.receive_text())
                if not isinstance(state, dict):
                    continue
                async with session.lock:

                    def apply(state: dict[str, Any] = state) -> bool:
                        with use_session_store(session.store):
                            return self._apply(view_id, state)

                    changed = await asyncio.to_thread(apply)
                    if changed:
                        for other in list(session.sockets):
                            await self._send(session, other)
                    elif state.get("_requestData"):
                        await self._send(session, view_id)
        except Exception as err:  # disconnect or a closed socket
            if type(err).__name__ != "WebSocketDisconnect":
                raise
        finally:
            if session.sockets.get(view_id) is socket:
                del session.sockets[view_id]
            if not session.sockets:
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
