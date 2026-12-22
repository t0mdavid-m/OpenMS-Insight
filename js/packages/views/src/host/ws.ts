/**
 * The WebSocket host: the view talks to openms_insight.hosts.server over one
 * WebSocket, in the messages of the view protocol (./protocol). It asks for
 * tables in binary frames (`tables=binary`): a render with tables comes as one
 * frame holding the message and the tables' Arrow bytes (readFrame); any other
 * message as JSON text, with a table as base64 Arrow IPC.
 */

import { tableFromIPC } from 'apache-arrow'
import type { ToEngine } from '@openms-insight/contracts'
import type { HostTable, RenderUpdate, Theme, ViewHost } from '.'
import { DecodedTable, ProtocolAdapter, decodeInline, type ResolveTable } from './protocol'

const LIGHT: Theme = {
  base: 'light',
  primaryColor: '#ff4b4b',
  backgroundColor: '#ffffff',
  secondaryBackgroundColor: '#f0f2f6',
  textColor: '#31333f',
  font: 'sans-serif',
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

interface FrameTable {
  kind: 'table' | 'source'
  name: string
  offset: number
  length: number
}

/**
 * A binary frame of the server (openms_insight.hosts.server.binary_frame): a
 * little-endian uint32, the length of a JSON header `{ message, tables }`, the
 * header, then each table's Arrow IPC bytes at its offset. Returns the message
 * and the resolver of its tables, which reads them in place.
 */
export function readFrame(buffer: ArrayBuffer): {
  message: unknown
  resolve: ResolveTable
} {
  const length = new DataView(buffer).getUint32(0, true)
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 4, length))) as {
    message: unknown
    tables: FrameTable[]
  }
  const tables = new Map(header.tables.map((t) => [`${t.kind}:${t.name}`, t]))
  const resolve: ResolveTable = (payload, place) => {
    const table = tables.get(`${place.kind}:${place.name}`)
    if (table === undefined) return decodeInline(payload, place)
    return new DecodedTable(tableFromIPC(new Uint8Array(buffer, table.offset, table.length)))
  }
  return { message: header.message, resolve }
}

export function createWsHost(options: WsHostOptions): ViewHost {
  const { view, session } = options
  const base = new URL(options.url)
  base.search = new URLSearchParams({
    view,
    session,
    tables: 'binary',
  }).toString()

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
    socket.binaryType = 'arraybuffer'
    socket.onopen = () => {
      for (const message of pending.splice(0)) socket?.send(message)
    }
    socket.onmessage = (event: MessageEvent<string | ArrayBuffer>) => {
      let args: Record<string, unknown> | null
      if (typeof event.data === 'string') {
        args = adapter.toRender(JSON.parse(event.data))
      } else {
        const { message, resolve } = readFrame(event.data)
        args = adapter.toRender(message, resolve)
      }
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
      return value instanceof DecodedTable
    },
  }
}
