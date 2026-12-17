/**
 * The host a view runs in (ADR 0002).
 *
 * Views ask the host for what used to come from streamlit-component-lib (the
 * frame height, the theme type) so that only the host implementation knows
 * which framework it runs in. The Streamlit bundle installs the Streamlit host
 * in main.ts; a WebSocket page or a Tauri window installs its own.
 */

import type { Theme } from '@openms-insight/contracts'

export type { Theme }

/** What a view needs from its host today; grows toward contracts' Host. */
export interface ViewHost {
  /** The height the view wants, in pixels; none to fit its content. */
  setHeight(px?: number): void
}

let current: ViewHost | null = null

export function setHost(host: ViewHost): void {
  current = host
}

export function getHost(): ViewHost {
  if (current === null) throw new Error('No view host installed (setHost)')
  return current
}
