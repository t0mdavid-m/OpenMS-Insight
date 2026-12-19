/**
 * Which views belong to a view's panel: those linked to it through the
 * selection state, directly or through other views.
 *
 * Two views are linked when they name a common identifier (core/panel.py lists
 * a view's identifiers: its filters, interactivity, multi-selections and shared
 * zoom). A table that sets "spectrum" and a plot filtered by "spectrum" are
 * linked; a second plot that highlights the plot's "peak" joins them too.
 */

export interface LinkedView {
  key: string
  identifiers: string[]
}

/** The views linked to `start`, `start` first and the rest in their given order. */
export function linkedViews<T extends LinkedView>(views: T[], start: string): T[] {
  const first = views.find((v) => v.key === start)
  if (!first) return []
  const reached = new Set<string>([first.key])
  const names = new Set(first.identifiers)
  let grew = true
  while (grew) {
    grew = false
    for (const view of views) {
      if (reached.has(view.key) || !view.identifiers.some((name) => names.has(name))) continue
      reached.add(view.key)
      view.identifiers.forEach((name) => names.add(name))
      grew = true
    }
  }
  return [first, ...views.filter((v) => v.key !== start && reached.has(v.key))]
}
