import type { StepperArgs } from '@/utils/stepper'
/**
 * Type definitions for component configuration and data structures.
 */

import type { ColumnDefinition, Options as TabulatorOptions } from 'tabulator-tables'
import type { FragmentSettings } from './protein-sequence-data'

/**
 * Base component arguments shared by all components.
 */
export interface BaseComponentArgs {
  componentType: string
  /**
   * Selecting several entries at once: identifier -> column. The identifier
   * holds the sorted distinct values of the column over the selected entries.
   */
  multiSelect?: Record<string, string>
  /**
   * State identifier the plot keeps its zoom under, {"x": [lo, hi], "y": [lo, hi]}
   * (see composables/useZoomState.ts). Without it the zoom stays in the browser.
   */
  zoomIdentifier?: string
  /** Previous / next buttons for one filter, shown by PlotToolbar (core/stepper.py). */
  stepper?: StepperArgs
  /** Tooltip of an info icon on the view, explaining it (the component's ``help``). */
  help?: string
  /** Settings in the plot toolbar's gear menu (core/settings.py). */
  toolbarSettings?: import('@/utils/settings').SettingArgs[]
  /** The view's key, title and linking identifiers, for the full screen panel (core/panel.py). */
  panel?: { key: string; title: string; identifiers: string[] }
}

/**
 * The measure tool of the 2D plots (see composables/useMeasure.ts).
 */
export interface MeasureArgs {
  /** Show the "Measure" button: click two points to measure their distance. */
  measure?: boolean
  /** Per-point tolerance in Da; a difference matches a residue within twice this. */
  measureTolerance?: number
  /** Extra named masses matched besides the standard amino-acid residues. */
  measureResidues?: Record<string, number>
}

/**
 * Your own peak labels on the spectrum views (see composables/usePeakLabels.ts).
 */
export interface PeakLabelArgs {
  /** Show the "Label peaks" button: click a peak to add a text label. */
  peakLabels?: boolean
}

/**
 * The image download of a view (see utils/imageExport.ts).
 */
export interface ImageExportArgs {
  /** Format of the download: set_image_format() or the component's image_format. */
  imageFormat?: 'svg' | 'png' | 'jpeg' | 'webp'
  /** File name (without extension) of the image download; the title if unset. */
  svgFilename?: string
}

/**
 * The tools shared by the stick spectra (LinePlot, MirrorPlot,
 * DeconvolvedSpectrum). Mirrors core/render_options.py.
 */
export interface SpectrumToolArgs {
  /** Start with the zoom pinned (kept when new data is plotted; composables/usePinZoom.ts). */
  keepZoom?: boolean
  /** How many of the most intense peaks in view "Label top peaks" labels (0: no button). */
  topPeakLabels?: number
  /** Start with the top peak labels shown. */
  showTopPeakLabels?: boolean
}

/**
 * Labelled vertical markers at x positions (core/x_markers.py, utils/xMarkers.ts).
 */
export interface XMarkerArgs {
  /** Labelled x markers sorted by x (x_markers). */
  xMarkers?: Array<{ x: number; label: string; color?: string }> | null
  /** Distance within which a marker takes a peak (x_marker_tolerance). */
  xMarkerTolerance?: number | null
}

/**
 * A shaded m/z window from the shared state (core/mz_window.py, utils/mzWindow.ts).
 */
export interface MzWindowArgs {
  /** State identifier of an x window to shade (a centre or [low, high]). */
  windowIdentifier?: string
  /** Half-width of the band around a stored centre. */
  windowTolerance?: number
}

/**
 * The copy-USI button (core/usi.py, utils/usi.ts).
 */
export interface UsiArgs {
  /** Universal Spectrum Identifier of the shown spectrum; {identifier} placeholders read the state. */
  usi?: string
}

/**
 * Interactivity mapping: identifier name -> column name
 */
export type InteractivityMapping = Record<string, string>

/**
 * Pagination state for server-side pagination.
 * Stored in StateManager via paginationIdentifier.
 */
