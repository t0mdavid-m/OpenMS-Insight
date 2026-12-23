<template>
  <div class="annotation-layer" :style="cssCustomProperties">
    <template v-if="store.enabled">
      <!-- What the next click in the plot does, or what just went wrong -->
      <div v-if="hintText" class="annotation-hint" :class="{ 'is-warning': warns }" :role="warns ? 'alert' : 'status'">
        <span>{{ hintText }}</span>
        <button type="button" class="annotation-link" @click="dismissHint">{{ warns ? 'OK' : 'Done' }}</button>
      </div>
      <div v-if="preview" class="annotation-preview" :style="previewStyle"></div>

      <!-- The right-click menu of a plot -->
      <div
        v-if="menu"
        ref="menu"
        class="annotation-menu"
        role="menu"
        aria-label="Annotate"
        :style="placeStyle(menu)"
        @keydown="onMenuKey"
      >
        <template v-for="item in menu.existing" :key="item.id">
          <div class="menu-heading">{{ headingOf(item) }}</div>
          <button type="button" class="menu-item" role="menuitem" @click="editItem(item)">
            <span class="menu-label">Change…</span>
          </button>
          <button type="button" class="menu-item" role="menuitem" @click="removeItem(item)">
            <span class="menu-label">Remove</span>
          </button>
          <div class="menu-separator" role="separator"></div>
        </template>
        <template v-if="menu.hit">
          <div class="menu-heading">Add here</div>
          <button v-if="menu.point" type="button" class="menu-item" role="menuitem" @click="addLabel">
            <span class="menu-label">Label this point</span>
            <span class="menu-count">{{ pointText }}</span>
          </button>
          <button type="button" class="menu-item" role="menuitem" @click="addNote">
            <span class="menu-label">Note</span>
          </button>
          <button type="button" class="menu-item" role="menuitem" @click="addLine('vline')">
            <span class="menu-label">Vertical line</span>
          </button>
          <button type="button" class="menu-item" role="menuitem" @click="addLine('hline')">
            <span class="menu-label">Horizontal line</span>
          </button>
          <button type="button" class="menu-item" role="menuitem" @click="beginSpan('range')">
            <span class="menu-label">Range from here…</span>
          </button>
          <button type="button" class="menu-item" role="menuitem" @click="beginSpan('box')">
            <span class="menu-label">Box from here…</span>
          </button>
          <div class="menu-separator" role="separator"></div>
        </template>
        <div class="menu-heading">This view</div>
        <button type="button" class="menu-item" role="menuitem" @click="openPanel">
          <span class="menu-label">Notes and list</span>
          <span v-if="store.items.length" class="menu-count">{{ store.items.length }}</span>
        </button>
        <button type="button" class="menu-item" role="menuitem" :disabled="drawnCount === 0" @click="toggleVisible">
          <span class="menu-label">{{ store.visible ? 'Hide in the plot' : 'Show in the plot' }}</span>
        </button>
        <button type="button" class="menu-item" role="menuitem" :disabled="store.items.length === 0" @click="clearAll">
          <span class="menu-label">{{ menu.confirm ? removeAllAgain : 'Remove all' }}</span>
        </button>
      </div>

      <!-- The text, colour and position of one annotation -->
      <form
        v-if="editor"
        ref="editor"
        class="annotation-editor"
        :aria-label="editorTitle"
        :style="placeStyle(editor)"
        @submit.prevent="commitEditor"
      >
        <div class="editor-title">{{ editorTitle }}</div>
        <textarea
          ref="text"
          v-model="editor.item.text"
          rows="2"
          :maxlength="maxText"
          :placeholder="textRequired ? 'Text (Enter keeps it)' : 'Text, if any (Enter keeps it)'"
          aria-label="Text"
          @keydown.enter.exact.prevent="commitEditor"
          @keydown.esc.prevent.stop="cancelEditor"
          @keydown.stop
        ></textarea>
        <div v-if="positionFields.length" class="editor-fields">
          <label v-for="field in positionFields" :key="field.key">
            <span>{{ field.label }}</span>
            <input
              type="number"
              step="any"
              :value="editor.item[field.key]"
              @change="setPosition(field.key, $event)"
              @keydown.esc.prevent.stop="cancelEditor"
              @keydown.stop
            />
          </label>
        </div>
        <div class="editor-colors" role="radiogroup" aria-label="Colour">
          <button
            v-for="color in colors"
            :key="color.label"
            type="button"
            class="editor-color"
            :class="{ selected: (editor.item.color || '') === color.value }"
            :style="{ background: color.value || 'var(--an-text)' }"
            :title="color.label"
            role="radio"
            :aria-label="color.label"
            :aria-checked="(editor.item.color || '') === color.value"
            @click="setColor(color.value)"
          ></button>
        </div>
        <div class="editor-actions">
          <button v-if="!editor.isNew" type="button" class="annotation-link danger" @click="removeEdited">
            Remove
          </button>
          <span class="editor-space"></span>
          <button type="button" class="annotation-link" @click="cancelEditor">Cancel</button>
          <button type="submit" class="annotation-button">Done</button>
        </div>
      </form>

      <!-- Every annotation of the data shown, and notes on the view -->
      <section
        v-if="store.panelOpen"
        ref="panel"
        class="annotation-panel"
        aria-label="Notes and annotations"
        :style="panelStyle"
      >
        <header class="panel-header">
          <span class="panel-title">Notes and annotations</span>
          <button type="button" class="panel-icon" title="Close" aria-label="Close" @click="store.panelOpen = false">
            <svg width="16" height="16" viewBox="0 0 24 24" aria-hidden="true"><path :d="ICONS.close" /></svg>
          </button>
        </header>
        <form class="panel-note" @submit.prevent="saveViewNote">
          <textarea
            ref="note"
            v-model="noteText"
            rows="2"
            :maxlength="maxText"
            placeholder="A note on this view"
            aria-label="A note on this view"
            @keydown.enter.exact.prevent="saveViewNote"
            @keydown.stop
          ></textarea>
          <div class="editor-actions">
            <span class="panel-hint">{{ panelHint }}</span>
            <span class="editor-space"></span>
            <button v-if="noteId" type="button" class="annotation-link" @click="resetViewNote">Cancel</button>
            <button type="submit" class="annotation-button" :disabled="!noteText.trim()">
              {{ noteId ? 'Save' : 'Add note' }}
            </button>
          </div>
        </form>
        <ul v-if="listed.length" class="panel-list">
          <li v-for="item in listed" :key="item.id" class="panel-row">
            <span class="panel-swatch" :style="{ background: swatchOf(item) }"></span>
            <span class="panel-text">
              <span class="panel-kind">{{ kindNames[item.kind] }}</span>
              {{ describe(item) }}
              <span v-if="item.author && item.author !== 'user'" class="panel-author">{{ item.author }}</span>
            </span>
            <button
              type="button"
              class="panel-icon"
              title="Change"
              :aria-label="`Change: ${describe(item)}`"
              @click="editListed(item)"
            >
              <svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true"><path :d="PENCIL" /></svg>
            </button>
            <button
              type="button"
              class="panel-icon"
              title="Remove"
              :aria-label="`Remove: ${describe(item)}`"
              @click="removeItem(item)"
            >
              <svg width="14" height="14" viewBox="0 0 24 24" aria-hidden="true"><path :d="ICONS.close" /></svg>
            </button>
          </li>
        </ul>
        <p v-else class="panel-empty">Nothing marked yet.</p>
        <footer v-if="listed.length" class="editor-actions">
          <button v-if="drawnCount > 0" type="button" class="annotation-link" @click="toggleVisible">
            {{ store.visible ? 'Hide in the plot' : 'Show in the plot' }}
          </button>
          <span class="editor-space"></span>
          <button type="button" class="annotation-link danger" @click="clearFromPanel">
            {{ confirmClear ? removeAllAgain : 'Remove all' }}
          </button>
        </footer>
      </section>
    </template>
  </div>
