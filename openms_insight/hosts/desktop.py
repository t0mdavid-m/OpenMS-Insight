"""The server host as a desktop app's sidecar (ADR 0002).

The Tauri shell in ``desktop/`` starts this as a child process and shows the
page it serves in a native window. It is the server host
(``openms_insight.hosts.server``) with three differences for running on a
user's machine:

- it binds 127.0.0.1 on a free port and, once listening, prints one line to
  stdout that the shell waits for::

      OPENMS_INSIGHT_READY {"url": "http://127.0.0.1:53817/", "title": "Spectra"}

- it answers only requests addressed to that host and port, and WebSockets
  only from its own page, so a web page in the user's browser can neither
  reach it by DNS rebinding nor open its WebSocket;
- with ``--exit-with-stdin`` it exits when its stdin closes, which happens
  when the shell exits or crashes, so no server is left running.

Run an app the way the shell does::

    python -m openms_insight.hosts.desktop examples/server_app.py:app

The app is ``module:attribute`` or ``path/to/file.py:attribute``; the
attribute is an ``InsightServer`` or a function without arguments that returns
one (default attribute: ``app``). An app keeps its caches in ``data_dir()``.
Needs the ``server`` extra.
"""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import json
import os
import socket
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Union

if TYPE_CHECKING:
    from .server import InsightServer

READY = "OPENMS_INSIGHT_READY"

Target = Union["InsightServer", Callable[[], "InsightServer"]]


# --- Requests only from the app's own page ------------------------------------


class LocalOnly:
    """ASGI middleware: refuse requests not addressed to ``127.0.0.1:port``
    or ``localhost:port``, and WebSockets whose page is on another origin.

    A browser sends the Host it resolved and, on a WebSocket, the Origin of the
    page that opened it; a page on another site, or one that rebinds its own
    name to 127.0.0.1, gets neither past this check.
    """

    def __init__(self, app: Any, port: int):
        self.app = app
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.origins = {f"http://{host}" for host in self.hosts}

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = {
            k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]
        }
        allowed = headers.get("host", "") in self.hosts
        if scope["type"] == "websocket" and "origin" in headers:
            allowed = allowed and headers["origin"] in self.origins
        if allowed:
            await self.app(scope, receive, send)
        elif scope["type"] == "http":
            await send(
                {
                    "type": "http.response.start",
                    "status": 403,
                    "headers": [(b"content-type", b"text/plain")],
                }
            )
            await send({"type": "http.response.body", "body": b"Forbidden"})
        else:
            await send({"type": "websocket.close", "code": 1008})


# --- Loading the app -------------------------------------------------------------


def split_spec(spec: str) -> tuple[str, str]:
    """``(location, attribute)`` of ``location[:attribute]``; a Windows path
    keeps its drive letter (``C:\\apps\\app.py:app``)."""
    location, colon, attribute = spec.rpartition(":")
    if not colon or not attribute.isidentifier():
        return spec, ""
    return location, attribute


def load_target(spec: str) -> Target:
    """The ``InsightServer`` (or its factory) that ``spec`` names."""
    location, attribute = split_spec(spec)
    attribute = attribute or "app"
    if location.endswith(".py") or os.sep in location or "/" in location:
        path = Path(location).resolve()
        if not path.is_file():
            raise SystemExit(f"No app file at {path}")
        # Let the file import its neighbours, as `python file.py` would
        sys.path.insert(0, str(path.parent))
        module_spec = importlib.util.spec_from_file_location(path.stem, path)
        assert module_spec is not None and module_spec.loader is not None
        module = importlib.util.module_from_spec(module_spec)
        sys.modules[path.stem] = module
        module_spec.loader.exec_module(module)
    else:
        module = importlib.import_module(location)
    try:
        return getattr(module, attribute)
    except AttributeError:
        raise SystemExit(f"{location} has no {attribute!r}") from None


