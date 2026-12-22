/**
 * The panel view for views that each live in a frame of their own.
 *
 * Full screen used to put one view's frame in full screen, which shows that
 * view alone. Here the page holding the frames goes full screen instead, and
 * the frames are laid over it as tiles, in one of three view modes: the view
 * alone; side by side, the view over the full height of one part of the
 * screen and the page's other views as tiles on the other; or every view linked to it (its panel),
 * which the viewer can arrange (layout, order by dragging a tile's header, the
 * main tile's width, hiding a tile).
 *
 * Frames are only moved with CSS, never in the DOM: a frame moved in the DOM
 * reloads. This needs the frames to come from the page's own origin, as
 * Streamlit's components do; otherwise `panelAvailable()` is false and the view
 * falls back to its own full screen. Nothing here knows Streamlit: any page that
 * puts views in same-origin frames gets the panel.
 *
 * A view marks itself with `registerView`; the frame being a tile is told to it
 * by the `data-insight-tile` attribute on its frame and an `insight-tile` event
 * (see utils/fullscreen.ts, which sizes the view to the tile).
 */
import { arrange, clampRatio, fitGrid, hitTest, PANEL_LAYOUTS, type PanelLayout, type Rect } from './layout'
import { linkedViews } from './links'

/** What a view tells the page about itself (core/panel.py sends it). */
export interface ViewInfo {
  key: string
  title: string
  identifiers: string[]
  /** The app's colours and font, for the panel's toolbar. */
  theme?: PanelTheme
}

export interface PanelTheme {
  backgroundColor?: string
  secondaryBackgroundColor?: string
  textColor?: string
  primaryColor?: string
  font?: string
}

interface Tile {
  info: ViewInfo
  frame: HTMLIFrameElement
}

/** The arrangement kept per panel for the browser session. */
interface Arrangement {
  /** How the view is shown: alone, beside the page, or with its linked panel. */
  mode: ViewMode
  layout: PanelLayout
  order: string[]
  hidden: string[]
  ratio: number
  /** Share of the width the view takes beside the page. */
  sideRatio: number
  /** Which side of the screen the view takes beside the others. */
  viewSide: 'left' | 'right'
  /** Order of the views beside the view, side by side (page order when empty). */
  sideOrder: string[]
  /** Views hidden from the side half. */
  sideHidden: string[]
  /** Linked views floating over the view (alone or side by side), front last. */
  floating: string[]
  /** Where each floating view sits, as shares of the window. */
  floatRects: Record<string, Rect>
}

/**
 * The view modes of full screen: the view alone; the view on one side and the
 * page, without it, on the other; or the view with every view linked to it.
 */
export type ViewMode = 'single' | 'side' | 'panel'

const VIEW_PROPERTY = '__insightView'
const PANEL_PROPERTY = '__insightPanel'
export const TILE_ATTRIBUTE = 'data-insight-tile'
export const TILE_EVENT = 'insight-tile'
const BAR_HEIGHT = 44
const HEADER_HEIGHT = 28
const GAP = 8
const MARGIN = 8
/** Stacking: tiles, then their headers, then floating windows (each above its frame), then the bar. */
const TILE_Z = 2147482800
const FLOAT_Z = 2147482900
/** Smallest floating window: room for a view's toolbar and a plot or structure below it. */
const FLOAT_MIN_WIDTH = 300
const FLOAT_MIN_HEIGHT = 220

type ViewWindow = Window & {
  [VIEW_PROPERTY]?: ViewInfo
  [PANEL_PROPERTY]?: FramePanel
}

/** Make this frame's view known to the page. */
export function registerView(info: ViewInfo): void {
  ;(window as ViewWindow)[VIEW_PROPERTY] = info
}

function ownInfo(): ViewInfo | undefined {
  return (window as ViewWindow)[VIEW_PROPERTY]
}

/** The page around this frame, when its document can be reached. */
function hostWindow(): ViewWindow | null {
  try {
    if (typeof window === 'undefined' || window.parent === window || !window.frameElement) return null
    const host = window.parent as ViewWindow
    void host.document.body
    return host
  } catch {
    return null
  }
}

/** Whether this view can open the panel view (else it uses its own full screen). */
export function panelAvailable(): boolean {
  const host = hostWindow()
  return !!host && !!ownInfo() && host.document.fullscreenEnabled !== false
}

/** The panel open on the page, if any. */
export function openPanel(): FramePanel | undefined {
  const panel = hostWindow()?.[PANEL_PROPERTY]
  return panel && panel.isOpen() ? panel : undefined
}

/** Open full screen on this view, with its panel a click away. */
export function openFullscreenPanel(): boolean {
  const host = hostWindow()
  const info = ownInfo()
  if (!host || !info || !window.frameElement) return false
  host[PANEL_PROPERTY]?.close()
  const panel = new FramePanel(host, info)
  host[PANEL_PROPERTY] = panel
  return panel.open()
}

/** Every view in a frame of the page that is shown, in page order. */
function pageViews(host: Window): Tile[] {
  const tiles: Tile[] = []
  host.document.querySelectorAll('iframe').forEach((frame) => {
    let info: ViewInfo | undefined
    try {
      info = (frame.contentWindow as ViewWindow | null)?.[VIEW_PROPERTY]
    } catch {
      return
    }
    // Frames in a closed tab or expander have no box and cannot be shown
    if (info && (frame.getClientRects().length > 0 || frame.hasAttribute(TILE_ATTRIBUTE))) {
      tiles.push({ info, frame })
    }
  })
  return tiles
}

function notifyFrame(frame: HTMLIFrameElement): void {
  try {
    frame.contentWindow?.dispatchEvent(new Event(TILE_EVENT))
  } catch {
    // A frame of another origin is never a tile
  }
}

