/* Writes the app icon and favicon from tokens.css.
 *
 * They are artwork, but artwork carrying two colours, and a hand-copied hex in an SVG is
 * exactly the drift the gate 0 check exists to catch. Real icons arrive with the brand —
 * until then this is a wordmark on the Toronto blue.
 *
 * Geometry is in unitless viewBox coordinates rather than px or em: glyph placement inside
 * a 512 box is drawing, not a spacing value anyone would restyle, and keeping it unitless
 * keeps tests/tokens.test.ts honest instead of exempting the file. */
import { mkdirSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { requireToken } from './readTokens.ts'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const ink = requireToken('--color-ink')
const surface = requireToken('--color-on-ink')
const radius = 96

const icon = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" role="img" aria-label="UTTSA">
  <rect width="512" height="512" rx="${radius}" fill="${ink}"/>
  <text x="256" y="308" text-anchor="middle" fill="${surface}"
        font-family="-apple-system, Helvetica, Arial, sans-serif" font-size="150"
        font-weight="700" letter-spacing="6">UT</text>
</svg>
`

mkdirSync(resolve(root, 'public'), { recursive: true })
writeFileSync(resolve(root, 'public/icon.svg'), icon)
writeFileSync(resolve(root, 'public/favicon.svg'), icon)
console.log('wrote public/icon.svg, public/favicon.svg')
