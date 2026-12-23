/**
 * Where a box goes so that it does not cover what it is about: the text box of
 * an annotation beside the mark it changes. Plain geometry, no DOM.
 */

/** A rectangle in pixels (all rectangles of one call from the same corner). */
export interface Area {
  left: number
  top: number
  right: number
  bottom: number
}

export interface Point {
  left: number
  top: number
}

export interface Size {
  width: number
  height: number
}

/** Whether a box of `size` at `at` is `gap` pixels or more away from `area`. */
function apart(at: Point, size: Size, area: Area, gap: number): boolean {
  // Half a pixel of slack: the sizes are rounded ones
  const slack = 0.5
  return (
    at.left >= area.right + gap - slack ||
    at.left + size.width <= area.left - gap + slack ||
    at.top >= area.bottom + gap - slack ||
    at.top + size.height <= area.top - gap + slack
  )
}

/**
 * The place nearest to `want` where a box of `size` is inside `frame` and at
 * least `gap` pixels away from every one of `areas`. The areas are in order of
 * importance: when no place is clear of all of them, the last ones give way.
 * `want`, moved into the frame, when not even the first can be kept clear.
 */
export function placeClear(want: Point, size: Size, frame: Area, areas: Area[], gap = 8): Point {
  // A box larger than the frame starts at the frame's corner
  const inFrame = (at: Point): Point => ({
    left: Math.max(frame.left, Math.min(at.left, frame.right - size.width)),
    top: Math.max(frame.top, Math.min(at.top, frame.bottom - size.height)),
  })
  const home = inFrame(want)
  for (let count = areas.length; count > 0; count--) {
    const kept = areas.slice(0, count)
    const clear = (at: Point) => kept.every((area) => apart(at, size, area, gap))
    if (clear(home)) return home
    // The nearest clear place is against a side of an area, in home's row or
    // column or in a corner between two sides: one of these columns and rows
    const lefts = [home.left, ...kept.flatMap((area) => [area.right + gap, area.left - gap - size.width])]
    const tops = [home.top, ...kept.flatMap((area) => [area.bottom + gap, area.top - gap - size.height])]
    let best: Point | null = null
    let least = Infinity
    for (const left of lefts) {
      for (const top of tops) {
        const at = inFrame({ left, top })
        if (!clear(at)) continue
        const move = Math.hypot(at.left - home.left, at.top - home.top)
        if (move < least) {
          least = move
          best = at
        }
      }
    }
    if (best) return best
  }
  return home
}
