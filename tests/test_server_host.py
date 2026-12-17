"""The WebSocket host links views without Streamlit (ADR 0002).

Runs the app under Uvicorn and connects real WebSocket clients: two views of one
page share a session, a selection in one redraws the other, and a second page
has its own. (Starlette's test client runs every socket on its own event loop,
which a server that sends to one socket from another's handler cannot use.)
"""

import base64
import json
import socket as socket_module
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import polars as pl
import pyarrow as pa
import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")
pytest.importorskip("uvicorn")
pytest.importorskip("websockets")

import uvicorn  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402
from websockets.sync.client import connect  # noqa: E402

from openms_insight import LinePlot, Table  # noqa: E402
from openms_insight.hosts import server as server_module  # noqa: E402
from openms_insight.hosts.server import InsightServer, _jsonable  # noqa: E402


@pytest.fixture
def dist(tmp_path, monkeypatch):
    """A stand-in for the built views, so the test needs no npm build."""
    root = tmp_path / "dist"
    root.mkdir()
    (root / "index.html").write_text("<!DOCTYPE html><title>views</title>")
    monkeypatch.setattr(server_module, "DIST", root)
    return root


@pytest.fixture
def app(dist, tmp_path: Path):
    spectra = pl.DataFrame({"scan_id": [1, 2], "rt": [1.0, 2.0]})
    peaks = pl.DataFrame(
        {
            "scan_id": [1, 1, 2, 2],
            "peak_id": [0, 1, 2, 3],
            "mz": [100.0, 200.0, 100.0, 200.0],
            "intensity": [1.0, 2.0, 30.0, 40.0],
        }
    )
    server = InsightServer(title="Test page")
    server.add(
        "spectra",
        Table(
            cache_id="srv_spectra",
            cache_path=str(tmp_path),
            data=spectra.lazy(),
            interactivity={"spectrum": "scan_id"},
        ),
        height=250,
    )
    server.add(
        "spectrum",
        LinePlot(
            cache_id="srv_peaks",
            cache_path=str(tmp_path),
            data=peaks.lazy(),
            filters={"spectrum": "scan_id"},
            x_column="mz",
            y_column="intensity",
        ),
    )
    return server.app()


@pytest.fixture
def url(app):
    """The app served by Uvicorn on a free port, as ws://host:port."""
    with socket_module.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started:
        assert time.monotonic() < deadline, "server did not start"
        time.sleep(0.05)
    yield f"ws://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=10)


@contextmanager
def _view(url: str, view: str, session: str):
    with connect(f"{url}/ws?view={view}&session={session}", open_timeout=10) as ws:
        yield ws


def _table(encoded: dict) -> pa.Table:
    raw = base64.b64decode(encoded["__arrow__"])
    return pa.ipc.open_stream(raw).read_all()


def _args(socket) -> dict:
    message = json.loads(socket.recv(timeout=20))
    assert message["type"] == "render"
    return message["args"]


def test_page_lists_the_views(app):
    client = TestClient(app)
    page = client.get("/").text
    assert 'data-view="spectra"' in page and 'data-view="spectrum"' in page
    assert client.get("/view/index.html").status_code == 200


def test_unknown_view_is_refused(app):
    client = TestClient(app)
    with pytest.raises(Exception):  # noqa: B017 - the socket closes with 1008
        with client.websocket_connect("/ws?view=nope&session=s") as socket:
            socket.receive_text()


def test_selection_in_one_view_redraws_the_other(url):
    with _view(url, "spectra", "a") as table, _view(url, "spectrum", "a") as plot:
        first_table = _args(table)
        assert first_table["components"][0][0]["componentArgs"]["height"] == 250
        assert _table(first_table["tableData"]).num_rows == 2

        first_plot = _args(plot)
        state = first_plot["selection_store"]
        # The table selects its first row on load, so the plot has data at once
        assert state["spectrum"] == 1
        assert _table(first_plot["plotData"]).column("intensity").to_pylist() == [
            1.0,
            2.0,
        ]

        table.send(
            json.dumps(
                {
                    "id": state["id"],
                    "counter": state["counter"] + 1,
                    "selection_counter": state["selection_counter"] + 1,
                    "pagination_counter": state["pagination_counter"],
                    "spectrum": 2,
                }
            )
        )
        assert _args(table)["selection_store"]["spectrum"] == 2
        redrawn = _args(plot)
        assert redrawn["selection_store"]["spectrum"] == 2
        assert _table(redrawn["plotData"]).column("intensity").to_pylist() == [
            30.0,
            40.0,
        ]


def test_pages_have_their_own_selection(url):
    with _view(url, "spectra", "a") as first:
        state = _args(first)["selection_store"]
        first.send(
            json.dumps(
                {
                    "id": state["id"],
                    "counter": state["counter"] + 1,
                    "selection_counter": state["selection_counter"] + 1,
                    "pagination_counter": state["pagination_counter"],
                    "spectrum": 2,
                }
            )
        )
        assert _args(first)["selection_store"]["spectrum"] == 2
        with _view(url, "spectrum", "b") as other:
            assert _args(other)["selection_store"].get("spectrum") != 2


def test_jsonable_has_no_nan_or_numpy():
    import numpy as np

    encoded = _jsonable({"a": float("nan"), "b": np.int64(3), "c": np.array([1.5])})
    assert json.loads(json.dumps(encoded, allow_nan=False)) == {
        "a": None,
        "b": 3,
        "c": [1.5],
    }


def test_elements_page_serves_the_views_library(app, tmp_path, dist):
    from openms_insight.hosts.server import InsightServer

    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "openms-insight-views.js").write_text("export {}")
    (lib / "openms-insight-views.css").write_text("")
    server = InsightServer(title="Elements")
    server.add(
        "spectra",
        Table(
            cache_id="el_t",
            cache_path=str(tmp_path),
            data=pl.LazyFrame({"scan_id": [1]}),
        ),
    )
    client = TestClient(server.app(lib_dir=lib))
    page = client.get("/elements").text
    assert '<openms-insight-view view="spectra"' in page
    assert "lib/openms-insight-views.js" in page
    assert client.get("/lib/openms-insight-views.js").status_code == 200
    # Without a library there is no elements page
    assert TestClient(server.app()).get("/elements").status_code == 404


def test_missing_views_library_is_reported(dist, tmp_path):
    with pytest.raises(FileNotFoundError, match="build-lib"):
        InsightServer().app(lib_dir=tmp_path / "nowhere")
