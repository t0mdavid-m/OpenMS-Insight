// The TypeScript binding of the view protocol agrees with the shared fixtures,
// which tests/test_contracts_fixtures.py checks against the Python binding.

import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import { ProtocolError, validateToEngine, validateToView } from '../src'

const FIXTURES = fileURLToPath(new URL('../fixtures', import.meta.url))
const VALIDATORS = { 'to-view': validateToView, 'to-engine': validateToEngine } as const

function load(direction: string, validity: string): [string, unknown][] {
  const dir = join(FIXTURES, direction, validity)
  return readdirSync(dir)
    .filter((name) => name.endsWith('.json'))
    .sort()
    .map((name) => [name, JSON.parse(readFileSync(join(dir, name), 'utf8'))])
}

for (const [direction, validate] of Object.entries(VALIDATORS)) {
  describe(direction, () => {
    const valid = load(direction, 'valid')
    const invalid = load(direction, 'invalid')

    it('has fixtures of both kinds', () => {
      expect(valid.length).toBeGreaterThan(0)
      expect(invalid.length).toBeGreaterThan(0)
    })

    it.each(valid)('accepts %s', (_name, message) => {
      expect(validate(message)).toBe(message)
    })

    it.each(invalid)('rejects %s', (_name, message) => {
      expect(() => validate(message)).toThrow(ProtocolError)
    })
  })
}
