<template>
  <div
    v-if="componentArgs !== undefined"
    class="insight-root"
    :class="{ 'view-fullscreen': fullscreen }"
    :style="fullscreenStyle"
  >
    <HelpIcon
      v-if="componentArgs.help && !helpInCard && helpState.claimed === 0"
      :text="componentArgs.help"
      floating
    />
    <AnnotationLayer />
    <component
      :is="currentComponent"
      :args="shownArgs"
      :index="0"
    />
  </div>
  <InsightLoader v-else />
</template>

<script lang="ts">
import { defineAsyncComponent, defineComponent, provide, watch, toRaw, type Component } from 'vue'
import { HELP_KEY, createHelpState } from './composables/useHelp'
import { useTheme } from 'vuetify'
import { stateValues, useStreamlitDataStore } from './stores/streamlit-data'
import { useSelectionStore } from '@/stores/selection'
import { useHost, type RenderUpdate } from '@/host'
import type { ComponentArgs, ComponentLayout } from './types/component'
import { applyAppTheme } from './utils/appTheme'
import { fullscreen, resizePlots, screenHeight } from './utils/fullscreen'
import { registerView } from './utils/panel/framePanel'
import AnnotationLayer from './components/annotations/AnnotationLayer.vue'
import HelpIcon from './components/common/HelpIcon.vue'
import InsightLoader from './components/common/InsightLoader.vue'
import { useAnnotationStore } from './stores/annotations'

// Height of the view with its data, measured; sent along with the next state
let reportedFrameHeight = 0
// Full screen: smallest height a view is given, and adjustments before giving up
const MIN_FIT_HEIGHT = 100
const MAX_FIT_TRIES = 6

/** Height of everything a (scrolling) element shows, its last margin included. */
function contentHeight(root: HTMLElement): number {
  const top = root.getBoundingClientRect().top - root.scrollTop
  let bottom = 0
  for (const child of Array.from(root.children) as HTMLElement[]) {
    const rect = child.getBoundingClientRect()
    if (rect.height === 0 && rect.width === 0) continue
    const style = getComputedStyle(child)
    if (style.position === 'absolute' || style.position === 'fixed') continue
    bottom = Math.max(bottom, rect.bottom + (parseFloat(style.marginBottom) || 0) - top)
  }
  return Math.ceil(bottom)
}
// Each view is its own chunk, so a page with several views does not load and
// run Plotly in every table's frame. While a chunk loads the view shows the loader.
const view = (loader: () => Promise<{ default: Component }>) =>
  defineAsyncComponent({ loader, loadingComponent: InsightLoader, delay: 0 })
const TabulatorTable = view(() => import('./components/tabulator/TabulatorTable.vue'))
const PlotlyLineplot = view(() => import('./components/plotly/PlotlyLineplot.vue'))
const PlotlyHeatmap = view(() => import('./components/plotly/PlotlyHeatmap.vue'))
const PlotlyClusteredHeatmap = view(() => import('./components/plotly/PlotlyClusteredHeatmap.vue'))
const PlotlyMirrorPlot = view(() => import('./components/plotly/PlotlyMirrorPlot.vue'))
const PlotlyVolcano = view(() => import('./components/plotly/PlotlyVolcano.vue'))
const PlotlyPca = view(() => import('./components/plotly/PlotlyPca.vue'))
const PlotlySeries = view(() => import('./components/plotly/PlotlySeries.vue'))
const Plotly3D = view(() => import('./components/plotly/Plotly3D.vue'))
const PlotlyDeconvolvedSpectrum = view(() => import('./components/plotly/PlotlyDeconvolvedSpectrum.vue'))
const SequenceView = view(() => import('./components/sequence/SequenceView.vue'))
const ProteinSequenceView = view(() => import('./components/protein/ProteinSequenceView.vue'))
const ProteinStructureView = view(() => import('./components/protein/ProteinStructureView.vue'))
const OligomerTable = view(() => import('./components/oligomer/OligomerTable.vue'))