</template>

<script lang="ts">
import { defineComponent } from 'vue'
import { useAnnotationStore } from '@/stores/annotations'
import { useStreamlitDataStore } from '@/stores/streamlit-data'
import { nudgeAnnotation, redrawOverlay, setOverlayProvider } from '@/plotly/userOverlay'
import {
  ANNOTATION_COLORS,
  DEFAULT_MARK_COLOR,
  KIND_NAMES,
  LABEL_OFFSET,
  MAX_ITEMS,
  MAX_TEXT,
  cleanText,
  describe,
  formatPosition,
  inOrder,
  inPlot,
  needsText,
  plotOverlay,
  sameContent,
  type AnnotationItem,
  type AnnotationKind,
  type Position,
} from '@/utils/annotations'
import {
  axisType,
  clientPosition,
  isCartesian,
  locate,
  locateWithin,
  markAreas,
  moved,
  nearestPoint,
  plotArea,
  plotOf,
  shapesAt,
  textIndex,
  textItemId,
  type PlotElement,
  type PlotHit,
  type PointHit,
} from '@/utils/annotationHit'
import { placeClear } from '@/utils/placement'
import { ICONS } from '@/utils/plotTools'

/** A popover, placed in the view (pixels from its top left corner). */
interface Placed {
  left: number
  top: number
}

interface Menu extends Placed {
  /** Where the pointer was (the menu itself is moved to fit in the view) */
  clientX: number
  clientY: number
  hit: PlotHit | null
  point: PointHit | null
  existing: AnnotationItem[]
  confirm: boolean
}

interface Editor extends Placed {
  item: AnnotationItem
  isNew: boolean
}

/** The first corner of a range or box whose other one the next click sets. */
interface Span {
  kind: 'range' | 'box'
  hit: PlotHit
  x: Position
  y: Position
  clientX: number
  clientY: number
  /** The pointer is still down: releasing it elsewhere ends the span */
  dragging: boolean
}

/** A text in the plot under the pointer: a click opens it, a drag moves it. */
interface Drag {
  item: AnnotationItem
  plot: PlotElement
  clientX: number
  clientY: number
  moved: boolean
}

type PositionKey = 'x' | 'y' | 'x1' | 'y1'

/** Material Design "edit", 24 x 24. */
const PENCIL =
  'M3 17.25V21h3.75L17.81 9.94l-3.75-3.75L3 17.25z' +
  'M20.71 7.04a1 1 0 0 0 0-1.41l-2.34-2.34a1 1 0 0 0-1.41 0l-1.83 1.83 3.75 3.75 1.83-1.83z'

/** A pointer that moved less is a click (pixels). */
const DRAG_PX = 4
const MARGIN = 6
/** The plot shows the text being typed once the typing pauses this long (milliseconds). */
const TYPING_PAUSE = 150

/**
 * Annotating a view: the right-click menu of its plot, the box an annotation's
 * text is typed in, and the list of all of them with the notes on the view.
 * One per view, drawn over it; the plot draws the annotations themselves
 * (plotly/userOverlay.ts), so every plot can be annotated whatever view made it.
 */
