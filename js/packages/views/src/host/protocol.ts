/**
 * The view protocol (@openms-insight/contracts) as the views read it.
 *
 * Every host, Streamlit and the WebSocket server, sends a view the protocol's
 * render, selection and error messages, and takes select, request, event and
 * annotate messages from it. The views still read the payload shape they were
 * written for (one `args` object with `components`, `selection_store`, `hash`,
 * `dataChanged` and the tables), so ProtocolAdapter translates both ways. Only
 * how a table travels differs between hosts: `resolveTable`.
 */

import { tableFromIPC, tableFromArrays, tableToIPC, type Table } from 'apache-arrow'
import {
  validateToView,
  type ArrowPayload,
  type RenderMessage,
  type SelectionState,
  type ToEngine,
} from '@openms-insight/contracts'
import type { HostTable } from '.'

/** Where a table sits in a render: a data table, or a delta table's source runs. */
export type TablePlace = { kind: 'table' | 'source'; name: string }

/** The host's table for an ArrowPayload of a render. */
export type ResolveTable = (payload: ArrowPayload, place: TablePlace) => HostTable

/** A table decoded from the base64 Arrow IPC stream in a message. */
export class DecodedTable implements HostTable {
  constructor(readonly table: Table) {}
}

function fromBase64(text: string): Uint8Array {
  return Uint8Array.from(atob(text), (c) => c.charCodeAt(0))
}

function toBase64(bytes: Uint8Array): string {
  let text = ''
  for (let i = 0; i < bytes.length; i += 0x8000) {
    text += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
  }
  return btoa(text)
}

/** For a transport that carries tables in the message. */
export const decodeInline: ResolveTable = (payload) =>
  new DecodedTable(tableFromIPC(fromBase64(payload.arrow)))

// The selection store's keys that are not selections
const STATE_META = new Set(['id', 'counter', 'selection_counter', 'pagination_counter'])

/** JSON with sorted object keys, so that equal values compare equal. */
function stable(value: unknown): string {
  return JSON.stringify(value, (_key, v) =>
    v !== null && typeof v === 'object' && !Array.isArray(v)
      ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)))
      : v
  )
}

/** Annotations as the views keep them, as an Arrow table (annotate). */
function encodeAnnotations(annotations: Record<string, unknown[]> | null): ArrowPayload {
  if (annotations === null || Object.keys(annotations).length === 0) return { arrow: '' }
  // Whole numbers stay integers (e.g. peak ids, which Python joins on)
  const columns = Object.fromEntries(
    Object.entries(annotations).map(([name, column]) => {
      const numbers = column.every((v) => typeof v === 'number')
      if (numbers && column.every((v) => Number.isInteger(v) && Math.abs(v as number) < 2 ** 31)) {
        return [name, Int32Array.from(column as number[])]
      }
      return [name, numbers ? Float64Array.from(column as number[]) : column]
    })
  )
  const table = tableFromArrays(columns as Parameters<typeof tableFromArrays>[0])
  return { arrow: toBase64(tableToIPC(table, 'stream')) }
}

/** Translates between the protocol and the payload the views read, for one view. */
export class ProtocolAdapter {
  private values: Record<string, unknown> = {}
  private known = new Set<string>()
  private args: Record<string, unknown> | null = null
  private status: { hash: string; awaiting: boolean } = { hash: '', awaiting: false }
  private annotations = stable(null)

  constructor(public view: string) {}

  /** The payload of a render or selection message; null when none is drawn. */
  toRender(message: unknown, resolve: ResolveTable = decodeInline): Record<string, unknown> | null {
    const m = validateToView(message)
    if (m.type === 'error') {
      console.error(`[openms-insight] ${m.view}: ${m.message}`)
      return null
    }
    if (m.type === 'render') return this.render(m, resolve)
    if (this.args === null) return null
    return this.payload(m.selection, {
      hash: this.status.hash,
      dataChanged: false,
      awaitingFilter: this.status.awaiting,
    })
  }

