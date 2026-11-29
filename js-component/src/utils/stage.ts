/**
 * Full screen with linked views: the "stage".
 *
 * Each view lives in a frame of its own. Full screen of one frame shows that
 * view alone; the stage puts the app's page in full screen instead and shows
 * one view large, with the views linked to it (those sharing a selection
 * identifier) in a sidebar beside it. The frames are not moved in the page
 * (that would reload them): a style sheet in the page pins them where the
 * stage wants them, and removing it puts them back.
 *
 * Every Insight frame of a page registers itself in the page's window, so a
 * view can find the others. Nothing works across origins: when the page
 * cannot be reached, a view goes full screen alone, as before.
 */
import { ref } from 'vue'

/** A view of the page, as it registered itself. */
export interface StageFrame {
  id: string
  /** Its component type and title, for the sidebar's list */
  type: string
  title: string
  /** Selection identifiers it reads or writes */
  identifiers: string[]
  frame: HTMLIFrameElement
  /** Tells the view whether it is shown on the stage (main or sidebar) */
  setStaged: (staged: boolean) => void
}

interface Registry {
  frames: Map<string, StageFrame>
  /** Bumped on every (un)registration, for lists to refresh */
  version: number
  listeners: Set<() => void>
  stage?: StageState
}

interface StageState {
  main: string
  side: string[]
  width: number
}

const STYLE_ID = 'openms-insight-stage'
const BACKDROP_ID = 'openms-insight-stage-backdrop'
/** Width of the sidebar as a share of the screen */
export const SIDEBAR_SHARE = 0.32
const Z = 1000000

/** This frame is shown on the stage (it then sizes itself as in full screen). */
export const staged = ref(false)
/** This frame is the stage's main view. */
export const stageMain = ref(false)
/** Registered frames changed (a counter to watch). */
export const framesVersion = ref(0)
/** Ids of the views in the sidebar while this frame is the main view. */
export const sidebarIds = ref<string[]>([])

let ownId: string | undefined

function page(): Window | null {
  try {
    if (typeof window === 'undefined' || window.parent === window) return null
    // Throws across origins
    void window.parent.document.body
    return window.parent
  } catch {
    return null
  }
}

function registry(): Registry | null {
  const top = page()
  if (!top) return null
  const holder = top as unknown as { __openmsInsightStage?: Registry }
  if (!holder.__openmsInsightStage) {
    holder.__openmsInsightStage = { frames: new Map(), version: 0, listeners: new Set() }
  }
  return holder.__openmsInsightStage
}

function notify(reg: Registry): void {
  reg.version++
  reg.listeners.forEach((listener) => {
    try {
      listener()
    } catch {
      // A frame that went away
    }
  })
}

/** Whether views can be shown together (the page can be reached). */
export function stageAvailable(): boolean {
  const top = page()
  return !!top && !!window.frameElement && top.document.fullscreenEnabled !== false
}

/** Identifiers named in a view's arguments: `*Identifier` values, filters and interactivity. */
export function identifiersOf(args: Record<string, unknown> | undefined): string[] {
  if (!args) return []
  const found = new Set<string>()
  // Python names the identifiers a view filters by or selects
  if (Array.isArray(args.linkIdentifiers)) {
    for (const identifier of args.linkIdentifiers) if (typeof identifier === 'string') found.add(identifier)
  }
  for (const [key, value] of Object.entries(args)) {
    if (typeof value === 'string' && value && /Identifier$/.test(key) && !['paginationIdentifier', 'zoomIdentifier'].includes(key)) found.add(value)
    if ((key === 'filters' || key === 'interactivity') && value && typeof value === 'object') {
      for (const identifier of Object.keys(value as Record<string, unknown>)) found.add(identifier)
    }
  }
  return [...found]
}

/** Register this frame (again, with new details: the id stays). */
export function registerFrame(details: { type: string; title: string; identifiers: string[] }): void {
  const reg = registry()
  const frame = typeof window !== 'undefined' ? (window.frameElement as HTMLIFrameElement | null) : null
  if (!reg || !frame) return
  if (!ownId) {
    ownId = `f${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`
    const listener = () => {
      framesVersion.value = reg.version
    }
    reg.listeners.add(listener)
    window.addEventListener('pagehide', () => {
      reg.listeners.delete(listener)
      if (ownId) reg.frames.delete(ownId)
      if (reg.stage && (reg.stage.main === ownId || reg.stage.side.includes(ownId!))) {
        if (reg.stage.main === ownId) exitStage()
        else {
          reg.stage.side = reg.stage.side.filter((id) => id !== ownId)
          layout(reg)
        }
      }
      notify(reg)
    })
  }
  const previous = reg.frames.get(ownId)
  const changed =
    !previous ||
    previous.type !== details.type ||
    previous.title !== details.title ||
    previous.identifiers.join('|') !== details.identifiers.join('|')
  reg.frames.set(ownId, {
    id: ownId,
    ...details,
    frame,
    setStaged: (value: boolean) => {
      staged.value = value
      if (!value) stageMain.value = false
    },
  })
  if (changed) notify(reg)
}