export interface PaginationState {
  page: number
  page_size: number
  total_rows: number
  total_pages: number
  sort_column?: string
  sort_dir?: 'asc' | 'desc'
  toggles?: Record<string, boolean>
  /** On/off state of the filter presets, keyed by id */
  presets?: Record<string, boolean>
  /** The filter dialog's filters in force (sent only when there are any) */
  column_filters?: ColumnFilter[]
  /** The search in force (sent only when there is one) */
  search?: string
}

/** One condition of the filter dialog, as Python applies it. */
export interface ColumnFilter {
  field: string
  type: 'in' | '>=' | '<=' | 'regex' | string
  value: unknown
}

/** A numeric column offered in the filter dialog as a one-sided threshold. */
export interface NumericFilterConfig {
  op: '<=' | '>='
  suggestions?: Array<{ value: number; label?: string }>
  default?: number
}

/**
 * Column metadata for server-side filter dialogs.
 * Precomputed during preprocessing to avoid client-side data scanning.
 */
export interface ColumnMetadata {
  type: 'categorical' | 'numeric' | 'text'
  /** Unique values for categorical columns (max 100 values) */
  unique_values?: (string | number | boolean)[]
  /** Min value for numeric columns */
  min?: number
  /** Max value for numeric columns */
  max?: number
}

/**
 * Table component arguments.
 */
export interface TableComponentArgs extends BaseComponentArgs {
  componentType: 'TabulatorTable'
  columnDefinitions: ColumnDefinition[]
  tableIndexField?: string
  tableLayoutParam?: TabulatorOptions['layout']
  title?: string
  defaultRow?: number
  initialSort?: Array<{ column: string; dir: 'asc' | 'desc' }>
  goToFields?: string[]
  interactivity?: InteractivityMapping
  height?: number
  pagination?: boolean
  pageSize?: number
  /** State key for storing pagination state (page, sort, filters) */
  paginationIdentifier?: string
  /** Column metadata for filter dialogs (precomputed unique values, min/max) */
  columnMetadata?: Record<string, ColumnMetadata>
  /** Title-row checkboxes that restrict rows to a boolean column */
  toggleFilters?: Array<{ label: string; column: string; default: boolean; group_column?: string | null }>
  /** Ready-made filters at the top of the filter dialog (filter_presets) */
  filterPresets?: import('../components/filterPresets').FilterPreset[]
  /** Selections set (null clears) when a row click changes the selection */
  onSelect?: Record<string, unknown>
  /** Clicking the selected row again clears the interactivity selections */
  reclick?: 'unhighlight' | 'deselect'
  highlightDefaultRow?: boolean
  // Where a selected row is scrolled to (default 'center'); when set, a
  // clicked row that is cut off is scrolled there too
  scrollPosition?: 'top' | 'center' | 'bottom' | 'nearest'
  /** Fields hidden until the viewer turns them on in the column menu */
  hiddenColumns?: string[]
  /** New rows are sorted by initialSort again (client-side tables) */
  resetSort?: boolean
  /** Identifiers whose selection change sorts by initialSort again */
  resetSortOn?: string[]
  /** Without pagination, stay at the given height instead of shrinking to the rows */
  fillHeight?: boolean
  fillRow?: boolean
  rowOverview?: boolean
  rowOverviewTitle?: string
  /** A button per row and action, sending the row to Python */
  rowActions?: Array<{ id: string, icon: string, label?: string }>
  /** False hides the column menu */
  columnMenu?: boolean
  /** False turns off stepping through the rows with the arrow keys */
  keyboardNavigation?: boolean
  /** False leaves Ctrl+C / Cmd+C to the browser instead of copying the selected row */
  copyRow?: boolean
  collapseColumns?: boolean
  /** Place in a chain of tables: Enter goes one level down, Backspace up */
  level?: number
  /** State key the tables of one chain share for those moves */
  levelIdentifier?: string
  /** Offer Excel (.xlsx) next to CSV in the download menu (Python writes it) */
  excelExport?: boolean
  /** Show the toolbar search box */
  search?: boolean
  /** Columns the search box looks in */
  searchColumns?: string[]
  searchPlaceholder?: string
  /** Numeric columns offered as thresholds in the filter dialog */
  numericFilters?: Record<string, NumericFilterConfig>
}

/**
 * Line plot component arguments.
 */
