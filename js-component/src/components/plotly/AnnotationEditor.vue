<template>
  <div class="annotation-editor" :class="{ active }" @keydown="active && state.onKey($event)">
    <div v-if="active" class="versions-bar">
      <span class="bar-label">Annotation</span>
      <select
        class="version-picker"
        :value="state.activeName.value || ''"
        title="The named annotations of this spectrum"
        @change="state.select(($event.target as HTMLSelectElement).value)"
      >
        <option v-if="!state.activeName.value" value="">Default annotation</option>
        <option v-for="name in state.versionNames.value" :key="name" :value="name">{{ name }}</option>
      </select>
      <template v-if="mode === 'rename' || mode === 'new'">
        <input
          ref="nameInput"
          v-model="nameDraft"
          class="name-input"
          maxlength="80"
          :placeholder="mode === 'new' ? 'Name of the new annotation' : 'New name'"
          @keydown.enter="confirmName"
          @keydown.esc="mode = ''"
        />
        <button class="bar-button primary" :disabled="!nameDraft.trim()" @click="confirmName">
          {{ mode === 'new' ? 'Add' : 'Rename' }}
        </button>
        <button class="bar-button" @click="mode = ''">Cancel</button>
      </template>
      <template v-else-if="mode === 'delete'">
        <span class="confirm">Delete “{{ state.activeName.value }}”?</span>
        <button class="bar-button danger" @click="confirmDelete">Delete</button>
        <button class="bar-button" @click="mode = ''">Cancel</button>
      </template>
      <template v-else>
        <button class="bar-button" title="A new annotation, starting from the default" @click="startName('new')">
          New
        </button>
        <button
          class="bar-button"
          :disabled="!state.activeName.value"
          title="A copy of this annotation"
          @click="duplicate"
        >
          Duplicate
        </button>
        <button class="bar-button" :disabled="!state.activeName.value" @click="startName('rename')">Rename</button>
        <button class="bar-button" :disabled="!state.activeName.value" @click="mode = 'delete'">Delete</button>
        <button
          class="bar-button"
          title="Show the default annotation again; your annotations stay in the list"
          @click="state.reset()"
        >
          Reset to default
        </button>
      </template>
      <span class="spacer" />
      <button class="icon-button" :disabled="!state.canUndo.value" title="Undo (Ctrl+Z)" @click="state.undo()">
        ↶
      </button>
      <button class="icon-button" :disabled="!state.canRedo.value" title="Redo (Ctrl+Shift+Z)" @click="state.redo()">
        ↷
      </button>
      <span class="save-state" :class="state.saveState.value">{{ saveText }}</span>
      <span v-if="state.notice.value" class="notice">{{ state.notice.value }}</span>
    </div>
    <div class="editor-body">
      <div class="canvas" ref="canvas">
        <slot />
        <div
          v-if="active"
          class="palette"
          role="toolbar"
          aria-label="Annotation tools"
          :style="{ left: `${palettePos.x}px`, top: `${palettePos.y}px` }"
        >
          <div class="grip" title="Drag to move the tools" @pointerdown="startDrag">
            <svg viewBox="0 0 24 8" width="20" height="8" aria-hidden="true">
              <circle cx="6" cy="2" r="1.3" /><circle cx="12" cy="2" r="1.3" /><circle cx="18" cy="2" r="1.3" />
              <circle cx="6" cy="6" r="1.3" /><circle cx="12" cy="6" r="1.3" /><circle cx="18" cy="6" r="1.3" />
            </svg>
          </div>
          <button
            v-for="item in tools"
            :key="item.id"
            class="tool"
            :class="{ on: tool === item.id }"
            :title="item.title"
            :aria-pressed="tool === item.id"
            @click="pickTool(item.id)"
          >
            <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path :d="item.icon" /></svg>
          </button>
        </div>
      </div>
      <div v-if="active" class="properties">
        <!-- A label picked on the plot -->
        <section v-if="selectedLabel">
          <h4>Label</h4>
          <label class="field">
            <span>Text</span>
            <input
              :value="selectedLabel.text"
              placeholder="Your own text"
              @input="setLabel({ text: ($event.target as HTMLInputElement).value }, 'text')"
            />
          </label>
          <div class="row">
            <label class="field narrow">
              <span>Colour</span>
              <input
                type="color"
                :value="selectedLabel.color || textColor"
                @input="setLabel({ color: ($event.target as HTMLInputElement).value }, 'color')"
              />
            </label>
            <label class="field narrow">
              <span>Size</span>
              <input
                type="number"
                min="6"
                max="40"
                :value="selectedLabel.size || 12"
                @input="setLabel({ size: Number(($event.target as HTMLInputElement).value) }, 'size')"
              />
            </label>
          </div>
          <label class="check">
            <input
              type="checkbox"
              :checked="!!selectedLabel.bold"
              @change="setLabel({ bold: ($event.target as HTMLInputElement).checked })"
            />
            Bold
          </label>
          <label class="check">
            <input
              type="checkbox"
              :checked="selectedLabel.leader !== false"
              @change="setLabel({ leader: ($event.target as HTMLInputElement).checked })"
            />
            Line to the peak
          </label>
          <label class="check">
            <input type="checkbox" :checked="!!selectedLabel.format" @change="toggleOwnFormat" />
            Own content for this label
          </label>
          <LabelFormatFields
            v-if="selectedLabel.format"
            :format="formatOf(selectedLabel)"
            @change="(patch) => setLabel({ format: { ...formatOf(selectedLabel!), ...patch } }, 'format')"
          />
          <p class="hint">Drag the label on the plot to move it.</p>
          <button class="bar-button danger wide" @click="deleteLabel">Delete label</button>
        </section>

        <!-- Peak labels: the template new labels follow -->
        <section v-else-if="tool === 'label'">
          <h4>Peak labels</h4>
          <p class="hint">Click a peak to label it. A label shows, in this order:</p>
          <LabelFormatFields
            :format="versionFormat"
            @change="(patch) => change((v) => (v.label_format = { ...versionFormat, ...patch }), 'format')"
          />
          <p class="hint">{{ labelCount }} label{{ labelCount === 1 ? '' : 's' }} on this spectrum.</p>
          <button v-if="labelCount" class="bar-button wide" @click="clearLabels">Remove all labels</button>
        </section>

        <!-- Fragment ion colours and marks -->
        <section v-else-if="tool === 'colors'">
          <h4>Fragment ions</h4>
          <label v-for="kind in kinds" :key="kind.id" class="field color-row">
            <input
              type="color"
              :value="colors[kind.id]"
              @input="change((v) => (v.fragment_colors = { ...v.fragment_colors, [kind.id]: ($event.target as HTMLInputElement).value }), `color-${kind.id}`)"
            />
            <span>{{ kind.name }}</span>
          </label>
          <label class="check">
            <input
              type="checkbox"
              :checked="marks.show"
              @change="setMarks({ show: ($event.target as HTMLInputElement).checked })"
            />
            Colour matched peaks
          </label>
          <label class="check">
            <input
              type="checkbox"
              :checked="marks.labels"
              @change="setMarks({ labels: ($event.target as HTMLInputElement).checked })"
            />
            Ion names above peaks
          </label>
          <label class="field">
            <span>Ion name size: {{ marks.size }}</span>
            <input
              type="range"
              min="7"
              max="24"
              :value="marks.size"
              @input="setMarks({ size: Number(($event.target as HTMLInputElement).value) }, 'marks-size')"
            />
          </label>
          <button v-if="draft.fragment_colors" class="bar-button wide" @click="change((v) => delete v.fragment_colors)">
            Default colours
          </button>
        </section>

        <!-- Which fragment ions the spectrum shows, their names, and ions of the user's own -->
        <section v-else-if="tool === 'fragments'">
          <h4>Fragment ions</h4>
          <p v-if="!fragments.length && !added.length" class="hint">
            Pick a proteoform in a linked sequence view to see its matched ions here, or click a peak to assign an
            ion yourself.
          </p>
          <template v-if="ionTypes.length">
            <span class="sub">Ion types</span>
            <div class="types">
              <label v-for="type in ionTypes" :key="type" class="check type">
                <input
                  type="checkbox"
                  :checked="!hiddenTypes.includes(type)"
                  @change="toggleType(type, ($event.target as HTMLInputElement).checked)"
                />
                {{ type }}
              </label>
            </div>
          </template>
          <template v-if="fragments.length">
            <span class="sub">Matched ions ({{ fragments.length }})</span>
            <input v-model="ionFilter" class="filter" placeholder="Find an ion, e.g. b12" />
            <div class="ion-list">
              <div v-for="(ion, i) in filteredIons" :key="`${ion.name}-${i}`" class="ion-row" :class="{ off: ionHidden(ion) }">
                <input
                  type="checkbox"
                  :checked="!ionHidden(ion)"
                  :disabled="hiddenTypes.includes(ion.ion || ionTypeOf(ion.name))"
                  :title="`Show ${ion.name}`"
                  @change="toggleIon(ion.name, ($event.target as HTMLInputElement).checked)"
                />
                <input
                  class="ion-name"
                  :value="renamed[ion.name] ?? ion.name"
                  :title="`Name shown for ${ion.name}`"
                  @change="renameIon(ion.name, ($event.target as HTMLInputElement).value)"
                />
                <span class="ion-mass">{{ ion.mass.toFixed(2) }}</span>
              </div>
            </div>
          </template>
          <span class="sub">Assign an ion to a peak</span>
          <p v-if="!pickedPeak" class="hint">Click a peak on the spectrum.</p>
          <template v-else>
            <p class="hint">
              Peak at {{ pickedPeak.x.toFixed(pickedPeak.axis === 'mz' ? 4 : 2) }}
              {{ pickedPeak.axis === 'mz' ? 'm/z' : 'Da' }}
            </p>
            <div class="row">
              <label class="field">
                <span>Name</span>
                <input v-model="newIon.name" placeholder="e.g. y7" @keydown.enter="addIon" />
              </label>
              <label v-if="pickedPeak.axis === 'mz'" class="field narrow">
                <span>Charge</span>
                <input v-model.number="newIon.charge" type="number" min="1" max="200" />
              </label>
            </div>
            <label class="field">
              <span>Kind</span>
              <select v-model="newIon.kind" @change="newIon.kindTouched = true">
                <option v-for="kind in kinds" :key="kind.id" :value="kind.id">{{ kind.name }}</option>
              </select>
            </label>
            <button class="bar-button primary wide" :disabled="!newIon.name.trim()" @click="addIon">Add ion</button>
          </template>
          <template v-if="added.length">
            <span class="sub">Your ions</span>
            <div v-for="ion in added" :key="ion.id" class="ion-row">
              <span class="ion-name own">{{ ion.name }}</span>
              <span class="ion-mass">{{ ion.x.toFixed(2) }}{{ ion.axis === 'mz' ? ` (${ion.charge}+)` : '' }}</span>
              <button class="icon-button" :title="`Remove ${ion.name}`" @click="removeIon(ion.id)">×</button>
            </div>
          </template>
          <button v-if="draft.fragment_edits" class="bar-button wide" @click="change((v) => delete v.fragment_edits)">
            Reset fragment ions
          </button>
          <p class="hint">These changes apply to this spectrum's marks, labels and sequence only.</p>
        </section>

        <!-- The sequence inset -->
        <section v-else-if="tool === 'inset'">
          <h4>Sequence</h4>
          <p v-if="!hasSequence" class="hint">
            Pick a proteoform in a linked sequence view: its sequence and cleavages appear here.
          </p>
          <label class="check">
            <input
              type="checkbox"
              :checked="inset.show"
              @change="setInset({ show: ($event.target as HTMLInputElement).checked })"
            />
            Show the sequence on the spectrum
          </label>
          <label class="field">
            <span>Style</span>
            <select
              :value="inset.style"
              @change="setInset({ style: ($event.target as HTMLSelectElement).value as InsetOptions['style'] })"
            >
              <option value="plain">Letters with cleavage marks</option>
              <option value="boxes">Letters in boxes</option>
            </select>
          </label>
          <label class="check">
            <input
              type="checkbox"
              :checked="inset.show_mods"
              @change="setInset({ show_mods: ($event.target as HTMLInputElement).checked })"
            />
            Mark modified residues
          </label>
          <label v-for="slider in insetSliders" :key="slider.key" class="field">
            <span>{{ slider.name }}: {{ slider.show(inset[slider.key] as number) }}</span>
            <input
              type="range"
              :min="slider.min"
              :max="slider.max"
              :step="slider.step"
              :value="inset[slider.key]"
              @input="setInset({ [slider.key]: Number(($event.target as HTMLInputElement).value) }, `inset-${slider.key}`)"
            />
          </label>
          <p class="hint">Or drag the sequence on the plot.</p>
        </section>

        <section v-else>
          <h4>Select</h4>
          <p class="hint">
            Click a label to change it, drag it to move it. Pick a tool in the floating toolbar to add labels, edit or
            colour the fragment ions or place the sequence.
          </p>
          <p class="hint">Changes are saved by themselves, with the linked selections, as “{{ shownName }}”.</p>
        </section>
      </div>
    </div>
  </div>
