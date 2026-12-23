/**
 * The host a view runs in (ADR 0002).
 *
 * Views ask the host for what used to come from streamlit-component-lib (the
 * frame height, the theme type) so that only the host implementation knows
 * which framework it runs in. Each mounted view app has its own host
 * (mountView): components reach it as `this.$viewHost`, composables with
 * `useHost()`, stores as `this.$viewHost`.
 */

import { inject, type InjectionKey } from 'vue'
import type { Table } from 'apache-arrow'
import type { Theme } from '@openms-insight/contracts'

export type { Theme }

/**
 * One render from the engine: the view's arguments (with its data and the
 * selection state, in the shape bridge.py sends today) and the page's theme.
 */
export interface RenderUpdate {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  args: Record<string, any>
  theme?: Theme
}

/** A table as the host delivers it: an Arrow table under `table`. */
export interface HostTable {
  readonly table: Table
}

/** What a view needs from its host today; grows toward contracts' Host. */
export interface ViewHost {
  /** The height the view wants, in pixels; none to fit its content. */
  setHeight(px?: number): void
  /** The view is ready for its first render. */
  ready(): void
  /** Call handler on every render; returns the unsubscribe function. */
  onRender(handler: (update: RenderUpdate) => void): () => void
  /** Send the view's state (selection, data requests, events) to the engine. */
  sendState(state: Record<string, unknown>): void
  /** Whether an argument value is a table the host delivered. */
  isTable(value: unknown): value is HostTable
}

export const HOST_KEY: InjectionKey<ViewHost> = Symbol('openms-insight-host')

/** The host of the view app this composable runs in (call it in setup). */
export function useHost(): ViewHost {
  const host = inject(HOST_KEY, null)
  if (host === null) throw new Error('No view host: mount views with mountView()')
  return host
}

declare module 'vue' {
  interface ComponentCustomProperties {
    $viewHost: ViewHost
  }
}

declare module 'pinia' {
  interface PiniaCustomProperties {
    $viewHost: ViewHost
  }
}
