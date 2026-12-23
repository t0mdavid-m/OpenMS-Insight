/**
 * Where in a plot the pointer is, for annotating it: the data position, the
 * drawn point next to it and the annotations under it. Read from the element
 * Plotly draws in, so it works for every 2D plot whatever view made it.
 */

import {
  LABEL_OFFSET,
  TEXT_SHIFT,
  formatPosition,
  idOfName,
  larger,
  smaller,
  wrapped,
  type AnnotationItem,
  type Position,
} from './annotations'
import type { Area } from './placement'

/** Farthest a point may be from the pointer to be the one meant (pixels). */
export const SNAP_PX = 14
/** Half width of the window in which the tallest peak of a spectrum wins (pixels). */
const PEAK_WINDOW_PX = 2
/** How close to a line the pointer counts as on it (pixels). */
const LINE_PX = 5
/** Width of a letter of an annotation's text in a plot, a little on the wide side (pixels). */
const LETTER_PX = 7
/** Height of a line of that text: 12 pixels at Plotly's line spacing (pixels). */
const TEXT_LINE_PX = 15.6
/** Padding and border around that text (pixels). */
const TEXT_EDGE_PX = 4
/** Letters of room kept for a text that is still being typed. */
const ROOM_TO_TYPE = 16
/** Half the size of the area kept clear around the point a label is about (pixels). */
const POINT_PX = 6

interface Axis {
  _id: string
  _offset: number
  _length: number
  type?: string
  p2d(px: number): Position
  p2r(px: number): Position
  d2p(value: Position): number
}

interface Trace {
  type?: string
  mode?: string
  visible?: unknown
  hoverinfo?: string
  xaxis?: string
  yaxis?: string
  x?: ArrayLike<unknown>
  y?: ArrayLike<unknown>
  text?: unknown
  hovertext?: unknown
  customdata?: unknown
  meta?: unknown
  orientation?: string
}

export interface PlotElement extends HTMLElement {
  _fullLayout?: {
    _plots?: Record<string, { xaxis?: Axis; yaxis?: Axis }>
    _has?: (kind: string) => boolean
    annotations?: Array<{ name?: string }>
    [key: string]: unknown
  }
  _fullData?: Trace[]
  layout?: Record<string, unknown>
}

/** The pointer in one subplot of a plot. */
export interface PlotHit {
  plot: PlotElement
  xa: Axis
  ya: Axis
  /** Pixels from the left and top edge of the plot area */
  px: number
  py: number
  /** The data position there */
  x: Position
  y: Position
}

/** The plot (the element Plotly draws in) an event's target is in. */
export function plotOf(target: EventTarget | null): PlotElement | null {
  if (!(target instanceof Element)) return null
  return target.closest('.js-plotly-plot') as PlotElement | null
}

/** Whether a plot has x and y axes to mark positions on (a 3D scene has none). */
export function isCartesian(plot: PlotElement | null): boolean {
  return !!plot?._fullLayout?._plots && Object.keys(plot._fullLayout._plots).length > 0
}

function origin(plot: PlotElement): DOMRect {
  return (plot.querySelector('.main-svg') ?? plot).getBoundingClientRect()
}

/** A data value with the digits a pixel can tell apart, and two more. */
function rounded(value: Position, next: Position): Position {
  if (typeof value !== 'number' || typeof next !== 'number' || !Number.isFinite(value)) return value
  const step = Math.abs(next - value)
  if (!(step > 0)) return value
  const digits = Math.min(12, Math.max(0, Math.ceil(-Math.log10(step)) + 2))
  return Number(value.toFixed(digits))
}

/** The value kept for a pixel of an axis: the data value, on a log axis too. */
function valueAt(axis: Axis, px: number): Position {
  const read = (p: number) => (axis.type === 'log' ? axis.p2d(p) : axis.p2r(p))
  return rounded(read(px), read(px + 1))
}

/** The subplot under the pointer and the data position there, if it is in a plot area. */
export function locate(plot: PlotElement | null, clientX: number, clientY: number): PlotHit | null {
  const plots = plot?._fullLayout?._plots
  if (!plot || !plots) return null
  const rect = origin(plot)
  const left = clientX - rect.left
  const top = clientY - rect.top
  for (const info of Object.values(plots)) {
    const xa = info.xaxis
    const ya = info.yaxis
    if (!xa || !ya || typeof xa.p2r !== 'function' || typeof ya.p2r !== 'function') continue
    const px = left - xa._offset
    const py = top - ya._offset
    if (px < 0 || py < 0 || px > xa._length || py > ya._length) continue
    return { plot, xa, ya, px, py, x: valueAt(xa, px), y: valueAt(ya, py) }
  }
  return null
}

