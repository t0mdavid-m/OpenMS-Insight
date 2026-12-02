/**
 * The annotation document of the shown spectrum, as the editor edits it.
 *
 * Python sends the stored document with the component's arguments; edits go
 * to a draft of the active version and are saved a moment after the last
 * change (autosave). Picking, adding, renaming, deleting and resetting
 * versions are sent as actions; an unsaved edit travels with them, so it is
 * never lost. Undo and redo keep snapshots of the draft.
 */
import { ref, computed, watch, onBeforeUnmount, type Ref } from 'vue'
import {
  DEFAULT_VERSION_NAME,
  emptyDocument,
  type AnnotationDocument,
  type AnnotationVersion,
} from '@/utils/annotationModel'

export type SaveState = 'saved' | 'saving' | 'unsaved'

export interface AnnotationSource {
  scope: string
  spectrum: string
  document: AnnotationDocument
}

const SAVE_DELAY = 800
const COALESCE = 600
const MAX_UNDO = 50

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value ?? null)) as T
}

function newClient(): string {
  return `c${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`
}

export function useAnnotationDocument(
  source: () => AnnotationSource | null | undefined,
  send: (event: Record<string, unknown>) => void,
) {
  const client = newClient()
  const doc: Ref<AnnotationDocument | null> = ref(null)
  const spectrum = ref<string | null>(null)
  const activeName = ref<string | null>(null)
  const draft: Ref<AnnotationVersion> = ref({})
  const localRevision = ref(0)
  const saveState = ref<SaveState>('saved')
  const notice = ref('')
  const undoStack: string[] = []
  const redoStack: string[] = []
  const canUndo = ref(false)
  const canRedo = ref(false)
  let expectLoad = false
  let timer: ReturnType<typeof setTimeout> | null = null
  let lastChange = 0
  let lastKey: string | undefined

  /** The stored versions, and the one being made by a first edit before it is saved */
  const versionNames = computed(() => {
    const names = Object.keys(doc.value?.versions || {})
    if (activeName.value && !names.includes(activeName.value)) names.push(activeName.value)
    return names
  })
  /** Whether anything differs from the default annotation */
  const hasVersion = computed(() => !!activeName.value)

  function syncStacks() {
    canUndo.value = undoStack.length > 0
    canRedo.value = redoStack.length > 0
  }

  function load(next: AnnotationDocument) {
    doc.value = clone(next)
    activeName.value = next.active && next.versions[next.active] ? next.active : null
    draft.value = clone(activeName.value ? next.versions[activeName.value] : {}) || {}
    localRevision.value = next.revision
    saveState.value = 'saved'
    undoStack.length = 0
    redoStack.length = 0
    syncStacks()
  }

  function pendingSave(): Record<string, unknown> | null {
    if (saveState.value !== 'unsaved' || !activeName.value) return null
    return { name: activeName.value, version: clone(draft.value), revision: localRevision.value }
  }

  function clearTimer() {
    if (timer) clearTimeout(timer)
    timer = null
  }

  /** Save the draft now, if it changed. */
  function flush() {
    clearTimer()
    const pending = pendingSave()
    if (!pending || spectrum.value === null) return
    send({ type: 'annotation', action: 'save', spectrum: spectrum.value, client, ...pending })
    // The stored revision this save will make. A save that is stored brings
    // no rerun (it is drawn already); a refused one reruns with the stored
    // document, which then replaces the draft with a notice
    localRevision.value += 1
    saveState.value = 'saved'
  }

  watch(
    () => source(),
    (next) => {
      if (!next) return
      const incoming = next.document || emptyDocument(next.spectrum)
      if (spectrum.value !== next.spectrum) {
        // Another spectrum: what was being edited is saved first
        flush()
        spectrum.value = next.spectrum
        notice.value = ''
        expectLoad = false
        load(incoming)
        return
      }
      if (!expectLoad && incoming.client === client && incoming.revision <= localRevision.value) {
        // Our own save coming back
        if (saveState.value === 'saving' && incoming.revision === localRevision.value) saveState.value = 'saved'
        // Keep the stored versions (a new name among them); the draft stays as edited
        doc.value = clone(incoming)
        return
      }
      if (!expectLoad && doc.value && incoming.revision === doc.value.revision && incoming.client === doc.value.client) {
        return
      }
      if (!expectLoad && incoming.client && incoming.client !== client && doc.value && incoming.revision > doc.value.revision) {
        notice.value = 'Changed in another window: shown as saved there.'
      } else {
        notice.value = ''
      }
      expectLoad = false
      load(incoming)
    },
    { immediate: true, deep: false },
  )

  function snapshot(): string {
    return JSON.stringify({ name: activeName.value, draft: draft.value })
  }

  function schedule() {
    saveState.value = 'unsaved'
    clearTimer()
    timer = setTimeout(flush, SAVE_DELAY)
  }

  /**
   * Change the draft. Changes with the same `coalesceKey` within a moment
   * (a drag, a slider) are one step of undo.
   */
  function change(mutator: (version: AnnotationVersion) => void, coalesceKey?: string) {
    const now = Date.now()
    if (!(coalesceKey && coalesceKey === lastKey && now - lastChange < COALESCE)) {
      undoStack.push(snapshot())
      if (undoStack.length > MAX_UNDO) undoStack.shift()
      redoStack.length = 0
    }
    lastKey = coalesceKey
    lastChange = now
    if (!activeName.value) {
      // The first edit of the default annotation makes the first version
      const name = versionNames.value.includes(DEFAULT_VERSION_NAME) ? 'Default' : DEFAULT_VERSION_NAME
      activeName.value = name
    }
    const next = clone(draft.value) || {}
    mutator(next)
    draft.value = next
    syncStacks()
    schedule()
  }

  function restore(from: string[], to: string[]) {
    const state = from.pop()
    if (!state) return
    to.push(snapshot())
    const parsed = JSON.parse(state) as { name: string | null; draft: AnnotationVersion }
    if (parsed.name === activeName.value || parsed.name === null) {
      draft.value = parsed.draft || {}
      syncStacks()
      if (activeName.value) schedule()
    }
  }

  function undo() {
    restore(undoStack, redoStack)
  }

  function redo() {
    restore(redoStack, undoStack)
  }

  function action(name: string, extra: Record<string, unknown> = {}) {
    if (spectrum.value === null) return
    clearTimer()
    const pending = pendingSave()
    expectLoad = true
    notice.value = ''
    send({
      type: 'annotation',
      action: name,
      spectrum: spectrum.value,
      client,
      ...(pending ? { pending } : {}),
      ...extra,
    })
    saveState.value = 'saving'
  }

  const select = (name: string) => name !== activeName.value && action('select', { name })
  const create = (name: string, copyOf?: string) => action('create', { name, copy_of: copyOf || null })
  const rename = (name: string, newName: string) => action('rename', { name, new_name: newName })
  const remove = (name: string) => action('delete', { name })
  const reset = () => action('reset', { name: 'Default' })

  function onKey(event: KeyboardEvent) {
    const target = event.target as HTMLElement | null
    if (target && (target.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName))) return
    if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 'z') return
    event.preventDefault()
    if (event.shiftKey) redo()
    else undo()
  }

  window.addEventListener('beforeunload', flush)
  onBeforeUnmount(() => {
    flush()
    window.removeEventListener('beforeunload', flush)
  })

  return {
    client,
    doc,
    activeName,
    draft,
    versionNames,
    hasVersion,
    saveState,
    notice,
    canUndo,
    canRedo,
    change,
    flush,
    undo,
    redo,
    select,
    create,
    rename,
    remove,
    reset,
    onKey,
  }
}

export type AnnotationDocumentState = ReturnType<typeof useAnnotationDocument>
