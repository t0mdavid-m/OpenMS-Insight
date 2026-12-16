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
 * The drawn peaks of each group. A peak claimed by an earlier group stays
 * with it; a group without any drawn peak is left out.
 */
export function matchPeakGroups(groups: PeakGroup[], mzs: number[], ppm = PEAK_GROUP_PPM): MatchedPeakGroup[] {
  const order = orderOf(mzs)
  const taken = new Set<number>()
  const matched: MatchedPeakGroup[] = []
  groups.forEach((group, index) => {
    const peaks: number[] = []
    const charges: (number | undefined)[] = []
    ;(group.mzs ?? []).forEach((mz, k) => {
      if (!Number.isFinite(mz)) return
      const peak = nearest(mzs, order, mz, ppm)
      if (peak === undefined || taken.has(peak)) return
      taken.add(peak)
      peaks.push(peak)
      charges.push(group.charges?.[k] ?? undefined)
    })
    if (peaks.length > 0) matched.push({ group, index, peaks, charges })
  })
  return matched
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
