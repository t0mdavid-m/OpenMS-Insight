/**
 * What a person marks on a view: the items, the operations that change them
 * and how a plot draws them. The engine keeps them in files
 * (openms_insight/core/user_annotations.py) and sends the document of the data
 * a view shows as its `annotations` argument.
 */

/**
 * label: a text pointing at a data point. note: a text at a position.
 * vline / hline: a line across the plot. range: a band between two x values.
 * box: a rectangle. view: a note on the view as a whole.
 */
export type AnnotationKind = 'label' | 'note' | 'vline' | 'hline' | 'range' | 'box' | 'view'

/** A coordinate: a number, or a category or date as text. */
export type Position = number | string

export interface AnnotationItem {
  id: string
  kind: AnnotationKind
  x?: Position
  y?: Position
  x1?: Position
  y1?: Position
  /** The axes it belongs to, when not the plot's first ('x2', 'y2') */
  xref?: string
  yref?: string
  text: string
  color?: string
  /** A label's offset from its point, in pixels */
  ax?: number
  ay?: number
  author?: string
  created?: string
  updated?: string
}

/** Which of a view's changes the engine has handled (see PendingChange). */
export interface AnnotationAck {
  /** The view whose numbers these are */
  client: string
  /** Every change up to this number is handled */
  n: number
  /** Those that could not be kept: the first and last number, and why */
  failed?: Array<[number, number, string]>
}

/** The view argument `annotations`: the document of the data the view shows. */
export interface AnnotationArgs {
  key: string
  /**
   * Names where the engine keeps the documents of this view. Other data of the
   * app (the next dataset) has another place, with documents of the same keys.
   */
  place?: string
  revision: number
  items: AnnotationItem[]
  ack?: AnnotationAck
}

export type AnnotationOp = { op: 'put'; item: AnnotationItem } | { op: 'remove'; id: string }

/**
 * A change of this view that the engine has not acknowledged. The view numbers
 * its changes and sends all of these with every value it sends, so a host that
 * keeps only a view's last value (Streamlit) loses none; the engine applies
 * each number once and says how far it got (AnnotationAck).
 */
export interface PendingChange {
  n: number
  /** The document it was made on */
  place: string
  key: string
  op: AnnotationOp
}

/** Layout annotations and shapes of this name prefix are a user's, drawn by the overlay. */
export const ANNOTATION_NAME_PREFIX = 'user-annotation:'

export const MAX_TEXT = 2000
/** As many items as the engine keeps for one view and data. */
export const MAX_ITEMS = 500

export const ANNOTATION_COLORS: Array<{ value: string; label: string }> = [
  { value: '#e8590c', label: 'Orange' },
  { value: '#e03131', label: 'Red' },
  { value: '#2f9e44', label: 'Green' },
  { value: '#1c7ed6', label: 'Blue' },
  { value: '#7048e8', label: 'Violet' },
  { value: '#868e96', label: 'Grey' },
]

/** The colour of lines, ranges and boxes that were given none. */
export const DEFAULT_MARK_COLOR = ANNOTATION_COLORS[0].value

/** A label's offset from its point until it is dragged elsewhere (pixels). */
export const LABEL_OFFSET = { ax: 28, ay: -30 }

/** How far the text of a line, range or box is from it (pixels). */
export const TEXT_SHIFT = { x: 4, y: 3 }

export const KIND_NAMES: Record<AnnotationKind, string> = {
  label: 'Label',
  note: 'Note',
  vline: 'Vertical line',
  hline: 'Horizontal line',
  range: 'Range',
  box: 'Box',
  view: 'Note on the view',
}

const CONTENT_KEYS = ['kind', 'x', 'y', 'x1', 'y1', 'xref', 'yref', 'text', 'color', 'ax', 'ay'] as const

export function newId(): string {
  const random = globalThis.crypto?.randomUUID?.().replace(/-/g, '')
  return (random ?? `${Date.now().toString(36)}${Math.random().toString(36).slice(2)}`).slice(0, 12)
}

