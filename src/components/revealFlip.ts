import { useEffect, useState } from 'react'

/* Not designed: a card that opens on its back and turns over to its front (FlipCard on the
 * member card, the sign-in preview). When it mounts and each time the page comes back into
 * view (another browser tab or app and back, or a return from the back/forward cache), it
 * starts on the back and turns over after REVEAL_MS.
 *
 * With `once`, the mount reveal happens only the first time that name mounts in a page load
 * (the member card: on opening the app and after sign-in, which arrives as a fresh load from
 * Google, but not on choosing the Card tab again). Coming back into view always reveals.
 *
 * Leaving puts it on its back at once, and `round` changes so the caller remounts the
 * turning element under that key: the new one starts on the back with nothing to animate,
 * so it is already there on return rather than turning to it. Reduced motion: always the
 * front, no reveal. */

// How long the card shows its back before turning over.
const REVEAL_MS = 500

function reducedMotion(): boolean {
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

// Names (`once`) that have already had their mount reveal in this page load.
const revealed = new Set<string>()

/* `revealMs`: how long the mount reveal waits on the back, for a reveal timed to something
 * else (the card's welcome after setup, after its sparkle bursts). Coming back into view
 * always uses REVEAL_MS. */
export function useRevealFlip(once?: string, revealMs = REVEAL_MS) {
  const [startsTurned] = useState(() => !reducedMotion() && !(once && revealed.has(once)))
  const [flipped, setFlipped] = useState(startsTurned)
  const [round, setRound] = useState(0)

  useEffect(() => {
    if (once) revealed.add(once)
    if (reducedMotion()) return
    let timer = startsTurned ? setTimeout(() => setFlipped(false), revealMs) : undefined

    function hide() {
      clearTimeout(timer)
      setFlipped(true)
      setRound((r) => r + 1)
    }

    function reveal() {
      clearTimeout(timer)
      timer = setTimeout(() => setFlipped(false), REVEAL_MS)
    }

    function onVisibility() {
      if (document.visibilityState === 'hidden') hide()
      else reveal()
    }

    // Restored from the back/forward cache: no visibilitychange to rely on.
    function onPageShow(event: PageTransitionEvent) {
      if (!event.persisted) return
      hide()
      reveal()
    }

    document.addEventListener('visibilitychange', onVisibility)
    window.addEventListener('pageshow', onPageShow)
    return () => {
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', onVisibility)
      window.removeEventListener('pageshow', onPageShow)
    }
    // The mount reveal's delay is read once, at mount.
  }, [once, startsTurned])

  return { flipped, setFlipped, round }
}