export class FramePanel {
  private readonly host: ViewWindow
  private readonly doc: Document
  private readonly start: ViewInfo
  private tiles: Tile[] = []
  /** Every view on the page, linked or not (the side-by-side mode shows them all). */
  private all: Tile[] = []
  /** The view shown alone in single mode. */
  private current: string
  private arrangement: Arrangement
  private storageKey = ''
  private style: HTMLStyleElement | null = null
  private ui: HTMLDivElement | null = null
  private shown: { tile: Tile; rect: Rect }[] = []
  private opened = false
  /** Index in `shown` of the first floating view. */
  private floatStart = 0
  private menuOpen = false
  /** One layer per floating window for its header, stacked with its frame. */
  private readonly floatLayers: HTMLElement[] = []
  private readonly cleanups: (() => void)[] = []

  constructor(host: ViewWindow, start: ViewInfo) {
    this.host = host
    this.doc = host.document
    this.start = start
    this.current = start.key
    this.arrangement = this.defaults([])
  }

  isOpen(): boolean {
    return this.opened
  }

  open(): boolean {
    this.discover()
    if (!this.tiles.some((t) => t.info.key === this.start.key)) return false
    this.restore()
    this.opened = true
    const root = this.doc.documentElement
    const request = root.requestFullscreen?.()
    if (!request) {
      this.opened = false
      return false
    }
    request.catch(() => this.close())
    this.listen()
    this.render()
    return true
  }

  close(): void {
    if (!this.opened) return
    this.opened = false
    this.cleanups.splice(0).forEach((cleanup) => cleanup())
    this.doc.documentElement.classList.remove('insight-panel-on', 'insight-panel-dragging')
    this.style?.remove()
    this.ui?.remove()
    this.floatLayers.splice(0).forEach((layer) => layer.remove())
    this.style = null
    this.ui = null
    const framed = this.all.map((t) => t.frame)
    this.shown = []
    this.tiles = []
    this.all = []
    for (const frame of framed) {
      frame.removeAttribute(TILE_ATTRIBUTE)
      notifyFrame(frame)
    }
    if (this.doc.fullscreenElement) void this.doc.exitFullscreen().catch(() => undefined)
    if (this.host[PANEL_PROPERTY] === this) delete this.host[PANEL_PROPERTY]
  }

  // ---------------------------------------------------------------- state

  /** The views of the panel: the start view and every view linked to it. */
  private discover(): boolean {
    const views = pageViews(this.host)
    const linked = linkedViews(
      views.map((t) => ({
        ...t,
        key: t.info.key,
        identifiers: t.info.identifiers,
      })),
      this.start.key,
    ).map(({ info, frame }) => ({ info, frame }))
    const changed = linked.length !== this.tiles.length || linked.some((t, i) => t.frame !== this.tiles[i]?.frame)
    // Frames that left the panel are views again
    for (const old of this.all) {
      if (!views.some((t) => t.frame === old.frame)) {
        old.frame.removeAttribute(TILE_ATTRIBUTE)
        notifyFrame(old.frame)
      }
    }
    this.tiles = linked
    const allChanged = views.length !== this.all.length || views.some((t, i) => t.frame !== this.all[i]?.frame)
    this.all = views
    return changed || allChanged
  }

  private restore(): void {
    const keys = this.tiles.map((t) => t.info.key)
    this.storageKey = `insight-panel:${[...keys].sort().join('|')}`
    let saved: Partial<Arrangement> = {}
    try {
      saved = JSON.parse(this.host.sessionStorage.getItem(this.storageKey) || '{}')
    } catch {
      saved = {}
    }
    const order = (saved.order || []).filter((k) => keys.includes(k))
    keys.forEach((k) => order.includes(k) || order.push(k))
    const defaults = this.defaults(keys)
    this.arrangement = {
      mode: saved.mode === 'side' || saved.mode === 'panel' ? saved.mode : 'single',
      layout: PANEL_LAYOUTS.some((l) => l.id === saved.layout) ? (saved.layout as PanelLayout) : defaults.layout,
      order,
      hidden: (saved.hidden || []).filter((k) => keys.includes(k)),
      ratio: clampRatio(saved.ratio ?? defaults.ratio),
      sideRatio: clampRatio(saved.sideRatio ?? defaults.sideRatio),
      viewSide: saved.viewSide === 'right' ? 'right' : 'left',
      sideOrder: Array.isArray(saved.sideOrder) ? saved.sideOrder : [],
      sideHidden: Array.isArray(saved.sideHidden) ? saved.sideHidden : [],
      floating: Array.isArray(saved.floating) ? saved.floating : [],
      floatRects: saved.floatRects && typeof saved.floatRects === 'object' ? saved.floatRects : {},
    }
    if (this.arrangement.mode === 'panel' && this.tiles.length <= 1) this.arrangement.mode = 'single'
  }

  private save(): void {
    try {
      this.host.sessionStorage.setItem(this.storageKey, JSON.stringify(this.arrangement))
    } catch {
      // Storage may be off; the arrangement then lasts while the panel is open
    }
  }

  private tile(key: string): Tile | undefined {
    return this.all.find((t) => t.info.key === key)
  }

  private visibleKeys(): string[] {
    return this.arrangement.order.filter((k) => this.tile(k) && !this.arrangement.hidden.includes(k))
  }

  private get mode(): ViewMode {
    return this.arrangement.mode
  }

  private setMode(mode: ViewMode, key?: string): void {
    if (key) this.current = key
    if (mode === 'panel' && this.arrangement.hidden.length === this.tiles.length) this.arrangement.hidden = []
    this.update({ mode })
  }

  private update(change: Partial<Arrangement>): void {
    Object.assign(this.arrangement, change)
    this.save()
    this.render()
  }

