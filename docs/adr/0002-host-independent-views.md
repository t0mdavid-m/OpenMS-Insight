# Views are a host-independent npm package; the streaming engine stays in Python

Status: accepted

Every view today is a Streamlit custom component. Python talks to the views
through `rendering/bridge.py`, which calls `st.session_state`, `st.rerun` and
`components.declare_component`; `core/state.py` keeps the selection state in
`st.session_state`; `components/table.py` and `core/image_format.py` read
`st.session_state` directly; and 18 Vue files import `streamlit-component-lib`,
mostly for `Streamlit.setFrameHeight` (23 calls), `ArrowTable` or the `Theme`
type, while all data reaches them through `stores/streamlit-data.ts`. The caching, preprocessing, filtering and
pagination in `core/` and `preprocessing/` hold no Streamlit code, but the only way
to drive them is the Streamlit rerun cycle.

We split the project into three layers, modelled on the package layout of
[mzPeakViewer](https://github.com/okohlbacher/mzpeakviewer) so that the two
viewers can converge later:

| Layer | Package | Holds | Knows about |
|---|---|---|---|
| Contracts | `@openms-insight/contracts` (npm) and `openms_insight.contracts` (Python) | The view protocol: message types, the selection state model, the payload of each view, capabilities | Nothing else |
| Engine | `openms_insight` (Python) | Cache, preprocessing, filtering, pagination, delta encoding, selection state | Contracts |
| Views | `@openms-insight/views` (npm) | Every Vue view, its composables and stores, built as a Vue library and as Custom Elements | Contracts, and a `Host` interface it is given |
| Hosts | `openms_insight.hosts.streamlit`, `openms_insight.hosts.server` (Python); `@openms-insight/host-streamlit`, `@openms-insight/host-ws` (npm) | The transport: how messages travel and how a session is kept | Contracts, and one framework each |

The protocol is written down once, in [view-protocol.md](../view-protocol.md),
and both language bindings of the contracts package are checked against shared
JSON fixtures in CI.

## Where the engine runs

mzPeakViewer runs its engine in a browser Web Worker and needs no server. Ours
stays in Python: preprocessing builds parquet caches with Polars, SciPy and
scikit-learn, and the heatmap and table datasets are too large to ship to the
browser. The protocol does not assume a server, though. A request names a view, a
selection and a window (page, zoom range); the answer is Arrow tables. A future
worker engine for `.mzpeak` files, or mzPeakViewer's own `@mzpeak/core`, can
answer the same requests.

## Hosts

A host implements one interface on each side and nothing more.

- **View side (`Host`)**: deliver render messages to a view, carry its state
  updates, data requests and events back, report the size it wants, and give it
  the theme. `streamlit-component-lib` is imported only by `host-streamlit`.
- **Engine side (`Session` and `Transport`)**: keep one selection state per
  user session, and move messages. Streamlit keeps the session in
  `st.session_state` and moves messages through a script rerun; the server host
  keeps it in memory per WebSocket and answers each message directly, without
  rerunning anything.

Order of hosts: Streamlit first (no behaviour change), then a FastAPI server
with a WebSocket and a plain HTML page as the proof that no Streamlit code is
left on the path, then Tauri for a desktop app that starts the server as a
sidecar and shows the same page. Dash, Panel or NiceGUI follow on demand; each is
a host package, not a change to views or engine.

## Views as Custom Elements

The views stay written in Vue. The package ships two builds: a Vue library with
Vue as a peer dependency, for Vue apps and the Streamlit bundle; and a Custom
Elements build (`defineCustomElement`) that bundles Vue, so that a React,
Angular or plain HTML page uses `<oi-heatmap>` without knowing Vue. This is also
what lets mzPeakViewer, which is React, embed one of our views.

## Repository layout

Everything stays in this repository. `js-component/` becomes an npm workspace
like mzPeakViewer's:

```
js/
  package.json            workspaces: packages/*
  packages/contracts/     types + fixtures, no UI
  packages/views/         Vue views, library + custom-elements builds
  packages/host-streamlit/  Streamlit bundle, served by the Python package
  packages/host-ws/       WebSocket host for the server and Tauri
openms_insight/
  contracts/              Python binding of the protocol
  core/, preprocessing/, components/   engine (no streamlit import)
  hosts/streamlit/        bridge.py and the st.session_state session
  hosts/server/           FastAPI app, WebSocket transport
```

The public Python API (`Table(...)(state_manager=...)`, `defer_reruns()`) keeps
working for Streamlit apps.

## Considered options

- **Rewriting the views in React to share mzPeakViewer's `ui-kit`.** Rejected:
  it means rewriting about 30 views that work, and Custom Elements give React
  apps the views without it.
- **Moving the engine into the browser like mzPeakViewer.** Rejected for the
  general case, for the dataset sizes and Python dependencies named above. Kept
  open per file format through the protocol.
- **Shimming `streamlit-component-lib` in other hosts** so the views stay as
  they are. Rejected as an end state: every host would have to imitate the
  rerun cycle, which is the part we want gone. Acceptable as a step while views
  move to the `Host` interface one at a time.
- **Separate repositories for views and engine.** Rejected for now: the
  protocol changes with both sides, and one pull request should be able to
  change both. Packages are published separately from the one repository.

## Consequences

- `streamlit` moves from a core dependency to the `streamlit` extra once
  `hosts/streamlit` is the only module importing it. Under
  [ADR 0001](0001-dependency-tiers.md) this needs `openms_insight/__init__.py`
  to stop reaching it (today it imports `rendering.bridge`, which imports
  `streamlit` at module level); the Streamlit entry points move to
  `openms_insight.streamlit` with re-exports kept for one minor release.
- Workarounds that exist only because of the rerun cycle (the sent-hash
  bookkeeping, `_requestData`, counter echoing, `defer_reruns`) stay in the
  Streamlit host and are not part of the protocol.
- A WebSocket host makes concurrent state updates from several views real, not
  theoretical. Owned keys per view, described in
  [state-ownership-filtering.md](../state-ownership-filtering.md), become part of
  the protocol.
- A parallel effort unifies the views and removes their redundancies. Its
  changes land in the same Vue files and in `core/base.py`. Contracts and the
  Python session split come first because they touch few of those files; moving
  the views onto the `Host` interface waits for that unification to settle.