/** The data position of a pointer that may have left the plot area (kept at its edge). */
export function locateWithin(
  hit: PlotHit,
  clientX: number,
  clientY: number,
): { x: Position; y: Position; px: number; py: number } {
  const rect = origin(hit.plot)
  const px = Math.min(hit.xa._length, Math.max(0, clientX - rect.left - hit.xa._offset))
  const py = Math.min(hit.ya._length, Math.max(0, clientY - rect.top - hit.ya._offset))
  return { x: valueAt(hit.xa, px), y: valueAt(hit.ya, py), px, py }
}

function numeric(value: unknown): number {
  return typeof value === 'number' ? value : NaN
}

/** A drawn point, with the text a label on it starts from. */
export interface PointHit {
  x: Position
  y: Position
  text: string
}

/**
 * What a view's hover text calls a point: its first line when that is set in
 * bold (the views name a protein or a sample this way), else nothing.
 */
function nameOf(trace: Trace, index: number): string {
  for (const texts of [trace.text, trace.hovertext]) {
    const text = texts && typeof texts !== 'string' ? (texts as ArrayLike<unknown>)[index] : undefined
    if (typeof text !== 'string') continue
    const bold = /^\s*<b>(.*?)<\/b>/i.exec(text.split(/<br\s*\/?>/i)[0])
    if (!bold) continue
    const name = bold[1]
      .replace(/<[^>]*>/g, '')
      .replace(/&lt;/g, '<')
      .replace(/&gt;/g, '>')
      .replace(/&amp;/g, '&')
      .trim()
    if (name && name.length <= 80) return name
  }
  return ''
}

/** A heatmap cell's names, where the view gives them as its custom data. */
function cellName(trace: Trace, row: number, column: number): string {
  const cell = (trace.customdata as unknown[][] | undefined)?.[row]?.[column]
  if (!Array.isArray(cell) || cell.length === 0 || cell.length > 3) return ''
  if (!cell.every((part) => typeof part === 'string' || typeof part === 'number')) return ''
  return cell.join(', ')
}

/**
 * The drawn point the pointer is at, if any.
 *
 * Markers: the nearest one. Lines and sticks (a spectrum): the tallest point
 * within a few pixels of the pointer's x, else the nearest in x, on the
 * pointer's side of zero (a mirror plot draws one spectrum downwards). Markers
 * that are the tops of sticks are found like sticks: their trace says so with
 * `meta: { sticks: true }`. A trace the views draw as decoration (its
 * `hoverinfo` is 'skip': an ellipse, a dendrogram, a halo) has no points.
 */