export default defineComponent({
  name: 'App',
  components: {
    AnnotationLayer,
    HelpIcon,
    InsightLoader,
    TabulatorTable,
    PlotlyLineplot,
    PlotlyHeatmap,
    PlotlyClusteredHeatmap,
    PlotlyMirrorPlot,
    PlotlyVolcano,
    PlotlyPca,
    PlotlySeries,
    Plotly3D,
    PlotlyDeconvolvedSpectrum,
    SequenceView,
    ProteinSequenceView,
    ProteinStructureView,
    OligomerTable,
  },
  setup() {
    const streamlitDataStore = useStreamlitDataStore()
    const selectionStore = useSelectionStore()
    const host = useHost()

    // A toolbar or table title that draws the help icon in its own row claims
    // it; the icon floats in the corner only while no view has claimed it
    const helpState = createHelpState()
    provide(HELP_KEY, helpState)
    watch(
      () => {
        const c = streamlitDataStore.args?.components
        const a = c && c.length > 0 && c[0].length > 0 ? c[0][0].componentArgs : undefined
        const inCard = ['SequenceView', 'ProteinSequenceView'].includes(String(a?.componentType))
        return a?.help && !inCard ? String(a.help) : ''
      },
      (text) => { helpState.text = text },
      { immediate: true },
    )

    // What the user marked on the data shown comes with every render; a view
    // without the argument cannot be annotated (stores/annotations.ts)
    const annotationStore = useAnnotationStore()
    watch(
      () => {
        const c = streamlitDataStore.args?.components
        return c && c.length > 0 && c[0].length > 0 ? c[0][0].componentArgs?.annotations : undefined
      },
      (annotations) => annotationStore.adopt(annotations),
      { immediate: true },
    )

    // The page's full screen panel finds this view, and the views linked to it,
    // by what the view tells it (core/panel.py)
    watch(
      () => {
        const c = streamlitDataStore.args?.components
        const a = c && c.length > 0 && c[0].length > 0 ? c[0][0].componentArgs : undefined
        return [a?.panel, streamlitDataStore.theme] as const
      },
      ([panel, theme]) => {
        if (!panel) return
        registerView({
          key: panel.key,
          title: panel.title,
          identifiers: panel.identifiers,
          theme: theme
            ? {
                backgroundColor: theme.backgroundColor,
                secondaryBackgroundColor: theme.secondaryBackgroundColor,
                textColor: theme.textColor,
                primaryColor: theme.primaryColor,
                font: theme.font,
              }
            : undefined,
        })
      },
      { immediate: true },
    )

    // Checkboxes, switches and buttons take the app's primary colour
    const vuetifyTheme = useTheme()
    watch(
      () => streamlitDataStore.theme?.primaryColor,
      (primary) => {
        if (!primary) return
        for (const name of ['light', 'dark']) {
          const t = vuetifyTheme.themes.value[name]
          if (t) t.colors.primary = primary
        }
      },
      { immediate: true },
    )

    // Watch selection store counter and send state back to Python
    // We watch counter (a primitive) instead of deep-watching the entire state.
    // This avoids creating a spread object on every reactivity check.
    // Counter increments on every selection change, so this captures all updates.
    let lastSentCounter: number | undefined = undefined
    let lastSentHash: string | undefined = undefined
    let lastSentAnnotationsHash: string | undefined = undefined
    let lastSentRequestedData = false
    let dataRequests = 0

    // Debounce utility for selection state updates
    // This prevents rapid clicks from overwhelming Streamlit with reruns
    let sendStateTimeout: ReturnType<typeof setTimeout> | null = null
    const DEBOUNCE_MS = 100 // 100ms debounce window

    const sendStateToStreamlit = () => {
      // Before its first render the view holds nothing Python does not know,
      // and each value sent would cost the page a rerun. A request for data is
      // the exception: a view whose first data never arrived (its message was
      // dropped when a rerun started) has not rendered, and without the request
      // Python would keep sending only the hash and the view would stay on
      // its loader
      if (streamlitDataStore.renderData === null && !streamlitDataStore.requestData) return
      const currentCounter = selectionStore.$state.counter
      const currentHash = streamlitDataStore.hash || null
      const currentAnnotations = streamlitDataStore.annotations
      // Hash annotations to detect changes (use peak_id array as proxy for full content)
      const annotationsHash = currentAnnotations
        ? JSON.stringify(currentAnnotations.peak_id)
        : undefined

      // What the user marked that the engine has not acknowledged goes with
      // every value: a host that keeps only the last one (Streamlit) then loses
      // none of it. Only changes no value carried yet are a reason to send one
      const marked = annotationStore.outgoing()
      const newlyMarked = marked !== null && marked.last > annotationStore.sent

      // Avoid duplicate sends for same counter+hash+annotations combination
      const event = streamlitDataStore.event
      const nothingToTell = event === null && !newlyMarked
      const sameAsSent =
        currentCounter === lastSentCounter && currentHash === lastSentHash && annotationsHash === lastSentAnnotationsHash
      if (nothingToTell && sameAsSent) {
        console.log('[App] sendStateToStreamlit: SKIPPED (duplicate)', {
          timestamp: Date.now(),
          counter: currentCounter,
        })
        return
      }
      // A new data hash alone is nothing new for Python, which sent that data.
      // After a data request it is: Streamlit keeps returning the last value
      // sent, so a value still carrying the request would ask on every run.
      const reportsNothingNew =
        annotationsHash === lastSentAnnotationsHash &&
        !streamlitDataStore.requestData &&
        !lastSentRequestedData
      lastSentCounter = currentCounter
      lastSentHash = currentHash ?? undefined
      lastSentAnnotationsHash = annotationsHash

      // Deep clone to remove Vue reactivity proxies before sending to Streamlit
      // This prevents "Proxy object could not be cloned" errors
      const plainState = JSON.parse(JSON.stringify(selectionStore.$state))

      // The selection values are exactly what Python just sent (its counter
      // moved because Python's did, a view wrote back a value it already had, or
      // new data arrived): sending them back would only rerun the script, once
      // per component on the page.
      if (nothingToTell && reportsNothingNew && stateValues(plainState) === streamlitDataStore.lastPythonState) {
        console.log('[App] sendStateToStreamlit: SKIPPED (state is Python\'s)', {
          timestamp: Date.now(),
          counter: currentCounter,
        })
        return
      }

      // Find pagination identifier and value for logging
      const paginationIdentifier = Object.keys(plainState).find(k =>
        typeof plainState[k] === 'object' && plainState[k]?.page !== undefined
      )
      const paginationValue = paginationIdentifier ? plainState[paginationIdentifier] : undefined

      console.log('[App] ===== sendStateToStreamlit =====', {
        timestamp: Date.now(),
        counter: currentCounter,
        hash: currentHash?.substring(0, 8),
        paginationIdentifier,
        paginationValue,
        requestData: streamlitDataStore.requestData,
      })

      // Echo back Vue's current data hash so Python knows if Vue has the data
      // This enables bidirectional hash confirmation for cache optimization
      plainState._vueDataHash = currentHash
      // Include annotations from components like SequenceView
      if (currentAnnotations) {
        plainState._annotations = JSON.parse(JSON.stringify(currentAnnotations))
      }
      // Signal Python if we need data (cache miss after page navigation)
      lastSentRequestedData = streamlitDataStore.requestData
      if (streamlitDataStore.requestData) {
        // A new value per request, so Python can tell it from the kept one
        plainState._requestData = ++dataRequests
        streamlitDataStore.clearRequestData()
      }
      if (event !== null) {
        plainState._event = JSON.parse(JSON.stringify(event))
        streamlitDataStore.event = null
      }
      if (marked !== null) {
        plainState._annotationChanges = JSON.parse(JSON.stringify({ client: marked.client, ops: marked.ops }))
      }
      // The view's last height, so Python reserves it when the view is drawn again
      if (reportedFrameHeight > 0) plainState._frameHeight = reportedFrameHeight
      host.sendState(plainState)
      if (marked !== null) annotationStore.handedOver(marked.last)
      console.log('[App] sendState CALLED')
    }

    // Debounced version for selection changes - batches rapid clicks. A change
    // after a quiet period is sent at once (a single click should not wait for
    // the window); changes following it within the window are batched.
    let lastDebouncedSend = 0
    const debouncedSendState = () => {
      if (sendStateTimeout) {
        clearTimeout(sendStateTimeout)
      } else if (Date.now() - lastDebouncedSend >= DEBOUNCE_MS) {
        lastDebouncedSend = Date.now()
        sendStateToStreamlit()
        return
      }
      sendStateTimeout = setTimeout(() => {
        lastDebouncedSend = Date.now()
        sendStateToStreamlit()
        sendStateTimeout = null
      }, DEBOUNCE_MS)
    }

    // Flush any pending debounced state (used before immediate sends)
    const flushPendingState = () => {
      if (sendStateTimeout) {
        clearTimeout(sendStateTimeout)
        sendStateTimeout = null
      }
    }

    // Watch counter, hash, annotations, and requestData to ensure Python always knows Vue's state
    // Counter changes (selection updates) are debounced to prevent rapid click cascades
    watch(() => selectionStore.$state.counter, (newVal, oldVal) => {
      // On first load (immediate: true), send immediately
      if (oldVal === undefined) {
        sendStateToStreamlit()
      } else {
        // Debounce subsequent selection changes to batch rapid clicks
        debouncedSendState()
      }
    }, { immediate: true })
    // Hash and annotation changes are sent immediately (data sync, not user interaction)
    watch(() => streamlitDataStore.hash, () => sendStateToStreamlit())
    watch(() => streamlitDataStore.annotations, () => sendStateToStreamlit(), { deep: true })
    // RequestData needs immediate response - flush any pending debounced state first
    watch(() => streamlitDataStore.requestData, (newVal) => {
      if (newVal) {
        flushPendingState()
        sendStateToStreamlit()
      }
    })

    // A view's action goes out at once, with any pending selection
    watch(() => streamlitDataStore.event, (newVal) => {
      if (newVal !== null) {
        flushPendingState()
        sendStateToStreamlit()
      }
    })
    // And so does what the user marked on the view (stores/annotations.ts)
    watch(() => annotationStore.sendTick, () => {
      flushPendingState()
      sendStateToStreamlit()
    })

    // Watch for height changes and update frame height
    watch(
      () => streamlitDataStore.allDataForDrawing?.height,
      (newHeight) => {
        if (newHeight && typeof newHeight === 'number') {
          host.setHeight(newHeight)
        }
      },
      { immediate: true }
    )

    return { streamlitDataStore, selectionStore, helpState, fullscreen, screenHeight }
  },
  data() {
    return {
      resizeObserver: undefined as ResizeObserver | undefined,
      stopRenders: undefined as (() => void) | undefined,
      /**
       * In full screen, pixels added to (or taken from) the first guess of the
       * view's height so that the view, with its toolbars, titles and legends,
       * ends at the bottom of the window. Measured, since only the view knows
       * how much it draws around the height it is given.
       */
      fitOffset: 0,
      fitTries: 0,
      fitTimer: undefined as number | undefined,
      fitObserver: undefined as ResizeObserver | undefined,
    }
  },
  computed: {
    /**
     * Get the component args from the first (and only) component in the layout.
     * Python sends: components: [[{componentArgs: {...}}]]
     */
    componentArgs(): ComponentArgs | undefined {
      const components = this.streamlitDataStore.args?.components
      if (components && components.length > 0 && components[0].length > 0) {
        return components[0][0].componentArgs
      }
      return undefined
    },

    /** The arguments the view is drawn with: in full screen, as tall as the screen. */
    shownArgs(): ComponentArgs | undefined {
      const args = this.componentArgs
      if (!args || !this.fullscreen) return args
      const height = Math.max(MIN_FIT_HEIGHT, this.screenHeight - 16 + this.fitOffset)
      const sized: Record<string, unknown> = { ...args, height }
      // The structure viewer sizes its canvas apart from its controls
      if ('viewerHeight' in args || args.componentType === 'ProteinStructureView') {
        sized.viewerHeight = Math.max(MIN_FIT_HEIGHT, this.screenHeight - 176 + this.fitOffset)
      }
      return sized as unknown as ComponentArgs
    },
    /** In full screen the view sits on the app's background and scrolls if taller. */
    fullscreenStyle(): Record<string, string> | undefined {
      if (!this.fullscreen) return undefined
      return {
        background: this.streamlitDataStore.theme?.backgroundColor || '#ffffff',
        height: '100vh',
        overflow: 'auto',
      }
    },
    /**
     * Views drawn on a card show their help icon in the card's corner.
     */
    helpInCard(): boolean {
      return ['SequenceView', 'ProteinSequenceView'].includes(String(this.componentArgs?.componentType))
    },
    /**
     * Get the Vue component based on componentType.
     */
    currentComponent(): Component | null {
      const componentType = this.componentArgs?.componentType
      switch (componentType) {
        case 'TabulatorTable':
          return TabulatorTable
        case 'PlotlyLineplotUnified':
        case 'PlotlyLineplot':
          return PlotlyLineplot
        case 'PlotlyHeatmap':
          return PlotlyHeatmap
        case 'PlotlyClusteredHeatmap':
          return PlotlyClusteredHeatmap
        case 'PlotlyMirrorPlot':
          return PlotlyMirrorPlot
        case 'PlotlyVolcano':
          return PlotlyVolcano
        case 'PlotlyPca':
          return PlotlyPca
        case 'PlotlySeries':
          return PlotlySeries
        case 'Plotly3D':
          return Plotly3D
        case 'PlotlyDeconvolvedSpectrum':
          return PlotlyDeconvolvedSpectrum
        case 'SequenceView':
          return SequenceView
        case 'ProteinSequenceView':
          return ProteinSequenceView
        case 'ProteinStructureView':
          return ProteinStructureView
        case 'OligomerTable':
          return OligomerTable
        default:
          console.warn(`Unknown component type: ${componentType}`)
          return null
      }
    },
  },
  watch: {
    // A new window size or a view that just went full screen: fit the view again
    fullscreen(on: boolean) {
      if (on) this.refit()
      else this.stopFit()
    },
    screenHeight() {
      if (this.fullscreen) this.refit()
    },
    'streamlitDataStore.hash'() {
      if (this.fullscreen) this.refit()
    },
    // Plots keep the height they were drawn with until they redraw: resize them now
    'shownArgs.height'(height: number | undefined, previous: number | undefined) {
      if (typeof height === 'number' && typeof previous === 'number' && height !== previous) {
        this.$nextTick(() => resizePlots(height - previous))
      }
    },
  },
  created() {
    this.$viewHost.ready()
    // No height of its own here: the frame starts at the height Python gave the
    // view and keeps it until the view has its data (see mounted)
    this.stopRenders = this.$viewHost.onRender(this.updateStreamlitData)
  },
  mounted() {
    // Use ResizeObserver to update frame height only when size actually changes
    // This replaces polling (setInterval every 500ms) with event-driven updates
    // Until the data arrives the view shows a placeholder, whose height is not
    // the view's: measured, the frame shrank to it and grew again with the data,
    // and everything below jumped twice. It keeps Python's height until then.
    // Measured on the view, not the document: while a table lays out new rows
    // the document is briefly taller than the view, and the frame grew to that.
    this.resizeObserver = new ResizeObserver(() => {
      if (this.streamlitDataStore.hash) this.reportViewHeight()
    })
    this.resizeObserver.observe(this.$el as HTMLElement)
    // The data may leave the size as it was, so no resize follows: measure once
    this.$watch(
      () => !!this.streamlitDataStore.hash,
      (hasData: boolean) => {
        if (hasData) this.$nextTick(() => this.reportViewHeight())
      },
      { immediate: true }
    )
    if (this.fullscreen) this.refit()
  },
  unmounted() {
    this.stopFit()
    this.stopRenders?.()
    if (this.resizeObserver) {
      this.resizeObserver.disconnect()
    }
  },
  // Removed: updated() hook that called this.$viewHost.setHeight()
  // This was redundant - height is now set explicitly by components
  // and via the watch on allDataForDrawing.height
  methods: {
    /** Fit the view to the window from scratch (its size or data changed). */
    refit(): void {
      this.fitTries = 0
      this.scheduleFit()
    },
    scheduleFit(): void {
      if (this.fitTimer !== undefined) return
      // Once the view has drawn at its new height (the frame after next)
      this.fitTimer = requestAnimationFrame(() => {
        this.fitTimer = requestAnimationFrame(() => {
          this.fitTimer = undefined
          this.fitToScreen()
        })
      })
    },
    stopFit(): void {
      if (this.fitTimer !== undefined) cancelAnimationFrame(this.fitTimer)
      this.fitTimer = undefined
      this.fitObserver?.disconnect()
      this.fitObserver = undefined
    },
    /**
     * Full screen: change the view's height by what it draws past the bottom of
     * the window (or short of it). The view's parts around its plot, canvas or
     * table keep their size, so this settles in one or two steps; a view that
     * draws the same whatever height it gets stops after a few.
     */
    fitToScreen(): void {
      if (!this.fullscreen) return
      const root = this.$el as HTMLElement | null
      if (!root || root.nodeType !== Node.ELEMENT_NODE) return
      this.observeFit(root)
      const content = contentHeight(root)
      if (content <= 0) return
      const overflow = content - root.clientHeight
      if (Math.abs(overflow) <= 1) {
        // Fitted: a later change of the view (a legend, a wrapped toolbar) fits again
        this.fitTries = 0
        return
      }
      if (this.fitTries >= MAX_FIT_TRIES) return
      const height = this.screenHeight - 16 + this.fitOffset
      // Already as small as a view gets: it scrolls
      if (overflow > 0 && height <= MIN_FIT_HEIGHT) return
      this.fitTries++
      this.fitOffset -= overflow
    },
    /** Fit again whenever a part of the view changes size. */
    observeFit(root: HTMLElement): void {
      if (!this.fitObserver) this.fitObserver = new ResizeObserver(() => this.scheduleFit())
      this.fitObserver.disconnect()
      for (const child of Array.from(root.children)) this.fitObserver.observe(child)
    },
    /**
     * Give the frame the view's height, once the view has drawn.
     *
     * A view's code is loaded on demand: when its data comes before its code,
     * the view takes no space yet and measures 0. Reported, that hid the frame
     * until the code arrived (on a slow connection seconds later), so every
     * plot of a page vanished and came back. The frame keeps its height then.
     */
    reportViewHeight(): void {
      const height = this.viewHeight()
      if (height <= 0) return
      reportedFrameHeight = height
      this.$viewHost.setHeight(height)
    },
    /**
     * Bottom of the view below the top of the element it is mounted on (in a
     * frame: of the document), its last element's margin included.
     */
    viewHeight(): number {
      const root = this.$el as HTMLElement
      const last = root.lastElementChild as HTMLElement | null
      const margin = last ? parseFloat(getComputedStyle(last).marginBottom) || 0 : 0
      const top = root.parentElement?.getBoundingClientRect().top ?? -window.scrollY
      return Math.ceil(root.getBoundingClientRect().bottom - top + margin)
    },
    async updateStreamlitData(detail: RenderUpdate): Promise<void> {
      // The app's fonts and primary colour, so the frame matches the page around it
      applyAppTheme(detail.theme)
      this.streamlitDataStore.updateRenderData(detail)
    },
  },
})
</script>

<style>
body {
  margin: 0;
}

.insight-root {
  position: relative;
}
/* The app's text font (set from the theme by applyThemeFonts), also for
   Vuetify's typography classes, which name Roboto */
html,
html body,
html body :is(.text-h1, .text-h2, .text-h3, .text-h4, .text-h5, .text-h6, .text-subtitle-1, .text-subtitle-2,
  .text-body-1, .text-body-2, .text-button, .text-caption, .text-overline) {
  font-family: var(--insight-font, 'Source Sans Pro', sans-serif);
}

/* The selected table row in the app's primary colour, over the row's own background */
html[data-insight-themed] .tabulator-row.tabulator-selected {
  background-color: color-mix(in srgb, var(--insight-primary) 24%, transparent);
}
html[data-insight-themed] .tabulator-row.tabulator-selected:hover {
  background-color: color-mix(in srgb, var(--insight-primary) 36%, transparent);
}

/* Numbers in tables and on axes line up, whatever numerals the font draws by default */
html {
  font-variant-numeric: lining-nums tabular-nums;
}

.tabulator-tooltip {
  background: #fff;
  color: #000;
}
</style>
