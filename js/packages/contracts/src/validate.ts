// Validators for the view protocol, mirroring openms_insight/contracts/protocol.py.
//
// Strict: an unknown message type, a missing field, a field of the wrong type or
// an unknown field throws ProtocolError. Only ViewArgs takes extra fields.

import {
  DATA_STATUSES,
  TO_ENGINE_TYPES,
  TO_VIEW_TYPES,
  type ToEngine,
  type ToView,
} from './protocol.js'

export class ProtocolError extends Error {
  constructor(path: string, problem: string) {
    super(`${path}: ${problem}`)
    this.name = 'ProtocolError'
  }
}

type Obj = Record<string, unknown>

function obj(value: unknown, path: string): Obj {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    throw new ProtocolError(path, 'expected an object')
  }
  return value as Obj
}

function fields(o: Obj, path: string, required: string[], optional: string[] = []): void {
  const missing = required.filter((k) => !(k in o)).sort()
  if (missing.length) throw new ProtocolError(path, `missing ${missing.join(', ')}`)
  const known = new Set([...required, ...optional])
  const unknown = Object.keys(o).filter((k) => !known.has(k)).sort()
  if (unknown.length) throw new ProtocolError(path, `unknown ${unknown.join(', ')}`)
}

function str(value: unknown, path: string, nonEmpty = false): void {
  if (typeof value !== 'string') throw new ProtocolError(path, 'expected a string')
  if (nonEmpty && value === '') throw new ProtocolError(path, 'expected a non-empty string')
}

function int(value: unknown, path: string, minimum = 0): void {
  if (typeof value !== 'number' || !Number.isInteger(value)) {
    throw new ProtocolError(path, 'expected an integer')
  }
  if (value < minimum) throw new ProtocolError(path, `expected at least ${minimum}`)
}

function num(value: unknown, path: string): void {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    throw new ProtocolError(path, 'expected a number')
  }
}

function strMap(value: unknown, path: string): void {
  for (const [key, item] of Object.entries(obj(value, path))) str(item, `${path}.${key}`)
}

function pair(value: unknown, path: string): void {
  if (!Array.isArray(value) || value.length !== 2) {
    throw new ProtocolError(path, 'expected [min, max]')
  }
  num(value[0], `${path}[0]`)
  num(value[1], `${path}[1]`)
}

const BASE64 = /^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/

function arrow(value: unknown, path: string): void {
  const o = obj(value, path)
  fields(o, path, ['arrow'])
  str(o.arrow, `${path}.arrow`)
  if (!BASE64.test(o.arrow as string)) throw new ProtocolError(`${path}.arrow`, 'expected base64')
}

function selection(value: unknown, path: string): void {
  const o = obj(value, path)
  fields(o, path, ['session', 'revision', 'values'])
  str(o.session, `${path}.session`, true)
  int(o.revision, `${path}.revision`)
  for (const [key, item] of Object.entries(obj(o.values, `${path}.values`))) {
    if (item === null) {
      throw new ProtocolError(`${path}.values.${key}`, 'absent, not null, means no selection')
    }
  }
}

function viewArgs(value: unknown, path: string): void {
  const o = obj(value, path)
  for (const key of ['component', 'interactivity', 'filters']) {
    if (!(key in o)) throw new ProtocolError(path, `missing ${key}`)
  }
  str(o.component, `${path}.component`, true)
  strMap(o.interactivity, `${path}.interactivity`)
  strMap(o.filters, `${path}.filters`)
  if ('height' in o) num(o.height, `${path}.height`)
}