export interface LinePlotComponentArgs
  extends BaseComponentArgs,
    MeasureArgs,
    PeakLabelArgs,
    ImageExportArgs,
    SpectrumToolArgs,
    XMarkerArgs,
    MzWindowArgs,
    UsiArgs {
  componentType: 'PlotlyLineplotUnified' | 'PlotlyLineplot'
  title: string
  xLabel?: string
  yLabel?: string
  styling?: LinePlotStyling
  config?: LinePlotConfig
  interactivity?: InteractivityMapping
  xColumn?: string // Column name for x-axis values
  yColumn?: string // Column name for y-axis values
  highlightColumn?: string // Column name for highlight mask (boolean)
  annotationColumn?: string // Column name for annotation text
  colorColumn?: string // Column name for a colour per highlighted peak
  height?: number // Component height in pixels
}

export interface LinePlotStyling {
  highlightColor?: string
  selectedColor?: string
  unhighlightedColor?: string
  highlightHiddenColor?: string
  annotationColors?: {
    massButton?: string
    selectedMassButton?: string
    sequenceArrow?: string
    selectedSequenceArrow?: string
    background?: string
    buttonHover?: string
  }
}

export interface LinePlotConfig {
  xPosScalingFactor?: number
  xPosScalingThreshold?: number
  enableManualZoom?: boolean
  showChargeLabels?: boolean
  minAnnotationWidth?: number
}

/**
 * Heatmap component arguments.
 */
export interface HeatmapComponentArgs extends BaseComponentArgs, MeasureArgs, ImageExportArgs {
  componentType: 'PlotlyHeatmap'
  /** The points can also be drawn in 3D (PeakMap) */
  view3d?: boolean
  /** The drawing shown first: '2d' (default) or '3d' */
  initialView?: '2d' | '3d'
  /** Label of the height axis in 3D (default: the intensity label) */
  zLabel?: string
  title?: string
  scrollZoom?: boolean
  xColumn: string
  yColumn: string
  intensityColumn: string
  xLabel?: string
  yLabel?: string
  colorscale?: string
  /** Reverse the colorscale direction (default: false) */
  reversescale?: boolean
  zoomIdentifier?: string
  interactivity?: InteractivityMapping
  height?: number
  /** Column for categorical coloring (if set, uses discrete colors instead of colorscale) */
  categoryColumn?: string
  /** Map of category values to colors (e.g., { "Control": "#FF0000", "Treatment": "#00FF00" }) */
  categoryColors?: Record<string, string>
  /** Use log10 transformation for intensity color mapping (default: true) */
  logScale?: boolean
  /** Custom label for the colorbar (default: "Intensity") */
  intensityLabel?: string
  /** Column whose text is shown above the intensity when hovering a point */
  hoverColumn?: string
  /** Label → column of further values the points can be colored by (toolbar "Color") */
  colorColumns?: Record<string, string>
  /** Column whose values are layers shown or hidden from the toolbar ("Layers") */
  layerColumn?: string
  /** False: the colorbar below the plot cannot be edited */
  colorbarEditor?: boolean
  /** Identifier → column; the points of each identifier's selected value are ringed */
  highlight?: Record<string, string>
  /** Selections a click sets besides `interactivity` (null clears one) */
  onSelect?: Record<string, unknown>
  /** Rectangles drawn over the points, set by Heatmap.set_boxes() */
  boxes?: {
    /** Identifier the id of a clicked box is written to */
    selection?: string | null
    /** Legend entry of the outlines */
    label?: string | null
    color?: string
    maxBoxes?: number
  }
}

/** One rectangle of Heatmap.set_boxes(), in data coordinates. */
export interface HeatmapBox {
  x0: number
  x1: number
  y0: number
  y1: number
  id?: unknown
}

/**
 * PCA plot component arguments.
 */
