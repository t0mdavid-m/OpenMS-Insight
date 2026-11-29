/**
 * What a user draws on a spectrum in the annotation editor, and how it is drawn.
 *
 * The Python side (openms_insight/core/annotations.py) keeps one document per
 * spectrum with named versions; a version holds only what the user changed
 * from the default annotation. Everything here is plain data and pure
 * functions, so the editor, the plot and the tests share it.
 */
import type { FragmentKind } from './fragmentIons'
import type { MatchedFragmentIon } from '@/types/component'

/** What a peak label can show, in the order given. */
export type LabelField = 'ion' | 'mass' | 'mz' | 'intensity' | 'charge' | 'text'

export const LABEL_FIELDS: { id: LabelField; name: string }[] = [
  { id: 'ion', name: 'Ion' },
  { id: 'mass', name: 'Mass' },
  { id: 'mz', name: 'm/z' },
  { id: 'charge', name: 'Charge' },
  { id: 'intensity', name: 'Intensity' },
  { id: 'text', name: 'Your text' },
]

export interface LabelFormat {
  fields: LabelField[]
  decimals: number
  /** Between the fields: a line break or inline text */
  separator: 'newline' | ' ' | ' · ' | ', '
  /** "Da" after masses */
  units: boolean
}

export interface AnnotationLabel {
  id: string
  /** x of the peak labelled (a mass, or an m/z in a raw spectrum) */
  mass: number
  tol_ppm: number
  /** Your text (the "text" field) */
  text: string
  color?: string
  size?: number
  bold?: boolean
  /** Offset of the text from the peak, in pixels (Plotly ax/ay) */
  dx: number
  dy: number
  /** A line from the text to the peak */
  leader?: boolean
  /** A template of its own instead of the version's */
  format?: LabelFormat
  /** The axis the label sits on (default 'mass') */
  axis?: 'mass' | 'mz'
}

export interface FragmentMarkOptions {
  show: boolean
  labels: boolean
  size: number
}

export interface InsetOptions {
  show: boolean
  /** Top left corner, as a share of the plot area from its top left */
  x: number
  y: number
  /** Width as a share of the plot area */
  width: number
  residues_per_row: number
  font: number
  style: 'plain' | 'boxes'
  show_mods: boolean
}

/** A fragment ion the user assigned to a peak by hand. */
export interface AddedFragment {
  id: string
  /** e.g. 'b12' or 'y7-H2O' */
  name: string
  kind: FragmentKind
  /** The mass (axis 'mass') or m/z (axis 'mz') of the peak */
  x: number
  axis: 'mass' | 'mz'
  /** Charge of a fragment on a raw peak */
  charge?: number
}

/** How the user changed the fragment ions the sequence view matched. */
export interface FragmentEdits {
  /** Ion types not shown, e.g. ['a', 'z+1'] */
  hidden_types?: string[]
  /** Ions not shown, by name */
  hidden?: string[]
  /** New names of ions, by their matched name */
  renamed?: Record<string, string>
  added?: AddedFragment[]
}

export interface AnnotationVersion {
  labels?: AnnotationLabel[]
  fragment_colors?: Partial<Record<FragmentKind, string>>
  fragment_marks?: Partial<FragmentMarkOptions>
  inset?: Partial<InsetOptions>
  view?: { x?: [number, number] | null; y?: [number, number] | null }
  label_format?: Partial<LabelFormat>
  fragment_edits?: FragmentEdits
  created?: string
  updated?: string
}

export interface AnnotationDocument {
  schema: number
  spectrum: string
  revision: number
  active: string | null
  versions: Record<string, AnnotationVersion>
  /** The browser tab that wrote last */
  client?: string | null
}

export const DEFAULT_VERSION_NAME = 'Annotation 1'

export const DEFAULT_MARKS: FragmentMarkOptions = { show: true, labels: true, size: 11 }

