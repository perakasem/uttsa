import { describe, expect, it } from 'vitest'

import { normaliseMemberCode } from './memberCode'

describe('normaliseMemberCode', () => {
  it('accepts the code as printed, in any case and spacing', () => {
    expect(normaliseMemberCode('M-4F7K2')).toBe('M-4F7K2')
    expect(normaliseMemberCode(' m-4f7k2 ')).toBe('M-4F7K2')
    expect(normaliseMemberCode('M 4F7 K2')).toBe('M-4F7K2')
  })

  it('accepts the code without its prefix or hyphen', () => {
    expect(normaliseMemberCode('4f7k2')).toBe('M-4F7K2')
    expect(normaliseMemberCode('M4F7K2')).toBe('M-4F7K2')
  })

  it('rejects anything that cannot be a member code', () => {
    expect(normaliseMemberCode('')).toBeNull()
    expect(normaliseMemberCode('M-4F7K')).toBeNull()
    expect(normaliseMemberCode('M-4F7K2X')).toBeNull()
    expect(normaliseMemberCode('X-4F7K2')).toBeNull()
  })
})
