/**
 * Store for Streamlit render data.
 *
 * Handles receiving data from Python, parsing Arrow tables, and storing
 * component configuration and data.
 */

import { defineStore } from 'pinia'
import { markRaw } from 'vue'
import type { RenderData } from 'streamlit-component-lib'
import { ArrowTable } from 'streamlit-component-lib'
import { Vector } from 'apache-arrow'
import { useSelectionStore } from '@/stores/selection'
import type { Theme } from '@/host'
import { toTheme } from '@/host/streamlit'
import type { ComponentLayout, StreamlitData } from '@/types/component'

/** An Arrow Vector, from this bundle's apache-arrow or another copy of it. */
function isArrowVector(value: unknown): value is { length: number; get(index: number): unknown } {
  if (value instanceof Vector) return true
  if (value === null || typeof value !== 'object') return false
  const candidate = value as { get?: unknown; length?: unknown; toArray?: unknown }
  return (
    typeof candidate.get === 'function' &&
    typeof candidate.length === 'number' &&
    typeof candidate.toArray === 'function'
  )
}

/** JSON with sorted object keys, so that equal states give equal strings. */
export function stableStringify(value: unknown): string {
  return JSON.stringify(value, (_key, v) =>
    v !== null && typeof v === 'object' && !Array.isArray(v)
      ? Object.fromEntries(Object.entries(v).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)))
      : v
  )
}

const COUNTER_KEYS = new Set(['counter', 'selection_counter', 'pagination_counter'])

/**
 * The selection values of a state, without its counters (stableStringify).
 * A key without a value counts as absent: Python leaves out a selection it
 * cleared, while a view keeps it as null, and either means "nothing selected".
 */
export function stateValues(state: Record<string, unknown>): string {
  return stableStringify(
    Object.fromEntries(
      Object.entries(state).filter(
        ([key, value]) => !COUNTER_KEYS.has(key) && value !== null && value !== undefined
      )
    )
  )
}

// The row tables of the data held before the current one, by hash, newest last.
// Python may send a delta against them: a rerun makes it forget the data it
// sent last, whose message may have been dropped, so it builds on data sent
// before. As many versions as Python keeps (_DELTA_VERSIONS in bridge.py); a
// delta that builds on none of them asks for the full data. Not part of the
// reactive state: nothing draws from it.
const HELD_VERSIONS = 4
let previousTables: { hash: string; tables: Record<string, unknown> }[] = []