export const DEFAULT_INSET: InsetOptions = {
  show: true,
  x: 0.6,
  y: 0.04,
  width: 0.38,
  residues_per_row: 25,
  font: 12,
  style: 'plain',
  show_mods: true,
}

export function defaultLabelFormat(rawPeaks: boolean): LabelFormat {
  return {
    fields: rawPeaks ? ['ion', 'mz', 'charge', 'text'] : ['ion', 'mass', 'text'],
    decimals: 2,
    separator: 'newline',
    units: true,
  }
}

export function emptyDocument(spectrum: string): AnnotationDocument {
  return { schema: 1, spectrum, revision: 0, active: null, versions: {} }
}

export function labelFormatOf(version: AnnotationVersion, rawPeaks: boolean, label?: AnnotationLabel): LabelFormat {
  return { ...defaultLabelFormat(rawPeaks), ...(version.label_format || {}), ...(label?.format || {}) }
}

export function marksOf(version: AnnotationVersion): FragmentMarkOptions {
  return { ...DEFAULT_MARKS, ...(version.fragment_marks || {}) }
}

export function insetOf(version: AnnotationVersion): InsetOptions {
  return { ...DEFAULT_INSET, ...(version.inset || {}) }
}

/** What is known about a labelled peak. */
export interface PeakContext {
  ion?: string
  mass?: number
  mz?: number
  intensity?: number
  /** One charge (a raw peak) or the charges of a mass */
  charges?: number[]
}

function chargeText(charges: number[] | undefined): string {
  if (!charges || charges.length === 0) return ''
  const lo = Math.min(...charges)
  const hi = Math.max(...charges)
  return lo === hi ? `${lo}+` : `${lo}–${hi}+`
}

function escapeText(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
}

/** The text of a label, as Plotly annotation text (HTML-like). */
export function formatLabel(label: Pick<AnnotationLabel, 'text'>, peak: PeakContext, format: LabelFormat): string {
  const d = Math.max(0, Math.min(6, Math.round(format.decimals)))
  const parts: string[] = []
  for (const field of format.fields) {
    let part = ''
    if (field === 'ion') part = peak.ion ? escapeText(peak.ion) : ''
    else if (field === 'mass' && peak.mass !== undefined) part = `${peak.mass.toFixed(d)}${format.units ? ' Da' : ''}`
    else if (field === 'mz' && peak.mz !== undefined) part = `${format.units ? 'm/z ' : ''}${peak.mz.toFixed(d)}`
    else if (field === 'charge') part = chargeText(peak.charges)
    else if (field === 'intensity' && peak.intensity !== undefined) part = peak.intensity.toExponential(2)
    else if (field === 'text') part = escapeText(label.text || '')
    if (part) parts.push(part)
  }
  return parts.join(format.separator === 'newline' ? '<br>' : format.separator)
}

/** Index of the value of `xs` within `tolPpm` of `x` (nearest), or -1. */
export function peakAt(xs: number[], x: number, tolPpm: number): number {
  let best = -1
  let bestDistance = Infinity
  const tolerance = Math.max((Math.abs(x) * tolPpm) / 1e6, 1e-6)
  for (let i = 0; i < xs.length; i++) {
    const distance = Math.abs(xs[i] - x)
    if (distance <= tolerance && distance < bestDistance) {
      best = i
      bestDistance = distance
    }
  }
  return best
}

export function newLabelId(): string {
  return `l${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`
}

/** A residue of a proteoform and whether it carries a modification. */
export interface Residue {
  letter: string
  mod?: string
}

/** Residues of a ProForma string (modifications in brackets go with the residue before). */
export function residuesOf(proforma: string | undefined, sequence: string | undefined): Residue[] {
  const text = proforma || sequence || ''
  const residues: Residue[] = []
  let i = 0
  let pendingMod: string | undefined
  while (i < text.length) {
    const ch = text[i]
    if (ch === '[' || ch === '(') {
      const close = text.indexOf(ch === '[' ? ']' : ')', i)
      const mod = text.slice(i + 1, close < 0 ? text.length : close)
      if (residues.length > 0) residues[residues.length - 1].mod = mod
      else pendingMod = mod
      i = close < 0 ? text.length : close + 1
      continue
    }
    if (/[A-Z]/.test(ch)) {
      residues.push({ letter: ch, mod: pendingMod })
      pendingMod = undefined
    }
    i++
  }
  // A ProForma without letters (unexpected): fall back to the plain sequence
  if (residues.length === 0 && sequence) return [...sequence].filter((c) => /[A-Z]/.test(c)).map((letter) => ({ letter }))
  return residues
}