export default defineComponent({
  name: 'AnnotationLayer',
  setup() {
    return {
      store: useAnnotationStore(),
      streamlitDataStore: useStreamlitDataStore(),
      ICONS,
      PENCIL,
      describe,
      kindNames: KIND_NAMES,
      maxText: MAX_TEXT,
    }
  },
  data() {
    return {
      menu: null as Menu | null,
      editor: null as Editor | null,
      span: null as Span | null,
      preview: null as { left: number; top: number; width: number; height: number } | null,
      drag: null as Drag | null,
      /** Said for a moment in place of the hint (a click that found no point) */
      flash: '',
      flashTimer: 0,
      /** Whether that says something went wrong (a change that could not be saved) */
      flashWarns: false,
      /** The mouse events that follow a pointer press handled here are not the plot's */
      swallowMouse: false,
      swallowClick: false,
      frame: 0,
      redrawTimer: 0,
      /** The text in the box when the plots were last asked to draw: another one was typed since */
      typedText: '',
      /** The note on the view being typed, and the one it changes (none: a new one) */
      noteText: '',
      noteId: '',
      confirmClear: false,
      panelLeft: 0,
    }
  },
  computed: {
    cssCustomProperties(): Record<string, string> {
      const theme = this.streamlitDataStore.theme
      return {
        '--an-text': theme?.textColor || '#262730',
        '--an-background': theme?.backgroundColor || '#ffffff',
        '--an-accent': theme?.primaryColor || '#1436b8',
        '--an-font': theme?.font || 'sans-serif',
      }
    },
    drawnCount(): number {
      return this.store.items.filter(inPlot).length
    },
    /** The notes on the view first, then what is marked in the plot. */
    listed(): AnnotationItem[] {
      return [...this.store.items.filter((i) => !inPlot(i)), ...this.store.items.filter(inPlot)]
    },
    /** Removing everything takes a second click. */
    removeAllAgain(): string {
      return `Remove all ${this.store.items.length}: click again`
    },
    pointText(): string {
      return this.menu?.point?.text ?? ''
    },
    warns(): boolean {
      return this.flashWarns && !!this.flash
    },
    hintText(): string {
      if (this.flash) return this.flash
      if (this.span) {
        return this.span.kind === 'range' ? 'Click the end of the range' : 'Click the opposite corner of the box'
      }
      switch (this.store.mode) {
        case 'label':
          return 'Click a point to label it'
        case 'note':
          return 'Click where the note goes'
        case 'vline':
          return 'Click a position to mark it'
        case 'hline':
          return 'Click a height to mark it'
        case 'range':
          return 'Click the start of the range, or drag across it'
        case 'box':
          return 'Click a corner of the box, or drag across it'
        default:
          return ''
      }
    },
    previewStyle(): Record<string, string> {
      const p = this.preview
      if (!p) return {}
      return { left: `${p.left}px`, top: `${p.top}px`, width: `${p.width}px`, height: `${p.height}px` }
    },
    editorTitle(): string {
      const editor = this.editor
      if (!editor) return ''
      const name = KIND_NAMES[editor.item.kind]
      if (editor.item.kind === 'label') return `${name} at ${formatPosition(editor.item.x)}`
      return name
    },
    textRequired(): boolean {
      return !!this.editor && needsText(this.editor.item)
    },
    /** The positions of a line, range or box that can be typed. */
    positionFields(): Array<{ key: PositionKey; label: string }> {
      const item = this.editor?.item
      if (!item) return []
      const fields: Array<{ key: PositionKey; label: string }> =
        item.kind === 'vline'
          ? [{ key: 'x', label: 'At' }]
          : item.kind === 'hline'
            ? [{ key: 'y', label: 'At' }]
            : item.kind === 'range'
              ? [
                  { key: 'x', label: 'From' },
                  { key: 'x1', label: 'To' },
                ]
              : item.kind === 'box'
                ? [
                    { key: 'x', label: 'x from' },
                    { key: 'x1', label: 'x to' },
                    { key: 'y', label: 'y from' },
                    { key: 'y1', label: 'y to' },
                  ]
                : []
      return fields.filter((field) => typeof item[field.key] === 'number')
    },
    colors(): Array<{ value: string; label: string }> {
      return [{ value: '', label: 'Default' }, ...ANNOTATION_COLORS]
    },
    panelHint(): string {
      return this.store.key === 'all' ? '' : 'Kept with the data shown'
    },
    panelStyle(): Record<string, string> {
      return { left: `${this.panelLeft}px` }
    },
    /**
     * The annotation in the text box as it would be kept, while that is not
     * what the plot shows of it: the plot draws it as it is typed, coloured and
     * placed. None while the box is closed or nothing in it was changed.
     */
    draft(): AnnotationItem | null {
      const editor = this.editor
      if (!editor || !this.store.visible || !inPlot(editor.item)) return null
      const item = { ...editor.item, text: cleanText(editor.item.text) }
      const kept = item.id ? this.store.items.find((i) => i.id === item.id) : undefined
      // Kept as it is, or a new label that has no text yet: the plot shows what there is
      if (kept ? sameContent(kept, item) : needsText(item) && !item.text) return null
      return item
    },
    /** What the plots draw: the kept annotations, the one in the text box as it would be kept. */
    shown(): AnnotationItem[] {
      const drawn = this.store.drawn
      const draft = this.draft
      if (!draft) return drawn
      const index = draft.id ? drawn.findIndex((item) => item.id === draft.id) : -1
      // Without its text a label or a note is not kept, so it is not drawn either
      if (needsText(draft) && !draft.text) return drawn.filter((_, i) => i !== index)
      return index < 0 ? [...drawn, draft] : drawn.map((item, i) => (i === index ? draft : item))
    },
    /** Differs whenever the plots would draw something else: other items, colours of the app, or draft. */
    drawKey(): string {
      const theme = this.streamlitDataStore.theme
      const draft = this.draft ? JSON.stringify(this.draft) : ''
      return `${this.store.stamp}|${theme?.textColor}|${theme?.backgroundColor}|${draft}`
    },
  },
  watch: {
    drawKey() {
      this.scheduleRedraw()
    },
    'store.enabled'(on: boolean) {
      if (!on) this.closeAll()
    },
    // Other data: an open menu or text box belongs to what was shown before
    'store.key'() {
      this.closeAll()
    },
    'store.place'() {
      this.closeAll()
    },
    // The engine could not keep a change: it is gone from the view again
    'store.failures'() {
      this.say(this.store.failure, 8000, true)
    },
    'store.mode'(mode: AnnotationKind | null) {
      this.span = null
      this.preview = null
      if (mode) {
        this.menu = null
        this.closeEditor()
        // A 3D scene has no positions to mark
        const plot = this.root()?.querySelector('.js-plotly-plot') as PlotElement | null
        if (plot && !isCartesian(plot)) {
          this.store.mode = null
          this.say('This plot takes notes on the view only')
        }
      }
    },
    'store.panelOpen'(open: boolean) {
      this.confirmClear = false
      if (open) {
        this.menu = null
        this.$nextTick(() => {
          this.placePanel()
          ;(this.$refs.note as HTMLTextAreaElement | undefined)?.focus()
        })
      } else {
        this.resetViewNote()
      }
    },
  },
  mounted() {
    const root = this.root()
    if (!root) return
    setOverlayProvider(root, (plot, layout) => {
      const theme = this.streamlitDataStore.theme
      const style = { text: theme?.textColor || '#262730', background: theme?.backgroundColor || '#ffffff' }
      const overlay = plotOverlay(this.shown, style, (ref) => axisType(plot as PlotElement, layout, ref))
      return { ...overlay, stamp: this.drawKey }
    })
    root.addEventListener('contextmenu', this.onContextMenu, true)
    root.addEventListener('pointerdown', this.onPointerDown, true)
    root.addEventListener('mousedown', this.onMouseDown, true)
    root.addEventListener('click', this.onClick, true)
    root.addEventListener('wheel', this.onWheel, { capture: true, passive: true })
    window.addEventListener('pointermove', this.onPointerMove)
    window.addEventListener('pointerup', this.onPointerUp)
    window.addEventListener('resize', this.onResize)
    document.addEventListener('keydown', this.onKeyDown)
  },
  beforeUnmount() {
    const root = this.root()
    cancelAnimationFrame(this.frame)
    clearTimeout(this.redrawTimer)
    clearTimeout(this.flashTimer)
    this.store.flush()
    if (root) {
      setOverlayProvider(root, null)
      root.removeEventListener('contextmenu', this.onContextMenu, true)
      root.removeEventListener('pointerdown', this.onPointerDown, true)
      root.removeEventListener('mousedown', this.onMouseDown, true)
      root.removeEventListener('click', this.onClick, true)
      root.removeEventListener('wheel', this.onWheel, true)
    }
    window.removeEventListener('pointermove', this.onPointerMove)
    window.removeEventListener('pointerup', this.onPointerUp)
    window.removeEventListener('resize', this.onResize)
    document.removeEventListener('keydown', this.onKeyDown)
  },
  methods: {
    /** The view's root element, which this layer covers. */
    root(): HTMLElement | null {
      return (this.$el as HTMLElement | undefined)?.parentElement ?? null
    },

    // --- Drawing ---------------------------------------------------------------

    /**
     * Once per frame, after a view that draws for the same reason has drawn.
     * Text being typed is drawn once the typing pauses: a plot of many points
     * takes too long to draw for every key.
     */
    scheduleRedraw(): void {
      cancelAnimationFrame(this.frame)
      clearTimeout(this.redrawTimer)
      const text = this.editor?.item.text ?? ''
      const typing = !!this.editor && text !== this.typedText
      this.typedText = text
      const draw = () => {
        this.frame = requestAnimationFrame(() => {
          const root = this.root()
          if (root) redrawOverlay(root)
          // A text that grew, or a mark that moved, under its box: the box makes room
          this.settleEditor()
        })
      }
      if (typing) this.redrawTimer = window.setTimeout(draw, TYPING_PAUSE)
      else draw()
    },
    /** What is added in the plot is seen: hidden annotations show again. */
    showMarks(): void {
      if (this.store.visible) return
      this.store.visible = true
      this.store.stamp++
    },

    // --- Placing ---------------------------------------------------------------

    /** A point of the window in the view (pixels from its top left corner). */
    inView(clientX: number, clientY: number): Placed {
      const root = this.root()
      if (!root) return { left: clientX, top: clientY }
      const rect = root.getBoundingClientRect()
      return { left: clientX - rect.left + root.scrollLeft, top: clientY - rect.top + root.scrollTop }
    },
    placeStyle(placed: Placed): Record<string, string> {
      const root = this.root()
      // No taller than the view: a menu in a small plot scrolls
      const height = Math.max(120, (root?.clientHeight ?? 400) - 2 * MARGIN)
      return { left: `${placed.left}px`, top: `${placed.top}px`, maxHeight: `${height}px` }
    },
    /** Keep a popover inside the part of the view that is on screen. */
    fit(placed: Placed | null, ref: string): void {
      const root = this.root()
      const element = this.$refs[ref] as HTMLElement | undefined
      if (!placed || !root || !element) return
      const right = root.scrollLeft + root.clientWidth - element.offsetWidth - MARGIN
      const bottom = root.scrollTop + root.clientHeight - element.offsetHeight - MARGIN
      placed.left = Math.max(root.scrollLeft + MARGIN, Math.min(placed.left, right))
      placed.top = Math.max(root.scrollTop + MARGIN, Math.min(placed.top, bottom))
    },
    /**
     * Put the text box in the view, clear of the mark it is about where there is
     * room: the place nearest to where it is. It stays where it is clear already.
     */
    settleEditor(): void {
      const editor = this.editor
      const root = this.root()
      const element = this.$refs.editor as HTMLElement | undefined
      if (!editor || !root || !element) return
      const rect = root.getBoundingClientRect()
      const plot = root.querySelector('.js-plotly-plot') as PlotElement | null
      const areas = plot && inPlot(editor.item) ? markAreas(plot, editor.item) : []
      // From the window to the view, as inView does
      const dx = root.scrollLeft - rect.left
      const dy = root.scrollTop - rect.top
      const at = placeClear(
        editor,
        { width: element.offsetWidth, height: element.offsetHeight },
        {
          left: root.scrollLeft + MARGIN,
          top: root.scrollTop + MARGIN,
          right: root.scrollLeft + root.clientWidth - MARGIN,
          bottom: root.scrollTop + root.clientHeight - MARGIN,
        },
        areas.map((area) => ({
          left: area.left + dx,
          top: area.top + dy,
          right: area.right + dx,
          bottom: area.bottom + dy,
        })),
      )
      editor.left = at.left
      editor.top = at.top
    },
    placePanel(): void {
      const root = this.root()
      const panel = this.$refs.panel as HTMLElement | undefined
      if (!root || !panel) return
      this.panelLeft = Math.max(MARGIN, root.scrollLeft + root.clientWidth - panel.offsetWidth - 8)
    },
    onResize(): void {
      this.menu = null
      this.settleEditor()
      if (this.store.panelOpen) this.placePanel()
    },

    // --- The right-click menu --------------------------------------------------

    onContextMenu(event: MouseEvent): void {
      if (!this.store.enabled) return
      const target = event.target as Element | null
      // The text fields keep the browser's menu (paste), and Shift asks for it
      if (!target || event.shiftKey) return
      if ((this.$el as HTMLElement).contains(target)) {
        if (!target.closest('textarea, input')) event.preventDefault()
        return
      }
      const plot = plotOf(target)
      if (!plot) return
      event.preventDefault()
      event.stopPropagation()
      this.closeEditor()
      this.stopAdding()
      const hit = isCartesian(plot) ? locate(plot, event.clientX, event.clientY) : null
      const existing: AnnotationItem[] = []
      const textId = textItemId(target)
      const text = textId ? this.store.items.find((item) => item.id === textId) : undefined
      if (text) existing.push(text)
      if (hit) {
        for (const item of shapesAt(hit, this.store.drawn)) {
          if (!existing.includes(item)) existing.push(item)
        }
      }
      this.menu = {
        ...this.inView(event.clientX, event.clientY),
        clientX: event.clientX,
        clientY: event.clientY,
        hit,
        point: hit ? nearestPoint(hit) : null,
        existing: existing.slice(0, 3),
        confirm: false,
      }
      this.$nextTick(() => {
        this.fit(this.menu, 'menu')
        ;(this.$refs.menu as HTMLElement | undefined)?.querySelector<HTMLElement>('.menu-item:not(:disabled)')?.focus()
      })
    },
    onMenuKey(event: KeyboardEvent): void {
      if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
      const items = Array.from(
        (this.$refs.menu as HTMLElement).querySelectorAll<HTMLElement>('.menu-item:not(:disabled)'),
      )
      if (items.length === 0) return
      event.preventDefault()
      const at = items.indexOf(document.activeElement as HTMLElement)
      const next = event.key === 'ArrowDown' ? at + 1 : at - 1
      items[(next + items.length) % items.length].focus()
    },
    /** The colour an item is drawn in. */
    swatchOf(item: AnnotationItem): string {
      if (item.color) return item.color
      const text = item.kind === 'label' || item.kind === 'note' || item.kind === 'view'
      return text ? 'var(--an-muted)' : DEFAULT_MARK_COLOR
    },
    headingOf(item: AnnotationItem): string {
      const text = describe(item)
      return item.kind === 'label' || item.kind === 'note' ? `${KIND_NAMES[item.kind]}: ${text}` : text
    },
    addLabel(): void {
      const menu = this.menu
      if (!menu?.hit || !menu.point) return
      this.openDraft('label', menu.hit, menu.point, this.inView(menu.clientX, menu.clientY), menu.point.text)
    },
    addNote(): void {
      const menu = this.menu
      if (!menu?.hit) return
      this.openDraft('note', menu.hit, { x: menu.hit.x, y: menu.hit.y }, this.inView(menu.clientX, menu.clientY))
    },
    addLine(kind: 'vline' | 'hline'): void {
      const menu = this.menu
      if (!menu?.hit) return
      this.addShape(kind, menu.hit, { x: menu.hit.x, y: menu.hit.y }, null, this.inView(menu.clientX, menu.clientY))
    },
    beginSpan(kind: 'range' | 'box'): void {
      const menu = this.menu
      if (!menu?.hit) return
      this.span = {
        kind,
        hit: menu.hit,
        x: menu.hit.x,
        y: menu.hit.y,
        clientX: menu.clientX,
        clientY: menu.clientY,
        dragging: false,
      }
      this.menu = null
    },
    openPanel(): void {
      this.menu = null
      this.store.panelOpen = true
    },
    toggleVisible(): void {
      this.menu = null
      this.store.visible = !this.store.visible
      this.store.stamp++
    },
    clearAll(): void {
      const menu = this.menu
      if (!menu) return
      if (!menu.confirm) {
        menu.confirm = true
        return
      }
      this.menu = null
      this.store.clear()
    },
    clearFromPanel(): void {
      if (!this.confirmClear) {
        this.confirmClear = true
        return
      }
      this.confirmClear = false
      this.store.clear()
    },

    // --- Adding ----------------------------------------------------------------

    /** The axes of a hit, as an item names them (the plot's first ones are left out). */
    refs(hit: PlotHit): { xref?: string; yref?: string } {
      return {
        ...(hit.xa._id !== 'x' ? { xref: hit.xa._id } : {}),
        ...(hit.ya._id !== 'y' ? { yref: hit.ya._id } : {}),
      }
    },
    /** A label or note that exists once its text is kept: open the box for it. */
    openDraft(kind: 'label' | 'note', hit: PlotHit, at: { x: Position; y: Position }, placed: Placed, text = ''): void {
      this.menu = null
      this.showMarks()
      const item: AnnotationItem = { id: '', kind, x: at.x, y: at.y, ...this.refs(hit), text }
      this.openEditor(item, true, { left: placed.left + 12, top: placed.top + 12 })
    },
    /** A line, range or box is there at once; its text and colour can follow. */
    addShape(
      kind: 'vline' | 'hline' | 'range' | 'box',
      hit: PlotHit,
      from: { x: Position; y: Position },
      to: { x: Position; y: Position } | null,
      placed: Placed,
    ): void {
      this.menu = null
      this.showMarks()
      const item = this.keep({
        kind,
        ...(kind === 'hline' ? {} : { x: from.x }),
        ...(kind === 'hline' || kind === 'box' ? { y: from.y } : {}),
        ...(to && (kind === 'range' || kind === 'box') ? { x1: to.x } : {}),
        ...(to && kind === 'box' ? { y1: to.y } : {}),
        ...this.refs(hit),
        text: '',
      })
      if (item) this.openEditor({ ...item }, false, { left: placed.left + 12, top: placed.top + 12 })
    },
    /** Keep an item, or say that the view is full. */
    keep(item: Omit<AnnotationItem, 'id'> & { id?: string }): AnnotationItem | null {
      const kept = this.store.put(item)
      if (!kept) this.say(`A view keeps ${MAX_ITEMS} annotations: remove one first`)
      return kept
    },
    say(text: string, time = 2500, warns = false): void {
      this.flash = text
      this.flashWarns = warns
      clearTimeout(this.flashTimer)
      this.flashTimer = window.setTimeout(() => {
        this.flash = ''
        this.flashWarns = false
      }, time)
    },
    stopAdding(): void {
      this.span = null
      this.preview = null
      this.flash = ''
      this.flashWarns = false
      this.store.mode = null
    },
    /** The hint's button: a warning is read, anything else ends adding. */
    dismissHint(): void {
      if (!this.warns) return this.stopAdding()
      clearTimeout(this.flashTimer)
      this.flash = ''
      this.flashWarns = false
    },

    // --- The pointer in the plot -----------------------------------------------

    /** A press that is this layer's: the plot under it does not zoom, select or pick. */
    take(event: PointerEvent): void {
      event.preventDefault()
      event.stopPropagation()
      this.swallowMouse = true
      this.swallowClick = true
      // Its moves and its release arrive here also from outside the view's frame
      try {
        this.root()?.setPointerCapture(event.pointerId)
      } catch {
        // A pointer that is gone already
      }
    },
    onPointerDown(event: PointerEvent): void {
      this.swallowMouse = false
      this.swallowClick = false
      if (!this.store.enabled) return
      const target = event.target as Element | null
      if (!target || (this.$el as HTMLElement).contains(target)) return
      if (this.menu) {
        // A press beside the menu closes it; in the plot it does nothing else
        this.menu = null
        if (plotOf(target)) this.take(event)
        return
      }
      if (event.button !== 0) return
      // A press beside the text box keeps what was typed
      if (this.editor) this.commitEditor()
      const plot = plotOf(target)
      if (!plot) return

      if (this.span || this.store.mode) {
        const hit = isCartesian(plot) ? locate(plot, event.clientX, event.clientY) : null
        if (!hit) return
        this.take(event)
        this.onAddPress(hit, event)
        return
      }
      const id = textItemId(target)
      const item = id ? this.store.items.find((i) => i.id === id) : undefined
      if (item) {
        this.take(event)
        this.drag = {
          item,
          plot,
          clientX: event.clientX,
          clientY: event.clientY,
          moved: false,
        }
      }
    },
    /** A press in the plot while something is being added. */
    onAddPress(hit: PlotHit, event: PointerEvent): void {
      const placed = this.inView(event.clientX, event.clientY)
      const span = this.span
      if (span) {
        // The other end of a range or box (on the same axes)
        this.endSpan(span, event.clientX, event.clientY)
        return
      }
      const mode = this.store.mode
      if (mode === 'label') {
        const point = nearestPoint(hit)
        if (point) this.openDraft('label', hit, point, placed, point.text)
        else this.say('No point here: click closer to one')
      } else if (mode === 'note') {
        this.openDraft('note', hit, { x: hit.x, y: hit.y }, placed)
      } else if (mode === 'vline' || mode === 'hline') {
        this.addShape(mode, hit, { x: hit.x, y: hit.y }, null, placed)
      } else if (mode === 'range' || mode === 'box') {
        const { clientX, clientY } = event
        this.span = { kind: mode, hit, x: hit.x, y: hit.y, clientX, clientY, dragging: true }
      }
    },
    /** The second position of a range or box: add it, unless it is the first again. */
    endSpan(span: Span, clientX: number, clientY: number): void {
      const start = locateWithin(span.hit, span.clientX, span.clientY)
      const end = locateWithin(span.hit, clientX, clientY)
      this.span = null
      this.preview = null
      const flat = Math.abs(end.px - start.px) < 2 || (span.kind === 'box' && Math.abs(end.py - start.py) < 2)
      if (flat) {
        this.say(span.kind === 'range' ? 'A range needs two positions' : 'A box needs two corners')
        return
      }
      // From the smaller to the larger, whichever way it was drawn: a date from the left and from the bottom
      const [x, x1] = inOrder(span.x, end.x, end.px < start.px)
      const [y, y1] = inOrder(span.y, end.y, end.py > start.py)
      this.addShape(span.kind, span.hit, { x, y }, { x: x1, y: y1 }, this.inView(clientX, clientY))
    },
    onMouseDown(event: MouseEvent): void {
      // Plotly starts its zoom box on the mouse event that follows the press
      if (this.swallowMouse) {
        event.preventDefault()
        event.stopPropagation()
      }
    },
    onClick(event: MouseEvent): void {
      if (!this.swallowClick) return
      this.swallowClick = false
      event.preventDefault()
      event.stopPropagation()
    },
    onPointerMove(event: PointerEvent): void {
      const span = this.span
      if (span) {
        const area = plotArea(span.hit)
        const end = locateWithin(span.hit, event.clientX, event.clientY)
        const start = locateWithin(span.hit, span.clientX, span.clientY)
        const from = this.inView(area.left + Math.min(start.px, end.px), area.top + Math.min(start.py, end.py))
        const width = Math.abs(end.px - start.px)
        // A range runs over the whole height of the plot
        this.preview =
          span.kind === 'range'
            ? { left: from.left, top: this.inView(area.left, area.top).top, width, height: area.height }
            : { left: from.left, top: from.top, width, height: Math.abs(end.py - start.py) }
        return
      }
      const drag = this.drag
      if (!drag) return
      const dx = event.clientX - drag.clientX
      const dy = event.clientY - drag.clientY
      if (!drag.moved && Math.hypot(dx, dy) < DRAG_PX) return
      drag.moved = true
      // Where the text is in the plot now: the plot may have drawn other marks since the press
      const index = textIndex(drag.plot, drag.item.id)
      if (drag.item.kind === 'label') {
        nudgeAnnotation(drag.plot, index, {
          ax: (drag.item.ax ?? LABEL_OFFSET.ax) + dx,
          ay: (drag.item.ay ?? LABEL_OFFSET.ay) + dy,
        })
      } else if (drag.item.kind === 'note') {
        nudgeAnnotation(drag.plot, index, { xshift: dx, yshift: -dy })
      }
    },
    onPointerUp(event: PointerEvent): void {
      this.swallowMouse = false
      const span = this.span
      if (span?.dragging) {
        span.dragging = false
        // Released elsewhere: a drag across the range. On the spot: a click, the next one ends it
        if (Math.hypot(event.clientX - span.clientX, event.clientY - span.clientY) >= DRAG_PX) {
          this.endSpan(span, event.clientX, event.clientY)
        }
        return
      }
      const drag = this.drag
      if (!drag) return
      this.drag = null
      const dx = event.clientX - drag.clientX
      const dy = event.clientY - drag.clientY
      if (!drag.moved) {
        this.editItem(drag.item, this.inView(event.clientX, event.clientY))
      } else if (drag.item.kind === 'label') {
        this.store.put({
          ...drag.item,
          ax: Math.round((drag.item.ax ?? LABEL_OFFSET.ax) + dx),
          ay: Math.round((drag.item.ay ?? LABEL_OFFSET.ay) + dy),
        })
      } else if (drag.item.kind === 'note') {
        const at = moved(drag.plot, drag.item, dx, dy)
        if (at) this.store.put({ ...drag.item, x: at.x, y: at.y })
        else this.store.stamp++
      }
    },
    onWheel(event: WheelEvent): void {
      if (this.menu && !(this.$el as HTMLElement).contains(event.target as Node)) this.menu = null
    },
    onKeyDown(event: KeyboardEvent): void {
      if (event.key !== 'Escape' || !this.store.enabled) return
      if (this.menu) this.menu = null
      else if (this.editor) this.cancelEditor()
      else if (this.span || this.store.mode) this.stopAdding()
      else if (this.store.panelOpen) this.store.panelOpen = false
    },

    // --- The text box ----------------------------------------------------------

    openEditor(item: AnnotationItem, isNew: boolean, placed: Placed): void {
      this.typedText = item.text
      this.editor = { item, isNew, left: placed.left, top: placed.top }
      this.$nextTick(() => {
        this.settleEditor()
        const text = this.$refs.text as HTMLTextAreaElement | undefined
        text?.focus()
        text?.select()
      })
    },
    /** Open an item's box: where the pointer is, else beside the item. */
    editItem(item: AnnotationItem, placed?: Placed): void {
      const menu = this.menu
      const at = placed ?? (menu ? this.inView(menu.clientX, menu.clientY) : null) ?? this.besides(item)
      this.menu = null
      this.openEditor({ ...item }, false, { left: at.left + 12, top: at.top + 12 })
    },
    /** Where an item is in the view; the middle of the view while it is out of the plot's range. */
    besides(item: AnnotationItem): Placed {
      const root = this.root()
      const plot = root?.querySelector('.js-plotly-plot') as PlotElement | null
      const at = plot && inPlot(item) ? clientPosition(plot, item) : null
      if (at) return this.inView(at.x, at.y)
      return { left: (root?.clientWidth ?? 400) / 2 - 120, top: (root?.clientHeight ?? 300) / 3 }
    },
    setColor(color: string): void {
      if (this.editor) this.editor.item.color = color || undefined
      // Back to the text: Enter keeps the annotation, not the colour once more
      ;(this.$refs.text as HTMLTextAreaElement | undefined)?.focus()
    },
    setPosition(key: PositionKey, event: Event): void {
      const value = Number((event.target as HTMLInputElement).value)
      if (this.editor && Number.isFinite(value)) this.editor.item[key] = value
    },
    commitEditor(): void {
      const editor = this.editor
      if (!editor) return
      this.editor = null
      const item = { ...editor.item, text: cleanText(editor.item.text) }
      if (needsText(item) && !item.text) {
        // Without its text a label is nothing: an emptied one is removed
        if (!editor.isNew) this.store.remove(item.id)
        return
      }
      this.keep(item)
    },
    cancelEditor(): void {
      this.editor = null
    },
    closeEditor(): void {
      if (this.editor) this.commitEditor()
    },
    removeEdited(): void {
      const editor = this.editor
      this.editor = null
      if (editor && !editor.isNew) this.store.remove(editor.item.id)
    },
    removeItem(item: AnnotationItem): void {
      this.menu = null
      if (this.editor?.item.id === item.id) this.editor = null
      if (this.noteId === item.id) this.resetViewNote()
      this.store.remove(item.id)
    },
    closeAll(): void {
      this.menu = null
      this.editor = null
      this.span = null
      this.preview = null
      this.drag = null
      this.resetViewNote()
    },

    // --- Notes on the view -----------------------------------------------------

    saveViewNote(): void {
      const text = cleanText(this.noteText)
      if (!text) return
      const old = this.noteId ? this.store.items.find((item) => item.id === this.noteId) : undefined
      if (this.keep(old ? { ...old, text } : { kind: 'view', text })) this.resetViewNote()
    },
    resetViewNote(): void {
      this.noteText = ''
      this.noteId = ''
    },
    editListed(item: AnnotationItem): void {
      if (inPlot(item)) {
        this.editItem(item, this.besides(item))
        return
      }
      this.noteId = item.id
      this.noteText = item.text
      ;(this.$refs.note as HTMLTextAreaElement | undefined)?.focus()
    },
  },
})
</script>

