/**
 * Arranging the views of a panel on the screen: pure geometry, no DOM.
 *
 * Kept apart from the code that moves frames so that a host which puts views on
 * one page without frames (the Custom Elements of ADR 0002) arranges them the
 * same way.
 */

/** How the tiles share the screen. */
export type PanelLayout = 'focus' | 'grid' | 'columns' | 'rows'

export const PANEL_LAYOUTS: {
  id: PanelLayout
  label: string
  title: string
}[] = [
  {
    id: 'focus',
    label: 'Focus',
    title: 'The first view large, the others beside it',
  },
  { id: 'grid', label: 'Grid', title: 'All views in a grid' },
  { id: 'columns', label: 'Columns', title: 'All views side by side' },
  { id: 'rows', label: 'Rows', title: 'All views one above the other' },
]

export interface Rect {
  x: number
  y: number
  width: number
  height: number
}

export interface ArrangeOptions {
  /** Space between tiles, in pixels. */
  gap?: number
  /** Share of the width the first tile takes in the focus layout (0.2 to 0.85). */
  ratio?: number
  /** Lowest height of a tile beside the focus tile before they take a second column. */
  minHeight?: number
}

export const MIN_RATIO = 0.2
export const MAX_RATIO = 0.85

export function clampRatio(ratio: number): number {
  if (!Number.isFinite(ratio)) return 0.62
  return Math.min(MAX_RATIO, Math.max(MIN_RATIO, ratio))
}

/**
 * `count` tiles in `rows` rows, filled row by row (or, with `by` 'columns',
 * column by column); the last row or column's tiles share its whole length.
 */
function grid(area: Rect, count: number, rows: number, gap: number, by: 'rows' | 'columns' = 'rows'): Rect[] {
  const columns = Math.ceil(count / rows)
  const rects: Rect[] = []
  if (by === 'rows') {
    const rowSpans = split(area.y, area.height, rows, gap)
    for (let row = 0; row < rows; row++) {
      const inRow = Math.min(columns, count - row * columns)
      const [y, height] = rowSpans[row]
      for (const [x, width] of split(area.x, area.width, inRow, gap)) rects.push({ x, y, width, height })
    }
  } else {
    const columnSpans = split(area.x, area.width, columns, gap)
    for (let column = 0; column < columns; column++) {
      const inColumn = Math.min(rows, count - column * rows)
      const [x, width] = columnSpans[column]
      for (const [y, height] of split(area.y, area.height, inColumn, gap)) rects.push({ x, y, width, height })
    }
  }
  return rects
}

/** Split `length` into `count` parts with `gap` between them; returns [offset, size] pairs. */
function split(start: number, length: number, count: number, gap: number): [number, number][] {
  const size = (length - gap * (count - 1)) / count
  return Array.from({ length: count }, (_, i) => [Math.round(start + i * (size + gap)), Math.round(size)])
}

/**
 * The rectangle of each of `count` tiles in `area`, in tile order. The first
 * tile is the main one: the focus layout gives it the left part of the screen.
 */
export function arrange(count: number, layout: PanelLayout, area: Rect, options: ArrangeOptions = {}): Rect[] {
  const gap = options.gap ?? 8
  if (count <= 0) return []
  if (count === 1) return [{ ...area }]
  switch (layout) {
    case 'columns':
      return split(area.x, area.width, count, gap).map(([x, width]) => ({
        x,
        y: area.y,
        width,
        height: area.height,
      }))
    case 'rows':
      return split(area.y, area.height, count, gap).map(([y, height]) => ({
        x: area.x,
        y,
        width: area.width,
        height,
      }))
    case 'grid': {
      const columns = Math.ceil(Math.sqrt(count))
      return grid(area, count, Math.ceil(count / columns), gap)
    }
    case 'focus':
    default: {
      const ratio = clampRatio(options.ratio ?? 0.62)
      const mainWidth = Math.round((area.width - gap) * ratio)
      const side = {
        x: area.x + mainWidth + gap,
        width: area.width - mainWidth - gap,
      }
      // The others stack beside it, in more than one column when a single
      // column would leave them too low to use
      const others = count - 1
      const minHeight = options.minHeight ?? 240
      const fit = Math.max(1, Math.floor((area.height + gap) / (minHeight + gap)))
      const rows = Math.ceil(others / Math.ceil(others / fit))
      return [
        { x: area.x, y: area.y, width: mainWidth, height: area.height },
        ...grid({ x: side.x, y: area.y, width: side.width, height: area.height }, others, rows, gap, 'columns'),
      ]
    }
  }
}

/**
 * `count` tiles in `area`, in as many columns as fit tiles at least `minWidth`
 * wide, and no more than tiles at least `minHeight` high need: a narrow area
 * collapses them into one column, a wide one spreads them out.
 */
export function fitGrid(
  count: number,
  area: Rect,
  options: { gap?: number; minWidth?: number; minHeight?: number } = {},
): Rect[] {
  if (count <= 0) return []
  const gap = options.gap ?? 8
  const minWidth = options.minWidth ?? 320
  const minHeight = options.minHeight ?? 260
  const maxColumns = Math.max(1, Math.floor((area.width + gap) / (minWidth + gap)))
  const rowsThatFit = Math.max(1, Math.floor((area.height + gap) / (minHeight + gap)))
  const columns = Math.min(count, maxColumns, Math.max(1, Math.ceil(count / rowsThatFit)))
  return grid(area, count, Math.ceil(count / columns), gap)
}

/** Index of the rectangle containing the point, or -1. */
export function hitTest(rects: Rect[], x: number, y: number): number {
  return rects.findIndex((r) => x >= r.x && x < r.x + r.width && y >= r.y && y < r.y + r.height)
}
