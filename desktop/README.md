# OpenMS-Insight desktop

The views in a native window, as [ADR 0002](../docs/adr/0002-host-independent-views.md)
plans the Tauri host: a [Tauri 2](https://tauri.app) shell that starts the
Python engine as a child process and shows the page it serves. Views, view
protocol and WebSocket are the server host's (`openms_insight.hosts.server`);
nothing in the views knows it runs in a desktop app.

```
desktop/
  src-tauri/       the shell (Rust): window, child process, downloads, links
  ui/index.html    what the window shows while the engine starts, or why it stopped
  sidecar/build.py freezes an app's engine into one executable for the installer
```

## How it runs

1. The shell opens its window on `ui/index.html` (the views' spectrum loader).
2. It starts `python -m openms_insight.hosts.desktop APP --exit-with-stdin`, or
   the frozen engine that ships next to it.
3. The engine binds 127.0.0.1 on a free port and, once it listens, prints
   `OPENMS_INSIGHT_READY {"url": ..., "title": ...}`.
4. The shell loads that URL in the window and takes the app's title.

The engine answers only requests addressed to its own host and port, and
WebSockets only from its own page, so a web page in the user's browser cannot
reach it. It exits when its stdin closes, so it stops with the shell even when
the shell crashes. If it stops on its own, the window says so and shows the end
of its error output.

The shell also does what a browser tab would: exports (CSV, Excel, images) go
to the Downloads folder, and links to other sites open in the system browser.

## Develop

Needs Rust, Node.js and the [Tauri prerequisites](https://tauri.app/start/prerequisites/)
of your platform (on Linux, `libwebkit2gtk-4.1-dev`), and the engine installed
with its views built:

```bash
pip install -e ".[server]"
(cd js-component && npm ci && npm run build)
mkdir -p openms_insight/js-component && cp -r js-component/dist openms_insight/js-component/

cd desktop
npm ci
npm run dev                                   # examples/server_app.py
OPENMS_INSIGHT_APP=path/to/my_app.py:app npm run dev  # any app
```

An app is an `InsightServer`, or a function without arguments that returns one,
named `path/to/file.py:attribute` or `module:attribute`:

```python
from openms_insight.hosts.server import InsightServer


def app() -> InsightServer:
    server = InsightServer(title="Spectra")
    server.add("spectra", spectra_table, height=300)
    server.add("spectrum", spectrum_plot)
    return server
```

The built shell takes the app the same way
(`openms-insight-desktop path/to/app.py:app`), or from `OPENMS_INSIGHT_APP`.
`OPENMS_INSIGHT_PYTHON` names the Python to run it with (default `python3`,
`python` on Windows). Further arguments go to the engine: `--lib
js-component/lib --elements` shows the views as `<openms-insight-view>`
elements in one document instead of iframes.

Without Tauri, the engine runs on its own and prints its address:

```bash
python -m openms_insight.hosts.desktop examples/server_app.py:app
```

## Build an installer

```bash
pip install pyinstaller
python desktop/sidecar/build.py path/to/my_app.py:app   # default: the example
cd desktop && npm run build
```

`sidecar/build.py` freezes the app and the engine, with the views' bundle, into
`src-tauri/binaries/openms-insight-server-<target>`; `npm run build` runs
`tauri build` with `tauri.bundle.conf.json`, which adds that executable to the
bundle. The installers land in `src-tauri/target/release/bundle/`. The
[Desktop workflow](../.github/workflows/desktop.yml) builds them for Linux,
macOS and Windows on every change to `desktop/` or the hosts.

The frozen engine of the example is about 220 MB (Polars, SciPy, scikit-learn,
PyArrow), and starts in about five seconds, most of it unpacking. The
installers are not signed.
