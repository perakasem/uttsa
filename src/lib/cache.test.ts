import { beforeEach, describe, expect, it, vi } from 'vitest'

import { cached, fetchInto, forgetCache, prefetch } from './cache'

beforeEach(() => forgetCache())

describe('cache', () => {
  it('keeps the last result under its key', async () => {
    await fetchInto('a', async () => 1)
    expect(cached('a')).toBe(1)
    await fetchInto('a', async () => 2)
    expect(cached('a')).toBe(2)
  })

  it('shares one request between callers asking at the same time', async () => {
    const load = vi.fn(async () => 'x')
    await Promise.all([fetchInto('k', load), fetchInto('k', load)])
    expect(load).toHaveBeenCalledTimes(1)
  })

  it('keeps the old value when a refresh fails', async () => {
    await fetchInto('k', async () => 'old')
    await expect(fetchInto('k', async () => Promise.reject(new Error('offline')))).rejects.toThrow()
    expect(cached('k')).toBe('old')
  })

  it('prefetches only what is not cached, and swallows its failure', async () => {
    await fetchInto('k', async () => 'have')
    const load = vi.fn(async () => 'new')
    prefetch('k', load)
    expect(load).not.toHaveBeenCalled()
    prefetch('missing', async () => Promise.reject(new Error('offline')))
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(cached('missing')).toBeUndefined()
  })

  it('forgets everything on sign-out', async () => {
    await fetchInto('k', async () => 'v')
    forgetCache()
    expect(cached('k')).toBeUndefined()
  })
})
