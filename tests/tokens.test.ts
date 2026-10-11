import { readFileSync, readdirSync, statSync } from 'node:fs'
import { join, relative, resolve } from 'node:path'

import { describe, expect, it } from 'vitest'

import { readTokens } from '../scripts/readTokens'

/* Gate 0: "No colour, font size or spacing value appears outside tokens.css."
 *
 * The rule is cheap to state and easy to break by accident — one inline `style={{ gap: 8 }}`
 * and the brand lives in two places. So it is a test, not a convention.
 *
 * What counts as a violation: a literal colour (hex, rgb(), hsl(), or a CSS named colour),
 * or an absolute length (px, pt, rem, em) anywhere in the source outside tokens.css.
 * Relative-to-viewport and intrinsic values (%, dvh, fr, 0, `any`) are layout, not brand,
 * and are allowed — a `max-width: 100%` is not a spacing value anyone would restyle.
 *
 * Generated and vendored files are excluded, and so is tokens.css itself. */

const ROOT = resolve(import.meta.dirname, '..')
const SCANNED_DIRS = ['src', 'tests', 'scripts']
const SCANNED_FILES = ['index.html', 'vite.config.ts']
const SCANNED_EXTENSIONS = ['.css', '.ts', '.tsx', '.mjs', '.html']

// tokens.css is the one file allowed to hold values. readTokens.ts and this test both
// quote the token syntax in regexes and prose rather than setting a style.
const EXEMPT = new Set(['src/styles/tokens.css', 'scripts/readTokens.ts', 'tests/tokens.test.ts'])

const HEX = /#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})\b/
const FUNCTIONAL_COLOUR = /\b(?:rgba?|hsla?|oklch|oklab|lab|lch|color-mix)\s*\(/
const ABSOLUTE_LENGTH = /(?<![\w#-])\d*\.?\d+(?:px|pt|pc|in|cm|mm|rem|em|ch|ex)\b/
// Named colours worth guarding: the ones someone reaches for by reflex.
const NAMED_COLOUR =
  /(?:^|[\s:,("'`])(?:white|black|red|green|blue|grey|gray|orange|yellow|silver|navy|teal|purple|transparent)(?:$|[\s;,)"'`])/i

const BREAKPOINTS = new Set(
  Object.entries(readTokens())
    .filter(([name]) => name.startsWith('--breakpoint-'))
    .map(([, value]) => value),
)

const RULES: { name: string; pattern: RegExp }[] = [
  { name: 'hex colour', pattern: HEX },
  { name: 'functional colour', pattern: FUNCTIONAL_COLOUR },
  { name: 'absolute length', pattern: ABSOLUTE_LENGTH },
  { name: 'named colour', pattern: NAMED_COLOUR },
]

function walk(dir: string, out: string[] = []): string[] {
  for (const entry of readdirSync(dir)) {
    if (entry === 'node_modules' || entry === 'dist' || entry.startsWith('.')) continue
    const full = join(dir, entry)
    if (statSync(full).isDirectory()) walk(full, out)
    else if (SCANNED_EXTENSIONS.some((ext) => full.endsWith(ext))) out.push(full)
  }
  return out
}

function sourceFiles(): string[] {
  const files = SCANNED_DIRS.flatMap((dir) => walk(resolve(ROOT, dir)))
  files.push(...SCANNED_FILES.map((file) => resolve(ROOT, file)))
  return files.map((file) => relative(ROOT, file)).filter((file) => !EXEMPT.has(file))
}

function violations(file: string): string[] {
  const found: string[] = []
  // Comments carry prose, and prose mentions colours. The check reads code: block comments
  // (CSS, JS, JSX) are blanked with their newlines kept, so line numbers still point true.
  const source = readFileSync(resolve(ROOT, file), 'utf8').replace(/\/\*[\s\S]*?\*\//g, (c) =>
    c.replace(/[^\n]/g, ' '),
  )
  const lines = source.split('\n')
  lines.forEach((line, index) => {
    const code = line.replace(/(^|[^:])\/\/.*$/, '$1')
    // A media query cannot read a custom property, so its lengths are written out. Each
    // must be the value of a --breakpoint-* token, which keeps tokens.css the one place a
    // breakpoint is decided.
    if (/^\s*@media\b/.test(code)) {
      for (const [length] of code.matchAll(new RegExp(ABSOLUTE_LENGTH.source, 'g'))) {
        if (!BREAKPOINTS.has(length.trim())) found.push(`${file}:${index + 1} media query off the breakpoint tokens: ${code.trim()}`)
      }
      return
    }
    for (const rule of RULES) {
      if (rule.pattern.test(code)) {
        found.push(`${file}:${index + 1} ${rule.name}: ${code.trim()}`)
      }
    }
  })
  return found
}

describe('tokens.css is the only source of style values', () => {
  it('finds source files to scan', () => {
    const files = sourceFiles()
    expect(files).toContain('src/styles/global.css')
    expect(files.length).toBeGreaterThan(10)
  })

  it('defines every category of token', () => {
    const tokens = readTokens()
    const names = Object.keys(tokens)
    expect(names.filter((n) => n.startsWith('--color-')).length).toBeGreaterThan(0)
    expect(names.filter((n) => n.startsWith('--text-')).length).toBeGreaterThan(0)
    expect(names.filter((n) => n.startsWith('--space-')).length).toBeGreaterThan(0)
    expect(names.filter((n) => n.startsWith('--radius-')).length).toBeGreaterThan(0)
  })

  it('has no colour, font size or spacing literal outside tokens.css', () => {
    const found = sourceFiles().flatMap(violations)
    expect(found).toEqual([])
  })

  it('uses no token that tokens.css does not define', () => {
    // An undefined custom property fails silently: the declaration is dropped and the
    // element falls back to inherited or initial values, so a typo renders as a design bug.
    const defined = new Set(Object.keys(readTokens()))
    const undefinedUses = sourceFiles()
      .filter((file) => /\.(css|tsx?)$/.test(file))
      .flatMap((file) =>
        [...readFileSync(resolve(ROOT, file), 'utf8').matchAll(/var\((--[\w-]+)/g)]
          .map(([, name]) => name!)
          .filter((name) => !defined.has(name))
          .map((name) => `${file}: ${name}`),
      )
    expect(undefinedUses).toEqual([])
  })

  it('defines the breakpoints media queries may use', () => {
    expect(BREAKPOINTS.size).toBeGreaterThan(0)
  })

  it('catches a literal when one is introduced', () => {
    // Guards the guard: a check that cannot fail is not a check.
    const sample = '  gap: 8px;'
    expect(RULES.some((rule) => rule.pattern.test(sample))).toBe(true)
    expect(RULES.some((rule) => rule.pattern.test('  color: #abc123;'))).toBe(true)
    expect(RULES.some((rule) => rule.pattern.test('  gap: var(--space-2);'))).toBe(false)
    expect(RULES.some((rule) => rule.pattern.test('  color: red;'))).toBe(true)
  })
})