/** The other views of the page that share an identifier with this one, nearest first. */
export function linkedFrames(identifiers: string[]): StageFrame[] {
  const reg = registry()
  if (!reg) return []
  const own = new Set(identifiers)
  const frames = [...reg.frames.values()].filter((entry) => entry.id !== ownId && entry.frame.isConnected)
  const shared = (entry: StageFrame) => entry.identifiers.filter((identifier) => own.has(identifier)).length
  return frames
    .filter((entry) => shared(entry) > 0)
    .sort((a, b) => shared(b) - shared(a) || position(a.frame) - position(b.frame))
}

function position(frame: HTMLElement): number {
  const rect = frame.getBoundingClientRect()
  return rect.top * 10000 + rect.left
}

/** Show this view full screen, the views `side` beside it. */
export async function enterStage(side: string[] = []): Promise<boolean> {
  const reg = registry()
  const top = page()
  if (!reg || !top || !ownId) return false
  reg.stage = { main: ownId, side: [...side], width: SIDEBAR_SHARE }
  sidebarIds.value = [...side]
  stageMain.value = true
  layout(reg)
  const doc = top.document
  if (!doc.fullscreenElement) {
    try {
      await doc.documentElement.requestFullscreen()
    } catch {
      // Without the browser's full screen the stage still fills the window
    }
  }
  if (!(doc as unknown as { __insightStageListener?: boolean }).__insightStageListener) {
    ;(doc as unknown as { __insightStageListener?: boolean }).__insightStageListener = true
    doc.addEventListener('fullscreenchange', () => {
      const current = registry()
      if (!doc.fullscreenElement && current?.stage) clearStage(current)
    })
    doc.addEventListener('keydown', (event: KeyboardEvent) => {
      const current = registry()
      if (event.key === 'Escape' && current?.stage && !doc.fullscreenElement) clearStage(current)
    })
  }
  return true
}

/** Change the views in the sidebar (this view being the main one). */
export function setSidebar(side: string[]): void {
  const reg = registry()
  if (!reg?.stage || reg.stage.main !== ownId) return
  reg.stage.side = [...side]
  sidebarIds.value = [...side]
  layout(reg)
}

/** Leave the stage: every view back in the page. */
export function exitStage(): void {
  const reg = registry()
  const top = page()
  if (!reg || !top) return
  clearStage(reg)
  if (top.document.fullscreenElement) void top.document.exitFullscreen()
}

/** Whether a stage is shown on the page (by any view). */
export function stageShown(): boolean {
  return !!registry()?.stage
}

function clearStage(reg: Registry): void {
  const top = page()
  const stage = reg.stage
  reg.stage = undefined
  if (top) {
    top.document.getElementById(STYLE_ID)?.remove()
    top.document.getElementById(BACKDROP_ID)?.remove()
  }
  reg.frames.forEach((entry) => {
    entry.frame.removeAttribute('data-insight-stage')
    if (stage && (entry.id === stage.main || stage.side.includes(entry.id))) entry.setStaged(false)
  })
  sidebarIds.value = []
  stageMain.value = false
  staged.value = false
  notify(reg)
}

/** Pin the frames where the stage shows them. */
function layout(reg: Registry): void {
  const top = page()
  const stage = reg.stage
  if (!top || !stage) return
  const doc = top.document
  const side = stage.side.filter((id) => reg.frames.has(id))
  const share = side.length > 0 ? stage.width : 0
  const background = getComputedStyle(doc.body).backgroundColor || '#ffffff'
  let backdrop = doc.getElementById(BACKDROP_ID)
  if (!backdrop) {
    backdrop = doc.createElement('div')
    backdrop.id = BACKDROP_ID
    doc.body.appendChild(backdrop)
  }
  backdrop.setAttribute(
    'style',
    `position:fixed;inset:0;z-index:${Z};background:${background};`,
  )
  const rules: string[] = []
  const mainWidth = `calc(${(1 - share) * 100}vw - ${share ? 6 : 0}px)`
  rules.push(
    `iframe[data-insight-stage="main"]{position:fixed!important;top:0!important;left:0!important;` +
      `width:${mainWidth}!important;height:100vh!important;z-index:${Z + 1}!important;max-width:none!important;}`,
  )
  side.forEach((id, n) => {
    const height = 100 / side.length
    rules.push(
      `iframe[data-insight-stage="side-${n}"]{position:fixed!important;top:${n * height}vh!important;` +
        `right:0!important;left:auto!important;width:calc(${share * 100}vw)!important;` +
        `height:${height}vh!important;z-index:${Z + 1}!important;max-width:none!important;` +
        `border-left:1px solid rgba(128,128,128,.35)!important;}`,
    )
  })
  let style = doc.getElementById(STYLE_ID) as HTMLStyleElement | null
  if (!style) {
    style = doc.createElement('style')
    style.id = STYLE_ID
    doc.head.appendChild(style)
  }
  style.textContent = rules.join('\n')
  reg.frames.forEach((entry) => {
    const n = side.indexOf(entry.id)
    const role = entry.id === stage.main ? 'main' : n >= 0 ? `side-${n}` : null
    const was = entry.frame.getAttribute('data-insight-stage')
    if (role) entry.frame.setAttribute('data-insight-stage', role)
    else entry.frame.removeAttribute('data-insight-stage')
    if (!!role !== !!was || role === 'main') entry.setStaged(!!role)
  })
}
