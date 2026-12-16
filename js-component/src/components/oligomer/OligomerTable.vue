<template>
  <div v-if="args.title" class="d-flex justify-center">
    <h4>{{ args.title }}</h4>
  </div>

  <v-sheet
    ref="sheet"
    class="pa-4 rounded-lg oligomer-table"
    style="max-width: 97%"
    :theme="theme?.base ?? 'light'"
    :style="colors"
    border
  >
    <div v-if="!data" class="na">Nothing to show.</div>
    <template v-else>
      <div class="d-flex align-start mb-2 head">
        <div class="flex-grow-1">
          <div v-if="data.headline" class="headline" :style="{ color: data.headline_color || undefined }">
            {{ data.headline }}
          </div>
          <div v-if="data.caption" class="caption">{{ data.caption }}</div>
        </div>
        <v-btn
          v-if="args.settingsLabel"
          variant="tonal"
          size="small"
          prepend-icon="mdi-cog-outline"
          data-settings
          @click="send({ op: 'settings' })"
        >
          {{ args.settingsLabel }}
        </v-btn>
      </div>

      <div v-if="groups.length > 1" class="tabs" role="tablist">
        <button
          v-for="g in groups"
          :key="g"
          role="tab"
          :data-tab="g"
          :aria-selected="g === activeGroup"
          :class="{ on: g === activeGroup }"
          @click="tab = g"
        >
          {{ g }} <span class="n">{{ countOf(g) }}</span>
        </button>
      </div>

      <div class="scroll">
      <table>
        <thead>
          <tr>
            <th></th>
            <th>Composition</th>
            <th>z</th>
            <th>{{ narrow ? 'Window · offset' : 'Isolation window · mass offset' }}</th>
            <th>{{ narrow ? 'MS1 charges' : 'Charge states in MS1' }}</th>
            <template v-if="!narrow">
              <th>Chance</th>
              <th>Structure</th>
            </template>
          </tr>
        </thead>
        <tbody>
          <template v-for="(r, i) in rows" :key="i">
            <template v-if="groups.length <= 1 || r.group === activeGroup">
            <tr v-if="groups.length <= 1 && r.group && (i === 0 || r.group !== rows[i - 1].group)" class="grp">
              <td :colspan="narrow ? 5 : 7">{{ r.group }}</td>
            </tr>
            <tr :class="[rowClass(r, i), narrow ? 'top' : '']">
              <td class="c">
                <svg v-if="copyTotal(r) > RING_FROM" class="ring" width="26" height="26" viewBox="0 0 26 26">
                  <circle v-for="(u, k) in ringOf(r)" :key="k" :cx="u.x" :cy="u.y" :r="u.r" :fill="u.color" />
                </svg>
                <template v-else>
                  <template v-for="(c, k) in r.copies" :key="k">
                    <span v-for="n in c[1]" :key="n" class="d" :style="{ background: c[2] }"></span>
                  </template>
                </template>
              </td>
              <td class="c">{{ compositionText(r.copies) }}</td>
              <td class="c mono">{{ r.charge != null ? r.charge + '+' : '—' }}</td>

              <!-- Isolation window: the window, the full-scan peak in it, the composition without and with adducts -->
              <td class="c">
                <span v-if="win.low == null || win.high == null" class="na">—</span>
                <span v-else-if="r.mz == null" class="na">—</span>
                <template v-else>
                  <svg :width="windowW" height="22">
                    <rect :x="wx(win.low)" y="6" :width="wx(win.high) - wx(win.low)" height="10" rx="2" class="win" />
                    <line v-if="win.peak != null" :x1="wx(win.peak)" :x2="wx(win.peak)" y1="2" y2="20" class="peak">
                      <title>MS1 peak {{ fmt(win.peak, 2) }}</title>
                    </line>
                    <template v-if="arrow(r, i)">
                      <line :x1="arrow(r, i)!.x0" :x2="arrow(r, i)!.x1 - 4 * arrow(r, i)!.dir" y1="11" y2="11" class="shift" />
                      <path :d="`M${arrow(r, i)!.x1},11 l${-5 * arrow(r, i)!.dir},-3.5 v7z`" class="shift-head" />
                    </template>
                    <template v-if="r.mz != null">
                      <text v-if="outside(r.mz)" :x="wx(r.mz)" y="15" font-size="11" text-anchor="middle" class="muted-fill">
                        {{ r.mz < win.low - 1.5 ? '◀' : '▶' }}
                      </text>
                      <circle v-else :cx="wx(r.mz)" cy="11" r="4.2" class="bare">
                        <title>{{ compositionText(r.copies) }} at {{ r.window_charge ?? r.charge }}+ without adducts: m/z {{ fmt(r.mz, 2) }}</title>
                      </circle>
                    </template>
                  </svg>
                  <div v-if="gapOf(r)" class="wgap" :data-gap="i">
                    {{ gapOf(r)!.side === 'below' ? '◀' : '▶' }} at best {{ fmt(gapOf(r)!.mz, 2) }} m/z ({{ fmt(gapOf(r)!.da, 1) }} Da)
                    {{ gapOf(r)!.side }} the window
                  </div>
                  <div v-if="r.delta != null" class="adl" :style="{ maxWidth: windowW + 20 + 'px' }">
                    <span v-if="r.window_charge != null && r.window_charge !== r.charge" class="wz">at {{ r.window_charge }}+:</span>
                    <span v-if="!r.fits || r.fits.length === 0" class="ad0">{{ signed(r.delta) }} Da · no adduct fits</span>
                    <span v-else-if="r.fits[0].label === 'bare'" class="ad">{{ signed(r.delta) }} Da · bare</span>
                    <template v-else>
                      <span class="ad">{{ signed(r.delta) }} Da =</span>
                      <span class="pick" :data-menu="i" @click.stop="toggleMenu(i)">
                        {{ pickOf(r, i) >= 0 ? r.fits[pickOf(r, i)].label : 'none of these' }} <b>▾</b>
                      </span>
                      <span v-if="r.fits.length > 1 && pickOf(r, i) >= 0" class="alt">
                        {{ pickOf(r, i) + 1 }} of {{ r.fits.length }}
                      </span>
                      <div v-if="openMenu === i" class="menu">
                        <div
                          v-for="(f, k) in r.fits"
                          :key="k"
                          :data-fit="k"
                          :data-row="i"
                          :class="{ cur: k === pickOf(r, i) }"
                          @click.stop="pickFit(i, k)"
                        >
                          {{ f.label }}<span class="err">{{ signed(f.error) }} Da</span>
                        </div>
                        <div
                          data-fit="-1"
                          :data-row="i"
                          class="none"
                          :class="{ cur: pickOf(r, i) < 0 }"
                          @click.stop="pickFit(i, -1)"
                        >
                          none of these
                        </div>
                      </div>
                    </template>
                  </div>
                </template>
              </td>

              <!-- Charge states z-3 … z+3 in the full scan -->
              <td class="c">
                <span v-if="data.has_ms1 === false" class="na">no MS1</span>
                <span v-else-if="!r.spectrum" class="na">—</span>
                <svg v-else :width="specW" :height="SPEC_H + 12">
                  <line x1="2" :x2="specW - 2" :y1="SPEC_H" :y2="SPEC_H" class="axis" />
                  <line
                    v-for="(p, k) in r.spectrum.peaks"
                    :key="'p' + k"
                    :x1="sx(r.spectrum, p[0])"
                    :x2="sx(r.spectrum, p[0])"
                    :y1="SPEC_H"
                    :y2="SPEC_H - Math.max(1, (p[1] / (r.spectrum.top || 1)) * (SPEC_H - 10))"
                    class="raw"
                  />
                  <g v-for="(st, k) in r.spectrum.states" :key="'s' + k">
                    <title>{{ stateTip(st) }}</title>
                    <template v-if="st.found != null">
                      <line
                        :x1="sx(r.spectrum, st.mz)"
                        :x2="sx(r.spectrum, st.mz)"
                        :y1="SPEC_H"
                        :y2="sy(r.spectrum, st.found)"
                        :stroke="roleColor(st.role)"
                        stroke-width="2"
                      />
                      <circle :cx="sx(r.spectrum, st.mz)" :cy="sy(r.spectrum, st.found) - 4" r="3.3" :fill="roleColor(st.role)" />
                    </template>
                    <circle
                      v-else
                      :cx="sx(r.spectrum, st.mz)"
                      :cy="SPEC_H - 4"
                      r="3.3"
                      class="hollow"
                      :stroke="roleColor(st.role)"
                      :stroke-width="st.role === 'own' ? 2 : 1.4"
                    />
                    <text :x="sx(r.spectrum, st.mz)" :y="SPEC_H + 10" font-size="8.5" text-anchor="middle" :fill="roleColor(st.role)">
                      {{ st.z }}
                    </text>
                  </g>
                </svg>
              </td>

              <template v-if="!narrow">
                <td>
                  <span v-if="r.chance == null" class="na">—</span>
                  <span v-else class="pill" :class="r.chance < 0.05 ? 'good' : 'warn'" title="How likely a wrong composition fits this well">
                    {{ chanceText(r.chance) }}
                  </span>
                </td>
                <td>
                  <span v-if="!r.chips || !r.chips.length" class="na">—</span>
                  <template v-else>
                    <button
                      v-for="c in shownChips(r, i)"
                      :key="c.id"
                      class="chip"
                      :class="{ grey: c.kind === 'alphafold' || c.kind === 'none', on: isSelected(i, c.id) }"
                      :data-row="i"
                      :data-source="c.id"
                      :title="c.title || ''"
                      @click.stop="pickChip(i, c.id)"
                    >
                      {{ c.label }}
                    </button>
                    <button v-if="r.chips.length > shownChips(r, i).length" class="more" @click.stop="allChips[i] = true">
                      +{{ r.chips.length - shownChips(r, i).length }}
                    </button>
                  </template>
                </td>
              </template>
            </tr>
            <!-- Beside the structure view the table is narrow: chance and structures go on a line below -->
            <tr v-if="narrow" :class="[rowClass(r, i), 'sub']">
              <td></td>
              <td colspan="4">
                <span v-if="r.chance == null" class="na">—</span>
                <span v-else class="pill" :class="r.chance < 0.05 ? 'good' : 'warn'" title="How likely a wrong composition fits this well">
                  {{ chanceText(r.chance) }}
                </span>
                <span class="gap"></span>
                <template v-if="r.chips && r.chips.length">
                  <button
                    v-for="c in shownChips(r, i)"
                    :key="c.id"
                    class="chip"
                    :class="{ grey: c.kind === 'alphafold' || c.kind === 'none', on: isSelected(i, c.id) }"
                    :data-row="i"
                    :data-source="c.id"
                    :title="c.title || ''"
                    @click.stop="pickChip(i, c.id)"
                  >
                    {{ c.label }}
                  </button>
                  <button v-if="r.chips.length > shownChips(r, i).length" class="more" @click.stop="allChips[i] = true">
                    +{{ r.chips.length - shownChips(r, i).length }}
                  </button>
                </template>
              </td>
            </tr>
            </template>
          </template>
        </tbody>
      </table>
      </div>
    </template>
    <div v-if="rowFill" class="row-fill" :style="{ height: `${rowFill}px` }" />
  </v-sheet>
