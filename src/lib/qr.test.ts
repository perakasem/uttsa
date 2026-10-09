import QRCode from 'qrcode'
import { describe, expect, it } from 'vitest'

import { qrSymbol } from './qr'

/* Rebuilds the module grid from the path and compares it with the encoder's own, so the
 * drawn symbol is exactly the one `qrcode` computed for the text. */
function gridFromPath(size: number, path: string): boolean[][] {
  const grid = Array.from({ length: size }, () => Array<boolean>(size).fill(false))
  for (const [, x, y, w] of path.matchAll(/M(\d+) (\d+)h(\d+)v1h-\d+z/g)) {
    for (let i = 0; i < Number(w); i++) grid[Number(y)]![Number(x) + i] = true
  }
  return grid
}

describe('qrSymbol', () => {
  const code = 'v1.M-A2C4E.0123456789abcdef'

  it('draws every dark module and nothing else', () => {
    const { size, path } = qrSymbol(code)
    const { modules } = QRCode.create(code, { errorCorrectionLevel: 'M' })
    const expected = Array.from({ length: size }, (_, y) =>
      Array.from({ length: size }, (_, x) => Boolean(modules.get(y, x))),
    )
    expect(gridFromPath(size, path)).toEqual(expected)
  })

  it('keeps a card code small enough to scan at arm’s length', () => {
    // Version 2, 25 modules, as in the reference screen. A longer payload would mean
    // denser, harder-to-read modules at the same size.
    expect(qrSymbol(code).size).toBe(25)
  })

  it('changes when the code changes', () => {
    expect(qrSymbol(code).path).not.toBe(qrSymbol('v1.M-A2C4E.fedcba9876543210').path)
  })
})
