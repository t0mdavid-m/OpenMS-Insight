# View protocol (draft)

The messages between the engine and a view, independent of the host that carries
them. Decided in [ADR 0002](adr/0002-host-independent-views.md). This draft is
derived from what `rendering/bridge.py` and `js/packages/views/src/stores/streamlit-data.ts`
exchange today, with the Streamlit-specific parts moved out.

Types are written in TypeScript in `@openms-insight/contracts`
(`js/packages/contracts`); `openms_insight.contracts` mirrors them. Both ship a
strict validator, and both are checked in CI against the same JSON fixtures in
`js/packages/contracts/fixtures/{to-view,to-engine}/{valid,invalid}/`. A change
to the protocol changes this document, both bindings and the fixtures in one
pull request.

In the JSON encoding, an Arrow table is `{ "arrow": "<base64 IPC stream>" }`. A
transport that carries tables itself leaves `arrow` empty and sends each table
beside the message; the validators check the JSON form.

## Hosts

Every host speaks this protocol; the views read it through one adapter
(`js/packages/views/src/host/protocol.ts`), the engine builds it in one place
(`openms_insight/core/messages.py`).

| Host | Engine to view | View to engine |
|---|---|---|
| WebSocket server (`openms_insight.hosts.server`) | one JSON message per render, tables inline; to a view that asks for `tables=binary`, a render with tables as one binary frame (below) | one JSON message per change |
| Streamlit (`openms_insight.rendering.bridge`) | the render as the component's `message` argument; tables beside it as Streamlit Arrow arguments `table__<name>` and `source__<name>` | the component value `{ seq, messages, frameHeight? }` |

### Binary frames

A view that opens its WebSocket with `tables=binary` in the query is sent each
render that carries tables as one binary frame; every other message stays JSON
text. The frame is:

| Bytes | Content |
|---|---|
| 0–3 | `H`, a little-endian uint32 |
| 4 to 4 + `H` | a UTF-8 JSON header `{ message, tables }` |
| each table's `offset` to `offset + length` | that table's Arrow IPC stream |

`message` is the render with `{ "arrow": "" }` for each table; `tables` lists
`{ kind, name, offset, length }` for each, `kind` `table` for `data.tables` and
`source` for `data.delta.sources`, `offset` counted from the frame's start and a
multiple of 8, so the view reads the columns in place. A table takes a quarter
fewer bytes than as base64, and the view decodes no text.

Streamlit returns a component's last value on every script run, so the bridge
applies a value once, by its `seq`. It may also drop a value that a newer one
replaces before a run reads it; a `select` therefore holds every change against
the selection the view was sent last, not only the newest one.

## Identities

```ts
type ViewId = string          // the component's cache_id plus render key
type SessionId = string       // one per user session; replaces the random float `id`
type DataHash = string        // hash of a view's payload, as `_hash_data` computes it
type Identifier = string      // a selection identifier, e.g. "spectrum"
```

## Selection state

```ts
interface SelectionState {
  session: SessionId
  revision: number                        // replaces counter, selection_counter, pagination_counter
  values: Record<Identifier, unknown>     // absent means nothing selected; no nulls
}
```

Today Python and Vue compare two counters to decide whose state wins. Over a
transport that answers every message, the engine holds the only copy and assigns
`revision`; a view sends changes, never a whole state.

## Engine to view

```ts
type ToView =
  | { type: 'render'; view: ViewId; args: ViewArgs; selection: SelectionState
      data: ViewData | { status: 'awaitingFilter' | 'loading' | 'unchanged'; hash?: DataHash
                         values?: Record<string, unknown> } }
  | { type: 'selection'; selection: SelectionState }        // selection moved, data did not
  | { type: 'error'; view: ViewId; message: string }

interface ViewArgs {                 // today's componentArgs
  component: string                  // e.g. 'PlotlyHeatmap'
  interactivity: Record<Identifier, string>
  filters: Record<Identifier, string>
  height?: number
  [key: string]: unknown             // per-view options, typed per view in contracts
}

interface ViewData {
  hash: DataHash
  tables: Record<string, ArrowIPC>   // e.g. plotData, tableData
  values?: Record<string, unknown>   // everything else, as JSON (e.g. _plotConfig, _pagination)
  delta?: { base: DataHash; sources: Record<string, ArrowIPC> }   // today's _delta
}
type ArrowIPC = { arrow: string }    // base64 Arrow IPC stream (JSON encoding)
```

