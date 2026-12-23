/**
 * The Streamlit host: the only module that imports streamlit-component-lib.
 *
 * Python's bridge (rendering/bridge.py) sends the view protocol's render
 * message as the `message` argument, with its tables beside it as Streamlit
 * Arrow arguments (`table__<name>`, `source__<name>`), and takes the view's
 * protocol messages as the component's value. Streamlit returns a component's
 * last value on every run, so each value carries a `seq` the bridge applies
 * once.
 */

import {
  ArrowTable,
  Streamlit,
  type RenderData,
  type Theme as StreamlitTheme,
} from 'streamlit-component-lib'
import type { HostTable, RenderUpdate, Theme, ViewHost } from '.'
import { ProtocolAdapter, type ResolveTable } from './protocol'

/** Streamlit's theme as the views' Theme. */
export function toTheme(theme: StreamlitTheme | undefined): Theme | undefined {
  if (theme === undefined) return undefined
  return { ...theme, base: theme.base === 'dark' ? 'dark' : 'light' }
}

// Tells this view's values from those of an earlier view under the same key
const instance = Math.random().toString(36).slice(2, 10)
let sent = 0

const adapter = new ProtocolAdapter('')

export const streamlitHost: ViewHost = {
  setHeight(px?: number): void {
    Streamlit.setFrameHeight(px)
  },
  ready(): void {
    Streamlit.setComponentReady()
  },
  onRender(handler: (update: RenderUpdate) => void): () => void {
    const listener = (event: Event) => {
      const detail = (event as CustomEvent<RenderData>).detail
      const resolve: ResolveTable = (_payload, place) => {
        const table = detail.args[`${place.kind}__${place.name}`]
        if (!(table instanceof ArrowTable)) {
          throw new Error(`[openms-insight] no ${place.kind} '${place.name}' beside the render`)
        }
        return table
      }
      const args = adapter.toRender(detail.args.message, resolve)
      if (args !== null) handler({ args, theme: toTheme(detail.theme) })
    }
    Streamlit.events.addEventListener(Streamlit.RENDER_EVENT, listener)
    return () => Streamlit.events.removeEventListener(Streamlit.RENDER_EVENT, listener)
  },
  sendState(state: Record<string, unknown>): void {
    const messages = adapter.toEngine(state)
    if (messages.length === 0) return
    const value: Record<string, unknown> = { seq: `${instance}:${++sent}`, messages }
    // The view's last height, so Python reserves it when the view is drawn again
    if (typeof state._frameHeight === 'number') value.frameHeight = state._frameHeight
    Streamlit.setComponentValue(value)
  },
  isTable(value: unknown): value is HostTable {
    return value instanceof ArrowTable
  },
}