export const useStreamlitDataStore = defineStore('streamlit-data', {
  state: () => ({
    renderData: null as RenderData | null,
    dataForDrawing: {} as Record<string, unknown>,
    hash: '' as string,
    // Annotations set by components like SequenceView to share with Python
    // These are sent back to Python alongside selection state
    annotations: null as { peak_id: number[]; highlight_color: string[]; annotation: string[] } | null,
    // Flag to request data from Python when cache is empty after page navigation
    requestData: false,
    // The selection state Python sent last (stableStringify), to tell whether
    // Vue's state holds anything Python does not know yet
    lastPythonState: null as string | null,
    // An action a view sends to Python once (e.g. a file the user chose), with
    // a nonce Python tells repeats by: Streamlit returns the last value sent on
    // every run
    event: null as Record<string, unknown> | null,
  }),

  getters: {
    args: (state): StreamlitData | undefined => state.renderData?.args,

    components(): ComponentLayout[][] | undefined {
      return this.args?.components
    },

    allDataForDrawing: (state) => state.dataForDrawing,

    theme: (state): Theme | undefined => toTheme(state.renderData?.theme),
  },

  actions: {
    updateRenderData(newData: RenderData) {
      const selectionStore = useSelectionStore()

      // Extract selection store data before processing
      const pythonState = newData.args.selection_store as Record<string, unknown> | undefined
      const newHash = newData.args.hash as string | undefined
      const dataChanged = newData.args.dataChanged as boolean | undefined

      // Clean up before re-assignment
      delete newData.args.selection_store
      delete newData.args.hash
      delete newData.args.dataChanged
      const delta = newData.args._delta as { base: string; tables: string[] } | undefined
      delete newData.args._delta

      console.log('[StreamlitDataStore] ===== updateRenderData START =====', {
        timestamp: Date.now(),
        dataChanged,
        oldHash: this.hash?.substring(0, 8),
        newHash: newHash?.substring(0, 8),
        hasPagination: !!(newData.args as any)._pagination,
        paginationPage: ((newData.args as any)._pagination as any)?.page,
        hasTableData: !!(newData.args as any).tableData,
        pythonStateCounter: pythonState?.counter,
        pythonSelectionCounter: pythonState?.selection_counter,
        pythonPaginationCounter: pythonState?.pagination_counter,
        pythonStateKeys: pythonState ? Object.keys(pythonState) : [],
      })

      // IMPORTANT: Update selection store FIRST, before hash update
      // This ensures that when the hash change triggers watchers (which call sendStateToStreamlit),
      // all components see the correct counter value from Python. This prevents race conditions
      // where components with stale counters trigger spurious reruns that lose pagination state.
      if (pythonState) {
        this.lastPythonState = stateValues(pythonState)
        // Support both new separate counters and legacy single counter
        const pythonSelectionCounter = (pythonState.selection_counter as number) ?? (pythonState.counter as number) ?? 0
        const pythonPaginationCounter = (pythonState.pagination_counter as number) ?? (pythonState.counter as number) ?? 0
        const vueSelectionCounter = (selectionStore.$state.selection_counter as number) ?? (selectionStore.$state.counter as number) ?? 0
        const vuePaginationCounter = (selectionStore.$state.pagination_counter as number) ?? (selectionStore.$state.counter as number) ?? 0

        selectionStore.$patch((state) => {
          // Clear state if different session
          if (pythonState.id !== state.id) {
            for (const key in state) {
              (state as Record<string, unknown>)[key] = undefined
            }
            Object.assign(state, pythonState)
          } else {
            // Per-key conflict resolution using appropriate counter
            for (const key in pythonState) {
              const isPagination = key.endsWith('_page')
              const pythonCounter = isPagination ? pythonPaginationCounter : pythonSelectionCounter
              const vueCounter = isPagination ? vuePaginationCounter : vueSelectionCounter

              // Accept if:
              // 1. New key or undefined value
              // 2. Python has equal/newer counter for this type
              // Counter-based resolution ensures Vue's rapid page clicks aren't overwritten
              // by stale Python state that hasn't caught up yet.
              const shouldAccept =
                !(key in state) ||
                state[key] === undefined ||
                pythonCounter >= vueCounter

              console.log(`[StreamlitDataStore] State key "${key}":`, {
                isPagination,
                pythonCounter,
                vueCounter,
                dataChanged,
                keyInState: key in state,
                currentValue: state[key],
                pythonValue: pythonState[key],
                shouldAccept,
              })

              if (shouldAccept) {
                (state as Record<string, unknown>)[key] = pythonState[key]
              }
            }
          }
        })
      }

      // A required filter has no value yet (nothing picked upstream): Python
      // has no data for this view and sends none. Asking for it would only
      // rerun the page, and every request made Python resend all views' data.
      if ((newData.args as Record<string, unknown>).awaitingFilter) {
        return
      }

      // Data of the hash already held: sent again because Python could not
      // know whether the earlier message arrived (a rerun drops undelivered ones)
      const alreadyHeld =
        dataChanged && !!newHash && newHash === this.hash &&
        Object.keys(this.dataForDrawing).length > 0
      if (alreadyHeld) {
        if (!this.renderData) {
          this.renderData = newData
        } else if (newData.args.components) {
          this.renderData.args.components = newData.args.components
        }
        for (const [key, value] of Object.entries(newData.args as StreamlitData)) {
          if (!(value instanceof ArrowTable)) this.dataForDrawing[key] = value
        }
        return
      }

      // Tables sent as deltas: rebuild them from the rows held and the new
      // ones, or ask for everything when the rows held are not the base
      if (delta && dataChanged && newHash) {
        if (!this.applyDelta(newData.args as StreamlitData, delta)) {
          console.warn('[StreamlitDataStore] Delta base not held - requesting data from Python')
          this.requestData = true
          return
        }
      }

      // Only process data if Python says it changed (optimization to avoid re-parsing same data)
      if (dataChanged && newHash) {
        // Keep the row tables held now, which a later delta may build on
        if (this.hash) {
          previousTables = previousTables.filter((version) => version.hash !== this.hash)
          previousTables.push({
            hash: this.hash,
            tables: Object.fromEntries(
              Object.entries(this.dataForDrawing).filter(([, value]) => Array.isArray(value))
            ),
          })
          previousTables = previousTables.slice(-(HELD_VERSIONS - 1))
        }

        // Store render data
        this.renderData = newData

        // Parse Arrow tables to native JS objects BEFORE updating hash
        // This ensures watchers see the new data when they fire on hash change
        // IMPORTANT: Merge new data instead of replacing, so multiple components
        // can each contribute their data (tableData, heatmapData, plotData, etc.)
        const data = newData.args as StreamlitData
        Object.entries(data).forEach(([key, value]) => {
          if (value instanceof ArrowTable) {
            // Use column-based parsing for plot data (LinePlot's `plotData`,
            // MirrorPlot's `plotDataTop`/`plotDataBottom`) — more efficient for plotting.
            // Use row-based parsing for tableData (needed for Tabulator) and
            // other ArrowTable payloads.
            if (key.startsWith('plotData')) {
              const parsed = this.parseArrowTableToColumns(value)
              console.log(`[StreamlitDataStore] Parsed ${key} to columns:`, {
                columns: Object.keys(parsed),
                rowCount: Object.values(parsed)[0]?.length ?? 0,
              })
              // Raw: Vue would otherwise make every row reactive and walk all
              // of them in each deep watcher, on every refresh of a live view
              this.dataForDrawing[key] = markRaw(parsed)
            } else {
              const parsed = this.parseArrowTable(value)
              console.log(`[StreamlitDataStore] Parsed ${key}:`, { rowCount: parsed.length })
              this.dataForDrawing[key] = markRaw(parsed)
            }
          } else {
            this.dataForDrawing[key] = Array.isArray(value) ? markRaw(value) : value
          }
        })

        // Explicitly copy pagination metadata for streaming tables
        // These are sent alongside tableData for server-side pagination
        if (data._pagination !== undefined) {
          console.log('[StreamlitDataStore] Updating _pagination:', {
            oldPage: (this.dataForDrawing._pagination as any)?.page,
            newPage: (data._pagination as any)?.page,
            newPagination: data._pagination,
          })
          this.dataForDrawing._pagination = data._pagination
        }
        if (data._navigate_to_page !== undefined) {
          console.log('[StreamlitDataStore] Updating _navigate_to_page:', data._navigate_to_page)
          this.dataForDrawing._navigate_to_page = data._navigate_to_page
        }
        if (data._target_row_index !== undefined) {
          console.log('[StreamlitDataStore] Updating _target_row_index:', data._target_row_index)
          this.dataForDrawing._target_row_index = data._target_row_index
        }

        // Update hash AFTER data is parsed - this triggers watchers that depend on hash
        this.hash = newHash
      } else if (!dataChanged) {
        // Data unchanged - Python only sent hash and state, keep cached data
        // But first check if we actually have cached data (may be empty after page navigation)
        // A hash other than the one of the data held means data sent for it was
        // lost (e.g. its message was dropped when a rerun started): ask again
        const hasCache =
          Object.keys(this.dataForDrawing).length > 0 && (!newHash || newHash === this.hash)

        console.log('[StreamlitDataStore] Using cached data branch:', {
          timestamp: Date.now(),
          hasCache,
          incomingPagination: (newData.args as any)._pagination,
          cachedPagination: this.dataForDrawing._pagination,
        })

        if (hasCache) {
          console.log('[StreamlitDataStore] Data unchanged, using cached data')
          // Update components config without changing data
          if (newData.args.components) {
            if (!this.renderData) {
              this.renderData = newData
            } else {
              this.renderData.args.components = newData.args.components
            }
          }
          // Update _plotConfig if sent (for dynamic annotation column changes)
          // This ensures LinePlot clears annotations when SequenceView tolerance changes
          // result in no matching fragment ions
          if ((newData.args as any)._plotConfig !== undefined) {
            this.dataForDrawing._plotConfig = (newData.args as any)._plotConfig
          }
        } else {
          // Cache is empty (e.g., after page navigation) or holds older data -
          // request data from Python
          console.warn('[StreamlitDataStore] Cache miss - requesting data from Python')
          this.requestData = true
          // Don't update renderData - wait for Python to resend with actual data
          return
        }
      }
    },

    /**
     * Rebuild the tables Python sent as deltas, in place in `args`.
     *
     * For a table `name`, `name__src` says where the rows of the new table
     * come from, as runs of `n` rows from `s`: s >= 0 the rows held from index
     * s on, -(j + 1) the rows of `name__add` (those Vue does not hold) from j on. Returns false, leaving `args`
     * as it is, when the rows held are not those the delta was made from.
     */
    applyDelta(args: StreamlitData, delta: { base: string; tables: string[] }): boolean {
      const source =
        this.hash === delta.base
          ? this.dataForDrawing
          : previousTables.find((version) => version.hash === delta.base)?.tables ?? null
      if (!source) return false
      for (const name of delta.tables) {
        if (!Array.isArray(source[name])) return false
      }
      for (const name of delta.tables) {
        const held = source[name] as Record<string, unknown>[]
        const runs = (args[`${name}__src`] as ArrowTable).table
        const starts = runs.getChild('s')!.toArray() as Int32Array
        const lengths = runs.getChild('n')!.toArray() as Int32Array
        const added = this.parseArrowTable(args[`${name}__add`] as ArrowTable)
        const rows: Record<string, unknown>[] = []
        for (let r = 0; r < starts.length; r++) {
          const s = starts[r]
          if (s >= 0) {
            for (let i = 0; i < lengths[r]; i++) rows.push(held[s + i])
          } else {
            for (let i = 0; i < lengths[r]; i++) rows.push(added[-s - 1 + i])
          }
        }
        delete args[`${name}__src`]
        delete args[`${name}__add`]
        args[name] = rows
      }
      return true
    },

    /**
     * Parse Arrow table to array of row objects.
     * Used for table data where row-based access is needed.
     *
     * Optimized to use bulk column extraction via toArray() instead of
     * row-by-row random access. This is significantly faster for large tables.
     */
    parseArrowTable(arrowTable: ArrowTable): Record<string, unknown>[] {
      const numRows = arrowTable.table.numRows
      const columnNames = arrowTable.table.schema.fields.map((field) => field.name)

      // Step 1: Bulk extract all columns using toArray() - O(columns) not O(rows × columns)
      const columns: Map<string, unknown[]> = new Map()
      columnNames.forEach((columnName, colIndex) => {
        const column = arrowTable.table.getChildAt(colIndex)
        if (column) {
          // toArray() does vectorized conversion - much faster than row-by-row .get()
          const rawArray = column.toArray()
          // Convert typed array to regular array and handle BigInt
          const values: unknown[] = new Array(rawArray.length)
          for (let i = 0; i < rawArray.length; i++) {
            values[i] = this.parseArrowValue(rawArray[i])
          }
          columns.set(columnName, values)
        }
      })

      // Step 2: Transform to row format (required for Tabulator)
      const rows: Record<string, unknown>[] = new Array(numRows)
      for (let i = 0; i < numRows; i++) {
        const row: Record<string, unknown> = {}
        columnNames.forEach((columnName) => {
          const colData = columns.get(columnName)
          if (colData) {
            row[columnName] = colData[i]
          }
        })
        rows[i] = row
      }

      return rows
    },

    /**
     * Parse Arrow table to column arrays.
     * More efficient for plotting where column-based access is needed.
     * Returns: { columnName: [values...], ... }
     *
     * Optimized to use bulk toArray() extraction instead of row-by-row access.
     */
    parseArrowTableToColumns(arrowTable: ArrowTable): Record<string, unknown[]> {
      const columns: Record<string, unknown[]> = {}
      const columnNames = arrowTable.table.schema.fields.map((field) => field.name)

      columnNames.forEach((columnName, colIndex) => {
        const column = arrowTable.table.getChildAt(colIndex)

        if (column) {
          // toArray() does vectorized conversion - much faster than row-by-row .get()
          const rawArray = column.toArray()
          // Convert typed array to regular array and handle BigInt
          const values: unknown[] = new Array(rawArray.length)
          for (let i = 0; i < rawArray.length; i++) {
            values[i] = this.parseArrowValue(rawArray[i])
          }
          columns[columnName] = values
        } else {
          columns[columnName] = []
        }
      })

      return columns
    },

    /**
     * Convert Arrow value to native JS type.
     */
    parseArrowValue(value: unknown): unknown {
      // Arrow stores integers as bigint
      if (typeof value === 'bigint') {
        return Number(value)
      }
      // Arrays are stored as vectors. streamlit-component-lib bundles its own
      // apache-arrow, whose Vector class is not this one: recognise both.
      if (isArrowVector(value)) {
        const result: unknown[] = []
        for (let i = 0; i < value.length; i++) {
          result.push(this.parseArrowValue(value.get(i)))
        }
        return result
      }
      return value
    },

    /**
     * Set annotations from a component (e.g., SequenceView).
     * These are sent back to Python to enable cross-component annotation sharing.
     */
    setAnnotations(annotations: { peak_id: number[]; highlight_color: string[]; annotation: string[] } | null) {
      this.annotations = annotations
    },

    /**
     * Clear the requestData flag after it has been sent to Python.
     */
    clearRequestData() {
      this.requestData = false
    },

    /**
     * Send an action to Python with the selection state (applied once).
     */
    sendEvent(event: Record<string, unknown>) {
      this.event = { ...event, nonce: `${Date.now()}-${Math.random()}` }
    },
  },
})