export interface PCAPlotComponentArgs extends BaseComponentArgs, MeasureArgs, ImageExportArgs {
  componentType: 'PlotlyPca'
  /** Column name for the x-axis principal component (e.g. "PC1") */
  xColumn: string
  /** Column name for the y-axis principal component (e.g. "PC2") */
  yColumn: string
  xLabel?: string
  yLabel?: string
  title?: string
  /** Column with the discrete group/condition label used for coloring */
  groupColumn?: string
  /** Map of group values to colors (e.g. { "Control": "#1f77b4", "Treated": "#d62728" }) */
  groupColors?: Record<string, string>
  /** Column with sample identifiers, shown in hover text */
  sampleIdColumn?: string
  /** Draw a 95% confidence ellipse per group (default: true; needs >=3 points/group) */
  showEllipses?: boolean
  interactivity?: InteractivityMapping
  height?: number
}

/**
 * PCA plot data format.
 * Each entry is a row with the PC columns, group column, sample id column,
 * and any additional columns needed for interactivity.
 */
export type PCAData = Record<string, unknown>

/**
 * SequenceView component arguments.
 */
export interface SequenceViewComponentArgs extends BaseComponentArgs, ImageExportArgs {
  componentType: 'SequenceView'
  title?: string
  height?: number
  /** If true (default), observed masses are neutral masses. If false, they are m/z values. */
  deconvolved?: boolean
  /** Max charge state to consider for fragment matching when deconvolved=false. */
  precursorCharge?: number
  /** Interactivity mapping: identifier name -> column name for click handling. */
  interactivity?: InteractivityMapping
}

/**
 * VolcanoPlot component arguments.
 */
export interface VolcanoPlotComponentArgs extends BaseComponentArgs, MeasureArgs, ImageExportArgs {
  componentType: 'PlotlyVolcano'
  /** Column name for log2 fold change (x-axis) */
  log2fcColumn: string
  /** Column name for -log10(p-value) (y-axis, pre-computed) */
  neglog10pColumn: string
  /** Column name for raw p-value (for hover display) */
  pvalueColumn: string
  /** Column name for point labels (hover and annotations) */
  labelColumn?: string
  title?: string
  xLabel?: string
  yLabel?: string
  /** Color for up-regulated points */
  upColor?: string
  /** Color for down-regulated points */
  downColor?: string
  /** Color for not significant points */
  nsColor?: string
  /** Show threshold lines on plot */
  showThresholdLines?: boolean
  /** Line style for thresholds ("dash", "solid", "dot") */
  thresholdLineStyle?: string
  /** Fold change threshold (|log2FC| >= fcThreshold is significant) */
  fcThreshold?: number
  /** P-value threshold (p < pThreshold is significant) */
  pThreshold?: number
  /** Max number of labels to show on significant points */
  maxLabels?: number
  interactivity?: InteractivityMapping
  /** Labels of the selection buttons: changed, up, down, clear */
  selectionPresets?: boolean
  presetLabels?: Record<string, string>
  height?: number
}

/**
 * Heatmap data format.
 * Each entry is a row with x, y, intensity, and any additional columns
 * needed for interactivity (e.g., scan_id, mass_idx).
 */
export type HeatmapData = Record<string, unknown>

/**
 * Dendrogram line-segment coordinates, in the same format
 * `scipy.cluster.hierarchy.dendrogram(..., no_plot=True)` produces:
 * each index into `icoord`/`dcoord` is one line segment of the tree, as
 * parallel x/y coordinate arrays (4 points per segment).
 */
export interface DendrogramData {
  leafOrder: number[]
  icoord: number[][]
  dcoord: number[][]
}

/**
 * ClusteredHeatmap component arguments.
 */
export interface ClusteredHeatmapComponentArgs extends BaseComponentArgs, ImageExportArgs {
  componentType: 'PlotlyClusteredHeatmap'
  idCol: string
  /** Column of the sample metadata naming the columns (a click can select a column). */
  sampleIdField?: string
  /** Click selection: identifier -> idCol (the row) or sampleIdField (the column). */
  interactivity?: InteractivityMapping
  /** Row labels (e.g. protein names), in clustered/rendered order. */
  rowLabels: string[]
  /** Column labels (e.g. sample names), in clustered/rendered order. */
  colLabels: string[]
  /** Row (left-side) dendrogram, or null if row clustering was skipped. */
  rowDendrogram: DendrogramData | null
  /** Column (top) dendrogram, or null if column clustering was skipped. */
  colDendrogram: DendrogramData | null
  /** Group label per column (same order as colLabels), or null entries if no metadata was provided. */
  colGroups: (string | null)[]
  /** Map of group value -> color, for the group annotation bar. */
  groupColors: Record<string, string>
  title?: string
  xLabel?: string
  yLabel?: string
  /** Named Plotly colorscale (e.g. "RdBu") or a custom [fraction, color] stop list. */
  colorscale?: string | Array<[number, string]>
  reversescale?: boolean
  intensityLabel?: string
  /** False: the colorbar below the plot cannot be edited */
  colorbarEditor?: boolean
  height?: number
}

