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

from openms_insight import AnnotationStore, LinePlot, Table  # noqa: E402
from openms_insight.contracts import validate_to_engine, validate_to_view  # noqa: E402
from openms_insight.core.messages import jsonable as _jsonable  # noqa: E402
from openms_insight.core.messages import view_data as _view_data  # noqa: E402
from openms_insight.core.payload import as_delta  # noqa: E402
from openms_insight.hosts import server as server_module  # noqa: E402
from openms_insight.hosts.server import InsightServer  # noqa: E402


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
        ).set_annotation_store(tmp_path / "annotations", scope="spectrum"),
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
    raw = base64.b64decode(encoded["arrow"])
    return pa.ipc.open_stream(raw).read_all()


def _message(socket) -> dict:
    """The next message, which must be valid under the view protocol."""
    return validate_to_view(json.loads(socket.recv(timeout=20)))


def _render(socket) -> dict:
    message = _message(socket)
    assert message["type"] == "render", message
    return message


def _select(socket, view: str, base: int, **changes) -> None:
    message = {"type": "select", "view": view, "base": base, "changes": changes}
    socket.send(json.dumps(validate_to_engine(message)))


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
        first_table = _render(table)
        assert first_table["args"]["component"] == "TabulatorTable"
        assert first_table["args"]["interactivity"] == {"spectrum": "scan_id"}
        assert first_table["args"]["height"] == 250
        assert first_table["args"]["panel"]["key"] == "spectra"
        assert _table(first_table["data"]["tables"]["tableData"]).num_rows == 2

        first_plot = _render(plot)
        selection = first_plot["selection"]
        # The table selects its first row on load, so the plot has data at once
        assert selection["values"]["spectrum"] == 1
        assert selection["session"] == "a"
        assert first_plot["args"]["filters"] == {"spectrum": "scan_id"}
        intensity = _table(first_plot["data"]["tables"]["plotData"])["intensity"]
        assert intensity.to_pylist() == [1.0, 2.0]

        _select(table, "spectra", selection["revision"], spectrum=2)
        # The table's arguments and data stay: it is only sent the selection
        moved = _message(table)
        assert moved["type"] == "selection"
        assert moved["selection"]["values"]["spectrum"] == 2
        assert moved["selection"]["revision"] > selection["revision"]
        redrawn = _render(plot)
        assert redrawn["selection"]["values"]["spectrum"] == 2
        intensity = _table(redrawn["data"]["tables"]["plotData"])["intensity"]
        assert intensity.to_pylist() == [30.0, 40.0]

        # Back to the first spectrum: new data for the plot again, then a
        # request (a view that lost its data) is answered in full
        _select(table, "spectra", moved["selection"]["revision"], spectrum=1)
        assert _message(table)["type"] == "selection"
        back = _render(plot)
        assert "tables" in back["data"]
        plot.send(json.dumps({"type": "request", "view": "spectrum"}))
        again = _render(plot)
        assert again["data"]["hash"] == back["data"]["hash"]
        assert "tables" in again["data"]


def _changes(socket, view, client, *numbered):
    """Send a view's annotation changes: each one is (its number, the place and
    the key of the document it was made on, the operation)."""
    ops = [{"n": n, "place": place, "key": key, **op} for n, place, key, op in numbered]
    event = {"type": "annotations", "client": client, "ops": ops}
    message = {
        "type": "event",
        "view": view,
        "nonce": f"n{ops[-1]['n']}",
        "event": event,
    }
    socket.send(json.dumps(validate_to_engine(message)))


def test_annotations_come_with_a_render_and_changes_go_to_the_store(url, tmp_path):
    store = AnnotationStore(tmp_path / "annotations")
    with _view(url, "spectra", "n") as table, _view(url, "spectrum", "n") as plot:
        first_table = _render(table)
        # Only a view whose component was given a store can be annotated
        assert "annotations" not in first_table["args"]
        first = _render(plot)["args"]["annotations"]
        place = first.pop("place")
        assert first == {"key": "spectrum-1", "revision": 0, "items": []}

        item = {"id": "a1", "kind": "label", "x": 100.0, "y": 1.0, "text": "b2"}
        change = (1, place, "spectrum-1", {"op": "put", "item": item})
        _changes(plot, "spectrum", "v1", change)
        # The view is told that its change is kept, with the document and
        # without the data it holds. A view without annotations is sent nothing
        again = _render(plot)
        assert again["data"]["status"] == "unchanged"
        kept = again["args"]["annotations"]
        assert kept["key"] == "spectrum-1" and kept["revision"] == 1
        assert kept["ack"] == {"client": "v1", "n": 1}
        assert [(i["id"], i["text"], i["author"]) for i in kept["items"]] == [
            ("a1", "b2", "user")
        ]
        assert store.load("spectrum", "spectrum-1")["items"] == kept["items"]
        with pytest.raises(TimeoutError):
            table.recv(timeout=0.3)

        # A view sends a change until it is told it is kept: nothing happens
        # the second time, and nothing is sent for it
        _changes(plot, "spectrum", "v1", change)

        # Other data has a document of its own; changed annotations alone are
        # a render without the data the view holds
        store.put("spectrum", "spectrum-2", {"kind": "vline", "x": 150.0}, "assistant")
        _select(table, "spectra", again["selection"]["revision"], spectrum=2)
        assert _message(table)["type"] == "selection"
        other = _render(plot)["args"]["annotations"]
        assert other["key"] == "spectrum-2"
        assert [i["author"] for i in other["items"]] == ["assistant"]
        assert store.load("spectrum", "spectrum-1")["revision"] == 1
        store.clear("spectrum", "spectrum-2")
        _select(table, "spectra", 0, unrelated=1)
        assert _message(table)["type"] == "selection"
        cleared = _render(plot)
        assert cleared["data"]["status"] == "unchanged"
        assert cleared["args"]["annotations"]["items"] == []


