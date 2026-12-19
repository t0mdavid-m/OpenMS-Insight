import { defineStore } from 'pinia'
import {
  MAX_ITEMS,
  acknowledged,
  applyOps,
  cleanText,
  inPlot,
  newId,
  sameContent,
  withChanges,
  withPending,
  type AnnotationArgs,
  type AnnotationItem,
  type AnnotationKind,
  type AnnotationOp,
  type PendingChange,
} from '@/utils/annotations'

/** Changes that follow one another within this time go to the engine together (ms). */
const SEND_DELAY = 250
/** As many changes as the engine takes with one event (MAX_OPS in core/user_annotations.py). */
const MAX_SEND = 500
/**
 * Names this view to the engine, which counts each view's changes: a view
 * that takes this one's place (the page loaded again) counts from 1 again.
 */
const CLIENT = newId()

/** The kinds a click in the plot can add. */
export type AnnotationMode = Exclude<AnnotationKind, 'view'>

/**
 * Tells one state of a document from another. The revision alone does not: a
 * workspace loaded over the one shown brings other documents that may have the
 * same number of writes behind them.
 */
function signature(doc: AnnotationArgs): string {
  return `${doc.revision}|${doc.items.map((item) => `${item.id}@${item.updated ?? ''}`).join(',')}`
}

/** The changes a value of the view carries to the engine (the event `annotations`). */
export interface OutgoingChanges {
  client: string
  ops: Array<Record<string, unknown>>
  /** The number of the last of them */
  last: number
}

/**
 * What the user marked on the data this view shows.
 *
 * The engine keeps the items (core/user_annotations.py) and sends the document
 * of the data shown with every render. A change is shown at once and numbered;
 * every change the engine has not acknowledged travels with each value the view
 * sends (App.vue), so none is lost when a host keeps only the last value. The
 * engine's document says how far it got: what it could not keep is taken back
 * and said (`failure`).
 */
export const useAnnotationStore = defineStore('annotations', {
  state: () => ({
    /** Whether the engine keeps annotations for this view */
    enabled: false,
    /** The document shown: where the engine keeps it, and the data it belongs to */
    place: '',
    key: '',
    /** The state of the document the items were taken from (see signature) */
    shown: '',
    items: [] as AnnotationItem[],
    /** Whether the plot draws them (they are kept either way) */
    visible: true,
    /** Raised with every change of what is to be drawn */
    stamp: 0,
    /** This view's changes that the engine has not acknowledged, in the order made */
    pending: [] as PendingChange[],
    /** The number of the last change made, and of the last one handed to the host */
    made: 0,
    sent: 0,
    /** Raised when changes are to be sent: App.vue sends the view's state then */
    sendTick: 0,
    sentAt: 0,
    timer: 0,
    /** Why the engine could not keep changes, and a count raised with every such report */
    failure: '',
    failures: 0,
    /** The notes panel and the list of all annotations */
    panelOpen: false,
    /** What the next click in the plot adds, when chosen from the toolbar */
    mode: null as AnnotationMode | null,
  }),
  getters: {
    drawn: (state): AnnotationItem[] => (state.visible ? state.items.filter(inPlot) : []),
  },
  actions: {
    /** Take the engine's document, sent with every render. */
    adopt(doc: AnnotationArgs | null | undefined) {
      if (!doc || typeof doc.key !== 'string' || !Array.isArray(doc.items)) {
        if (!this.enabled) return
        // No annotations for this view any more: nothing would take what is pending
        clearTimeout(this.timer)
        this.timer = 0
        this.enabled = false
        this.items = []
        this.pending = []
        this.mode = null
        this.panelOpen = false
        this.stamp++
        return
      }
      const place = typeof doc.place === 'string' ? doc.place : ''
      const settled = acknowledged(this.pending, doc.ack, CLIENT)
      const shown = signature(doc)
      const sameDocument = this.enabled && doc.key === this.key && place === this.place && shown === this.shown
      if (sameDocument && settled.pending.length === this.pending.length) return
      this.enabled = true
      this.place = place
      this.key = doc.key
      this.shown = shown
      this.pending = settled.pending
      // Changes of other data wait for their acknowledgement without being shown
      this.items = withChanges(doc.items, this.pending, place, doc.key)
      this.stamp++
      if (settled.failed.length > 0) {
        const reason = settled.failed[0]
        const what = settled.failed.length === 1 ? 'Change' : `${settled.failed.length} changes`
        this.failure = reason ? `${what} not saved: ${reason}` : `${what} not saved`
        this.failures++
      }
      // More were waiting than one value carries
      if (this.pending.some((change) => change.n > this.sent)) this.schedule()
    },
    /** Add an item, or change the one with its id. None when the view is full. */
    put(item: Omit<AnnotationItem, 'id'> & { id?: string }): AnnotationItem | null {
      const old = item.id ? this.items.find((known) => known.id === item.id) : undefined
      if (!old && this.items.length >= MAX_ITEMS) return null
      const kept: AnnotationItem = { ...item, id: item.id || newId(), text: cleanText(item.text) }
      // Kept as it was (a text box closed without a change): nothing to send
      if (old && sameContent(old, kept)) return old
      this.change([{ op: 'put', item: kept }])
      return kept
    },
    remove(id: string) {
      this.change([{ op: 'remove', id }])
    },
    clear() {
      this.change(this.items.map((item) => ({ op: 'remove' as const, id: item.id })))
    },
    change(ops: AnnotationOp[]) {
      if (!this.enabled || ops.length === 0) return
      this.items = applyOps(this.items, ops)
      for (const op of ops) {
        this.pending = withPending(this.pending, { n: ++this.made, place: this.place, key: this.key, op })
      }
      this.stamp++
      this.schedule()
    },
    /**
     * Send what is pending: at once after a quiet time, so that a change is on
     * its way before the page shows something else, and together with those
     * that follow it shortly.
     */
    schedule() {
      if (this.timer) return
      const wait = Math.max(0, SEND_DELAY - (Date.now() - this.sentAt))
      this.timer = window.setTimeout(() => {
        this.timer = 0
        this.flush()
      }, wait)
    },
    flush() {
      clearTimeout(this.timer)
      this.timer = 0
      if (!this.pending.some((change) => change.n > this.sent)) return
      this.sentAt = Date.now()
      this.sendTick++
    },
    /** The changes the engine has not acknowledged, for the value the view sends. */
    outgoing(): OutgoingChanges | null {
      if (this.pending.length === 0) return null
      const first = this.pending.slice(0, MAX_SEND)
      return {
        client: CLIENT,
        ops: first.map(({ n, place, key, op }) => ({ n, place, key, ...op })),
        last: first[first.length - 1].n,
      }
    },
    /** `outgoing()` was handed to the host. */
    handedOver(last: number) {
      this.sent = Math.max(this.sent, last)
    },
  },
})
