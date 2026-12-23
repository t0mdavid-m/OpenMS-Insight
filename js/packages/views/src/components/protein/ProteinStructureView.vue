<template>
  <div v-if="args.title" class="d-flex justify-center structure-title">
    <h4>{{ args.title }}</h4>
  </div>

  <v-sheet class="pa-4 rounded-lg sequence-controls structure-sheet" style="max-width: 97%" :theme="theme?.base ?? 'light'" border>
    <div class="d-flex flex-wrap align-center justify-end mb-2 structure-toolbar">
      <v-select
        v-if="sources.length > 1"
        :model-value="structure?.source_id"
        :items="sources"
        item-title="label"
        item-value="id"
        label="Structure"
        density="compact"
        variant="outlined"
        hide-details
        :disabled="uploading"
        class="structure-source mr-auto"
        @update:model-value="chooseSource"
      >
        <template #item="{ props: itemProps, item }">
          <v-list-item v-bind="itemProps" :subtitle="item.raw.subtitle"></v-list-item>
        </template>
      </v-select>
      <FullscreenButton />
      <AnnotationButton />
      <div class="d-flex align-center">
        <v-checkbox
          v-if="sites.internalCount > 0"
          v-model="showInternal"
          label="Internal fragments"
          hide-details
          density="compact"
          class="mr-2"
        ></v-checkbox>
        <v-checkbox
          v-model="showModifications"
          label="Modifications"
          hide-details
          density="compact"
          class="mr-2"
        ></v-checkbox>
        <template v-if="args.structureUploads">
          <v-btn variant="text" icon="mdi-upload" size="small" :disabled="!canUpload" :loading="uploading" @click="chooseFile">
            <v-icon>mdi-upload</v-icon>
            <v-tooltip activator="parent" location="bottom">Upload a structure (PDB or mmCIF) for this protein</v-tooltip>
          </v-btn>
          <v-btn v-if="structure?.source === 'upload'" variant="text" icon="mdi-delete-outline" size="small" @click="removeUpload">
            <v-icon>mdi-delete-outline</v-icon>
            <v-tooltip activator="parent" location="bottom">Remove the uploaded structure</v-tooltip>
          </v-btn>
          <input ref="fileInput" type="file" accept=".pdb,.ent,.cif,.mmcif" class="d-none" @change="onFileChosen" />
        </template>
        <v-btn variant="text" icon="mdi-fit-to-screen-outline" size="small" :disabled="!loaded" @click="resetView">
          <v-icon>mdi-fit-to-screen-outline</v-icon>
          <v-tooltip activator="parent" location="bottom">Reset view</v-tooltip>
        </v-btn>
        <v-menu location="bottom end">
          <template #activator="{ props: menu }">
            <v-btn v-bind="menu" variant="text" icon="mdi-script-text-outline" size="small" :disabled="!loaded">
              <v-icon>mdi-script-text-outline</v-icon>
              <v-tooltip activator="parent" location="bottom">Open this view in ChimeraX or PyMOL</v-tooltip>
            </v-btn>
          </template>
          <v-list density="compact">
            <v-list-item prepend-icon="mdi-download" title="ChimeraX script (.py)" subtitle="File > Open in ChimeraX" @click="downloadScript('chimerax')"></v-list-item>
            <v-list-item prepend-icon="mdi-download" title="PyMOL script (.pml)" subtitle="File > Run Script in PyMOL" @click="downloadScript('pymol')"></v-list-item>
          </v-list>
        </v-menu>
        <v-btn variant="text" icon="mdi-camera" size="small" :disabled="!loaded" @click="downloadImage">
          <v-icon>mdi-camera</v-icon>
          <v-tooltip activator="parent" location="bottom">{{ downloadImageTitle }}</v-tooltip>
        </v-btn>
      </div>
    </div>

    <div class="structure-container" :style="{ height: `${(args.viewerHeight ?? 480) + rowFill}px` }">
      <div ref="viewer" class="structure-viewer" :class="{ 'structure-hidden': !loaded }"></div>
      <div v-if="!loaded && isLoading" class="structure-placeholder">
        <div class="structure-loading">
          <div class="text-body-2 mb-2">{{ loadingText }}</div>
          <v-progress-linear
            :model-value="loadingPercent ?? 0"
            :indeterminate="loadingPercent === undefined"
            color="primary"
            height="6"
            rounded
          ></v-progress-linear>
          <div v-if="loadingPercent !== undefined" class="text-caption text-medium-emphasis mt-1">
            {{ Math.round(loadingPercent) }}%
          </div>
        </div>
      </div>
      <div v-else-if="!loaded" class="structure-placeholder">
        <v-alert :type="placeholderType" variant="tonal" density="comfortable" max-width="560">
          {{ placeholderText }}
          <div v-if="args.structureUploads && canUpload" class="mt-2">
            <v-btn size="small" variant="flat" prepend-icon="mdi-upload" :loading="uploading" @click="chooseFile">
              Upload PDB or mmCIF
            </v-btn>
          </div>
        </v-alert>
      </div>
      <div v-if="loaded && hoverText" class="structure-hover">{{ hoverText }}</div>
    </div>

    <v-alert v-if="uploadError" type="error" variant="tonal" density="compact" class="mt-2">{{ uploadError }}</v-alert>

    <div v-if="loaded" class="d-flex flex-wrap align-center justify-space-between mt-2 text-caption structure-legend">
      <div class="d-flex flex-wrap align-center">
        <template v-for="item in legend" :key="item.label">
          <span class="d-flex align-center mr-3">
            <span class="legend-chip" :class="item.chipClass" :style="item.color ? { background: item.color } : {}"></span>{{ item.label }}
          </span>
        </template>
      </div>
      <div class="text-medium-emphasis">
        <template v-if="structure?.url">
          <a :href="structure.url" target="_blank" rel="noopener">{{ sourceLabel }}</a>
        </template>
        <template v-else>{{ sourceLabel }}</template>
        {{ sourceLabel ? '·' : '' }} {{ mappingLabel }}{{ partnerLabel }}
      </div>
    </div>
  </v-sheet>
