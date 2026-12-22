# @openms-insight/views

The interactive mass spectrometry views of
[OpenMS-Insight](https://github.com/t0mdavid-m/OpenMS-Insight) (tables, spectra,
heatmaps, sequence and structure views) as a custom element,
`<openms-insight-view>`, for any web page or framework: React, Angular or plain
HTML. Vue and every other dependency are bundled; the page needs nothing else.

Each element connects over WebSocket to an OpenMS-Insight server, which runs the
Python engine and holds the data:

```python
# pip install "openms-insight[server]"
from openms_insight.hosts.server import InsightServer

server = InsightServer(title="Spectra")
server.add("spectra", spectra_table, height=300)  # any openms_insight component
server.add("spectrum", spectrum_plot)
server.run(port=8000)
```

A complete example is
[examples/server_app.py](https://github.com/t0mdavid-m/OpenMS-Insight/blob/main/examples/server_app.py).

## Use

```sh
npm install @openms-insight/views
```

```js
import '@openms-insight/views'
import '@openms-insight/views/style.css'
```

```html
<openms-insight-view server="ws://127.0.0.1:8000/ws" session="s1" view="spectra">
</openms-insight-view>
```

Or straight from a CDN, without a build step:

```html
<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/@openms-insight/views/lib/openms-insight-views.css">
<script type="module" src="https://cdn.jsdelivr.net/npm/@openms-insight/views/lib/openms-insight-views.js"></script>
```

Attributes:

- `server`: the server's WebSocket URL.
- `view`: the name of the view on the server.
- `session` (default `default`): views with the same `server` and `session`
  share their selections, so a click in one redraws the linked ones.

The module also exports `mountView(element, host)` and `createWsHost(options)`
to mount a view on an element of your own, and `InsightViewElement`, the
element's class. Type declarations are not shipped yet.

The views' messages follow the protocol in
[@openms-insight/contracts](https://www.npmjs.com/package/@openms-insight/contracts).

## License

BSD-3-Clause. The bundle contains third-party libraries; their licenses are in
`lib/THIRD-PARTY-LICENSES.txt`.
