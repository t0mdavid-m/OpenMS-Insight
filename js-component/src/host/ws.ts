/**
 * The WebSocket host: the view talks to openms_insight.hosts.server over one
 * WebSocket, in the messages of the view protocol (./protocol), with tables as
 * base64 Arrow IPC in the messages.
 */

import type { ToEngine } from '@openms-insight/contracts'
import type { HostTable, RenderUpdate, Theme, ViewHost } from '.'
import { DecodedTable, ProtocolAdapter } from './protocol'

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
      return value instanceof DecodedTable
    },
  }
}