/** Cleavage sites (after residue k, 1-based) the N- and C-terminal ions explain. */
export function cleavages(fragments: MatchedFragmentIon[], length: number): { n: Set<number>; c: Set<number> } {
  const n = new Set<number>()
  const c = new Set<number>()
  for (const fragment of fragments) {
    const match = /(\d+)/.exec(fragment.name)
    if (!match) continue
    const k = Number(match[1])
    if (!(k > 0 && k < length)) continue
    if (fragment.kind === 'N') n.add(k)
    else if (fragment.kind === 'C') c.add(length - k)
  }
  return { n, c }
}

export interface InsetDrawing {
  shapes: Partial<Plotly.Shape>[]
  annotations: Partial<Plotly.Annotations>[]
}

/**
 * The sequence with its cleavage marks, drawn in paper coordinates of the plot
 * area: the residues in rows, an N-terminal ion as a tick below the gap with a
 * hook to the left, a C-terminal ion as a tick above with a hook to the right.
 */
export function sequenceInset(
  residues: Residue[],
  fragments: MatchedFragmentIon[],
  options: InsetOptions,
  colors: Record<FragmentKind, string>,
  plot: { width: number; height: number },
  theme: { text: string; background: string; modColor: string },
): InsetDrawing {
  const shapes: Partial<Plotly.Shape>[] = []
  const annotations: Partial<Plotly.Annotations>[] = []
  const length = residues.length
  if (!options.show || length === 0 || plot.width <= 0 || plot.height <= 0) return { shapes, annotations }
  const perRow = Math.max(5, Math.round(options.residues_per_row))
  const rows = Math.ceil(length / perRow)
  const cellW = options.width / perRow
  const cellHpx = options.font * 2
  const cellH = cellHpx / plot.height
  const pad = 6 / plot.height
  const top = 1 - options.y
  const left = options.x
  const boxHeight = rows * cellH + 2 * pad + 16 / plot.height
  const { n, c } = cleavages(fragments, length)
  // Frame behind the inset, so peaks do not show through
  shapes.push({
    type: 'rect',
    xref: 'paper',
    yref: 'paper',
    x0: left - 0.006,
    x1: left + options.width + 0.006,
    y0: top - boxHeight,
    y1: top,
    fillcolor: theme.background,
    opacity: 0.92,
    line: { color: 'rgba(128,128,128,0.45)', width: 1 },
    layer: 'above',
  })
  annotations.push({
    xref: 'paper',
    yref: 'paper',
    x: left,
    y: top - 2 / plot.height,
    xanchor: 'left',
    yanchor: 'top',
    showarrow: false,
    text: `${n.size} N-terminal, ${c.size} C-terminal cleavages of ${Math.max(length - 1, 0)}`,
    font: { size: Math.max(9, options.font - 3), color: theme.text },
  })
  const firstRowTop = top - 16 / plot.height - pad
  residues.forEach((residue, index) => {
    const row = Math.floor(index / perRow)
    const col = index % perRow
    const x0 = left + col * cellW
    const yMid = firstRowTop - row * cellH - cellH / 2
    if (options.style === 'boxes') {
      shapes.push({
        type: 'rect',
        xref: 'paper',
        yref: 'paper',
        x0: x0 + cellW * 0.08,
        x1: x0 + cellW * 0.92,
        y0: yMid - cellH * 0.28,
        y1: yMid + cellH * 0.28,
        fillcolor: 'rgba(128,128,128,0.12)',
        line: { width: 0 },
        layer: 'above',
      })
    }
    const modified = options.show_mods && !!residue.mod
    annotations.push({
      xref: 'paper',
      yref: 'paper',
      x: x0 + cellW / 2,
      y: yMid,
      xanchor: 'center',
      yanchor: 'middle',
      showarrow: false,
      text: modified ? `<b>${residue.letter}</b>` : residue.letter,
      hovertext: modified ? `${residue.letter}${index + 1}: ${residue.mod}` : undefined,
      font: { size: options.font, color: modified ? theme.modColor : theme.text, family: 'monospace' },
    })
  })
  const tick = (k: number, kind: 'N' | 'C') => {
    // The gap after residue k (1-based); at a row end it is drawn at the right edge
    const index = k - 1
    const row = Math.floor(index / perRow)
    const col = index % perRow
    const x = left + (col + 1) * cellW
    const yMid = firstRowTop - row * cellH - cellH / 2
    const half = cellH * 0.45
    const hook = cellW * 0.35
    const color = colors[kind]
    const line = { color, width: 1.6 }
    const y1 = kind === 'N' ? yMid - half : yMid + half
    shapes.push({ type: 'line', xref: 'paper', yref: 'paper', x0: x, x1: x, y0: yMid, y1, line, layer: 'above' })
    shapes.push({
      type: 'line',
      xref: 'paper',
      yref: 'paper',
      x0: x,
      x1: kind === 'N' ? x - hook : x + hook,
      y0: y1,
      y1,
      line,
      layer: 'above',
    })
  }
  n.forEach((k) => tick(k, 'N'))
  c.forEach((k) => tick(k, 'C'))
  return { shapes, annotations }
}

