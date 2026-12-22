"""Linked views on a plain web page, without Streamlit.

    pip install "openms-insight[server]"
    python examples/server_app.py
    # open http://127.0.0.1:8000

Click a scan in the table: the spectrum below shows its peaks. With the views
built as a library (npm run build-lib in js/packages/views), the same views are also
at http://127.0.0.1:8000/elements as <openms-insight-view> custom elements.

The same app in the desktop shell (desktop/README.md):

    python -m openms_insight.hosts.desktop examples/server_app.py:app
"""

import sys
import tempfile
from pathlib import Path

import polars as pl

from openms_insight import LinePlot, Table
from openms_insight.hosts.server import InsightServer


def build(cache_path: str) -> InsightServer:
    spectra = pl.DataFrame({"scan_id": [1, 2, 3], "rt": [12.1, 12.4, 12.9]})
    peaks = pl.DataFrame(
        {
            "scan_id": [1] * 5 + [2] * 5 + [3] * 5,
            "peak_id": list(range(15)),
            "mz": [100.0, 200.0, 300.0, 400.0, 500.0] * 3,
            "intensity": [5.0, 3, 8, 1, 4, 1, 9, 2, 12, 6, 7, 7, 3, 2, 10],
        }
    )
    server = InsightServer(title="Spectra without Streamlit")
    server.add(
        "spectra",
        Table(
            cache_id="example_spectra",
            cache_path=cache_path,
            data=spectra.lazy(),
            interactivity={"spectrum": "scan_id"},
        ),
        height=300,
    )
    server.add(
        "spectrum",
        LinePlot(
            cache_id="example_peaks",
            cache_path=cache_path,
            data=peaks.lazy(),
            filters={"spectrum": "scan_id"},
            x_column="mz",
            y_column="intensity",
        ),
    )
    return server


def app() -> InsightServer:
    """The app for the desktop shell, with its caches where the shell keeps
    them (a temporary folder outside an installed app)."""
    from openms_insight.hosts.desktop import data_dir

    return build(str(data_dir("example")))


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    lib = Path(__file__).resolve().parent.parent / "js" / "packages" / "views" / "lib"
    build(tempfile.mkdtemp(prefix="openms_insight_example_")).run(
        port=port, lib_dir=lib if lib.exists() else None
    )