</template>

<script lang="ts">
import { defineComponent, type PropType } from 'vue'
import { Streamlit, type Theme } from 'streamlit-component-lib'
import { useStreamlitDataStore } from '@/stores/streamlit-data'
import type { OligomerTableComponentArgs } from '@/types/component'
import { publishRowFill, rowFillExtra, watchRow } from '@/utils/rowFill'
import {
  chanceText,
  compositionText,
  fmt,
  RING_FROM,
  ringUnits,
  shiftedMz,
  signed,
  windowGap,
  type ChargeState,
  type OligomerData,
  type OligomerRow,
  type OligomerSpectrum,
  type StructureChip,
} from './oligomer'

// Below this width the chance and the structures go on a line below each row
const NARROW = 880
// Widths of the window bar and the charge-state spectrum, wide and narrow
const WINDOW_W = [190, 130]
const SPEC_W = [230, 140]
const SPEC_H = 46
const CHIPS_SHOWN = 3

export default defineComponent({
  name: 'OligomerTable',
  props: {
    args: {
      type: Object as PropType<OligomerTableComponentArgs>,
      required: true,
    },
    index: {
      type: Number,
      required: true,
    },
  },
  setup() {
    const streamlitDataStore = useStreamlitDataStore()
    return { streamlitDataStore, SPEC_H, RING_FROM }
  },
  data() {
    return {
      narrow: false,
      openMenu: null as number | null,
      allChips: {} as Record<number, boolean>,
      // Picked here before Python answers
      picks: {} as Record<number, number>,
      selected: null as [number, string] | null,
      tab: null as string | null,
      signature: '',
      resizeObserver: undefined as ResizeObserver | undefined,
      // Pixels added below the rows so the card ends with the tallest column of its row
      rowFill: 0,
      stopWatchingRow: undefined as (() => void) | undefined,
    }
  },
  computed: {
    theme(): Theme | undefined {
      return this.streamlitDataStore.theme
    },
    data(): OligomerData | null {
      return (this.streamlitDataStore.allDataForDrawing.oligomers as OligomerData | null) ?? null
    },
    windowW(): number {
      return WINDOW_W[this.narrow ? 1 : 0]
    },
    specW(): number {
      return SPEC_W[this.narrow ? 1 : 0]
    },
    rows(): OligomerRow[] {
      return this.data?.rows ?? []
    },
    // The groups of rows (isolated ion, larger complexes), each a tab when there is more than one
    groups(): string[] {
      const seen: string[] = []
      for (const r of this.rows) if (r.group && !seen.includes(r.group)) seen.push(r.group)
      return seen
    },
    activeGroup(): string | null {
      if (this.tab && this.groups.includes(this.tab)) return this.tab
      const picked = this.selected ? this.rows[this.selected[0]]?.group : undefined
      return picked ?? this.groups[0] ?? null
    },
    win(): { low: number | null; high: number | null; peak: number | null } {
      const w = this.data?.window ?? {}
      return { low: w.low ?? null, high: w.high ?? null, peak: w.peak ?? null }
    },
    colors(): Record<string, string> {
      const dark = this.theme?.base === 'dark'
      const text = this.theme?.textColor ?? (dark ? '#fafafa' : '#1f2a44')
      return {
        '--primary': this.theme?.primaryColor ?? '#3157e9',
        '--bg': this.theme?.backgroundColor ?? (dark ? '#0e1117' : '#ffffff'),
        '--text': text,
        '--border': `color-mix(in srgb, ${text} 20%, transparent)`,
        '--muted': `color-mix(in srgb, ${text} 60%, transparent)`,
        '--own': '#c0189a',
        '--found': '#3157e9',
        '--shared': dark ? '#7b8499' : '#9aa3b8',
        '--adduct': dark ? '#3ccf8e' : '#0e7a52',
      }
    },
  },
  watch: {
    data: {
      handler(next: OligomerData | null) {
        // A new spectrum (or other rows) closes menus and forgets local picks
        const signature = JSON.stringify([next?.headline, next?.window, (next?.rows ?? []).length])
        if (signature !== this.signature) {
          this.signature = signature
          this.tab = null
          this.openMenu = null
          this.allChips = {}
        }
        this.picks = {}
        const selected = next?.selected ?? null
        // A row picked elsewhere (on a spectrum) opens its tab
        if (JSON.stringify(selected) !== JSON.stringify(this.selected)) this.tab = null
        this.selected = selected
        this.$nextTick(() => Streamlit.setFrameHeight())
      },
      immediate: true,
    },
    narrow() {
      this.$nextTick(() => Streamlit.setFrameHeight())
    },
  },
  mounted() {
    const el = (this.$refs.sheet as { $el?: HTMLElement } | undefined)?.$el
    if (!el) return
    // Follows the width (narrow layout) and the height (an open menu, more structures)
    this.resizeObserver = new ResizeObserver(() => {
      this.narrow = el.clientWidth < NARROW
      Streamlit.setFrameHeight()
    })
    this.resizeObserver.observe(el)
    document.addEventListener('click', this.closeMenu)
    if (this.args.fillRow !== false) {
      publishRowFill(0)
      this.stopWatchingRow = watchRow(() => this.updateRowFill())
    }
  },
  beforeUnmount() {
    this.stopWatchingRow?.()
    this.resizeObserver?.disconnect()
    document.removeEventListener('click', this.closeMenu)
  },
  methods: {
    fmt,
    signed,
    chanceText,
    compositionText,
    /** Grow the card so it ends where the tallest column of its row ends. */
    updateRowFill(): void {
      publishRowFill(this.rowFill)
      const extra = rowFillExtra()
      if (Math.abs(extra - this.rowFill) < 2) return
      this.rowFill = extra
      publishRowFill(extra)
    },
    send(action: Record<string, unknown>) {
      this.streamlitDataStore.sendEvent({ type: 'oligomer', ...action })
    },
    closeMenu() {
      this.openMenu = null
    },
    toggleMenu(i: number) {
      this.openMenu = this.openMenu === i ? null : i
    },
    pickOf(r: OligomerRow, i: number): number {
      return this.picks[i] ?? r.pick ?? 0
    },
    pickFit(i: number, k: number) {
      this.picks = { ...this.picks, [i]: k }
      this.openMenu = null
      this.send({ op: 'fit', row: i, index: k })
    },
    pickChip(i: number, id: string) {
      this.selected = [i, id]
      this.send({ op: 'structure', row: i, id })
    },
    isSelected(i: number, id: string): boolean {
      return this.selected !== null && this.selected[0] === i && this.selected[1] === id
    },
    shownChips(r: OligomerRow, i: number): StructureChip[] {
      const chips = r.chips ?? []
      return this.allChips[i] ? chips : chips.slice(0, CHIPS_SHOWN)
    },
    rowClass(r: OligomerRow, i: number): string {
      return [this.selected && this.selected[0] === i ? 'sel' : '', r.inside === false ? 'dim' : ''].join(' ')
    },
    copyTotal(r: OligomerRow): number {
      return r.copies.reduce((a, c) => a + c[1], 0)
    },
    ringOf(r: OligomerRow): { x: number; y: number; r: number; color: string }[] {
      return ringUnits(r.copies, 26)
    },
    // Isolation window axis: the window with 1.5 m/z on each side
    wx(v: number | null): number {
      const lo = (this.win.low ?? 0) - 1.5
      const hi = (this.win.high ?? 0) + 1.5
      const x = Math.min(Math.max(v ?? lo, lo), hi)
      return +(6 + ((x - lo) / (hi - lo)) * (this.windowW - 12)).toFixed(1)
    },
    gapOf(r: OligomerRow): { mz: number; da: number; side: 'below' | 'above' } | null {
      if (r.in_window !== false || this.win.low == null || this.win.high == null) return null
      return windowGap(r, this.win.low, this.win.high)
    },
    countOf(group: string): number {
      return this.rows.filter((r) => r.group === group).length
    },
    outside(mz: number): boolean {
      return mz < (this.win.low ?? 0) - 1.5 || mz > (this.win.high ?? 0) + 1.5
    },
    arrow(r: OligomerRow, i: number): { x0: number; x1: number; dir: number } | null {
      if (r.mz == null || this.outside(r.mz)) return null
      const shifted = i in this.picks ? shiftedMz(r, this.picks[i]) : (r.shifted ?? null)
      if (shifted == null) return null
      const x0 = this.wx(r.mz)
      const x1 = this.wx(shifted)
      if (Math.abs(x1 - x0) <= 6) return null
      return { x0, x1, dir: x1 > x0 ? 1 : -1 }
    },
    sx(sp: OligomerSpectrum, v: number): number {
      return +(4 + ((v - sp.low) / (sp.high - sp.low)) * (this.specW - 8)).toFixed(1)
    },
    sy(sp: OligomerSpectrum, intensity: number): number {
      return +(SPEC_H - (intensity / (sp.top || 1)) * (SPEC_H - 10)).toFixed(1)
    },
    roleColor(role: ChargeState['role']): string {
      return role === 'own' ? 'var(--own)' : role === 'shared' ? 'var(--shared)' : 'var(--found)'
    },
    stateTip(st: ChargeState): string {
      return (
        `${st.z}+ at m/z ${fmt(st.mz, 2)}` +
        (st.found != null ? ': found' : ': expected, not found') +
        (st.role === 'shared' ? ' (a smaller unit has this state too)' : '')
      )
    },
  },
})
</script>