function viewData(value: unknown, path: string): void {
  const o = obj(value, path)
  if ('status' in o) {
    fields(o, path, ['status'], ['hash'])
    if (!(DATA_STATUSES as readonly unknown[]).includes(o.status)) {
      throw new ProtocolError(`${path}.status`, `expected one of ${DATA_STATUSES.join(', ')}`)
    }
    if ('hash' in o) str(o.hash, `${path}.hash`)
    return
  }
  fields(o, path, ['hash', 'tables'], ['plotConfig', 'delta', 'pagination'])
  str(o.hash, `${path}.hash`, true)
  const tables = obj(o.tables, `${path}.tables`)
  for (const [name, table] of Object.entries(tables)) arrow(table, `${path}.tables.${name}`)
  if ('plotConfig' in o) obj(o.plotConfig, `${path}.plotConfig`)
  if ('delta' in o) {
    const delta = obj(o.delta, `${path}.delta`)
    fields(delta, `${path}.delta`, ['base', 'tables'])
    str(delta.base, `${path}.delta.base`, true)
    if (!Array.isArray(delta.tables)) throw new ProtocolError(`${path}.delta.tables`, 'expected a list')
    delta.tables.forEach((name: unknown, i: number) => {
      str(name, `${path}.delta.tables[${i}]`)
      if (!((name as string) in tables)) {
        throw new ProtocolError(`${path}.delta.tables[${i}]`, `no table '${name}' in tables`)
      }
    })
  }
  if ('pagination' in o) {
    const page = obj(o.pagination, `${path}.pagination`)
    fields(page, `${path}.pagination`, ['page', 'pageSize', 'totalRows'])
    int(page.page, `${path}.pagination.page`)
    int(page.pageSize, `${path}.pagination.pageSize`, 1)
    int(page.totalRows, `${path}.pagination.totalRows`)
  }
}

function messageType(message: unknown, allowed: readonly string[]): [Obj, string] {
  const o = obj(message, 'message')
  if (typeof o.type !== 'string' || !allowed.includes(o.type)) {
    throw new ProtocolError('message.type', `expected one of ${allowed.join(', ')}`)
  }
  return [o, o.type]
}

/** Check a message from the engine to a view; return it typed. */
export function validateToView(message: unknown): ToView {
  const [o, kind] = messageType(message, TO_VIEW_TYPES)
  if (kind === 'render') {
    fields(o, 'message', ['type', 'view', 'args', 'selection', 'data'])
    str(o.view, 'message.view', true)
    viewArgs(o.args, 'message.args')
    selection(o.selection, 'message.selection')
    viewData(o.data, 'message.data')
  } else if (kind === 'selection') {
    fields(o, 'message', ['type', 'selection'])
    selection(o.selection, 'message.selection')
  } else {
    fields(o, 'message', ['type', 'view', 'message'])
    str(o.view, 'message.view', true)
    str(o.message, 'message.message')
  }
  return o as unknown as ToView
}

/** Check a message from a view to the engine; return it typed. */
export function validateToEngine(message: unknown): ToEngine {
  const [o, kind] = messageType(message, TO_ENGINE_TYPES)
  if (kind === 'select') {
    fields(o, 'message', ['type', 'view', 'base', 'changes'])
    int(o.base, 'message.base')
    obj(o.changes, 'message.changes')
  } else if (kind === 'request') {
    fields(o, 'message', ['type', 'view'], ['have'])
    if ('have' in o) str(o.have, 'message.have', true)
  } else if (kind === 'window') {
    fields(o, 'message', ['type', 'view'], ['page', 'range'])
    if (!('page' in o) && !('range' in o)) throw new ProtocolError('message', 'expected page or range')
    if ('page' in o) int(o.page, 'message.page')
    if ('range' in o) {
      const range = obj(o.range, 'message.range')
      fields(range, 'message.range', ['x'], ['y'])
      pair(range.x, 'message.range.x')
      if ('y' in range) pair(range.y, 'message.range.y')
    }
  } else if (kind === 'annotate') {
    fields(o, 'message', ['type', 'view', 'annotations'])
    arrow(o.annotations, 'message.annotations')
  } else {
    fields(o, 'message', ['type', 'view', 'nonce', 'event'])
    str(o.nonce, 'message.nonce', true)
    obj(o.event, 'message.event')
  }
  str(o.view, 'message.view', true)
  return o as unknown as ToEngine
}
