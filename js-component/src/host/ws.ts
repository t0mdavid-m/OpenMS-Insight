/**
 * The WebSocket host: the view talks to openms_insight.hosts.server over one
 * WebSocket, in the messages of the view protocol (@openms-insight/contracts).
 *
 * The views still read the payload shape bridge.py sends to Streamlit, so this
 * host translates: a render or selection becomes that payload, and the state a
 * view sends becomes `select`, `request` and `event` messages.
 */

import { tableFromIPC, type Table } from 'apache-arrow'
import {
  validateToView,
  type ArrowPayload,
  type RenderMessage,
  type SelectionState,
  type ToEngine,
} from '@openms-insight/contracts'
import type { HostTable, RenderUpdate, Theme, ViewHost } from '.'

/** A table the server sent, decoded. */
class WsTable implements HostTable {
  constructor(readonly table: Table) {}
}

const LIGHT: Theme = {
  base: 'light',
  primaryColor: '#ff4b4b',
  backgroundColor: '#ffffff',
  secondaryBackgroundColor: '#f0f2f6',
  textColor: '#31333f',
  font: 'sans-serif',
}

// The selection store's keys that are not selections
const STATE_META = new Set(['id', 'counter', 'selection_counter', 'pagination_counter'])
// The session id the selection store compares: one connection, one session
const STORE_SESSION = 1

function decode(payload: ArrowPayload): WsTable {
  const bytes = Uint8Array.from(atob(payload.arrow), (c) => c.charCodeAt(0))
  return new WsTable(tableFromIPC(bytes))
}

/** JSON with sorted object keys, so that equal values compare equal. */
function stable(value: unknown): string {
  return JSON.stringify(value, (_key, v) =>
    v !== null && typeof v === 'object' && !Array.isArray(v)
      ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)))
      : v
  )
}

/**
 * Translates between the protocol and the payload the views read
 * (rendering/bridge.py), for one view.
 */
export class ProtocolAdapter {
  private values: Record<string, unknown> = {}
  private known = new Set<string>()
  private args: Record<string, unknown> | null = null
  private status: { hash: string; awaiting: boolean } = { hash: '', awaiting: false }

  constructor(readonly view: string) {}

  /** The payload of a render or selection message; null for none to draw. */
  toRender(message: unknown): Record<string, unknown> | null {
    const m = validateToView(message)
    if (m.type === 'error') {
      console.error(`[openms-insight] ${m.view}: ${m.message}`)
      return null
    }
    if (m.type === 'render') return this.render(m)
    if (this.args === null) return null
    return this.payload(m.selection, {
      hash: this.status.hash,
      dataChanged: false,
      awaitingFilter: this.status.awaiting,
    })
  }

  private render(m: RenderMessage): Record<string, unknown> {
    const { component, ...options } = m.args
    this.args = { ...options, componentType: component }
    const data = m.data
    if ('status' in data) {
      const awaiting = data.status === 'awaitingFilter'
      this.status = { hash: awaiting ? 'awaiting_filter' : data.hash ?? '', awaiting }
      return this.payload(m.selection, {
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
        fields[`${name}__add`] = decode(table)
        fields[`${name}__src`] = decode(sources[name])
      } else {
        fields[name] = decode(table)
      }
    }
    if (data.delta) fields._delta = { base: data.delta.base, tables: Object.keys(sources) }
    return this.payload(m.selection, fields)
  }

  private payload(selection: SelectionState, fields: Record<string, unknown>) {
    this.values = selection.values
    for (const key of Object.keys(selection.values)) this.known.add(key)
    // Absent means nothing selected; the store keeps a key it is not sent, so
    // a cleared one goes as null
    const store: Record<string, unknown> = {
      id: STORE_SESSION,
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

  /** The messages for the state a view sends (App.vue sendStateToStreamlit). */
  toEngine(state: Record<string, unknown>): ToEngine[] {
    const messages: ToEngine[] = []
    const view = this.view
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
    return messages
  }
}

export interface WsHostOptions {
  /** The server's WebSocket endpoint, e.g. ws://127.0.0.1:8000/ws */
  url: string
  view: string
  session: string
  /** Called with the height the view needs, in pixels. */
  onHeight: (px: number) => void
  /** The height of the view's content, for a view that asks to fit it. */
  measure: () => number
}

/** Options for a view in an iframe of the server's page (/view/index.html). */
export function frameOptions(location: Location = window.location): WsHostOptions {
  const params = new URLSearchParams(location.search)
  const view = params.get('view') ?? ''
  const url = new URL('../ws', location.href)
  url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
  url.search = ''
  return {
    url: url.toString(),
    view,
    session: params.get('session') ?? '',
    onHeight: (height) =>
      window.parent.postMessage({ type: 'openms-insight:height', view, height }, '*'),
    measure: () => Math.ceil(document.documentElement.scrollHeight),
  }
}

export function createWsHost(options: WsHostOptions): ViewHost {
  const { view, session } = options
  const base = new URL(options.url)
  base.search = new URLSearchParams({ view, session }).toString()

  const adapter = new ProtocolAdapter(view)
  const handlers = new Set<(update: RenderUpdate) => void>()
  const pending: string[] = []
  let socket: WebSocket | null = null

  const send = (message: ToEngine) => {
    const text = JSON.stringify(message)
    if (socket?.readyState === WebSocket.OPEN) socket.send(text)
    else pending.push(text)
  }

  const connect = () => {
    socket = new WebSocket(base.toString())
    socket.onopen = () => {
      for (const message of pending.splice(0)) socket?.send(message)
    }
    socket.onmessage = (event: MessageEvent<string>) => {
      const args = adapter.toRender(JSON.parse(event.data))
      if (args === null) return
      const update: RenderUpdate = { args, theme: LIGHT }
      for (const handler of handlers) handler(update)
    }
  }

  return {
    setHeight(px?: number): void {
      const height = px ?? options.measure()
      if (height > 0) options.onHeight(height)
    },
    ready(): void {
      if (socket === null) connect()
    },
    onRender(handler: (update: RenderUpdate) => void): () => void {
      handlers.add(handler)
      return () => handlers.delete(handler)
    },
    sendState(state: Record<string, unknown>): void {
      for (const message of adapter.toEngine(state)) send(message)
    },
    isTable(value: unknown): value is HostTable {
      return value instanceof WsTable
    },
  }
}
