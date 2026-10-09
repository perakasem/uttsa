import { afterEach, describe, expect, it, vi } from 'vitest'

import vectorFile from '../../tests/vectors/code.json'
import {
  codeAt,
  formatCode,
  messageFor,
  msUntilNextWindow,
  onEachWindow,
  parseCode,
  secretFromBytea,
  sign,
  windowAt,
} from './code'

/* The SQL signer is tested against the same file in tests/db/code.db.test.ts. Passing both
 * is what "the TypeScript and SQL signatures match" means. */
const { vectors } = vectorFile

function hexToBytes(hex: string): Uint8Array {
  return secretFromBytea(`\\x${hex}`)
}

describe('sign matches the shared vectors', () => {
  it.each(vectors)('$note', async (v) => {
    expect(messageFor(v.member_code, v.window)).toBe(v.message)
    expect(await sign(hexToBytes(v.secret_hex), v.member_code, v.window)).toBe(v.sig)
    expect(formatCode(v.member_code, v.sig)).toBe(v.code)
  })

  it('has vectors to check', () => {
    expect(vectors.length).toBeGreaterThanOrEqual(5)
  })
})

describe('windows', () => {
  it('rolls over on the 30-second boundary', () => {
    expect(windowAt(29_999)).toBe(0)
    expect(windowAt(30_000)).toBe(1)
    expect(windowAt(1_770_000_000_000)).toBe(59_000_000)
  })

  it('sleeps exactly to the next boundary', () => {
    expect(msUntilNextWindow(30_000)).toBe(30_000)
    expect(msUntilNextWindow(31_000)).toBe(29_000)
    expect(msUntilNextWindow(59_999)).toBe(1)
  })

  it('codeAt uses the window for the given instant', async () => {
    const v = vectors.find((x) => x.window === 59_000_000)!
    const code = await codeAt(hexToBytes(v.secret_hex), v.member_code, 1_770_000_015_000)
    expect(code).toBe(v.code)
  })
})

describe('onEachWindow', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  // BUILD_PLAN gate 3: "The QR changes on each 30-second boundary."
  it('fires once on each boundary, at the boundary', () => {
    vi.useFakeTimers({ now: 1_770_000_012_345 })
    const fired: number[] = []
    const stop = onEachWindow((at) => fired.push(at))

    vi.advanceTimersByTime(17_654)
    expect(fired).toEqual([])
    vi.advanceTimersByTime(1)
    expect(fired).toEqual([1_770_000_030_000])

    vi.advanceTimersByTime(90_000)
    expect(fired.map(windowAt)).toEqual([59_000_001, 59_000_002, 59_000_003, 59_000_004])
    expect(fired.every((at) => at % 30_000 === 0)).toBe(true)

    stop()
    vi.advanceTimersByTime(60_000)
    expect(fired).toHaveLength(4)
  })

  it('re-arms instead of calling back when the timer fires before the clock crosses', () => {
    vi.useFakeTimers({ now: 1_770_000_029_000 })
    let skew = 0
    const fired: number[] = []
    const stop = onEachWindow((at) => fired.push(at), () => Date.now() + skew)

    skew = -5 // armed for 1000 ms, but the clock it reads will say 29.995 s when it fires
    vi.advanceTimersByTime(1_000)
    expect(fired).toEqual([])
    vi.advanceTimersByTime(5)
    expect(fired.map(windowAt)).toEqual([59_000_001])
    stop()
  })
})

describe('parseCode', () => {
  it('round-trips a formatted code', () => {
    const v = vectors[0]!
    expect(parseCode(v.code)).toEqual({ memberCode: v.member_code, sig: v.sig })
  })

  it.each([
    ['empty', ''],
    ['wrong version', 'v2.M-4F7K2.3791aa04974e7c06'],
    ['missing sig', 'v1.M-4F7K2'],
    ['extra part', 'v1.M-4F7K2.3791aa04974e7c06.x'],
    ['short sig', 'v1.M-4F7K2.3791aa04'],
    ['uppercase sig', 'v1.M-4F7K2.3791AA04974E7C06'],
    ['bad member code', 'v1.4F7K2.3791aa04974e7c06'],
    ['a URL', 'https://example.com/'],
  ])('rejects %s', (_label, text) => {
    expect(parseCode(text)).toBeNull()
  })
})

describe('secretFromBytea', () => {
  it('reads PostgREST bytea hex', () => {
    expect(Array.from(secretFromBytea('\\x00ff10'))).toEqual([0, 255, 16])
  })

  it.each(['', '\\x', '\\x0', '\\xzz'])('rejects %j', (value) => {
    expect(() => secretFromBytea(value)).toThrow()
  })
})