  private swap(from: string, to: string): void {
    if (this.mode === 'side') {
      if (from === this.current) return this.makeMain(to)
      if (to === this.current) return this.makeMain(from)
      const order = this.sideOrderAll()
      const a = order.indexOf(from)
      const b = order.indexOf(to)
      if (a < 0 || b < 0) return
      ;[order[a], order[b]] = [order[b], order[a]]
      return this.update({ sideOrder: order })
    }
    const order = [...this.arrangement.order]
    const a = order.indexOf(from)
    const b = order.indexOf(to)
    if (a < 0 || b < 0 || a === b) return
    ;[order[a], order[b]] = [order[b], order[a]]
    this.update({ order })
  }

  private toFront(key: string): void {
    this.update({
      order: [key, ...this.arrangement.order.filter((k) => k !== key)],
    })
  }

  private hide(key: string): void {
    if (this.mode === 'side') return this.update({ sideHidden: [...this.arrangement.sideHidden, key] })
    if (this.visibleKeys().length <= 1) return
    this.update({ hidden: [...this.arrangement.hidden, key] })
  }

  private unhide(key: string): void {
    if (this.mode === 'side') return this.update({ sideHidden: this.arrangement.sideHidden.filter((k) => k !== key) })
    this.update({ hidden: this.arrangement.hidden.filter((k) => k !== key) })
  }

  private reset(): void {
    this.update({ ...this.defaults(this.tiles.map((t) => t.info.key)), mode: this.mode })
  }

  private defaults(order: string[]): Arrangement {
    return {
      mode: 'single',
      layout: this.defaultLayout(),
      order,
      hidden: [],
      ratio: 0.62,
      sideRatio: 0.5,
      viewSide: 'left',
      sideOrder: [],
      sideHidden: [],
      floating: [],
      floatRects: {},
    }
  }

  /** Up to three views fit beside a large one; more share the screen evenly. */
  private defaultLayout(): PanelLayout {
    return this.tiles.length > 3 ? 'grid' : 'focus'
  }

  // ---------------------------------------------------------------- events

  private listen(): void {
    const onFullscreen = (): void => {
      if (!this.doc.fullscreenElement) this.close()
      else this.render()
    }
    const onResize = (): void => this.render()
    const onKey = (event: KeyboardEvent): void => {
      if (event.key !== 'Escape' || !this.opened) return
      if (this.menuOpen) {
        this.menuOpen = false
        this.render()
      } else this.close()
    }
    this.doc.addEventListener('fullscreenchange', onFullscreen)
    this.host.addEventListener('resize', onResize)
    this.doc.addEventListener('keydown', onKey)
    // A click elsewhere closes the floating menu
    const onPointer = (event: PointerEvent): void => {
      if (!this.menuOpen) return
      const target = event.target as HTMLElement | null
      if (target?.closest('.ip-menu, [data-testid="panel-windows"]')) return
      this.closeMenu()
    }
    this.doc.addEventListener('pointerdown', onPointer)
    // A click in a view moves the focus into its frame: the page loses it
    const onBlur = (): void => {
      if (!this.menuOpen) return
      this.closeMenu()
    }
    this.host.addEventListener('blur', onBlur)
    this.cleanups.push(() => this.host.removeEventListener('blur', onBlur))
    this.cleanups.push(() => this.doc.removeEventListener('pointerdown', onPointer))
    // A rerun may replace a frame (or show a view that was hidden): pick it up
    const timer = this.host.setInterval(() => {
      if (this.discover()) {
        if (!this.tile(this.current)) this.current = this.tiles[0]?.info.key ?? this.current
        if (this.tiles.length === 0) this.close()
        else {
          this.restoreOrderKeys()
          this.render()
        }
      }
    }, 1000)
    this.cleanups.push(
      () => this.doc.removeEventListener('fullscreenchange', onFullscreen),
      () => this.host.removeEventListener('resize', onResize),
      () => this.doc.removeEventListener('keydown', onKey),
      () => this.host.clearInterval(timer),
    )
  }

  /**
   * Close the floating menu without drawing the bar again: the press that
   * closes it may start a drag (a window's grip or header), which a redraw
   * would take from under the pointer.
   */
  private closeMenu(): void {
    this.menuOpen = false
    this.ui?.querySelector('.ip-menu')?.remove()
    this.ui?.querySelector('[data-testid="panel-windows"]')?.setAttribute('aria-pressed', 'false')
  }

  /** Keep the order listing every view of the panel after the views changed. */
  private restoreOrderKeys(): void {
    const keys = this.tiles.map((t) => t.info.key)
    const order = this.arrangement.order.filter((k) => keys.includes(k))
    keys.forEach((k) => order.includes(k) || order.push(k))
    this.arrangement.order = order
  }

  // ---------------------------------------------------------------- drawing

  private get theme(): Required<PanelTheme> {
    const t = this.start.theme || {}
    return {
      backgroundColor: t.backgroundColor || '#ffffff',
      secondaryBackgroundColor: t.secondaryBackgroundColor || '#f0f2f6',
      textColor: t.textColor || '#31333f',
      primaryColor: t.primaryColor || '#ff4b4b',
      font: t.font || '"Source Sans Pro", sans-serif',
    }
  }

  private el<K extends keyof HTMLElementTagNameMap>(
    tag: K,
    className: string,
    text?: string,
  ): HTMLElementTagNameMap[K] {
    const element = this.doc.createElement(tag)
    element.className = className
    if (text !== undefined) element.textContent = text
    return element
  }

  private button(
    label: string,
    title: string,
    run: () => void,
    options: { pressed?: boolean; disabled?: boolean; testId?: string } = {},
  ): HTMLButtonElement {
    const b = this.el('button', 'ip-btn', label)
    b.type = 'button'
    b.title = title
    b.setAttribute('aria-label', title)
    if (options.pressed !== undefined) b.setAttribute('aria-pressed', String(options.pressed))
    if (options.disabled) b.disabled = true
    if (options.testId) b.dataset.testid = options.testId
    b.addEventListener('click', (event) => {
      event.stopPropagation()
      run()
    })
    return b
  }