</template>

<script lang="ts">
import { defineComponent, markRaw, type PropType } from 'vue'
import FullscreenButton from '@/components/FullscreenButton.vue'
import AnnotationButton from '@/components/annotations/AnnotationButton.vue'
import type { Theme } from '@/host'
import { useStreamlitDataStore } from '@/stores/streamlit-data'
import { useSelectionStore } from '@/stores/selection'
import { publishRowFill, rowFillExtra, watchRow } from '@/utils/rowFill'
import type { ProteinStructureViewComponentArgs } from '@/types/component'
import { type ImageFormat, convertRaster, downloadTitle, imageFileName, imageFormatOf, saveImage } from '@/utils/imageExport'
import { type ScriptInput, chimeraxScript, objectName, pymolScript } from './structure-script'
import type { FragmentSelection, MatchedSpectrum, SequenceData } from '@/types/protein-sequence-data'
import { settingsIons, toleranceUnit } from './fragment-ions'
import {
  bestChainMapping,
  identicalCopies,
  fragmentSites,
  ionColor,
  ION_COLORS,
  quotePrimedValues,
  type FragmentSites,
  residuesByChain,
  type ChainMapping,
  type StructureData,
  type StructureSource,
} from './structure-mapping'

// Colours of the sequence view: fragment markers (ION_COLORS), internal
// fragment depth, modification marker, selected residue
const UNCOVERED = '#d9d9d9'
const UNOBSERVED = '#f0f0f0'
const OTHER_CHAIN = '#9e9e9e'
// The sequence view's modification marker: #444cf7 dots on #e5e5f7
const MODIFICATION_DOT = '#444cf7'
const MODIFICATION_BACKGROUND = '#e5e5f7'
const INTERNAL_BRACKET = '#8E44AD'
const SELECTED = '#F3A712'
const MAX_UPLOAD_BYTES = 50 * 1024 * 1024

// A hex colour mixed 70 % with white
function fade(hex: string): string {
  const n = parseInt(hex.slice(1), 16)
  const mix = (c: number) => Math.round(c + (255 - c) * 0.7)
  return `rgb(${mix((n >> 16) & 255)}, ${mix((n >> 8) & 255)}, ${mix(n & 255)})`
}

// Another entry of the data drawn on its own chains (see ProteinStructureView.set_partners)
type Partner = {
  label: string
  entry: SequenceData
  sequence: string
  sites: FragmentSites
  range: [number, number]
}
type PartnerCopy = { index: number; copy: ChainMapping }

// A partner takes a chain only where the two are clearly the same protein
const PARTNER_MIN_IDENTITY = 0.5
const PARTNER_MIN_RESIDUES = 10

function rangeOf(entry: SequenceData): [number, number] {
  const length = entry.sequence.length
  const start = entry.start_position ?? 0
  const end = entry.end_position ?? length - 1
  return [start < 0 ? 0 : start, end < 0 ? length - 1 : end]
}

// The 3Dmol viewer and model live outside Vue's reactivity
type Viewer = any
type Model = any

