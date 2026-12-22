/**
 * <openms-insight-view>: a view as a Custom Element, for any web page or
 * framework (React, Angular, plain HTML), connected to an InsightServer.
 *
 *   <script type="module" src="openms-insight-views.js"></script>
 *   <link rel="stylesheet" href="openms-insight-views.css">
 *   <openms-insight-view server="ws://127.0.0.1:8000/ws" session="s1"
 *                        view="spectra"></openms-insight-view>
 *
 * Views with the same server and session share their selections. Vue is
 * bundled; the page needs nothing else.
 */

import { createWsHost } from './host/ws'
import { mountView } from './mount'

export { mountView } from './mount'
export { createWsHost, type WsHostOptions } from './host/ws'
export type { ViewHost, RenderUpdate, HostTable, Theme } from './host'

export class InsightViewElement extends HTMLElement {
  private unmount: (() => void) | null = null

  connectedCallback(): void {
    if (this.unmount !== null) return
    const server = this.getAttribute('server')
    const view = this.getAttribute('view')
    if (!server || !view) {
      throw new Error('<openms-insight-view> needs server and view attributes')
    }
    this.style.display = 'block'
    const root = document.createElement('div')
    this.appendChild(root)
    const host = createWsHost({
      url: server,
      view,
      session: this.getAttribute('session') ?? 'default',
      onHeight: (px) => {
        this.style.height = `${px}px`
      },
      measure: () => Math.ceil(root.scrollHeight),
    })
    this.unmount = mountView(root, host)
  }

  disconnectedCallback(): void {
    this.unmount?.()
    this.unmount = null
    this.replaceChildren()
  }
}

if (!customElements.get('openms-insight-view')) {
  customElements.define('openms-insight-view', InsightViewElement)
}