<style scoped>
/* Over the view, letting the pointer through to it except on its own boxes.
   No level of its own: each box takes its place among the view's own layers
   (a toolbar menu opens over the list, the right-click menu over everything). */
.annotation-layer {
  position: absolute;
  inset: 0;
  pointer-events: none;
  font-family: var(--an-font);
  font-size: 12px;
  color: var(--an-text);
  --an-muted: color-mix(in srgb, var(--an-text) 62%, transparent);
  --an-border: color-mix(in srgb, var(--an-text) 16%, transparent);
  --an-hover: color-mix(in srgb, var(--an-text) 7%, var(--an-background));
  --an-shadow: 0 6px 20px color-mix(in srgb, var(--an-text) 18%, transparent);
}

.annotation-menu,
.annotation-editor,
.annotation-panel,
.annotation-hint {
  position: absolute;
  pointer-events: auto;
  box-sizing: border-box;
  border: 1px solid var(--an-border);
  border-radius: 10px;
  background: var(--an-background);
  box-shadow: var(--an-shadow);
}

.annotation-menu {
  z-index: 60;
  min-width: 210px;
  max-width: 300px;
  padding: 4px;
  overflow-y: auto;
}

.menu-heading {
  padding: 5px 9px 2px;
  overflow: hidden;
  font-size: 10.5px;
  font-weight: 700;
  letter-spacing: 0.06em;
  text-overflow: ellipsis;
  text-transform: uppercase;
  white-space: nowrap;
  color: var(--an-muted);
}

