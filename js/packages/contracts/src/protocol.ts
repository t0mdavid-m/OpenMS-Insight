// Message types of the view protocol (docs/view-protocol.md).
//
// Mirrored by openms_insight/contracts/protocol.py; both are checked against
// ../fixtures. Arrow tables travel as { arrow: <base64 Arrow IPC stream> } in the
// JSON encoding these types describe.

export type ViewId = string
export type SessionId = string
export type DataHash = string
export type Identifier = string

/**
 * A table: base64 Arrow IPC stream. Empty when the transport carries the
 * table beside the message (Streamlit's Arrow arguments).
 */
export interface ArrowPayload {
  arrow: string
}

/** Absent means nothing selected; values are never null. */
export interface SelectionState {
  session: SessionId
  revision: number
  values: Record<Identifier, unknown>
}

export interface ViewArgs {
  component: string
  interactivity: Record<Identifier, string>
  filters: Record<Identifier, string>
  height?: number
  /** Per-view options. */
  [option: string]: unknown
}

/**
 * A table named in `sources` holds only the rows the view does not hold; its
 * runs (columns `s`, `n`) say where each row of the new table comes from: `n`
 * rows of the table of hash `base` from row `s` on (s >= 0), or `n` rows of the
 * sent rows from row -(s + 1) on (s < 0).
 */
export interface DataDelta {
  base: DataHash
  sources: Record<string, ArrowPayload>
}

export interface ViewData {
  hash: DataHash
  tables: Record<string, ArrowPayload>
  /** The view's other data as plain JSON, under the names the view reads. */
  values?: Record<string, unknown>
  delta?: DataDelta
}

export const DATA_STATUSES = ['awaitingFilter', 'loading', 'unchanged'] as const
export type DataStatus = (typeof DATA_STATUSES)[number]

export interface DataStatusPayload {
  status: DataStatus
  hash?: DataHash
  /** Values that changed while the data did not (e.g. a plot's configuration). */
  values?: Record<string, unknown>
}

// --- Engine to view ---------------------------------------------------------

export interface RenderMessage {
  type: 'render'
  view: ViewId
  args: ViewArgs
  selection: SelectionState
  data: ViewData | DataStatusPayload
}

export interface SelectionMessage {
  type: 'selection'
  selection: SelectionState
}

export interface ErrorMessage {
  type: 'error'
  view: ViewId
  message: string
}

export type ToView = RenderMessage | SelectionMessage | ErrorMessage
export const TO_VIEW_TYPES = ['render', 'selection', 'error'] as const

// --- View to engine ---------------------------------------------------------

/** Changes to identifiers the view owns (its interactivity); null clears one. */
export interface SelectMessage {
  type: 'select'
  view: ViewId
  base: number
  changes: Record<Identifier, unknown>
}

export interface RequestMessage {
  type: 'request'
  view: ViewId
  have?: DataHash
}

export interface WindowMessage {
  type: 'window'
  view: ViewId
  page?: number
  range?: { x: [number, number]; y?: [number, number] }
}

export interface AnnotateMessage {
  type: 'annotate'
  view: ViewId
  annotations: ArrowPayload
}

export interface EventMessage {
  type: 'event'
  view: ViewId
  nonce: string
  event: Record<string, unknown>
}

export type ToEngine =
  | SelectMessage
  | RequestMessage
  | WindowMessage
  | AnnotateMessage
  | EventMessage
export const TO_ENGINE_TYPES = ['select', 'request', 'window', 'annotate', 'event'] as const

// --- Host -------------------------------------------------------------------

export interface Theme {
  base: 'light' | 'dark'
  primaryColor: string
  backgroundColor: string
  secondaryBackgroundColor: string
  textColor: string
  font: string
}

/** What every view is given in place of streamlit-component-lib. */
export interface Host {
  onMessage(view: ViewId, handler: (message: ToView) => void): () => void
  send(message: ToEngine): void
  setHeight(view: ViewId, px?: number): void
  readonly theme: Theme
  onThemeChange(handler: (theme: Theme) => void): () => void
}