/**
 * ClusteredHeatmap matrix row format.
 * Each entry has the id column plus one numeric field per sample column.
 */
export type ClusteredHeatmapData = Record<string, unknown>

/**
 * VolcanoPlot data format.
 * Each entry is a row with log2fc, neglog10p, pvalue, label, and any
 * additional columns needed for interactivity.
 */
export type VolcanoData = Record<string, unknown>

/**
 * MirrorPlot component arguments.
 */
export interface MirrorPlotComponentArgs
  extends BaseComponentArgs,
    MeasureArgs,
    PeakLabelArgs,
    ImageExportArgs,
    SpectrumToolArgs,
    XMarkerArgs,
    MzWindowArgs,
    UsiArgs {
  componentType: 'PlotlyMirrorPlot'
  title?: string
  /** Label shown inside the top half of the figure. */
  titleTop?: string
  /** Label shown inside the bottom half of the figure. */
  titleBottom?: string
  xColumn: string
  yColumn: string
  highlightColumn?: string
  annotationColumn?: string
  colorColumn?: string
  xLabel?: string
  yLabel?: string
  interactivity?: InteractivityMapping
  styling?: MirrorPlotStyling
  config?: Record<string, unknown>
  height?: number
}

export interface MirrorPlotStyling {
  unhighlightedColor?: string
  highlightColor?: string
  selectedColor?: string
  annotationColors?: Record<string, string>
}

/**
 * Series plot component arguments.
 */
export interface SeriesPlotComponentArgs extends BaseComponentArgs, MeasureArgs, ImageExportArgs {
  componentType: 'PlotlySeries'
  font?: { family?: string; color?: string; size?: number }
  xColumn: string
  yColumn: string
  seriesColumn?: string | null
  /** [series value, legend name] pairs, in drawing order */
  seriesNames?: Array<[string, string]>
  seriesColors?: Record<string, string>
  mode?: 'lines' | 'markers' | 'lines+markers' | 'bars' | 'box'
  /** Scatter mode per series value drawn otherwise than mode */
  seriesModes?: Record<string, 'lines' | 'markers' | 'lines+markers'>
  /** 'h': bars and boxes horizontal, the x column on the vertical axis */
  orientation?: 'v' | 'h'
  title?: string
  xLabel?: string
  yLabel?: string
  showLegend?: boolean
  fixedYRange?: boolean
  /** Plotly rangemode of the y axis (default 'nonnegative') */
  yRangeMode?: 'nonnegative' | 'tozero' | 'normal'
  /** Column whose text is shown on hover */
  hoverColumn?: string | null
  /** Column whose value in the first shown row is added to the title */
  subtitleColumn?: string | null
  interactivity?: InteractivityMapping
  height?: number
  /** Column splitting the rows into views, one shown at a time */
  viewColumn?: string
  /** [view value, button label] pairs, in button order */
  viewNames?: Array<[string, string]>
  viewDefault?: string
  /** State identifier the picked view is written to */
  viewIdentifier?: string
  /** Numbers of first x values the "Top n" menu offers */
  topChoices?: number[]
  topDefault?: number
  /** Pixels per category of a horizontal plot that grows with its bars */
  barHeight?: number
  /** A second switch in the toolbar, writing its value to this identifier. */
  switchIdentifier?: string
  switchNames?: Array<[string, string]>
  switchDefault?: string
  /** Identifiers a "Clear selection" button sets to null. */
  clearIdentifiers?: string[]
  /** Labelled x markers sorted by x (x_markers): guides with their labels */
  xMarkers?: Array<{ x: number; label: string; color?: string }> | null
  xMarkerTolerance?: number | null
  /** State identifier of an x range to shade ([low, high], a centre or a stored zoom) */
  windowIdentifier?: string
  windowTolerance?: number
  windowToleranceUnit?: 'Da' | 'ppm' | 'm/z'
}

