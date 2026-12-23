/**
 * What a user marked on a view (utils/annotations.ts) is drawn by Plotly, as
 * layout annotations and shapes: it moves with the zoom and is part of an
 * image download. Every view builds its layout anew when it draws, so the
 * marks are added here, where all of them call Plotly: to the layout of
 * newPlot and react, and to a relayout that replaces the annotations or the
 * shapes. A view needs no code for them.
 *
 * The view's root element names a provider of its marks (setOverlayProvider);
 * redrawOverlay draws them again after they changed.
 */

import { ANNOTATION_NAME_PREFIX, type PlotOverlay } from '@/utils/annotations'

type Layout = Record<string, unknown>
type Update = Record<string, unknown>

/** The marks of a view, for a plot as it is drawn (`layout`: the one it is about to be drawn with). */
export type OverlayProvider = (plot: HTMLElement, layout: Layout | undefined) => PlotOverlay & { stamp: string }

type PlotElement = HTMLElement & {
  _fullLayout?: unknown
  layout?: Layout
  /** The stamp of the marks the plot shows */
  __insightOverlay?: string
  /** Plotly's relayout below this module's, of the bundle that drew the plot */
  __insightRelayout?: (target: unknown, update: Update) => unknown
}

const providers = new WeakMap<Element, OverlayProvider>()

/** Name the marks of the view mounted in `root` (null: none any more). */
export function setOverlayProvider(root: Element, provider: OverlayProvider | null): void {
  if (provider) providers.set(root, provider)
  else providers.delete(root)
}

function providerFor(el: Element): OverlayProvider | undefined {
  const root = el.closest('.insight-root')
  return root ? providers.get(root) : undefined
}

function element(target: unknown): PlotElement | null {
  if (typeof target === 'string') return document.getElementById(target) as PlotElement | null
  return target instanceof HTMLElement ? (target as PlotElement) : null
}

function ours(item: unknown): boolean {
  const name = (item as { name?: unknown } | null)?.name
  return typeof name === 'string' && name.startsWith(ANNOTATION_NAME_PREFIX)
}

/** A view's own annotations or shapes: the list without the user's marks. */
function own(list: unknown): unknown[] {
  return Array.isArray(list) ? list.filter((item) => !ours(item)) : []
}

/** `layout` with the user's marks after the view's own annotations and shapes. */
function withOverlay(el: PlotElement | null, layout: Layout | undefined): Layout | undefined {
  if (!el || (layout !== undefined && (layout === null || typeof layout !== 'object'))) return layout
  const provider = providerFor(el)
  if (!provider) return layout
  const overlay = provider(el, layout)
  el.__insightOverlay = overlay.stamp
  const annotations = own(layout?.annotations)
  const shapes = own(layout?.shapes)
  // Nothing to add, and no marks of an earlier draw in a layout read back from the plot
  const stale =
    (Array.isArray(layout?.annotations) && annotations.length !== layout.annotations.length) ||
    (Array.isArray(layout?.shapes) && shapes.length !== layout.shapes.length)
  if (overlay.annotations.length === 0 && overlay.shapes.length === 0 && !stale) return layout
  return {
    ...layout,
    annotations: [...annotations, ...overlay.annotations],
    shapes: [...shapes, ...overlay.shapes],
  }
}

/** A relayout that replaces the annotations or the shapes keeps the user's marks. */
function withOverlayUpdate(el: PlotElement | null, update: unknown): unknown {
  if (!el || !update || typeof update !== 'object') return update
  const u = update as Update
  if (!('annotations' in u) && !('shapes' in u)) return update
  const provider = providerFor(el)
  if (!provider) return update
  const overlay = provider(el, undefined)
  const next: Update = { ...u }
  if ('annotations' in u) next.annotations = [...own(u.annotations), ...overlay.annotations]
  if ('shapes' in u) next.shapes = [...own(u.shapes), ...overlay.shapes]
  if ('annotations' in u && 'shapes' in u) el.__insightOverlay = overlay.stamp
  return next
}

/** Let `plotly`'s newPlot, react and relayout draw the user's marks (once per bundle). */
export function overlayIn(plotly: object): void {
  const p = plotly as Record<string, unknown> & { __insightOverlays?: boolean }
  if (p.__insightOverlays) return
  p.__insightOverlays = true
  const relayout = p.relayout as ((...args: unknown[]) => unknown) | undefined
  for (const name of ['newPlot', 'react'] as const) {
    const original = p[name] as ((...args: unknown[]) => unknown) | undefined
    if (typeof original !== 'function') continue
    p[name] = function (this: unknown, target: unknown, data: unknown, layout?: unknown, ...rest: unknown[]) {
      const el = element(target)
      if (el && typeof relayout === 'function') {
        el.__insightRelayout = (t, update) => relayout.call(plotly, t, update)
      }
      // newPlot(element, { data, layout, config }) as well
      if (data && typeof data === 'object' && !Array.isArray(data) && layout === undefined) {
        const figure = data as { layout?: Layout }
        return original.call(this, target, { ...figure, layout: withOverlay(el, figure.layout) }, ...rest)
      }
      return original.call(this, target, data, withOverlay(el, layout as Layout | undefined), ...rest)
    }
  }
  if (typeof relayout === 'function') {
    p.relayout = function (this: unknown, target: unknown, update: unknown, ...rest: unknown[]) {
      return relayout.call(this, target, withOverlayUpdate(element(target), update), ...rest)
    }
  }
}

/**
 * Draw the marks of the view in `root` again, in each of its plots that shows
 * other ones. Only the annotations and shapes are redrawn. The height goes
 * along, or the relayout autosizes the figure to its container.
 */
export function redrawOverlay(root: Element): void {
  const provider = providers.get(root)
  if (!provider) return
  for (const node of Array.from(root.querySelectorAll('.js-plotly-plot'))) {
    const el = node as PlotElement
    if (!el._fullLayout || !el.__insightRelayout) continue
    const overlay = provider(el, undefined)
    if (el.__insightOverlay === overlay.stamp) continue
    el.__insightOverlay = overlay.stamp
    const update: Update = {
      annotations: [...own(el.layout?.annotations), ...overlay.annotations],
      shapes: [...own(el.layout?.shapes), ...overlay.shapes],
    }
    if (typeof el.layout?.height === 'number') update.height = el.layout.height
    void el.__insightRelayout(el, update)
  }
}

/** Move one of the plot's annotations while it is dragged (no other redraw). */
export function nudgeAnnotation(plot: HTMLElement, index: number, values: Record<string, number | string>): void {
  const el = plot as PlotElement
  if (!el.__insightRelayout || index < 0) return
  const update: Update = {}
  for (const [key, value] of Object.entries(values)) update[`annotations[${index}].${key}`] = value
  void el.__insightRelayout(el, update)
}