.menu-separator {
  height: 1px;
  margin: 3px 6px;
  background: var(--an-border);
}

.menu-item {
  display: flex;
  align-items: center;
  gap: 9px;
  width: 100%;
  min-height: 26px;
  padding: 3px 9px;
  border: none;
  border-radius: 7px;
  background: transparent;
  color: var(--an-text);
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.menu-item:hover:not(:disabled),
.menu-item:focus-visible {
  background: var(--an-hover);
}

.menu-item:focus-visible {
  outline: 2px solid var(--an-accent);
  outline-offset: -2px;
}

.menu-item:disabled {
  cursor: default;
  opacity: 0.45;
}

.menu-label {
  flex: 1;
}

.menu-count {
  flex: none;
  font-variant-numeric: tabular-nums;
  color: var(--an-muted);
}

.annotation-editor {
  z-index: 50;
  display: flex;
  flex-direction: column;
  gap: 7px;
  width: 248px;
  padding: 9px;
  overflow-y: auto;
}

.editor-title {
  font-size: 10.5px;
  font-weight: 700;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--an-muted);
}

.annotation-layer textarea,
.annotation-layer input {
  box-sizing: border-box;
  width: 100%;
  padding: 4px 6px;
  border: 1px solid var(--an-border);
  border-radius: 6px;
  background: var(--an-background);
  color: var(--an-text);
  font: inherit;
}