<style scoped>
.oligomer-table {
  color: var(--text);
  font-size: 13px;
}
.head .headline {
  font-weight: 600;
  font-size: 15px;
}
.head .caption {
  font-size: 12.5px;
  color: var(--muted);
}
/* A table wider than the frame scrolls inside it instead of leaving it */
.scroll {
  overflow-x: auto;
}
table {
  border-collapse: collapse;
  width: 100%;
}
th {
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--muted);
  text-align: left;
  padding: 4px 8px;
  border-bottom: 1px solid var(--border);
  font-weight: 600;
  white-space: nowrap;
}
td {
  padding: 4px 8px;
  border-bottom: 1px solid color-mix(in srgb, var(--border) 50%, transparent);
  vertical-align: middle;
}
tr.sel td {
  background: color-mix(in srgb, var(--own) 8%, transparent);
}
tr.sel td:first-child {
  box-shadow: inset 3px 0 var(--own);
}
.tabs {
  display: flex;
  gap: 2px;
  border-bottom: 1px solid var(--border);
  margin-bottom: 4px;
}
.tabs button {
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--muted);
  padding: 6px 10px 5px;
  border-bottom: 2px solid transparent;
  margin-bottom: -1px;
  cursor: pointer;
}
.tabs button.on {
  color: var(--primary);
  border-bottom-color: var(--primary);
}
.tabs .n {
  font-size: 10px;
  margin-left: 3px;
  padding: 0 5px;
  border-radius: 8px;
  background: color-mix(in srgb, var(--text) 8%, transparent);
}
tr.grp td {
  font-size: 10.5px;
  color: var(--muted);
  text-transform: uppercase;
  letter-spacing: 0.05em;
  padding-top: 10px;
  border-bottom: none;
  background: none;
}
tr.dim td.c {
  opacity: 0.55;
}
tr.top td {
  border-bottom: none;
  padding-bottom: 0;
}
tr.sub td {
  padding-top: 1px;
  padding-bottom: 6px;
}
.d {
  display: inline-block;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  margin-right: 2px;
  vertical-align: middle;
}
.ring {
  vertical-align: middle;
}
.mono,
.pill,
.chip,
.ad,
.ad0,
.pick,
.menu div,
svg text {
  font-family: 'JetBrains Mono', Menlo, monospace;
}
.mono {
  font-size: 12px;
}
.na {
  color: var(--muted);
  font-size: 12px;
}
.pill {
  font-size: 11.5px;
  padding: 1px 7px;
  border-radius: 9px;
  white-space: nowrap;
}
.good {
  background: #dcf5ea;
  color: #0e7a52;
}
.warn {
  background: #fff1dd;
  color: #a45a00;
}
.chip {
  display: inline-block;
  font-size: 11.5px;
  padding: 1px 6px;
  margin: 1px 3px 1px 0;
  border-radius: 4px;
  border: 1px solid color-mix(in srgb, var(--primary) 50%, transparent);
  color: var(--primary);
  background: none;
  cursor: pointer;
}
.chip:hover {
  background: color-mix(in srgb, var(--primary) 12%, transparent);
}
.chip.on {
  background: var(--primary);
  color: #fff;
}
.chip.grey {
  border-color: var(--border);
  color: var(--muted);
}
.chip.grey.on {
  background: var(--muted);
  color: var(--bg);
}
.more {
  font-size: 11px;
  color: var(--muted);
  cursor: pointer;
  border: none;
  background: none;
  padding: 0 2px;
}
.adl {
  font-size: 11px;
  line-height: 1.45;
  margin-top: -1px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  column-gap: 4px;
}
.adl > .menu {
  flex-basis: 100%;
}
.adl > span {
  white-space: nowrap;
}
.ad {
  color: var(--adduct);
}
.ad0 {
  color: var(--muted);
}
.wz {
  color: var(--muted);
  margin-right: 3px;
}
.wgap {
  color: var(--muted);
  font-size: 11px;
  white-space: nowrap;
}
.alt {
  color: #a45a00;
}
.pick {
  color: var(--adduct);
  border: 1px solid color-mix(in srgb, var(--adduct) 45%, transparent);
  border-radius: 4px;
  padding: 0 4px;
  background: color-mix(in srgb, var(--adduct) 8%, transparent);
  cursor: pointer;
  font-size: 11px;
}
.pick b {
  font-weight: 400;
  color: var(--muted);
}
.menu {
  margin: 3px 0 2px;
  border: 1px solid var(--border);
  border-radius: 5px;
  background: var(--bg);
  max-width: 260px;
  max-height: 170px;
  overflow-y: auto;
}
.menu div {
  padding: 2px 7px;
  cursor: pointer;
  font-size: 11px;
  white-space: nowrap;
}
.menu div:hover {
  background: color-mix(in srgb, var(--adduct) 12%, transparent);
}
.menu div.cur {
  font-weight: 700;
  color: var(--adduct);
}
.menu div.none {
  color: var(--muted);
  border-top: 1px solid var(--border);
}
.menu .err {
  color: var(--muted);
  float: right;
  margin-left: 10px;
}
.gap {
  display: inline-block;
  width: 10px;
}
.win {
  fill: color-mix(in srgb, var(--primary) 12%, transparent);
  stroke: color-mix(in srgb, var(--primary) 35%, transparent);
}
.peak {
  stroke: var(--own);
  stroke-width: 1.6;
}
.shift {
  stroke: var(--adduct);
  stroke-width: 1.8;
}
.shift-head {
  fill: var(--adduct);
}
.bare {
  fill: var(--text);
  stroke: var(--bg);
}
.muted-fill {
  fill: var(--muted);
}
.axis {
  stroke: var(--border);
}
.raw {
  stroke: color-mix(in srgb, var(--text) 30%, transparent);
  stroke-width: 1;
}
.hollow {
  fill: var(--bg);
}
</style>
