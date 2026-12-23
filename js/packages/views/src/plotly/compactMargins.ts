/**
 * Full screen can make a plot small: a tile of the linked panel, a window
 * dragged to a corner. Plotly's default margins (100 px above, 80 px on the
 * other sides) then leave little or nothing of the plot area, and below about
 * 180 px no plot at all. In full screen, plots that keep Plotly's default
 * margins get narrower ones as they shrink, and the defaults back as they grow.
 * Plots that set their own margins keep them.
 */

type Layout = Record<string, unknown> & { margin?: unknown; height?: number; width?: number; title?: unknown }
type PlotElement = HTMLElement & {
  _fullLayout?: { height?: number; width?: number; title?: { text?: string } }
  __insightOwnMargin?: boolean
  __insightMargin?: boolean
}

const DEFAULT = { t: 100, b: 80, l: 80, r: 80 }
/** Below these sizes the margins shrink. */
const SHORT = 480
const NARROW = 640
const TINY = 240

function inFullscreen(): boolean {
  return typeof document !== 'undefined' && !!document.querySelector('.insight-root.view-fullscreen')
}

function element(target: unknown): PlotElement | null {
  if (typeof target === 'string') return document.getElementById(target) as PlotElement | null
  return target instanceof HTMLElement ? (target as PlotElement) : null
}

function hasTitle(title: unknown): boolean {
  if (typeof title === 'string') return title.length > 0
  const text = (title as { text?: unknown } | undefined)?.text
  return typeof text === 'string' && text.length > 0
}

/** The margins for a plot of this size (Plotly's defaults when it has room). */
export function marginsFor(height: number, width: number, titled: boolean): typeof DEFAULT {
  const short = height < SHORT
  const narrow = width < NARROW
  // Very short: room for the axes first, the title squeezed in above
  if (height < TINY) return { t: titled ? 28 : 10, b: 36, l: 56, r: narrow ? 12 : 24 }
  return {
    t: short ? (titled ? 40 : 14) : DEFAULT.t,
    b: short ? 46 : DEFAULT.b,
    l: narrow || short ? 62 : DEFAULT.l,
    r: narrow ? 16 : short ? 30 : DEFAULT.r,
  }
}

function widthOf(el: PlotElement | null, layout: Layout): number {
  return (layout.width as number) || el?.clientWidth || el?.parentElement?.clientWidth || el?._fullLayout?.width || 1000
}

/** A layout for react/newPlot, with fitted margins where the plot keeps the defaults. */
function fitLayout(el: PlotElement | null, layout: Layout | undefined): Layout | undefined {
  if (!layout || typeof layout !== 'object') return layout
  const own = layout.margin !== undefined
  if (el) el.__insightOwnMargin = own
  if (own) return layout
  if (!inFullscreen()) {
    if (el) el.__insightMargin = false
    return layout
  }
  const height = (layout.height as number) || el?._fullLayout?.height || 450
  if (el) el.__insightMargin = true
  return { ...layout, margin: marginsFor(height, widthOf(el, layout), hasTitle(layout.title)) }
}

/** A relayout update, with fitted margins (or the defaults back) when the size changes. */
function fitUpdate(el: PlotElement | null, update: unknown): unknown {
  if (!el || el.__insightOwnMargin || !update || typeof update !== 'object') return update
  const u = update as Record<string, unknown>
  if (!('height' in u) && !('width' in u)) return update
  if (!inFullscreen()) {
    if (!el.__insightMargin) return update
    el.__insightMargin = false
    return { ...u, margin: { ...DEFAULT } }
  }
  const height = (u.height as number) || el._fullLayout?.height || 450
  const width = (u.width as number) || widthOf(el, {} as Layout)
  el.__insightMargin = true
  return { ...u, margin: marginsFor(height, width, hasTitle(el._fullLayout?.title?.text)) }
}

/** Let `plotly`'s newPlot, react and relayout fit the margins (once per bundle). */
export function fitMarginsIn(plotly: object): void {
  const p = plotly as Record<string, unknown> & { __insightMargins?: boolean }
  if (p.__insightMargins) return
  p.__insightMargins = true
  for (const name of ['newPlot', 'react'] as const) {
    const original = p[name] as ((...args: unknown[]) => unknown) | undefined
    if (typeof original !== 'function') continue
    p[name] = function (this: unknown, target: unknown, data: unknown, layout?: unknown, ...rest: unknown[]) {
      // newPlot(element, { data, layout, config }) as well
      if (data && typeof data === 'object' && !Array.isArray(data) && layout === undefined) {
        const figure = data as { layout?: Layout }
        return original.call(this, target, { ...figure, layout: fitLayout(element(target), figure.layout) }, ...rest)
      }
      return original.call(this, target, data, fitLayout(element(target), layout as Layout | undefined), ...rest)
    }
  }
  const relayout = p.relayout as ((...args: unknown[]) => unknown) | undefined
  if (typeof relayout === 'function') {
    p.relayout = function (this: unknown, target: unknown, update: unknown, ...rest: unknown[]) {
      return relayout.call(this, target, fitUpdate(element(target), update), ...rest)
    }
  }
}