/** Text as the engine stores it: no control characters, trimmed, cut. */
export function cleanText(text: unknown, limit = MAX_TEXT): string {
  // eslint-disable-next-line no-control-regex
  return String(text ?? '').replace(/[\u0000-\u0008\u000b-\u001f\u007f]/g, '').slice(0, limit).trim()
}

/** Whether a kind is drawn in the plot (a note on the view is listed only). */
export function inPlot(item: AnnotationItem): boolean {
  return item.kind !== 'view'
}

/** Whether an item is its text: a label or a note without one is not kept. */
export function needsText(item: Pick<AnnotationItem, 'kind'>): boolean {
  return item.kind === 'label' || item.kind === 'note'
}

/** Whether two items say the same (who made them and when left aside). */
export function sameContent(a: AnnotationItem, b: AnnotationItem): boolean {
  return CONTENT_KEYS.every((key) => (a[key] ?? null) === (b[key] ?? null))
}

export function applyOps(items: AnnotationItem[], ops: AnnotationOp[]): AnnotationItem[] {
  let result = items
  for (const op of ops) {
    if (op.op === 'remove') {
      result = result.filter((item) => item.id !== op.id)
    } else {
      const put = op.item
      const index = result.findIndex((item) => item.id === put.id)
      result = index < 0 ? [...result, put] : result.map((item, i) => (i === index ? { ...item, ...put } : item))
    }
  }
  return result
}

function opId(op: AnnotationOp): string {
  return op.op === 'put' ? op.item.id : op.id
}

/** `pending` with `change` added; an earlier change of the same item gives way. */
export function withPending(pending: PendingChange[], change: PendingChange): PendingChange[] {
  const sameItem = (other: PendingChange) =>
    other.place === change.place && other.key === change.key && opId(other.op) === opId(change.op)
  return [...pending.filter((other) => !sameItem(other)), change]
}

/**
 * What an acknowledgement of the engine leaves of `pending`, and why the
 * changes it settles could not be kept (one reason per such change).
 */
export function acknowledged(
  pending: PendingChange[],
  ack: AnnotationAck | undefined,
  client: string,
): { pending: PendingChange[]; failed: string[] } {
  // Without one, or with that of the view that was here before: nothing is settled
  if (!ack || ack.client !== client || typeof ack.n !== 'number') return { pending, failed: [] }
  const ranges = Array.isArray(ack.failed) ? ack.failed.filter((range) => Array.isArray(range)) : []
  const failed: string[] = []
  const rest = pending.filter((change) => {
    if (change.n > ack.n) return true
    const range = ranges.find(([first, last]) => change.n >= first && change.n <= last)
    if (range) failed.push(String(range[2] ?? ''))
    return false
  })
  return { pending: rest, failed }
}

/**
 * The items to show for a document of the engine: its items, with the changes
 * this view made to that document which the engine has not handled yet.
 */
export function withChanges(
  items: AnnotationItem[],
  pending: PendingChange[],
  place: string,
  key: string,
): AnnotationItem[] {
  const own = pending.filter((change) => change.place === place && change.key === key)
  return own.length > 0 ? applyOps(items, own.map((change) => change.op)) : items
}

/** A number as it is shown in a label or a list: at most four decimals. */
export function formatPosition(value: Position | undefined): string {
  if (typeof value !== 'number') return String(value ?? '')
  if (!Number.isFinite(value)) return ''
  const magnitude = Math.abs(value)
  if (magnitude !== 0 && (magnitude >= 1e7 || magnitude < 1e-3)) return value.toExponential(3)
  return String(Number(value.toFixed(4)))
}

/** One line that says what an item is, for menus and the list. */
export function describe(item: AnnotationItem): string {
  const text = item.text.replace(/\s+/g, ' ')
  const short = text.length > 60 ? `${text.slice(0, 59)}…` : text
  switch (item.kind) {
    case 'label':
    case 'note':
    case 'view':
      return short
    case 'vline':
      return `Line at ${formatPosition(item.x)}${short ? `: ${short}` : ''}`
    case 'hline':
      return `Line at ${formatPosition(item.y)}${short ? `: ${short}` : ''}`
    case 'range':
      return `Range ${formatPosition(item.x)} to ${formatPosition(item.x1)}${short ? `: ${short}` : ''}`
    case 'box':
      return short ? `Box: ${short}` : `Box at ${formatPosition(item.x)}, ${formatPosition(item.y)}`
  }
}

