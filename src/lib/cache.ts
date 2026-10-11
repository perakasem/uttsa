import { useEffect, useState } from 'react'

/* Last-known results of the member screens' reads, so moving between tabs shows the
 * previous data at once instead of a blank loading screen, and refreshes it quietly.
 * In memory only: gone on reload, and cleared on sign-out (forgetCache) so the next person
 * on the device never sees the last one's history. */

/* The keys the member screens read under. */
export const REWARDS_KEY = 'rewards'
export const historyKey = (memberId: string) => `history:${memberId}`

const store = new Map<string, unknown>()
const inflight = new Map<string, Promise<unknown>>()

/* One request per key at a time: a prefetch and a screen asking together share it. */
export function fetchInto<T>(key: string, load: () => Promise<T>): Promise<T> {
  const running = inflight.get(key)
  if (running) return running as Promise<T>
  const request = load()
    .then((value) => {
      store.set(key, value)
      return value
    })
    .finally(() => inflight.delete(key))
  inflight.set(key, request)
  return request
}

export function cached<T>(key: string): T | undefined {
  return store.get(key) as T | undefined
}

/* Warm a key the member is likely to open next. Failures are left for the screen to show. */
export function prefetch<T>(key: string, load: () => Promise<T>): void {
  if (store.has(key)) return
  fetchInto(key, load).catch(() => {})
}

export function forgetCache(): void {
  store.clear()
  inflight.clear()
}

/* Stale-while-revalidate: the cached value if there is one, then always a fresh read. An
 * error only shows when there is nothing cached to fall back on. */
export function useCached<T>(key: string, load: () => Promise<T>): T | 'loading' | 'error' {
  const [state, setState] = useState<T | 'loading' | 'error'>(() => cached<T>(key) ?? 'loading')

  useEffect(() => {
    let cancelled = false
    fetchInto(key, load)
      .then((value) => !cancelled && setState(value))
      .catch(() => !cancelled && setState((previous) => (previous === 'loading' ? 'error' : previous)))
    return () => {
      cancelled = true
    }
    // Keyed on the key: `load` is a fresh closure every render.
  }, [key])

  return state
}