export default defineComponent({
  name: 'ProteinStructureView',
  components: { AnnotationButton, FullscreenButton },
  props: {
    args: {
      type: Object as PropType<ProteinStructureViewComponentArgs>,
      required: true,
    },
    index: {
      type: Number,
      required: true,
    },
  },
  setup() {
    const streamlitDataStore = useStreamlitDataStore()
    const selectionStore = useSelectionStore()
    return { streamlitDataStore, selectionStore, resizeObserver: undefined as ResizeObserver | undefined }
  },
  data() {
    return {
      showInternal: true,
      showModifications: true,
      uploading: false,
      fileError: '',
      loaded: false,
      loading: false,
      loadError: '' as string,
      hoverText: '' as string,
      mappingLabel: '' as string,
      viewer: undefined as Viewer | undefined,
      viewerPromise: undefined as Promise<Viewer> | undefined,
      model: undefined as Model | undefined,
      viewerResizeObserver: undefined as ResizeObserver | undefined,
      // Pixels the viewer grows by so the card ends with the tallest column of its row
      rowFill: 0,
      stopWatchingRow: undefined as (() => void) | undefined,
      mapping: undefined as ChainMapping | undefined,
      // Every chain that is a copy of the protein, the mapped one first
      copies: [] as ChainMapping[],
      copyByChain: new Map<string, ChainMapping>(),
      // Every chain of the loaded structure, kept to map partners that arrive later
      chainResidues: new Map() as ReturnType<typeof residuesByChain>,
      partnerCopies: [] as PartnerCopy[],
      partnerByChain: new Map<string, PartnerCopy>(),
      loadedKey: '' as string,
    }
  },
  computed: {
    /** Format of the image download: SVG is saved as PNG (see downloadImage) */
    rasterFormat(): Exclude<ImageFormat, 'svg'> {
      const format = imageFormatOf(this.args.imageFormat)
      return format === 'svg' ? 'png' : format
    },
    downloadImageTitle(): string {
      return downloadTitle(this.rasterFormat)
    },
    theme(): Theme | undefined {
      return this.streamlitDataStore.theme
    },
    entry(): SequenceData | undefined {
      return (this.streamlitDataStore.allDataForDrawing.sequenceData as SequenceData | null) ?? undefined
    },
    structure(): StructureData | undefined {
      return (this.streamlitDataStore.allDataForDrawing.structure as StructureData | null) ?? undefined
    },
    sources(): StructureSource[] {
      return this.structure?.sources ?? []
    },
    canUpload(): boolean {
      return this.entry !== undefined && !!this.structure?.accession
    },
    uploadError(): string {
      return this.fileError || (this.structure?.upload_error ?? '')
    },
    selectedAA(): number | undefined {
      const id = this.args.aaIdentifier
      if (!id) return undefined
      const value = this.selectionStore.$state[id]
      return typeof value === 'number' ? value : undefined
    },
    structureKey(): string {
      const s = this.structure
      if (s?.status !== 'ok' || !s.data) return ''
      return `${s.accession}|${s.source_id}|${s.label}|${s.url}|${s.data.length}`
    },
    dbSequence(): string {
      return (this.entry?.sequence ?? []).join('')
    },
    observedMasses(): number[] | undefined {
      const spectrum = this.streamlitDataStore.allDataForDrawing.spectrumData as MatchedSpectrum | null
      return spectrum?.masses ?? undefined
    },
    sites(): FragmentSites {
      if (this.entry === undefined) {
        return {
          nTerminal: new Set(), cTerminal: new Set(), ionTypes: new Map(),
          internalPieces: [], internalEnds: new Set(), internalCount: 0,
        }
      }
      const settings = this.args.settings
      return fragmentSites(
        this.entry,
        this.observedMasses,
        settingsIons(settings).map((series) => series.name),
        settings?.tolerance ?? 10,
        toleranceUnit(settings?.tolerance_unit)
      )
    },
    sequenceRange(): [number, number] {
      if (this.entry === undefined) return [0, -1]
      return rangeOf(this.entry)
    },
    // Other entries of the same complex, each with its own fragment evidence
    partners(): Partner[] {
      const raw = this.streamlitDataStore.allDataForDrawing.partners as
        | { label?: string; sequenceData: SequenceData | null; spectrumData: MatchedSpectrum | null }[]
        | null
        | undefined
      const settings = this.args.settings
      const ions = settingsIons(settings).map((series) => series.name)
      const out: Partner[] = []
      ;(raw ?? []).forEach((p) => {
        const entry = p.sequenceData
        if (!entry || !entry.sequence?.length) return
        out.push({
          label: p.label ?? '',
          entry,
          sequence: entry.sequence.join(''),
          sites: fragmentSites(
            entry,
            p.spectrumData?.masses ?? undefined,
            ions,
            settings?.tolerance ?? 10,
            toleranceUnit(settings?.tolerance_unit)
          ),
          range: rangeOf(entry),
        })
      })
      return out
    },
    partnerKey(): string {
      return this.partners.map((p) => `${p.label}|${p.sequence}`).join(';')
    },
    partnerLabel(): string {
      if (this.partnerCopies.length === 0) return ''
      const chains = new Map<number, string[]>()
      this.partnerCopies.forEach(({ index, copy }) => {
        if (!chains.has(index)) chains.set(index, [])
        chains.get(index)!.push(copy.chain)
      })
      const parts = [...chains.entries()].map(([index, list]) => {
        const label = this.partners[index]?.label || 'partner'
        return `${label} on chain${list.length > 1 ? 's' : ''} ${list.join(', ')}`
      })
      return `; ${parts.join('; ')} (its own matched ions)`
    },
    // The structure is being fetched (status 'loading') or, once it is here,
    // being drawn
    isLoading(): boolean {
      if (this.entry === undefined || this.loadError) return false
      return this.structure?.status === 'loading' || this.structure?.status === 'ok'
    },
    loadingPercent(): number | undefined {
      const progress = this.structure?.status === 'loading' ? this.structure.progress : undefined
      return typeof progress === 'number' ? Math.min(100, Math.max(0, progress * 100)) : undefined
    },
    loadingText(): string {
      if (this.structure?.status === 'loading') return this.structure.message ?? 'Loading structure...'
      return 'Drawing structure...'
    },
    placeholderType(): 'info' | 'warning' {
      if (this.structure?.status === 'unavailable' || this.loadError) return 'warning'
      return 'info'
    },
    placeholderText(): string {
      if (this.entry === undefined) {
        return this.args.emptyMessage ?? 'Select an entry to show its structure.'
      }
      if (this.loadError) return this.loadError
      if (this.structure === undefined) return 'Loading structure...'
      if (this.structure.status !== 'ok') {
        return this.structure.message ?? 'No structure available for this protein.'
      }
      return 'Loading structure...'
    },
    sourceLabel(): string {
      return this.structure?.label ?? ''
    },
    legend(): { label: string; color?: string; chipClass?: string }[] {
      const items: { label: string; color?: string; chipClass?: string }[] = []
      ION_COLORS.forEach((c) => {
        const all = [this.sites, ...this.partners.map((p) => p.sites)]
        if (c.types.some((t) => all.some((sites) => [...sites.ionTypes.values()].some((types) => types.has(t))))) {
          items.push({ label: c.label, color: c.color })
        }
      })
      if (this.showInternal && this.sites.internalCount > 0) {
        items.push({
          label: `Internal fragments (${this.sites.internalCount}, both cleavage sites)`,
          color: INTERNAL_BRACKET,
        })
      }
      items.push({ label: 'No fragment', color: UNCOVERED })
      if (this.showModifications && (this.entry?.modifications?.length ?? 0) > 0) {
        items.push({ label: 'Modification', chipClass: 'legend-modification' })
      }
      if (this.fragment !== undefined) {
        items.push({ label: `Selected fragment ${this.fragment.name} (residues ${this.fragment.start + 1}-${this.fragment.end + 1})`, color: this.fragmentColor })
      }
      items.push({ label: 'Selected residue', color: SELECTED })
      return items
    },
    // Fragment selected in a linked sequence view, if it lies on this sequence
    fragment(): FragmentSelection | undefined {
      const id = this.args.fragmentIdentifier
      if (!id) return undefined
      const f = this.selectionStore.$state[id] as FragmentSelection | null | undefined
      if (f === undefined || f === null) return undefined
      if (f.start < 0 || f.end >= this.dbSequence.length || f.start > f.end) return undefined
      return f
    },
    // Where the selected fragment was cleaved off: one residue for a terminal
    // ion, both ends for an internal one
    cleavageSites(): number[] {
      const f = this.fragment
      if (f === undefined) return []
      if (f.kind === 'N') return [f.end]
      if (f.kind === 'C') return [f.start]
      return f.start === f.end ? [f.start] : [f.start, f.end]
    },
    fragmentColor(): string {
      const f = this.fragment
      if (f === undefined || f.kind === 'I') return INTERNAL_BRACKET
      return ionColor(new Set([f.name.charAt(0)])) ?? INTERNAL_BRACKET
    },
  },
  watch: {
    structure() {
      // The app answered the upload or removal
      this.uploading = false
    },
    structureKey() {
      this.loadStructure()
    },
    dbSequence() {
      this.loadStructure()
    },
    showModifications() {
      this.applyStyle()
    },
    showInternal() {
      this.applyStyle()
    },
    sites() {
      this.applyStyle()
    },
    partnerKey() {
      if (!this.loaded) return
      this.mapPartners()
      this.applyStyle()
    },
    partners() {
      this.applyStyle()
    },
    selectedAA(pos: number | undefined) {
      this.applyStyle()
      this.centerOn(pos)
    },
    fragment(fragment: FragmentSelection | undefined) {
      this.applyStyle()
      const mapping = this.mapping
      if (fragment === undefined || mapping === undefined || this.viewer === undefined) return
      // Fit the view to the piece the fragment covers
      const span = this.residuesOf((pos) => pos >= fragment.start && pos <= fragment.end)
      if (span.length > 0) {
        this.viewer.zoomTo({ chain: mapping.chain, resi: span })
        this.viewer.render()
      }
    },
    theme() {
      this.applyStyle()
    },
  },
  mounted() {
    this.loadStructure()
    this.resizeObserver = new ResizeObserver(() => this.$viewHost.setHeight())
    this.resizeObserver.observe(document.body)
    if (this.args.fillRow !== false) {
      publishRowFill(0)
      this.stopWatchingRow = watchRow(() => this.updateRowFill())
    }
  },
  beforeUnmount() {
    this.stopWatchingRow?.()
    this.resizeObserver?.disconnect()
    this.viewerResizeObserver?.disconnect()
    this.viewer?.clear()
  },
  methods: {
    /** Grow the viewer so the card ends where the tallest column of its row ends. */
    updateRowFill(): void {
      publishRowFill(this.rowFill)
      const extra = rowFillExtra()
      if (Math.abs(extra - this.rowFill) < 2) return
      this.rowFill = extra
      publishRowFill(extra)
    },
    ensureViewer(): Promise<Viewer> {
      // One promise, so updates that arrive while 3Dmol loads share one viewer
      // (two viewers stack their canvases and the stale one stays visible)
      if (this.viewerPromise === undefined) {
        this.viewerPromise = (async () => {
          // Loaded on first use, so the bundle only grows for pages that show a structure
          const $3Dmol = await import('3dmol')
          // Transparent, so the card's background shows in either theme
          const viewer = $3Dmol.createViewer(this.$refs.viewer as HTMLElement, {
            backgroundColor: 'white',
            backgroundAlpha: 0,
            antialias: true,
          })
          this.viewer = markRaw(viewer)
          // 3Dmol only follows window resizes: keep its viewport in step with the
          // element when the card around it changes size (e.g. a longer legend)
          // Once a frame: a window dragged to a new size reports every step
          let pending = 0
          const observer = new ResizeObserver(() => {
            if (pending) return
            pending = requestAnimationFrame(() => {
              pending = 0
              viewer.resize()
              viewer.render()
            })
          })
          observer.observe(this.$refs.viewer as HTMLElement)
          this.viewerResizeObserver = markRaw(observer)
          return viewer
        })()
      }
      return this.viewerPromise
    },
    async loadStructure(): Promise<void> {
      const key = this.structureKey
      if (key === '' || this.dbSequence === '') {
        this.loaded = false
        this.loadedKey = ''
        this.loadError = ''
        this.viewer?.removeAllModels()
        this.viewer?.render()
        return
      }
      if (key === this.loadedKey && this.loaded) {
        this.applyStyle()
        return
      }
      const structure = this.structure!
      this.loadError = ''
      try {
        const viewer = await this.ensureViewer()
        // A newer selection arrived while 3Dmol was loading
        if (key !== this.structureKey) return
        viewer.removeAllModels()
        viewer.removeAllLabels()
        const model = viewer.addModel(
          structure.format === 'cif' ? quotePrimedValues(structure.data ?? '') : structure.data,
          structure.format === 'cif' ? 'cif' : 'pdb',
        )
        this.model = markRaw(model)
        const chains = residuesByChain(model.selectedAtoms({}))
        const mapping = bestChainMapping(this.dbSequence, chains)
        if (mapping === undefined) {
          this.loaded = false
          this.loadError = `The structure ${structure.name ?? ''} has no chain matching the sequence of ${structure.accession ?? ''}.`
          viewer.removeAllModels()
          return
        }
        this.mapping = markRaw(mapping)
        this.copies = markRaw(identicalCopies(this.dbSequence, chains, mapping))
        this.copyByChain = markRaw(new Map(this.copies.map((c) => [c.chain, c])))
        this.chainResidues = markRaw(chains)
        this.mapPartners()
        this.mappingLabel = this.describeMapping(mapping, chains.size, this.copies.length - 1)
        model.setHoverable({}, true, this.onHover, this.onUnhover)
        model.setClickable({}, true, this.onClick)
        this.loadedKey = key
        this.loaded = true
        // The container was hidden until now: let 3Dmol pick up its size
        await this.$nextTick()
        viewer.resize()
        this.applyStyle()
        this.resetView()
      } catch (error) {
        this.loaded = false
        this.loadError = `The structure could not be read: ${error}`
      }
    },
    chooseFile(): void {
      ;(this.$refs.fileInput as HTMLInputElement | undefined)?.click()
    },
    async onFileChosen(event: Event): Promise<void> {
      const input = event.target as HTMLInputElement
      const file = input.files?.[0]
      input.value = ''
      if (file === undefined) return
      this.fileError = ''
      if (file.size > MAX_UPLOAD_BYTES) {
        this.fileError = `${file.name} is larger than 50 MB.`
        return
      }
      this.sendAction({ op: 'upload', name: file.name, data: await file.text() })
    },
    chooseSource(id: string | null): void {
      if (!id || id === this.structure?.source_id) return
      this.sendAction({ op: 'source', source: id })
    },
    removeUpload(): void {
      this.sendAction({ op: 'remove' })
    },
    // The app stores the file (see ProteinStructureView.on_structure_action)
    sendAction(action: Record<string, unknown>): void {
      const accession = this.structure?.accession
      if (!accession) return
      this.uploading = true
      this.streamlitDataStore.sendEvent({ type: 'structure', ...action, accession })
    },
    describeMapping(mapping: ChainMapping, chainCount: number, copies = 0): string {
      const length = this.dbSequence.length
      const identity = mapping.mapped > 0 ? (100 * mapping.identical) / mapping.mapped : 0
      // Several copies of the protein are all coloured, so none is named
      const chain =
        copies > 0
          ? `${copies + 1} copies of the protein, `
          : chainCount > 1
            ? `chain ${mapping.chain}, `
            : ''
      return `${chain}${mapping.mapped} of ${length} residues mapped (${identity.toFixed(0)}% identical)`
    },
    // Align each partner to the chains the entry does not take; a partner
    // takes its best chain and the identical copies of it
    mapPartners(): void {
      const remaining = new Map(this.chainResidues)
      this.copies.forEach((c) => remaining.delete(c.chain))
      const found: PartnerCopy[] = []
      this.partners.forEach((partner, index) => {
        if (remaining.size === 0) return
        const best = bestChainMapping(partner.sequence, remaining)
        if (
          best === undefined ||
          best.mapped < PARTNER_MIN_RESIDUES ||
          best.identical < PARTNER_MIN_IDENTITY * best.mapped
        ) {
          return
        }
        identicalCopies(partner.sequence, remaining, best).forEach((copy) => {
          found.push({ index, copy })
          remaining.delete(copy.chain)
        })
      })
      this.partnerCopies = markRaw(found)
      this.partnerByChain = markRaw(new Map(found.map((p) => [p.copy.chain, p])))
    },
    // Partner and database position of an atom on a partner's chain
    partnerOf(atom: { chain?: string; resi?: number }): { partner: Partner; pos: number } | undefined {
      const hit = this.partnerByChain.get(atom.chain ?? '')
      if (hit === undefined) return undefined
      const partner = this.partners[hit.index]
      if (partner === undefined) return undefined
      return { partner, pos: hit.copy.dbOfResidue.get(atom.resi ?? NaN) ?? -1 }
    },
    partnerColor(partner: Partner, pos: number): string {
      if (pos < 0) return OTHER_CHAIN
      const [start, end] = partner.range
      if (pos < start || pos > end) return UNOBSERVED
      const ion = ionColor(partner.sites.ionTypes.get(pos))
      if (ion !== undefined) return ion
      if (this.showInternal && partner.sites.internalEnds.has(pos)) return INTERNAL_BRACKET
      if (this.showModifications && (partner.entry.modifications ?? []).some((m) => pos >= m.start && pos <= m.end)) {
        return MODIFICATION_BACKGROUND
      }
      return UNCOVERED
    },
    // Database position of a structure atom, -1 if it is not in the protein's
    // chain or one of its copies
    positionOf(atom: { chain?: string; resi?: number }): number {
      const mapping = this.copyByChain.get(atom.chain ?? '')
      if (mapping === undefined) return -1
      return mapping.dbOfResidue.get(atom.resi ?? NaN) ?? -1
    },
    residueColor(pos: number): string {
      // A selected fragment stands out: the residues it covers (the part of the
      // sequence the spectrum shows) in its colour, the rest faded
      const f = this.fragment
      if (f !== undefined) {
        return pos >= f.start && pos <= f.end ? this.fragmentColor : fade(this.baseColor(pos))
      }
      return this.baseColor(pos)
    },
    baseColor(pos: number): string {
      const [start, end] = this.sequenceRange
      if (pos < start || pos > end) return UNOBSERVED
      const ion = ionColor(this.sites.ionTypes.get(pos))
      if (ion !== undefined) return ion
      if (this.showInternal && this.sites.internalEnds.has(pos)) return INTERNAL_BRACKET
      if (this.showModifications && this.isModified(pos)) return MODIFICATION_BACKGROUND
      return UNCOVERED
    },
    applyStyle(): void {
      const viewer = this.viewer
      const mapping = this.mapping
      if (!this.loaded || viewer === undefined || mapping === undefined) return
      const [start, end] = this.sequenceRange
      viewer.removeAllLabels()
      viewer.setStyle({}, {
        cartoon: {
          colorfunc: (atom: { chain?: string; resi?: number }) => {
            const pos = this.positionOf(atom)
            if (pos >= 0) return this.residueColor(pos)
            const partner = this.partnerOf(atom)
            if (partner === undefined) return OTHER_CHAIN
            const color = this.partnerColor(partner.partner, partner.pos)
            // A selected fragment is the entry's: partners fade with the rest
            return this.fragment !== undefined && color !== OTHER_CHAIN ? fade(color) : color
          },
        },
      })
      // Residues outside the sequence range (e.g. cleaved-off termini) are not shown
      this.copies.forEach((copy) => {
        const hidden = this.residuesOf((pos) => pos < start || pos > end, copy)
        if (hidden.length > 0) viewer.setStyle({ chain: copy.chain, resi: hidden }, {})
      })
      this.partnerCopies.forEach(({ index, copy }) => {
        const partner = this.partners[index]
        if (partner === undefined) return
        const [pStart, pEnd] = partner.range
        const hidden = this.residuesOf((pos) => pos < pStart || pos > pEnd, copy)
        if (hidden.length > 0) viewer.setStyle({ chain: copy.chain, resi: hidden }, {})
      })
      if (this.showModifications) {
        const textColor = this.theme?.textColor ?? '#000000'
        ;(this.entry?.modifications ?? []).forEach((mod) => {
          const residues = this.residuesOf((pos) => pos >= mod.start && pos <= mod.end)
          if (residues.length === 0) return
          // The sequence view's dotted pattern: the residues' cartoon in the pattern's
          // background colour (residueColor), their atoms as its dots, on every
          // copy. An unlocalized mass shift covers its whole range, as in the
          // sequence view. The label is on the mapped chain only.
          this.copies.forEach((copy) => {
            const onCopy = this.residuesOf((pos) => pos >= mod.start && pos <= mod.end, copy)
            if (onCopy.length === 0) return
            viewer.addStyle({ chain: copy.chain, resi: onCopy }, { sphere: { color: MODIFICATION_DOT, radius: 0.3 } })
          })
          const shift = `${mod.mass_diff >= 0 ? '+' : ''}${mod.mass_diff.toFixed(2)} Da`
          // The range of an unlocalized shift is in the hover text
          viewer.addLabel(`${mod.labels ? `${this.shortLabel(mod.labels)} ` : ''}${shift}`, {
            fontSize: 11,
            fontColor: textColor,
            backgroundColor: this.theme?.backgroundColor ?? '#ffffff',
            backgroundOpacity: 0.7,
            showBackground: true,
          }, { chain: mapping.chain, resi: residues[0], atom: 'CA' })
        })
      }
      const selected = this.selectedAA
      if (selected !== undefined) {
        const r = mapping.dbToResidue[selected]
        if (r !== undefined && r >= 0) {
          const residue = mapping.residues[r]
          const selection = { chain: mapping.chain, resi: residue.resi }
          this.onCopies(selected, (sel) => viewer.addStyle(sel, { stick: { color: SELECTED, radius: 0.3 } }))
          viewer.addLabel(`${this.dbSequence[selected]}${selected + 1}`, {
            fontSize: 13,
            fontColor: '#000000',
            backgroundColor: SELECTED,
            backgroundOpacity: 0.9,
          }, { ...selection, atom: 'CA' })
        }
      }
      const f = this.fragment
      if (f !== undefined) {
        this.cleavageSites.forEach((pos) => {
          const r = mapping.dbToResidue[pos]
          if (r === undefined || r < 0) return
          const selection = { chain: mapping.chain, resi: mapping.residues[r].resi }
          this.onCopies(pos, (sel) => viewer.addStyle(sel, { stick: { color: this.fragmentColor, radius: 0.25 } }))
          const side = f.kind === 'I' ? (pos === f.start ? ' (start)' : ' (end)') : ''
          viewer.addLabel(`${f.name} · ${this.dbSequence[pos]}${pos + 1}${side}`, {
            fontSize: 12,
            fontColor: '#ffffff',
            backgroundColor: this.fragmentColor,
            backgroundOpacity: 0.9,
          }, { ...selection, atom: 'CA' })
        })
      }
      viewer.render()
    },
    isModified(pos: number): boolean {
      return (this.entry?.modifications ?? []).some((m) => pos >= m.start && pos <= m.end)
    },
    // A mass shift can list several explanations; the label shows the first
    shortLabel(labels: string): string {
      const all = labels.split(';').map((l) => l.trim()).filter((l) => l)
      if (all.length <= 1) return all[0] ?? ''
      return `${all[0]} (+${all.length - 1} more)`
    },
    // The residue at a database position on every copy of the protein
    onCopies(pos: number, apply: (selection: { chain: string; resi: number }) => void): void {
      this.copies.forEach((copy) => {
        const r = copy.dbToResidue[pos]
        if (r !== undefined && r >= 0) apply({ chain: copy.chain, resi: copy.residues[r].resi })
      })
    },
    // Structure residue numbers of a chain (the mapped one by default) whose
    // database position passes `test`
    residuesOf(test: (pos: number) => boolean, chain?: ChainMapping): number[] {
      const mapping = chain ?? this.mapping
      if (mapping === undefined) return []
      const out: number[] = []
      mapping.dbToResidue.forEach((r, pos) => {
        if (r >= 0 && test(pos)) out.push(mapping.residues[r].resi)
      })
      return out
    },
    centerOn(pos: number | undefined): void {
      const mapping = this.mapping
      if (pos === undefined || mapping === undefined || this.viewer === undefined) return
      const r = mapping.dbToResidue[pos]
      if (r === undefined || r < 0) return
      this.viewer.center({ chain: mapping.chain, resi: mapping.residues[r].resi }, 400)
    },
    describe(pos: number): string {
      if (this.entry === undefined) return ''
      return this.describeIn(pos, this.entry, this.dbSequence, this.sites, this.sequenceRange)
    },
    describeIn(pos: number, entry: SequenceData, sequence: string, sites: FragmentSites, range: [number, number]): string {
      const parts = [`${sequence[pos]}${pos + 1}`]
      const [start, end] = range
      if (pos < start || pos > end) {
        parts.push('cleaved off')
      } else {
        const ions: string[] = []
        const types = [...(sites.ionTypes.get(pos) ?? [])].sort()
        types.forEach((t) => {
          const n = ['a', 'b', 'c'].includes(t)
          ions.push(`${t}${n ? pos - start + 1 : end - pos + 1}`)
        })
        sites.internalPieces
          .filter(([first, last]) => pos === first || pos === last)
          .forEach(([first, last]) => ions.push(`internal ${sequence.slice(first, last + 1)} (${first + 1}-${last + 1})`))
        if (ions.length > 0) parts.push(ions.join(', '))
        const mods = (entry.modifications ?? []).filter((m) => pos >= m.start && pos <= m.end)
        mods.forEach((m) => {
          const shift = `${m.mass_diff >= 0 ? '+' : ''}${m.mass_diff.toFixed(2)} Da`
          const range = m.end > m.start ? ` (residues ${m.start + 1}-${m.end + 1})` : ''
          parts.push(`${m.labels ? this.shortLabel(m.labels) + ' ' : ''}${shift}${range}`)
        })
      }
      return parts.join(' · ')
    },
    onHover(atom: { chain?: string; resi?: number; resn?: string; b?: number }): void {
      const pos = this.positionOf(atom)
      if (pos < 0) {
        const hit = this.partnerOf(atom)
        if (hit !== undefined && hit.pos >= 0) {
          const p = hit.partner
          const text = this.describeIn(hit.pos, p.entry, p.sequence, p.sites, p.range)
          this.hoverText = `${p.label ? `${p.label} · ` : ''}chain ${atom.chain} · ${text}`
          return
        }
        this.hoverText = `${atom.resn ?? ''} ${atom.resi ?? ''} (chain ${atom.chain}, not in the protein sequence)`
        return
      }
      this.hoverText = this.describe(pos)
    },
    onUnhover(): void {
      this.hoverText = ''
    },
    onClick(atom: { chain?: string; resi?: number }): void {
      const pos = this.positionOf(atom)
      if (pos < 0) return
      // Same toggle as a click in the sequence view
      const id = this.args.aaIdentifier
      if (!id) return
      this.selectionStore.updateSelection(id, this.selectedAA === pos ? null : pos)
    },
    resetView(): void {
      if (this.viewer === undefined) return
      const [start, end] = this.sequenceRange
      const shown = this.residuesOf((pos) => pos >= start && pos <= end)
      if (this.copies.length > 1 || this.partnerCopies.length > 0) {
        // A complex: fit every copy of the protein and its partners
        this.viewer.zoomTo({ chain: [...this.copies, ...this.partnerCopies.map((p) => p.copy)].map((c) => c.chain) })
      } else {
        this.viewer.zoomTo(this.mapping ? { chain: this.mapping.chain, ...(shown.length > 0 ? { resi: shown } : {}) } : {})
      }
      // zoomTo fits the bounding sphere, which leaves a wide margin
      this.viewer.zoom(1.4)
      this.viewer.render()
    },
    /** The colouring as shown (without the transient selection), for a desktop viewer script. */
    scriptInput(): ScriptInput | undefined {
      const mapping = this.mapping
      const structure = this.structure
      if (mapping === undefined || structure?.data === undefined) return undefined
      const [start, end] = this.sequenceRange
      const baseColor = (pos: number) => this.baseColor(pos)
      const colorsOf = (
        chain: ChainMapping,
        colorOf: (pos: number) => string = baseColor,
        [from, to]: [number, number] = [start, end],
      ) => {
        const colors = new Map<string, number[]>()
        chain.dbToResidue.forEach((r, pos) => {
          if (r < 0 || pos < from || pos > to) return
          const color = colorOf(pos)
          if (!colors.has(color)) colors.set(color, [])
          colors.get(color)!.push(chain.residues[r].resi)
        })
        return colors
      }
      const colors = colorsOf(mapping)
      const modifications = this.showModifications
        ? (this.entry?.modifications ?? []).map((mod) => ({
            residues: this.residuesOf((pos) => pos >= mod.start && pos <= mod.end),
            label: `${mod.labels ? `${this.shortLabel(mod.labels)} ` : ''}${mod.mass_diff >= 0 ? '+' : ''}${mod.mass_diff.toFixed(2)} Da`,
          }))
        : []
      const legend = this.legend
        .filter((item) => item.color !== undefined && item.color !== SELECTED && item.color !== this.fragmentColor)
        .map((item) => ({ label: item.label, color: item.color! }))
      if (modifications.length > 0) {
        legend.push({ label: 'Modification', color: MODIFICATION_BACKGROUND })
        legend.push({ label: 'Modified residue (atoms as spheres)', color: MODIFICATION_DOT })
      }
      legend.push({ label: 'Other chains', color: OTHER_CHAIN })
      const name = structure.accession ?? structure.name ?? 'structure'
      return {
        name,
        format: structure.format === 'cif' ? 'cif' : 'pdb',
        data: structure.data,
        chain: mapping.chain,
        colors,
        hidden: this.residuesOf((pos) => pos < start || pos > end),
        copies: this.copies.slice(1).map((copy) => ({
          chain: copy.chain,
          colors: colorsOf(copy),
          hidden: this.residuesOf((pos) => pos < start || pos > end, copy),
          modifications: this.showModifications
            ? (this.entry?.modifications ?? []).map((mod) => this.residuesOf((pos) => pos >= mod.start && pos <= mod.end, copy))
            : [],
        })).concat(
          this.partnerCopies.flatMap(({ index, copy }) => {
            const partner = this.partners[index]
            if (partner === undefined) return []
            const [pStart, pEnd] = partner.range
            return [{
              chain: copy.chain,
              colors: colorsOf(copy, (pos) => this.partnerColor(partner, pos), partner.range),
              hidden: this.residuesOf((pos) => pos < pStart || pos > pEnd, copy),
              modifications: [],
            }]
          })
        ),
        otherChains: OTHER_CHAIN,
        modifications,
        modificationColor: MODIFICATION_DOT,
        legend,
        title: `${name}${this.sourceLabel ? ` (${this.sourceLabel})` : ''}: fragment evidence, ${this.mappingLabel}${this.partnerLabel}`,
      }
    },
    /** Saves a script that shows this colouring in ChimeraX or PyMOL. */
    downloadScript(viewer: 'chimerax' | 'pymol'): void {
      const input = this.scriptInput()
      if (input === undefined) return
      const text = viewer === 'chimerax' ? chimeraxScript(input) : pymolScript(input)
      const url = URL.createObjectURL(new Blob([text], { type: 'text/plain' }))
      saveImage(url, `${objectName(input.name)}_${viewer}.${viewer === 'chimerax' ? 'py' : 'pml'}`)
      window.setTimeout(() => URL.revokeObjectURL(url), 10000)
    },
    /** The 3D scene is a WebGL canvas, with no vector form: SVG is saved as PNG. */
    async downloadImage(): Promise<void> {
      if (this.viewer === undefined) return
      const name = this.args.svgFilename || this.structure?.accession || 'structure'
      const image = await convertRaster(this.viewer.pngURI(), this.rasterFormat)
      saveImage(image.url, imageFileName(name, image.format))
    },
  },
})
</script>

