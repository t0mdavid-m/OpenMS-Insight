/**
 * Custom Tabulator formatters for statistical and scientific data display.
 *
 * These formatters extend Tabulator's built-in formatters with support for:
 * - Scientific notation (exponential format)
 * - Signed numbers (explicit +/- prefix)
 * - Badge/pill display for categorical values
 * - Fixed decimals with placeholder text for sentinel values
 */

import type { CellComponent } from 'tabulator-tables'

/**
 * Base type for formatter parameters.
 * Tabulator doesn't export FormatterParams, so we define our own base.
 */
export interface BaseFormatterParams {
  [key: string]: unknown
}

/**
 * Parameters for the scientific notation formatter.
 */
export interface ScientificFormatterParams extends BaseFormatterParams {
  /** Number of significant digits (default: 3) */
  precision?: number
}

/**
 * Parameters for the signed number formatter.
 */
export interface SignedFormatterParams extends BaseFormatterParams {
  /** Number of decimal places (default: 3) */
  precision?: number
  /** Whether to show sign for positive numbers (default: true) */
  showPositive?: boolean
}

/**
 * Parameters for the badge formatter.
 */
export interface BadgeFormatterParams extends BaseFormatterParams {
  /** Map of value -> color for badges */
  colorMap?: Record<string, string>
  /** Default color if value not in colorMap (default: #888) */
  defaultColor?: string
  /** Text color (default: white) */
  textColor?: string
}

/**
 * Parameters for the fixed-decimals formatter.
 */
export interface FixedFormatterParams extends BaseFormatterParams {
  /** Number of decimal places (default: 4) */
  precision?: number
  /**
   * Only round values whose plain string form is longer than this many
   * characters, so short values such as "12.5" are shown as they are
   * (default: 0, always round)
   */
  minLength?: number
  /** Text shown instead of a value, keyed by the value as a string (e.g. {"-1": "-"}) */
  placeholders?: Record<string, string>
}

/**
 * Parameters for the row bar formatter (Table `row_bars`).
 */
export interface RowBarFormatterParams extends BaseFormatterParams {
  /** The columns of the group; bars are scaled to their largest value in the row */
  fields?: string[]
  /** Bar colour (CSS) */
  color?: string
  /** Draw the bar faint (e.g. a reference channel) */
  faint?: boolean
  /** Show the number beside the bar (default: true) */
  values?: boolean
}

/**
 * Type for custom formatter functions.
 * Matches Tabulator's formatter signature.
 */
export type CustomFormatterFunction = (
  cell: CellComponent,
  params: BaseFormatterParams,
  onRendered?: (callback: () => void) => void
) => string | HTMLElement

/**
 * Format a number in scientific (exponential) notation.
 *
 * Example: 0.0000123 -> "1.23e-05"
 *
 * @param cell - Tabulator cell component
 * @param params - Formatter parameters
 * @param params.precision - Number of significant digits (default: 3)
 */
export function scientificFormatter(
  cell: CellComponent,
  params: ScientificFormatterParams
): string {
  const value = cell.getValue()

  if (value === null || value === undefined || value === '') {
    return ''
  }

  const num = Number(value)
  if (isNaN(num)) {
    // Missing values arrive as NaN
    return String(value) === 'NaN' ? '' : String(value)
  }

  const precision = params.precision ?? 3
  // toExponential takes digits after decimal, so precision-1
  return num.toExponential(Math.max(0, precision - 1))
}

/**
 * Format a number with explicit sign prefix.
 *
 * Example: 1.234 -> "+1.234", -1.234 -> "-1.234"
 *
 * @param cell - Tabulator cell component
 * @param params - Formatter parameters
 * @param params.precision - Number of decimal places (default: 3)
 * @param params.showPositive - Show + for positive numbers (default: true)
 */
export function signedFormatter(
  cell: CellComponent,
  params: SignedFormatterParams
): string {
  const value = cell.getValue()

  if (value === null || value === undefined || value === '') {
    return ''
  }

  const num = Number(value)
  if (isNaN(num)) {
    // Missing values arrive as NaN
    return String(value) === 'NaN' ? '' : String(value)
  }

  const precision = params.precision ?? 3
  const showPositive = params.showPositive !== false

  const formatted = num.toFixed(precision)

  if (num > 0 && showPositive) {
    return '+' + formatted
  }

  return formatted
}

/**
 * Format a value as a colored badge/pill.
 *
 * Useful for categorical data like significance status.
 *
 * Example: "Up-regulated" -> <span class="badge" style="background:#E74C3C">Up-regulated</span>
 *
 * @param cell - Tabulator cell component
 * @param params - Formatter parameters
 * @param params.colorMap - Map of value -> color
 * @param params.defaultColor - Fallback color (default: #888)
 * @param params.textColor - Text color (default: white)
 */
