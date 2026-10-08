import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const TOKENS_CSS = resolve(
  dirname(fileURLToPath(import.meta.url)),
  '../src/styles/tokens.css',
)

/* Reads the custom properties out of tokens.css at build time.
 *
 * The PWA manifest and the icon generator need literal values, and a literal copied by
 * hand is a second source of truth that drifts. This keeps tokens.css the only place a
 * colour is written, which is also what tests/tokens.test.ts asserts.
 *
 * It lives under scripts/ and not src/ because it reads the filesystem: anything importing
 * node:fs must stay out of the bundle, and the app tsconfig has no node types for exactly
 * that reason. */
export function readTokens(source = readFileSync(TOKENS_CSS, 'utf8')): Record<string, string> {
  const tokens: Record<string, string> = {}
  for (const match of source.matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) {
    const [, name, value] = match
    if (name && value) tokens[name] = value.trim()
  }
  return tokens
}

export function requireToken(name: string, tokens = readTokens()): string {
  const value = tokens[name]
  if (!value) throw new Error(`tokens.css does not define ${name}`)
  return value
}