`values` keeps the names the views read today (`_plotConfig`, `_pagination`,
`_navigate_to_page`, ...); typing them per view is the open question on
`ViewArgs` below.

A table named in `delta.sources` holds only the rows the view does not hold.
Its source table has columns `s` and `n`, runs of rows in the order of the new
table: `n` rows of the table of hash `base` from row `s` on (`s >= 0`), or `n` of
the sent rows from row `-(s + 1)` on (`s < 0`). A view that does not hold `base`
sends `request`, which is answered with the full data.

### Sending only what a view lacks

A host remembers per view the data hash it sent last. Data of that hash goes as
`{ status: 'unchanged', hash }`, with any `values` that changed while the data
did not (a plot's configuration); the server sends a view only a `selection`
message when its arguments are also those sent last. A `request` makes the host
forget what it sent, so the answer carries the full data.

## View to engine

```ts
type ToEngine =
  | { type: 'select'; view: ViewId; base: number; changes: Record<Identifier, unknown | null> }
  | { type: 'request'; view: ViewId; have?: DataHash }      // replaces _requestData and _vueDataHash
  | { type: 'window'; view: ViewId; page?: number; range?: { x: [number, number]; y?: [number, number] } }
  | { type: 'annotate'; view: ViewId; annotations: ArrowIPC }   // replaces _annotations
  | { type: 'event'; view: ViewId; nonce: string; event: Record<string, unknown> }
```

`select.changes` should only hold identifiers the view owns (its `interactivity`,
a table's pagination key, a sequence view's sequence and modification keys); the
engine does not enforce that yet. `base` is the `revision` the view last saw,
counting its own changes; the engine applies the change key by key
(`StateManager.apply_changes`), moves `revision` past `base`, and answers every
view of the session, so a change from an older base never overwrites another
view's keys.

### User annotations

What a user marks on a view (`core/user_annotations.py`) needs no message of
its own. A view whose engine keeps annotations for it is sent the document of
the data it shows as the view argument `annotations`, with every `render`:

```ts
interface AnnotationArgs {
  key: string                        // the data shown, e.g. "spectrum-12"
  place: string                      // where the engine keeps the view's documents
  revision: number
  items: AnnotationItem[]
  ack?: { client: string; n: number; failed?: Array<[number, number, string]> }
}
interface AnnotationItem {
  id: string
  kind: 'label' | 'note' | 'vline' | 'hline' | 'range' | 'box' | 'view'
  x?: number | string; y?: number | string; x1?: number | string; y1?: number | string
  xref?: string; yref?: string       // axes other than the plot's first
  text: string; color?: string
  ax?: number; ay?: number           // a label's offset from its point (pixels)
  author?: string; created?: string; updated?: string
}
```

A change goes back in an `event` of type `annotations`. A view counts its
changes from 1 and names itself with a random `client` id. Each change carries
its number `n` and the `place` and `key` of the document it was made on (the
view may show other data by the time the engine reads it):

```ts
{ type: 'annotations'; client: string;
  ops: Array<{ n: number; place: string; key: string } &
             ({ op: 'put'; item: AnnotationItem } | { op: 'remove'; id: string })> }
```

A view shows its own changes at once and sends **every change the engine has
not acknowledged** with each value it sends, beside an action of its own if it
has one (two `event` messages). A host that keeps only a view's last value
(Streamlit) therefore loses none. The host keeps a small record per view, the
last number it handled, applies only greater numbers, and sends the record
back as `ack` with the next `render`: the view then stops sending what `n`
covers. A change that could not be kept is acknowledged too, and listed in
`failed` with its reason (the folder cannot be written, the component has been
given the data of another `place`, the item is incomplete); the view takes back
what it showed of it and tells the user. An `ack` for another `client` (the
view that was there before a reload) settles nothing.

## Host to view

Not engine messages, but part of the `Host` interface every view receives:

```ts
interface Host {
  onMessage(view: ViewId, handler: (m: ToView) => void): () => void
  send(m: ToEngine): void
  setHeight(view: ViewId, px?: number): void    // replaces Streamlit.setFrameHeight
  theme: Theme                                  // replaces streamlit-component-lib's Theme
  onThemeChange(handler: (t: Theme) => void): () => void
}
```

## Open questions

- Whether the navigation keys (`_navigate_to_page`, `_target_row_index`) become a
  `window` reply or stay view arguments.
- Whether a view on one page shares one connection (`ViewId` on every message, as
  above) or opens its own.
- Typed `ViewArgs` per view: write by hand in contracts, or generate from the
  Python component classes.
