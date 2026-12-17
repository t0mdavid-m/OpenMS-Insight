<template>
  <div
    ref="root"
    class="mirror-plot"
    :style="cssCustomProperties"
    :tabindex="hasInteractivity ? 0 : undefined"
    @keydown="onKeydown"
    @mousemove="keyTip = undefined"
    @mousedown.capture="focusForKeys"
  >
    <MeasureHint v-if="args.measure" :measure="measure" />
    <MeasureHint v-if="args.peakLabels" :measure="labels" />
    <PeakLabelEditor v-if="args.peakLabels" :labels="labels" :position="labelEditorPosition" />
    <PlotToolbar :plot-id="id" :tools="toolbarTools" :stepper="args.stepper" :settings="args.toolbarSettings" />
    <div :id="id" class="plot-container" :style="{ minHeight: `${plotHeight}px` }"></div>
    <PeakHoverTip
      :tip="hover.tip"
      :color="theme?.textColor || '#262730'"
      :background="theme?.backgroundColor || 'white'"
    />
  </div>
</template>

<script lang="ts">
import { defineComponent, type PropType } from 'vue'
import Plotly from '@/plotly/gl2d'
import type { Theme } from '@/host'
import { useStreamlitDataStore } from '@/stores/streamlit-data'
import { useSelectionStore } from '@/stores/selection'
import type { MirrorPlotComponentArgs } from '@/types/component'
import { MEASURE_CHARGES, pointsKey } from '@/utils/measure'
import { useMeasure, type MeasureOverlay, type MeasureSpec } from '@/composables/useMeasure'
import { usePinZoom } from '@/composables/usePinZoom'
import { useZoomState } from '@/composables/useZoomState'
import { useXNavigation } from '@/composables/useXNavigation'
import { canvasTextWidth, mirrorBelow, useTopPeakLabels } from '@/composables/useTopPeakLabels'
import MeasureHint from './MeasureHint.vue'
import { plotPointPosition, usePeakLabels } from '@/composables/usePeakLabels'
import PeakLabelEditor from './PeakLabelEditor.vue'
import PeakHoverTip from './PeakHoverTip.vue'
import { stepIndex, usePeakHover, xOrder } from '@/composables/usePeakHover'
import { imageFormatOf } from '@/utils/imageExport'
import { downloadTool } from '@/utils/plotlyDownload'
import { ICONS, TOOLBAR_HEIGHT, type PlotTool, boldTitle } from '@/utils/plotTools'
import { relativeLabel, relativeValues } from '@/utils/relativeIntensity'
import {
  currentWindow,
  windowOverlay,
  windowText,
  windowTool,
  type CurrentWindow,
  type WindowOverlay,
} from '@/utils/mzWindow'
import { copyText, fillUsi, usiTool } from '@/utils/usi'
import { markerOverlay, markerTools, matchMarkers, sortedByX, type MarkerMatch, type MarkerOverlay } from '@/utils/xMarkers'
import PlotToolbar from './PlotToolbar.vue'

// Default styling configuration (matches PlotlyLineplot for visual consistency)
const DEFAULT_STYLING = {
  highlightColor: '#E4572E',
  selectedColor: '#F3A712',
  unhighlightedColor: 'lightblue',
}

type Side = 'top' | 'bottom'

interface SideData {
  x: number[]
  y: number[] // POSITIVE values from Python; we negate for bottom in render() (Task 12)
  highlight?: boolean[]
  annotations?: string[]
  interactivityValues?: Record<string, unknown[]>
}

interface AnnotatedPeak {
  x: number
  y: number
  label: string
  index: number
}

interface AnnotationBox {
  x: number
  y: number
  width: number
  height: number
  label: string
  visible: boolean
  inVisibleRange: boolean
  index: number
  peakY: number
}