</template>

<script lang="ts">
import { defineComponent, nextTick, type PropType } from 'vue'
import type { AnnotationDocumentState } from '@/composables/useAnnotationDocument'
import type { FragmentKind } from '@/utils/fragmentIons'
import type { MatchedFragmentIon } from '@/types/component'
import {
  DEFAULT_VERSION_NAME,
  insetOf,
  ionTypeOf,
  kindOfType,
  labelFormatOf,
  marksOf,
  newFragmentId,
  type AnnotationLabel,
  type AddedFragment,
  type AnnotationVersion,
  type FragmentEdits,
  type FragmentMarkOptions,
  type InsetOptions,
  type LabelFormat,
} from '@/utils/annotationModel'
import LabelFormatFields from './LabelFormatFields.vue'

export type AnnotationTool = 'select' | 'label' | 'fragments' | 'colors' | 'inset'

const PALETTE_KEY = 'openms-insight-annotation-palette'

const TOOLS: { id: AnnotationTool; title: string; icon: string }[] = [
  { id: 'select', title: 'Select and move', icon: 'M7 2l11 11h-6l3.5 7-2.5 1.2L9.5 14 7 17z' },
  { id: 'label', title: 'Label peaks', icon: 'M5 3h14v12h-6l-4 4v-4H5zM8 7v2h8V7zm0 3v2h5v-2z' },
  {
    id: 'fragments',
    title: 'Fragment ions: show, rename or add',
    icon: 'M4 20V9h2v11zm5 0V4h2v16zm5 0v-7h2v7zm5 0v-4h2v4zM14 3h7v2h-7zm2.5-1.5h2v5h-2z',
  },
  {
    id: 'colors',
    title: 'Fragment ion colours',
    icon: 'M12 3a9 9 0 100 18c1 0 1.5-.7 1.5-1.5 0-.4-.2-.8-.4-1.1-.3-.3-.4-.6-.4-1 0-.8.7-1.5 1.5-1.5H16a5 5 0 005-5c0-4.4-4-7.9-9-7.9zM6.5 13a1.5 1.5 0 110-3 1.5 1.5 0 010 3zm3-4a1.5 1.5 0 110-3 1.5 1.5 0 010 3zm5 0a1.5 1.5 0 110-3 1.5 1.5 0 010 3zm3 4a1.5 1.5 0 110-3 1.5 1.5 0 010 3z',
  },
  { id: 'inset', title: 'Sequence', icon: 'M3 6h18v2H3zm0 5h18v2H3zm0 5h12v2H3zM17 15l4 2.5-4 2.5z' },
]

