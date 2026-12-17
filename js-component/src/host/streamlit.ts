/**
 * The Streamlit host: the only module that imports streamlit-component-lib.
 */

import {
  ArrowTable,
  Streamlit,
  type RenderData,
  type Theme as StreamlitTheme,
} from 'streamlit-component-lib'
import type { HostTable, RenderUpdate, Theme, ViewHost } from '.'

/** Streamlit's theme as the views' Theme. */
export function toTheme(theme: StreamlitTheme | undefined): Theme | undefined {
  if (theme === undefined) return undefined
  return { ...theme, base: theme.base === 'dark' ? 'dark' : 'light' }
}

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
      handler({ args: detail.args, theme: toTheme(detail.theme) })
    }
    Streamlit.events.addEventListener(Streamlit.RENDER_EVENT, listener)
    return () => Streamlit.events.removeEventListener(Streamlit.RENDER_EVENT, listener)
  },
  sendState(state: Record<string, unknown>): void {
    Streamlit.setComponentValue(state)
  },
  isTable(value: unknown): value is HostTable {
    return value instanceof ArrowTable
  },
}