export function nearestPoint(hit: PlotHit): PointHit | null {
  const { plot, xa, ya, px, py } = hit
  let marker: (PointHit & { distance: number }) | null = null
  let peak: (PointHit & { height: number }) | null = null
  let near: (PointHit & { dx: number; height: number }) | null = null
  const zero = ya.type === 'linear' || ya.type === undefined ? ya.d2p(0) : NaN
  // The pointer's side of zero: above it unless the plot reaches below
  const side = Number.isFinite(zero) && py - zero > 1 ? -1 : 1

  for (const trace of plot._fullData ?? []) {
    if (trace.visible !== true || trace.hoverinfo === 'skip') continue
    if ((trace.xaxis ?? 'x') !== xa._id || (trace.yaxis ?? 'y') !== ya._id) continue
    const xs = trace.x
    const ys = trace.y
    if (!xs || !ys || typeof xs.length !== 'number') continue
    const kind = trace.type ?? 'scatter'

    if (kind === 'heatmap') {
      // The cell under the pointer
      const cell = (values: ArrayLike<unknown>, axis: Axis, at: number): number => {
        let best = -1
        let distance = Infinity
        for (let i = 0; i < values.length; i++) {
          const d = Math.abs(axis.d2p(values[i] as Position) - at)
          if (d < distance) {
            distance = d
            best = i
          }
        }
        return best
      }
      const column = cell(xs, xa, px)
      const row = cell(ys, ya, py)
      if (column < 0 || row < 0) continue
      const x = xs[column] as Position
      const y = ys[row] as Position
      marker = { x, y, distance: 0, text: cellName(trace, row, column) || `${formatPosition(x)}, ${formatPosition(y)}` }
      continue
    }
    if (kind !== 'scatter' && kind !== 'scattergl' && kind !== 'bar') continue
    if (kind === 'bar' && trace.orientation === 'h') continue
    const mode = trace.mode ?? (kind === 'bar' ? 'lines' : 'lines+markers')
    if (!mode.includes('markers') && !mode.includes('lines')) continue
    const sticks = (trace.meta as { sticks?: unknown } | undefined)?.sticks === true
    const points = mode.includes('markers') && !mode.includes('lines') && !sticks
    const count = Math.min(xs.length, ys.length)

    for (let i = 0; i < count; i++) {
      const x = xs[i] as Position
      const y = ys[i] as Position
      if (x === null || y === null || x === undefined || y === undefined) continue
      const dx = xa.d2p(x) - px
      if (!(Math.abs(dx) <= SNAP_PX)) continue
      const pixelY = ya.d2p(y)
      if (!Number.isFinite(pixelY)) continue
      if (points) {
        const distance = Math.hypot(dx, pixelY - py)
        if (distance <= SNAP_PX && (!marker || distance < marker.distance)) {
          marker = { x, y, distance, text: nameOf(trace, i) || `${formatPosition(x)}, ${formatPosition(y)}` }
        }
        continue
      }
      const value = numeric(y)
      // A stick's foot (at zero, or far below the axis) is no peak
      if (value === 0 || (Number.isFinite(value) && Math.sign(value) !== side)) continue
      const height = Number.isFinite(value) ? Math.abs(value) : 0
      if (Math.abs(dx) <= PEAK_WINDOW_PX) {
        if (!peak || height > peak.height) peak = { x, y, height, text: nameOf(trace, i) || formatPosition(x) }
      } else {
        const closer = !near || Math.abs(dx) < Math.abs(near.dx)
        const taller = !!near && Math.abs(dx) === Math.abs(near.dx) && height > near.height
        if (closer || taller) near = { x, y, dx, height, text: nameOf(trace, i) || formatPosition(x) }
      }
    }
  }
  const found = marker ?? peak ?? near
  return found ? { x: found.x, y: found.y, text: found.text } : null
}

function axisOf(plot: PlotElement, ref: string): Axis | null {
  const name = `${ref[0]}axis${ref.slice(1)}`
  const axis = plot._fullLayout?.[name] as Axis | undefined
  return axis && typeof axis.d2p === 'function' ? axis : null
}

/**
 * The type of an axis ('x', 'y2'): the one the layout a plot is about to be
 * drawn with names, else the one it is drawn with now.
 */
export function axisType(
  plot: PlotElement | null,
  layout: Record<string, unknown> | undefined,
  ref: string,
): string | undefined {
  const name = `${ref[0]}axis${ref.slice(1)}`
  const next = (layout?.[name] as { type?: string } | undefined)?.type
  if (next) return next
  return (plot?._fullLayout?.[name] as { type?: string } | undefined)?.type
}

/** The lines, ranges and boxes under the pointer, the smallest first. */
export function shapesAt(hit: PlotHit, items: AnnotationItem[]): AnnotationItem[] {
  const { xa, ya, px, py } = hit
  const between = (a: number, b: number, at: number) => at >= Math.min(a, b) - 1 && at <= Math.max(a, b) + 1
  const found: Array<{ item: AnnotationItem; size: number }> = []
  for (const item of items) {
    if ((item.xref ?? 'x') !== xa._id || (item.yref ?? 'y') !== ya._id) continue
    if (item.kind === 'vline' && item.x !== undefined) {
      if (Math.abs(xa.d2p(item.x) - px) <= LINE_PX) found.push({ item, size: 0 })
    } else if (item.kind === 'hline' && item.y !== undefined) {
      if (Math.abs(ya.d2p(item.y) - py) <= LINE_PX) found.push({ item, size: 0 })
    } else if (item.kind === 'range' && item.x !== undefined && item.x1 !== undefined) {
      const a = xa.d2p(item.x)
      const b = xa.d2p(item.x1)
      if (between(a, b, px)) found.push({ item, size: Math.abs(b - a) * ya._length })
    } else if (item.kind === 'box') {
      if (item.x === undefined || item.x1 === undefined || item.y === undefined || item.y1 === undefined) continue
      const a = xa.d2p(item.x)
      const b = xa.d2p(item.x1)
      const c = ya.d2p(item.y)
      const d = ya.d2p(item.y1)
      if (between(a, b, px) && between(c, d, py)) found.push({ item, size: Math.abs(b - a) * Math.abs(d - c) })
    }
  }
  return found.sort((a, b) => a.size - b.size).map((f) => f.item)
}