export default defineComponent({
  name: 'PlotlyMirrorPlot',
  components: { MeasureHint, PeakLabelEditor, PeakHoverTip, PlotToolbar },
  props: {
    args: {
      type: Object as PropType<MirrorPlotComponentArgs>,
      required: true,
    },
    index: {
      type: Number,
      required: true,
    },
  },
  setup(props) {
    const streamlitDataStore = useStreamlitDataStore()
    const selectionStore = useSelectionStore()
    const measure = useMeasure(() => !!props.args.measure)
    const labels = usePeakLabels(() => !!props.args.peakLabels)
    const pinZoom = usePinZoom(() => !!props.args.keepZoom)
    const zoom = useZoomState(() => props.args.zoomIdentifier)
    const navigation = useXNavigation()
    const hover = usePeakHover()
    const topPeaks = useTopPeakLabels(
      () => props.args.topPeakLabels ?? 0,
      () => !!props.args.showTopPeakLabels,
    )
    return { streamlitDataStore, selectionStore, measure, labels, pinZoom, zoom, zoomStamp: zoom.stamp, hover, navigation, topPeaks }
  },
  data() {
    return {
      isInitialized: false as boolean,
      // The Window button hides the shaded window (window_identifier) and shows it again
      windowShown: true as boolean,
      // The Markers button hides the x markers (x_markers) and shows them again
      markersShown: true as boolean,
      /** Outcome of the last USI copy, shown on its button for a moment (null: none). */
      usiCopied: null as boolean | null,
      usiTimer: 0,
      manualXRange: undefined as number[] | undefined,
      // The Relative button shows each spectrum as % of its highest peak (relative_intensity)
      relativeShown: !!this.args.relativeIntensity as boolean,
      /** rawKey when the zoom was last reset for new data. */
      shownKey: '' as string,
      textMeasureCanvas: null as HTMLCanvasElement | null,
      labelEditorPosition: null as { left: number; top: number } | null,
      /** The spectrum of the last peak picked here; the other holds the same value too. */
      selectedSide: 'top' as Side,
      /** The peak the arrow keys picked, whose read-out shows until the mouse moves. */
      keyTip: undefined as { side: Side; index: number } | undefined,
    }
  },
  computed: {
    hasInteractivity(): boolean {
      return Object.keys(this.args.interactivity ?? {}).length > 0
    },

    /** Peak indices of each spectrum in x order, for the arrow keys. */
    topOrder(): Uint32Array {
      return xOrder(this.topData?.x ?? [])
    },
    bottomOrder(): Uint32Array {
      return xOrder(this.bottomData?.x ?? [])
    },

    /** Height of the plot below its toolbar; the frame keeps args.height. */
    plotHeight(): number {
      return (this.args.height || 400) - TOOLBAR_HEIGHT
    },

    /** The window kept under window_identifier, if one is set. */
    currentWindow(): CurrentWindow | null {
      return currentWindow(this.args, this.selectionStore.$state)
    },

    /** The shown spectrum's USI, once every placeholder of `usi` has a value. */
    currentUsi(): string | null {
      return fillUsi(this.args.usi, this.selectionStore.$state)
    },

    /** The USI button, only while the USI is complete. */
    usiTools(): PlotTool[] {
      const usi = this.currentUsi
      return usi ? [usiTool(usi, this.usiCopied, () => this.copyUsi(usi))] : []
    },

    /** The Window switch, only while a window is set. */
    windowTools(): PlotTool[] {
      if (!this.currentWindow) return []
      return [windowTool(this.windowShown, () => (this.windowShown = !this.windowShown))]
    },

    /** The shaded window over both spectra (none without one, or while hidden). */
    windowLayer(): WindowOverlay {
      const window = this.currentWindow
      if (!window || !this.windowShown) return { shapes: [], annotations: [] }
      return windowOverlay(
        window.range,
        windowText(window.value, window.range, window.tolerance, window.unit),
        this.xRange,
        this.actualPlotWidth,
        this.styling.selectedColor,
      )
    },

    toolbarTools(): PlotTool[] {
      return [
        ...this.measure.tools('click two peaks of the same spectrum (Esc cancels)'),
        ...this.labels.tools(),
        ...this.topPeaks.tools(),
        ...this.pinZoom.tools(),
        ...this.relativeTools,
        ...this.windowTools,
        ...markerTools(this.args.xMarkers, this.markersShown, () => {
          this.markersShown = !this.markersShown
        }),
        ...this.usiTools,
        downloadTool({
          plotId: this.id,
          format: () => imageFormatOf(this.args.imageFormat),
          filename: () => this.args.svgFilename || this.args.title || 'mirror_plot',
          height: this.args.height || 400,
        }),
      ]
    },

    id(): string {
      return `mirror-plot-${this.index}`
    },
    theme(): Theme | undefined {
      return this.streamlitDataStore.theme
    },
    styling() {
      return { ...DEFAULT_STYLING, ...this.args.styling }
    },
    cssCustomProperties(): Record<string, string> {
      return {}
    },
    measureColor(): string {
      return this.theme?.textColor || '#262730'
    },
    /** Differences along m/z, matched to residues at 1+ and 2+. */
    measureSpec(): MeasureSpec {
      return {
        kind: 'span',
        xQuantity: 'm/z',
        charges: MEASURE_CHARGES,
        tolerance: this.args.measureTolerance,
        residues: this.args.measureResidues,
      }
    },
    /**
     * Identity of the plotted spectra, so a rerun that sends the same peaks
     * keeps the measurements.
     */
    spectrumKey(): string {
      return `${pointsKey(this.topData?.x, this.topData?.y)}|${pointsKey(this.bottomData?.x, this.bottomData?.y)}`
    },
    /**
     * Get plot config from Python (sent with data, may have dynamic column names).
     */
    plotConfig(): Record<string, unknown> | undefined {
      return this.streamlitDataStore.allDataForDrawing?._plotConfig as
        | Record<string, unknown>
        | undefined
    },
    /** The sides as sent, in absolute intensities. */
    rawTop(): SideData | undefined {
      return this.extractSide('plotDataTop', 'topHighlightColumn', 'topAnnotationColumn')
    },
    rawBottom(): SideData | undefined {
      return this.extractSide(
        'plotDataBottom',
        'bottomHighlightColumn',
        'bottomAnnotationColumn',
      )
    },
    /** The sides as drawn: with the Relative switch on, each as % of its own highest peak. */
    topData(): SideData | undefined {
      return this.shownSide(this.rawTop)
    },
    bottomData(): SideData | undefined {
      return this.shownSide(this.rawBottom)
    },
    /** Identity of the spectra sent, whichever way their intensities are shown. */
    rawKey(): string {
      return `${pointsKey(this.rawTop?.x, this.rawTop?.y)}|${pointsKey(this.rawBottom?.x, this.rawBottom?.y)}`
    },
    /** The y axis title: "Relative intensity (%)" while the Relative switch is on. */
    yAxisLabel(): string | undefined {
      return this.relativeShown ? relativeLabel(this.args.yLabel) : this.args.yLabel
    },
    /** The Relative switch: each spectrum's intensities as a percentage of its highest peak. */
    relativeTools(): PlotTool[] {
      return [
        {
          id: 'relative-intensity',
          group: 'view',
          icon: ICONS.percent,
          label: 'Relative intensity',
          short: 'Relative',
          help: this.relativeShown
            ? 'show the absolute intensities'
            : 'show each spectrum as % of its highest peak',
          active: this.relativeShown,
          run: () => {
            this.relativeShown = !this.relativeShown
          },
        },
      ]
    },
    /**
     * Maximum positive y value within the visible x range across both sides.
     * Re-evaluates on zoom so the y-axis scales to the currently shown peaks
     * (matches PlotlyLineplot's yRange behavior).
     */
    yMaxData(): number {
      const xRange = this.xRange
      const topX = this.topData?.x ?? []
      const topY = this.topData?.y ?? []
      const bottomX = this.bottomData?.x ?? []
      const bottomY = this.bottomData?.y ?? []
      let maxY = 0
      for (let i = 0; i < topX.length; i++) {
        if (topX[i] >= xRange[0] && topX[i] <= xRange[1] && topY[i] > maxY) {
          maxY = topY[i]
        }
      }
      for (let i = 0; i < bottomX.length; i++) {
        if (bottomX[i] >= xRange[0] && bottomX[i] <= xRange[1] && bottomY[i] > maxY) {
          maxY = bottomY[i]
        }
      }
      return Math.max(maxY, 1.0)
    },
    /** Half-height of the y-axis range. Matches PlotlyLineplot's 1.8× expansion. */
    yRangeMax(): number {
      return this.yMaxData * 1.8
    },
    /**
     * X range covering both sides, with 2% padding. Returns manual zoom
     * range when the user has zoomed/panned (set by onRelayout).
     */
    xRange(): number[] {
      return this.manualXRange ?? this.fullXRange ?? [0, 1]
    },
    /** Both sides at full extent, with 2% padding (the double-click view). */
    fullXRange(): [number, number] | undefined {
      const xs: number[] = []
      if (this.topData) xs.push(...this.topData.x)
      if (this.bottomData) xs.push(...this.bottomData.x)
      if (xs.length === 0) return undefined
      let minX = Infinity
      let maxX = -Infinity
      for (const x of xs) {
        if (x < minX) minX = x
        if (x > maxX) maxX = x
      }
      const padding = (maxX - minX) * 0.02
      return [minX - padding, maxX + padding]
    },
    /** Plot DOM width for pixel-to-data conversion. */
    actualPlotWidth(): number {
      const element = document.getElementById(this.id)
      if (element) {
        const rect = element.getBoundingClientRect()
        if (rect.width > 0) return rect.width
      }
      return 800
    },
    annotatedPeaksTop(): AnnotatedPeak[] {
      return this.collectAnnotatedPeaks(this.topData)
    },
    annotatedPeaksBottom(): AnnotatedPeak[] {
      return this.collectAnnotatedPeaks(this.bottomData)
    },
    annotationBoxDataTop(): AnnotationBox[] {
      return this.computeAnnotationBoxes(this.annotatedPeaksTop)
    },
    annotationBoxDataBottom(): AnnotationBox[] {
      return this.computeAnnotationBoxes(this.annotatedPeaksBottom)
    },
  },
  watch: {
    // Top peak labels switched on or off
    'topPeaks.on'() {
      this.render()
    },
    // A zoom set from Python (a saved view opened)
    zoomStamp() {
      const incoming = this.zoom.incoming()
      if (incoming === undefined) return
      this.manualXRange = incoming?.x
      this.render()
    },
    // Data changed (e.g., new spectrum selected) — reset zoom so the new
    // data is shown at full extent, unless the zoom is pinned. Matches
    // PlotlyLineplot's plotData watcher. The Relative switch keeps the zoom.
    topData: {
      handler() {
        this.dataShown()
      },
      deep: true,
    },
    bottomData: {
      handler() {
        this.dataShown()
      },
      deep: true,
    },
    // relative_intensity changed from Python
    'args.relativeIntensity'(on: boolean | undefined) {
      this.relativeShown = !!on
    },
    // Measurements added or removed
    'measure.revision'() {
      this.recolor()
    },
    // Labels added, changed or removed, or the text box opened or closed
    'labels.revision'() {
      this.recolor()
      this.placeLabelEditor()
    },
    // One click tool at a time
    'measure.mode'(on: boolean) {
      if (on) this.labels.stop()
    },
    'labels.mode'(on: boolean) {
      if (on && this.measure.mode) this.measure.toggle()
    },
    // Window button: the shaded window hidden or shown again
    windowShown() {
      this.recolor()
    },
    // Markers button: x markers hidden or shown again
    markersShown() {
      this.recolor()
    },
    'selectionStore.$state': {
      handler() {
        // Re-color only — no full redraw (Task 13)
        this.recolor()
      },
      deep: true,
    },
  },
  mounted() {
    const zoom = this.zoom.incoming()
    if (zoom) this.manualXRange = zoom.x
    this.measure.setDataKey(this.spectrumKey)
    this.labels.setDataKey(this.spectrumKey)
    this.render()
  },
  methods: {
    /** Copies the USI and shows the outcome on its button for two seconds. */
    async copyUsi(usi: string) {
      this.usiCopied = await copyText(usi)
      window.clearTimeout(this.usiTimer)
      this.usiTimer = window.setTimeout(() => (this.usiCopied = null), 2000)
    },
    extractSide(
      dataKey: 'plotDataTop' | 'plotDataBottom',
      highlightConfigKey: 'topHighlightColumn' | 'bottomHighlightColumn',
      annotationConfigKey: 'topAnnotationColumn' | 'bottomAnnotationColumn',
    ): SideData | undefined {
      const raw = this.streamlitDataStore.allDataForDrawing?.[dataKey] as
        | Record<string, unknown[]>
        | undefined
      if (!raw) return undefined

      const xCol = (this.plotConfig?.xColumn as string) || this.args.xColumn
      const yCol = (this.plotConfig?.yColumn as string) || this.args.yColumn
      const highlightCol = this.plotConfig?.[highlightConfigKey] as string | null | undefined
      const annotationCol = this.plotConfig?.[annotationConfigKey] as string | null | undefined

      const interactivityValues: Record<string, unknown[]> = {}
      if (this.args.interactivity) {
        for (const column of Object.values(this.args.interactivity)) {
          if (raw[column]) {
            interactivityValues[column] = raw[column]
          }
        }
      }

      return {
        x: (raw[xCol] as number[]) || [],
        y: (raw[yCol] as number[]) || [],
        highlight: highlightCol ? (raw[highlightCol] as boolean[]) : undefined,
        annotations: annotationCol ? (raw[annotationCol] as string[]) : undefined,
        interactivityValues,
      }
    },

    collectAnnotatedPeaks(side: SideData | undefined): AnnotatedPeak[] {
      if (!side || !side.annotations) return []
      const { x, y, annotations, highlight } = side
      const peaks: AnnotatedPeak[] = []
      for (let i = 0; i < annotations.length; i++) {
        const label = annotations[i]
        if (!label || label.length === 0) continue
        if (highlight && !highlight[i]) continue
        peaks.push({ x: x[i], y: y[i], label, index: i })
      }
      return peaks
    },

    /**
     * Greedy intensity-based overlap resolution: sort by peak intensity
     * (highest first), commit boxes that don't collide with already-committed
     * neighbors. Mirrors PlotlyLineplot's algorithm.
     */
    computeAnnotationBoxes(peaks: AnnotatedPeak[]): AnnotationBox[] {
      if (peaks.length === 0) return []
      const xRange = this.xRange
      if (xRange[1] <= xRange[0]) return []

      const yMax = this.yMaxData
      const ypos_low = yMax * 1.18
      const ypos_high = yMax * 1.32
      const boxHeight = ypos_high - ypos_low
      const textPaddingPx = 16

      const boxes: AnnotationBox[] = peaks.map((peak) => {
        const inVisibleRange = peak.x >= xRange[0] && peak.x <= xRange[1]
        const textWidthPx = this.measureTextWidth(peak.label)
        const widthDataUnits = this.pixelWidthToDataUnits(textWidthPx + textPaddingPx)
        return {
          x: peak.x,
          y: (ypos_low + ypos_high) / 2,
          width: widthDataUnits,
          height: boxHeight,
          label: peak.label,
          visible: false,
          inVisibleRange,
          index: peak.index,
          peakY: peak.y,
        }
      })

      const candidates = boxes
        .filter((b) => b.inVisibleRange)
        .sort((a, b) => {
          if (b.peakY !== a.peakY) return b.peakY - a.peakY
          return a.x - b.x
        })

      const gapDataUnits = this.pixelWidthToDataUnits(4)
      const committed: AnnotationBox[] = []
      for (const box of candidates) {
        const left = box.x - box.width / 2 - gapDataUnits
        const right = box.x + box.width / 2 + gapDataUnits
        let collides = false
        for (const c of committed) {
          const cLeft = c.x - c.width / 2
          const cRight = c.x + c.width / 2
          if (!(right < cLeft || left > cRight)) {
            collides = true
            break
          }
        }
        if (!collides) {
          box.visible = true
          committed.push(box)
        }
      }
      return boxes
    },

    /**
     * Build label background rectangles for one side. Bottom side gets y-flipped
     * (negated) since the plot mirrors data below the x axis.
     */
    buildAnnotationShapes(
      boxes: AnnotationBox[],
      side: 'top' | 'bottom',
    ): Partial<Plotly.Shape>[] {
      const yMax = this.yMaxData
      const ypos_low = yMax * 1.18
      const ypos_high = yMax * 1.32
      const interactivityCol = this.firstInteractivityColumn()
      const selectionValue = interactivityCol ? this.currentSelectionValue() : undefined
      const sourceData = side === 'top' ? this.topData : this.bottomData

      const shapes: Partial<Plotly.Shape>[] = []
      for (const box of boxes) {
        if (!box.visible) continue
        let isSelected = false
        if (interactivityCol && sourceData?.interactivityValues?.[interactivityCol]) {
          const peakValue = sourceData.interactivityValues[interactivityCol][box.index]
          isSelected = peakValue === selectionValue && selectionValue !== undefined
        }
        const color = isSelected ? this.styling.selectedColor : this.styling.highlightColor
        const y0 = side === 'top' ? ypos_low : -ypos_high
        const y1 = side === 'top' ? ypos_high : -ypos_low
        shapes.push({
          type: 'rect',
          x0: box.x - box.width / 2,
          y0,
          x1: box.x + box.width / 2,
          y1,
          fillcolor: color,
          line: { width: 0 },
        })
      }
      return shapes
    },

    /**
     * Build Plotly text annotations for one side. Bottom side y is negated.
     */
    buildPeakAnnotations(
      boxes: AnnotationBox[],
      side: 'top' | 'bottom',
    ): Partial<Plotly.Annotations>[] {
      const yMax = this.yMaxData
      const ypos = yMax * 1.25
      const annotations: Partial<Plotly.Annotations>[] = []
      for (const box of boxes) {
        if (!box.visible) continue
        annotations.push({
          x: box.x,
          y: side === 'top' ? ypos : -ypos,
          xref: 'x',
          yref: 'y',
          text: box.label,
          showarrow: false,
          font: { size: 14, color: 'white' },
        })
      }
      return annotations
    },

    /**
     * x values of the most intense peaks in view on each side (toolbar
     * button), the lower side's below its sticks. Peaks with an annotation or
     * one of your labels keep only that.
     */
    /**
     * Guides and labels of the x markers in view, across both spectra. With
     * x_marker_tolerance a marker takes the tallest peak of the top spectrum
     * within it, and its label sits above that peak.
     */
    /** The x markers with their colour and matched peak of the top spectrum. */
    markerMatches(): MarkerMatch[] {
      const markers = this.args.xMarkers
      if (!this.markersShown || !markers || markers.length === 0) return []
      const x = this.topData?.x ?? []
      const tolerance = this.args.xMarkerTolerance
      return matchMarkers(markers, x, this.topData?.y ?? [], tolerance ? sortedByX(x) : [], tolerance)
    },
    markerLayer(): MarkerOverlay {
      const matches = this.markerMatches()
      if (matches.length === 0) return { shapes: [], annotations: [] }
      const x = this.topData?.x ?? []
      const y = this.topData?.y ?? []
      const tolerance = this.args.xMarkerTolerance
      const element = document.getElementById(this.id) as unknown as { _fullLayout?: { _size?: { w: number; h: number } } } | null
      const size = element?._fullLayout?._size
      return markerOverlay({
        matches,
        matching: !!tolerance,
        x,
        y,
        xRange: this.xRange,
        yRange: [-this.yRangeMax, this.yRangeMax],
        widthPx: size?.w ?? this.actualPlotWidth - 80,
        heightPx: size?.h ?? this.plotHeight - (this.args.title ? 50 : 20) - 50,
        textWidth: (text, fontSize) => canvasTextWidth(text, fontSize),
      })
    },
    topPeakAnnotations(): Partial<Plotly.Annotations>[] {
      if (!this.topPeaks.on) return []
      const element = document.getElementById(this.id) as unknown as { _fullLayout?: { _size?: { w: number; h: number } } } | null
      const size = element?._fullLayout?._size
      const widthPx = size?.w ?? this.actualPlotWidth - 80
      const heightPx = (size?.h ?? this.plotHeight - (this.args.title ? 50 : 20) - 50) / 2
      const own = new Set(this.args.peakLabels ? this.labels.labels.map((label) => label.x) : [])
      const color = this.theme?.textColor || '#262730'
      // Top-spectrum peaks of an x marker keep the marker's label
      const markerPeaks = new Set(this.markerMatches().map((m) => m.index))
      const side = (data: SideData | undefined, below: boolean): Partial<Plotly.Annotations>[] => {
        if (!data) return []
        const placed = this.topPeaks.annotations({
          x: data.x,
          y: data.y,
          xRange: this.xRange,
          yRange: [0, this.yRangeMax],
          widthPx,
          heightPx,
          textWidth: (text, fontSize) => canvasTextWidth(text, fontSize),
          skip: (i) => !!data.annotations?.[i] || own.has(data.x[i]) || (!below && markerPeaks.has(i)),
          color,
        })
        return below ? mirrorBelow(placed) : placed
      }
      return [...side(this.topData, false), ...side(this.bottomData, true)]
    },

    measureTextWidth(text: string): number {
      if (!this.textMeasureCanvas) {
        this.textMeasureCanvas = document.createElement('canvas')
      }
      const ctx = this.textMeasureCanvas.getContext('2d')
      if (!ctx) return text.length * 8
      ctx.font = '14px Arial'
      return ctx.measureText(text).width
    },

    pixelWidthToDataUnits(pixelWidth: number): number {
      const xRange = this.xRange
      const rangeWidth = xRange[1] - xRange[0]
      const plotWidth = this.actualPlotWidth
      if (plotWidth <= 0 || rangeWidth <= 0) return 0
      return pixelWidth / (plotWidth / rangeWidth)
    },
    async render() {
      const top = this.topData
      const bottom = this.bottomData
      if (!top && !bottom) return

      const yMax = this.yMaxData
      const yRangeMax = this.yRangeMax

      const topColors = this.colorsForSide(top)
      const bottomColors = this.colorsForSide(bottom)

      const stickShapes: Partial<Plotly.Shape>[] = [
        ...this.buildStickShapes(top, topColors, 'top'),
        ...this.buildStickShapes(bottom, bottomColors, 'bottom'),
      ]

      const labelShapes = [
        ...this.buildAnnotationShapes(this.annotationBoxDataTop, 'top'),
        ...this.buildAnnotationShapes(this.annotationBoxDataBottom, 'bottom'),
      ]
      const measureOverlay = this.buildMeasureOverlay()
      const markers = this.markerLayer()
      const shapes = [
        ...this.windowLayer.shapes,
        ...markers.shapes,
        ...stickShapes,
        ...labelShapes,
        ...measureOverlay.shapes,
      ]

      // Marker traces give us click events (the shapes alone don't)
      const traces: Partial<Plotly.PlotData>[] = [
        {
          x: top?.x ?? [],
          y: top?.y ?? [],
          mode: 'markers',
          type: 'scattergl',
          marker: { color: topColors, size: 4 },
          // The read-out comes from usePeakHover (nearest peak along x)
          hoverinfo: 'none',
          name: this.args.titleTop || 'Top',
          customdata: (top?.x.map((_, i) => ({ side: 'top', index: i })) ?? []) as any[],
        },
        {
          x: bottom?.x ?? [],
          y: (bottom?.y ?? []).map((v) => -v),
          mode: 'markers',
          type: 'scattergl',
          marker: { color: bottomColors, size: 4 },
          hoverinfo: 'none',
          name: this.args.titleBottom || 'Bottom',
          customdata: (bottom?.x.map((_, i) => ({ side: 'bottom', index: i })) ?? []) as any[],
        },
      ]

      const tickValues = [-yMax, -yMax / 2, 0, yMax / 2, yMax]
      // Whole numbers for intensities; relative abundances (below 100) keep
      // up to three significant digits instead of rounding 0.5 to "1"
      const tickText = tickValues.map((v) => {
        const value = Math.abs(v)
        return value >= 100 ? value.toFixed(0) : String(Number(value.toPrecision(3)))
      })

      const titleAnnotations: Partial<Plotly.Annotations>[] = [
        ...(this.args.titleTop
          ? [
              {
                text: this.args.titleTop,
                xref: 'paper' as const,
                yref: 'paper' as const,
                x: 0.02,
                y: 0.98,
                showarrow: false,
                xanchor: 'left' as const,
                yanchor: 'top' as const,
              },
            ]
          : []),
        ...(this.args.titleBottom
          ? [
              {
                text: this.args.titleBottom,
                xref: 'paper' as const,
                yref: 'paper' as const,
                x: 0.02,
                y: 0.02,
                showarrow: false,
                xanchor: 'left' as const,
                yanchor: 'bottom' as const,
              },
            ]
          : []),
      ]

      const annotations: Partial<Plotly.Annotations>[] = [
        ...titleAnnotations,
        ...this.buildPeakAnnotations(this.annotationBoxDataTop, 'top'),
        ...this.buildPeakAnnotations(this.annotationBoxDataBottom, 'bottom'),
        ...measureOverlay.annotations,
        ...this.buildLabelOverlay(),
        ...this.topPeakAnnotations(),
        ...this.windowLayer.annotations,
        ...markers.annotations,
      ]

      const layout: Partial<Plotly.Layout> = {
        title: this.args.title ? { text: boldTitle(this.args.title, this.id).text } : undefined,
        showlegend: false,
        height: this.plotHeight,
        xaxis: {
          title: this.args.xLabel ? { text: this.args.xLabel } : undefined,
          showgrid: false,
          showline: true,
          linecolor: 'grey',
          linewidth: 1,
          range: this.xRange,
        },
        yaxis: {
          title: this.yAxisLabel ? { text: this.yAxisLabel } : undefined,
          showgrid: true,
          gridcolor: this.theme?.secondaryBackgroundColor || '#f0f0f0',
          showline: true,
          linecolor: 'grey',
          linewidth: 1,
          range: [-yRangeMax, yRangeMax],
          tickvals: tickValues,
          ticktext: tickText,
          zeroline: true,
          zerolinecolor: 'grey',
          zerolinewidth: 1,
        },
        paper_bgcolor: this.theme?.backgroundColor || 'white',
        plot_bgcolor: this.theme?.backgroundColor || 'white',
        font: {
          color: this.theme?.textColor || 'black',
          family: this.theme?.font || 'Arial',
        },
        margin: {
          l: 60,
          r: 20,
          t: this.args.title ? 50 : 20,
          b: 50,
        },
        shapes,
        annotations,
      }

      const element = document.getElementById(this.id)
      if (!element) return

      await Plotly.newPlot(element, traces, layout, {
        responsive: true,
        modeBarButtonsToRemove: ['toImage', 'sendDataToCloud'],
        displaylogo: false,
      })
      this.pinZoom.bind(element)
      // The upper spectrum while the mouse is above the axis, the lower below it
      this.hover.bind(element, this.$refs.root as HTMLElement | null, (at) => {
        const lower = at.y !== undefined && at.y < 0
        const data = lower ? this.bottomData : this.topData
        return {
          x: data?.x,
          y: data?.y,
          extra: (i) => data?.annotations?.[i] || undefined,
          xName: this.args.xLabel || 'x',
          yName: this.yAxisLabel || 'y',
          sign: lower ? -1 : 1,
          group: lower ? 'bottom' : 'top',
        }
      })
      this.isInitialized = true
      this.showKeyTip()
      // The frame follows the plot's height. Without this a mirror plot first
      // drawn in a zero-height frame (e.g. below the fold) stayed invisible.
      this.$nextTick(() => this.$viewHost.setHeight())

      // Wire click handler for interactivity
      const plotEl = element as Plotly.PlotlyHTMLElement
      plotEl.removeAllListeners?.('plotly_click')
      plotEl.on('plotly_click', (event: Plotly.PlotMouseEvent) => {
        ;(plotEl as unknown as { _plotlyClickAt?: number })._plotlyClickAt = performance.now()
        let pt = event.points?.[0] as { curveNumber: number; pointIndex?: number; pointNumber?: number } | undefined
        // The peak the hover read-out shows, so a click selects what is shown
        const hit = event.event ? this.hover.hitAt(event.event as MouseEvent) : undefined
        if (hit) pt = { curveNumber: hit.group === 'bottom' ? 1 : 0, pointIndex: hit.index, pointNumber: hit.index }
        if (!pt) return
        const traceIdx = pt.curveNumber
        const sourceData = traceIdx === 0 ? this.topData : this.bottomData
        if (!sourceData) return

        // In label mode a click opens the text box for the peak's label
        if (this.labels.active) {
          const pointIndex = pt.pointIndex ?? pt.pointNumber
          if (typeof pointIndex === 'number' && pointIndex >= 0 && pointIndex < sourceData.x.length) {
            const side = traceIdx === 0 ? 'top' : 'bottom'
            const y = sourceData.y[pointIndex]
            this.labels.pick({ x: sourceData.x[pointIndex], y: side === 'top' ? y : -y, group: side })
          }
          return
        }

        // In measure mode a click picks a peak to measure, not a selection
        if (this.measure.active) {
          const pointIndex = pt.pointIndex ?? pt.pointNumber
          if (typeof pointIndex === 'number' && pointIndex >= 0 && pointIndex < sourceData.x.length) {
            // A measurement stays in one half; the lower half is drawn negated
            const side = traceIdx === 0 ? 'top' : 'bottom'
            const y = sourceData.y[pointIndex]
            this.measure.pick(
              { x: sourceData.x[pointIndex], y: side === 'top' ? y : -y, group: side },
              this.measureSpec,
            )
          }
          return
        }

        const pointIndex = pt.pointIndex ?? pt.pointNumber
        if (pointIndex !== undefined) this.selectPeak(sourceData, pointIndex)
      })

      // Plotly reports a click only near a marker at a peak top, so a click
      // half-way up a tall peak was lost. A click on a peak the hover shows
      // that Plotly did not report is handled here.
      const element_ = element as HTMLElement & { _insightClicks?: boolean; _plotlyClickAt?: number }
      if (!element_._insightClicks) {
        element_._insightClicks = true
        let downAt: { x: number; y: number } | null = null
        element_.addEventListener('mousedown', (event: MouseEvent) => {
          downAt = { x: event.clientX, y: event.clientY }
        })
        element_.addEventListener('click', (event: MouseEvent) => {
          const start = downAt
          downAt = null
          // A zoom box or pan ends with a click too
          if (!start || Math.hypot(event.clientX - start.x, event.clientY - start.y) > 4) return
          if (this.labels.active || this.measure.active) return
          const hit = this.hover.hitAt(event)
          if (!hit) return
          const data = hit.group === 'bottom' ? this.bottomData : this.topData
          setTimeout(() => {
            if (performance.now() - (element_._plotlyClickAt ?? -Infinity) < 300 || !data) return
            this.selectPeak(data, hit.index)
          })
        })
      }

      // A click on a measurement's label removes that measurement
      this.measure.bindLabelClicks(plotEl)
      // In label mode a click on one of your labels opens it for changing
      this.labels.bindLabelClicks(plotEl)
      this.placeLabelEditor()

      // Wire relayout handler so x-zoom/pan triggers a re-render with
      // recomputed y-axis range and re-evaluated label visibility.
      plotEl.removeAllListeners?.('plotly_relayout')
      plotEl.on('plotly_relayout', (eventData: Plotly.PlotRelayoutEvent) => {
        this.onRelayout(eventData as unknown as Record<string, unknown>)
      })
      // The wheel zooms x only, Shift + wheel and the middle button pan x
      this.navigation.bind(element, {
        current: () => {
          const range = (element as unknown as { _fullLayout?: { xaxis?: { range?: unknown[] } } })._fullLayout?.xaxis?.range
          return range ? [Number(range[0]), Number(range[1])] : undefined
        },
        full: () => this.fullXRange,
        apply: (range) => {
          this.onRelayout(
            range ? { 'xaxis.range[0]': range[0], 'xaxis.range[1]': range[1] } : { 'xaxis.autorange': true },
          )
        },
      })
    },

    /**
     * Capture x-axis zoom/pan from Plotly. Stores the new range in
     * `manualXRange` so the next render() recomputes yMaxData (visible-only)
     * and re-runs annotation overlap detection at the new pixel/data ratio
     * — matches PlotlyLineplot's behavior.
     */
    /** Set the identifiers of `interactivity` to a peak of one spectrum. */
    selectPeak(data: SideData, index: number): void {
      const interactivity = this.args.interactivity
      if (!interactivity) return
      this.selectedSide = data === this.bottomData ? 'bottom' : 'top'

      for (const [identifier, column] of Object.entries(interactivity)) {
        const values = data.interactivityValues?.[column]
        if (values && index < values.length) {
          this.selectionStore.updateSelection(identifier, values[index])
        }
      }
    },

    onRelayout(eventData: Record<string, unknown>): void {
      this.hover.hide()
      if (
        eventData['xaxis.range[0]'] !== undefined &&
        eventData['xaxis.range[1]'] !== undefined
      ) {
        const newXRange = [
          eventData['xaxis.range[0]'] as number,
          eventData['xaxis.range[1]'] as number,
        ]
        if (newXRange[0] < 0) {
          newXRange[0] = 0
        }
        this.manualXRange = newXRange
        this.zoom.report({ x: newXRange as [number, number] })
        this.render()
      } else if (eventData['xaxis.autorange'] === true) {
        this.manualXRange = undefined
        this.zoom.report(null)
        this.render()
      }
    },

    /**
     * New data is shown at full extent, unless the zoom is pinned or a zoom
     * came with it (a saved view opened).
     */
    /** Each value as % of the side's highest peak while the Relative switch is on. */
    shownSide(side: SideData | undefined): SideData | undefined {
      if (!side || !this.relativeShown) return side
      return { ...side, y: relativeValues(side.y) }
    },

    /** The drawn data changed: new spectra, or the same ones shown relative or absolute. */
    dataShown(): void {
      // Measurements and labels hold the y they were taken at, so a switch drops them too
      this.measure.setDataKey(this.spectrumKey)
      this.labels.setDataKey(this.spectrumKey)
      if (this.rawKey !== this.shownKey) {
        this.shownKey = this.rawKey
        this.resetZoomForData()
      }
      this.render()
    },

    resetZoomForData(): void {
      const incoming = this.zoom.incoming()
      if (incoming !== undefined) {
        this.manualXRange = incoming?.x
      } else if (!this.pinZoom.pinned) {
        if (this.manualXRange) this.zoom.report(null)
        this.manualXRange = undefined
      }
    },

    colorsForSide(side: SideData | undefined): string[] {
      if (!side) return []
      const colors: string[] = []
      const interactivityCol = this.firstInteractivityColumn()
      const selectionValue = interactivityCol ? this.currentSelectionValue() : undefined

      for (let i = 0; i < side.x.length; i++) {
        let color = this.styling.unhighlightedColor
        if (side.highlight?.[i]) {
          color = this.styling.highlightColor
        }
        if (
          interactivityCol &&
          side.interactivityValues?.[interactivityCol]?.[i] === selectionValue &&
          selectionValue !== undefined
        ) {
          color = this.styling.selectedColor
        }
        colors.push(color)
      }
      return colors
    },

    /**
     * Build stick line shapes for one side. Bottom side y is negated to mirror.
     * Selected peaks get width 3 (matches PlotlyLineplot); others use Plotly default.
     */
    buildStickShapes(
      side: SideData | undefined,
      colors: string[],
      sideKey: 'top' | 'bottom',
    ): Partial<Plotly.Shape>[] {
      if (!side) return []
      const sign = sideKey === 'top' ? 1 : -1
      const shapes: Partial<Plotly.Shape>[] = []
      for (let i = 0; i < side.x.length; i++) {
        const isSelected = colors[i] === this.styling.selectedColor
        shapes.push({
          type: 'line',
          x0: side.x[i],
          x1: side.x[i],
          y0: 0,
          y1: sign * side.y[i],
          line: { color: colors[i], width: isSelected ? 3 : 1.5 },
        })
      }
      return shapes
    },

    firstInteractivityColumn(): string | undefined {
      const map = this.args.interactivity
      if (!map) return undefined
      const keys = Object.keys(map)
      return keys.length ? map[keys[0]] : undefined
    },

    currentSelectionValue(): unknown {
      const map = this.args.interactivity
      if (!map) return undefined
      const firstIdentifier = Object.keys(map)[0]
      if (!firstIdentifier) return undefined
      return this.selectionStore.$state[firstIdentifier]
    },

    recolor() {
      if (!this.isInitialized) return
      const top = this.topData
      const bottom = this.bottomData

      const topColors = this.colorsForSide(top)
      const bottomColors = this.colorsForSide(bottom)

      // Update marker colors on existing traces
      void Plotly.restyle(this.id, { 'marker.color': [topColors] }, [0])
      void Plotly.restyle(this.id, { 'marker.color': [bottomColors] }, [1])

      const stickShapes: Partial<Plotly.Shape>[] = [
        ...this.buildStickShapes(top, topColors, 'top'),
        ...this.buildStickShapes(bottom, bottomColors, 'bottom'),
      ]

      // Rebuild label backgrounds + text — selection state may have changed
      // which annotation rect should be shown in selectedColor.
      const labelShapes = [
        ...this.buildAnnotationShapes(this.annotationBoxDataTop, 'top'),
        ...this.buildAnnotationShapes(this.annotationBoxDataBottom, 'bottom'),
      ]
      const measureOverlay = this.buildMeasureOverlay()
      const markers = this.markerLayer()
      const shapes = [
        ...this.windowLayer.shapes,
        ...markers.shapes,
        ...stickShapes,
        ...labelShapes,
        ...measureOverlay.shapes,
      ]

      const titleAnnotations: Partial<Plotly.Annotations>[] = [
        ...(this.args.titleTop
          ? [
              {
                text: this.args.titleTop,
                xref: 'paper' as const,
                yref: 'paper' as const,
                x: 0.02,
                y: 0.98,
                showarrow: false,
                xanchor: 'left' as const,
                yanchor: 'top' as const,
              },
            ]
          : []),
        ...(this.args.titleBottom
          ? [
              {
                text: this.args.titleBottom,
                xref: 'paper' as const,
                yref: 'paper' as const,
                x: 0.02,
                y: 0.02,
                showarrow: false,
                xanchor: 'left' as const,
                yanchor: 'bottom' as const,
              },
            ]
          : []),
      ]
      const annotations: Partial<Plotly.Annotations>[] = [
        ...titleAnnotations,
        ...this.buildPeakAnnotations(this.annotationBoxDataTop, 'top'),
        ...this.buildPeakAnnotations(this.annotationBoxDataBottom, 'bottom'),
        ...measureOverlay.annotations,
        ...this.buildLabelOverlay(),
        ...this.topPeakAnnotations(),
        ...this.windowLayer.annotations,
        ...markers.annotations,
      ]

      void Plotly.relayout(this.id, { shapes, annotations }).then(() => this.showKeyTip())
    },

    /** The selected peak: side and index, looked up on the side picked last first. */
    selectedPeak(): { side: Side; index: number } | undefined {
      const column = this.firstInteractivityColumn()
      const value = column ? this.currentSelectionValue() : undefined
      if (!column || value === undefined || value === null) return undefined
      const sides: Side[] = this.selectedSide === 'bottom' ? ['bottom', 'top'] : ['top', 'bottom']
      for (const side of sides) {
        const values = (side === 'top' ? this.topData : this.bottomData)?.interactivityValues?.[column]
        const index = values ? values.indexOf(value) : -1
        if (index >= 0) return { side, index }
      }
      return undefined
    },

    /**
     * Arrow keys step the selected peak to the next peak of its spectrum
     * along x; with Shift, to the next labelled peak (an annotation or one
     * of your labels). The x range pans to keep the peak in view, and the
     * peak's read-out is shown until the mouse moves.
     */
    onKeydown(event: KeyboardEvent): void {
      if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
      if (event.ctrlKey || event.metaKey || event.altKey) return
      if (!this.hasInteractivity || this.labels.draft) return
      const current = this.selectedPeak()
      if (!current) return
      const data = current.side === 'top' ? this.topData : this.bottomData
      if (!data) return
      event.preventDefault()
      const own = new Set(this.labels.labels.filter((l) => l.group === current.side).map((l) => l.x))
      const labelled = (i: number) => Boolean(data.annotations?.[i]) || own.has(data.x[i])
      const order = current.side === 'top' ? this.topOrder : this.bottomOrder
      const step = event.key === 'ArrowRight' ? 1 : -1
      const next = stepIndex(data.x, order, current.index, step, event.shiftKey ? labelled : undefined)
      if (next === undefined) return
      this.keyTip = { side: current.side, index: next }
      this.panToPeak(data.x[next])
      this.selectPeak(data, next)
    },

    /** The read-out of the peak the arrow keys picked, while it is still the selected one. */
    showKeyTip(): void {
      const tip = this.keyTip
      if (!tip) return
      const current = this.selectedPeak()
      if (current?.side !== tip.side || current.index !== tip.index) return
      this.hover.showIndex(tip.index, { y: tip.side === 'bottom' ? -1 : 1 })
    },

    /** Plotly cancels the mousedown, so the plot takes the focus itself. */
    focusForKeys(): void {
      if (!this.hasInteractivity) return
      ;(this.$refs.root as HTMLElement | undefined)?.focus({ preventScroll: true })
    },

    /** Move the x range, keeping its width, so that `peakX` is inside it. */
    panToPeak(peakX: number): void {
      const element = document.getElementById(this.id) as { _fullLayout?: { xaxis?: { range?: unknown[] } } } | null
      const range = element?._fullLayout?.xaxis?.range
      if (!range) return
      const lo = Math.min(Number(range[0]), Number(range[1]))
      const hi = Math.max(Number(range[0]), Number(range[1]))
      const margin = (hi - lo) * 0.05
      if (peakX >= lo + margin && peakX <= hi - margin) return
      const half = (hi - lo) / 2
      this.onRelayout({ 'xaxis.range[0]': peakX - half, 'xaxis.range[1]': peakX + half })
    },

    /** Your peak labels, as annotations (see usePeakLabels). */
    buildLabelOverlay(): Partial<Plotly.Annotations>[] {
      return this.labels.overlay({
        color: this.measureColor,
        background: this.theme?.backgroundColor || 'white',
        ySign: (group) => (group === 'bottom' ? -1 : 1),
      })
    },

    /** Put the label text box over the peak being labelled. */
    placeLabelEditor(): void {
      const draft = this.labels.draft
      this.labelEditorPosition = draft
        ? plotPointPosition(
            document.getElementById(this.id),
            this.$refs.root as HTMLElement | null,
            draft.x,
            draft.y,
          )
        : null
    },

    /** Brackets of the measurements, as shapes and annotations (see useMeasure). */
    buildMeasureOverlay(): MeasureOverlay {
      return this.measure.overlay({
        color: this.measureColor,
        background: this.theme?.backgroundColor || 'white',
        yScale: this.yMaxData,
        ySign: (group) => (group === 'bottom' ? -1 : 1),
      })
    },
  },
})
</script>

<style scoped>
.mirror-plot {
  position: relative;
}

.mirror-plot:focus {
  outline: none;
}
.mirror-plot:focus-visible {
  outline: 2px solid var(--highlight-color, #e4572e);
  outline-offset: 2px;
}

.plot-container {
  width: 100%;
}

/* Middle-button pan (useXNavigation) */
.plot-container :deep(.x-panning .nsewdrag) {
  cursor: grabbing !important;
}
</style>
