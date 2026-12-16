/**
 * Groups of raw peaks drawn in one colour (set_peak_groups): the charge
 * states of one mass, with a label and an optional picture above them.
 */
import type { PeakGroup } from '@/types/component'

/** A group peak is the drawn peak nearest to its m/z within this many ppm. */
export const PEAK_GROUP_PPM = 10

export interface MatchedPeakGroup {
  group: PeakGroup
  /** Index of the group in the list given */
  index: number
  /** Drawn peaks of the group (indices into the peak arrays) */
  peaks: number[]
  /** Charge of each of those peaks, when given */
  charges: (number | undefined)[]
  /** Whether each of those peaks is not one of an earlier group too */
  own: boolean[]
  /** Drawn peak of the group's anchorMz, when it has one */
  anchor?: number
}

/** Indices of the values, ordered by value. */
function orderOf(values: number[]): number[] {
  return values
    .map((_, i) => i)
    .filter((i) => Number.isFinite(values[i]))
    .sort((a, b) => values[a] - values[b])
}

/** Index of the value nearest to `target` within `ppm`, or undefined. */
function nearest(values: number[], order: number[], target: number, ppm: number): number | undefined {
  let lo = 0
  let hi = order.length
  while (lo < hi) {
    const mid = (lo + hi) >> 1
    if (values[order[mid]] < target) lo = mid + 1
    else hi = mid
  }
  let best: number | undefined
  let bestDistance = Infinity
  for (const k of [lo - 1, lo]) {
    if (k < 0 || k >= order.length) continue
    const distance = Math.abs(values[order[k]] - target)
    if (distance < bestDistance) {
      best = order[k]
      bestDistance = distance
    }
  }
  return best !== undefined && bestDistance <= (Math.abs(target) * ppm) / 1e6 ? best : undefined
}

/**
 * The drawn peaks of each group. Groups may share peaks: `own` says which
 * peaks no earlier group has. A group without any drawn peak is left out.
 */
export function matchPeakGroups(groups: PeakGroup[], mzs: number[], ppm = PEAK_GROUP_PPM): MatchedPeakGroup[] {
  const order = orderOf(mzs)
  const taken = new Set<number>()
  const matched: MatchedPeakGroup[] = []
  groups.forEach((group, index) => {
    const peaks: number[] = []
    const charges: (number | undefined)[] = []
    const own: boolean[] = []
    ;(group.mzs ?? []).forEach((mz, k) => {
      if (!Number.isFinite(mz)) return
      const peak = nearest(mzs, order, mz, ppm)
      if (peak === undefined || peaks.includes(peak)) return
      peaks.push(peak)
      charges.push(group.charges?.[k] ?? undefined)
      own.push(!taken.has(peak))
    })
    if (peaks.length === 0) return
    peaks.forEach((peak) => taken.add(peak))
    const anchorMz = group.anchorMz
    const anchorPeak = typeof anchorMz === 'number' ? nearest(mzs, order, anchorMz, ppm) : undefined
    matched.push({
      group,
      index,
      peaks,
      charges,
      own,
      anchor: anchorPeak !== undefined && peaks.includes(anchorPeak) ? anchorPeak : undefined,
    })
  })
  return matched
}

/** The value a click on the group writes: its id, else its position. */
export function peakGroupId(matched: MatchedPeakGroup): string | number {
  const id = matched.group.id
  return id === undefined || id === null ? matched.index : id
}

/**
 * The group a click on `peak` selects: the next group holding the peak after
 * the selected one, so repeated clicks on a shared peak step through its
 * groups; null after the last one (the selection is cleared).
 */
export function groupAtPeak(
  groups: MatchedPeakGroup[],
  peak: number,
  selected: string | number | null | undefined,
): MatchedPeakGroup | null | undefined {
  const holding = groups.filter((matched) => matched.peaks.includes(peak))
  if (holding.length === 0) return undefined
  const current = holding.findIndex((matched) => peakGroupId(matched) === selected)
  if (current < 0) return holding[0]
  return current + 1 < holding.length ? holding[current + 1] : null
}

/** A label box in pixels: centred on x, from bottom up to bottom + height. */
export interface LabelBox {
  x: number
  bottom: number
  width: number
  height: number
}

/**
 * Lifts each box, in the order given, above every box placed before it that
 * it would overlap. Returns each box's bottom, or undefined for a box whose top
 * would pass `top`.
 */
export function stackLabels(boxes: LabelBox[], top: number, gap = 2): (number | undefined)[] {
  const placed: { x: number; width: number; bottom: number; top: number }[] = []
  return boxes.map((box) => {
    let bottom = box.bottom
    let moved = true
    while (moved) {
      moved = false
      for (const other of placed) {
        const apart = Math.abs(other.x - box.x) >= (other.width + box.width) / 2
        if (apart || bottom >= other.top + gap || bottom + box.height + gap <= other.bottom) continue
        bottom = other.top + gap
        moved = true
      }
    }
    if (bottom + box.height > top) return undefined
    placed.push({ x: box.x, width: box.width, bottom, top: bottom + box.height })
    return bottom
  })
}

/**
 * Labels that fit: from the most intense down, a label is kept when it is at
 * least `spacing(label)` pixels from every one kept before it.
 */
export function spacedLabels<T extends { x: number; y: number }>(
  labels: T[],
  pixelsPerX: number,
  spacing: (label: T) => number,
): T[] {
  const kept: T[] = []
  for (const label of [...labels].sort((a, b) => b.y - a.y)) {
    const width = spacing(label)
    if (kept.every((other) => Math.abs(other.x - label.x) * pixelsPerX >= (width + spacing(other)) / 2)) {
      kept.push(label)
    }
  }
  return kept
}