.annotation-layer textarea {
  min-height: 44px;
  resize: vertical;
}

.annotation-layer textarea:focus,
.annotation-layer input:focus {
  outline: 2px solid var(--an-accent);
  outline-offset: -1px;
}

.editor-fields {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px;
}

.editor-fields label {
  display: flex;
  flex-direction: column;
  gap: 2px;
  color: var(--an-muted);
}

.editor-colors {
  display: flex;
  gap: 6px;
}

.editor-color {
  width: 18px;
  height: 18px;
  padding: 0;
  border: 2px solid var(--an-background);
  border-radius: 50%;
  box-shadow: 0 0 0 1px var(--an-border);
  cursor: pointer;
}

.editor-color.selected {
  box-shadow: 0 0 0 2px var(--an-accent);
}

.editor-color:focus-visible {
  outline: 2px solid var(--an-accent);
  outline-offset: 2px;
}

.editor-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.editor-space {
  flex: 1;
}

.annotation-link,
.annotation-button {
  padding: 3px 8px;
  border: 1px solid transparent;
  border-radius: 6px;
  background: transparent;
  color: var(--an-text);
  font: inherit;
  cursor: pointer;
}

.annotation-link:hover:not(:disabled) {
  background: var(--an-hover);
}

.annotation-link.danger {
  color: #c92a2a;
}