/**
 * 3D plot component arguments.
 */
export interface Plot3DComponentArgs extends BaseComponentArgs, ImageExportArgs {
  componentType: 'Plotly3D'
  titleBold?: boolean
  border?: boolean
  xColumn: string
  yColumn: string
  zColumn: string
  mode: 'stems' | 'lines'
  seriesColumn?: string | null
  /** [series value, legend name] pairs, in drawing order */
  seriesNames?: Array<[string, string]>
  seriesNameTemplate?: string | null
  seriesColors?: Record<string, string>
  color: string
  traceColumn?: string | null
  /** identifier -> column; points of the selected value are drawn apart */
  highlight?: Record<string, string>
  highlightName?: string
  highlightColor?: string
  title: string
  /** [identifier, title] pairs: first identifier with a selection sets the title */
  selectionTitles?: Array<[string, string]>
  xLabel: string
  yLabel: string
  zLabel: string
  yDtick?: number | null
  cameraEye?: { x: number; y: number; z: number } | null
  /** Relative axis lengths of the 3D box */
  aspectRatio?: { x: number; y: number; z: number } | null
  /** Point the camera looks at */
  cameraCenter?: { x: number; y: number; z: number } | null
  showLegend?: boolean
  height?: number
}

/**
 * Deconvolved spectrum component arguments.
 */
export interface DeconvolvedSpectrumComponentArgs
  extends BaseComponentArgs,
    MeasureArgs,
    PeakLabelArgs,
    ImageExportArgs,
    SpectrumToolArgs,
    XMarkerArgs {
  componentType: 'PlotlyDeconvolvedSpectrum'
  view: 'deconvolved' | 'annotated' | 'ladder'
  title: string
  /** Title while a ladder view shows the raw peaks of a mass */
  drilldownTitle?: string
  /** Selection identifier holding the index of the selected mass */
  massIdentifier?: string | null
  massColumn: string
  massIntensityColumn: string
  peakMzColumn?: string | null
  peakIntensityColumn?: string | null
  signalColumn?: string | null
  styling?: {
    highlightColor?: string
    selectedColor?: string
    unhighlightedColor?: string
    highlightHiddenColor?: string
    isolationWindowColor?: string
    annotationColors?: Record<string, string>
  }
  config?: { xPosScalingFactor?: number; xPosScalingThreshold?: number }
  /** Sequence tag drawn in the ladder view */
  ladder?: {
    masses: number[]
    sequence: string
    selectedIndex?: number | null
    key?: unknown
    /** The residues of each gap (masses[i] to masses[i + 1]), assigned by mass */
    labels?: string[]
    /** The gap holding the selected residue */
    selectedGap?: number | null
  } | null
  /** Theoretical isotope envelope of one mass, drawn on its raw peaks */
  envelope?: {
    massIndex: number
    mzs: number[]
    intensities: number[]
    charges?: number[]
    isotopes?: number[]
  } | null
  /** Isolation window shaded in the m/z views */
  isolationWindow?: { lower: number; upper: number; target?: number } | null
  /** Groups of raw peaks coloured and labelled in the m/z views (set_peak_groups) */
  peakGroups?: PeakGroup[] | null
  /** Swatches drawn above the plot, one per colour the peak groups use */
  peakGroupLegend?: { label: string; color: string }[] | null
  /** Selection identifier a click on a peak group sets to the group's id */
  peakGroupIdentifier?: string | null
  /** Colour of the selected group in place of its own; the others are then not dimmed */
  peakGroupSelectedColor?: string | null
  /** Identifier a ProteinSequenceView writes its matched fragment ions to */
  fragmentMatchesIdentifier?: string | null
  /** Data column whose value tells this spectrum apart (FragmentMatches.spectrum) */
  spectrumKeyColumn?: string | null
  height?: number
}

