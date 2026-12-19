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
import { HOST_KEY, type ViewHost } from './host'

// Vuetify
import '@mdi/font/css/materialdesignicons.css'
import 'vuetify/styles'

export function mountView(element: Element | string, host: ViewHost): () => void {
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