  private render(): void {
    if (!this.opened) return
    const width = this.host.innerWidth
    const height = this.host.innerHeight
    const area: Rect = {
      x: MARGIN,
      y: BAR_HEIGHT,
      width: width - 2 * MARGIN,
      height: height - BAR_HEIGHT - MARGIN,
    }

    const panel = this.mode === 'panel' && this.tiles.length > 1
    const side = this.mode === 'side'
    let keys = panel ? this.visibleKeys() : [this.current]
    let rects: Rect[]
    if (side) {
      // Beside the view, the page's other views as tiles, in as many columns
      // as their half has room for
      const [view, rest] = this.sideRects(area)
      const others = this.sideKeys()
      keys = [this.current, ...others]
      rects = [view, ...fitGrid(others.length, rest, { gap: GAP })]
    } else {
      rects = arrange(keys.length, this.arrangement.layout, area, {
        gap: GAP,
        ratio: this.arrangement.ratio,
      })
    }
    // Linked views floating over the view, as windows the viewer moves
    const floats = this.floatingKeys()
    keys = [...keys, ...floats]
    rects = [...rects, ...floats.map((k) => this.floatRect(k))]
    this.shown = keys.map((key, i) => ({ tile: this.tile(key) as Tile, rect: rects[i] })).filter((s) => s.tile)
    this.floatStart = this.shown.length - floats.length

    // Frames: mark the tiles, place them with a style sheet (Streamlit sets a
    // frame's height on the element as the view grows; the sheet's !important wins)
    const rules: string[] = [this.baseCss()]
    this.all.forEach((tile) => {
      const index = this.shown.findIndex((s) => s.tile === tile)
      if (index < 0) {
        if (tile.frame.hasAttribute(TILE_ATTRIBUTE)) {
          tile.frame.removeAttribute(TILE_ATTRIBUTE)
          notifyFrame(tile.frame)
        }
        return
      }
      const { rect } = this.shown[index]
      const floating = index >= this.floatStart
      const headed = panel || side || floating
      const top = headed ? rect.y + HEADER_HEIGHT : rect.y
      const frameHeight = headed ? rect.height - HEADER_HEIGHT : rect.height
      // Floating windows above the tiles, the front one last; all below the bar and headers
      const z = floating ? FLOAT_Z + (index - this.floatStart) * 2 + 1 : TILE_Z
      rules.push(
        `iframe[${TILE_ATTRIBUTE}="${index}"]{visibility:visible!important;position:fixed!important;` +
          `left:${rect.x}px!important;top:${top}px!important;width:${rect.width}px!important;` +
          `height:${frameHeight}px!important;max-width:none!important;min-width:0!important;margin:0!important;` +
          `z-index:${z}!important;border:0!important;background:${this.theme.backgroundColor}!important;` +
          `${headed ? `border-radius:0 0 6px 6px;outline:1px solid ${this.border()};` : ''}` +
          `${floating ? 'box-shadow:0 10px 30px rgba(0,0,0,.28);' : ''}}`,
      )
    })
    if (!this.style) {
      this.style = this.doc.createElement('style')
      this.style.id = 'insight-panel-style'
      this.doc.head.appendChild(this.style)
    }
    this.style.textContent = rules.join('\n')
    this.doc.documentElement.classList.add('insight-panel-on')
    this.shown.forEach(({ tile }, index) => {
      const value = String(index)
      if (tile.frame.getAttribute(TILE_ATTRIBUTE) !== value) tile.frame.setAttribute(TILE_ATTRIBUTE, value)
    })
    // Read the layout so that the frames have their new size, then tell them
    void this.doc.documentElement.offsetHeight
    this.shown.forEach(({ tile }) => notifyFrame(tile.frame))

    this.drawUi(panel, side)
  }

  /** Every view of the page in the side half's order (the saved one, then page order). */
  private sideOrderAll(): string[] {
    const keys = this.all.map((t) => t.info.key)
    const order = this.arrangement.sideOrder.filter((k) => keys.includes(k))
    keys.forEach((k) => order.includes(k) || order.push(k))
    return order
  }

  /** The views shown beside the view, side by side. */
  private sideKeys(): string[] {
    const floating = this.floatingKeys()
    return this.sideOrderAll().filter(
      (k) => k !== this.current && !this.arrangement.sideHidden.includes(k) && !floating.includes(k),
    )
  }

  /** The linked views floating over the view, back to front. */
  private floatingKeys(): string[] {
    if (this.mode === 'panel') return []
    const linked = this.tiles.map((t) => t.info.key)
    return this.arrangement.floating.filter((k) => k !== this.current && linked.includes(k))
  }

  /** Where a floating view sits, in pixels; a new one opens lower right, offset from the others. */
  private floatRect(key: string): Rect {
    const w = this.host.innerWidth
    const h = this.host.innerHeight
    const share = this.arrangement.floatRects[key]
    const n = this.arrangement.floating.indexOf(key)
    const r = share
      ? { x: share.x * w, y: share.y * h, width: share.width * w, height: share.height * h }
      : {
          // Corners first (lower right, upper right, lower left), then cascading
          x: w * ([0.61, 0.61, 0.02][n] ?? 0.3 + 0.03 * (n - 3)),
          y: h * ([0.5, 0.1, 0.5][n] ?? 0.25 + 0.04 * (n - 3)),
          width: w * 0.37,
          height: h * 0.43,
        }
    const width = Math.min(Math.max(r.width, FLOAT_MIN_WIDTH), w - 2 * MARGIN)
    const height = Math.min(Math.max(r.height, FLOAT_MIN_HEIGHT), h - BAR_HEIGHT - MARGIN)
    return {
      x: Math.round(Math.min(Math.max(r.x, MARGIN), w - width - MARGIN)),
      y: Math.round(Math.min(Math.max(r.y, BAR_HEIGHT), h - height - MARGIN)),
      width: Math.round(width),
      height: Math.round(height),
    }
  }