def resolve(target: Target) -> InsightServer:
    from .server import InsightServer

    server = (
        target()
        if callable(target) and not isinstance(target, InsightServer)
        else target
    )
    if not isinstance(server, InsightServer):
        raise SystemExit(f"Expected an InsightServer, got {type(server).__name__}")
    return server


# --- Where an app keeps its caches ------------------------------------------------

DATA_ENV = "OPENMS_INSIGHT_DATA"


def data_dir(name: str) -> Path:
    """A folder for an app's caches that lasts from one launch to the next.

    The installed desktop app sets ``OPENMS_INSIGHT_DATA`` to its own data
    folder, one per app version, so only the first launch of a version builds
    the caches. Elsewhere (``python -m openms_insight.hosts.desktop``, a
    development build) this is a new temporary folder, so changed data is
    never read from an old cache.
    """
    root = os.environ.get(DATA_ENV)
    if not root:
        return Path(tempfile.mkdtemp(prefix=f"openms_insight_{name}_"))
    path = Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


# --- Serving ---------------------------------------------------------------------


def _exit_with_stdin() -> None:
    """Exit the process once stdin reaches its end (the shell is gone)."""

    def watch() -> None:
        try:
            while sys.stdin.buffer.read(1024):
                pass
        finally:
            os._exit(0)

    threading.Thread(target=watch, name="exit-with-stdin", daemon=True).start()


def serve(
    server: InsightServer,
    *,
    port: int = 0,
    lib_dir: str | Path | None = None,
    elements: bool = False,
    exit_with_stdin: bool = False,
) -> None:
    """Serve ``server`` on 127.0.0.1 and announce its address on stdout.

    Args:
        port: The port; 0 picks a free one.
        lib_dir: The views built as a library (see ``InsightServer.app``).
        elements: Announce the ``/elements`` page (needs ``lib_dir``) instead
            of the page of iframes.
        exit_with_stdin: Exit when stdin closes.
    """
    try:
        import uvicorn
    except ImportError as err:
        from .server import _install_hint

        raise _install_hint() from err
    if elements and lib_dir is None:
        raise SystemExit("--elements needs --lib")
    if exit_with_stdin:
        _exit_with_stdin()

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", port))
    port = sock.getsockname()[1]

    app = LocalOnly(server.app(lib_dir), port)
    config = uvicorn.Config(app, log_level="warning", ws_max_size=64 * 1024 * 1024)
    uvi = uvicorn.Server(config)

    url = f"http://127.0.0.1:{port}/" + ("elements" if elements else "")
    ready = json.dumps({"url": url, "title": server.title})

    def announce() -> None:
        # Once Uvicorn listens, so the shell never loads a closed port
        while not uvi.started:
            if uvi.should_exit:
                return
            time.sleep(0.02)
        print(f"{READY} {ready}", flush=True)

    threading.Thread(target=announce, name="announce", daemon=True).start()
    uvi.run(sockets=[sock])


def main(argv: list[str] | None = None, target: Target | None = None) -> int:
    """Command line: ``python -m openms_insight.hosts.desktop APP [options]``.

    ``target`` stands in for APP in a frozen sidecar, which imports its app
    itself so that PyInstaller finds the app's imports.
    """
    parser = argparse.ArgumentParser(
        prog="python -m openms_insight.hosts.desktop",
        description="Serve an InsightServer app for the desktop shell.",
    )
    if target is None:
        parser.add_argument("app", help="module:attribute or path/to/file.py:attribute")
    parser.add_argument("--port", type=int, default=0, help="default: a free port")
    parser.add_argument(
        "--lib", help="the views built as a library (js/packages/views/lib)"
    )
    parser.add_argument(
        "--elements", action="store_true", help="show the /elements page"
    )
    parser.add_argument(
        "--exit-with-stdin", action="store_true", help="exit when stdin closes"
    )
    args = parser.parse_args(argv)
    server = resolve(target if target is not None else load_target(args.app))
    serve(
        server,
        port=args.port,
        lib_dir=args.lib,
        elements=args.elements,
        exit_with_stdin=args.exit_with_stdin,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
