import { describe, expect, it } from 'vitest'

import vectorFile from '../vectors/code.json'
import { service } from './support'

/* The SQL half of "the TypeScript and SQL signatures match on the shared test vectors".
 * The TypeScript half is src/lib/code.test.ts, against the same file. */
describe('public.sign_code matches the shared vectors', () => {
  it.each(vectorFile.vectors)('$note', async (v) => {
    const { data, error } = await service.rpc('sign_code', {
      p_secret: `\\x${v.secret_hex}`,
      p_member_code: v.member_code,
      p_window: v.window,
    })
    expect(error).toBeNull()
    expect(data).toBe(v.sig)
  })
})
