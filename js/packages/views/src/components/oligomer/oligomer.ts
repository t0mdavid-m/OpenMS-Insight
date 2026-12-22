/** Types and text helpers of the oligomer table. */

export interface OligomerFit {
  label: string
  mass: number
  error: number
}

export interface ChargeState {
  z: number
  mz: number
  /** Intensity of the peak found at this m/z, null: expected, not found */
  found: number | null
  /** 'own': the row's charge, 'shared': a smaller unit has it too, else another state of the composition */
  role: 'own' | 'shared' | 'state' | string
}

export interface OligomerSpectrum {
  low: number
  high: number
  top: number
  peaks: [number, number][]
  states: ChargeState[]
}

export interface StructureChip {
  id: string
  label: string
  kind?: string
  title?: string
}

export interface OligomerRow {
  group?: string
  copies: [string, number, string][]
  charge?: number | null
  chance?: number | null
  inside?: boolean
  in_window?: boolean
  window_charge?: number | null
  mz?: number | null
  shifted?: number | null
  delta?: number | null
  fits?: OligomerFit[] | null
  pick?: number
  spectrum?: OligomerSpectrum | null
  chips?: StructureChip[]
}

export interface OligomerData {
  headline?: string
  headline_color?: string | null
  caption?: string | null
  window?: { low?: number | null; high?: number | null; peak?: number | null } | null
  has_ms1?: boolean
  selected?: [number, string] | null
  rows?: OligomerRow[]
}

export function signed(v: number): string {
  return (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(1)
}

export function fmt(v: number | null | undefined, digits: number): string {
  return v == null ? '—' : Number(v).toFixed(digits)
}

export function chanceText(c: number): string {
  if (c === 0) return '<0.001'
  if (c < 0.001) return c.toExponential(0)
  if (c < 0.1) return c.toPrecision(2)
  return c.toFixed(2)
}

export function compositionText(copies: [string, number, string][]): string {
  return copies.map((c) => `${c[1]} ${c[0]}`).join(' + ')
}

/** Above this many subunits a composition is drawn as a shape of dots: a
 * pair, a triangle, a square, then a ring. */
export const RING_FROM = 1

/** The subunits of a composition as dots on a ring in a square of `size`
 * pixels, coloured by protein, starting at the top and going clockwise. */
export function ringUnits(
  copies: [string, number, string][],
  size: number,
): { x: number; y: number; r: number; color: string }[] {
  const colors = copies.flatMap((c) => Array(Math.max(0, c[1])).fill(c[2]) as string[])
  const n = colors.length
  const centre = size / 2
  const r = Math.max(1.2, Math.min(3.5, (Math.PI * (centre - 4)) / n - 0.4))
  // a few subunits sit close together: a pair, a triangle, a square
  const ring = n === 1 ? 0 : Math.min(centre - r - 1, (r * 1.15) / Math.sin(Math.PI / n))
  // a pair lies flat and four make a square; otherwise the first one is at the top
  const start = -Math.PI / 2 + ({ 2: Math.PI / 2, 4: Math.PI / 4 }[n] ?? 0)
  return colors.map((color, i) => {
    const a = (2 * Math.PI * i) / n + start
    return { x: +(centre + ring * Math.cos(a)).toFixed(2), y: +(centre + ring * Math.sin(a)).toFixed(2), r, color }
  })
}

/** The m/z of a composition with the fit `pick` of its offset (null: none picked). */
export function shiftedMz(row: OligomerRow, pick: number): number | null {
  const fit = pick >= 0 ? row.fits?.[pick] : undefined
  const z = row.window_charge ?? row.charge
  return fit && row.mz != null && z ? row.mz + fit.mass / z : null
}

/** How far a composition outside the window is from it at best, bare or with any adduct (null: one of them is inside). */
export function windowGap(
  row: OligomerRow,
  low: number,
  high: number,
): { mz: number; da: number; side: 'below' | 'above' } | null {
  const z = row.window_charge ?? row.charge
  if (row.mz == null || !z) return null
  let best: { mz: number; side: 'below' | 'above' } | null = null
  const candidates = [row.mz, ...(row.fits ?? []).map((f) => row.mz! + f.mass / z)]
  for (const mz of candidates) {
    if (mz >= low && mz <= high) return null
    const gap = mz < low ? { mz: low - mz, side: 'below' as const } : { mz: mz - high, side: 'above' as const }
    if (best == null || gap.mz < best.mz) best = gap
  }
  return best && { mz: best.mz, da: best.mz * z, side: best.side }
}
