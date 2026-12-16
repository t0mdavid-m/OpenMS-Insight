/**
 * The panel view for views that each live in a frame of their own.
 *
 * Full screen used to put one view's frame in full screen, which shows that
 * view alone. Here the page holding the frames goes full screen instead, and
 * the frames are laid over it as tiles: first the view alone, and on request
 * every view linked to it (its panel), which the viewer can arrange (layout,
 * order by dragging a tile's header, the main tile's width, hiding a tile).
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
import { arrange, clampRatio, hitTest, PANEL_LAYOUTS, type PanelLayout, type Rect } from './layout'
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
  layout: PanelLayout
  order: string[]
  hidden: string[]
  ratio: number
}

const VIEW_PROPERTY = '__insightView'
const PANEL_PROPERTY = '__insightPanel'
export const TILE_ATTRIBUTE = 'data-insight-tile'
export const TILE_EVENT = 'insight-tile'
const BAR_HEIGHT = 44
const HEADER_HEIGHT = 28
const GAP = 8
const MARGIN = 8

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
  private mode: 'single' | 'panel' = 'single'
  /** The view shown alone in single mode. */
  private current: string
  private arrangement: Arrangement
  private storageKey = ''
  private style: HTMLStyleElement | null = null
  private ui: HTMLDivElement | null = null
  private shown: { tile: Tile; rect: Rect }[] = []
  private opened = false
  private readonly cleanups: (() => void)[] = []

  constructor(host: ViewWindow, start: ViewInfo) {
    this.host = host
    this.doc = host.document
    this.start = start
    this.current = start.key
    this.arrangement = { layout: 'focus', order: [], hidden: [], ratio: 0.62 }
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
    this.style = null
    this.ui = null
    const framed = this.tiles.map((t) => t.frame)
    this.shown = []
    this.tiles = []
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
    for (const old of this.tiles) {
      if (!linked.some((t) => t.frame === old.frame)) {
        old.frame.removeAttribute(TILE_ATTRIBUTE)
        notifyFrame(old.frame)
      }
    }
    this.tiles = linked
    return changed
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
    this.arrangement = {
      layout: PANEL_LAYOUTS.some((l) => l.id === saved.layout) ? (saved.layout as PanelLayout) : this.defaultLayout(),
      order,
      hidden: (saved.hidden || []).filter((k) => keys.includes(k)),
      ratio: clampRatio(saved.ratio ?? 0.62),
    }
  }

  private save(): void {
    try {
      this.host.sessionStorage.setItem(this.storageKey, JSON.stringify(this.arrangement))
    } catch {
      // Storage may be off; the arrangement then lasts while the panel is open
    }
  }

  private tile(key: string): Tile | undefined {
    return this.tiles.find((t) => t.info.key === key)
  }

  private visibleKeys(): string[] {
    return this.arrangement.order.filter((k) => this.tile(k) && !this.arrangement.hidden.includes(k))
  }

  private setMode(mode: 'single' | 'panel', key?: string): void {
    if (key) this.current = key
    if (mode === 'panel' && this.arrangement.hidden.length === this.tiles.length) this.arrangement.hidden = []
    this.mode = mode
    this.render()
  }

  private update(change: Partial<Arrangement>): void {
    Object.assign(this.arrangement, change)
    this.save()
    this.render()
  }

  private swap(from: string, to: string): void {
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
    if (this.visibleKeys().length <= 1) return
    this.update({ hidden: [...this.arrangement.hidden, key] })
  }

  private unhide(key: string): void {
    this.update({ hidden: this.arrangement.hidden.filter((k) => k !== key) })
  }

  private reset(): void {
    const keys = this.tiles.map((t) => t.info.key)
    this.update({ layout: this.defaultLayout(), order: keys, hidden: [], ratio: 0.62 })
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
      if (event.key === 'Escape' && this.opened) this.close()
    }
    this.doc.addEventListener('fullscreenchange', onFullscreen)
    this.host.addEventListener('resize', onResize)
    this.doc.addEventListener('keydown', onKey)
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
    const keys = panel ? this.visibleKeys() : [this.current]
    const rects = arrange(keys.length, this.arrangement.layout, area, {
      gap: GAP,
      ratio: this.arrangement.ratio,
    })
    this.shown = keys.map((key, i) => ({ tile: this.tile(key) as Tile, rect: rects[i] })).filter((s) => s.tile)

    // Frames: mark the tiles, place them with a style sheet (Streamlit sets a
    // frame's height on the element as the view grows; the sheet's !important wins)
    const rules: string[] = [this.baseCss()]
    this.tiles.forEach((tile) => {
      const index = this.shown.findIndex((s) => s.tile === tile)
      if (index < 0) {
        if (tile.frame.hasAttribute(TILE_ATTRIBUTE)) {
          tile.frame.removeAttribute(TILE_ATTRIBUTE)
          notifyFrame(tile.frame)
        }
        return
      }
      const { rect } = this.shown[index]
      const top = panel ? rect.y + HEADER_HEIGHT : rect.y
      const frameHeight = panel ? rect.height - HEADER_HEIGHT : rect.height
      rules.push(
        `iframe[${TILE_ATTRIBUTE}="${index}"]{visibility:visible!important;position:fixed!important;` +
          `left:${rect.x}px!important;top:${top}px!important;width:${rect.width}px!important;` +
          `height:${frameHeight}px!important;max-width:none!important;min-width:0!important;margin:0!important;` +
          `z-index:2147483000!important;border:0!important;background:${this.theme.backgroundColor}!important;` +
          `${panel ? `border-radius:0 0 6px 6px;outline:1px solid ${this.border()};` : ''}}`,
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

    this.drawUi(panel)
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
.insight-panel-ui .ip-gutter { position: absolute; width: ${GAP}px; cursor: col-resize; pointer-events: auto; touch-action: none; }
.insight-panel-ui .ip-gutter:hover, .insight-panel-ui .ip-gutter.ip-active { background: color-mix(in srgb, ${t.primaryColor} 35%, transparent); border-radius: 4px; }
`
  }

  private drawUi(panel: boolean): void {
    if (!this.ui) {
      this.ui = this.el('div', 'insight-panel-ui')
      this.ui.dataset.testid = 'insight-panel'
      this.doc.body.appendChild(this.ui)
    }
    const ui = this.ui
    ui.replaceChildren()

    // The bar: which view or panel, switch, layouts, hidden views, exit
    const bar = this.el('div', 'ip-bar')
    const currentTitle = this.tile(this.current)?.info.title ?? this.start.title
    bar.appendChild(this.el('span', 'ip-title', panel ? 'Linked panel' : currentTitle))
    const linkedCount = this.tiles.length
    const modes = this.el('span', 'ip-group')
    modes.append(
      this.button('This view', 'Show this view alone', () => this.setMode('single'), {
        pressed: !panel,
        testId: 'panel-single',
      }),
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
      for (const key of this.arrangement.hidden) {
        const tile = this.tile(key)
        if (!tile) continue
        const chip = this.button(`+ ${tile.info.title}`, `Show ${tile.info.title} again`, () => this.unhide(key))
        chip.classList.add('ip-chip')
        bar.appendChild(chip)
      }
      bar.appendChild(this.el('span', 'ip-hint', 'Drag a title to swap views'))
    }
    bar.appendChild(this.el('span', 'ip-spacer'))
    if (panel) bar.appendChild(this.button('Reset', 'Back to the first arrangement', () => this.reset()))
    bar.appendChild(
      this.button('✕ Exit full screen', 'Exit full screen (Esc)', () => this.close(), { testId: 'panel-exit' }),
    )
    ui.appendChild(bar)

    if (!panel) return

    // A header over each tile: drag to swap, make main, show alone, hide
    this.shown.forEach(({ tile, rect }, index) => {
      const header = this.el('div', 'ip-header')
      header.dataset.testid = `panel-tile-${index}`
      Object.assign(header.style, {
        left: `${rect.x}px`,
        top: `${rect.y}px`,
        width: `${rect.width}px`,
      })
      header.title = 'Drag onto another view to swap them'
      header.append(this.el('span', 'ip-grip', '⋮⋮'), this.el('span', 'ip-name', tile.info.title))
      if (this.arrangement.layout === 'focus' && index > 0) {
        header.appendChild(this.button('⤢ Main', 'Make this the large view', () => this.toFront(tile.info.key)))
      }
      header.appendChild(this.button('⛶ Alone', 'Show this view alone', () => this.setMode('single', tile.info.key)))
      if (this.shown.length > 1)
        header.appendChild(this.button('✕', 'Hide this view from the panel', () => this.hide(tile.info.key)))
      header.addEventListener('pointerdown', (event) => this.startDrag(event, header, tile))
      ui.appendChild(header)
    })

    // The focus layout's divider sets the main view's width
    if (this.arrangement.layout === 'focus' && this.shown.length > 1) {
      const main = this.shown[0].rect
      const gutter = this.el('div', 'ip-gutter')
      gutter.title = 'Drag to change the width of the large view'
      gutter.dataset.testid = 'panel-gutter'
      Object.assign(gutter.style, {
        left: `${main.x + main.width}px`,
        top: `${main.y}px`,
        height: `${main.height}px`,
      })
      gutter.addEventListener('pointerdown', (event) => this.startResize(event, gutter))
      ui.appendChild(gutter)
    }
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

  private startResize(event: PointerEvent, gutter: HTMLElement): void {
    if (event.button !== 0) return
    event.preventDefault()
    gutter.setPointerCapture(event.pointerId)
    gutter.classList.add('ip-active')
    this.doc.documentElement.classList.add('insight-panel-dragging')
    const areaX = MARGIN
    const areaWidth = this.host.innerWidth - 2 * MARGIN
    const move = (e: PointerEvent): void => {
      this.arrangement.ratio = clampRatio((e.clientX - areaX) / (areaWidth - GAP))
      gutter.style.left = `${areaX + Math.round((areaWidth - GAP) * this.arrangement.ratio)}px`
    }
    const end = (): void => {
      gutter.removeEventListener('pointermove', move)
      gutter.removeEventListener('pointerup', end)
      gutter.removeEventListener('pointercancel', end)
      this.doc.documentElement.classList.remove('insight-panel-dragging')
      this.update({ ratio: this.arrangement.ratio })
    }
    gutter.addEventListener('pointermove', move)
    gutter.addEventListener('pointerup', end)
    gutter.addEventListener('pointercancel', end)
  }
}