function loadPalettePos(): { x: number; y: number } {
  try {
    const saved = JSON.parse(window.localStorage.getItem(PALETTE_KEY) || 'null')
    if (saved && Number.isFinite(saved.x) && Number.isFinite(saved.y)) return { x: saved.x, y: saved.y }
  } catch {
    // Storage may be unavailable
  }
  return { x: 70, y: 10 }
}

export default defineComponent({
  name: 'AnnotationEditor',
  components: { LabelFormatFields },
  props: {
    state: { type: Object as PropType<AnnotationDocumentState>, required: true },
    active: { type: Boolean, default: false },
    tool: { type: String as PropType<AnnotationTool>, default: 'select' },
    selectedLabelId: { type: String as PropType<string | null>, default: null },
    rawPeaks: { type: Boolean, default: false },
    defaultColors: { type: Object as PropType<Record<FragmentKind, string>>, required: true },
    hasSequence: { type: Boolean, default: false },
    textColor: { type: String, default: '#262730' },
    fragments: { type: Array as PropType<MatchedFragmentIon[]>, default: () => [] },
    pickedPeak: {
      type: Object as PropType<{ x: number; axis: 'mass' | 'mz'; charge?: number } | null>,
      default: null,
    },
  },
  emits: ['update:tool', 'update:selectedLabelId'],
  data() {
    return {
      mode: '' as '' | 'new' | 'rename' | 'delete',
      nameDraft: '',
      tools: TOOLS,
      palettePos: loadPalettePos(),
      ionFilter: '',
      newIon: { name: '', kind: 'C' as FragmentKind, charge: 1, kindTouched: false },
    }
  },
  computed: {
    edits(): FragmentEdits {
      return this.draft.fragment_edits || {}
    },
    hiddenTypes(): string[] {
      return this.edits.hidden_types || []
    },
    renamed(): Record<string, string> {
      return this.edits.renamed || {}
    },
    added(): AddedFragment[] {
      return this.edits.added || []
    },
    ionTypes(): string[] {
      const types = new Set(this.fragments.map((f) => f.ion || ionTypeOf(f.name)))
      for (const type of this.hiddenTypes) types.add(type)
      return [...types].filter(Boolean).sort()
    },
    filteredIons(): MatchedFragmentIon[] {
      const query = this.ionFilter.trim().toLowerCase()
      const list = query
        ? this.fragments.filter(
            (f) => f.name.toLowerCase().includes(query) || (this.renamed[f.name] || '').toLowerCase().includes(query),
          )
        : this.fragments
      return list.slice(0, 300)
    },
    draft(): AnnotationVersion {
      return this.state.draft.value
    },
    shownName(): string {
      return this.state.activeName.value || DEFAULT_VERSION_NAME
    },
    saveText(): string {
      if (this.state.saveState.value === 'unsaved') return 'Not saved yet'
      if (this.state.saveState.value === 'saving') return 'Saving…'
      return this.state.activeName.value ? 'Saved' : 'Default'
    },
    selectedLabel(): AnnotationLabel | null {
      if (!this.selectedLabelId) return null
      return (this.draft.labels || []).find((label) => label.id === this.selectedLabelId) || null
    },
    labelCount(): number {
      return (this.draft.labels || []).length
    },
    versionFormat(): LabelFormat {
      return labelFormatOf(this.draft, this.rawPeaks)
    },
    colors(): Record<FragmentKind, string> {
      return { ...this.defaultColors, ...(this.draft.fragment_colors || {}) } as Record<FragmentKind, string>
    },
    marks(): FragmentMarkOptions {
      return marksOf(this.draft)
    },
    inset(): InsetOptions {
      return insetOf(this.draft)
    },
    kinds(): { id: FragmentKind; name: string }[] {
      return [
        { id: 'N', name: 'N-terminal ions (a, b, c)' },
        { id: 'C', name: 'C-terminal ions (x, y, z)' },
        { id: 'I', name: 'Internal fragments' },
      ]
    },
    insetSliders(): {
      key: keyof InsetOptions
      name: string
      min: number
      max: number
      step: number
      show: (v: number) => string
    }[] {
      const share = (v: number) => `${Math.round(v * 100)}%`
      return [
        { key: 'width', name: 'Width', min: 0.15, max: 1, step: 0.01, show: share },
        { key: 'x', name: 'From the left', min: 0, max: 0.85, step: 0.01, show: share },
        { key: 'y', name: 'From the top', min: 0, max: 0.8, step: 0.01, show: share },
        { key: 'residues_per_row', name: 'Residues per row', min: 10, max: 60, step: 1, show: String },
        { key: 'font', name: 'Letter size', min: 8, max: 24, step: 1, show: String },
      ]
    },
  },
  watch: {
    pickedPeak(peak: { charge?: number } | null) {
      if (peak?.charge) this.newIon.charge = peak.charge
    },
    'newIon.name'(name: string) {
      if (!this.newIon.kindTouched && name.trim()) this.newIon.kind = kindOfType(ionTypeOf(name.trim()))
    },
    active(on: boolean) {
      if (!on) {
        this.mode = ''
        this.state.flush()
      }
    },
  },
  beforeUnmount() {
    window.removeEventListener('pointermove', this.onDrag)
    window.removeEventListener('pointerup', this.endDrag)
  },
  methods: {
    ionTypeOf,
    /** The toolbar floats over the plot; its grip moves it, kept inside the plot */
    startDrag(event: PointerEvent) {
      event.preventDefault()
      const start = { x: event.clientX, y: event.clientY, left: this.palettePos.x, top: this.palettePos.y }
      ;(this as unknown as { dragStart: typeof start }).dragStart = start
      window.addEventListener('pointermove', this.onDrag)
      window.addEventListener('pointerup', this.endDrag)
    },
    onDrag(event: PointerEvent) {
      const start = (this as unknown as { dragStart?: { x: number; y: number; left: number; top: number } }).dragStart
      if (!start) return
      const canvas = this.$refs.canvas as HTMLElement | undefined
      const palette = canvas?.querySelector('.palette') as HTMLElement | null
      const maxX = canvas && palette ? canvas.clientWidth - palette.offsetWidth : Infinity
      const maxY = canvas && palette ? canvas.clientHeight - palette.offsetHeight : Infinity
      this.palettePos = {
        x: Math.max(0, Math.min(maxX, start.left + event.clientX - start.x)),
        y: Math.max(0, Math.min(maxY, start.top + event.clientY - start.y)),
      }
    },
    endDrag() {
      window.removeEventListener('pointermove', this.onDrag)
      window.removeEventListener('pointerup', this.endDrag)
      ;(this as unknown as { dragStart?: unknown }).dragStart = undefined
      try {
        window.localStorage.setItem(PALETTE_KEY, JSON.stringify(this.palettePos))
      } catch {
        // Storage may be unavailable; the toolbar then starts at its default place
      }
    },
    setEdits(mutator: (edits: FragmentEdits) => void, key?: string) {
      this.change((v) => {
        const edits: FragmentEdits = JSON.parse(JSON.stringify(v.fragment_edits || {}))
        mutator(edits)
        const empty =
          !edits.hidden_types?.length &&
          !edits.hidden?.length &&
          !Object.keys(edits.renamed || {}).length &&
          !edits.added?.length
        if (empty) delete v.fragment_edits
        else v.fragment_edits = edits
      }, key)
    },
    toggleType(type: string, show: boolean) {
      this.setEdits((e) => {
        const set = new Set(e.hidden_types || [])
        if (show) set.delete(type)
        else set.add(type)
        e.hidden_types = [...set]
      })
    },
    ionHidden(ion: MatchedFragmentIon): boolean {
      return this.hiddenTypes.includes(ion.ion || ionTypeOf(ion.name)) || (this.edits.hidden || []).includes(ion.name)
    },
    toggleIon(name: string, show: boolean) {
      this.setEdits((e) => {
        const set = new Set(e.hidden || [])
        if (show) set.delete(name)
        else set.add(name)
        e.hidden = [...set]
      })
    },
    renameIon(name: string, value: string) {
      const text = value.trim()
      this.setEdits((e) => {
        const renamed = { ...(e.renamed || {}) }
        if (!text || text === name) delete renamed[name]
        else renamed[name] = text
        e.renamed = renamed
      })
    },
    addIon() {
      const peak = this.pickedPeak
      const name = this.newIon.name.trim()
      if (!peak || !name) return
      const ion: AddedFragment = { id: newFragmentId(), name, kind: this.newIon.kind, x: peak.x, axis: peak.axis }
      if (peak.axis === 'mz') ion.charge = Math.max(1, Math.round(this.newIon.charge || 1))
      this.setEdits((e) => {
        e.added = [...(e.added || []), ion]
      })
      this.newIon = { name: '', kind: 'C', charge: this.newIon.charge, kindTouched: false }
    },
    removeIon(id: string) {
      this.setEdits((e) => {
        e.added = (e.added || []).filter((ion) => ion.id !== id)
      })
    },
    /** A tool other than select or label shows its own settings, not the picked label's */
    pickTool(id: string) {
      if (id !== 'select' && id !== 'label') this.$emit('update:selectedLabelId', null)
      this.$emit('update:tool', id)
    },
    change(mutator: (version: AnnotationVersion) => void, key?: string) {
      this.state.change(mutator, key)
    },
    formatOf(label: AnnotationLabel): LabelFormat {
      return labelFormatOf(this.draft, this.rawPeaks, label)
    },
    setLabel(patch: Partial<AnnotationLabel>, key?: string) {
      const id = this.selectedLabelId
      this.change((v) => {
        v.labels = (v.labels || []).map((label) => (label.id === id ? { ...label, ...patch } : label))
      }, key ? `label-${id}-${key}` : undefined)
    },
    toggleOwnFormat(event: Event) {
      const own = (event.target as HTMLInputElement).checked
      const label = this.selectedLabel
      if (!label) return
      this.setLabel({ format: own ? { ...this.versionFormat } : undefined })
    },
    deleteLabel() {
      const id = this.selectedLabelId
      this.change((v) => {
        v.labels = (v.labels || []).filter((label) => label.id !== id)
      })
      this.$emit('update:selectedLabelId', null)
    },
    clearLabels() {
      this.change((v) => {
        v.labels = []
      })
    },
    setMarks(patch: Partial<FragmentMarkOptions>, key?: string) {
      this.change((v) => (v.fragment_marks = { ...marksOf(v), ...patch }), key)
    },
    setInset(patch: Partial<InsetOptions>, key?: string) {
      this.change((v) => (v.inset = { ...insetOf(v), ...patch }), key)
    },
    startName(mode: 'new' | 'rename') {
      this.mode = mode
      this.nameDraft = mode === 'rename' ? this.state.activeName.value || '' : ''
      nextTick(() => (this.$refs.nameInput as HTMLInputElement | undefined)?.focus())
    },
    confirmName() {
      const name = this.nameDraft.trim()
      if (!name) return
      if (this.mode === 'new') this.state.create(name)
      else if (this.state.activeName.value) this.state.rename(this.state.activeName.value, name)
      this.mode = ''
    },
    duplicate() {
      const name = this.state.activeName.value
      if (name) this.state.create(`${name} copy`, name)
    },
    confirmDelete() {
      const name = this.state.activeName.value
      if (name) this.state.remove(name)
      this.mode = ''
    },
  },
})
</script>