  private setFloatRect(key: string, r: Rect): void {
    const w = this.host.innerWidth
    const h = this.host.innerHeight
    const floatRects = {
      ...this.arrangement.floatRects,
      [key]: { x: r.x / w, y: r.y / h, width: r.width / w, height: r.height / h },
    }
    this.update({ floatRects })
  }

  /** Show or remove a linked view as a floating window. */
  private toggleFloating(key: string): void {
    const floating = this.arrangement.floating.includes(key)
      ? this.arrangement.floating.filter((k) => k !== key)
      : [...this.arrangement.floating, key]
    this.update({ floating })
  }

  /** A floating view becomes the view; the view floats where it was. */
  private floatToMain(key: string): void {
    const old = this.current
    const floating = this.arrangement.floating.map((k) => (k === key ? old : k))
    const floatRects = { ...this.arrangement.floatRects }
    if (floatRects[key]) floatRects[old] = floatRects[key]
    if (this.mode === 'side') {
      const order = this.sideOrderAll()
      const a = order.indexOf(key)
      const b = order.indexOf(old)
      if (a >= 0 && b >= 0) [order[a], order[b]] = [order[b], order[a]]
      this.arrangement.sideOrder = order
    }
    this.current = key
    this.update({ floating, floatRects })
  }

  /** Side by side: `key` becomes the large view, the large view takes its place. */
  private makeMain(key: string): void {
    const order = this.sideOrderAll()
    const a = order.indexOf(key)
    const b = order.indexOf(this.current)
    if (a >= 0 && b >= 0) [order[a], order[b]] = [order[b], order[a]]
    this.current = key
    this.update({ sideOrder: order, sideHidden: this.arrangement.sideHidden.filter((k) => k !== key) })
  }

  /** The view's and the others' rectangles in the side-by-side mode. */
  private sideRects(area: Rect): [Rect, Rect] {
    const viewWidth = Math.round((area.width - GAP) * this.arrangement.sideRatio)
    const pageWidth = area.width - GAP - viewWidth
    const left = this.arrangement.viewSide === 'left'
    const view = { x: left ? area.x : area.x + pageWidth + GAP, y: area.y, width: viewWidth, height: area.height }
    const page = { x: left ? area.x + viewWidth + GAP : area.x, y: area.y, width: pageWidth, height: area.height }
    return [view, page]
  }

  private border(): string {
    return `color-mix(in srgb, ${this.theme.textColor} 18%, transparent)`
  }

  private baseCss(): string {
    const t = this.theme
    return `
html.insight-panel-on, html.insight-panel-on body { overflow: hidden !important; background: ${t.backgroundColor} !important; }
html.insight-panel-on body { visibility: hidden !important; }
html.insight-panel-on .insight-panel-ui { visibility: visible !important; }
html.insight-panel-dragging iframe[${TILE_ATTRIBUTE}] { pointer-events: none !important; }
.insight-panel-ui { position: fixed; inset: 0; z-index: 2147483001; pointer-events: none; font-family: ${t.font}; color: ${t.textColor}; font-size: 14px; }
.insight-panel-ui * { box-sizing: border-box; }
.insight-panel-ui .ip-bar { position: absolute; left: 0; right: 0; top: 0; height: ${BAR_HEIGHT}px; display: flex; align-items: center; gap: 8px; padding: 0 ${MARGIN}px; pointer-events: auto; }
.insight-panel-ui .ip-title { font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 30vw; }
.insight-panel-ui .ip-group { display: inline-flex; border: 1px solid ${this.border()}; border-radius: 8px; overflow: hidden; }
.insight-panel-ui .ip-group .ip-btn { border: 0; border-radius: 0; }
.insight-panel-ui .ip-group .ip-btn + .ip-btn { border-left: 1px solid ${this.border()}; }
.insight-panel-ui .ip-btn { font: inherit; color: inherit; background: ${t.backgroundColor}; border: 1px solid ${this.border()}; border-radius: 8px; padding: 4px 10px; cursor: pointer; white-space: nowrap; line-height: 20px; }
.insight-panel-ui .ip-btn:hover:not(:disabled) { background: color-mix(in srgb, ${t.primaryColor} 10%, ${t.backgroundColor}); }
.insight-panel-ui .ip-btn[aria-pressed="true"] { background: color-mix(in srgb, ${t.primaryColor} 18%, ${t.backgroundColor}); color: ${t.primaryColor}; font-weight: 600; }
.insight-panel-ui .ip-btn:disabled { opacity: .45; cursor: default; }
.insight-panel-ui .ip-chip { border-style: dashed; }
.insight-panel-ui .ip-spacer { flex: 1; }
.insight-panel-ui .ip-hint { opacity: .65; font-size: 12px; white-space: nowrap; }
.insight-panel-ui .ip-header { position: absolute; height: ${HEADER_HEIGHT}px; display: flex; align-items: center; gap: 4px; padding: 0 4px 0 8px; background: ${t.secondaryBackgroundColor}; border: 1px solid ${this.border()}; border-bottom: 0; border-radius: 6px 6px 0 0; pointer-events: auto; cursor: grab; user-select: none; touch-action: none; }
.insight-panel-ui .ip-header .ip-name { flex: 1; font-size: 13px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.insight-panel-ui .ip-header .ip-grip { opacity: .5; letter-spacing: -2px; }
.insight-panel-ui .ip-header .ip-btn { padding: 0 6px; border: 0; background: transparent; font-size: 12px; line-height: 22px; }
.insight-panel-ui .ip-drop { position: absolute; border: 2px dashed ${t.primaryColor}; border-radius: 6px; background: color-mix(in srgb, ${t.primaryColor} 8%, transparent); pointer-events: none; }
.insight-panel-ui .ip-ghost { position: absolute; padding: 4px 10px; border-radius: 6px; background: ${t.primaryColor}; color: #fff; font-weight: 600; pointer-events: none; box-shadow: 0 4px 14px rgba(0,0,0,.25); }
.insight-panel-ui .ip-float { cursor: move; background: color-mix(in srgb, ${t.primaryColor} 12%, ${t.secondaryBackgroundColor}); }
.insight-panel-ui .ip-resize { position: absolute; width: 14px; height: 14px; cursor: nwse-resize; pointer-events: auto; touch-action: none; background: linear-gradient(135deg, transparent 50%, color-mix(in srgb, ${t.textColor} 45%, transparent) 50%); border-radius: 0 0 6px 0; }
.insight-panel-ui .ip-menu { position: absolute; display: flex; flex-direction: column; min-width: 220px; padding: 6px; background: ${t.backgroundColor}; border: 1px solid ${this.border()}; border-radius: 8px; box-shadow: 0 8px 24px rgba(0,0,0,.18); pointer-events: auto; }
.insight-panel-ui .ip-menu-title { font-size: 12px; opacity: .65; padding: 2px 8px 6px; }
.insight-panel-ui .ip-menu .ip-menu-item { border: 0; text-align: left; border-radius: 6px; }
.insight-panel-ui .ip-gutter { position: absolute; width: ${GAP}px; cursor: col-resize; pointer-events: auto; touch-action: none; }
.insight-panel-ui .ip-gutter:hover, .insight-panel-ui .ip-gutter.ip-active { background: color-mix(in srgb, ${t.primaryColor} 35%, transparent); border-radius: 4px; }
`
  }

