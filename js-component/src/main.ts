import { mountView } from './mount'
import { streamlitHost } from './host/streamlit'
import { createWsHost, frameOptions } from './host/ws'

// Inside Streamlit unless the page that loads the view names another host
const hostName = new URLSearchParams(window.location.search).get('host')
mountView('#app', hostName === 'ws' ? createWsHost(frameOptions()) : streamlitHost)
