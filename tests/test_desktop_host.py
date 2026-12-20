"""The desktop sidecar (openms_insight.hosts.desktop), as the Tauri shell runs it.

Starts the sidecar as a child process with a small app, reads the address it
announces, and checks that it serves only its own page and stops when its stdin
closes (the shell exited).
"""

import json
import subprocess
import sys
import time

import pytest

pytest.importorskip("starlette")
pytest.importorskip("httpx")
pytest.importorskip("uvicorn")
pytest.importorskip("websockets")

import httpx  # noqa: E402
from websockets.exceptions import InvalidStatus  # noqa: E402
from websockets.sync.client import connect  # noqa: E402

from openms_insight.hosts import desktop  # noqa: E402
from openms_insight.hosts.server import InsightServer  # noqa: E402

APP = """
from pathlib import Path

import polars as pl

from openms_insight import Table
from openms_insight.hosts import server as server_module
from openms_insight.hosts.server import InsightServer

# A stand-in for the built views, so the test needs no npm build
DIST = Path({dist!r})
DIST.mkdir(exist_ok=True)
(DIST / "index.html").write_text("<!DOCTYPE html><title>views</title>")
server_module.DIST = DIST


def app():
    server = InsightServer(title="Desktop test")
    server.add(
        "spectra",
        Table(
            cache_id="desktop_spectra",
            cache_path={cache!r},
            data=pl.DataFrame({{"scan_id": [1, 2], "rt": [1.0, 2.0]}}).lazy(),
            interactivity={{"spectrum": "scan_id"}},
        ),
    )
    return server


instance = InsightServer(title="An instance")
not_a_server = 42
"""


@pytest.fixture
def app_file(tmp_path):
    path = tmp_path / "desktop_app.py"
    path.write_text(APP.format(dist=str(tmp_path / "dist"), cache=str(tmp_path)))
    return path


@pytest.fixture
def sidecar(app_file):
    """The sidecar as the shell starts it; yields (process, announced)."""
    process = subprocess.Popen(
        [sys.executable, "-m", "openms_insight.hosts.desktop"]
        + [f"{app_file}:app", "--exit-with-stdin"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    line = process.stdout.readline()
    if not line.startswith(desktop.READY + " "):
        process.kill()
        pytest.fail(f"no ready line: {line!r}\n{process.stderr.read()}")
    announced = json.loads(line[len(desktop.READY) + 1 :])
    try:
        yield process, announced
    finally:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=10)


def test_announces_a_local_address_and_the_title(sidecar):
    _, announced = sidecar
    assert announced["url"].startswith("http://127.0.0.1:")
    assert announced["url"].endswith("/")
    assert announced["title"] == "Desktop test"
    page = httpx.get(announced["url"])
    assert page.status_code == 200
    assert 'data-view="spectra"' in page.text


def test_refuses_other_hosts(sidecar):
    """A page that rebinds its own name to 127.0.0.1 sends its own Host."""
    _, announced = sidecar
    url = announced["url"]
    port = url.rsplit(":", 1)[1].rstrip("/")
    assert httpx.get(url, headers={"Host": f"localhost:{port}"}).status_code == 200
    assert httpx.get(url, headers={"Host": f"evil.example:{port}"}).status_code == 403


def test_websocket_only_from_its_own_page(sidecar):
    _, announced = sidecar
    origin = announced["url"].rstrip("/")
    ws = origin.replace("http://", "ws://") + "/ws?view=spectra&session=s1"
    with connect(ws, origin=origin, open_timeout=10) as socket:
        assert json.loads(socket.recv(timeout=20))["type"] == "render"
    with pytest.raises(InvalidStatus):
        with connect(ws, origin="https://evil.example", open_timeout=10):
            pass


def test_exits_when_stdin_closes(sidecar):
    process, _ = sidecar
    process.stdin.close()
    deadline = time.monotonic() + 10
    while process.poll() is None:
        assert time.monotonic() < deadline, "the sidecar outlived its shell"
        time.sleep(0.05)
    assert process.returncode == 0


def test_load_target_from_a_file(app_file):
    assert callable(desktop.load_target(f"{app_file}:app"))
    assert isinstance(desktop.load_target(f"{app_file}:instance"), InsightServer)
    # The default attribute is "app"
    assert desktop.load_target(str(app_file)).__name__ == "app"


def test_split_spec_keeps_a_drive_letter():
    assert desktop.split_spec(r"C:\apps\app.py:build") == (
        r"C:\apps\app.py",
        "build",
    )
    assert desktop.split_spec(r"C:\apps\app.py") == (r"C:\apps\app.py", "")
    assert desktop.split_spec("pkg.module:app") == ("pkg.module", "app")
    assert desktop.split_spec("pkg.module") == ("pkg.module", "")


def test_load_target_from_a_module():
    target = desktop.load_target("openms_insight.hosts.server:InsightServer")
    assert target is InsightServer


def test_resolve_calls_a_factory_and_checks_the_result(app_file):
    assert (
        desktop.resolve(desktop.load_target(f"{app_file}:app")).title == "Desktop test"
    )
    assert (
        desktop.resolve(desktop.load_target(f"{app_file}:instance")).title
        == "An instance"
    )
    with pytest.raises(SystemExit, match="Expected an InsightServer"):
        desktop.resolve(desktop.load_target(f"{app_file}:not_a_server"))


def test_missing_app_is_a_clear_error(tmp_path):
    with pytest.raises(SystemExit, match="No app file"):
        desktop.load_target(f"{tmp_path / 'missing.py'}:app")
    with pytest.raises(SystemExit, match="has no 'nope'"):
        desktop.load_target("openms_insight.hosts.server:nope")


def test_data_dir_lasts_where_the_shell_says(tmp_path, monkeypatch):
    monkeypatch.setenv(desktop.DATA_ENV, str(tmp_path / "data"))
    first = desktop.data_dir("example")
    assert first == tmp_path / "data" / "example" and first.is_dir()
    assert desktop.data_dir("example") == first


def test_data_dir_is_new_without_the_shell(monkeypatch):
    monkeypatch.delenv(desktop.DATA_ENV, raising=False)
    first, second = desktop.data_dir("example"), desktop.data_dir("example")
    assert first.is_dir() and second.is_dir() and first != second


def test_elements_page_needs_the_library():
    with pytest.raises(SystemExit, match="--elements needs --lib"):
        desktop.serve(InsightServer(), elements=True)