  private drawUi(panel: boolean, side: boolean): void {
    if (!this.ui) {
      this.ui = this.el('div', 'insight-panel-ui')
      this.ui.dataset.testid = 'insight-panel'
      this.doc.body.appendChild(this.ui)
    }
    const ui = this.ui
    ui.replaceChildren()
    this.floatLayers.splice(0).forEach((layer) => layer.remove())

    // The bar: which view or panel, switch, layouts, hidden views, exit
    const bar = this.el('div', 'ip-bar')
    const currentTitle = this.tile(this.current)?.info.title ?? this.start.title
    bar.appendChild(this.el('span', 'ip-title', panel ? 'Linked panel' : currentTitle))
    const linkedCount = this.tiles.length
    const modes = this.el('span', 'ip-group')
    modes.append(
      this.button('This view', 'Show this view alone', () => this.setMode('single'), {
        pressed: !panel && !side,
        testId: 'panel-single',
      }),
      this.button(
        'Side by side',
        'This view on one half, the rest of the page on the other',
        () => this.setMode('side'),
        {
          pressed: side,
          testId: 'panel-side',
        },
      ),
      this.button(
        `Linked panel (${linkedCount})`,
        linkedCount > 1
          ? 'Show every view linked to this one and arrange them'
          : 'No other view on the page is linked to this one',
        () => this.setMode('panel'),
        { pressed: panel, disabled: linkedCount <= 1, testId: 'panel-linked' },
      ),
    )
    bar.appendChild(modes)
    if (side) {
      const left = this.arrangement.viewSide === 'left'
      bar.appendChild(
        this.button(
          '⇄ Swap sides',
          `Put the view on the ${left ? 'right' : 'left'}`,
          () => this.update({ viewSide: left ? 'right' : 'left' }),
          { testId: 'panel-swap-sides' },
        ),
      )
      this.hiddenChips(bar, this.arrangement.sideHidden)
      bar.appendChild(this.el('span', 'ip-hint', 'Drag a title to swap views, the divider to resize'))
    }
    if (panel) {
      const layouts = this.el('span', 'ip-group')
      for (const layout of PANEL_LAYOUTS) {
        layouts.appendChild(
          this.button(layout.label, layout.title, () => this.update({ layout: layout.id }), {
            pressed: this.arrangement.layout === layout.id,
            testId: `panel-layout-${layout.id}`,
          }),
        )
      }
      bar.appendChild(layouts)
      this.hiddenChips(bar, this.arrangement.hidden)
      bar.appendChild(this.el('span', 'ip-hint', 'Drag a title to swap views'))
    }
    if (!panel) this.floatingMenu(bar, ui)
    bar.appendChild(this.el('span', 'ip-spacer'))
    if (panel || side) bar.appendChild(this.button('Reset', 'Back to the first arrangement', () => this.reset()))
    bar.appendChild(
      this.button('✕ Exit full screen', 'Exit full screen (Esc)', () => this.close(), { testId: 'panel-exit' }),
    )
    ui.appendChild(bar)

    // Tile headers and dividers on a layer of their own, right above the tiles
    // and below the floating windows, which would otherwise show them through
    const tileLayer = this.el('div', 'insight-panel-ui')
    tileLayer.style.zIndex = String(TILE_Z + 1)
    this.doc.body.appendChild(tileLayer)
    this.floatLayers.push(tileLayer)

    // The divider between the view and the page sets the view's width
    if (side) {
      const [view, page] = this.sideRects({
        x: MARGIN,
        y: BAR_HEIGHT,
        width: this.host.innerWidth - 2 * MARGIN,
        height: this.host.innerHeight - BAR_HEIGHT - MARGIN,
      })
      const leftRect = view.x < page.x ? view : page
      tileLayer.appendChild(this.gutter(leftRect, 'side'))
    }

    // A header over each floating window: drag to move, make main, close; a
    // handle in its corner resizes it
    this.shown.slice(this.floatStart).forEach(({ tile, rect }, i) => this.drawFloat(tile, rect, this.floatStart + i))

    if (!panel && !side) return

    // A header over each tile: drag to swap, make main, show alone, hide
    this.shown.slice(0, this.floatStart).forEach(({ tile, rect }, index) => {
      const header = this.el('div', 'ip-header')
      header.dataset.testid = `panel-tile-${index}`
      Object.assign(header.style, {
        left: `${rect.x}px`,
        top: `${rect.y}px`,
        width: `${rect.width}px`,
      })
      header.title = 'Drag onto another view to swap them'
      header.append(this.el('span', 'ip-grip', '⋮⋮'), this.el('span', 'ip-name', tile.info.title))
      if (side ? index > 0 : this.arrangement.layout === 'focus' && index > 0) {
        const main = side ? () => this.makeMain(tile.info.key) : () => this.toFront(tile.info.key)
        header.appendChild(this.button('⤢ Main', 'Make this the large view', main))
      }
      header.appendChild(this.button('⛶ Alone', 'Show this view alone', () => this.setMode('single', tile.info.key)))
      if (side ? index > 0 : this.shown.length > 1)
        header.appendChild(this.button('✕', 'Hide this view', () => this.hide(tile.info.key)))
      header.addEventListener('pointerdown', (event) => this.startDrag(event, header, tile))
      tileLayer.appendChild(header)
    })

    // The focus layout's divider sets the main view's width
    if (panel && this.arrangement.layout === 'focus' && this.shown.length > 1) {
      tileLayer.appendChild(this.gutter(this.shown[0].rect, 'focus'))
    }
  }

