import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'

import { describe, expect, it } from 'vitest'

/* Gate 0: "the routes from ARCHITECTURE as empty pages."
 *
 * Reading the route table out of docs/ARCHITECTURE.md rather than restating it means a
 * route added to the doc and not to the app fails here, which is the direction drift
 * actually runs. */

const ROOT = resolve(import.meta.dirname, '..')

function documentedRoutes(): string[] {
  const doc = readFileSync(resolve(ROOT, 'docs/ARCHITECTURE.md'), 'utf8')
  const frontEnd = doc.slice(doc.indexOf('## Front end'))
  const table = frontEnd.slice(0, frontEnd.indexOf('\n\n- **Card:**'))
  const routes = new Set<string>()
  for (const line of table.split('\n')) {
    if (!line.startsWith('| `')) continue
    const cell = line.split('|')[1] ?? ''
    for (const [, path] of cell.matchAll(/`(\/[^`]*)`/g)) {
      if (path) routes.add(path)
    }
  }
  return [...routes]
}

function declaredRoutes(): string[] {
  const app = readFileSync(resolve(ROOT, 'src/App.tsx'), 'utf8')
  // `/admin/*` is `/admin` with nested sections of its own.
  return [...app.matchAll(/<Route\s+path="([^"]+)"/g)].flatMap(([, path]) => (path ? path.replace(/\/\*$/, '') : []))
}

describe('routes match ARCHITECTURE', () => {
  it('reads the route table', () => {
    expect(documentedRoutes()).toContain('/scan')
    expect(documentedRoutes().length).toBe(9)
  })

  it('declares every documented route', () => {
    expect(declaredRoutes()).toEqual(expect.arrayContaining(documentedRoutes()))
  })

  it('declares no route the doc does not list, beyond the catch-all', () => {
    const extra = declaredRoutes().filter(
      (path) => path !== '*' && !documentedRoutes().includes(path),
    )
    expect(extra).toEqual([])
  })

  it('has a page module behind each route', () => {
    const app = readFileSync(resolve(ROOT, 'src/App.tsx'), 'utf8')
    const imports = [...app.matchAll(/from '\.\/routes\/(\w+)'/g)].flatMap(
      ([, name]) => name ?? [],
    )
    expect(imports.length).toBeGreaterThanOrEqual(documentedRoutes().length)
    for (const name of imports) {
      const source = readFileSync(resolve(ROOT, `src/routes/${name}.tsx`), 'utf8')
      expect(source).toContain('export default function')
    }
  })
})
