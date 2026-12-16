# View protocol (draft)

The messages between the engine and a view, independent of the host that carries
them. Decided in [ADR 0002](adr/0002-host-independent-views.md). This draft is
derived from what `rendering/bridge.py` and `js-component/src/stores/streamlit-data.ts`
exchange today, with the Streamlit-specific parts moved out.

Types are written in TypeScript in `@openms-insight/contracts`
(`js/packages/contracts`); `openms_insight.contracts` mirrors them. Both ship a
strict validator, and both are checked in CI against the same JSON fixtures in
`js/packages/contracts/fixtures/{to-view,to-engine}/{valid,invalid}/`. A change
to the protocol changes this document, both bindings and the fixtures in one
pull request.

In the JSON encoding, an Arrow table is `{ "arrow": "<base64 IPC stream>" }`. A
binary transport may carry the bytes directly; the validators check the JSON
form.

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
      data: ViewData | { status: 'awaitingFilter' | 'loading' | 'unchanged'; hash?: DataHash } }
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
  plotConfig?: Record<string, unknown>
  delta?: { base: DataHash; tables: string[] }   // today's _delta
  pagination?: { page: number; pageSize: number; totalRows: number }
}
type ArrowIPC = { arrow: string }    // base64 Arrow IPC stream (JSON encoding)
```

## View to engine

```ts
type ToEngine =
  | { type: 'select'; view: ViewId; base: number; changes: Record<Identifier, unknown | null> }
  | { type: 'request'; view: ViewId; have?: DataHash }      // replaces _requestData and _vueDataHash
  | { type: 'window'; view: ViewId; page?: number; range?: { x: [number, number]; y?: [number, number] } }
  | { type: 'annotate'; view: ViewId; annotations: ArrowIPC }   // replaces _annotations
  | { type: 'event'; view: ViewId; nonce: string; event: Record<string, unknown> }
```

`select.changes` may only hold identifiers in the view's `interactivity` (its
owned keys). `base` is the `revision` the view last saw; the engine applies the
change and answers with a new `selection`, so a change from an older base is
still applied key by key instead of overwriting another view's keys.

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