export function badgeFormatter(
  cell: CellComponent,
  params: BadgeFormatterParams
): string {
  const value = cell.getValue()

  if (value === null || value === undefined || value === '') {
    return ''
  }

  const stringValue = String(value)
  const colorMap = params.colorMap || {}
  const defaultColor = params.defaultColor || '#888888'
  const textColor = params.textColor || 'white'

  const backgroundColor = colorMap[stringValue] || defaultColor

  return `<span style="
    display: inline-block;
    padding: 2px 8px;
    border-radius: 12px;
    background-color: ${backgroundColor};
    color: ${textColor};
    font-size: 12px;
    font-weight: 500;
    line-height: 1.4;
  ">${stringValue}</span>`
}

/**
 * Format a number with a fixed number of decimals.
 *
 * Example (precision 4, minLength 4): 1234.56789 -> "1234.5679", 12.5 -> "12.5"
 * Example (placeholders {"-1": "-"}): -1 -> "-"
 *
 * @param cell - Tabulator cell component
 * @param params - Formatter parameters
 */
export function fixedFormatter(cell: CellComponent, params: FixedFormatterParams): string {
  const value = cell.getValue()

  if (value === null || value === undefined || value === '') {
    return ''
  }

  const placeholders = params?.placeholders
  if (placeholders && String(value) in placeholders) {
    return placeholders[String(value)]
  }

  const num = Number(value)
  if (isNaN(num)) {
    // Missing values arrive as NaN
    return String(value) === 'NaN' ? '' : String(value)
  }

  const minLength = params?.minLength ?? 0
  if (String(value).length <= minLength) {
    return String(value)
  }
  return num.toFixed(params?.precision ?? 4)
}

/** A finite number, or null for a missing or non-numeric value. */
function finiteNumber(value: unknown): number | null {
  if (value === null || value === undefined || value === '' || typeof value === 'boolean') {
    return null
  }
  const num = Number(value)
  return Number.isFinite(num) ? num : null
}

/** A short form of a quantity: 4 significant digits, exponential when large or small. */
export function formatBarValue(num: number): string {
  const abs = Math.abs(num)
  if (abs !== 0 && (abs >= 1e5 || abs < 1e-3)) {
    return num.toExponential(2)
  }
  return String(Number(num.toPrecision(4)))
}

/** Keep a colour from closing the style attribute it is written into. */
function safeColor(color: string | undefined): string {
  const cleaned = (color || '').replace(/["'<>;{}]/g, '').trim()
  return cleaned || 'rgb(var(--v-theme-primary, 49, 87, 233))'
}

/** Height of the bar in percent of the largest value of its group in the row. */
export function rowBarFraction(
  data: Record<string, unknown>,
  field: string,
  fields: string[]
): number {
  const value = finiteNumber(data[field])
  if (value === null || value <= 0) return 0
  let max = 0
  for (const name of fields.length ? fields : [field]) {
    const other = finiteNumber(data[name])
    if (other !== null && other > max) max = other
  }
  return max > 0 ? Math.min(1, value / max) : 0
}

/**
 * Draw a value as a vertical bar scaled to the largest value of its group
 * (`fields`) in the same row, with the number beside it unless
 * `values` is false. The exact value is in the tooltip.
 */
export function rowBarFormatter(cell: CellComponent, params: RowBarFormatterParams): string {
  const raw = cell.getValue()
  const value = finiteNumber(raw)
  const data = (cell.getRow().getData() || {}) as Record<string, unknown>
  const field = cell.getField()
  const fraction = rowBarFraction(data, field, params.fields || [])
  const showValues = params.values !== false
  const text = value === null ? '' : formatBarValue(value)
  const tooltip = value === null ? 'No value' : String(value)
  const color = safeColor(params.color)
  const opacity = params.faint ? 0.35 : 1
  const height = showValues ? 16 : 20
  const width = showValues ? 8 : 12
  const bar = `<span style="display:inline-block;position:relative;flex:none;width:${width}px;height:${height}px;` +
    `border-radius:2px;background:rgba(127,127,127,0.15);vertical-align:middle;">` +
    (fraction > 0
      ? `<span style="position:absolute;left:0;right:0;bottom:0;height:${(fraction * 100).toFixed(1)}%;` +
        `min-height:1px;border-radius:2px;background:${color};opacity:${opacity};"></span>`
      : '') +
    '</span>'
  const label = showValues ? `<span>${text}</span>` : ''
  return `<span class="insight-row-bar" title="${tooltip}" style="display:inline-flex;align-items:center;` +
    `gap:6px;justify-content:${showValues ? 'flex-end' : 'center'};width:100%;">${label}${bar}</span>`
}

/**
 * Map of custom formatter names to their implementations.
 * Use this to resolve string formatter names from Python column definitions.
 */
export const customFormatters: Record<string, CustomFormatterFunction> = {
  scientific: scientificFormatter,
  signed: signedFormatter,
  badge: badgeFormatter,
  fixed: fixedFormatter,
  rowBar: rowBarFormatter as CustomFormatterFunction,
}

/**
 * Check if a formatter name is a custom formatter.
 */
export function isCustomFormatter(formatterName: string): boolean {
  return formatterName in customFormatters
}

/**
 * Get a custom formatter by name.
 * Returns undefined if not a custom formatter.
 */
export function getCustomFormatter(
  formatterName: string
): CustomFormatterFunction | undefined {
  return customFormatters[formatterName]
}
