/**
 * Mount one view app on an element, with the host it talks through.
 *
 * Each mounted view gets its own Vue app, Pinia stores and host, so several
 * views can share one document (the custom element) or each have a frame of
 * their own (Streamlit, the WebSocket page).
 */

import { createApp, markRaw } from 'vue'
import { createPinia } from 'pinia'
import { createVuetify } from 'vuetify'
import App from './App.vue'
import { HOST_KEY, type HostTable, type ViewHost } from './host'
import { fullscreen } from './utils/fullscreen'

// Vuetify
import '@mdi/font/css/materialdesignicons.css'
import 'vuetify/styles'

/**
 * The host as its view uses it. In full screen the page gives the view's frame
 * the height of the screen. A height the view asks for meanwhile (a plot does
 * after every redraw, with the height it has then) would stay with the frame
 * when the view is back in the page and leave a gap below it, so it is not
 * passed on: the frame keeps the height it had.
 */
function inPage(host: ViewHost): ViewHost {
  return {
    setHeight: (px) => {
      if (!fullscreen.value) host.setHeight(px)
    },
    ready: () => host.ready(),
    onRender: (handler) => host.onRender(handler),
    sendState: (state) => host.sendState(state),
    isTable: (value): value is HostTable => host.isTable(value),
  }
}

export function mountView(element: Element | string, given: ViewHost): () => void {
  const host = inPage(given)
  const app = createApp(App)

  const pinia = createPinia()
  pinia.use(() => ({ $viewHost: markRaw(host) }))
  app.use(pinia)

  app.use(
    // Components and directives are imported where a view uses them
    // (vite-plugin-vuetify), so each view loads only the Vuetify code and
    // styles it needs
    createVuetify()
  )

  app.provide(HOST_KEY, host)
  app.config.globalProperties.$viewHost = host

  app.mount(element)
  return () => app.unmount()
}