/** Raw peaks that belong together (the charge states of one mass), drawn in one colour. */
export interface PeakGroup {
  /** m/z of the peaks; each is matched to the nearest drawn peak within 10 ppm */
  mzs: number[]
  /** Charge of each peak, written above it */
  charges?: number[] | null
  /** Text above the tallest peak of the group */
  label: string
  color: string
  /** Read-out of the group's peaks */
  hover?: string | null
  /** Picture (an image URL, a data: URI too) above the label */
  image?: string | null
  /** Peak that carries the label and picture while in view, else the tallest */
  anchorMz?: number | null
  /** Value a click on the group writes to peakGroupIdentifier */
  id?: string | number | null
}

/** A fragment ion matched by a ProteinSequenceView, for spectra to mark. */
export interface MatchedFragmentIon {
  /** e.g. 'b12' */
  name: string
  /** Ion type, e.g. 'b' or 'z+1' */
  ion: string
  kind: 'N' | 'C' | 'I'
  /** Observed (deconvolved) mass */
  mass: number
  /** Index of the mass in the spectrum's mass list, or null */
  massIndex: number | null
  /** Annotated fragments: the charge and m/z of their envelope */
  charge?: number
  mz?: number
}

/** What a ProteinSequenceView writes to fragmentMatchesIdentifier. */
export interface FragmentMatches {
  /** The spectrum the fragments were matched on (spectrum_key_column), or null */
  spectrum: unknown
  tolerance: { value: number; unit: string }
  fragments: MatchedFragmentIon[]
  /** The proteoform matched (fragmentMatchesProteoform only) */
  proteoform?: {
    proforma: string
    sequence: string
    length: number
    /** With the variable modifications */
    theoreticalMass: number
    /** Share of the bonds with a matched fragment on either side (%) */
    cleavagePercentage: number
  }
}

/**
 * ProteinStructureView component arguments.
 */
export interface ProteinStructureViewComponentArgs extends BaseComponentArgs, ImageExportArgs {
  componentType: 'ProteinStructureView'
  title?: string
  /** Grow the viewer to end with the tallest column of the row (default true) */
  fillRow?: boolean
  /** Identifier holding the selected residue (0-based position in the sequence) */
  aaIdentifier?: string | null
  /** Fragment ion types (or fragmentation method) and tolerance to match with */
  settings?: FragmentSettings | null
  /** Identifier holding the fragment selected in a sequence view */
  fragmentIdentifier?: string | null
  /** Shown while no entry is selected */
  emptyMessage?: string
  /** Height of the 3D viewer in pixels */
  viewerHeight?: number
  /** Upload and remove buttons (the app stores the files) */
  structureUploads?: boolean
}

/**
 * ProteinSequenceView component arguments.
 */
export interface ProteinSequenceViewComponentArgs extends BaseComponentArgs, ImageExportArgs {
  componentType: 'ProteinSequenceView'
  title?: string
  /** Label of the annotation summary line */
  annotationTitle?: string
  /** Identifier holding the selected mass (index into the spectrum's masses) */
  massIdentifier?: string | null
  /** Identifier holding the selected residue (0-based position in the sequence) */
  aaIdentifier?: string | null
  /** Identifier the change-sequence dialog writes the new sequence to */
  sequenceIdentifier?: string | null
  // Fixed modifications offered in the change-sequence dialog
  modificationLibrary?: { id: string; mass: number; site?: string | null }[] | null
  // Identifier the dialog writes the picked modification ids to
  modificationsIdentifier?: string | null
  // Ids preselected in the picker
  modifications?: string[] | null
  /** Show the "Copy as ProForma" button */
  proformaCopy?: boolean
  /** The change-sequence dialog also reads ProForma */
  proformaInput?: boolean
  /** The change-sequence dialog gets a UniProt accession field that fills in the sequence */
  uniprotLookup?: boolean
  /** Identifier holding the shown proteoform as ProForma, both ways */
  proformaIdentifier?: string | null
  /** 'pyopenms' when the Python side reads the app's ProForma (ProForma 2.0) */
  proformaReader?: string | null
  /** Isotope errors tried when matching (shows the setting); null: hidden, exact matches only */
  isotopeErrors?: number | null
  /** Offer proton loss/addition only with c/z or radical series selected */
  methodIonOptions?: boolean
  /** List the observed masses no selected fragment ion matches, below the fragment table */
  unmatchedMasses?: boolean
  /** Write the matched proteoform with the matched fragments */
  fragmentMatchesProteoform?: boolean
  // Variable modifications the residue menus offer (instead of the built-in list)
  variableModificationLibrary?: { id: string; mass: number; site?: string | null }[] | null
  // Library ids suggested per site (residue letter, 'N-term', 'C-term');
  // null: the built-in suggestions
  variableModificationSuggestions?: Record<string, string[]> | null
  /** Identifier the selected fragment's bounds are written to */
  fragmentIdentifier?: string | null
  /** Identifier the matched fragment ions are written to (FragmentMatches) */
  fragmentMatchesIdentifier?: string | null
  /** Identifier edits of an identification are written to (null: not editable) */
  editIdentifier?: string | null
  /** Fragment ion types (or fragmentation method) and tolerance to start from */
  settings?: FragmentSettings | null
  /** Sequence tag to mark (0-based residues) */
  tag?: { startPos: number; endPos: number } | null
  /** Colour of the dialog buttons (default: the theme's primary colour) */
  accentColor?: string | null
  /** Heading of an entry's mass summary (default 'Identification') */
  entryTitle?: string
  /** Label of the entry's observed mass (default 'Observed mass') */
  observedMassLabel?: string
  height?: number
}