  /** The Linked windows menu: linked views to open as windows over the view. */
  private floatingMenu(bar: HTMLElement, ui: HTMLElement): void {
    const candidates = this.tiles.filter((t) => t.info.key !== this.current)
    const count = this.floatingKeys().length
    const toggle = this.button(
      `▣ Linked windows${count ? ` (${count})` : ''} ▾`,
      candidates.length
        ? 'Open linked views as windows over this one'
        : 'No other view on the page is linked to this one',
      () => {
        this.menuOpen = !this.menuOpen
        this.render()
      },
      { pressed: this.menuOpen, disabled: candidates.length === 0, testId: 'panel-windows' },
    )
    bar.appendChild(toggle)
    if (!this.menuOpen || candidates.length === 0) return
    const menu = this.el('div', 'ip-menu')
    menu.dataset.testid = 'panel-windows-menu'
    menu.appendChild(this.el('div', 'ip-menu-title', 'Linked views'))
    for (const tile of candidates) {
      const on = this.arrangement.floating.includes(tile.info.key)
      const item = this.button(
        `${on ? '☑' : '☐'} ${tile.info.title}`,
        `${on ? 'Close' : 'Open'} ${tile.info.title} as a window`,
        () => this.toggleFloating(tile.info.key),
      )
      item.classList.add('ip-menu-item')
      item.setAttribute('role', 'menuitemcheckbox')
      item.setAttribute('aria-checked', String(on))
      menu.appendChild(item)
    }
    // Under its button, once the bar has laid out
    requestAnimationFrame(() => {
      const r = toggle.getBoundingClientRect()
      Object.assign(menu.style, { left: `${r.left}px`, top: `${r.bottom + 4}px` })
    })
    ui.appendChild(menu)
  }

  private drawFloat(tile: Tile, rect: Rect, index: number): void {
    // Its own layer right above its frame, so a window in front covers the header of one behind
    const ui = this.el('div', 'insight-panel-ui')
    ui.style.zIndex = String(FLOAT_Z + (index - this.floatStart) * 2 + 2)
    this.doc.body.appendChild(ui)
    this.floatLayers.push(ui)
    const key = tile.info.key
    const header = this.el('div', 'ip-header ip-float')
    header.dataset.testid = `panel-float-${index - this.floatStart}`
    Object.assign(header.style, { left: `${rect.x}px`, top: `${rect.y}px`, width: `${rect.width}px` })
    header.title = 'Drag to move'
    header.append(this.el('span', 'ip-grip', '⋮⋮'), this.el('span', 'ip-name', tile.info.title))
    header.appendChild(this.button('⤢ Main', 'Make this the large view', () => this.floatToMain(key)))
    header.appendChild(this.button('✕', 'Close this window', () => this.toggleFloating(key)))
    const grip = this.el('div', 'ip-resize')
    grip.title = 'Drag to resize'
    grip.dataset.testid = `panel-float-resize-${index - this.floatStart}`
    Object.assign(grip.style, { left: `${rect.x + rect.width - 14}px`, top: `${rect.y + rect.height - 14}px` })
    header.addEventListener('pointerdown', (event) => this.startFloatDrag(event, header, grip, tile, rect, 'move'))
    grip.addEventListener('pointerdown', (event) => this.startFloatDrag(event, header, grip, tile, rect, 'resize'))
    ui.append(header, grip)
  }