.annotation-button {
  border-color: var(--an-accent);
  background: var(--an-accent);
  color: #fff;
  font-weight: 600;
}

.annotation-link:disabled,
.annotation-button:disabled {
  cursor: default;
  opacity: 0.45;
}

.annotation-link:focus-visible,
.annotation-button:focus-visible,
.panel-icon:focus-visible {
  outline: 2px solid var(--an-accent);
  outline-offset: 1px;
}

.annotation-hint {
  z-index: 12;
  top: 44px;
  left: 8px;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 3px 4px 3px 9px;
  border-radius: 8px;
}

.annotation-hint.is-warning {
  z-index: 62;
  border-color: #e03131;
  box-shadow: inset 3px 0 0 #e03131, var(--an-shadow);
}

.annotation-preview {
  position: absolute;
  z-index: 12;
  box-sizing: border-box;
  border: 1px dashed var(--an-accent);
  background: color-mix(in srgb, var(--an-accent) 12%, transparent);
}

.annotation-panel {
  z-index: 28;
  top: 44px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: min(300px, calc(100% - 16px));
  max-height: calc(100% - 52px);
  padding: 9px;
  overflow-y: auto;
}

.panel-header {
  display: flex;
  align-items: center;
}

.panel-title {
  flex: 1;
  font-size: 13px;
  font-weight: 700;
}

.panel-note {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.panel-hint {
  color: var(--an-muted);
}

.panel-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.panel-row {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  padding: 4px 2px;
  border-top: 1px solid var(--an-border);
}

.panel-swatch {
  flex: none;
  width: 9px;
  height: 9px;
  margin-top: 4px;
  border-radius: 50%;
}

.panel-text {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
  white-space: pre-line;
}

.panel-kind {
  display: block;
  font-size: 10.5px;
  color: var(--an-muted);
}

.panel-author {
  margin-left: 4px;
  padding: 0 5px;
  border: 1px solid var(--an-border);
  border-radius: 8px;
  font-size: 10.5px;
  color: var(--an-muted);
}

.panel-icon {
  display: inline-flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  padding: 0;
  border: none;
  border-radius: 6px;
  background: transparent;
  color: var(--an-text);
  cursor: pointer;
  fill: currentColor;
  opacity: 0.7;
}

.panel-icon:hover {
  background: var(--an-hover);
  opacity: 1;
}

.panel-empty {
  margin: 0;
  color: var(--an-muted);
}
</style>
