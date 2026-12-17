/**
 * The Streamlit host: the only module besides the Streamlit data store and
 * App.vue that imports streamlit-component-lib.
 */

import { Streamlit, type Theme as StreamlitTheme } from 'streamlit-component-lib'
import type { Theme, ViewHost } from '.'

export const streamlitHost: ViewHost = {
  setHeight(px?: number): void {
    Streamlit.setFrameHeight(px)
  },
}

/** Streamlit's theme as the views' Theme. */
export function toTheme(theme: StreamlitTheme | undefined): Theme | undefined {
  if (theme === undefined) return undefined
  return { ...theme, base: theme.base === 'dark' ? 'dark' : 'light' }
}