// --- Drawing in a plot ----------------------------------------------------------

export interface OverlayStyle {
  /** The app's text and background colours */
  text: string
  background: string
}

export interface PlotOverlay {
  annotations: Record<string, unknown>[]
  shapes: Record<string, unknown>[]
}

/** `#rgb` or `#rrggbb` as an rgba() colour. */
export function withAlpha(color: string, alpha: number): string {
  const hex = color.replace('#', '')
  const full = hex.length === 3 ? hex.replace(/./g, (c) => c + c) : hex
  const value = parseInt(full, 16)
  if (full.length !== 6 || Number.isNaN(value)) return color
  return `rgba(${(value >> 16) & 255}, ${(value >> 8) & 255}, ${value & 255}, ${alpha})`
}

/** A text as a plot shows it: its own lines, a long one broken at a space. */
export function wrapped(text: string, width = 44): string[] {
  const lines: string[] = []
  for (const paragraph of text.split('\n')) {
    let line = ''
    for (const word of paragraph.split(' ')) {
      if (line && line.length + word.length + 1 > width) {
        lines.push(line)
        line = word
      } else {
        line = line ? `${line} ${word}` : word
      }
    }
    lines.push(line)
  }
  return lines
}

/** Plotly reads a few HTML tags in texts: a user's text is shown as typed. */
export function plotText(text: string, width = 44): string {
  return wrapped(text, width)
    .map((line) => line.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'))
    .join('<br>')
}

/** The end of a range or box its text is at: the smaller of two numbers, else the first. */
export function smaller(a: Position, b: Position): Position {
  return typeof a === 'number' && typeof b === 'number' ? Math.min(a, b) : a
}

/** The larger of two numbers, else the second. */
export function larger(a: Position, b: Position): Position {
  return typeof a === 'number' && typeof b === 'number' ? Math.max(a, b) : b
}

/**
 * Two positions in order: numbers from the smaller to the larger, anything else
 * (a date) as given, or the other way round with `reversed`.
 */
export function inOrder(a: Position, b: Position, reversed = false): [Position, Position] {
  if (typeof a === 'number' && typeof b === 'number') return a <= b ? [a, b] : [b, a]
  return reversed ? [b, a] : [a, b]
}

/**
 * The layout annotations and shapes that draw `items`.
 *
 * `axisType` names the type of an axis ('x', 'y2'): on a log axis Plotly takes
 * the position of an annotation as its logarithm, that of a shape as it is.
 */
export function plotOverlay(
  items: AnnotationItem[],
  style: OverlayStyle,
  axisType: (ref: string) => string | undefined = () => undefined,
): PlotOverlay {
  const annotations: Record<string, unknown>[] = []
  const shapes: Record<string, unknown>[] = []
  const at = (value: Position | undefined, ref: string): Position | undefined =>
    typeof value === 'number' && axisType(ref) === 'log' ? (value > 0 ? Math.log10(value) : undefined) : value

  for (const item of items) {
    if (!inPlot(item)) continue
    const xref = item.xref || 'x'
    const yref = item.yref || 'y'
    const name = `${ANNOTATION_NAME_PREFIX}${item.id}`
    const box = {
      name,
      text: plotText(item.text),
      font: { size: 12, color: style.text },
      align: 'left',
      bgcolor: style.background,
      bordercolor: item.color || withAlpha(toHex(style.text), 0.45),
      borderwidth: 1,
      borderpad: 3,
      // The pointer events reach the text: a click opens it, a drag moves it
      captureevents: true,
    }
    const mark = item.color || DEFAULT_MARK_COLOR

    if (item.kind === 'label') {
      const x = at(item.x, xref)
      const y = at(item.y, yref)
      if (x === undefined || y === undefined) continue
      annotations.push({
        ...box,
        x,
        y,
        xref,
        yref,
        showarrow: true,
        arrowhead: 0,
        arrowwidth: 1,
        arrowcolor: item.color || style.text,
        standoff: 2,
        ax: item.ax ?? LABEL_OFFSET.ax,
        ay: item.ay ?? LABEL_OFFSET.ay,
      })
    } else if (item.kind === 'note') {
      const x = at(item.x, xref)
      const y = at(item.y, yref)
      if (x === undefined || y === undefined) continue
      annotations.push({ ...box, x, y, xref, yref, showarrow: false, xanchor: 'left', yanchor: 'bottom' })
    } else if (item.kind === 'vline') {
      shapes.push({
        name,
        type: 'line',
        xref,
        yref: `${yref} domain`,
        x0: item.x,
        x1: item.x,
        y0: 0,
        y1: 1,
        line: { color: mark, width: 1.5, dash: 'dash' },
      })
      const x = at(item.x, xref)
      if (item.text && x !== undefined) {
        annotations.push({
          ...box,
          bordercolor: mark,
          x,
          xref,
          y: 1,
          yref: `${yref} domain`,
          showarrow: false,
          xanchor: 'left',
          yanchor: 'top',
          xshift: TEXT_SHIFT.x,
          yshift: -TEXT_SHIFT.y,
        })
      }
    } else if (item.kind === 'hline') {
      shapes.push({
        name,
        type: 'line',
        xref: `${xref} domain`,
        yref,
        x0: 0,
        x1: 1,
        y0: item.y,
        y1: item.y,
        line: { color: mark, width: 1.5, dash: 'dash' },
      })
      const y = at(item.y, yref)
      if (item.text && y !== undefined) {
        annotations.push({
          ...box,
          bordercolor: mark,
          x: 0,
          xref: `${xref} domain`,
          y,
          yref,
          showarrow: false,
          xanchor: 'left',
          yanchor: 'bottom',
          xshift: TEXT_SHIFT.x,
          yshift: TEXT_SHIFT.y,
        })
      }
    } else if (item.kind === 'range') {
      if (item.x === undefined || item.x1 === undefined) continue
      shapes.push({
        name,
        type: 'rect',
        xref,
        yref: `${yref} domain`,
        x0: item.x,
        x1: item.x1,
        y0: 0,
        y1: 1,
        fillcolor: withAlpha(mark, 0.14),
        line: { color: withAlpha(mark, 0.6), width: 1 },
        layer: 'below',
      })
      const x = at(smaller(item.x, item.x1), xref)
      if (item.text && x !== undefined) {
        annotations.push({
          ...box,
          bordercolor: mark,
          x,
          xref,
          y: 1,
          yref: `${yref} domain`,
          showarrow: false,
          xanchor: 'left',
          yanchor: 'top',
          xshift: TEXT_SHIFT.x,
          yshift: -TEXT_SHIFT.y,
        })
      }
    } else if (item.kind === 'box') {
      if (item.x === undefined || item.x1 === undefined || item.y === undefined || item.y1 === undefined) continue
      shapes.push({
        name,
        type: 'rect',
        xref,
        yref,
        x0: item.x,
        x1: item.x1,
        y0: item.y,
        y1: item.y1,
        fillcolor: withAlpha(mark, 0.1),
        line: { color: mark, width: 1.5 },
      })
      const x = at(smaller(item.x, item.x1), xref)
      const y = at(larger(item.y, item.y1), yref)
      if (item.text && x !== undefined && y !== undefined) {
        annotations.push({
          ...box,
          bordercolor: mark,
          x,
          xref,
          y,
          yref,
          showarrow: false,
          xanchor: 'left',
          yanchor: 'bottom',
          yshift: TEXT_SHIFT.y,
        })
      }
    }
  }
  return { annotations, shapes }
}

/** A colour as `#rrggbb` where it is one (theme colours are); else unchanged. */
function toHex(color: string): string {
  return /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.test(color) ? color : '#808080'
}

/** The id of the item a layout annotation or shape of this name draws. */
export function idOfName(name: unknown): string | null {
  return typeof name === 'string' && name.startsWith(ANNOTATION_NAME_PREFIX)
    ? name.slice(ANNOTATION_NAME_PREFIX.length)
    : null
}