def test_a_change_that_cannot_be_kept_is_said_and_the_view_stays_connected(
    url, tmp_path, monkeypatch
):
    def refuse(tmp, path, **_):
        raise OSError("Could not replace the file") from PermissionError(
            13, "Permission denied"
        )

    monkeypatch.setattr("openms_insight.core.cache._replace_with_retry", refuse)
    with _view(url, "spectrum", "f") as plot:
        place = _render(plot)["args"]["annotations"]["place"]

        item = {"id": "a1", "kind": "vline", "x": 100.0}
        _changes(
            plot,
            "spectrum",
            "v1",
            (1, place, "spectrum-1", {"op": "put", "item": item}),
        )
        told = _render(plot)["args"]["annotations"]
        assert told["items"] == [] and told["revision"] == 0
        assert told["ack"] == {
            "client": "v1",
            "n": 1,
            "failed": [[1, 1, "Permission denied"]],
        }

        # The connection is still there for what the view does next
        plot.send(json.dumps({"type": "request", "view": "spectrum"}))
        assert _render(plot)["view"] == "spectrum"
    assert not (tmp_path / "annotations" / "spectrum" / "spectrum-1.json").exists()


def test_data_a_view_holds_is_not_sent_again(url):
    with _view(url, "spectra", "c") as table, _view(url, "spectrum", "c") as plot:
        _render(table)
        held = _render(plot)["data"]["hash"]
        # Clearing a selection the plot does not filter on leaves its data
        _select(table, "spectra", 0, other=5)
        assert _message(table)["type"] == "selection"
        after = _message(plot)
        assert after["type"] == "selection"
        assert after["selection"]["values"]["other"] == 5
        _select(table, "spectra", 0, other=None)
        _message(table)
        assert "other" not in _message(plot)["selection"]["values"]
        assert held


def test_invalid_messages_get_an_error(url):
    with _view(url, "spectra", "d") as table:
        _render(table)
        table.send(json.dumps({"counter": 3, "spectrum": 2}))  # the old payload
        error = _message(table)
        assert error["type"] == "error" and "message.type" in error["message"]
        table.send(json.dumps({"type": "request", "view": "spectrum"}))
        assert "spectra" in _message(table)["message"]
        table.send("not json")
        assert _message(table)["type"] == "error"


def test_pages_have_their_own_selection(url):
    with _view(url, "spectra", "a") as first:
        selection = _render(first)["selection"]
        _select(first, "spectra", selection["revision"], spectrum=2)
        assert _message(first)["selection"]["values"]["spectrum"] == 2
        with _view(url, "spectrum", "b") as other:
            assert _render(other)["selection"]["values"].get("spectrum") != 2


def test_tables_a_view_mostly_holds_go_as_deltas():
    import numpy as np
    import pandas as pd

    rng = np.random.default_rng(1)
    first = pd.DataFrame({"rt": np.arange(2000.0), "i": rng.random(2000)})
    grown = pd.concat(
        [first, pd.DataFrame({"rt": np.arange(2000.0, 2100.0), "i": rng.random(100)})]
    )
    _, versions = as_delta({"heatmapData": first}, ("heatmapData",), {}, None, "h1")
    payload, _ = as_delta(
        {"heatmapData": grown, "_plotConfig": {"x": "rt"}},
        ("heatmapData",),
        versions,
        "h1",
        "h2",
    )
    data = _view_data(payload, "h2")
    validate_to_view(
        {
            "type": "render",
            "view": "map",
            "args": {"component": "PlotlyHeatmap", "interactivity": {}, "filters": {}},
            "selection": {"session": "s", "revision": 0, "values": {}},
            "data": data,
        }
    )
    assert data["delta"]["base"] == "h1"
    assert _table(data["tables"]["heatmapData"]).num_rows == 100
    runs = _table(data["delta"]["sources"]["heatmapData"]).to_pydict()
    assert runs == {"s": [0, -1], "n": [2000, 100]}
    assert data["values"] == {"_plotConfig": {"x": "rt"}}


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