  /** Move or resize a floating window; the frame follows the pointer, the arrangement is saved on release. */
  private startFloatDrag(
    event: PointerEvent,
    header: HTMLElement,
    grip: HTMLElement,
    tile: Tile,
    start: Rect,
    kind: 'move' | 'resize',
  ): void {
    if ((event.target as HTMLElement).closest('.ip-btn') || event.button !== 0) return
    event.preventDefault()
    const target = event.currentTarget as HTMLElement
    target.setPointerCapture(event.pointerId)
    this.doc.documentElement.classList.add('insight-panel-dragging')
    const x0 = event.clientX
    const y0 = event.clientY
    let rect = { ...start }
    const frame = tile.frame.style
    const place = (): void => {
      frame.setProperty('left', `${rect.x}px`, 'important')
      frame.setProperty('top', `${rect.y + HEADER_HEIGHT}px`, 'important')
      frame.setProperty('width', `${rect.width}px`, 'important')
      frame.setProperty('height', `${rect.height - HEADER_HEIGHT}px`, 'important')
      Object.assign(header.style, { left: `${rect.x}px`, top: `${rect.y}px`, width: `${rect.width}px` })
      Object.assign(grip.style, { left: `${rect.x + rect.width - 14}px`, top: `${rect.y + rect.height - 14}px` })
    }
    const move = (e: PointerEvent): void => {
      const dx = e.clientX - x0
      const dy = e.clientY - y0
      rect =
        kind === 'move'
          ? { ...start, x: start.x + dx, y: Math.max(BAR_HEIGHT, start.y + dy) }
          : { ...start, width: Math.max(FLOAT_MIN_WIDTH, start.width + dx), height: Math.max(FLOAT_MIN_HEIGHT, start.height + dy) }
      place()
    }
    const end = (): void => {
      target.removeEventListener('pointermove', move)
      target.removeEventListener('pointerup', end)
      target.removeEventListener('pointercancel', end)
      this.doc.documentElement.classList.remove('insight-panel-dragging')
      for (const property of ['left', 'top', 'width', 'height']) frame.removeProperty(property)
      this.arrangement.floating = [...this.arrangement.floating.filter((k) => k !== tile.info.key), tile.info.key]
      this.setFloatRect(tile.info.key, rect)
    }
    target.addEventListener('pointermove', move)
    target.addEventListener('pointerup', end)
    target.addEventListener('pointercancel', end)
  }

  /** A chip in the bar for each hidden view, showing it again. */
  private hiddenChips(bar: HTMLElement, hidden: string[]): void {
    for (const key of hidden) {
      const tile = this.tile(key)
      if (!tile) continue
      const chip = this.button(`+ ${tile.info.title}`, `Show ${tile.info.title} again`, () => this.unhide(key))
      chip.classList.add('ip-chip')
      bar.appendChild(chip)
    }
  }

  /** A divider at the right edge of `rect`, dragged to resize. */
  private gutter(rect: Rect, kind: 'focus' | 'side'): HTMLElement {
    const gutter = this.el('div', 'ip-gutter')
    gutter.title =
      kind === 'side' ? 'Drag to change the width of the view' : 'Drag to change the width of the large view'
    gutter.dataset.testid = kind === 'side' ? 'panel-side-gutter' : 'panel-gutter'
    Object.assign(gutter.style, {
      left: `${rect.x + rect.width}px`,
      top: `${rect.y}px`,
      height: `${rect.height}px`,
    })
    gutter.addEventListener('pointerdown', (event) => this.startResize(event, gutter, kind))
    return gutter
  }

  private startDrag(event: PointerEvent, header: HTMLElement, tile: Tile): void {
    if ((event.target as HTMLElement).closest('.ip-btn') || event.button !== 0 || !this.ui) return
    event.preventDefault()
    const ui = this.ui
    header.setPointerCapture(event.pointerId)
    this.doc.documentElement.classList.add('insight-panel-dragging')
    const ghost = this.el('div', 'ip-ghost', tile.info.title)
    const drop = this.el('div', 'ip-drop')
    drop.style.display = 'none'
    ui.append(drop, ghost)
    const rects = this.shown.map((s) => s.rect)
    let target = -1
    const move = (e: PointerEvent): void => {
      Object.assign(ghost.style, {
        left: `${e.clientX + 12}px`,
        top: `${e.clientY + 8}px`,
      })
      target = hitTest(rects, e.clientX, e.clientY)
      const over = target >= 0 && this.shown[target].tile !== tile
      drop.style.display = over ? 'block' : 'none'
      if (over) {
        const r = rects[target]
        Object.assign(drop.style, {
          left: `${r.x}px`,
          top: `${r.y}px`,
          width: `${r.width}px`,
          height: `${r.height}px`,
        })
      }
    }
    const end = (): void => {
      header.removeEventListener('pointermove', move)
      header.removeEventListener('pointerup', end)
      header.removeEventListener('pointercancel', end)
      this.doc.documentElement.classList.remove('insight-panel-dragging')
      ghost.remove()
      drop.remove()
      if (target >= 0 && this.shown[target].tile !== tile) this.swap(tile.info.key, this.shown[target].tile.info.key)
    }
    move(event)
    header.addEventListener('pointermove', move)
    header.addEventListener('pointerup', end)
    header.addEventListener('pointercancel', end)
  }

  private startResize(event: PointerEvent, gutter: HTMLElement, kind: 'focus' | 'side'): void {
    if (event.button !== 0) return
    event.preventDefault()
    gutter.setPointerCapture(event.pointerId)
    gutter.classList.add('ip-active')
    this.doc.documentElement.classList.add('insight-panel-dragging')
    const areaX = MARGIN
    const areaWidth = this.host.innerWidth - 2 * MARGIN
    // Share of the width left of the divider
    let leftShare = clampRatio((parseFloat(gutter.style.left) - areaX) / (areaWidth - GAP))
    const move = (e: PointerEvent): void => {
      leftShare = clampRatio((e.clientX - areaX) / (areaWidth - GAP))
      gutter.style.left = `${areaX + Math.round((areaWidth - GAP) * leftShare)}px`
    }
    const end = (): void => {
      gutter.removeEventListener('pointermove', move)
      gutter.removeEventListener('pointerup', end)
      gutter.removeEventListener('pointercancel', end)
      this.doc.documentElement.classList.remove('insight-panel-dragging')
      if (kind === 'focus') this.update({ ratio: leftShare })
      else this.update({ sideRatio: this.arrangement.viewSide === 'left' ? leftShare : 1 - leftShare })
    }
    gutter.addEventListener('pointermove', move)
    gutter.addEventListener('pointerup', end)
    gutter.addEventListener('pointercancel', end)
  }
}
