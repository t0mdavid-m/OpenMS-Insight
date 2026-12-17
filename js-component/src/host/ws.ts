/**
 * The WebSocket host: the view runs in an iframe of a page served by
 * openms_insight.hosts.server and talks to it over one WebSocket.
 *
 * Renders arrive as JSON in the payload shape bridge.py sends to Streamlit,
 * with each table as { __arrow__: <base64 Arrow IPC stream> }.
 */

import { tableFromIPC, type Table } from 'apache-arrow'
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

function decodeTables(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(decodeTables)
  if (value === null || typeof value !== 'object') return value
  const encoded = (value as { __arrow__?: unknown }).__arrow__
  if (typeof encoded === 'string') {
    const bytes = Uint8Array.from(atob(encoded), (c) => c.charCodeAt(0))
    return new WsTable(tableFromIPC(bytes))
  }
  return Object.fromEntries(
    Object.entries(value as Record<string, unknown>).map(([k, v]) => [k, decodeTables(v)])
  )
}

export function createWsHost(location: Location = window.location): ViewHost {
  const params = new URLSearchParams(location.search)
  const view = params.get('view') ?? ''
  const session = params.get('session') ?? ''
  const scheme = location.protocol === 'https:' ? 'wss' : 'ws'
  // The page and the bundle are served by the same server: /view/index.html
  const base = new URL('../ws', location.href)
  base.protocol = `${scheme}:`
  base.search = new URLSearchParams({ view, session }).toString()

  const handlers = new Set<(update: RenderUpdate) => void>()
  const pending: string[] = []
  let socket: WebSocket | null = null

  const connect = () => {
    socket = new WebSocket(base.toString())
    socket.onopen = () => {
      for (const message of pending.splice(0)) socket?.send(message)
    }
    socket.onmessage = (event: MessageEvent<string>) => {
      const message = JSON.parse(event.data) as { type: string; args: Record<string, unknown> }
      if (message.type !== 'render') return
      const update: RenderUpdate = {
        args: decodeTables(message.args) as Record<string, unknown>,
        theme: LIGHT,
      }
      for (const handler of handlers) handler(update)
    }
  }

  return {
    setHeight(px?: number): void {
      const height = px ?? Math.ceil(document.documentElement.scrollHeight)
      window.parent.postMessage({ type: 'openms-insight:height', view, height }, '*')
    },
    ready(): void {
      if (socket === null) connect()
    },
    onRender(handler: (update: RenderUpdate) => void): () => void {
      handlers.add(handler)
      return () => handlers.delete(handler)
    },
    sendState(state: Record<string, unknown>): void {
      const message = JSON.stringify(state)
      if (socket?.readyState === WebSocket.OPEN) socket.send(message)
      else pending.push(message)
    },
    isTable(value: unknown): value is HostTable {
      return value instanceof WsTable
    },
  }
}