<style scoped>
.annotation-editor {
  position: relative;
}
.annotation-editor.active {
  --editor-line: rgba(128, 128, 128, 0.3);
  --editor-panel: var(--editor-panel-background, #f0f2f6);
  display: flex;
  flex-direction: column;
  font-size: 13px;
}
.editor-body {
  display: flex;
  align-items: stretch;
  min-width: 0;
}
.canvas {
  position: relative;
  flex: 1;
  min-width: 0;
  overflow: hidden;
}
.versions-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  height: 36px;
  padding: 0 8px;
  border-bottom: 1px solid var(--editor-line);
  background: var(--editor-panel);
  flex-wrap: nowrap;
  overflow: hidden;
}
.bar-label {
  font-weight: 600;
  opacity: 0.75;
}
.spacer {
  flex: 1;
}
select,
input:not([type='checkbox']):not([type='color']):not([type='range']) {
  font: inherit;
  color: inherit;
  background: transparent;
  border: 1px solid var(--editor-line);
  border-radius: 4px;
  padding: 2px 6px;
}
select option {
  color: #262730;
}
.version-picker {
  max-width: 220px;
}
.name-input {
  width: 200px;
}
.bar-button,
.icon-button {
  font: inherit;
  color: inherit;
  background: transparent;
  border: 1px solid var(--editor-line);
  border-radius: 4px;
  padding: 2px 8px;
  cursor: pointer;
  white-space: nowrap;
}
.bar-button:hover:not(:disabled),
.icon-button:hover:not(:disabled),
.tool:hover {
  background: var(--button-hover-color, rgba(128, 128, 128, 0.15));
}
.bar-button:disabled,
.icon-button:disabled {
  opacity: 0.4;
  cursor: default;
}
.bar-button.primary {
  border-color: #3157e9;
  color: #3157e9;
}
.bar-button.danger {
  border-color: #c62828;
  color: #c62828;
}
.bar-button.wide {
  width: 100%;
  margin-top: 8px;
}
.icon-button {
  padding: 0 6px;
  font-size: 16px;
}
.save-state {
  opacity: 0.7;
  min-width: 80px;
  text-align: right;
}
.save-state.unsaved {
  opacity: 1;
}
.notice {
  color: #b26a00;
}
.confirm {
  font-weight: 600;
}
.palette {
  position: absolute;
  z-index: 5;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 4px 5px 6px;
  border: 1px solid var(--editor-line);
  border-radius: 10px;
  background: var(--editor-panel);
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.22);
}
.grip {
  display: grid;
  place-items: center;
  height: 12px;
  cursor: grab;
  opacity: 0.55;
  touch-action: none;
}
.grip:active {
  cursor: grabbing;
}
.grip svg {
  fill: currentColor;
}
.sub {
  display: block;
  margin: 10px 0 4px;
  font-weight: 600;
  opacity: 0.8;
}
.types {
  display: flex;
  flex-wrap: wrap;
  gap: 0 12px;
}
.check.type {
  margin: 2px 0;
}
.filter {
  width: 100%;
  box-sizing: border-box;
}
.ion-list {
  max-height: 220px;
  overflow-y: auto;
  margin-top: 4px;
  border: 1px solid var(--editor-line);
  border-radius: 4px;
  padding: 2px 4px;
}
.ion-row {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 2px 0;
}
.ion-row.off .ion-name {
  opacity: 0.45;
  text-decoration: line-through;
}
input.ion-name {
  width: 80px;
}
.ion-name.own {
  flex: 1;
  font-weight: 600;
}
.ion-mass {
  margin-left: auto;
  opacity: 0.65;
  font-variant-numeric: tabular-nums;
}
.tool {
  width: 34px;
  height: 34px;
  display: grid;
  place-items: center;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: inherit;
  cursor: pointer;
}
.tool svg {
  fill: currentColor;
}
.tool.on {
  border-color: #3157e9;
  background: rgba(49, 87, 233, 0.14);
  color: #3157e9;
}
.properties {
  position: relative;
  z-index: 1;
  width: 260px;
  flex: none;
  padding: 8px 12px;
  border-left: 1px solid var(--editor-line);
  background: var(--editor-panel);
  overflow-y: auto;
}
h4 {
  margin: 4px 0 8px;
  font-size: 14px;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 6px 0;
}
.field > span {
  opacity: 0.8;
}
.row {
  display: flex;
  gap: 10px;
}
.field.narrow input[type='number'] {
  width: 64px;
}
.color-row {
  flex-direction: row;
  align-items: center;
  gap: 8px;
}
.check {
  display: flex;
  align-items: center;
  gap: 6px;
  margin: 6px 0;
  cursor: pointer;
}
input[type='color'] {
  width: 36px;
  height: 24px;
  padding: 0;
  border: 1px solid var(--editor-line);
  background: transparent;
  cursor: pointer;
}
.hint {
  opacity: 0.7;
  margin: 6px 0;
  line-height: 1.35;
}
</style>