/**
 * SequenceCoverage component arguments.
 */
export interface SequenceCoverageComponentArgs extends BaseComponentArgs, ImageExportArgs {
  componentType: 'SequenceCoverage'
  title?: string | null
  /** Positions per block */
  blockSize?: number
  /** What a count counts, titling the colour legend */
  countLabel?: string
  /** (upper bound or null for no bound, label, colour) per count bin */
  countBins?: [number | null, string, string][]
  emptyColor?: string
  modificationColor?: string
  notes?: string[]
  emptyMessage?: string
  /** Identifier -> column a click on a match sets */
  interactivity?: Record<string, string>
  hasCounts?: boolean
}

/**
 * Union type for all component arguments.
 */
/**
 * OligomerTable component arguments.
 */
export interface OligomerTableComponentArgs extends BaseComponentArgs {
  componentType: 'OligomerTable'
  title?: string | null
  settingsLabel?: string | null
  /** Grow to end with the tallest column of the row (default true) */
  fillRow?: boolean
  actions?: boolean
}

export type ComponentArgs =
  | TableComponentArgs
  | LinePlotComponentArgs
  | HeatmapComponentArgs
  | ClusteredHeatmapComponentArgs
  | PCAPlotComponentArgs
  | SequenceViewComponentArgs
  | VolcanoPlotComponentArgs
  | MirrorPlotComponentArgs
  | SeriesPlotComponentArgs
  | Plot3DComponentArgs
  | DeconvolvedSpectrumComponentArgs
  | ProteinSequenceViewComponentArgs
  | ProteinStructureViewComponentArgs
  | OligomerTableComponentArgs
  | SequenceCoverageComponentArgs

/**
 * Component layout entry.
 */
export interface ComponentLayout {
  componentArgs: ComponentArgs
}

/**
 * Streamlit data structure received from Python.
 */
export interface StreamlitData {
  components?: ComponentLayout[][]
  selection_store?: Record<string, unknown>
  hash?: string
  [key: string]: unknown
}

/**
 * Table data format.
 */
export type TableData = Record<string, unknown>[]

/**
 * Plot data format for line plots.
 * x_values and y_values contain raw data points.
 * Vue component converts to stick plot format (triplets) for rendering.
 * Additional interactivity columns (e.g., interactivity_peak_id) are added dynamically.
 */
export interface PlotData {
  x_values: number[]
  y_values: number[]
  highlight_mask?: boolean[]
  annotations?: string[]
  colors?: (string | null)[]
  // Allow dynamic interactivity columns like interactivity_peak_id
  [key: string]: unknown[] | undefined
}

/**
 * Plot annotation data.
 */
export interface PlotAnnotations {
  shapes: Partial<Plotly.Shape>[]
  annotations: Partial<Plotly.Annotations>[]
  traces: Plotly.Data[]
}
