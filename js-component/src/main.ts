import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import { setHost } from './host'
import { streamlitHost } from './host/streamlit'

// Vuetify
import '@mdi/font/css/materialdesignicons.css'
import 'vuetify/styles'
import { createVuetify } from 'vuetify'

// This bundle runs inside Streamlit
setHost(streamlitHost)

const app = createApp(App)

app.use(createPinia())

app.use(
  // Components and directives are imported where a view uses them
  // (vite-plugin-vuetify), so each view loads only the Vuetify code and
  // styles it needs
  createVuetify()
)

app.mount('#app')