/** The id of the annotation whose text in the plot an event's target is part of. */
export function textItemId(target: EventTarget | null): string | null {
  if (!(target instanceof Element)) return null
  const group = target.closest('g.annotation')
  const plot = plotOf(target)
  if (!group || !plot) return null
  const index = Number(group.getAttribute('data-index'))
  return idOfName(plot._fullLayout?.annotations?.[index]?.name)
}

/** The index in the plot's layout of the annotation that draws an item's text. */
export function textIndex(plot: PlotElement, id: string): number {
  return (plot._fullLayout?.annotations ?? []).findIndex((a) => idOfName(a.name) === id)
}

/**
 * Where an item is in the window (client coordinates), to put its text box
 * beside it; null while its position is outside the plot area.
 */
export function clientPosition(plot: PlotElement, item: AnnotationItem): { x: number; y: number } | null {
  const xa = axisOf(plot, item.xref ?? 'x')
  const ya = axisOf(plot, item.yref ?? 'y')
  if (!xa || !ya) return null
  const rect = origin(plot)
  const inside = (value: number, axis: Axis) => (value >= -1 && value <= axis._length + 1 ? value : null)
  let px: number | null = 0
  let py: number | null = 0
  if (item.kind === 'label' || item.kind === 'note') {
    px = inside(xa.d2p(item.x as Position), xa)
    py = inside(ya.d2p(item.y as Position), ya)
  } else if (item.kind === 'vline' || item.kind === 'range') {
    px = inside(xa.d2p(item.x as Position), xa)
  } else if (item.kind === 'hline') {
    py = inside(ya.d2p(item.y as Position), ya)
  } else if (item.kind === 'box') {
    px = inside(xa.d2p(item.x as Position), xa)
    py = inside(ya.d2p(item.y as Position), ya)
  }
  if (px === null || py === null || Number.isNaN(px) || Number.isNaN(py)) return null
  return { x: rect.left + xa._offset + px, y: rect.top + ya._offset + py }
}

/** The room an item's text takes in a plot, with some to type more. */
function textSize(text: string): { width: number; height: number } {
  const lines = wrapped(text)
  const letters = Math.max(ROOM_TO_TYPE, ...lines.map((line) => line.length))
  return { width: letters * LETTER_PX + 2 * TEXT_EDGE_PX, height: lines.length * TEXT_LINE_PX + 2 * TEXT_EDGE_PX }
}

/** The part of an area inside another; null when there is none. */
function within(area: Area, frame: Area): Area | null {
  const part = {
    left: Math.max(area.left, frame.left),
    top: Math.max(area.top, frame.top),
    right: Math.min(area.right, frame.right),
    bottom: Math.min(area.bottom, frame.bottom),
  }
  return part.right >= part.left && part.bottom >= part.top ? part : null
}

/**
 * What an item draws in a plot, in the window (client coordinates), for a box
 * that must not cover it: its text first, with room to type more, then what
 * the text is about. Worked out from the item, not measured, so it is known
 * before the plot has drawn the item. Empty while the item is outside the
 * plot's range.
 */