def _read_frame(frame: bytes) -> tuple[dict, dict]:
    """A binary frame's message, and its tables by (kind, name)."""
    import struct

    (length,) = struct.unpack_from("<I", frame)
    header = json.loads(frame[4 : 4 + length])
    tables = {}
    for entry in header["tables"]:
        assert entry["offset"] % 8 == 0  # read in place by the browser
        raw = frame[entry["offset"] : entry["offset"] + entry["length"]]
        tables[(entry["kind"], entry["name"])] = pa.ipc.open_stream(raw).read_all()
    return validate_to_view(header["message"]), tables


def test_binary_frame_carries_tables_beside_the_message():
    from openms_insight.core.messages import arrow_ipc

    message = {
        "type": "render",
        "view": "map",
        "args": {"component": "PlotlyHeatmap", "interactivity": {}, "filters": {}},
        "selection": {"session": "s", "revision": 0, "values": {}},
        "data": {
            "hash": "h",
            "tables": {"a": {"arrow": ""}},
            "delta": {"base": "g", "sources": {"a": {"arrow": ""}}},
        },
    }
    frame = server_module.binary_frame(
        message,
        [
            ("table", "a", arrow_ipc(pl.DataFrame({"x": [1.0, 2.0, 3.0]}))),
            ("source", "a", arrow_ipc(pl.DataFrame({"s": [0], "n": [3]}))),
        ],
    )
    read, tables = _read_frame(frame)
    assert read == message
    assert tables[("table", "a")]["x"].to_pylist() == [1.0, 2.0, 3.0]
    assert tables[("source", "a")].to_pydict() == {"s": [0], "n": [3]}


def test_a_view_asking_for_binary_gets_tables_in_binary_frames(url):
    with (
        connect(f"{url}/ws?view=spectra&session=bin&tables=binary") as table,
        connect(f"{url}/ws?view=spectrum&session=bin&tables=binary") as plot,
    ):
        frame = table.recv(timeout=20)
        assert isinstance(frame, bytes)
        message, tables = _read_frame(frame)
        assert message["data"]["tables"]["tableData"] == {"arrow": ""}
        assert tables[("table", "tableData")].num_rows == 2
        message, tables = _read_frame(plot.recv(timeout=20))
        assert tables[("table", "plotData")]["intensity"].to_pylist() == [1.0, 2.0]

        # A message without tables stays text
        _select(table, "spectra", message["selection"]["revision"], spectrum=2)
        assert _message(table)["type"] == "selection"
        _, tables = _read_frame(plot.recv(timeout=20))
        assert tables[("table", "plotData")]["intensity"].to_pylist() == [30.0, 40.0]


def _counting(component, monkeypatch) -> list:
    calls = []
    prepare = component._prepare_vue_data

    def counted(state):
        calls.append(dict(state))
        return prepare(state)

    monkeypatch.setattr(component, "_prepare_vue_data", counted)
    return calls


def test_prepared_data_is_reused_while_its_state_is_unchanged(tmp_path, monkeypatch):
    from openms_insight.core.session import use_session_store
    from openms_insight.core.state import StateManager

    peaks = pl.DataFrame(
        {"scan_id": [1, 1, 2], "mz": [1.0, 2.0, 3.0], "intensity": [1.0, 2.0, 3.0]}
    )
    plot = LinePlot(
        cache_id="srv_reuse",
        cache_path=str(tmp_path),
        data=peaks.lazy(),
        filters={"spectrum": "scan_id"},
        x_column="mz",
        y_column="intensity",
    )
    server = InsightServer()
    server.add("plot", plot)
    calls = _counting(plot, monkeypatch)
    store: dict = {}
    link = server_module._Link(socket=None)
    with use_session_store(store):
        StateManager().set_selection("spectrum", 1)
        first = server._render("s", "plot", link)
        assert first["type"] == "render" and len(calls) == 1
        # A selection the plot does not depend on: no recomputation
        StateManager().set_selection("other", 5)
        assert server._render("s", "plot", link)["type"] == "selection"
        # A view that lost its data gets it in full, from what was prepared
        link.sent = link.args = None
        again = server._render("s", "plot", link)
        assert again["data"]["hash"] == first["data"]["hash"]
        assert len(calls) == 1
        # Its filter moves: prepared again
        StateManager().set_selection("spectrum", 2)
        moved = server._render("s", "plot", link)
        assert moved["data"]["hash"] != first["data"]["hash"]
        assert len(calls) == 2
        # Annotations or an event may change data beyond the state
        server._apply("plot", {"type": "event", "event": {}}, link)
        server._render("s", "plot", link)
        assert len(calls) == 3