const PROTON_MASS = 1.007276

/** The ion type of a fragment name: its letters before the number ('y12' -> 'y'). */
export function ionTypeOf(name: string): string {
  const match = /^([A-Za-z]+)/.exec(name.trim())
  return match ? match[1] : name
}

/** Kind of an ion type: a, b, c are N-terminal, x, y, z C-terminal, others internal. */
export function kindOfType(type: string): FragmentKind {
  const letter = type.trim().charAt(0).toLowerCase()
  if ('abc'.includes(letter) && letter) return 'N'
  if ('xyz'.includes(letter) && letter) return 'C'
  return 'I'
}

export function newFragmentId(): string {
  return `f${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`
}

/**
 * The fragment ions shown: the matched ones without the hidden types and ions,
 * renamed, and those the user added, placed on the masses of the spectrum (an
 * added ion on a mass marks it when one lies within 10 ppm).
 */
export function editFragments(
  fragments: MatchedFragmentIon[],
  edits: FragmentEdits | undefined,
  masses: number[],
): MatchedFragmentIon[] {
  if (!edits) return fragments
  const hiddenTypes = new Set(edits.hidden_types || [])
  const hidden = new Set(edits.hidden || [])
  const renamed = edits.renamed || {}
  const shown: MatchedFragmentIon[] = []
  for (const fragment of fragments) {
    if (hiddenTypes.has(fragment.ion || ionTypeOf(fragment.name)) || hidden.has(fragment.name)) continue
    const name = renamed[fragment.name]
    shown.push(name ? { ...fragment, name } : fragment)
  }
  for (const added of edits.added || []) {
    if (!added.name || !Number.isFinite(added.x)) continue
    const ion = ionTypeOf(added.name)
    if (added.axis === 'mz') {
      const charge = Math.max(1, Math.round(added.charge || 1))
      shown.push({
        name: added.name,
        ion,
        kind: added.kind,
        mass: (added.x - PROTON_MASS) * charge,
        massIndex: null,
        charge,
        mz: added.x,
      })
    } else {
      const index = peakAt(masses, added.x, 10)
      shown.push({ name: added.name, ion, kind: added.kind, mass: added.x, massIndex: index >= 0 ? index : null })
    }
  }
  return shown
}