  private render(m: RenderMessage, resolve: ResolveTable): Record<string, unknown> {
    if (!this.view) this.view = m.view
    const { component, ...options } = m.args
    this.args = { ...options, componentType: component }
    const data = m.data
    if ('status' in data) {
      const awaiting = data.status === 'awaitingFilter'
      // Loading: no data for the current state yet, and no hash to hold
      this.status = { hash: awaiting ? 'awaiting_filter' : data.hash ?? '', awaiting }
      return this.payload(m.selection, {
        ...(data.values ?? {}),
        hash: this.status.hash,
        dataChanged: false,
        awaitingFilter: awaiting,
      })
    }
    this.status = { hash: data.hash, awaiting: false }
    const fields: Record<string, unknown> = {
      ...(data.values ?? {}),
      hash: data.hash,
      dataChanged: true,
      awaitingFilter: false,
    }
    const sources = data.delta?.sources ?? {}
    for (const [name, table] of Object.entries(data.tables)) {
      if (name in sources) {
        fields[`${name}__add`] = resolve(table, { kind: 'table', name })
        fields[`${name}__src`] = resolve(sources[name], { kind: 'source', name })
      } else {
        fields[name] = resolve(table, { kind: 'table', name })
      }
    }
    if (data.delta) fields._delta = { base: data.delta.base, tables: Object.keys(sources) }
    return this.payload(m.selection, fields)
  }

  private payload(selection: SelectionState, fields: Record<string, unknown>) {
    this.values = selection.values
    for (const key of Object.keys(selection.values)) this.known.add(key)
    // Absent means nothing selected; the store keeps a key it is not sent, so
    // a cleared one goes as null. A new session (the engine's state was reset)
    // makes the store drop everything it holds.
    const store: Record<string, unknown> = {
      id: selection.session,
      counter: selection.revision,
      selection_counter: selection.revision,
      pagination_counter: selection.revision,
    }
    for (const key of this.known) store[key] = selection.values[key] ?? null
    return {
      ...fields,
      components: [[{ componentArgs: this.args }]],
      selection_store: store,
    }
  }

  /**
   * The messages for the state a view sends (App.vue sendStateToStreamlit).
   *
   * A selection is sent as its changes against the state the engine sent last,
   * so a later message holds every change the engine has not seen yet: a host
   * that keeps only the last message (Streamlit) loses none.
   */
  toEngine(state: Record<string, unknown>): ToEngine[] {
    const messages: ToEngine[] = []
    const view = this.view || 'view'
    const changes: Record<string, unknown> = {}
    for (const [key, value] of Object.entries(state)) {
      if (STATE_META.has(key) || key.startsWith('_')) continue
      const held = this.values[key]
      const next = value === undefined ? null : value
      if (next === null ? held !== undefined : stable(next) !== stable(held)) {
        changes[key] = next
        this.known.add(key)
      }
    }
    if (Object.keys(changes).length > 0) {
      const counters = ['counter', 'selection_counter', 'pagination_counter'].map(
        (key) => Number(state[key] ?? 0)
      )
      messages.push({ type: 'select', view, base: Math.max(0, ...counters), changes })
    }
    if (state._requestData) messages.push({ type: 'request', view })
    const event = state._event as Record<string, unknown> | undefined
    if (event) {
      const nonce = String(event.nonce ?? `${Date.now()}-${Math.random()}`)
      messages.push({ type: 'event', view, nonce, event })
    }
    // What the user marked on the view, as an action of its own beside the
    // view's: every change the engine has not acknowledged, numbered, so it
    // applies each once however often it is sent (stores/annotations.ts)
    const marked = state._annotationChanges as { client: string; ops: unknown[] } | undefined
    if (marked && marked.ops.length > 0) {
      const nonce = `${Date.now()}-${Math.random()}`
      messages.push({ type: 'event', view, nonce, event: { type: 'annotations', ...marked } })
    }
    const annotations = (state._annotations ?? null) as Record<string, unknown[]> | null
    if (stable(annotations) !== this.annotations) {
      this.annotations = stable(annotations)
      messages.push({ type: 'annotate', view, annotations: encodeAnnotations(annotations) })
    }
    return messages
  }
}