<style>
/* Full screen: the card takes the window's height and the viewer whatever its
   controls and legend leave, at once and at any size (no round trip through
   viewerHeight, which only sets the first guess) */
.view-fullscreen:has(> .structure-sheet) {
  display: flex;
  flex-direction: column;
}
.view-fullscreen > .structure-sheet {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.view-fullscreen > .structure-sheet > .structure-container {
  flex: 1 1 0;
  min-height: 60px;
  height: auto !important;
}
/* The full screen bar or the window's header names the view already; small
   windows keep the controls on one row and drop the legend before the structure */
.view-fullscreen > .structure-title {
  display: none !important;
}
.view-fullscreen > .structure-sheet {
  container-type: size;
  max-width: none !important;
  margin: 4px;
  padding: 8px !important;
}
.view-fullscreen > .structure-sheet > .structure-toolbar {
  flex-wrap: nowrap !important;
  overflow-x: auto;
  scrollbar-width: none;
  margin-bottom: 4px !important;
}
.view-fullscreen > .structure-sheet > .structure-toolbar > * {
  flex-shrink: 0;
}
@container (max-height: 300px) {
  .structure-legend {
    display: none !important;
  }
}
</style>

<style scoped>
.structure-source {
  min-width: 220px;
  max-width: 420px;
}
.structure-container {
  position: relative;
  width: 100%;
}

.structure-viewer {
  position: absolute;
  inset: 0;
}

.structure-hidden {
  visibility: hidden;
}

.structure-placeholder {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
}

.structure-loading {
  width: min(360px, 80%);
  text-align: center;
}

/* No extra padding around the notice text (as in Vuetify 3.3) */
.structure-placeholder :deep(.v-alert__content) {
  padding: 0;
}

.structure-hover {
  position: absolute;
  left: 8px;
  top: 8px;
  padding: 2px 8px;
  border-radius: 4px;
  font-size: 0.8rem;
  background: rgba(0, 0, 0, 0.65);
  color: #ffffff;
  pointer-events: none;
}

.legend-modification {
  background-image: radial-gradient(#676a9c 0.5px, transparent 0.5px), radial-gradient(#444cf7 0.5px, #e5e5f7 0.5px);
  background-size: 4px 4px;
  background-position: 0 0, 2px 2px;
}

.legend-chip {
  display: inline-block;
  width: 12px;
  height: 12px;
  border-radius: 2px;
  margin-right: 4px;
  border: 1px solid rgba(128, 128, 128, 0.5);
}
</style>