export function markAreas(plot: PlotElement, item: AnnotationItem): Area[] {
  const xa = axisOf(plot, item.xref ?? 'x')
  const ya = axisOf(plot, item.yref ?? 'y')
  if (!xa || !ya) return []
  const rect = origin(plot)
  const left = rect.left + xa._offset
  const top = rect.top + ya._offset
  const area: Area = { left, top, right: left + xa._length, bottom: top + ya._length }
  // A value's place in the window; null where it has none
  const place = (axis: Axis, start: number, value: Position | undefined): number | null => {
    const px = value === undefined ? NaN : axis.d2p(value)
    return Number.isFinite(px) ? start + px : null
  }
  const across = (value: Position | undefined) => place(xa, left, value)
  const down = (value: Position | undefined) => place(ya, top, value)
  // Plotly draws a text only where its position is in the axis range
  const shown = (at: number | null, from: number, to: number): at is number =>
    at !== null && at >= from - 1 && at <= to + 1
  const { width, height } = textSize(item.text)

  if (item.kind === 'label') {
    const x = across(item.x)
    const y = down(item.y)
    if (!shown(x, area.left, area.right) || !shown(y, area.top, area.bottom)) return []
    // The text is centred on the end of the line that leads to the point
    const cx = x + (item.ax ?? LABEL_OFFSET.ax)
    const cy = y + (item.ay ?? LABEL_OFFSET.ay)
    const text = { left: cx - width / 2, top: cy - height / 2, right: cx + width / 2, bottom: cy + height / 2 }
    const point = { left: x - POINT_PX, top: y - POINT_PX, right: x + POINT_PX, bottom: y + POINT_PX }
    // Last what is between them, the line from the text to the point
    const both = {
      left: Math.min(text.left, point.left),
      top: Math.min(text.top, point.top),
      right: Math.max(text.right, point.right),
      bottom: Math.max(text.bottom, point.bottom),
    }
    return [text, point, both]
  }
  if (item.kind === 'note') {
    const x = across(item.x)
    const y = down(item.y)
    if (!shown(x, area.left, area.right) || !shown(y, area.top, area.bottom)) return []
    return [{ left: x, top: y - height, right: x + width, bottom: y }]
  }
  if (item.kind === 'vline') {
    const x = across(item.x)
    if (!shown(x, area.left, area.right)) return []
    const textLeft = x + TEXT_SHIFT.x
    const textTop = area.top + TEXT_SHIFT.y
    return [
      { left: textLeft, top: textTop, right: textLeft + width, bottom: textTop + height },
      { left: x - LINE_PX, top: area.top, right: x + LINE_PX, bottom: area.bottom },
    ]
  }
  if (item.kind === 'hline') {
    const y = down(item.y)
    if (!shown(y, area.top, area.bottom)) return []
    const textLeft = area.left + TEXT_SHIFT.x
    const textBottom = y - TEXT_SHIFT.y
    return [
      { left: textLeft, top: textBottom - height, right: textLeft + width, bottom: textBottom },
      { left: area.left, top: y - LINE_PX, right: area.right, bottom: y + LINE_PX },
    ]
  }
  if (item.kind === 'range') {
    const a = across(item.x)
    const b = across(item.x1)
    if (a === null || b === null) return []
    const span = within({ left: Math.min(a, b), top: area.top, right: Math.max(a, b), bottom: area.bottom }, area)
    if (!span) return []
    const start = across(smaller(item.x as Position, item.x1 as Position))
    if (!shown(start, area.left, area.right)) return [span]
    const textLeft = start + TEXT_SHIFT.x
    const textTop = area.top + TEXT_SHIFT.y
    return [{ left: textLeft, top: textTop, right: textLeft + width, bottom: textTop + height }, span]
  }
  if (item.kind === 'box') {
    const a = across(item.x)
    const b = across(item.x1)
    const c = down(item.y)
    const d = down(item.y1)
    if (a === null || b === null || c === null || d === null) return []
    const frame = within(
      { left: Math.min(a, b), top: Math.min(c, d), right: Math.max(a, b), bottom: Math.max(c, d) },
      area,
    )
    if (!frame) return []
    const textLeft = across(smaller(item.x as Position, item.x1 as Position))
    const corner = down(larger(item.y as Position, item.y1 as Position))
    if (!shown(textLeft, area.left, area.right) || !shown(corner, area.top, area.bottom)) return [frame]
    const textBottom = corner - TEXT_SHIFT.y
    return [{ left: textLeft, top: textBottom - height, right: textLeft + width, bottom: textBottom }, frame]
  }
  return []
}

/** The data position `dx`, `dy` pixels away from an item's own, for dragging a note. */
export function moved(
  plot: PlotElement,
  item: AnnotationItem,
  dx: number,
  dy: number,
): { x: Position; y: Position } | null {
  const xa = axisOf(plot, item.xref ?? 'x')
  const ya = axisOf(plot, item.yref ?? 'y')
  if (!xa || !ya || item.x === undefined || item.y === undefined) return null
  const px = xa.d2p(item.x) + dx
  const py = ya.d2p(item.y) + dy
  if (!Number.isFinite(px) || !Number.isFinite(py)) return null
  return { x: valueAt(xa, px), y: valueAt(ya, py) }
}

/** The plot area of a hit in the window (client coordinates). */
export function plotArea(hit: PlotHit): { left: number; top: number; width: number; height: number } {
  const rect = origin(hit.plot)
  return {
    left: rect.left + hit.xa._offset,
    top: rect.top + hit.ya._offset,
    width: hit.xa._length,
    height: hit.ya._length,
  }
}
